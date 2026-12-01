from django.urls import path
from . import views

app_name = "evaluate"

urlpatterns = [
    path("evaluate/", views.evaluation_dashboard, name="dashboard"),
    path("evaluate/qa-setup/<str:project_id>/", views.qa_setup, name="qa_setup"),
    path("evaluate/qa-status/<str:project_id>/", views.qa_generation_status, name="qa_status"),
    path("evaluate/run/<str:project_id>/", views.run_evaluation, name="run_evaluation"),
    path("evaluate/run-status/<uuid:run_id>/", views.evaluation_run_status, name="run_status"),
    path("evaluate/results/<uuid:run_id>/", views.evaluation_results, name="results"),
    path("evaluate/qa-item/<uuid:item_id>/delete/", views.delete_qa_item, name="delete_qa_item"),
    # Unified Sprint Nov2 Evaluation & Feedback Triage HTMX endpoints
    path("evaluate/workspace/<str:project_id>/", views.unified_evaluate_workspace_view, name="workspace"),
    path("evaluate/datasets/<str:project_id>/create/", views.create_eval_dataset_view, name="dataset_create"),
    path("evaluate/datasets/<uuid:dataset_id>/import-csv/", views.import_eval_csv_view, name="dataset_import_csv"),
    path("evaluate/datasets/<uuid:dataset_id>/sample-csv/", views.download_sample_eval_csv_view, name="dataset_sample_csv"),
    path("evaluate/datasets/<uuid:dataset_id>/add-case/", views.add_eval_case_view, name="dataset_add_case"),
    path("evaluate/cases/<uuid:case_id>/delete/", views.delete_eval_case_view, name="case_delete"),
    path("evaluate/datasets/<uuid:dataset_id>/paraphrase/", views.paraphrase_dataset_view, name="dataset_paraphrase"),
    path("evaluate/datasets/<uuid:dataset_id>/run/", views.trigger_eval_run_view, name="dataset_run"),
    path("evaluate/runs/<uuid:run_id>/status/", views.unified_run_status_view, name="unified_run_status"),
    path("evaluate/runs/<uuid:run_id>/detail/", views.unified_run_detail_view, name="unified_run_detail"),
    path("evaluate/runs/<uuid:run_id>/export-csv/", views.unified_run_export_csv_view, name="unified_run_export_csv"),
    path("evaluate/runs/<str:project_id>/diff/", views.unified_run_diff_view, name="unified_run_diff"),
    path("evaluate/triage/<uuid:triage_id>/approve/", views.approve_triage_view, name="triage_approve"),
    path("evaluate/triage/<uuid:triage_id>/dismiss/", views.dismiss_triage_view, name="triage_dismiss"),
    path("evaluate/triage/<uuid:triage_id>/retry/", views.retry_triage_view, name="triage_retry"),
    path("evaluate/triage/<str:project_id>/export-csv/", views.bulk_export_triage_csv_view, name="triage_bulk_export"),
    path("evaluate/triage/<str:project_id>/bulk-import/", views.bulk_import_triage_csv_view, name="triage_bulk_import"),
    path("evaluate/corrections/<str:project_id>/manual/", views.manual_correction_view, name="correction_manual"),
    path("evaluate/corrections/<uuid:correction_id>/rollback/", views.rollback_correction_view, name="correction_rollback"),
]
