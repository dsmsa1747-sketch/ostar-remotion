"""SadTalker 결과의 얼굴을 GFPGAN으로 또렷하게 만든다. CPU용.

python -m aishowhost.enhance --video in.mp4 --weights GFPGANv1.4.pth --out out.mp4

SadTalker --still 영상은 머리가 거의 고정이라 얼굴 위치를 첫 프레임에서 한 번만 잡는다.
프레임마다 다시 찾는 기본 방식(4.5초)보다 빠르다(1.6초, 4코어 실측).
"""
import argparse
import subprocess
import sys

import cv2
import numpy as np

BATCH, FACE = 4, 512


def face_mask(inverse, size):
    mask = np.zeros((FACE, FACE), np.float32)
    cv2.ellipse(mask, (256, 262), (190, 225), 0, 0, 360, 1, -1)
    return cv2.warpAffine(cv2.GaussianBlur(mask, (0, 0), 22), inverse, size)[..., None]


def locate(restorer, frame):
    helper = restorer.face_helper
    helper.read_image(frame)
    if not helper.get_face_landmarks_5(only_center_face=True):
        raise ValueError("첫 프레임에서 얼굴을 찾지 못했습니다")
    helper.align_warp_face()
    return helper.affine_matrices[0]


def restore(net, faces):
    import torch

    x = torch.from_numpy(faces[..., ::-1].copy()).permute(0, 3, 1, 2).contiguous().float() / 127.5 - 1
    with torch.inference_mode(), torch.autocast("cpu", dtype=torch.bfloat16):
        y = net(x, return_rgb=False)[0]
    return ((y.float().clamp(-1, 1) + 1) * 127.5).permute(0, 2, 3, 1).numpy()[..., ::-1]


def batches(capture):
    batch = []
    while True:
        ok, frame = capture.read()
        if ok:
            batch.append(frame)
        if batch and (not ok or len(batch) == BATCH):
            yield batch
            batch = []
        if not ok:
            return


def enhance(video, weights, out):
    from gfpgan import GFPGANer

    restorer = GFPGANer(model_path=weights, upscale=1, arch="clean", channel_multiplier=2)
    capture = cv2.VideoCapture(video)
    fps = capture.get(cv2.CAP_PROP_FPS)
    matrix, count, proc = None, 0, None
    for frames in batches(capture):
        if matrix is None:
            size = frames[0].shape[1::-1]
            matrix = locate(restorer, frames[0])
            inverse = cv2.invertAffineTransform(matrix)
            mask = face_mask(inverse, size)
            proc = subprocess.Popen(
                ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                 "-s", f"{size[0]}x{size[1]}", "-r", f"{fps}", "-i", "-", "-c:v", "libx264",
                 "-crf", "14", "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
        faces = np.stack([cv2.warpAffine(f, matrix, (FACE, FACE), borderMode=cv2.BORDER_REFLECT)
                          for f in frames])
        for frame, face in zip(frames, restore(restorer.gfpgan, faces), strict=True):
            back = cv2.warpAffine(face.copy(), inverse, size, flags=cv2.INTER_LANCZOS4)
            proc.stdin.write((frame * (1 - mask) + back * mask).clip(0, 255).astype(np.uint8).tobytes())
            count += 1
    if proc is None:
        raise ValueError(f"영상을 읽지 못했습니다: {video}")
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError("ffmpeg 실패")
    return count


def main(argv=None):
    ap = argparse.ArgumentParser()
    for name in ("--video", "--weights", "--out"):
        ap.add_argument(name, required=True)
    args = ap.parse_args(argv)
    print(f"{enhance(args.video, args.weights, args.out)}프레임: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
