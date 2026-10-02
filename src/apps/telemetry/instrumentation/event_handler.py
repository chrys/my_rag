"""
Custom LlamaIndex EventHandler for capturing discrete execution payloads:
retrieved context chunks, LLM outputs, token expenditures, and tool exceptions.
"""

from typing import Any, Dict, List
from pydantic import Field
from llama_index.core.instrumentation.event_handlers import BaseEventHandler
from llama_index.core.instrumentation.events.base import BaseEvent


class LlamaIndexTraceEventHandler(BaseEventHandler):
    """
    EventHandler that captures runtime payloads:
    - Retrieved context chunks and similarity scores
    - LLM token usage and generated text
    - Exceptions and tool payloads
    """

    retrieved_chunks: List[Dict[str, Any]] = Field(default_factory=list)
    token_usage: Dict[str, int] = Field(default_factory=lambda: {"prompt": 0, "completion": 0, "total": 0})
    exceptions: List[str] = Field(default_factory=list)

    def handle(self, event: BaseEvent, **kwargs: Any) -> Any:
        event_name = event.class_name()

        # 1. Retrieval chunks
        if "RetrievalEnd" in event_name and hasattr(event, "nodes"):
            for node_with_score in getattr(event, "nodes", []):
                node = getattr(node_with_score, "node", None)
                score = getattr(node_with_score, "score", None)
                if node:
                    text = node.get_content() if hasattr(node, "get_content") else getattr(node, "text", "")
                    meta = getattr(node, "metadata", {}) or {}
                    source = meta.get("file_name") or meta.get("source") or meta.get("document_id") or "Knowledge Store"
                    self.retrieved_chunks.append({
                        "doc_id": getattr(node, "id_", ""),
                        "source": str(source),
                        "text": text[:2000],  # Guard against unbounded string bloat
                        "score": round(float(score), 4) if score is not None else None,
                    })

        # 2. LLM response & token usage
        if "LLM" in event_name and ("End" in event_name):
            response = getattr(event, "response", None)
            if response:
                # Extract raw provider tokens if present in response.raw
                raw = getattr(response, "raw", None)
                if isinstance(raw, dict):
                    usage = raw.get("usage") or {}
                    p = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
                    c = usage.get("completion_tokens") or usage.get("output_tokens") or 0
                    self.token_usage["prompt"] += int(p)
                    self.token_usage["completion"] += int(c)
                    self.token_usage["total"] += int(p + c)

        # 3. Exceptions
        if "Exception" in event_name:
            err = getattr(event, "exception", None)
            if err:
                self.exceptions.append(str(err))

    def pop_payloads(self) -> Dict[str, Any]:
        data = {
            "retrieved_chunks": list(self.retrieved_chunks),
            "token_usage": dict(self.token_usage),
            "exceptions": list(self.exceptions),
        }
        self.retrieved_chunks.clear()
        self.token_usage = {"prompt": 0, "completion": 0, "total": 0}
        self.exceptions.clear()
        return data
