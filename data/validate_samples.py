"""Offline checks for the ten fictional input/output pairs. Run from the project root."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from agents.details import direct_intent, merge
from agents.extraction import Extraction, RepairDetails

WINDOWS = ["09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"]


def validate():
    lines = Path(__file__).with_name("training_samples.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 10
    seen = set()
    for number, line in enumerate(lines, 1):
        row = json.loads(line)
        assert set(row) == {"input", "output"}, number
        text = row["input"]
        assert isinstance(text, str) and text.strip() and text not in seen, number
        seen.add(text)
        update = Extraction.model_validate_json(json.dumps(row["output"]))
        for quote in (update.appliance_type, update.problem, update.landmark, update.time_quote):
            assert quote is None or quote in text, number
        details = RepairDetails()
        merge(details, update, text, WINDOWS)
        for field in ("appliance_type", "problem", "landmark", "preferred_time",
                      "unclear_fields", "language", "urgency"):
            assert getattr(details, field) == getattr(update, field), (number, field)
        if direct_intent(text, False) == "urgent":
            assert update.urgency == "high" and update.review_reason, number
    print("10/10 distinct samples passed JSON, Extraction, quote and detail merge checks.")


if __name__ == "__main__":
    validate()
