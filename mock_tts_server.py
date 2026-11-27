#!/usr/bin/env python3
"""TTS giả lập (API kiểu OpenAI /v1/audio/speech) để thử pipeline khi chưa có server thật.
Trả về tiếng 'bíp' có độ dài theo số ký tự (~0.065 s/ký tự, gần tốc độ đọc tiếng Việt).

Chạy:  python3 mock_tts_server.py          (cổng 5005)
Dùng:  export TTS_BASE_URL=http://127.0.0.1:5005 TTS_API_KEY=test
"""
import io
import math
import struct
import wave

from flask import Flask, request, Response, jsonify

app = Flask(__name__)


@app.post("/v1/audio/speech")
def speech():
    if not request.headers.get("Authorization", "").startswith("Bearer "):
        return jsonify({"error": "missing bearer"}), 401
    d = request.get_json(force=True)
    text = d.get("input", "")
    sr = int(d.get("sample_rate", 24000))
    dur = max(0.5, 0.065 * len(text)) + 0.25   # +0.25s: im lặng đầu để thử cắt khoảng lặng
    freq = 180 + (sum(map(ord, text)) % 200)
    lead = int(sr * 0.25)
    n = int(sr * dur)
    frames = b"".join(
        struct.pack("<h", 0 if i < lead else
                    int(9000 * math.sin(2 * math.pi * freq * i / sr)
                        * (1 if (i // 2400) % 5 else 0.3)))
        for i in range(n))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(frames)
    data = bytearray(buf.getvalue())
    # giả lập WAV streaming: kích thước không xác định trong header
    data[4:8] = b"\xff\xff\xff\xff"
    data[40:44] = b"\xff\xff\xff\xff"
    return Response(bytes(data), mimetype="audio/wav")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5005)
