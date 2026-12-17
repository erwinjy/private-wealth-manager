"""Read-only source inspection before any formal financial ingestion.

RD never opens the core database, creates canonical transactions, or posts a
journal. Its receipts only authorize a *separate* existing confirmed-ingestion
workflow; they are not financial facts.
"""
from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4


KINDS = frozenset({"BANK", "PAYMENT", "STOCK", "FUND", "GOLD", "WEALTH",
                   "CASH", "LIABILITY", "REAL_ESTATE", "VEHICLE"})
KNOWN_CURRENCIES = frozenset({"CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"})
ISSUE_CODES = frozenset({"BALANCE_DIFFERENCE", "DUPLICATE_TRANSACTION", "MISSING_COST",
                         "UNKNOWN_CURRENCY", "UNRECOGNIZED_ACCOUNT", "MISSING_DATE",
                         "MISSING_AMOUNT", "INVALID_AMOUNT", "MISSING_IDENTITY"})
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_ROWS = 100_000


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _token(key: bytes, value: str) -> str:
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def _decimal(value: Any) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValueError("binary float and bool are not financial values")
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid decimal financial value") from exc
    if not result.is_finite():
        raise ValueError("non-finite financial value")
    return result


def _date(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()
    except ValueError:
        return None


def _read_rows(source: Path, *, kind: str, account_aliases: set[str]) -> list[dict[str, Any]]:
    if source.is_symlink() or not source.is_file() or source.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("source must be a regular local file below 50 MiB")
    if source.suffix.lower() == ".json":
        data = json.loads(source.read_text(encoding="utf-8"), parse_float=Decimal,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON number")))
        rows = data.get("records") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError("JSON must contain a records array")
    elif source.suffix.lower() == ".csv":
        with source.open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
    elif source.suffix.lower() == ".pdf" and kind in {"BANK", "PAYMENT"}:
        if len(account_aliases) != 1:
            raise ValueError("PDF preview requires exactly one local account alias")
        from src.importers.statement_adapters import parse_statement_pdf

        parsed = parse_statement_pdf(source, account_alias=next(iter(account_aliases)))
        rows = [{"external_id": record.record_key, "account_alias": record.account_alias,
                 "date": record.transaction_datetime, "amount": str(record.amount),
                 "currency": record.currency, "record_type": "TRANSACTION"}
                for record in parsed.records]
    else:
        raise ValueError("RD local entry supports JSON and CSV; unsupported formats remain unimported")
    if len(rows) > MAX_ROWS or any(not isinstance(row, dict) for row in rows):
        raise ValueError("invalid or oversized source records")
    return rows


def _normalize(rows: list[dict[str, Any]], *, kind: str, account_aliases: set[str],
               token_key: bytes = b"synthetic-test-only") -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    opening: dict[str, Decimal] = {}
    closing: dict[str, Decimal] = {}
    flows: dict[str, Decimal] = {}

    def issue(code: str, index: int, detail: str = "") -> None:
        payload = {"code": code, "row": index, "detail": detail}
        issues.append({"id": _sha(_canonical(payload))[:20], "code": code,
                       "row": str(index), "detail": detail})

    for index, raw in enumerate(rows, start=1):
        alias = str(raw.get("account_alias") or "").strip()
        currency = str(raw.get("currency") or "").strip().upper()
        at = _date(raw.get("as_of") or raw.get("date") or raw.get("occurred_at"))
        external_id = str(raw.get("external_id") or "").strip()
        record_type = str(raw.get("record_type") or "TRANSACTION").strip().upper()
        if alias not in account_aliases:
            issue("UNRECOGNIZED_ACCOUNT", index)
        if currency not in KNOWN_CURRENCIES:
            issue("UNKNOWN_CURRENCY", index)
        if at is None:
            issue("MISSING_DATE", index)
        if not external_id:
            issue("MISSING_IDENTITY", index)
        amount = None
        if raw.get("amount") in (None, ""):
            issue("MISSING_AMOUNT", index)
        else:
            try:
                amount = _decimal(raw["amount"])
            except ValueError:
                issue("INVALID_AMOUNT", index)
        if record_type in {"POSITION", "ASSET", "HOLDING"} and raw.get("cost_basis") in (None, ""):
            issue("MISSING_COST", index)
        fingerprint = hmac.new(token_key, _canonical([kind, alias, external_id, at, str(amount), currency]),
                               hashlib.sha256).hexdigest()
        if fingerprint in seen:
            issue("DUPLICATE_TRANSACTION", index)
        seen.add(fingerprint)
        row = {"row": index, "account_token": _token(token_key, alias)[:16],
               "external_token": _token(token_key, external_id)[:16],
               "record_type": record_type, "as_of": at, "amount": str(amount) if amount is not None else None,
               "currency": currency, "fingerprint": fingerprint, "kind": kind}
        normalized.append(row)
        if alias in account_aliases and amount is not None and currency in KNOWN_CURRENCIES:
            key = f"{row['account_token']}:{currency}"
            if record_type == "OPENING_BALANCE":
                opening[key] = amount
            elif record_type == "CLOSING_BALANCE":
                closing[key] = amount
            elif record_type == "TRANSACTION":
                flows[key] = flows.get(key, Decimal(0)) + amount
    for key in opening.keys() & closing.keys():
        difference = closing[key] - opening[key] - flows.get(key, Decimal(0))
        if difference != 0:
            issue("BALANCE_DIFFERENCE", 0, f"{key}:difference={difference}")
    return {"normalized": normalized, "issues": issues,
            "status": "REVIEW_REQUIRED" if issues else "READY_FOR_EXPLICIT_CONFIRMATION"}


class LocalRDGate:
    """Local staging; safe summaries never include raw names or account numbers."""

    def __init__(self, stage_root: str | Path):
        self.root = Path(stage_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        key_path = self.root / ".rd_local_key"
        try:
            with key_path.open("xb") as stream:
                stream.write(os.urandom(32))
            os.chmod(key_path, 0o600)
        except FileExistsError:
            pass
        self.key = key_path.read_bytes()
        if len(self.key) != 32:
            raise ValueError("invalid local RD key")

    def preview(self, source: str | Path, *, kind: str, household_id: str,
                account_aliases: set[str]) -> dict[str, Any]:
        if kind not in KINDS or not household_id.strip() or not account_aliases:
            raise ValueError("kind, household identity, and local account aliases are required")
        source = Path(source).resolve(strict=True)
        if source.is_relative_to(self.root):
            raise ValueError("a staged output cannot be re-imported")
        raw = source.read_bytes() if source.is_file() and source.stat().st_size <= MAX_SOURCE_BYTES else b""
        rows = _read_rows(source, kind=kind, account_aliases=account_aliases)
        result = _normalize(rows, kind=kind, account_aliases=account_aliases, token_key=self.key)
        stage_id = uuid4().hex
        stage = {"stage_id": stage_id, "household_id": household_id, "source_path": str(source),
                 "source_sha256": _sha(raw), "kind": kind, "account_aliases": sorted(account_aliases),
                 "normalized_sha256": _sha(_canonical(result["normalized"])),
                 "issues": result["issues"], "status": result["status"]}
        stage["local_hmac"] = hmac.new(self.key, _canonical(stage), hashlib.sha256).hexdigest()
        # This local-only sidecar intentionally retains source location and account
        # aliases; it must never be shipped as Source/Evidence or sent to a model.
        with (self.root / f"{stage_id}.local.json").open("x", encoding="utf-8") as stream:
            json.dump(stage, stream, ensure_ascii=False, indent=2)
        summary = {"stage_id": stage_id, "kind": kind, "source_sha256": stage["source_sha256"],
                   "record_count": len(rows), "status": result["status"], "issues": result["issues"],
                   "normalized_digest": stage["normalized_sha256"],
                   "account_count": len({row["account_token"] for row in result["normalized"]})}
        with (self.root / f"{stage_id}.report.local.json").open("x", encoding="utf-8") as stream:
            json.dump(summary, stream, ensure_ascii=False, indent=2)
        return summary

    def confirm(self, stage_id: str, *, household_id: str, actor: str, reason: str,
                evidence: str, resolved_issue_ids: set[str], explicit_confirmation: bool) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-f]{32}", stage_id):
            raise ValueError("invalid stage id")
        if not all(isinstance(v, str) and v.strip() for v in (actor, reason, evidence)) or not explicit_confirmation:
            raise ValueError("explicit actor, reason, evidence and confirmation are required")
        stage = json.loads((self.root / f"{stage_id}.local.json").read_text(encoding="utf-8"))
        tag = stage.pop("local_hmac", None)
        expected = hmac.new(self.key, _canonical(stage), hashlib.sha256).hexdigest()
        if not isinstance(tag, str) or not hmac.compare_digest(tag, expected):
            raise ValueError("staged review artifact integrity failure")
        if not hmac.compare_digest(stage["household_id"], household_id):
            raise PermissionError("household mismatch")
        if {entry["id"] for entry in stage["issues"]} != resolved_issue_ids:
            raise ValueError("all review items require explicit resolution")
        source = Path(stage["source_path"])
        if not source.is_file() or _sha(source.read_bytes()) != stage["source_sha256"]:
            raise ValueError("raw source changed after preview")
        again = _normalize(_read_rows(source, kind=stage["kind"],
                                      account_aliases=set(stage["account_aliases"])), kind=stage["kind"],
                           account_aliases=set(stage["account_aliases"]), token_key=self.key)
        if _sha(_canonical(again["normalized"])) != stage["normalized_sha256"]:
            raise ValueError("normalization changed after preview")
        # Acknowledging an unresolved contradiction is not a classification or
        # proof. Only a clean, re-previewed source can become handoff-eligible.
        approval_state = ("REVIEW_ACKNOWLEDGED_NOT_POSTABLE" if stage["issues"] else
                          "APPROVED_FOR_SEPARATE_FORMAL_INGESTION")
        receipt = {"stage_id": stage_id, "household_token": _token(self.key, household_id)[:16],
                   "source_sha256": stage["source_sha256"], "normalized_digest": stage["normalized_sha256"],
                   "actor_token": _sha(actor.encode())[:16], "reason_sha256": _sha(reason.encode()),
                   "evidence_sha256": _sha(evidence.encode()), "resolved_issue_ids": sorted(resolved_issue_ids),
                   "status": approval_state, "financial_writes": 0}
        path = self.root / f"{stage_id}.approval.local.json"
        try:
            with path.open("x", encoding="utf-8") as stream:
                json.dump(receipt, stream, ensure_ascii=False, indent=2)
        except FileExistsError:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if existing != receipt:
                raise ValueError("conflicting approval replay") from None
        return receipt

    def verify_formal_handoff(self, stage_id: str, *, household_id: str) -> dict[str, str]:
        """Fail-closed eligibility check for a separate confirmed core command.

        This does not itself execute a financial write. The future command must
        still apply its existing classification, evidence, idempotency and
        accounting validation before anything becomes Financial Truth.
        """
        if not re.fullmatch(r"[0-9a-f]{32}", stage_id):
            raise ValueError("invalid stage id")
        receipt_path = self.root / f"{stage_id}.approval.local.json"
        if not receipt_path.is_file():
            raise ValueError("explicit local approval is missing")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt.get("status") != "APPROVED_FOR_SEPARATE_FORMAL_INGESTION":
            raise ValueError("review-required source cannot enter formal ingestion")
        if receipt.get("household_token") != _token(self.key, household_id)[:16]:
            raise PermissionError("household mismatch")
        stage = json.loads((self.root / f"{stage_id}.local.json").read_text(encoding="utf-8"))
        tag = stage.pop("local_hmac", None)
        expected = hmac.new(self.key, _canonical(stage), hashlib.sha256).hexdigest()
        if not isinstance(tag, str) or not hmac.compare_digest(tag, expected):
            raise ValueError("staged review artifact integrity failure")
        if stage["issues"] or stage["household_id"] != household_id:
            raise ValueError("review-required or wrong-household source")
        source = Path(stage["source_path"])
        if not source.is_file() or _sha(source.read_bytes()) != stage["source_sha256"]:
            raise ValueError("raw source changed after approval")
        return {"source_sha256": stage["source_sha256"],
                "normalized_digest": stage["normalized_sha256"],
                "kind": stage["kind"], "status": "ELIGIBLE_FOR_SEPARATE_CORE_VALIDATION"}
