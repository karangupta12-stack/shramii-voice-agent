from django.db import DatabaseError
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from calls.decision_views import SlotRead
from calls.serializers import EVENT_PATTERN
from core.errors import Conflict, Missing
from core.views import ReadView
from rag.retrieval import answer
from . import service


class Event(serializers.Serializer):
    event_id = serializers.RegexField(EVENT_PATTERN, trim_whitespace=False)

    def validate(self, attrs):
        if set(self.initial_data) - set(self.fields):
            raise serializers.ValidationError("Unexpected workflow fields.")
        for key in ("event_id", "response"):
            if key in attrs and not isinstance(self.initial_data[key], str):
                raise serializers.ValidationError({key: "Expected a string."})
        return attrs


class StartEvent(Event):
    visit_id = serializers.IntegerField(min_value=1)


class CustomerEvent(Event):
    workflow_id = serializers.UUIDField()
    revision = serializers.IntegerField(min_value=1)
    response = serializers.CharField(max_length=1500, trim_whitespace=False, required=False)
    no_answer = serializers.BooleanField(required=False)
    decision_id = serializers.UUIDField(required=False)
    accept = serializers.BooleanField(required=False)
    slot_id = serializers.IntegerField(min_value=1, required=False)

    def validate(self, attrs):
        super().validate(attrs)
        choice = set(attrs) - {"workflow_id", "revision", "event_id"}
        if choice == {"response"} and attrs["response"].strip():
            return attrs
        if choice == {"no_answer"} and self.initial_data["no_answer"] is True:
            return attrs
        if isinstance(self.initial_data.get("accept"), bool):
            expected = {"decision_id", "accept"}
            if attrs["accept"]:
                expected.add("slot_id")
            if choice == expected:
                return attrs
        raise serializers.ValidationError("Send one reply, no_answer=true, or an offer decision with a slot if accepted.")


class WorkflowRead(serializers.Serializer):
    workflow_id = serializers.UUIDField()
    visit_id = serializers.IntegerField()
    call_id = serializers.UUIDField()
    event_id = serializers.CharField()
    revision = serializers.IntegerField()
    stage = serializers.CharField()
    next_action = serializers.CharField()
    message = serializers.CharField()
    nodes = serializers.ListField(child=serializers.CharField())
    answer = serializers.CharField(required=False, help_text="Grounded answer or explicit knowledge gap.")
    source_ids = serializers.ListField(child=serializers.CharField(), required=False,
                                       help_text="Mock catalogue entries used for this answer.")
    detail_revision = serializers.IntegerField(required=False, allow_null=True)
    decision_id = serializers.UUIDField(required=False)
    action = serializers.CharField(required=False)
    reason = serializers.CharField(required=False)
    alternative_slots = SlotRead(many=True, required=False)
    human_handoff = serializers.BooleanField()
    handoff_reason = serializers.CharField(required=False)
    handoff_at = serializers.DateTimeField(required=False)
    error = serializers.CharField(allow_null=True)


def submit(request, schema, success):
    body = schema(data=request.data)
    body.is_valid(raise_exception=True)
    try:
        state = service.submit(body.validated_data)
    except (Conflict, Missing, DatabaseError):
        raise
    except Exception:
        # A node can fail with private provider or database information.
        return Response({"detail": "Workflow processing failed. Retry the same event."}, status=503)
    return Response(WorkflowRead(state).data, status=503 if state["error"] else success)


EXAMPLE_ID = "58e01966-358b-47f7-b458-2f47dc463c17"
STARTED = {
    "workflow_id": EXAMPLE_ID, "visit_id": 1, "call_id": EXAMPLE_ID, "event_id": "open-1",
    "revision": 1, "stage": "calling", "next_action": "await_response", "nodes": ["calling"],
    "message": "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.",
    "human_handoff": False, "error": None,
}
COLLECTING = {
    **STARTED, "event_id": "confirm-1", "revision": 2, "stage": "details", "detail_revision": 0,
    "next_action": "collect_details", "nodes": ["calling", "details"],
    "message": "What is wrong with the appliance, what landmark is nearby, and which time window do you prefer?",
}
EXAMPLE_QUESTION = "What is the AC inspection fee?"
EXAMPLE_ANSWER = answer(EXAMPLE_QUESTION)
ERRORS = {400: {"description": "Invalid input"}, 404: {"description": "Visit or workflow not found"},
          409: {"description": "Stale revision, conflicting event or invalid stage"},
          503: {"description": "Temporary failure. Retry the exact request."}}


class Start(APIView):
    @extend_schema(request=StartEvent, responses={201: WorkflowRead, **ERRORS}, examples=[
        OpenApiExample("Start visit", value={"visit_id": 1, "event_id": "open-1"}, request_only=True),
        OpenApiExample("Await keypad", value=STARTED, response_only=True),
    ])
    def post(self, request):
        """Open a workflow for a pending visit tomorrow. Preserve the event ID on retry."""
        return submit(request, StartEvent, 201)


class Respond(APIView):
    @extend_schema(request=CustomerEvent, responses={200: WorkflowRead, **ERRORS}, examples=[
        OpenApiExample("Confirm", value={"workflow_id": EXAMPLE_ID, "event_id": "confirm-1",
                                         "revision": 1, "response": "1"}, request_only=True),
        OpenApiExample("Accept offered slot", value={
            "workflow_id": EXAMPLE_ID, "event_id": "accept-1", "revision": 3, "accept": True,
            "decision_id": "41f50f70-cf00-4674-b1dd-5ea26ff7240c", "slot_id": 3,
        }, request_only=True),
        OpenApiExample("Ask about inspection", value={
            "workflow_id": EXAMPLE_ID, "event_id": "ask-1", "revision": 2,
            "response": EXAMPLE_QUESTION,
        }, request_only=True),
        OpenApiExample("Collect details", value=COLLECTING, response_only=True),
        OpenApiExample("Inspection answer", value={
            **COLLECTING, "revision": 3, "event_id": "ask-1", "nodes": ["rag"],
            "answer": EXAMPLE_ANSWER.text, "source_ids": EXAMPLE_ANSWER.source_ids,
            "message": EXAMPLE_ANSWER.text + " " + COLLECTING["message"],
        }, response_only=True),
    ])
    def post(self, request):
        """Send a reply or question at the latest revision. Use a new ID for each new event.

        Supported questions return answer and source_ids and resume the previous prompt.
        Insufficient evidence ends in human_review while preserving the reservation.
        """
        return submit(request, CustomerEvent, 200)


class Current(ReadView):
    @extend_schema(responses={200: WorkflowRead, 404: ERRORS[404]}, examples=[
        OpenApiExample("Latest checkpoint", value=COLLECTING, response_only=True),
    ])
    def get(self, request, workflow_id):
        """Read the latest saved pause or final decision without advancing the workflow."""
        return Response(WorkflowRead(service.current(workflow_id)).data)
