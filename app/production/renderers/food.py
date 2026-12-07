"""01 맛집 v1.3 렌더러 — 참조 renderer(specs/restaurant/1.3/reference/render.py.txt)를 그대로 옮김.

assert → check(SpecError, 한국어 메시지). 출력 HTML은 참조 rendered_demo.html 과 같아야 한다.
"""
from __future__ import annotations

from ..kit import Kit, check, check_continue, check_story, check_thumb_field, esc, is_cont, require, thumb_name, validate_seo

BASES = ("visit", "verified", "editorial")


def validate(d: dict) -> None:
    validate_seo(d)
    check(len(d["greeting"]) == 2 and "아래입니다" in d["greeting"][1], "인사는 2줄이고 두 번째 줄에 ‘아래입니다’가 있어야 합니다.")
    require(d, [("hero_filename", "대표사진"), ("stories", "이야기 블록")])
    check_thumb_field(d)  # v0.9.4: 썸네일 미확정("")이어도 원고는 따로 검수·가져옴
    check_continue(d["stories"])  # v0.9.5 이어지는 블록(같은 소제목 아래 사진·문단 반복)
    for i, b in enumerate(d["stories"], 1):
        check_story(i, b)
        check(all(m.get("filename") for m in b["media"]), f"이야기 {i}: 미디어 파일 이름이 비어 있습니다.")
    if not d["is_demo"]:
        check(3 <= len(d["title_candidates"]) <= 7, "제목 후보 수가 맞지 않습니다.")
        for v in d["facts"] + d["menu"] + d["faq"]:
            check(v.get("basis") in BASES, "정보 근거(basis)는 visit·verified·editorial 중 하나여야 합니다.")
            if v["basis"] == "verified":
                check(v.get("source") and v.get("checked_at"), "확인 정보(verified)에는 출처와 확인일이 필요합니다.")
        check(d["music"].get("track") and d["music"].get("reason"), "추천곡과 추천 이유가 필요합니다.")
    check(d["tags"] and all(t.startswith("#") and " " not in t for t in d["tags"]), "태그는 #으로 시작하고 공백이 없어야 합니다.")


def render(d: dict, k: Kit) -> str:
    validate(d)
    F, fill, line, lines, heading, insert = k.F, k.fill, k.line, k.lines, k.heading, k.insert
    p = []
    if d["is_demo"]:
        p.append(fill("note", text="※ 가상 원고 · 서식 테스트 전용 · 실제 게시 금지"))
    p.extend([fill("greeting", lines=lines(d["greeting"])), fill("intro", lines=lines(d["intro"])),
              insert("실제 대표사진 · 가로", d["hero_filename"]), heading("A R A E ' S   G U I D E", "아래의 한눈에 보기")])
    for v in d["facts"]:
        p.append(fill("fact", label=esc(v["label"]), value=esc(v["value"])))
    if d.get("map_name"):
        p.append(insert("네이버 지도", d["map_name"]))
    if d["menu"]:
        p.append(heading("S I G N A T U R E   M E N U", "대표 메뉴 및 가격"))
        p.append(fill("menu_table", rows="".join(fill("menu_row", name=esc(v["name"]), price=esc(v["price"] or "미확인")) for v in d["menu"])))
    if d.get("menu_note"):
        p.append(fill("note", text=esc(d["menu_note"])))
    if d.get("recommendation"):
        p.extend([heading("A R A E ' S   P I C K", "아래의 추천 메뉴"), fill("pick_name", text=esc(d["recommendation"]["name"])),
                  fill("pick_reason", lines=lines(d["recommendation"]["lines"])), F["rule"]])
    i = 0
    for b in d["stories"]:
        if not is_cont(b):  # v0.9.5 이어지는 블록은 소제목 없이 앞 소제목 아래에 사진·문단만
            i += 1
            p.append(heading(f"S T O R Y   {i:02d}", b["heading"]))
        p.extend(insert(m["role"], m["filename"]) for m in b["media"])
        p.append(fill("story", lines=k.story_lines(b)))
    if d["faq"]:
        p.append(heading("Q U E S T I O N   &   A N S W E R", "방문 전 궁금한 이야기"))
        p.append(fill("faq", items="<br/><br/>".join(fill("question", text=esc("Q. " + v["question"])) + "<br/>" + line("A. " + v["answer"]) for v in d["faq"])))
    p.extend([heading("A R A E ' S   R E V I E W", "🍽️ 아래의 한줄평", False), F["quote"],
              fill("verdict", lines="<b>" + lines(d["verdict"]) + "</b>"), F["signature"],
              insert("기존 브랜드 썸네일 · 1:1 · 네이버 대표사진 지정", thumb_name(d)),
              heading("A R A E ' S   M U S I C", "🎧 오늘의 아래 PICK", False),
              fill("music", lines="<b>" + line(d["music"]["track"]) + "</b><br/>" + line(d["music"]["reason"])),
              fill("tags", text=esc(" ".join(d["tags"])))])
    return k.wrap(d["title"], p)
