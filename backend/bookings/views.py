from rest_framework.generics import ListAPIView

from core.dates import tomorrow
from . import models, serializers


class Records(ListAPIView):
    http_method_names = ["get"]


class Customers(Records):
    serializer_class = serializers.CustomerRead
    queryset = models.Customer.objects.order_by("name", "id")


class Technicians(Records):
    serializer_class = serializers.TechnicianRead
    queryset = models.Technician.objects.order_by("name", "id")


class TimeSlots(Records):
    serializer_class = serializers.TimeSlotRead
    queryset = models.TimeSlot.objects.order_by("start_time")


class Visits(Records):
    serializer_class = serializers.VisitRead
    queryset = models.Visit.objects.order_by("current_visit_date", "id")


class WaitingList(Records):
    serializer_class = serializers.WaitingRead
    queryset = models.WaitingEntry.objects.order_by("requested_date", "created_at", "id")


class Schedules(Records):
    serializer_class = serializers.ScheduleRead
    queryset = models.Schedule.objects.order_by("scheduled_date", "technician_id", "slot_id", "id")


class TomorrowSchedule(Records):
    serializer_class = serializers.TomorrowRead

    def get_queryset(self):
        return (models.Schedule.objects.select_related("technician", "visit__customer", "slot")
                .filter(scheduled_date=tomorrow(), assignment_status="active")
                .order_by("technician__name", "technician_id", "slot__start_time"))
