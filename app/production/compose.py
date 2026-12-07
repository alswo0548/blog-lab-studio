"""v0.9.0 앱 합성 썸네일 — 승인 레이아웃·고정 글꼴·레터링 PNG로 실제 사진 위에 결정적으로 합성한다.

- 05 숙소(Pretendard)·06 제품(Pretendard)·07 일상(은 펜·은 펜흘림)·02/03 여행과 재사용 02~05(승인 레터링 PNG + 투명 레이아웃).
- 사진은 이 작업에 올린 실제 사진만(읽기만·비율 유지 크롭 — AI로 다시 그리지 않음). 결과는 새 썸네일 버전으로만 저장(기존 썸네일 불변).
- 글꼴이 없거나 해시가 다르면 만들지 않는다(대체 글꼴 금지). 여행 손글씨는 글꼴로 그리지 않고 레터링 PNG만 쓴다.
- 여행 썸네일은 저장되면 TH-01 ‘레터링 확인 필요’ 상태로 시작한다(사용자가 확인 항목을 모두 체크해야 확인됨).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .. import db, media
from . import fonts, lettering, thumb_daily, thumb_layout
from .kit import SpecError

KINDS = {
    "stay_review": "stay",
    "product_review": "product",
    "daily": "daily",
}

FIELDS = {
    "stay": [("name", "숙소명(큰 글씨)", "스테이 아래"), ("region_en", "오른쪽 위 지역 영문(예: JEJU)", "JEJU"),
             ("tagline", "크림 띠 한 줄 문구", "여행의 끝, 특별한 하룻밤"), ("address", "주소(핀 옆)", "")],
    "product": [("brand", "브랜드명", ""), ("product", "제품명(강조 띠)", ""), ("reason", "구매·사용 이유(위 띠)", ""),
                ("subtitle", "부제(아래)", ""), ("color", "제품 대표색(#RRGGBB)", "#C75123")],
    "daily": [("date", "날짜(YYYY. MM. DD.)", ""), ("title", "제목", ""), ("subtitle", "부제", "")],
    "travel": [("region_en", "오른쪽 위 지역 영문(예: MOKPO)", "")],
}
PHOTOS = {"stay": ["위(외관)", "아래(객실)"], "product": ["제품 사진"], "daily": ["사진"],
          "travel": ["왼쪽 위", "오른쪽 위", "아래"]}
FONT_SET = {"stay": "pretendard", "product": "pretendard", "daily": "daily", "travel": "pretendard"}


def kind_of(job: dict) -> str | None:
    if lettering.applies(job):
        return "travel"
    return KINDS.get(job.get("category_id"))


def _photos(job: dict) -> list[dict]:
    from .. import media_use
    rows = db.q("SELECT * FROM media WHERE job_id=? AND kind='image' AND excluded=0 ORDER BY sort, id", (job["id"],))
    rows = media_use.filter_rows(job["id"], rows, "blog")  # v1.0.2(FIX-02): 썸네일 합성에 블로그 금지 자료를 쓰지 않는다
    return [{"id": m["id"], "name": m["original_name"], "part": m["part"], "available": media.available(m)} for m in rows]


def _letterings(job: dict) -> list[dict]:
    """여행 레터링 후보: 이번 결과/레터링/(AI가 따로 만든 것) → 보관함(승인됨) → 승인 예시(목포·1박 2일)."""
    out = []
    for f in lettering.list_result_letterings(job):
        out.append({"src": f"result:{f['name']}", "kind": f["kind"], "text": f["text"], "label": "이번 결과(확인 전)"})
    for e in lettering.library():
        out.append({"src": f"lib:{e['file']}", "kind": e.get("kind", ""), "text": e.get("text", ""), "label": "보관함(승인됨)"})
    for k, v in thumb_layout.travel_layout("travel-v1")["lettering"].items():  # 승인 예시 레터링(목포) 파일은 v1 자산
        out.append({"src": f"asset:{v['file']}", "kind": k, "text": v["text"], "label": "승인 예시 레터링"})
    return out


def _lettering_text(src: str) -> str:
    """레터링 글자(여행 썸네일 v2 크기 규칙의 글자 수) — 보관함은 기록된 글자, 그 밖은 파일 이름 ‘지역명_<글자>’."""
    kind, _, name = (src or "").partition(":")
    if kind == "lib":
        return next((str(e.get("text") or "") for e in lettering.library() if e.get("file") == name), "")
    return lettering.kind_text(Path(name).name)[1] if lettering.kind_text(Path(name).name)[0] else ""


def _lettering_path(job: dict, src: str) -> Path:
    from .. import package
    kind, _, name = (src or "").partition(":")
    if kind == "asset":
        p = (thumb_layout.TRAVEL_DIR / name).resolve()
        base = thumb_layout.TRAVEL_DIR.resolve()
    elif kind == "lib":
        p = (lettering.lib_dir() / name).resolve()
        base = lettering.lib_dir().resolve()
    elif kind == "result":
        st = db.jload(job.get("gen_state") or "{}") or {}
        if not st.get("run"):
            raise SpecError("이번 회차 결과가 없습니다.")
        base = (package.run_dir(job["id"], st["run"]) / "결과").resolve()
        p = (base / name).resolve()
    else:
        raise SpecError("레터링을 고르세요.")
    if base not in p.parents or not p.is_file() or p.suffix.lower() != ".png":
        raise SpecError(f"레터링 파일을 찾을 수 없습니다: {name}")
    return p


TRAVEL_SEL = ("top_left", "top_right", "bottom")


def suggestions(job: dict) -> dict:
    """v0.9.4 여행: 이번 회차 구조화 원고(content_N편.json)의 thumbnail_selection(AI 가 고른 실제 사진 3장·영문 지역명·레터링)을
    합성 창의 기본값으로. 자동 저장하지 않는다(사용자가 미리보기 후 저장). 사진·레터링 파일이 실제로 있을 때만 채운다.
    고른 값이 없으면 이번 결과 레터링이 종류마다 하나뿐일 때만 그 레터링을 기본값으로."""
    from .. import package
    from . import flow
    if kind_of(job) != "travel":
        return {}
    st = db.jload(job.get("gen_state") or "{}") or {}
    if not st.get("run"):
        return {}
    res = package.run_dir(job["id"], st["run"]) / "결과"
    let = {f["name"]: f for f in lettering.list_result_letterings(job)}
    one = {}
    for k in ("region", "subtitle"):
        xs = [n for n, f in let.items() if f["kind"] == k]
        if len(xs) == 1:
            one[k] = "result:" + xs[0]
    by_name = {}
    for p in _photos(job):
        by_name[p["name"]] = p["id"]
        by_name[package.safe_name(p["name"])] = p["id"]
    out = {}
    for f in sorted(res.glob("content*.json")) if res.is_dir() else []:
        m = flow.JSON_RE.match(f.name)
        if not m:
            continue
        part = int(m.group(1) or 1)
        try:
            d, _ = flow.load_content(f.read_bytes())
        except (OSError, ValueError):
            continue
        sel = d.get("thumbnail_selection") if isinstance(d, dict) else None
        sug = {"source": "default", "region_lettering": one.get("region", ""), "subtitle_lettering": one.get("subtitle", "")}
        if isinstance(sel, dict):
            ids = [by_name.get(Path(str(sel.get(k) or "")).name) for k in TRAVEL_SEL]
            if all(ids):
                sug["photos"] = ids
            if isinstance(sel.get("region_en"), str) and sel["region_en"].strip():
                sug["region_en"] = sel["region_en"].strip().upper()
            for k in ("region_lettering", "subtitle_lettering"):
                n = str(sel.get(k) or "").replace("\\", "/").removeprefix("결과/")
                if n in let:
                    sug[k] = "result:" + n
            sug["source"] = "ai_selection"
        out[str(part)] = sug
    return out


def travel_part_label(job: dict, part: int) -> str | None:
    """v0.9.5 국내여행 분할 게시물 편수 표시(승인 해외여행 예시의 파란 테이프) — 여러 편이면 ‘N편’, 한 편짜리 글은 None(표시 없음).
    편수 = 이 작업의 원고 편(가져온 원고)·이번 편 번호·질문지 요청 편수 중 가장 큰 값. 여행 일차가 아니라 게시물 편 번호.
    해외여행은 편수가 아니라 일차를 표시한다(travel_day_label)."""
    from .. import package
    if job.get("category_id") != "domestic_travel":
        return None
    parts = {r["part"] for r in db.q("SELECT DISTINCT part FROM drafts WHERE job_id=?", (job["id"],))} | {int(part)}
    try:
        exp = package.expected_posts(job) or {}
    except Exception:  # noqa: BLE001 — 질문지를 읽지 못해도 원고 편수로 판단
        exp = {}
    n = max(len(parts), max(parts), int(exp.get("exact") or 0), int(exp.get("min") or 0))
    return f"{int(part)}편" if n >= 2 else None



def _days_of(d) -> set[int]:
    """구조화 원고(해외여행) days[].day — 양의 정수만."""
    out = set()
    for x in (d.get("days") if isinstance(d, dict) else None) or []:
        v = x.get("day") if isinstance(x, dict) else None
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            out.add(v)
    return out


def overseas_day(job: dict, part: int) -> tuple[int | None, str]:
    """해외여행 게시물(편)의 실제 여행 일차와 근거. 스펙: ‘1일차 = 독립 게시물 1개 + 썸네일 1개’ — 편 번호를 일차로 쓰지 않는다.
    ① 이 편 최신 원고의 보관 구조화 원고 days[].day → ② 이번 회차 결과 content(_N편).json days[].day →
    ③ 질문지: 작성한 일차 시트가 1일차부터 빠짐없이 이어질 때만 n번째 편 = n일차(작성 일차 = 게시물 순서가 그대로일 때).
    한 편에 일차가 여러 개이거나 근거가 없으면 (None, 사유)."""
    from .. import package
    from ..media import results_dir
    from . import flow
    part = int(part)
    docs = []
    row = db.q1("SELECT manuscript FROM drafts WHERE job_id=? AND part=? ORDER BY version DESC, id DESC LIMIT 1", (job["id"], part))
    store = results_dir(job["id"]) / flow.STORE_SUB
    exact = store / f"{part}편_{flow.manuscript_key(row['manuscript'])}.json" if row else None
    # 최신 원고의 구조화 원고, 원고를 직접 고쳐 연결이 끊겼으면 이 편의 보관본 전체(모두 같은 일차일 때만 인정)
    files = [exact] if exact and exact.is_file() else (sorted(store.glob(f"{part}편_*.json")) if store.is_dir() else [])
    kept = set()
    for f in files:
        try:
            kept |= _days_of(json.loads(f.read_text(encoding="utf-8")).get("data"))
        except (OSError, ValueError, AttributeError):
            continue
    if kept:
        docs.append(("보관 구조화 원고", {"days": [{"day": d} for d in sorted(kept)]}))
    st = db.jload(job.get("gen_state") or "{}") or {}
    if st.get("run"):
        res = package.run_dir(job["id"], st["run"]) / "결과"
        for name in ([f"content_{part}편.json"] + (["content.json"] if part == 1 else [])):
            if (res / name).is_file():
                try:
                    d, _ = flow.load_content((res / name).read_bytes())
                    docs.append((f"이번 회차 {name}", d))
                except (OSError, ValueError):
                    pass
                break
    for src, d in docs:
        days = _days_of(d)
        if len(days) == 1:
            return next(iter(days)), src
        if len(days) > 1:
            return None, f"{src}에 일차가 여러 개입니다({', '.join(map(str, sorted(days)))}일차) — 해외여행은 일차 하나가 게시물 하나입니다."
    answers = db.jload(job.get("answers") or "{}") or {}
    extra = db.jload(job.get("extra") or "{}") or {}
    filled = sorted({int(k.split("일차")[0]) for k, v in answers.items()
                     if str(v).strip() and k.split("!")[0].endswith("일차") and k.split("일차")[0].isdigit()})
    sheets = filled or list(range(1, int(extra.get("active_days", 1) or 1) + 1))
    if sheets == list(range(1, len(sheets) + 1)) and part <= len(sheets):
        return part, "질문지(작성 일차가 1일차부터 이어짐)"
    return None, "이 편의 구조화 원고에서 여행 일차를 찾지 못했고, 질문지의 작성 일차도 1일차부터 이어지지 않습니다."


def travel_day_label(job: dict, part: int) -> str | None:
    """v0.9.5 보완 해외여행 일차 표시 — 승인 해외여행 예시와 같은 파란 ‘N일차’(그 게시물의 실제 여행 일차). 해외여행이 아니면 None.
    일차를 확인할 수 없으면 표시를 빼고 만들지 않고 멈춘다(편 번호로 대신 채우지 않음)."""
    if job.get("category_id") != "overseas_travel":
        return None
    day, why = overseas_day(job, part)
    if day is None:
        raise SpecError(f"해외여행 썸네일의 일차 표시(N일차)를 정할 수 없습니다: {why}")
    return f"{day}일차"


def options(job: dict) -> dict:
    k = kind_of(job)
    if not k:
        return {"kind": None}
    fs = fonts.status(FONT_SET[k])
    return {"kind": k, "fields": [{"key": a, "label": b, "default": c} for a, b, c in FIELDS[k]], "photo_slots": PHOTOS[k],
            "photos": _photos(job), "fonts": {"ok": fs["ok"], "message": fs["message"]},
            "letterings": _letterings(job) if k == "travel" else [],
            "suggest": suggestions(job) if k == "travel" else {},
            "note": {"stay": "승인 빈 레이아웃(SVG 근사 좌표)으로 합성 — 승인 시안과 픽셀이 같지는 않습니다.",
                     "product": "승인 빈 레이아웃(SVG 근사 좌표)으로 합성 — 대표색은 흰 글씨 대비가 부족하면 어둡게 맞춥니다.",
                     "daily": "승인 B안 참조 코드 그대로(같은 글꼴·사진·문구면 같은 결과).",
                     "travel": "승인 레이아웃에서 분리한 투명 레이어 + 레터링 PNG(글꼴로 그리지 않음). 저장 후 ‘레터링 확인 필요’."}[k]}


def render(job: dict, body: dict) -> tuple[bytes, dict]:
    """합성 PNG bytes, params(입력·근거). 실패하면 SpecError(사용자에게 보여 줄 한국어)."""
    k = kind_of(job)
    if not k:
        raise SpecError("이 카테고리는 앱 합성 썸네일을 쓰지 않습니다(ChatGPT·Codex가 확정 예시를 보고 만듭니다).")
    ids = [int(x) for x in (body.get("photos") or [])]
    if len(ids) != len(PHOTOS[k]):
        raise SpecError(f"사진 {len(PHOTOS[k])}장을 고르세요({' · '.join(PHOTOS[k])}).")
    own = {p["id"]: p for p in _photos(job)}
    paths = []
    for i in ids:
        if i not in own:
            raise SpecError("이 작업에 올린 사진만 쓸 수 있습니다.")
        m = db.q1("SELECT * FROM media WHERE id=?", (i,))
        p = media.media_path(m)
        if not p.is_file():
            raise SpecError(f"사진 파일이 없습니다(임시 자료 정리 등): {m['original_name']}")
        paths.append(p)
    v = {a: str(body.get(a) if body.get(a) is not None else "").strip() for a, _, _ in FIELDS[k]}
    params = {"compose": {"kind": k, "photos": ids, "fields": v}}
    with tempfile.TemporaryDirectory(prefix="bloglab_compose_") as td:
        out = Path(td) / "thumb.png"
        if k == "stay":
            for key in ("name", "region_en", "tagline", "address"):
                if not v[key]:
                    raise SpecError("숙소명·지역 영문·크림 띠 문구·주소를 모두 넣으세요(실제 답변 기준).")
            thumb_layout.render_stay(paths[0], paths[1], out, name=v["name"], region_en=v["region_en"], tagline=v["tagline"], address=v["address"])
        elif k == "product":
            for key in ("brand", "product", "reason", "subtitle"):
                if not v[key]:
                    raise SpecError("브랜드명·제품명·이유·부제를 모두 넣으세요(실제 답변 기준).")
            _, notes = thumb_layout.render_product(paths[0], out, brand=v["brand"], product=v["product"], reason=v["reason"],
                                                   subtitle=v["subtitle"], color=v["color"] or "#C75123")
            params["compose"]["notes"] = notes
        elif k == "daily":
            if not v["date"] or not v["title"]:
                raise SpecError("날짜와 제목을 넣으세요.")
            thumb_daily.render(paths[0], out, date=v["date"], title=v["title"], subtitle=v["subtitle"])
        else:
            rsrc, ssrc = str(body.get("region_lettering") or ""), str(body.get("subtitle_lettering") or "")
            label = travel_part_label(job, int(body.get("part") or 1)) or travel_day_label(job, int(body.get("part") or 1))
            _, info = thumb_layout.render_travel(paths, out, region_en=v["region_en"],
                                                 region_lettering=_lettering_path(job, rsrc), subtitle_lettering=_lettering_path(job, ssrc),
                                                 part_label=label, region_text=_lettering_text(rsrc))
            params["compose"].update({"region_lettering": rsrc, "subtitle_lettering": ssrc, "placed": info["lettering"], "layout": info["layout"],
                                      "standard": info["standard"]})
            if label:
                params["compose"]["part_badge"] = info["part_badge"]
                if job.get("category_id") == "overseas_travel":
                    params["compose"]["part_badge"]["kind"] = "day"  # 해외여행: 게시물 편수가 아니라 여행 일차
        data = out.read_bytes()
    return data, params
