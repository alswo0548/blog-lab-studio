"""재사용 콘텐츠 v1.0(5종) 렌더러 — 참조 renderer 그대로(require → check).

실제 원고(is_demo=false)는 게시 완료 원본(source_posts, status=published)만 쓰고, 미디어·링크는 원본 목록에 있는 것만 허용.
맛집 TOP5는 순위가 아니며 고정 안내문을 넣는다. AI 설명 이미지는 04·05에서만, 캡션 고정.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from ..kit import Kit, check, check_thumb_field, esc, keyword_count as kc, thumb_name

AI_CAPTION = "※ 이 이미지는 AI로 제작되었습니다."
TYPES = {"01_food_top5": "지역 맛집 TOP 5", "02_time": "오전·오후에 가볼 만한 곳", "03_rain": "비 오는 날 가볼 만한 곳",
         "04_caution": "해외여행 주의사항 5가지", "05_tips": "여행지 꿀팁 5가지"}
COLS = {"01_food_top5": ("추천 맛집", "추천 포인트", "F O O D  P I C K"), "02_time": ("추천 장소", "추천 포인트", "T I M E  P I C K"),
        "03_rain": ("추천 장소", "우천 시 추천 포인트", "R A I N Y  D A Y"), "04_caution": ("주의사항", "예방 포인트", "T R A V E L  C A U T I O N"),
        "05_tips": ("꿀팁", "활용 포인트", "T R A V E L  T I P")}
RANK_RE = re.compile(r"\d+\s*위|[일이삼사오]위|최고 순위|추천 순위")


def _validate_block(b: dict, name: str) -> None:
    check(1 <= len(b["lines"]) <= 6, f"{name}: 본문은 1~6줄이어야 합니다.")
    x = b["highlight"]
    check(bool(x.strip()) and sum(t.count(x) for t in b["lines"]) == 1 and len(x) < len("".join(b["lines"])), f"{name}: 강조 문구가 정확히 한 번 있어야 합니다.")


def valid_url(u: str) -> bool:
    a = urlparse(u)
    return a.scheme == "https" and a.netloc.lower() in ("blog.naver.com", "m.blog.naver.com") and bool(re.fullmatch(r"/[^/]+/\d+/?", a.path))


def validate(d: dict) -> None:
    t = d["type"]
    check(t in TYPES, "재사용 콘텐츠 종류가 올바르지 않습니다.")
    k = d["main_keyword"]
    check(bool(k.strip()), "메인 검색 키워드가 비어 있습니다.")
    check(d["main_keyword_source"] in (("demo",) if d["is_demo"] else ("user", "ai_delegated")), "메인 키워드 출처는 user 또는 ai_delegated 여야 합니다.")
    check(kc(d["title"], k) >= 1 and kc(" ".join(d["intro"]), k) == 1, "제목에 키워드가 있고 도입부에는 정확히 1회 있어야 합니다.")
    check(len(d["greeting"]) == 2 and "아래입니다" in d["greeting"][1], "인사는 2줄이고 두 번째 줄에 ‘아래입니다’가 있어야 합니다.")
    c = d["title_candidates"]
    check(len(c) == 5 and len({a["title"] for a in c}) == 5 and all(a["reason"] and kc(a["title"], k) >= 1 for a in c) and d["title"] in [a["title"] for a in c],
          "제목 후보는 서로 다른 5개(키워드·이유 포함)이고 최종 제목은 그중 하나여야 합니다.")
    its = d["items"]
    check(bool(its) and len(its) == d["target_count"], "항목 수가 목표 개수와 다릅니다.")
    check(len({x["id"] for x in its}) == len(its) and len({x["name"] for x in its}) == len(its), "항목이 겹칩니다.")
    if t in ("01_food_top5", "04_caution", "05_tips") and len(its) != 5:
        check(d["count_change_approved"], "5개가 아니면 사용자가 개수 변경을 승인해야 합니다.")
    if t == "02_time":
        check(d["period"] in ("오전", "오후"), "오전·오후 중 하나만 골라야 합니다.")
        period = d["period"]
        other = "오후" if period == "오전" else "오전"
        check(all(period in x and other not in x for x in [d["title"], d["thumbnail_subtitle"]] + [a["title"] for a in c]),
              f"제목·썸네일 부제에는 ‘{period}’만 있어야 합니다.")
        check(all(x["facts"].get("추천 시간대") == period for x in its), f"모든 장소의 추천 시간대가 ‘{period}’여야 합니다.")
    if t == "01_food_top5":
        check("ranking_approved" not in d, "맛집 TOP5에는 순위 항목을 둘 수 없습니다.")
        texts = [d["title"]] + [a["title"] for a in c] + [v for b in its for v in [b["name"], b["summary"], *b["lines"]]]
        check(not any(RANK_RE.search(x) for x in texts), "맛집 TOP5는 순위가 아닙니다(‘1위’·‘추천 순위’ 같은 표현 금지).")
    for m in [d["hero_media"]] + [m for b in its + [d["closing"]] for m in b.get("media", [])]:
        check(m.get("kind") in ("real", "ai_explanation"), "미디어 종류는 real 또는 ai_explanation 이어야 합니다.")
        if m["kind"] == "ai_explanation":
            check(t in ("04_caution", "05_tips"), "AI 설명 이미지는 해외 주의사항·여행 꿀팁에서만 쓸 수 있습니다.")
            check(m.get("source_id") is None and m.get("caption") == AI_CAPTION and m.get("generation_prompt") and m.get("filename") and m.get("role") == "AI 설명 이미지",
                  f"AI 설명 이미지에는 캡션 ‘{AI_CAPTION}’과 생성 지시가 필요합니다.")
    check(d["hero_media"]["filename"] == d["hero_filename"], "대표 미디어와 대표사진 파일이 다릅니다.")
    n = kc(" ".join(y for x in its + [d["closing"]] for y in x["lines"]), k)
    check(1 <= n <= 2, f"본문 메인 키워드는 1~2회여야 합니다(지금 {n}회).")
    for b in its + [d["closing"]]:
        _validate_block(b, b.get("name") or "마무리")
    check(all(x["media"] for x in its), "모든 항목에 미디어가 필요합니다.")
    check(bool(d["hero_filename"]), "필수 항목이 비어 있습니다: 대표사진(hero_filename).")
    check_thumb_field(d)  # v0.9.4: 썸네일 미확정("")이어도 원고는 따로 검수·가져옴
    check(bool(d["music"]["track"] and d["music"]["reason"]), "추천곡과 추천 이유가 필요합니다.")
    check(d["tags"] and all(v.startswith("#") and " " not in v for v in d["tags"]), "태그는 #으로 시작하고 공백이 없어야 합니다.")
    if not d["is_demo"]:
        check(d["candidate_review_approved"], "후보 검토를 사용자가 승인해야 합니다.")
        posts = d["source_posts"]
        check(posts and all(p["status"] == "published" for p in posts), "게시 완료된 원본만 쓸 수 있습니다.")
        check(len({p["id"] for p in posts}) == len(posts), "원본 ID가 겹칩니다.")
        by_id = {p["id"]: p for p in posts}
        used = set()
        for m in [d["hero_media"]] + d["closing"].get("media", []):
            if m["kind"] == "real":
                check(m["source_id"] in by_id and m["filename"] in by_id[m["source_id"]]["media_files"], "원본에 없는 미디어입니다.")
        for b in its:
            check(b["basis"] in ("experience", "verified", "mixed"), f"{b['name']}: 근거 값이 올바르지 않습니다.")
            check(b["source_ids"] and set(b["source_ids"]) <= set(by_id), f"{b['name']}: 원본 ID가 올바르지 않습니다.")
            check(b["evidence"], f"{b['name']}: 근거가 없습니다.")
            for e in b["evidence"]:
                check(e["claim"] and e["basis"] in ("experience", "verified", "user_confirmed"), f"{b['name']}: 근거 종류가 올바르지 않습니다.")
                check(e["basis"] != "verified" or (e.get("url", "").startswith("https://") and e.get("checked_at")), f"{b['name']}: 외부 확인 근거에는 주소와 확인일이 필요합니다.")
            for m in b["media"]:
                if m["kind"] == "ai_explanation":
                    key = ("generated", m["filename"])
                    check(key not in used, f"{b['name']}: 같은 미디어를 다시 씁니다.")
                    used.add(key)
                    continue
                check(m["source_id"] in by_id and m["filename"] in by_id[m["source_id"]]["media_files"], f"{b['name']}: 원본에 없는 미디어입니다.")
                key = (m["source_id"], m["filename"])
                check(key not in used, f"{b['name']}: 같은 미디어를 다시 씁니다.")
                used.add(key)
            for link in b["source_links"]:
                check(link["source_id"] in by_id and valid_url(link["url"]) and link["url"] == by_id[link["source_id"]].get("url"),
                      f"{b['name']}: 확인되지 않은 링크입니다(실제 게시물 주소만).")
            if t == "01_food_top5":
                check(b["basis"] in ("experience", "mixed") and any(e["basis"] in ("experience", "user_confirmed") for e in b["evidence"]),
                      f"{b['name']}: 실제 방문 근거가 필요합니다.")
            if t == "03_rain":
                check(b["facts"].get("실제 우천 방문 여부") in ("예", "아니오", "모름"), f"{b['name']}: 실제 우천 방문 여부가 필요합니다.")
    check(d["hero_filename"] is not None and isinstance(d["thumbnail_filename"], str), "대표사진·썸네일 파일 이름 칸이 없습니다.")


def _story(k: Kit, b: dict) -> str:
    return k.fill("story", lines=k.story_lines(b))


def _media_html(k: Kit, m: dict, hero: bool = False) -> str:
    role = ("사용자 지정 실제 가로 대표사진" if hero else m["role"]) if m["kind"] == "real" else ("AI 설명 이미지 · 가로 대표 이미지" if hero else "AI 설명 이미지")
    return k.insert(role, m["filename"]) + (k.fill("note", text=esc(m["caption"])) if m["kind"] == "ai_explanation" else "")


def render(d: dict, k: Kit) -> str:
    validate(d)
    F, fill, line, lines, h = k.F, k.fill, k.line, k.lines, k.heading
    t = d["type"]
    a, b, label = COLS[t]
    p = []
    if d["is_demo"]:
        p.append(fill("note", text="※ 가상 원고 · 디자인 및 복사 테스트 전용 · 실제 게시 금지"))
    p += [fill("greeting", lines=lines(d["greeting"])), fill("intro", lines=lines(d["intro"])), _media_html(k, d["hero_media"], True),
          h("A R A E ' S  P I C K", "아래의 한눈에 보기", False)]
    if t == "01_food_top5":
        n = len(d["items"])
        count = {1: "한", 2: "두", 3: "세", 4: "네", 5: "다섯"}.get(n, str(n))
        p.append(fill("note", text=esc(f"이번 TOP{n}는 실제 순위가 아닌, 제가 직접 방문했던 맛집 중 개인적으로 맛있었던 {count} 곳을 선정한 리스트입니다. 소개 순서와 추천 순위는 무관합니다.")))
    table = (F["menu_table"].replace(">메뉴</span>", ">" + esc(a) + "</span>").replace(">가격</span>", ">" + esc(b) + "</span>")
             .replace('width="65%"', 'width="45%"').replace('width="35%"', 'width="55%"'))
    row = F["menu_row"].replace('align="right"', 'align="center"').replace("text-align:right", "text-align:center")
    p.append(table.replace("{{rows}}", "".join(row.replace("{{name}}", esc(x["name"])).replace("{{price}}", esc(x["summary"])) for x in d["items"])))
    for i, x in enumerate(d["items"], 1):
        p.append(h(label, x["name"]) if t == "01_food_top5" else h(f"{label}  {i:02d}", f"{i:02d}. {x['name']}"))
        for fk, fv in x.get("facts", {}).items():
            p.append(fill("fact", label=esc(fk), value=esc(fv)))
        p += [_media_html(k, m) for m in x["media"]] + [_story(k, x)]
        for link in x["source_links"]:
            p.append(fill("note", text=f'<a style="color:#544638;font-size:11px" href="{esc(link["url"])}">{esc(link.get("label", "관련 방문 후기 바로가기"))}</a>'))
        if d["is_demo"] and i == 1:
            p.append(fill("note", text="[관련 기존 게시물 링크 · 실제 확인된 링크가 있을 때만 삽입]"))
    p.append(h("W R A P  U P", "마무리하며"))
    p.extend(_media_html(k, m) for m in d["closing"].get("media", []))
    p.append(_story(k, d["closing"]))
    p += [h("A R A E ' S  R E V I E W", "아래의 한줄평", False), F["quote"], fill("verdict", lines="<b>" + lines(d["verdict"]) + "</b>"), F["signature"],
          k.insert("재사용 콘텐츠 썸네일 · 1:1 · 네이버 대표사진 지정", thumb_name(d)), h("A R A E ' S  M U S I C", "🎧 오늘의 아래 PICK", False),
          fill("music", lines="<b>" + line(d["music"]["track"]) + "</b><br/>" + line(d["music"]["reason"])), fill("tags", text=esc(" ".join(d["tags"])))]
    return k.wrap(d["title"], p)
