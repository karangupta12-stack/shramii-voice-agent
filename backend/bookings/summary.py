"""Daily capacity and active appointments, with current review flags."""
from .models import Schedule, Technician, TimeSlot, WaitingEntry
from calls.models import CallSession, SchedulingDecision


def current_decisions(day):
    calls = (CallSession.objects.filter(visit__current_visit_date=day).select_related("detailsession")
             .order_by("visit_id", "-started_at", "-call_id").distinct("visit_id"))
    decisions = (SchedulingDecision.objects.filter(outbox__visit__current_visit_date=day)
                 .order_by("outbox__visit_id", "-outbox_id").distinct("outbox__visit_id"))
    results = {item.result["visit_id"]: item.result for item in decisions}
    reviews = set()
    for call in calls:
        detail = getattr(call, "detailsession", None)
        result = results.get(call.visit_id)
        if result and (result["call_id"] != str(call.pk)
                       or result["detail_revision"] != getattr(detail, "revision", None)):
            del results[call.visit_id]
            result = None
        if call.human_handoff or (detail and detail.state == "human_handoff") or (result and result["human_handoff"]):
            reviews.add(call.visit_id)
    return results, reviews


def schedule_summary(day):
    technicians = set(Technician.objects.filter(active=True).values_list("id", flat=True))
    capacity = len(technicians) * TimeSlot.objects.count()
    rows = list(Schedule.objects.filter(scheduled_date=day, assignment_status="active")
                .select_related("visit__customer", "technician", "slot")
                .order_by("technician__name", "technician_id", "slot__start_time"))
    results, reviews = current_decisions(day)
    appointments = []
    for row in rows:
        result = results.get(row.visit_id)
        appointments.append({
            "visit_id": row.visit_id, "technician_name": row.technician.name,
            "customer_name": row.visit.customer.name, "appliance_type": row.visit.appliance_type,
            "slot_id": row.slot_id, "time": f"{row.slot.start_time:%H:%M}-{row.slot.end_time:%H:%M}",
            "booking_status": row.visit.booking_status, "assignment_status": row.assignment_status,
            "decision_reason": result["reason"] if result else row.decision_reason,
            "human_handoff": row.visit_id in reviews,
        })
    return {
        "date": day, "total_capacity": capacity, "active_reservations": len(rows),
        "available_slots": capacity - sum(row.technician_id in technicians for row in rows),
        "confirmed_appointments": sum(row.visit.booking_status == "confirmed" for row in rows),
        "awaiting_confirmation": sum(row.visit.booking_status == "pending" for row in rows),
        "reschedule_requested": sum(row.visit.booking_status == "reschedule_requested" for row in rows),
        "human_review_cases": len(reviews),
        "remaining_waiting_list": WaitingEntry.objects.filter(requested_date=day, status="waiting").count(),
        "appointments": appointments,
    }
