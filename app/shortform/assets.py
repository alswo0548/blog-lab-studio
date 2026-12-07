"""아래툰 공용 자산 참조(읽기 전용).

- ARAETOON 폴더는 설정(araetoon_dir)으로만 정한다. 이 모듈은 그 안의 파일을 **읽기만** 한다(쓰기·이동·삭제 없음).
- 승인 기준 파일(standard/food-tempo-18s-v1.json)에 적힌 상대 경로만 연다. AI가 준 값은 자산 ID(asset_key·sfx id)뿐이고
  경로로 쓰지 않는다. 모든 경로는 ARAETOON 폴더 안인지 실제 경로(정션·링크 해제)로 다시 확인한다.
- 글꼴·효과음은 승인 때의 SHA-256과 같아야 한다(다르거나 없으면 오류 — 대체 글꼴로 완성본을 만들지 않는다).
- 캐릭터는 기존 인덱스(03_캐릭터_검색시스템/asset_catalog.json)에서 애니메이션만 골라 프로그램 쪽 보조 인덱스로 캐시한다
  (인덱스 파일 해시가 바뀔 때만 다시 만든다 — 캐릭터 이미지 전체를 다시 분석하지 않는다).
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import re
import threading
from functools import lru_cache
from pathlib import Path

from ..config import DATA, is_within, load_settings

HERE = Path(__file__).resolve().parent
STANDARD_DIR = HERE / "standard"
STANDARD_ID = "food-tempo-20s-cta-v2"  # v0.8.1: 새로 만드는 숏폼의 기준(모범 영상 ARAETOON_001_REFERENCE)
LEGACY_STANDARD_ID = "food-tempo-18s-v1"  # v0.8.0 결과(타임라인에 기록된 기준)는 계속 이 기준으로 검수·부분수정
# 지금 처리 중인 타임라인의 기준 — 자동 제작·부분수정·업로드 정보가 모두 같은 함수(standard())로 레이아웃을 읽는다.
# 요청(asyncio 작업)·작업 스레드마다 따로라 서로 섞이지 않는다(작업 스레드는 flow._spawn이 넘겨 줌).
_ACTIVE: contextvars.ContextVar[str | None] = contextvars.ContextVar("bloglab_sf_standard", default=None)


class AssetError(RuntimeError):
    """필수 자산(ARAETOON 폴더·글꼴·효과음·캐릭터) 문제 — 사용자에게 그대로 보여 줄 한국어 안내"""


def active_id() -> str:
    return _ACTIVE.get() or STANDARD_ID


def set_active(sid: str | None) -> str:
    """처리할 타임라인의 기준을 정한다(없거나 모르는 값이면 새 기준). 정한 기준 ID를 돌려준다."""
    sid = str(sid or "") or STANDARD_ID
    if not (STANDARD_DIR / f"{sid}.json").is_file():
        raise AssetError(f"제작 기준 파일이 없습니다: {sid}")
    _ACTIVE.set(sid)
    return sid


def standard_for(tl: dict | None) -> str:
    """타임라인이 만들어진 기준 ID(기록이 없으면 v0.8.0 기준)."""
    return (tl or {}).get("standard_id") or LEGACY_STANDARD_ID


def standard(sid: str | None = None) -> dict:
    return _load_standard(sid or active_id())


@lru_cache(8)
def _load_standard(sid: str) -> dict:
    p = STANDARD_DIR / f"{sid}.json"
    if not p.is_file():
        raise AssetError(f"제작 기준 파일이 없습니다: {sid}")
    d = json.loads(p.read_text(encoding="utf-8"))
    if (d.get("approval") or {}).get("status") != "approved":
        raise AssetError(f"제작 기준 {sid}가 승인 상태가 아닙니다.")
    return d


def cover_guide() -> dict:
    """플랫폼별 썸네일·커버 안내(v0.8.1 SF-03 — 별도 파일, platforms_v1.json은 그대로)"""
    return json.loads((STANDARD_DIR / "cover_guide_v1.json").read_text(encoding="utf-8"))


def prompt_text(name: str) -> tuple[str, str]:
    """(본문, 버전) — 기준마다 내장 프롬프트(첫 줄 ‘#PROMPT 이름 vX.Y.Z’), 현재 기준에서 사용자가 고친 글을 ‘사용 중’이면 그 글
    (v0.8.1 SF-07, prompt_store). 사용자 프롬프트 파일이 손상되면 PromptStoreError로 멈춘다(몰래 내장으로 바꾸지 않음)."""
    from . import prompt_store
    return prompt_store.effective(name, active_id())


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ───────────────────────── 경로
def root(required: bool = True) -> Path | None:
    r = (load_settings().get("araetoon_dir") or "").strip()
    if not r:
        if required:
            raise AssetError("설정에서 ARAETOON 폴더를 먼저 연결하세요(설정 → 아래툰 숏폼).")
        return None
    p = Path(r)
    if not p.is_dir():
        raise AssetError(f"ARAETOON 폴더를 찾을 수 없습니다(옮겼거나 이름이 바뀌었을 수 있음): {p} — 설정에서 다시 연결하세요.")
    return p


def resolve(rel: str, base: Path | None = None) -> Path:
    """기준 파일의 상대 경로 → ARAETOON 안의 실제 파일. 밖으로 나가는 경로(.. · 절대 경로 · 정션)는 거부."""
    base = base or root()
    if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise AssetError(f"허용되지 않은 자산 경로입니다: {rel}")
    p = base / rel
    if not is_within(p, base):
        raise AssetError(f"ARAETOON 폴더 밖을 가리키는 자산 경로입니다: {rel}")
    return p


_hash_cache: dict[tuple[str, int, int], str] = {}
_hlock = threading.Lock()


def _cached_sha(p: Path) -> str:
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    with _hlock:
        if key in _hash_cache:
            return _hash_cache[key]
    h = sha256(p)
    with _hlock:
        _hash_cache[key] = h
    return h


def font_path(role: str) -> Path:
    f = standard()["fonts"][role]
    p = resolve(f["path"])
    if not p.is_file():
        raise AssetError(f"글꼴 파일이 없습니다({f['label']}): {p} — 대체 글꼴로 만들지 않습니다.")
    if _cached_sha(p) != f["sha256"]:
        raise AssetError(f"글꼴 파일이 승인 때와 다릅니다({f['label']}): {p} — 대체 글꼴로 만들지 않습니다.")
    return p


def sfx_path(sid: str) -> Path:
    st = standard()
    meta = st["sfx"]["files"].get(sid)
    if not meta:
        raise AssetError(f"알 수 없는 효과음 ID입니다: {sid}")
    p = resolve(f"{st['assets']['sfx_dir']}/{sid}.wav")
    if not p.is_file():
        raise AssetError(f"효과음 파일이 없습니다: {p}")
    if _cached_sha(p) != meta["sha256"]:
        raise AssetError(f"효과음 파일이 승인 때와 다릅니다: {p}")
    return p


def sfx_list() -> list[dict]:
    st = standard()
    roles = {}
    try:
        for r in json.loads(resolve(st["assets"]["sfx_index"]).read_text(encoding="utf-8-sig")):
            roles[r["id"]] = r.get("role", "")
    except (OSError, ValueError, KeyError, AssetError):
        pass
    return [{"id": k, "role": roles.get(k) or v["role"]} for k, v in st["sfx"]["files"].items()]


# ───────────────────────── 캐릭터 인덱스(보조 인덱스 캐시)
_idx_lock = threading.Lock()
_idx_mem: dict = {}
CHAR_ROLE = {"아래": "정보 안내·가리키기", "요래": "재미·장난", "그래": "공감·따뜻한 분위기", "몰래": "먹방·귀여운 리액션"}
# v0.9.0(SHORT-01): 보조 인덱스 형식 — 원본 인덱스(asset_catalog.json)는 그대로 두고 보조 인덱스에만 동작군(action_group)을 보완
INDEX_VERSION = 2
_GROUP_TAIL = re.compile(r"(?:[\s_\-]*(?:v\d+|\d+|copy|alt|ver\d*|변형\d*|복사본))+$", re.I)


def action_group(a: dict) -> str:
    """같은 캐릭터의 같은 동작 묶음 키 — 파일 이름만 다른 변형(끝 번호·v2·copy 등)도 같은 동작군으로 본다.
    인덱스의 action 이 있으면 그것을, 없으면 파일 이름(stem)을 쓴다(이미지를 열지 않음)."""
    act = str(a.get("action") or "").strip()
    base = act or Path(str(a.get("path") or a.get("asset_key") or "")).stem
    norm = _GROUP_TAIL.sub("", base).strip().lower() or base.strip().lower()
    return f"{a.get('character') or '?'}:{norm}"


def character_index() -> dict:
    """{"catalog": 상대경로, "catalog_sha256", "actors": {asset_key: {...}}} — 애니메이션(frame_count>0)만.
    data/shortform/asset_index.json에 저장하고 인덱스 해시가 같으면 그대로 쓴다."""
    base = root()
    st = standard()
    cat_p = resolve(st["assets"]["character_index"], base)
    if not cat_p.is_file():
        raise AssetError(f"캐릭터 인덱스가 없습니다: {cat_p}")
    h = _cached_sha(cat_p)
    with _idx_lock:
        if _idx_mem.get("catalog_sha256") == h and _idx_mem.get("root") == str(base) and _idx_mem.get("index_version") == INDEX_VERSION:
            return _idx_mem
        cache = DATA / "shortform" / "asset_index.json"
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            if d.get("catalog_sha256") == h and d.get("root") == str(base) and d.get("index_version") == INDEX_VERSION:
                _idx_mem.clear()
                _idx_mem.update(d)
                return _idx_mem
        except (OSError, ValueError):
            pass
        rows = json.loads(cat_p.read_text(encoding="utf-8-sig"))
        actors = {}
        for r in rows:
            if not r.get("frame_count"):
                continue
            key = Path(r["relative_path"]).stem
            if key in actors:
                continue
            actors[key] = {"asset_key": key, "asset_id": r.get("asset_id"), "path": r["relative_path"],
                           "character": r.get("character", ""), "action": r.get("action", ""), "emotion": r.get("emotion", ""),
                           "situation": r.get("situation", ""), "food": r.get("food", ""), "keywords": r.get("keywords", ""),
                           "frames": r.get("frame_count"), "duration_ms": r.get("duration_ms"), "loopable": bool(r.get("loopable")),
                           "size": [r.get("width") or 600, r.get("height") or 500], "preview": r.get("preview_path") or ""}
            actors[key]["action_group"] = action_group(actors[key])
        d = {"index_version": INDEX_VERSION, "root": str(base), "catalog": st["assets"]["character_index"], "catalog_sha256": h,
             "catalog_rows": len(rows), "actors": actors}
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            tmp.replace(cache)
        except OSError:
            pass
        _idx_mem.clear()
        _idx_mem.update(d)
        return _idx_mem


def actor_meta(key: str) -> dict:
    a = character_index()["actors"].get(key)
    if not a:
        raise AssetError(f"캐릭터 인덱스에 없는 애니메이션입니다: {key}")
    return a


def actor_file(key: str) -> Path:
    a = actor_meta(key)
    p = resolve(a["path"])
    if not p.is_file():
        raise AssetError(f"캐릭터 애니메이션 파일이 없습니다: {p}")
    return p


def candidates(texts: list[str], limit: int = 44, recent: dict | None = None) -> list[dict]:
    """보조 인덱스에서 후보 고르기(이미지를 열지 않음): 핵심 후보 + 회차 글(메뉴·상황)과 겹치는 낱말이 많은 순.
    v0.9.0(SHORT-01): recent = {동작군: 최근 3편 사용 횟수} — 최근에 쓴 동작군은 순위를 낮추고 후보에 표시(빼지는 않음 — 맥락에 맞으면 쓸 수 있음)."""
    acts = character_index()["actors"]
    recent = recent or {}
    core = [k for k in standard()["assets"]["core_actors"] if k in acts]
    blob = " ".join(t for t in texts if t)
    scored = []
    for k, a in acts.items():
        if k in core:
            continue
        words = [w.strip() for w in (a["food"] + " / " + a["keywords"] + " / " + a["action"]).replace("·", "/").split("/")]
        score = sum(1 for w in words if len(w) >= 2 and w in blob)
        if a["food"] and a["food"] in blob:
            score += 3
        if "음식" in a["situation"] or "먹" in a["action"]:
            score += 1
        if "·" in a["character"]:  # 여러 캐릭터 동시 등장 에셋은 뒤로(장면 한 사람이 말함)
            score -= 1
        score -= 2 * recent.get(a.get("action_group") or action_group(a), 0)
        scored.append((-score, k))
    scored.sort()
    keys = core + [k for _, k in scored][: max(0, limit - len(core))]
    out = []
    for k in keys:
        a = acts[k]
        out.append({"asset_key": k, "character": a["character"], "role": CHAR_ROLE.get(a["character"], "함께 등장"),
                    "action": a["action"], "emotion": a["emotion"], "situation": a["situation"], "food": a["food"],
                    "loop": a["loopable"], "sec": round((a["duration_ms"] or 0) / 1000, 2),
                    "action_group": a.get("action_group") or action_group(a),
                    "recent": recent.get(a.get("action_group") or action_group(a), 0)})
    return out


def check_all(sfx: list[str] | None = None, actors: list[str] | None = None) -> list[str]:
    """제작 전 점검: 문제 목록(빈 목록이면 통과). 어떤 것도 고치거나 대신하지 않는다."""
    problems = []
    try:
        root()
    except AssetError as e:
        return [str(e)]
    for role in ("title", "sub", "dialogue"):
        try:
            font_path(role)
        except AssetError as e:
            problems.append(str(e))
    for s in (sfx if sfx is not None else list(standard()["sfx"]["files"])):
        try:
            sfx_path(s)
        except AssetError as e:
            problems.append(str(e))
    try:
        character_index()
        for k in actors or []:
            actor_file(k)
    except AssetError as e:
        problems.append(str(e))
    return problems


def status() -> dict:
    r = None
    try:
        r = root(required=False)
    except AssetError as e:
        return {"ok": False, "root": load_settings().get("araetoon_dir"), "problems": [str(e)]}
    if r is None:
        sug = Path(r"C:\Projects\ARAETOON")
        return {"ok": False, "root": "", "problems": ["설정에서 ARAETOON 폴더를 먼저 연결하세요(설정 → 아래툰 숏폼)."],
                "suggest": str(sug) if sug.is_dir() else ""}
    probs = check_all()
    info = {}
    if not probs:
        ci = character_index()
        info = {"actors": len(ci["actors"]), "catalog_rows": ci["catalog_rows"], "catalog_sha256": ci["catalog_sha256"][:12]}
    return {"ok": not probs, "root": str(r), "problems": probs, "standard": active_id(), **info}
