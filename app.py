#!/usr/bin/env python3
"""SubDub Orange Pi - web UI gắn phụ đề SRT + lồng tiếng TTS vào video (Rockchip 3588 / rkmpp)."""
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import traceback
import uuid

from flask import (Flask, Response, jsonify, render_template, request,
                   send_file, send_from_directory)

import pipeline
import projects
from envfile import EnvFileError
from settings import SettingsError, load_settings, ui_defaults
from srt_utils import decode_bytes, parse_srt, srt_to_vtt
from tts_client import TTSClient, TTSError

logging.basicConfig(level=logging.INFO,
                    format="[subdub] %(levelname)-7s %(message)s")
LOG = logging.getLogger("subdub.app")

BASE = os.path.dirname(os.path.abspath(__file__))

try:
    CFG, SETTINGS_INFO = load_settings(BASE)   # đọc .env -> os.environ, rồi config.json + ghi đè từ env
except (SettingsError, EnvFileError, OSError, json.JSONDecodeError) as e:
    raise SystemExit(f"Lỗi cấu hình: {e}")


def _resolve_tool(key: str) -> None:
    """Đường dẫn tuyệt đối không tồn tại (vd. chạy thử trên Windows) -> dùng lệnh cùng tên trong PATH."""
    path = str(CFG.get(key) or key)
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return
    # "/usr/local/bin/ffmpeg" không được coi là tuyệt đối trên Windows -> nhận diện theo dấu "/" hoặc "\".
    if not (os.path.isabs(path) or "/" in path or "\\" in path):
        return
    alt = shutil.which(os.path.basename(path))
    if alt:
        LOG.warning("%s=%s không dùng được; chuyển sang %s", key, path, alt)
        CFG[key] = alt


_resolve_tool("ffmpeg")
_resolve_tool("ffprobe")

DATA = os.path.abspath(os.path.join(BASE, CFG.get("data_dir", "data")))
CACHE_DIR = os.path.join(DATA, "tts_cache")
STORE = projects.ProjectStore(os.path.join(DATA, "projects"))
os.makedirs(CACHE_DIR, exist_ok=True)

_fonts_dir = CFG.get("render", {}).get("fonts_dir") or ""
if _fonts_dir and not os.path.isabs(_fonts_dir):
    CFG["render"]["fonts_dir"] = os.path.join(BASE, _fonts_dir)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = int(CFG.get("max_upload_mb", 4096)) * 1024 * 1024

JOBS: dict[str, pipeline.Job] = {}
RUN_LOCK = threading.Semaphore(1)  # chỉ render 1 job một lúc (Orange Pi tài nguyên hạn chế)
VOICES: dict[str, tuple[float, list]] = {}
VOICES_LOCK = threading.Lock()
VOICES_TTL = 600

_ENVREF = re.compile(r"\$\{(\w+)\}")
_VIDEO_EXT = (".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi", ".ts")
_ENV_HELP = {
    "TTS_BASE_URL": "http://<địa-chỉ-vieneu>:<cổng>",
    "TTS_API_KEY": "<khoá API của VieNeu>",
    "KORVATTS_BASE_URL": "https://<địa-chỉ-korva>",
    "KORVATTS_API_TOKEN": "<token KorvaTTS>",
}

PROVIDERS = CFG["tts"].get("providers") or {}

# Nếu lệnh ffmpeg mặc định trỏ tới bản không có rkmpp (PATH khác bản /usr/local/bin), tự dùng bản có rkmpp.
_START_CAPS = pipeline.detect_caps(CFG)
AUTO_FFMPEG_FROM = _START_CAPS.get("configured") if _START_CAPS.get("auto_switched") else None
if AUTO_FFMPEG_FROM:
    CFG["ffmpeg"] = _START_CAPS["ffmpeg_path"]
    if CFG.get("ffprobe", "ffprobe") == "ffprobe":
        sibling = os.path.join(os.path.dirname(_START_CAPS["ffmpeg_path"]), "ffprobe")
        if os.path.isfile(sibling) and os.access(sibling, os.X_OK):
            CFG["ffprobe"] = sibling


# ----------------------------------------------------------------- tiện ích
def _num(form, key, default, lo, hi):
    try:
        v = float(form.get(key, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _choice(form, key, options, default):
    v = form.get(key, default)
    return v if v in options else default


def _safe_name(name: str, fallback: str) -> str:
    name = os.path.basename(name or "")
    name = re.sub(r"[^\w.\-]+", "_", name, flags=re.UNICODE).strip("._")
    return name or fallback


def _display_url(template: str) -> str:
    url = os.path.expandvars(template or "")
    return "(chưa đặt biến môi trường)" if "$" in url else url


def _provider_caps() -> list:
    out = []
    for pid, pc in PROVIDERS.items():
        missing = sorted({n for n in _ENVREF.findall(json.dumps(pc)) if not os.environ.get(n)})
        raw_url = pc.get("url", "") or ""
        expanded_url = os.path.expandvars(raw_url)
        url_ok = expanded_url.startswith(("http://", "https://")) and "$" not in expanded_url
        raw_voices = pc.get("voices_url") or []
        voices_urls = [raw_voices] if isinstance(raw_voices, str) else raw_voices
        try:
            native = TTSClient(CFG["tts"], CACHE_DIR, pid).supports_speed
        except TTSError:
            native = False
        out.append({
            "id": pid, "label": pc.get("label", pid),
            "url": _display_url(raw_url),
            "default_voice": pc.get("default_voice", ""),
            "native_speed": native,
            "missing_env": missing,
            "env_help": [{"name": n, "example": _ENV_HELP.get(n, "<giá trị>")} for n in missing],
            "url_ok": url_ok,
            "configured": not missing and url_ok,
            "voices": [v for v in pc.get("voices", []) if isinstance(v, str)],
            "voices_live": bool(voices_urls),
            "voices_urls": [_display_url(u) for u in voices_urls if isinstance(u, str)],
        })
    return out


def _job_params(f) -> dict:
    """Đọc tham số render từ form; dùng chung cho tạo dự án và lồng tiếng lại."""
    d = ui_defaults(CFG)
    provider = _choice(f, "provider", tuple(PROVIDERS), CFG["tts"].get("provider", ""))
    pcfg = PROVIDERS.get(provider, {})
    return {
        "dub": f.get("dub", "1") == "1",
        "provider": provider,
        "voice": (f.get("voice") or pcfg.get("default_voice") or d["voice"]).strip()[:100],
        "lang": "",
        "sub_mode": _choice(f, "sub_mode", ("burn", "soft", "both"), d["sub_mode"]),
        "audio_mode": _choice(f, "audio_mode", ("duck", "replace", "extra"), d["audio_mode"]),
        "bg_volume": _num(f, "bg_volume", d["bg_volume"], 0.0, 1.5),
        "tts_speed": _num(f, "tts_speed", d["base_speed"], 0.7, 1.5),
        "max_speedup": _num(f, "max_speedup", d["max_speedup"], 1.0, 2.0),
        "max_lead": _num(f, "max_lead", d["max_lead"], 0.0, 5.0),
        "max_delay": _num(f, "max_delay", d["max_delay"], 0.0, 5.0),
        "retime_sub": f.get("retime_sub", "1" if d["retime_sub"] else "0") == "1",
        "encoder": _choice(f, "encoder", ("auto", "h264_rkmpp", "hevc_rkmpp", "libx264"), d["encoder"]),
        "decoder": _choice(f, "decoder", ("auto", "rkmpp", "software"), d["decoder"]),
        "font_name": re.sub(r"[^\w \-]", "", f.get("font_name") or d["font_name"])[:60],
        "font_size": int(_num(f, "font_size", d["font_size"], 12, 100)),
    }


def _active_jobs(pid: str) -> list:
    return [j for j in JOBS.values()
            if j.project_id == pid and j.status in ("queued", "running")]


def _make_thumb(pid: str, video_path: str):
    try:
        pipeline.run_capture([
            CFG.get("ffmpeg", "ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
            "-ss", "1", "-i", video_path, "-frames:v", "1", "-vf", "scale=480:-2",
            STORE.path(pid, "thumb.jpg")], 90)
    except Exception:  # noqa: BLE001 - ảnh xem trước chỉ là phụ
        pass


def _start_job(pid: str, params: dict) -> pipeline.Job:
    meta = STORE.load(pid)
    run_id = uuid.uuid4().hex[:10]
    rundir = STORE.path(pid, "runs", run_id)
    os.makedirs(rundir, exist_ok=True)
    STORE.add_run(pid, {
        "id": run_id, "created": projects.now_iso(), "status": "queued",
        "stage": "Đang chờ", "params": params, "outputs": [], "error": "", "logs": [],
    })
    job = pipeline.Job(run_id, rundir, project_id=pid)
    JOBS[run_id] = job
    video_path = STORE.path(pid, meta["video"]["file"])
    srt_path = STORE.path(pid, meta["srt"]["file"])

    def runner():
        with RUN_LOCK:
            try:
                pipeline.run_job(job, CFG, params, video_path, srt_path, CACHE_DIR)
            except Exception as e:  # noqa: BLE001
                detail = str(e).strip() or f"{type(e).__name__}: (không có thông điệp)"
                job.status, job.error = "error", detail
                job.log("LỖI (ngoài pipeline): " + detail)
                job.log("Chi tiết kỹ thuật:\n" + traceback.format_exc())
                LOG.error("Job %s/%s lỗi ngoài pipeline: %s", pid, run_id, detail)
            finally:
                LOG.info("Kết thúc job %s/%s · status=%s · %.1f%% · %s",
                         pid, run_id, job.status, job.progress, job.stage)
                try:
                    STORE.update_run(pid, run_id, status=job.status, stage=job.stage,
                                     error=job.error, outputs=job.outputs,
                                     logs=job.logs, finished=projects.now_iso())
                except projects.ProjectError:
                    pass

    threading.Thread(target=runner, daemon=True).start()
    return job


# ----------------------------------------------------------------- trang & hệ thống
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/capabilities")
def capabilities():
    caps = pipeline.detect_caps(CFG)
    caps["burn_available"] = bool(caps.get("libass") or caps.get("libass_fallback"))
    caps["defaults"] = ui_defaults(CFG)
    caps["auto_switched_from"] = AUTO_FFMPEG_FROM
    caps["provider"] = CFG["tts"].get("provider")
    caps["providers"] = _provider_caps()
    render = CFG.get("render", {})
    caps["fonts"] = render.get("fonts") or [render.get("font_name", "DejaVu Sans")]
    caps["env_file"] = bool(SETTINGS_INFO["env_file"])
    caps["data_dir"] = DATA
    return jsonify(caps)


@app.get("/api/voices/<provider>")
def voices(provider):
    if provider not in PROVIDERS:
        return jsonify({"error": "Provider không tồn tại"}), 404
    now = time.time()
    with VOICES_LOCK:
        hit = VOICES.get(provider)
        if hit and now - hit[0] < VOICES_TTL:
            return jsonify({"voices": hit[1], "cached": True})
    try:
        items = TTSClient(CFG["tts"], CACHE_DIR, provider).list_voices()
        with VOICES_LOCK:
            VOICES[provider] = (now, items)
        return jsonify({"voices": items, "cached": False})
    except (TTSError, ValueError, OSError) as e:
        static = [{"id": v, "label": v} for v in PROVIDERS[provider].get("voices", [])
                  if isinstance(v, str)]
        return jsonify({"voices": static, "error": str(e)})


@app.post("/api/tts-test")
def tts_test():
    text = (request.form.get("text") or "Xin chào, đây là giọng đọc thử.").strip()[:300]
    provider = request.form.get("provider") or CFG["tts"].get("provider")
    speed = _num(request.form, "tts_speed", 1.0, 0.7, 1.5)
    try:
        client = TTSClient(CFG["tts"], CACHE_DIR, provider)
        voice = request.form.get("voice") or client.default_voice
        raw = client.synth_raw(text, voice, CFG["tts"].get("default_lang", "vi"), speed)
        # chuẩn hoá qua ffmpeg để trình duyệt phát được cả khi server trả WAV dạng streaming
        with tempfile.TemporaryDirectory() as td:
            dst = os.path.join(td, "t.wav")
            pipeline.to_wav(CFG, raw, dst, tempo=1.0 if client.supports_speed else speed,
                            lead_trim=False)
            with open(dst, "rb") as f:
                data = f.read()
    except (TTSError, pipeline.PipelineError) as e:
        return jsonify({"error": str(e)}), 502
    return Response(data, mimetype="audio/wav")


# ----------------------------------------------------------------- dự án
@app.get("/api/projects")
def list_projects():
    return jsonify(STORE.list())


@app.post("/api/projects")
def create_project():
    vf, sf = request.files.get("video"), request.files.get("srt")
    if not vf or not vf.filename:
        return jsonify({"error": "Thiếu file video"}), 400
    if not sf or not sf.filename:
        return jsonify({"error": "Thiếu file SRT"}), 400
    raw_srt = sf.read()
    sf.stream.seek(0)
    try:
        if not parse_srt(decode_bytes(raw_srt)):
            return jsonify({"error": "File SRT không có cue hợp lệ nào"}), 400
    except (ValueError, IndexError, AttributeError):
        return jsonify({"error": "File SRT không đọc được"}), 400

    pid = uuid.uuid4().hex[:10]
    pdir = STORE.path(pid)
    os.makedirs(os.path.join(pdir, "runs"), exist_ok=True)
    ext = os.path.splitext(vf.filename)[1].lower()
    if ext not in _VIDEO_EXT:
        ext = ".mp4"
    video_file = "video" + ext
    video_path = os.path.join(pdir, video_file)
    vf.save(video_path)
    sf.save(STORE.path(pid, "subs.srt"))

    name = re.sub(r"\s+", " ", (request.form.get("name") or "").strip())[:120]
    if not name:
        name = os.path.splitext(os.path.basename(vf.filename))[0][:120] or "Dự án mới"
    STORE.init(pid, name, video_file, _safe_name(vf.filename, "video" + ext),
               os.path.getsize(video_path), _safe_name(sf.filename, "subs.srt"),
               len(raw_srt))
    threading.Thread(target=_make_thumb, args=(pid, video_path), daemon=True).start()
    if request.form.get("start", "1") == "0":
        return jsonify({"project_id": pid, "job_id": None})
    job = _start_job(pid, _job_params(request.form))
    return jsonify({"project_id": pid, "job_id": job.id})


@app.get("/api/projects/<pid>")
def project_detail(pid):
    try:
        meta = STORE.detail(pid)
    except projects.ProjectError:
        return jsonify({"error": "Không tìm thấy dự án"}), 404
    meta["active"] = bool(_active_jobs(pid))
    return jsonify(meta)


@app.delete("/api/projects/<pid>")
def delete_project(pid):
    active = _active_jobs(pid)
    if active:
        return jsonify({"error": "Dự án đang render, chờ xong rồi hãy xoá"}), 409
    try:
        STORE.delete(pid)
    except projects.ProjectError as e:
        return jsonify({"error": str(e)}), 404
    except OSError:
        return jsonify({"error": "Không xoá được: có file đang được mở, thử lại sau"}), 409
    return jsonify({"ok": True})


@app.post("/api/projects/<pid>/jobs")
def project_job(pid):
    try:
        STORE.load(pid)
    except projects.ProjectError:
        return jsonify({"error": "Không tìm thấy dự án"}), 404
    if _active_jobs(pid):
        return jsonify({"error": "Dự án đang render, chờ xong rồi hãy chạy lại"}), 409
    job = _start_job(pid, _job_params(request.form))
    return jsonify({"project_id": pid, "job_id": job.id})


@app.get("/api/projects/<pid>/video")
def project_video(pid):
    try:
        meta = STORE.load(pid)
    except projects.ProjectError:
        return jsonify({"error": "Không tìm thấy dự án"}), 404
    return send_file(STORE.path(pid, meta["video"]["file"]), conditional=True)


@app.get("/api/projects/<pid>/subs.srt")
def project_srt(pid):
    try:
        meta = STORE.load(pid)
    except projects.ProjectError:
        return jsonify({"error": "Không tìm thấy dự án"}), 404
    return send_file(STORE.path(pid, meta["srt"]["file"]),
                     mimetype="text/plain", download_name=meta["srt"]["name"])


@app.get("/api/projects/<pid>/subs.vtt")
def project_vtt(pid):
    try:
        meta = STORE.load(pid)
        with open(STORE.path(pid, meta["srt"]["file"]), "rb") as f:
            cues = parse_srt(decode_bytes(f.read()))
    except (projects.ProjectError, OSError):
        return jsonify({"error": "Không đọc được phụ đề"}), 404
    return Response(srt_to_vtt(cues), mimetype="text/vtt")


@app.get("/api/projects/<pid>/thumb")
def project_thumb(pid):
    try:
        path = STORE.path(pid, "thumb.jpg")
    except projects.ProjectError:
        return jsonify({"error": "Không tìm thấy dự án"}), 404
    if not os.path.isfile(path):
        return jsonify({"error": "Chưa có ảnh xem trước"}), 404
    return send_file(path, mimetype="image/jpeg", conditional=True)


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Không tìm thấy job"}), 404
    return jsonify(job.to_dict())


@app.get("/api/projects/<pid>/runs/<run_id>/download/<name>")
def download(pid, run_id, name):
    run, err = _run_output(pid, run_id, name)
    if err:
        return err
    return send_from_directory(STORE.path(pid, "runs", run_id), name, as_attachment=True)


@app.get("/api/projects/<pid>/runs/<run_id>/preview/<name>")
def preview_run(pid, run_id, name):
    _, err = _run_output(pid, run_id, name)
    if err:
        return err
    if not name.lower().endswith((".mp4", ".mkv", ".webm", ".mov")):
        return jsonify({"error": "Chỉ xem trước được file video"}), 400
    return send_file(STORE.path(pid, "runs", run_id, name), conditional=True)


def _run_output(pid, run_id, name):
    try:
        meta = STORE.load(pid)
    except projects.ProjectError:
        return None, (jsonify({"error": "Không tìm thấy dự án"}), 404)
    run = next((r for r in meta.get("runs", []) if r.get("id") == run_id), None)
    if not run or name not in {o["name"] for o in run.get("outputs", [])}:
        return None, (jsonify({"error": "Không có file"}), 404)
    return run, None


if __name__ == "__main__":
    host = os.environ.get("SUBDUB_HOST", "0.0.0.0")
    port = int(os.environ.get("SUBDUB_PORT") or os.environ.get("PORT") or 8080)
    if SETTINGS_INFO["env_file"]:
        print(f"[subdub] đã đọc {SETTINGS_INFO['env_file']} "
              f"({len(SETTINGS_INFO['env_loaded'])} biến mới, {len(SETTINGS_INFO['overrides'])} ghi đè cấu hình)")
    else:
        print("[subdub] không có file .env (dùng biến môi trường + config.json)")
    if _START_CAPS.get("ok"):
        c = _START_CAPS
        print(f"[subdub] ffmpeg: {c['ffmpeg_path']} | rkmpp encode: "
              f"{'có' if (c['h264_rkmpp'] or c['hevc_rkmpp']) else 'KHÔNG'} | "
              f"rkmpp decode: {'có' if c['rkmpp_decode'] else 'KHÔNG'} | "
              f"libx264: {'có' if c['libx264'] else 'KHÔNG'} | "
              f"libass: {'có' if c['libass'] else 'KHÔNG'}")
    else:
        print("[subdub] CẢNH BÁO: không chạy được ffmpeg: " + _START_CAPS.get("error", ""))
    if AUTO_FFMPEG_FROM:
        print(f"[subdub] ffmpeg cấu hình '{AUTO_FFMPEG_FROM}' không có rkmpp "
              f"-> tự dùng {CFG['ffmpeg']}")
    if _START_CAPS.get("ok") and not _START_CAPS.get("libass"):
        fb = _START_CAPS.get("libass_fallback")
        if fb:
            print(f"[subdub] CẢNH BÁO: ffmpeg {_START_CAPS['ffmpeg_path']} thiếu filter "
                  f"'subtitles' (libass) -> burn phụ đề sẽ dùng {fb['ffmpeg_path']} "
                  f"(software/libx264)")
        else:
            print(f"[subdub] CẢNH BÁO: ffmpeg {_START_CAPS['ffmpeg_path']} thiếu filter "
                  f"'subtitles' (libass) và không tìm thấy ffmpeg khác có libass "
                  f"-> chế độ burn phụ đề sẽ không chạy được")
    for p in _provider_caps():
        if p["missing_env"]:
            print(f"[subdub] CẢNH BÁO: {p['label']} thiếu biến môi trường: "
                  + ", ".join(p["missing_env"]))
    app.run(host=host, port=port, threaded=True)
