"""비공개 데이터셋 업로드 -> 비공개 GPU 노트북 실행 -> 결과 받기.

python -m aishowhost.kaggle.run push --voice os06=work/female/voice.wav [--host-image host.png]
python -m aishowhost.kaggle.run wait --out work/kaggle
인증은 kaggle CLI가 읽는 kaggle.json 또는 환경변수를 쓴다. 이 코드는 값을 읽거나 출력하지 않는다.
"""
import argparse
import csv
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DATASET, KERNEL = "aishowhost-input", "aishowhost-lipsync"
WEEK_LIMIT_HOURS = 25.0
ESTIMATE_HOURS = 1.0
POLL_SEC, MAX_WAIT_HOURS = 120, 12
USAGE = Path(__file__).with_name("usage.csv")
HOST = {
    "host_seed": 20261230,
    "host_prompt": "studio portrait photo of a fictional adult Korean woman in her thirties, home shopping "
                   "presenter, navy blouse, facing camera, mouth closed, shoulders visible, soft key light, "
                   "plain light blue background, natural skin texture",
    "host_negative": "celebrity, text, logo, watermark, hands, open mouth, tilted head, deformed, plastic skin",
}


def kaggle(*args):
    return subprocess.run(["kaggle", *map(str, args)], check=True, capture_output=True, text=True).stdout


def current_user():
    """kaggle CLI가 이미 쓰는 아이디. 비밀값인 key는 이 명령이 출력하지 않는다."""
    found = re.search(r"username:\s*(\S+)", kaggle("config", "view"))
    if not found or found[1] == "None":
        raise SystemExit("Kaggle 아이디를 찾지 못했습니다. --user로 알려 주세요")
    return found[1]


def week_start(now):
    """무료 한도는 토요일 00:00 UTC(한국 09:00)에 초기화된다."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - dt.timedelta(days=(now.weekday() - 5) % 7)


def used_hours(path, now):
    if not path.exists():
        return 0.0
    with path.open(encoding="utf-8") as f:
        return sum(float(r["hours"]) for r in csv.DictReader(f)
                   if dt.datetime.fromisoformat(r["finished_utc"]) >= week_start(now))


def record_usage(path, hours, now):
    is_new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(["finished_utc", "hours"])
        writer.writerow([now.isoformat(timespec="seconds"), f"{hours:.2f}"])


def check_quota(used, other):
    total = used + other + ESTIMATE_HOURS
    if total > WEEK_LIMIT_HOURS:
        raise SystemExit(f"이번 주 예상 {total:.1f}시간 > {WEEK_LIMIT_HOURS}시간. 다음 주로 미룹니다")


def dataset_metadata(user):
    return {"title": DATASET, "id": f"{user}/{DATASET}", "licenses": [{"name": "other"}]}


def kernel_metadata(user):
    return {
        "id": f"{user}/{KERNEL}", "title": KERNEL, "code_file": "kernel.py", "language": "python",
        "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True,
        "dataset_sources": [f"{user}/{DATASET}"], "competition_sources": [], "kernel_sources": [],
    }


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def dataset_exists(user):
    return f"{user}/{DATASET}" in kaggle("datasets", "list", "--mine", "--search", DATASET)


def wait_dataset(user):
    for _ in range(30):
        if "ready" in kaggle("datasets", "status", f"{user}/{DATASET}").lower():
            return
        time.sleep(10)
    raise SystemExit("데이터셋 준비가 5분 안에 끝나지 않았습니다")


def push(args):
    now = dt.datetime.now(dt.timezone.utc)
    check_quota(used_hours(USAGE, now), args.other_hours)
    clips = dict(v.split("=", 1) for v in args.voice)
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", c) for c in clips):
        raise SystemExit("음성 id는 영문·숫자·_·-만 쓸 수 있습니다")
    with tempfile.TemporaryDirectory() as tmp:
        data, code = Path(tmp, "data"), Path(tmp, "code")
        data.mkdir()
        code.mkdir()
        for clip, path in clips.items():
            shutil.copy(path, data / f"{clip}.wav")
        if args.host_image:
            shutil.copy(args.host_image, data / "host.png")
        write_json(data / "job.json", {**HOST, "clips": list(clips)})
        write_json(data / "dataset-metadata.json", dataset_metadata(args.user))
        if dataset_exists(args.user):
            kaggle("datasets", "version", "-p", data, "-m", now.isoformat(timespec="minutes"))
        else:
            kaggle("datasets", "create", "-p", data)  # 기본값이 비공개
        wait_dataset(args.user)
        shutil.copy(Path(__file__).with_name("kernel.py"), code / "kernel.py")
        write_json(code / "kernel-metadata.json", kernel_metadata(args.user))
        print(kaggle("kernels", "push", "-p", code).strip())


def wait(args):
    ref = f"{args.user}/{KERNEL}"
    deadline = time.time() + MAX_WAIT_HOURS * 3600
    while True:
        status = kaggle("kernels", "status", ref).lower()
        if "complete" in status or "error" in status or "cancel" in status:
            break
        if time.time() > deadline:
            raise SystemExit("12시간을 넘겨 멈춥니다. Kaggle에서 상태를 확인하세요")
        time.sleep(POLL_SEC)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    kaggle("kernels", "output", ref, "-p", out)
    result = out / "result.json"
    if "complete" not in status or not result.exists():
        raise SystemExit(f"렌더 실패: {status.strip()} / 기록은 {out}. 실패분 사용 시간은 직접 확인하세요")
    hours = json.loads(result.read_text(encoding="utf-8"))["total_sec"] / 3600
    record_usage(USAGE, hours, dt.datetime.now(dt.timezone.utc))
    print(f"완료: {out} (GPU {hours:.2f}시간)")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("push")
    p.add_argument("--voice", action="append", required=True, metavar="ID=WAV")
    p.add_argument("--host-image")
    p.add_argument("--other-hours", type=float, default=0.0, help="이번 주 다른 작업이 쓴 GPU 시간")
    w = sub.add_parser("wait")
    w.add_argument("--out", required=True)
    for s in (p, w):
        s.add_argument("--user", help="비우면 kaggle 설정에서 읽음")
    args = ap.parse_args(argv)
    args.user = args.user or current_user()
    {"push": push, "wait": wait}[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
