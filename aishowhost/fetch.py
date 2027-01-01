"""상품 URL -> 상품정보 JSON. 차단 사이트는 뚫지 않고 수동 입력 JSON을 쓴다.

python -m aishowhost.fetch --url https://... --out product.json
python -m aishowhost.fetch --manual product.json --out product.json
"""
import argparse
import html
import ipaddress
import json
import re
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup

MAX_BYTES = 5_000_000
TIMEOUT_SEC = 25
MANUAL_ONLY = ("coupang.com", "naver.com", "11st.co.kr", "gmarket.co.kr", "auction.co.kr")
REQUIRED = ("name", "price", "facts")


class ManualInputRequired(Exception):
    """자동 수집하지 않는 사이트이거나 값을 읽지 못해 사람이 JSON을 줘야 하는 경우."""


def check_url(url, resolve=socket.getaddrinfo):
    """공개 http(s) 주소만 허용한다. 내부망 주소로의 요청을 막는다."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("http(s) 상품 주소만 쓸 수 있습니다")
    if any(host == d or host.endswith("." + d) for d in MANUAL_ONLY):
        raise ManualInputRequired(f"{host}: 자동 수집을 하지 않는 사이트입니다. --manual을 쓰세요")
    if any(not ipaddress.ip_address(a).is_global for a in _addresses(host, resolve)):
        raise ValueError("내부망 주소는 쓸 수 없습니다")
    return url


def _addresses(host, resolve):
    try:
        return [info[4][0] for info in resolve(host, None)]
    except socket.gaierror:
        # 프록시만 이름을 풀 수 있는 환경(클라우드 세션)에서는 프록시의 허용 목록이 막아 준다.
        if urllib.request.getproxies().get("https") and "." in host and not host.endswith((".local", ".internal")):
            return []
        raise


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url):
    check_url(url)
    opener = urllib.request.build_opener(_CheckedRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(req, timeout=TIMEOUT_SEC) as res:
        body = res.read(MAX_BYTES + 1)
        charset = res.headers.get_content_charset()
    if len(body) > MAX_BYTES:
        raise ValueError("페이지가 너무 큽니다")
    return decode(body, charset)


def decode(body, charset=None):
    for enc in (charset, "utf-8", "cp949"):
        try:
            return body.decode(enc)
        except (UnicodeDecodeError, LookupError, TypeError):
            continue
    return body.decode("utf-8", "replace")


def _to_price(value):
    digits = re.sub(r"[^\d]", "", str(value or "").split(".")[0])
    return int(digits) if digits else None


def _json_ld_product(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "Product":
                return item
    return {}


def _meta(soup, *names):
    for name in names:
        tag = soup.find("meta", property=name) or soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"):
            return html.unescape(tag["content"]).strip()
    return None


def _makeshop_prices(text, name):
    """메이크샵(오스타마켓) 본문의 '상품명 정가 판매가 할인%' 묶음."""
    m = re.search(re.escape(name) + r"\s+([\d,]+)\s+([\d,]+)\s+(\d+)\s*%", text)
    if not m:
        return {}
    return {"list_price": _to_price(m[1]), "price": _to_price(m[2]), "discount_pct": int(m[3])}


def _images(soup, base, ld):
    ld_images = ld.get("image") or []
    found = [ld_images] if isinstance(ld_images, str) else [i for i in ld_images if isinstance(i, str)]
    og = _meta(soup, "og:image")
    if og:
        found.append(og)
    found += [t.get("src") for t in soup.find_all("img") if "shopimages" in (t.get("src") or "")]
    return list(dict.fromkeys(urllib.parse.urljoin(base, u) for u in found))[:30]


def parse(page, url):
    soup = BeautifulSoup(page, "html.parser")
    ld = _json_ld_product(soup)
    offers = ld.get("offers") or {}
    offer = offers[0] if isinstance(offers, list) and offers else offers
    offer = offer if isinstance(offer, dict) else {}
    name = ld.get("name") or _meta(soup, "og:title") or (soup.title.string if soup.title else None)
    options = [
        o.get_text(" ", strip=True)
        for o in soup.select("select[name*=option] option, select[id*=option] option")
        if o.get("value")
    ]
    images = _images(soup, url, ld)
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    price = _to_price(offer.get("price") or _meta(soup, "product:price:amount", "og:price:amount"))
    data = {
        "url": url, "name": (name or "").strip(), "price": price, "list_price": None,
        "discount_pct": None, "options": options, "images": images,
        "description": ld.get("description") or _meta(soup, "og:description") or "",
        "free_shipping": "배송비가 청구되지 않습니다" in text or "무료배송" in text,
    }
    found = _makeshop_prices(text, data["name"]) if data["name"] else {}
    data = {**data, **found}
    if not data["name"] or not data["price"]:
        raise ManualInputRequired("상품명이나 가격을 읽지 못했습니다. --manual을 쓰세요")
    return {**data, "facts": build_facts(data)}


def build_facts(data):
    """대본이 인용할 번호 붙은 사실 목록. 대본의 모든 숫자는 여기에 있어야 한다."""
    lines = [f"상품명: {data['name']}", f"판매가 {data['price']:,}원"]
    if data.get("list_price"):
        lines.append(f"정가 {data['list_price']:,}원, {data['discount_pct']}% 할인")
    if data.get("free_shipping"):
        lines.append("무료배송")
    if data.get("options"):
        lines.append("옵션: " + ", ".join(data["options"][:10]))
    if data.get("description"):
        lines.append("상세 설명: " + data["description"][:300])
    return [{"id": f"F{i}", "text": t, "source": data["url"]} for i, t in enumerate(lines, 1)]


def load_manual(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED if not data.get(k)]
    if missing:
        raise ValueError(f"수동 입력에 빠진 항목: {', '.join(missing)}")
    if not isinstance(data["price"], int) or data["price"] <= 0:
        raise ValueError("price는 0보다 큰 정수여야 합니다")
    ids = [f.get("id") for f in data["facts"]]
    if len(set(ids)) != len(ids) or not all(f.get("id") and f.get("text") for f in data["facts"]):
        raise ValueError("facts는 겹치지 않는 id와 text가 있어야 합니다")
    return data


def main(argv=None):
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--url")
    src.add_argument("--manual")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    try:
        data = load_manual(args.manual) if args.manual else parse(download(args.url), args.url)
    except (ManualInputRequired, ValueError, OSError) as e:
        print(f"실패: {e}", file=sys.stderr)
        return 2
    Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {args.out} ({data['name']}, {data['price']:,}원)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
