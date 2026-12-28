"""DRF handles the wire format. Preserve the original strict Pydantic input rules."""
from datetime import timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, TypeAdapter, ValidationError, model_validator
from rest_framework import serializers

from core.errors import InvalidInput

EVENT_PATTERN = r"^[A-Za-z0-9_-]{1,100}$"


class StartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visit_id: PositiveInt


class EventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    call_id: UUID
    event_id: str = Field(pattern=EVENT_PATTERN)
    response: str | None = Field(default=None, max_length=500)
    no_answer: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_event(self):
        if (self.response is None) != self.no_answer:
            raise ValueError("Provide either response or no_answer=true.")
        if self.response is not None and (not self.response.strip() or "\x00" in self.response):
            raise ValueError("Enter a nonblank response or send no_answer=true.")
        return self


def validate_input(schema, data, location):
    try:
        return TypeAdapter(schema).validate_python(data)
    except ValidationError as exc:
        errors = exc.errors(include_url=False)
        for error in errors:
            error["loc"] = [*location, *error["loc"]]
            if error["type"] == "value_error":
                error["ctx"]["error"] = {}
            if error["type"] == "model_type":
                error.update(type="model_attributes_type",
                             msg="Input should be a valid dictionary or object to extract fields from")
                error.pop("ctx", None)
        raise InvalidInput(errors) from None


class RequestSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        # Validate before DRF can coerce numbers to text or trim a raw reply.
        parsed = validate_input(self.input_model, data, ["body"])
        return super().to_internal_value(parsed.model_dump())


class StartCall(RequestSerializer):
    input_model = StartInput
    visit_id = serializers.IntegerField(min_value=1)


class CallEvent(RequestSerializer):
    input_model = EventInput
    call_id = serializers.UUIDField()
    event_id = serializers.RegexField(EVENT_PATTERN, trim_whitespace=False)
    response = serializers.CharField(max_length=500, trim_whitespace=False, allow_null=True, required=False)
    no_answer = serializers.BooleanField(default=False)


class CallRead(serializers.Serializer):
    call_id = serializers.UUIDField()
    visit_id = serializers.IntegerField()
    state = serializers.CharField()
    started_at = serializers.DateTimeField(default_timezone=timezone.utc)
    ended_at = serializers.DateTimeField(default_timezone=timezone.utc, allow_null=True)
    invalid_attempts = serializers.IntegerField()
    last_response = serializers.CharField(allow_null=True)
    next_action = serializers.CharField()
    human_handoff = serializers.BooleanField()
    reason = serializers.CharField(allow_null=True)


class Started(CallRead):
    greeting = serializers.CharField()
    available_actions = serializers.DictField(child=serializers.CharField())


class Reply(CallRead):
    event_id = serializers.CharField()
    message = serializers.CharField()
