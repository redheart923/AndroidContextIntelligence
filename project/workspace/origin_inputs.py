from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Mapping

from graph.writer import Edge, GraphWriter, Node, OriginContext


class SourceOriginWriter(GraphWriter):
    """Attach only explicit input identities to facts at their write boundary."""

    def __init__(
        self,
        database: Path,
        input_map: Mapping[str, object],
        *,
        source_revision: str = "unknown",
    ) -> None:
        if input_map.get("schema_version") != 1:
            raise ValueError("unsupported origin input map schema")
        capability = input_map.get("capability")
        files = input_map.get("files")
        if not isinstance(capability, str) or not capability:
            raise ValueError("missing origin capability")
        if not isinstance(files, dict):
            raise ValueError("origin files must be an object")
        self.origins: dict[str, OriginContext] = {}
        for source, item in files.items():
            if not isinstance(source, str) or not isinstance(item, dict):
                raise ValueError("invalid origin input entry")
            relative = item.get("relative_path")
            repository = item.get("repository")
            digest = item.get("sha256")
            if not all(isinstance(value, str) and value for value in (relative, repository, digest)):
                raise ValueError("invalid origin input identity")
            normalized = PurePosixPath(relative.replace("\\", "/"))
            if normalized.is_absolute() or ".." in normalized.parts:
                raise ValueError("invalid origin relative path")
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("invalid origin input hash")
            self.origins[source.replace("\\", "/")] = OriginContext(
                capability, repository, normalized.as_posix(), digest,
                str(input_map.get("semantic_profile_version", capability + "/v1")),
                "source_declaration",
            )
        super().__init__(database, source_revision=source_revision)

    def _origin(self, source_path: str | None) -> OriginContext:
        origin = self.origins.get((source_path or "").replace("\\", "/"))
        if origin is None:
            raise ValueError(f"missing origin input: {source_path}")
        return origin

    def upsert_node(self, node: Node, *, origin: OriginContext | None = None) -> None:
        super().upsert_node(node, origin=origin or self._origin(node.source_path))

    def upsert_edge(self, edge: Edge, *, origin: OriginContext | None = None) -> None:
        super().upsert_edge(edge, origin=origin or self._origin(edge.source_path))


def writer_for_inputs(
    database: Path,
    input_map: Mapping[str, object] | None,
    *,
    source_revision: str = "unknown",
) -> GraphWriter:
    if input_map is None:
        return GraphWriter(database, source_revision=source_revision)
    return SourceOriginWriter(database, input_map, source_revision=source_revision)


def load_origin_inputs(path: Path | None, capability: str | None = None) -> dict | None:
    if path is None:
        if capability is not None:
            raise ValueError("origin capability requires an input map")
        return None
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError("origin input map must be an object")
    if capability is not None and result.get("capability") != capability:
        raise ValueError("origin capability does not match input map")
    return result
