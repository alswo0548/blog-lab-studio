"""05 숙소 v1.0 렌더러 — 참조 renderer 그대로(require → check). 별점 표현 금지, 9행 핵심정보 표."""
from __future__ import annotations

import re

from ..kit import CardKit, check, check_continue, esc, is_cont

LABELS = ["숙소 유형", "숙박 기간 · 인원", "예약 객실", "실제 숙박비", "체크인 · 아웃", "주차", "조식", "취사", "주요 시설"]
RATING_RE = re.compile(r"[★☆⭐]|\d+(?:\.\d+)?\s*/\s*5|\b[0-5](?:\.\d+)?점")


def validate(d: dict) -> None:
    k = d["keyword"]
    check(isinstance(k, str) and k.strip() and "\n" not in k, "메인 키워드(keyword)가 비어 있거나 여러 줄입니다.")
    check(isinstance(d["demo"], bool), "demo 값이 참/거짓이 아닙니다.")
    cs = d["title_candidates"]
    check(len(cs) == 5 and len({c["title"] for c in cs}) == 5 and all(k in c["title"] and c["reason"].strip() for c in cs), "제목 후보는 서로 다른 5개(키워드·이유 포함)여야 합니다.")
    check(d["title"] in [c["title"] for c in cs], "최종 제목은 제목 후보 중 하나여야 합니다.")
    check(len(d["greeting"]) == 2 and "아래입니다" in d["greeting"][1], "인사는 2줄이고 두 번째 줄에 ‘아래입니다’가 있어야 합니다.")
    check(" ".join(d["intro"]).count(k) == 1, "도입부에 메인 키워드가 정확히 1회 있어야 합니다.")
    check(len(d["info"]) == 9 and all(isinstance(v, str) and v.strip() for v in d["info"]), "핵심정보 표는 9행 모두 값이 있어야 합니다(모르면 ‘미확인’).")
    check_continue(d["stories"])  # v0.9.5 이어지는 블록(같은 소제목 아래 사진·문단 반복)
    heads = [i for i, s in enumerate(d["stories"]) if not is_cont(s)]
    check(heads and d["stories"][heads[-1]].get("section") == "review", "마지막 이야기는 총평(review) 블록이어야 합니다.")
    review_lines = [x for s in d["stories"][heads[-1]:] for x in s["lines"]]
    n = sum(" ".join(s["lines"]).count(k) for s in d["stories"])
    check(1 <= n <= 2, f"사진 아래 이야기의 메인 키워드는 1~2회여야 합니다(지금 {n}회).")
    fs = set(d["media_files"])
    check(d["representative"] in fs and d["thumbnail"] in fs, "대표사진·썸네일 파일이 미디어 목록에 없습니다.")
    ts = d["thumbnail_selection"]
    check(ts["top"] in fs and ts["bottom"] in fs and ts["top"] != ts["bottom"], "썸네일 위·아래 사진은 서로 다른 제공 사진이어야 합니다.")
    for i, s in enumerate(d["stories"], 1):
        check(s["file"] in fs and s["kind"] in ("photo", "gif", "video"), f"이야기 {i}: 미디어 파일·종류가 올바르지 않습니다.")
        check(1 <= len(s["lines"]) <= 6 and all(isinstance(x, str) and x.strip() and "\n" not in x for x in s["lines"]), f"이야기 {i}: 본문은 1~6줄이어야 합니다.")
        check(s["highlight"] and sum(x.count(s["highlight"]) for x in s["lines"]) == 1, f"이야기 {i}: 강조 문구가 정확히 한 번 있어야 합니다.")
    check(all(q["q"].strip() and q["a"].strip() for q in d["faq"]), "Q&A 질문·답이 비어 있습니다.")
    check(1 <= len(d["song_reason"]) <= 2 and all(x.startswith("#") for x in d["tags"]), "추천 이유는 1~2줄, 태그는 #으로 시작해야 합니다.")
    check(not RATING_RE.search(" ".join(review_lines) + " " + d["one_line"]), "숙소 리뷰에는 별점·점수 표현을 쓰지 않습니다.")
    if not d["demo"]:
        check(not any("(가상)" in str(d.get(x, "")) for x in ("name", "address", "basis", "info")), "실제 원고에 가상 데이터가 남아 있습니다.")


def render(d: dict, k: CardKit) -> str:
    validate(d)
    F, f, lines, media = k.F, k.fill, k.slines, k.media
    out = [f("greeting", lines=lines(d["greeting"])), f("intro", lines=lines(d["intro"])), media("사용자 지정 대표사진: " + d["representative"]),
           F["info_header"], f("table", rows="".join(f("row", label=esc(a), value=esc(b)) for a, b in zip(LABELS, d["info"]))),
           f("date", text=esc(d["basis"])), F["location_header"],
           media("네이버 지도: " + d["name"] + (" (가상 숙소, 실제 지도 없음)" if d["demo"] else "")), f("address", address=esc(d["address"]))]
    for s in d["stories"]:
        if not is_cont(s):  # v0.9.5 이어지는 블록은 소제목 없이 앞 소제목 아래에 사진·문단만
            out.append(f("heading", label=esc(s["label"]), heading=esc(s["heading"])))
        out += [media({"photo": "사진", "gif": "GIF", "video": "영상"}[s["kind"]] + ": " + s["file"])]
        out.append(k.card_story(s))
    if d["faq"]:
        out += [F["faq_header"], f("faq", items="<br/><br/>".join(f("faq_question", text=esc("Q. " + q["q"])) + "<br/>" + k.span("A. " + q["a"]) for q in d["faq"]))]
    out += [F["quote_header"], f("quote", text=esc(d["one_line"])), F["signature"], media("브랜드 썸네일: " + d["thumbnail"]), F["pick_header"],
            f("song", text=esc(d["song"])), f("song_reason", lines=lines(d["song_reason"])), f("tags", text=esc(" ".join(d["tags"])))]
    return k.wrap_card(d["title"], out, "디자인 테스트 전용 가상 원고 · 게시 금지." if d["demo"] else "발행 전 실제 미디어 삽입, 사실 및 모바일 검수 필요.")
