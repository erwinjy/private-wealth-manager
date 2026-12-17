"""Evidence-driven instrument identity with explicit conflict resolution."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from sqlalchemy import select

from src.models.entities import Instrument, InstrumentIdentityEvidence, InstrumentIdentityResolution, AuditLog
from src.providers.contracts import utc
from src.services.general_ledger import canonical_json


def _code(value):
    result = str(value or "").strip().upper()
    if not result or len(result) > 64 or any(c.isspace() for c in result):
        raise ValueError("Invalid instrument code")
    return result


class InstrumentIdentityService:
    def __init__(self, db):
        self.db = db

    def ensure_instrument(self, original_name, **ids):
        name = str(original_name or "").strip()
        if not name:
            raise ValueError("Original product name required")
        with self.db.session() as session:
            query = select(Instrument).where(Instrument.name == name)
            for field in ("platform_product_id", "portfolio_id", "main_product_id"):
                value = ids.get(field)
                if value:
                    query = query.where(getattr(Instrument, field) == str(value))
            row = session.scalar(query)
            if row is None:
                row = Instrument(name=name, code=None, type="未分类",
                                 platform_product_id=ids.get("platform_product_id"),
                                 portfolio_id=ids.get("portfolio_id"), main_product_id=ids.get("main_product_id"))
                session.add(row); session.flush()
            return row.id

    def add_evidence(self, instrument_id, *, code, source, available_at, valid_until,
                     verified=False, symbol_type="UNKNOWN", payload=None):
        code = _code(code); source = str(source or "").strip().upper()
        if not source:
            raise ValueError("Identity evidence source required")
        if utc(available_at) > utc(valid_until):
            raise ValueError("Identity evidence dates inconsistent")
        body = canonical_json({"code": code, "source": source, "available_at": available_at,
                               "valid_until": valid_until, "verified": bool(verified),
                               "symbol_type": symbol_type, "payload": payload or {}})
        digest = hashlib.sha256(body.encode()).hexdigest()
        with self.db.session() as session:
            if session.get(Instrument, instrument_id) is None:
                raise ValueError("Instrument not found")
            old = session.scalar(select(InstrumentIdentityEvidence).where(
                InstrumentIdentityEvidence.instrument_id == instrument_id,
                InstrumentIdentityEvidence.code == code,
                InstrumentIdentityEvidence.source == source,
                InstrumentIdentityEvidence.available_at == utc(available_at).isoformat()))
            if old:
                if old.payload_digest != digest:
                    raise ValueError("Identity evidence conflict for same source and time")
                return old.id
            row = InstrumentIdentityEvidence(instrument_id=instrument_id, code=code,
                symbol_type=str(symbol_type or "UNKNOWN").upper(), source=source,
                available_at=utc(available_at).isoformat(), valid_until=utc(valid_until).isoformat(),
                verified=bool(verified), payload_digest=digest)
            session.add(row); session.flush()
            session.add(AuditLog(action="IDENTITY", payload=canonical_json({"operation": "ADD_EVIDENCE",
                "instrument_id": instrument_id, "evidence_id": row.id, "code": code, "source": source})))
            return row.id

    def resolve(self, instrument_id, code, *, source="USER_CONFIRMED", resolved_at=None):
        code = _code(code); source = str(source or "USER_CONFIRMED").strip().upper()
        resolved_at = utc(resolved_at).isoformat() if resolved_at else datetime.now(timezone.utc).isoformat()
        with self.db.session() as session:
            instrument = session.get(Instrument, instrument_id)
            if instrument is None:
                raise ValueError("Instrument not found")
            candidates = set(session.scalars(select(InstrumentIdentityEvidence.code).where(
                InstrumentIdentityEvidence.instrument_id == instrument_id,
                InstrumentIdentityEvidence.verified.is_(True))).all())
            if code not in candidates:
                raise ValueError("Resolution must select verified evidence")
            row = InstrumentIdentityResolution(instrument_id=instrument_id, code=code, source=source,
                                               created_at=resolved_at)
            session.add(row); instrument.code = code; session.flush()
            session.add(AuditLog(action="IDENTITY", payload=canonical_json({"operation": "RESOLVE",
                "instrument_id": instrument_id, "resolution_id": row.id, "code": code, "source": source})))
            return row.id

    def identity(self, instrument_id, as_of):
        cutoff = utc(as_of)
        with self.db.session() as session:
            instrument = session.get(Instrument, instrument_id)
            if instrument is None:
                raise ValueError("Instrument not found")
            rows = session.scalars(select(InstrumentIdentityEvidence).where(
                InstrumentIdentityEvidence.instrument_id == instrument_id,
                InstrumentIdentityEvidence.verified.is_(True))).all()
            valid = [r for r in rows if utc(r.available_at) <= cutoff <= utc(r.valid_until)]
            resolution = session.scalar(select(InstrumentIdentityResolution).where(
                InstrumentIdentityResolution.instrument_id == instrument_id,
                InstrumentIdentityResolution.created_at <= cutoff.isoformat()).order_by(
                InstrumentIdentityResolution.id.desc()))
            codes = sorted({r.code for r in valid})
            if resolution and resolution.code in codes:
                return {"instrument_id": instrument_id, "original_name": instrument.name,
                        "code": resolution.code, "source": resolution.source, "status": "VERIFIED",
                        "evidence": [{"code": r.code, "source": r.source} for r in valid]}
            if len(codes) == 1:
                sources = sorted({r.source for r in valid})
                return {"instrument_id": instrument_id, "original_name": instrument.name,
                        "code": codes[0], "source": ",".join(sources), "status": "VERIFIED",
                        "evidence": [{"code": r.code, "source": r.source} for r in valid]}
            return {"instrument_id": instrument_id, "original_name": instrument.name, "code": None,
                    "source": None, "status": "REVIEW_REQUIRED" if codes else "UNCLASSIFIED",
                    "evidence": [{"code": r.code, "source": r.source} for r in valid]}

    def pending(self, as_of):
        with self.db.session() as session:
            ids = session.scalars(select(Instrument.id).order_by(Instrument.id)).all()
        return [result for iid in ids if (result := self.identity(iid, as_of))["status"] != "VERIFIED"]
