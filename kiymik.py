#!/usr/bin/env python3
"""kiymik - turn a long video into vertical Shorts, on your own computer.

Needs Python 3.9+ and ffmpeg. Nothing is uploaded and no API key is used.
Optional: `pip install faster-whisper` for automatic captions.
"""
from __future__ import annotations

import argparse
import array
import json
import locale
import math
import operator
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

__version__ = "0.1.0"

W, H, FPS = 1080, 1920, 30
HOP = 0.5          # seconds per loudness measurement
RATE = 4000        # sample rate used only for analysis
SILENCE_DB = -90.0

TEXT = {
    "en": {
        "no_ffmpeg": "ffmpeg was not found. Install it first: https://ffmpeg.org/download.html",
        "no_file": "File not found: {}",
        "no_video": "This file has no video: {}",
        "bad_range": "The start and end must be inside the video ({:.1f} s long), with end after start.",
        "reading": "Reading {} ({})",
        "finding": "Looking for the best moments...",
        "found": "  {}. {} - {}  score {:.0f}/100",
        "listening": "Writing captions for clip {}...",
        "no_whisper": "Captions are off: run `pip install faster-whisper`, or pass --srt subtitles.srt",
        "rendering": "Making clip {} of {}...",
        "done": "Done. Saved in {}",
        "failed": "ffmpeg failed:\n{}",
    },
    "tr": {
        "no_ffmpeg": "ffmpeg bulunamadı. Önce kur: https://ffmpeg.org/download.html",
        "no_file": "Dosya bulunamadı: {}",
        "no_video": "Bu dosyada görüntü yok: {}",
        "bad_range": "Başlangıç ve bitiş videonun içinde olmalı ({:.1f} sn), bitiş başlangıçtan sonra gelmeli.",
        "reading": "Okunuyor: {} ({})",
        "finding": "En iyi anlar aranıyor...",
        "found": "  {}. {} - {}  puan {:.0f}/100",
        "listening": "{}. klibin altyazısı yazılıyor...",
        "no_whisper": "Altyazı kapalı: `pip install faster-whisper` çalıştır ya da --srt altyazi.srt ver",
        "rendering": "Klip hazırlanıyor: {} / {}...",
        "done": "Bitti. Kaydedildi: {}",
        "failed": "ffmpeg hata verdi:\n{}",
    },
}


class KiymikError(Exception):
    """A problem the user can fix. Holds a TEXT key and its values."""

    def __init__(self, key, *values):
        super().__init__(key)
        self.key, self.values = key, values


@dataclass
class Info:
    duration: float
    has_audio: bool


@dataclass
class Moment:
    start: float
    end: float
    score: float


@dataclass
class Word:
    start: float
    end: float
    text: str


# ---------------------------------------------------------------- ffmpeg

def run(cmd, cwd=None):
    result = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        tail = result.stderr.decode("utf-8", "replace").strip().splitlines()[-8:]
        raise KiymikError("failed", "\n".join(tail))
    return result


def probe(path):
    out = run(["ffprobe", "-v", "error", "-show_entries",
               "format=duration:stream=codec_type:stream_disposition=attached_pic",
               "-of", "json", str(path)]).stdout
    data = json.loads(out)
    streams = data.get("streams", [])
    is_video = any(s.get("codec_type") == "video"
                   and not s.get("disposition", {}).get("attached_pic") for s in streams)
    duration = float(data.get("format", {}).get("duration") or 0)
    if not is_video or duration <= 0:
        raise KiymikError("no_video", path)
    return Info(duration, any(s.get("codec_type") == "audio" for s in streams))


# ---------------------------------------------------------------- analysis

def loudness(path):
    """Loudness in dB for every HOP seconds of the file."""
    size = int(RATE * HOP) * 2
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
         "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    levels = []
    with proc.stdout as pipe:
        while True:
            chunk = pipe.read(size)
            if len(chunk) < 2:
                break
            samples = array.array("h", chunk[:len(chunk) // 2 * 2])
            if sys.byteorder == "big":
                samples.byteswap()
            power = sum(map(operator.mul, samples, samples)) / len(samples)
            levels.append(10 * math.log10(power / 32768 ** 2) if power else SILENCE_DB)
    proc.wait()
    return levels


def scene_cuts(path):
    """Times, in seconds, where the picture changes to another shot."""
    err = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-an", "-vf",
               "scale=160:-2,select='gt(scene,0.3)',showinfo", "-f", "null", "-"]).stderr
    return [float(t) for t in re.findall(r"pts_time:\s*([\d.]+)", err.decode("utf-8", "replace"))]


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def normalise(levels):
    """Map dB to 0..1, where 0 is this video's quiet and 1 is its loud."""
    if not levels:
        return []
    low, high = percentile(levels, 0.10), percentile(levels, 0.95)
    if high - low < 3:              # steady sound says nothing about moments
        return [0.5] * len(levels)
    return [min(1.0, max(0.0, (v - low) / (high - low))) for v in levels]


def snap(start, end, energy, duration):
    """Move both edges to a nearby pause, so nobody is cut off mid-word."""
    quiet = [e < 0.25 for e in energy]

    def nearest(t, reach, is_edge):
        centre, best = round(t / HOP), None
        for i in range(centre - reach, centre + reach + 1):
            if 0 < i < len(quiet) and is_edge(i):
                if best is None or abs(i - centre) < abs(best - centre):
                    best = i
        return t if best is None else best * HOP

    new_start = nearest(start, 4, lambda i: quiet[i - 1] and not quiet[i])
    new_end = nearest(end, 4, lambda i: quiet[i] and not quiet[i - 1])
    if new_start > 0:
        new_start = max(0.0, new_start - 0.15)
    return new_start, min(duration, new_end)


def score_window(energy, cuts, start, length):
    first = int(start / HOP)
    part = energy[first:first + max(1, int(length / HOP))]
    if part:
        mean = sum(part) / len(part)
        spread = math.sqrt(sum((e - mean) ** 2 for e in part) / len(part))
        hook = part[:6]
        sound = (0.40 * mean + 0.20 * min(1, spread * 2.5) + 0.20 * sum(hook) / len(hook)
                 - 0.30 * sum(e < 0.1 for e in part) / len(part))
    else:
        sound = 0.3
    inside = sum(start <= c < start + length for c in cuts)
    return 100 * min(1.0, max(0.0, sound + 0.20 * min(1, inside / (length / 5))))


def pick_moments(duration, levels, cuts, count, length):
    """The best `count` windows that do not overlap, best first."""
    energy = normalise(levels)
    if duration <= length + 1:
        return [Moment(0.0, duration, score_window(energy, cuts, 0, duration))]
    steps = int((duration - length) / HOP) + 1
    ranked = sorted(((score_window(energy, cuts, i * HOP, length), i * HOP) for i in range(steps)),
                    key=lambda item: (-item[0], item[1]))
    chosen = []
    for score, start in ranked:
        a, b = snap(start, start + length, energy, duration)
        if all(b <= m.start or a >= m.end for m in chosen):
            chosen.append(Moment(a, b, score))
            if len(chosen) == count:
                break
    return chosen


# ---------------------------------------------------------------- captions

def parse_time(value):
    """'83', '1:23' or '01:01:23,5' to seconds."""
    if not re.fullmatch(r"(\d+:){0,2}\d+([.,]\d+)?", value.strip()):
        raise argparse.ArgumentTypeError(f"not a time: {value!r} (use 83 or 1:23)")
    total = 0.0
    for part in value.strip().replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def read_srt(path):
    """Words of an SRT file. Each line's time is shared out by word length."""
    text = Path(path).read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    stamp = re.compile(r"(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)")
    words = []
    for block in re.split(r"\n\s*\n", text):
        match = stamp.search(block)
        if not match:
            continue
        start, end = parse_time(match[1]), parse_time(match[2])
        tokens = re.sub(r"<[^>]+>", "", block[match.end():]).split()
        total = sum(len(t) + 1 for t in tokens)
        at = start
        for token in tokens:
            step = (end - start) * (len(token) + 1) / total
            words.append(Word(at, at + step, token))
            at += step
    return words


def load_whisper(name):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    return WhisperModel(name, device="auto", compute_type="int8")


def transcribe(model, path, moment, language, folder):
    wav = os.path.join(folder, "speech.wav")
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{moment.start:.3f}", "-i", str(path),
         "-t", f"{moment.end - moment.start:.3f}", "-map", "0:a:0", "-ac", "1", "-ar", "16000", wav])
    segments, _ = model.transcribe(wav, language=language, word_timestamps=True, vad_filter=True)
    return [Word(w.start, w.end, w.word.strip())
            for s in segments for w in (s.words or []) if w.word.strip()]


def words_inside(words, moment):
    length = moment.end - moment.start
    return [Word(max(0.0, w.start - moment.start), min(length, w.end - moment.start), w.text)
            for w in words if w.end > moment.start and w.start < moment.end]


def group_words(words, most=3, letters=18, gap=0.28):
    """Short groups of words that stay on screen together."""
    groups = []
    for word in words:
        last = groups[-1] if groups else None
        if (last and len(last) < most and word.start - last[-1].end < gap
                and sum(len(w.text) + 1 for w in last) + len(word.text) <= letters
                and not last[-1].text.endswith((".", "!", "?"))):
            last.append(word)
        else:
            groups.append([word])
    return groups


def ass_time(seconds):
    cs = max(0, round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_colour(value):
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", value)
    if not match:
        raise argparse.ArgumentTypeError(f"not a colour: {value!r} (use #FFD60A)")
    rgb = match[1].upper()
    return f"&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&"


def ass_text(text):
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def build_ass(words, font, colour):
    """An ASS subtitle file where the word being spoken lights up."""
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Main,{font},92,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,"
        "100,100,0,0,1,8,3,2,90,90,520,1", "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    groups = group_words(words)
    for g, group in enumerate(groups):
        following = groups[g + 1][0].start if g + 1 < len(groups) else math.inf
        for i, word in enumerate(group):
            last = i + 1 == len(group)
            end = min(word.end + 0.25, following) if last else group[i + 1].start
            if round(end * 100) <= round(word.start * 100):
                continue
            text = " ".join(
                f"{{\\c{colour}}}{ass_text(w.text)}{{\\c&H00FFFFFF&}}" if j == i else ass_text(w.text)
                for j, w in enumerate(group))
            lines.append(f"Dialogue: 0,{ass_time(word.start)},{ass_time(end)},Main,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- rendering

def video_filter(layout, focus, captions):
    if layout == "crop":
        chain = (f"[0:v:0]scale={W}:{H}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H}:(iw-ow)*{focus:.3f}:(ih-oh)/2[v0]")
    else:
        # The backdrop is blurred at quarter size, which looks the same and is far quicker.
        chain = (f"[0:v:0]split[a][b];"
                 f"[a]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,"
                 f"crop={W // 4}:{H // 4},boxblur=10:2,eq=brightness=-0.12,scale={W}:{H}[bg];"
                 f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]")
    tail = ",ass=captions.ass" if captions else ""
    return f"{chain};[v0]fps={FPS},setsar=1{tail},format=yuv420p[v]"


def audio_filter(length, music):
    fade = f"afade=t=in:d=0.05,afade=t=out:st={max(0, length - 0.3):.3f}:d=0.3"
    level = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
    voice = "aformat=sample_rates=48000:channel_layouts=stereo,apad"
    if not music:
        return f"[1:a:0]{voice},{level},{fade}[a]"
    return (f"[1:a:0]{voice},asplit[say][key];"
            f"[2:a:0]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.35[bed];"
            f"[bed][key]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=400[duck];"
            f"[say][duck]amix=inputs=2:duration=first:normalize=0,{level},{fade}[a]")


def render(source, moment, output, has_audio, layout="blur", focus=0.5, ass=None,
           music=None, folder="."):
    """Write one finished vertical clip."""
    length = moment.end - moment.start
    if ass:
        Path(folder, "captions.ass").write_text(ass, encoding="utf-8")
    clip = ["-ss", f"{moment.start:.3f}", "-t", f"{length:.3f}", "-i", str(source)]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", *clip]
    cmd += clip if has_audio else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
    cmd += ["-filter_complex",
            video_filter(layout, focus, bool(ass)) + ";" + audio_filter(length, music),
            "-map", "[v]", "-map", "[a]", "-t", f"{length:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
    # Run inside the temp folder: no path needs escaping in the filter, on any system.
    run(cmd, cwd=folder)


# ---------------------------------------------------------------- command line

def clock(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def system_language():
    name = os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.getlocale()[0] or ""
    return "tr" if name.lower().startswith(("tr", "turkish")) else "en"


def number(kind, low, high):
    def check(value):
        try:
            result = kind(value)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a number: {value!r}")
        if not low <= result <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return result
    return check


def build_parser():
    p = argparse.ArgumentParser(
        prog="kiymik", description="Turn a long video into vertical Shorts, on your own computer.")
    p.add_argument("video", help="the long video")
    p.add_argument("-n", "--count", type=number(int, 1, 50), default=3, help="how many clips (default 3)")
    p.add_argument("-l", "--length", type=number(float, 3, 180), default=30,
                   help="seconds per clip, about (default 30)")
    p.add_argument("-o", "--out", default="shorts", help="output folder (default shorts)")
    p.add_argument("--start", type=parse_time, help="cut this exact part instead, e.g. 1:23")
    p.add_argument("--end", type=parse_time, help="end of that part, e.g. 1:50")
    p.add_argument("--layout", choices=["blur", "crop"], default="blur",
                   help="blur: whole picture on a blurred backdrop; crop: fill the screen")
    p.add_argument("--focus", type=number(float, 0, 1), default=0.5,
                   help="with crop, what to keep: 0 left, 0.5 middle, 1 right")
    p.add_argument("--music", help="background music; it gets quieter when someone talks")
    p.add_argument("--srt", help="use these subtitles for the captions")
    p.add_argument("--no-captions", action="store_true", help="no captions")
    p.add_argument("--lang", help="spoken language, e.g. en or tr (default: detected)")
    p.add_argument("--model", default="small", help="Whisper model: tiny, base, small, medium, large-v3")
    p.add_argument("--font", default="DejaVu Sans" if sys.platform.startswith("linux") else "Arial",
                   help="caption font")
    p.add_argument("--color", type=ass_colour, default="#FFD60A", help="colour of the spoken word")
    p.add_argument("--plan", action="store_true", help="only show the chosen moments")
    p.add_argument("--ui", choices=["en", "tr"], default=system_language(), help="language of messages")
    p.add_argument("--version", action="version", version=f"kiymik {__version__}")
    return p


def work(args, say):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise KiymikError("no_ffmpeg")
    for name in (args.video, args.srt, args.music):
        if name and not Path(name).is_file():
            raise KiymikError("no_file", name)
    source = Path(args.video).resolve()
    music = Path(args.music).resolve() if args.music else None
    info = probe(source)
    say("reading", source.name, clock(info.duration))

    if args.start is not None or args.end is not None:
        start = args.start or 0.0
        end = args.end if args.end is not None else min(info.duration, start + args.length)
        if not 0 <= start < end <= info.duration + 0.5:
            raise KiymikError("bad_range", info.duration)
        moments = [Moment(start, min(end, info.duration), 100)]
    else:
        say("finding")
        levels = loudness(source) if info.has_audio else []
        moments = pick_moments(info.duration, levels, scene_cuts(source), args.count, args.length)
    for i, m in enumerate(moments, 1):
        say("found", i, clock(m.start), clock(m.end), m.score)
    if args.plan:
        return []

    srt_words = read_srt(args.srt) if args.srt and not args.no_captions else None
    model = None
    if srt_words is None and info.has_audio and not args.no_captions:
        model = load_whisper(args.model)
        if model is None:
            say("no_whisper")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for i, m in enumerate(moments, 1):
        with tempfile.TemporaryDirectory() as folder:
            words = []
            if srt_words is not None:
                words = words_inside(srt_words, m)
            elif model:
                say("listening", i)
                words = transcribe(model, source, m, args.lang, folder)
            say("rendering", i, len(moments))
            target = out / f"{source.stem}_{i:02d}.mp4"
            render(source, m, target, info.has_audio, args.layout, args.focus,
                   build_ass(words, args.font, args.color) if words else None, music, folder)
            made.append(target)
    say("done", out)
    return made


def main(argv=None):
    args = build_parser().parse_args(argv)
    text = TEXT[args.ui]
    try:
        work(args, lambda key, *values: print(text[key].format(*values), flush=True))
    except KiymikError as error:
        print(text[error.key].format(*error.values), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
