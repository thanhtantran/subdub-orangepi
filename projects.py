"""Kho dự án trên đĩa: mỗi dự án = video + SRT + lịch sử các lần lồng tiếng.

    data/projects/<id>/
        project.json      thông tin dự án + danh sách run
        video.mp4         video đã tải lên
        subs.srt          phụ đề đã tải lên
        thumb.jpg         ảnh xem trước (tạo tự động, có thể không có)
        runs/<run_id>/    thư mục render của từng lần (output, log ffmpeg...)
"""
import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone

ID_RE = re.compile(r"^[0-9a-f]{10}$")


class ProjectError(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fmt_size(n: int) -> str:
    size = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class ProjectStore:
    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self._lock = threading.RLock()

    def path(self, pid: str, *parts: str) -> str:
        if not ID_RE.match(pid or ""):
            raise ProjectError("Mã dự án không hợp lệ")
        return os.path.join(self.root, pid, *parts)

    def init(self, pid, name, video_file, video_name, video_size, srt_name, srt_size) -> dict:
        meta = {
            "id": pid, "name": name, "created": now_iso(), "updated": now_iso(),
            "video": {"file": video_file, "name": video_name, "size": video_size,
                      "size_text": fmt_size(video_size)},
            "srt": {"file": "subs.srt", "name": srt_name, "size": srt_size,
                    "size_text": fmt_size(srt_size)},
            "runs": [],
        }
        with self._lock:
            self._write(pid, meta)
        return meta

    def _write(self, pid, meta):
        os.makedirs(self.path(pid), exist_ok=True)
        tmp = self.path(pid, "project.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path(pid, "project.json"))

    def load(self, pid) -> dict:
        try:
            with open(self.path(pid, "project.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            raise ProjectError("Không mở được dự án") from e

    def detail(self, pid) -> dict:
        return self.load(pid)

    def _summary(self, m) -> dict:
        runs = m.get("runs", [])
        last = runs[-1] if runs else None
        return {
            "id": m["id"], "name": m.get("name", ""),
            "created": m.get("created", ""), "updated": m.get("updated", ""),
            "video": m.get("video", {}), "srt": m.get("srt", {}),
            "runs": len(runs),
            "last": ({"status": last.get("status", ""), "created": last.get("created", ""),
                      "params": last.get("params", {}), "outputs": last.get("outputs", [])}
                     if last else None),
            "has_thumb": os.path.isfile(self.path(m["id"], "thumb.jpg")),
        }

    def list(self) -> list[dict]:
        out = []
        try:
            names = os.listdir(self.root)
        except OSError:
            return out
        for n in names:
            if not ID_RE.match(n):
                continue
            try:
                out.append(self._summary(self.load(n)))
            except ProjectError:
                continue
        out.sort(key=lambda m: m.get("updated", ""), reverse=True)
        return out

    def add_run(self, pid, run) -> None:
        with self._lock:
            m = self.load(pid)
            m.setdefault("runs", []).append(run)
            m["updated"] = now_iso()
            self._write(pid, m)

    def update_run(self, pid, run_id, **fields) -> None:
        with self._lock:
            m = self.load(pid)
            for r in m.get("runs", []):
                if r.get("id") == run_id:
                    r.update(fields)
                    break
            m["updated"] = now_iso()
            self._write(pid, m)

    def delete(self, pid) -> None:
        with self._lock:
            d = self.path(pid)
            if not os.path.isdir(d):
                raise ProjectError("Không tìm thấy dự án")
            shutil.rmtree(d)
