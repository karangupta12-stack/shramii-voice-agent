from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core.views import ReadView
from . import detail_service
from .serializers import EVENT_PATTERN


class StartDetails(serializers.Serializer):
    visit_id = serializers.IntegerField(min_value=1)


class DetailResponse(serializers.Serializer):
    call_id = serializers.UUIDField()
    event_id = serializers.RegexField(EVENT_PATTERN, trim_whitespace=False)
    text = serializers.CharField(max_length=1500, trim_whitespace=False)

    def validate_text(self, value):
        if not value.strip():
            raise serializers.ValidationError("Enter a nonblank customer message.")
        return value

    def validate(self, attrs):
        for key in ("event_id", "text"):
            if not isinstance(self.initial_data[key], str):
                raise serializers.ValidationError({key: "Expected a string."})
        return attrs


class DetailRead(serializers.Serializer):
    call_id = serializers.UUIDField()
    visit_id = serializers.IntegerField()
    state = serializers.CharField()
    next_action = serializers.CharField()
    message = serializers.CharField()
    revision = serializers.IntegerField()
    details = serializers.JSONField()
    event_id = serializers.CharField(required=False)
    error = serializers.CharField(required=False)


class Start(APIView):
    http_method_names = ["post"]

    @extend_schema(request=StartDetails, responses={200: DetailRead, 201: DetailRead})
    def post(self, request):
        """Start or resume the visit's collect_details continuation."""
        body = StartDetails(data=request.data)
        body.is_valid(raise_exception=True)
        result, code = detail_service.start(**body.validated_data)
        return Response(DetailRead(result).data, status=code)


class Respond(APIView):
    http_method_names = ["post"]

    @extend_schema(request=DetailResponse, responses={200: DetailRead, 503: DetailRead})
    def post(self, request):
        """Use the same event ID and exact message when retrying a turn."""
        body = DetailResponse(data=request.data)
        body.is_valid(raise_exception=True)
        result, code = detail_service.respond(**body.validated_data)
        return Response(DetailRead(result).data, status=code)


class Detail(ReadView):
    @extend_schema(responses=DetailRead)
    def get(self, request, call_id):
        session = detail_service.current_session(call_id)
        return Response(DetailRead(detail_service.snapshot(session)).data)
