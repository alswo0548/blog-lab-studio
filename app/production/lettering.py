"""v0.9.0 TH-01 — 여행 썸네일 레터링(지역명·부제 손글씨) 확인·재사용.

배경(2026-12-05 확인): 승인 여행 썸네일의 손글씨·붓글씨 원본 글꼴은 이 PC·저장소·전달 ZIP 어디에도 없다.
그래서 앱은 손글씨를 글꼴로 그리지 않는다(대체 글꼴 금지). 대신(사용자 결정 2026-12-05):
- 승인 레이아웃 PNG(회색 판)에서 사진 위에 얹을 투명 레이어와 승인 레터링(목포·1박 2일)을 분리해 두었다
  (tools/travel_overlay_extract.py → app/production/assets/travel_v1/ — 회색 판에 다시 얹으면 원본과 최대 18/255 차이).
- 레터링은 허용된 AI 환경(Codex·ChatGPT 내장 이미지 생성)에서 투명 PNG로 따로 만들거나 보관함의 승인 레터링을 다시 쓰고,
  앱이 실제 사진 3장 + 투명 레이어 + 레터링 PNG를 합성한다(app/production/compose.py · thumb_layout.render_travel).
- 확인 체크는 품질을 높이는 장치가 아니라 기록이다. 레터링 품질은 레터링 PNG 자체(승인 레터링 재사용·AI 제작물 확인)에 달려 있다.

- Codex 지시(rules_text): 승인 썸네일·빈 레이아웃을 필수 참조로, 레터링(지역명 흰 손글씨·부제 검은 손글씨)만 먼저
  내장 이미지 생성으로 투명 PNG(결과/레터링/)로 만들고 확인한 뒤 썸네일에 쓴다. 승인 레터링이 있으면 그것을 다시 쓴다.
- 여행 썸네일은 새로 저장될 때 ‘레터링 확인 필요’(thumbnails.params.lettering) — 사용자가 확인 항목을 모두 체크해야 ‘확인됨’.
  확인 전에는 완료로 보지 않는다(게시 완료 확인 창 경고).
- 확인할 때 고른 레터링 PNG만 보관함(data/lettering/)에 복사 — 같은 지역명·부제는 다음 작업 자료/레터링/으로 넘겨 다시 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
from pathlib import Path

from .. import db
from ..config import DATA

TRAVEL = ("domestic_travel", "overseas_travel")
REUSE_TRAVEL = ("02_time", "03_rain", "04_caution", "05_tips")  # 재사용 02~05 = 여행 공용 썸네일
DIR_NAME = "레터링"  # 결과/레터링/ · 자료/레터링/
PENDING, CONFIRMED = "확인 필요", "확인됨"
CHECKS = {
    "text": "지역명·부제 글자에 오타·누락이 없다",
    "style": "기존 승인 썸네일의 손글씨(획·기울기·굵기·질감·비율·붓 터치)와 일관된다 — 지역명 흰색, 부제 검은색",
    "no_font": "일반 고딕체나 임의의 대체 폰트로 쓴 글자가 아니다",
    "layout": "크림색 붓 터치·테두리·사진 분할·영문 레이블·로고가 승인 레이아웃 그대로다",
    "photo": "실제 사진을 생성형 AI로 다시 그리지 않았다(사진 내용이 원본과 같다)",
    "readable": "작은 화면에서도 읽힌다",
}
_lock = threading.Lock()


def lib_dir() -> Path:
    return DATA / "lettering"


def applies(job: dict) -> bool:
    cid = job.get("category_id")
    if cid in TRAVEL:
        return True
    if cid == "reuse":
        r = (db.jload(job.get("extra") or "{}") or {}).get("reuse") or {}
        return r.get("type") in REUSE_TRAVEL
    return False


def initial_params(job: dict, params: str = "{}") -> str:
    """새 썸네일 기록의 params — 여행 썸네일이면 레터링 확인 필요 상태를 붙인다."""
    p = db.jload(params or "{}") or {}
    if applies(job) and "lettering" not in p:
        p["lettering"] = {"state": PENDING, "since": db.now()}
    return db.jdump(p)


def state_of(t: dict) -> str:
    return ((db.jload(t.get("params") or "{}") or {}).get("lettering") or {}).get("state") or ""


def latest_thumbs(job_id: int) -> list[dict]:
    """편마다 지금 쓰는(가장 최근) 썸네일 기록."""
    rows = db.q("SELECT * FROM thumbnails WHERE job_id=? ORDER BY id", (job_id,))
    cur: dict[int, dict] = {}
    for r in rows:
        cur[r["part"]] = r
    return [cur[k] for k in sorted(cur)]


def pending(job: dict) -> list[dict]:
    if not applies(job):
        return []
    return [t for t in latest_thumbs(job["id"]) if state_of(t) == PENDING]


# ───────── 보관함(data/lettering/index.json) — 확인한 레터링만
def _norm(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(s or "")).lower()


def _index_path() -> Path:
    return lib_dir() / "index.json"


def library() -> list[dict]:
    p = _index_path()
    if not p.is_file():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in d.get("items", []) if isinstance(e, dict)]


def _write_index(items: list[dict]) -> None:
    p = _index_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema": "bloglab-lettering/1", "items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def kind_text(name: str) -> tuple[str, str]:
    """파일 이름 → (종류, 글자). 결과/레터링/지역명_목포.png · 부제_1박 2일.png"""
    stem = Path(name).stem
    m = re.match(r"(지역명|부제)[_\s-]+(.+)$", stem)
    if not m:
        return "", stem
    return ("region" if m.group(1) == "지역명" else "subtitle"), m.group(2).strip()


def matches(job: dict) -> list[dict]:
    """이 작업에서 다시 쓸 수 있는 승인 레터링(지역명·부제 글자가 작업 제목·답변에 그대로 있는 것)."""
    lib = library()
    if not lib or not applies(job):
        return []
    blob = _norm(" ".join([job.get("title") or ""] + [str(v) for v in (db.jload(job.get("answers") or "{}") or {}).values()]))
    out = []
    for e in lib:
        t = _norm(e.get("text"))
        if t and t in blob and (lib_dir() / e["file"]).is_file():
            out.append(e)
    return out


def package_files(job: dict, run_dir: Path) -> list[str]:
    """제작 자료 자료/레터링/ 에 다시 쓸 승인 레터링 복사(보관함 원본은 그대로). 복사한 파일 이름 목록."""
    got = matches(job)
    if not got:
        return []
    d = run_dir / "자료" / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    names = []
    for e in got:
        dst = d / f"{'지역명' if e['kind'] == 'region' else '부제'}_{e['text']}.png"
        shutil.copy2(lib_dir() / e["file"], dst)
        names.append(dst.name)
    return names


def rules_text(job: dict, reuse_files: list[str] | None = None) -> str:
    """여행 썸네일 지시(v0.9.4): AI 는 손글씨 레터링 PNG 만 만들고, 최종 썸네일은 앱이 실제 원본 사진 + 승인 레이아웃 + 레터링으로 합성한다.
    (v0.9.3 까지는 레터링 뒤 ‘그 레터링으로 썸네일을 완성’하게 해 이미지 생성이 실제 사진을 다시 그리고 1254px 로 내려가는 문제가 있었다.)
    package._rules 가 이 작업의 일반 썸네일 지시(내장 이미지 생성으로 완성)를 이 지시로 바꾼다."""
    if not applies(job):
        return ""
    reuse = ("\n- 다시 쓸 승인 레터링: " + ", ".join(f"`자료/{DIR_NAME}/{n}`" for n in reuse_files)
             + " — 글자가 같으면 새로 만들지 말고 이 레터링을 그대로 씁니다(중복 제작·사용량 절약). 그대로 쓸 때는 `결과/레터링/` 에 같은 이름으로 복사합니다.") if reuse_files else ""
    return f"""## 여행 썸네일 (TH-01 — AI 는 손글씨 레터링만, 최종 썸네일은 앱이 실제 사진으로 합성)
- 실제 사진은 생성형 AI로 다시 그리지 않습니다. 그래서 **사진이 들어간 완성 썸네일은 이미지 생성으로 만들지 않습니다**(사진 세부가 바뀌고 해상도가 1536×1536 보다 낮아짐). `썸네일_N편.png`·`결과/후보/썸네일후보_*` 도 만들지 않습니다(작업 규칙 6번의 썸네일 생성·후보 저장은 이 작업에서는 레터링에만 해당).
- AI 가 만드는 것은 손글씨 레터링 투명 PNG 뿐입니다. 승인 썸네일(`자료/썸네일_예시.png`)과 빈 레이아웃(`자료/썸네일_레이아웃.png`)을 필수 참조로 씁니다.
  지역명 = 기존 흰색 손글씨, 여행 기간(부제) = 기존 검은색 손글씨. 획·기울기·굵기·질감·비율·붓 터치를 승인 손글씨처럼. 일반 고딕체·대체 폰트 금지(원본 글꼴 파일은 없음).
  ① 내장 이미지 생성으로 레터링만 만들어 `결과/{DIR_NAME}/지역명_<지역명>.png`, `결과/{DIR_NAME}/부제_<부제>.png` 로 저장(배경 투명, 편이 여러 개여도 글자가 같으면 한 번만)
  ② 오타·누락·가독성·승인 손글씨와의 일관성을 직접 확인(다르면 1회만 다시 생성).{reuse}
- 썸네일에 쓸 **실제 사진 3장**(상단 왼쪽·상단 오른쪽·하단 가로)은 `사진/` 의 썸네일 후보를 직접 보고 편마다 고릅니다. 고른 값은 그 편 구조화 원고 JSON 에 적습니다:
  `"thumbnail_selection": {{"top_left": "사진 파일명", "top_right": "사진 파일명", "bottom": "사진 파일명", "region_en": "영문 지역명(예: MOKPO)", "region_lettering": "레터링/지역명_<지역명>.png", "subtitle_lettering": "레터링/부제_<부제>.png"}}`
  사진 파일명은 `자료/03_사진목록.md` 의 이름 그대로 씁니다.
- 편수 표시(국내여행 분할 게시물의 ‘1편’·‘2편’)는 앱이 승인 파란 편수 표시로 합성합니다. 레터링(지역명·부제)에 편 번호를 넣지 않습니다.
- 글자 크기·위치·그림자·편수 배지는 앱이 모든 여행 썸네일에 같은 기준(제주편 기준)으로 맞춥니다. 레터링에는 그림자·테두리·배경을 넣지 않고 글자만 그립니다(넣어도 앱이 지우고 기준 그림자를 넣음). 글자 간격은 승인 손글씨처럼 촘촘하게 — 지나치게 넓게 벌리면 글자가 작아집니다.
- 앱이 실제 원본 사진(비율 유지 크롭·내용 변경 없음) + 승인 레이아웃 레이어 + 레터링 PNG 로 1536×1536 썸네일을 합성합니다. 그래서 JSON 의 `thumbnail_filename` 은 빈 문자열 `""` 로 둡니다.
- 레터링을 정확히 재현하지 못했으면 대체 글꼴로 마무리하지 말고 MEMO 에 ‘레터링 확인 필요’와 다른 점을 적습니다. 앱은 사용자가 합성 썸네일의 레터링을 확인하기 전까지 여행 썸네일을 완료로 보지 않습니다.
"""


def list_result_letterings(job: dict) -> list[dict]:
    """현재 회차 결과/레터링/ 의 PNG(확인 창에서 보관함에 넣을 후보)."""
    from .. import package
    st = db.jload(job.get("gen_state") or "{}") or {}
    if not st.get("run"):
        return []
    d = package.run_dir(job["id"], st["run"]) / "결과" / DIR_NAME
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("*.png")):
        k, t = kind_text(f.name)
        out.append({"name": f"{DIR_NAME}/{f.name}", "kind": k, "text": t, "size": f.stat().st_size})
    return out


def confirm(job: dict, tid: int, checks: dict, save: list[str]) -> dict:
    """레터링 확인 — 모든 확인 항목이 체크돼야 ‘확인됨’. 고른 결과/레터링/ PNG만 보관함에 복사(원본 결과 파일은 그대로)."""
    if not applies(job):
        raise ValueError("여행 썸네일(국내·해외여행, 재사용 02~05)만 레터링을 확인합니다.")
    t = db.q1("SELECT * FROM thumbnails WHERE id=? AND job_id=?", (tid, job["id"]))
    if not t:
        raise LookupError("썸네일 기록이 없습니다.")
    missing = [v for k, v in CHECKS.items() if not (checks or {}).get(k)]
    if missing:
        raise ValueError("모든 확인 항목을 체크해야 ‘확인됨’으로 바꿉니다 — 남은 항목: " + " / ".join(missing)
                         + ". 맞지 않으면 썸네일 수정 요청으로 다시 만드세요(확인 필요 상태로 둡니다).")
    from .. import package
    files = []
    for name in save or []:
        k, text = kind_text(Path(name).name)
        if not k or not text:
            raise ValueError(f"레터링 파일 이름은 ‘지역명_<글자>.png’ 또는 ‘부제_<글자>.png’여야 합니다: {name}")
        p = package.result_file_path(job, name)
        if p.suffix.lower() != ".png":
            raise ValueError(f"레터링은 PNG(투명 배경)만 보관합니다: {name}")
        files.append((k, text, p))
    with _lock:
        items = library()
        added = []
        for k, text, p in files:
            data = p.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            if any(e.get("sha256") == sha for e in items):
                continue
            rel = f"files/{sha[:12]}_{'지역명' if k == 'region' else '부제'}.png"
            dst = lib_dir() / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                dst.write_bytes(data)
            e = {"id": sha[:12], "kind": k, "text": text, "file": rel, "sha256": sha, "approved_at": db.now(),
                 "job_id": job["id"], "part": t["part"], "thumbnail_id": tid}
            items.append(e)
            added.append(e)
        if added:
            _write_index(items)
        p = db.jload(t["params"] or "{}") or {}
        p["lettering"] = {"state": CONFIRMED, "since": (p.get("lettering") or {}).get("since", ""), "at": db.now(),
                          "checks": {k: True for k in CHECKS}, "saved": [e["id"] for e in added]}
        with db.tx() as c:
            c.execute("UPDATE thumbnails SET params=? WHERE id=?", (db.jdump(p), tid))
    return {"state": CONFIRMED, "saved": added, "library": len(items)}


def status(job: dict) -> dict:
    if not applies(job):
        return {"applies": False}
    thumbs = latest_thumbs(job["id"])
    return {"applies": True, "checks": CHECKS,
            "thumbnails": [{"id": t["id"], "part": t["part"], "state": state_of(t) or "(기록 없음 — 이전 썸네일)", "name": t["name"] if "name" in t.keys() else ""}
                           for t in thumbs],
            "pending": [t["id"] for t in thumbs if state_of(t) == PENDING],
            "result_letterings": list_result_letterings(job), "library_matches": matches(job), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
