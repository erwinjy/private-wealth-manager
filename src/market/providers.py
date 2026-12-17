import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol
from sqlalchemy import select
from src.models.entities import MarketQuote
from src.services.ledger import decimal_value


@dataclass(frozen=True)
class Quote:
    code: str
    date: str
    price: Decimal
    currency: str = "CNY"


class MarketProvider(Protocol):
    name: str
    def quote(self, code: str, day: str) -> Quote | None: ...


class MockProvider:
    name = "MOCK"
    def __init__(self, quotes):
        self.quotes = {(q.code, q.date): q for q in quotes}

    def quote(self, code, day):
        return self.quotes.get((code, day))


class CSVProvider:
    name = "CSV"
    def __init__(self, path):
        self.quotes = {}
        with open(path, encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            if not {"code", "date", "price"}.issubset(reader.fieldnames or []):
                raise ValueError("CSV 必须包含 code,date,price 列")
            for row in reader:
                day = date.fromisoformat(row["date"]).isoformat()
                code = row["code"].strip()
                price = decimal_value(row["price"], nonnegative=True)
                if not code or price is None or price <= 0:
                    raise ValueError("代码不能为空，净值必须大于零")
                quote = Quote(code, day, price, row.get("currency", "CNY").strip() or "CNY")
                key = (code, day)
                if key in self.quotes and self.quotes[key] != quote:
                    raise ValueError("同日同代码存在冲突净值")
                self.quotes[key] = quote

    def quote(self, code, day):
        return self.quotes.get((code, day))


class CachedProvider:
    def __init__(self, db, provider=None, name="CSV"):
        self.db, self.provider = db, provider
        self.name = provider.name if provider else name

    def cache_all(self):
        if not self.provider or not hasattr(self.provider, "quotes"):
            raise ValueError("Provider 不支持批量缓存")
        with self.db.session() as s:
            for q in self.provider.quotes.values():
                item = s.scalar(select(MarketQuote).where(MarketQuote.code == q.code,
                    MarketQuote.date == q.date, MarketQuote.provider == self.name))
                if item:
                    item.price, item.currency = q.price, q.currency
                else:
                    s.add(MarketQuote(code=q.code, date=q.date, price=q.price,
                                      currency=q.currency, provider=self.name))
        return len(self.provider.quotes)

    def quote(self, code, day):
        if self.provider:
            result = self.provider.quote(code, day)
            if result:
                return result
        with self.db.session() as s:
            q = s.scalar(select(MarketQuote).where(MarketQuote.code == code,
                MarketQuote.date == day, MarketQuote.provider == self.name))
            return Quote(q.code, q.date, q.price, q.currency) if q else None

