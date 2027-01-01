import datetime as dt
import json
import socket
from pathlib import Path

import pytest
from PIL import Image

from aishowhost import compose, fetch, script, tts
from aishowhost.kaggle import run

EX = Path(__file__).parents[1] / "examples"
PRODUCT = json.loads((EX / "product.json").read_text(encoding="utf-8"))
SCRIPT = json.loads((EX / "script.json").read_text(encoding="utf-8"))
PAGE = """<html><head><title>몰</title><meta property="og:title" content="테스트 스피커"></head><body>
<h3>테스트 스피커</h3><span>39,600</span> <b>29,000</b> <i>27</i>%
<select name="option1"><option value="">선택</option><option value="1">블랙</option></select>
<img src="/shopimages/a.jpg"><p>배송비가 청구되지 않습니다</p></body></html>"""


def resolver(ip):
    return lambda host, port: [(0, 0, 0, "", (ip, 0))]


def test_parse_makeshop_page():
    data = fetch.parse(PAGE, "https://shop.example/x")
    assert (data["price"], data["list_price"], data["discount_pct"]) == (29000, 39600, 27)
    assert data["free_shipping"] and data["options"] == ["블랙"]
    assert data["images"] == ["https://shop.example/shopimages/a.jpg"]
    assert data["facts"][1]["text"] == "판매가 29,000원"


def test_parse_json_ld():
    ld = {"@type": "Product", "name": "컵", "image": "a.jpg", "offers": {"price": "12000.00"}}
    page = f'<script type="application/ld+json">{json.dumps(ld)}</script>'
    assert fetch.parse(page, "https://e.com/p")["price"] == 12000


def test_page_without_price_needs_manual():
    with pytest.raises(fetch.ManualInputRequired):
        fetch.parse("<title>컵</title>", "https://e.com")


def test_url_guard(monkeypatch):
    with pytest.raises(fetch.ManualInputRequired):
        fetch.check_url("https://www.coupang.com/vp/1", resolver("8.8.8.8"))
    for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254"):
        with pytest.raises(ValueError):
            fetch.check_url("https://evil.example", resolver(ip))
    with pytest.raises(ValueError):
        fetch.check_url("file:///etc/passwd")

    def no_dns(host, port):
        raise socket.gaierror
    monkeypatch.setattr(fetch.urllib.request, "getproxies", lambda: {})
    with pytest.raises(socket.gaierror):
        fetch.check_url("https://shop.example", no_dns)


def test_manual_validation(tmp_path):
    bad = tmp_path / "p.json"
    bad.write_text(json.dumps({"name": "a", "price": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="facts"):
        fetch.load_manual(bad)
    assert fetch.load_manual(EX / "product.json")["price"] == 29000


@pytest.mark.parametrize("kind", ["s30", "s60"])
def test_example_scripts_pass(kind):
    assert script.check(SCRIPT[kind], PRODUCT, kind) == []


@pytest.mark.parametrize("text,expected", [
    ("출력은 50W예요.", "근거 없는 숫자"), ("국내 최고 스피커예요.", "최상급"),
    ("오늘만 이 가격이에요.", "긴급성"), ("통증 예방에 좋아요.", "효능"),
])
def test_bad_lines_rejected(text, expected):
    lines = [{**line, "text": text} if i == 1 else line for i, line in enumerate(SCRIPT["s30"])]
    assert any(expected in p for p in script.check(lines, PRODUCT, "s30"))


def test_line_without_fact_rejected():
    lines = [{**SCRIPT["s30"][0], "facts": []}, *SCRIPT["s30"][1:]]
    assert any("근거" in p for p in script.check(lines, PRODUCT, "s30"))


def test_spoken_and_timeline():
    assert tts.spoken("5W, 328g, 7~8시간, 27%") == "5와트, 328그램, 7에서 8시간, 27퍼센트"
    tl = tts.build_timeline([{"text": "a"}, {"text": "b"}], [1.0, 2.0], gap=0.5)
    assert [(x["start"], x["end"]) for x in tl] == [(0, 1.0), (1.5, 3.5)]


def test_zoom_is_eased_not_linear():
    assert compose.ease(0) == 0 and compose.ease(1) == 1 and compose.ease(0.5) == 0.5
    assert compose.ease(0.1) < 0.1 and compose.ease(0.9) > 0.9


def test_render_makes_vertical_video(tmp_path):
    import subprocess
    Image.new("RGB", (300, 200), "red").save(tmp_path / "a.jpg")
    job = {"product_no": "OS-1", "product_name": "컵", "price": 1, "list_price": 2, "accent": "#1565C0",
           "price_color": "#C62828", "bg": "#fff",
           "shots": {"s30": [{"image": "a.jpg", "zoom": [1, 1.1]}] * 2}}
    timeline = [{"role": "hook", "text": "하나", "start": 0, "end": .3},
                {"role": "offer", "text": "둘", "start": .4, "end": .6}]
    voice, out = tmp_path / "v.wav", tmp_path / "o.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "0.6", voice], check=True)
    compose.render(job, timeline, voice, out, "s30", tmp_path)
    info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                           "-of", "csv=p=0", out], capture_output=True, text=True, check=True).stdout
    assert "1080,1920" in info and "audio" in info
    with pytest.raises(ValueError):
        compose.render(job, timeline[:1], voice, out, "s30", tmp_path)


def test_kaggle_metadata_is_private():
    meta = run.kernel_metadata("u")
    assert meta["is_private"] is True and meta["enable_gpu"] is True


def test_quota_resets_on_saturday(tmp_path):
    path, utc = tmp_path / "usage.csv", dt.timezone.utc
    run.record_usage(path, 10, dt.datetime(2026, 12, 25, 23, tzinfo=utc))
    run.record_usage(path, 3, dt.datetime(2026, 12, 26, 1, tzinfo=utc))
    assert run.used_hours(path, dt.datetime(2026, 12, 30, tzinfo=utc)) == 3
    run.check_quota(3, 0)
    with pytest.raises(SystemExit):
        run.check_quota(3, 22)


def test_user_comes_from_kaggle_config(monkeypatch):
    monkeypatch.setattr(run, "kaggle", lambda *a: "- path: None\n- username: tester\n- proxy: None\n")
    assert run.current_user() == "tester"
    monkeypatch.setattr(run, "kaggle", lambda *a: "- username: None\n")
    with pytest.raises(SystemExit):
        run.current_user()


def test_lead_keeps_model_on_every_line(tmp_path):
    from aishowhost import lead

    Image.new("RGB", (200, 300), "red").save(tmp_path / "p.png")
    job = {"product_no": "OS-00", "product_name": "시험", "accent": "#000000", "bg": "#FFFFFF"}
    line = {"role": "feature", "text": "시험입니다.", "image": "p.png", "fit": "contain"}
    timeline = [{**line, "view": v, "start": i * 0.1, "end": i * 0.1 + 0.1} for i, v in enumerate(lead.VIEWS)]
    host = iter(lambda: Image.new("RGB", (lead.HOST_W, lead.HOST_H), "blue"), None)
    made = list(lead.frames(timeline, job, tmp_path, host, 0.2))
    assert len(made) == 6
    for frame, view in ((made[0], "split"), (made[-1], "model")):
        x, y, w, h = lead.VIEWS[view]["host"]
        assert frame.getpixel((x + w // 2, y + h // 2)) == (0, 0, 255)
    assert made[0].getpixel((540, 500)) == (255, 0, 0)


def test_lead_rejects_unknown_view(tmp_path):
    from aishowhost import lead

    with pytest.raises(ValueError, match="view"):
        lead.render({}, [{"view": "x", "end": 1}], "v", "h", "o", tmp_path)
