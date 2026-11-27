"""Pipeline: SRT -> TTS -> track giọng nói -> ffmpeg (rkmpp) -> video."""
import json
import logging
import os
import re
import shutil
import subprocess
import time
import traceback
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

from srt_utils import Cue, parse_srt, write_srt, decode_bytes
from timeline import plan_timeline
from tts_client import TTSClient

SR = 48000  # sample rate nội bộ của track giọng nói
log = logging.getLogger("subdub.pipeline")


class PipelineError(RuntimeError):
    pass


# ----------------------------------------------------------------- ffmpeg tiện ích
def run_capture(cmd, timeout=None) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return (p.stdout or "") + (p.stderr or "")


def detect_caps(cfg) -> dict:
    caps = _detect_caps(cfg)
    caps["libass_fallback"] = None
    if caps.get("ok") and not caps.get("libass"):
        alt = _ffmpeg_with_libass(caps.get("ffmpeg_path"))
        if alt:
            caps["libass_fallback"] = {
                "ffmpeg_path": alt["ffmpeg_path"],
                "version": alt.get("version", ""),
                "libx264": alt.get("libx264", False),
            }
    return caps


def _detect_caps(cfg) -> dict:
    ff = cfg.get("ffmpeg", "ffmpeg")
    caps = _probe_ffmpeg(ff)
    caps["auto_switched"] = False
    if not caps.get("ok") or caps["h264_rkmpp"] or caps["hevc_rkmpp"]:
        return caps
    # ffmpeg đang trỏ tới không có rkmpp: tìm bản khác đã cài trên máy
    current = caps["ffmpeg_path"]
    for cand in _FFMPEG_CANDIDATES:
        try:
            if not os.path.isfile(cand) or not os.access(cand, os.X_OK):
                continue
            if os.path.samefile(cand, current):
                continue
        except OSError:
            continue
        alt = _probe_ffmpeg(cand)
        if not alt.get("ok") or not (alt["h264_rkmpp"] or alt["hevc_rkmpp"]):
            continue
        alt["configured"] = ff
        alt["suggested_ffmpeg"] = cand
        alt["auto_switched"] = os.path.basename(ff) == ff  # chỉ tự đổi khi config là tên trần
        if alt["auto_switched"]:
            return alt
        caps["suggested_ffmpeg"] = cand
        return caps
    return caps


def _ffmpeg_with_libass(exclude_path):
    """Tìm binary ffmpeg khác có filter subtitles + libx264 để burn khi bản chính thiếu libass."""
    cands = list(_FFMPEG_CANDIDATES)
    found = shutil.which("ffmpeg")
    if found:
        cands.append(found)
    seen = set()
    exclude = os.path.realpath(exclude_path) if exclude_path else ""
    for cand in cands:
        try:
            if not os.path.isfile(cand) or not os.access(cand, os.X_OK):
                continue
            real = os.path.realpath(cand)
            if real in seen or real == exclude:
                continue
            seen.add(real)
        except OSError:
            continue
        alt = _probe_ffmpeg(cand)
        if alt.get("ok") and alt.get("libass") and alt.get("libx264"):
            return alt
    return None


def _codec_names(text: str) -> set[str]:
    """Tên codec từ output `ffmpeg -encoders` / `-decoders` (bỏ cột mô tả)."""
    names = set()
    for line in text.splitlines():
        m = re.match(r"\s*[VAS][\w.]{5}\s+(\S+)", line)
        if m and not m.group(1).startswith("="):
            names.add(m.group(1))
    return names


_FFMPEG_CANDIDATES = ("/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg", "/opt/ffmpeg/bin/ffmpeg")


def _probe_ffmpeg(ff: str) -> dict:
    path = shutil.which(ff) or ff
    try:
        ver = run_capture([ff, "-hide_banner", "-version"], 20)
        enc = run_capture([ff, "-hide_banner", "-encoders"], 20)
        dec = run_capture([ff, "-hide_banner", "-decoders"], 20)
        hwa = run_capture([ff, "-hide_banner", "-hwaccels"], 20)
        filt = run_capture([ff, "-hide_banner", "-filters"], 20)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "configured": ff, "ffmpeg_path": path}
    encoders, decoders = _codec_names(enc), _codec_names(dec)
    lines = ver.splitlines()
    hwaccel = "rkmpp" in {ln.strip() for ln in hwa.splitlines()} or "rkmpp" in hwa
    return {
        "ok": True,
        "configured": ff,
        "ffmpeg_path": path,
        "version": lines[0] if lines else "",
        "config": next((ln.strip() for ln in lines if "configuration:" in ln), ""),
        "h264_rkmpp": "h264_rkmpp" in encoders,
        "hevc_rkmpp": "hevc_rkmpp" in encoders,
        "libx264": "libx264" in encoders,
        "h264_rkmpp_decode": "h264_rkmpp" in decoders,
        "hevc_rkmpp_decode": "hevc_rkmpp" in decoders,
        "rkmpp_hwaccel": hwaccel,
        "rkmpp_decode": hwaccel or "h264_rkmpp" in decoders or "hevc_rkmpp" in decoders,
        "libass": "subtitles" in filt,
    }


def probe(cfg, path) -> dict:
    out = run_capture([
        cfg.get("ffprobe", "ffprobe"), "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", path], 60)
    try:
        data = json.loads(out)
    except json.JSONDecodeError as e:
        raise PipelineError(f"ffprobe không đọc được video: {out[:200]}") from e
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise PipelineError("File không có luồng video")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    # Giới hạn cứng là độ dài LUỒNG HÌNH (container có thể dài hơn vì audio dài hơn vài chục ms)
    vdur = float(v.get("duration") or 0)
    fdur = float(data.get("format", {}).get("duration") or 0)
    dur = vdur if vdur > 0 else fdur
    br = int(data.get("format", {}).get("bit_rate") or 0)
    return {"duration": dur, "has_audio": has_audio, "bitrate": br,
            "width": v.get("width"), "height": v.get("height"),
            "codec": v.get("codec_name")}


def wav_duration(path) -> float:
    with wave.open(path, "rb") as w:
        return w.getnframes() / float(w.getframerate())


def to_wav(cfg, src_bytes: bytes, dst: str, tempo: float = 1.0, lead_trim=True):
    """Chuyển bytes audio bất kỳ -> wav mono 48k s16, tuỳ chọn đổi tốc độ (atempo)."""
    af = []
    if lead_trim:
        # cắt khoảng lặng đầu để khớp mốc thời gian phụ đề
        af.append("silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05")
    if abs(tempo - 1.0) > 0.01:
        af.append(f"atempo={tempo:.4f}")
    cmd = [cfg.get("ffmpeg", "ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
           "-i", "pipe:0"]
    if af:
        cmd += ["-af", ",".join(af)]
    cmd += ["-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", dst]
    p = subprocess.run(cmd, input=src_bytes, capture_output=True)
    if p.returncode != 0 or not os.path.exists(dst):
        raise PipelineError("ffmpeg không chuyển được audio TTS: "
                            + p.stderr.decode(errors="replace")[-300:])


# ----------------------------------------------------------------- job
class Job:
    def __init__(self, job_id, workdir, project_id=""):
        self.id = job_id
        self.project_id = project_id
        self.workdir = workdir
        self.status = "queued"   # queued | running | done | error
        self.stage = ""
        self.progress = 0.0
        self.logs: list[str] = []
        self.outputs: list[dict] = []
        self.error = ""

    def log(self, msg):
        stamp = time.strftime("%H:%M:%S")
        text = str(msg)
        lines = text.splitlines() or [""]
        for ln in lines:
            line = f"[{stamp}] {ln}"
            self.logs.append(line)
            log.info("[%s/%s] %s", self.project_id or "-", self.id, line)
        self.logs = self.logs[-600:]

    def set(self, stage=None, progress=None):
        if stage is not None and stage != self.stage:
            self.stage = stage
            self.log(f"Bước: {stage}")
        if progress is not None:
            self.progress = max(0.0, min(100.0, progress))

    def to_dict(self):
        return {"id": self.id, "project_id": self.project_id, "status": self.status,
                "stage": self.stage, "progress": round(self.progress, 1),
                "logs": self.logs[-250:], "outputs": self.outputs, "error": self.error}


# ----------------------------------------------------------------- TTS + track giọng
def synthesize_all(job: Job, cfg, cues: list[Cue], p: dict, cache_dir: str):
    """Gọi TTS song song. Trả về ({cue.index: wav}, server_tự_đổi_tốc_độ?)."""
    tcfg = cfg["tts"]
    provider = p.get("provider") or tcfg.get("provider", "vieneu")
    client = TTSClient(tcfg, cache_dir, provider)
    seg_dir = os.path.join(job.workdir, "tts")
    os.makedirs(seg_dir, exist_ok=True)
    voice = p.get("voice") or client.default_voice
    lang = p.get("lang") or tcfg.get("default_lang", "vi")
    native = client.supports_speed
    speed = float(p.get("tts_speed") or 1.0) if native else 1.0
    # [[regex, thay thế], ...] chỉ áp dụng cho văn bản đưa vào TTS (vd cách đọc "llms.txt")
    repl = [(re.compile(a), b) for a, b in tcfg.get("replacements", [])]
    todo = [c for c in cues if c.spoken]
    job.log(f"TTS: {client.label} · giọng {voice}"
            + (f" · tốc độ {speed:.2f}× (server)" if native else f" · tốc độ {p.get('tts_speed', 1.0):.2f}× (ffmpeg)"))
    job.set("Tổng hợp giọng đọc (TTS)", 2)

    def speak(c: Cue) -> str:
        t = c.spoken
        for rx, b in repl:
            t = rx.sub(b, t)
        return t

    def work(c: Cue):
        try:
            raw = client.synth_raw(speak(c), voice, lang, speed)
            dst = os.path.join(seg_dir, f"{c.index:05d}.wav")
            to_wav(cfg, raw, dst)
            return c.index, dst
        except Exception as e:  # noqa: BLE001 - gắn thêm ngữ cảnh cue để biết lỗi ở đâu
            snippet = " ".join(c.spoken.split())[:90]
            raise PipelineError(
                f"cue #{c.index} ({c.start:.1f}–{c.end:.1f}s, giọng {voice}, "
                f"{len(c.spoken)} ký tự) — {type(e).__name__}: {e} | \"{snippet}\""
            ) from e

    out = {}
    done = 0
    with ThreadPoolExecutor(max_workers=int(tcfg.get("workers", 2))) as ex:
        futs = [ex.submit(work, c) for c in todo]
        for f in as_completed(futs):
            try:
                idx, dst = f.result()
            except Exception as e:  # noqa: BLE001 - hủy các cue còn lại, báo rõ cue lỗi
                for x in futs:
                    x.cancel()
                raise PipelineError(f"TTS thất bại sau {done}/{len(todo)} cue: {e}") from e
            out[idx] = dst
            done += 1
            try:
                wdur = wav_duration(dst)
            except Exception:  # noqa: BLE001 - chỉ để log
                wdur = 0.0
            job.set(f"TTS {done}/{len(todo)}", 2 + 38.0 * done / len(todo))
            job.log(f"TTS cue #{idx}: {wdur:.2f}s")
    return out, native


def build_voice_track(job: Job, cfg, plan, wavs: dict, total_dur: float, out_path: str):
    """Ghép các đoạn giọng vào đúng vị trí trong plan. Track luôn ngắn hơn hoặc bằng video."""
    n_samples = int(total_dur * SR)
    buf = np.zeros(n_samples, dtype=np.int32)
    n = 0
    for pl in plan.items:
        if pl.voice_start is None:
            continue
        if pl.cue.index not in wavs:
            raise PipelineError(
                f"Thiếu file giọng của cue #{pl.cue.index} khi ghép track "
                f"(TTS chỉ trả về {len(wavs)} file)")
        wpath = wavs[pl.cue.index]
        try:
            if abs(pl.tempo - 1.0) > 0.01:
                tmp = wpath + ".fit.wav"
                with open(wpath, "rb") as f:
                    to_wav(cfg, f.read(), tmp, tempo=pl.tempo, lead_trim=False)
                wpath = tmp
            with wave.open(wpath, "rb") as w:
                data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.int32)
        except Exception as e:  # noqa: BLE001
            raise PipelineError(
                f"Ghép giọng cue #{pl.cue.index} ({os.path.basename(wpath)}) lỗi "
                f"{type(e).__name__}: {e}") from e
        keep = int(round(pl.voice_dur * SR))
        if pl.cut_sec > 0 and keep < len(data):
            data = data[:keep].copy()
            fade = min(int(0.12 * SR), len(data))            # fade-out 120 ms để không bị "tách"
            if fade > 0:
                data[-fade:] = (data[-fade:] * np.linspace(1.0, 0.0, fade)).astype(np.int32)
        i = max(0, int(round(pl.voice_start * SR)))
        j = min(i + len(data), n_samples)                    # không bao giờ vượt quá video
        if j > i:
            buf[i:j] += data[:j - i]
            n += 1
    pcm = np.clip(buf, -32768, 32767).astype(np.int16)
    with wave.open(out_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    job.log(f"Track giọng nói: {n} đoạn")


# ----------------------------------------------------------------- render
def _ass_color_style(font, size_px_720, fonts_dir):
    """libass quy chiếu SRT về khung cao 288px -> đổi 'px trên video 720p' sang đơn vị đó,
    nhờ vậy chữ luôn cùng tỉ lệ so với chiều cao video dù độ phân giải là bao nhiêu."""
    k = 288.0 / 720.0
    return (f"FontName={font},FontSize={size_px_720 * k:.1f},PrimaryColour=&H00FFFFFF,"
            f"OutlineColour=&H00000000,BorderStyle=1,Outline={1.3:.1f},Shadow=0,"
            f"MarginV={int(round(24 * k))},Alignment=2")


def _filter_path(path) -> str:
    """Đường dẫn trong filter ffmpeg: dùng '/' và escape ':' (ổ đĩa Windows)."""
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def build_cmd(cfg, p, video, voice, srt_name, out, mode, vinfo, hw_dec, encoder,
              ffmpeg=None):
    rcfg = cfg["render"]
    ff = ffmpeg or cfg.get("ffmpeg", "ffmpeg")
    cmd = [ff, "-y", "-hide_banner", "-nostats", "-progress", "pipe:1"]
    burn = mode == "burn"
    if burn and hw_dec:
        cmd += ["-hwaccel", "rkmpp", "-hwaccel_output_format", "drm_prime"]
    cmd += ["-i", video]
    nxt = 1
    voice_i = srt_i = None
    if voice:
        cmd += ["-i", voice]
        voice_i, nxt = nxt, nxt + 1
    if mode == "soft":
        cmd += ["-i", srt_name]
        srt_i, nxt = nxt, nxt + 1

    filters = []
    # ---- video
    if burn:
        style = _ass_color_style(p['font_name'], p['font_size'], '')
        sub = f"subtitles=filename='{srt_name}'"
        if rcfg.get("fonts_dir"):
            sub += f":fontsdir='{_filter_path(rcfg['fonts_dir'])}'"
        sub += f":force_style='{style}'"
        chain = (["hwdownload", "format=nv12"] if hw_dec else []) + [sub]
        chain.append("format=nv12" if "rkmpp" in encoder else "format=yuv420p")
        filters.append(f"[0:v:0]{','.join(chain)}[vout]")
        vmap = ["-map", "[vout]"]
    else:
        vmap = ["-map", "0:v:0"]

    # ---- audio
    has_a = vinfo["has_audio"]
    amode = p["audio_mode"]
    abr = rcfg.get("audio_bitrate", "192k")
    amap, acodec = [], []
    if voice is None:
        if has_a:
            amap = ["-map", "0:a:0"]
            acodec = ["-c:a", "copy"]
    elif amode == "replace" or not has_a:
        amap = ["-map", f"{voice_i}:a:0"]
        acodec = ["-c:a", "aac", "-b:a", abr]
    elif amode == "extra":
        amap = ["-map", "0:a:0", "-map", f"{voice_i}:a:0"]
        acodec = ["-c:a", "aac", "-b:a", abr,
                  "-metadata:s:a:0", "title=Original", "-metadata:s:a:1", "title=TTS",
                  "-disposition:a:1", "default"]
    else:  # duck
        bg = float(p["bg_volume"])
        thr = rcfg.get("duck_threshold", 0.03)
        ratio = rcfg.get("duck_ratio", 8)
        filters.append(
            f"[0:a:0]volume={bg}[bg];[{voice_i}:a:0]asplit=2[v1][v2];"
            f"[bg][v1]sidechaincompress=threshold={thr}:ratio={ratio}:attack=20:release=400[duck];"
            f"[duck][v2]amix=inputs=2:duration=first:normalize=0[aout]")
        amap = ["-map", "[aout]"]
        acodec = ["-c:a", "aac", "-b:a", abr]

    if filters:
        cmd += ["-filter_complex", ";".join(filters)]
    cmd += vmap + amap
    if srt_i is not None:
        cmd += ["-map", f"{srt_i}:0"]

    # ---- codec video
    if burn:
        if "rkmpp" in encoder:
            br = int(rcfg.get("video_bitrate_kbps") or 0)
            if not br:
                br = max(800, min(20000, int((vinfo["bitrate"] or 4_000_000) / 1000)))
            cmd += ["-c:v", encoder, "-b:v", f"{br}k"] + list(rcfg.get("rkmpp_extra_args", []))
        else:
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    else:
        cmd += ["-c:v", "copy"]
    cmd += acodec
    if srt_i is not None:
        cmd += ["-c:s", "mov_text", "-metadata:s:s:0", "language=vie",
                "-metadata:s:s:0", "title=Tiếng Việt"]
    cmd += ["-movflags", "+faststart", out]
    return cmd


def run_ffmpeg(job: Job, cmd, duration, base, span, logfile):
    """Chạy ffmpeg, cập nhật tiến độ trong [base, base+span]."""
    job.log("Lệnh ffmpeg: " + " ".join(f'"{c}"' if " " in c else c for c in cmd)
            + f"\n  stderr -> {logfile}")
    try:
        errf = open(logfile, "w", encoding="utf-8", errors="replace")
    except OSError as e:
        return False, f"Không mở được file log {logfile}: {type(e).__name__}: {e}"
    try:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf,
                                    text=True, cwd=job.workdir)
        except OSError as e:
            return False, f"Không chạy được ffmpeg ({cmd[0]}): {type(e).__name__}: {e}"
        for line in proc.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    t = int(line.split("=")[1]) / 1_000_000
                except ValueError:
                    continue
                if duration > 0:
                    job.set(progress=base + span * min(1.0, t / duration))
        proc.wait()
    finally:
        errf.close()

    if proc.returncode != 0:
        try:
            with open(logfile, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            text = f"<không đọc được {logfile}: {e}>"
        note = f"ffmpeg exit code {proc.returncode}"
        if proc.returncode < 0:
            note += (f" (signal {-proc.returncode}; nếu là 9/KILL có thể do thiếu RAM "
                     f"hoặc bị hệ thống dừng)")
        tail = text[-8000:].strip() or "(ffmpeg không in gì ra stderr)"
        return False, note + "\n" + tail
    out_path = cmd[-1]
    check_path = out_path if os.path.isabs(out_path) else os.path.join(job.workdir, out_path)
    if not os.path.exists(check_path):
        return False, f"ffmpeg báo thành công nhưng không tạo thấy file đầu ra: {check_path}"
    return True, ""


def choose_encoder(p, caps):
    enc = p["encoder"]
    if enc == "auto":
        if caps.get("h264_rkmpp"):
            return "h264_rkmpp"
        return "libx264"
    return enc


def render_video(job: Job, cfg, p, caps, video, voice, srt_name, vinfo, stem):
    modes = {"burn": ["burn"], "soft": ["soft"], "both": ["soft", "burn"]}[p["sub_mode"]]
    span_each = 55.0 / len(modes)
    for k, mode in enumerate(modes):
        suffix = {"burn": "_burn", "soft": "_soft"}[mode]
        out_name = f"{stem}{suffix}.mp4"
        out = os.path.join(job.workdir, out_name)
        base = 45 + span_each * k
        job.set(f"Render {mode} ({k + 1}/{len(modes)})", base)

        encoder = choose_encoder(p, caps)
        attempts = []  # (ffmpeg, hw_decode, encoder); ffmpeg=None -> binary mặc định
        if mode == "burn" and not caps.get("libass"):
            fb = caps.get("libass_fallback")
            if not fb:
                raise PipelineError(
                    f"ffmpeg '{caps.get('ffmpeg_path')}' không có filter 'subtitles' (libass), "
                    "không thể burn phụ đề. Cài ffmpeg có --enable-libass hoặc trỏ "
                    "SUBDUB_FFMPEG sang bản khác; kiểm tra bằng: "
                    "ffmpeg -hide_banner -filters | grep subtitles")
            job.log(f"CẢNH BÁO: ffmpeg chính thiếu libass; burn phụ đề bằng "
                    f"{fb['ffmpeg_path']} (software/libx264)")
            attempts.append((fb["ffmpeg_path"], False, "libx264"))
        elif mode == "burn":
            hw = (p["decoder"] == "rkmpp") or (p["decoder"] == "auto" and caps.get("rkmpp_decode"))
            attempts.append((None, hw, encoder))
            if hw:
                attempts.append((None, False, encoder))
            if "rkmpp" in encoder and caps.get("libx264"):
                attempts.append((None, False, "libx264"))
        else:
            attempts.append((None, False, encoder))

        ok, tail = False, ""
        job.log(f"{out_name}: thử {len(attempts)} cấu hình render: "
                + ", ".join(f"{os.path.basename(ff or cfg.get('ffmpeg', 'ffmpeg'))}+"
                            f"{'rkmpp' if hw else 'software'}+{enc if mode == 'burn' else 'copy'}"
                            for ff, hw, enc in attempts))
        for n, (ff_bin, hw, enc) in enumerate(attempts, 1):
            label = f"decode={'rkmpp' if hw else 'software'}, encode={enc if mode == 'burn' else 'copy'}"
            if ff_bin:
                label += f", ffmpeg={ff_bin}"
            job.set(f"Render {mode} ({k + 1}/{len(modes)}) · thử {n}/{len(attempts)}: {label}", base)
            job.log(f"Thử render {out_name} lần {n}/{len(attempts)} ({label})")
            cmd = build_cmd(cfg, p, video, voice, srt_name, out_name, mode, vinfo, hw, enc,
                            ffmpeg=ff_bin)
            ok, tail = run_ffmpeg(job, cmd, vinfo["duration"], base, span_each,
                                  os.path.join(job.workdir, f"ffmpeg_{mode}.log"))
            if ok:
                job.log(f"Xong {out_name} (decode={'rkmpp' if hw else 'software'}, "
                        f"encode={enc if mode == 'burn' else 'copy'})")
                break
            job.log(f"Thử {n}/{len(attempts)} THẤT BẠI ({label}):\n{tail[-2500:]}")
        if not ok:
            raise PipelineError(
                f"ffmpeg render {out_name} thất bại sau {len(attempts)} cấu hình. "
                f"Chi tiết stderr:\n{tail[-4000:]}")
        job.outputs.append({"name": out_name, "mode": mode,
                            "size": f"{os.path.getsize(out) / 1e6:.1f} MB"})


def run_job(job: Job, cfg: dict, p: dict, video_path: str, srt_path: str,
            cache_dir: str):
    started = time.monotonic()
    try:
        job.status = "running"
        job.log(f"Bắt đầu job · project {job.project_id or '-'} · thư mục {job.workdir}")
        job.log(f"Cấu hình: dub={p.get('dub')} · phụ đề={p.get('sub_mode')} · "
                f"audio={p.get('audio_mode')} · TTS={p.get('provider')} · "
                f"giọng={p.get('voice') or '(mặc định)'} · font={p.get('font_name')} "
                f"{p.get('font_size')}px · decoder={p.get('decoder')} · encoder={p.get('encoder')}")
        job.log(f"Input: video={video_path} · srt={srt_path} · cache={cache_dir}")
        caps = detect_caps(cfg)
        job.log(f"ffmpeg={caps.get('ffmpeg_path')} · rkmpp encode="
                f"{'có' if (caps.get('h264_rkmpp') or caps.get('hevc_rkmpp')) else 'không'} · "
                f"rkmpp decode={'có' if caps.get('rkmpp_decode') else 'không'} · "
                f"libx264={'có' if caps.get('libx264') else 'không'} · "
                f"libass={'có' if caps.get('libass') else 'không'}")
        if not caps.get("ok"):
            raise PipelineError("Không chạy được ffmpeg: " + caps.get("error", ""))
        if p.get("sub_mode") in ("burn", "both") and not caps.get("libass"):
            fb = caps.get("libass_fallback")
            if fb:
                job.log(f"CẢNH BÁO: ffmpeg chính thiếu filter 'subtitles' (libass); "
                        f"burn phụ đề sẽ dùng {fb['ffmpeg_path']} (software/libx264)")
            else:
                raise PipelineError(
                    f"ffmpeg '{caps.get('ffmpeg_path')}' không có filter 'subtitles' (libass), "
                    "không thể burn phụ đề. Cài ffmpeg có --enable-libass hoặc trỏ "
                    "SUBDUB_FFMPEG sang bản khác; kiểm tra bằng: "
                    "ffmpeg -hide_banner -filters | grep subtitles")
        job.set("Đọc video & phụ đề", 1)
        vinfo = probe(cfg, video_path)
        with open(srt_path, "rb") as f:
            cues = parse_srt(decode_bytes(f.read()))
        if not cues:
            raise PipelineError("Không đọc được cue nào trong file SRT")
        dur = vinfo["duration"]
        job.log(f"Video {vinfo['width']}x{vinfo['height']} {vinfo['codec']} "
                f"{dur:.1f}s; {len(cues)} cue")

        # Cue nằm ngoài video: bỏ cue bắt đầu sau khi video hết, cảnh báo cue bị cắt cuối
        beyond = [c for c in cues if c.start >= dur - 0.3]
        if beyond:
            job.log(f"CẢNH BÁO: {len(beyond)} cue bắt đầu sau khi video kết thúc ({dur:.1f}s) "
                    f"nên bị bỏ: " + ", ".join(f"#{c.index}" for c in beyond))
            cues = [c for c in cues if c not in beyond]
        cut = [c for c in cues if c.end > dur + 0.05]
        if cut:
            job.log("CẢNH BÁO: cue kết thúc sau video, phần thừa sẽ bị cắt: "
                    + ", ".join(f"#{c.index}" for c in cut))

        srt_name = "subs.srt"
        write_srt(cues, os.path.join(job.workdir, srt_name))  # UTF-8 chuẩn, tên đơn giản

        voice_path = None
        retimed = False
        if p["dub"]:
            wavs, native_speed = synthesize_all(job, cfg, cues, p, cache_dir)
            durs = {i: wav_duration(w) for i, w in wavs.items()}
            job.log(f"TTS xong: {len(durs)} file · tổng {sum(durs.values()):.1f}s tiếng nói")
            job.set("Co giãn timeline", 41)
            rc = cfg["render"]
            plan = plan_timeline(
                cues, durs, video_dur=dur,
                base_speed=1.0 if native_speed else p["tts_speed"],
                max_speedup=p["max_speedup"], max_lead=p["max_lead"], max_delay=p["max_delay"],
                gap=rc.get("gap_sec", 0.08))
            st = plan.stats
            job.log(f"Timeline: {st['voiced']} đoạn giọng; đẩy sớm tối đa {st['max_lead_used']:.1f}s "
                    f"(cho phép {p['max_lead']:.1f}s), đẩy trễ tối đa {st['max_delay_used']:.1f}s "
                    f"(cho phép {p['max_delay']:.1f}s); tăng tốc tối đa {st['max_tempo']:.2f}x; "
                    f"giọng kết thúc ở {st['voice_end']:.1f}s / video {dur:.1f}s")
            if st["early"]:
                job.log("Đẩy giọng lên trước hình: " + ", ".join(f"#{i}" for i in st["early"]))
            if st["fast"]:
                job.log("Tăng tốc giọng: " + ", ".join(f"#{i}" for i in st["fast"]))
            if st["trimmed"]:
                job.log("CẢNH BÁO: phải CẮT BỚT giọng ở cue " + ", ".join(
                    f"#{i} (-{s:.1f}s)" for i, s in st["trimmed"]) + " — nên rút gọn lời hoặc tăng giới hạn")
            if st["dropped"]:
                job.log("CẢNH BÁO: không còn chỗ cho giọng ở cue " + ", ".join(
                    f"#{i}" for i in st["dropped"]) + " (bị bỏ giọng)")
            if p["retime_sub"]:
                write_srt(plan.sub_cues(), os.path.join(job.workdir, srt_name))
                retimed = True
            job.set("Ghép track giọng nói", 43)
            voice_path = os.path.join(job.workdir, "voice.wav")
            build_voice_track(job, cfg, plan, wavs, dur, voice_path)

        stem = os.path.splitext(os.path.basename(video_path))[0]
        render_video(job, cfg, p, caps, video_path, voice_path, srt_name, vinfo, stem)
        if retimed:
            name = f"{stem}_retimed.srt"
            shutil.copyfile(os.path.join(job.workdir, srt_name), os.path.join(job.workdir, name))
            job.outputs.append({"name": name, "mode": "srt", "size": "SRT đã căn lại"})
        job.log(f"Hoàn tất sau {time.monotonic() - started:.1f}s · "
                f"output: {', '.join(o['name'] for o in job.outputs)}")
        job.set("Hoàn tất", 100)
        job.status = "done"
    except Exception as e:  # noqa: BLE001
        detail = str(e).strip() or f"{type(e).__name__}: (không có thông điệp)"
        failed_stage = job.stage or "không rõ bước"
        job.status = "error"
        job.error = detail
        job.set(f"Lỗi tại: {failed_stage}")
        job.log("LỖI: " + detail)
        job.log("Chi tiết kỹ thuật:\n" + traceback.format_exc())
        log.error("Job %s/%s thất bại tại '%s': %s",
                  job.project_id or "-", job.id, failed_stage, detail)
