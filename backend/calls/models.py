from uuid import uuid4

from django.contrib.postgres.functions import TransactionNow
from django.db import models
from django.db.models import Q

from bookings.models import Created, Visit


class SnapshotField(models.JSONField):
    """PostgreSQL json, as originally stored. Psycopg already decodes json objects."""

    def db_type(self, connection):
        return "json"

    def from_db_value(self, value, expression, connection):
        if isinstance(value, dict):
            return value
        return super().from_db_value(value, expression, connection)


class CallSession(models.Model):
    call_id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    visit = models.ForeignKey(Visit, models.PROTECT, db_index=False)
    state = models.CharField(default="awaiting_response")
    started_at = models.DateTimeField(db_default=TransactionNow())
    ended_at = models.DateTimeField(null=True)
    invalid_attempts = models.IntegerField(default=0)
    last_response = models.CharField(null=True)
    next_action = models.CharField(default="await_response")
    human_handoff = models.BooleanField(default=False)
    reason = models.CharField(null=True)

    class Meta:
        db_table = "call_sessions"
        indexes = [models.Index(fields=["visit"], name="ix_call_sessions_visit_id")]
        constraints = [
            models.UniqueConstraint(fields=["call_id", "visit"], name="uq_session_visit"),
            models.UniqueConstraint(fields=["visit"], condition=Q(ended_at=None), name="uq_open_call"),
            models.CheckConstraint(condition=Q(invalid_attempts__gte=0), name="nonnegative_attempts"),
            models.CheckConstraint(name="call_lifecycle", condition=(
                Q(state="awaiting_response", ended_at=None)
                | (~Q(state="awaiting_response") & Q(ended_at__isnull=False))
            )),
        ]


class CallResponse(Created):
    visit = models.ForeignKey(Visit, models.PROTECT, db_index=False)
    # PostgreSQL enforces (call_id, visit_id) together in both child tables.
    call = models.ForeignKey(CallSession, models.PROTECT, null=True, db_constraint=False, db_index=False)
    event_id = models.CharField(null=True)
    result = SnapshotField(null=True)
    raw_response = models.CharField()
    response_type = models.CharField()
    attempt_number = models.IntegerField()

    class Meta:
        db_table = "call_responses"
        constraints = [
            models.UniqueConstraint(fields=["event_id"], name="uq_response_event"),
            models.UniqueConstraint(fields=["visit", "attempt_number"], name="unique_visit_attempt"),
            models.CheckConstraint(condition=Q(attempt_number__gt=0), name="positive_attempt"),
            models.CheckConstraint(name="valid_response", condition=Q(response_type__in=[
                "confirmed", "cancelled", "reschedule", "no_answer", "unclear", "invalid", "opt_out",
            ])),
        ]


class TranscriptOutbox(models.Model):
    call = models.ForeignKey(CallSession, models.PROTECT, db_constraint=False, db_index=False)
    visit = models.ForeignKey(Visit, models.PROTECT, db_constraint=False, db_index=False)
    event_id = models.CharField(unique=True)
    sender = models.CharField()
    message = models.CharField()
    event_type = models.CharField()
    timestamp = models.DateTimeField(db_default=models.Func(function="clock_timestamp"))
    sent_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "transcript_outbox"
        indexes = [models.Index(fields=["id"], condition=Q(sent_at=None), name="ix_pending_transcripts")]


class DetailSession(models.Model):
    """A continuation of a closed keypad call, using the same public UUID."""
    call = models.OneToOneField(CallSession, models.PROTECT, primary_key=True)
    state = models.CharField(default="collecting")
    next_action = models.CharField(default="collect_details")
    message = models.CharField()
    details = models.JSONField()
    unclear_attempts = models.PositiveIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "detail_sessions"


class DetailTurn(models.Model):
    """Replay receipt for one customer message and its extraction snapshot."""
    event_id = models.CharField(primary_key=True, max_length=100)
    session = models.ForeignKey(DetailSession, models.PROTECT)
    text = models.TextField()
    result = models.JSONField()
    reply = models.OneToOneField(TranscriptOutbox, models.PROTECT, null=True, related_name="detail_turn")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "detail_turns"


class SchedulingDecision(models.Model):
    """An immutable request and result linked to the unique outbox event."""
    decision_id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    outbox = models.OneToOneField(TranscriptOutbox, models.PROTECT, related_name="decision")
    request = models.JSONField()
    result = models.JSONField()

    class Meta:
        db_table = "scheduling_decisions"


class WorkflowTurn(models.Model):
    """One resumable checkpoint per client event. The call UUID is the workflow ID."""
    event_id = models.CharField(primary_key=True, max_length=100)
    call = models.ForeignKey(CallSession, models.PROTECT)
    revision = models.PositiveIntegerField()
    fingerprint = models.CharField(max_length=64)
    state = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "workflow_turns"
        constraints = [
            models.UniqueConstraint(fields=["call", "revision"], name="unique_workflow_revision"),
        ]
