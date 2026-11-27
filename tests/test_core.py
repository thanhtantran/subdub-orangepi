"""Chạy:  cd subdub && python3 -m unittest discover -s tests -v"""
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from envfile import EnvFileError, load_env, parse_env  # noqa: E402
from pipeline import _codec_names, _filter_path, build_cmd  # noqa: E402
from projects import ProjectError, ProjectStore  # noqa: E402
from settings import SettingsError, load_settings  # noqa: E402
from srt_utils import Cue, srt_to_vtt  # noqa: E402
from timeline import plan_timeline  # noqa: E402
from tts_client import TTSClient, TTSError, parse_voices  # noqa: E402


class FfmpegCapsTests(unittest.TestCase):
    def test_codec_names(self):
        enc = """Encoders:
 V....D h264_rkmpp            Rockchip MPP (Media Process Platform) H264 encoder (codec h264)
 V....D libx264               libx264 H.264 / AVC (codec h264)
 A....D aac                    AAC (Advanced Audio Coding)
 V..... ==================   """
        self.assertEqual(_codec_names(enc), {"h264_rkmpp", "libx264", "aac"})

    def test_codec_name_in_description_not_matched(self):
        # chỉ lấy cột tên codec, không quét phần mô tả
        dec = " V..... h264  H.264 / AVC (decoder h264_rkmpp)\n"
        self.assertEqual(_codec_names(dec), {"h264"})

    def test_filter_path_windows_drive(self):
        self.assertEqual(_filter_path(r"E:\subdub\assets\fonts"),
                         r"E\:/subdub/assets/fonts")
        self.assertEqual(_filter_path("/usr/share/fonts"), "/usr/share/fonts")

    def test_burn_filter_uses_named_filename(self):
        # ffmpeg 8 từ chối filename dạng positional khi phía sau còn :option
        cfg = {"ffmpeg": "ffmpeg", "render": {
            "fonts_dir": "/home/orangepi/workspace/subdub/assets/fonts",
            "audio_bitrate": "192k", "duck_threshold": 0.03, "duck_ratio": 8}}
        p = {"font_name": "DejaVu Sans", "font_size": 30,
             "audio_mode": "duck", "bg_volume": 0.35}
        cmd = build_cmd(cfg, p, "video.mp4", "voice.wav", "subs.srt",
                        "out.mp4", "burn", {"has_audio": True, "bitrate": 4000000},
                        False, "libx264")
        graph = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("subtitles=filename='subs.srt'", graph)
        self.assertIn("fontsdir='/home/orangepi/workspace/subdub/assets/fonts'", graph)
        self.assertNotIn("subtitles=subs.srt", graph)


class EnvFileTests(unittest.TestCase):
    def test_parse(self):
        v = parse_env(
            "# c\n\nA=1\nexport B=hai # chú thích\nC=\"x # y\"  # z\nD='a b'\n"
            'E="dòng\\nmới"\nF=a#b\n﻿'.replace("﻿", ""))
        self.assertEqual(v["A"], "1")
        self.assertEqual(v["B"], "hai")
        self.assertEqual(v["C"], "x # y")
        self.assertEqual(v["D"], "a b")
        self.assertEqual(v["E"], "dòng\nmới")
        self.assertEqual(v["F"], "a#b")          # # dính liền không phải chú thích

    def test_errors(self):
        for bad in ("NOEQUALS", "1A=x", 'A="chua dong'):
            with self.assertRaises(EnvFileError):
                parse_env(bad)

    def test_example_is_systemd_safe(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env.example")
        with open(path, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                _, _, value = s.partition("=")
                if value.startswith(("'", '"')):
                    continue
                self.assertNotRegex(
                    value, r"\s#",
                    f".env.example dòng {n} có comment cuối dòng; systemd sẽ coi đó là giá trị")

    def test_no_override_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, ".env")
            with open(p, "w") as fh:
                fh.write("ZZ_T1=file\nZZ_T2=file\n")
            os.environ["ZZ_T1"] = "shell"
            os.environ.pop("ZZ_T2", None)
            self.assertEqual(load_env(p), ["ZZ_T2"])
            self.assertEqual(os.environ["ZZ_T1"], "shell")
            self.assertEqual(os.environ["ZZ_T2"], "file")
            load_env(p, override=True)
            self.assertEqual(os.environ["ZZ_T1"], "file")
        for k in ("ZZ_T1", "ZZ_T2"):
            os.environ.pop(k, None)


class SettingsTests(unittest.TestCase):
    BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    KEYS = ["SUBDUB_MAX_LEAD", "SUBDUB_RETIME_SUB", "TTS_MODEL", "SUBDUB_ENV", "SUBDUB_ENCODER",
            "SUBDUB_MAX_DELAY", "TTS_PROVIDER", "KORVATTS_VOICE"]

    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in self.KEYS}

    def tearDown(self):
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def _with_env(self, text):
        td = tempfile.mkdtemp()
        p = os.path.join(td, ".env")
        with open(p, "w") as fh:
            fh.write(text)
        os.environ["SUBDUB_ENV"] = p
        return p

    def test_overrides(self):
        self._with_env("SUBDUB_MAX_LEAD=2\nSUBDUB_RETIME_SUB=false\nTTS_MODEL=abc\n"
                       "TTS_PROVIDER=korva\nKORVATTS_VOICE=ngoc_huyen\nSUBDUB_MAX_DELAY=\n")
        cfg, info = load_settings(self.BASE)
        self.assertEqual(cfg["render"]["max_lead_sec"], 2.0)
        self.assertIs(cfg["render"]["retime_sub"], False)
        self.assertEqual(cfg["tts"]["providers"]["vieneu"]["body"]["model"], "abc")
        self.assertEqual(cfg["tts"]["provider"], "korva")
        self.assertEqual(cfg["tts"]["providers"]["korva"]["default_voice"], "ngoc_huyen")
        self.assertEqual(cfg["render"]["max_delay_sec"], 1.5)   # trống -> giữ config.json
        self.assertIn("SUBDUB_MAX_LEAD", info["overrides"])

    def test_invalid(self):
        for text in ("SUBDUB_MAX_LEAD=abc", "SUBDUB_MAX_LEAD=99", "SUBDUB_ENCODER=nvenc",
                     "TTS_PROVIDER=khong_co"):
            self._with_env(text)
            with self.assertRaises(SettingsError):
                load_settings(self.BASE)
            for k in self.KEYS:
                os.environ.pop(k, None)


class TTSTests(unittest.TestCase):
    CFG = {
        "provider": "korva",
        "providers": {
            "korva": {
                "body": {"text": "{text}", "voice": "{voice}", "speed": "{speed}"},
                "default_voice": "khanh_vy",
                "voices": ["khanh_vy", "bao_kim"],
            },
            "vieneu": {"body": {"input": "{text}", "voice": "{voice}"}, "voices": []},
        },
    }

    def test_supports_speed(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(TTSClient(self.CFG, td, "korva").supports_speed)
            self.assertFalse(TTSClient(self.CFG, td, "vieneu").supports_speed)
            self.assertEqual(TTSClient(self.CFG, td, "korva").static_voices(),
                             [{"id": "khanh_vy", "label": "khanh_vy"},
                              {"id": "bao_kim", "label": "bao_kim"}])

    def test_unknown_provider(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(TTSError):
                TTSClient(self.CFG, td, "nope")

    def test_parse_voices_shapes(self):
        self.assertEqual(parse_voices({"voices": ["a", "b"]}),
                         [{"id": "a", "label": "a"}, {"id": "b", "label": "b"}])
        self.assertEqual(parse_voices({"data": [{"id": "x", "name": "Giọng X"}]}, "data"),
                         [{"id": "x", "label": "Giọng X"}])
        self.assertEqual(parse_voices({"a": {"gender": "female"}}),
                         [{"id": "a", "label": "a · female"}])
        self.assertEqual(parse_voices({"voices": {"mai_anh": {"name": "Mai Anh"}}}),
                         [{"id": "mai_anh", "label": "Mai Anh"}])
        self.assertEqual(parse_voices({"data": {"items": [
            {"voiceId": "v1", "displayName": "Giọng 1", "gender": "female"}]}}),
            [{"id": "v1", "label": "Giọng 1 · female"}])
        self.assertEqual(parse_voices([{"name": "Mai Anh"}]),
                         [{"id": "Mai Anh", "label": "Mai Anh"}])

    def test_list_voices_falls_back(self):
        class Resp:
            def __init__(self, code, data=None):
                self.status_code, self._data, self.text = code, data, ""

            def json(self):
                return self._data

        class Sess:
            def __init__(self):
                self.urls = []

            def get(self, url, headers=None, timeout=None):
                self.urls.append(url)
                if url.endswith("/web/voices"):
                    return Resp(404)
                return Resp(200, {"voices": ["a", "b"]})

        cfg = {"provider": "x", "providers": {"x": {
            "voices_url": ["http://tts/web/voices", "http://tts/api/voices"],
            "voices": ["fb"],
        }}}
        with tempfile.TemporaryDirectory() as td:
            client = TTSClient(cfg, td, "x")
            client.session = Sess()
            self.assertEqual(client.list_voices(),
                             [{"id": "a", "label": "a"}, {"id": "b", "label": "b"}])
            self.assertEqual(client.session.urls,
                             ["http://tts/web/voices", "http://tts/api/voices"])

    def test_list_voices_all_fail(self):
        class Resp:
            status_code, text = 500, "boom"

        class Sess:
            def get(self, *a, **k):
                return Resp()

        cfg = {"provider": "x", "providers": {"x": {
            "voices_url": ["http://tts/web/voices"], "voices": ["fb"],
        }}}
        with tempfile.TemporaryDirectory() as td:
            client = TTSClient(cfg, td, "x")
            client.session = Sess()
            with self.assertRaises(TTSError):
                client.list_voices()


class ProjectStoreTests(unittest.TestCase):
    PID = "0123456789"

    def test_crud(self):
        with tempfile.TemporaryDirectory() as td:
            store = ProjectStore(td)
            store.init(self.PID, "Phim thử", "video.mp4", "phim.mp4", 2048, "phim.srt", 100)
            listed = store.list()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["name"], "Phim thử")
            self.assertEqual(listed[0]["runs"], 0)

            store.add_run(self.PID, {"id": "aaaaaaaaaa", "status": "queued", "outputs": []})
            store.update_run(self.PID, "aaaaaaaaaa", status="done",
                             outputs=[{"name": "phim_burn.mp4", "size": "1.0 MB"}])
            meta = store.load(self.PID)
            self.assertEqual(meta["runs"][0]["status"], "done")
            self.assertEqual(meta["runs"][0]["outputs"][0]["name"], "phim_burn.mp4")
            self.assertTrue(store.list()[0]["last"]["status"] == "done")

            store.delete(self.PID)
            self.assertEqual(store.list(), [])

    def test_rejects_bad_id(self):
        with tempfile.TemporaryDirectory() as td:
            store = ProjectStore(td)
            with self.assertRaises(ProjectError):
                store.path("../etc")
            with self.assertRaises(ProjectError):
                store.load("../../etc")


class SrtVttTests(unittest.TestCase):
    def test_vtt(self):
        vtt = srt_to_vtt([Cue(1, 1.5, 2.25, "Xin <i>chào</i>"), Cue(2, 3, 4.001, "Dòng 2")])
        self.assertTrue(vtt.startswith("WEBVTT\n\n"))
        self.assertIn("00:00:01.500 --> 00:00:02.250", vtt)
        self.assertIn("00:00:04.001", vtt)
        self.assertIn("Dòng 2", vtt)


def mk(n, start, end):
    return Cue(n, start, end, f"c{n}")


class TimelineTests(unittest.TestCase):
    P = dict(video_dur=100.0, base_speed=1.0, max_speedup=1.3, max_lead=1.5,
             max_delay=1.5, gap=0.08)

    def test_fits_untouched(self):
        pl = plan_timeline([mk(1, 10, 15)], {1: 4.0}, **self.P).items[0]
        self.assertEqual((pl.status, pl.voice_start, pl.tempo), ("ok", 10, 1.0))

    def test_shift_early_only_as_needed(self):
        pl = plan_timeline([mk(1, 10, 15), mk(2, 40, 45)], {1: 7.0, 2: 1.0}, **self.P).items[0]
        self.assertEqual(pl.status, "early")
        self.assertAlmostEqual(pl.voice_start + pl.voice_dur, 16.5, places=6)   # end + max_delay
        self.assertAlmostEqual(pl.voice_start, 9.5, places=6)                   # sớm 0.5s, không phải 1.5s
        self.assertEqual(pl.tempo, 1.0)

    def test_speedup_after_lead_exhausted(self):
        cues = [mk(1, 10, 15), mk(2, 15, 20)]
        pl = plan_timeline(cues, {1: 9.0, 2: 1.0}, **self.P).items[0]
        self.assertEqual(pl.status, "fast")
        self.assertAlmostEqual(pl.voice_start, 8.5)
        self.assertGreater(pl.tempo, 1.0)
        self.assertLessEqual(pl.tempo, 1.3 + 1e-9)
        self.assertEqual(pl.cut_sec, 0)

    def test_trim_when_still_too_long(self):
        cues = [mk(1, 10, 15), mk(2, 15, 20)]
        items = plan_timeline(cues, {1: 14.0, 2: 2.0}, **self.P).items
        pl = items[0]
        self.assertEqual(pl.status, "trimmed")
        self.assertGreater(pl.cut_sec, 0)
        self.assertLessEqual(pl.voice_start + pl.voice_dur, 16.5 - 0.08 + 1e-6)
        self.assertGreaterEqual(items[1].voice_start, pl.voice_start + pl.voice_dur)

    def test_never_beyond_video(self):
        p = dict(self.P, video_dur=50.0)
        items = plan_timeline([mk(1, 44, 49), mk(2, 49.9, 55)], {1: 10.0, 2: 3.0}, **p).items
        self.assertLessEqual(items[0].voice_start + items[0].voice_dur, 50.0 - 0.05 + 1e-6)
        self.assertEqual(items[1].status, "dropped")                            # không còn chỗ trong video

    def test_unvoiced_cue_keeps_its_slot(self):
        # cue 2 ngắn, không có giọng: cue 3 không được đẩy sớm lọt vào lúc phụ đề cue 2 còn hiển thị
        cues = [mk(1, 0, 5), mk(2, 5, 6), mk(3, 6, 12)]
        plan = plan_timeline(cues, {1: 5.0, 3: 9.0}, **self.P)
        subs = plan.sub_cues()
        self.assertGreaterEqual(subs[2].start, subs[1].end - 1e-6)

    def test_no_speedup_when_disabled(self):
        p = dict(self.P, max_speedup=1.0)
        pl = plan_timeline([mk(1, 10, 15), mk(2, 15, 20)], {1: 9.0, 2: 1.0}, **p).items[0]
        self.assertEqual(pl.tempo, 1.0)
        self.assertEqual(pl.status, "trimmed")

    def test_properties_random(self):
        rnd = random.Random(7)
        for _ in range(400):
            t, cues = 0.0, []
            for i in range(rnd.randint(1, 25)):
                t += rnd.choice([0, 0, 0.5, 3, 10])
                ln = rnd.choice([1, 3, 5, 5, 8, 20])
                cues.append(mk(i + 1, t, t + ln))
                t += ln
            dur = t + rnd.choice([-2, 0, 3, 10])
            dur = max(dur, 5.0)
            cues = [c for c in cues if c.start < dur - 0.3]
            durs = {c.index: rnd.uniform(0.5, 1.8) * (c.end - c.start) + rnd.choice([0, 3]) for c in cues}
            lead, delay = rnd.choice([0, 1, 1.5, 2]), rnd.choice([0, 1, 1.5, 2])
            plan = plan_timeline(cues, durs, video_dur=dur, base_speed=1.0, max_speedup=rnd.choice([1.0, 1.3, 1.6]),
                                 max_lead=lead, max_delay=delay, gap=0.08)
            prev_end = -1.0
            for p in plan.items:
                if p.voice_start is None:
                    continue
                end = p.voice_start + p.voice_dur
                self.assertLessEqual(end, dur - 0.05 + 1e-3, "voice vượt video")
                self.assertGreaterEqual(p.voice_start, p.cue.start - lead - 1e-6, "lead vượt giới hạn")
                self.assertLessEqual(p.voice_start, p.cue.start + delay + 0.08 + 2e-3, "delay vượt giới hạn (+gap)")
                self.assertGreaterEqual(p.voice_start, prev_end - 1e-6, "voice chồng nhau")
                self.assertGreater(p.voice_dur, 0.3)
                prev_end = end
            subs = plan.sub_cues()
            for a, b in zip(subs, subs[1:]):
                self.assertLessEqual(a.end, b.start + 1e-6, "phụ đề chồng nhau")
                self.assertLessEqual(a.start, b.start + 1e-6, "phụ đề sai thứ tự")
            for s in subs:
                self.assertLessEqual(s.end, dur + 1e-3)
                self.assertGreater(s.end, s.start)


if __name__ == "__main__":
    unittest.main()
