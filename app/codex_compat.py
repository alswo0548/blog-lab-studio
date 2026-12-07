"""v0.6.4 Codex CLI 업데이트 대비: 버전 변경 감지·마지막 정상 실행 버전 기록·기능 상태 확인(AI 호출 없음).

- 이 앱에서 Codex 실행이 끝까지 돌고(turn.completed) 결과를 확인한 버전을 ‘마지막 정상 실행 버전’으로 남긴다.
- 지금 설치된 버전이 그와 다르면 알리기만 한다. 새 버전이라는 이유로 실행을 막지 않고, 자동 업데이트·되돌리기도 하지 않는다.
- 기능 상태는 `codex features list`(로컬 명령, AI 호출 없음)로 읽는다. 읽지 못하면 ‘확인 불가’로만 표시한다.
- 모델은 ‘목록에 있음’(models_cache.json)과 ‘이 앱에서 실행 확인’(아래 기록)을 구분한다. 모델을 자동으로 바꾸지 않는다.
기록 파일: data/codex_compat.json(손상·읽기 실패면 덮어쓰지 않고 기록만 건너뜀).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

WATCH = ("image_generation", "view_image")  # 썸네일·사진 확인에 쓰는 기능
_lock = threading.Lock()
_feat_cache: dict[str, dict] = {}


def _path() -> Path:
    from .config import DATA
    return DATA / "codex_compat.json"


def _read() -> tuple[dict, str | None]:
    p = _path()
    if not p.exists():
        return {}, None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return (d, None) if isinstance(d, dict) else ({}, "형식 오류")
    except (OSError, ValueError) as e:
        return {}, e.__class__.__name__


def _write(d: dict) -> None:
    p = _path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def version_num(v: str | None) -> str | None:
    """‘codex-cli 0.172.0’ → ‘0.172.0’(모양이 다르면 원문 그대로)"""
    if not v:
        return None
    m = re.search(r"\d+\.\d+\.\d+(?:[\w.\-+]*)", v)
    return m.group(0) if m else v.strip()[:40]


def record_run(version: str | None, rec: dict) -> None:
    """Codex 실행이 끝난 뒤: 끝까지 돌고 결과를 확인한 실행이면 그 버전·모델을 ‘정상 실행’으로 기록, 실패면 이유만 기록."""
    ver = version_num(version)
    if not ver:
        return
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        d, err = _read()
        if err:
            return  # 손상된 기록은 덮어쓰지 않는다
        ok = rec.get("turn_completed") and rec.get("returncode") == 0 and rec.get("state") in ("done", "partial", "review")
        if ok:
            d["verified"] = {"version": ver, "at": now, "model": rec.get("model") or "", "effort": rec.get("effort") or "",
                             "kind": rec.get("kind") or "", "run": rec.get("run") or "", "parse_errors": int(rec.get("parse_errors") or 0)}
            if rec.get("model"):
                d.setdefault("models_ok", {})[rec["model"]] = {"version": ver, "at": now}
        elif rec.get("state") == "failed":
            d["last_failure"] = {"version": ver, "at": now, "reason": rec.get("reason") or "", "model": rec.get("model") or ""}
        else:
            return
        d.setdefault("seen", [])
        if ver not in d["seen"]:
            d["seen"] = (d["seen"] + [ver])[-20:]
        try:
            _write(d)
        except OSError:
            pass


def features(argv: list[str], ver: str | None, run_quick) -> dict:
    """`codex features list` → 관심 기능의 단계·켜짐 여부. 버전별로 한 번만 읽는다(실패는 캐시하지 않음)."""
    key = ver or "?"
    if key in _feat_cache:
        return _feat_cache[key]
    try:
        code, out = run_quick(argv + ["features", "list"])
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"error": f"기능 목록을 읽지 못했습니다({e.__class__.__name__})"}
    if code != 0:
        return {"error": "기능 목록 명령이 실패했습니다(이 버전에서 명령 형식이 바뀌었을 수 있음)"}
    found = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] in WATCH and parts[-1] in ("true", "false"):
            found[parts[0]] = {"stage": " ".join(parts[1:-1]), "enabled": parts[-1] == "true"}
    res = {"items": found, "missing": [w for w in WATCH if w not in found]}
    _feat_cache[key] = res
    return res


def summary(status_res: dict, argv: list[str] | None, run_quick) -> dict:
    cur = version_num(status_res.get("version"))
    d, err = _read()
    ver = d.get("verified") or {}
    out = {"current": cur, "verified": ver.get("version"), "verified_at": ver.get("at"), "verified_model": ver.get("model"),
           "models_ok": d.get("models_ok") or {}, "last_failure": d.get("last_failure"), "record_error": err}
    out["state"] = ("unknown" if not cur else "first" if not out["verified"] else "same" if cur == out["verified"] else "changed")
    out["features"] = features(argv, cur, run_quick) if (argv and cur) else {"error": "Codex CLI를 찾지 못해 확인하지 않았습니다"}
    lf = out["last_failure"]
    out["failed_after_change"] = bool(lf and lf.get("version") == cur and (not ver or lf.get("at", "") > ver.get("at", "")))
    out["checked_at"] = time.time()
    return out
