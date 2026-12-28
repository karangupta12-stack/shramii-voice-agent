"""One synchronous LangGraph invocation per customer turn."""
from dataclasses import dataclass
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from agents.calling import MENU
from calls import detail_service, scheduling, services
from calls.models import DetailSession
from calls.questions import record_question
from core.tracing import step
from rag.retrieval import answer


class State(TypedDict, total=False):
    workflow_id: str
    visit_id: int
    call_id: str
    revision: int
    event_id: str
    stage: Literal["start", "calling", "details", "offer", "finished", "human_review"]
    next_action: str
    message: str
    detail_revision: int | None
    decision_id: str
    action: str
    alternative_slots: list[dict]
    reason: str
    human_handoff: bool
    handoff_reason: str
    handoff_at: str
    error: str | None
    nodes: list[str]
    is_question: bool
    answer: str
    source_ids: list[str]


@dataclass
class Turn:
    """Transient inputs. Keep raw replies and ORM objects out of the checkpoint."""
    data: dict
    session: DetailSession | None = None
    prepared: tuple | None = None
    is_question: bool = False


def entry(state: State):
    if state["is_question"]:
        return "rag"
    if state["stage"] in {"start", "calling"}:
        return "calling"
    if state["stage"] == "offer":
        return "decision"
    return "details"


@step("Calling Agent")
def calling(state: State, runtime: Runtime[Turn]):
    if state["stage"] == "start":
        call = services.start(state["visit_id"], event_id=state["event_id"])
        return {"workflow_id": call["call_id"], "call_id": call["call_id"],
                "stage": "calling", "message": MENU, "next_action": call["next_action"]}

    data = runtime.context.data
    reply = services.respond(data["workflow_id"], state["event_id"], data.get("response"),
                             data.get("no_answer", False), managed=True)
    return {"message": reply["message"], "next_action": reply["next_action"]}


def after_call(state: State):
    if state["next_action"] == "await_response":
        return END
    if state["next_action"] == "collect_details":
        return "details"
    return "decision"


@step("Detail Collection Agent")
def details(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    if state["stage"] == "calling":
        result, status = detail_service.start(state["visit_id"], managed=True)
    else:
        result, status = detail_service.commit_turn(
            turn.session, state["event_id"], turn.data["response"], *turn.prepared,
        )
    if status == 503:
        return {"stage": "details", "error": result["error"], "next_action": "retry_detail",
                "detail_revision": result["revision"], "message": "Please retry this message."}
    return {"stage": "details", "detail_revision": result["revision"],
            "next_action": result["next_action"], "message": result["message"]}


def after_details(state: State):
    if state["next_action"] in {"collect_details", "clarify_intent", "retry_detail"}:
        return END
    return "decision"


@step("RAG retrieval", "retriever")
def rag(state: State, runtime: Runtime[Turn]):
    text = runtime.context.data["response"]
    return record_question(state, text, answer(text))


def after_question(state: State):
    return "decision" if state["next_action"] == "human_handoff" else END


@step("Decision Agent")
def decision(state: State, runtime: Runtime[Turn]):
    data = runtime.context.data
    request = {"visit_id": state["visit_id"], "workflow_id": state["workflow_id"]}
    if state["is_question"]:
        request.update(question_event_id=state["event_id"], source_ids=state["source_ids"])
    if "accept" in data:
        request.update(event_id=state["event_id"], decision_id=state["decision_id"], accept=data["accept"])
        if data["accept"]:
            request["slot_id"] = data["slot_id"]
    else:
        # The event ID itself is already used by the customer transcript.
        request["event_id"] = "decision:" + state["event_id"]
    result = scheduling.execute(request)
    reason = result["reason"]
    if result["action"] == "promote_waiting":
        # The replacement customer's name belongs only in the scheduling record.
        reason = "The freed slot was reserved for the earliest eligible waiting customer."
    return {
        "stage": "offer" if result["action"] == "offer_alternatives" else "finished",
        "message": reason, "next_action": result["next_action"],
        "action": result["action"], "decision_id": result["decision_id"],
        "reason": reason, "alternative_slots": result["alternative_slots"],
        "detail_revision": result["detail_revision"], "human_handoff": result["human_handoff"],
    }


@step("Human handoff")
def handoff(state: State):
    # The decision and its outbox record already exist in this transaction.
    result = scheduling.get_decision(state["visit_id"])
    return {"stage": "human_review", "handoff_reason": result["handoff_reason"],
            "handoff_at": result["timestamp"],
            "message": state.get("answer", "Your case is recorded for human review.")}


def build_graph():
    graph = StateGraph(State, context_schema=Turn)
    graph.add_node("calling", calling)
    graph.add_node("details", details)
    graph.add_node("rag", rag)
    graph.add_node("decision", decision)
    graph.add_node("handoff", handoff)
    graph.add_conditional_edges(START, entry, ["calling", "details", "rag", "decision"])
    graph.add_conditional_edges("rag", after_question, ["decision", END])
    graph.add_conditional_edges("calling", after_call, ["details", "decision", END])
    graph.add_conditional_edges("details", after_details, ["decision", END])
    graph.add_conditional_edges("decision", lambda state: "handoff" if state["human_handoff"] else END,
                                ["handoff", END])
    graph.add_edge("handoff", END)
    return graph.compile()


workflow = build_graph()
