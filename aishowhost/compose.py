"""타임라인 + 음성 + 상품 이미지(+쇼호스트 영상) -> 1080x1920 mp4. CPU만 쓴다.

python -m aishowhost.compose --job job.json --timeline work/female/timeline.json \
  --voice work/female/voice.wav --out out.mp4 [--avatar host.mp4]
"""
import argparse
import functools
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
TAIL_SEC = 0.8
AI_LABEL = "AI로 제작된 영상입니다"
INK, WHITE = "#14202B", "#FFFFFF"
FONTS = {  # (굵게, 보통): 리눅스 나눔스퀘어(apt install fonts-nanum), 윈도우 맑은 고딕
    True: ("/usr/share/fonts/truetype/nanum/NanumSquareB.ttf", "C:/Windows/Fonts/malgunbd.ttf"),
    False: ("/usr/share/fonts/truetype/nanum/NanumSquareR.ttf", "C:/Windows/Fonts/malgun.ttf"),
}
# 화면 아래 약 300px는 숏폼 앱 버튼에 가려지므로 자막을 그 위에 둔다.
LAYOUTS = {
    "solo": {"panel": (0, 250, W, 1330), "caption_y": 1370},
    "host": {"panel": (0, 250, W, 930), "caption_y": 950, "host": (240, 1200, 840, 1800)},
}


@functools.lru_cache
def font(size, bold=True):
    path = next((p for p in FONTS[bold] if Path(p).exists()), None)
    if not path:
        raise FileNotFoundError("한글 글꼴이 없습니다. fonts-nanum을 설치하세요")
    return ImageFont.truetype(path, size)


def ease(t):
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def wrap(text, fnt, width):
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and fnt.getlength(trial) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + [cur]


def cover(img, box_w, box_h):
    """상자를 빈틈없이 채우도록 자른 뒤 확대한다."""
    scale = max(box_w / img.width, box_h / img.height)
    w, h = box_w / scale, box_h / scale
    x, y = (img.width - w) / 2, (img.height - h) / 2
    return img.resize((box_w, box_h), Image.LANCZOS, box=(x, y, x + w, y + h))


def zoom_frame(img, t, start, end):
    """ease-in-out 확대. 정수 자르기로 생기는 떨림을 피하려고 실수 좌표로 변환한다."""
    s = start + (end - start) * ease(t)
    w, h = img.width / s, img.height / s
    x, y = (img.width - w) / 2, (img.height - h) / 2
    return img.transform(img.size, Image.AFFINE, (1 / s, 0, x, 0, 1 / s, y), Image.BICUBIC)


def draw_header(draw, job):
    draw.text((60, 70), job["product_no"], font=font(44), fill=job["accent"])
    size = 50
    while font(size).getlength(job["product_name"]) > W - 120:
        size -= 2
    draw.text((60, 130), job["product_name"], font=font(size), fill=INK)
    label = font(28, False)
    lw = label.getlength(AI_LABEL)
    draw.text((W - 60 - lw, 82), AI_LABEL, font=label, fill=INK)


def draw_caption(draw, text, y, size=64):
    lines = wrap(text, font(size), W - 140)
    while len(lines) > 3:
        size -= 4
        lines = wrap(text, font(size), W - 140)
    for i, line in enumerate(lines):
        draw.text((W / 2, y + i * size * 1.32), line, font=font(size), fill=INK, anchor="ma")


def draw_price(draw, job, panel):
    x0, y1 = 60, panel[3] - 50
    y0 = y1 - 230
    draw.rounded_rectangle((x0, y0, x0 + 560, y1), 24, fill=WHITE)
    old = f"{job['list_price']:,}원"
    draw.text((x0 + 40, y0 + 34), old, font=font(42, False), fill="#5B6770")
    draw.line((x0 + 36, y0 + 58, x0 + 44 + font(42, False).getlength(old), y0 + 58), fill="#5B6770", width=3)
    draw.text((x0 + 40, y0 + 92), f"{job['price']:,}원", font=font(96), fill=job["price_color"])


def draw_end_notice(draw, panel):
    draw.rectangle((0, panel[3] - 90, W, panel[3]), fill=INK)
    draw.text((W / 2, panel[3] - 45), AI_LABEL, font=font(42), fill=WHITE, anchor="mm")


def make_scene(line, job, layout, notice):
    """움직이지 않는 부분(배경·글자)과 그 위 투명 겹침을 줄마다 한 번만 그린다."""
    base = Image.new("RGB", (W, H), job["bg"])
    draw = ImageDraw.Draw(base)
    draw_header(draw, job)
    draw_caption(draw, line["text"], layout["caption_y"])
    x0, y0, x1, y1 = layout["panel"]
    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(over)
    if line["role"] == "offer":
        draw_price(odraw, job, layout["panel"])
    if notice:
        draw_end_notice(odraw, layout["panel"])
    return base, over.crop((x0, y0, x1, y1))


def load_shots(job, kind, root, layout):
    x0, y0, x1, y1 = layout["panel"]
    return [{**s, "img": cover(Image.open(root / s["image"]).convert("RGB"), x1 - x0, y1 - y0)}
            for s in job["shots"][kind]]


def segments(timeline, total):
    ends = [line["start"] for line in timeline[1:]] + [total]
    return [(line["start"], end) for line, end in zip(timeline, ends, strict=True)]


def frames(timeline, shots, job, layout, total):
    x0, y0, _, _ = layout["panel"]
    spans, n = segments(timeline, total), len(timeline)
    scenes = [make_scene(line, job, layout, i in (0, n - 1)) for i, line in enumerate(timeline)]
    for f in range(round(total * FPS)):
        t = f / FPS
        i = next(k for k, (_, end) in enumerate(spans) if t < end or k == n - 1)
        start, end = spans[i]
        base, over = scenes[i]
        shot = shots[i]
        panel = zoom_frame(shot["img"], (t - start) / (end - start), *shot["zoom"])
        panel.paste(over, (0, 0), over)
        frame = base.copy()
        frame.paste(panel, (x0, y0))
        yield np.asarray(frame).tobytes()


def ffmpeg_command(voice, out, avatar, layout, total):
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", str(voice)]
    video = ["-map", "0:v"]
    if avatar:
        x0, y0, x1, y1 = layout["host"]
        w, h = x1 - x0, y1 - y0
        cmd += ["-i", str(avatar)]
        graph = (f"[2:v]fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase,"
                 f"crop={w}:{h},tpad=stop_mode=clone:stop_duration=5[h];[0:v][h]overlay={x0}:{y0}[v]")
        video = ["-filter_complex", graph, "-map", "[v]"]
    return [*cmd, *video, "-map", "1:a", "-af", "apad", "-t", f"{total:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]


def render(job, timeline, voice, out, kind, root, avatar=None):
    layout = LAYOUTS["host" if avatar else "solo"]
    if len(job["shots"][kind]) != len(timeline):
        raise ValueError("shots 개수와 대본 줄 수가 다릅니다")
    total = timeline[-1]["end"] + TAIL_SEC
    shots = load_shots(job, kind, root, layout)
    proc = subprocess.Popen(ffmpeg_command(voice, out, avatar, layout, total), stdin=subprocess.PIPE)
    try:
        for raw in frames(timeline, shots, job, layout, total):
            proc.stdin.write(raw)
    finally:
        proc.stdin.close()
        code = proc.wait()
    if code:
        raise RuntimeError(f"ffmpeg 실패({code})")
    return total


def main(argv=None):
    ap = argparse.ArgumentParser()
    for name in ("--job", "--timeline", "--voice", "--out"):
        ap.add_argument(name, required=True)
    ap.add_argument("--kind", default="s30", choices=("s30", "s60"))
    ap.add_argument("--avatar")
    args = ap.parse_args(argv)
    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    timeline = json.loads(Path(args.timeline).read_text(encoding="utf-8"))
    total = render(job, timeline, args.voice, args.out, args.kind, Path(args.job).parent, args.avatar)
    print(f"영상 {total:.2f}초: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
