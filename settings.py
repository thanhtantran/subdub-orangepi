"""Nạp config.json rồi áp biến môi trường (.env) lên trên.

Thứ tự ưu tiên (cao -> thấp):  giá trị người dùng chọn trên giao diện  >  biến môi trường / .env
                               >  config.json
Biến môi trường chỉ đổi GIÁ TRỊ MẶC ĐỊNH; giao diện vẫn chỉnh được cho từng job.
"""
import json
import os

from envfile import load_env


class SettingsError(ValueError):
    pass


def _bool(s: str) -> bool:
    v = s.strip().lower()
    if v in ("1", "true", "yes", "on", "co", "có"):
        return True
    if v in ("0", "false", "no", "off", "khong", "không", ""):
        return False
    raise ValueError(f"không phải true/false: {s!r}")


# (biến môi trường, đường dẫn trong config.json, kiểu, (min, max) hoặc danh sách giá trị hợp lệ)
ENV_MAP = [
    ("SUBDUB_FFMPEG", ("ffmpeg",), str, None),
    ("SUBDUB_FFPROBE", ("ffprobe",), str, None),
    ("SUBDUB_DATA_DIR", ("data_dir",), str, None),
    ("SUBDUB_MAX_UPLOAD_MB", ("max_upload_mb",), int, (1, 100000)),

    ("TTS_PROVIDER", ("tts", "provider"), str, None),
    ("TTS_MODEL", ("tts", "providers", "vieneu", "body", "model"), str, None),
    ("TTS_VOICE", ("tts", "providers", "vieneu", "default_voice"), str, None),
    ("TTS_SAMPLE_RATE", ("tts", "providers", "vieneu", "body", "sample_rate"), int, (8000, 96000)),
    ("KORVATTS_VOICE", ("tts", "providers", "korva", "default_voice"), str, None),
    ("TTS_WORKERS", ("tts", "workers"), int, (1, 16)),
    ("TTS_TIMEOUT", ("tts", "timeout"), float, (1, 3600)),
    ("TTS_RETRIES", ("tts", "retries"), int, (0, 10)),

    ("SUBDUB_BASE_SPEED", ("render", "base_speed"), float, (0.7, 1.5)),
    ("SUBDUB_MAX_SPEEDUP", ("render", "max_speedup"), float, (1.0, 2.0)),
    ("SUBDUB_MAX_LEAD", ("render", "max_lead_sec"), float, (0.0, 5.0)),
    ("SUBDUB_MAX_DELAY", ("render", "max_delay_sec"), float, (0.0, 5.0)),
    ("SUBDUB_GAP", ("render", "gap_sec"), float, (0.0, 2.0)),
    ("SUBDUB_RETIME_SUB", ("render", "retime_sub"), _bool, None),

    ("SUBDUB_SUB_MODE", ("render", "sub_mode"), str, ("burn", "soft", "both")),
    ("SUBDUB_AUDIO_MODE", ("render", "audio_mode"), str, ("duck", "replace", "extra")),
    ("SUBDUB_BG_VOLUME", ("render", "bg_volume"), float, (0.0, 1.5)),
    ("SUBDUB_DUCK_THRESHOLD", ("render", "duck_threshold"), float, (0.001, 1.0)),
    ("SUBDUB_DUCK_RATIO", ("render", "duck_ratio"), float, (1.0, 20.0)),
    ("SUBDUB_AUDIO_BITRATE", ("render", "audio_bitrate"), str, None),

    ("SUBDUB_FONT_NAME", ("render", "font_name"), str, None),
    ("SUBDUB_FONT_SIZE", ("render", "font_size"), int, (12, 100)),
    ("SUBDUB_FONTS_DIR", ("render", "fonts_dir"), str, None),
    ("SUBDUB_ENCODER", ("render", "encoder"), str, ("auto", "h264_rkmpp", "hevc_rkmpp", "libx264")),
    ("SUBDUB_DECODER", ("render", "decoder"), str, ("auto", "rkmpp", "software")),
    ("SUBDUB_VIDEO_BITRATE_KBPS", ("render", "video_bitrate_kbps"), int, (0, 100000)),
]


def _set(cfg: dict, path: tuple, value):
    cur = cfg
    for k in path[:-1]:
        cur = cur.setdefault(k, {})
    cur[path[-1]] = value


def _convert(name, raw, typ, rule):
    try:
        val = typ(raw) if typ is not str else raw.strip()
    except ValueError as e:
        raise SettingsError(f"Biến {name}={raw!r} không hợp lệ: {e}") from e
    if rule is not None:
        if isinstance(rule[0], str):
            if val not in rule:
                raise SettingsError(f"Biến {name}={raw!r}: chỉ nhận " + ", ".join(rule))
        elif not (rule[0] <= val <= rule[1]):
            raise SettingsError(f"Biến {name}={raw!r}: phải trong khoảng {rule[0]}–{rule[1]}")
    return val


def load_settings(base_dir: str):
    """Trả về (cfg, thông tin nạp). Gọi một lần lúc khởi động."""
    env_path = os.environ.get("SUBDUB_ENV", os.path.join(base_dir, ".env"))
    loaded = load_env(env_path)
    cfg_path = os.environ.get("SUBDUB_CONFIG", os.path.join(base_dir, "config.json"))
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)

    applied = []
    for name, path, typ, rule in ENV_MAP:
        raw = os.environ.get(name)
        if raw is None or raw.strip() == "":
            continue  # để trống = dùng giá trị trong config.json
        _set(cfg, path, _convert(name, raw, typ, rule))
        applied.append(name)

    tts = cfg.get("tts", {})
    provider = tts.get("provider")
    if provider and provider not in (tts.get("providers") or {}):
        raise SettingsError(f"TTS provider {provider!r} không có trong config.json "
                            f"(chỉ có: {', '.join(tts.get('providers') or {})})")

    info = {"env_file": env_path if os.path.isfile(env_path) else None,
            "env_loaded": loaded, "overrides": applied, "config": cfg_path}
    return cfg, info


def ui_defaults(cfg: dict) -> dict:
    """Giá trị mặc định đưa lên giao diện."""
    r, t = cfg.get("render", {}), cfg.get("tts", {})
    providers = t.get("providers", {})
    pid = t.get("provider") or next(iter(providers), "")
    return {
        "provider": pid,
        "voice": providers.get(pid, {}).get("default_voice", ""),
        "voices": {k: v.get("default_voice", "") for k, v in providers.items()},
        "base_speed": r.get("base_speed", 1.0),
        "max_speedup": r.get("max_speedup", 1.3),
        "max_lead": r.get("max_lead_sec", 1.5),
        "max_delay": r.get("max_delay_sec", 1.5),
        "retime_sub": bool(r.get("retime_sub", True)),
        "sub_mode": r.get("sub_mode", "burn"),
        "audio_mode": r.get("audio_mode", "duck"),
        "bg_volume": r.get("bg_volume", 0.35),
        "font_name": r.get("font_name", "DejaVu Sans"),
        "font_size": r.get("font_size", 30),
        "encoder": r.get("encoder", "auto"),
        "decoder": r.get("decoder", "auto"),
    }
