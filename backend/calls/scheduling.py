"""Django transaction boundary for the deterministic Decision Agent."""
from dataclasses import replace

from django.db import IntegrityError, transaction

from agents.decision import Availability, Booking, Window, decide
from agents.extraction import RepairDetails
from bookings.models import Schedule, Technician, TimeSlot, Visit, WaitingEntry
from core.errors import Conflict, Missing
from mongodb.transcripts import enqueue, publish_after_commit
from .models import CallSession, DetailSession, SchedulingDecision, TranscriptOutbox
from .services import check_owner, locked_booking


def latest(visit_id):
    return (SchedulingDecision.objects.filter(outbox__visit_id=visit_id)
            .order_by("-outbox_id").first())


def get_decision(visit_id):
    decision = latest(visit_id)
    if not decision:
        raise Missing("No scheduling decision found for this visit.")
    return decision.result


def workflow(call, detail, visit, customer, reservation):
    state = detail.state if detail else call.state
    fields = RepairDetails.model_validate(detail.details) if detail else RepairDetails()
    reason = None
    if state == "cancelled":
        if visit.booking_status != "cancelled":
            raise Conflict("The cancellation does not match the visit.")
    elif call.human_handoff or fields.human_review or state == "human_handoff":
        reason = fields.review_reason or call.reason or "The conversation requires human review."
    elif fields.urgency == "high" or visit.urgency == "high":
        reason = "An urgent appliance issue requires human review."
    elif state == "awaiting_choice":
        reason = "Customer availability changed. Cancellation or rescheduling is unresolved."
    elif not customer.do_not_call and state not in {"no_answer", "opted_out"}:
        if state != "complete" or fields.missing_fields or fields.unclear_fields:
            raise Conflict("Finish the call and collect clear repair details before scheduling.")
        if detail.detailturn_set.filter(reply=None, result__revision=detail.revision).exists():
            raise Conflict("Resolve the latest failed detail response before scheduling.")
        if visit.booking_status not in {"confirmed", "reschedule_requested"}:
            raise Conflict("The booking is no longer eligible for scheduling.")

    return Booking(
        visit_id=visit.pk, call_id=call.pk, intent=state, review_reason=reason,
        do_not_call=customer.do_not_call, preferred_time=fields.preferred_time,
        technician_id=reservation.technician_id if reservation else None,
        slot_id=reservation.slot_id if reservation else None,
    )


def availability(day, technicians):
    slots = [Window(slot_id=s.pk, time=f"{s.start_time:%H:%M}-{s.end_time:%H:%M}")
             for s in TimeSlot.objects.order_by("start_time")]
    occupied = set(Schedule.objects.filter(
        scheduled_date=day, assignment_status="active",
    ).values_list("slot_id", "technician_id"))
    free = {
        slot.slot_id: [tech for tech in technicians if (slot.slot_id, tech) not in occupied]
        for slot in slots
    }
    return Availability(slots, free, technicians)


def first_waiting(reservation, cancelled_customer_id):
    queue = (WaitingEntry.objects.select_for_update().select_related("customer")
             .filter(requested_date=reservation.scheduled_date, preferred_slot_id=reservation.slot_id,
                     status="waiting", customer__do_not_call=False,
                     customer__phone_identifier__startswith="MOCK-")
             .exclude(customer_id=cancelled_customer_id).order_by("created_at", "id"))
    for entry in queue:
        if not Schedule.objects.filter(visit__customer_id=entry.customer_id, assignment_status="active").exists():
            return entry
    return None


def promote(entry, old, reason):
    visit = Visit.objects.create(
        customer=entry.customer, appliance_type=entry.appliance_type, preferred_slot_id=old.slot_id,
        original_visit_date=entry.requested_date, current_visit_date=entry.requested_date,
        booking_status="pending", problem_description="", landmark="",
    )
    replacement = Schedule.objects.create(
        visit=visit, technician_id=old.technician_id, slot_id=old.slot_id,
        scheduled_date=old.scheduled_date, decision_reason=reason,
    )
    entry.status = "promoted"
    entry.save(update_fields=["status"])
    return replacement


def apply_assignment(visit, original, decision, entry):
    if decision.action == "promote_waiting":
        return promote(entry, original, decision.reason)
    if decision.action not in {"retain", "reschedule"}:
        return original if original and original.assignment_status == "active" else None

    visit.preferred_slot_id = decision.requested_slot.slot_id
    visit.booking_status = "confirmed"
    visit.save(update_fields=["preferred_slot", "booking_status"])
    if decision.action == "retain":
        original.decision_reason = decision.reason
        original.save(update_fields=["decision_reason"])
        return original

    # The partial indexes require release first. Both writes roll back on any failure.
    original.assignment_status = "released"
    original.save(update_fields=["assignment_status"])
    return Schedule.objects.create(
        visit=visit, technician_id=decision.technician_id, slot_id=visit.preferred_slot_id,
        scheduled_date=original.scheduled_date, decision_reason=decision.reason,
    )


def assignment(row):
    if not row:
        return None
    return {
        "schedule_id": row.pk, "visit_id": row.visit_id, "date": row.scheduled_date.isoformat(),
        "technician_id": row.technician_id, "slot_id": row.slot_id, "status": row.assignment_status,
    }


def validate_offer(request, last, booking, revision, reservation):
    if not last or last["decision_id"] != request["decision_id"] or last["action"] != "offer_alternatives":
        raise Conflict("This offer is no longer current.")
    if (last["call_id"] != str(booking.call_id) or last["detail_revision"] != revision
            or booking.intent != "complete" or booking.review_reason or booking.do_not_call
            or last["resulting_assignment"] != assignment(reservation)):
        raise Conflict("The booking or conversation changed. Review the current state.")
    if request["accept"]:
        for slot in last["alternative_slots"]:
            if slot["slot_id"] == request["slot_id"]:
                return slot["time"]
        raise Conflict("Choose a slot from the current offer.")
    return None


def record(call, request, outcome, before, after, revision, entry):
    event = enqueue(call, request["event_id"], "system", outcome.reason, "scheduling_decision")
    decision = SchedulingDecision(outbox=event, request=request)
    decision.result = {
        **outcome.model_dump(mode="json"), "decision_id": str(decision.pk),
        **({"workflow_id": request["workflow_id"]} if "workflow_id" in request else {}),
        "event_id": event.event_id, "timestamp": event.timestamp.isoformat(),
        "detail_revision": revision, "previous_assignment": before,
        "resulting_assignment": assignment(after),
        "waiting_entry_id": entry.pk if entry else None,
    }
    if "question_event_id" in request:
        decision.result.update(question_event_id=request["question_event_id"], source_ids=request["source_ids"])
    decision.save(force_insert=True)
    publish_after_commit(call.pk)
    return decision.result


def execute(request):
    try:
        with transaction.atomic():
            return schedule_locked(request)
    except IntegrityError as exc:
        if exc.__cause__.sqlstate == "23505":
            raise Conflict("Scheduling conflict. Reload the current decision before retrying.") from exc
        raise


def lock_technicians():
    # A free slot has no row to lock. Serialize allocators on this small technician pool.
    return list(Technician.objects.select_for_update(no_key=True).filter(active=True)
                .order_by("id").values_list("id", flat=True))


def schedule_locked(request):
    technicians = lock_technicians()
    prior = TranscriptOutbox.objects.filter(event_id=request["event_id"]).first()
    if prior:
        if prior.event_type != "scheduling_decision" or prior.decision.request != request:
            raise Conflict("Event ID already used by a different request.")
        publish_after_commit(prior.call_id)
        return prior.decision.result

    visit_id = request["visit_id"]
    call = (CallSession.objects.select_for_update(no_key=True).filter(visit_id=visit_id)
            .order_by("-started_at", "-call_id").first())
    detail = DetailSession.objects.select_for_update().filter(call=call).first() if call else None
    visit, customer = locked_booking(visit_id)
    if not call or not call.ended_at:
        raise Conflict("A completed call is required.")
    check_owner(call, "workflow_id" in request)
    if "workflow_id" in request and request["workflow_id"] != str(call.pk):
        raise Conflict("This workflow is no longer the latest call.")
    if not customer.phone_identifier.startswith("MOCK-"):
        raise Conflict("Only fictional customers can use this simulation.")
    revision = detail.revision if detail else None
    last = latest(visit_id)
    last = last.result if last else None
    responding = "decision_id" in request
    if not responding and last and last["call_id"] == str(call.pk) and last["detail_revision"] == revision:
        raise Conflict("This workflow already has a decision. Read it or respond to its offer.")

    history = Schedule.objects.select_for_update().filter(visit=visit, scheduled_date=visit.current_visit_date)
    if visit.booking_status == "cancelled":
        if Schedule.objects.filter(visit=visit, assignment_status="active").exists():
            raise Conflict("The cancellation has not released its reservation.")
        reservation = history.filter(assignment_status="released").order_by("-updated_at", "-id").first()
    else:
        reservation = history.filter(assignment_status="active").first()
    booking = workflow(call, detail, visit, customer, reservation)
    return allocate(request, booking, call, detail, visit, reservation, technicians, last)


def allocate(request, booking, call, detail, visit, reservation, technicians, last):
    revision = detail.revision if detail else None
    if "decision_id" in request:
        selected = validate_offer(request, last, booking, revision, reservation)
        booking = replace(booking, preferred_time=selected) if selected else replace(booking, intent="rejected")

    capacity = availability(visit.current_visit_date, technicians)
    entry = None
    if (booking.intent == "cancelled" and reservation
            and reservation.technician_id in capacity.free[reservation.slot_id]):
        entry = first_waiting(reservation, visit.customer_id)
        if entry:
            capacity = replace(capacity, waiting_customer=entry.customer.name)

    outcome = decide(booking, capacity)
    before = assignment(reservation)
    after = apply_assignment(visit, reservation, outcome, entry)
    if "decision_id" in request and outcome.action == "reschedule":
        # A later landmark correction must not silently restore the superseded time.
        detail.details["preferred_time"] = booking.preferred_time
        detail.revision += 1
        detail.save(update_fields=["details", "revision", "updated_at"])
        revision = detail.revision
    return record(call, request, outcome, before, after, revision, entry)
