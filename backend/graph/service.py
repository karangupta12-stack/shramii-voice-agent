"""Persist each graph pause in the same transaction as its business effects."""
import hashlib
import json

from django.db import IntegrityError, transaction

from agents.details import direct_intent
from calls import detail_service, scheduling
from calls.models import CallSession, TranscriptOutbox, WorkflowTurn
from core.errors import Conflict, Missing
from core.tracing import record_result, step
from mongodb.transcripts import publish_after_commit
from rag.retrieval import is_question
from .workflow import Turn, workflow


def current(workflow_id):
    row = WorkflowTurn.objects.filter(call_id=workflow_id).order_by("-revision").first()
    if row is None:
        raise Missing("Workflow not found.")
    return row.state


def fingerprint(data):
    # Compare exact retries without making another copy of the customer's text.
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def previous(data):
    row = WorkflowTurn.objects.filter(pk=data["event_id"]).first()
    if row and row.fingerprint != fingerprint(data):
        raise Conflict("Event ID already used by a different request.")
    return row


def validate_turn(state, data, retry):
    if retry:
        if state["event_id"] != data["event_id"]:
            raise Conflict("The failed attempt has already been superseded.")
    elif data["revision"] != state["revision"]:
        raise Conflict("Stale revision. Read the workflow before replying.")
    stage = state["stage"]
    if stage in {"finished", "human_review"}:
        raise Conflict("This workflow has ended.")
    if stage == "calling":
        if "accept" in data or len(data.get("response", "")) > 500:
            raise Conflict("Send a keypad response or no_answer=true.")
    elif stage == "offer" and "accept" in data:
        if str(data["decision_id"]) != state["decision_id"]:
            raise Conflict("This offer is no longer current.")
    elif "response" not in data:
        raise Conflict("This stage expects a text response.")
    elif stage == "offer" and not direct_intent(data["response"], False) and not is_question(data["response"]):
        raise Conflict("Accept or reject the offer using its decision ID.")


def prepare(data, state, prior):
    """Extract outside the transaction. The write will recheck both revisions."""
    turn = Turn(data)
    if state:
        validate_turn(state, data, prior)
        text = data.get("response", "")
        # Safety, opt-out and explicit booking choices take priority over questions.
        if is_question(text) and not direct_intent(text, False):
            turn.is_question = True
        elif state["stage"] in {"details", "offer"} and text:
            turn.session = detail_service.current_session(data["workflow_id"])
            turn.prepared = detail_service.prepare_response(turn.session, data["response"])
    return turn


def run_graph(state, turn):
    # Stream the actual executed nodes for the local demo and troubleshooting.
    nodes = []
    for mode, value in workflow.stream(state, context=turn, stream_mode=["updates", "values"]):
        if mode == "updates":
            nodes.extend(value)
        else:
            state = value
    state.pop("is_question", None)
    return {**state, "nodes": nodes}


@transaction.atomic
def commit(turn):
    data = turn.data
    # Match the scheduler's lock order, including for turns that might cancel.
    scheduling.lock_technicians()
    if "workflow_id" in data:
        CallSession.objects.select_for_update(no_key=True).get(pk=data["workflow_id"])
    prior = previous(data)
    if prior and not prior.state.get("error"):
        publish_after_commit(prior.call_id)
        return prior.state

    if not prior and TranscriptOutbox.objects.filter(event_id=data["event_id"]).exists():
        raise Conflict("Event ID already used by a different request.")
    if "workflow_id" in data:
        state = current(data["workflow_id"])
        validate_turn(state, data, prior)
        if turn.session and turn.session.revision != state["detail_revision"]:
            raise Conflict("Details changed during extraction. Read the workflow again.")
        if turn.session:
            state["stage"] = "details"
        # A new turn replaces any old offer or recoverable failure.
        if state["stage"] != "offer":
            for field in ("action", "decision_id", "alternative_slots", "reason"):
                state.pop(field, None)
    else:
        state = {"visit_id": data["visit_id"], "stage": "start", "revision": 0, "human_handoff": False}

    state.pop("answer", None)
    state.pop("source_ids", None)
    state.update(event_id=data["event_id"], error=None, revision=state["revision"] + 1,
                 is_question=turn.is_question)
    result = run_graph(state, turn)
    if prior:
        if result["error"] and result["detail_revision"] == prior.state["detail_revision"]:
            return prior.state
        prior.state = result
        prior.revision = result["revision"]
        prior.save(update_fields=["state", "revision"])
    else:
        WorkflowTurn.objects.create(event_id=data["event_id"], call_id=result["workflow_id"],
                                    revision=result["revision"], fingerprint=fingerprint(data), state=result)
    return result


def submit(data):
    state = current(data["workflow_id"]) if "workflow_id" in data else None
    prior = previous(data)
    if prior and not prior.state.get("error"):
        publish_after_commit(prior.call_id)
        return prior.state
    with step("Shramii workflow turn", workflow=True) as run:
        prepared = prepare(data, state, prior)
        try:
            result = commit(prepared)
        except IntegrityError as exc:
            if exc.__cause__.sqlstate == "23505":
                raise Conflict("Concurrent workflow change. Read the latest state before retrying.") from exc
            raise
        record_result(run, result)
        return result
