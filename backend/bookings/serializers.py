from datetime import timezone

from rest_framework import serializers

from .models import Customer, Schedule, Technician, TimeSlot, Visit, WaitingEntry


class CustomerRead(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ("id", "name", "phone_identifier", "address", "preferred_language", "do_not_call")


class TechnicianRead(serializers.ModelSerializer):
    class Meta:
        model = Technician
        fields = ("id", "name", "active")


class TimeSlotRead(serializers.ModelSerializer):
    class Meta:
        model = TimeSlot
        fields = ("id", "start_time", "end_time")


class VisitRead(serializers.ModelSerializer):
    customer_id = serializers.IntegerField()
    preferred_slot_id = serializers.IntegerField()

    class Meta:
        model = Visit
        fields = ("id", "customer_id", "appliance_type", "original_visit_date", "current_visit_date",
                  "booking_status", "problem_description", "landmark", "preferred_slot_id", "urgency")


class WaitingRead(serializers.ModelSerializer):
    customer_id = serializers.IntegerField()
    preferred_slot_id = serializers.IntegerField()
    created_at = serializers.DateTimeField(default_timezone=timezone.utc)

    class Meta:
        model = WaitingEntry
        fields = ("id", "customer_id", "appliance_type", "requested_date", "preferred_slot_id",
                  "status", "created_at")


class ScheduleRead(serializers.ModelSerializer):
    visit_id = serializers.IntegerField()
    technician_id = serializers.IntegerField()
    slot_id = serializers.IntegerField()

    class Meta:
        model = Schedule
        fields = ("id", "visit_id", "technician_id", "slot_id", "scheduled_date",
                  "assignment_status", "decision_reason")


class TomorrowRead(serializers.Serializer):
    visit_id = serializers.IntegerField()
    technician_name = serializers.CharField(source="technician.name")
    customer_name = serializers.CharField(source="visit.customer.name")
    appliance_type = serializers.CharField(source="visit.appliance_type")
    scheduled_date = serializers.DateField()
    start_time = serializers.TimeField(source="slot.start_time")
    end_time = serializers.TimeField(source="slot.end_time")
    booking_status = serializers.CharField(source="visit.booking_status")
    assignment_status = serializers.CharField()
