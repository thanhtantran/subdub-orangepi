"""Đọc file .env (không cần cài thêm thư viện).

Cú pháp hỗ trợ:
    KEY=value
    export KEY=value
    KEY="giá trị có khoảng trắng và # dấu thăng"   (nháy kép: hiểu \\n \\" \\\\)
    KEY='giá trị nguyên văn'
    KEY=value  # chú thích cuối dòng (cần có khoảng trắng trước dấu #)
    # dòng chú thích

Biến đã có sẵn trong môi trường (export ở shell, systemd Environment=...) được ưu tiên hơn .env,
trừ khi gọi với override=True.
"""
import os
import re

_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ESC = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "r": "\r"}


class EnvFileError(ValueError):
    pass


def _unescape(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] in _ESC:
            out.append(_ESC[s[i + 1]])
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _parse_value(raw: str, lineno: int) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    q = raw[0]
    if q in ("'", '"'):
        end = -1
        i = 1
        while i < len(raw):
            if q == '"' and raw[i] == "\\":
                i += 2
                continue
            if raw[i] == q:
                end = i
                break
            i += 1
        if end < 0:
            raise EnvFileError(f".env dòng {lineno}: thiếu dấu {q} đóng")
        inner = raw[1:end]
        rest = raw[end + 1:].strip()
        if rest and not rest.startswith("#"):
            raise EnvFileError(f".env dòng {lineno}: có ký tự thừa sau giá trị trong nháy")
        return _unescape(inner) if q == '"' else inner
    m = re.search(r"\s#", raw)
    return (raw[:m.start()] if m else raw).strip()


def parse_env(text: str) -> dict:
    out = {}
    for n, line in enumerate(text.lstrip("﻿").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[7:].lstrip()
        if "=" not in s:
            raise EnvFileError(f".env dòng {n}: thiếu dấu '=' → {line[:40]!r}")
        key, val = s.split("=", 1)
        key = key.strip()
        if not _KEY.match(key):
            raise EnvFileError(f".env dòng {n}: tên biến không hợp lệ {key!r}")
        out[key] = _parse_value(val, n)
    return out


def load_env(path: str, override: bool = False) -> list:
    """Nạp .env vào os.environ. Trả về danh sách biến đã đặt (không in giá trị)."""
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        values = parse_env(f.read())
    loaded = []
    for k, v in values.items():
        if override or k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded
