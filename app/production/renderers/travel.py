"""02 국내여행·03 해외여행 v1.1 렌더러 — 두 참조 renderer는 CATEGORY 한 줄만 다르다."""
from __future__ import annotations

from ..kit import Kit, check, check_continue, check_story, check_thumb_field, esc, is_cont, require, thumb_name, validate_seo


def validate(d: dict, category: str) -> None:
    validate_seo(d)
    check(d.get("category") == category, f"category 값이 {category} 여야 합니다.")
    check(len(d["greeting"]) == 2 and "아래입니다" in d["greeting"][1], "인사는 2줄이고 두 번째 줄에 ‘아래입니다’가 있어야 합니다.")
    require(d, [("title", "제목"), ("hero_filename", "대표사진"), ("days", "일차")])
    check_thumb_field(d)  # v0.9.4: 썸네일 미확정("")이어도 원고는 따로 검수·가져옴
    if category == "overseas":
        check(len(d["days"]) == 1, "해외여행은 한 게시물에 1일차만 담습니다(자동 합치기·분할 금지).")
    nums = [x["day"] for x in d["days"]]
    check(nums == sorted(set(nums)) and min(nums) > 0, "일차 번호가 1 이상이고 겹치지 않게 차례대로여야 합니다.")
    n = 0
    for day in d["days"]:
        check(day.get("label") and day.get("stops") and day.get("stories"), f"DAY {day['day']}: 이름·코스·이야기가 필요합니다.")
        check(all(x.get("name") for x in day["stops"]), f"DAY {day['day']}: 코스 장소 이름이 비어 있습니다.")
        check_continue(day["stories"], f"DAY {day['day']} 이야기")  # v0.9.5 일차의 첫 블록은 새 소제목
        for b in day["stories"]:
            n += 1
            check_story(n, b)
            check(all(x.get("filename") and x.get("role") for x in b["media"]), f"이야기 {n}: 미디어 파일 이름·역할이 필요합니다.")
    last = [b for b in d["days"][-1]["stories"] if not is_cont(b)][-1]  # v0.9.5 마무리 소제목 뒤 이어지는 블록 허용
    check(last.get("is_closing") is True, "마지막 이야기는 마무리 블록(is_closing)이어야 합니다.")
    check(d["tags"] and all(t.startswith("#") and " " not in t for t in d["tags"]), "태그는 #으로 시작하고 공백이 없어야 합니다.")
    if not d["is_demo"]:
        check(3 <= len(d["title_candidates"]) <= 7, "제목 후보 수가 맞지 않습니다.")
        check(d["music"].get("track") and d["music"].get("reason"), "추천곡과 추천 이유가 필요합니다.")
        for x in d["faq"]:
            check(x.get("basis") in ("visit", "verified", "editorial"), "Q&A 근거(basis)는 visit·verified·editorial 중 하나여야 합니다.")
            if x["basis"] == "verified":
                check(x.get("source") and x.get("checked_at"), "확인 정보(verified)에는 출처와 확인일이 필요합니다.")


def render(d: dict, k: Kit, category: str) -> str:
    validate(d, category)
    F, fill, line, lines, heading, insert = k.F, k.fill, k.line, k.lines, k.heading, k.insert
    p = []
    i = 0
    if d["is_demo"]:
        p.append(fill("note", text="※ 가상 원고 · 서식 테스트 전용 · 실제 게시 금지"))
    p.extend([fill("greeting", lines=lines(d["greeting"])), fill("intro", lines=lines(d["intro"])), insert("실제 대표사진 · 가로", d["hero_filename"])])
    for day in d["days"]:
        p.append(heading("A R A E ' S   T R A V E L", "아래의 한눈에 보기", False))
        p.append(fill("day_label", text=esc(f"DAY {day['day']:02d} · {day['label']}")))
        stop = []
        for v in day["stops"]:
            parts = [fill("route_stop", text=esc(v["name"]))]
            if v.get("description"):
                parts.append(fill("route_desc", text=esc(v["description"])))
            stop.append("<br/>".join(parts))
        p.append(fill("route", items=("<br/>" + F["route_arrow"] + "<br/>").join(stop)))
        if d["is_demo"]:
            p.append(fill("note", text="※ 실제 방문 순서 기준으로 구성하는 영역 · 가상 일정 예시"))
        for b in day["stories"]:
            if not is_cont(b):  # v0.9.5 이어지는 블록은 소제목 없이 앞 소제목 아래에 사진·문단만
                i += 1
                p.append(heading(f"S T O R Y   {i:02d}", b["heading"]))
            p.extend(insert(m["role"], m["filename"]) for m in b["media"])
            p.append(fill("story", lines=k.story_lines(b)))
            for x in b.get("related_links", []):
                check(x["url"].startswith(("https://", "http://")), "관련 링크 주소가 올바르지 않습니다.")
                p.append(fill("note", text=esc(x["title"] + " · " + x["url"])))
    if d["faq"]:
        p.append(heading("Q U E S T I O N   &   A N S W E R", "여행 전 궁금한 이야기"))
        p.append(fill("faq", items="<br/><br/>".join(fill("question", text=esc("Q. " + v["question"])) + "<br/>" + line("A. " + v["answer"]) for v in d["faq"])))
    p.extend([heading("A R A E ' S   R E V I E W", "🌍 아래의 한줄평", False), F["quote"],
              fill("verdict", lines="<b>" + lines(d["verdict"]) + "</b>"), F["signature"],
              insert("기존 여행 브랜드 썸네일 · 1:1 · 네이버 대표사진 지정", thumb_name(d)),
              heading("A R A E ' S   M U S I C", "🎧 오늘의 아래 PICK", False),
              fill("music", lines="<b>" + line(d["music"]["track"]) + "</b><br/>" + line(d["music"]["reason"])),
              fill("tags", text=esc(" ".join(d["tags"])))])
    return k.wrap(d["title"], p)
