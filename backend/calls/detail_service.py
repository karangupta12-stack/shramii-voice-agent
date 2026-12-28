"""Persist a continuation without reopening the original keypad call."""
from django.conf import settings
from django.db import IntegrityError, transaction

from agents import details as agent
from agents import extraction
from bookings.models import Schedule, TimeSlot
from core.errors import Conflict, Missing
from mongodb.transcripts import enqueue, publish_after_commit
from .models import CallSession, DetailSession, DetailTurn, TranscriptOutbox
from .services import check_customer, check_owner, locked_booking, opt_out, update_booking

ELIGIBLE = {"confirmed", "reschedule_requested"}
TERMINAL = {"cancelled", "opted_out", "human_handoff"}
CONFLICT = "Event ID already used by a different request."


def windows():
    slots = TimeSlot.objects.order_by("start_time")
    return [f"{slot.start_time:%H:%M}-{slot.end_time:%H:%M}" for slot in slots]


def current_session(call_id, *, lock=False):
    sessions = DetailSession.objects.select_related("call")
    if lock:
        sessions = sessions.select_for_update(of=("self",))
    try:
        return sessions.get(pk=call_id)
    except DetailSession.DoesNotExist:
        raise Missing("Detail session not found.") from None


def snapshot(session):
    return {
        "call_id": str(session.pk), "visit_id": session.call.visit_id,
        "state": session.state, "next_action": session.next_action,
        "message": session.message, "revision": session.revision,
        "details": extraction.RepairDetails.model_validate(session.details).snapshot(),
    }


def reservation_for(visit, customer):
    check_customer(customer)
    if visit.booking_status not in ELIGIBLE:
        raise Conflict("Only confirmed or reschedule-requested visits can collect details.")
    try:
        return Schedule.objects.select_for_update().get(
            visit=visit, scheduled_date=visit.current_visit_date, assignment_status="active",
        )
    except Schedule.DoesNotExist:
        raise Conflict("An active reservation is required.") from None


@transaction.atomic
def start(visit_id, *, managed=False):
    visit, customer = locked_booking(visit_id)
    reservation_for(visit, customer)
    call = CallSession.objects.filter(visit=visit).order_by("-started_at", "-call_id").first()
    if not call or call.next_action != "collect_details" or call.state not in ELIGIBLE or not call.ended_at:
        raise Conflict("Complete the confirmation or reschedule call first.")
    check_owner(call, managed)
    session, created = DetailSession.objects.get_or_create(call=call, defaults={
        "message": agent.WELCOME,
        "details": extraction.RepairDetails(appliance_type=visit.appliance_type).model_dump(),
    })
    if created:
        enqueue(call, f"details:{call.pk}", "agent", session.message, "detail_start")
    publish_after_commit(call.pk)
    return snapshot(session), 201 if created else 200


def check_turn(session, event_id, text):
    turn = DetailTurn.objects.filter(pk=event_id).first()
    if turn:
        if turn.session_id != session.pk or turn.text != text:
            raise Conflict(CONFLICT)
        if turn.reply_id:
            return turn
        if turn.result["revision"] != session.revision:
            raise Conflict("This failed attempt was superseded by another turn.")
    elif TranscriptOutbox.objects.filter(event_id=event_id).exclude(event_type="detail_response").exists():
        raise Conflict(CONFLICT)
    if session.state in TERMINAL:
        raise Conflict("Detail collection has ended.")
    return turn


def respond(call_id, event_id, text):
    session = current_session(call_id)
    check_owner(session.call, False)
    previous = check_turn(session, event_id, text)
    if previous and previous.reply_id:
        publish_after_commit(call_id)
        return previous.result, 200

    visit = session.call.visit
    check_customer(visit.customer)
    if visit.booking_status not in ELIGIBLE or not Schedule.objects.filter(
        visit=visit, scheduled_date=visit.current_visit_date, assignment_status="active",
    ).exists():
        raise Conflict("This booking is no longer eligible.")

    prepared = prepare_response(session, text)
    try:
        return commit_turn(session, event_id, text, *prepared)
    except IntegrityError as exc:
        if exc.__cause__.diag.constraint_name in {"detail_turns_pkey", "transcript_outbox_event_id_key"}:
            raise Conflict(CONFLICT) from exc
        raise


def prepare_response(session, text):
    """Extract before the transaction. commit_turn rechecks the session revision."""
    options = windows()
    intent = agent.direct_intent(text, session.state == "awaiting_choice")
    update = None
    failure = None
    if not intent:
        try:
            update = extraction.extract(
                text, extraction.RepairDetails.model_validate(session.details), session.message,
                options, settings.GROQ_MODEL, settings.GROQ_API_KEY,
            )
        except extraction.ExtractionFailed as exc:
            failure = str(exc)

    return options, intent, update, failure


@transaction.atomic
def commit_turn(original, event_id, text, options, intent, update, failure):
    session = current_session(original.pk, lock=True)
    turn = check_turn(session, event_id, text)
    if turn and turn.reply_id:
        publish_after_commit(session.pk)
        return turn.result, 200
    if original.revision != session.revision:
        raise Conflict("The conversation changed. Read the latest state and retry.")
    if turn and failure and failure == turn.result.get("error"):
        publish_after_commit(session.pk)
        return turn.result, 503

    visit, customer = locked_booking(session.call.visit_id)
    reservation = reservation_for(visit, customer)
    if turn is None:
        enqueue(session.call, event_id, "customer", text, "detail_response")
        turn = DetailTurn(event_id=event_id, session=session, text=text)
    session.revision += 1
    if failure:
        # Keep the input for same-ID retry without inventing an agent reply.
        session.save(update_fields=["revision", "updated_at"])
        turn.result = {**snapshot(session), "error": failure, "event_id": event_id}
        turn.save()
        publish_after_commit(session.pk)
        return turn.result, 503

    details = extraction.RepairDetails.model_validate(session.details)
    if update:
        agent.merge(details, update, text, options)
    session.state, session.next_action, session.message = route(session, details, options, intent, update)
    if session.state == "opted_out":
        opt_out(customer)
    elif intent in {"cancelled", "reschedule_requested"}:
        update_booking(visit, reservation, intent)
    session.details = details.model_dump()
    session.save()
    turn.result = {**snapshot(session), "event_id": event_id}
    turn.reply = enqueue(session.call, f"reply:{event_id}", "agent", session.message, "detail_reply")
    turn.save()
    publish_after_commit(session.pk)
    return turn.result, 200


def handoff(details, reason):
    details.human_review = True
    details.review_reason = reason
    return "human_handoff", "human_handoff", "Your booking is held for human review."


def route(session, details, options, intent, update):
    if intent == "opt_out" or (update and update.intent == "opt_out"):
        return "opted_out", "end_call", "We will stop calling you. Your appointment is unchanged."
    if intent == "urgent" or details.urgency == "high":
        details.urgency = "high"
        return handoff(details, agent.URGENT if intent == "urgent" else "Urgent issue reported by customer.")
    if intent == "human_review" or (update and (update.review_reason or update.intent == "human_review")):
        return handoff(details, (update and update.review_reason) or "Customer requested a person.")

    # A model prediction alone cannot release or reschedule a reservation.
    if intent in {"cancelled", "reschedule_requested"}:
        if intent == "cancelled":
            return "cancelled", "fill_waiting_list", "Your repair visit has been cancelled."
        session.unclear_attempts = 0
        details.unclear_fields = sorted(set(details.unclear_fields) | {"preferred_time"})
        return "collecting", "collect_details", "Original slot held. " + agent.question(details, options)

    if intent == "unavailable" or (update and update.intent in {"unavailable", "cancel", "reschedule"}):
        session.unclear_attempts = session.unclear_attempts + 1 if session.state == "awaiting_choice" else 0
        if session.unclear_attempts >= settings.CALL_RETRY_LIMIT:
            return handoff(details, "Cancel or reschedule choice remains unclear.")
        return "awaiting_choice", "clarify_intent", agent.CHANGE

    question = agent.question(details, options)
    if not question:
        session.unclear_attempts = 0
        return "complete", "details_collected", "Details recorded. No technician assignment was changed."
    progress = any(
        getattr(details, key) != session.details[key] and key not in details.unclear_fields
        for key in ("problem", "landmark", "preferred_time")
    )
    session.unclear_attempts = 0 if progress else session.unclear_attempts + 1
    if session.unclear_attempts >= settings.CALL_RETRY_LIMIT:
        return handoff(details, "Required details remain unclear after repeated questions.")
    return "collecting", "collect_details", question
