from dataclasses import dataclass, asdict
from typing import Protocol
from pathlib import Path
from PIL import Image, ImageOps, ImageEnhance, ImageFilter
import json
import os
import shutil


def safe_model_cache(requested, environment=None):
    """Return a model-only path the Paddle Windows C++ runtime can read.

    Paddle's predictor fails to open its JSON model under a Unicode Windows
    path. Only public vendor models are redirected; databases, screenshots and
    recognition output stay in the user's private data directory.
    """
    env = os.environ if environment is None else environment
    requested = Path(requested)
    override = env.get("PWM_OCR_MODEL_CACHE")
    if override:
        candidate = Path(override)
        if os.name == "nt" and any(ord(ch) > 127 for ch in str(candidate)):
            raise RuntimeError("PWM_OCR_MODEL_CACHE 必须使用纯 ASCII Windows 路径")
        return candidate
    if os.name == "nt" and any(ord(ch) > 127 for ch in str(requested)):
        public = Path(env.get("PUBLIC", "C:/Users/Public"))
        return public / "Documents" / "PrivateWealthManager" / "models"
    return requested


@dataclass
class TextBlock:
    text: str
    bbox: list[float]
    confidence: float

    def to_dict(self):
        return asdict(self)


class OCRAdapter(Protocol):
    def recognize(self, image: Path) -> list[TextBlock]: ...


class PaddleOCRAdapter:
    """Lazy-load optional PaddleOCR 3.x; never needed by core ledger."""
    def __init__(self, cache_dir=None):
        self.engine = None
        requested = Path(cache_dir) if cache_dir else Path(__file__).resolve().parents[2] / "data" / "models"
        self.requested_cache_dir = requested
        self.cache_dir = safe_model_cache(requested)

    def recognize(self, image):
        if self.engine is None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            if self.cache_dir != self.requested_cache_dir and self.requested_cache_dir.exists():
                shutil.copytree(self.requested_cache_dir, self.cache_dir, dirs_exist_ok=True)
            os.environ["PADDLE_PDX_CACHE_HOME"] = str(self.cache_dir)
            os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", "bos")
            model_dirs = {
                "text_detection_model_dir": self.cache_dir / "official_models" / "PP-OCRv5_server_det",
                "text_recognition_model_dir": self.cache_dir / "official_models" / "PP-OCRv5_server_rec",
            }
            local_models = all((directory / "inference.pdiparams").exists() and
                               (directory / "inference.json").exists() for directory in model_dirs.values())
            if local_models:
                # This skips only the downloader's network health probe for offline use.
                os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
            try:
                from paddleocr import PaddleOCR
            except ImportError as exc:
                raise RuntimeError("未安装 PaddleOCR。可手工填写确认表，或安装 requirements-ocr.txt 后重试。") from exc
            kwargs = {key: str(value) for key, value in model_dirs.items()} if local_models else {}
            self.engine = PaddleOCR(lang="ch", device="cpu", enable_mkldnn=False, cpu_threads=4,
                                   text_detection_model_name="PP-OCRv5_server_det",
                                   text_recognition_model_name="PP-OCRv5_server_rec",
                                   use_doc_orientation_classify=False,
                                   use_doc_unwarping=False, use_textline_orientation=False, **kwargs)
        blocks = []
        for result in self.engine.predict(str(image)):
            data = result.json
            if isinstance(data, str):
                data = json.loads(data)
            data = data.get("res", data)
            for text, score, poly in zip(data["rec_texts"], data["rec_scores"], data["rec_polys"]):
                xs, ys = [float(p[0]) for p in poly], [float(p[1]) for p in poly]
                blocks.append(TextBlock(text, [min(xs), min(ys), max(xs), max(ys)], float(score)))
        return blocks


class FixtureOCRAdapter:
    """Explicit synthetic fixture adapter for tests; never selected automatically."""
    def __init__(self, blocks):
        self.blocks = blocks

    def recognize(self, image):
        return self.blocks


def preprocess(source, destination):
    with Image.open(source) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        if im.width * im.height > 40_000_000:
            raise ValueError("图片超过 4000 万像素，请裁剪后导入")
        scale = min(2.0, max(1.0, 1200 / im.width))
        im = im.resize((int(im.width * scale), int(im.height * scale)))
        im = ImageEnhance.Contrast(im).enhance(1.12).filter(ImageFilter.UnsharpMask(radius=1, percent=110))
        im.save(destination, "PNG")
        return scale
