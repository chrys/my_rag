"""
Serializers for projects app
"""

import math

from rest_framework import serializers
from .models import Project, SystemPrompt, parse_hybrid_alpha, parse_hybrid_sparse_top_k


HYBRID_SEARCH_FIELDS = [
    'enable_hybrid_search',
    'hybrid_search_alpha',
    'hybrid_sparse_top_k',
    'hybrid_text_search_config',
]

RERANKING_FIELDS = [
    'enable_reranking',
    'reranker_provider',
    'rerank_initial_top_k',
    'rerank_top_n',
    'rerank_min_score',
]


class _HybridSearchValidationMixin:
    """Shared validation for Hybrid Search parameters across Project write serializers."""

    def validate_hybrid_search_alpha(self, value):
        """Validate hybrid_search_alpha via the shared model parser."""
        try:
            return parse_hybrid_alpha(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))

    def validate_hybrid_sparse_top_k(self, value):
        """Validate hybrid_sparse_top_k via the shared model parser."""
        try:
            return parse_hybrid_sparse_top_k(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))

    def validate_hybrid_text_search_config(self, value):
        from src.apps.documents.hybrid_search import VALID_FTS_CONFIGS
        if value not in VALID_FTS_CONFIGS:
            raise serializers.ValidationError(
                "Hybrid text search config must be one of: english, simple, greek, spanish."
            )
        return value

    def validate(self, attrs):
        """Reject Hybrid Search on non-PostgreSQL projects and clear the flag on storage change."""
        target_storage = attrs.get("storage_type", getattr(self.instance, "storage_type", None))
        if target_storage != "postgres":
            if attrs.get("enable_hybrid_search") is True:
                raise serializers.ValidationError({
                    "enable_hybrid_search": "Hybrid Search is only supported for PostgreSQL projects."
                })
            if self.instance is not None and "storage_type" in attrs:
                attrs["enable_hybrid_search"] = False
        return super().validate(attrs)


class _RerankingValidationMixin:
    """Shared validation for Post-Retrieval Reranking parameters across Project write serializers."""

    def validate_reranker_provider(self, value):
        from src.apps.decisions.reranker import VALID_RERANKER_PROVIDERS

        if value not in VALID_RERANKER_PROVIDERS:
            raise serializers.ValidationError("Reranker provider must be one of: decisions, litellm.")
        return value

    def validate_rerank_initial_top_k(self, value):
        try:
            init_k = int(value)
        except (TypeError, ValueError):
            raise serializers.ValidationError("Rerank initial top-K must be an integer between 3 and 50.")
        if not (3 <= init_k <= 50):
            raise serializers.ValidationError("Rerank initial top-K must be between 3 and 50.")
        return init_k

    def validate_rerank_top_n(self, value):
        try:
            top_n = int(value)
        except (TypeError, ValueError):
            raise serializers.ValidationError("Rerank top-N must be an integer between 1 and 20.")
        if not (1 <= top_n <= 20):
            raise serializers.ValidationError("Rerank top-N must be between 1 and 20.")
        return top_n

    def validate_rerank_min_score(self, value):
        try:
            min_score = float(value)
        except (TypeError, ValueError):
            raise serializers.ValidationError("Rerank min score must be a finite number between 0.0 and 4.0.")
        if not math.isfinite(min_score) or not (0.0 <= min_score <= 4.0):
            raise serializers.ValidationError("Rerank min score must be a finite number between 0.0 and 4.0.")
        return min_score

    def validate(self, attrs):
        """Reject Reranking on non-PostgreSQL projects, enforce top_n <= initial_top_k, and clear on storage change."""
        target_storage = attrs.get("storage_type", getattr(self.instance, "storage_type", None))
        if target_storage != "postgres":
            if attrs.get("enable_reranking") is True:
                raise serializers.ValidationError({
                    "enable_reranking": "Post-Retrieval Reranking is only supported for PostgreSQL projects."
                })
            if self.instance is not None and "storage_type" in attrs:
                attrs["enable_reranking"] = False

        effective_init_k = attrs.get(
            "rerank_initial_top_k",
            getattr(self.instance, "rerank_initial_top_k", 15),
        )
        effective_top_n = attrs.get(
            "rerank_top_n",
            getattr(self.instance, "rerank_top_n", 5),
        )
        if effective_top_n > effective_init_k:
            raise serializers.ValidationError({
                "rerank_top_n": "Rerank top-N cannot exceed Rerank initial top-K."
            })
        return super().validate(attrs)


class SystemPromptSerializer(serializers.ModelSerializer):
    """Serializer for SystemPrompt model"""
    
    def validate_content(self, value):
        """Sanitize prompt content"""
        if value and len(value) > 10000:
            raise serializers.ValidationError("System prompt is too long. Max 10000 characters.")
        return value

    class Meta:
        model = SystemPrompt
        fields = ['id', 'project', 'content', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


class ProjectSerializer(serializers.ModelSerializer):
    """Serializer for Project model"""
    system_prompt = SystemPromptSerializer(read_only=True)
    
    class Meta:
        model = Project
        fields = [
            'id', 'project_id', 'display_name', 'storage_type',
            'external_store_id', 'description', 'is_active',
            'embedding_model', 'llm_model', 'disable_thinking',
            *HYBRID_SEARCH_FIELDS,
            *RERANKING_FIELDS,
            'custom_prompt', 'allow_api_custom_prompt',
            'thumbs_down_spike_threshold', 'thumbs_down_min_daily_votes',
            'document_count', 'last_indexed_at', 'created_at',
            'updated_at', 'system_prompt'
        ]
        read_only_fields = ['created_at', 'updated_at', 'document_count', 'last_indexed_at']


class ProjectCreateSerializer(_HybridSearchValidationMixin, _RerankingValidationMixin, serializers.ModelSerializer):
    """Serializer for creating projects"""
    
    class Meta:
        model = Project
        fields = [
            'project_id', 'display_name', 'storage_type', 'description',
            'embedding_model', 'llm_model', 'disable_thinking',
            *HYBRID_SEARCH_FIELDS,
            *RERANKING_FIELDS,
        ]
        
    def validate_storage_type(self, value):
        """Validate storage type"""
        if value == 'local':
            raise serializers.ValidationError("This functionality has not been implemented yet.")
        if value not in ['local', 'google', 'postgres']:
            raise serializers.ValidationError("Storage type must be 'local', 'google', or 'postgres'")
        return value


class ProjectUpdateSerializer(_HybridSearchValidationMixin, _RerankingValidationMixin, serializers.ModelSerializer):
    """Serializer for updating projects"""
    
    class Meta:
        model = Project
        fields = [
            'display_name', 'description', 'is_active',
            'embedding_model', 'llm_model', 'disable_thinking',
            *HYBRID_SEARCH_FIELDS,
            *RERANKING_FIELDS,
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance:
            new_embedding = attrs.get('embedding_model', self.instance.embedding_model)
            if self.instance.embedding_model != new_embedding and (self.instance.document_count > 0 or getattr(self.instance, 'documents', None) and self.instance.documents.exists()):
                raise serializers.ValidationError({"embedding_model": "Embedding model cannot be changed once documents are indexed."})
        return attrs


class ProjectListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing projects"""
    
    class Meta:
        model = Project
        fields = ['id', 'project_id', 'display_name', 'storage_type', 'is_active', 'document_count', 'created_at']
