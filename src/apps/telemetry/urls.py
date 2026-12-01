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
    # Monitor v1 3-Tab Operational Hub HTMX routes
    path("projects/<str:store_id>/monitor/integrations/", views.monitor_integrations_view, name="monitor_integrations"),
    path("projects/<str:store_id>/monitor/errors/", views.monitor_errors_view, name="monitor_errors"),
    path("projects/<str:store_id>/monitor/queries/", views.monitor_queries_view, name="monitor_queries"),
    path("projects/<str:store_id>/monitor/queries/export-csv/", views.monitor_queries_export_csv_view, name="monitor_queries_export_csv"),
]
