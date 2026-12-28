import logging

from django.db import DatabaseError, transaction
from django.utils import timezone
from pymongo.errors import PyMongoError

from calls.models import TranscriptOutbox, WorkflowTurn
from .client import database


def enqueue(call, event_id, sender, message, event_type):
    return TranscriptOutbox.objects.create(
        visit_id=call.visit_id, call=call, event_id=event_id,
        sender=sender, message=message, event_type=event_type,
    )


def publish_after_commit(call_id):
    def publish():
        try:
            deliver(database().transcripts, call_id)
        except (DatabaseError, PyMongoError):
            logging.getLogger(__name__).warning("Transcript delivery pending for call %s", call_id)

    transaction.on_commit(publish)


def deliver(collection, call_id=None):
    """Upsert committed events without holding SQL locks during network I/O."""
    rows = TranscriptOutbox.objects.filter(sent_at=None)
    if call_id is not None:
        rows = rows.filter(call_id=call_id)
    pending = list(rows.order_by("id"))
    for row in pending:
        if row.event_type == "scheduling_decision":
            result = row.decision.result
            document = {**result, "source": "execution", "created_at": row.timestamp,
                        "timestamp": row.timestamp}
            collection.database.decision_logs.update_one(
                {"_id": result["decision_id"]}, {"$setOnInsert": document}, upsert=True,
            )
            continue
        document = {
            "source": "execution", "visit_id": row.visit_id, "call_id": str(row.call_id),
            "event_id": row.event_id, "sequence": row.id, "sender": row.sender,
            "message": row.message, "timestamp": row.timestamp, "event_type": row.event_type,
        }
        if row.event_type == "faq_answer":
            # Replay the committed evidence even if the catalogue has since changed.
            question_id = row.event_id.removeprefix("reply:")
            state = WorkflowTurn.objects.get(pk=question_id, call_id=row.call_id).state
            document.update(question_event_id=question_id, answer=state["answer"],
                            source_ids=state["source_ids"], handoff_reason=state.get("handoff_reason"))
        collection.update_one({"_id": row.event_id}, {"$setOnInsert": document}, upsert=True)
        if row.event_type == "detail_reply":
            # Both writes must be acknowledged before marking the reply delivered.
            turn = row.detail_turn
            snapshot = {
                "source": "execution", "visit_id": row.visit_id, "call_id": str(row.call_id),
                "event_id": turn.event_id, "sequence": row.id, "created_at": row.timestamp,
                "state": turn.result["state"], "next_action": turn.result["next_action"],
                "details": turn.result["details"],
            }
            collection.database.extracted_details.update_one(
                {"_id": turn.event_id}, {"$setOnInsert": snapshot}, upsert=True,
            )
    # Concurrent deliveries can repeat an upsert. Only acknowledge this batch.
    return rows.filter(pk__in=[row.pk for row in pending]).update(sent_at=timezone.now())
