"""Opt-in Groq check using only fictional strings, with no booking reads or writes."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from agents.details import WELCOME, merge
from agents.extraction import ExtractionFailed, RepairDetails, extract


EXAMPLES = [
    ("English", "My fridge is leaking near Moonberry Park. Come 14:00-16:00.", "leak", "Moonberry"),
    ("Hindi", "फ्रिज से पानी टपक रहा है। घर चाँदबाग के पास है। दोपहर २ से ४ बजे आएँ।", "टपक", "चाँदबाग"),
    ("Hinglish", "Mera fridge leak kar raha hai. Moonberry Park ke paas. Dopahar 2 se 4 baje aana.",
     "leak", "Moonberry"),
]


class Command(BaseCommand):
    help = "Check English, Hindi and Hinglish extraction using three fictional Groq requests."

    def add_arguments(self, parser):
        parser.add_argument("--check-missing", action="store_true",
                            help="Add one incomplete message and check that missing details stay empty.")

    def handle(self, *args, **options):
        if not settings.GROQ_MODEL or not settings.GROQ_API_KEY:
            raise CommandError("Set GROQ_MODEL and GROQ_API_KEY for a Free Plan project in .env.groq.")
        windows = ["09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"]
        failed = []
        examples = list(EXAMPLES)
        if options["check_missing"]:
            examples.append(("Missing information", "My fridge is leaking.", "leak", None))
        for language, text, fault, landmark in examples:
            details = RepairDetails(appliance_type="Refrigerator")
            try:
                answer = extract(text, details, WELCOME, windows, settings.GROQ_MODEL, settings.GROQ_API_KEY)
            except ExtractionFailed as exc:
                raise CommandError(f"{language} extraction stopped: {exc}") from None
            merge(details, answer, text, windows)
            if landmark is None:
                expected = (answer.landmark is None and answer.preferred_time is None
                            and answer.time_quote is None and details.missing_fields == ["landmark", "preferred_time"])
            else:
                expected = (details.language == language and details.preferred_time == "14:00-16:00"
                            and landmark in (details.landmark or ""))
            if (not expected or fault not in (details.problem or "").casefold() or details.unclear_fields
                    or answer.intent or answer.review_reason or details.urgency == "high"):
                failed.append(language)
            else:
                self.stdout.write(f"{language} passed")
        if failed:
            raise CommandError("Unexpected extracted details for " + ", ".join(failed))
