"""Date-scoped history for the local text simulator, including resumable calls."""
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from agents.details import URGENT
from calls.models import TranscriptOutbox, WorkflowTurn
from core.views import ReadView
from .views import WorkflowRead


class HistoryQuery(serializers.Serializer):
    date = serializers.DateField()


class TurnRead(serializers.Serializer):
    state = WorkflowRead()
    timestamp = serializers.DateTimeField()
    customer = serializers.CharField(allow_null=True)
    greeting = serializers.CharField(allow_null=True)
    urgency = serializers.CharField(allow_null=True)


class History(ReadView):
    @extend_schema(parameters=[HistoryQuery], responses=TurnRead(many=True))
    def get(self, request):
        query = HistoryQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        day = query.validated_data["date"]
        turns = WorkflowTurn.objects.filter(
            call__visit__current_visit_date=day,
            call__visit__customer__phone_identifier__startswith="MOCK-",
        ).select_related("call__detailsession").order_by("-created_at", "-revision")
        # A start checkpoint contains just the menu. The committed greeting and
        # customer messages live in the outbox. Never return system log bodies.
        messages = {row.event_id: row for row in TranscriptOutbox.objects.filter(
            event_id__in=turns.values("event_id"), sender__in=["agent", "customer"],
        )}
        rows = []
        for turn in turns:
            event = messages.get(turn.event_id)
            details = getattr(turn.call, "detailsession", None)
            urgency = details.details.get("urgency") if details else None
            if turn.call.reason == URGENT:
                urgency = "high"
            rows.append({
                "state": turn.state, "timestamp": turn.created_at,
                "customer": event.message if event and event.sender == "customer" else None,
                "greeting": event.message if event and event.event_type == "greeting" else None,
                "urgency": urgency,
            })
        return Response(TurnRead(rows, many=True).data)
