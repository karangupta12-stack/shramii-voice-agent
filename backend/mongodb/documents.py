from datetime import datetime, timezone

from pymongo.database import Database

from .schemas import DecisionLog, ExtractedDetails, Transcript


def prepare_collections(db: Database):
    # Creating each index also creates the collection if it is missing.
    for name in ("transcripts", "extracted_details", "decision_logs"):
        db[name].create_index("visit_id")
    db.decision_logs.create_index([("human_handoff", 1), ("visit_id", 1)])


def seed_examples(demo_db: Database, visit_id: int):
    if not demo_db.name.endswith("_demo"):
        raise ValueError("Examples require a dedicated demo database")

    common = dict(visit_id=visit_id, source="demo", created_at=datetime.now(timezone.utc))
    examples = {
        "transcripts": Transcript(
            **common, speaker="customer",
            text="My AC is not cooling. Can someone call me about the warranty?",
        ),
        "extracted_details": ExtractedDetails(
            **common, appliance_type="AC", issue="Not cooling", needs_clarification=True,
        ),
        "decision_logs": DecisionLog(
            **common, human_handoff=True, reason="Customer requested a warranty callback.",
        ),
    }
    for name, example in examples.items():
        demo_db[name].update_one(
            {"_id": f"demo-visit-{visit_id}"},
            {"$setOnInsert": example.model_dump()},
            upsert=True,
        )
