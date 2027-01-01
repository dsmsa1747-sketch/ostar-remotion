"""상품정보 -> 대본 요청문, 그리고 받은 대본 검사와 검수표.

python -m aishowhost.script prompt --product product.json
python -m aishowhost.script check --product product.json --script script.json --review 검수표.md
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROLES = ("hook", "feature", "offer", "close")
HOOK_MAX = 25
LENGTH = {"s30": (110, 175), "s60": (270, 400)}
BANNED = {
    "최상급": r"최고|최저가|최강|1\s*위|유일|완벽|가장\s",
    "효능 단정": r"치료|예방|완치|개선됩니다|효과가\s*있",
    "긴급성 조장": r"오늘만|마감\s*임박|지금\s*아니면|놓치면|품절\s*임박",
}
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text):
    return {n.replace(",", "").rstrip(".") for n in NUMBER.findall(text)}


def char_count(lines):
    return sum(len(re.sub(r"\s", "", line["text"])) for line in lines)


def build_prompt(product):
    facts = "\n".join(f"{f['id']} {f['text']}" for f in product["facts"])
    return f"""아래 사실만으로 30초(공백 제외 140자 안팎)와 60초(공백 제외 300자 안팎) 상품 소개 대본을 써라.
[사실]
{facts}
[구조] hook 1줄({HOOK_MAX}자 이내, 숫자·결과·반전, 인사와 브랜드 소개 금지) -> feature 3줄 이상 -> offer 1줄 -> close 1줄
[금지] 사실에 없는 수치·효능, 최상급 표현, 긴급성 조장
[말투] 쇼호스트처럼 자연스러운 존댓말, 짧은 문장
[출력] JSON만: {{"s30":[{{"role":"hook","text":"...","facts":["F2"]}}],"s60":[...]}}"""


def check_line(i, line, facts):
    problems = []
    if line.get("role") not in ROLES:
        problems.append(f"{i}줄: 알 수 없는 role {line.get('role')}")
    refs = line.get("facts") or []
    unknown = [r for r in refs if r not in facts]
    if unknown or not refs:
        problems.append(f"{i}줄: 사실 근거가 없거나 잘못됨 {unknown}")
    allowed = set().union(*(numbers(facts[r]) for r in refs if r in facts))
    extra = numbers(line["text"]) - allowed
    if extra:
        problems.append(f"{i}줄: 근거 없는 숫자 {sorted(extra)}")
    problems += [f"{i}줄: {k} 표현" for k, p in BANNED.items() if re.search(p, line["text"])]
    return problems


def check(lines, product, kind):
    """문제 목록을 돌려준다. 비어 있으면 통과."""
    facts = {f["id"]: f["text"] for f in product["facts"]}
    problems = [p for i, line in enumerate(lines, 1) for p in check_line(i, line, facts)]
    roles = [line.get("role") for line in lines]
    order = [ROLES.index(r) for r in roles if r in ROLES]
    if order != sorted(order) or roles.count("feature") < 3 or not set(ROLES) <= set(roles):
        problems.append("구조: hook -> feature 3개 이상 -> offer -> close 순서가 아님")
    if lines and len(lines[0]["text"]) > HOOK_MAX:
        problems.append(f"첫 줄이 {HOOK_MAX}자를 넘음")
    low, high = LENGTH[kind]
    if not low <= char_count(lines) <= high:
        problems.append(f"길이 {char_count(lines)}자 (기준 {low}~{high})")
    return problems


def review_table(script, product):
    facts = {f["id"]: f for f in product["facts"]}
    out = [f"# 검수표: {product['name']}", ""]
    for kind, lines in script.items():
        problems = check(lines, product, kind)
        out += [f"## {kind} ({char_count(lines)}자)", "",
                "자동 검사: " + ("통과" if not problems else " / ".join(problems)), "",
                "| 줄 | 역할 | 대본 | 사실 근거 | 출처 | 사람 확인 |", "|---|---|---|---|---|---|"]
        for i, line in enumerate(lines, 1):
            refs = [facts[r] for r in line["facts"] if r in facts]
            basis = "<br>".join(f"{f['id']} {f['text']}" for f in refs)
            source = "<br>".join(dict.fromkeys(f.get("source", "") for f in refs))
            out.append(f"| {i} | {line['role']} | {line['text']} | {basis} | {source} | ☐ |")
        out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("prompt", "check"))
    ap.add_argument("--product", required=True)
    ap.add_argument("--script")
    ap.add_argument("--review")
    args = ap.parse_args(argv)
    product = json.loads(Path(args.product).read_text(encoding="utf-8"))
    if args.cmd == "prompt":
        print(build_prompt(product))
        return 0
    if not args.script:
        ap.error("check에는 --script가 필요합니다")
    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    if args.review:
        Path(args.review).write_text(review_table(script, product), encoding="utf-8")
    problems = {k: check(v, product, k) for k, v in script.items()}
    for kind, items in problems.items():
        print(kind, "통과" if not items else "\n  ".join(["불합격", *items]))
    return 1 if any(problems.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
