from django.db import DatabaseError, InterfaceError, connection
from drf_spectacular.utils import extend_schema
from pymongo.errors import PyMongoError
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from mongodb.client import client


class RootRead(serializers.Serializer):
    service = serializers.CharField()
    docs = serializers.CharField()


class HealthRead(serializers.Serializer):
    status = serializers.CharField()


class DatabaseRead(HealthRead):
    postgresql = serializers.CharField()
    mongodb = serializers.CharField()


class ReadView(APIView):
    http_method_names = ["get"]


class Root(ReadView):
    @extend_schema(responses=RootRead)
    def get(self, request):
        return Response(RootRead({"service": "Shramii Voice AI Agent", "docs": "/docs"}).data)


class Health(ReadView):
    @extend_schema(responses=HealthRead)
    def get(self, request):
        return Response(HealthRead({"status": "ok"}).data)


class DatabaseHealth(ReadView):
    @extend_schema(responses={200: DatabaseRead, 503: DatabaseRead})
    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                postgres_ok = cursor.fetchone()[0] == 1
        except (DatabaseError, InterfaceError):
            postgres_ok = False
        try:
            mongo_ok = client().admin.command("ping")["ok"] == 1
        except PyMongoError:
            mongo_ok = False

        healthy = postgres_ok and mongo_ok
        data = {
            "status": "ok" if healthy else "unavailable",
            "postgresql": "ok" if postgres_ok else "unavailable",
            "mongodb": "ok" if mongo_ok else "unavailable",
        }
        return Response(DatabaseRead(data).data, status=200 if healthy else 503)
