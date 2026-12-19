from __future__ import annotations

import json
import logging
import math
import sqlite3
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from llm.base import EmbeddingClient
from memory.extraction import extract_memory_node
from memory.models import MemoryEdge, MemoryNode

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2

_EXPANDABLE_RELATIONS = frozenset(
    {
        "semantic_similarity",
        "same_project",
        "same_task",
        "preference_relation",
        "support",
    }
)
VECTOR_EDGE_THRESHOLD = 0.75
VECTOR_RETRIEVAL_THRESHOLD = 0.35
EMBEDDING_BATCH_SIZE = 64

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS memory_nodes (
        id TEXT PRIMARY KEY,
        user_input TEXT NOT NULL,
        assistant_response TEXT NOT NULL,
        preference_memory TEXT NOT NULL,
        project_memory TEXT NOT NULL,
        task_memory TEXT NOT NULL,
        episode_memory TEXT NOT NULL,
        summary TEXT NOT NULL,
        tags TEXT NOT NULL,
        importance REAL NOT NULL,
        confidence REAL NOT NULL,
        created_at TEXT NOT NULL,
        session TEXT,
        source TEXT NOT NULL,
        metadata TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS memory_embeddings (
        node_id TEXT PRIMARY KEY,
        model TEXT NOT NULL,
        dim INTEGER NOT NULL,
        vector BLOB NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (node_id) REFERENCES memory_nodes(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS memory_edges (
        from_node TEXT NOT NULL,
        to_node TEXT NOT NULL,
        relation TEXT NOT NULL,
        weight REAL NOT NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (from_node, to_node, relation),
        FOREIGN KEY (from_node) REFERENCES memory_nodes(id) ON DELETE CASCADE,
        FOREIGN KEY (to_node) REFERENCES memory_nodes(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_memory_embeddings_model ON memory_embeddings(model)",
    "CREATE INDEX IF NOT EXISTS idx_memory_edges_from ON memory_edges(from_node)",
    "CREATE INDEX IF NOT EXISTS idx_memory_edges_to ON memory_edges(to_node)",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _embedding_text(node: MemoryNode) -> str:
    parts = (node.user_input.strip(), node.assistant_response.strip())
    return "\n".join(part for part in parts if part)


def _normalize_vector(raw: Any) -> list[float] | None:
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = float(item)
        if not math.isfinite(number):
            return None
        values.append(number)
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0.0:
        return None
    return [value / norm for value in values]


def _pack_vector(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _unpack_vector(blob: Any, dim: int) -> list[float] | None:
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        return None
    if dim <= 0 or len(blob) != dim * 4:
        return None
    try:
        values = list(struct.unpack(f"<{dim}f", bytes(blob)))
    except struct.error:
        return None
    if not all(math.isfinite(value) for value in values):
        return None
    return _normalize_vector(values)


def _dot_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    return max(-1.0, min(1.0, dot))


def _fact_lines(node: MemoryNode) -> list[str]:
    lines: list[str] = []
    preference = node.preference_memory
    preference_parts = [
        *preference.preferences,
        *preference.habits,
        *preference.response_style,
    ]
    if preference.language:
        preference_parts.append(f"语言={preference.language}")
    if preference_parts:
        lines.append("偏好: " + "; ".join(preference_parts))
    project = node.project_memory
    project_parts = [
        *project.facts,
        *project.constraints,
        *project.decisions,
        *project.direction,
    ]
    if project_parts:
        lines.append("项目: " + "; ".join(project_parts))
    task = node.task_memory
    task_parts = [*task.active_tasks, *task.milestones, *task.next_actions]
    if task.status:
        task_parts.append(f"状态={task.status}")
    if task_parts:
        lines.append("任务: " + "; ".join(task_parts))
    return [line.replace("\n", " ")[:240] for line in lines]


class GraphMemoryStore:
    """Local-first SQLite graph store for durable memory nodes and edges."""

    MAX_EDGE_CANDIDATES = 500

    def __init__(
        self,
        path: str | Path,
        *,
        embedder: EmbeddingClient | None = None,
    ) -> None:
        self.path = str(path)
        self._embedder = embedder
        self._is_file_database = self.path != ":memory:"
        if self.path != ":memory:":
            database_path = Path(self.path)
            database_path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path, timeout=10.0)
        self._connection.row_factory = sqlite3.Row
        self._configure_connection()
        self._initialize_schema()

    def _configure_connection(self) -> None:
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        if self._is_file_database:
            self._connection.execute("PRAGMA journal_mode = WAL")

    def _initialize_schema(self) -> None:
        version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION and self._table_exists("memory_nodes"):
            self._backup_before_migration()
            self._rebuild_from_legacy_schema()
        else:
            self._create_schema()
        self._connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._connection.commit()

    def _create_schema(self) -> None:
        for statement in _SCHEMA_STATEMENTS:
            self._connection.execute(statement)

    def _table_exists(self, table_name: str) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def _backup_before_migration(self) -> None:
        if not self._is_file_database:
            return
        database_path = Path(self.path)
        backup_path = database_path.with_name(f"{database_path.name}.v1.bak")
        if backup_path.exists():
            return
        backup_connection = sqlite3.connect(backup_path)
        try:
            self._connection.backup(backup_connection)
        finally:
            backup_connection.close()

    def _rebuild_from_legacy_schema(self) -> None:
        rows = self._connection.execute("SELECT * FROM memory_nodes").fetchall()
        migrated = [self._migrate_node_row(row) for row in rows]
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._connection.execute("DROP TABLE IF EXISTS memory_edges")
            self._connection.execute("DROP TABLE IF EXISTS memory_embeddings")
            self._connection.execute("DROP TABLE IF EXISTS memory_nodes_v1_legacy")
            self._connection.execute(
                "ALTER TABLE memory_nodes RENAME TO memory_nodes_v1_legacy"
            )
            for statement in _SCHEMA_STATEMENTS:
                self._connection.execute(statement)
            self._connection.executemany(
                """
                INSERT INTO memory_nodes (
                    id, user_input, assistant_response,
                    preference_memory, project_memory, task_memory, episode_memory,
                    summary, tags, importance, confidence, created_at,
                    session, source, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                migrated,
            )
            self._connection.execute("DROP TABLE memory_nodes_v1_legacy")
        except Exception:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()

    @staticmethod
    def _migrate_node_row(row: sqlite3.Row) -> tuple[Any, ...]:
        columns = set(row.keys())

        def pick(*names: str, default: Any = None) -> Any:
            for name in names:
                if name not in columns:
                    continue
                value = row[name]
                if value is not None:
                    return value
            return default

        def bucket(name: str) -> str:
            raw = pick(name, f"{name}_json", default="{}")
            if not isinstance(raw, str) or not raw.strip():
                return "{}"
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return "{}"
            return raw if isinstance(parsed, dict) else "{}"

        tags_raw = pick("tags", "tags_json", default="[]")
        if not isinstance(tags_raw, str) or not tags_raw.strip():
            tags_raw = "[]"
        metadata_raw = pick("metadata", default="{}")
        if not isinstance(metadata_raw, str) or not metadata_raw.strip():
            metadata_raw = "{}"
        return (
            pick("id", default=""),
            pick("user_input", default=""),
            pick("assistant_response", default=""),
            bucket("preference_memory"),
            bucket("project_memory"),
            bucket("task_memory"),
            bucket("episode_memory"),
            pick("summary", default=""),
            tags_raw,
            pick("importance", default=0.5),
            pick("confidence", default=0.5),
            pick("created_at", default=_utc_now()),
            pick("session", "session_id"),
            pick("source", default="legacy"),
            metadata_raw,
        )

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> GraphMemoryStore:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def save_exchange(
        self,
        user_input: str,
        assistant_response: str,
        *,
        session: str | None = None,
        source: str = "local",
    ) -> MemoryNode:
        node = extract_memory_node(
            user_input,
            assistant_response,
            session=session,
            source=source,
        )
        return self.save_node(node)

    def save_node(self, node: MemoryNode) -> MemoryNode:
        model_key = self._embedder_key()
        node_embedding = self._embed_text(_embedding_text(node))
        existing_rows = self._connection.execute(
            "SELECT * FROM memory_nodes WHERE id <> ? ORDER BY rowid DESC LIMIT ?",
            (node.id, self.MAX_EDGE_CANDIDATES),
        ).fetchall()
        existing_nodes = [self._node_from_row(row) for row in existing_rows]
        existing_embeddings: dict[str, list[float]] = {}
        backfilled = False
        if node_embedding is not None:
            existing_embeddings, backfilled = self._ensure_embeddings(
                existing_nodes, model_key
            )
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._connection.execute(
                """
                INSERT INTO memory_nodes (
                    id, user_input, assistant_response,
                    preference_memory, project_memory, task_memory, episode_memory,
                    summary, tags, importance, confidence, created_at,
                    session, source, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    user_input = excluded.user_input,
                    assistant_response = excluded.assistant_response,
                    preference_memory = excluded.preference_memory,
                    project_memory = excluded.project_memory,
                    task_memory = excluded.task_memory,
                    episode_memory = excluded.episode_memory,
                    summary = excluded.summary,
                    tags = excluded.tags,
                    importance = excluded.importance,
                    confidence = excluded.confidence,
                    created_at = excluded.created_at,
                    session = excluded.session,
                    source = excluded.source,
                    metadata = excluded.metadata
                """,
                self._node_values(node),
            )
            if node_embedding is not None:
                self._upsert_embedding(node.id, model_key, node_embedding)
            else:
                self._connection.execute(
                    "DELETE FROM memory_embeddings WHERE node_id = ?",
                    (node.id,),
                )
            self._connection.execute(
                "DELETE FROM memory_edges WHERE from_node = ? OR to_node = ?",
                (node.id, node.id),
            )
            for previous in existing_nodes:
                for edge in self._derive_edges(
                    previous,
                    node,
                    existing_embeddings.get(previous.id),
                    node_embedding,
                ):
                    self._insert_edge(edge)
        except Exception:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()
        if backfilled:
            self._rebuild_semantic_edges()
        return node

    def save_edge(self, edge: MemoryEdge) -> MemoryEdge:
        if not isinstance(edge, MemoryEdge):
            raise TypeError("edge must be a MemoryEdge")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._insert_edge(edge)
        except Exception:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()
        return edge

    def get_node(self, node_id: str) -> MemoryNode | None:
        row = self._connection.execute(
            "SELECT * FROM memory_nodes WHERE id = ?",
            (node_id,),
        ).fetchone()
        return self._node_from_row(row) if row is not None else None

    def inspect_node(self, node_id: str) -> MemoryNode | None:
        return self.get_node(node_id)

    def list_nodes(
        self,
        limit: int | None = None,
        *,
        offset: int = 0,
    ) -> list[MemoryNode]:
        if offset < 0:
            raise ValueError("offset must be non-negative")
        query = "SELECT * FROM memory_nodes ORDER BY rowid"
        parameters: list[int] = []
        if limit is not None:
            if limit < 0:
                return []
            query += " LIMIT ? OFFSET ?"
            parameters.extend((limit, offset))
        elif offset:
            query += " LIMIT -1 OFFSET ?"
            parameters.append(offset)
        rows = self._connection.execute(query, parameters).fetchall()
        return [self._node_from_row(row) for row in rows]

    def list_edges(
        self,
        *,
        from_node: str | None = None,
        to_node: str | None = None,
        relation: str | None = None,
    ) -> list[MemoryEdge]:
        clauses: list[str] = []
        parameters: list[str] = []
        if from_node is not None:
            clauses.append("from_node = ?")
            parameters.append(from_node)
        if to_node is not None:
            clauses.append("to_node = ?")
            parameters.append(to_node)
        if relation is not None:
            clauses.append("relation = ?")
            parameters.append(relation)
        query = "SELECT * FROM memory_edges"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY rowid"
        rows = self._connection.execute(query, parameters).fetchall()
        return [self._edge_from_row(row) for row in rows]

    def inspect_edges(self, **filters: str | None) -> list[MemoryEdge]:
        return self.list_edges(**filters)

    def get_edges(self, node_id: str) -> list[MemoryEdge]:
        rows = self._connection.execute(
            "SELECT * FROM memory_edges WHERE from_node = ? OR to_node = ? ORDER BY rowid",
            (node_id, node_id),
        ).fetchall()
        return [self._edge_from_row(row) for row in rows]

    def get_related_nodes(self, node_id: str) -> list[MemoryNode]:
        rows = self._connection.execute(
            """
            SELECT memory_nodes.*
            FROM memory_nodes
            JOIN (
                SELECT to_node AS node_id
                FROM memory_edges
                WHERE from_node = ?
                UNION
                SELECT from_node AS node_id
                FROM memory_edges
                WHERE to_node = ?
            ) AS related_nodes ON related_nodes.node_id = memory_nodes.id
            ORDER BY memory_nodes.created_at DESC, memory_nodes.id ASC
            """,
            (node_id, node_id),
        ).fetchall()
        return [self._node_from_row(row) for row in rows]

    def retrieve(
        self,
        query: str,
        limit: int = 5,
        *,
        expand_relations: bool = True,
    ) -> list[MemoryNode]:
        if limit <= 0:
            return []
        if not isinstance(query, str):
            raise TypeError("query must be a string")

        query_embedding = self._embed_text(query)
        if query_embedding is None:
            return []
        model_key = self._embedder_key()
        stale_nodes = self._nodes_missing_embeddings(model_key)
        if stale_nodes:
            _, backfilled = self._ensure_embeddings(stale_nodes, model_key)
            if backfilled:
                self._rebuild_semantic_edges()

        embedding_rows = self._connection.execute(
            "SELECT node_id, dim, vector FROM memory_embeddings WHERE model = ?",
            (model_key,),
        ).fetchall()
        matched: dict[str, float] = {}
        for row in embedding_rows:
            vector = _unpack_vector(row["vector"], row["dim"])
            if vector is None:
                continue
            similarity = _dot_similarity(query_embedding, vector)
            if similarity >= VECTOR_RETRIEVAL_THRESHOLD:
                matched[row["node_id"]] = similarity
        if not matched:
            return []
        placeholders = ",".join("?" for _ in matched)
        node_rows = self._connection.execute(
            f"SELECT * FROM memory_nodes WHERE id IN ({placeholders}) ORDER BY rowid",
            list(matched),
        ).fetchall()
        nodes_by_id: dict[str, MemoryNode] = {}
        scored: list[tuple[float, int, MemoryNode]] = []
        for index, row in enumerate(node_rows):
            node = self._node_from_row(row)
            nodes_by_id[node.id] = node
            scored.append((matched.get(node.id, 0.0), index, node))
        scored.sort(key=lambda item: (-item[0], -item[2].importance, item[1]))
        if not scored:
            return []

        candidates: dict[str, tuple[float, int, MemoryNode]] = {
            node.id: item for item in scored for node in (item[2],)
        }
        if expand_relations:
            seed_nodes = [item[2] for item in scored[:limit]]
            scores_by_id = {item[2].id: item[0] for item in scored}
            order_by_id = {item[2].id: item[1] for item in scored}
            next_order = len(scored)
            for seed in seed_nodes:
                for edge in self.get_edges(seed.id):
                    if edge.relation not in _EXPANDABLE_RELATIONS:
                        continue
                    related_id = (
                        edge.to_node if edge.from_node == seed.id else edge.from_node
                    )
                    related = nodes_by_id.get(related_id)
                    if related is None:
                        related = self.get_node(related_id)
                        if related is None:
                            continue
                        nodes_by_id[related_id] = related
                    related_score = scores_by_id.get(related.id, 0.0)
                    related_score += edge.weight * 0.25
                    order = order_by_id.get(related.id)
                    if order is None:
                        order = next_order
                        next_order += 1
                        order_by_id[related.id] = order
                    candidates[related.id] = (related_score, order, related)
        ranked = sorted(
            candidates.values(),
            key=lambda item: (-item[0], -item[2].importance, item[1]),
        )
        return [item[2] for item in ranked[:limit]]

    def compose_context(
        self,
        query: str,
        limit: int = 5,
        *,
        expand_relations: bool = True,
        max_chars: int = 4000,
    ) -> str:
        if max_chars <= 0:
            return ""
        nodes = self.retrieve(
            query,
            limit=limit,
            expand_relations=expand_relations,
        )
        parts: list[str] = []
        used = 0
        for node in nodes:
            user = node.user_input.strip().replace("\n", " ")[:180]
            assistant = node.assistant_response.strip().replace("\n", " ")[:240]
            summary = node.summary.strip().replace("\n", " ")[:240]
            header = f"[{node.id}] {summary}"
            facts = _fact_lines(node)
            separator = "\n\n" if parts else ""
            full_part = "\n".join([header, *facts, f"U: {user}", f"A: {assistant}"])
            if used + len(separator) + len(full_part) <= max_chars:
                part = full_part
            elif facts:
                facts_part = "\n".join([header, *facts])
                if used + len(separator) + len(facts_part) > max_chars:
                    break
                part = facts_part
            else:
                break
            parts.append(part)
            used += len(separator) + len(part)
        return "\n\n".join(parts)

    def retrieve_context(
        self,
        query: str,
        limit: int = 5,
        *,
        expand_relations: bool = True,
        max_chars: int = 4000,
    ) -> str:
        return self.compose_context(
            query,
            limit=limit,
            expand_relations=expand_relations,
            max_chars=max_chars,
        )

    def save(self, role: str, content: str) -> None:
        clean_role = role.strip() or "unknown"
        if not content.strip():
            return
        if clean_role.lower() == "assistant":
            self.save_exchange("", content)
        else:
            self.save_exchange(content, "")

    def search(self, query: str, limit: int = 5) -> list[str]:
        if limit <= 0:
            return []
        matches: list[str] = []
        for node in self.retrieve(query, limit=limit):
            if node.user_input:
                matches.append(f"user: {node.user_input}")
            if node.assistant_response:
                matches.append(f"assistant: {node.assistant_response}")
        return matches[:limit]

    def _derive_edges(
        self,
        previous: MemoryNode,
        current: MemoryNode,
        previous_embedding: list[float] | None = None,
        current_embedding: list[float] | None = None,
    ) -> list[MemoryEdge]:
        if previous.id == current.id:
            return []
        if previous_embedding is None or current_embedding is None:
            return []
        similarity = _dot_similarity(previous_embedding, current_embedding)
        if similarity < VECTOR_EDGE_THRESHOLD:
            return []
        return [
            MemoryEdge(
                from_node=previous.id,
                to_node=current.id,
                relation="semantic_similarity",
                weight=min(1.0, max(0.1, similarity)),
                reason=f"embedding cosine similarity {similarity:.3f}",
            )
        ]

    def _embedder_key(self) -> str:
        if self._embedder is None:
            return ""
        key = getattr(self._embedder, "model_key", None)
        if isinstance(key, str) and key.strip():
            return key.strip()
        model = getattr(self._embedder, "model", None)
        if isinstance(model, str) and model.strip():
            return model.strip()
        return "default"

    def _embed_text(self, text: str) -> list[float] | None:
        if self._embedder is None or not text.strip():
            return None
        try:
            vectors = self._embedder.embed([text])
        except Exception as exc:
            logger.warning("Memory embedding request failed: %s", exc)
            return None
        if not isinstance(vectors, list) or not vectors:
            return None
        return _normalize_vector(vectors[0])

    def _nodes_missing_embeddings(self, model_key: str) -> list[MemoryNode]:
        rows = self._connection.execute(
            """
            SELECT n.* FROM memory_nodes AS n
            LEFT JOIN memory_embeddings AS e
                ON e.node_id = n.id AND e.model = ?
            WHERE e.node_id IS NULL
            ORDER BY n.rowid
            """,
            (model_key,),
        ).fetchall()
        return [self._node_from_row(row) for row in rows]

    def _load_stored_embeddings(
        self,
        node_ids: list[str],
    ) -> dict[str, tuple[str, int, Any]]:
        stored: dict[str, tuple[str, int, Any]] = {}
        for start in range(0, len(node_ids), 500):
            chunk = node_ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._connection.execute(
                f"""
                SELECT node_id, model, dim, vector
                FROM memory_embeddings
                WHERE node_id IN ({placeholders})
                """,
                chunk,
            ).fetchall()
            for row in rows:
                stored[row["node_id"]] = (
                    row["model"],
                    row["dim"],
                    row["vector"],
                )
        return stored

    def _ensure_embeddings(
        self,
        nodes: list[MemoryNode],
        model_key: str,
    ) -> tuple[dict[str, list[float]], bool]:
        if self._embedder is None or not nodes:
            return {}, False
        stored = self._load_stored_embeddings([node.id for node in nodes])
        embeddings: dict[str, list[float]] = {}
        missing: list[tuple[MemoryNode, str]] = []
        for node in nodes:
            entry = stored.get(node.id)
            vector = None
            if entry is not None and entry[0] == model_key:
                vector = _unpack_vector(entry[2], entry[1])
            if vector is not None:
                embeddings[node.id] = vector
                continue
            text = _embedding_text(node)
            if text:
                missing.append((node, text))
        if not missing:
            return embeddings, False
        backfilled = False
        for start in range(0, len(missing), EMBEDDING_BATCH_SIZE):
            chunk = missing[start : start + EMBEDDING_BATCH_SIZE]
            texts = [text for _, text in chunk]
            try:
                vectors = self._embedder.embed(texts)
            except Exception as exc:
                logger.warning("Memory embedding request failed: %s", exc)
                break
            if not isinstance(vectors, list):
                break
            updated = False
            for index, (node, _) in enumerate(chunk):
                raw = vectors[index] if index < len(vectors) else None
                vector = _normalize_vector(raw)
                if vector is None:
                    continue
                embeddings[node.id] = vector
                self._upsert_embedding(node.id, model_key, vector)
                updated = True
            if updated:
                backfilled = True
                self._connection.commit()
        return embeddings, backfilled

    def _upsert_embedding(
        self,
        node_id: str,
        model_key: str,
        vector: list[float],
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO memory_embeddings (node_id, model, dim, vector, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                model = excluded.model,
                dim = excluded.dim,
                vector = excluded.vector,
                updated_at = excluded.updated_at
            """,
            (node_id, model_key, len(vector), _pack_vector(vector), _utc_now()),
        )

    def _rebuild_semantic_edges(self) -> None:
        if self._embedder is None:
            return
        model_key = self._embedder_key()
        rows = self._connection.execute(
            "SELECT node_id, dim, vector FROM memory_embeddings WHERE model = ?",
            (model_key,),
        ).fetchall()
        vectors: dict[str, list[float]] = {}
        for row in rows:
            vector = _unpack_vector(row["vector"], row["dim"])
            if vector is not None:
                vectors[row["node_id"]] = vector
        ordered_ids = [
            row["id"]
            for row in self._connection.execute(
                "SELECT id FROM memory_nodes ORDER BY rowid"
            ).fetchall()
            if row["id"] in vectors
        ]
        created_at = _utc_now()
        edges: list[MemoryEdge] = []
        for left_index, left_id in enumerate(ordered_ids):
            left_vector = vectors[left_id]
            for right_id in ordered_ids[left_index + 1 :]:
                similarity = _dot_similarity(left_vector, vectors[right_id])
                if similarity < VECTOR_EDGE_THRESHOLD:
                    continue
                edges.append(
                    MemoryEdge(
                        from_node=left_id,
                        to_node=right_id,
                        relation="semantic_similarity",
                        weight=min(1.0, max(0.1, similarity)),
                        reason=f"embedding cosine similarity {similarity:.3f}",
                        created_at=created_at,
                    )
                )
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._connection.execute(
                "DELETE FROM memory_edges WHERE relation = 'semantic_similarity'"
            )
            for edge in edges:
                self._insert_edge(edge)
        except Exception:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()

    def _insert_edge(self, edge: MemoryEdge) -> None:
        self._connection.execute(
            """
            INSERT OR IGNORE INTO memory_edges (
                from_node, to_node, relation, weight, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                edge.from_node,
                edge.to_node,
                edge.relation,
                edge.weight,
                edge.reason,
                edge.created_at,
            ),
        )

    @staticmethod
    def _node_values(node: MemoryNode) -> tuple[Any, ...]:
        return (
            node.id,
            node.user_input,
            node.assistant_response,
            _json(node.preference_memory.to_dict()),
            _json(node.project_memory.to_dict()),
            _json(node.task_memory.to_dict()),
            _json(node.episode_memory.to_dict()),
            node.summary,
            _json(node.tags),
            node.importance,
            node.confidence,
            node.created_at,
            node.session,
            node.source,
            _json(node.metadata),
        )

    @staticmethod
    def _node_from_row(row: sqlite3.Row) -> MemoryNode:
        node_id = row["id"]
        try:
            return MemoryNode.from_dict(
                {
                    "id": node_id,
                    "user_input": row["user_input"],
                    "assistant_response": row["assistant_response"],
                    "preference_memory": _load_node_bucket_json(
                        row,
                        "preference_memory",
                    ),
                    "project_memory": _load_node_bucket_json(row, "project_memory"),
                    "task_memory": _load_node_bucket_json(row, "task_memory"),
                    "episode_memory": _load_node_bucket_json(row, "episode_memory"),
                    "summary": row["summary"],
                    "tags": _load_node_json(row, "tags"),
                    "importance": row["importance"],
                    "confidence": row["confidence"],
                    "created_at": row["created_at"],
                    "session": row["session"],
                    "source": row["source"],
                    "metadata": _load_node_json(row, "metadata"),
                }
            )
        except ValueError as error:
            message = str(error)
            if message.startswith(f"memory node {node_id}"):
                raise
            raise ValueError(f"memory node {node_id} is invalid: {error}") from error
        except TypeError as error:
            raise ValueError(f"memory node {node_id} is invalid: {error}") from error

    @staticmethod
    def _edge_from_row(row: sqlite3.Row) -> MemoryEdge:
        identity = f"{row['from_node']}->{row['to_node']} {row['relation']}"
        try:
            return MemoryEdge.from_dict(
                {
                    "from_node": row["from_node"],
                    "to_node": row["to_node"],
                    "relation": row["relation"],
                    "weight": row["weight"],
                    "reason": row["reason"],
                    "created_at": row["created_at"],
                }
            )
        except (TypeError, ValueError) as error:
            raise ValueError(f"memory edge {identity} is invalid: {error}") from error


def _load_node_json(row: sqlite3.Row, column: str) -> Any:
    node_id = row["id"]
    try:
        return json.loads(row[column])
    except json.JSONDecodeError as error:
        raise ValueError(
            f"memory node {node_id} column {column} contains invalid JSON: {error}"
        ) from error


def _load_node_bucket_json(row: sqlite3.Row, column: str) -> Any:
    value = _load_node_json(row, column)
    if isinstance(value, list):
        return {}
    return value


__all__ = ["GraphMemoryStore"]
