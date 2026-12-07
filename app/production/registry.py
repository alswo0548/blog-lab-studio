"""카테고리 → 스펙 버전·렌더러 등록표.

- `SPECS[cid]` 의 첫 버전이 새 작업 기본값. 작업은 생성 때 `spec_id`(예: restaurant@1.3)를 고정하므로
  나중에 새 버전을 추가해도 기존 작업 렌더 결과는 바뀌지 않는다(과거 버전 폴더는 지우지 않는다).
- 렌더 결과는 Rendered(html, text). text 는 참조 renderer 가 TXT 를 함께 내는 카테고리(07~10)만 채운다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from .kit import SPECS as SPEC_ROOT, CardKit, Kit, SpecError

QUESTIONS = Path(__file__).resolve().parent / "questions"
from .renderers import climbing, daily, food, notes, product, reuse, stay, travel


@dataclass(frozen=True)
class Rendered:
    html: str
    text: str | None = None


@dataclass(frozen=True)
class Spec:
    category: str
    version: str
    label: str
    kit_cls: type
    _render: Callable
    _validate: Callable
    # 카테고리 공통 구조 정보(가져오기·원고 변환용)
    family: str

    @property
    def spec_id(self) -> str:
        return f"{self.category}@{self.version}"

    @property
    def dir(self) -> Path:
        return SPEC_ROOT / self.category / self.version

    def kit(self) -> Kit:
        return _kit(self.kit_cls, str(self.dir))

    def validate(self, d: dict) -> None:
        self._validate(d)

    def render(self, d: dict) -> Rendered:
        out = self._render(d, self.kit())
        if isinstance(out, tuple):
            return Rendered(out[0], out[1])
        return Rendered(out)

    def read(self, rel: str) -> str:
        p = (self.dir / rel).resolve()
        if self.dir.resolve() not in p.parents:
            raise SpecError("스펙 폴더 밖 파일은 읽지 않습니다.")
        return p.read_text(encoding="utf-8")

    def manifest(self) -> dict:
        return json.loads(self.read("manifest.json"))

    def questions(self) -> dict | None:
        """이 스펙의 질문지 스키마(tools/build_spec_questions.py 가 새 XLSX 로 만든 것). 없으면 None(기존 질문지 사용)."""
        p = QUESTIONS / f"{self.spec_id}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


@lru_cache(maxsize=None)
def _kit(cls: type, d: str) -> Kit:
    return cls(Path(d))


def _travel(cat):
    return (lambda d, k: travel.render(d, k, cat)), (lambda d: travel.validate(d, cat))


_DOM_R, _DOM_V = _travel("domestic")
_OVS_R, _OVS_V = _travel("overseas")


def _notes_validate(cat: str):
    def v(d):
        from .kit import check
        check(d.get("category") == cat, f"category 값이 {cat} 여야 합니다.")
        notes.validate(d)
    return v


def _notes_render(cat: str):
    def r(d, k):
        _notes_validate(cat)(d)
        return notes.render(d, k)
    return r


SPECS: dict[str, list[Spec]] = {
    "restaurant": [Spec("restaurant", "1.3", "맛집 v1.3", Kit, food.render, food.validate, "experience")],
    "domestic_travel": [Spec("domestic_travel", "1.1", "국내여행 v1.1", Kit, _DOM_R, _DOM_V, "travel")],
    "overseas_travel": [Spec("overseas_travel", "1.1", "해외여행 v1.1", Kit, _OVS_R, _OVS_V, "travel")],
    "climbing": [Spec("climbing", "1.0", "클라이밍 v1.0", Kit, climbing.render, climbing.validate, "climbing")],
    "stay_review": [Spec("stay_review", "1.0", "숙소 v1.0", CardKit, stay.render, stay.validate, "card")],
    "product_review": [Spec("product_review", "1.0", "제품 v1.0", CardKit, product.render, product.validate, "product")],
    "daily": [Spec("daily", "1.0", "일상 v1.0", CardKit, daily.render, daily.validate, "daily")],
    "ai_study": [Spec("ai_study", "1.0", "AI·개발 공부일지 v1.0", Kit, _notes_render("08"), _notes_validate("08"), "notes")],
    "ai_info": [Spec("ai_info", "1.0", "AI 관련정보(주간 뉴스) v1.0", Kit, _notes_render("09"), _notes_validate("09"), "notes")],
    "dev_log": [Spec("dev_log", "1.0", "프로젝트 개발기록 v1.0", Kit, _notes_render("10"), _notes_validate("10"), "notes")],
    "reuse": [Spec("reuse", "1.0", "재사용 콘텐츠 v1.0", Kit, reuse.render, reuse.validate, "reuse")],
}


def current(category: str) -> Spec | None:
    xs = SPECS.get(category)
    return xs[0] if xs else None


def get(spec_id: str) -> Spec:
    cid, _, ver = (spec_id or "").partition("@")
    for s in SPECS.get(cid, []):
        if s.version == ver:
            return s
    raise SpecError(f"제작 기준을 찾을 수 없습니다: {spec_id}")


def all_specs() -> list[Spec]:
    return [s for xs in SPECS.values() for s in xs]


# 제작 기준 원고(manuscript.py 출력)에 맞춘 원고 검수 규칙 덮어쓰기. 기존 카테고리 규칙은 그대로 두고 이 키만 바꾼다.
_ONELINER = {"experience": "🍽️ 아래의 한줄평", "travel": "🌍 아래의 한줄평", "climbing": "🧗 아래의 한줄평", "card": "🏠 아래의 한줄평",
             "product": "아래의 한줄평", "daily": "아래의 한줄평", "notes": "아래의 한줄평", "reuse": "아래의 한줄평"}
_BRACKET = {"experience", "travel", "climbing", "card", "product"}


def review_overrides(spec: Spec) -> dict:
    notes = spec.family == "notes"
    return {
        "title_bracket": spec.family in _BRACKET,
        "greeting_lines": 2,
        "greeting_keyword": "아래입니다",
        "greeting_paragraph": True,
        "intro_tags": 5 if notes and spec.category != "ai_info" else None,
        "lead_photo": not notes,
        "thumb_slot": "top" if notes else "any",
        "corner_order": "pick_first" if notes else "oneliner_first",
        "require_pick": spec.category != "ai_info",
        "pick_heading": "🎧 오늘의 아래 PICK",
        "oneliner_heading": _ONELINER[spec.family],
        "bottom_tags_last": True,
        "body_checks": False,
        "require_bold": False,
        "max_line_chars": None,
    }
