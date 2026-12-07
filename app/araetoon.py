"""v1.0.0 아래툰 정적 에셋(캐릭터 PNG·배경·소품) 검색 — ARAETOON 인덱스를 **읽기만** 한다.

- 원본 인덱스: <ARAETOON>/03_캐릭터_검색시스템/asset_catalog.json(759개: 정적 PNG·애니메이션). 숏폼의 보조 인덱스
  (shortform.assets.character_index — 애니메이션 위주)는 그대로 두고, 여기서는 정적 PNG를 따로 걸러 메모리에만 캐시한다
  (인덱스 파일의 크기·수정 시각이 바뀔 때만 다시 읽음 — 이미지 자체는 열지 않는다).
- 검색은 조건(캐릭터·감정·행동·상황 단어)으로 점수를 매겨 후보 몇 개(기본 8개)만 돌려준다. AI에는 이 짧은 목록만 준다
  (전체 인덱스·전체 이미지를 매번 분석하지 않음).
- 파일 경로는 인덱스의 relative_path만 쓰고 shortform.assets.resolve로 ARAETOON 안인지 다시 확인한다.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .shortform import assets as sfa

_lock = threading.Lock()
_mem: dict = {}
CHARS = {"아래": "arae", "요래": "yorae", "그래": "geurae", "몰래": "mollae"}


def _catalog_path() -> Path:
    return sfa.resolve("03_캐릭터_검색시스템/asset_catalog.json")


def index() -> dict:
    """{key: meta} — key는 파일 이름(확장자 제외, 인덱스 안에서 유일). 정적 PNG만."""
    p = _catalog_path()
    if not p.is_file():
        raise sfa.AssetError(f"ARAETOON 캐릭터 인덱스가 없습니다: {p}")
    st = p.stat()
    sig = (str(p), st.st_size, st.st_mtime_ns)
    with _lock:
        if _mem.get("sig") == sig:
            return _mem["idx"]
        rows = json.loads(p.read_text(encoding="utf-8-sig"))
        idx: dict = {}
        for r in rows:
            if r.get("asset_type") != "정적 PNG" or not r.get("relative_path"):
                continue
            key = Path(r["file_name"]).stem
            if key in idx:  # 같은 이름이 둘이면 앞의 것(인덱스 순서) — 조용히 바꾸지 않음
                continue
            idx[key] = {"key": key, "asset_id": r.get("asset_id", ""), "path": r["relative_path"],
                        "character": r.get("character", ""), "emotion": r.get("emotion", ""), "action": r.get("action", ""),
                        "situation": r.get("situation", ""), "food": r.get("food", ""), "keywords": r.get("keywords", ""),
                        "view": r.get("view", ""), "cast": r.get("cast", ""), "cast_count": r.get("cast_count") or 1,
                        "w": r.get("width"), "h": r.get("height"), "phase": r.get("phase")}
        _mem.update(sig=sig, idx=idx)
        return idx


def meta(key: str) -> dict:
    m = index().get(str(key or ""))
    if not m:
        raise sfa.AssetError(f"인덱스에 없는 캐릭터·에셋 ID입니다: {key}")
    return m


def file(key: str) -> Path:
    p = sfa.resolve(meta(key)["path"])
    if not p.is_file():
        raise sfa.AssetError(f"에셋 파일이 없습니다(ARAETOON에서 옮겨졌을 수 있음): {key}")
    return p


def exists(key: str) -> bool:
    try:
        return bool(file(key))
    except sfa.AssetError:
        return False


def _terms(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,·/|_]+", str(text or "").lower()) if len(t) >= 1]


def search(query: str = "", character: str = "", limit: int = 8, exclude: list[str] | None = None) -> list[dict]:
    """조건 검색 — 후보 몇 개만(키·캐릭터·감정·행동·상황 요약). 이미지·전체 인덱스는 돌려주지 않는다."""
    terms = _terms(query)
    ch = str(character or "").strip()
    out = []
    for k, m in index().items():
        if exclude and k in exclude:
            continue
        if ch and ch not in (m["character"], m["cast"]) and CHARS.get(ch, "~") not in k:
            continue
        hay = " ".join(str(m[f]) for f in ("key", "character", "emotion", "action", "situation", "food", "keywords", "cast")).lower()
        score = sum(2 if t in (m["emotion"] + m["action"]).lower() else 1 for t in terms if t in hay)
        if terms and not score:
            continue
        out.append((score, -int(m.get("phase") or 0), k, m))
    out.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [{f: m[f] for f in ("key", "asset_id", "character", "emotion", "action", "situation", "cast_count")}
            for _, _, _, m in out[:max(1, min(30, int(limit)))]]
