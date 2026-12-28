from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from bookings.summary import schedule_summary
from core.dates import tomorrow
from core.views import ReadView
from . import scheduling
from .serializers import EVENT_PATTERN


class RunRequest(serializers.Serializer):
    visit_id = serializers.IntegerField(min_value=1)
    event_id = serializers.RegexField(EVENT_PATTERN, trim_whitespace=False)

    def validate(self, attrs):
        if not isinstance(self.initial_data["event_id"], str):
            raise serializers.ValidationError({"event_id": "Expected a string."})
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError("Only documented decision fields are allowed.")
        return attrs


class OfferResponse(RunRequest):
    decision_id = serializers.UUIDField()
    accept = serializers.BooleanField()
    slot_id = serializers.IntegerField(min_value=1, required=False)

    def validate(self, attrs):
        super().validate(attrs)
        if not isinstance(self.initial_data.get("accept"), bool) or attrs["accept"] != ("slot_id" in attrs):
            raise serializers.ValidationError("Send accept=true with a slot_id or accept=false without one.")
        attrs["decision_id"] = str(attrs["decision_id"])
        return attrs


class SlotRead(serializers.Serializer):
    slot_id = serializers.IntegerField()
    time = serializers.CharField()


class DecisionRead(serializers.Serializer):
    decision_id = serializers.UUIDField()
    event_id = serializers.CharField()
    visit_id = serializers.IntegerField()
    call_id = serializers.UUIDField()
    workflow_state = serializers.CharField()
    action = serializers.CharField()
    status = serializers.CharField()
    reason = serializers.CharField()
    human_handoff = serializers.BooleanField()
    handoff_reason = serializers.CharField(allow_null=True)
    requested_slot = SlotRead(allow_null=True)
    technician_id = serializers.IntegerField(allow_null=True)
    alternative_slots = SlotRead(many=True)
    next_action = serializers.CharField()
    previous_assignment = serializers.JSONField(allow_null=True)
    resulting_assignment = serializers.JSONField(allow_null=True)
    waiting_entry_id = serializers.IntegerField(allow_null=True)
    detail_revision = serializers.IntegerField(allow_null=True)
    timestamp = serializers.DateTimeField()


def submit(request, schema):
    body = schema(data=request.data)
    body.is_valid(raise_exception=True)
    return Response(DecisionRead(scheduling.execute(body.validated_data)).data)


class Run(APIView):
    http_method_names = ["post"]

    @extend_schema(request=RunRequest, responses=DecisionRead)
    def post(self, request):
        """Evaluate the latest completed workflow. Use the same event ID for an exact retry."""
        return submit(request, RunRequest)


class Respond(APIView):
    http_method_names = ["post"]

    @extend_schema(request=OfferResponse, responses=DecisionRead)
    def post(self, request):
        """Accept one offered slot or reject all alternatives. Capacity is rechecked."""
        return submit(request, OfferResponse)


class Latest(ReadView):
    @extend_schema(responses=DecisionRead)
    def get(self, request, visit_id):
        return Response(DecisionRead(scheduling.get_decision(visit_id)).data)


class SummaryQuery(serializers.Serializer):
    date = serializers.DateField(required=False, default=tomorrow)


class AppointmentRead(serializers.Serializer):
    visit_id = serializers.IntegerField()
    technician_name = serializers.CharField()
    customer_name = serializers.CharField()
    appliance_type = serializers.CharField()
    slot_id = serializers.IntegerField()
    time = serializers.CharField()
    booking_status = serializers.CharField()
    assignment_status = serializers.CharField()
    decision_reason = serializers.CharField(allow_null=True)
    human_handoff = serializers.BooleanField()


class SummaryRead(serializers.Serializer):
    date = serializers.DateField()
    total_capacity = serializers.IntegerField()
    active_reservations = serializers.IntegerField()
    available_slots = serializers.IntegerField()
    confirmed_appointments = serializers.IntegerField()
    awaiting_confirmation = serializers.IntegerField()
    reschedule_requested = serializers.IntegerField()
    human_review_cases = serializers.IntegerField()
    remaining_waiting_list = serializers.IntegerField()
    appointments = AppointmentRead(many=True)


class Summary(ReadView):
    @extend_schema(parameters=[SummaryQuery], responses=SummaryRead)
    def get(self, request):
        """Summarize a service date in India, defaulting to tomorrow."""
        query = SummaryQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        return Response(SummaryRead(schedule_summary(query.validated_data["date"])).data)
