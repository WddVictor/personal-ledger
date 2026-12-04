from __future__ import annotations

from .base import FileProbe, ParserSpec, UnsupportedFormat


_REGISTRY: list[ParserSpec] = []


def register_parser(spec: ParserSpec) -> None:
    _REGISTRY.append(spec)


def reset_registry() -> None:
    _REGISTRY.clear()


def select_parser(probe: FileProbe) -> ParserSpec:
    for spec in _REGISTRY:
        if spec.detect(probe):
            return spec
    raise UnsupportedFormat(
        f"unsupported statement format: suffix={probe.suffix!r}"
    )


def registered_parsers() -> list[ParserSpec]:
    return list(_REGISTRY)


__all__ = [
    "ParserSpec",
    "register_parser",
    "registered_parsers",
    "reset_registry",
    "select_parser",
]
