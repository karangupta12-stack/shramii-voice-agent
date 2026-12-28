from django.urls import path
from . import views

urlpatterns = [
    path("customers", views.Customers.as_view()),
    path("technicians", views.Technicians.as_view()),
    path("visits", views.Visits.as_view()),
    path("time-slots", views.TimeSlots.as_view()),
    path("waiting-list", views.WaitingList.as_view()),
    path("schedules", views.Schedules.as_view()),
    path("schedules/tomorrow", views.TomorrowSchedule.as_view()),
]
