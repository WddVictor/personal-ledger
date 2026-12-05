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
    if probe.suffix == ".pdf":
        raise UnsupportedFormat(
            "未识别的 PDF 账单版式；当前支持招行储蓄卡流水和信用卡对账单。"
            "新银行/新版式需要新增 layout。"
        )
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
