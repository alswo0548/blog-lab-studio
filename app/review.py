"""원고 자동 검수. 카테고리 category.json 의 review 규칙(제작 기준의 '전달 전 확인' 항목)을 기계적으로 점검한다.

자동 검수는 형식·순서·파일명·줄 수만 확인한다. 사실 여부·문체는 사람이 확인해야 한다.

v0.4.0
- 소제목: Markdown(`## `) 소제목과 일반 텍스트 소제목(한 줄짜리 문단 + 바로 다음이 사진)을 모두 인식한다.
- 코너(오늘의 아래 PICK · 아래의 한줄평): `## `, 이모지, 공백, 굵게 표시 같은 표기 차이를 무시하고 글자로 비교한다.
- 지도 삽입 표시·주소·전화번호·정보 링크 문단은 ‘이야기 줄 수’에 넣지 않는다(실제 이야기 문단의 최대 줄 수는 그대로 검사).
- 추천곡·한줄평 코너는 본문(사진 필수) 검사에서 뺀다.
- 항목마다 code·approvable을 붙인다. approvable=False(필수 파일 누락·빈 원고)는 사용자 승인으로도 완료할 수 없다.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

MEDIA_RE = re.compile(r"^\[(사진|GIF|영상)\s*:\s*(.+?)\s*\]$")
TAG_LINE_RE = re.compile(r"^(#[^\s#]+\s*)+$")
MD_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
ZW = "​﻿ "

# 이야기 줄 수에서 빼는 정보 줄
MAP_RE = re.compile(r"^\[\s*(네이버\s*)?(지도|플레이스|place|map)[^\]]*\]", re.I)
LINK_ONLY_RE = re.compile(r"^(▶\s*)?\[[^\]]+\]\(\s*https?://[^)]+\)$")
URL_RE = re.compile(r"^(▶\s*)?(https?://|www\.)\S+$", re.I)
PHONE_RE = re.compile(r"(\d{2,4}[-.\s]\d{3,4}[-.\s]\d{4})|(\b1[5-9]\d{2}-\d{4}\b)")
INFO_PREFIX = ("📍", "☎", "📞", "⏰", "🕒", "🕐", "🅿", "🚗", "🗺", "🏠", "💰", "🔗")
INFO_LABEL_RE = re.compile(r"^(주소|전화|연락처|영업\s*시간|운영\s*시간|휴무|주차|위치|가격|입장료|홈페이지|예약)\s*[:：]")
YOUTUBE_RE = re.compile(r"^▶?\s*(youtube|유튜브)", re.I)

# 사용자 직접 승인 가능 여부(코드별). 여기 없는 코드는 승인 불가(완료 차단).
APPROVABLE = {
    "title_bracket", "thumb_slot", "greeting_lines", "greeting_keyword", "intro_tags", "lead_photo", "media_marker",
    "media_excluded", "no_media", "pick_missing", "oneliner_missing", "corner_order", "pick_content", "bottom_tags_missing",
    "bottom_tags_position", "bottom_tags_dup", "no_headings", "story_lines", "story_no_photo", "closing_photo",
    "long_lines", "bold_missing", "media_run",
}
GROUP = {  # 화면 묶음
    "title_bracket": "제목·인사", "thumb_slot": "사진 배치", "greeting_lines": "제목·인사", "greeting_keyword": "제목·인사",
    "intro_tags": "태그", "lead_photo": "사진 배치", "media_marker": "사진 배치", "media_excluded": "사진 배치",
    "no_media": "사진 배치", "pick_missing": "추천곡 코너", "oneliner_missing": "한줄평", "corner_order": "추천곡 코너",
    "pick_content": "추천곡 코너", "bottom_tags_missing": "태그", "bottom_tags_position": "태그", "bottom_tags_dup": "태그",
    "no_headings": "소제목", "story_lines": "이야기 줄 수", "story_no_photo": "사진 배치", "closing_photo": "사진 배치",
    "long_lines": "모바일 줄바꿈", "bold_missing": "굵은 글씨", "media_run": "사진 배치", "empty": "필수 원고", "media_unregistered": "필수 파일",
}


def _clean(line: str) -> str:
    return line.strip().strip(ZW).strip()


def norm_text(t: str) -> str:
    """표기 차이(## · 이모지 · 공백 · 굵게 · 문장부호 · 대소문자)를 무시한 비교용 글자"""
    t = re.sub(r"^#{1,6}\s*", "", t or "")
    t = unicodedata.normalize("NFKC", t)
    return "".join(ch for ch in t if unicodedata.category(ch)[0] in ("L", "N")).lower()


def manuscript_hash(text: str) -> str:
    return hashlib.sha1((text or "").replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()[:16]


def _is_strong_info(t: str) -> bool:
    return bool(MAP_RE.match(t) or LINK_ONLY_RE.match(t) or URL_RE.match(t) or t.startswith(INFO_PREFIX)
                or INFO_LABEL_RE.match(t) or (PHONE_RE.search(t) and len(t) <= 40) or YOUTUBE_RE.match(t))


def review(manuscript: str, rules: dict, media_names: set[str], excluded_names: set[str]) -> dict:
    items: list[dict] = []

    def add(level, code, msg, line=None):
        items.append({"level": level, "code": code, "message": msg, "line": line, "approvable": code in APPROVABLE,
                      "group": GROUP.get(code, "기타"),
                      "key": f"{code}:{line or 0}:{hashlib.sha1(msg.encode('utf-8')).hexdigest()[:8]}"})

    raw = (manuscript or "").replace("\r\n", "\n").split("\n")
    # 문단 번호(빈 줄로 나뉨)를 함께 기록한다
    els: list[tuple[int, str, int]] = []
    para = 0
    prev_blank = True
    for i, t in enumerate(raw):
        c = _clean(t)
        if not c:
            prev_blank = True
            continue
        if prev_blank:
            para += 1
        prev_blank = False
        els.append((i + 1, c, para))
    if not els:
        add("error", "empty", "원고가 비어 있습니다.")
        return _result(items, [], [], [], 0)

    pick_h = rules.get("pick_heading") or "🎧 오늘의 아래 PICK"
    one_h = rules.get("oneliner_heading") or "아래의 한줄평"
    pick_key, one_key = norm_text(pick_h), norm_text(one_h)

    def is_media(t):
        return bool(MEDIA_RE.match(t))

    def is_tag(t):
        return bool(TAG_LINE_RE.match(t))

    def is_pick(t):
        n = norm_text(t.replace("**", ""))
        return bool(pick_key) and n == pick_key

    def is_one(t):
        n = norm_text(t.replace("**", ""))
        return bool(one_key) and n == one_key

    # 문단별 줄
    paras: dict[int, list[str]] = {}
    for _, t, p in els:
        paras.setdefault(p, []).append(t)
    info_paras = {p for p, ls in paras.items()
                  if any(_is_strong_info(x) for x in ls) and all(_is_strong_info(x) or len(x.replace("**", "")) <= 25 for x in ls)
                  and not any(is_media(x) or is_tag(x) for x in ls)}

    def is_info(k):
        _, t, p = els[k]
        return p in info_paras or _is_strong_info(t)

    md_mode = any(MD_HEADING_RE.match(t) and not is_tag(t) for _, t, _ in els)

    def plain_heading(k: int) -> bool:
        """일반 텍스트 소제목: 한 줄짜리 문단, 짧고 문장부호로 끝나지 않으며, 다음 요소가 사진"""
        _, t, p = els[k]
        if len(paras[p]) != 1 or is_media(t) or is_tag(t) or is_info(k):
            return False
        s = t.replace("**", "").strip()
        if not s or len(s) > 30 or s[-1] in ".!?~…,;:)ㅋㅎ" or s.startswith(("[", "-", "*", "▶")):
            return False
        return k + 1 < len(els) and is_media(els[k + 1][1])

    def is_heading(k: int) -> bool:
        t = els[k][1]
        if is_pick(t) or is_one(t):
            return True
        if md_mode:
            return bool(MD_HEADING_RE.match(t)) and not is_tag(t)
        return plain_heading(k)

    # 1. 제목
    ln, title = els[0][0], els[0][1]
    if rules.get("title_bracket") and not re.match(r"^\[[^\]]+\]", re.sub(r"^#{1,6}\s*", "", title)):
        add("error", "title_bracket", "첫 줄 제목이 [분류] 대괄호로 시작하지 않습니다.", ln)
    idx = 1
    if idx < len(els) and els[idx][1] in ("[썸네일]", "[썸네일 자리]"):
        idx += 1
    elif rules.get("thumb_slot") == "any":  # v0.9.0 제작 기준: 승인 디자인의 썸네일 위치(본문 아래)도 허용
        if not any(t in ("[썸네일]", "[썸네일 자리]") for _, t, _ in els):
            add("warn", "thumb_slot", "원고에 [썸네일] 자리가 없습니다.", els[0][0])
    else:
        add("warn", "thumb_slot", "제목 다음 줄에 [썸네일] 자리가 없습니다(맨 위 썸네일 배치 확인).", els[0][0])

    # 2. 시작 인사
    greet = []
    if rules.get("greeting_paragraph"):  # v0.9.0 제작 기준: 인사는 첫 문단만, 이어지는 도입 문단은 인사가 아님
        gp = els[idx][2] if idx < len(els) else None
        while idx < len(els) and els[idx][2] == gp and not is_tag(els[idx][1]) and not is_media(els[idx][1]):
            greet.append(els[idx])
            idx += 1
        while idx < len(els) and not is_tag(els[idx][1]) and not is_media(els[idx][1]) and not MD_HEADING_RE.match(els[idx][1]):
            idx += 1  # 도입 문단(대표사진 앞)
    else:
        while idx < len(els) and not is_tag(els[idx][1]) and not is_media(els[idx][1]):
            greet.append(els[idx])
            idx += 1
    n = rules.get("greeting_lines")
    if n and len(greet) != n:
        add("error", "greeting_lines", f"시작 인사·자기소개는 정확히 {n}줄이어야 합니다(현재 {len(greet)}줄).", greet[0][0] if greet else None)
    kw = rules.get("greeting_keyword")
    if kw and not any(kw in t for _, t, _ in greet):
        add("error", "greeting_keyword", f"시작 인사에 ‘{kw}’가 없습니다.", greet[0][0] if greet else None)

    # 3. 도입 태그
    tags = []
    tag_start = els[idx][0] if idx < len(els) else None
    while idx < len(els) and is_tag(els[idx][1]):
        tags += re.findall(r"#[^\s#]+", els[idx][1])
        idx += 1
    want = rules.get("intro_tags")
    if want and len(tags) != want:
        add("error", "intro_tags", f"도입 태그가 정확히 {want}개가 아닙니다(현재 {len(tags)}개).", tag_start)

    # 4. 대표사진
    if rules.get("lead_photo", True) and (idx >= len(els) or not is_media(els[idx][1])):
        add("error", "lead_photo", "도입 태그 바로 다음에 대표사진(미디어) 1장이 없습니다.", els[idx][0] if idx < len(els) else None)

    # 5. 미디어 파일명 대조
    used = []
    for ln, t, _ in els:
        m = MEDIA_RE.match(t)
        if m:
            kind, name = m.groups()
            if kind not in (rules.get("media_markers") or ["사진", "GIF", "영상"]):
                add("warn", "media_marker", f"이 카테고리에서 쓰지 않는 미디어 표기입니다: [{kind}: …]", ln)
            if name not in media_names:
                add("error", "media_unregistered", f"등록되지 않은 파일명입니다: {name}", ln)
            elif name in excluded_names:
                add("error", "media_excluded", f"‘전체 제외’로 표시한 파일을 사용했습니다: {name}", ln)
            used.append(name)
    if not used:
        add("error", "no_media", "원고에 사진 삽입 위치([사진: 파일명])가 하나도 없습니다.")

    # 6. 코너 순서와 하단 태그
    pick_i = next((k for k, (_, t, _) in enumerate(els) if is_pick(t)), None)
    one_i = next((k for k, (_, t, _) in enumerate(els) if is_one(t)), None)
    if pick_i is None and rules.get("require_pick", True):
        add("error", "pick_missing", f"‘{pick_h}’ 코너가 없습니다.")
    if one_h and one_i is None:
        add("error", "oneliner_missing", f"‘{one_h}’ 코너가 없습니다.")
    order = rules.get("corner_order", "pick_first")  # v0.9.0: 제작 기준마다 승인 순서가 다름(맛집 v1.3 등은 한줄평 → PICK)
    if pick_i is not None and one_i is not None and order == "pick_first" and one_i < pick_i:
        add("error", "corner_order", "한줄평이 추천곡보다 먼저 나옵니다(추천곡 → 한줄평 순서).", els[one_i][0])
    if pick_i is not None and one_i is not None and order == "oneliner_first" and pick_i < one_i:
        add("error", "corner_order", "추천곡이 한줄평보다 먼저 나옵니다(이 제작 기준은 한줄평 → 추천곡 순서).", els[pick_i][0])
    if pick_i is not None:
        end = one_i if one_i is not None and one_i > pick_i else len(els)
        after = [t for _, t, _ in els[pick_i + 1:end]
                 if not is_tag(t) and not LINK_ONLY_RE.match(t) and not URL_RE.match(t) and not YOUTUBE_RE.match(t)]
        if len(after) < 2:
            add("warn", "pick_content", "추천곡 코너에 ‘가수 – 곡명’과 설명 1~2줄이 있는지 확인하세요.", els[pick_i][0])
    last_tags = []
    k = len(els) - 1
    while k >= 0 and is_tag(els[k][1]):
        last_tags = re.findall(r"#[^\s#]+", els[k][1]) + last_tags
        k -= 1
    if rules.get("bottom_tags_last"):
        if not last_tags:
            add("error", "bottom_tags_missing", "원고의 마지막 요소가 하단 해시태그 묶음이 아닙니다.", els[-1][0])
        elif one_i is not None and k < one_i and order != "oneliner_first":
            add("error", "bottom_tags_position", "하단 태그가 한줄평 뒤에 따로 있어야 합니다.", els[-1][0])
        dup = sorted({t for t in last_tags if last_tags.count(t) > 1})
        if dup:
            add("error", "bottom_tags_dup", "하단 태그 안에 중복이 있습니다: " + " ".join(dup), els[-1][0])

    # 7. 본문 블록: 소제목·사진·사진 아래 줄 수 (추천곡·한줄평 코너와 하단 태그는 본문이 아님)
    corner = [x for x in (pick_i, one_i) if x is not None]
    body_end = min(corner) if corner else (k + 1 if last_tags else len(els))
    body_idx = list(range(idx, body_end))
    heads = [j for j in body_idx if is_heading(j)]
    # v0.9.5 전체 카테고리 공통: 사진·GIF·영상 연속 최대 2개(제작 기준 원고 포함 — 승인 가능한 경고, 원고를 막거나 지우지 않음)
    run_m, run_at = 0, None
    for j in body_idx + [None]:
        if j is not None and is_media(els[j][1]):
            run_m, run_at = run_m + 1, run_at or els[j][0]
            continue
        if run_m >= 3:
            add("warn", "media_run", f"사진·미디어가 {run_m}개 연속입니다(연속 최대 2개 — 사진은 줄이지 말고 사이에 이어지는 문단을 넣으세요).", run_at)
        run_m, run_at = 0, None
    if not rules.get("body_checks", True):
        # v0.9.0 제작 기준 원고: 이야기 블록 줄 수·강조·사진 배치는 스펙 검수(JSON)가 더 엄격히 확인했으므로 여기서 다시 보지 않는다
        return _result(items, used, tags, last_tags, len(heads))
    if not heads:
        add("warn", "no_headings", "소제목이 없습니다(## 소제목 또는 사진 바로 위 한 줄 소제목).")
    maxl = rules.get("max_lines_after_media") or 6
    run, run_start, has_media = 0, None, False

    def flush():
        if run > maxl and has_media:
            add("error", "story_lines", f"사진 아래 이야기가 {run}줄입니다(최대 {maxl}줄 · 지도·주소·전화·링크 줄은 세지 않음).", run_start)
        elif run and not has_media:
            add("warn", "story_no_photo", f"사진 없는 이야기 블록이 있습니다({run}줄).", run_start)

    for j in body_idx:
        ln, t, _ = els[j]
        if is_media(t) or is_heading(j):
            flush()
            run, run_start = 0, None
            has_media = is_media(t)
            continue
        if is_info(j) or is_tag(t):
            continue  # 지도·장소 정보·링크는 이야기 줄이 아니다(블록도 끊지 않음)
        if run == 0:
            run_start = ln
        run += 1
    flush()
    if heads:
        last_h = heads[-1]
        if not any(is_media(els[j][1]) for j in range(last_h + 1, body_end)):
            add("error", "closing_photo", "마무리 소제목 아래에 사진이 없습니다.", els[last_h][0])

    # 8. 모바일 줄 길이
    mx = rules.get("max_line_chars")
    if mx:
        long_lines = [els[j][0] for j in body_idx
                      if not (is_media(els[j][1]) or is_heading(j) or is_tag(els[j][1]) or is_info(j) or els[j][1].startswith("["))
                      and len(els[j][1].replace("**", "")) > mx]
        if long_lines:
            add("warn", "long_lines", f"한 줄이 {mx}자를 넘는 줄 {len(long_lines)}개 (모바일 줄바꿈 기준): {', '.join(map(str, long_lines[:8]))}행",
                long_lines[0])

    # 9. 굵게 강조
    if rules.get("require_bold") and "**" not in "\n".join(els[j][1] for j in body_idx if not is_heading(j)):
        add("error", "bold_missing", "본문 안에 굵은글씨(**강조**) 표시가 없습니다.")

    return _result(items, used, tags, last_tags, len(heads))


def _result(items, used, tags, last_tags, nheads) -> dict:
    errors = sum(1 for i in items if i["level"] == "error")
    warns = sum(1 for i in items if i["level"] == "warn")
    blocking = sum(1 for i in items if not i["approvable"])
    return {"errors": errors, "warnings": warns, "blocking": blocking, "items": items, "used_media": used,
            "intro_tags": tags, "bottom_tags": last_tags, "headings": nheads}
