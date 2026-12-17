"""Geometry-aware conservative Ant Wealth parser. Uncertain values remain editable."""
from decimal import Decimal, InvalidOperation
import re
from src.recognition.ocr import TextBlock

LABELS = {
    "total_asset": ("总资产", "总金额", "资产总额"),
    "daily_pnl": ("今日收益", "昨日收益", "日收益"),
    "cumulative_pnl": ("累计收益", "总收益"),
    "cash": ("现金余额", "可用余额"),
    "market_value": ("持有金额", "持有资产", "持有市值", "当前持有"),
    "holding_pnl": ("持有收益",),
    "return_pct": ("持有收益率", "收益率"),
    "quantity": ("持有份额", "份额"),
}
MONEY = re.compile(r"^[+\-−]?[¥￥]?[\d,]+(?:\.\d+)?(?:万|元|%)?$")


def parse_number(text):
    value = text.strip().replace(" ", "").replace("−", "-")
    if not MONEY.fullmatch(value):
        return None
    factor = Decimal("10000") if "万" in value else Decimal(1)
    try:
        d = Decimal(value.replace(",", "").replace("¥", "").replace("￥", "").replace("万", "").replace("元", "").replace("%", ""))
        return str(d * factor) if d.is_finite() else None
    except InvalidOperation:
        return None


class PageClassifier:
    def classify(self, blocks):
        text = " ".join(b.text for b in blocks)
        if any(title in text for title in ("资产详情", "持有详情", "产品详情", "基金详情")):
            return "PRODUCT"
        for kind, labels in [
            ("HOLDINGS", ("全部持有", "持有基金", "我的持有")),
            ("OVERVIEW", ("总资产", "资产总额", "总金额")),
            ("ALLOCATION", ("配置分析", "资产配置")),
            ("PERFORMANCE", ("收益分析", "收益走势")),
            ("PRODUCT", ("产品详情", "基金详情", "持有份额")),
        ]:
            if any(label in text for label in labels):
                return kind
        return "UNKNOWN"


def field(value, block, confidence=None):
    return {"value": value, "confidence": round(block.confidence if confidence is None else confidence, 4),
            "source_bbox": block.bbox, "source_text": block.text}


def label_key(text):
    cleaned = re.sub(r"[（(].*?[）)]", "", text).strip().rstrip("ⓘℹ①②③④⑤⑥⑦⑧⑨⑩ ")
    for key in sorted(LABELS, key=lambda k: max(map(len, LABELS[k])), reverse=True):
        if cleaned in LABELS[key]:
            return key
    return None


def nearby_fields(blocks):
    output = {}
    for label in blocks:
        key = label_key(label.text)
        if not key:
            continue
        candidates = []
        lx1, ly1, lx2, ly2 = label.bbox
        height = max(ly2 - ly1, 12)
        for b in blocks:
            value = parse_number(b.text)
            if value is None:
                continue
            x1, y1, x2, y2 = b.bbox
            same_row = abs((y1+y2-ly1-ly2)/2) < height * .8 and x1 >= lx2 - 5
            same_column = max(lx1, x1) <= min(lx2, x2) and -height * 2.5 <= y1-ly2 <= height * 3.5
            if not (same_row or same_column):
                continue
            score = abs((x1+x2-lx1-lx2)/2) * .4 + abs((y1+y2-ly1-ly2)/2)
            candidates.append((score, b, value))
        if candidates:
            candidates.sort(key=lambda item: item[0])
            _, b, value = candidates[0]
            ambiguous = len(candidates) > 1 and candidates[1][0] - candidates[0][0] < height
            confidence = min(label.confidence, b.confidence) * (.65 if ambiguous else .95)
            if label.text == "昨日收益":
                confidence *= .6  # date attribution must be manually checked
            output[key] = field(value, b, confidence)
    return output


def parse_blocks(blocks):
    blocks = sorted(blocks, key=lambda b: (b.bbox[1], b.bbox[0]))
    kind = PageClassifier().classify(blocks)
    positions = []
    # A product row must have a textual name and explicit financial labels nearby.
    names = [b for b in blocks if not label_key(b.text) and
             any(t in b.text for t in ("基金", "债券", "混合", "指数", "货币", "帮你投", "股票", "ETF", "联接")) and
             b.text not in {"持有基金", "全部基金", "基金"}]
    if kind in {"HOLDINGS", "PRODUCT"}:
        for i, name in enumerate(names):
            bottom = names[i+1].bbox[1] if i+1 < len(names) else float("inf")
            segment = [b for b in blocks if name.bbox[1] <= b.bbox[1] < bottom]
            if kind == "PRODUCT":
                # This label is a position value only inside an explicit
                # product detail card. It never means an account total.
                segment = [TextBlock("持有金额", b.bbox, b.confidence)
                           if re.fullmatch(r"金额[（(]元[）)](?:[ⓘℹ])?", b.text.strip())
                           else b for b in segment]
                # Yesterday's P/L has a different effective date. Keep its
                # source block, but do not attach it to this position's day.
                segment = [b for b in segment if "昨日收益" not in b.text]
            values = nearby_fields(segment)
            if values:
                values["name"] = field(name.text, name)
                positions.append(values)
        # Column layout: header labels apply to each row; match by x center.
        headers = [(b, label_key(b.text)) for b in blocks if label_key(b.text)]
        for name in names:
            if any(p["name"]["value"] == name.text for p in positions):
                continue
            row = [b for b in blocks if name.bbox[1] <= b.bbox[1] <= name.bbox[3] + 80 and parse_number(b.text) is not None]
            values = {"name": field(name.text, name)}
            for b in row:
                eligible = [(abs((h.bbox[0]+h.bbox[2]-b.bbox[0]-b.bbox[2])/2), h, k)
                            for h, k in headers if h.bbox[1] < name.bbox[1] and k in {"market_value", "daily_pnl", "holding_pnl", "return_pct"}]
                if eligible:
                    _, h, k = min(eligible, key=lambda t: t[0])
                    values[k] = field(parse_number(b.text), b, min(h.confidence, b.confidence)*.75)
            if len(values) > 1:
                positions.append(values)
    summary_blocks = [b for b in blocks if not names or b.bbox[1] < names[0].bbox[1]] if kind == "HOLDINGS" else blocks
    summary = {k: v for k, v in nearby_fields(summary_blocks).items() if k in {"total_asset", "daily_pnl", "cumulative_pnl", "cash"}}
    if kind not in {"OVERVIEW", "HOLDINGS"}:
        summary = {}  # product P/L must never become account P/L
    return {"page_type": kind, "fields": summary, "positions": positions,
            "blocks": [b.to_dict() for b in blocks], "warnings": [
                "请核对截图所属账户、日期和金额。昨日收益不能直接作为今日收益。",
                "缺失字段留空；短截图不会自动覆盖完整持仓。"]}

