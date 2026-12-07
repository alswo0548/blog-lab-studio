"""07 일상 v1.0 렌더러 — 참조 renderer 그대로(require → check). 한눈에 보기·Q&A·별점 없음, HTML+TXT 함께 출력."""
from __future__ import annotations

import datetime
import re
from pathlib import Path

from ..kit import CardKit, check, esc

PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".avif", ".bmp")
VIDEO_EXT = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")


def _string(s) -> bool:
    return isinstance(s, str) and bool(s.strip()) and "\n" not in s and "\r" not in s


def _ls(xs) -> bool:
    return isinstance(xs, list) and bool(xs) and all(_string(s) for s in xs)


def _date(s) -> bool:
    try:
        return datetime.date.fromisoformat(s).isoformat() == s
    except (TypeError, ValueError):
        return False


def _filename(s) -> bool:
    return _string(s) and "/" not in s and "\\" not in s and s not in (".", "..")


def validate_input(i: dict) -> None:
    check(isinstance(i["demo"], bool), "demo 값이 참/거짓이 아닙니다.")
    check(isinstance(i["diary_text"], str) and i["diary_text"].strip(), "일상 글(자유 입력)이 비어 있습니다.")
    check(_date(i["diary_date"]), "날짜 형식(YYYY-MM-DD)이 올바르지 않습니다.")
    check(i["keyword_mode"] in ("auto", "manual"), "키워드 방식은 auto 또는 manual 이어야 합니다.")
    check(i["keyword_mode"] != "manual" or _string(i["keyword"]), "직접 입력 키워드가 비어 있습니다.")
    fs = i["media_files"]
    check(_ls(fs) and all(_filename(s) for s in fs) and len(set(fs)) == len(fs), "미디어 파일 이름이 올바르지 않거나 겹칩니다.")
    check(all(i[x] in fs for x in ("representative", "thumbnail_photo")), "대표사진·썸네일 사진은 제공 파일 중에서 골라야 합니다.")
    check(all(Path(i[x]).suffix.lower() in PHOTO_EXT for x in ("representative", "thumbnail_photo")), "대표사진·썸네일은 사진 파일이어야 합니다.")
    check(all(x in fs and isinstance(v, str) for x, v in i.get("optional_media_notes", {}).items()), "미디어 메모가 올바르지 않습니다.")


def validate(d: dict, i: dict | None = None) -> None:
    check(isinstance(d["demo"], bool), "demo 값이 참/거짓이 아닙니다.")
    check(_date(d["diary_date"]), "날짜 형식(YYYY-MM-DD)이 올바르지 않습니다.")
    k = d["keyword"]
    check(_string(k), "메인 키워드(keyword)가 비어 있습니다.")
    c = d["title_candidates"]
    check(len(c) == 5 and len({x["title"] for x in c}) == 5 and all(_string(x["title"]) and k in x["title"] and _string(x["reason"]) for x in c), "제목 후보는 서로 다른 5개(키워드·이유 포함)여야 합니다.")
    check(d["title"] in [x["title"] for x in c], "최종 제목은 제목 후보 중 하나여야 합니다.")
    check(_ls(d["greeting"]) and len(d["greeting"]) == 2 and d["greeting"][1] == "안녕하세요, 아래입니다.", "인사는 2줄이고 두 번째 줄은 ‘안녕하세요, 아래입니다.’여야 합니다.")
    check(_ls(d["intro"]) and " ".join(d["intro"]).count(k) == 1, "도입부에 메인 키워드가 정확히 1회 있어야 합니다.")
    fs = d["media_files"]
    check(_ls(fs) and all(_filename(s) for s in fs) and len(set(fs)) == len(fs), "미디어 파일 이름이 올바르지 않거나 겹칩니다.")
    check(d["representative"] in fs, "대표사진이 미디어 목록에 없습니다.")
    ts = d["thumbnail_selection"]
    check(ts["photo"] in fs and ts["date"] == d["diary_date"] and _string(ts["title"]) and (ts["subtitle"] == "" or _string(ts["subtitle"])), "썸네일 선택(사진·날짜·제목)이 올바르지 않습니다.")
    check(all(Path(x).suffix.lower() in PHOTO_EXT for x in (d["representative"], ts["photo"])), "대표사진·썸네일은 사진 파일이어야 합니다.")
    check(_filename(d["thumbnail"]) and d["thumbnail"] not in fs, "생성할 썸네일 파일 이름이 올바르지 않습니다(제공 사진과 달라야 함).")
    ss = d["stories"]
    check(bool(ss) and ss[0]["kind"] == "representative" and ss[0]["file"] == d["representative"], "첫 이야기는 대표사진 블록이어야 합니다.")
    n = sum(" ".join(s["lines"]).count(k) for s in ss if s["kind"] != "text")
    check(1 <= n <= 2, f"사진 아래 이야기의 메인 키워드는 1~2회여야 합니다(지금 {n}회).")
    used = set()
    for no, s in enumerate(ss):
        t, file = s["kind"], s["file"]
        check(t in ("representative", "photo", "gif", "video", "text") or (d["demo"] and t == "placeholder"), f"이야기 {no + 1}: 종류가 올바르지 않습니다.")
        check((s["heading"] == "" and s["label"] == "") or (_string(s["heading"]) and _string(s["label"])), f"이야기 {no + 1}: 소제목과 레이블은 함께 있거나 함께 비어야 합니다.")
        check(no == 0 or t != "representative", "대표사진 블록이 두 번 나옵니다.")
        check(no != 0 or s["heading"] == s["label"] == "", "대표사진 블록에는 소제목을 붙이지 않습니다.")
        check(no != 1 or _string(s["heading"]), "두 번째 블록(첫 에피소드)에는 소제목이 필요합니다.")
        if t in ("representative", "photo", "gif", "video"):
            check(file in fs and file not in used, f"이야기 {no + 1}: 모르는 파일이거나 같은 파일을 다시 씁니다.")
            used.add(file)
            ext = Path(file).suffix.lower()
            check(t != "gif" or ext == ".gif", f"이야기 {no + 1}: GIF 확장자가 아닙니다.")
            check(t != "video" or ext in VIDEO_EXT, f"이야기 {no + 1}: 영상 확장자가 아닙니다.")
            check(t != "photo" or ext in PHOTO_EXT, f"이야기 {no + 1}: 사진 확장자가 아닙니다.")
        elif t == "text":
            check(file == "", f"이야기 {no + 1}: 글 블록에는 파일이 없어야 합니다.")
        else:
            check(re.fullmatch(r"\d{2}", file), "가상 자리 표시 번호가 올바르지 않습니다.")
        check(_ls(s["lines"]) and len(s["lines"]) <= 6, f"이야기 {no + 1}: 본문은 1~6줄이어야 합니다.")
        h = s["highlight"]
        check(_string(h) and sum(x.count(h) for x in s["lines"]) == 1, f"이야기 {no + 1}: 강조 문구가 정확히 한 번 있어야 합니다.")
    check(_ls(d["closing"]) and _string(d["one_line"]) and _string(d["song"]) and _ls(d["song_reason"]) and len(d["song_reason"]) <= 2, "마무리·한줄평·추천곡이 필요합니다.")
    check(_ls(d["tags"]) and all(re.fullmatch(r"#[^\s#]+", x) for x in d["tags"]), "태그는 #으로 시작하고 공백이 없어야 합니다.")
    check(isinstance(d["sources"], list) and isinstance(d["review_notes"], list), "sources·review_notes 는 목록이어야 합니다.")
    check(not any(x in d for x in ("faq", "rating", "info_table")), "일상에는 Q&A·별점·정보 표를 쓰지 않습니다.")
    if i is not None:
        validate_input(i)
        check(d["demo"] == i["demo"] and d["diary_date"] == i["diary_date"] and set(fs) == set(i["media_files"])
              and d["representative"] == i["representative"] and ts["photo"] == i["thumbnail_photo"], "원고의 선택값이 사용자 입력과 다릅니다.")
        check(i["keyword_mode"] != "manual" or k == i["keyword"], "사용자가 직접 정한 키워드를 바꾸면 안 됩니다.")


def _marker(s: dict) -> str:
    if s["kind"] == "placeholder":
        return "사진 " + s["file"] + ": 추가 사진 미제공 / 검수용 자리"
    return {"photo": "사진", "gif": "GIF", "video": "영상"}[s["kind"]] + ": " + s["file"]


def render(d: dict, k: CardKit, i: dict | None = None) -> tuple[str, str]:
    validate(d, i)
    F, f, lines, media = k.F, k.fill, k.slines, k.media
    out = [f("greeting", lines=lines(d["greeting"])), f("intro", lines=lines(d["intro"])), media("사용자 지정 대표사진: " + d["representative"])]
    txt = [d["title"], "", "\n".join(d["greeting"]), "\n".join(d["intro"]), "[삽입 · 사용자 지정 대표사진: " + d["representative"] + "]"]
    for s in d["stories"]:
        if s["heading"]:
            out.append(f("heading", label=esc(s["label"]), heading=esc(s["heading"])))
            txt.extend([s["label"], s["heading"]])
        if s["kind"] not in ("text", "representative"):
            m = _marker(s)
            out.append(media(m))
            txt.append("[삽입 · " + m + "]")
        out.append(k.card_story(s, skip_empty=True))
        txt.append("\n".join(s["lines"]))
    out.extend([f("intro", lines=lines(d["closing"])), F["quote_header"], f("quote", text=esc(d["one_line"])), F["signature"],
                media("브랜드 썸네일: " + d["thumbnail"]), F["pick_header"], f("song", text=esc(d["song"])),
                f("song_reason", lines=lines(d["song_reason"])), f("tags", text=esc(" ".join(d["tags"])))])
    txt.extend(["\n".join(d["closing"]), "A R A E ' S  R E V I E W\n아래의 한줄평", d["one_line"], "— ARAE", "[삽입 · 브랜드 썸네일: " + d["thumbnail"] + "]",
                "A R A E ' S  P I C K\n🎧 오늘의 아래 PICK", d["song"], "\n".join(d["song_reason"]), " ".join(d["tags"])])
    notice = ("디자인 및 A 방식 복사 검수 전용 · 실제 일상 경험 미입력 · 추가 사진 01~03은 배치 확인용 자리이며 실제 파일이 아닙니다. 게시 금지."
              if d["demo"] else "발행 전 실제 미디어 삽입, 사실 및 모바일 검수 필요.")
    html_out = k.wrap_card(d["title"], out, esc(notice))
    return html_out, ("디자인 검수용 · 게시 금지\n\n" if d["demo"] else "") + "\n\n".join(txt) + "\n"
