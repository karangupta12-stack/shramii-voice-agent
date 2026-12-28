from datetime import time, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.db.models import Count

from bookings.models import Customer, Schedule, Technician, TimeSlot, Visit, WaitingEntry
from bookings.services import seed_postgres
from calls.models import CallResponse

pytestmark = pytest.mark.usefixtures("seeded")


def test_counts_and_links(day):
    models = (Customer, Technician, TimeSlot, Visit, Schedule, WaitingEntry, CallResponse)
    assert [model.objects.count() for model in models] == [14, 3, 4, 10, 10, 4, 0]
    bookings = Schedule.objects.select_related("visit__customer", "technician", "slot")
    assert len(bookings) == 10
    for assignment in bookings:
        visit = assignment.visit
        assert assignment.scheduled_date == visit.current_visit_date == visit.original_visit_date == day
        assert assignment.assignment_status == "active" and visit.booking_status == "pending"
        assert assignment.technician.active and visit.preferred_slot_id == assignment.slot.id
        assert visit.customer.phone_identifier.startswith("MOCK-")
        assert visit.created_at.tzinfo and assignment.updated_at.tzinfo
    waiting = WaitingEntry.objects.select_related("customer", "preferred_slot")
    assert len(waiting) == 4
    assert all(w.status == "waiting" and w.requested_date == day for w in waiting)
    assert {w.customer_id for w in waiting}.isdisjoint(s.visit.customer_id for s in bookings)


def test_rerun_preserves_decisions(day):
    first = Schedule.objects.first()
    visit = first.visit
    visit.booking_status = "completed"
    first.assignment_status = "completed"
    first.decision_reason = "Job finished"
    waiting = WaitingEntry.objects.first()
    waiting.status = "promoted"
    for item in (first, visit, waiting):
        item.save()
    CallResponse.objects.create(visit=visit, raw_response="Yes", response_type="confirmed", attempt_number=1)
    assert seed_postgres(day) == visit.id
    for item in (first, visit, waiting):
        item.refresh_from_db()
    assert (Visit.objects.count(), Schedule.objects.count(), WaitingEntry.objects.count()) == (10, 10, 4)
    assert visit.booking_status == first.assignment_status == "completed"
    assert first.decision_reason == "Job finished" and waiting.status == "promoted"
    assert CallResponse.objects.get().raw_response == "Yes"


def test_new_date_keeps_previous_day(day):
    seed_postgres(day + timedelta(days=1))
    assert [model.objects.count() for model in (Customer, Technician, TimeSlot)] == [14, 3, 4]
    assert [model.objects.count() for model in (Visit, Schedule, WaitingEntry)] == [20, 20, 8]
    assert Schedule.objects.filter(scheduled_date=day).count() == 10


def reservation(visit_id, slot_owner, date):
    return Schedule.objects.create(
        visit_id=visit_id, technician_id=slot_owner.technician_id, slot_id=slot_owner.slot_id,
        scheduled_date=date, decision_reason="Test assignment",
    )


def test_technician_conflict_rolls_back_entire_transaction(day):
    first, second = Schedule.objects.order_by("id")[:2]
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        second.assignment_status = "released"
        second.save()
        reservation(second.visit_id, first, day)
    assert error.value.__cause__.diag.constraint_name == "uq_active_technician_slot"
    second.refresh_from_db()
    assert second.assignment_status == "active"
    assert Schedule.objects.count() == 10


def test_visit_conflict_even_on_another_day(day):
    first = Schedule.objects.first()
    with pytest.raises(IntegrityError) as error:
        reservation(first.visit_id, first, day + timedelta(days=1))
    assert error.value.__cause__.diag.constraint_name == "uq_active_visit"


@pytest.mark.parametrize("status", ["released", "cancelled"])
def test_reuse_slot_and_preserve_history(day, status):
    first, second = Schedule.objects.order_by("id")[:2]
    first.assignment_status = status
    second.assignment_status = "released"
    first.save()
    second.save()
    replacement = reservation(second.visit_id, first, day)
    first.refresh_from_db()
    assert first.assignment_status == status
    assert replacement.assignment_status == "active"
    assert Schedule.objects.count() == 11


def test_full_slots_and_remaining_capacity(day):
    capacity = Technician.objects.filter(active=True).count()
    occupied = (Schedule.objects.filter(scheduled_date=day, assignment_status="active")
                .values_list("slot__start_time").annotate(used=Count("id")).order_by("slot__start_time"))
    assert [hour for hour, used in occupied if used == capacity] == [time(9), time(11)]
    assert sum(capacity - used for _, used in occupied) == 2


def test_reject_orphan_visit_reference():
    with pytest.raises(IntegrityError) as error:
        CallResponse.objects.create(visit_id=-1, raw_response="Yes", response_type="confirmed", attempt_number=1)
    assert error.value.__cause__.sqlstate == "23503"


def test_reject_nonstandard_slot():
    with pytest.raises(IntegrityError) as error:
        TimeSlot.objects.create(start_time=time(10), end_time=time(12))
    assert error.value.__cause__.diag.constraint_name == "fixed_slot_hours"
