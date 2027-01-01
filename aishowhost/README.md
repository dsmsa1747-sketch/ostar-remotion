# aishowhost: 상품 URL 하나로 세로 영상

공개·게시 기능은 없습니다. 파일을 만드는 데까지만 합니다.

| 단계 | 명령 | 도는 곳 |
|---|---|---|
| 1 상품정보 | `python -m aishowhost.fetch --url <주소> --out product.json` | CPU |
| 2 대본 요청문 | `python -m aishowhost.script prompt --product product.json` | CPU |
| 2 대본 검사 | `python -m aishowhost.script check --product product.json --script script.json --review 검수표.md` | CPU |
| 3 음성 | `python -m aishowhost.tts --script script.json --kind s30 --voice female --out work` | CPU |
| 4 쇼호스트 | `python -m aishowhost.kaggle.run push --voice os06=work/voice.wav` 다음 `wait --out work/kaggle` | Kaggle GPU |
| 5 합성 | `python -m aishowhost.compose --job job.json --timeline work/timeline.json --voice work/voice.wav --out out.mp4 [--avatar work/kaggle/os06.mp4]` | CPU |
| 4-2 얼굴 보정 | `python -m aishowhost.enhance --video talk.mp4 --weights GFPGANv1.4.pth --out host.mp4` (GFPGAN 설치 환경) | CPU |
| 5-2 모델이 설명하는 영상 | `python -m aishowhost.lead --job job.json --timeline timeline.json --voice voice.wav --host host.mp4 --out out.mp4` (타임라인 줄마다 `view`, `image` 지정) | CPU |

준비: `pip install -r aishowhost/requirements.txt`, ffmpeg, 한글 글꼴(우분투 `apt install fonts-nanum`, 윈도우는 맑은 고딕).

- 쿠팡·네이버 등은 자동 수집하지 않습니다. `examples/product.json` 형식으로 적어 `--manual`로 넣습니다.
- 2단계 대본은 LLM 답을 사람이 다듬어 `script.json`으로 저장합니다. 검사기가 근거 없는 숫자, 최상급, 효능 단정, 긴급성 문구를 잡지만 숫자가 없는 과장은 못 잡으니 검수표를 사람이 확인합니다.
- `job.json`의 `shots` 개수는 대본 줄 수와 같아야 합니다. 상품 이미지는 저장소에 넣지 않습니다.
- Kaggle 데이터셋과 노트북은 비공개입니다. 주 25시간을 넘을 것 같으면 실행을 거부합니다. 다른 작업이 쓴 시간은 `--other-hours`로 더합니다.
- `kaggle/kernel.py`는 아직 실제 GPU에서 돌려 보지 않았습니다.
- 첫 실행이 만든 `host.png`를 보관했다가 `--host-image`로 넣으면 다음 편도 같은 인물이 나옵니다.
