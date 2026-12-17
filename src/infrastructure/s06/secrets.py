"""Fail-closed secret loading from Docker/host secret files."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class SecretUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class FileSecretStore:
    root: Path

    def __init__(self, root: str | Path):
        object.__setattr__(self, "root", Path(root).resolve())

    def read(self, name: str, *, minimum_bytes: int = 32) -> bytes:
        if not name or any(part in name for part in ("/", "\\", "..")):
            raise SecretUnavailable("invalid secret identifier")
        path = (self.root / name).resolve()
        if path.parent != self.root or not path.is_file():
            raise SecretUnavailable(f"required secret is unavailable: {name}")
        value = path.read_bytes().strip()
        if len(value) < minimum_bytes:
            raise SecretUnavailable(f"secret does not meet minimum strength: {name}")
        return value

    def inventory_redacted(self, names: list[str]) -> list[dict]:
        result = []
        for name in names:
            try:
                self.read(name)
                state = "PRESENT"
            except SecretUnavailable:
                state = "MISSING"
            result.append({"secret_id": name, "state": state, "value": "REDACTED"})
        return result
