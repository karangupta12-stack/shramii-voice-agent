from django.contrib import admin

from core.admin import InspectionAdmin
from .models import Customer, Schedule, Technician, TimeSlot, Visit, WaitingEntry


@admin.register(Customer)
class CustomerAdmin(InspectionAdmin):
    list_display = ("id", "name", "phone_identifier", "preferred_language", "do_not_call")
    search_fields = ("name", "phone_identifier")
    list_filter = ("do_not_call", "preferred_language")


@admin.register(Technician)
class TechnicianAdmin(InspectionAdmin):
    list_display = ("code", "name", "active")
    search_fields = ("name", "code")
    list_filter = ("active",)


@admin.register(TimeSlot)
class SlotAdmin(InspectionAdmin):
    list_display = ("id", "start_time", "end_time")
    ordering = ("start_time",)


@admin.register(Visit)
class VisitAdmin(InspectionAdmin):
    list_display = ("id", "customer", "appliance_type", "current_visit_date", "booking_status", "urgency")
    search_fields = ("=id", "customer__name", "problem_description")
    list_filter = ("booking_status", "current_visit_date", "urgency")


@admin.register(Schedule)
class ScheduleAdmin(InspectionAdmin):
    list_display = ("id", "visit", "technician", "scheduled_date", "slot", "assignment_status")
    search_fields = ("=visit__id", "technician__name", "visit__customer__name")
    list_filter = ("assignment_status", "scheduled_date", "technician")


@admin.register(WaitingEntry)
class QueueAdmin(InspectionAdmin):
    list_display = ("id", "requested_date", "customer", "appliance_type", "preferred_slot", "status")
    search_fields = ("customer__name", "appliance_type")
    list_filter = ("status", "requested_date")
