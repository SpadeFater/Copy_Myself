from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from config import EMBEDDING_MODEL_DIR_ENV

LOCAL_EMBEDDING_MODEL_NAME = "bge-small-zh-v1.5-int8"
MAX_SEQUENCE_LENGTH = 512

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_MODEL_FILENAMES = (
    "model.onnx",
    "model_quantized.onnx",
    "onnx/model_quantized.onnx",
    "onnx/model.onnx",
)
_TOKENIZER_FILENAME = "tokenizer.json"


def find_model_files(model_dir: Path) -> tuple[Path, Path] | None:
    model_path = next(
        (model_dir / name for name in _MODEL_FILENAMES if (model_dir / name).is_file()),
        None,
    )
    tokenizer_path = model_dir / _TOKENIZER_FILENAME
    if model_path is None or not tokenizer_path.is_file():
        return None
    return model_path, tokenizer_path


def resolve_local_model_dir(explicit: str | Path | None = None) -> Path:
    override = str(explicit).strip() if explicit is not None else os.getenv(
        EMBEDDING_MODEL_DIR_ENV, ""
    ).strip()
    if override:
        path = Path(override).expanduser()
        return path if path.is_absolute() else _PROJECT_ROOT / path
    candidates = [_PROJECT_ROOT / "models" / LOCAL_EMBEDDING_MODEL_NAME]
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        candidates.append(executable_dir / "models" / LOCAL_EMBEDDING_MODEL_NAME)
        candidates.append(executable_dir / LOCAL_EMBEDDING_MODEL_NAME)
    for candidate in candidates:
        if find_model_files(candidate) is not None:
            return candidate
    return candidates[0]


class LocalEmbeddingClient:
    def __init__(
        self,
        model_dir: str | Path | None = None,
        *,
        model_name: str | None = None,
    ) -> None:
        self.model_dir = resolve_local_model_dir(model_dir)
        self.model_name = model_name or self.model_dir.name or LOCAL_EMBEDDING_MODEL_NAME
        self._tokenizer: Any = None
        self._session: Any = None
        self._input_names: frozenset[str] = frozenset()

    @property
    def model_key(self) -> str:
        return f"local|{self.model_name}"

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        files = find_model_files(self.model_dir)
        if files is None:
            raise RuntimeError(
                f"Local embedding model files not found in {self.model_dir}"
            )
        model_path, tokenizer_path = files
        import onnxruntime
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(tokenizer_path))
        tokenizer.enable_truncation(max_length=MAX_SEQUENCE_LENGTH)
        pad_id = tokenizer.token_to_id("[PAD]")
        tokenizer.enable_padding(pad_id=pad_id if pad_id is not None else 0)
        session = onnxruntime.InferenceSession(
            str(model_path),
            providers=["CPUExecutionProvider"],
        )
        self._tokenizer = tokenizer
        self._session = session
        self._input_names = frozenset(item.name for item in session.get_inputs())

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        self._ensure_loaded()
        import numpy as np

        encodings = self._tokenizer.encode_batch([str(text) for text in texts])
        input_ids = np.array([encoding.ids for encoding in encodings], dtype=np.int64)
        attention_mask = np.array(
            [encoding.attention_mask for encoding in encodings],
            dtype=np.int64,
        )
        feeds: dict[str, Any] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids)
        outputs = self._session.run(None, feeds)
        hidden = np.asarray(outputs[0], dtype=np.float32)
        if hidden.ndim == 3:
            vectors = hidden[:, 0, :]
        elif hidden.ndim == 2:
            vectors = hidden
        else:
            raise RuntimeError("Unexpected local embedding output shape.")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms = np.where(norms > 0, norms, 1.0)
        normalized = vectors / norms
        return normalized.astype(float).tolist()


__all__ = [
    "LOCAL_EMBEDDING_MODEL_NAME",
    "LocalEmbeddingClient",
    "find_model_files",
    "resolve_local_model_dir",
]
