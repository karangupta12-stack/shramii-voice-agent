from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, PositiveInt


class VisitDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visit_id: PositiveInt
    source: Literal["demo", "execution"]
    created_at: AwareDatetime


class Transcript(VisitDocument):
    speaker: Literal["customer", "agent"]
    text: str


class ExtractedDetails(VisitDocument):
    appliance_type: str
    issue: str
    needs_clarification: bool


class DecisionLog(VisitDocument):
    human_handoff: bool
    reason: str
