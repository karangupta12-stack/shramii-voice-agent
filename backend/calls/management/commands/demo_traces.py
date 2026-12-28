"""Two private workflow traces using disposable databases and one real Groq request."""
import asyncio
from contextlib import contextmanager
from unittest.mock import patch
from uuid import UUID, uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.test import override_settings
from langchain_groq import ChatGroq
from langsmith.utils import LangSmithNotFoundError

from agents.extraction import ExtractionFailed
from bookings.models import Schedule, Visit
from bookings.services import seed_postgres
from calls.models import DetailSession, SchedulingDecision, TranscriptOutbox
from core.dates import tomorrow
from core.tracing import step, trace_client
from graph.service import submit
from mongodb.client import client as mongo_client


@contextmanager
def demo_databases():
    name = "test_shramii_" + uuid4().hex
    config = connection.settings_dict
    original = config["NAME"]
    # Docker Desktop can take longer than the normal three-second query limit
    # to create or drop a database. Restore both connection options on exit.
    with (
        override_settings(MONGO_DATABASE=name),
        patch.dict(config["TEST"], NAME=name),
        patch.dict(config["OPTIONS"], options="-c statement_timeout=30000"),
    ):
        try:
            connection.creation.create_test_db(verbosity=0, serialize=False)
            if config["NAME"] != name:
                raise CommandError("Could not isolate demo data.")
            seed_postgres(tomorrow())
            yield
        finally:
            if config["NAME"] == name and name != original:
                try:
                    connection.creation.destroy_test_db(original, verbosity=0)
                finally:
                    mongo_client().drop_database(name)


def reply(state, text):
    return submit({"workflow_id": UUID(state["workflow_id"]), "revision": state["revision"],
                   "event_id": uuid4().hex, "response": text})


def reservation(visit):
    return Schedule.objects.values_list("id", "slot_id", "technician_id", "scheduled_date").get(
        visit_id=visit, assignment_status="active",
    )


def demonstrate(visit, *, controlled=False):
    title = "Controlled model failure" if controlled else "Confirm and retain visit"
    before = reservation(visit)
    with step(title, workflow=True) as root:
        if root is None:
            raise CommandError("Could not start private tracing.")
        opened = submit({"visit_id": visit, "event_id": uuid4().hex})
        confirmed = reply(opened, "1")
        if confirmed["stage"] != "details":
            raise CommandError("Confirmation did not reach detail collection.")
        if controlled:
            # Inject only at the model boundary. The real retry and persistence code runs.
            with patch.object(ChatGroq, "_generate", side_effect=ExtractionFailed("controlled_failure")):
                result = reply(confirmed, "My fridge is leaking.")
            if (result["error"] != "controlled_failure" or result["next_action"] != "retry_detail"
                    or SchedulingDecision.objects.filter(outbox__visit_id=visit).exists()):
                raise CommandError("Controlled failure did not leave a clean retry.")
        else:
            faq = reply(confirmed, "What are your service hours?")
            result = reply(faq, "My fridge is leaking near Moonberry Park. Come 09:00-11:00.")
            details = DetailSession.objects.get(pk=result["workflow_id"]).details
            if (result["stage"] != "finished" or result.get("action") != "retain"
                    or "leak" not in (details["problem"] or "").lower()
                    or "Moonberry" not in (details["landmark"] or "")
                    or details["preferred_time"] != "09:00-11:00"):
                raise CommandError("Real extraction did not produce the expected retained visit.")
        if reservation(visit) != before or Visit.objects.get(pk=visit).booking_status != "confirmed":
            raise CommandError("Reservation check failed.")
        if TranscriptOutbox.objects.filter(visit_id=visit, sent_at=None).exists():
            raise CommandError("Demo transcript delivery is incomplete.")
    return root


def expected_steps(root):
    expected = {str(run.id): (run.name, run.error) for run in [root, *root.child_runs]}
    required = {"Calling Agent", "Detail Collection Agent", "Groq model invocation"}
    if root.name == "Controlled model failure":
        if root.error != "controlled_failure" or not any(child.error for child in root.child_runs):
            raise CommandError("Controlled failure was not captured.")
    else:
        required.update({"RAG retrieval", "Structured output validation", "Decision Agent"})
        if any(error for _, error in expected.values()):
            raise CommandError("Unexpected error in the successful workflow.")
    if not required.issubset({child.name for child in root.child_runs}):
        raise CommandError("Missing workflow steps.")
    return expected


async def verify(client, roots):
    """Check both stored trees, allowing for indexing delay. Never share them."""
    project = await client.aread_project(project_name=settings.LANGSMITH_PROJECT)
    links = []
    for root in roots:
        expected = expected_steps(root)
        trace_id = str(root.id)
        for delay in (0, 1, 2, 4, 8):
            await asyncio.sleep(delay)
            query = client.runs.query(
                project_ids=[str(project.id)], trace_id=trace_id,
                selects=["ID", "NAME", "END_TIME", "ERROR", "INPUTS", "OUTPUTS", "METADATA", "SHARE_URL"],
            )
            runs = [run async for run in query]
            actual = {run.id: (run.name, run.error) for run in runs if run.end_time}
            if actual == expected and all(not run.inputs and not run.outputs and not run.share_url for run in runs):
                saved = next(run for run in runs if run.id == trace_id)
                if all((saved.metadata or {}).get(k) == v for k, v in root.metadata.items()):
                    break
        else:
            raise CommandError("Could not verify all stored steps, metadata and errors.")
        link = await client.runs.get_url(trace_id, project_id=str(project.id), trace_id=trace_id)
        if not link.url or not link.url.startswith("https://") or trace_id not in link.url:
            raise CommandError("LangSmith did not return a private trace URL.")
        links.append(link.url)
    return links


class Command(BaseCommand):
    help = "Create and verify two private LangSmith traces in isolated fictional workflows."

    def handle(self, *args, **options):
        if not settings.LANGSMITH_TRACING or not settings.LANGSMITH_API_KEY:
            raise CommandError("Set LANGSMITH_TRACING=true and LANGSMITH_API_KEY in .env.langsmith.")
        if not settings.GROQ_API_KEY or not settings.GROQ_MODEL:
            raise CommandError("Configure the free Groq project in .env.groq.")
        try:
            client = trace_client(settings.LANGSMITH_API_KEY)
            # Fail before using Groq quota when access is denied.
            try:
                client.read_project(project_name=settings.LANGSMITH_PROJECT)
            except LangSmithNotFoundError:
                pass  # The first trace creates the project.
            except Exception:
                raise CommandError("LangSmith lookup failed. Check the key, region and workspace access.") from None
            with demo_databases():
                success = demonstrate(5)
                failure = demonstrate(2, controlled=True)
            self.stdout.write("Both reservations retained. Controlled failure ready for retry.")
            client.flush(timeout=10)
            roots = [success, failure]
            for root, url in zip(roots, asyncio.run(verify(client, roots))):
                self.stdout.write(f"Verified {root.name} {root.id} {url}")
        except CommandError:
            raise
        except Exception:
            raise CommandError("Demo incomplete. Check local databases and LangSmith project access.") from None
