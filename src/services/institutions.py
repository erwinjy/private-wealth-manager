"""Institution metadata and aggregation, separate from product asset classes."""
from decimal import Decimal
from sqlalchemy import select
from src.models.entities import Account, Snapshot, Person


def institution_overview(db, day, currency="CNY", kind="全部", platform="全部机构", search="", *, scope=None):
    with db.session() as session:
        query = select(Account).where(Account.active.is_(True))
        if scope is not None:
            query = query.join(Person, Person.id == Account.owner_id).where(Person.scope == scope)
        accounts = session.scalars(query.order_by(
            Account.institution_type, Account.platform, Account.id)).all()
        rows = []
        for account in accounts:
            if account.currency != currency or (kind != "全部" and account.institution_type != kind):
                continue
            if platform != "全部机构" and account.platform != platform:
                continue
            if search.strip() and search.casefold().strip() not in (account.platform+" "+account.name).casefold():
                continue
            # Latest known balance evidence, not the latest partial screenshot.
            actual = session.scalar(select(Snapshot).where(Snapshot.account_id == account.id,
                Snapshot.verification_status == "VERIFIED", Snapshot.captured_at <= day,
                Snapshot.total_asset.is_not(None)).order_by(Snapshot.captured_at.desc(), Snapshot.id.desc()).limit(1))
            daily = session.scalar(select(Snapshot).where(Snapshot.account_id == account.id,
                Snapshot.verification_status == "VERIFIED", Snapshot.captured_at == day,
                Snapshot.daily_pnl.is_not(None)).order_by(Snapshot.id.desc()).limit(1))
            rows.append({"id": account.id, "name": account.name, "platform": account.platform,
                         "kind": account.institution_type, "account_type": account.account_type,
                         "currency": account.currency, "balance": actual.total_asset if actual else None,
                         "date": actual.captured_at if actual else None,
                         "pnl": daily.daily_pnl if daily else None,
                         "stale": bool(actual and actual.captured_at != day)})
        known = [r for r in rows if r["balance"] is not None]
        pnl_complete = bool(rows) and all(r["pnl"] is not None for r in rows)
        groups = {}
        for row in rows:
            key = (row["kind"], row["platform"])
            group = groups.setdefault(key, {"kind": key[0], "platform": key[1], "balance": None, "accounts": 0,
                                            "missing": 0, "stale": 0})
            group["accounts"] += 1
            group["missing"] += int(row["balance"] is None)
            group["stale"] += int(row["stale"])
            if row["balance"] is not None:
                group["balance"] = (group["balance"] or Decimal(0)) + row["balance"]
        rank = {"银行": 0, "理财平台": 1, "证券公司": 2, "其他": 3, "待分类": 4}
        # Source-evidence account kinds are not necessarily presentation labels.
        # Preserve them verbatim; an unranked kind sorts last, never becomes a
        # known institution type or a verified balance merely to render a view.
        ordered_groups = sorted(groups.values(), key=lambda g: (
            rank.get(g["kind"], len(rank)), g["platform"]))
        rows.sort(key=lambda r: (
            rank.get(r["kind"], len(rank)), r["platform"], r["id"]))
        return {"rows": rows, "groups": ordered_groups,
                "total": sum((r["balance"] for r in known), Decimal(0)) if known else None,
                "pnl": sum((r["pnl"] for r in rows), Decimal(0)) if pnl_complete else None,
                "known": len(known), "accounts": len(rows), "stale": sum(r["stale"] for r in rows),
                "pnl_known": sum(r["pnl"] is not None for r in rows)}
