from datetime import time

from django.contrib.postgres.functions import TransactionNow
from django.db import models
from django.db.models import Q


class Created(models.Model):
    created_at = models.DateTimeField(db_default=TransactionNow(), editable=False)

    class Meta:
        abstract = True


class Timestamps(Created):
    updated_at = models.DateTimeField(db_default=TransactionNow(), editable=False)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            self.updated_at = TransactionNow()
            if kwargs.get("update_fields"):
                kwargs["update_fields"] = {*kwargs["update_fields"], "updated_at"}
        super().save(*args, **kwargs)
        if isinstance(self.updated_at, TransactionNow):
            self.refresh_from_db(fields=["updated_at"])

    class Meta:
        abstract = True


class Customer(Timestamps):
    name = models.CharField()
    phone_identifier = models.CharField(unique=True)
    address = models.CharField()
    preferred_language = models.CharField()
    do_not_call = models.BooleanField(default=False, db_default=False)

    def __str__(self):
        return self.name

    class Meta:
        db_table = "customers"


class Technician(Created):
    code = models.CharField(unique=True)
    name = models.CharField()
    active = models.BooleanField(default=True, db_default=True)

    def __str__(self):
        return self.name

    class Meta:
        db_table = "technicians"


class TimeSlot(models.Model):
    start_time = models.TimeField(unique=True)
    end_time = models.TimeField()

    def __str__(self):
        return f"{self.start_time:%H:%M} - {self.end_time:%H:%M}"

    class Meta:
        db_table = "time_slots"
        constraints = [
            models.CheckConstraint(name="fixed_slot_hours", condition=(
                Q(start_time=time(9), end_time=time(11))
                | Q(start_time=time(11), end_time=time(13))
                | Q(start_time=time(14), end_time=time(16))
                | Q(start_time=time(16), end_time=time(18))
            ))
        ]


class Visit(Timestamps):
    customer = models.ForeignKey(Customer, models.PROTECT, db_index=False)
    appliance_type = models.CharField()
    original_visit_date = models.DateField()
    current_visit_date = models.DateField()
    booking_status = models.CharField(default="pending", db_default="pending")
    problem_description = models.CharField()
    landmark = models.CharField()
    preferred_slot = models.ForeignKey(TimeSlot, models.PROTECT, db_index=False)
    urgency = models.CharField(default="normal", db_default="normal")
    seed_key = models.CharField(null=True, unique=True)

    def __str__(self):
        return f"Visit {self.pk} / {self.current_visit_date}"

    class Meta:
        db_table = "visits"
        indexes = [
            models.Index(fields=["customer"], name="ix_visits_customer_id"),
            models.Index(fields=["current_visit_date"], name="ix_visits_current_visit_date"),
        ]
        constraints = [
            models.CheckConstraint(name="valid_booking_status", condition=Q(
                booking_status__in=["pending", "confirmed", "cancelled", "completed", "reschedule_requested"]
            )),
            models.CheckConstraint(name="valid_urgency", condition=Q(urgency__in=["normal", "high"])),
        ]


class WaitingEntry(Created):
    customer = models.ForeignKey(Customer, models.PROTECT, db_index=False)
    appliance_type = models.CharField()
    requested_date = models.DateField()
    preferred_slot = models.ForeignKey(TimeSlot, models.PROTECT, db_index=False)
    status = models.CharField(default="waiting", db_default="waiting")
    seed_key = models.CharField(null=True, unique=True)

    class Meta:
        db_table = "waiting_list"
        indexes = [
            models.Index(fields=["customer"], name="ix_waiting_list_customer_id"),
            models.Index(fields=["requested_date", "status", "created_at", "id"], name="ix_queue"),
        ]
        constraints = [
            models.CheckConstraint(name="valid_wait_status",
                                   condition=Q(status__in=["waiting", "promoted", "cancelled"])),
        ]


class Schedule(Timestamps):
    visit = models.ForeignKey(Visit, models.PROTECT, db_index=False)
    technician = models.ForeignKey(Technician, models.PROTECT, db_index=False)
    slot = models.ForeignKey(TimeSlot, models.PROTECT, db_index=False)
    scheduled_date = models.DateField()
    assignment_status = models.CharField(default="active", db_default="active")
    decision_reason = models.CharField()

    class Meta:
        db_table = "schedules"
        indexes = [models.Index(fields=["visit"], name="ix_schedules_visit_id")]
        constraints = [
            models.CheckConstraint(name="valid_assignment", condition=Q(
                assignment_status__in=["active", "released", "cancelled", "completed"]
            )),
            models.UniqueConstraint(fields=["scheduled_date", "technician", "slot"],
                                    condition=Q(assignment_status="active"), name="uq_active_technician_slot"),
            models.UniqueConstraint(fields=["visit"], condition=Q(assignment_status="active"),
                                    name="uq_active_visit"),
        ]
