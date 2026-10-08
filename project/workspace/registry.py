from __future__ import annotations
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from .models import ParserSpec

CAPABILITY_QUALITIES = {"semantic", "heuristic", "tags_only"}

BUILTINS = {
    "java": ParserSpec("java", "java_symbol_importer", True,
        ("symbols", "inheritance", "service_registration", "permission_semantics")),
    "aidl": ParserSpec("aidl", "aidl_binder_importer", True, ("symbols", "binder")),
}


@dataclass(frozen=True)
class IncrementalCapabilitySpec:
    capability: str
    incremental_scope: Literal["file", "repository", "capability"]
    source_languages: tuple[str, ...]
    dependency_capabilities: tuple[str, ...]
    semantic_profile_version: str


class ParserRegistry(dict[str, ParserSpec]):
    def __init__(
        self,
        values: dict[str, ParserSpec] | None = None,
        *,
        incremental_capabilities: dict[str, IncrementalCapabilitySpec] | None = None,
        identity_codec_version: str = "fact-uri/v1",
    ) -> None:
        super().__init__(values or {})
        self.incremental_capabilities = incremental_capabilities or {}
        self.identity_codec_version = identity_codec_version

    def parser_for(self, language: str, capability: str) -> ParserSpec | None:
        value = self.get(language)
        if not value or value.implementation_for(capability) is None:
            return None
        return value


def load_parser_registry(path: Path) -> ParserRegistry:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    result = ParserRegistry(BUILTINS)
    for language, item in data.get("parsers", {}).items():
        capabilities = item.get("capabilities", [])
        if not isinstance(capabilities, list) or not all(isinstance(x, str) for x in capabilities):
            raise ValueError(f"invalid capabilities for {language}")
        quality = item.get("capability_quality", {})
        if not isinstance(quality, dict):
            raise ValueError(f"invalid capability quality for {language}")
        unknown = sorted(set(quality) - set(capabilities))
        invalid = sorted(
            key for key, value in quality.items()
            if not isinstance(value, str) or value not in CAPABILITY_QUALITIES
        )
        if unknown:
            raise ValueError(
                f"quality declared for unsupported capability in {language}: "
                + ", ".join(unknown)
            )
        if invalid:
            raise ValueError(
                f"invalid capability quality for {language}: " + ", ".join(invalid)
            )
        evidence = item.get("capability_evidence", {})
        if not isinstance(evidence, dict):
            raise ValueError(f"invalid capability evidence for {language}")
        unknown_evidence = sorted(set(evidence) - set(capabilities))
        invalid_evidence = sorted(
            key for key, value in evidence.items()
            if not isinstance(value, list)
            or not value
            or not all(isinstance(entry, str) and entry for entry in value)
        )
        if unknown_evidence:
            raise ValueError(
                f"evidence declared for unsupported capability in {language}: "
                + ", ".join(unknown_evidence)
            )
        if invalid_evidence:
            raise ValueError(
                f"invalid capability evidence for {language}: "
                + ", ".join(invalid_evidence)
            )
        implementations = item.get("capability_implementations", {})
        if not isinstance(implementations, dict):
            raise ValueError(
                f"invalid capability implementations for {language}"
            )
        unknown_implementations = sorted(
            set(implementations) - set(capabilities)
        )
        invalid_implementations = sorted(
            key
            for key, value in implementations.items()
            if not isinstance(value, str) or not value
        )
        if unknown_implementations:
            raise ValueError(
                f"implementation declared for unsupported capability in "
                f"{language}: " + ", ".join(unknown_implementations)
            )
        if invalid_implementations:
            raise ValueError(
                f"invalid capability implementation for {language}: "
                + ", ".join(invalid_implementations)
            )
        result[language] = ParserSpec(language=language,
            implementation=str(item.get("implementation", "")),
            enabled=bool(item.get("enabled", False)), capabilities=tuple(capabilities),
            capability_quality=tuple(sorted(quality.items())),
            capability_evidence=tuple(
                sorted((key, tuple(value)) for key, value in evidence.items())
            ),
            capability_implementations=tuple(
                sorted(implementations.items())
            ))
    incremental = data.get("incremental", {})
    if not isinstance(incremental, dict):
        raise ValueError("invalid incremental registry metadata")
    identity_codec_version = incremental.get(
        "identity_codec_version", "fact-uri/v1"
    )
    if not isinstance(identity_codec_version, str) or not identity_codec_version:
        raise ValueError("invalid identity codec version")
    raw_capabilities = incremental.get("capabilities", {})
    if not isinstance(raw_capabilities, dict):
        raise ValueError("invalid incremental capabilities")
    capabilities: dict[str, IncrementalCapabilitySpec] = {}
    for capability, item in raw_capabilities.items():
        if not isinstance(item, dict):
            raise ValueError(f"invalid incremental capability: {capability}")
        scope = item.get("incremental_scope")
        languages = item.get("source_languages")
        dependencies = item.get("dependency_capabilities", [])
        profile = item.get("semantic_profile_version")
        if scope not in {"file", "repository", "capability"}:
            raise ValueError(f"invalid incremental scope for {capability}")
        if (
            not isinstance(languages, list)
            or not languages
            or not all(isinstance(value, str) and value for value in languages)
        ):
            raise ValueError(f"invalid source languages for {capability}")
        unknown_languages = sorted(set(languages) - set(result))
        if unknown_languages:
            raise ValueError(
                f"unknown source language for {capability}: "
                + ", ".join(unknown_languages)
            )
        if (
            not isinstance(dependencies, list)
            or not all(isinstance(value, str) and value for value in dependencies)
        ):
            raise ValueError(f"invalid dependency capabilities for {capability}")
        if not isinstance(profile, str) or not profile:
            raise ValueError(f"invalid semantic profile for {capability}")
        capabilities[capability] = IncrementalCapabilitySpec(
            capability=capability,
            incremental_scope=scope,
            source_languages=tuple(sorted(set(languages))),
            dependency_capabilities=tuple(sorted(set(dependencies))),
            semantic_profile_version=profile,
        )
    known_capabilities = set(capabilities)
    for capability, spec in capabilities.items():
        unknown_dependencies = sorted(
            set(spec.dependency_capabilities) - known_capabilities
        )
        if unknown_dependencies:
            raise ValueError(
                f"unknown dependency capability for {capability}: "
                + ", ".join(unknown_dependencies)
            )
    result.incremental_capabilities = capabilities
    result.identity_codec_version = identity_codec_version
    return result
