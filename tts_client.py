"""Client gọi TTS server qua HTTP, hỗ trợ nhiều provider cùng lúc.

Mỗi provider trong config.json có cấu trúc riêng (xem `tts.providers`):

  "korva": {
    "voices_url": [                                     // (tuỳ chọn) một URL hoặc nhiều URL dự phòng
      "${KORVATTS_BASE_URL}/web/voices",
      "${KORVATTS_BASE_URL}/api/voices"
    ],
    "voices_path": "voices",                            // đường dẫn tới mảng trong JSON
    "url": "${KORVATTS_BASE_URL}/api/tts",
    "method": "POST",
    "headers": {"Authorization": "Bearer ${KORVATTS_API_TOKEN}"},
    "body_type": "json",                                // json | form | query
    "body": {"text": "{text}", "voice": "{voice}", "speed": "{speed}"},
    "response_type": "audio",                           // audio | json_base64 | json_url
    "response_path": "",
    "default_voice": "khanh_vy",
    "voices": ["khanh_vy", ...]                         // danh sách dự phòng khi offline
  }

* ${VAR} trong url/headers/body được thay bằng biến môi trường => không phải ghi API key vào file.
* Placeholder: {text} {voice} {lang} {speed}. Nếu cả chuỗi chỉ là một placeholder thì giữ nguyên kiểu.
* Body có {speed} nghĩa là server tự đổi tốc độ (native); nếu không, app chỉnh bằng ffmpeg (atempo).
"""
import base64
import hashlib
import json
import os
import re
import time
from urllib.parse import urljoin

import requests


class TTSError(RuntimeError):
    pass


_PLACEHOLDER = re.compile(r"\{(text|voice|lang|speed)\}")
_UNSET_ENV = re.compile(r"\$\{?(\w+)\}?")


def _render(obj, ctx):
    if isinstance(obj, dict):
        return {k: _render(v, ctx) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_render(v, ctx) for v in obj]
    if isinstance(obj, str):
        m = _PLACEHOLDER.fullmatch(obj.strip())
        if m:
            return ctx[m.group(1)]
        return _PLACEHOLDER.sub(lambda mm: str(ctx[mm.group(1)]), obj)
    return obj


def _expand_env(obj):
    """Thay ${VAR} bằng biến môi trường; báo lỗi rõ ràng nếu biến chưa được đặt."""
    if isinstance(obj, dict):
        return {k: _expand_env(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_env(v) for v in obj]
    if isinstance(obj, str) and "$" in obj:
        out = os.path.expandvars(obj)
        m = _UNSET_ENV.search(out)
        if m:
            raise TTSError(f"Chưa đặt biến môi trường {m.group(1)} (dùng trong config.json)")
        return out
    return obj


def _dig(data, path: str):
    cur = data
    for part in path.split("."):
        if part == "":
            continue
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


def parse_voices(data, path: str = "") -> list[dict]:
    """Chuẩn hoá nhiều kiểu trả về danh sách giọng thành [{id, label}]."""
    if path:
        try:
            data = _dig(data, path)
        except (KeyError, IndexError, TypeError, ValueError):
            pass
    if isinstance(data, dict):
        for _ in range(3):
            if not isinstance(data, dict):
                break
            nxt = next((data[k] for k in ("voices", "data", "items", "results", "list")
                        if isinstance(data.get(k), list)), None)
            if nxt is None:
                nxt = next((data[k] for k in ("voices", "data", "result", "payload", "items")
                            if isinstance(data.get(k), dict)), None)
            if nxt is None:
                break
            data = nxt
        if isinstance(data, dict):
            data = [{"id": k, **(v if isinstance(v, dict) else
                                 ({"name": v} if isinstance(v, str) else {}))}
                    for k, v in data.items()]
    out = []
    for it in data if isinstance(data, list) else []:
        if isinstance(it, str):
            out.append({"id": it, "label": it})
        elif isinstance(it, dict):
            vid = next((str(it[k]) for k in ("id", "voice", "voice_id", "voiceId", "code", "key", "slug")
                        if it.get(k)), None)
            if not vid:
                vid = next((str(it[k]) for k in ("name", "display_name", "displayName", "title")
                            if it.get(k)), None)
            if not vid:
                continue
            label = next((str(it[k]) for k in ("label", "name", "title", "display_name", "displayName")
                          if it.get(k)), vid)
            extra = " · ".join(str(it[k]) for k in ("gender", "language", "lang", "description")
                               if it.get(k))
            out.append({"id": vid, "label": f"{label} · {extra}" if extra else label})
    return out


class TTSClient:
    def __init__(self, tts_cfg: dict, cache_dir: str, provider: str = None):
        self.tts = tts_cfg
        self.provider_id = provider or tts_cfg.get("provider") or "vieneu"
        providers = tts_cfg.get("providers") or {}
        if self.provider_id not in providers:
            raise TTSError(f"Không có cấu hình TTS provider {self.provider_id!r}")
        self.cfg = providers[self.provider_id]
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.session = requests.Session()

    @property
    def label(self) -> str:
        return self.cfg.get("label", self.provider_id)

    @property
    def default_voice(self) -> str:
        return self.cfg.get("default_voice", "")

    @property
    def supports_speed(self) -> bool:
        return "{speed}" in json.dumps(self.cfg.get("body", {}))

    def static_voices(self) -> list[dict]:
        return parse_voices(self.cfg.get("voices", []))

    def _resolved(self) -> dict:
        keys = ("url", "headers", "body", "voices_url")
        return _expand_env({k: self.cfg[k] for k in keys if k in self.cfg})

    def list_voices(self) -> list[dict]:
        """Lấy danh sách giọng từ server.

        `voices_url` có thể là một URL hoặc danh sách URL; thử lần lượt và dùng
        kết quả đầu tiên có giọng (ưu tiên /web/voices, lùi về /api/voices).
        Lỗi mạng -> ném TTSError để nơi gọi dùng danh sách tĩnh.
        """
        r = self._resolved()
        urls = r.get("voices_url")
        if isinstance(urls, str):
            urls = [urls]
        urls = [u for u in urls or [] if u]
        if not urls:
            return self.static_voices()
        headers = _render(r.get("headers", {}), {})
        timeout = self.tts.get("timeout", 30)
        errors = []
        for url in urls:
            try:
                resp = self.session.get(url, headers=headers, timeout=timeout)
            except requests.RequestException as e:
                errors.append(f"{url}: {e}")
                continue
            if resp.status_code >= 400:
                errors.append(f"{url}: HTTP {resp.status_code}")
                continue
            try:
                voices = parse_voices(resp.json(), self.cfg.get("voices_path", ""))
            except ValueError as e:
                errors.append(f"{url}: JSON lỗi ({e})")
                continue
            if voices:
                return voices
            errors.append(f"{url}: không có giọng")
        if errors:
            raise TTSError("Không lấy được danh sách giọng: " + " | ".join(errors))
        return self.static_voices()

    def _request_bytes(self, ctx) -> bytes:
        c = self.cfg
        r = self._resolved()
        url = r["url"]
        method = c.get("method", "POST").upper()
        headers = _render(r.get("headers", {}), ctx)
        body = _render(r.get("body", {}), ctx)
        kind = c.get("body_type", "json")
        kwargs = {"headers": headers, "timeout": self.tts.get("timeout", 120)}
        if method == "GET" or kind == "query":
            kwargs["params"] = body
        elif kind == "form":
            kwargs["data"] = body
        else:
            kwargs["json"] = body

        resp = self.session.request(method, url, **kwargs)
        if resp.status_code >= 400:
            raise TTSError(f"TTS HTTP {resp.status_code}: {resp.text[:200]}")

        rtype = c.get("response_type", "audio")
        if rtype == "audio":
            if not resp.content:
                raise TTSError("TTS trả về nội dung rỗng")
            return resp.content
        try:
            value = _dig(resp.json(), c.get("response_path", ""))
        except Exception as e:  # noqa: BLE001
            raise TTSError(f"Không đọc được JSON/đường dẫn response_path: {e}") from e
        if rtype == "json_base64":
            if isinstance(value, str) and value.startswith("data:"):
                value = value.split(",", 1)[1]
            return base64.b64decode(value)
        if rtype == "json_url":
            r2 = self.session.get(urljoin(url, value), headers=headers,
                                  timeout=self.tts.get("timeout", 120))
            if r2.status_code >= 400:
                raise TTSError(f"Tải audio thất bại: HTTP {r2.status_code}")
            return r2.content
        raise TTSError(f"response_type không hợp lệ: {rtype}")

    def synth_raw(self, text: str, voice: str, lang: str = "vi", speed: float = 1.0) -> bytes:
        """Trả về bytes audio gốc từ server. Có cache theo (provider, body, nội dung, giọng) + retry."""
        ctx = {"text": text, "voice": voice, "lang": lang, "speed": round(float(speed), 3)}
        # Khoá cache dùng body CHƯA thay biến môi trường để không lộ API key / đổi khi đổi host
        key = hashlib.sha1(json.dumps(
            [self.provider_id, self.cfg.get("body"), ctx],
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        cached = os.path.join(self.cache_dir, key + ".bin")
        if os.path.exists(cached):
            with open(cached, "rb") as f:
                return f.read()

        retries = int(self.tts.get("retries", 2))
        last = None
        for attempt in range(retries + 1):
            try:
                data = self._request_bytes(ctx)
                with open(cached, "wb") as f:
                    f.write(data)
                return data
            except TTSError as e:
                if "biến môi trường" in str(e):
                    raise  # lỗi cấu hình, thử lại cũng vô ích
                last = e
            except requests.RequestException as e:
                last = e
            time.sleep(1.0 * (attempt + 1))
        raise TTSError(f"TTS lỗi sau {retries + 1} lần thử: {last}")
