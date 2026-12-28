"""Explicit LangSmith runs. Never pass graph state, prompts or exceptions to the SDK."""
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from uuid import UUID

from django.conf import settings
from langsmith import Client
from langsmith.run_trees import RunTree

logger = logging.getLogger(__name__)
_active = ContextVar("workflow_run", default=None)
ERRORS = {"invalid_model_output", "model_not_configured", "model_access_denied",
          "rate_limited", "extraction_unavailable", "controlled_failure"}
ACTIONS = {"retain", "reschedule", "offer_alternatives", "human_handoff", "opt_out",
           "retry_call", "promote_waiting", "leave_released"}


@lru_cache(maxsize=1)
def trace_client(key):
    regions = ("", "eu.", "apac.", "aws.", "azure.")
    if settings.LANGSMITH_ENDPOINT not in {f"https://{region}api.smith.langchain.com" for region in regions}:
        raise ValueError("Unknown LangSmith cloud region.")
    return Client(api_url=settings.LANGSMITH_ENDPOINT, api_key=key.get_secret_value(),
                  omit_traced_runtime_info=True, hide_inputs=True, timeout_ms=5000,
                  tracing_error_callback=lambda _: logger.warning("LangSmith upload failed."))


@contextmanager
def step(name, run_type="chain", *, workflow=False):
    """Group demo turns under one root. Outside a workflow, don't create orphan steps."""
    parent = _active.get()
    if workflow and parent is not None:
        yield parent
        return
    if not parent and (not workflow or not settings.LANGSMITH_TRACING or not settings.LANGSMITH_API_KEY):
        yield None
        return
    try:
        if parent:
            run = parent.create_child(name, run_type=run_type)
        else:
            run = RunTree(name=name, project_name=settings.LANGSMITH_PROJECT,
                          client=trace_client(settings.LANGSMITH_API_KEY), inputs={})
    except Exception:
        logger.warning("LangSmith run could not start.")
        yield None
        return

    token = _active.set(run)
    error = None
    try:
        yield run
    except Exception:
        error = "processing_error"
        raise
    finally:
        _active.reset(token)
        try:
            run.end(error=error)
            if not parent:
                # Queue the entire tree only after SQL commit or rollback.
                run.post(exclude_child_runs=False)
        except Exception:
            logger.warning("LangSmith run could not be recorded.")


def record_result(run, result):
    if run is None:
        return
    try:
        metadata = {"workflow_id": str(UUID(result["workflow_id"])), "visit_id": int(result["visit_id"])}
        if result["stage"] in {"calling", "details", "offer", "finished", "human_review"}:
            metadata["stage"] = result["stage"]
        if result.get("action") in ACTIONS:
            metadata["action"] = result["action"]
        if result.get("error"):
            code = result["error"]
            run.error = metadata["error_category"] = code if code in ERRORS else "processing_error"
        run.add_metadata(metadata)
    except Exception:
        logger.warning("LangSmith metadata could not be recorded.")
