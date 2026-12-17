import hashlib
import json
import logging
import shutil
from pathlib import Path
from sqlalchemy import select
from src.models.entities import ImportRecord
from src.recognition.ocr import preprocess
from src.recognition.parser import parse_blocks

log = logging.getLogger(__name__)


class ScreenshotImporter:
    def __init__(self, db, adapter):
        self.db = db
        self.adapter = adapter
        self.folder = db.path.parent / "imports"
        self.folder.mkdir(parents=True, exist_ok=True)

    def recognize_record(self, record_id):
        """Resume a received phone image without triggering hash dedup to skip OCR."""
        with self.db.session() as session:
            record = session.get(ImportRecord, record_id)
            if not record or record.source_type != "screenshot":
                raise ValueError("截图记录不存在")
            if record.status != "RECEIVED":
                return record_id, True
            original_data = json.loads(record.raw_json)
            original = Path(original_data["original_path"])
            digest = record.source_path_or_hash
        processed = self.folder / (digest + ".processed.png")
        payload = dict(original_data)
        status = "PENDING"
        try:
            scale = preprocess(original, processed)
            blocks = self.adapter.recognize(processed)
            for block in blocks:
                block.bbox = [round(n / scale, 2) for n in block.bbox]
            payload.update(parse_blocks(blocks))
        except Exception as exc:
            log.warning("Phone screenshot recognition unavailable: %s", type(exc).__name__)
            payload["error"] = str(exc)
            status = "OCR_ERROR"
        with self.db.session() as session:
            record = session.get(ImportRecord, record_id)
            if record.status == "RECEIVED":
                record.raw_json = json.dumps(payload, ensure_ascii=False)
                record.status = status
        return record_id, False

    def import_file(self, source, account_id=1):
        source = Path(source)
        if source.stat().st_size > 30 * 1024 * 1024:
            raise ValueError("截图超过 30MB")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with self.db.session() as s:
            existing = s.scalar(select(ImportRecord).where(
                ImportRecord.account_id == account_id, ImportRecord.source_path_or_hash == digest))
            if existing:
                return existing.id, True
        original = self.folder / (digest + source.suffix.lower())
        if source.resolve() != original.resolve():
            shutil.copyfile(source, original)
        processed = self.folder / (digest + ".processed.png")
        payload = {"original_path": str(original), "fields": {}, "positions": [], "blocks": []}
        status = "PENDING"
        try:
            scale = preprocess(original, processed)
            blocks = self.adapter.recognize(processed)
            for block in blocks:
                block.bbox = [round(n / scale, 2) for n in block.bbox]
            payload.update(parse_blocks(blocks))
        except Exception as exc:
            log.warning("Screenshot recognition unavailable: %s", type(exc).__name__)
            payload["error"] = str(exc)
            status = "OCR_ERROR"
        with self.db.session() as s:
            # Recheck after recognition in case another worker completed the same image.
            existing = s.scalar(select(ImportRecord).where(
                ImportRecord.account_id == account_id, ImportRecord.source_path_or_hash == digest))
            if existing:
                return existing.id, True
            record = ImportRecord(account_id=account_id, source_type="screenshot",
                                  source_path_or_hash=digest, status=status,
                                  raw_json=json.dumps(payload, ensure_ascii=False))
            s.add(record)
            s.flush()
            return record.id, False
