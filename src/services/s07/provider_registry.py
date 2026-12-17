"""Provider registry whose capability state reflects actual configuration."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable


class ProviderState(StrEnum):
    DISABLED = "DISABLED"
    AVAILABLE = "AVAILABLE"
    ERROR = "ERROR"


@dataclass(frozen=True)
class ProviderCapability:
    name: str
    state: ProviderState
    reason: str = ""


class ProviderRegistry:
    def __init__(self):
        self._adapters: dict[str, Callable[[Any], Any]] = {}
        self._states: dict[str, ProviderCapability] = {}

    def register(self, name: str, adapter: Callable[[Any], Any], *, enabled: bool = False,
                 reason: str = "not configured"):
        key = name.strip().casefold()
        if not key:
            raise ValueError("provider name is required")
        if not callable(adapter):
            raise TypeError("adapter must be callable")
        self._adapters[key] = adapter
        self._states[key] = ProviderCapability(
            name=key,
            state=ProviderState.AVAILABLE if enabled else ProviderState.DISABLED,
            reason="" if enabled else reason,
        )

    def capability(self, name: str) -> ProviderCapability:
        key = name.strip().casefold()
        return self._states.get(
            key,
            ProviderCapability(name=key, state=ProviderState.DISABLED,
                               reason="adapter not registered"),
        )

    def parse(self, name: str, payload):
        key = name.strip().casefold()
        capability = self.capability(key)
        if capability.state != ProviderState.AVAILABLE:
            raise RuntimeError(f"provider {key} is {capability.state}: {capability.reason}")
        try:
            return self._adapters[key](payload)
        except Exception as exc:
            self._states[key] = ProviderCapability(
                name=key, state=ProviderState.ERROR, reason=type(exc).__name__
            )
            raise
