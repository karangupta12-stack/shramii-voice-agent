# Database design

PostgreSQL owns the booking. An active reservation occupies capacity even when its customer has yet to confirm. MongoDB holds the conversation, extraction and decision documents used to review each visit.

## PostgreSQL schema

```mermaid
erDiagram
    CUSTOMERS ||--o{ VISITS : requests
    CUSTOMERS ||--o{ WAITING_LIST : joins
    TIME_SLOTS ||--o{ VISITS : preferred
    TIME_SLOTS ||--o{ WAITING_LIST : preferred
    VISITS ||--o{ CALL_RESPONSES : receives
    VISITS ||--o{ CALL_SESSIONS : has
    CALL_SESSIONS |o--o{ CALL_RESPONSES : records
    CALL_SESSIONS ||--o{ TRANSCRIPT_OUTBOX : queues
    CALL_SESSIONS ||--o| DETAIL_SESSIONS : continues
    DETAIL_SESSIONS ||--o{ DETAIL_TURNS : records
    DETAIL_TURNS |o--o| TRANSCRIPT_OUTBOX : links
    CALL_SESSIONS ||--o{ WORKFLOW_TURNS : resumes
    TRANSCRIPT_OUTBOX ||--o| SCHEDULING_DECISIONS : identifies
    VISITS ||--o{ SCHEDULES : has
    TECHNICIANS ||--o{ SCHEDULES : assigned
    TIME_SLOTS ||--o{ SCHEDULES : reserved
    CUSTOMERS {
        int id PK
        string phone_identifier UK
        boolean do_not_call
    }
    TECHNICIANS {
        int id PK
        string code UK
        boolean active
    }
    TIME_SLOTS {
        int id PK
        time start_time UK
        time end_time
    }
    VISITS {
        int id PK
        int customer_id FK
        int preferred_slot_id FK
        date original_visit_date
        date current_visit_date
        string booking_status
    }
    WAITING_LIST {
        int id PK
        int customer_id FK
        int preferred_slot_id FK
        date requested_date
        string status
        timestamptz created_at
    }
    CALL_RESPONSES {
        int id PK
        int visit_id FK
        int attempt_number
        string response_type
    }
    SCHEDULES {
        int id PK
        int visit_id FK
        int technician_id FK
        int slot_id FK
        date scheduled_date
        string assignment_status
    }
```

The diagram highlights booking fields. See the [booking models](../backend/bookings/models.py), [call models](../backend/calls/models.py) and [initial schema](../backend/bookings/migrations/initial.sql) for the definitions.

| Table | Role and key relationships |
| --- | --- |
| customers | Shared contact preferences, including the opt-out flag and a unique fictional phone identifier. |
| visits | One repair request per customer visit. Keeps original and current dates, appliance, fault, landmark, urgency, preferred slot and status. |
| technicians, time_slots | Active technicians and four two-hour windows in Asia/Kolkata. |
| schedules | One assignment links a visit, date, technician and slot. Released or cancelled rows remain as history. |
| waiting_list | Requests for a date and window. A promotion creates a pending visit for the earliest eligible customer. |
| call_sessions, call_responses | The session UUID doubles as the workflow ID. Each attempt records the response type, including missing or invalid replies. Older responses can lack a session link. |
| detail_sessions, detail_turns | One cumulative detail state per call and a receipt for each detail event. A successful reply links to an outbox row. |
| workflow_turns | Event ID, request fingerprint, call revision and saved graph state. A retry of a completed request returns its stored result. |
| scheduling_decisions | Decision UUID, request, result and a unique outbox link. |
| transcript_outbox | Durable events awaiting delivery to MongoDB. A null `sent_at` means delivery is pending. |

### Preventing double bookings

The [scheduler](../backend/calls/scheduling.py) locks the active technicians in ID order so competing requests cannot claim the same free window. It rechecks availability when the customer accepts an offer. Releasing the old assignment and creating the new one happen in a single transaction. Two partial indexes provide the database guarantees.

```sql
CREATE UNIQUE INDEX uq_active_technician_slot
    ON schedules (scheduled_date, technician_id, slot_id)
    WHERE assignment_status = 'active';

CREATE UNIQUE INDEX uq_active_visit
    ON schedules (visit_id)
    WHERE assignment_status = 'active';
```

A cancellation can promote one waiting customer. With no eligible match the slot stays free. A missed call, opt-out or human review keeps the reservation. See [concurrency and rollback tests](../backend/tests/test_decisions.py).

## MongoDB documents

[Delivery](../backend/mongodb/transcripts.py) runs after the SQL transaction commits. `transcripts` stores messages and FAQ sources, `extracted_details` stores validated snapshots and `decision_logs` records scheduling outcomes, reasons and handoffs. Stable event or decision IDs make upserts repeatable. The shared `visit_id` identifies the PostgreSQL visit.

The following projection comes from a saved `extracted_details` document for fictional visit 5 in the Chrome verification demo. Only the displayed fields are selected.

```json
{
  "visit_id": 5,
  "source": "execution",
  "state": "complete",
  "details": {
    "appliance_type": "fridge",
    "problem": "leaking",
    "landmark": "Moonberry Park",
    "preferred_time": "09:00-11:00",
    "language": "English",
    "urgency": "normal",
    "human_review": false,
    "review_reason": null,
    "missing_fields": [],
    "unclear_fields": []
  }
}
```

## Run the queries

Run from the repository root after using the [dashboard](../README.md#run-the-dashboard). Match `$run` to the name passed to `demo_server.py`. [Tomorrow's schedule](tomorrow.sql) uses the Indian calendar and orders active assignments by technician and start time. The [human handoff query](handoffs.js) defaults to the seeded example database. The commands below select the named demo for both queries.

```powershell
$run = 'dashboard'
if ($run -cnotmatch '^[a-z0-9_]{1,24}$') { throw 'Invalid demo name' }
$dbName = "shramii_demo_$run"
'\d schedules' | docker compose exec -T postgres sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"' sh $dbName
Get-Content docs\tomorrow.sql | docker compose exec -T postgres sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"' sh $dbName
$query = (Get-Content -Raw docs\handoffs.js).Replace("'shramii_demo'", "'$dbName'")
$query += " printjson(demo.extracted_details.findOne({visit_id:5,source:'execution'},{_id:0,visit_id:1,source:1,state:1,details:1}));"
docker compose exec -T mongo mongosh --quiet --eval $query
```

Before visit 5 supplies details the last lookup may return null. The [acceptance report](acceptance-results.pdf) includes the schedule and handoff results from a completed run.

## Migrations and recovery

- For an empty database Django creates the schema. For a populated legacy database, stop writers, back up both stores and rehearse on a restored copy. The [baseline check](../backend/bookings/migrations/_baseline.py) requires the complete prior schema and revision `0002` before adoption. If verification fails, investigate the mismatch. Never fake the migration or reset volumes.
- Use `manage.py migrate --plan` before applying changes. After migration, run `manage.py migrate --check` and `manage.py makemigrations --check --dry-run`.
- A failed MongoDB write leaves SQL events pending. Once connectivity returns, `.\.venv-django\Scripts\python.exe backend\manage.py replay_transcripts` retries document delivery without rerunning scheduling. The command targets the configured development pair, independent of the dashboard launcher's database selection. Confirm the target first.
