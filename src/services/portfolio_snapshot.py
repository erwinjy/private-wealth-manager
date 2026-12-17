"""Explicit import of a user-provided whole-portfolio JSON snapshot."""
from __future__ import annotations

from decimal import Decimal
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3

from sqlalchemy import func, select

from src.models.entities import (Account, AuditLog, PortfolioSnapshotEvidence,
                                 PortfolioSnapshotImportEvent, Snapshot)
from src.services.general_ledger import canonical_json
from src.services.ledger import LedgerService, decimal_value


TYPE_MAP = {
    "china_equity": "股票基金",
    "overseas_equity": "QDII基金",
    "core_bond": "债券基金",
    "cash_short_term": "现金",
    "gold": "黄金基金",
    "other_retirement_small": "其他基金",
    "cash": "现金",
    "pending_cash": "待结算资产",
    "cash_enhancement_short_duration_fixed_income": "短期固收",
    "cash_management_short_duration_fixed_income": "短期固收",
    "china_equity_risk": "股票基金",
    "mixed_china_equity_and_bond": "混合基金",
    "other_small_balance": "其他基金",
}


class PortfolioSnapshotService:
    def __init__(self, db):
        self.db = db
        self.ledger = LedgerService(db)

    @staticmethod
    def _source(path):
        path = Path(path)
        raw_bytes = path.read_bytes()
        source_hash = hashlib.sha256(raw_bytes).hexdigest()
        raw_text = raw_bytes.decode("utf-8-sig")
        # Financial JSON commonly encodes values as JSON numbers. Parse decimal
        # fractions directly into Decimal so binary float never enters storage.
        payload = json.loads(raw_text, parse_float=Decimal)
        return payload, raw_text, source_hash, str(path.resolve())

    @staticmethod
    def _normalize(payload):
        version = payload.get("schema_version")
        if version not in {"1.0", "1.1"}:
            raise ValueError("不支持的资产快照版本")
        normalized = deepcopy(payload)
        if version == "1.1":
            normalized["portfolio_total_cny"] = payload.get("portfolio_total")
            normalized["lookthrough_summary"] = payload.get("lookthrough_summary_after_redemption") or {}
            normalized_accounts = []
            for source in payload.get("accounts") or []:
                items = []
                for holding in source.get("holdings") or []:
                    value = holding.get("value")
                    if value is None:
                        value = holding.get("remaining_value_estimate")
                    if value is None:
                        value = holding.get("value_estimate")
                    item = deepcopy(holding)
                    item["value_cny"] = value
                    items.append(item)
                normalized_accounts.append({
                    "platform": source.get("platform"),
                    "total_cny": source.get("total"),
                    "items": items,
                })
            normalized["accounts"] = normalized_accounts
        normalized["_source_schema_version"] = version
        return normalized

    @classmethod
    def load(cls, path):
        source, raw_text, source_hash, source_reference = cls._source(path)
        payload = cls._normalize(source)
        if payload.get("currency") != "CNY":
            raise ValueError("当前资产快照导入仅支持 CNY")
        day = str(payload.get("snapshot_date", ""))
        if len(day) != 10:
            raise ValueError("资产快照缺少有效日期")
        total = decimal_value(payload.get("portfolio_total_cny"), nonnegative=True)
        accounts = payload.get("accounts")
        if total is None or not isinstance(accounts, list) or not accounts:
            raise ValueError("资产快照缺少总额或账户")
        account_sum = sum((decimal_value(row.get("total_cny"), nonnegative=True)
                           for row in accounts), Decimal(0))
        if account_sum != total:
            raise ValueError("账户总额与组合总额不一致")
        payload["portfolio_total_cny"] = total
        for account in accounts:
            if not str(account.get("platform") or "").strip():
                raise ValueError("资产快照账户缺少平台")
            items = account.get("items")
            if not isinstance(items, list) or not items:
                raise ValueError("资产快照账户缺少持仓")
            item_total = Decimal(0)
            account["total_cny"] = decimal_value(account.get("total_cny"), nonnegative=True)
            for item in items:
                if not str(item.get("name") or "").strip():
                    raise ValueError("资产快照持仓缺少名称")
                item["value_cny"] = decimal_value(item.get("value_cny"), nonnegative=True)
                item_total += item["value_cny"]
            if item_total != account["total_cny"]:
                raise ValueError(f"{account['platform']} 的明细合计与账户总额不一致")
        payload["_source_file_sha256"] = source_hash
        payload["_source_reference"] = source_reference
        payload["_original_payload_json"] = raw_text
        return payload

    @classmethod
    def preview(cls, path):
        payload = cls.load(path)
        look = payload.get("lookthrough_summary") or {}
        return {
            "snapshot_date": payload["snapshot_date"],
            "currency": payload["currency"],
            "total": Decimal(str(payload["portfolio_total_cny"])),
            "account_count": len(payload["accounts"]),
            "source_type": (payload.get("data_source") or {}).get("type", "USER_JSON"),
            "classification_confidence": (payload.get("data_source") or {}).get("confidence", "UNKNOWN"),
            "lookthrough": {key: Decimal(str(look[key])) for key in (
                "equity_total_cny", "core_bond_cny", "cash_short_term_cny", "gold_cny")
                if key in look},
            "unknowns": list(payload.get("scope_exclusions_or_unknowns") or []),
            "source_schema_version": payload["_source_schema_version"],
            "source_file_sha256": payload["_source_file_sha256"],
            "requires_confirmation": True,
        }

    @staticmethod
    def _flatten(account):
        """Create explicit positions; dynamic managed portfolios use dated look-through."""
        cash = Decimal(0)
        positions = []
        for item in account.get("items") or []:
            value = Decimal(str(item["value_cny"]))
            kind = item.get("asset_class")
            if kind == "cash_short_term":
                cash += value
                continue
            children = item.get("subitems") or []
            if not children:
                positions.append({"name": item["name"], "type": TYPE_MAP.get(kind, "其他基金"),
                                  "market_value": str(value)})
                continue
            for child in children:
                child_value = Decimal(str(child["value_cny"]))
                child_kind = child.get("asset_class")
                look = child.get("lookthrough_value_cny") or {}
                if child_kind == "mixed_china_equity_and_bond" and look:
                    equity = Decimal(str(look["china_equity_or_active_bucket"]))
                    bond = Decimal(str(look["bond_bucket"]))
                    positions.extend([
                        {"name": child["name"] + " · 中国权益穿透（估算）",
                         "type": "股票基金", "market_value": str(equity)},
                        {"name": child["name"] + " · 债券穿透（估算）",
                         "type": "债券基金", "market_value": str(bond)},
                    ])
                else:
                    positions.append({"name": child["name"],
                        "type": TYPE_MAP.get(child_kind, "其他基金"),
                        "market_value": str(child_value)})
        total = Decimal(str(account["total_cny"]))
        represented = cash + sum((Decimal(row["market_value"]) for row in positions), Decimal(0))
        if represented != total:
            raise ValueError(f"{account['platform']} 的明细合计与账户总额不一致")
        return cash, positions

    def import_file(self, path, *, confirmed=False, scope="personal"):
        if not confirmed:
            raise ValueError("必须预览并确认后才能导入个人资产快照")
        payload = self.load(path)
        metadata = {key: payload.pop(key) for key in list(payload) if key.startswith("_source_") or key == "_original_payload_json"}
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str)
        digest = metadata["_source_file_sha256"]
        with self.db.session() as session:
            existing = session.scalar(select(PortfolioSnapshotEvidence).where(
                PortfolioSnapshotEvidence.scope == scope,
                PortfolioSnapshotEvidence.snapshot_date == payload["snapshot_date"],
                PortfolioSnapshotEvidence.payload_digest == digest))
            if existing:
                return {"evidence_id": existing.id, "account_ids": [], "duplicate": True}

        rollback = self._create_rollback_backup(digest)

        imported = []
        with self.db.atomic():
            # Retire only the untouched convenience account created in a brand-
            # new database, after the user confirms a complete snapshot import.
            with self.db.session() as session:
                placeholders = session.scalars(select(Account).where(
                    Account.name == "我的财富账户", Account.active.is_(True))).all()
                for placeholder in placeholders:
                    has_snapshot = session.scalar(select(Snapshot.id).where(
                        Snapshot.account_id == placeholder.id).limit(1))
                    if not has_snapshot:
                        placeholder.active = False
                        session.add(AuditLog(action="ARCHIVE_EMPTY_PLACEHOLDER", payload=canonical_json({
                            "account_id": placeholder.id,
                            "reason": "USER_CONFIRMED_PORTFOLIO_IMPORT"})))
            for source in payload["accounts"]:
                platform = str(source["platform"]).strip()
                account_name = "资产快照"
                with self.db.session() as session:
                    account = session.scalar(select(Account).where(
                        Account.platform == platform, Account.name == account_name,
                        Account.active.is_(True)))
                if account is None:
                    institution = "理财平台" if platform == "支付宝" else "银行"
                    account_id = self.ledger.add_account(account_name, platform, institution,
                        "投资账户" if platform == "支付宝" else "储蓄账户", "CNY",
                        "由用户确认的 V2.2 资产快照建立")
                else:
                    account_id = account.id
                cash, positions = self._flatten(source)
                snapshot_id = self.ledger.confirm(account_id, payload["snapshot_date"], {
                    "total_asset": str(source["total_cny"]),
                    "cash": str(cash),
                }, positions, complete=True, verification_status="MANUAL_CONFIRMED")
                imported.append({"account_id": account_id, "snapshot_id": snapshot_id})

            with self.db.session() as session:
                evidence = PortfolioSnapshotEvidence(scope=scope,
                    snapshot_date=payload["snapshot_date"], currency=payload["currency"],
                    portfolio_total=Decimal(str(payload["portfolio_total_cny"])),
                    source_type=(payload.get("data_source") or {}).get("type", "USER_JSON"),
                    totals_status="USER_CONFIRMED", classification_status="ESTIMATED",
                    confidence=(payload.get("data_source") or {}).get("confidence", "MEDIUM"),
                    payload_digest=digest, payload_json=raw,
                    source_schema_version=metadata["_source_schema_version"],
                    source_file_sha256=metadata["_source_file_sha256"],
                    source_reference=metadata["_source_reference"],
                    original_payload_json=metadata["_original_payload_json"])
                session.add(evidence); session.flush()
                evidence_id = evidence.id
                audit = AuditLog(action="IMPORT_PORTFOLIO_SNAPSHOT", payload=canonical_json({
                    "evidence_id": evidence_id, "snapshot_date": payload["snapshot_date"],
                    "account_ids": [row["account_id"] for row in imported], "total": str(payload["portfolio_total_cny"]),
                    "totals_status": "USER_CONFIRMED",
                    "classification_status": "ESTIMATED"}))
                session.add(audit); session.flush()
                session.add(PortfolioSnapshotImportEvent(evidence_id=evidence_id,
                    action="IMPORT_CONFIRMED", payload=canonical_json({
                        "imports": imported, "source_file_sha256": digest,
                        "rollback": rollback, "last_audit_id": audit.id})))
        return {"evidence_id": evidence_id,
                "account_ids": [row["account_id"] for row in imported], "duplicate": False}

    def _create_rollback_backup(self, source_hash):
        folder = self.db.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        backup = folder / (f"{self.db.path.stem}-portfolio-{source_hash[:12]}-"
                           f"{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3")
        with sqlite3.connect(self.db.path) as source, sqlite3.connect(backup) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("portfolio import rollback backup failed integrity check")
        digest = hashlib.sha256(backup.read_bytes()).hexdigest().upper()
        manifest = {"backup_database": str(backup.resolve()), "backup_sha256": digest,
                    "source_database": str(self.db.path), "source_file_sha256": source_hash,
                    "created_at": datetime.now().astimezone().isoformat()}
        backup.with_suffix(backup.suffix + ".json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    def rollback_import(self, evidence_id, *, confirmed=False):
        if not confirmed:
            raise ValueError("explicit confirmation is required to rollback a snapshot import")
        with self.db.session() as session:
            event = session.scalar(select(PortfolioSnapshotImportEvent).where(
                PortfolioSnapshotImportEvent.evidence_id == int(evidence_id),
                PortfolioSnapshotImportEvent.action == "IMPORT_CONFIRMED"
            ).order_by(PortfolioSnapshotImportEvent.id.desc()).limit(1))
            if not event:
                raise ValueError("snapshot import evidence was not found")
            state = json.loads(event.payload)
            last_audit = session.scalar(select(func.max(AuditLog.id)))
            if last_audit != state["last_audit_id"]:
                raise ValueError("database changed after snapshot import; whole-database rollback is unsafe")
        rollback = state["rollback"]
        self.db.restore_verified_backup(
            rollback["backup_database"], rollback["backup_sha256"], confirmed=True)
        with self.db.session() as session:
            session.add(AuditLog(action="ROLLBACK_PORTFOLIO_SNAPSHOT", payload=canonical_json({
                "rolled_back_evidence_id": int(evidence_id),
                "source_file_sha256": state["source_file_sha256"],
                "restored_backup_sha256": rollback["backup_sha256"],
            })))
        return {"rolled_back": True, "source_file_sha256": state["source_file_sha256"]}

    def latest(self, scope="personal", day=None):
        latest = self.latest_payload(scope, day)
        if latest is None:
            return None
        row, payload = latest["row"], latest["payload"]
        look = payload.get("lookthrough_summary") or {}
        strategy = payload.get("strategy_reference_under_discussion") or {}
        return {"id": row.id, "snapshot_date": row.snapshot_date,
                "portfolio_total": row.portfolio_total,
                "totals_status": row.totals_status,
                "classification_status": row.classification_status,
                "confidence": row.confidence,
                "lookthrough": {key: Decimal(str(value)) for key, value in look.items()
                                if key.endswith("_cny") or key.endswith("_pct")},
                "strategy_reference": strategy,
                "unknowns": payload.get("scope_exclusions_or_unknowns") or [],
                "diagnostics": payload.get("current_diagnostic_notes") or []}

    def latest_payload(self, scope="personal", day=None):
        """Return the immutable evidence payload with independent status fields."""
        with self.db.session() as session:
            query = select(PortfolioSnapshotEvidence).where(
                PortfolioSnapshotEvidence.scope == scope)
            if day:
                query = query.where(PortfolioSnapshotEvidence.snapshot_date <= str(day)[:10])
            row = session.scalar(query.order_by(
                PortfolioSnapshotEvidence.snapshot_date.desc(),
                PortfolioSnapshotEvidence.id.desc()).limit(1))
            if not row:
                return None
            payload = json.loads(row.payload_json, parse_float=Decimal)
            return {"row": row, "payload": payload, "evidence": {
                "id": row.id, "snapshot_date": row.snapshot_date,
                "portfolio_total": row.portfolio_total,
                "totals_status": row.totals_status,
                "classification_status": row.classification_status,
                "confidence": row.confidence,
            }}
