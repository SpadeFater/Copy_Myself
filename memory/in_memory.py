from __future__ import annotations

import re
from dataclasses import dataclass, field

from memory.extraction import extract_memory_node
from memory.models import MemoryNode


@dataclass
class InMemoryStore:
    _records: list[tuple[str, str]] = field(default_factory=list)
    _nodes: list[MemoryNode] = field(default_factory=list)

    def save(self, role: str, content: str) -> None:
        clean_role = role.strip() or "unknown"
        clean_content = content.strip()
        if clean_content:
            self._records.append((clean_role, clean_content))

    def search(self, query: str, limit: int = 5) -> list[str]:
        needle = query.strip().lower()
        if not needle:
            matches = self._records
        else:
            matches = [
                record
                for record in self._records
                if needle in record[1].lower() or needle in record[0].lower()
            ]
        return [f"{role}: {content}" for role, content in matches[-limit:]]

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
        self._nodes.append(node)
        return node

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
        phrase = query.strip().lower()
        tokens = [token for token in re.findall(r"[\w\u4e00-\u9fff]+", phrase) if token]
        scored: list[tuple[float, int, MemoryNode]] = []
        for index, node in enumerate(self._nodes):
            text = " ".join(
                (
                    node.summary,
                    node.user_input,
                    node.assistant_response,
                    " ".join(node.tags),
                )
            ).lower()
            score = 0.0
            if phrase and phrase in text:
                score += 2.0
            score += sum(1.0 for token in set(tokens) if token in text)
            if score > 0:
                scored.append((score, index, node))
        scored.sort(key=lambda item: (-item[0], -item[2].importance, item[1]))
        return [node for _, _, node in scored[:limit]]
