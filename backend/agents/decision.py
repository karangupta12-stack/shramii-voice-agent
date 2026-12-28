"""Deterministic scheduling policy. Inputs are snapshots, never ORM objects."""
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, Field


class Window(BaseModel):
    slot_id: int
    time: str


@dataclass(frozen=True)
class Booking:
    visit_id: int
    call_id: UUID
    intent: str
    technician_id: int | None
    slot_id: int | None
    preferred_time: str | None = None
    review_reason: str | None = None
    do_not_call: bool = False


@dataclass(frozen=True)
class Availability:
    windows: list[Window]
    free: dict[int, list[int]]
    active_technicians: list[int]
    waiting_customer: str | None = None


class Decision(BaseModel):
    visit_id: int
    call_id: UUID
    workflow_state: str
    action: str
    status: str
    reason: str
    next_action: str
    human_handoff: bool = False
    handoff_reason: str | None = None
    requested_slot: Window | None = None
    technician_id: int | None = None
    alternative_slots: list[Window] = Field(default_factory=list)


def decide(booking: Booking, availability: Availability) -> Decision:
    """Evaluate an already validated workflow against current capacity."""
    requested = next((s for s in availability.windows if s.time == booking.preferred_time), None)

    def result(action, status, reason, next_action, technician=None, alternatives=None):
        reason = " ".join(reason.split())
        return Decision(
            visit_id=booking.visit_id, call_id=booking.call_id, workflow_state=booking.intent,
            action=action, status=status,
            reason=reason, next_action=next_action, human_handoff=action == "human_handoff",
            handoff_reason=reason if action == "human_handoff" else None,
            requested_slot=requested, technician_id=technician, alternative_slots=alternatives or [],
        )

    def review(reason):
        return result("human_handoff", "manual_review", reason, "human_handoff", booking.technician_id)

    if booking.intent == "cancelled":
        if not booking.slot_id:
            return review("The released reservation could not be identified.")
        if booking.technician_id not in availability.active_technicians:
            return review("The released technician is no longer active.")
        if booking.technician_id not in availability.free[booking.slot_id]:
            return result("leave_released", "closed", "The released slot was already reassigned.", "end_call")
        if not availability.waiting_customer:
            return result("leave_released", "available", "No eligible waiting customer matched the freed slot.",
                          "end_call")
        return result("promote_waiting", "pending_confirmation",
                      f"{availability.waiting_customer} is the earliest eligible waiting customer for the freed slot.",
                      "await_confirmation", booking.technician_id)

    current = booking.technician_id
    if booking.review_reason:
        return review(booking.review_reason)
    if booking.do_not_call or booking.intent == "opted_out":
        return result("opt_out", "closed", "Customer opted out of calls. Appointment unchanged.",
                      "end_call", current)
    if booking.intent == "no_answer":
        return result("retry_call", "pending", "No answer. Preserve the reservation for a later attempt.",
                      "retry_later", current)
    if booking.intent == "rejected":
        return review("The customer rejected the available alternatives.")
    if current not in availability.active_technicians or not booking.slot_id:
        return review("No valid active technician reservation could be verified.")
    if not requested:
        return review("The requested time does not match a configured service window.")
    if requested.slot_id == booking.slot_id:
        return result("retain", "confirmed", "The customer confirmed the reserved time. Technician retained.",
                      "scheduled", current)

    candidates = availability.free[requested.slot_id]
    if candidates:
        technician = current if current in candidates else min(candidates)
        return result("reschedule", "confirmed",
                      "The explicitly requested window is available. Original assignment released.",
                      "scheduled", technician)

    alternatives = [
        slot for slot in availability.windows
        if slot.slot_id != booking.slot_id and availability.free[slot.slot_id]
    ]
    if alternatives:
        return result("offer_alternatives", "awaiting_choice",
                      "Requested window is full. Choose an available alternative or reject the offer.",
                      "choose_alternative", current, alternatives)
    return review("Requested window is full and no other replacement window is available.")
