"""v0.9.1 FIX-02: 본문 대표사진(첫 사진)·대표 GIF 사용자 선택.

- 썸네일 후보 선택과 별개다. 썸네일(네이버 대표사진 지정용 디자인 파일)은 건드리지 않는다.
- 후보는 작업에 실제로 첨부한 사진(전체 제외·파일 없음 제외). 클라이밍만 승인 규칙에 따라 GIF·영상도 후보.
- 선택은 jobs.extra["hero"][편] 에 기록한다(DB 구조 변경 없음). 바꿀 때마다 extra["hero_log"] 에 이전 값을 남긴다.
- 가로 비율 변환은 사용자가 비율을 직접 고를 때만 한다(기본은 원본 그대로). 원본 파일은 읽기만 하고 절대 바꾸지 않는다.
  변환본은 최종 결과 폴더 <편>편/대표사진/ 에 새 파일로 만들고 result_files(kind='hero')로 기록 — 원고·검수·결과 저장이
  기존 결과 이미지와 같은 길로 다룬다. 같은 이름 파일은 덮어쓰지 않는다(내용 해시를 파일명에 넣음).
- GIF·영상은 자르지 않는다(원본 비율 유지 — 클라이밍 스펙 규칙).
- 원고 반영: 선택만 바꾸면 원고는 그대로이고 검수에서 ‘대표사진 불일치’(승인 불가)로 막힌다. ‘원고에 반영’을 누르면
  최신 원고의 첫 사진 줄만 바꾼 새 버전을 만든다(스펙 작업은 구조화 원고의 대표사진 값을 바꿔 다시 그린 원고·HTML).
- 기존 작업: 선택 기록이 없으면 아무것도 바꾸지 않고 막지도 않는다. 새 제작 기준(스펙) 작업만 제작 전에 선택이 필요하다.
"""
from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path

from . import db, media

# 대표사진이 있는 제작 기준(스펙) 카테고리. 08~10(공부일지·주간 뉴스·개발일지)은 대표사진 없음.
# 재사용 콘텐츠(reuse)는 원본 게시물 사진 중에서 후보 선택 단계(FIX-03)에서 정한다 — 여기서는 다루지 않는다.
HERO_CATS = {"restaurant", "domestic_travel", "overseas_travel", "climbing", "stay_review", "product_review", "daily"}
MOTION_CATS = {"climbing"}  # 대표 GIF·영상 허용(승인 규칙)
RATIOS = {"original": None, "3:2": (3, 2), "4:3": (4, 3), "16:9": (16, 9)}
RATIO_LABEL = {"original": "원본 비율 그대로", "3:2": "가로 3:2", "4:3": "가로 4:3", "16:9": "가로 16:9"}
PREVIEW_MAX = 900
MEDIA_REF_RE = re.compile(r"^\s*\[(사진|GIF|영상)\s*:\s*(.+?)\s*\]\s*$")


class HeroError(ValueError):
    """잘못된 선택(후보가 아님·비율 오류 등) — 400"""


class HeroMissing(Exception):
    """제작 기준 작업인데 대표사진을 고르지 않은 편이 있음 — 409(화면이 대표사진 선택 창을 띄운다)."""

    def __init__(self, parts: list[int], reasons: dict[int, str] | None = None):
        self.parts, self.reasons = parts, reasons or {}
        why = "; ".join(f"{p}편: {r}" for p, r in self.reasons.items())
        super().__init__(f"본문 대표사진을 아직 고르지 않았습니다({', '.join(f'{p}편' for p in parts)}). "
                         "‘대표사진 고르기’에서 실제 첨부 사진 중 하나를 직접 고른 뒤 다시 시작하세요." + (f" ({why})" if why else ""))


def _job(job_id: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise HeroError("작업을 찾을 수 없습니다.")
    return j


def allowed_kinds(category_id: str) -> set[str]:
    return {"image", "gif", "video"} if category_id in MOTION_CATS else {"image"}


def candidates(job: dict, part: int | None = None) -> list[dict]:
    """대표사진 후보: 실제 첨부 자료 중 사용 가능한 것(전체 제외·파일 없음·허용되지 않는 종류 제외).
    편을 지정하면 그 편으로 지정한 사진 + 편 지정이 없는 사진."""
    from . import media_use  # noqa: PLC0415
    kinds = allowed_kinds(job["category_id"])
    out = []
    # v1.0.2(FIX-02): 블로그 사용 금지(쇼츠 전용·사용 금지·용도 확인 전) 자료는 대표사진 후보에서 뺀다
    for m in media_use.filter_rows(job["id"], db.q("SELECT * FROM media WHERE job_id=? ORDER BY sort, id", (job["id"],)), "blog"):
        if m["excluded"] or m["kind"] not in kinds:
            continue
        if part is not None and m["part"] and int(m["part"]) != int(part):
            continue
        if not media.available(m):
            continue
        out.append({"media_id": m["id"], "name": m["original_name"], "kind": m["kind"], "part": m["part"],
                    "width": m["width"], "height": m["height"], "group": m["group_name"] or "", "note": m["note"] or "",
                    "portrait": bool(m["width"] and m["height"] and m["height"] > m["width"])})
    return out


def picks(job: dict) -> dict[str, dict]:
    return (db.jload(job.get("extra") or "{}").get("hero") or {})


def pick(job: dict, part: int) -> dict | None:
    return picks(job).get(str(int(part)))


def required(job: dict) -> bool:
    """제작 전에 대표사진 선택이 필요한 작업인지: 대표사진이 있는 제작 기준(스펙) 카테고리의 새 작업만."""
    from .production import flow
    if job["category_id"] not in HERO_CATS:
        return False
    try:
        return flow.job_spec(job) is not None
    except Exception:  # noqa: BLE001 — 스펙을 읽지 못하는 작업은 다른 곳에서 막힌다
        return False


def needed_parts(job: dict) -> list[int]:
    from . import package
    try:
        exp = package.expected_posts(job) or {}
    except Exception:  # noqa: BLE001
        exp = {}
    n = int(exp.get("exact") or exp.get("min") or 1)
    return list(range(1, max(1, n) + 1))


def problem(job: dict, part: int) -> str | None:
    """기록된 선택이 지금도 쓸 수 있는지. 문제가 있으면 이유(문장), 없으면 None."""
    p = pick(job, part)
    if not p:
        return "아직 고르지 않음"
    m = db.q1("SELECT * FROM media WHERE id=? AND job_id=?", (p.get("media_id"), job["id"]))
    if not m:
        return "고른 사진이 작업에서 빠졌습니다"
    if m["excluded"]:
        return "고른 사진을 ‘전체 제외’로 바꿨습니다"
    if not media.available(m):
        return "고른 사진의 원본 파일을 찾을 수 없습니다"
    if p.get("derived"):
        d = Path(p["derived"]["path"])
        if not d.is_file() or _sha(d.read_bytes()) != p["derived"]["sha"]:
            return "가로 비율로 만든 대표사진 파일이 없거나 바뀌었습니다(다시 고르세요)"
    return None


def missing(job: dict) -> dict[int, str]:
    """제작 전 확인: 선택이 필요한데 없거나 쓸 수 없는 편 {편: 이유}. 후보가 하나도 없으면 막지 않는다(사진 없음은 다른 검사)."""
    if not required(job):
        return {}
    out = {}
    for part in needed_parts(job):
        if not candidates(job, part):
            continue
        why = problem(job, part)
        if why:
            out[part] = why
    return out


def gate(job: dict) -> None:
    miss = missing(job)
    if miss:
        raise HeroMissing(sorted(miss), miss)


# ───────────────────────── 이미지 처리(원본은 읽기만)

def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _open_upright(path: Path):
    from PIL import Image, ImageOps
    im = Image.open(path)
    im = ImageOps.exif_transpose(im)  # 휴대폰 사진 회전 정보 반영(원본 파일은 그대로)
    return im.convert("RGB")


def crop_box(w: int, h: int, ratio: str, cx: float = 0.5, cy: float = 0.5) -> tuple[int, int, int, int]:
    """원본 안에서 고른 비율의 가장 큰 영역(중심 cx·cy — 0~1, 가장자리에서 멈춤)."""
    if ratio not in RATIOS:
        raise HeroError("지원하지 않는 비율입니다.")
    rw_rh = RATIOS[ratio]
    if rw_rh is None:
        return (0, 0, w, h)
    rw, rh = rw_rh
    try:
        cx, cy = min(1.0, max(0.0, float(cx))), min(1.0, max(0.0, float(cy)))
    except (TypeError, ValueError) as e:
        raise HeroError("자르기 위치 값이 올바르지 않습니다.") from e
    if w * rh >= h * rw:  # 원본이 더 넓음 → 높이 전체, 너비를 자름
        ch, cw = h, round(h * rw / rh)
    else:
        cw, ch = w, round(w * rh / rw)
    left = min(max(0, round(cx * w - cw / 2)), w - cw)
    top = min(max(0, round(cy * h - ch / 2)), h - ch)
    return (left, top, left + cw, top + ch)


def _crop(m: dict, ratio: str, cx: float, cy: float):
    im = _open_upright(media.media_path(m))
    box = crop_box(im.width, im.height, ratio, cx, cy)
    return im.crop(box), box, (im.width, im.height)


def preview(job_id: int, media_id: int, ratio: str = "original", cx: float = 0.5, cy: float = 0.5) -> bytes:
    """자르기 미리보기 JPEG(저장하지 않음). GIF·영상은 미리보기 대상이 아니다(원본 비율 유지)."""
    job = _job(job_id)
    m = _candidate(job, media_id, None)
    if m["kind"] != "image":
        raise HeroError("GIF·영상은 원본 비율 그대로 씁니다(자르기 미리보기 없음).")
    im, _, _ = _crop(m, ratio, cx, cy)
    im.thumbnail((PREVIEW_MAX, PREVIEW_MAX))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _candidate(job: dict, media_id: int, part: int | None) -> dict:
    m = db.q1("SELECT * FROM media WHERE id=? AND job_id=?", (media_id, job["id"]))
    if not m:
        raise HeroError("이 작업에 첨부한 사진이 아닙니다.")
    ok = {c["media_id"] for c in candidates(job, part)}
    if m["id"] not in ok:
        kinds = allowed_kinds(job["category_id"])
        if m["kind"] not in kinds:
            raise HeroError("이 카테고리는 사진만 대표사진으로 쓸 수 있습니다(GIF·영상은 클라이밍만)."
                            if m["kind"] != "image" else "대표사진으로 쓸 수 없는 파일입니다.")
        if m["excluded"]:
            raise HeroError("‘전체 제외’로 표시한 사진은 대표사진으로 고를 수 없습니다.")
        if not media.available(m):
            raise HeroError("원본 파일을 찾을 수 없는 사진입니다.")
        raise HeroError("다른 편으로 지정한 사진입니다. 그 편에서 고르거나 사진의 편 지정을 바꾸세요.")
    return m


def _derive(job: dict, part: int, m: dict, ratio: str, cx: float, cy: float) -> dict:
    """가로 비율 변환본을 결과 폴더에 새 파일로 만든다(원본·기존 파일 덮어쓰기 없음)."""
    im, box, size = _crop(m, ratio, cx, cy)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=95)  # 새 이미지로 저장 — 위치 등 메타데이터는 들어가지 않는다
    data = buf.getvalue()
    sha = _sha(data)
    stem = media.safe_name(Path(m["original_name"]).stem)[:40]
    name = f"대표_{part}편_{stem}_{ratio.replace(':', 'x')}_{sha[:6]}.jpg"
    out_dir = media.results_dir(job["id"]) / f"{part}편" / "대표사진"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / name
    if not out.exists():
        tmp = out.with_name(out.name + ".bloglab-tmp")
        tmp.write_bytes(data)
        tmp.replace(out)
    elif _sha(out.read_bytes()) != sha:  # 같은 이름·다른 내용(사실상 없음) — 덮어쓰지 않고 거부
        raise HeroError("같은 이름의 다른 파일이 결과 폴더에 있어 만들지 않았습니다.")
    return {"name": name, "path": str(out), "sha": sha, "box": list(box), "source_size": list(size),
            "size": [im.width, im.height]}


def choose(job_id: int, part: int, media_id: int, ratio: str = "original", cx: float = 0.5, cy: float = 0.5) -> dict:
    """사용자 선택 기록. 원고는 바꾸지 않는다(반영은 apply). 반환: 새 선택."""
    from . import codex_runner
    job = _job(job_id)
    if job["category_id"] not in HERO_CATS:
        raise HeroError("이 카테고리는 본문 대표사진 선택이 없습니다.")
    part = int(part)
    if part < 1:
        raise HeroError("편 번호가 올바르지 않습니다.")
    if ratio not in RATIOS:
        raise HeroError("지원하지 않는 비율입니다.")
    if codex_runner.is_running(job_id):
        raise HeroError("Codex 제작 중에는 대표사진을 바꿀 수 없습니다. 끝난 뒤 다시 고르세요.")
    m = _candidate(job, int(media_id), part)
    if m["kind"] != "image" and ratio != "original":
        raise HeroError("GIF·영상은 자르지 않고 원본 비율 그대로 씁니다.")
    src = media.media_path(m)
    before_sig = (src.stat().st_size, src.stat().st_mtime_ns)
    derived = _derive(job, part, m, ratio, cx, cy) if ratio != "original" else None
    after = src.stat()
    if (after.st_size, after.st_mtime_ns) != before_sig:  # 원본 불변 확인(읽기만 했는지)
        raise HeroError("원본 파일이 처리 중에 바뀌었습니다. 다시 시도하세요.")
    rec = {"media_id": m["id"], "original_name": m["original_name"], "kind": m["kind"], "ratio": ratio,
           "cx": float(cx), "cy": float(cy), "name": derived["name"] if derived else m["original_name"],
           "derived": derived, "chosen_at": db.now()}
    with db.tx() as c:
        row = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
        extra = db.jload(row[0])
        prev = (extra.get("hero") or {}).get(str(part))
        extra.setdefault("hero", {})[str(part)] = rec
        extra.setdefault("hero_log", []).append({"part": part, "before": prev, "after": {k: rec[k] for k in ("media_id", "name", "ratio")},
                                                 "at": rec["chosen_at"]})
        extra["hero_log"] = extra["hero_log"][-50:]
        c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(extra), db.now(), job_id))
        if derived:
            have = c.execute("SELECT id FROM result_files WHERE job_id=? AND part=? AND name=?", (job_id, part, derived["name"])).fetchone()
            if not have:
                c.execute("INSERT INTO result_files(job_id, part, kind, name, path, source, created_at) VALUES(?,?,?,?,?,?,?)",
                          (job_id, part, "hero", derived["name"], derived["path"], "hero_crop", db.now()))
    return rec


# ───────────────────────── 원고 확인·반영

def first_media(manuscript: str) -> tuple[int, str, str] | None:
    """원고의 첫 미디어 줄(대표사진 자리) → (줄 번호 0부터, 종류, 파일명)"""
    for i, line in enumerate((manuscript or "").replace("\r\n", "\n").split("\n")):
        mm = MEDIA_REF_RE.match(line)
        if mm:
            return i, mm.group(1), mm.group(2)
    return None


def _marker(p: dict) -> str:
    return {"gif": "GIF", "video": "영상"}.get(p.get("kind"), "사진")


def review_items(job: dict, part: int, manuscript: str) -> list[dict]:
    """원고 검수용: 고른 대표사진이 원고 첫 사진과 정확히 같은지(파일명·종류). 선택 기록이 없으면 검사하지 않는다."""
    p = pick(job, part)
    if not p or not (manuscript or "").strip():
        return []
    fm = first_media(manuscript)
    msg = None
    if not fm:
        msg = f"고른 대표사진({p['name']})이 원고에 없습니다."
    elif fm[2] != p["name"]:
        msg = f"원고의 첫 사진({fm[2]})이 직접 고른 대표사진({p['name']})과 다릅니다. ‘대표사진 → 원고에 반영’을 누르세요."
    elif fm[1] != _marker(p):
        msg = f"대표사진 표기가 [{_marker(p)}: …]여야 합니다(현재 [{fm[1]}: …])."
    if not msg:
        return []
    return [{"level": "error", "code": "hero_mismatch", "message": msg, "line": (fm[0] + 1) if fm else None,
             "approvable": False, "group": "대표사진", "key": "hero_mismatch:0:" + hashlib.sha1(msg.encode("utf-8")).hexdigest()[:8]}]


def spec_hero_value(d: dict) -> tuple[str | None, str | None]:
    """구조화 원고의 대표사진 (파일명, 종류)"""
    if isinstance(d.get("hero"), dict):
        return d["hero"].get("filename"), d["hero"].get("kind")
    if d.get("hero_filename"):
        return d["hero_filename"], None
    if d.get("representative"):
        return d["representative"], None
    if isinstance(d.get("hero_media"), dict):
        return d["hero_media"].get("filename"), None
    return None, None


def _set_spec_hero(d: dict, p: dict) -> dict:
    d = dict(d)
    if isinstance(d.get("hero"), dict):
        d["hero"] = {**d["hero"], "filename": p["name"], "kind": {"image": "photo"}.get(p["kind"], p["kind"])}
    elif "hero_filename" in d:
        d["hero_filename"] = p["name"]
    elif "representative" in d:
        d["representative"] = p["name"]
    else:
        raise HeroError("이 구조화 원고에는 대표사진 항목이 없습니다.")
    return d


def spec_check(job: dict, part: int, d: dict) -> None:
    """구조화 원고 자동 검수(materialize): 고른 대표사진과 구조화 원고의 대표사진이 다르면 원고를 만들지 않는다."""
    from .production.kit import SpecError
    p = pick(job, part)
    if not p:
        return
    name, kind = spec_hero_value(d)
    if name != p["name"]:
        raise SpecError(f"대표사진이 사용자가 고른 파일과 다릅니다(원고 {name or '없음'} · 선택 {p['name']}). "
                        "03_사진목록.md 의 ‘대표사진(사용자가 직접 고름)’ 파일명을 그대로 써야 합니다.")
    want = {"image": "photo"}.get(p["kind"], p["kind"])
    if kind and kind != want:
        raise SpecError(f"대표사진 종류가 사용자가 고른 것과 다릅니다(원고 {kind} · 선택 {want}).")


def apply(job_id: int, part: int) -> dict:
    """고른 대표사진을 최신 원고에 반영한 새 버전을 만든다(이전 버전은 그대로). 반환: {part, version, mode}"""
    from . import codex_runner
    from .production import flow
    job = _job(job_id)
    part = int(part)
    p = pick(job, part)
    if not p:
        raise HeroError("먼저 대표사진을 고르세요.")
    why = problem(job, part)
    if why:
        raise HeroError(f"고른 대표사진을 쓸 수 없습니다: {why}")
    if codex_runner.is_running(job_id):
        raise HeroError("Codex 제작 중에는 원고를 바꿀 수 없습니다.")
    d = db.q1("SELECT * FROM drafts WHERE job_id=? AND part=? ORDER BY version DESC LIMIT 1", (job_id, part))
    if not d:
        raise HeroError("이 편의 원고가 아직 없습니다. 원고를 만들 때 고른 대표사진이 쓰입니다.")
    fm = first_media(d["manuscript"])
    if fm and fm[2] == p["name"] and fm[1] == _marker(p):
        return {"part": part, "version": d["version"], "mode": "same", "message": "이미 원고 첫 사진이 고른 대표사진입니다."}
    new_ms, mode, stored = None, "line", None
    spec = flow.job_spec(job)
    if spec:
        sp = media.results_dir(job_id) / flow.STORE_SUB / f"{part}편_{flow.manuscript_key(d['manuscript'])}.json"
        if sp.is_file():
            import json
            doc = json.loads(sp.read_text(encoding="utf-8"))
            s = flow.registry.get(doc["spec_id"])
            d2 = _set_spec_hero(doc["data"], p)
            s.validate(d2)
            flow.app_checks(d2)
            new_ms = flow.to_manuscript(s.family, d2)
            stored = (doc, d2)
            mode = "spec"
    if new_ms is None:
        if not fm:
            raise HeroError("원고에 사진 줄이 없어 대표사진을 넣을 위치를 알 수 없습니다. 원고를 직접 고치세요.")
        lines = d["manuscript"].replace("\r\n", "\n").split("\n")
        lines[fm[0]] = f"[{_marker(p)}: {p['name']}]"
        new_ms = "\n".join(lines)
    with db.tx() as c:
        v = c.execute("SELECT COALESCE(MAX(version),0)+1 FROM drafts WHERE job_id=? AND part=?", (job_id, part)).fetchone()[0]
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, thumb_text, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (job_id, part, v, "hero", new_ms, d["memo"], d["thumb_text"], db.now()))
    if stored:  # 새 원고 해시로 구조화 원고 보관 → 승인 디자인 HTML 도 새 대표사진으로
        import json
        doc, d2 = stored
        out = media.results_dir(job_id) / flow.STORE_SUB / f"{part}편_{flow.manuscript_key(new_ms)}.json"
        flow._atomic_write(out, json.dumps({**doc, "data": d2, "hero_applied": p["name"]}, ensure_ascii=False, indent=1))
    return {"part": part, "version": v, "mode": mode}


def status(job_id: int) -> dict:
    """화면용: 편별 후보·선택·원고 반영 여부"""
    job = _job(job_id)
    has = job["category_id"] in HERO_CATS
    parts = sorted(set(needed_parts(job)) | {int(k) for k in picks(job)} |
                   {r["part"] for r in db.q("SELECT DISTINCT part FROM drafts WHERE job_id=?", (job_id,))}) if has else []
    out = []
    for part in parts:
        p = pick(job, part)
        d = db.q1("SELECT version, manuscript FROM drafts WHERE job_id=? AND part=? ORDER BY version DESC LIMIT 1", (job_id, part))
        fm = first_media(d["manuscript"]) if d else None
        out.append({"part": part, "pick": p, "problem": problem(job, part) if p else None,
                    "candidates": candidates(job, part), "manuscript_hero": fm[2] if fm else None,
                    "draft_version": d["version"] if d else None,
                    "applied": bool(p and fm and fm[2] == p["name"] and fm[1] == _marker(p)) if d else None})
    return {"enabled": has, "required": required(job), "motion": job["category_id"] in MOTION_CATS,
            "ratios": [{"key": k, "label": RATIO_LABEL[k]} for k in RATIOS], "parts": out,
            "missing": {str(k): v for k, v in missing(job).items()}}


def package_section(job: dict, names: dict) -> list[str]:
    """03_사진목록.md 에 넣을 ‘대표사진(사용자가 직접 고름)’ 줄"""
    ps = picks(job)
    if not ps:
        return []
    out = ["", "## 대표사진 (사용자가 직접 고름 — 본문 첫 사진은 반드시 이 파일)"]
    for k in sorted(ps, key=lambda x: int(x)):
        p = ps[k]
        how = f"원본 {p['original_name']}을(를) {RATIO_LABEL.get(p['ratio'], p['ratio'])}로 자른 사본" if p.get("derived") else "원본 비율 그대로"
        out.append(f"- {k}편 대표사진: [{_marker(p)}: {p['name']}] ({how}). 썸네일과는 다른 파일입니다. 다른 사진으로 바꾸지 않습니다.")
    return out


def copy_derived(job: dict, dest: Path) -> list[str]:
    """회차 사진/ 폴더에 가로 비율 변환본을 넣는다(원고가 이 이름으로 참조). 반환: 넣은 파일명."""
    import shutil
    out = []
    for p in picks(job).values():
        dv = p.get("derived")
        if dv and Path(dv["path"]).is_file():
            dest.mkdir(parents=True, exist_ok=True)
            t = dest / dv["name"]
            if not t.exists():
                shutil.copyfile(dv["path"], t)
            out.append(dv["name"])
    return out
