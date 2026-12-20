import contextlib
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import kiymik as k

SRT = """1
00:00:20,000 --> 00:00:23,000
<i>Çığ düştü,</i> şimdi koş!

2
00:00:24,000 --> 00:00:26,000
Run {now} please
"""


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def streams(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                   "format=duration:stream=codec_type,width,height", "-of", "json", str(path)])
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = [s for s in data["streams"] if s["codec_type"] == "audio"]
    return video["width"], video["height"], len(audio), float(data["format"]["duration"])


class Pure(unittest.TestCase):
    def test_times(self):
        self.assertEqual(k.parse_time("83"), 83)
        self.assertEqual(k.parse_time("1:23"), 83)
        self.assertEqual(k.parse_time("01:00:01,5"), 3601.5)
        self.assertEqual(k.ass_time(3661.239), "1:01:01.24")

    def test_colour_is_bgr(self):
        self.assertEqual(k.ass_colour("#FFD60A"), "&H000AD6FF&")

    def test_picks_the_loud_part(self):
        levels = [-50.0] * 240
        levels[120:160] = [-12.0, -20.0] * 20        # 60 s to 80 s
        best = k.pick_moments(120, levels, [], 1, 20)[0]
        self.assertAlmostEqual(best.start, 60, delta=3)

    def test_moments_never_overlap(self):
        levels = [-40 + (i * 7 % 30) for i in range(600)]
        chosen = sorted(k.pick_moments(300, levels, [10, 50, 200], 6, 25), key=lambda m: m.start)
        self.assertEqual(len(chosen), 6)
        for a, b in zip(chosen, chosen[1:]):
            self.assertLessEqual(a.end, b.start)
        self.assertLessEqual(chosen[-1].end, 300)

    def test_short_video_is_one_whole_clip(self):
        chosen = k.pick_moments(12, [], [], 3, 30)
        self.assertEqual([(m.start, m.end) for m in chosen], [(0, 12)])

    def test_srt_and_captions(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "a.srt")
            path.write_text(SRT, encoding="utf-8")
            words = k.words_inside(k.read_srt(path), k.Moment(19, 30, 0))
        self.assertEqual(words[0].text, "Çığ")
        self.assertAlmostEqual(words[0].start, 1.0)
        ass = k.build_ass(words, "Arial", "&H000AD6FF&")
        self.assertIn("(now)", ass)
        self.assertEqual(ass.count("Dialogue:"), len(words))


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.video = cls.dir / "uzun video's [1].mp4"     # awkward name on purpose
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=40", "-f", "lavfi", "-i",
               "sine=f=300:d=40,volume='if(between(t,18,28),1,0.01)':eval=frame",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", cls.video)
        cls.silent = cls.dir / "silent.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=360x640:r=25:d=6", "-c:v", "libx264",
               "-preset", "ultrafast", cls.silent)
        cls.music = cls.dir / "music.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=f=200:d=2", cls.music)
        cls.srt = cls.dir / "s.srt"
        cls.srt.write_text(SRT, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = k.main([str(a) for a in args] + ["--ui", "en"])
        return code, out.getvalue() + err.getvalue()

    def test_full_run(self):
        out = self.dir / "full"
        code, log = self.call(self.video, "-n", 2, "-l", 10, "-o", out, "--srt", self.srt, "--music", self.music)
        self.assertEqual(code, 0, log)
        files = sorted(out.iterdir())
        self.assertEqual(len(files), 2)
        for f in files:
            w, h, audio, length = streams(f)
            self.assertEqual((w, h, audio), (1080, 1920, 1))
            self.assertAlmostEqual(length, 10, delta=4.5)

    def test_silent_video_and_crop(self):
        out = self.dir / "silent"
        code, log = self.call(self.silent, "-o", out, "--layout", "crop", "--focus", 1)
        self.assertEqual(code, 0, log)
        w, h, audio, length = streams(next(out.iterdir()))
        self.assertEqual((w, h, audio), (1080, 1920, 1))
        self.assertAlmostEqual(length, 6, delta=0.2)

    def test_exact_range(self):
        out = self.dir / "range"
        code, log = self.call(self.video, "--start", "0:05", "--end", "0:09", "-o", out, "--no-captions")
        self.assertEqual(code, 0, log)
        self.assertAlmostEqual(streams(next(out.iterdir()))[3], 4, delta=0.2)

    def test_speech_model_is_used(self):
        word = types.SimpleNamespace(start=0.5, end=1.0, word=" hello")
        model = mock.Mock()
        model.transcribe.return_value = ([types.SimpleNamespace(words=[word])], None)
        with mock.patch.object(k, "load_whisper", return_value=model), \
                mock.patch.object(k, "render") as render:
            code, log = self.call(self.video, "--start", "18", "--end", "22", "-o", self.dir / "w", "--lang", "en")
        self.assertEqual(code, 0, log)
        self.assertIn("hello", render.call_args.args[6])

    def test_plan_writes_nothing(self):
        out = self.dir / "plan"
        self.assertEqual(self.call(self.video, "-l", 10, "--plan", "-o", out)[0], 0)
        self.assertFalse(out.exists())

    def test_clear_errors(self):
        self.assertIn("not found", self.call("nope.mp4")[1])
        self.assertIn("no video", self.call(self.music)[1])
        self.assertIn("inside the video", self.call(self.video, "--start", 90)[1])


if __name__ == "__main__":
    unittest.main()
