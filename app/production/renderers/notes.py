"""08 AI·개발 공부일지 / 09 AI 관련정보(주간 뉴스) / 10 프로젝트 개발기록 렌더러.

세 카테고리의 참조 renderer 는 바이트가 같다(category 값 '08'·'09'·'10'으로 갈림). assert → check.
"""
from __future__ import annotations

import html
from pathlib import Path

from ..kit import Kit, check, check_continue, is_cont

AI_CAPTION = "※ 이 이미지는 AI로 제작되었습니다."


def _e(v) -> str:
    return html.escape(str(v))


def _frag(F: dict, key: str, **kw) -> str:
    x = F[key]
    for a, b in kw.items():
        x = x.replace("{{" + a + "}}", b)
    return x


def _lines(F: dict, vals, highlight=None) -> str:
    return "<br/>".join(_frag(F, "highlight", text=_e(v)) if i == highlight else _frag(F, "span", text=_e(v)) for i, v in enumerate(vals))


def validate(d: dict) -> bool:
    cat = d.get("category")
    check(cat in ["08", "09", "10"], "category 값은 08·09·10 중 하나여야 합니다.")
    check(len(d["greeting"]) == 2 and d["greeting"][0] == "안녕하세요, 아래입니다.", "인사는 2줄이고 첫 줄은 ‘안녕하세요, 아래입니다.’여야 합니다.")
    check(d["keyword"] in d["title"] and d["keyword"] in d["greeting"][1], "메인 키워드가 제목과 인사 두 번째 줄에 있어야 합니다.")
    if cat != "09":
        check(len(d["opening_tags"]) == 5, "도입 태그는 5개여야 합니다.")
    names, n = [], 0
    check_continue(d["sections"], "섹션")  # v0.9.5 이어지는 블록(같은 소제목 아래 사진·문단 반복)
    for i, b in enumerate(d["sections"], 1):
        check((is_cont(b) or (b.get("heading") and b.get("label"))) and b.get("lines"), f"섹션 {i}: 소제목·레이블·본문이 필요합니다.")
        check(not is_cont(b) or b.get("kind") == "story", f"섹션 {i}: 이어지는 블록(continue)은 이야기(story) 종류만 씁니다.")
        check(b["kind"] in ["story", "code", "table", "news"], f"섹션 {i}: 종류가 올바르지 않습니다.")
        if b["kind"] == "story":
            check(len(b["lines"]) <= 6, f"섹션 {i}: 이야기 본문은 6줄 이하여야 합니다.")
        check(isinstance(b.get("highlight"), int) and 0 <= b["highlight"] < len(b["lines"]), f"섹션 {i}: 강조 줄 번호가 본문 범위를 벗어납니다.")
        if b.get("media"):
            check(b["media"] not in names, f"섹션 {i}: 같은 미디어를 두 번 씁니다.")
            names.append(b["media"])
            check(not b["media"].startswith(("/", "\\")) and ".." not in Path(b["media"]).parts, f"섹션 {i}: 미디어 경로가 올바르지 않습니다.")
        if b.get("ai"):
            check(b.get("media"), f"섹션 {i}: AI 이미지 표시는 미디어가 있을 때만 씁니다.")
        n += sum(x.count(d["keyword"]) for x in b["lines"])
        if cat == "09" and b["kind"] == "news":
            check(b.get("source_url") and b.get("summary"), f"섹션 {i}: 뉴스에는 공식 원문 주소와 한 줄 요약이 필요합니다.")
            if not d.get("demo"):
                check(b["source_url"].startswith("https://") and "example.invalid" not in b["source_url"] and b.get("event_date") and b.get("published_date"),
                      f"섹션 {i}: 실제 뉴스에는 https 공식 출처·발표일·게시일이 필요합니다.")
    check(1 <= n <= 2, f"본문 메인 키워드는 1~2회여야 합니다(지금 {n}회).")
    check(len(d["title_candidates"]) == 5 and all(x.get("reason") for x in d["title_candidates"]), "제목 후보는 5개이고 각각 추천 이유가 있어야 합니다.")
    if cat != "09":
        check(d.get("song") and d.get("song_reason"), "추천곡과 추천 이유가 필요합니다.")
    return True


def render(d: dict, k: Kit) -> tuple[str, str]:
    validate(d)
    F = k.F
    a: list[str] = []
    t: list[str] = []

    def add(key, **kw):
        a.append(_frag(F, key, **kw))

    def para(vals, h=None):
        add("story", lines=_lines(F, vals, h))
        t.extend(vals)

    def media(path, ai=False):
        if path:
            add("media", text=_e("〔편집용 · " + path + "〕"))
            t.append("〔편집용 · " + path + "〕")
        if ai:
            para([AI_CAPTION])

    def heading(label, title):
        add("heading", label=_e(label), heading=_e(title))
        t.append(title)

    media(d.get("thumbnail"), d.get("thumbnail_ai", False))
    add("greeting", lines=_lines(F, d["greeting"]))
    t.extend(d["greeting"])
    if d["opening_tags"]:
        add("tags", text=_e(" ".join(d["opening_tags"])))
        t.append(" ".join(d["opening_tags"]))
    for b in d["sections"]:
        if not is_cont(b):  # v0.9.5 이어지는 블록은 소제목 없이 앞 소제목 아래에 사진·문단만
            heading(b["label"], b["heading"])
        media(b.get("media"), b.get("ai", False))
        para(b["lines"], b["highlight"])
        if b.get("summary"):
            para(["한 줄 요약: " + b["summary"]])
        if b.get("source_url"):
            url = b["source_url"]
            check(url.startswith("https://"), "출처 주소는 https 여야 합니다.")
            para(["공식 원문: " + url])
    if d.get("study_materials"):
        heading("S T U D Y  N O T E S", "📚 함께 보는 공부 자료")
        para(d["study_materials"])
    if d.get("song"):
        a.append(F["pick_header"])
        add("song", text=_e(d["song"]))
        add("song_reason", lines=_lines(F, [d["song_reason"]]))
        t.extend(["오늘의 아래 PICK", d["song"], d["song_reason"]])
    a.append(F["quote_header"])
    add("quote", text=_e(d["quote"]))
    a.append(F["signature"])
    t.extend(["아래의 한줄평", d["quote"], "— ARAE"])
    if d.get("sources"):
        heading("S O U R C E S", "출처")
        para(d["sources"])
    add("tags", text=_e(" ".join(d["tags"])))
    t.append(" ".join(d["tags"]))
    notice = "검수용 예시: 실제 게시 금지 / 원본 미디어 위치 표시" if d.get("demo") else "본문 서식 복사 및 미디어 교체 후 검수"
    out = k.shell.replace("{{NOTICE}}", _e(notice)).replace("{{TITLE}}", _e(d["title"])).replace("{{ARTICLE}}", "\n".join(a))
    return out, d["title"] + "\n\n" + "\n\n".join(t)
