from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from src.apps.api.permissions import IsAdminOrProjectOwner, IsAdminUserOnly
from .feedback_triage_services import (
    approve_and_ingest_correction,
    bulk_ingest_corrections,
    dismiss_feedback_triage,
    export_triage_corrections_csv,
    parse_bulk_corrections_csv,
    rollback_verified_correction,
)
from .models import (
    EvalCase,
    EvalDataset,
    EvalResult,
    EvalRun,
    EvaluationDataset,
    EvaluationResultMetrics,
    EvaluationRun,
    FeedbackTriage,
    VerifiedCorrection,
)
from .serializers import (
    EvalCaseSerializer,
    EvalDatasetSerializer,
    EvalResultSerializer,
    EvalRunSerializer,
    EvaluationDatasetSerializer,
    EvaluationResultMetricsSerializer,
    EvaluationRunSerializer,
    FeedbackTriageSerializer,
    VerifiedCorrectionSerializer,
)
from .unified_services import (
    build_project_config_snapshot,
    execute_eval_run_sync,
    start_async_eval_run,
)


def _is_admin(user) -> bool:
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def _check_project_ownership(user, project) -> None:
    if project and project.user and project.user != user and not _is_admin(user):
        raise PermissionDenied("You do not have permission to access this project.")


def _assert_project_owner_or_admin(user, project) -> None:
    """Require administrator privileges or explicit ownership of `project`."""
    if _is_admin(user):
        return
    if not project or project.user_id != getattr(user, "id", None):
        raise PermissionDenied("You do not have permission to access this project.")


class EvaluationDatasetViewSet(viewsets.ModelViewSet):
    """Legacy API ViewSet for EvaluationDataset model."""

    queryset = EvaluationDataset.objects.all()
    serializer_class = EvaluationDatasetSerializer
    permission_classes = [IsAdminUserOnly]

    def perform_create(self, serializer):
        _check_project_ownership(self.request.user, serializer.validated_data.get("project"))
        serializer.save()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvaluationDataset.objects.none()
        if _is_admin(self.request.user):
            return EvaluationDataset.objects.all()
        return EvaluationDataset.objects.filter(project__user=self.request.user)

    @action(detail=False, methods=["get"])
    def by_project(self, request):
        project_id = request.query_params.get("project_id")
        if not project_id:
            return Response({"error": "project_id required"}, status=status.HTTP_400_BAD_REQUEST)
        queryset = self.get_queryset().filter(project_id=project_id)
        return Response(self.get_serializer(queryset, many=True).data)


class EvaluationRunViewSet(viewsets.ModelViewSet):
    """Legacy API ViewSet for EvaluationRun model."""

    queryset = EvaluationRun.objects.all()
    serializer_class = EvaluationRunSerializer
    permission_classes = [IsAdminUserOnly]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvaluationRun.objects.none()
        if _is_admin(self.request.user):
            return EvaluationRun.objects.all()
        return EvaluationRun.objects.filter(project__user=self.request.user)


class EvaluationResultMetricsViewSet(viewsets.ReadOnlyModelViewSet):
    """Legacy API ViewSet for EvaluationResultMetrics model."""

    queryset = EvaluationResultMetrics.objects.all()
    serializer_class = EvaluationResultMetricsSerializer
    permission_classes = [IsAdminUserOnly]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvaluationResultMetrics.objects.none()
        if _is_admin(self.request.user):
            return EvaluationResultMetrics.objects.all()
        return EvaluationResultMetrics.objects.filter(run__project__user=self.request.user)


class EvalDatasetViewSet(viewsets.ModelViewSet):
    """Unified DRF ViewSet for EvalDataset collections."""

    queryset = EvalDataset.objects.all()
    serializer_class = EvalDatasetSerializer
    permission_classes = [IsAdminUserOnly]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvalDataset.objects.none()
        qs = EvalDataset.objects.all() if _is_admin(self.request.user) else EvalDataset.objects.filter(project__user=self.request.user)
        project_id = self.request.query_params.get("project_id")
        if project_id:
            qs = qs.filter(project__project_id=project_id)
        return qs

    def perform_create(self, serializer):
        _check_project_ownership(self.request.user, serializer.validated_data.get("project"))
        serializer.save()


class EvalCaseViewSet(viewsets.ModelViewSet):
    """Unified DRF ViewSet for EvalCase items."""

    queryset = EvalCase.objects.all()
    serializer_class = EvalCaseSerializer
    permission_classes = [IsAdminUserOnly]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvalCase.objects.none()
        qs = EvalCase.objects.all() if _is_admin(self.request.user) else EvalCase.objects.filter(dataset__project__user=self.request.user)
        dataset_id = self.request.query_params.get("dataset_id")
        if dataset_id:
            qs = qs.filter(dataset_id=dataset_id)
        return qs

    def perform_create(self, serializer):
        dataset = serializer.validated_data.get("dataset")
        if dataset:
            _check_project_ownership(self.request.user, dataset.project)
        serializer.save()


class EvalRunViewSet(viewsets.ModelViewSet):
    """Unified DRF ViewSet for EvalRun execution and status."""

    queryset = EvalRun.objects.all()
    serializer_class = EvalRunSerializer
    permission_classes = [IsAdminUserOnly]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvalRun.objects.none()
        qs = EvalRun.objects.all() if _is_admin(self.request.user) else EvalRun.objects.filter(project__user=self.request.user)
        project_id = self.request.query_params.get("project_id")
        if project_id:
            qs = qs.filter(project__project_id=project_id)
        return qs

    def perform_create(self, serializer):
        project = serializer.validated_data.get("project")
        _check_project_ownership(self.request.user, project)
        run = serializer.save(
            triggered_by=self.request.user,
            config_snapshot=build_project_config_snapshot(project),
        )
        if self.request.query_params.get("sync") == "true":
            execute_eval_run_sync(run.id)
        else:
            start_async_eval_run(run.id)


class EvalResultViewSet(viewsets.ReadOnlyModelViewSet):
    """Unified DRF ReadOnly ViewSet for EvalResult records."""

    queryset = EvalResult.objects.all()
    serializer_class = EvalResultSerializer
    permission_classes = [IsAdminUserOnly]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EvalResult.objects.none()
        qs = EvalResult.objects.all() if _is_admin(self.request.user) else EvalResult.objects.filter(run__project__user=self.request.user)
        run_id = self.request.query_params.get("run_id")
        if run_id:
            qs = qs.filter(run_id=run_id)
        return qs


class FeedbackTriageViewSet(viewsets.ModelViewSet):
    """Unified DRF ViewSet for FeedbackTriage HITL queue actions."""

    queryset = FeedbackTriage.objects.all()
    serializer_class = FeedbackTriageSerializer
    permission_classes = [IsAdminOrProjectOwner]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return FeedbackTriage.objects.none()
        qs = (
            FeedbackTriage.objects.select_related("feedback", "project")
            if _is_admin(self.request.user)
            else FeedbackTriage.objects.select_related("feedback", "project").filter(project__user=self.request.user)
        )
        project_id = self.request.query_params.get("project_id")
        if project_id:
            qs = qs.filter(project__project_id=project_id)
        return qs

    def perform_create(self, serializer):
        _assert_project_owner_or_admin(self.request.user, serializer.validated_data.get("project"))
        serializer.save()

    def perform_update(self, serializer):
        target_project = serializer.validated_data.get("project", serializer.instance.project)
        _assert_project_owner_or_admin(self.request.user, target_project)
        serializer.save()

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        triage = self.get_object()
        right_answer = (request.data.get("right_answer") or "").strip()
        if not right_answer:
            return Response({"error": "right_answer is required"}, status=status.HTTP_400_BAD_REQUEST)
        question = (request.data.get("question") or triage.feedback.query or "").strip()
        correction = approve_and_ingest_correction(
            project=triage.project,
            question=question,
            right_answer=right_answer,
            rag_answer=triage.feedback.reply,
            reviewer=request.user,
            triage=triage,
            feedback=triage.feedback,
        )
        return Response(VerifiedCorrectionSerializer(correction).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def dismiss(self, request, pk=None):
        triage = self.get_object()
        dismiss_feedback_triage(triage, reviewer=request.user)
        return Response(self.get_serializer(triage).data)


class VerifiedCorrectionViewSet(viewsets.ModelViewSet):
    """Unified DRF ViewSet for VerifiedCorrection ingestion and rollback."""

    queryset = VerifiedCorrection.objects.all()
    serializer_class = VerifiedCorrectionSerializer
    permission_classes = [IsAdminOrProjectOwner]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return VerifiedCorrection.objects.none()
        base_qs = VerifiedCorrection.objects.select_related("project", "approved_by")
        qs = base_qs if _is_admin(self.request.user) else base_qs.filter(project__user=self.request.user)
        project_id = self.request.query_params.get("project_id")
        if project_id:
            qs = qs.filter(project__project_id=project_id)
        raw_active = (self.request.query_params.get("is_active") or "").strip().lower()
        if raw_active in ("true", "1"):
            qs = qs.filter(is_active=True)
        elif raw_active in ("false", "0"):
            qs = qs.filter(is_active=False)
        return qs

    def create(self, request, *args, **kwargs):
        from src.apps.projects.models import Project

        proj_ref = request.data.get("project")
        project = self._resolve_project(proj_ref)
        if not project:
            return Response({"error": "Valid project is required"}, status=status.HTTP_400_BAD_REQUEST)
        _assert_project_owner_or_admin(request.user, project)
        question = (request.data.get("question") or "").strip()
        right_answer = (request.data.get("right_answer") or "").strip()
        if not question or not right_answer:
            return Response({"error": "question and right_answer are required"}, status=status.HTTP_400_BAD_REQUEST)
        correction = approve_and_ingest_correction(
            project=project,
            question=question,
            right_answer=right_answer,
            rag_answer=(request.data.get("rag_answer") or "").strip(),
            reviewer=request.user,
        )
        return Response(self.get_serializer(correction).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        target_project = serializer.validated_data.get("project", serializer.instance.project)
        _assert_project_owner_or_admin(self.request.user, target_project)
        serializer.save()

    @action(detail=True, methods=["post"])
    def rollback(self, request, pk=None):
        correction = self.get_object()
        rollback_verified_correction(correction)
        return Response(self.get_serializer(correction).data)

    @staticmethod
    def _resolve_project(proj_ref):
        from src.apps.projects.models import Project

        if not proj_ref:
            return None
        proj_str = str(proj_ref).strip()
        project = Project.objects.filter(project_id=proj_str).first()
        if not project and proj_str.isdigit():
            project = Project.objects.filter(pk=int(proj_str)).first()
        return project

    @staticmethod
    def _extract_id_list(raw_val) -> list:
        if not raw_val:
            return []
        if isinstance(raw_val, (list, tuple)):
            return [str(v).strip() for item in raw_val for v in str(item).split(",") if str(v).strip()]
        return [v.strip() for v in str(raw_val).split(",") if v.strip()]

    @action(detail=False, methods=["get", "post"], url_path="bulk-export")
    def bulk_export(self, request):
        """Export selected (or all open/active) triage items and verified corrections as a CSV spreadsheet."""
        proj_ref = (
            request.query_params.get("project_id")
            or request.query_params.get("project")
            or (request.data.get("project_id") if isinstance(request.data, dict) else None)
            or (request.data.get("project") if isinstance(request.data, dict) else None)
        )
        project = self._resolve_project(proj_ref)
        if not project:
            return Response({"error": "Valid project_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        _assert_project_owner_or_admin(request.user, project)

        if request.method == "POST":
            triage_ids = self._extract_id_list(request.data.get("triage_ids"))
            correction_ids = self._extract_id_list(request.data.get("correction_ids"))
        else:
            triage_ids = self._extract_id_list(request.query_params.getlist("triage_ids"))
            correction_ids = self._extract_id_list(request.query_params.getlist("correction_ids"))

        csv_text = export_triage_corrections_csv(
            project=project,
            triage_ids=triage_ids or None,
            correction_ids=correction_ids or None,
        )
        response = HttpResponse(csv_text.encode("utf-8"), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="triage_corrections_{project.project_id}.csv"'
        return response

    @action(
        detail=False,
        methods=["post"],
        url_path="bulk-import",
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def bulk_import(self, request):
        """Bulk-approve/update verified corrections from an uploaded CSV spreadsheet or JSON items array."""
        proj_ref = (
            request.data.get("project_id")
            or request.data.get("project")
            or request.query_params.get("project_id")
            or request.query_params.get("project")
        )
        project = self._resolve_project(proj_ref)
        if not project:
            return Response({"error": "Valid project_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        _assert_project_owner_or_admin(request.user, project)

        uploaded = request.FILES.get("file") or request.FILES.get("csv_file")
        if uploaded is not None:
            rows = parse_bulk_corrections_csv(uploaded.read())
        elif isinstance(request.data.get("items"), list):
            rows = request.data.get("items")
        else:
            return Response(
                {"error": "Provide a CSV 'file'/'csv_file' upload or a JSON 'items' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not rows:
            return Response({"error": "No rows provided for bulk import."}, status=status.HTTP_400_BAD_REQUEST)

        summary = bulk_ingest_corrections(project=project, rows=rows, reviewer=request.user)
        return Response(summary, status=status.HTTP_200_OK)
