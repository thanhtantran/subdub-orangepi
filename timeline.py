"""Co giãn timeline để giọng đọc (dub) khớp với hình và phụ đề.

Ràng buộc: VIDEO KHÔNG ĐƯỢC KÉO DÃN HAY CO LẠI (không giữ khung hình, không đổi tốc độ hình).
Mốc `start`/`end` của SRT (đã sync với hình) là điểm neo. Với mỗi cue, thứ tự xử lý là:

  1. Giọng bắt đầu đúng mốc `start` (hoặc ngay sau giọng cue trước nếu cue trước đọc lố).
  2. Chưa vừa  -> ĐẨY GIỌNG LÊN TRƯỚC hình, tối đa `max_lead` giây (chỉ lùi đúng mức cần thiết).
  3. Vẫn chưa vừa -> cho phép giọng kết thúc TRỄ hơn `end`, tối đa `max_delay` giây
                     (cue sau bị đẩy trễ theo, cũng không quá `max_delay`).
  4. Vẫn chưa vừa -> tăng tốc giọng nhẹ (atempo) tới `max_speedup`.
  5. Vẫn chưa vừa -> CẮT BỚT giọng (fade-out ngắn) cho vừa khung cho phép.
Giọng không bao giờ vượt quá độ dài video; cue nằm sát cuối video bị cắt/bỏ giọng.
Lưu ý: hai câu liền nhau luôn cách nhau `gap` (mặc định 0.08 s) nên mức trễ thực tế của một cue có thể
vượt `max_delay` tối đa đúng bằng `gap`.

Cửa sổ cho phép của cue i:   bắt đầu >= start_i - max_lead
                             kết thúc <= min(end_i + max_delay, start_{i+1} + max_delay - gap, hết video)
"""
from dataclasses import dataclass, field
from typing import Optional

from srt_utils import Cue

EPS = 1e-6


@dataclass
class Placement:
    cue: Cue
    voice_start: Optional[float] = None  # None: không có giọng (hoặc bị bỏ)
    voice_dur: float = 0.0               # độ dài cuối cùng trong video (sau tăng tốc, sau khi cắt)
    tempo: float = 1.0
    cut_sec: float = 0.0                 # số giây bị cắt ở cuối
    status: str = "none"                 # ok | early | late | fast | trimmed | dropped | none
    sub_start: float = 0.0
    sub_end: float = 0.0

    @property
    def shift(self) -> float:
        return 0.0 if self.voice_start is None else self.voice_start - self.cue.start


@dataclass
class Plan:
    items: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def sub_cues(self) -> list:
        """Phụ đề đã căn lại (bỏ cue bị đẩy ra ngoài cuối video)."""
        vis = [p for p in self.items if p.sub_end - p.sub_start >= 0.05]
        return [Cue(i, p.sub_start, p.sub_end, p.cue.text) for i, p in enumerate(vis, 1)]


def plan_timeline(cues, durations, *, video_dur, base_speed=1.0, max_speedup=1.3,
                  max_lead=1.5, max_delay=1.5, gap=0.08, min_voice=0.35,
                  min_sub_len=0.4) -> Plan:
    """cues: đã sắp theo start. durations: {cue.index: thời lượng giọng gốc (giây)}."""
    base = max(0.5, base_speed)
    cap = max(max_speedup, base)
    end_hard = video_dur - 0.05 if video_dur else float("inf")
    items, cursor = [], 0.0

    for i, c in enumerate(cues):
        d = durations.get(c.index)
        if d is None or d <= 0:
            items.append(Placement(c, sub_start=c.start, sub_end=min(c.end, end_hard + 0.05)))
            cursor = max(cursor, c.end)          # phụ đề cue này vẫn hiển thị: cue sau không lấn vào
            continue

        nxt = cues[i + 1].start if i + 1 < len(cues) else float("inf")
        limit = min(c.end + max_delay, nxt + max_delay - gap, end_hard)
        limit = max(limit, min(c.end, end_hard))          # SRT chồng lấn: không thu hẹp dưới `end`

        dur_base = d / base
        start0 = max(c.start, cursor)
        status = "ok"

        if start0 + dur_base <= limit + EPS:                # vừa khung, không cần xử lý gì
            start, tempo = start0, base
        else:
            start_min = max(c.start - max_lead, cursor)     # sớm nhất có thể
            start_fit = limit - dur_base                    # muộn nhất để vừa ở tốc độ cơ bản
            if start_fit >= start_min - EPS:                # chỉ cần đẩy sớm hơn
                start, tempo = max(start_fit, start_min), base
            else:                                           # đẩy sớm tối đa rồi tăng tốc
                start = start_min
                avail = limit - start
                need = d / avail if avail > 0.05 else float("inf")
                tempo = min(max(need, base), cap)
                if tempo > base + 0.01:
                    status = "fast"

        dur = d / tempo
        cut = 0.0
        if start + dur > limit + 1e-3:                      # vẫn quá dài: cắt bớt
            keep = limit - start
            if keep < min_voice:
                items.append(Placement(c, status="dropped", sub_start=c.start,
                                       sub_end=min(c.end, end_hard + 0.05)))
                cursor = max(cursor, c.end)      # như trên: giữ chỗ cho phụ đề của cue bị bỏ giọng
                continue
            cut, dur, status = dur - keep, keep, "trimmed"

        if status in ("ok", "fast"):
            if start < c.start - 0.05:
                status = "early" if status == "ok" else status
            elif start > c.start + 0.05 and status == "ok":
                status = "late"

        items.append(Placement(
            c, voice_start=start, voice_dur=dur, tempo=tempo, cut_sec=cut, status=status,
            sub_start=start, sub_end=min(max(c.end, start + dur), end_hard + 0.05)))
        cursor = start + dur + gap

    # Phụ đề: luôn đúng thứ tự, không chồng nhau, nằm trong video. Duyệt tuần tự:
    #  - cue sau bắt đầu sớm hơn (giọng đẩy lên trước) -> cắt đuôi phụ đề cue trước tại đó
    #  - cue sau bắt đầu quá gần/trước cue trước (do giọng cue trước bị dời) -> đẩy cue sau xuống
    #    ngay sau khi cue trước hiển thị tối thiểu `min_sub_len`
    vid_end = video_dur if video_dur else float("inf")
    prev = None
    for p in items:
        if prev is not None:
            p.sub_start = max(p.sub_start, prev.sub_start + min_sub_len)
            prev.sub_end = min(prev.sub_end, p.sub_start)
        p.sub_end = min(max(p.sub_end, p.sub_start + min_sub_len), vid_end)
        prev = p

    voiced = [p for p in items if p.voice_start is not None]
    count = lambda s: [p.cue.index for p in items if p.status == s]  # noqa: E731
    plan = Plan(items)
    plan.stats = {
        "voiced": len(voiced),
        "early": count("early"), "late": count("late"), "fast": count("fast"),
        "trimmed": [(p.cue.index, p.cut_sec) for p in items if p.status == "trimmed"],
        "dropped": count("dropped"),
        "max_lead_used": max([0.0] + [-p.shift for p in voiced]),
        "max_delay_used": max([0.0] + [p.shift for p in voiced]),
        "max_tempo": max((p.tempo for p in voiced), default=1.0),
        "voice_end": max((p.voice_start + p.voice_dur for p in voiced), default=0.0),
    }
    return plan
