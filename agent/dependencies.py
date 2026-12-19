from __future__ import annotations

import logging
import os
from pathlib import Path

from config import load_embedding_settings, load_settings
from llm.base import EmbeddingClient, ModelClient
from llm.embeddings import OpenAICompatibleEmbeddingClient
from llm.local_embedding import LocalEmbeddingClient, find_model_files
from llm.openai_compatible import OpenAICompatibleClient
from memory import GraphMemoryStore

logger = logging.getLogger(__name__)

MEMORY_PATH_ENV = "COPY_MYSELF_MEMORY_PATH"
EMBEDDING_MODEL_ENV = "COPY_MYSELF_EMBEDDING_MODEL"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MEMORY_PATH = PROJECT_ROOT / "memoryGraphData" / "memory_graph.sqlite3"


def build_model_client() -> ModelClient | None:
    settings = load_settings()
    for provider in settings.model.providers:
        if provider.enabled:
            return OpenAICompatibleClient(provider)
    return None


def build_embedding_client() -> EmbeddingClient | None:
    settings = load_settings()
    embedding_settings = load_embedding_settings()
    if embedding_settings.backend == "local":
        local_client = LocalEmbeddingClient(embedding_settings.local_model_dir or None)
        if find_model_files(local_client.model_dir) is not None:
            return local_client
        logger.warning(
            "Local embedding model files not found in %s; falling back to remote embedding provider.",
            local_client.model_dir,
        )
    override = os.getenv(EMBEDDING_MODEL_ENV, "").strip()
    for provider in settings.model.providers:
        if not provider.enabled:
            continue
        model_name = override or provider.embedding_model
        if model_name:
            return OpenAICompatibleEmbeddingClient(provider, model_name=model_name)
    return None


def default_memory_path() -> Path:
    override = os.getenv(MEMORY_PATH_ENV)
    if not override:
        return DEFAULT_MEMORY_PATH
    override_path = Path(override).expanduser()
    return override_path if override_path.is_absolute() else PROJECT_ROOT / override_path


def create_default_memory_store() -> GraphMemoryStore:
    return GraphMemoryStore(default_memory_path(), embedder=build_embedding_client())
