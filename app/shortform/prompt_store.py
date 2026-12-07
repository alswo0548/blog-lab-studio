"""v0.8.1 SF-07 — 아래툰 맛집 숏폼 프롬프트 관리(자동 제작·부분 수정·업로드 정보).

- 앱에 내장된 기준 프롬프트(standard/prompt_*_v*.txt)는 바꾸지 않는다. 사용자가 고친 글은 data/shortform_prompts.json에
  버전별로 쌓는다(공통 프롬프트 라이브러리 app/studio.py와 같은 규칙: 저장할 때마다 새 버전 ‘마지막 번호 + 1’, 30개 보관,
  임시 파일에 쓴 뒤 바꿔 넣기). 라이브러리 화면에서 검증 없이 고치지 않도록 파일은 따로 둔다.
- 사용자 글은 ‘현재 제작 기준’(assets.STANDARD_ID)에만 쓴다. 이전 기준(v1)으로 만든 결과를 고칠 때는 그 기준의 내장 프롬프트를 쓴다.
- 저장 전 검증: 앱이 채워 넣는 자리(<<QA>> 등)가 내장 프롬프트와 똑같이 있어야 한다. 검증·쓰기에 실패하면 파일을 바꾸지 않으므로
  마지막으로 정상 저장된 프롬프트가 그대로 쓰인다.
- 파일이 손상되면 덮어쓰지 않고 제작을 멈춘다(내장 프롬프트로 몰래 바꾸지 않음) — 화면에서 ‘기본값으로 복원’하면 복구된다.
- 회차별 기록: 실제로 쓴 프롬프트의 버전 이름과 SHA-256을 shortform_versions.prompt_version·요청 기록에 남긴다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

from fastapi import HTTPException

from .. import db
from ..config import DATA

NAMES = {"auto": "자동 제작(처음 기획)", "revise": "부분 수정", "captions": "업로드 정보"}
KEEP = 30
MAX_LEN = 60000
_lock = threading.Lock()
SLOT = re.compile(r"<<[A-Z_]+>>")


class PromptStoreError(RuntimeError):
    pass


def path() -> Path:
    return DATA / "shortform_prompts.json"


def _empty() -> dict:
    return {"version": 1, "items": {}}


def load() -> dict:
    p = path()
    if not p.exists():
        return _empty()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise PromptStoreError(f"숏폼 프롬프트 파일을 읽지 못했습니다({type(e).__name__}) — 덮어쓰지 않았습니다: {p}") from e
    if not isinstance(d, dict) or not isinstance(d.get("items"), dict):
        raise PromptStoreError(f"숏폼 프롬프트 파일 형식이 다릅니다 — 덮어쓰지 않았습니다: {p}")
    return d


def _save(d: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))  # 다시 읽어 확인한 뒤에만 바꿔 넣는다
    os.replace(tmp, p)


def _key(name: str, sid: str) -> str:
    return f"{sid}:{name}"


def slots(text: str) -> list[str]:
    return sorted(set(SLOT.findall(text)))


def _builtin(name: str, sid: str) -> tuple[str, str, str]:
    """(본문, 버전 이름, 파일 이름) — 내장 프롬프트(주석 줄 제외)"""
    from . import assets
    st = assets.standard(sid)
    fn = (st.get("prompts") or {}).get(name) or f"prompt_{name}_v1.txt"
    raw = (assets.STANDARD_DIR / fn).read_text(encoding="utf-8")
    first = raw.splitlines()[0]
    parts = first.split()
    version = f"{parts[1]} {parts[2]}" if len(parts) >= 3 and parts[0] == "#PROMPT" else f"shortform-{name} ?"
    body = "\n".join(l for l in raw.splitlines() if not l.startswith("#")).strip() + "\n"
    return body, version, fn


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def effective(name: str, sid: str) -> tuple[str, str]:
    """제작에 실제로 쓸 (본문, 버전 이름). 사용자 글은 현재 제작 기준에서 ‘사용 중’일 때만."""
    from . import assets
    body, ver, _ = _builtin(name, sid)
    if sid != assets.STANDARD_ID:
        return body, ver
    it = load()["items"].get(_key(name, sid))  # 손상 시 PromptStoreError — 제작을 멈춘다
    if not it or not it.get("active") or not it.get("versions"):
        return body, ver
    cur = it["versions"][-1]
    text = cur["text"]
    if slots(text) != slots(body):  # 내장 프롬프트가 바뀌어 자리가 달라졌으면 쓰지 않는다(안내)
        raise PromptStoreError(f"사용자 프롬프트({NAMES[name]} 사용자 v{cur['v']})의 채움 자리가 현재 기준과 다릅니다 — "
                               "숏폼 프롬프트 화면에서 고치거나 기본값으로 복원하세요.")
    return text.strip() + "\n", f"{ver} · 사용자 v{cur['v']} ({sha(text)[:12]})"


def overview() -> dict:
    from . import assets
    sid = assets.STANDARD_ID
    err = None
    try:
        items = load()["items"]
    except PromptStoreError as e:
        items, err = {}, str(e)
    out = []
    for name, label in NAMES.items():
        body, ver, fn = _builtin(name, sid)
        it = items.get(_key(name, sid)) or {}
        vs = it.get("versions") or []
        active = bool(it.get("active") and vs)
        out.append({"name": name, "label": label, "standard": sid, "builtin": {"version": ver, "file": fn, "text": body, "sha256": sha(body)},
                    "slots": slots(body), "active": active,
                    "effective_version": f"{ver} · 사용자 v{vs[-1]['v']}" if active else ver,
                    "versions": [{"v": v["v"], "at": v["at"], "note": v.get("note", ""), "sha256": sha(v["text"]), "text": v["text"]} for v in vs]})
    return {"standard": sid, "items": out, "error": err, "path": str(path())}


def _check(name: str, text: str, sid: str) -> None:
    body, _, _ = _builtin(name, sid)
    if not text.strip():
        raise HTTPException(400, "프롬프트가 비어 있습니다 — 저장하지 않았습니다(마지막 정상 프롬프트 그대로).")
    if len(text) > MAX_LEN:
        raise HTTPException(400, f"프롬프트가 너무 깁니다({MAX_LEN:,}자 이하) — 저장하지 않았습니다.")
    need, have = set(slots(body)), set(slots(text))
    miss, extra = sorted(need - have), sorted(have - need)
    if miss or extra:
        msg = []
        if miss:
            msg.append("빠진 채움 자리: " + ", ".join(miss))
        if extra:
            msg.append("모르는 채움 자리: " + ", ".join(extra))
        raise HTTPException(400, {"message": "앱이 자료를 채워 넣는 자리가 내장 프롬프트와 달라 저장하지 않았습니다(마지막 정상 프롬프트 그대로).",
                                  "problems": msg})


def save(name: str, text: str, note: str = "") -> dict:
    from . import assets
    if name not in NAMES:
        raise HTTPException(404, "알 수 없는 프롬프트입니다.")
    sid = assets.STANDARD_ID
    text = str(text or "").replace("\r\n", "\n")
    _check(name, text, sid)
    with _lock:
        try:
            d = load()
        except PromptStoreError as e:
            raise HTTPException(409, str(e)) from e
        it = d["items"].setdefault(_key(name, sid), {"name": name, "standard": sid, "active": False, "versions": []})
        last = it["versions"][-1]["text"] if it["versions"] else None
        if text.strip() == _builtin(name, sid)[0].strip() and not it["versions"]:
            raise HTTPException(400, "내장 프롬프트와 같습니다 — 바꾼 내용이 없습니다.")
        if text != last:
            nv = max((int(x.get("v") or 0) for x in it["versions"]), default=0) + 1
            it["versions"].append({"v": nv, "text": text, "note": str(note or "")[:200], "at": db.now()})
            it["versions"] = it["versions"][-KEEP:]
        it["active"] = True
        try:
            _save(d)
        except OSError as e:
            raise HTTPException(500, f"저장하지 못했습니다({type(e).__name__}) — 마지막 정상 프롬프트 그대로 씁니다.") from e
    return overview()


def restore_default(name: str) -> dict:
    """내장 프롬프트로 되돌림(사용자 버전 기록은 지우지 않음). 손상된 파일은 백업해 두고 빈 기록으로 새로 시작."""
    from . import assets
    if name not in NAMES:
        raise HTTPException(404, "알 수 없는 프롬프트입니다.")
    sid = assets.STANDARD_ID
    with _lock:
        try:
            d = load()
        except PromptStoreError:
            p = path()
            bad = p.with_name(f"{p.stem}.damaged-{db.now().replace(':', '').replace(' ', '_')}{p.suffix}")
            os.replace(p, bad)  # 손상 파일은 지우지 않고 이름만 바꿔 보관
            d = _empty()
        it = d["items"].get(_key(name, sid))
        if it:
            it["active"] = False
        _save(d)
    return overview()


def use_version(name: str, v: int) -> dict:
    """이전 사용자 버전을 다시 사용(그 내용으로 새 버전을 만든다 — 기록은 지우지 않음)."""
    from . import assets
    sid = assets.STANDARD_ID
    try:
        it = load()["items"].get(_key(name, sid)) or {}
    except PromptStoreError as e:
        raise HTTPException(409, str(e)) from e
    old = next((x for x in it.get("versions") or [] if int(x["v"]) == int(v)), None)
    if not old:
        raise HTTPException(404, "그 버전을 찾을 수 없습니다.")
    return save(name, old["text"], f"사용자 v{v} 다시 사용")
