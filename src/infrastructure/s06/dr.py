"""Disaster-recovery measurement primitives: canaries, RPO arithmetic, RTO arithmetic.

Backup-command duration is never an input to either metric. RPO comes only from
the gap between a real disaster timestamp and the newest canary that survived a
real restore; RTO comes only from wall-clock spans between observed stages.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re

from sqlalchemy import text

CANARY_EVENT_CODE = "S06_DR_CANARY"
CANARY_TOKEN_PATTERN = re.compile(r"^pwos-dr-[a-z]+-\d{8}T\d{6}Z-[0-9a-f]{8,}$")

RTO_REQUIRED_STAGES = (
    "service_unavailable_at",
    "restore_started_at",
    "database_restored_at",
    "evidence_restored_at",
    "integrity_verified_at",
    "api_ready_at",
    "https_ready_at",
    "service_restored_at",
)

RTO_RECOVERY_CHECKS = (
    "postgresql_restored",
    "evidence_source_restored",
    "migration_schema_compatibility_verified",
    "foreign_key_integrity",
    "journal_accounting_invariants",
    "financial_truth_reconciliation",
    "attachment_evidence_hashes",
    "api_readiness",
    "authenticated_finance_api_smoke",
    "https_readiness",
    "worker_scheduler_readiness",
)


@dataclass(frozen=True)
class Canary:
    token: str
    phase: str
    committed_at: datetime

    def __post_init__(self) -> None:
        if self.phase not in {"PRE_BACKUP", "POST_BACKUP"}:
            raise ValueError("canary phase must be PRE_BACKUP or POST_BACKUP")
        if not CANARY_TOKEN_PATTERN.match(self.token):
            raise ValueError("canary token is not drill-shaped")
        if self.committed_at.tzinfo is None:
            raise ValueError("canary commit timestamps must be timezone aware")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def commit_canary(session, token: str, phase: str) -> Canary:
    """Record a canary using the database clock so client skew cannot shrink RPO."""
    if not CANARY_TOKEN_PATTERN.match(token):
        raise ValueError("canary token must embed its phase and a random suffix")
    if session.bind.dialect.name == "postgresql":
        stamp = session.scalar(text("SELECT (now() AT TIME ZONE 'UTC')::text"))
    else:
        stamp = session.scalar(text("SELECT strftime('%Y-%m-%dT%H:%M:%S+00:00','now')"))
    session.execute(text(
        "INSERT INTO operational_events(event_code, severity, request_id, component, details_json, created_at) "
        "VALUES (:code,'INFO',:token,'dr-drill',:details,:created_at)"),
        {"code": CANARY_EVENT_CODE, "token": token, "details": f'{{"phase":"{phase}"}}',
         "created_at": stamp})
    return Canary(token=token, phase=phase, committed_at=_parse(stamp))


def read_canaries(session) -> list[Canary]:
    rows = session.execute(text(
        "SELECT request_id, details_json, created_at FROM operational_events "
        "WHERE event_code=:code ORDER BY created_at, id"),
        {"code": CANARY_EVENT_CODE}).all()
    out = []
    for token, details, created_at in rows:
        phase = "PRE_BACKUP" if '"PRE_BACKUP"' in details else "POST_BACKUP"
        out.append(Canary(token=str(token), phase=phase, committed_at=_parse(created_at)))
    return out


def measure_rpo(*, canaries: list[Canary], recovered_tokens: set[str],
                disaster_at: datetime, backup_created_at: datetime,
                accepted_rpo_seconds: float | None = None) -> dict:
    """Derive the recoverable data-loss window from restored canaries only."""
    if disaster_at.tzinfo is None or backup_created_at.tzinfo is None:
        raise ValueError("disaster and backup timestamps must be timezone aware")
    pre = [c for c in canaries if c.phase == "PRE_BACKUP"]
    post = [c for c in canaries if c.phase == "POST_BACKUP"]
    if not pre or not post:
        return {"result": "RPO_MEASUREMENT_INCOMPLETE",
                "reason": "drill requires at least one pre-backup and one post-backup canary",
                "actual_rpo_seconds": None}

    recovered = [c for c in canaries if c.token in recovered_tokens]
    missing = [c for c in canaries if c.token not in recovered_tokens]
    lost_pre_backup = sorted(c.token for c in missing if c.phase == "PRE_BACKUP")
    if lost_pre_backup:
        return {"result": "RESTORE_INTEGRITY_FAILURE",
                "reason": "pre-backup canaries absent after restore",
                "missing_pre_backup_canaries": lost_pre_backup,
                "actual_rpo_seconds": None}

    latest_recovered = max(recovered, key=lambda c: c.committed_at)
    actual = (disaster_at - latest_recovered.committed_at).total_seconds()
    if actual < 0:
        return {"result": "RPO_MEASUREMENT_INCOMPLETE",
                "reason": "disaster timestamp precedes the newest recovered commit",
                "actual_rpo_seconds": None}
    newest_missing = max((c.committed_at for c in missing), default=None)
    if accepted_rpo_seconds is None:
        target_met = None
        policy_status = "USER_POLICY_ACCEPTANCE_REQUIRED"
    else:
        target_met = actual <= float(accepted_rpo_seconds)
        policy_status = "ACCEPTED"
    return {
        "result": "MEASURED",
        "disaster_at": _iso(disaster_at),
        "backup_created_at": _iso(backup_created_at),
        "latest_recovered_commit_at": _iso(latest_recovered.committed_at),
        "latest_missing_commit_at": _iso(newest_missing) if newest_missing else None,
        "post_backup_canaries_committed": len(post),
        "post_backup_canaries_recovered": len([c for c in recovered if c.phase == "POST_BACKUP"]),
        "actual_rpo_seconds": round(actual, 3),
        "accepted_rpo_seconds": accepted_rpo_seconds,
        "rpo_target_met": target_met,
        "policy_status": policy_status,
        "derived_from_command_duration": False,
    }


def measure_rto(*, stage_stamps: dict[str, datetime],
                recovery_checks: dict[str, bool],
                accepted_rto_seconds: float | None = None) -> dict:
    """Sum only observed stage spans; refuse to close the timer on an incomplete check set."""
    missing_stages = [stage for stage in RTO_REQUIRED_STAGES if stage not in stage_stamps]
    if missing_stages:
        return {"result": "RTO_MEASUREMENT_INCOMPLETE",
                "missing_stages": missing_stages, "actual_rto_seconds": None}
    missing_checks = [name for name in RTO_RECOVERY_CHECKS if name not in recovery_checks]
    failed_checks = [name for name in RTO_RECOVERY_CHECKS
                     if recovery_checks.get(name) is not True]
    if missing_checks or failed_checks:
        return {"result": "RTO_MEASUREMENT_INCOMPLETE",
                "missing_recovery_checks": missing_checks,
                "failed_recovery_checks": failed_checks,
                "reason": "timer may only stop after every required recovery check passes",
                "actual_rto_seconds": None}

    ordered = [stage_stamps[stage] for stage in RTO_REQUIRED_STAGES]
    for previous, current, stage in zip(ordered, ordered[1:], RTO_REQUIRED_STAGES[1:]):
        if current < previous:
            return {"result": "RTO_STAGE_ORDER_INVALID", "stage": stage,
                    "actual_rto_seconds": None}

    actual = (stage_stamps["service_restored_at"]
              - stage_stamps["service_unavailable_at"]).total_seconds()
    if accepted_rto_seconds is None:
        target_met = None
        policy_status = "USER_POLICY_ACCEPTANCE_REQUIRED"
    else:
        target_met = actual <= float(accepted_rto_seconds)
        policy_status = "ACCEPTED"
    return {
        "result": "MEASURED",
        "stages": {stage: _iso(stage_stamps[stage]) for stage in RTO_REQUIRED_STAGES},
        "recovery_checks": {name: True for name in RTO_RECOVERY_CHECKS},
        "recovery_check_count": len(RTO_RECOVERY_CHECKS),
        "actual_rto_seconds": round(actual, 3),
        "accepted_rto_seconds": accepted_rto_seconds,
        "rto_target_met": target_met,
        "policy_status": policy_status,
        "derived_from_command_duration": False,
    }


REQUIRED_DEPLOYMENT_POLICY_FIELDS = (
    "retention_days", "backup_frequency_hours", "backup_destinations",
    "encryption_strategy", "key_custodian", "vpn_boundary", "vpn_interface",
    "final_nas_host",
)


def _positive_finite_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)) and float(value) > 0)


def validate_policy_document(policy_document) -> tuple[bool, list[str], str]:
    """Authoritative acceptance check, shared by the reviewer and the NAS verifier.

    `{"accepted": true}` alone is never a policy. RPO/RTO must be positive numbers and the
    deployment-policy fields must carry non-empty values of the right shape.
    """
    reasons: list[str] = []
    if not isinstance(policy_document, dict) or policy_document.get("accepted") is not True:
        return False, ["policy absent or accepted is not true"], "USER_POLICY_ACCEPTANCE_REQUIRED"
    try:
        rpo_seconds, rto_seconds, status = load_accepted_policy(policy_document)
    except ValueError as exc:
        return False, [str(exc)], "USER_POLICY_ACCEPTANCE_INVALID"
    if status != "ACCEPTED":
        reasons.append(status.lower())
    for label, value in (("rpo_hours", policy_document.get("rpo_hours")),
                         ("rto_hours", policy_document.get("rto_hours"))):
        if not _positive_finite_number(value):
            reasons.append(f"{label} must be a positive finite number")
    for field in REQUIRED_DEPLOYMENT_POLICY_FIELDS:
        value = policy_document.get(field)
        if field == "backup_destinations":
            if (not isinstance(value, list) or not value
                    or any(not isinstance(item, str) or not item.strip() for item in value)):
                reasons.append("backup_destinations must be a non-empty list of non-empty strings")
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            reasons.append(f"{field} is required")
        elif field in {"retention_days", "backup_frequency_hours"} \
                and not _positive_finite_number(value):
            reasons.append(f"{field} must be a positive finite number")
        elif field == "vpn_boundary" and str(value).upper() not in {"VPN_ONLY", "PRIVATE_VPN_ONLY"}:
            reasons.append("vpn_boundary must be VPN_ONLY or PRIVATE_VPN_ONLY")
    complete = not reasons
    return complete, reasons, ("ACCEPTED" if complete
                               else "USER_POLICY_ACCEPTANCE_REQUIRED")


def load_accepted_policy(policy_document: dict | None) -> tuple[float | None, float | None, str]:
    """Return accepted RPO/RTO seconds only from an explicitly accepted user policy.

    `rpo_hours` / `rto_hours` are the single authoritative acceptance fields; everything
    downstream measures in seconds, so the conversion happens here and nowhere else.
    """
    if not policy_document or policy_document.get("accepted") is not True:
        return None, None, "USER_POLICY_ACCEPTANCE_REQUIRED"
    legacy = [key for key in policy_document
              if str(key).endswith(("_target_seconds", "_seconds"))]
    if legacy:
        raise ValueError(f"policy must use rpo_hours/rto_hours, not {legacy}")
    rpo_hours = policy_document.get("rpo_hours")
    rto_hours = policy_document.get("rto_hours")
    if not _positive_finite_number(rpo_hours) or not _positive_finite_number(rto_hours):
        return None, None, "USER_POLICY_ACCEPTANCE_INCOMPLETE"
    return float(rpo_hours) * 3600.0, float(rto_hours) * 3600.0, "ACCEPTED"


def _parse(stamp: str) -> datetime:
    normalized = str(stamp).replace(" ", "T", 1) if " " in str(stamp) else str(stamp)
    value = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
