"""v1.0.0 공용 AI 실행(파생 소재 추천·인스타툰·스레드) — 기존 codex_runner(ChatGPT 로그인·단일 실행·보호 기록) 그대로.

- 사용자가 버튼을 눌렀을 때(또는 사용자가 켜 둔 ‘원고 완성 후 자동 추천’)만 Codex를 1회 실행한다. 자동 재시도·결제·API 키 없음.
- 작업 폴더: DATA/studio_work/<종류>/<참조>/<작업ID>/ — START_작업지시.md(stdin과 같은 글)·자료/<요청>.json → 결과/<출력>.json.
- 실행 기록 키: 블로그(작업 번호)·숏폼(-작업 번호)과 겹치지 않게 종류별 큰 음수(-1,000,000-참조 등).
- 한 번에 하나(이 모듈의 작업 + 전체 Codex 단일 실행). 프로그램이 꺼지면 진행 중 작업은 ‘중단’(startup) — 미완성 결과는 반영하지 않는다.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from . import codex_runner, db, model_policy
from .config import DATA, load_settings

WORK = DATA / "studio_work"
BASE = {"derive": 1_000_000, "toon": 2_000_000, "thread": 3_000_000}
START_FILE = "START_작업지시.md"
_lock = threading.Lock()
_tasks: dict[str, dict] = {}


class AIError(RuntimeError):
    def __init__(self, msg: str, problems: list[str] | None = None, reason: str = ""):
        super().__init__(msg)
        self.problems = problems or []
        self.reason = reason


class Cancelled(Exception):
    pass


def key(kind: str, ref: int) -> int:
    return -(BASE[kind] + int(ref))


def preflight() -> dict:
    st = codex_runner.status(refresh=True)
    if not st["installed"]:
        raise HTTPException(400, st["auth"]["detail"] or "Codex CLI가 설치되어 있지 않습니다.")
    if not st["auth"]["ok"]:
        raise HTTPException(400, st["auth"]["detail"])
    if not st["ready"]:
        raise HTTPException(400, "Codex 설정에 API 키 로그인 강제·다른 공급자 설정이 있어 시작하지 않습니다: " + ", ".join(st["config_risks"]))
    try:
        codex_runner.check_guard()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(409, str(e)) from e
    if codex_runner.is_running():
        raise HTTPException(409, "다른 Codex 작업이 실행 중입니다. 끝나거나 취소한 뒤 시작하세요.")
    return st


def task_of(kind: str, ref: int) -> dict | None:
    t = _tasks.get(f"{kind}:{ref}")
    if not t:
        return None
    out = {k: v for k, v in t.items() if not k.startswith("_")}
    out["elapsed"] = int((t.get("ended") or time.time()) - t["started"])
    return out


def busy() -> dict | None:
    return next((t for t in _tasks.values() if t["state"] == "running"), None)


def spawn(kind: str, ref: int, label: str, fn, request: dict, on_end=None) -> dict:
    """fn(task) — 끝나면 task.state done/failed/cancelled. on_end(task)는 성공·실패와 관계없이 마지막에(상태 저장용)."""
    with _lock:
        b = busy()
        if b:
            raise HTTPException(409, f"다른 AI 작업({b['label']})이 진행 중입니다. 끝나거나 취소한 뒤 다시 시작하세요.")
        tid = datetime.now().strftime(f"{kind}%Y%m%d_%H%M%S_%f")[:-3]  # 같은 초에 다시 시작해도 겹치지 않게(밀리초)
        task = {"id": tid, "kind": kind, "ref": ref, "label": label, "state": "running", "stage": "preparing", "message": "", "problems": [],
                "started": time.time(), "ended": None, "request": request, "_cancel": threading.Event()}
        _tasks[f"{kind}:{ref}"] = task

    def worker():
        # v1.0.0: 최종 상태는 on_end(상태 저장)가 끝난 뒤에 공개한다 — 먼저 ‘완료’가 보이면 화면이 저장 전 상태를 읽거나
        # 다음 작업이 겹쳐 시작될 수 있었다
        res: dict = {}
        try:
            fn(task)
            res["state"] = "done"
        except Cancelled:
            res.update(state="cancelled", message="사용자가 취소했습니다. 결과는 반영하지 않았습니다.")
        except AIError as e:
            res.update(state="failed", message=str(e), problems=e.problems, reason=e.reason)
        except HTTPException as e:
            res.update(state="failed", message=str(e.detail))
        except Exception as e:  # noqa: BLE001
            res.update(state="failed", message=f"내부 오류로 중단했습니다({e.__class__.__name__}: {str(e)[:200]}). 결과는 반영하지 않았습니다.",
                       trace=traceback.format_exc()[-2000:])
        finally:
            res.setdefault("state", "failed")
            res["ended"] = time.time()
            res["stage"] = res["state"]
            if on_end:
                try:
                    on_end({**task, **res})
                except Exception:  # noqa: BLE001
                    pass
            task.update(res)
    threading.Thread(target=worker, daemon=True).start()
    return task_of(kind, ref)


def cancel(kind: str, ref: int) -> dict:
    t = _tasks.get(f"{kind}:{ref}")
    if not t or t["state"] != "running":
        return {"ok": False, "message": "진행 중인 AI 작업이 없습니다."}
    t["_cancel"].set()
    codex_runner.cancel(key(kind, ref))
    return {"ok": True}


def run_dir(kind: str, ref: int, tid: str) -> Path:
    d = WORK / kind / str(ref) / tid
    d.mkdir(parents=True, exist_ok=False)
    (d / "자료").mkdir()
    (d / "결과").mkdir()
    return d


def run_codex(task: dict, rd: Path, prompt: str, out_name: str, ai: dict, st: dict, images: list[str] | None = None) -> dict:
    """동기 대기 실행 → 결과/<out_name> JSON. 결과가 없거나 JSON이 아니면 AIError(자동 재시도 없음)."""
    (rd / START_FILE).write_text(prompt, encoding="utf-8")
    done = threading.Event()
    box: dict = {}
    s = load_settings()

    def finish(rec: dict) -> None:
        if rec["state"] == "validating":
            if (rd / "결과" / out_name).is_file():
                rec["state"], rec["message"] = "done", f"결과({out_name})를 받았습니다."
            else:
                rec.update(state="failed", reason="no_output", message=f"Codex가 결과/{out_name}을 만들지 않았습니다.")
        box["rec"] = {k: rec.get(k) for k in ("state", "reason", "message", "usage", "model", "effort", "returncode")}
        done.set()
    opts = {"model": ai.get("model"), "effort": ai.get("effort"), "search": False, "images": images or [],
            "windows_sandbox": (st or {}).get("windows_sandbox"), "kind": task["kind"]}
    task["stage"] = "codex"
    try:
        codex_runner.start(key(task["kind"], task["ref"]), task["id"], rd, prompt, opts, finish)
    except RuntimeError as e:
        raise AIError(str(e), reason="busy") from e
    while not done.wait(1.0):
        pass
    # finish 콜백 뒤에도 실행기가 마무리(보호 기록 등)하는 동안은 ‘실행 중’ — 끝날 때까지(최대 15초) 기다려야
    # ‘완료’를 본 사용자가 바로 다음 작업을 시작해도 중복 실행 방지(409)에 걸리지 않는다
    end = time.time() + 15
    while codex_runner.is_running(key(task["kind"], task["ref"])) and time.time() < end:
        time.sleep(0.05)
    rec = box["rec"]
    task["codex"] = rec
    if task["_cancel"].is_set() or rec["state"] == "cancelled":
        raise Cancelled()
    if rec["state"] != "done":
        raise AIError("Codex 실행이 끝나지 않았습니다: " + (rec.get("message") or rec.get("reason") or "원인 미상")
                      + " (자동으로 다시 시도하지 않습니다.)", reason=rec.get("reason") or "")
    try:
        return json.loads((rd / "결과" / out_name).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise AIError(f"Codex 결과({out_name})가 올바른 JSON이 아닙니다({e.__class__.__name__}).", reason="format") from e


def cleanup(rd: Path) -> None:
    try:
        if not codex_runner.is_running():
            shutil.rmtree(rd)
    except OSError:
        pass


def resolve(job: dict | None, task_name: str, body: dict) -> dict:
    try:
        return model_policy.resolve(job or {"extra": "{}"}, task_name, body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def prompt_file(name: str) -> tuple[str, str]:
    p = Path(__file__).resolve().parent / "prompts" / name
    txt = p.read_text(encoding="utf-8")
    first = txt.splitlines()[0]
    return txt, (first.split()[-1] if first.startswith("#PROMPT") else "v?")
