"""Ephemeral, upload-only LAN receiver. No balances, screenshots or database downloads."""
import hashlib
import hmac
import io
import ipaddress
import json
import secrets
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from src.models.entities import Account, ImportRecord
from src.services.ledger import valid_day
from src.services.transaction_pipeline import TransactionPipeline
from src.services.offline_sync import OfflineSyncQueue

MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_SESSION_BYTES = 200 * 1024 * 1024
ALLOWED_FORMATS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}


class MobileInbox:
    def __init__(self, db):
        self.db = db
        self.lock = threading.Lock()
        self.folder = db.path.parent / "imports"
        self.folder.mkdir(parents=True, exist_ok=True)

    def receive(self, content, account_id, day):
        day = valid_day(day)
        if not content or len(content) > MAX_IMAGE_BYTES:
            raise ValueError("每张截图请控制在 30 MB 以内")
        try:
            with Image.open(io.BytesIO(content)) as image:
                suffix = ALLOWED_FORMATS.get(image.format)
                if not suffix or image.width * image.height > 40_000_000:
                    raise ValueError("请上传 PNG、JPG 或 WebP 截图，分辨率不超过 4000 万像素")
                image.verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ValueError("图片无法读取，请重新选择原始截图") from exc
        digest = hashlib.sha256(content).hexdigest()
        with self.lock, self.db.session() as session:
            if not session.get(Account, account_id):
                raise ValueError("账户不存在，请在电脑上添加账户后刷新手机页面")
            existing = session.scalar(select(ImportRecord).where(ImportRecord.account_id == account_id,
                                                                  ImportRecord.source_path_or_hash == digest))
            if existing:
                return {"id": existing.id, "duplicate": True, "status": existing.status}
            original = self.folder / (digest + suffix)
            if not original.exists():
                # Exclusive creation avoids overwriting an original already received.
                try:
                    with original.open("xb") as file:
                        file.write(content)
                except FileExistsError:
                    pass
            payload = {"original_path": str(original.resolve()), "fields": {}, "positions": [], "blocks": [],
                       "channel": "mobile", "suggested_date": day}
            record = ImportRecord(account_id=account_id, source_type="screenshot",
                source_path_or_hash=digest, status="RECEIVED", raw_json=json.dumps(payload, ensure_ascii=False))
            session.add(record)
            session.flush()
            return {"id": record.id, "duplicate": False, "status": "RECEIVED"}


class UploadServer:
    def __init__(self, db, *, host="0.0.0.0", port=0, addresses=None, ttl=1800):
        self.db = db
        self.inbox = MobileInbox(db)
        self.event_queue = OfflineSyncQueue(db, TransactionPipeline(db))
        self.token = secrets.token_urlsafe(32)
        self.expires_at = time.monotonic() + ttl
        self.remaining_bytes = MAX_SESSION_BYTES
        self.budget_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(3)
        self.html = (Path(__file__).parent.parent / "ui" / "mobile_upload.html").read_bytes()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "WealthUpload"
            sys_version = ""
            protocol_version = "HTTP/1.0"

            def setup(self):
                super().setup()
                self.connection.settimeout(20)

            def log_message(self, *args):
                pass  # Never write pairing credentials to access logs.

            def reply(self, status, data, content_type="application/json; charset=utf-8"):
                body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy",
                    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "connect-src 'self'; img-src 'self' blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def allowed_request(self, auth=True):
                host_header = self.headers.get("Host", "")
                if host_header not in owner.allowed_hosts:
                    self.reply(403, {"error": "地址不匹配，请重新扫码"})
                    return False
                peer = ipaddress.ip_address(self.client_address[0])
                if not (peer.is_private or peer.is_loopback):
                    self.reply(403, {"error": "仅支持局域网连接"})
                    return False
                origin = self.headers.get("Origin")
                if origin and origin != "http://" + host_header:
                    self.reply(403, {"error": "来源不匹配，请重新扫码"})
                    return False
                if auth:
                    supplied = self.headers.get("X-Upload-Token", "")
                    if time.monotonic() >= owner.expires_at or not hmac.compare_digest(supplied, owner.token):
                        self.reply(401, {"error": "连接已失效，请在电脑上重新开启手机传图并扫码"})
                        return False
                return True

            def do_GET(self):
                path = urlsplit(self.path).path
                if not self.allowed_request(auth=path != "/"):
                    return
                if path == "/":
                    self.reply(200, owner.html, "text/html; charset=utf-8")
                elif path == "/api/accounts":
                    with owner.db.session() as session:
                        accounts = session.scalars(select(Account).order_by(Account.platform, Account.id)).all()
                        rows = [{"id": a.id, "name": a.name, "platform": a.platform, "currency": a.currency} for a in accounts]
                    self.reply(200, {"accounts": rows, "today": date.today().isoformat(),
                                     "expires_in": max(0, int(owner.expires_at-time.monotonic()))})
                else:
                    self.reply(404, {"error": "没有这个入口"})

            def do_POST(self):
                if not self.allowed_request():
                    return
                parts = urlsplit(self.path)
                if parts.path == "/api/events":
                    try:
                        length=int(self.headers.get("Content-Length","0"))
                        if length<=0 or length>128*1024:raise ValueError("事件批次大小无效")
                        batch=json.loads(self.rfile.read(length))
                        if not isinstance(batch,dict) or set(batch)!={'device_id','events'} or not isinstance(batch['events'],list) or len(batch['events'])>100:
                            raise ValueError("事件批次格式无效")
                        ids=[]
                        for event in batch['events']:
                            if not isinstance(event,dict) or set(event)!={'client_event_id','payload'}:raise ValueError("事件格式无效")
                            ids.append(owner.event_queue.enqueue(batch['device_id'],event['client_event_id'],event['payload']))
                        processed=owner.event_queue.process(len(ids))
                        self.reply(200,{"queued":ids,"processed":[row['queue_id'] for row in processed]})
                    except (ValueError,json.JSONDecodeError) as exc:self.reply(400,{"error":str(exc)})
                    return
                if parts.path != "/api/upload":
                    self.reply(404, {"error": "没有这个入口"})
                    return
                if self.headers.get("Transfer-Encoding"):
                    self.reply(400, {"error": "请使用标准图片上传"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length <= 0 or length > MAX_IMAGE_BYTES:
                    self.reply(413, {"error": "每张图片上限为 30 MB"})
                    return
                if not owner.slots.acquire(blocking=False):
                    self.reply(429, {"error": "正在接收其他图片，请稍后重试"})
                    return
                try:
                    with owner.budget_lock:
                        if length > owner.remaining_bytes:
                            self.reply(413, {"error": "本次传图已达 200 MB，请在电脑上重新开启"})
                            return
                        owner.remaining_bytes -= length
                    content = self.rfile.read(length)
                    if len(content) != length:
                        raise ValueError("传输中断，请重新上传")
                    query = parse_qs(parts.query, max_num_fields=4)
                    account_id = int(query.get("account_id", [""])[0])
                    day = valid_day(query.get("date", [""])[0])
                    if time.monotonic() >= owner.expires_at:
                        self.reply(401, {"error": "连接已到期，请重新扫码"})
                        return
                    result = owner.inbox.receive(content, account_id, day)
                    self.reply(200, result)
                except (ValueError, TimeoutError, OSError) as exc:
                    self.reply(400, {"error": str(exc) if isinstance(exc, ValueError) else "传输中断，请重试"})
                except Exception:
                    self.reply(500, {"error": "电脑暂时未能保存，请重试"})
                finally:
                    owner.slots.release()

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.httpd.block_on_close = False
        self.port = self.httpd.server_address[1]
        allowed = set(addresses or []) | {"127.0.0.1", "localhost"}
        if host != "0.0.0.0":
            allowed.add(host)
        self.allowed_hosts = {f"{address}:{self.port}" for address in allowed}
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        self.running = False

    def start(self):
        self.thread.start()
        self.running = True
        return self

    def url(self, address):
        if f"{address}:{self.port}" not in self.allowed_hosts:
            raise ValueError("不是当前会话的本机地址")
        # Fragment is not sent in HTTP paths or Referrer headers.
        return f"http://{address}:{self.port}/#{self.token}"

    def stop(self):
        self.expires_at = 0
        if self.running:
            self.httpd.shutdown()
            self.thread.join(timeout=2)
            self.running = False
        self.httpd.server_close()
