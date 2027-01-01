"""Kaggle GPU 노트북에서 도는 부분: 가상 인물 이미지 1장 + 음성 -> 립싱크 영상.

입력 데이터셋: job.json, <id>.wav, (있으면) host.png
출력: host.png, <id>.mp4, result.json
모델은 공식 저장소에서만 받는다. SadTalker는 옛 numpy가 필요해 Python 3.10 환경을 따로 만든다.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

OUT = Path("/kaggle/working")
TMP = Path("/kaggle/tmp")
REPO = "https://github.com/OpenTalker/SadTalker"
COMMIT = "ede53c597821f74383b1e5d4d217b1a18d36197d"
RELEASE = f"{REPO}/releases/download/v0.0.2-rc"
WEIGHTS = ("mapping_00109-model.pth.tar", "mapping_00229-model.pth.tar", "SadTalker_V0.0.2_512.safetensors")
SDXL = "stabilityai/stable-diffusion-xl-base-1.0"


def run(*cmd, cwd=None):
    print("+", *cmd, flush=True)
    subprocess.run([str(c) for c in cmd], check=True, cwd=cwd)


def make_host(job, path):
    """실존 인물 이름을 쓰지 않은 가상 인물. seed를 고정해 같은 사람을 다시 만들 수 있다."""
    import torch
    from diffusers import StableDiffusionXLPipeline
    pipe = StableDiffusionXLPipeline.from_pretrained(
        SDXL, torch_dtype=torch.float16, variant="fp16", use_safetensors=True)
    pipe.enable_model_cpu_offload()
    gen = torch.Generator("cpu").manual_seed(job["host_seed"])
    pipe(job["host_prompt"], negative_prompt=job["host_negative"], width=1024, height=1024,
         num_inference_steps=30, generator=gen).images[0].save(path)


def setup_sadtalker():
    repo = TMP / "SadTalker"
    run("git", "clone", REPO, repo)
    run("git", "checkout", COMMIT, cwd=repo)
    run(sys.executable, "-m", "pip", "install", "-q", "uv")
    run("uv", "venv", "--python", "3.10", TMP / "venv")
    py = TMP / "venv/bin/python"
    run("uv", "pip", "install", "--python", py, "torch==2.1.2", "torchvision==0.16.2",
        "--index-url", "https://download.pytorch.org/whl/cu121")
    run("uv", "pip", "install", "--python", py, "setuptools<70", "-r", repo / "requirements.txt")
    (repo / "checkpoints").mkdir(exist_ok=True)
    for name in WEIGHTS:
        run("wget", "-q", f"{RELEASE}/{name}", "-O", repo / "checkpoints" / name)
    return repo, py


def main():
    started = time.time()
    TMP.mkdir(parents=True, exist_ok=True)
    source = next(Path("/kaggle/input").rglob("job.json")).parent
    job = json.loads((source / "job.json").read_text(encoding="utf-8"))
    host = OUT / "host.png"
    if (source / "host.png").exists():
        host.write_bytes((source / "host.png").read_bytes())
    else:
        make_host(job, host)
    repo, py = setup_sadtalker()
    done = []
    for clip in job["clips"]:
        t = time.time()
        run(py, "inference.py", "--driven_audio", source / f"{clip}.wav", "--source_image", host,
            "--result_dir", OUT, "--result_name", f"{clip}.mp4", "--size", "512",
            "--preprocess", "full", "--still", "--enhancer", "gfpgan", cwd=repo)
        done.append({"id": clip, "sec": round(time.time() - t)})
    result = {"clips": done, "total_sec": round(time.time() - started)}
    (OUT / "result.json").write_text(json.dumps(result), encoding="utf-8")
    print(result)


main()
