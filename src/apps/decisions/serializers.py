"""DRF serializers for Gemini Decisions API configuration."""

from typing import Any, Dict

from rest_framework import serializers

from src.apps.decisions.models import ProjectDecisionConfig


class ProjectDecisionConfigSerializer(serializers.ModelSerializer):
    """Serializer for per-project Gemini Decisions API toggles, thresholds, and taxonomy enums."""

    project_id = serializers.CharField(source="project.project_id", read_only=True)

    class Meta:
        model = ProjectDecisionConfig
        fields = [
            "id",
            "project_id",
            "is_enabled",
            "enable_batch_metadata_tagging",
            "enable_chunk_quality_filter",
            "chunk_quality_threshold",
            "enable_pre_retrieval_filters",
            "metadata_filter_confidence",
            "enable_ambiguity_check",
            "ambiguity_threshold",
            "enable_crag_gate",
            "crag_sufficiency_threshold",
            "enable_crag_web_fallback",
            "enable_groundedness_check",
            "groundedness_threshold",
            "citation_accuracy_threshold",
            "enable_injection_shield",
            "injection_threshold",
            "document_category_choices",
            "target_audience_choices",
            "sensitivity_level_choices",
            "applicable_jurisdiction_choices",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "project_id", "created_at", "updated_at"]

    def _validate_taxonomy_dict(self, value: Any, field_name: str) -> Dict[str, str]:
        if not isinstance(value, dict) or len(value) < 2:
            raise serializers.ValidationError(
                f"{field_name} must be a JSON object mapping at least 2 enum keys to descriptions."
            )
        if len(value) > 254:
            raise serializers.ValidationError(
                f"{field_name} supports at most 254 enum options (reserving 1 slot for 'any')."
            )
        cleaned: Dict[str, str] = {}
        for k, v in value.items():
            key_str = str(k).strip()
            if not key_str or key_str == "any":
                raise serializers.ValidationError(
                    f"{field_name} keys must be non-empty and cannot use the reserved key 'any'."
                )
            cleaned[key_str] = str(v).strip()
        return cleaned

    def validate_document_category_choices(self, value):
        return self._validate_taxonomy_dict(value, "document_category_choices")

    def validate_target_audience_choices(self, value):
        return self._validate_taxonomy_dict(value, "target_audience_choices")

    def validate_sensitivity_level_choices(self, value):
        return self._validate_taxonomy_dict(value, "sensitivity_level_choices")

    def validate_applicable_jurisdiction_choices(self, value):
        return self._validate_taxonomy_dict(value, "applicable_jurisdiction_choices")

    def validate_chunk_quality_threshold(self, value):
        if not (0.0 <= float(value) <= 4.0):
            raise serializers.ValidationError("chunk_quality_threshold must be between 0.0 and 4.0.")
        return float(value)

    def validate_ambiguity_threshold(self, value):
        if not (0.0 <= float(value) <= 4.0):
            raise serializers.ValidationError("ambiguity_threshold must be between 0.0 and 4.0.")
        return float(value)

    def validate_citation_accuracy_threshold(self, value):
        if not (0.0 <= float(value) <= 4.0):
            raise serializers.ValidationError("citation_accuracy_threshold must be between 0.0 and 4.0.")
        return float(value)

    def validate_metadata_filter_confidence(self, value):
        if not (0.0 <= float(value) <= 1.0):
            raise serializers.ValidationError("metadata_filter_confidence must be between 0.0 and 1.0.")
        return float(value)

    def validate_crag_sufficiency_threshold(self, value):
        if not (0.0 <= float(value) <= 1.0):
            raise serializers.ValidationError("crag_sufficiency_threshold must be between 0.0 and 1.0.")
        return float(value)

    def validate_groundedness_threshold(self, value):
        if not (0.0 <= float(value) <= 1.0):
            raise serializers.ValidationError("groundedness_threshold must be between 0.0 and 1.0.")
        return float(value)

    def validate_injection_threshold(self, value):
        if not (0.0 <= float(value) <= 1.0):
            raise serializers.ValidationError("injection_threshold must be between 0.0 and 1.0.")
        return float(value)
