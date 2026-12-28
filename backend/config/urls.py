from django.contrib import admin
from django.contrib.staticfiles.views import serve
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import include, is_valid_path, path
from drf_spectacular.renderers import OpenApiJsonRenderer2
from drf_spectacular.views import SpectacularJSONAPIView, SpectacularSwaggerView

from core.views import DatabaseHealth, Health, Root
from graph import views as workflows
from graph.history import History

urlpatterns = [
    path("", Root.as_view()),
    path("health", Health.as_view()),
    path("health/db", DatabaseHealth.as_view()),
    path("docs", SpectacularSwaggerView.as_view(url_name="schema", http_method_names=["get", "head"]), name="docs"),
    path("openapi.json", SpectacularJSONAPIView.as_view(
        renderer_classes=[OpenApiJsonRenderer2], http_method_names=["get", "head"],
    ), name="schema"),
    path("api/v1/", include("bookings.urls")),
    path("api/v1/", include("calls.urls")),
    path("api/v1/workflows/history", History.as_view()),
    path("api/v1/workflows/start", workflows.Start.as_view()),
    path("api/v1/workflows/respond", workflows.Respond.as_view()),
    path("api/v1/workflows/<uuid:workflow_id>", workflows.Current.as_view()),
    path("admin/", admin.site.urls),
    # Local admin assets with DEBUG disabled.
    path("static/<path:path>", serve, {"insecure": True}),
]


def handler404(request, exception):
    # Preserve the previous API router's method-preserving slash redirects.
    path = request.path_info
    if path.endswith("/") and path != "/" and not path.startswith(("/admin/", "/static/")):
        target = path[:-1]
        if is_valid_path(target):
            query = request.META.get("QUERY_STRING", "")
            url = request.build_absolute_uri(target + ("?" + query if query else ""))
            return HttpResponseRedirect(url, preserve_request=True)
    return JsonResponse({"detail": "Not Found"}, status=404)
