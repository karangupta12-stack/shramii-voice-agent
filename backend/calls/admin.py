from django.contrib import admin

from core.admin import InspectionAdmin
from .models import CallResponse, CallSession, DetailSession, DetailTurn, SchedulingDecision, TranscriptOutbox


@admin.register(CallSession)
class SessionAdmin(InspectionAdmin):
    list_display = ("call_id", "visit_id", "started_at", "state", "next_action", "human_handoff")
    search_fields = ("call_id", "=visit__id", "visit__customer__name")
    list_filter = ("state", "human_handoff", "started_at")


@admin.register(CallResponse)
class ResponseAdmin(InspectionAdmin):
    list_display = ("event_id", "visit_id", "call_id", "attempt_number", "response_type", "created_at")
    search_fields = ("event_id", "call__call_id", "=visit__id")
    list_filter = ("response_type", "created_at")


@admin.register(TranscriptOutbox)
class OutboxAdmin(InspectionAdmin):
    list_display = ("id", "event_id", "visit_id", "sender", "event_type", "timestamp", "sent_at")
    search_fields = ("event_id", "call__call_id", "=visit__id")
    list_filter = ("sender", "event_type", ("sent_at", admin.EmptyFieldListFilter))


@admin.register(DetailSession)
class DetailSessionAdmin(InspectionAdmin):
    list_display = ("call_id", "state", "next_action", "revision", "updated_at")
    list_filter = ("state", "next_action")
    search_fields = ("call__call_id",)


@admin.register(DetailTurn)
class DetailTurnAdmin(InspectionAdmin):
    list_display = ("event_id", "session_id", "created_at", "reply_id")
    search_fields = ("event_id", "session__call__call_id")


@admin.register(SchedulingDecision)
class DecisionAdmin(InspectionAdmin):
    list_display = ("decision_id", "visit_id", "action", "human_handoff")
    list_select_related = ("outbox",)
    search_fields = ("decision_id", "outbox__event_id", "=outbox__visit__id")

    def visit_id(self, obj):
        return obj.outbox.visit_id

    def action(self, obj):
        return obj.result["action"]

    @admin.display(boolean=True)
    def human_handoff(self, obj):
        return obj.result["human_handoff"]
