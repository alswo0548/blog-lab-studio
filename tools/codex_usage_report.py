"""Codex 실행 사용량 요약(읽기 전용) — v0.9.4 사용량 절감 효과를 다음 실제 제작에서 같은 방법으로 비교하기 위한 도구.

사용법(작업 폴더의 회차 `_codex/events.jsonl` 을 읽기만 함 — 파일을 바꾸거나 AI 를 호출하지 않음, 비용 0):
    .venv\\Scripts\\python.exe tools\\codex_usage_report.py <events.jsonl 또는 회차 폴더> [...] [--json]

출력: 입력·캐시·캐시 아닌 입력·출력·추론 토큰, 명령 수, 큰 출력(1만 자 이상)·base64 같은 출력, 구조화 원고 JSON 쓰기 횟수,
생성 이미지 복사 횟수, 같은 자료 묶음(외부AI_전체프롬프트) 읽기 여부. 기준값(v0.9.3 남해 2박 3일 1·2편)은 docs/v0.9.4/01_사용량_측정_기록.md.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BIG = 10_000
B64 = re.compile(r"[A-Za-z0-9+/]{400,}={0,2}")
WRITE = re.compile(r"WriteAllText|Set-Content|Out-File|write_text|json\.dump|>\s*['\"]?결과", re.I)


def find_events(arg: str) -> Path:
    p = Path(arg)
    if p.is_dir():
        for c in (p / "_codex" / "events.jsonl", p / "events.jsonl"):
            if c.is_file():
                return c
        raise SystemExit(f"events.jsonl 을 찾지 못했습니다: {p}")
    return p


def summarize(path: Path) -> dict:
    usage, cmds, big, b64, json_writes, img_copies, bundle_reads, items = None, 0, [], 0, 0, 0, 0, {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "turn.completed" and isinstance(e.get("usage"), dict):
            u = e["usage"]
            usage = {k: (usage or {}).get(k, 0) + v for k, v in u.items() if isinstance(v, (int, float))}
        it = e.get("item") or {}
        if e.get("type") != "item.completed" or not it.get("type"):
            continue
        items[it["type"]] = items.get(it["type"], 0) + 1
        if it["type"] != "command_execution":
            continue
        cmds += 1
        cmd, out = str(it.get("command") or ""), str(it.get("aggregated_output") or "")
        if len(out) >= BIG:
            big.append(len(out))
        if B64.search(out):
            b64 += 1
        if "content_" in cmd and ".json" in cmd and WRITE.search(cmd):
            json_writes += 1
        if "generated_images" in cmd and "Copy-Item" in cmd:
            img_copies += 1
        if "외부AI_전체프롬프트" in cmd:
            bundle_reads += 1
    u = usage or {}
    return {"file": str(path), "input": u.get("input_tokens"), "cached": u.get("cached_input_tokens"),
            "uncached": (u.get("input_tokens") or 0) - (u.get("cached_input_tokens") or 0) if usage else None,
            "output": u.get("output_tokens"), "reasoning": u.get("reasoning_output_tokens"), "commands": cmds,
            "big_outputs": big, "base64_like_outputs": b64, "content_json_writes": json_writes,
            "generated_image_copies": img_copies, "bundle_reads": bundle_reads, "items": items}


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    if not args:
        print(__doc__)
        return 2
    rows = [summarize(find_events(a)) for a in args]
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    for r in rows:
        print(f"== {r['file']}")
        print(f"  입력 {r['input']:,} (캐시 {r['cached']:,} · 캐시 아님 {r['uncached']:,}) · 출력 {r['output']:,} · 추론 {r['reasoning']:,}"
              if r["input"] is not None else "  사용량 기록 없음(turn.completed 없음)")
        print(f"  명령 {r['commands']}회 · 1만 자 이상 출력 {len(r['big_outputs'])}개{(' ' + str(r['big_outputs'])) if r['big_outputs'] else ''}"
              f" · base64 같은 출력 {r['base64_like_outputs']}개")
        print(f"  구조화 원고 JSON 쓰기 {r['content_json_writes']}회 · 생성 이미지 복사 {r['generated_image_copies']}회 · 외부AI_전체프롬프트 읽기 {r['bundle_reads']}회")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
