"""Parse only. Never open a URL or execute a deep link."""
from urllib.parse import urlsplit, parse_qsl, unquote
from collections import deque


def parse_afwealth(raw: str) -> dict:
    if not isinstance(raw, str) or len(raw) > 65536:
        raise ValueError("链接为空或过长")
    raw = raw.strip()
    try:
        outer = urlsplit(raw)
    except ValueError as exc:
        raise ValueError("链接格式无效") from exc
    if outer.scheme.lower() != "afwealth" or outer.netloc.lower() != "platformapi" or outer.path != "/startApp":
        raise ValueError("请输入 afwealth://platformapi/startApp 分享链接")
    result = dict(scheme=outer.scheme.lower(), host=outer.netloc, path=outer.path,
                  appId=None, decoded_target_url=None, portfolioId=None, mainProductId=None,
                  answerCode=None, prefer=None, kycVersion=None, chInfo=None)
    conflicts = []
    queue = deque([(outer.query, 0)])
    seen = set()
    while queue:
        query, depth = queue.popleft()
        if depth > 6 or query in seen:
            continue
        seen.add(query)
        for key, value in parse_qsl(query, keep_blank_values=True, max_num_fields=200):
            if key in result and key not in {"scheme", "host", "path", "decoded_target_url"}:
                if result[key] is None:
                    result[key] = value
                elif result[key] != value:
                    conflicts.append(key)
            if key.lower() in {"url", "targeturl", "redirecturl"}:
                decoded = value
                for _ in range(4):
                    if "://" in decoded:
                        break
                    nxt = unquote(decoded)
                    if nxt == decoded:
                        break
                    decoded = nxt
                if result["decoded_target_url"] is None:
                    result["decoded_target_url"] = decoded
                target = urlsplit(decoded)
                if target.query:
                    queue.append((target.query, depth + 1))
                if target.fragment:
                    queue.append((target.fragment.split("?", 1)[-1], depth + 1))
    if conflicts:
        raise ValueError("链接包含冲突字段：" + ", ".join(sorted(set(conflicts))))
    return result

