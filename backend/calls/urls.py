from django.urls import path
from . import decision_views, detail_views, views

urlpatterns = [
    path("decisions/run", decision_views.Run.as_view()),
    path("decisions/respond", decision_views.Respond.as_view()),
    path("decisions/<int:visit_id>", decision_views.Latest.as_view()),
    path("schedules/summary", decision_views.Summary.as_view()),
    path("details/start", detail_views.Start.as_view()),
    path("details/respond", detail_views.Respond.as_view()),
    path("details/<uuid:call_id>", detail_views.Detail.as_view()),
    path("calls/start", views.Start.as_view()),
    path("calls/respond", views.Respond.as_view()),
    path("calls/<str:call_id>", views.Detail.as_view()),
    path("visits/<str:visit_id>/calls", views.History.as_view()),
]
