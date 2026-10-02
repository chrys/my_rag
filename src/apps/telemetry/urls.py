"""
URL routing for Telemetry Monitor dashboard and HTMX endpoints.
"""

from django.urls import path
from . import views

urlpatterns = [
    path("projects/<str:store_id>/telemetry/inbox/", views.telemetry_inbox_view, name="telemetry_inbox"),
    path("projects/<str:store_id>/telemetry/traces/<str:trace_id>/", views.telemetry_trace_detail_view, name="telemetry_trace_detail"),
    path("projects/<str:store_id>/telemetry/traces/<str:trace_id>/annotate/", views.telemetry_annotate_view, name="telemetry_annotate"),
    path("projects/<str:store_id>/telemetry/taxonomy/create/", views.telemetry_create_taxonomy_tag_view, name="telemetry_create_taxonomy_tag"),
]
