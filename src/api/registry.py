"""Capability registry used by ``GET /capabilities``.

Core capabilities are loaded from the immutable RC7 manifest.  API entries are
listed here only for routes implemented in this candidate; future-stage
capabilities remain absent rather than being advertised optimistically.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


API_CAPABILITIES = (
    ("api.health", "GET /health"),
    ("api.version", "GET /version"),
    ("api.capabilities", "GET /capabilities"),
    ("api.accounts", "GET /accounts"),
    ("api.liabilities", "GET /liabilities"),
    ("api.liability_detail", "GET /liabilities/{liability_id}"),
    ("api.ledger", "GET /ledger"),
    ("api.financial_truth", "GET /financial-truth"),
    ("api.reconciliation", "GET /reconciliation"),
    ("api.attention_required", "GET /attention-required"),
    ("api.family_wealth_view", "GET /family-wealth-view"),
    ("api.inbox", "GET /inbox/items"),
    ("api.inbox_receive_session", "POST /inbox/receive-sessions"),
    ("api.correction_preview", "POST /corrections/preview"),
    ("api.correction_confirm", "POST /corrections/confirm"),
    ("api.reversal_preview", "POST /corrections/reversal-preview"),
    ("api.reversal_confirm", "POST /corrections/reversal-confirm"),
    ("s07.ingestion_inbox", "GET /s07/ingestion/inbox"),
    ("s07.recurring", "GET /s07/recurring"),
    ("s07.recurring_state", "POST /s07/recurring/{pattern_key}/state"),
    ("s07.reconciliation", "GET /s07/reconciliation"),
    ("s07.reconciliation_confirm", "POST /s07/reconciliation/{source_id}/confirm"),
    ("s08.external_data_capabilities", "GET /external-data/capabilities"),
    ("s08.external_data", "GET /external-data/{family}"),
    ("real_asset.assets", "GET /real-assets"),
    ("real_asset.valuation_history", "GET /real-assets/{asset_id}/valuations"),
)


def _manifest_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    configured = os.getenv("PWM_CAPABILITY_MANIFEST")
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return path
    # The repository root historically carries the immutable RC3 package
    # manifest.  Use an application-root manifest only when it belongs to this
    # candidate (as it does inside the RC13 source archive).
    root_manifest = root / "CAPABILITY_MANIFEST.json"
    if root_manifest.is_file():
        try:
            if json.loads(root_manifest.read_text(encoding="utf-8")).get(
                    "product_version") == "PrivateWealthManager-1.0-RC13":
                return root_manifest
        except (OSError, ValueError):
            pass
    release_manifest = root / "release" / "rc13" / "CAPABILITY_MANIFEST.json"
    if release_manifest.is_file():
        return release_manifest
    raise RuntimeError("RC13 capability registry is unavailable")


def load_capabilities() -> list[dict]:
    path = _manifest_path()
    try:
        base = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"core capability registry unavailable: {path}") from exc
    capabilities = [dict(item) for item in base.get("capabilities", [])
                    if item.get("enabled") and item.get("code_present")]
    existing = {item.get("capability_id") for item in capabilities}
    for capability_id, route in API_CAPABILITIES:
        if capability_id in existing:
            continue
        capabilities.append({
            "capability_id": capability_id,
            "code_present": True,
            "packaged": False,
            "enabled": True,
            "tested": True,
            "platform": ["windows", "local"],
            "health": ("SOURCE_READY_RC24_READ_ONLY" if capability_id.startswith("real_asset.") else
                       "SOURCE_READY_RC20_PROVIDER_DISCONNECTED" if capability_id.startswith("s08.") else
                       "SOURCE_READY_RC13"),
            "last_verified_at": "2026-09-13T00:00:00Z",
            "route": route,
        })
        existing.add(capability_id)
    return capabilities
