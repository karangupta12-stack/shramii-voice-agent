"""Serialize starts by visit and decisions by call. Publish only after commit."""
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from agents.calling import ACTIONS, Decision, decide, greeting
from agents.details import URGENT, direct_intent
from bookings.models import Customer, Schedule, Visit
from core.dates import tomorrow
from core.errors import Conflict, Missing
from mongodb.transcripts import enqueue, publish_after_commit
from .models import CallResponse, CallSession
from .serializers import CallRead, Reply, Started


def locked_booking(visit_id):
    try:
        visit = Visit.objects.select_for_update().get(pk=visit_id)
        customer = Customer.objects.select_for_update().get(pk=visit.customer_id)
    except Visit.DoesNotExist:
        raise Missing("Visit not found.") from None
    except Customer.DoesNotExist:
        raise Missing("Customer not found.") from None
    return visit, customer


def check_customer(customer):
    if customer.do_not_call:
        raise Conflict("Customer has opted out of calls.")
    if not customer.phone_identifier.startswith("MOCK-"):
        raise Conflict("Only fictional customers can use this simulation.")


def eligible_reservation(visit, customer):
    check_customer(customer)
    day = tomorrow()
    if visit.booking_status != "pending" or visit.current_visit_date != day:
        raise Conflict("Only pending visits for tomorrow are eligible.")
    try:
        return Schedule.objects.select_for_update().get(
            visit=visit, scheduled_date=day, assignment_status="active",
        )
    except Schedule.DoesNotExist:
        raise Conflict("No active reservation for tomorrow.") from None


def opt_out(customer):
    customer.do_not_call = True
    customer.save(update_fields=["do_not_call"])


def update_booking(visit, reservation, state):
    """Both agents call this inside a transaction holding the booking locks."""
    if state in {"confirmed", "cancelled", "reschedule_requested"}:
        visit.booking_status = state
        visit.save(update_fields=["booking_status"])
    if state == "cancelled":
        reservation.assignment_status = "released"
        reservation.decision_reason = "Customer cancelled during simulated call."
        reservation.save(update_fields=["assignment_status", "decision_reason"])


@transaction.atomic
def start(visit_id, *, event_id=None):
    visit, customer = locked_booking(visit_id)
    reservation = eligible_reservation(visit, customer)
    if CallSession.objects.filter(visit=visit, ended_at=None).exists():
        raise Conflict("Visit already has an active call.")
    slot = reservation.slot
    message = greeting(customer.name, visit.appliance_type, reservation.scheduled_date,
                       slot.start_time, slot.end_time)
    call = CallSession.objects.create(visit=visit)
    enqueue(call, event_id or f"greeting:{call.call_id}", "agent", message, "greeting")
    publish_after_commit(call.call_id)
    return Started({**CallRead(call).data, "greeting": message, "available_actions": ACTIONS}).data


def respond(call_id, event_id, response=None, no_answer=False, *, managed=False):
    try:
        with transaction.atomic():
            result = apply_event(call_id, event_id, response, no_answer, managed)
            publish_after_commit(call_id)
            return result
    except IntegrityError as exc:
        # Different calls can race to claim the same globally unique ID.
        if exc.__cause__.diag.constraint_name in {"uq_response_event", "transcript_outbox_event_id_key"}:
            raise Conflict("Event ID already used by a different request.") from exc
        raise


def check_owner(call, managed):
    if not managed and call.workflowturn_set.exists():
        raise Conflict("This call belongs to a workflow. Use workflows/respond.")


def apply_event(call_id, event_id, response, no_answer, managed=False):
    try:
        call = CallSession.objects.select_for_update().get(pk=call_id)
    except CallSession.DoesNotExist:
        raise Missing("Call not found.") from None
    check_owner(call, managed)
    raw = "[no answer]" if no_answer else response
    previous = CallResponse.objects.filter(event_id=event_id).first()
    if previous:
        if (previous.call_id != call_id or previous.raw_response != raw
                or (previous.response_type == "no_answer") != no_answer):
            raise Conflict("Event ID already used by a different request.")
        return Reply(previous.result).data
    if call.ended_at is not None:
        raise Conflict("Call has already ended.")

    visit, customer = locked_booking(call.visit_id)
    # A safety report or opt-out can arrive before the keypad choice.
    intent = direct_intent(response, False) if managed and response else None
    if intent in {"urgent", "human_review"}:
        reason = URGENT if intent == "urgent" else "Customer requested a person."
        decision = Decision("unclear", "human_handoff", "human_handoff", reason, reason)
    else:
        decision = decide(response, call.invalid_attempts, settings.CALL_RETRY_LIMIT, opted_out=intent == "opt_out")
    if decision.response_type == "opt_out":
        opt_out(customer)
    else:
        reservation = eligible_reservation(visit, customer)
        update_booking(visit, reservation, decision.state)

    call.last_response = raw
    call.state = decision.state
    call.next_action = decision.next_action
    call.reason = decision.reason
    call.human_handoff = decision.state == "human_handoff"
    if decision.response_type == "invalid":
        call.invalid_attempts += 1
    if decision.state != "awaiting_response":
        call.ended_at = timezone.now()
    call.save()

    last = CallResponse.objects.filter(visit=visit).aggregate(last=Max("attempt_number"))["last"]
    reply = Reply({**CallRead(call).data, "event_id": event_id, "message": decision.message}).data
    CallResponse.objects.create(
        visit=visit, call=call, event_id=event_id, raw_response=raw,
        response_type=decision.response_type, attempt_number=(last or 0) + 1, result=dict(reply),
    )
    enqueue(call, event_id, "customer", raw, decision.response_type)
    enqueue(call, f"reply:{event_id}", "agent", decision.message, "reply")
    return reply


def get_call(call_id):
    try:
        return CallSession.objects.get(pk=call_id)
    except CallSession.DoesNotExist:
        raise Missing("Call not found.") from None


def history(visit_id):
    if not Visit.objects.filter(pk=visit_id).exists():
        raise Missing("Visit not found.")
    return CallSession.objects.filter(visit_id=visit_id).order_by("started_at", "call_id")
