import json
from uuid import UUID

from drf_spectacular.utils import extend_schema, OpenApiParameter
from pydantic import PositiveInt
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.errors import InvalidInput
from core.views import ReadView
from . import services
from .serializers import CallEvent, CallRead, Reply, StartCall, Started, validate_input

ERRORS = {404: {"description": "Unknown visit or call"},
          409: {"description": "Conflicting event, ineligible booking or closed session"},
          422: {"description": "Invalid request body or path"}}


class CallPost(APIView):
    parser_classes = [JSONParser]
    http_method_names = ["post", "get"]

    @extend_schema(exclude=True)
    def get(self, request):
        # These two names also matched GET /calls/{call_id} in the original router.
        validate_input(UUID, request.path.split("/")[-1], ["path", "call_id"])

    def inputs(self, request, serializer):
        if not request.body:
            raise InvalidInput([{"type": "missing", "loc": ["body"],
                                 "msg": "Field required", "input": None}])
        media = request.content_type.split(";")[0].lower()
        if media == "application/json" or (media.startswith("application/") and media.endswith("+json")):
            try:
                data = json.loads(request.body)
            except json.JSONDecodeError as exc:
                raise InvalidInput([{"type": "json_invalid", "loc": ["body", exc.pos],
                                     "msg": "JSON decode error", "input": {},
                                     "ctx": {"error": exc.msg}}]) from None
        else:
            data = request.body.decode("utf-8", errors="replace")
        if data is None:
            raise InvalidInput([{"type": "model_attributes_type", "loc": ["body"], "input": None,
                                 "msg": "Input should be a valid dictionary or object to extract fields from"}])
        body = serializer(data=data)
        body.is_valid(raise_exception=True)
        return body.validated_data


class Start(CallPost):
    @extend_schema(request=StartCall, responses={201: Started, **ERRORS})
    def post(self, request):
        """Start a simulation for a pending reservation tomorrow in India."""
        return Response(services.start(**self.inputs(request, StartCall)), status=201)


class Respond(CallPost):
    @extend_schema(request=CallEvent, responses={200: Reply, **ERRORS})
    def post(self, request):
        """Send a string response or no_answer=true. Retry with the same event ID."""
        return Response(services.respond(**self.inputs(request, CallEvent)))


class Detail(ReadView):
    @extend_schema(parameters=[OpenApiParameter("call_id", UUID, "path")],
                   responses={200: CallRead, **ERRORS})
    def get(self, request, call_id):
        key = validate_input(UUID, call_id, ["path", "call_id"])
        return Response(CallRead(services.get_call(key)).data)


class History(ReadView):
    @extend_schema(parameters=[OpenApiParameter("visit_id", int, "path")],
                   responses={200: CallRead(many=True), **ERRORS})
    def get(self, request, visit_id):
        key = validate_input(PositiveInt, visit_id, ["path", "visit_id"])
        return Response(CallRead(services.history(key), many=True).data)
