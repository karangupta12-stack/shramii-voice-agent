"""Apply a workflow question inside the same transaction as its checkpoint."""
from django.utils import timezone

from agents.calling import MENU
from agents.extraction import RepairDetails
from core.errors import Conflict
from mongodb.transcripts import enqueue, publish_after_commit
from . import detail_service, services
from .models import CallSession


def record_question(state, text, answer):
    call = CallSession.objects.select_for_update().get(pk=state["call_id"])
    session = None
    if state["stage"] != "calling":
        session = detail_service.current_session(call.pk, lock=True)
        if session.revision != state["detail_revision"] or session.state in detail_service.TERMINAL:
            raise Conflict("The detail conversation changed. Read the workflow again.")

    visit, customer = services.locked_booking(call.visit_id)
    if session:
        detail_service.reservation_for(visit, customer)
    else:
        services.eligible_reservation(visit, customer)

    result = {"answer": answer.text, "source_ids": answer.source_ids, "message": answer.text}
    if answer.reason:
        result["next_action"] = "human_handoff"
        if session:
            details = RepairDetails.model_validate(session.details)
            session.state, session.next_action, session.message = detail_service.handoff(details, answer.reason)
            session.details = details.model_dump()
            session.revision += 1
            session.save()
            result["detail_revision"] = session.revision
        else:
            call.state = call.next_action = "human_handoff"
            call.human_handoff = True
            call.reason = answer.reason
            call.ended_at = timezone.now()
            call.save()
    else:
        # Keep the prompt in its original session. Repeated questions must not stack answers.
        if state["stage"] == "offer":
            prompt = state["reason"]
        elif session:
            prompt = session.message
            result["next_action"] = session.next_action
        else:
            prompt = MENU
        result["message"] += " " + prompt

    event_id = state["event_id"]
    enqueue(call, event_id, "customer", text, "faq_question")
    enqueue(call, f"reply:{event_id}", "agent", result["message"], "faq_answer")
    publish_after_commit(call.pk)
    return result
