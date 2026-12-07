"""v1.0.1 보완: 파일 이름의 사용 표시(‘사용금지’·‘쇼츠’)와 사용자 용도 확인 — 블로그·여행 쇼츠 공통 기준.

사용자 기준(2026-12-06):
- 쇼츠·숏츠와 ‘사용금지’가 함께 표시된 파일 → 블로그 사용 금지, 쇼츠 전용 자료(shorts_only)
- ‘사용금지’만 표시된 파일 → 콘텐츠 제작에서 제외(banned)
- 용도가 불명확한 파일(쇼츠 표시만 있거나 ‘금지·미사용·보류’ 같은 표시가 ‘사용금지’ 꼴이 아닌 것) → 사용자 확인(unclear)
  — 사용자가 정하기 전에는 블로그·쇼츠 어디에도 자동으로 쓰지 않는다.
- 쇼츠 전용 자료도 장소 연결·인물 노출 기준은 그대로 지켜야 한다(여행 쇼츠 쪽 검사 — 이 모듈은 용도만 정한다).

사용자 확인은 작업 결과 폴더의 `자료_사용확인.json`(파일 이름+크기 기준)에만 남긴다. 원본 파일·파일 이름은 바꾸지 않는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

BAN = re.compile(r"사용\s*금지")
SHORTS = re.compile(r"(쇼츠|숏츠|숏폼|릴스|(?<![a-z])(?:shorts?|reels?)(?![a-z]))", re.IGNORECASE)
# ‘사용금지’ 꼴은 아니지만 사용 여부를 표시한 것으로 보이는 말 — 뜻을 단정하지 않고 사용자에게 묻는다
VAGUE = re.compile(r"(금지|미사용|사용\s*안\s*함|사용\s*x(?![a-z])|보류|비공개)", re.IGNORECASE)
# 앱 GIF 변환기가 붙이는 꼬리(원본 이름_0.0-3.0s_480px_12fps) — 표시는 원본 이름 기준으로 본다
GIF_TAIL = re.compile(r"_\d+(?:\.\d+)?-\d+(?:\.\d+)?s_\d+px_\d+fps$", re.IGNORECASE)

RULES = ("", "shorts_only", "banned", "unclear")
LABEL = {"shorts_only": "쇼츠 전용(파일 이름: 사용금지+쇼츠) — 블로그 사용 금지",
         "banned": "사용 금지(파일 이름: 사용금지) — 콘텐츠 제작 제외",
         "unclear": "용도 확인 필요(파일 이름 표시가 불명확) — 확인 전에는 쓰지 않음"}
# 사용자가 고를 수 있는 용도
CHOICES = {"all": "블로그·쇼츠 모두 사용", "shorts_only": "쇼츠 전용(블로그 사용 금지)", "banned": "사용하지 않음"}
FILE_NAME = "자료_사용확인.json"


def rule(name: str) -> str:
    """파일 이름만 보고 정한 용도: '' (표시 없음) · shorts_only · banned · unclear."""
    stem = GIF_TAIL.sub("", Path(str(name)).stem)
    if BAN.search(stem):
        return "shorts_only" if SHORTS.search(stem) else "banned"
    if SHORTS.search(stem) or VAGUE.search(stem):
        return "unclear"
    return ""


def key(name: str, size) -> str:
    return f"{str(name).lower()}|{size if size not in (None, '') else ''}"


def _file(job_id: int) -> Path:
    """작업 결과 폴더(정리 대상 아님)의 확인 기록 — 읽을 때는 폴더를 만들지 않는다."""
    from .config import results_root
    from .media import job_uid
    return results_root() / job_uid(job_id) / FILE_NAME


def load(job_id: int) -> dict:
    try:
        d = json.loads(_file(job_id).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def decide(job_id: int, name: str, size, use: str) -> dict:
    """사용자 용도 확인 기록(같은 파일의 이전 기록은 대체). use='' 이면 기록을 지우고 파일 이름 기준으로 되돌린다."""
    from . import db
    if use and use not in CHOICES:
        raise ValueError("알 수 없는 용도입니다.")
    f = _file(job_id)
    d = load(job_id)
    k = key(name, size)
    rec = None
    if use:
        rec = {"name": str(name), "use": use, "rule": rule(name), "by": "user", "at": db.now()}
        d[k] = rec
    else:
        d.pop(k, None)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
    return {"key": k, "record": rec, "rule": rule(name), "effective": effective(name, size, d)}


def effective(name: str, size, decisions: dict | None) -> str:
    """사용자 확인이 있으면 그것, 없으면 파일 이름 기준. 결과: '' · shorts_only · banned · unclear."""
    c = (decisions or {}).get(key(name, size))
    if c and c.get("use") in CHOICES:
        return "" if c["use"] == "all" else c["use"]
    return rule(name)


def blog_blocked(use: str) -> bool:
    """블로그(원고·사진 목록)에 넣지 않는 용도."""
    return use in ("shorts_only", "banned", "unclear")


def shorts_blocked(use: str) -> bool:
    """쇼츠에 넣지 않는 용도(쇼츠 전용은 쓸 수 있음 — 장소·인물 기준은 별도)."""
    return use in ("banned", "unclear")


def blocked_for(use: str, purpose: str) -> bool:
    """v1.0.2(FIX-02): 제작 경로별 차단 — purpose='shorts'(맛집·여행 쇼츠)는 쇼츠 기준, 그 밖(블로그·인스타툰·스레드·파생 추천·재사용)은
    블로그 기준(쇼츠 전용은 쇼츠 제작에서만)."""
    return shorts_blocked(use) if purpose == "shorts" else blog_blocked(use)


def filter_rows(job_id: int, rows: list, purpose: str, name_key: str = "original_name", size_key: str = "size") -> list:
    """media 표 행 목록에서 이 제작 경로에 쓰지 않는 자료를 뺀다(사용자 용도 확인 우선, 없으면 파일 이름 기준). 원본·DB는 그대로."""
    dec = load(job_id) if job_id else {}
    return [r for r in rows if not blocked_for(effective(r[name_key], r[size_key] if size_key in r.keys() else None, dec), purpose)]


def describe(name: str, size, decisions: dict | None) -> dict:
    """화면 표시용: 파일 이름 기준·사용자 확인·실제 적용 용도."""
    c = (decisions or {}).get(key(name, size))
    eff = effective(name, size, decisions)
    return {"rule": rule(name), "decided": (c or {}).get("use") or "", "effective": eff,
            "label": LABEL.get(eff, ""), "needs_user": eff == "unclear"}
