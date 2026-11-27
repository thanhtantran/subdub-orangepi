# SubDub Orange Pi

**SRT subtitles + TTS dubbing on Orange Pi Rockchip 3588.**

[Tiếng Việt](README.md) · [Screenshots](screenshot.md) · [LGPL-2.1 License](LICENSE)

SubDub Orange Pi is a self-hosted web app that accepts a **video + SRT subtitle file**, calls a **Text-to-Speech (TTS)** service for every cue, **fits the spoken audio to the original picture timing**, and exports a video with subtitles and dubbing. The source video is **never stretched, shrunk, or retimed**.

Every upload is stored on disk as a **project**. You can reopen it, replay or download previous results, inspect the log of each render, and **re-dub it with another voice** without uploading the video again.

---

## Table of contents

- [Features](#features)
- [Processing pipeline](#processing-pipeline)
- [System requirements](#system-requirements)
- [Installation](#installation)
- [Running the app](#running-the-app)
- [Configuration](#configuration)
- [Usage](#usage)
- [Performance](#performance)
- [HTTP API](#http-api)
- [Directory structure](#directory-structure)
- [Tests and sample data](#tests-and-sample-data)
- [Troubleshooting](#troubleshooting)
- [Security](#security)
- [License](#license)

---

## Features

- **Project-based workflow** — each video + SRT pair is a project with a thumbnail, original files, render history, and output files.
- **Right-hand project sidebar** — reopen a project to preview the video with subtitles, download the original SRT, or re-dub at any time.
- **Multiple TTS providers** — VieNeu-TTS (OpenAI-style API) and KorvaTTS. Voice lists are fetched live from `/web/voices` (cached for 10 minutes), so adding voices does not require code changes.
- **Re-dubbing** — keep the project and change only the provider/voice. Previously synthesized cues are served from cache.
- **Voice-to-picture fitting** — anchors on the original SRT timing, allows bounded lead/delay, applies gentle speed-up, and trims with a fade-out. Voice never exceeds the video stream length.
- **Three subtitle modes** — soft `mov_text` track, libass burn-in, or both outputs.
- **Three audio modes** — `duck` (lower the original audio under speech), `replace` (TTS only), `extra` (keep both audio tracks).
- **Rockchip hardware acceleration** — `rkmpp` decode/encode when available, with automatic software/libx264 fallback.
- **Light/dark UI** — theme preference is saved in the browser; encode/decode/TTS status is shown in the header.
- **Detailed logging** — per-stage progress, TTS logs, ffmpeg command line, stderr, exit code, and traceback; logs are also stored with each run.
- **Persistent data** — projects, results, and TTS cache live on disk and survive app restarts.
- **Bundled subtitle fonts** — DejaVu Sans, Be Vietnam Pro, Noto Sans, Roboto, Open Sans, Montserrat, Lato, Oswald, Playfair Display.

## Processing pipeline

```text
Video + SRT
   │
   ├─ ffprobe: duration, dimensions, codec, original audio
   │
   ├─ Parallel TTS: provider call → cache → measure each cue
   │
   ├─ Timeline: anchor to SRT start/end, shift earlier/later, speed up, trim
   │
   ├─ Voice track: place each WAV at its computed offset → voice.wav
   │
   └─ ffmpeg: soft (stream copy) or burn-in (libass) → MP4
              + retimed SRT (when "Retime subtitles" is enabled)
```

- The video is **not** retimed; only the voice track and, optionally, the subtitles are adjusted.
- The app renders **one job at a time** to avoid overloading the Orange Pi. Jobs are queued inside the process.
- Progress is split into probe → TTS → timeline fitting → voice track assembly → render.

## System requirements

| Component | Requirement |
|---|---|
| Hardware | Orange Pi 5 / RK3588 recommended. Linux x86_64 works but uses CPU only. |
| OS | Linux (Debian/Ubuntu or Armbian). Windows/macOS are suitable for development only. |
| Python | Python 3.10+, including `venv` and `pip`. |
| FFmpeg | Build with `h264_rkmpp`/`hevc_rkmpp` (optional), `libass` (`subtitles` filter), and `libx264`. Defaults to `/usr/local/bin/ffmpeg` + `/usr/local/bin/ffprobe`. |
| Fonts | `fonts-noto-core`, `fonts-dejavu-core`, or the fonts bundled in `assets/fonts`. |
| Disk | Enough space for source video, TTS cache, and all renders. Default upload limit: 4096 MB. |

Verify the default binaries:

```bash
/usr/local/bin/ffmpeg -hide_banner -encoders | grep -E 'h264_rkmpp|hevc_rkmpp|libx264'
/usr/local/bin/ffmpeg -hide_banner -decoders | grep rkmpp
/usr/local/bin/ffmpeg -hide_banner -hwaccels | grep rkmpp
/usr/local/bin/ffmpeg -hide_banner -filters  | grep -w subtitles
```

If `/usr/local/bin/ffmpeg` is missing, the app falls back to `ffmpeg` on `PATH` and logs a warning at startup. You can point it to another build with `SUBDUB_FFMPEG` / `SUBDUB_FFPROBE` in `.env`.

## Installation

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git \
                    fonts-noto-core fonts-dejavu-core

git clone https://github.com/thanhtantran/subdub-orangepi.git
cd subdub-orangepi

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
nano .env        # set TTS_BASE_URL/TTS_API_KEY or KORVATTS_*
```

### FFmpeg for Orange Pi

The app needs an ffmpeg build with:

- `h264_rkmpp` / `hevc_rkmpp` encoders and the `rkmpp` hwaccel (recommended on RK3588).
- The `subtitles` filter (libass) for burn-in.
- `libx264` as a software fallback when rkmpp fails.

Example build configuration:

```bash
./configure --enable-rkmpp --enable-libdrm --enable-libass --enable-libx264 ...
make -j"$(nproc)"
sudo make install          # usually installs into /usr/local/bin
```

After installing, run the checks from [System requirements](#system-requirements). If the primary binary lacks libass, the app tries another ffmpeg with libass + libx264 for burn-in (software/libx264) and shows a warning in the UI.

### Subtitle fonts

- Bundled fonts live in `assets/fonts` and are passed to libass through `fontsdir`.
- System fonts must be installed on the machine; add the family name to `render.fonts` in `config.json`.
- The font list is exposed in the UI font selector.

## Running the app

### Direct run (development / evaluation)

```bash
source .venv/bin/activate
python3 app.py
# Open http://<orange-pi-ip>:8080
```

Change the address/port with `SUBDUB_HOST` / `SUBDUB_PORT` (or `PORT`).

### Gunicorn

```bash
pip install gunicorn
gunicorn -c gunicorn.conf.py app:app
# gunicorn.conf.py defaults: 0.0.0.0:8081, 1 worker, 4 threads
```

> **Keep `workers = 1`.** In-memory job state and the render lock belong to one process. Multiple workers would break the "one job at a time" guarantee and can duplicate jobs.

### systemd

Create `/etc/systemd/system/subdub.service`:

```ini
[Unit]
Description=SubDub Orange Pi
After=network.target

[Service]
Type=simple
User=orangepi
WorkingDirectory=/opt/subdub-orangepi
ExecStart=/opt/subdub-orangepi/.venv/bin/gunicorn -c gunicorn.conf.py app:app
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now subdub
sudo systemctl status subdub
```

The app reads `.env` from `WorkingDirectory` itself, so **`EnvironmentFile` is not required**. Do not put API keys directly in the unit file.

If you still use `EnvironmentFile=/opt/subdub-orangepi/.env`, the `.env` file **must not contain inline comments**: systemd treats everything after the value (including `# ...`) as part of the value, producing errors such as `TTS_WORKERS='2  # ...' is invalid`. Put comments on their own lines, or omit `EnvironmentFile` as in the example above.

## Configuration

### Precedence

**Per-render UI choices > shell/systemd environment > `.env` > `config.json`.**

- An exported shell variable always beats `.env`.
- An empty variable means "use the value from `config.json`".
- `.env` is gitignored; **keep API keys/tokens in `.env` only**, never in `config.json`, and never commit them.
- Invalid values (for example `SUBDUB_MAX_LEAD=abc`) stop the app at startup with a clear message.

Full template: [`.env.example`](.env.example).

### Environment variables

#### General TTS

| Variable | Meaning |
|---|---|
| `TTS_PROVIDER` | Default provider: `vieneu` or `korva`. The UI can override it per job. |
| `TTS_WORKERS` | Parallel TTS requests (default `2`). |
| `TTS_TIMEOUT` | Timeout per TTS request, in seconds. |
| `TTS_RETRIES` | Retry count for failed TTS requests. |

#### VieNeu-TTS

| Variable | Meaning |
|---|---|
| `TTS_BASE_URL` | Base URL of the VieNeu server. |
| `TTS_API_KEY` | Bearer token. |
| `TTS_MODEL` | TTS model, for example `vieneu-v3-nano`. |
| `TTS_VOICE` | Default voice, for example `Mai Anh`. |
| `TTS_SAMPLE_RATE` | Requested sample rate, for example `24000`. |

#### KorvaTTS

| Variable | Meaning |
|---|---|
| `KORVATTS_BASE_URL` | Base URL of KorvaTTS. |
| `KORVATTS_API_TOKEN` | Bearer token. |
| `KORVATTS_VOICE` | Default voice, for example `khanh_vy`. |

#### Voice-to-picture fitting

| Variable | Meaning |
|---|---|
| `SUBDUB_BASE_SPEED` | Base speaking speed (`0.7`–`1.5`). |
| `SUBDUB_MAX_SPEEDUP` | Maximum speed-up when speech is too long (`1.0` disables it). |
| `SUBDUB_MAX_LEAD` | Maximum seconds the voice may start before the picture. |
| `SUBDUB_MAX_DELAY` | Maximum seconds the voice may end after the picture. |
| `SUBDUB_GAP` | Minimum gap between two cues, in seconds. |
| `SUBDUB_RETIME_SUB` | `true`: retime subtitles to the voice; `false`: keep original SRT timing. |

#### Subtitles, audio, fonts

| Variable | Meaning |
|---|---|
| `SUBDUB_SUB_MODE` | `burn`, `soft`, or `both`. |
| `SUBDUB_AUDIO_MODE` | `duck`, `replace`, or `extra`. |
| `SUBDUB_BG_VOLUME` | Original audio volume in the mix (`0.0`–`1.5`). |
| `SUBDUB_DUCK_THRESHOLD` | Sidechain compressor threshold for ducking. |
| `SUBDUB_DUCK_RATIO` | Ducking compression ratio. |
| `SUBDUB_AUDIO_BITRATE` | AAC output bitrate, default `192k`. |
| `SUBDUB_FONT_NAME` | Default subtitle font family. |
| `SUBDUB_FONT_SIZE` | Font size normalized to a 720p video, scaled automatically. |
| `SUBDUB_FONTS_DIR` | Font directory passed to libass. Empty = use system fonts. |

#### Encoding and server

| Variable | Meaning |
|---|---|
| `SUBDUB_ENCODER` | `auto`, `h264_rkmpp`, `hevc_rkmpp`, `libx264`. |
| `SUBDUB_DECODER` | `auto`, `rkmpp`, `software`. |
| `SUBDUB_VIDEO_BITRATE_KBPS` | Video bitrate; `0` follows the source (clamped to a sensible range). |
| `SUBDUB_FFMPEG` | ffmpeg path. Default `/usr/local/bin/ffmpeg`. |
| `SUBDUB_FFPROBE` | ffprobe path. Default `/usr/local/bin/ffprobe`. |
| `SUBDUB_HOST` | Listen address, default `0.0.0.0`. |
| `SUBDUB_PORT` / `PORT` | Port for `app.py`, default `8080`. |
| `SUBDUB_DATA_DIR` | Data directory, default `data`. |
| `SUBDUB_MAX_UPLOAD_MB` | Upload limit, default `4096` MB. |
| `SUBDUB_ENV` | Alternate env file path. |
| `SUBDUB_CONFIG` | Alternate `config.json` path. |

### `config.json`

`config.json` holds defaults and provider definitions:

- `ffmpeg`, `ffprobe`: default binaries.
- `data_dir`, `max_upload_mb`: data directory and upload limit.
- `tts.providers`: per-provider URL, headers, body, response type, and default voice.
- `render`: timing, subtitle, audio, font, encoder, and rkmpp options.

The `render` keys map to the `SUBDUB_*` variables above. Environment variables only change **defaults**; the UI can still override them per render.

### Adding a new TTS provider

Copy a block in `tts.providers` and change `url`, `headers`, `body`, and `default_voice`. No Python changes are needed.

```json
"myprovider": {
  "label": "My TTS",
  "voices_url": ["${MYTTS_BASE_URL}/voices"],
  "voices_path": "voices",
  "url": "${MYTTS_BASE_URL}/tts",
  "method": "POST",
  "headers": {
    "Authorization": "Bearer ${MYTTS_TOKEN}",
    "Content-Type": "application/json"
  },
  "body_type": "json",
  "body": {
    "text": "{text}",
    "voice": "{voice}",
    "speed": "{speed}"
  },
  "response_type": "audio",
  "response_path": "",
  "default_voice": "voice_1",
  "voices": []
}
```

Common rules:

- `${VAR}` in `url`/`headers`/`body` is replaced with an environment variable; missing variables raise a clear error.
- Body placeholders: `{text}`, `{voice}`, `{lang}`, `{speed}`. A standalone placeholder preserves its data type (number/string).
- If the body contains `{speed}`, the server changes speed; otherwise ffmpeg applies `atempo`.
- `response_type`: `audio`, `json_base64`, or `json_url`.
- `response_path` points to the payload inside a wrapped JSON response.
- `voices_url` may be a single URL or a list tried in order; `voices_path` points to the voice array.
- TTS results are cached by `(provider, body, text, voice, speed)` in `data/tts_cache`.
- `tts.replacements` is a list of `[regex, replacement]` pairs applied only to the text sent to TTS; subtitles are unchanged:

```json
"replacements": [
  ["llms\\.txt", "l l m s dot t x t"],
  ["HS (\\d+)", "H S \\1"]
]
```

### Calling TTS directly

VieNeu-TTS:

```bash
curl "$TTS_BASE_URL/v1/audio/speech" \
  -H "Authorization: Bearer $TTS_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"vieneu-v3-nano","voice":"Mai Anh","input":"Hello","response_format":"wav","sample_rate":24000}'
```

KorvaTTS:

```bash
# Voice list: tries /web/voices first, falls back to /api/voices
curl "$KORVATTS_BASE_URL/web/voices" -H "Authorization: Bearer $KORVATTS_API_TOKEN"

# Synthesize WAV
curl "$KORVATTS_BASE_URL/api/tts" \
  -H "Authorization: Bearer $KORVATTS_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data '{"text":"Hello from KorvaTTS.","voice":"khanh_vy","speed":1.05}' \
  --output hello.wav
```

## Usage

### Creating a project

1. Open the **Create project** tab.
2. Choose a **video** and an **SRT file** (video extensions: `.mp4`, `.mkv`, `.mov`, `.webm`, `.m4v`, `.avi`, `.ts`).
3. Enter a project name (or leave it empty to use the video filename).
4. Select TTS provider, voice, font, font size, subtitle mode, audio mode, and encoder.
5. Click **Render** to start immediately, or **Save project only** to process it later.
6. Follow progress on the job card. On failure, the detailed log opens automatically.

The default upload limit is **4 GB** (`max_upload_mb`).

### Reviewing and re-dubbing

- Click a project in the right sidebar to preview the source video with subtitles, download the original SRT, and view the thumbnail.
- Each render is a separate **run** with its own parameters, log, output files, and download links. Old results are never overwritten.
- Use the **Re-dub** panel to change provider/voice/options without uploading again.
- Cues already in the TTS cache are not requested again when text, voice, speed, and provider are unchanged.
- Deleting a project removes the video, SRT, and all runs after confirmation. Deletion is blocked while a project is rendering.

### Voice-to-picture fitting

The video keeps its original duration and speed. SRT `start`/`end` values are anchors. For each cue whose spoken audio is longer than its slot:

1. The voice starts at `start` (or right after the previous cue if that cue ran late).
2. **Move the voice earlier**, up to `SUBDUB_MAX_LEAD` seconds.
3. **Let the voice end later**, up to `SUBDUB_MAX_DELAY` seconds past `end`; later cues shift accordingly.
4. **Speed the voice up gently** with `atempo`, up to `SUBDUB_MAX_SPEEDUP` (`1.0` disables it).
5. **Trim the voice** with a 120 ms fade-out; the log states which cue was trimmed and by how much.

Guarantees:

- Voice never exceeds the video stream length.
- Voice segments never overlap.
- Voice never starts earlier than `max_lead` or ends later than `max_delay` (plus `gap`).
- Cues starting after the video ends are dropped; cues ending after the video are truncated. Both cases are logged as warnings.
- Enable **Retime subtitles** to display text together with speech, in order, without overlap. A retimed SRT is exported as `*_retimed.srt`.

### Subtitle modes

| Mode | How it works | Characteristics |
|---|---|---|
| `soft` | Muxes a `mov_text` track into MP4, `-c:v copy` | Fastest, preserves the original video; the player must support soft subtitles. |
| `burn` | `subtitles` filter (libass, CPU), then encode video | Subtitles are always visible; requires re-encoding. `h264_rkmpp` is recommended on RK3588. |
| `both` | Produces `_soft.mp4` and `_burn.mp4` | Most flexible, but slower and larger. |

Burn-in uses `-hwaccel rkmpp -hwaccel_output_format drm_prime`, `hwdownload,format=nv12`, then `h264_rkmpp`. On failure, the app retries software decoding and/or `libx264`. If the primary binary lacks libass, the app uses a fallback ffmpeg with libass + libx264 (software).

### Audio modes

| Mode | Result |
|---|---|
| `duck` | Mixes the original audio (lowered by `bg_volume`) with TTS and ducks the original under speech via sidechain compression. |
| `replace` | Keeps only the TTS track (or the original audio if the video has sound and dubbing is disabled). |
| `extra` | Keeps two tracks, `Original` and `TTS`; the TTS track is marked as default. |

If the source video has no audio, the TTS track becomes the only audio track.

### Subtitles and fonts

- The original SRT is converted to WebVTT for browser display.
- Choose the font in the UI; font size is normalized to 720p and scaled automatically.
- Bundled fonts live in `assets/fonts`. Add system fonts through `SUBDUB_FONTS_DIR` or `render.fonts`.
- Per-font licenses are in `assets/fonts/licenses`.

### Project data

```text
data/
├── projects/
│   └── <project-id>/
│       ├── project.json      # name, files, sizes, run list
│       ├── video.mp4         # uploaded source video
│       ├── subs.srt          # original SRT
│       ├── thumb.jpg         # thumbnail
│       └── runs/<run-id>/    # outputs, ffmpeg logs, retimed SRT
└── tts_cache/                # cached TTS audio
```

- Running jobs exist only in memory. If the app stops mid-render, that run stays marked as incomplete; completed runs remain on disk.
- Back up `data/projects` if you need long-term results.
- You can delete `data/tts_cache` to reclaim space; the next render will request TTS again.

## Performance

There is no single benchmark number: runtime depends on the video, resolution, bitrate, cue count, TTS network speed, and CPU temperature. The table below describes **relative cost** and how to choose a configuration.

| Mode | Main cost | Relative speed | Recommendation |
|---|---|---|---|
| `soft` | Video copy + AAC encode + SRT mux | Fastest, mostly disk-bound | Quick previews, or when hard subtitles are unnecessary. |
| `burn` + `h264_rkmpp` | Hardware decode/encode; libass renders on CPU | Fast | Primary choice on Orange Pi 5 / RK3588. |
| `burn` + `libx264` | CPU decode/encode | Significantly slower | Automatic fallback when rkmpp/libass fails. |
| `audio_mode=duck` | Extra `sidechaincompress` + `amix` on CPU | Moderate | Default; preserves background audio. |
| `audio_mode=replace` | AAC encode for the voice track only | Faster than duck | When background audio is unnecessary. |

### Contributing factors

- **TTS is network-bound.** `TTS_WORKERS=2` is a safe default for the Orange Pi and most TTS servers. Increase it only when the TTS server and CPU have headroom.
- **Cue count and sentence length** drive TTS time and the number of voice segments to assemble.
- **Burn-in is the heaviest stage** because the whole video is decoded and encoded. `soft` does not re-encode video and is much faster.
- **Resolution and bitrate** matter directly. Set `SUBDUB_VIDEO_BITRATE_KBPS` to cap output bitrate when using rkmpp; `0` follows the source (clamped to a sensible range).
- **TTS cache** makes re-renders with the same voice almost skip the network step; changing voice/provider creates new cache entries.
- **Disk space** must cover the source, voice track, and every render. Faster storage reduces I/O time.
- **One job at a time** avoids contention for CPU/RAM/NPU. Do not increase Gunicorn workers or run multiple instances against the same data directory.

### Default encoding details

- `h264_rkmpp`: when `video_bitrate_kbps=0`, bitrate follows the source and is clamped to 800–20000 kbps; `rkmpp_extra_args` defaults to `-rc_mode VBR`.
- `libx264`: `-preset veryfast -crf 20`.
- AAC audio: `192k` (change with `SUBDUB_AUDIO_BITRATE`).
- MP4 output uses `+faststart`.

### Tuning tips

1. Use `soft` to validate content first; burn only the final version.
2. Keep `TTS_WORKERS` at `2`; benchmark before raising it.
3. Set `SUBDUB_VIDEO_BITRATE_KBPS` if outputs are too large.
4. Use bundled fonts to avoid libass scanning system fonts.
5. Ensure adequate cooling; ffmpeg will throttle if the SoC overheats.
6. Delete `data/tts_cache` periodically if disk usage grows; it does not affect output.

## HTTP API

| Endpoint | Purpose |
|---|---|
| `GET /api/capabilities` | ffmpeg/rkmpp/libass status, providers, missing environment variables, defaults. |
| `GET /api/voices/<provider>` | Voice list (tries each `voices_url`, caches for 10 minutes). |
| `POST /api/tts-test` | Voice preview as WAV (`provider`, `voice`, `text`, `tts_speed`). |
| `GET /api/projects` | List projects. |
| `POST /api/projects` | Create a project (multipart: `video`, `srt`, `name`, render parameters) and start rendering. |
| `GET /api/projects/<id>` | Project details + render history. |
| `DELETE /api/projects/<id>` | Delete a project (rejected while rendering). |
| `POST /api/projects/<id>/jobs` | Start another render with new parameters. |
| `GET /api/projects/<id>/video` | Source video (supports Range). |
| `GET /api/projects/<id>/subs.srt` | Original subtitles. |
| `GET /api/projects/<id>/subs.vtt` | WebVTT subtitles for the browser. |
| `GET /api/projects/<id>/thumb` | Thumbnail. |
| `GET /api/jobs/<id>` | Progress, stage, and log of a running job. |
| `GET /api/projects/<id>/runs/<run>/download/<file>` | Download a run output. |
| `GET /api/projects/<id>/runs/<run>/preview/<file>` | Preview a run output (supports Range). |

## Directory structure

```text
subdub-orangepi/
├── app.py                   # Flask: projects, jobs, TTS test, downloads
├── projects.py              # on-disk project store (project.json, runs, thumbnail)
├── settings.py              # load config.json + env overrides, validate values
├── envfile.py               # dependency-free .env reader
├── pipeline.py              # SRT → TTS → timeline → voice track → ffmpeg
├── timeline.py              # voice-to-picture fitting algorithm (tested)
├── tts_client.py            # JSON-configured TTS client, multiple providers, cache + retry
├── srt_utils.py             # SRT read/write, WebVTT conversion
├── mock_tts_server.py       # fake TTS server for pipeline testing
├── gunicorn.conf.py         # Gunicorn configuration (1 worker)
├── config.json              # defaults and TTS provider definitions
├── .env.example             # full configuration template
├── requirements.txt
├── LICENSE                  # GNU LGPL-2.1
├── README.md                # Vietnamese documentation
├── README-en.md             # English documentation
├── screenshot.md            # place screenshots here
├── assets/
│   ├── fonts/               # bundled fonts + OFL licenses
│   └── ...
├── templates/index.html     # web UI
├── samples/                 # sample video + SRT
├── tests/test_core.py       # .env, settings, TTS, project store, SRT→VTT, timeline tests
└── data/                    # created at runtime
    ├── projects/
    └── tts_cache/
```

## Tests and sample data

```bash
python3 -m unittest discover -s tests -v
```

The suite covers:

- `.env` parsing and precedence.
- Configuration overrides and validation.
- Voice lists and TTS response formats.
- On-disk project store.
- SRT → WebVTT conversion.
- Timeline behavior across tens of thousands of randomized scenarios.
- ffmpeg burn-in filter syntax.

### Quick test without a real TTS server

```bash
python3 mock_tts_server.py        # port 5005

# .env
TTS_BASE_URL=http://127.0.0.1:5005
TTS_API_KEY=test
TTS_PROVIDER=vieneu
```

The mock returns beeps whose length follows the character count, so you can test the pipeline, timeline, and render without a real TTS service.

### Sample video

```bash
python3 app.py
# Use samples/sample.mp4 + samples/sample.srt to create a test project
```

## Troubleshooting

| Symptom | Common cause | Fix |
|---|---|---|
| Reports no `h264_rkmpp` / `hevc_rkmpp` | A different ffmpeg is being used | Check `/usr/local/bin/ffmpeg -encoders \| grep rkmpp`; set `SUBDUB_FFMPEG` to the right binary. |
| `No such filter: 'subtitles'` | ffmpeg build lacks libass | Use a build with `--enable-libass`; the app tries a fallback binary if one exists. |
| `No option name near ...` | FFmpeg 8 misparses a positional filter argument | Already fixed with `subtitles=filename='...'`; update to the latest code. |
| Failure around 40% | Usually a TTS 4xx/5xx or missing environment variable | Open the job log; check `TTS_BASE_URL`, token, voice name, and connectivity. |
| `401` / `403` from TTS | Wrong or missing API key/token | Update `.env` and restart the app. |
| Voice list is empty | `/web/voices` failed or is unconfigured | The app tries the next URL, then a static list; test with `curl`. |
| Output has no visible subtitles | `soft` mode and the player does not support `mov_text` | Use `burn` or `both`, or a player with soft-subtitle support. |
| Cannot delete a project | It is rendering or a file is open | Wait for the job to finish, close the file, retry. |
| Port 8080 is in use | Another service owns the port | Set `SUBDUB_PORT` or stop the other service. |
| Gunicorn listens on 8081 | `gunicorn.conf.py` defaults to 8081 | Change `bind` or open the correct port. |
| Service loops with `TTS_WORKERS='2  # ...' is invalid` | `systemd EnvironmentFile` does not strip inline comments | Remove `EnvironmentFile` (the app reads `.env` itself) or move comments to their own lines. |
| Slow rendering, high CPU | libx264 burn-in or too many TTS workers | Use `h264_rkmpp`, lower `TTS_WORKERS`, try `soft`. |

When reporting a bug, include:

- The information from the **Encode / decode system** modal.
- The job log, especially `Lệnh ffmpeg`, `ffmpeg exit code`, and stderr.
- Output of `ffmpeg -version` and the encoder/filter checks.

## Security

- The app has **no authentication**. Run it only on a trusted LAN or behind an authenticating reverse proxy.
- Keep TTS API keys/tokens in `.env`. It is gitignored; do not commit it or put keys in `config.json`, `README`, or systemd unit files.
- Restrict permissions on `.env`:

```bash
chmod 600 .env
```

- Before publishing the repository, verify that `.env` and API keys were never committed to Git history.
- If exposing the app to the Internet, put it behind Nginx/Caddy with HTTPS and authentication; do not expose Flask/Gunicorn directly.
- Project data may contain private video. Back up and permission the `data` directory appropriately.

## License

SubDub Orange Pi source code is released under the **GNU Lesser General Public License v2.1 (LGPL-2.1)**. See the full text in [LICENSE](LICENSE).

- You may use, modify, and redistribute the code under the terms of LGPL-2.1.
- When distributing modified versions, comply with the license's source-code and copyright-notice requirements.
- Fonts in `assets/fonts` carry their own licenses (usually the SIL Open Font License); see `assets/fonts/licenses`.
- The video/SRT in `samples/` is for testing only; verify redistribution rights before publishing them.

---

If you use SubDub Orange Pi in your own project, add screenshots to [screenshot.md](screenshot.md) and update the repository URL in the installation section.
