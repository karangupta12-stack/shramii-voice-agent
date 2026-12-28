"""Pure text decisions. No database, HTTP or model calls."""
from dataclasses import dataclass

MENU = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
ACTIONS = {"1": "confirm", "2": "cancel", "3": "reschedule"}
OPT_OUT = {
    "do not call me again", "stop calling me", "don't call me",
    "don't call me again", "do not call me", "mujhe dobara call mat karna",
    "dobara phone mat karna",
}


def is_opt_out(text: str) -> bool:
    normalized = " ".join(text.casefold().replace("\u2019", "'").split())
    return normalized.rstrip(".!? ").strip() in OPT_OUT


def greeting(name, appliance, day, start, end):
    return (
        f"Hello {name}, this is Shramii about your {appliance} repair on "
        f"{day:%d %B %Y} from {start:%H:%M} to {end:%H:%M} IST. {MENU}"
    )


@dataclass(frozen=True)
class Decision:
    response_type: str
    state: str
    next_action: str
    message: str
    reason: str | None = None


def decide(response: str | None, invalid_attempts: int, limit: int, *, opted_out=False) -> Decision:
    # The API allows None only for an explicit no-answer event.
    if response is None:
        return Decision("no_answer", "no_answer", "retry_later",
                        "No answer. Your original appointment is unchanged.")
    if opted_out or is_opt_out(response):
        return Decision("opt_out", "opted_out", "end_call",
                        "We will stop calling you. Your appointment is unchanged.",
                        "Customer explicitly requested no further calls.")
    key = response.strip()
    if key == "1":
        return Decision("confirmed", "confirmed", "collect_details",
                        "Thank you. Your visit is confirmed for tomorrow.")
    if key == "2":
        return Decision("cancelled", "cancelled", "fill_waiting_list",
                        "Your repair visit has been cancelled.")
    if key == "3":
        return Decision("reschedule", "reschedule_requested", "collect_details",
                        "We will hold your current slot. What new time would you prefer?")
    if invalid_attempts + 1 >= limit:
        return Decision("invalid", "human_handoff", "human_handoff",
                        "Your appointment is unchanged. A team member needs to review this call.",
                        f"Invalid keypad attempt limit reached ({limit}).")
    return Decision("invalid", "awaiting_response", "await_response",
                    f"That choice was not recognized. {MENU}")
