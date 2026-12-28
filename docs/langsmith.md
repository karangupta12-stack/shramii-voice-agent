# LangSmith tracing

Tracing is optional and off by default. [The tracing module](../backend/core/tracing.py) records named workflow steps, timings, outcome metadata and safe error categories. It excludes raw prompts, replies, database records and provider exceptions. Traces have no role in allocating appointments.

## Verified private traces

| Root | Trace ID | Observed outcome |
| --- | --- | --- |
| Confirm and retain visit | `01a2b918-bc0e-7d3f-b8f7-0af2387cd74d` | 9 runs. FAQ, live extraction, validation and retention succeeded. |
| Controlled model failure | `01a2b918-c6c4-7e43-bd3b-3da68f3ad32f` | 6 runs. Injected `controlled_failure` at the model boundary. Visit 2 stayed confirmed with its original reservation, `retry_detail` and no scheduling decision. |

In the authorized project, search for the root name and match the ID. Include the original run date in the date range. Both trees were read back with empty inputs and outputs and no public share URLs. An ID alone does not grant access. Share only individually approved traces after checking each child and its metadata.

The failure was deliberately injected at the model boundary in the [demo command](../backend/calls/management/commands/demo_traces.py). The real workflow persisted a retryable result without creating a scheduling decision. A human handoff, by contrast, can be a successful business outcome.

## Private setup

Complete the [local setup](../README.md#install-on-a-new-machine) and [configure Groq](../README.md#configure-groq) before running the optional live demo. Use fictional data, a free workspace and available quota. Keep billing disabled. Create `.env.langsmith` in the project root and fill the key in a local editor.

```dotenv
LANGSMITH_TRACING=false
LANGSMITH_PROJECT=shramii-voice-agent
LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com
LANGSMITH_API_KEY=
```

Use the API endpoint for the workspace region. The example matches the verified AWS workspace. If access fails, check region, project, workspace and key permissions. Keep credentials out of command history and screenshots. Restart Django after configuration changes.

## Generate a separate pair of traces

This command uses disposable databases, makes one real model request and writes new private traces. It verifies stored steps before printing private links. It does not grant reviewer access. Use the existing IDs above when reviewing the original two runs.

```powershell
docker compose up -d --wait --wait-timeout 120
$previous = $env:LANGSMITH_TRACING
try {
    $env:LANGSMITH_TRACING = "true"
    .\.venv-django\Scripts\python.exe backend\manage.py demo_traces
} finally {
    $env:LANGSMITH_TRACING = $previous
}
```

Trace export may fail after a booking commits. Read the workflow checkpoint before retrying a customer event. The [automated tracing tests](../backend/tests/test_tracing.py) run without provider access.
