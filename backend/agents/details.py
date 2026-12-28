"""Conservative checks and follow-up questions, independent of Django."""
import re

from .calling import is_opt_out
from .extraction import Extraction, RepairDetails

WELCOME = "What is wrong with the appliance, what landmark is nearby, and which time window do you prefer?"
CHANGE = "Your reservation is held. Do you want to cancel or reschedule? Reply cancel or reschedule."
URGENT = "Burning smell reported. Urgent human review required."
BURNING = re.compile(
    r"burning[- ](?:smell|odou?r)|smell(?:s)? (?:of |like )?(?:something )?burn(?:ing|t)"
    r"|(?:jalne|jalna|jala hua).*(?:badbu|badboo|smell|gandh)|जलने.*(?:बू|गंध|बदबू)", re.I,
)
ABSENT = re.compile(
    r"(?:not|won't|can't|cannot|n't) (?:be |stay )?(?:at )?home"
    r"|ghar (?:par |pe )?nahi|घर (?:पर )?नहीं", re.I,
)
VAGUE = re.compile(r"after lunch|sometime|maybe|around|kabhi bhi|शायद|कभी भी", re.I)
CHOICES = {
    "cancelled": {"cancel", "cancel it", "cancel my appointment", "cancel the visit",
                  "cancel my visit", "cancel kar do", "रद्द करें", "कैंसल कर दो"},
    "reschedule_requested": {"reschedule", "reschedule it", "reschedule my appointment",
                             "reschedule my visit", "reschedule kar do", "समय बदलें", "समय बदल दो"},
}


def direct_intent(text, choosing):
    phrase = " ".join(text.casefold().replace("’", "'").split()).strip(" .!?।")
    # A separate opt-out clause takes priority even when the message also asks a question.
    clauses = re.split(r"[.!?।,;]+|\s+(?:and|और|aur)\s+", phrase)
    hindi_opt_out = {"मुझे दोबारा कॉल मत करना", "कॉल मत करना", "फोन मत करना"}
    if any(is_opt_out(part) or part.strip() in hindi_opt_out for part in clauses):
        return "opt_out"
    if BURNING.search(phrase):
        return "urgent"
    if phrase in {"human", "talk to a person", "agent se baat karni hai", "इंसान से बात करनी है"}:
        return "human_review"
    choice = phrase.removeprefix("i want to ").removeprefix("please ").removesuffix(" please").strip(", ")
    for action, phrases in CHOICES.items():
        if choice in phrases:
            return action
    if choosing or ABSENT.search(phrase):
        return "unavailable"
    return None


def quoted(value, text):
    return bool(value and value.strip() and value.casefold() in text.casefold())


def clear_window(update, text, windows):
    quote = update.time_quote
    if update.preferred_time not in windows or not quoted(quote, text) or VAGUE.search(quote):
        return False
    # Require evidence of both endpoints, even if the model selected a valid slot.
    hours = [int(number) for number in re.findall(r"(?<![:\d])\d{1,2}(?!\d)", quote)]
    expected = [int(t[:2]) for t in update.preferred_time.split("-")]
    if len(hours) != 2 or any(h not in (e, e - 12) for h, e in zip(hours, expected)):
        return False
    if re.search(r":(?!00)\d{2}", quote):
        return False
    morning = re.search(r"(?<![a-z])a\.?m\b|सुबह|subah|morning", text, re.I)
    afternoon = re.search(r"(?<![a-z])p\.?m\b|दोपहर|dopahar|afternoon", text, re.I)
    if morning and expected[0] >= 12 or afternoon and expected[1] <= 11:
        return False
    return hours == expected or bool(afternoon)


def merge(details: RepairDetails, update: Extraction, text, windows):
    """Only replace fields supported by this turn. Uncertain corrections need clarification."""
    unclear = set(details.unclear_fields)
    for key in ("appliance_type", "problem", "landmark"):
        value = getattr(update, key)
        if quoted(value, text):
            setattr(details, key, value)
            unclear.discard(key)
    if update.language:
        details.language = update.language
    if update.urgency:
        details.urgency = update.urgency
    if update.preferred_time or update.time_quote or VAGUE.search(text):
        if clear_window(update, text, windows) and not VAGUE.search(text):
            details.preferred_time = update.preferred_time
            unclear.discard("preferred_time")
        else:
            unclear.add("preferred_time")
    unclear.update(update.unclear_fields)
    details.unclear_fields = sorted(unclear)


def question(details, windows):
    pending = details.unclear_fields or details.missing_fields
    if not pending:
        return None
    return {
        "problem": "What problem are you seeing with the appliance?",
        "landmark": "Which landmark is near your address?",
        "preferred_time": "Which time window do you prefer? " + ", ".join(windows) + " IST.",
    }[pending[0]]
