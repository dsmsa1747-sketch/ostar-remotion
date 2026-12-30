"""대본 -> 줄별 음성(Edge-TTS, 무료). 줄 길이를 재서 timeline.json을 만든다.

python -m aishowhost.tts --script script.json --kind s30 --voice female --out work/female
"""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

VOICES = {"female": "ko-KR-SunHiNeural", "male": "ko-KR-InJoonNeural"}
SPOKEN = ((r"USB-C", "유에스비 씨"), (r"\bPC", "피씨"), (r"(\d)\s*W", r"\1와트"),
          (r"(\d)\s*g\b", r"\1그램"), (r"(\d)\s*~\s*(\d)", r"\1에서 \2"), (r"%", "퍼센트"),
          (r"TF카드", "티에프카드"))
GAP_SEC = 0.18


def spoken(text):
    for pattern, repl in SPOKEN:
        text = re.sub(pattern, repl, text)
    return text


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True)
    return float(out.stdout)


def build_timeline(lines, durations, gap=GAP_SEC):
    timeline, start = [], 0.0
    for line, sec in zip(lines, durations, strict=True):
        timeline.append({**line, "start": round(start, 3), "end": round(start + sec, 3)})
        start += sec + gap
    return timeline


async def _speak(text, voice, rate, path):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, proxy=os.environ.get("HTTPS_PROXY")).save(str(path))


def synthesize(lines, voice, rate, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, line in enumerate(lines):
        raw, path = out_dir / f"raw{i:02d}.mp3", out_dir / f"line{i:02d}.wav"
        asyncio.run(_speak(spoken(line["text"]), VOICES[voice], rate, raw))
        trim = "silenceremove=start_periods=1:start_threshold=-50dB"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", raw, "-af",
                        f"{trim},areverse,{trim},areverse", "-ar", "48000", "-ac", "1", path], check=True)
        paths.append(path)
    return paths


def join(paths, out, gap=GAP_SEC):
    inputs = [a for p in paths for a in ("-i", str(p))]
    pads = ";".join(f"[{i}]apad=pad_dur={gap}[a{i}]" for i in range(len(paths)))
    chain = "".join(f"[a{i}]" for i in range(len(paths)))
    graph = f"{pads};{chain}concat=n={len(paths)}:v=0:a=1,loudnorm=I=-16:TP=-1.5,aresample=48000[o]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph,
                    "-map", "[o]", str(out)], check=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--kind", default="s30", choices=("s30", "s60"))
    ap.add_argument("--voice", default="female", choices=tuple(VOICES))
    ap.add_argument("--rate", default="+8%")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    lines = json.loads(Path(args.script).read_text(encoding="utf-8"))[args.kind]
    out = Path(args.out)
    paths = synthesize(lines, args.voice, args.rate, out)
    join(paths, out / "voice.wav")
    timeline = build_timeline(lines, [duration(p) for p in paths])
    (out / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"음성 {duration(out / 'voice.wav'):.2f}초: {out / 'voice.wav'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
