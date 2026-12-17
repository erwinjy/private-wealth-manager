"""Safe file boundary for payment statement import."""
from __future__ import annotations

from pathlib import Path

from src.importers.statement_adapters import parse_statement_pdf


def decode_csv_bytes(data):
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("账单文件为空或不是字节数据")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = bytes(data).decode(encoding)
        except UnicodeDecodeError:
            continue
        controls = sum(ord(c) < 32 and c not in "\r\n\t" for c in text)
        if controls or not any(mark in text for mark in (",", "\t", "交易", "金额")):
            continue
        return text, encoding
    raise ValueError("无法识别账单编码；请使用 UTF-8、UTF-8 BOM 或 GB18030 CSV")


def read_transaction_file(path, *, account_alias="", adapter_hint=None):
    file = Path(path)
    suffix = file.suffix.lower()
    if suffix in {".csv", ".txt"}:
        return {"format": "CSV", "text": decode_csv_bytes(file.read_bytes())[0], "validation": "READY"}
    if suffix == ".pdf":
        parsed = parse_statement_pdf(file, account_alias=account_alias, adapter_hint=adapter_hint)
        return {"format": "PDF", "parsed": parsed, "validation": parsed.status,
                "record_count": len(parsed.records), "adapter": parsed.adapter,
                "adapter_version": parsed.adapter_version}
    if suffix in {".xlsx", ".xls", ".zip"}:
        raise ValueError("该格式已预留适配入口，等待真实样本验收；不会猜测字段或伪造 parser")
    raise ValueError("不支持的账单文件格式")
