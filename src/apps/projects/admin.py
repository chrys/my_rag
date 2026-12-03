from django import forms
from django.contrib import admin
from django.contrib.admin import ModelAdmin
from src.apps.my_rag_project.admin import custom_admin_site
from .models import Project, SystemPrompt


DECISION_FORM_FIELD_MAP = {
    "decisions_is_enabled": "is_enabled",
    "decisions_enable_batch_metadata_tagging": "enable_batch_metadata_tagging",
    "decisions_enable_chunk_quality_filter": "enable_chunk_quality_filter",
    "decisions_chunk_quality_threshold": "chunk_quality_threshold",
    "decisions_enable_pre_retrieval_filters": "enable_pre_retrieval_filters",
    "decisions_metadata_filter_confidence": "metadata_filter_confidence",
    "decisions_enable_ambiguity_check": "enable_ambiguity_check",
    "decisions_ambiguity_threshold": "ambiguity_threshold",
    "decisions_enable_crag_gate": "enable_crag_gate",
    "decisions_crag_sufficiency_threshold": "crag_sufficiency_threshold",
    "decisions_enable_crag_web_fallback": "enable_crag_web_fallback",
    "decisions_enable_groundedness_check": "enable_groundedness_check",
    "decisions_groundedness_threshold": "groundedness_threshold",
    "decisions_citation_accuracy_threshold": "citation_accuracy_threshold",
    "decisions_enable_injection_shield": "enable_injection_shield",
    "decisions_injection_threshold": "injection_threshold",
}

_OPTIONAL_PARAMETER_DEFAULTS = (
    ("thumbs_down_spike_threshold", 20.0),
    ("thumbs_down_min_daily_votes", 5),
    ("hybrid_search_alpha", 0.5),
    ("hybrid_sparse_top_k", 10),
    ("hybrid_text_search_config", "english"),
    ("reranker_provider", "decisions"),
    ("rerank_initial_top_k", 15),
    ("rerank_top_n", 5),
    ("rerank_min_score", 1.5),
)


class ProjectAdminForm(forms.ModelForm):
    custom_prompt_text = forms.CharField(
        widget=forms.Textarea(attrs={
            'rows': 8,
            'placeholder': 'Enter system prompt rules, instructions, or role definition...',
            'style': 'width: 100%; font-family: monospace;',
        }),
        required=False,
        label="Custom Prompt Text",
        help_text="Custom system prompt content applied to chat queries when custom prompt is enabled."
    )
    decisions_is_enabled = forms.BooleanField(
        required=False,
        initial=True,
        label="Enable Gemini Decisions API (Master Switch)",
        help_text="Toggle all Gemini Decisions API gates on or off for this Postgres project.",
    )
    decisions_enable_batch_metadata_tagging = forms.BooleanField(
        required=False,
        initial=True,
        label="2.1 Batch Metadata Tagging",
    )
    decisions_enable_chunk_quality_filter = forms.BooleanField(
        required=False,
        initial=True,
        label="2.2 Chunk Quality Filter",
    )
    decisions_chunk_quality_threshold = forms.FloatField(
        required=False,
        initial=2.2,
        min_value=0.0,
        max_value=4.0,
        label="Chunk Quality Threshold (0-4)",
    )
    decisions_enable_pre_retrieval_filters = forms.BooleanField(
        required=False,
        initial=True,
        label="2.3 Pre-Retrieval Metadata Filters",
    )
    decisions_metadata_filter_confidence = forms.FloatField(
        required=False,
        initial=0.60,
        min_value=0.0,
        max_value=1.0,
        label="Filter Min Confidence (0-1)",
    )
    decisions_enable_ambiguity_check = forms.BooleanField(
        required=False,
        initial=True,
        label="2.4 Ambiguity Clarification Gate",
    )
    decisions_ambiguity_threshold = forms.FloatField(
        required=False,
        initial=1.5,
        min_value=0.0,
        max_value=4.0,
        label="Ambiguity Threshold (0-4)",
    )
    decisions_enable_crag_gate = forms.BooleanField(
        required=False,
        initial=True,
        label="2.5 CRAG Sufficiency Gate",
    )
    decisions_crag_sufficiency_threshold = forms.FloatField(
        required=False,
        initial=0.70,
        min_value=0.0,
        max_value=1.0,
        label="CRAG Sufficiency Threshold (0-1)",
    )
    decisions_enable_crag_web_fallback = forms.BooleanField(
        required=False,
        initial=False,
        label="2.5 CRAG Web Search Fallback",
    )
    decisions_enable_groundedness_check = forms.BooleanField(
        required=False,
        initial=True,
        label="2.6 Pre-Flight Groundedness Gate",
    )
    decisions_groundedness_threshold = forms.FloatField(
        required=False,
        initial=0.70,
        min_value=0.0,
        max_value=1.0,
        label="Groundedness Threshold (0-1)",
    )
    decisions_citation_accuracy_threshold = forms.FloatField(
        required=False,
        initial=2.0,
        min_value=0.0,
        max_value=4.0,
        label="Citation Accuracy Threshold (0-4)",
    )
    decisions_enable_injection_shield = forms.BooleanField(
        required=False,
        initial=True,
        label="2.7 Prompt Injection Shield",
    )
    decisions_injection_threshold = forms.FloatField(
        required=False,
        initial=0.70,
        min_value=0.0,
        max_value=1.0,
        label="Injection Shield Threshold (0-1)",
    )

    class Meta:
        model = Project
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for fname, _ in _OPTIONAL_PARAMETER_DEFAULTS:
            if fname in self.fields:
                self.fields[fname].required = False
        if self.instance and self.instance.pk:
            prompt_obj = SystemPrompt.objects.filter(project=self.instance).first()
            if prompt_obj:
                self.fields['custom_prompt_text'].initial = prompt_obj.content

            if self.instance.storage_type == "postgres":
                from src.apps.decisions.models import ProjectDecisionConfig
                cfg = ProjectDecisionConfig.get_for_project(self.instance)
                for form_field, model_field in DECISION_FORM_FIELD_MAP.items():
                    if form_field in self.fields:
                        self.fields[form_field].initial = getattr(cfg, model_field)

            # Check if project already has indexed sources
            has_sources = (self.instance.document_count > 0) or self.instance.documents.exists()
            if has_sources:
                locked_fields = ['embedding_model']
                for field_name in locked_fields:
                    if field_name in self.fields:
                        self.fields[field_name].disabled = True
                        self.fields[field_name].help_text = (
                            "🔒 Locked: Cannot be changed after the first source has been indexed."
                        )

    def clean(self):
        cleaned_data = super().clean()
        for fname, default in _OPTIONAL_PARAMETER_DEFAULTS:
            if cleaned_data.get(fname) in (None, ""):
                cleaned_data[fname] = getattr(self.instance, fname, default)
        storage_type = cleaned_data.get('storage_type')
        if storage_type != 'postgres':
            cleaned_data['enable_hybrid_search'] = False
            cleaned_data['enable_reranking'] = False
        if storage_type == 'google':
            cleaned_data['use_hyde'] = False
            cleaned_data['response_mode'] = 'compact'
            cleaned_data['embedding_model'] = 'models/gemini-embedding-001'

        custom_prompt = cleaned_data.get('custom_prompt', False)
        prompt_text = cleaned_data.get('custom_prompt_text', '').strip()
        if prompt_text and not custom_prompt:
            cleaned_data['custom_prompt'] = True
            self.instance.custom_prompt = True
            custom_prompt = True

        if not custom_prompt:
            cleaned_data['allow_api_custom_prompt'] = False
            self.instance.allow_api_custom_prompt = False
        return cleaned_data

    def save(self, commit=True):
        project = super().save(commit=commit)
        custom_prompt = self.cleaned_data.get('custom_prompt', False)
        prompt_text = self.cleaned_data.get('custom_prompt_text', '').strip()

        if commit:
            self._save_system_prompt(project, custom_prompt, prompt_text)
            self._save_decision_config(project)
        else:
            original_save_m2m = self.save_m2m
            def save_m2m():
                original_save_m2m()
                self._save_system_prompt(project, custom_prompt, prompt_text)
                self._save_decision_config(project)
            self.save_m2m = save_m2m

        return project

    def _save_decision_config(self, project):
        if project.storage_type != "postgres":
            return
        if not any(key.startswith("decisions_") for key in (self.data or {})):
            return
        from src.apps.decisions.models import ProjectDecisionConfig

        cfg = ProjectDecisionConfig.get_for_project(project)
        for form_field, model_field in DECISION_FORM_FIELD_MAP.items():
            val = self.cleaned_data.get(form_field)
            if isinstance(getattr(cfg, model_field), bool):
                setattr(cfg, model_field, bool(val))
            elif val is not None:
                setattr(cfg, model_field, float(val))
        cfg.save()

    def _save_system_prompt(self, project, enabled, prompt_text):
        if enabled and prompt_text:
            SystemPrompt.objects.update_or_create(
                project=project,
                defaults={'content': prompt_text}
            )
        elif not enabled:
            # When custom prompt is disabled, keep system prompt or delete as needed
            pass


@admin.register(Project, site=custom_admin_site)
class ProjectAdmin(ModelAdmin):
    form = ProjectAdminForm
    list_display = ("display_name", "storage_type", "document_count", "created_at", "is_active")
    list_filter = ("storage_type", "is_active", "created_at")
    search_fields = ("display_name", "project_id", "external_store_id")
    readonly_fields = ("project_id", "created_at", "updated_at", "document_uploader_and_list", "api_key_manager", "feedback_manager")
    fieldsets = (
        (
            "Parameters",
            {
                "classes": ("tab",),
                "fields": (
                    "project_id",
                    "display_name",
                    "storage_type",
                    "response_mode",
                    "use_hyde",
                    "enable_hybrid_search",
                    "hybrid_search_alpha",
                    "hybrid_sparse_top_k",
                    "hybrid_text_search_config",
                    "enable_reranking",
                    "reranker_provider",
                    "rerank_initial_top_k",
                    "rerank_top_n",
                    "rerank_min_score",
                    "description",
                    "is_active",
                    "embedding_model",
                    "llm_model",
                    "disable_thinking",
                    "thumbs_down_spike_threshold",
                    "thumbs_down_min_daily_votes",
                ),
            },
        ),
        (
            "Prompt",
            {
                "classes": ("tab",),
                "fields": (
                    "custom_prompt",
                    "allow_api_custom_prompt",
                    "custom_prompt_text",
                ),
            },
        ),
        (
            "Sources",
            {
                "classes": ("tab",),
                "fields": (
                    "external_store_id",
                    "document_count",
                    "last_indexed_at",
                    "created_at",
                    "updated_at",
                    "document_uploader_and_list",
                ),
            },
        ),
        (
            "API Keys",
            {
                "classes": ("tab",),
                "fields": (
                    "api_key_manager",
                ),
            },
        ),
        (
            "Feedback",
            {
                "classes": ("tab",),
                "fields": (
                    "feedback_manager",
                ),
            },
        ),
        (
            "Decisions API",
            {
                "classes": ("tab",),
                "fields": tuple(DECISION_FORM_FIELD_MAP.keys()),
            },
        ),
    )

    class Media:
        js = ("admin/js/custom_prompt_toggle.js",)

    def document_uploader_and_list(self, obj):
        """
        Custom admin field to render the document uploader and document list manager 
        using HTMX dynamic endpoints inside the Sources tab.
        """
        if not obj or not obj.id:
            return "Please save the project first to manage documents."
        from django.template.loader import render_to_string
        from django.utils.safestring import mark_safe
        return mark_safe(render_to_string("admin/projects/project_sources_tab.html", {"project": obj}))
    document_uploader_and_list.short_description = "Document Manager"

    def api_key_manager(self, obj):
        """
        Custom admin field to render the project-scoped API key manager 
        using HTMX dynamic endpoints inside the API Keys tab.
        """
        if not obj or not obj.id:
            return "Please save the project first to manage API keys."
        from django.template.loader import render_to_string
        from django.utils.safestring import mark_safe
        return mark_safe(render_to_string("admin/projects/project_apikey_tab.html", {"project": obj}))
    api_key_manager.short_description = "API Key Manager"

    def save_model(self, request, obj, form, change):
        """Run save-time Hybrid Search schema synchronization and warn on failure."""
        from django.contrib import messages
        from src.apps.projects.hybrid_services import sync_project_hybrid_schema

        previous_config = (
            Project.objects.filter(pk=obj.pk).values_list("hybrid_text_search_config", flat=True).first()
            if change and obj.pk
            else None
        )
        super().save_model(request, obj, form, change)
        info_msg, warn_msg = sync_project_hybrid_schema(obj, previous_config=previous_config)
        if warn_msg:
            self.message_user(request, warn_msg, level=messages.WARNING)
        elif info_msg:
            self.message_user(request, info_msg, level=messages.INFO)

    def feedback_manager(self, obj):
        """
        Custom admin field to render customer feedback and ratings 
        using HTMX dynamic endpoints inside the Feedback tab.
        """
        if not obj or not obj.id:
            return "Please save the project first to view feedback."
        from django.template.loader import render_to_string
        from django.utils.safestring import mark_safe
        return mark_safe(render_to_string("admin/projects/project_feedback_tab.html", {"project": obj}))
    feedback_manager.short_description = "Feedback Manager"


@admin.register(SystemPrompt, site=custom_admin_site)
class SystemPromptAdmin(ModelAdmin):
    list_display = ("project", "created_at", "updated_at")
    list_filter = ("created_at",)
    search_fields = ("project__display_name",)
    readonly_fields = ("created_at", "updated_at")


try:
    admin.site.register(Project, ProjectAdmin)
    admin.site.register(SystemPrompt, SystemPromptAdmin)
except admin.sites.AlreadyRegistered:
    pass

