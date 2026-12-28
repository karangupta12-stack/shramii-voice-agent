from django.db import DatabaseError, InterfaceError, OperationalError
from django.http import JsonResponse
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.response import Response
from rest_framework.views import exception_handler


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


class InvalidInput(Exception):
    pass


def handle_exception(exc, context):
    if isinstance(exc, InvalidInput):
        return Response({"detail": exc.args[0]}, status=422)
    if isinstance(exc, (Missing, Conflict)):
        return Response({"detail": str(exc)}, status=404 if isinstance(exc, Missing) else 409)
    if isinstance(exc, MethodNotAllowed):
        return JsonResponse({"detail": "Method Not Allowed"}, status=405)
    if isinstance(exc, (DatabaseError, InterfaceError)):
        code = 503 if isinstance(exc, (OperationalError, InterfaceError)) else 500
        return Response({"detail": "Database operation failed."}, status=code)
    return exception_handler(exc, context)
