"""Đọc / ghi file SRT."""
import re
from dataclasses import dataclass

_TIME = re.compile(
    r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_HTML_TAG = re.compile(r"<[^>]+>")
_ASS_TAG = re.compile(r"\{\\[^}]*\}")


@dataclass
class Cue:
    index: int
    start: float
    end: float
    text: str  # văn bản gốc (giữ xuống dòng)

    @property
    def spoken(self) -> str:
        """Văn bản đưa vào TTS: bỏ thẻ HTML/ASS, gộp dòng."""
        t = _ASS_TAG.sub("", _HTML_TAG.sub("", self.text)).replace("[", "").replace("]", "")
        return re.sub(r"\s+", " ", t).strip()


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1258", errors="replace")


def _secs(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_srt(text: str) -> list[Cue]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [l for l in block.split("\n")]
        # tìm dòng thời gian (dòng 0 hoặc 1)
        ti = next((i for i, l in enumerate(lines[:3]) if _TIME.search(l)), None)
        if ti is None:
            continue
        m = _TIME.search(lines[ti])
        start = _secs(*m.group(1, 2, 3, 4))
        end = _secs(*m.group(5, 6, 7, 8))
        body = "\n".join(lines[ti + 1:]).strip()
        if not body or end <= start:
            continue
        cues.append(Cue(len(cues) + 1, start, end, body))
    cues.sort(key=lambda c: c.start)
    for i, c in enumerate(cues, 1):
        c.index = i
    return cues


def fmt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def write_srt(cues: list[Cue], path: str) -> None:
    """Ghi lại SRT chuẩn UTF-8 (không BOM), đánh số lại."""
    with open(path, "w", encoding="utf-8") as f:
        for c in cues:
            f.write(f"{c.index}\n{fmt_time(c.start)} --> {fmt_time(c.end)}\n{c.text}\n\n")


def fmt_vtt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02}.{ms:03}"


def srt_to_vtt(cues: list[Cue]) -> str:
    """SRT -> WebVTT để trình duyệt hiển thị phụ đề trong thẻ <video>."""
    return "WEBVTT\n\n" + "".join(
        f"{fmt_vtt(c.start)} --> {fmt_vtt(c.end)}\n{c.text}\n\n" for c in cues)
