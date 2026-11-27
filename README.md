# SubDub Orange Pi

**Phụ đề SRT + lồng tiếng TTS chạy trên Orange Pi Rockchip 3588.**

[English](README-en.md) · [Ảnh chụp màn hình](screenshot.md) · [Giấy phép LGPL-2.1](LICENSE)

SubDub Orange Pi là ứng dụng web nội bộ nhận **video + file phụ đề SRT**, tự động gọi **Text-to-Speech (TTS)** cho từng câu, **khớp lời đọc với mốc thời gian của hình** rồi xuất video đã có phụ đề và giọng đọc. Video gốc **không bị kéo dài, co ngắn hay đổi tốc độ**.

Mỗi lần tải lên được lưu thành một **dự án** trên đĩa. Bạn có thể xem lại, tải kết quả cũ, đọc log từng lần render và **lồng tiếng lại bằng giọng khác** mà không phải tải video lên lần nữa.

---

## Mục lục

- [Tính năng](#tính-năng)
- [Luồng xử lý](#luồng-xử-lý)
- [Yêu cầu hệ thống](#yêu-cầu-hệ-thống)
- [Cài đặt](#cài-đặt)
- [Chạy ứng dụng](#chạy-ứng-dụng)
- [Cấu hình](#cấu-hình)
- [Sử dụng](#sử-dụng)
- [Hiệu năng](#hiệu-năng)
- [HTTP API](#http-api)
- [Cấu trúc thư mục](#cấu-trúc-thư-mục)
- [Kiểm thử và dữ liệu mẫu](#kiểm-thử-và-dữ-liệu-mẫu)
- [Khắc phục sự cố](#khắc-phục-sự-cố)
- [Bảo mật](#bảo-mật)
- [Giấy phép](#giấy-phép)

---

## Tính năng

- **Quản lý theo dự án** — mỗi video + SRT là một dự án riêng, có ảnh xem trước, file gốc, lịch sử render và file kết quả.
- **Sidebar dự án bên phải** — mở lại dự án để xem video kèm phụ đề, tải SRT gốc hoặc render lại bất cứ lúc nào.
- **Nhiều dịch vụ TTS** — VieNeu-TTS (API kiểu OpenAI) và KorvaTTS. Danh sách giọng được lấy trực tiếp từ `/web/voices` (có cache 10 phút), không cần sửa code khi đổi giọng.
- **Lồng tiếng lại** — giữ nguyên dự án, chỉ đổi dịch vụ/giọng đọc. Các câu đã tổng hợp được dùng lại từ cache.
- **Khớp giọng với hình** — ưu tiên đúng mốc phụ đề, cho phép đẩy sớm/trễ có giới hạn, tăng tốc nhẹ và cắt đuôi có fade-out; giọng không bao giờ vượt quá độ dài video.
- **Ba kiểu phụ đề** — đóng gói mềm (`mov_text`), burn-in bằng libass, hoặc xuất cả hai file.
- **Ba kiểu âm thanh** — `duck` (hạ âm gốc khi có lời), `replace` (chỉ giữ giọng TTS), `extra` (giữ hai track riêng).
- **Tăng tốc phần cứng Rockchip** — decode/encode `rkmpp` khi có; tự fallback sang phần mềm/libx264 nếu thiếu.
- **Giao diện sáng/tối** — lưu lựa chọn trong trình duyệt, hiển thị trạng thái encode/decode/TTS ngay trên header.
- **Log chi tiết** — tiến độ theo từng bước, log TTS, lệnh ffmpeg, stderr, exit code và traceback; lưu cả vào lịch sử run.
- **Dữ liệu bền vững** — dự án, kết quả và cache TTS nằm trên đĩa; khởi động lại app vẫn xem/tải lại được.
- **Font phụ đề đóng gói sẵn** — DejaVu Sans, Be Vietnam Pro, Noto Sans, Roboto, Open Sans, Montserrat, Lato, Oswald, Playfair Display.

## Luồng xử lý

```text
Video + SRT
   │
   ├─ ffprobe: đọc thời lượng, kích thước, codec, audio gốc
   │
   ├─ TTS song song: gọi provider → cache → đo thời lượng từng câu
   │
   ├─ Timeline: neo theo start/end của SRT, đẩy sớm/trễ, tăng tốc, cắt đuôi
   │
   ├─ Ghép track giọng: đặt từng đoạn WAV đúng vị trí, tạo voice.wav
   │
   └─ ffmpeg: soft (copy video) hoặc burn-in (libass) → MP4
              + SRT đã căn lại (nếu bật "Căn lại theo giọng đọc")
```

- Video **không bị retime**; chỉ giọng đọc và phụ đề (tùy chọn) được điều chỉnh.
- Ứng dụng render **một job tại một thời điểm** để tránh quá tải Orange Pi. Các job được xếp hàng trong tiến trình.
- Tiến độ được chia theo bước: probe → TTS → căn timeline → ghép giọng → render.

## Yêu cầu hệ thống

| Thành phần | Yêu cầu |
|---|---|
| Phần cứng | Khuyến nghị Orange Pi 5 / RK3588. Có thể chạy trên Linux x86_64 nhưng sẽ dùng CPU. |
| Hệ điều hành | Linux (Debian/Ubuntu hoặc Armbian). Windows/macOS chỉ phù hợp để phát triển. |
| Python | Python 3.10 trở lên, kèm `venv` và `pip`. |
| FFmpeg | Bản có `h264_rkmpp`/`hevc_rkmpp` (tùy chọn), `libass` (filter `subtitles`) và `libx264`. Mặc định dùng `/usr/local/bin/ffmpeg` + `/usr/local/bin/ffprobe`. |
| Font | `fonts-noto-core`, `fonts-dejavu-core` hoặc dùng font đóng gói trong `assets/fonts`. |
| Ổ đĩa | Đủ chỗ cho video gốc, cache TTS và các bản render. Giới hạn upload mặc định 4096 MB. |

Kiểm tra nhanh binary mặc định:

```bash
/usr/local/bin/ffmpeg -hide_banner -encoders | grep -E 'h264_rkmpp|hevc_rkmpp|libx264'
/usr/local/bin/ffmpeg -hide_banner -decoders | grep rkmpp
/usr/local/bin/ffmpeg -hide_banner -hwaccels | grep rkmpp
/usr/local/bin/ffmpeg -hide_banner -filters  | grep -w subtitles
```

Nếu `/usr/local/bin/ffmpeg` không tồn tại, ứng dụng tự lùi về `ffmpeg` trong `PATH` và ghi cảnh báo lúc khởi động. Có thể chỉ định binary khác bằng `SUBDUB_FFMPEG` / `SUBDUB_FFPROBE` trong `.env`.

## Cài đặt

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
nano .env        # điền TTS_BASE_URL/TTS_API_KEY hoặc KORVATTS_*
```

### FFmpeg cho Orange Pi

Ứng dụng cần một binary ffmpeg có:

- Encoder `h264_rkmpp` / `hevc_rkmpp` và hwaccel `rkmpp` (khuyến nghị cho RK3588).
- Filter `subtitles` (libass) để burn phụ đề.
- Encoder `libx264` để làm đường dự phòng khi rkmpp lỗi.

Ví dụ cấu hình build tham khảo:

```bash
./configure --enable-rkmpp --enable-libdrm --enable-libass --enable-libx264 ...
make -j"$(nproc)"
sudo make install          # thường cài vào /usr/local/bin
```

Sau khi cài, kiểm tra bằng các lệnh ở phần [Yêu cầu hệ thống](#yêu-cầu-hệ-thống). Nếu binary chính thiếu libass, app tự tìm một ffmpeg khác có libass + libx264 để burn (software/libx264) và hiển thị cảnh báo trên giao diện.

### Font phụ đề

- Font đóng gói sẵn nằm trong `assets/fonts` và được truyền cho libass qua `fontsdir`.
- Font hệ thống phải được cài trên máy; thêm tên font vào `render.fonts` trong `config.json`.
- Danh sách font hiển thị trong ô chọn trên giao diện.

## Chạy ứng dụng

### Chạy trực tiếp (phát triển / thử nghiệm)

```bash
source .venv/bin/activate
python3 app.py
# Mở http://<ip-orange-pi>:8080
```

Có thể đổi cổng bằng `SUBDUB_HOST` / `SUBDUB_PORT` (hoặc biến `PORT`).

### Gunicorn

```bash
pip install gunicorn
gunicorn -c gunicorn.conf.py app:app
# Mặc định trong gunicorn.conf.py: 0.0.0.0:8081, 1 worker, 4 threads
```

> **Giữ `workers = 1`.** Danh sách job đang chạy và khóa render nằm trong bộ nhớ tiến trình. Nhiều worker sẽ phá vỡ quy tắc "một job tại một thời điểm" và có thể gây trùng job.

### systemd

Tạo `/etc/systemd/system/subdub.service`:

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

Ứng dụng tự đọc file `.env` trong `WorkingDirectory`, nên **không cần `EnvironmentFile`**. Không đặt API key trực tiếp trong file unit.

Nếu vẫn muốn dùng `EnvironmentFile=/opt/subdub-orangepi/.env`, file `.env` **không được có comment cuối dòng**: systemd coi mọi thứ sau giá trị (kể cả `# ...`) là một phần của giá trị và sẽ báo lỗi kiểu `TTS_WORKERS='2  # ...' không hợp lệ`. Hãy đặt comment trên dòng riêng hoặc bỏ `EnvironmentFile` như mẫu trên.

## Cấu hình

### Thứ tự ưu tiên

**Lựa chọn trên giao diện cho từng lần render > biến môi trường shell/systemd > `.env` > `config.json`.**

- Biến đã `export` ở shell luôn thắng `.env`.
- Để trống một biến = dùng giá trị trong `config.json`.
- `.env` nằm trong `.gitignore`; **API key/token chỉ nên nằm trong `.env`**, không đưa vào `config.json` và không commit.
- Giá trị sai (ví dụ `SUBDUB_MAX_LEAD=abc`) làm app dừng ngay lúc khởi động kèm thông báo rõ ràng.

Mẫu đầy đủ: [`.env.example`](.env.example).

### Biến môi trường

#### TTS chung

| Biến | Ý nghĩa |
|---|---|
| `TTS_PROVIDER` | Provider mặc định: `vieneu` hoặc `korva`. Giao diện vẫn đổi được từng job. |
| `TTS_WORKERS` | Số request TTS song song (mặc định `2`). |
| `TTS_TIMEOUT` | Timeout mỗi request TTS, tính bằng giây. |
| `TTS_RETRIES` | Số lần thử lại khi request TTS lỗi. |

#### VieNeu-TTS

| Biến | Ý nghĩa |
|---|---|
| `TTS_BASE_URL` | URL gốc của server VieNeu. |
| `TTS_API_KEY` | Bearer token gọi API. |
| `TTS_MODEL` | Model TTS, ví dụ `vieneu-v3-nano`. |
| `TTS_VOICE` | Giọng mặc định, ví dụ `Mai Anh`. |
| `TTS_SAMPLE_RATE` | Sample rate yêu cầu, ví dụ `24000`. |

#### KorvaTTS

| Biến | Ý nghĩa |
|---|---|
| `KORVATTS_BASE_URL` | URL gốc của KorvaTTS. |
| `KORVATTS_API_TOKEN` | Token Bearer. |
| `KORVATTS_VOICE` | Giọng mặc định, ví dụ `khanh_vy`. |

#### Khớp giọng với hình

| Biến | Ý nghĩa |
|---|---|
| `SUBDUB_BASE_SPEED` | Tốc độ đọc cơ bản (`0.7`–`1.5`). |
| `SUBDUB_MAX_SPEEDUP` | Hệ số tăng tốc tối đa khi lời quá dài (`1.0` = tắt). |
| `SUBDUB_MAX_LEAD` | Cho phép giọng bắt đầu sớm hơn hình tối đa bao nhiêu giây. |
| `SUBDUB_MAX_DELAY` | Cho phép giọng kết thúc muộn hơn hình tối đa bao nhiêu giây. |
| `SUBDUB_GAP` | Khoảng nghỉ tối thiểu giữa hai câu (giây). |
| `SUBDUB_RETIME_SUB` | `true`: căn lại phụ đề theo giọng; `false`: giữ mốc SRT gốc. |

#### Phụ đề, âm thanh, font

| Biến | Ý nghĩa |
|---|---|
| `SUBDUB_SUB_MODE` | `burn`, `soft` hoặc `both`. |
| `SUBDUB_AUDIO_MODE` | `duck`, `replace` hoặc `extra`. |
| `SUBDUB_BG_VOLUME` | Âm lượng audio gốc khi trộn (`0.0`–`1.5`). |
| `SUBDUB_DUCK_THRESHOLD` | Ngưỡng sidechain compressor khi duck. |
| `SUBDUB_DUCK_RATIO` | Tỷ lệ nén khi duck. |
| `SUBDUB_AUDIO_BITRATE` | Bitrate AAC đầu ra, mặc định `192k`. |
| `SUBDUB_FONT_NAME` | Font phụ đề mặc định. |
| `SUBDUB_FONT_SIZE` | Cỡ chữ quy theo video 720p, tự tỉ lệ theo độ phân giải. |
| `SUBDUB_FONTS_DIR` | Thư mục font truyền cho libass. Để trống = dùng font hệ thống. |

#### Encode và server

| Biến | Ý nghĩa |
|---|---|
| `SUBDUB_ENCODER` | `auto`, `h264_rkmpp`, `hevc_rkmpp`, `libx264`. |
| `SUBDUB_DECODER` | `auto`, `rkmpp`, `software`. |
| `SUBDUB_VIDEO_BITRATE_KBPS` | Bitrate video khi encode; `0` = lấy theo video gốc (giới hạn trong khoảng hợp lý). |
| `SUBDUB_FFMPEG` | Đường dẫn ffmpeg. Mặc định `/usr/local/bin/ffmpeg`. |
| `SUBDUB_FFPROBE` | Đường dẫn ffprobe. Mặc định `/usr/local/bin/ffprobe`. |
| `SUBDUB_HOST` | Địa chỉ lắng nghe, mặc định `0.0.0.0`. |
| `SUBDUB_PORT` / `PORT` | Cổng khi chạy `app.py`, mặc định `8080`. |
| `SUBDUB_DATA_DIR` | Thư mục dữ liệu, mặc định `data`. |
| `SUBDUB_MAX_UPLOAD_MB` | Giới hạn upload, mặc định `4096` MB. |
| `SUBDUB_ENV` | Đường dẫn file env khác. |
| `SUBDUB_CONFIG` | Đường dẫn `config.json` khác. |

### `config.json`

`config.json` chứa cấu hình mặc định và định nghĩa provider:

- `ffmpeg`, `ffprobe`: binary mặc định.
- `data_dir`, `max_upload_mb`: thư mục dữ liệu và giới hạn upload.
- `tts.providers`: định nghĩa từng dịch vụ TTS (URL, header, body, kiểu phản hồi, giọng mặc định).
- `render`: tốc độ, timeline, phụ đề, âm thanh, font, encoder và tham số rkmpp.

Các khóa trong `render` tương ứng với biến `SUBDUB_*` ở trên. Biến môi trường chỉ đổi **giá trị mặc định**; giao diện vẫn chỉnh được cho từng lần render.

### Thêm dịch vụ TTS mới

Sao chép một block trong `tts.providers`, đổi `url`, `headers`, `body`, `default_voice`. Không cần sửa Python.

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

Quy ước chung:

- `${VAR}` trong `url`/`headers`/`body` được thay bằng biến môi trường; thiếu biến sẽ báo lỗi rõ ràng.
- Placeholder trong `body`: `{text}`, `{voice}`, `{lang}`, `{speed}`. Placeholder đứng một mình giữ nguyên kiểu dữ liệu (số/chuỗi).
- Body có `{speed}` nghĩa là server tự đổi tốc độ; không có thì app dùng ffmpeg (`atempo`).
- `response_type`: `audio`, `json_base64`, `json_url`.
- `response_path` trỏ tới dữ liệu trong JSON nếu response bọc nhiều lớp.
- `voices_url` có thể là một URL hoặc mảng URL thử lần lượt; `voices_path` trỏ tới mảng giọng.
- Cache TTS theo `(provider, body, nội dung, giọng, tốc độ)` trong `data/tts_cache`.
- `tts.replacements` là danh sách `[regex, thay thế]` chỉ áp dụng cho văn bản gửi TTS, không đổi phụ đề. Ví dụ:

```json
"replacements": [
  ["llms\\.txt", "l l m s chấm t x t"],
  ["HS (\\d+)", "H S \\1"]
]
```

### Ví dụ gọi TTS trực tiếp

VieNeu-TTS:

```bash
curl "$TTS_BASE_URL/v1/audio/speech" \
  -H "Authorization: Bearer $TTS_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"vieneu-v3-nano","voice":"Mai Anh","input":"Xin chào","response_format":"wav","sample_rate":24000}'
```

KorvaTTS:

```bash
# Danh sách giọng: thử /web/voices trước, tự lùi về /api/voices
curl "$KORVATTS_BASE_URL/web/voices" -H "Authorization: Bearer $KORVATTS_API_TOKEN"

# Tổng hợp WAV
curl "$KORVATTS_BASE_URL/api/tts" \
  -H "Authorization: Bearer $KORVATTS_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data '{"text":"Xin chào, đây là KorvaTTS.","voice":"khanh_vy","speed":1.05}' \
  --output hello.wav
```

## Sử dụng

### Tạo dự án mới

1. Mở tab **Tạo dự án**.
2. Chọn **video** và **file SRT** (video hỗ trợ `.mp4`, `.mkv`, `.mov`, `.webm`, `.m4v`, `.avi`, `.ts`).
3. Đặt tên dự án (hoặc để trống, app lấy tên file video).
4. Chọn dịch vụ TTS, giọng đọc, font, cỡ chữ, kiểu phụ đề, kiểu âm thanh và encoder.
5. Bấm **Render** để chạy ngay, hoặc **Chỉ lưu dự án** để xử lý sau.
6. Theo dõi tiến độ trên thẻ job. Nếu lỗi, log chi tiết tự mở.

Upload mặc định giới hạn **4 GB** (`max_upload_mb`).

### Xem lại và lồng tiếng lại

- Click một dự án ở sidebar bên phải để xem video gốc kèm phụ đề, tải SRT gốc và xem ảnh xem trước.
- Mỗi lần render là một **run** riêng: có tham số, log, file kết quả và link tải riêng. Kết quả cũ không bị ghi đè.
- Dùng khung **Lồng tiếng lại** để đổi provider/giọng/tham số mà không cần upload lại.
- Các câu đã có trong cache TTS sẽ không bị gọi lại nếu nội dung, giọng, tốc độ và provider không đổi.
- Xoá dự án sẽ xoá video, SRT và toàn bộ run (có xác nhận). Không xoá được khi dự án đang render.

### Khớp giọng với hình

Video giữ nguyên độ dài và tốc độ. Mốc `start`/`end` của SRT là điểm neo. Với mỗi cue, khi lời đọc dài hơn khung thời gian:

1. Giọng bắt đầu đúng mốc `start` (hoặc ngay sau giọng cue trước nếu cue trước đọc lố).
2. **Đẩy giọng lên trước hình**, tối đa `SUBDUB_MAX_LEAD` giây.
3. **Cho giọng trễ sau hình**, kết thúc muộn hơn `end` tối đa `SUBDUB_MAX_DELAY` giây; cue sau bị đẩy trễ theo.
4. **Tăng tốc giọng nhẹ** bằng `atempo` tới `SUBDUB_MAX_SPEEDUP` (đặt `1.0` để tắt).
5. **Cắt bớt giọng** với fade-out 120 ms cho vừa; log ghi rõ cue nào bị cắt bao nhiêu giây.

Các đảm bảo:

- Giọng không vượt quá độ dài luồng hình.
- Các đoạn giọng không chồng lên nhau.
- Giọng không sớm hơn `max_lead` và không trễ hơn `max_delay` (cộng `gap`).
- Cue bắt đầu sau khi video kết thúc bị bỏ; cue kết thúc sau video bị cắt phần thừa. Cả hai đều có cảnh báo trong log.
- Bật **Căn lại theo giọng đọc** để phụ đề hiện cùng lúc với lời, đúng thứ tự và không chồng nhau. File SRT đã căn lại được xuất kèm (`*_retimed.srt`).

### Kiểu phụ đề

| Kiểu | Cách làm | Đặc điểm |
|---|---|---|
| `soft` | Đóng gói track `mov_text` vào MP4, video `-c:v copy` | Rất nhanh, giữ nguyên hình; trình phát cần hỗ trợ phụ đề mềm. |
| `burn` | Filter `subtitles` (libass, CPU) rồi encode video | Phụ đề luôn hiển thị; cần encode lại. Khuyến nghị `h264_rkmpp` trên RK3588. |
| `both` | Xuất 2 file `_soft.mp4` và `_burn.mp4` | Linh hoạt nhất, tốn thời gian và dung lượng hơn. |

Burn-in dùng `-hwaccel rkmpp -hwaccel_output_format drm_prime`, `hwdownload,format=nv12` rồi `h264_rkmpp`. Nếu lỗi, app tự thử decode phần mềm và/hoặc `libx264`. Nếu binary chính thiếu libass, app dùng ffmpeg dự phòng có libass + libx264 (software).

### Kiểu âm thanh

| Kiểu | Kết quả |
|---|---|
| `duck` | Trộn audio gốc (nhỏ lại theo `bg_volume`) với giọng TTS; tự hạ âm gốc khi có lời bằng sidechain compressor. |
| `replace` | Chỉ giữ giọng TTS (hoặc giữ audio gốc nếu video không có tiếng và không lồng tiếng). |
| `extra` | Giữ 2 track: `Original` và `TTS`; track TTS được đặt làm mặc định. |

Nếu video gốc không có audio, track giọng TTS trở thành audio duy nhất.

### Phụ đề và font

- Phụ đề gốc được chuyển sang WebVTT để trình duyệt hiển thị.
- Chọn font ngay trên giao diện; cỡ chữ tính theo px của video 720p và tự tỉ lệ.
- Font đóng gói sẵn nằm trong `assets/fonts`; có thể thêm font hệ thống qua `SUBDUB_FONTS_DIR` hoặc `render.fonts`.
- Giấy phép của từng font nằm trong `assets/fonts/licenses`.

### Dữ liệu dự án

```text
data/
├── projects/
│   └── <project-id>/
│       ├── project.json      # tên, file, kích thước, danh sách run
│       ├── video.mp4         # video gốc đã upload
│       ├── subs.srt          # SRT gốc
│       ├── thumb.jpg         # ảnh xem trước
│       └── runs/<run-id>/    # output, log ffmpeg, SRT đã căn
└── tts_cache/                # cache audio TTS
```

- Job đang chạy chỉ nằm trong bộ nhớ. Nếu app bị tắt giữa chừng, run đó hiển thị trạng thái dở dang; các run đã xong vẫn còn trên đĩa.
- Nên backup `data/projects` nếu muốn giữ kết quả lâu dài.
- Có thể xoá `data/tts_cache` để giải phóng dung lượng; lần render sau sẽ gọi lại TTS.

## Hiệu năng

Không có một con số benchmark cố định vì thời gian phụ thuộc video, độ phân giải, bitrate, số cue, tốc độ mạng TTS và nhiệt độ CPU. Bảng dưới mô tả **chi phí tương đối** và cách chọn cấu hình.

| Chế độ | Chi phí chính | Tốc độ tương đối | Khuyến nghị |
|---|---|---|---|
| `soft` | Copy video + encode AAC + đóng gói SRT | Nhanh nhất, gần như giới hạn bởi ổ đĩa | Dùng để xem nhanh, hoặc khi không cần phụ đề cứng. |
| `burn` + `h264_rkmpp` | Decode/encode phần cứng; libass vẽ phụ đề trên CPU | Nhanh | Lựa chọn chính trên Orange Pi 5/RK3588. |
| `burn` + `libx264` | Decode/encode CPU | Chậm hơn đáng kể | Tự động fallback khi rkmpp/libass lỗi. |
| `audio_mode=duck` | Thêm `sidechaincompress` + `amix` trên CPU | Trung bình | Mặc định, giữ được âm nền. |
| `audio_mode=replace` | Chỉ encode AAC cho track giọng | Nhanh hơn duck | Khi không cần âm gốc. |

### Yếu tố ảnh hưởng

- **TTS là bước phụ thuộc mạng.** `TTS_WORKERS=2` là mức an toàn cho Orange Pi và hầu hết TTS server. Tăng lên chỉ khi server TTS và CPU còn dư.
- **Số cue và độ dài câu** quyết định thời gian TTS và số đoạn phải ghép.
- **Burn-in** là bước nặng nhất vì phải decode/encode toàn bộ video. `soft` không encode lại hình nên nhanh hơn rất nhiều.
- **Độ phân giải và bitrate** ảnh hưởng trực tiếp. Có thể đặt `SUBDUB_VIDEO_BITRATE_KBPS` để giới hạn bitrate đầu ra khi dùng rkmpp; `0` sẽ lấy theo bitrate gốc (trong khoảng hợp lý).
- **Cache TTS** giúp render lại cùng giọng gần như bỏ qua bước gọi mạng; đổi giọng/provider sẽ tạo cache mới.
- **Ổ đĩa** cần đủ chỗ cho video gốc + voice track + tất cả bản render. Ổ SSD/USB nhanh giúp giảm thời gian I/O.
- **Một job tại một thời điểm** giúp tránh tranh chấp CPU/RAM/NPU. Không tăng số worker Gunicorn hoặc chạy nhiều instance cùng trỏ vào một thư mục dữ liệu.

### Chi tiết encode mặc định

- `h264_rkmpp`: bitrate lấy từ video gốc nếu `video_bitrate_kbps=0`, được kẹp trong khoảng 800–20000 kbps; có thể thêm `rkmpp_extra_args` (mặc định `-rc_mode VBR`).
- `libx264`: `-preset veryfast -crf 20`.
- Audio AAC: `192k` (đổi bằng `SUBDUB_AUDIO_BITRATE`).
- Container MP4 có `+faststart` để phát/tải nhanh hơn.

### Mẹo tối ưu

1. Dùng `soft` để kiểm tra nội dung trước, chỉ burn bản cuối.
2. Giữ `TTS_WORKERS` ở `2`; đo lại nếu server TTS có thể chịu tải cao hơn.
3. Đặt `SUBDUB_VIDEO_BITRATE_KBPS` nếu đầu ra quá lớn.
4. Dùng font đóng gói sẵn để tránh libass phải quét font hệ thống.
5. Đảm bảo tản nhiệt tốt; ffmpeg sẽ bị throttle nếu SoC quá nóng.
6. Xoá `data/tts_cache` định kỳ nếu dung lượng tăng; cache không ảnh hưởng kết quả.

## HTTP API

| Endpoint | Việc |
|---|---|
| `GET /api/capabilities` | Trạng thái ffmpeg/rkmpp/libass, provider, biến môi trường còn thiếu, giá trị mặc định. |
| `GET /api/voices/<provider>` | Danh sách giọng (thử lần lượt các `voices_url`, cache 10 phút). |
| `POST /api/tts-test` | Nghe thử giọng, trả WAV (`provider`, `voice`, `text`, `tts_speed`). |
| `GET /api/projects` | Danh sách dự án. |
| `POST /api/projects` | Tạo dự án (multipart: `video`, `srt`, `name`, tham số render) và bắt đầu render. |
| `GET /api/projects/<id>` | Chi tiết dự án + lịch sử run. |
| `DELETE /api/projects/<id>` | Xoá dự án (từ chối nếu đang render). |
| `POST /api/projects/<id>/jobs` | Render lại với tham số mới. |
| `GET /api/projects/<id>/video` | Video gốc (hỗ trợ Range). |
| `GET /api/projects/<id>/subs.srt` | Phụ đề gốc. |
| `GET /api/projects/<id>/subs.vtt` | Phụ đề WebVTT cho trình duyệt. |
| `GET /api/projects/<id>/thumb` | Ảnh xem trước. |
| `GET /api/jobs/<id>` | Tiến độ, stage và log của job đang chạy. |
| `GET /api/projects/<id>/runs/<run>/download/<file>` | Tải kết quả của từng run. |
| `GET /api/projects/<id>/runs/<run>/preview/<file>` | Xem trước video kết quả (hỗ trợ Range). |

## Cấu trúc thư mục

```text
subdub-orangepi/
├── app.py                   # Flask: dự án, job, TTS test, tải kết quả
├── projects.py              # kho dự án trên đĩa (project.json, runs, thumbnail)
├── settings.py              # nạp config.json + ghi đè từ .env, kiểm tra giá trị
├── envfile.py               # đọc file .env không cần thư viện ngoài
├── pipeline.py              # SRT → TTS → timeline → voice track → ffmpeg
├── timeline.py              # thuật toán khớp giọng với hình (có test)
├── tts_client.py            # client TTS cấu hình bằng JSON, nhiều provider, cache + retry
├── srt_utils.py             # đọc/ghi SRT, chuyển WebVTT
├── mock_tts_server.py       # TTS giả lập để thử pipeline
├── gunicorn.conf.py         # cấu hình Gunicorn (1 worker)
├── config.json              # cấu hình mặc định, định nghĩa provider TTS
├── .env.example             # mẫu cấu hình đầy đủ
├── requirements.txt
├── LICENSE                  # GNU LGPL-2.1
├── README.md                # tài liệu tiếng Việt
├── README-en.md             # tài liệu tiếng Anh
├── screenshot.md            # nơi thêm ảnh chụp màn hình
├── assets/
│   ├── fonts/               # font đóng gói sẵn + giấy phép OFL
│   └── ...
├── templates/index.html     # giao diện web
├── samples/                 # video + SRT mẫu để thử
├── tests/test_core.py       # test .env, settings, TTS, kho dự án, SRT → VTT, timeline
└── data/                    # tự tạo khi chạy
    ├── projects/
    └── tts_cache/
```

## Kiểm thử và dữ liệu mẫu

```bash
python3 -m unittest discover -s tests -v
```

Bộ test hiện kiểm tra:

- Đọc `.env` và thứ tự ưu tiên.
- Kiểm tra/ghi đè cấu hình.
- Danh sách giọng và các kiểu response của TTS.
- Kho dự án trên đĩa.
- Chuyển SRT → WebVTT.
- Thuật toán timeline với hàng chục nghìn kịch bản ngẫu nhiên.
- Cú pháp filter burn-in của ffmpeg.

### Thử nhanh không cần TTS thật

```bash
python3 mock_tts_server.py        # cổng 5005

# .env
TTS_BASE_URL=http://127.0.0.1:5005
TTS_API_KEY=test
TTS_PROVIDER=vieneu
```

Mock trả về tiếng "bíp" dài theo số ký tự để kiểm tra pipeline, timeline và render mà không cần dịch vụ TTS thật.

### Video mẫu

```bash
python3 app.py
# Dùng samples/sample.mp4 + samples/sample.srt để tạo dự án thử
```

## Khắc phục sự cố

| Hiện tượng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| Báo không có `h264_rkmpp` / `hevc_rkmpp` | Đang dùng ffmpeg khác trong `PATH` | Kiểm tra `/usr/local/bin/ffmpeg -encoders \| grep rkmpp`; đặt `SUBDUB_FFMPEG` đúng binary. |
| `No such filter: 'subtitles'` | Binary ffmpeg không có libass | Dùng bản build có `--enable-libass`; app sẽ tự tìm bản dự phòng nếu có. |
| `No option name near ...` | FFmpeg 8 hiểu sai filter positional | Đã xử lý bằng `subtitles=filename='...'`; cập nhật code mới. |
| Lỗi ở khoảng 40% | Thường là TTS trả 4xx/5xx hoặc thiếu biến môi trường | Mở log job; kiểm tra `TTS_BASE_URL`, token, tên giọng và kết nối mạng. |
| `401` / `403` từ TTS | Sai hoặc thiếu API key/token | Cập nhật `.env`, khởi động lại app. |
| Không lấy được danh sách giọng | `/web/voices` lỗi hoặc chưa cấu hình | App tự thử URL tiếp theo rồi dùng danh sách tĩnh; kiểm tra bằng `curl`. |
| Video kết quả không có phụ đề | Chọn `soft` nhưng trình phát không hỗ trợ `mov_text` | Dùng `burn` hoặc `both`, hoặc trình phát hỗ trợ phụ đề mềm. |
| Không xoá được dự án | Dự án đang render hoặc file đang mở | Chờ job xong, đóng file rồi thử lại. |
| Cổng 8080 bị chiếm | Ứng dụng khác đang dùng cổng | Đặt `SUBDUB_PORT` khác hoặc dừng ứng dụng kia. |
| Gunicorn chạy cổng 8081 | `gunicorn.conf.py` mặc định 8081 | Đổi `bind` hoặc dùng đúng cổng khi mở trình duyệt. |
| Service lặp lỗi `TTS_WORKERS='2  # ...' không hợp lệ` | `systemd EnvironmentFile` không bỏ comment cuối dòng | Bỏ `EnvironmentFile` (app tự đọc `.env`) hoặc chuyển comment lên dòng riêng. |
| App chạy chậm, CPU cao | Burn-in + libx264 hoặc quá nhiều TTS worker | Dùng `h264_rkmpp`, giảm `TTS_WORKERS`, thử `soft`. |

Khi báo lỗi, nên gửi kèm:

- Thông tin ở modal **Hệ thống encode / decode**.
- Log của job (đặc biệt các dòng `Lệnh ffmpeg`, `ffmpeg exit code`, stderr).
- Kết quả `ffmpeg -version` và kiểm tra encoder/filter.

## Bảo mật

- Ứng dụng **không có đăng nhập**. Chỉ chạy trong mạng LAN tin cậy hoặc sau reverse proxy có xác thực.
- API key/token TTS chỉ nên nằm trong `.env`. File `.env` đã được `.gitignore`; không commit, không đưa key vào `config.json`, `README` hay file unit systemd.
- Đặt quyền hạn chế cho `.env`:

```bash
chmod 600 .env
```

- Khi public repo, kiểm tra lại lịch sử Git để chắc chắn chưa từng commit `.env` hoặc khóa API.
- Nếu mở ứng dụng ra Internet, nên đặt sau Nginx/Caddy có HTTPS và xác thực; không expose trực tiếp cổng Flask/Gunicorn.
- Dữ liệu dự án có thể chứa video riêng tư; backup và phân quyền thư mục `data` phù hợp.

## Giấy phép

Mã nguồn SubDub Orange Pi được phát hành theo **GNU Lesser General Public License v2.1 (LGPL-2.1)**. Xem toàn văn tại [LICENSE](LICENSE).

- Bạn có thể sử dụng, sửa và phân phối lại theo điều khoản của LGPL-2.1.
- Khi phân phối bản sửa đổi, cần tuân thủ các điều khoản về mã nguồn và thông báo bản quyền của giấy phép.
- Các font trong `assets/fonts` có giấy phép riêng (thường là SIL Open Font License); xem `assets/fonts/licenses`.
- Video/SRT trong `samples/` chỉ dùng để thử nghiệm; hãy kiểm tra quyền phân phối lại nếu bạn đưa chúng vào bản public.

---

Nếu bạn dùng SubDub Orange Pi cho dự án của mình, hãy thêm ảnh chụp màn hình vào [screenshot.md](screenshot.md) và cập nhật liên kết repo trong phần cài đặt.
