from django.urls import path, include, re_path
from rest_framework.routers import DefaultRouter
from src.apps.projects.api_views import ProjectViewSet, SystemPromptViewSet
from src.apps.documents.api_views import DocumentViewSet
from src.apps.documents.views import delete_document
from src.apps.chat.api_views import ChatMessageViewSet
from src.apps.evaluate.api_views import (
    EvalCaseViewSet,
    EvalDatasetViewSet,
    EvalResultViewSet,
    EvalRunViewSet,
    EvaluationDatasetViewSet,
    EvaluationResultMetricsViewSet,
    EvaluationRunViewSet,
    FeedbackTriageViewSet,
    VerifiedCorrectionViewSet,
)
from src.apps.api.api_views import APIKeyViewSet, APIUsageViewSet, ping_view, health_view

# Create router and register viewsets
router = DefaultRouter()

# Register ProjectViewSet with custom lookup regex to accept slashes
router.register(r'projects', ProjectViewSet, basename='project')
router.register(r'prompts', SystemPromptViewSet, basename='prompt')
router.register(r'documents', DocumentViewSet, basename='document')
router.register(r'messages', ChatMessageViewSet, basename='message')
router.register(r'datasets', EvaluationDatasetViewSet, basename='dataset')
router.register(r'results', EvaluationResultMetricsViewSet, basename='result')
router.register(r'runs', EvaluationRunViewSet, basename='run')
router.register(r'eval-datasets', EvalDatasetViewSet, basename='eval-dataset')
router.register(r'eval-cases', EvalCaseViewSet, basename='eval-case')
router.register(r'eval-runs', EvalRunViewSet, basename='eval-run')
router.register(r'eval-results', EvalResultViewSet, basename='eval-result')
router.register(r'eval-triage', FeedbackTriageViewSet, basename='eval-triage')
router.register(r'eval-corrections', VerifiedCorrectionViewSet, basename='eval-correction')
router.register(r'keys', APIKeyViewSet, basename='apikey')
router.register(r'usage', APIUsageViewSet, basename='apiusage')

urlpatterns = [
    # Connectivity & Health check endpoints (protected by secret key)
    path('ping/', ping_view, name='api_ping'),
    path('health/', health_view, name='api_health'),
    # Must come BEFORE router.urls — the DRF router splits 'file.txt' into pk + format suffix
    # so filenames with dots never reach get_object(). This explicit route catches them first.
    re_path(r'^documents/(?P<document_id>[^/]+\.[^/]+)$', delete_document, name='document-delete'),
    path('', include(router.urls)),
]

