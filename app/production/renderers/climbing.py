"""04 클라이밍 v1.0(B안 개선형) 렌더러 — 참조 renderer 그대로(require → check)."""
from __future__ import annotations

import re

from ..kit import Kit, check, check_continue, check_thumb_field, esc, is_cont, keyword_count as count, thumb_name

SIZES = ["초소형", "소형", "중형", "대형", "초대형"]


def validate(d: dict) -> None:
    k = (d.get("main_keyword") or "").strip()
    check(bool(k), "메인 검색 키워드(main_keyword)가 비어 있습니다.")
    check(d.get("main_keyword_source") in (["demo"] if d["is_demo"] else ["user", "ai_delegated"]), "메인 키워드 출처는 user 또는 ai_delegated 여야 합니다.")
    check(count(d["title"], k) >= 1, "제목에 메인 키워드가 없습니다.")
    check(count(" ".join(d["intro"]), k) == 1, "도입부에 메인 키워드가 정확히 1회 있어야 합니다.")
    check(len(d["greeting"]) == 2 and "아래입니다" in d["greeting"][1], "인사는 2줄이고 두 번째 줄에 ‘아래입니다’가 있어야 합니다.")
    c = d["title_candidates"]
    check(len(c) == 5 and len(set(x["title"] for x in c)) == 5 and all(x["reason"].strip() and count(x["title"], k) >= 1 for x in c)
          and d["title"] in [x["title"] for x in c], "제목 후보는 서로 다른 5개(키워드·이유 포함)이고 최종 제목은 그중 하나여야 합니다.")
    check(d["hero"]["kind"] in ["photo", "gif", "video"] and d["hero"]["filename"], "대표 미디어(종류·파일 이름)가 필요합니다.")
    check_thumb_field(d)  # v0.9.4: 썸네일 미확정("")이어도 원고는 따로 검수·가져옴
    stories = d["stories"]
    check_continue(stories)  # v0.9.5 이어지는 블록(같은 소제목 아래 사진·문단 반복)은 종류(kind)를 앞 소제목에서 이어받음
    heads = [s for s in stories if not is_cont(s)]
    check(bool(heads) and heads[-1]["kind"] == "best" and sum(s["kind"] == "best" for s in heads) == 1, "‘그날의 뿌무(best)’ 블록은 마지막에 정확히 1개여야 합니다.")
    n = sum(count(" ".join(s["lines"]), k) for s in stories)
    check(1 <= n <= 2, f"사진 아래 이야기의 메인 키워드는 1~2회여야 합니다(지금 {n}회).")
    for i, b in enumerate(stories, 1):
        check((is_cont(b) or (b["heading"] and b["label"])) and b["media"] and 1 <= len(b["lines"]) <= 6
              and all(isinstance(t, str) and t.strip() and "\n" not in t for t in b["lines"]), f"이야기 {i}: 소제목·레이블·미디어와 1~6줄 본문이 필요합니다.")
        h = b["highlight"]
        check(h.strip() and sum(t.count(h) for t in b["lines"]) == 1 and len(h) < len("".join(b["lines"])), f"이야기 {i}: 강조 문구가 정확히 한 번 있어야 합니다.")
        check(all(m["filename"] and m["role"] for m in b["media"]), f"이야기 {i}: 미디어 파일 이름·역할이 필요합니다.")
        if is_cont(b):
            check(not b.get("link"), f"이야기 {i}: 기존 블로그 글 링크는 맛집 소제목 블록에만 씁니다(이어지는 블록 제외).")
            continue
        if b.get("link"):
            check(b["kind"] == "food" and b["link"].startswith("https://blog.naver.com/"), f"이야기 {i}: 링크는 기존 블로그 맛집 글(https://blog.naver.com/)만 가능합니다.")
        if b["kind"] == "food":
            check(bool(b.get("link")), f"이야기 {i}: 맛집 블록에는 기존 블로그 글 링크가 필요합니다.")
    r = d["review"]
    check(r["size"] in [None] + SIZES, "암장 크기 값이 올바르지 않습니다.")
    for key in ["towel", "shower"]:
        check(r[key] in [None, "유", "무", "미확인"], "수건·샤워실은 유/무/미확인 중 하나여야 합니다.")
    v = r["types"]
    check(set(v) == {"static", "dynamic", "balance"} and all(x is None or (type(x) in [int, float] and 0 <= x <= 100) for x in v.values()), "문제 유형 비중 값이 올바르지 않습니다.")
    check(not all(x is not None for x in v.values()) or sum(v.values()) in (0, 100), "문제 유형 비중 합이 100이 아닙니다(임의로 나누지 않습니다).")
    score = r["fun_score"]
    check(score is None or (type(score) in [int, float] and 0 <= score <= 5 and score * 2 == int(score * 2)), "재미도는 0~5, 0.5 단위여야 합니다.")
    check(isinstance(r["difficulty"], list) and all(isinstance(x, str) and x.strip() for x in r["difficulty"]), "난이도 순서는 글자 목록이어야 합니다.")
    for x in r["fees"].values():
        check(x is None or (type(x) is int and x >= 0), "요금은 0 이상의 정수여야 합니다.")
    check(d["map_name"] and d["verdict"].strip() and d["tags"] and all(t.startswith("#") and not re.search(r"\s", t) for t in d["tags"]), "지도 이름·한줄평·태그가 필요합니다.")
    check(not d.get("faq"), "클라이밍은 독립 Q&A를 쓰지 않습니다.")
    check(d["music"]["state"] in ("selected", "pending"), "추천곡 상태는 selected 또는 pending 이어야 합니다.")
    if d["music"]["state"] == "selected":
        check(d["music"]["track"] and d["music"]["reason"], "추천곡과 추천 이유가 필요합니다.")
    for x in d["location"]:
        check(x["basis"] in (["demo"] if d["is_demo"] else ["visit", "verified", "unknown"]), "위치·운영정보 근거 값이 올바르지 않습니다.")
        if x["basis"] == "verified":
            check(x.get("source") and x.get("checked_at"), "확인 정보(verified)에는 출처와 확인일이 필요합니다.")
    if not d["is_demo"]:
        names = set(d["available_filenames"])
        used = [d["hero"]["filename"]] + ([d["thumbnail_filename"]] if d["thumbnail_filename"] else []) + [m["filename"] for s in stories for m in s["media"]]
        check(all(x in names for x in used), "원고의 미디어 파일이 제공된 파일 목록에 없습니다.")


def _choice(v, opts, split=None):
    if v not in opts:
        return "미확인"
    xs = [("<b>" + esc(x) + "✔️</b>") if x == v else esc(x) for x in opts]
    return " / ".join(xs[:split]) + "<br/>" + " / ".join(xs[split:]) if split else " / ".join(xs)


def _review(r, fill):
    fees = r["fees"]

    def fee(v):
        return "미확인" if v is None else "무료 (0원)" if v == 0 else f"{v:,}원"

    cost = "일일권 " + fee(fees["day"])
    if fees["shoes"] is not None or fees["chalk"] is not None:
        cost += "<br/>암벽화 " + fee(fees["shoes"]) + " · 초크 " + fee(fees["chalk"])
    if r.get("fee_note"):
        cost += "<br/>" + esc(r["fee_note"])
    rows = [("입장료", cost), ("암장 크기", _choice(r["size"], SIZES, 3)), ("수건", _choice(r["towel"], ["유", "무"])),
            ("샤워실", _choice(r["shower"], ["유", "무"])), ("주차정보", esc(r["parking"] or "미확인").replace("\n", "<br/>")),
            ("벽 유형", esc(r["walls"] or "미확인").replace("\n", "<br/>"))]
    out = [fill("review_table", rows="".join(fill("review_row", label=esc(k), value=v) for k, v in rows))]
    colors = {"빨강": "🔴", "주황": "🟠", "노랑": "🟡", "초록": "🟢", "파랑": "🔵", "보라": "🟣", "검정": "⚫", "흰색": "⚪", "갈색": "🟤"}
    a = [esc(colors.get(x, x)) for x in r["difficulty"]]

    def mini(t):
        return '<span data-font-size="11" style="font-size:11px;color:#544638;">' + t + "</span>"

    diff = mini("EASY") + "　" + " → ".join(a[:4]) + ("<br/>" + " → ".join(a[4:]) if len(a) > 4 else "") + "　" + mini("HARD") if a else "미확인"
    if r.get("difficulty_note"):
        diff += "<br/>" + esc(r["difficulty_note"])
    v = r["types"]
    complete = all(x is not None for x in v.values())
    maximum = max(v.values()) if complete else None
    vs = []
    for key, label in [("static", "스태틱"), ("dynamic", "다이나믹"), ("balance", "밸런스")]:
        x = v[key]
        t = label + " " + ("미확인" if x is None else f"{x:g}%")
        vs.append("<b>" + t + "✔️</b>" if complete and maximum > 0 and x == maximum else t)
    typ = vs[0] + " · " + vs[1] + "<br/>" + vs[2]
    score = r["fun_score"]
    if score is None:
        stars = "평가 미입력"
    else:
        half = 1 if score % 1 else 0
        stars = ('<span style="color:#96816A;">' + "★" * int(score) + ("◐" if half else "") + "☆" * (5 - int(score) - half)
                 + "</span>　<b>" + f"{score:.1f} / 5" + "</b>")
    if r["fun_reason"]:
        stars += "<br/>" + esc(r["fun_reason"]).replace("\n", "<br/>")
    for key, val in [("암장 난이도", diff), ("암장 문제 유형", typ), ("개인 재미도 / 총평", stars)]:
        out.extend([fill("review_heading", text=key), fill("review_value", value=val)])
    out.append(fill("review_note", value="기준일: " + esc(r["visit_date"] or "미확인")
                    + "<br/>방문 당시 정보와 개인의 주관적 의견입니다.<br/>문제 유형 비중은 대략적인 체감치입니다."))
    return "".join(out)


def render(d: dict, k: Kit) -> str:
    validate(d)
    F, fill, lines, heading, insert = k.F, k.fill, k.lines, k.heading, k.insert
    p = []
    if d["is_demo"]:
        p.append(fill("note", text="※ 가상 원고 · 서식 테스트 전용 · 실제 게시 금지"))
    p.extend([fill("greeting", lines=lines(d["greeting"])), fill("intro", lines=lines(d["intro"])),
              insert({"photo": "대표 사진", "gif": "대표 GIF", "video": "대표 영상"}[d["hero"]["kind"]], d["hero"]["filename"]),
              heading("A R A E ' S   P I C K", "아래의 한눈에 보기", False), fill("review_subtitle", text="🧗 먼저 보는 암장 리뷰"),
              _review(d["review"], fill), heading("L O C A T I O N", "암장 위치 및 운영정보"), insert("네이버 지도", d["map_name"])])
    for x in d["location"]:
        p.append(fill("fact", label=esc(x["label"]), value=esc(x["value"] or "미확인")))
    for b in d["stories"]:
        if not is_cont(b):  # v0.9.5 이어지는 블록은 소제목 없이 앞 소제목 아래에 사진·문단만
            p.append(heading(b["label"], b["heading"]))
        p.extend(insert(m["role"], m["filename"]) for m in b["media"])
        p.append(fill("story", lines=k.story_lines(b)))
        if b.get("link"):
            p.append(fill("note", text=esc(b["link"])))
    p.extend([heading("A R A E ' S  R E V I E W", "🧗 아래의 한줄평", False), F["quote"], fill("verdict", lines=k.line(d["verdict"])), F["signature"],
              insert("썸네일 · 네이버 대표사진 지정", thumb_name(d)), heading("A R A E ' S  P I C K", "🎧 오늘의 아래 PICK", False)])
    m = d["music"]
    p.append(fill("pick_name", text=esc(m["track"] if m["state"] == "selected" else "미정 · 사용자 선택 예정")))
    if m["state"] == "selected":
        p.append(fill("pick_reason", lines=lines(m["reason"].split("\n"))))
    p.append(fill("tags", text=esc(" ".join(d["tags"]))))
    return k.wrap(d["title"], p)
