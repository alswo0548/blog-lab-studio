"""스펙 팩 공통 도구 — 승인 참조 렌더러(03_data/render.py)의 helper를 그대로 옮긴 것.

esc·fill·line·lines·heading·insert·keyword_count 는 참조 렌더러와 같은 결과를 내야 한다
(tests/test_v090_production.py 가 ZIP의 rendered_demo.html 과 바이트 비교).
"""
from __future__ import annotations

import html
import json
import re
from functools import cached_property
from pathlib import Path

SPECS = Path(__file__).resolve().parent / "specs"
VAR_RE = re.compile(r"\{\{(\w+)\}\}")


class SpecError(ValueError):
    """구조화 원고가 스펙 검수를 통과하지 못함(사용자에게 보여 줄 한국어 메시지)."""


def check(cond, msg: str) -> None:
    """참조 렌더러의 assert 대신(파이썬 -O 에서도 꺼지지 않도록)."""
    if not cond:
        raise SpecError(msg)


def require(d: dict, fields: list[tuple[str, str]]) -> None:
    """필수 칸이 비었으면 비어 있는 칸만 정확히 알린다(v0.9.4 — 여러 칸을 한 문장으로 묶어 원인을 가리지 않게)."""
    miss = [f"{label}({key})" for key, label in fields if not d.get(key)]
    check(not miss, "필수 항목이 비어 있습니다: " + ", ".join(miss) + ".")


# v0.9.4 원고·썸네일 상태 분리: 구조화 원고의 썸네일 파일 이름 칸은 ‘완성 썸네일을 결과 폴더에 저장했을 때만’ 채운다.
# 빈 문자열("")은 ‘썸네일 미확정’ — 원고는 따로 검수·가져오고, 썸네일은 썸네일 기록(앱 합성·후보 선택·직접 올리기)으로 확정한다.
# 칸이 없거나 문자열이 아니면 그대로 형식 오류. 최종 완료는 계속 썸네일 기록이 있어야 한다(review.py 필수 차단 ‘썸네일 없음’).
THUMB_PENDING = "썸네일 미확정 — 확정한 썸네일을 이 자리에 넣습니다"


def check_thumb_field(d: dict, key: str = "thumbnail_filename") -> None:
    check(key in d and isinstance(d[key], str),
          f"썸네일 파일 이름 칸({key})이 없거나 문자열이 아닙니다 — 완성 썸네일을 저장하지 못했으면 빈 문자열 \"\"로 두세요.")


def thumb_name(d: dict, key: str = "thumbnail_filename") -> str:
    return (d.get(key) or "").strip() or THUMB_PENDING


def esc(x) -> str:
    return html.escape(str(x), quote=True)


def keyword_count(text: str, keyword: str) -> int:
    return re.sub(r"\s+", "", text).casefold().count(re.sub(r"\s+", "", keyword).casefold())


class Kit:
    """한 스펙 버전 폴더의 fragments·shell 에 묶인 렌더 도구."""

    def __init__(self, spec_dir: Path):
        self.dir = Path(spec_dir)

    @cached_property
    def F(self) -> dict:
        return json.loads((self.dir / "01_design" / "fragments.json").read_text(encoding="utf-8"))

    @cached_property
    def shell(self) -> str:
        return (self.dir / "01_design" / "article_shell.html").read_text(encoding="utf-8")

    def fill(self, key: str, **values) -> str:
        return VAR_RE.sub(lambda m: values[m[1]], self.F[key])

    def line(self, t) -> str:
        return self.fill("line", text=esc(t))

    def lines(self, xs) -> str:
        return "<br/>".join(self.line(t) for t in xs)

    def heading(self, label: str, title: str, rule: bool = True) -> str:
        return self.fill("label", text=esc(label)) + self.fill("heading", text=esc(title)) + (self.F["rule"] if rule else "")

    def insert(self, role: str, name: str) -> str:
        return self.fill("insert", text=esc(f"[삽입 · {role}: {name}]"))

    def story_lines(self, b: dict) -> str:
        """이야기 블록 줄 — 강조 문구 정확히 한 곳을 highlight 조각으로."""
        h = b["highlight"]
        ll = []
        for t in b["lines"]:
            if h in t:
                before, after = t.split(h, 1)
                ll.append((self.line(before) if before else "") + self.fill("highlight", text=esc(h)) + (self.line(after) if after else ""))
            else:
                ll.append(self.line(t))
        return "<br/>".join(ll)

    def wrap(self, title: str, parts: list[str]) -> str:
        return re.sub(r"\{\{(TITLE|BODY)\}\}", lambda m: esc(title) if m[1] == "TITLE" else "\n".join(parts), self.shell)


def validate_seo(d: dict) -> None:
    """공통 검색·제목·도입 규칙(모든 실제 체험 카테고리 참조 렌더러의 validate_seo)."""
    k = (d.get("main_keyword") or "").strip()
    check(k and re.sub(r"\s+", "", k), "메인 검색 키워드(main_keyword)가 비어 있습니다.")
    check(d.get("main_keyword_source") in (("demo",) if d.get("is_demo") else ("user", "ai_delegated")),
          "메인 키워드 출처(main_keyword_source)는 user 또는 ai_delegated 여야 합니다.")
    check(keyword_count(d["title"], k) >= 1, "제목에 메인 키워드가 없습니다.")
    check(keyword_count(" ".join(d["intro"]), k) == 1, "도입부에 메인 키워드가 정확히 1회 있어야 합니다.")
    stories = d["stories"] if "stories" in d else [s for day in d["days"] for s in day["stories"]]
    n = sum(keyword_count(" ".join(s["lines"]), k) for s in stories)
    check(1 <= n <= 2, f"사진 아래 이야기의 메인 키워드는 1~2회여야 합니다(지금 {n}회).")
    c = d["title_candidates"]
    check(len(c) == 5, "제목 후보는 정확히 5개여야 합니다.")
    check(all(x.get("reason") and keyword_count(x["title"], k) >= 1 for x in c), "제목 후보마다 메인 키워드와 추천 이유가 있어야 합니다.")
    check(d["title"] in [x["title"] for x in c], "최종 제목은 제목 후보 중 하나여야 합니다.")


def is_cont(b: dict) -> bool:
    """v0.9.5 이어지는 블록(`"continue": true`): 앞 블록의 소제목 아래에 사진·문단을 이어 쓴다(새 소제목·레이블 없음).
    한 소제목 아래 ‘사진 묶음(최대 2개) + 문단’을 여러 번 반복하기 위한 선택 칸 — 칸이 없으면 기존과 같은 새 소제목 블록."""
    return isinstance(b, dict) and b.get("continue") is True


def check_continue(blocks: list[dict], what: str = "이야기") -> None:
    """이어지는 블록 규칙: 참/거짓 값, 첫 블록은 이어질 소제목이 없으므로 불가, 소제목·레이블을 따로 쓰지 않음."""
    for i, b in enumerate(blocks, 1):
        if "continue" in b:
            check(isinstance(b["continue"], bool), f"{what} {i}: continue 값은 true 또는 false 여야 합니다.")
        if is_cont(b):
            check(i > 1, f"{what} {i}: 첫 블록은 이어지는 블록(continue)일 수 없습니다(이어 쓸 소제목이 없음).")
            check(not b.get("heading") and not b.get("label"), f"{what} {i}: 이어지는 블록(continue)에는 소제목·레이블을 쓰지 않습니다.")


def check_story(i: int, b: dict) -> None:
    check((is_cont(b) or b.get("heading")) and b.get("media") and 1 <= len(b.get("lines") or []) <= 6,
          f"이야기 {i}: 소제목·미디어가 있고 줄 수가 1~6줄이어야 합니다.")
    h = b.get("highlight") or ""
    check(h.strip() and sum(t.count(h) for t in b["lines"]) == 1, f"이야기 {i}: 강조 문구가 본문에 정확히 한 번 있어야 합니다.")
    check(len(h) < len("".join(b["lines"])), f"이야기 {i}: 블록 전체를 강조할 수 없습니다.")


def fill_text(t: str, **kw) -> str:
    """shell 같은 임의 템플릿 채우기(05~10 참조 renderer의 fill(t, **kw))."""
    return VAR_RE.sub(lambda m: kw[m[1]], t)


class CardKit(Kit):
    """05 숙소·06 제품·07 일상 참조 renderer 방식(span·media 조각, shell 은 ARTICLE/TITLE/NOTICE)."""

    def span(self, text) -> str:
        return self.fill("span", text=esc(text))

    def slines(self, xs) -> str:
        return "<br/>".join(self.span(x) for x in xs)

    def media(self, text: str) -> str:
        return self.fill("media", text=esc("[삽입 · " + text + "]"))

    def card_story(self, s: dict, skip_empty: bool = False) -> str:
        """강조 한 곳 — 숙소·제품은 빈 앞뒤 span 도 그대로, 일상은 빈 조각 생략(참조와 동일)."""
        h = s["highlight"]
        ls = []
        for x in s["lines"]:
            if h in x:
                a, b = x.split(h, 1)
                if skip_empty:
                    ls.append((self.span(a) if a else "") + self.fill("highlight", text=esc(h)) + (self.span(b) if b else ""))
                else:
                    ls.append(self.span(a) + self.fill("highlight", text=esc(h)) + self.span(b))
            else:
                ls.append(self.span(x))
        return self.fill("story", lines="<br/>".join(ls))

    def wrap_card(self, title: str, article: list[str], notice: str) -> str:
        return fill_text(self.shell, ARTICLE="\n".join(article), TITLE=esc(title), NOTICE=notice)
