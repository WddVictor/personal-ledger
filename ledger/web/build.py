from __future__ import annotations

from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def build_id() -> str:
    """Hash the ledger code and web assets so a running server can be versioned."""
    ledger = ROOT / "ledger"
    files: set[Path] = {
        path
        for path in ledger.rglob("*.py")
        if "__pycache__" not in path.parts
    }
    for name in ("rules.toml",):
        path = ledger / name
        if path.is_file():
            files.add(path)
    web = ledger / "web"
    for path in web.iterdir():
        if path.is_file() and path.name != ".DS_Store":
            files.add(path)
    pyproject = ROOT / "pyproject.toml"
    if pyproject.is_file():
        files.add(pyproject)

    digest = sha256()
    for path in sorted(files, key=lambda item: item.relative_to(ROOT).as_posix()):
        digest.update(path.relative_to(ROOT).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


__all__ = ["build_id"]
