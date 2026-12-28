# Shramii Voice AI Agent

A repair team has ten visits tomorrow, three technicians and four customers waiting. A technician can lose a trip if nobody is home. This local text simulator asks customers to confirm, cancel or change their visit, then updates the schedule or flags the conversation for a person.

[Workflow diagram](docs/workflow.svg) · [Mermaid source](docs/workflow.mmd) · [Integration design](docs/integration-design.pdf) · [Eight scenarios and query results](docs/acceptance-results.pdf)

## How it works

1. The **Calling Agent** presents a keypad menu. It saves wrong keys and missed calls, respects opt-outs and sends confirmations and change requests to detail collection.
2. The **Detail Collection Agent** uses LangChain and Groq to extract the problem, landmark and time window in English, Hindi or Hinglish. Pydantic validates the JSON. The agent checks evidence in the message and asks about missing or ambiguous fields.
3. The **Decision Agent** checks availability, retains or moves a reservation, offers alternatives or fills a cancellation from the waiting list. Urgent or persistently unclear cases go to human review with a reason.

[LangGraph](backend/graph/workflow.py) routes one turn at a time and resumes from a saved revision. [FAQ and price retrieval](backend/rag/retrieval.py) searches [six fictional entries](data/mock_knowledge.json). A known question returns its source and resumes the prompt. An unknown repair total triggers review. The ₹350 AC inspection fee only covers inspection.

**PostgreSQL** owns customers, visits, calls, waiting order and assignments. The workflow checkpoint and outbox commit alongside scheduling changes. Partial unique indexes prevent two active bookings for a technician/date/slot or for a visit. **MongoDB** stores flexible transcript, extracted detail and decision documents for review. After commit, event-keyed upserts allow safe replay without booking a second time. See the [database design](docs/database-design.md) and [query examples](docs/database-design.md#run-the-queries).

| Location | Contents |
| --- | --- |
| `backend/config`, `bookings`, `calls` | Django 5.2, DRF, PostgreSQL models, migrations and transactional services |
| `backend/agents`, `graph`, `rag` | Agent policies, LangChain, LangGraph and retrieval |
| `backend/core`, `mongodb`, `tests` | Private tracing, MongoDB delivery and pytest integration coverage |
| `frontend/src`, `frontend/tests` | React, Vite, Tailwind, TanStack Query and Playwright |
| `data`, `docs` | Mock catalogue, training samples, evidence, diagrams and submission PDFs |

## Install on a new machine

Use Windows PowerShell from the checkout root, Python 3.12, Node.js 24, Git and Docker Desktop with Linux containers. Chrome is needed for browser tests. Existing installations with matching private files and databases can skip to [startup](#run-the-dashboard).

```powershell
if (!(Test-Path .venv-django)) { py -3.12 -m venv .venv-django }
$py = ".\.venv-django\Scripts\python.exe"
& $py -m pip install -r backend\requirements.txt
& $py -m pip check
npm.cmd --prefix frontend ci
```

**New volumes only.** Generate private local credentials from [.env.example](.env.example). Existing volumes need the original passwords. Restore their matching `.env` instead. Keep secrets out of screenshots, commits and chat.

```powershell
if (!(Test-Path .env)) {
    & $py -c "from pathlib import Path; from secrets import token_hex; s=Path('.env.example').read_text(); Path('.env').open('x',encoding='ascii').write(s.replace('replace_postgres_password',token_hex(24)).replace('replace_mongo_password',token_hex(24)).replace('replace_django_secret',token_hex(64)))"
}
if (Test-Path .git) { git check-ignore .env .env.django .env.groq .env.langsmith }
docker compose config --quiet
```

`.env` sets PostgreSQL and MongoDB names and credentials, `DJANGO_SECRET_KEY` and `CALL_RETRY_LIMIT` (default 3). Older installations can keep the Django key in `.env.django`. Shell variables override files. Restart Django after changes.

### Configure Groq

For live details, create `.env.groq` locally with `GROQ_API_KEY` and `GROQ_MODEL`. Choose a multilingual model enabled for your free project with [JSON Schema support](https://console.groq.com/docs/structured-outputs) and [available quota](https://console.groq.com/settings/limits). The verified model was `openai/gpt-oss-20b`. There is no default. Leave billing disabled. Ordinary detail replies send fictional text and context to Groq. Missing access or invalid output can return 503. Correct the cause and retry the same message.

[LangSmith setup and verified trace IDs](docs/langsmith.md#verified-private-traces) cover a successful call and an injected failure. Tracing defaults off. Only configure `.env.langsmith` for optional private tracing.

### Choose the database setup

The dashboard launcher creates, migrates and seeds separate named demo databases. Use a fresh name for a new run. Reuse a name to resume. To work directly on an **empty development database** instead, start Compose, run `& $py backend\manage.py migrate --noinput`, optionally `& $py backend\manage.py seed_data`, then `& $py backend\manage.py runserver 127.0.0.1:8000`. For existing data, read [migration safeguards](docs/database-design.md#migrations-and-recovery) first.

## Run the dashboard

Window 1 starts PostgreSQL, MongoDB and the isolated Django demo.

```powershell
docker compose up -d --wait --wait-timeout 120
$py = ".\.venv-django\Scripts\python.exe"
& $py backend\manage.py check
& $py backend\demo_server.py dashboard
```

Window 2 starts React. Open [the dashboard](http://127.0.0.1:5173). Vite proxies `/api` to port 8000. Check [database health](http://127.0.0.1:8000/health/db) or [Swagger](http://127.0.0.1:8000/docs).

```powershell
Set-Location frontend
npm.cmd run dev -- --port 5173 --strictPort
```

### Demonstrate the eight cases

Use a fresh demo. Select each visit under **Call simulator** and press
**Start call**. Scenario buttons submit a single fictional input each.
The displayed responses and decisions come from the workflow.

| Case | Visit | Actions |
| --- | --- | --- |
| 1. Invalid key | #3 Neha | Press 7 and inspect the next prompt. |
| 2. No answer | #3 Neha | Continue the same call with No answer. |
| 3. Cannot be home | #6 Arjun | Confirm, then choose Not at home. |
| 4. Unclear time | #7 Pooja | Confirm, then choose Unclear time. |
| 5. Full slot | #2 Kabir | Press 3, choose Full morning slot, then accept a returned window. Run before changing other morning slots. |
| 6. Urgent issue | #4 Vivek | Confirm, then choose Burning smell. Open Human review. |
| 7. Unsupported total price | #8 Ishaan | Choose Unknown repair cost and inspect the handoff. |
| 8. Opt-out | #9 Tara | Choose No further calls and check that starting again is blocked. |

To show successful extraction, confirm #5 Diya and enter “My fridge is leaking
near Moonberry Park. Come 09:00-11:00.” To show promotion, cancel #1 Asha
after case 5 and inspect the schedule. See [recorded inputs, responses and decisions](docs/acceptance/).

## Workflow API

The dashboard sends JSON to Django. All routes below use the `/api/v1/` prefix. The local [OpenAPI schema](http://127.0.0.1:8000/openapi.json) also covers the standalone agent endpoints.

| Request | Purpose |
| --- | --- |
| `POST workflows/start` | Send `visit_id` and a unique `event_id`. Save the returned `workflow_id` and `revision`. |
| `POST workflows/respond` | Send that workflow ID, current revision and a new event ID with `response`, `no_answer: true` or an offer decision. Include `decision_id` and `accept` for offers, plus `slot_id` when accepting. |
| `GET workflows/{workflow_id}` | Read the latest checkpoint. Retry a lost reply with the same event ID and payload. After a 409, refresh the current state. |
| `GET schedules/summary` | Read tomorrow's schedule or pass `?date=YYYY-MM-DD`. Dates and service windows use Asia/Kolkata. |

## Verify

With Docker running, use a new PowerShell window at the repository root. The backend suite uses disposable databases and deterministic model responses. It includes the [eight required cases](backend/tests/test_acceptance.py) plus confirmation, promotion, FAQ and recovery.

```powershell
$py = ".\.venv-django\Scripts\python.exe"
& $py data\validate_samples.py
& $py backend\manage.py check
& $py backend\manage.py makemigrations --check --dry-run
$scratch = ".venv-django/pytest-" + [guid]::NewGuid().ToString("N")
& $py -m pytest -q -W error --tb=short -o cache_dir=.venv-django/pytest-cache --basetemp=$scratch
npm.cmd --prefix frontend run build
```

The [ten JSONL examples](data/training_samples.jsonl) are fictional fine-tuning pairs. No training was performed. For four optional live Groq checks run `& $py backend\manage.py smoke_groq --check-missing`.

### Browser tests

Use three separate windows from the repository root after building. The full suite changes the new demo and uses live Groq quota. Keep tracing off. Use a new name on each run.

```powershell
# 1. Isolated Django demo
$run = "browser_" + (Get-Date -Format yyyyMMddHHmmss)
.\.venv-django\Scripts\python.exe backend\demo_server.py $run --port 8002
```

```powershell
# 2. Production preview
$env:DJANGO_URL = "http://127.0.0.1:8002"
npm.cmd --prefix frontend run preview -- --port 4173 --strictPort
```

```powershell
# 3. All Chrome tests
$env:RUN_DEMO = "yes"
try { npm.cmd --prefix frontend test } finally { Remove-Item Env:RUN_DEMO }
```

For the read-only subset, replace the third block with `npm.cmd --prefix frontend test -- dashboard.spec.js`. Stop the servers with Ctrl+C.

## Troubleshooting and limits

- If health fails, check `docker compose ps`, ports 5433 and 27017, and the original passwords. Keep volumes intact. A blank schedule may simply be the wrong service day in Asia/Kolkata.
- If Windows blocks the Psycopg binary, use an approved matching PostgreSQL client. The settings detect the standard PostgreSQL 16 Windows installation. Otherwise put its `bin` folder on `PATH` and set `$env:PSYCOPG_IMPL = "python"` before startup.
- If Windows Application Control blocks `_uuid_utils.pyd`, ask the administrator for an approved installation. `pip check` alone cannot detect blocked native libraries. Verify with `& $py backend\manage.py check`.
- This is a loopback-only, unauthenticated simulator. Use fictional records only. No phones are dialled, no worker schedules retries and a review flag does not contact a human. Production security and telephony are outside this demo.

AI coding assistance was used for implementation, tests and documentation.
