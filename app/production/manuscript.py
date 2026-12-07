"""구조화 원고(JSON) → 기존 형식 원고(result.md 의 MANUSCRIPT) 결정적 변환.

기존 원고 검수(review.py)·추천곡(music.py)·게시용 원고(publish.py)·수정 요청(revise.py)이 그대로 동작하도록
승인 HTML 과 같은 순서로 쓴다. 표기:
- 소제목 `## `, 강조(이야기 블록의 highlight)는 `**강조**`, 미디어는 `[사진|GIF|영상: 파일명]`, 지도는 `[네이버 지도 삽입: 이름]`.
- 썸네일 자리 `[썸네일]` 은 승인 디자인 위치(한줄평 서명 다음, 08~10은 맨 위)에 둔다.
- 영문 장식 레이블(A R A E ' S …)은 HTML 에만 있고 원고에는 넣지 않는다.
같은 JSON 은 항상 같은 원고가 된다(테스트로 확인).
"""
from __future__ import annotations

from pathlib import Path

from .kit import SpecError, is_cont

VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
PICK = "## 🎧 오늘의 아래 PICK"


def media_line(filename: str, kind: str | None = None) -> str:
    ext = Path(filename).suffix.lower()
    k = {"gif": "GIF", "video": "영상", "photo": "사진"}.get(kind or "") or ("GIF" if ext == ".gif" else "영상" if ext in VIDEO_EXT else "사진")
    return f"[{k}: {filename}]"


def bold_once(lines: list[str], h) -> list[str]:
    """강조 문구 한 곳만 **…** 로(highlight 가 줄 번호(int)면 그 줄 전체)."""
    out, done = [], False
    for i, t in enumerate(lines):
        if isinstance(h, int):
            out.append(f"**{t}**" if i == h else t)
        elif not done and h and h in t:
            out.append(t.replace(h, f"**{h}**", 1))
            done = True
        else:
            out.append(t)
    return out


class _Doc:
    def __init__(self):
        self.blocks: list[list[str]] = []

    def add(self, *lines: str) -> None:
        xs = [x for x in lines if x is not None]
        if xs:
            self.blocks.append(list(xs))

    def text(self) -> str:
        return "\n\n".join("\n".join(b) for b in self.blocks).strip() + "\n"


def _head(b: dict) -> list[str]:
    """블록 소제목 줄 — v0.9.5 이어지는 블록(continue)은 소제목 없이 앞 소제목 아래에 사진·문단만 잇는다."""
    return [] if is_cont(b) else [f"## {b['heading']}"]


def _closing(doc: _Doc, oneliner: str, verdict_lines: list[str], music_track: str | None, music_reason: list[str], tags: list[str]) -> None:
    doc.add(f"## {oneliner}", *verdict_lines, "— ARAE")
    doc.add("[썸네일]")
    if music_track:
        doc.add(PICK, music_track, *music_reason)
    else:
        doc.add(PICK, "미정 · 사용자 선택 예정")
    doc.add(" ".join(tags))


def _faq(doc: _Doc, title: str, items: list[tuple[str, str]]) -> None:
    if items:
        doc.add(f"## {title}")
        for q, a in items:
            doc.add(f"Q. {q}", f"A. {a}")


def food(d: dict) -> str:
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(media_line(d["hero_filename"]))
    doc.add("## 아래의 한눈에 보기", *[f"{v['label']}: {v['value']}" for v in d["facts"]])
    if d.get("map_name"):
        doc.add(f"[네이버 지도 삽입: {d['map_name']}]")
    if d["menu"]:
        doc.add("## 대표 메뉴 및 가격", *[f"{v['name']} · {v['price'] or '미확인'}" for v in d["menu"]])
    if d.get("menu_note"):
        doc.add(d["menu_note"])
    if d.get("recommendation"):
        doc.add("## 아래의 추천 메뉴", f"**{d['recommendation']['name']}**", *d["recommendation"]["lines"])
    for b in d["stories"]:
        doc.add(*_head(b), *[media_line(m["filename"]) for m in b["media"]])
        doc.add(*bold_once(b["lines"], b["highlight"]))
    _faq(doc, "방문 전 궁금한 이야기", [(v["question"], v["answer"]) for v in d["faq"]])
    _closing(doc, "🍽️ 아래의 한줄평", d["verdict"], d["music"]["track"], [d["music"]["reason"]], d["tags"])
    return doc.text()


def travel(d: dict) -> str:
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(media_line(d["hero_filename"]))
    for day in d["days"]:
        route = []
        for n, v in enumerate(day["stops"]):
            if n:
                route.append("↓")
            route.append(v["name"] + (f" — {v['description']}" if v.get("description") else ""))
        doc.add("## 아래의 한눈에 보기", f"DAY {day['day']:02d} · {day['label']}", *route)
        for b in day["stories"]:
            doc.add(*_head(b), *[media_line(m["filename"]) for m in b["media"]])
            doc.add(*bold_once(b["lines"], b["highlight"]))
            for x in b.get("related_links", []):
                doc.add(x["title"], x["url"])
    _faq(doc, "여행 전 궁금한 이야기", [(v["question"], v["answer"]) for v in d["faq"]])
    _closing(doc, "🌍 아래의 한줄평", d["verdict"], d["music"]["track"], [d["music"]["reason"]], d["tags"])
    return doc.text()


def _climb_review(r: dict) -> list[str]:
    fees = r["fees"]

    def fee(v):
        return "미확인" if v is None else "무료 (0원)" if v == 0 else f"{v:,}원"

    cost = "일일권 " + fee(fees["day"])
    if fees["shoes"] is not None or fees["chalk"] is not None:
        cost += " / 암벽화 " + fee(fees["shoes"]) + " · 초크 " + fee(fees["chalk"])
    if r.get("fee_note"):
        cost += " / " + r["fee_note"]
    out = [f"입장료: {cost}", f"암장 크기: {r['size'] or '미확인'}", f"수건: {r['towel'] or '미확인'}", f"샤워실: {r['shower'] or '미확인'}",
           "주차정보: " + (r["parking"] or "미확인").replace("\n", " / "), "벽 유형: " + (r["walls"] or "미확인").replace("\n", " / ")]
    diff = ("EASY " + " → ".join(r["difficulty"]) + " HARD") if r["difficulty"] else "미확인"
    if r.get("difficulty_note"):
        diff += " / " + r["difficulty_note"]
    out.append(f"암장 난이도: {diff}")
    v = r["types"]
    out.append("암장 문제 유형: " + " · ".join(f"{lab} {'미확인' if v[key] is None else f'{v[key]:g}%'}"
                                            for key, lab in [("static", "스태틱"), ("dynamic", "다이나믹"), ("balance", "밸런스")]))
    s = r["fun_score"]
    out.append("개인 재미도 / 총평: " + ("평가 미입력" if s is None else f"{s:.1f} / 5") + (f" — {r['fun_reason']}".replace("\n", " ") if r["fun_reason"] else ""))
    out.append(f"기준일: {r['visit_date'] or '미확인'} (방문 당시 정보와 개인의 주관적 의견입니다)")
    return out


def climbing(d: dict) -> str:
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(media_line(d["hero"]["filename"], d["hero"]["kind"]))
    doc.add("## 아래의 한눈에 보기", "🧗 먼저 보는 암장 리뷰", *_climb_review(d["review"]))
    doc.add("## 암장 위치 및 운영정보", f"[네이버 지도 삽입: {d['map_name']}]", *[f"{x['label']}: {x['value'] or '미확인'}" for x in d["location"]])
    for b in d["stories"]:
        doc.add(*_head(b), *[media_line(m["filename"]) for m in b["media"]])
        doc.add(*bold_once(b["lines"], b["highlight"]))
        if b.get("link"):
            doc.add(b["link"])
    m = d["music"]
    _closing(doc, "🧗 아래의 한줄평", [d["verdict"]], m["track"] if m["state"] == "selected" else None,
             m["reason"].split("\n") if m["state"] == "selected" else [], d["tags"])
    return doc.text()


def stay(d: dict) -> str:
    from .renderers.stay import LABELS
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(media_line(d["representative"]))
    doc.add("## 아래의 한눈에 보기", "🏠 먼저 보는 숙소 정보", *[f"{a}: {b}" for a, b in zip(LABELS, d["info"])], d["basis"])
    doc.add("## 숙소 위치", f"[네이버 지도 삽입: {d['name']}]", d["address"])
    for s in d["stories"]:
        doc.add(*_head(s), media_line(s["file"], s["kind"]))
        doc.add(*bold_once(s["lines"], s["highlight"]))
    _faq(doc, "방문 전 궁금한 이야기", [(q["q"], q["a"]) for q in d["faq"]])
    _closing(doc, "🏠 아래의 한줄평", [d["one_line"]], d["song"], d["song_reason"], d["tags"])
    return doc.text()


def product(d: dict) -> str:
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(*[p["name"] + " · " + p["disclosure"] for p in d["products"]])
    doc.add(media_line(d["representative"]))
    for p in d["products"]:
        if len(d["products"]) > 1:
            doc.add(f"## {p['name']}")
        doc.add("## 아래의 한눈에 보기", "먼저 보는 제품 정보", *[f"{a}: {b}" for a, b in p["info"]], p["basis"])
        for s in p["stories"]:
            doc.add(*_head(s), media_line(s["file"], s["kind"]))
            doc.add(*bold_once(s["lines"], s["highlight"]))
    _faq(doc, "구매 전 궁금한 이야기", [(q["q"], q["a"]) for q in d["faq"]])
    _closing(doc, "아래의 한줄평", [d["one_line"]], d["song"], d["song_reason"], d["tags"])
    return doc.text()


def daily(d: dict) -> str:
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(media_line(d["representative"]))
    for s in d["stories"]:
        head = [f"## {s['heading']}"] if s["heading"] else []
        med = [media_line(s["file"], s["kind"])] if s["kind"] not in ("text", "representative", "placeholder") else []
        if head or med:
            doc.add(*head, *med)
        doc.add(*bold_once(s["lines"], s["highlight"]))
    doc.add(*d["closing"])
    _closing(doc, "아래의 한줄평", [d["one_line"]], d["song"], d["song_reason"], d["tags"])
    return doc.text()


def notes(d: dict) -> str:
    """08~10: 썸네일 → 인사 → 도입 태그 → 섹션 → (공부 자료) → PICK → 한줄평 → 출처 → 태그."""
    doc = _Doc()
    doc.add(d["title"])
    doc.add("[썸네일]")
    doc.add(*d["greeting"])
    if d["opening_tags"]:
        doc.add(" ".join(d["opening_tags"]))
    for b in d["sections"]:
        head = _head(b)
        if b.get("media"):
            head.append(media_line(Path(b["media"]).name))
        doc.add(*head)
        if b.get("ai"):
            doc.add("※ 이 이미지는 AI로 제작되었습니다.")
        doc.add(*bold_once(b["lines"], b["highlight"]))
        if b.get("summary"):
            doc.add("한 줄 요약: " + b["summary"])
        if b.get("source_url"):
            doc.add("공식 원문: " + b["source_url"])
    if d.get("study_materials"):
        doc.add("## 📚 함께 보는 공부 자료", *d["study_materials"])
    if d.get("song"):
        doc.add(PICK, d["song"], d["song_reason"])
    doc.add("## 아래의 한줄평", d["quote"], "— ARAE")
    if d.get("sources"):
        doc.add("## 출처", *d["sources"])
    doc.add(" ".join(d["tags"]))
    return doc.text()


def reuse(d: dict) -> str:
    from .renderers.reuse import COLS
    t = d["type"]
    a, b, _ = COLS[t]
    doc = _Doc()
    doc.add(d["title"])
    doc.add(*d["greeting"])
    doc.add(*d["intro"])
    doc.add(media_line(d["hero_media"]["filename"]))
    if d["hero_media"]["kind"] == "ai_explanation":
        doc.add(d["hero_media"]["caption"])
    head = ["## 아래의 한눈에 보기"]
    if t == "01_food_top5":
        n = len(d["items"])
        count = {1: "한", 2: "두", 3: "세", 4: "네", 5: "다섯"}.get(n, str(n))
        head.append(f"이번 TOP{n}는 실제 순위가 아닌, 제가 직접 방문했던 맛집 중 개인적으로 맛있었던 {count} 곳을 선정한 리스트입니다. 소개 순서와 추천 순위는 무관합니다.")
    doc.add(*head, f"{a} · {b}", *[f"{x['name']} · {x['summary']}" for x in d["items"]])
    for i, x in enumerate(d["items"], 1):
        doc.add(f"## {x['name']}" if t == "01_food_top5" else f"## {i:02d}. {x['name']}", *[f"{k}: {v}" for k, v in x.get("facts", {}).items()])
        for m in x["media"]:
            doc.add(media_line(m["filename"]), *([m["caption"]] if m["kind"] == "ai_explanation" else []))
        doc.add(*bold_once(x["lines"], x["highlight"]))
        for link in x["source_links"]:
            doc.add(link.get("label", "관련 방문 후기 바로가기"), link["url"])
    doc.add("## 마무리하며", *[media_line(m["filename"]) for m in d["closing"].get("media", [])])
    doc.add(*bold_once(d["closing"]["lines"], d["closing"]["highlight"]))
    _closing(doc, "아래의 한줄평", d["verdict"], d["music"]["track"], [d["music"]["reason"]], d["tags"])
    return doc.text()


CONVERTERS = {"experience": food, "travel": travel, "climbing": climbing, "card": stay, "product": product,
              "daily": daily, "notes": notes, "reuse": reuse}


def to_manuscript(family: str, d: dict) -> str:
    fn = CONVERTERS.get(family)
    if not fn:
        raise SpecError(f"원고 변환 방식이 없습니다: {family}")
    return fn(d)
