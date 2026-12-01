import uuid
from django.contrib.auth.models import User
from django.db import models
from src.apps.chat.models import ChatFeedback
from src.apps.projects.models import Project
from src.apps.documents.models import Document


class EvaluationDataset(models.Model):
    """
    Stores individual question and answer reference pairs.
    Can be generated from document chunks, or written/uploaded manually by users.
    """
    SOURCE_CHOICES = [
        ("GENERATED", "Generated"),
        ("MANUAL", "Manual"),
        ("CSV_UPLOAD", "CSV Upload"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="dataset_items",
        help_text="The project this validation item belongs to"
    )
    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="dataset_items",
        help_text="The document this QA pair was generated from (null for manual/CSV-uploaded QAs)"
    )
    question = models.TextField(help_text="The reference question to search and evaluate")
    ground_truth = models.TextField(help_text="The gold-standard ground-truth reference answer")
    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default="MANUAL",
        help_text="Source of the dataset pair acquisition"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.question[:40]}... -> {self.ground_truth[:40]}..."


class EvaluationRun(models.Model):
    """
    Represents an execution event of a dataset against the project configuration.
    """
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("RUNNING", "Running"),
        ("SUCCESS", "Success"),
        ("FAILED", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="evaluation_runs",
        help_text="The project being evaluated"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING",
        help_text="Current state of the evaluation run"
    )
    decisions_enabled = models.BooleanField(
        default=False,
        help_text="Whether Gemini Decisions API was enabled for this evaluation run"
    )
    error_message = models.TextField(blank=True, help_text="Error details if status is FAILED")

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"Run {self.id} ({self.status}) at {self.started_at}"


class EvaluationResultMetrics(models.Model):
    """
    Stores Ragas scores for individual questions and their aggregated metrics during a run.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(
        EvaluationRun,
        on_delete=models.CASCADE,
        related_name="result_metrics",
        help_text="The evaluation run this result belongs to"
    )
    dataset_item = models.ForeignKey(
        EvaluationDataset,
        on_delete=models.SET_NULL,
        null=True,
        related_name="result_metrics",
        help_text="The reference QA dataset item evaluated"
    )
    context_recall = models.FloatField(null=True, blank=True, help_text="Context Recall score")
    context_precision = models.FloatField(null=True, blank=True, help_text="Context Precision score")
    faithfulness = models.FloatField(null=True, blank=True, help_text="Faithfulness score")
    answer_relevancy = models.FloatField(null=True, blank=True, help_text="Answer Relevancy score")

    def __str__(self) -> str:
        return f"Metrics for item {self.dataset_item_id} inside run {self.run_id}"


class ManualEvaluationRun(models.Model):
    """
    Represents a manual evaluation session for a project.
    """
    SOURCE_CHOICES = [
        ("MANUAL_INPUT", "Manual Input"),
        ("CSV_UPLOAD", "CSV Upload"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="manual_evaluation_runs",
        help_text="The project being evaluated manually"
    )
    source_type = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default="MANUAL_INPUT",
        help_text="Origin of the question set"
    )
    decisions_enabled = models.BooleanField(
        default=False,
        help_text="Whether Gemini Decisions API was enabled for this manual evaluation session"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Manual Run {self.id} for {self.project.display_name} ({self.created_at.strftime('%Y-%m-%d %H:%M')})"


class ManualEvaluationItem(models.Model):
    """
    Individual question-answer pair evaluated manually with Red/Orange/Green ratings.
    """
    RATING_CHOICES = [
        ("UNRATED", "Unrated"),
        ("GREEN", "Good"),
        ("ORANGE", "Needs Improvement"),
        ("RED", "Bad"),
    ]

    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("GENERATING", "Generating"),
        ("GENERATED", "Generated"),
        ("FAILED", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(
        ManualEvaluationRun,
        on_delete=models.CASCADE,
        related_name="items",
        help_text="The manual evaluation run this item belongs to"
    )
    question = models.TextField(help_text="The question to evaluate")
    answer = models.TextField(blank=True, default="", help_text="Generated response from the project RAG API")
    citations = models.JSONField(default=list, blank=True, help_text="List of context texts/sources retrieved for answer")
    rating = models.CharField(
        max_length=20,
        choices=RATING_CHOICES,
        default="UNRATED",
        help_text="Human evaluator score rating"
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING",
        help_text="Answer generation state"
    )
    error_message = models.TextField(blank=True, default="", help_text="Error details if answer generation failed")

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"Manual Item: {self.question[:30]}... ({self.rating})"


class LocalLLMEvaluationRun(models.Model):
    """
    Represents a multi-model benchmark evaluation execution event for locally hosted LLMs.
    """
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("RUNNING", "Running"),
        ("SUCCESS", "Success"),
        ("FAILED", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="local_llm_runs",
        help_text="The project being evaluated against local LLMs"
    )
    models_evaluated = models.JSONField(
        default=list,
        help_text="List of local Ollama model names evaluated in this run"
    )
    dataset_name = models.CharField(
        max_length=255,
        default="Custom Benchmark CSV",
        help_text="Name or source identifier of the benchmark dataset"
    )
    total_questions = models.IntegerField(
        default=0,
        help_text="Total number of evaluated question-answer pairs"
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING",
        help_text="Current state of the local LLM benchmark run"
    )
    decisions_enabled = models.BooleanField(
        default=False,
        help_text="Whether Gemini Decisions API was enabled for this benchmark run"
    )
    best_model = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Model with the highest overall benchmark score"
    )
    best_overall_score = models.FloatField(
        null=True,
        blank=True,
        help_text="Highest overall score (out of 10) achieved across evaluated models"
    )
    summary_scores = models.JSONField(
        default=dict,
        blank=True,
        help_text="Aggregated per-model scorecard metrics breakdown"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(
        blank=True,
        default="",
        help_text="Error details if status is FAILED"
    )

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"Local LLM Benchmark Run {self.id} ({self.status}) for {self.project.display_name}"


class LocalLLMResultMetric(models.Model):
    """
    Stores individual question-level benchmark results and 7-criterion metrics for a local model.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(
        LocalLLMEvaluationRun,
        on_delete=models.CASCADE,
        related_name="item_metrics",
        help_text="The benchmark run this metric belongs to"
    )
    model_name = models.CharField(
        max_length=128,
        help_text="Name of the evaluated local Ollama model"
    )
    question = models.TextField(help_text="Evaluation query")
    ground_truth = models.TextField(help_text="Reference gold-standard answer")
    retrieved_context = models.TextField(
        blank=True,
        default="",
        help_text="Context chunks retrieved from the project for this query"
    )
    model_answer = models.TextField(
        blank=True,
        default="",
        help_text="Response text generated by the local LLM"
    )
    faithfulness = models.FloatField(
        default=0.0,
        help_text="Score out of 10: Grounding in retrieved context without hallucination"
    )
    context_utilization = models.FloatField(
        default=0.0,
        help_text="Score out of 10: Extraction of relevant facts from context"
    )
    citation_accuracy = models.FloatField(
        default=0.0,
        help_text="Score out of 10: Accurate citation of source notes and headings"
    )
    tokens_per_second = models.FloatField(
        default=0.0,
        help_text="Throughput speed in tokens per second"
    )
    reply_time = models.FloatField(
        default=0.0,
        help_text="Total query latency (Time to First Token + generation duration in seconds)"
    )
    instruction_following = models.FloatField(
        default=0.0,
        help_text="Score out of 10: Adherence to prompt format and instructions"
    )
    markdown_compatibility = models.FloatField(
        default=0.0,
        help_text="Score out of 10: Clean markdown formatting without syntax errors"
    )
    overall_score = models.FloatField(
        default=0.0,
        help_text="Exact arithmetic mean score out of 10 across all 7 criteria"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"Metric [{self.model_name}]: {self.question[:40]} (Score: {self.overall_score:.1f}/10)"


# ==============================================================================
# Unified Evaluation & Feedback-Driven Continuous Improvement Models (Sprint Nov2)
# ==============================================================================


class EvalDataset(models.Model):
    """Named, project-scoped evaluation dataset collection."""

    DATASET_TYPES = [
        ("RETRIEVAL", "Retrieval Benchmark"),
        ("GOLDEN_QA", "Golden QA"),
        ("ADVERSARIAL_ABSTENTION", "Adversarial & Abstention"),
        ("REGRESSION", "Regression Suite"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="eval_datasets",
        help_text="The project this evaluation dataset belongs to",
    )
    name = models.CharField(max_length=255, help_text="Human-friendly dataset name")
    dataset_type = models.CharField(
        max_length=32,
        choices=DATASET_TYPES,
        default="GOLDEN_QA",
        db_index=True,
        help_text="Evaluation suite category",
    )
    description = models.TextField(blank=True, default="", help_text="Optional notes on dataset scope")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "dataset_type"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.dataset_type})"


class EvalCase(models.Model):
    """Unified evaluation test case belonging to an EvalDataset."""

    BEHAVIOR_CHOICES = [
        ("ANSWER", "Answer"),
        ("ABSTAIN", "Abstain"),
        ("REFUSE", "Refuse"),
    ]
    SOURCE_CHOICES = [
        ("MANUAL", "Manual"),
        ("CSV_UPLOAD", "CSV Upload"),
        ("FAQ_PARAPHRASED", "FAQ Paraphrased"),
        ("PROD_FEEDBACK", "Production Feedback"),
        ("SYNTHETIC", "Synthetic"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(
        EvalDataset,
        on_delete=models.CASCADE,
        related_name="cases",
        help_text="Parent dataset containing this test case",
    )
    question = models.TextField(help_text="Evaluation query or adversarial probe")
    ground_truth = models.TextField(blank=True, default="", help_text="Optional gold-standard reference answer")
    expected_document_names = models.JSONField(
        default=list,
        blank=True,
        help_text="Expected document names for retrieval benchmarking",
    )
    expected_chunk_ids = models.JSONField(
        default=list,
        blank=True,
        help_text="Optional expected vector chunk IDs for retrieval benchmarking",
    )
    expected_behavior = models.CharField(
        max_length=16,
        choices=BEHAVIOR_CHOICES,
        default="ANSWER",
        help_text="Expected system behavior (ANSWER, ABSTAIN, or REFUSE)",
    )
    source = models.CharField(
        max_length=24,
        choices=SOURCE_CHOICES,
        default="MANUAL",
        help_text="Acquisition source of the test case",
    )
    origin_feedback = models.ForeignKey(
        ChatFeedback,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="promoted_eval_cases",
        help_text="Originating ChatFeedback record when promoted from production feedback",
    )
    is_active = models.BooleanField(default=True, help_text="Whether this case is included in runs")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["dataset", "is_active"]),
        ]

    def __str__(self) -> str:
        return f"[{self.expected_behavior}] {self.question[:50]}"


class EvalRun(models.Model):
    """Unified evaluation run with immutable config snapshot and DB-persisted progress."""

    EVAL_TYPES = [
        ("RETRIEVAL", "Retrieval Only"),
        ("GOLDEN_QA", "Golden QA"),
        ("ADVERSARIAL_ABSTENTION", "Adversarial & Abstention"),
        ("REGRESSION", "Regression Suite"),
    ]
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("RUNNING", "Running"),
        ("SUCCESS", "Success"),
        ("FAILED", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="eval_runs",
        help_text="Project evaluated by this run",
    )
    dataset = models.ForeignKey(
        EvalDataset,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="runs",
        help_text="Target dataset evaluated in this run",
    )
    eval_type = models.CharField(
        max_length=32,
        choices=EVAL_TYPES,
        default="GOLDEN_QA",
        db_index=True,
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING",
        db_index=True,
    )
    total_cases = models.IntegerField(default=0)
    processed_cases = models.IntegerField(default=0)
    current_stage = models.CharField(max_length=255, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    config_snapshot = models.JSONField(
        default=dict,
        blank=True,
        help_text="Snapshot of llm_model, response_mode, use_hyde, decisions_enabled, prompt hash, and top_k",
    )
    summary_metrics = models.JSONField(
        default=dict,
        blank=True,
        help_text="Aggregated KPI summary for fast scorecard rendering and run-over-run diffing",
    )
    triggered_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="triggered_eval_runs",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["project", "-started_at"]),
            models.Index(fields=["project", "eval_type", "status"]),
        ]

    @property
    def progress_pct(self) -> int:
        if not self.total_cases:
            return 100 if self.status == "SUCCESS" else 0
        return min(100, int(round((self.processed_cases / self.total_cases) * 100)))

    def __str__(self) -> str:
        return f"{self.eval_type} Run {str(self.id)[:8]} ({self.status})"


class EvalResult(models.Model):
    """Per-case evaluation outcome for an EvalRun."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(
        EvalRun,
        on_delete=models.CASCADE,
        related_name="results",
    )
    case = models.ForeignKey(
        EvalCase,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="results",
    )
    generated_answer = models.TextField(blank=True, default="")
    retrieved_contexts = models.JSONField(default=list, blank=True)
    hit_at_k = models.FloatField(null=True, blank=True)
    recall_at_k = models.FloatField(null=True, blank=True)
    reciprocal_rank = models.FloatField(null=True, blank=True)
    faithfulness = models.FloatField(null=True, blank=True)
    answer_correctness = models.FloatField(null=True, blank=True)
    context_recall = models.FloatField(null=True, blank=True)
    abstained = models.BooleanField(null=True, blank=True)
    passed = models.BooleanField(default=False)
    regressed = models.BooleanField(default=False)
    judge_rationale = models.TextField(blank=True, default="")
    latency_ms = models.IntegerField(default=0)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["run", "passed"]),
        ]

    def __str__(self) -> str:
        return f"Result ({'PASS' if self.passed else 'FAIL'}) for run {str(self.run_id)[:8]}"


class FeedbackTriage(models.Model):
    """Automated root-cause triage & HITL review queue item for thumbs-down ChatFeedback."""

    TRIAGE_STATUS_CHOICES = [
        ("PENDING", "Pending Triage"),
        ("TRIAGED", "Triaged (Awaiting Review)"),
        ("TRIAGE_FAILED", "Triage Failed (Manual Review)"),
        ("APPROVED", "Approved & Ingested"),
        ("DISMISSED", "Dismissed"),
    ]
    CATEGORY_CHOICES = [
        ("UNCLASSIFIED", "Unclassified"),
        ("KNOWLEDGE_GAP", "Knowledge Gap"),
        ("RETRIEVAL_MISS", "Retrieval Miss"),
        ("GROUNDEDNESS_HALLUCINATION", "Groundedness / Hallucination"),
        ("FALSE_ALARM", "False Alarm"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="feedback_triages",
    )
    feedback = models.OneToOneField(
        ChatFeedback,
        on_delete=models.CASCADE,
        related_name="triage_record",
    )
    trace_id = models.CharField(max_length=100, blank=True, default="", db_index=True)
    triage_status = models.CharField(
        max_length=24,
        choices=TRIAGE_STATUS_CHOICES,
        default="PENDING",
        db_index=True,
    )
    category = models.CharField(
        max_length=32,
        choices=CATEGORY_CHOICES,
        default="UNCLASSIFIED",
        db_index=True,
    )
    confidence = models.FloatField(default=0.0)
    rationale = models.TextField(blank=True, default="")
    retrieved_chunks_snapshot = models.JSONField(default=list, blank=True)
    decision_spans_snapshot = models.JSONField(default=list, blank=True)
    trace_latency_ms = models.IntegerField(default=0)
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_feedback_triages",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "triage_status"]),
            models.Index(fields=["project", "category"]),
        ]

    def __str__(self) -> str:
        return f"Triage [{self.category} / {self.triage_status}] for {self.project.project_id}"


class VerifiedCorrection(models.Model):
    """Human-approved Q&A correction ingested into verified_corrections.md and promoted to REGRESSION."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="verified_corrections",
    )
    triage = models.ForeignKey(
        FeedbackTriage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrections",
    )
    feedback = models.ForeignKey(
        ChatFeedback,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_corrections",
    )
    document = models.ForeignKey(
        Document,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_corrections",
        help_text="Linked verified_corrections.md Document record",
    )
    regression_case = models.ForeignKey(
        EvalCase,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_corrections",
        help_text="Promoted REGRESSION EvalCase",
    )
    question = models.TextField()
    rag_answer = models.TextField(blank=True, default="")
    right_answer = models.TextField()
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_corrections",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    approved_at = models.DateTimeField(auto_now_add=True)
    rolled_back_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-approved_at"]
        indexes = [
            models.Index(fields=["project", "is_active"]),
        ]

    def __str__(self) -> str:
        return f"Correction ({'ACTIVE' if self.is_active else 'ROLLED_BACK'}): {self.question[:50]}"

