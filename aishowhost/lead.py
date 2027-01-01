"""모델이 처음부터 끝까지 화면에 나와 설명하는 세로 영상. CPU만 쓴다.

python -m aishowhost.lead --job job.json --timeline timeline.json --voice voice.wav \
  --host host.mp4 --out out.mp4

타임라인 줄마다 view를 고른다. split = 위 상품 사진 + 아래 모델, model = 모델 크게.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from . import compose as c

HOST_W, HOST_H = 1080, 1440  # 모델 원본 비율 3:4
VIEWS = {  # host = (x, y, 폭, 잘라 쓸 높이). 상품 사진과 자막은 얼굴에 겹치지 않는다.
    "split": {"panel": (0, 200, c.W, 830), "caption_y": 860, "host": (130, 1040, 820, 880)},
    "model": {"panel": None, "caption_y": 1470, "host": (0, 200, 1080, 1240)},
}


def read_host(path):
    """모델 영상을 30fps 원본 크기 프레임으로 흘려 준다. 끝나면 마지막 프레임을 유지한다."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"fps={c.FPS},scale={HOST_W}:{HOST_H}",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    size, last = HOST_W * HOST_H * 3, None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        while len(raw := proc.stdout.read(size)) == size:
            last = Image.frombytes("RGB", (HOST_W, HOST_H), raw)
            yield last
    if last is None:
        raise ValueError(f"모델 영상을 읽지 못했습니다: {path}")
    while True:
        yield last


def place_host(frame, host, view):
    x, y, w, crop_h = VIEWS[view]["host"]
    src_h = crop_h * HOST_W / w
    frame.paste(host.resize((w, crop_h), Image.LANCZOS, box=(0, 0, HOST_W, src_h)), (x, y))


def scene(line, job):
    base = Image.new("RGB", (c.W, c.H), job["bg"])
    draw = ImageDraw.Draw(base)
    c.draw_header(draw, job)
    c.draw_caption(draw, line["text"], VIEWS[line["view"]]["caption_y"], 60)
    return base


def contain(img, box_w, box_h):
    """상품이 잘리지 않게 전체를 넣고, 남는 좌우는 사진 가장자리 색을 늘려 채운다."""
    w = round(img.width * box_h / img.height)
    mid, x = img.resize((w, box_h), Image.LANCZOS), (box_w - w) // 2
    out = Image.new("RGB", (box_w, box_h))
    out.paste(mid.crop((0, 0, 1, box_h)).resize((x, box_h)), (0, 0))
    out.paste(mid.crop((w - 1, 0, w, box_h)).resize((box_w - x - w, box_h)), (x + w, 0))
    out.paste(mid, (x, 0))
    return out


def product_shot(line, root):
    panel = VIEWS[line["view"]]["panel"]
    if not panel:
        return None
    x0, y0, x1, y1 = panel
    img = Image.open(root / line["image"]).convert("RGB")
    if line.get("fit") == "contain":
        return contain(img, x1 - x0, y1 - y0)
    return c.cover(img, x1 - x0, y1 - y0)


def frames(timeline, job, root, host, total):
    spans = c.segments(timeline, total)
    scenes = [scene(line, job) for line in timeline]
    shots = [product_shot(line, root) for line in timeline]
    i = 0
    for f in range(round(total * c.FPS)):
        t = f / c.FPS
        while i < len(spans) - 1 and t >= spans[i][1]:
            i += 1
        start, end = spans[i]
        frame = scenes[i].copy()
        if shots[i]:
            zoomed = c.zoom_frame(shots[i], (t - start) / (end - start), 1.0, 1.08)
            frame.paste(zoomed, VIEWS[timeline[i]["view"]]["panel"][:2])
        place_host(frame, next(host), timeline[i]["view"])
        yield frame


def render(job, timeline, voice, host, out, root):
    unknown = {line.get("view") for line in timeline} - set(VIEWS)
    if unknown:
        raise ValueError(f"알 수 없는 view: {unknown}")
    total = timeline[-1]["end"] + c.TAIL_SEC
    cmd = c.ffmpeg_command(voice, out, None, None, total)
    source = read_host(host)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for frame in frames(timeline, job, root, source, total):
            proc.stdin.write(frame.tobytes())
    source.close()
    if proc.returncode:
        raise RuntimeError(f"ffmpeg 실패({proc.returncode})")
    return total


def main(argv=None):
    ap = argparse.ArgumentParser()
    for name in ("--job", "--timeline", "--voice", "--host", "--out"):
        ap.add_argument(name, required=True)
    args = ap.parse_args(argv)
    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    timeline = json.loads(Path(args.timeline).read_text(encoding="utf-8"))
    total = render(job, timeline, args.voice, args.host, args.out, Path(args.job).parent)
    print(f"영상 {total:.2f}초: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
