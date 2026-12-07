"""v0.9.1 P2 본문 서식 회귀 검사 — 모든 제작 기준(스펙)의 예시 원고를 실제 렌더러로 그려 복사용 본문을 확인한다.

- 글꼴 나눔고딕(영문 이름 Nanum Gothic 포함), 본문 13px·소제목 16px, 본문 문단 행간 180%
- 강조는 반 크림 형광펜(linear-gradient(transparent 50%, #EEE5D8 50%)), 사진 다음 이야기 묶음마다 강조 1회 이하
- ‘한줄평’·추천곡 PICK 제목 바로 위·아래에 구분선(hr) 없음
실제 네이버 에디터 A 붙여넣기 결과는 사용자 계정이 필요해 여기서 확인하지 않는다(실사용 미검증 항목).
"""
from __future__ import annotations

import glob
import json
import re

import pytest

from app.production import registry

HALF_CREAM = "linear-gradient(transparent 50%, #EEE5D8 50%)"
FONT_OK = ("'나눔고딕'", "'Nanum Gothic'")
_EL = re.compile(r"<(hr|p|img|table|div)\b[^>]*>(?:(?!<(?:hr|p|img|table|div)\b).)*", re.S)


def _examples():
    out = []
    for path in sorted(glob.glob("app/production/specs/*/*/03_data/*.json")):
        parts = path.replace("\\", "/").split("/")
        sid = f"{parts[-4]}@{parts[-3]}"
        out.append((sid, path))
    return out


def _render(sid, path):
    sp = registry.get(sid)
    try:
        d = json.loads(open(path, encoding="utf-8").read())
        return sp.render(d).html
    except Exception:  # noqa: BLE001 — 렌더 대상이 아닌 보조 JSON(질문지·체크리스트 등)
        return None


CASES = [(s, p) for s, p in _examples() if _render(s, p)]


def _body(html: str) -> str:
    return re.sub(r"<style\b.*?</style>", "", html, flags=re.S)


@pytest.mark.parametrize("sid,path", CASES, ids=[f"{s}:{p.replace(chr(92), '/').split('/')[-1]}" for s, p in CASES])
def test_body_typography_and_highlight(sid, path):
    html = _body(_render(sid, path))
    content_p = [p for p in re.findall(r"<p\b[^>]*>", html) if "data-font-size" in p]
    assert content_p, "본문 문단이 없습니다"
    assert all("line-height:180%" in p for p in content_p), "본문 문단 행간은 180%"
    fams = set(re.findall(r"font-family:([^;\"]+)", html))
    assert fams and all(f.startswith(FONT_OK) for f in fams), fams
    assert 'data-font-size="13"' in html and "font-size:13px" in html, "본문 13px"
    assert 'data-font-size="16"' in html and "font-size:16px" in html, "소제목 16px"
    hl = re.findall(r"<span data-highlight[^>]*>", html)
    assert hl and all(HALF_CREAM in h for h in hl), "강조는 반 크림 형광펜"
    for seg in re.split(r"<img\b|data-font-size=\"16\"", html):
        assert seg.count("data-highlight") <= 1, "이야기 묶음마다 강조는 한 번"


@pytest.mark.parametrize("sid,path", CASES, ids=[f"{s}:{p.replace(chr(92), '/').split('/')[-1]}" for s, p in CASES])
def test_no_divider_around_oneliner_and_pick(sid, path):
    html = _body(_render(sid, path))
    seq = [(m.group(1), m.group(0)) for m in _EL.finditer(html)]
    found = 0
    for i, (tag, txt) in enumerate(seq):
        text = re.sub(r"<[^>]+>", "", txt)
        if tag == "p" and ("한줄평" in text or re.search(r"\bPICK\b", text)):
            assert not (i > 0 and seq[i - 1][0] == "hr"), f"‘{text[:20]}’ 바로 위 구분선"
            assert not (i + 1 < len(seq) and seq[i + 1][0] == "hr"), f"‘{text[:20]}’ 바로 아래 구분선"
            found += 1
    if sid.split("@")[0] not in ("ai_info", "ai_study", "dev_log"):  # 한줄평·PICK 이 있는 글은 실제로 검사했는지
        assert found >= 1, "한줄평·PICK 제목을 찾지 못했습니다(검사가 비어 있음)"


def test_cases_cover_all_specs():
    assert {s.split("@")[0] for s, _ in CASES} >= {"restaurant", "domestic_travel", "overseas_travel", "climbing", "stay_review",
                                                   "product_review", "daily", "ai_info", "ai_study", "dev_log", "reuse"}
