"""Codex 자동 제작(BETA): 공식 OpenAI Codex CLI(`codex exec`)를 비대화형으로 실행한다.

확인한 공식 자료(2026-11-26): 설치된 codex-cli 0.172.0의 `--help`·`exec --help`, learn.chatgpt.com Codex 문서
- `codex exec [OPTIONS] [PROMPT]`: PROMPT가 없거나 `-`이면 표준 입력에서 지시문을 읽는다 → 한글·긴 지시문을
  명령줄이 아니라 stdin(UTF-8)으로 전달한다(명령줄 길이·인코딩·셸 해석 문제 회피).
- `--json`: 진행 이벤트 JSONL(thread.started, turn.started, item.started/completed, turn.completed(usage), turn.failed, error)
- 전역 옵션 `-a/--ask-for-approval never`, `--search`(내장 웹 검색 — 샌드박스 네트워크와 별개인 호스팅 도구)
- `-s workspace-write`(쓰기는 작업 폴더로 제한. 작업 폴더 밖 읽기까지 막는 완전 격리는 아님)
- `-m`(모델), `-c model_reasoning_effort="…"`(추론 강도), `-i`(이미지 첨부), `-C`(작업 폴더), `-o`(마지막 메시지 파일),
  `--ephemeral`(세션 파일을 남기지 않음), `--ignore-user-config`(사용자 config.toml 미적용, 인증은 그대로)
- `codex login status`: "Logged in using ChatGPT"(구독) / API 키 로그인 구분
- 모델·지원 추론 강도: CLI가 계정 기준으로 받아 둔 `~/.codex/models_cache.json`(visibility=list)만 사용 — 하드코딩하지 않음

원칙
- ChatGPT 로그인일 때만 실행. API 키 로그인·판별 불가 → 실행하지 않음. OPENAI_API_KEY 등은 실행 환경에서 제거.
- 사용자 config.toml은 기본적으로 쓰지 않는다(MCP·플러그인·컴퓨터 사용 등 추가 권한이 자동 작업에 섞이지 않도록).
  Windows 샌드박스 방식(windows.sandbox)만 사용자 설정 값을 그대로 넘긴다.
- 셸을 거치지 않고 실행 파일을 인수 목록으로 직접 실행한다(.cmd/.bat는 cmd.exe 해석 위험 때문에 실행하지 않음).
- 동시에 1개만 실행. 취소 시 프로세스 트리를 종료하고 실제 종료를 확인한다. 자동 재시도·자동 결제·권한 상승 없음.
- 로그에서 키·토큰 형태 문자열을 가린다. 토큰 사용량은 참고 정보이며 구독 잔여량·요금이 아니다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import load_settings

BLOCK_ENV = ["OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_ORG_ID", "OPENAI_ORGANIZATION",
             "OPENAI_PROJECT_ID", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "ANTHROPIC_API_KEY"]
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_\-]{12,}|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+|[A-Za-z0-9_\-]{48,})")
LIMIT_HINTS = ("usage limit", "rate limit", "rate_limit", "429", "quota", "too many requests", "limit reached",
               "you've hit your", "사용량 한도", "insufficient_quota", "credits")
AUTH_HINTS = ("401", "unauthorized", "not logged in", "login", "token expired", "refresh token", "authentication", "로그인")
NET_HINTS = ("network", "connection", "timed out", "dns", "stream disconnected", "econnreset", "unreachable")
STATE_LABEL = {"idle": "제작 대기", "preparing": "자료 준비", "running": "AI 실행 중", "validating": "결과물 검증 중",
               "importing": "결과물 가져오기", "done": "제작 완료", "partial": "부분 완료", "review": "검수 필요", "failed": "실패",
               "cancelled": "사용자 취소"}

_lock = threading.Lock()
_runs: dict[int, dict] = {}


def _scrub(text: str) -> str:
    return SECRET_RE.sub("[가림]", text or "")


def _clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in BLOCK_ENV}
    env["NO_COLOR"] = "1"
    return env


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def find_codex() -> dict:
    """실행 파일 찾기 → {"path", "argv"(실행 접두), "kind"} 또는 {"error"}"""
    s = load_settings()
    cands: list[Path] = []
    if s.get("codex_path"):
        cands.append(Path(s["codex_path"]))
    npm = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@openai" / "codex"
    for arch, triple in (("x64", "x86_64-pc-windows-msvc"), ("arm64", "aarch64-pc-windows-msvc")):
        cands.append(npm / "node_modules" / "@openai" / f"codex-win32-{arch}" / "vendor" / triple / "bin" / "codex.exe")
    w = shutil.which("codex.exe") or shutil.which("codex")
    if w:
        cands.append(Path(w))
    cands.append(npm / "bin" / "codex.js")
    for p in cands:
        if not p or not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext == ".exe" or (ext == "" and sys.platform != "win32"):
            return {"path": str(p), "argv": [str(p)], "kind": "exe"}
        if ext == ".js":
            node = shutil.which("node.exe") or shutil.which("node")
            if node:
                return {"path": str(p), "argv": [node, str(p)], "kind": "node"}
        if ext == ".py":  # 테스트용 모의 CLI
            return {"path": str(p), "argv": [sys.executable, str(p)], "kind": "python"}
        # .cmd/.bat: cmd.exe 인수 해석 위험 → 실행하지 않고 다음 후보
    return {"error": "Codex CLI를 찾지 못했습니다. 공식 npm 패키지(@openai/codex)를 설치했는지 확인하세요."}


def _run_quick(argv: list[str], timeout: int = 20) -> tuple[int, str]:
    r = subprocess.run(argv, capture_output=True, timeout=timeout, env=_clean_env(), stdin=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = (r.stdout or b"").decode("utf-8", errors="replace") + "\n" + (r.stderr or b"").decode("utf-8", errors="replace")
    return r.returncode, out.strip()


def parse_login(code: int, out: str) -> dict:
    low = (out or "").lower()
    if "api key" in low or "apikey" in low or "api_key" in low:
        return {"ok": False, "method": "api_key", "detail": "API 키로 로그인되어 있습니다 → API 요금이 생길 수 있어 자동 제작을 시작하지 않습니다. `codex logout` 후 ChatGPT 계정으로 다시 로그인하세요."}
    if code == 0 and "logged in using chatgpt" in low:
        return {"ok": True, "method": "chatgpt", "detail": "ChatGPT 계정으로 로그인됨"}
    if "not logged in" in low or code != 0:
        return {"ok": False, "method": "none", "detail": "로그인되어 있지 않거나 로그인이 만료되었습니다. 터미널에서 `codex login`으로 ChatGPT 계정 로그인 후 다시 확인하세요."}
    return {"ok": False, "method": "unknown", "detail": "로그인 방식을 판별할 수 없어 자동 제작을 시작하지 않습니다."}


def models() -> dict:
    """CLI가 계정 기준으로 받아 둔 모델 목록(표시 대상만). 없으면 빈 목록 → CLI 기본값만 사용."""
    p = _codex_home() / "models_cache.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"models": [], "source": None, "note": "모델 목록 파일이 없습니다(Codex를 한 번 실행하면 생깁니다). CLI 기본 모델로 실행합니다."}
    out = []
    for m in (d.get("models") or []):
        if not isinstance(m, dict) or m.get("visibility") != "list" or not m.get("slug"):
            continue
        levels = [x.get("effort") if isinstance(x, dict) else str(x) for x in (m.get("supported_reasoning_levels") or [])]
        up = m.get("upgrade") if isinstance(m.get("upgrade"), dict) else None
        out.append({"slug": str(m["slug"]), "name": str(m.get("display_name") or m["slug"]), "efforts": [x for x in levels if x],
                    "default_effort": m.get("default_reasoning_level"), "priority": m.get("priority") or 99,
                    "description": str(m.get("description") or "")[:120],
                    # 목록이 알려 주는 종료 예정(retirement_at)·대체 모델 — 앱이 자동으로 바꾸지는 않는다
                    "retiring": {"at": up.get("retirement_at"), "replacement": up.get("model")} if up else None})
    out.sort(key=lambda x: x["priority"])
    rec = None
    if out:  # 추천: 종료 예정이 아닌 목록 최상위 모델 + medium(지원 시) — 특정 모델명을 코드에 고정하지 않는다
        top = next((x for x in out if not x["retiring"]), out[0])
        rec = {"model": top["slug"], "effort": "medium" if "medium" in top["efforts"] else top["default_effort"]}
    return {"models": out, "recommended": rec, "source": "models_cache.json", "fetched_at": d.get("fetched_at"),
            "client_version": d.get("client_version")}


def _user_windows_sandbox() -> str | None:
    try:
        txt = (_codex_home() / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^\[windows\][^\[]*?^\s*sandbox\s*=\s*\"([A-Za-z_\-]+)\"", txt, re.M | re.S)
    return m.group(1) if m else None


def config_risks() -> list[str]:
    """사용자 config.toml에서 API 키 로그인 강제·다른 공급자 설정 확인(값은 출력하지 않음)"""
    try:
        txt = (_codex_home() / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return []
    found = []
    if re.search(r'^\s*forced_login_method\s*=\s*"api"', txt, re.M):
        found.append("forced_login_method = api")
    m = re.search(r'^\s*model_provider\s*=\s*"([^"]+)"', txt, re.M)
    if m and m.group(1) != "openai":
        found.append(f"model_provider = {m.group(1)}")
    if re.search(r'^\s*preferred_auth_method\s*=\s*"apikey"', txt, re.M):
        found.append("preferred_auth_method = apikey")
    return found


_status_cache: dict = {}


def status(refresh: bool = False) -> dict:
    if _status_cache and not refresh and time.time() - _status_cache.get("at", 0) < 60:
        return _status_cache["res"]
    f = find_codex()
    res = {"installed": "error" not in f, "path": f.get("path"), "kind": f.get("kind"), "version": None,
           "auth": {"ok": False, "method": "none", "detail": f.get("error", "")}, "env_removed": [k for k in BLOCK_ENV if os.environ.get(k)],
           "config_risks": config_risks(), "windows_sandbox": _user_windows_sandbox()}
    if res["installed"]:
        try:
            code, out = _run_quick(f["argv"] + ["--version"])
            res["version"] = out.splitlines()[0][:60] if code == 0 and out else None
            code, out = _run_quick(f["argv"] + ["login", "status"])
            res["auth"] = parse_login(code, _scrub(out))
        except (OSError, subprocess.TimeoutExpired) as e:
            res["auth"] = {"ok": False, "method": "unknown", "detail": f"Codex 상태를 확인하지 못했습니다({e.__class__.__name__})."}
    res["ready"] = res["installed"] and res["auth"]["ok"]  # 사용자 config.toml은 적용하지 않으므로 config_risks는 참고 정보
    res["models"] = models()
    try:  # v0.6.4: 버전 변경·기능 상태(로컬 명령만, AI 호출 없음). 확인 실패는 표시만 하고 실행은 막지 않는다
        from . import codex_compat
        res["compat"] = codex_compat.summary(res, f.get("argv") if res["installed"] else None, _run_quick)
    except Exception as e:  # noqa: BLE001
        res["compat"] = {"state": "unknown", "error": f"호환성 정보를 확인하지 못했습니다({e.__class__.__name__})"}
    res["process_tracking"] = TRACKING  # unsupported면 하위 프로세스 종료는 확인하지 못하고 부모만 확인
    _status_cache.update(at=time.time(), res=res)
    return res


MODEL_RE = re.compile(r"model[^\n]{0,80}(not (supported|found|available|exist)|does not exist|unsupported|unknown|not have access|no access|deprecated|retired)"
                      r"|(unsupported|unknown|invalid) model|모델[^\n]{0,20}(지원하지|사용할 수 없)", re.I)


def classify(text: str) -> str | None:
    low = (text or "").lower()
    if any(h in low for h in LIMIT_HINTS):
        return "limit"
    if MODEL_RE.search(text or ""):
        return "model"  # 선택한 모델을 쓸 수 없음 — 다른 모델로 자동 전환하지 않는다
    if any(h in low for h in AUTH_HINTS):
        return "auth"
    if any(h in low for h in NET_HINTS):
        return "network"
    return None


REASON_TEXT = {
    "limit": "ChatGPT 구독 사용량 한도에 도달했거나 요청이 제한되었습니다. 추가 결제 없이 중단했습니다. 한도가 초기화된 뒤 다시 시도하거나 Work 방식으로 이어가세요.",
    "auth": "ChatGPT 로그인 확인에 실패했습니다(만료 등). 터미널에서 `codex login` 후 다시 시도하세요.",
    "model": "선택한 모델을 이 계정·Codex CLI에서 사용할 수 없다는 응답을 받았습니다. 다른 모델을 직접 골라 다시 시도하세요(앱이 다른 모델로 바꿔 실행하지 않습니다).",
    "network": "인터넷 연결 문제로 작업이 중단된 것으로 보입니다. 연결을 확인한 뒤 다시 시도하세요.",
    "timeout": "제한 시간 안에 끝나지 않아 작업을 중단했습니다.",
    "exit": "Codex가 오류로 종료되었습니다. 실행 기록을 확인하세요.",
    "no_turn": "작업 완료 신호(turn.completed)를 받지 못했습니다.",
    "prompt": "지시문을 Codex에 전달하지 못했습니다.",
    "start": "Codex를 실행하지 못했습니다.",
    "guard": "프로세스 보호 기록(data/codex_guard.json)을 저장하지 못해 Codex를 멈추고 종료를 확인했습니다. 데이터 폴더의 쓰기 권한·디스크 공간(기록 파일이 손상됐다면 화면의 ‘보호 기록 복구’ 안내)을 확인한 뒤 다시 시도하세요.",
}


def describe(ev: dict) -> str | None:
    """JSONL 이벤트 → 사용자용 한 줄 안내(확인되는 내용만)"""
    t = ev.get("type", "")
    item = ev.get("item") or {}
    it = item.get("type") or item.get("item_type") or ""
    if t == "thread.started":
        return "Codex 작업을 시작했습니다."
    if t == "turn.started":
        return "지시문을 읽고 작업하는 중입니다."
    if t in ("item.started", "item.completed"):
        done = t == "item.completed"
        if it == "command_execution":
            cmd = str(item.get("command") or "")[:120]
            return f"{'명령 완료' if done else '명령 실행'}: {cmd}"
        if it == "web_search":
            act = item.get("action") if isinstance(item.get("action"), dict) else {}
            q = str(item.get("query") or act.get("query") or "")[:100]
            return f"웹 검색: {q}" if q else "웹 검색"
        if it in ("file_change", "patch_apply"):
            ch = item.get("changes") or []
            paths = ", ".join(str(c.get("path", ""))[-60:] for c in ch[:4] if isinstance(c, dict))
            return f"파일 변경: {paths}" if done and paths else ("파일 변경" if done else None)
        if it == "agent_message" and done:
            return "Codex: " + str(item.get("text") or "")[:300]
        if it in ("image_generation", "image_gen", "imagegen"):
            return "이미지 생성 " + ("완료" if done else "중")
        if it == "error":
            return "오류: " + str(item.get("message") or "")[:300]
        if done and it and it not in ("reasoning",):
            return f"{it} 완료"
        return None
    if t == "turn.completed":
        return "Codex가 작업을 마쳤다고 알렸습니다."
    if t == "turn.failed":
        err = ev.get("error") or {}
        return "작업 실패: " + str(err.get("message") if isinstance(err, dict) else err)[:300]
    if t == "error":
        return "오류: " + str(ev.get("message") or "")[:300]
    return None


def build_argv(launcher: list[str], run_dir: Path, opts: dict) -> list[str]:
    """실행 인수 목록(셸 미사용). 사용자 입력은 인수에 넣지 않는다(지시문은 stdin)."""
    argv = list(launcher) + ["--ask-for-approval", "never"]
    if opts.get("search"):
        argv.append("--search")
    argv += ["exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "--json", "--ephemeral", "--color", "never",
             "-C", str(run_dir), "-o", str(run_dir / "_codex" / "last_message.md")]
    argv.append("--ignore-user-config")  # 사용자 config.toml(MCP·플러그인 등)은 항상 적용하지 않음(옵션 없음)
    ws = opts.get("windows_sandbox")
    if ws and re.fullmatch(r"[A-Za-z_\-]+", ws):
        argv += ["-c", f'windows.sandbox="{ws}"']
    if opts.get("model"):
        argv += ["-m", opts["model"]]
    if opts.get("effort"):
        argv += ["-c", f'model_reasoning_effort="{opts["effort"]}"']
    for img in opts.get("images") or []:
        argv += ["-i", str(img)]
    argv += ["--", "-"]  # 지시문은 표준 입력(UTF-8)
    return argv


def validate_choice(model: str | None, effort: str | None) -> tuple[str | None, str | None]:
    """목록에 있는 모델·추론 강도만 허용. 모델을 비워 보내면 사용자가 ‘CLI 기본 모델’을 고른 것으로 본다.
    v0.4.1: 모델을 직접 골랐는데 목록(캐시)이 없어 확인할 수 없으면 CLI 기본값으로 바꾸지 않고 실행하지 않는다."""
    model = model or None
    effort = effort or None
    ms = models()["models"]
    if not ms:
        if model or effort:
            raise ValueError("모델 목록(models_cache.json)을 읽을 수 없어 고른 모델"
                             + (f"({model})" if model else "") + "·추론 강도를 확인할 수 없습니다. 고른 값을 CLI 기본값으로 바꾸지 않고 실행하지 않았습니다. "
                             "모델 선택에서 ‘CLI 기본 모델’을 직접 고르거나, Codex를 한 번 실행해 목록이 생긴 뒤 다시 고르세요.")
        return None, None
    if model:
        m = next((x for x in ms if x["slug"] == model), None)
        if not m:
            raise ValueError(f"이 계정·CLI에서 확인되지 않은 모델입니다: {model}")
        if effort and effort not in m["efforts"]:
            raise ValueError(f"{m['name']}에서 지원하지 않는 추론 강도입니다: {effort}")
    elif effort:
        raise ValueError("추론 강도를 고르려면 모델도 고르세요(모델별 지원 범위가 다릅니다).")
    return model, effort


ACTIVE = ("preparing", "running", "validating", "importing")


# ───────────────────────── 프로세스 트리 추적·종료 확인
# 프로세스 상태는 세 가지로 구분한다: alive(살아 있음) / dead(끝남) / unknown(접근 거부·API 실패 등으로 확인 불가).
# unknown은 절대 종료 성공으로 보지 않는다. PID 재사용은 생성 시각으로 구분한다.
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    TRACKING = "windows"  # Toolhelp 스냅숏 + 생성 시각(GetProcessTimes)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _PE32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.OpenProcess.restype = wintypes.HANDLE

    def _proc_table() -> list[tuple[int, int]] | None:
        """[(pid, 부모 pid)]. 목록을 못 읽으면 OSError(‘하위 프로세스 없음’과 구분)"""
        snap = _k32.CreateToolhelp32Snapshot(0x2, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), "프로세스 목록(CreateToolhelp32Snapshot)을 읽지 못함")
        out = []
        try:
            e = _PE32()
            e.dwSize = ctypes.sizeof(_PE32)
            ok = _k32.Process32FirstW(snap, ctypes.byref(e))
            if not ok:
                raise OSError(ctypes.get_last_error(), "프로세스 목록(Process32FirstW)을 읽지 못함")
            while ok:
                out.append((int(e.th32ProcessID), int(e.th32ParentProcessID)))
                ok = _k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            _k32.CloseHandle(snap)
        return out

    def _proc_names() -> dict[int, str] | None:
        """{pid: 실행 파일 이름}. 못 읽으면 OSError"""
        snap = _k32.CreateToolhelp32Snapshot(0x2, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), "프로세스 목록을 읽지 못함")
        out = {}
        try:
            e = _PE32()
            e.dwSize = ctypes.sizeof(_PE32)
            ok = _k32.Process32FirstW(snap, ctypes.byref(e))
            if not ok:
                raise OSError(ctypes.get_last_error(), "프로세스 목록을 읽지 못함")
            while ok:
                out[int(e.th32ProcessID)] = str(e.szExeFile)
                ok = _k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            _k32.CloseHandle(snap)
        return out

    def _probe(pid: int) -> tuple[str, int | None]:
        h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            # 87(ERROR_INVALID_PARAMETER) = 그런 PID 없음 → 끝남. 그 밖(5 접근 거부 등) → 확인 불가
            return ("dead", None) if ctypes.get_last_error() == 87 else ("unknown", None)
        try:
            c, x, k, u = (wintypes.FILETIME() for _ in range(4))
            if not _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(x), ctypes.byref(k), ctypes.byref(u)):
                return ("unknown", None)
            ct = (c.dwHighDateTime << 32) | c.dwLowDateTime
            code = wintypes.DWORD()
            if not _k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return ("unknown", ct)
            return ("alive", ct) if code.value == 259 else ("dead", ct)  # 259 = STILL_ACTIVE
        finally:
            _k32.CloseHandle(h)

    def _terminate(pid: int) -> None:
        h = _k32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if h:
            try:
                _k32.TerminateProcess(h, 1)
            finally:
                _k32.CloseHandle(h)
elif os.path.isdir("/proc/self"):  # Linux: /proc 기반 추적(검수 환경용 — 실제 사용 PC는 Windows)
    TRACKING = "linux-proc"

    def _stat(pid: int) -> list[str]:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            data = fh.read().decode("utf-8", errors="replace")
        return data[data.rindex(")") + 2:].split()  # [0]=상태, [1]=부모 pid, [19]=시작 시각(부팅 후 틱)

    def _proc_names() -> dict[int, str] | None:
        out = {}
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    with open(f"/proc/{name}/comm", encoding="utf-8", errors="replace") as fh:
                        out[int(name)] = fh.read().strip()
                except OSError:
                    continue
        return out

    def _proc_table() -> list[tuple[int, int]] | None:
        out = []
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    out.append((int(name), int(_stat(int(name))[1])))
                except (OSError, ValueError, IndexError):
                    continue  # 목록을 읽는 사이 끝난 프로세스
        return out

    def _probe(pid: int) -> tuple[str, int | None]:
        try:
            st = _stat(pid)
        except FileNotFoundError:
            return ("dead", None)
        except (OSError, ValueError, IndexError):
            return ("unknown", None)
        try:
            ct = int(st[19])
        except (ValueError, IndexError):
            return ("unknown", None)
        return ("dead", ct) if st[0] in ("Z", "X", "x") else ("alive", ct)

    def _terminate(pid: int) -> None:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
else:  # pragma: no cover — 하위 프로세스 추적 미지원: 부모 프로세스만 확인(상태에 tracking="unsupported" 표시)
    TRACKING = "unsupported"

    def _proc_table() -> list[tuple[int, int]] | None:
        return None

    def _proc_names() -> dict[int, str] | None:
        return None

    def _probe(pid: int) -> tuple[str, int | None]:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return ("dead", None)
        except OSError:
            return ("unknown", None)
        return ("alive", None)

    def _terminate(pid: int) -> None:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


KILL_WAIT = 15.0  # 종료 확인 대기(초)


def _state(pid: int, ct) -> str:
    """기록한 생성 시각과 비교한 상태. 생성 시각을 모르면 살아 있는 PID가 같은 프로세스인지 알 수 없으므로 unknown."""
    s, c = _probe(pid)
    if s != "alive":
        return s
    if ct is None or c is None:
        return "unknown"
    return "alive" if c == ct else "dead"  # 생성 시각이 다르면 PID만 재사용된 다른 프로세스


def _holds_parent(rec: dict) -> bool:
    """부모 프로세스 객체를 쥐고 있어 그 PID가 다른 프로세스에 재사용되지 않는 상태인지"""
    proc = rec.get("proc")
    return proc is not None and (TRACKING == "windows" or proc.poll() is None)


def _scan(rec: dict) -> bool:
    """기록한 트리에 새 하위 프로세스를 더한다. 프로세스 목록을 읽지 못했거나 추적을 지원하지 않으면 False."""
    tree = rec.setdefault("_tree", {})
    table = _proc_table()  # 실패 시 OSError
    if table is None:
        return False
    kids: dict[int, list[int]] = {}
    for pid, ppid in table:
        kids.setdefault(ppid, []).append(pid)
    parent = rec.get("pid")
    # PID 재사용 오인 방지: 살아 있음이 확인된 프로세스(또는 핸들을 쥔 부모)의 자식만 찾고, 부모보다 먼저 생긴 프로세스는 제외
    stack = [(pid, ct) for pid, ct in list(tree.items())
             if (pid == parent and _holds_parent(rec)) or _state(pid, ct) == "alive"]
    while stack:
        p, pct = stack.pop()
        for c in kids.get(p, []):
            if c in tree or c == parent:
                continue
            s, cct = _probe(c)
            if s == "dead" or (cct is not None and pct is not None and cct < pct):
                continue
            tree[c] = cct  # 확인 불가(unknown)면 생성 시각 None으로 남겨 종료 확인 대상에 포함
            if s == "alive":
                stack.append((c, cct))
    return True


def _scan_safe(rec: dict) -> bool:
    try:
        ok = _scan(rec)
    except Exception:  # noqa: BLE001 — 목록 API 실패는 ‘종료됨’이 아니라 ‘확인 불가’
        ok = False
    if not ok and TRACKING != "unsupported":
        rec["track_errors"] = rec.get("track_errors", 0) + 1
    return ok or TRACKING == "unsupported"


def _track(rec: dict) -> None:
    """실행 중 하위 프로세스를 주기적으로 기록하고 보호 기록 파일에 남긴다(부모가 먼저 끝나 고아가 된 하위 프로세스도 대상)"""
    proc = rec.get("proc")
    n = 0
    while proc and proc.poll() is None and not rec.get("_stop_track"):
        _scan_safe(rec)
        n += 1
        if GUARD_RECHECK_SEC and n % max(1, int(GUARD_RECHECK_SEC)) == 0:
            rec.pop("_saved", None)  # v0.4.2: 바뀐 게 없어도 주기적으로 다시 저장 — 실행 중 기록 손상·저장 실패를 놓치지 않게
        _guard_save(rec)
        if rec.get("guard_error") and not rec.get("guard_abort"):
            # v0.4.2: 실행 중 보호 기록을 남기지 못하면 강제 종료 뒤 보호를 되살릴 수 없다 → 바로 멈추고 종료를 확인
            rec["guard_abort"] = True
            rec["kill_confirmed"] = _kill_tree(rec)
        time.sleep(1.0)


def _codex_procs() -> list[int] | None:
    """이름에 codex가 들어간 실행 중 프로세스(이 프로그램 제외). 목록을 못 읽으면 None(‘없음’과 구분)."""
    try:
        names = _proc_names()
    except OSError:
        return None
    if names is None:
        return None
    me = os.getpid()
    return [p for p, n in names.items() if p != me and re.search(r"codex", n or "", re.I)]


def _kill_tree(rec: dict) -> bool:
    """부모와 기록된 모든 하위 프로세스를 끝내고, 전부 끝났는지 실제로 확인한다.
    추적 정보가 없거나, 프로세스 목록을 읽지 못했거나, 접근 거부 등으로 상태를 모르면 False(종료 성공으로 보지 않음)."""
    proc = rec.get("proc")
    tree = rec.setdefault("_tree", {})
    parent = rec.get("pid")
    if rec.get("starting") and proc is None:
        # v0.4.1: 지난 실행이 Codex를 띄우는 도중 프로그램이 꺼져 PID 기록이 없는 경우 — 실행 중인 codex 프로세스가 없음을 확인해야 해제.
        # 사용자가 따로 띄운 Codex일 수도 있으므로 앱이 끝내지 않는다(관찰만).
        found = _codex_procs()
        if found is None:
            rec.update(alive_pids=[], unknown_pids=[], kill_detail="프로세스 목록을 읽지 못해 Codex 실행 여부를 확인할 수 없습니다")
            return False
        for p in found:
            tree.setdefault(p, _probe(p)[1])
        rec["_no_kill"] = True
        if not tree:
            rec.update(alive_pids=[], unknown_pids=[])
            rec.pop("kill_detail", None)
            return True
    if not tree and proc is None:
        rec.update(alive_pids=[], unknown_pids=[], kill_detail="추적 정보가 없어 종료를 확인할 수 없습니다")
        return False
    _scan_safe(rec)
    if proc is not None and proc.poll() is None:
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=20,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                proc.kill()
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
    end = time.time() + KILL_WAIT
    while True:
        scan_ok = _scan_safe(rec)
        alive, unknown = [], []
        for pid, ct in list(tree.items()):
            if pid == parent and proc is not None:
                s = "alive" if proc.poll() is None else "dead"
            else:
                s = _state(pid, ct)
            if s == "alive":
                alive.append(pid)
            elif s == "unknown":
                unknown.append(pid)
        if not alive and not unknown and scan_ok:
            rec.update(alive_pids=[], unknown_pids=[])
            rec.pop("kill_detail", None)
            return True
        if time.time() >= end:
            break
        for pid in alive:
            if pid == parent and proc is not None:
                try:
                    proc.kill()
                except OSError:
                    pass
            elif tree.get(pid) is not None and not rec.get("_no_kill"):  # 생성 시각으로 같은 프로세스임을 확인한 것만 직접 종료
                _terminate(pid)
        time.sleep(0.3)
    why = []
    if alive:
        why.append("아직 실행 중 PID " + ", ".join(map(str, alive[:6])))
    if unknown:
        why.append("상태 확인 불가(접근 거부 등) PID " + ", ".join(map(str, unknown[:6])))
    if not scan_ok:
        why.append("프로세스 목록을 읽지 못함")
    rec.update(alive_pids=alive, unknown_pids=unknown, kill_detail=" · ".join(why))
    return False


# ───────────────────────── 종료 미확인 보호 기록(프로그램 재시작·Ctrl+C·강제 종료 후에도 유지)
_glock = threading.Lock()
GUARD_RECHECK_SEC = 5  # 실행 중 보호 기록을 다시 확인하는 간격(초)


class GuardProblem(RuntimeError):
    """v0.4.2: 보호 기록 파일이 손상됐거나 읽을 수 없어 Codex 프로세스 보호 상태를 알 수 없음 → 새 실행·자료 삭제를 막는다"""


# 보호 기록을 믿을 수 없는 상태(손상·읽기 실패). None이면 정상. 사용자가 ‘보호 기록 복구’를 하기 전까지 유지한다.
_guard_problem: dict | None = None


def _guard_path() -> Path:
    from .config import DATA
    return DATA / "codex_guard.json"


def _flag_guard(kind: str, detail: str) -> None:
    global _guard_problem
    if _guard_problem is None:
        _guard_problem = {"kind": kind, "detail": detail, "at": time.time(), "path": str(_guard_path())}


def guard_problem() -> dict | None:
    """화면 안내용: 문제 종류·원인·복구 방법(정상이면 None)"""
    if _guard_problem is None:
        return None
    g = dict(_guard_problem)
    g["message"] = guard_problem_text()
    return g


def guard_problem_text() -> str:
    g = _guard_problem or {}
    why = {"corrupt": "손상되어(형식이 맞지 않음)", "incomplete": "불완전해(프로세스 정보 누락)"}.get(
        g.get("kind"), "읽을 수 없어(권한·다른 프로그램 사용 등)")
    return (f"Codex 프로세스 보호 기록(data\\codex_guard.json)이 {why} 지난 Codex 실행이 끝났는지 확인할 수 없습니다"
            f"{' — ' + g['detail'] if g.get('detail') else ''}. 안전을 위해 새 AI 실행과 작업·임시 자료 삭제·정리를 막았습니다. "
            "복구 방법: 작업 관리자에서 codex 프로세스가 모두 끝났는지 확인한 뒤 Codex 제작 화면의 ‘보호 기록 복구’를 누르세요. "
            "파일을 다시 읽을 수 있으면 그대로 이어서 보호하고, 손상된 파일은 지우지 않고 옆에 보관한 뒤 새 기록을 만듭니다.")


def check_guard() -> None:
    """보호 상태를 알 수 없으면 GuardProblem(새 실행·삭제·정리 경로에서 먼저 호출 — 원인과 복구 방법 안내)"""
    if _guard_problem is not None:
        raise GuardProblem(guard_problem_text())


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _guard_entry_issue(key: str, g) -> tuple[str, str] | None:
    """v0.4.3: 보호 기록 항목 하나의 구조 검증. 정상(실행 중 기록·‘시작 중’ 기록)이면 None,
    아니면 (종류, 원인) — corrupt: 알아볼 수 없는 항목·잘못된 필드 / incomplete: 프로세스 정보(PID) 누락.
    PID가 없거나 빈 목록이라는 사실을 ‘종료됨’의 증거로 쓰지 않기 위해, 시작·실행 중 읽기·저장이 모두 이 기준을 쓴다."""
    if not isinstance(g, dict):
        return "corrupt", "알아볼 수 없는 항목이 있음"
    jid = g.get("job_id")
    if not _is_int(jid) or str(jid) != str(key):
        return "corrupt", "알아볼 수 없는 항목이 있음"
    for f in ("run", "run_dir", "tracking"):
        if g.get(f) is not None and not isinstance(g.get(f), str):
            return "corrupt", f"잘못된 필드({f})"
    if g.get("started") is not None and (not isinstance(g["started"], (int, float)) or isinstance(g["started"], bool)):
        return "corrupt", "잘못된 필드(started)"
    for f in ("parent", "app_pid"):
        if g.get(f) is not None and not (_is_int(g[f]) and g[f] > 0):
            return "corrupt", f"잘못된 필드({f})"
    if "starting" in g and not isinstance(g["starting"], bool):
        return "corrupt", "잘못된 필드(starting)"
    pids = g.get("pids")
    if pids is not None:
        if not isinstance(pids, dict):
            return "corrupt", "잘못된 필드(pids)"
        for k, c in pids.items():
            if not (isinstance(k, str) and k.isdigit() and int(k) > 0):
                return "corrupt", "잘못된 필드(pids)"
            if c is not None and (not isinstance(c, (int, float)) or isinstance(c, bool)):
                return "corrupt", "잘못된 필드(pids)"
    parent = g.get("parent")
    if g.get("starting") is True and not pids:
        # 정상 ‘시작 중’ 기록: 프로세스를 만들기 직전이라 PID가 없다(부모 PID가 있으면 PID 목록을 잃은 것)
        return ("incomplete", "시작 중 기록에 부모 PID만 있고 PID 목록이 없음") if parent is not None else None
    if not pids:
        return "incomplete", "프로세스 PID 목록이 없거나 비어 있음"
    if parent is not None and str(parent) not in pids:
        return "incomplete", "부모 PID가 PID 목록에 없음"
    return None


def _guard_load() -> dict:
    """보호 기록 읽기. 파일이 없으면 빈 기록(정상). 손상·읽기 실패는 빈 기록으로 보지 않고 GuardProblem(파일은 그대로 둠)."""
    p = _guard_path()
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as e:
        if isinstance(e, UnicodeDecodeError):
            _flag_guard("corrupt", "글자 인코딩이 깨짐")
        else:
            _flag_guard("unreadable", f"읽기 실패({e.__class__.__name__})")
        raise GuardProblem(guard_problem_text()) from e
    try:
        d = json.loads(raw)
    except ValueError as e:
        _flag_guard("corrupt", "JSON 형식이 아님" if raw.strip() else "빈 파일")
        raise GuardProblem(guard_problem_text()) from e
    if not isinstance(d, dict):
        _flag_guard("corrupt", "기록 형식이 아님")
        raise GuardProblem(guard_problem_text())
    for key, g in d.items():  # v0.4.3: 최상위 형식뿐 아니라 항목 구조도 검증(불완전한 기록은 그대로 두고 차단)
        bad = _guard_entry_issue(key, g)
        if bad:
            _flag_guard(*bad)
            raise GuardProblem(guard_problem_text())
    return d


def _guard_write(d: dict) -> bool:
    """보호 기록 저장. 실패를 조용히 넘기지 않고 False를 돌려준다(v0.4.0)."""
    p = _guard_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)  # 중간에 꺼져도 깨진 파일이 남지 않게
        return True
    except OSError:
        return False


def guard_writable() -> bool:
    """실행 전 점검: 보호 기록 파일을 쓸 수 있는지(못 쓰면 강제 종료 후 보호를 되살릴 수 없으므로 시작하지 않는다).
    v0.4.2: 손상·읽기 실패한 기록은 ‘쓸 수 있음’으로 보지 않고, 빈 기록으로 덮어쓰지도 않는다."""
    if _guard_problem is not None:
        return False
    with _glock:
        try:
            d = _guard_load()
        except GuardProblem:
            return False
        return _guard_write(d)


def _guard_save(rec: dict) -> None:
    """실행 중·종료 미확인 프로세스 정보(PID·생성 시각)를 파일에 남긴다(바뀐 경우만)."""
    snap = {str(p): c for p, c in (rec.get("_tree") or {}).items()}
    if not snap or rec.get("_saved") == snap:
        return
    ok = False
    for attempt in range(2):  # 순간적인 파일 잠금(백신 검사 등)은 한 번 더 시도
        with _glock:
            try:
                d = _guard_load()
            except GuardProblem:
                break  # 손상·읽기 실패: 덮어쓰지 않는다(보호 상태를 알 수 없음으로 표시됨)
            d[str(rec["job_id"])] = {"job_id": rec["job_id"], "run": rec.get("run"), "run_dir": rec.get("run_dir"),
                                     "pids": snap, "parent": rec.get("pid"), "started": rec.get("started"), "tracking": TRACKING}
            ok = _guard_write(d)
        if ok:
            break
        time.sleep(0.2)
    if ok:
        rec["_saved"] = snap
        rec["guard_error"] = False
    else:  # 다음 추적 주기에 다시 시도. 화면에 알림(프로그램을 강제로 끄면 보호를 되살리지 못할 수 있음)
        rec["guard_error"] = True


def _guard_prestart(job_id: int, run: str, run_dir: str) -> bool:
    """프로세스를 만들기 직전 ‘시작 중’ 기록(v0.4.1). 이 사이에 프로그램이 꺼져도 다음 실행에서 Codex 실행 여부를 확인할 때까지
    정리·삭제를 막는다. 저장하지 못하면 False → 시작하지 않는다."""
    with _glock:
        try:
            d = _guard_load()
        except GuardProblem:
            return False
        d[str(job_id)] = {"job_id": job_id, "run": run, "run_dir": run_dir, "pids": {}, "starting": True,
                          "app_pid": os.getpid(), "started": time.time(), "tracking": TRACKING}
        return _guard_write(d)


def _guard_clear(job_id: int) -> None:
    with _glock:
        try:
            d = _guard_load()
        except GuardProblem:
            return  # 손상된 기록은 고치지 않고 둔다(사용자가 복구할 때까지 새 실행·삭제 차단)
        if d.pop(str(job_id), None) is not None:
            _guard_write(d)


def _settle(rec: dict) -> None:
    """종료가 확인되면 보호 기록을 지우고, 아니면 최신 정보로 남긴다."""
    if rec.get("kill_confirmed") is True:
        _guard_clear(rec["job_id"])
    elif rec.get("kill_confirmed") is False:
        rec.pop("_saved", None)
        _guard_save(rec)


def _new_rec(job_id: int, run: str | None, run_dir: str | None, **kw) -> dict:
    rec = {"job_id": job_id, "run": run, "run_dir": run_dir, "state": "running", "started": time.time(), "ended": None,
           "log": [], "raw_tail": [], "stderr_tail": [], "returncode": None, "usage": None, "thread_id": None,
           "turn_completed": False, "reason": None, "message": None, "parse_errors": 0, "model": None,
           "effort": None, "kind": None, "import": None, "proc_exited": False, "pid": None,
           "_tree": {}, "_lk": threading.Lock()}
    rec.update(kw)
    return rec


def restore_guards() -> list[int]:
    """프로그램 시작 시: 지난 실행에서 종료를 확인하지 못한(또는 강제 종료로 기록이 남은) Codex 프로세스가 아직 있으면
    그 작업을 ‘종료 미확인’ 상태로 되살려 정리·삭제·다른 실행을 계속 막는다. 모두 끝난 것이 확인된 기록만 지운다.
    v0.4.2: 기록 파일이 손상됐거나 읽을 수 없으면 빈 기록으로 보지 않는다 — 파일을 그대로 두고 새 실행·삭제를 모두 막는다."""
    try:
        d = _guard_load()
    except GuardProblem:
        return []
    restored, changed, broken = [], False, False
    for key, g in list(d.items()):
        try:
            jid = int(g["job_id"])
            tree = {int(p): (int(c) if c is not None else None) for p, c in (g.get("pids") or {}).items()}
        except (KeyError, TypeError, ValueError, AttributeError):
            broken = True  # 어느 프로세스를 보호하던 기록인지 알 수 없음 → 버리지 않고 전체 차단
            continue
        if not tree and g.get("starting"):
            # Codex를 띄우는 도중 꺼진 기록: 실행 중인 codex 프로세스가 없음이 확인될 때만 해제(못 읽으면 차단 유지)
            probe = _new_rec(jid, g.get("run"), g.get("run_dir"), starting=True, _tree={})
            if _kill_tree(probe):
                d.pop(key)
                changed = True
                continue
            rec = _new_rec(jid, g.get("run"), g.get("run_dir"), state="failed", started=g.get("started") or time.time(),
                           ended=time.time(), kill_confirmed=False, restored=True, starting=True, _no_kill=True,
                           _tree=probe["_tree"], alive_pids=probe.get("alive_pids", []), unknown_pids=probe.get("unknown_pids", []),
                           kill_detail=probe.get("kill_detail") or "실행 중인 codex 프로세스 " + ", ".join(map(str, list(probe["_tree"])[:6])),
                           message="지난 실행에서 Codex를 시작하는 도중 프로그램이 꺼져 Codex가 실행됐는지 확인할 수 없습니다. "
                                   "이 회차는 정리·삭제와 새 Codex 실행을 막았습니다. 작업 관리자에서 codex가 끝났는지 확인한 뒤 ‘종료 다시 확인’을 누르세요"
                                   "(앱은 이 프로세스를 직접 끝내지 않습니다).")
            _runs[jid] = rec
            restored.append(jid)
            continue
        if not tree:  # v0.4.3: PID 목록이 빈 기록은 ‘종료됨’의 증거가 아님 → 지우지 않고 전체 차단(검증에서 먼저 걸러짐)
            broken = True
            continue
        states = {pid: _state(pid, ct) for pid, ct in tree.items()}
        if all(s == "dead" for s in states.values()):
            d.pop(key)
            changed = True
            continue
        rec = _new_rec(jid, g.get("run"), g.get("run_dir"), state="failed", started=g.get("started") or time.time(),
                       ended=time.time(), kill_confirmed=False, restored=True, _tree=tree, pid=g.get("parent"),
                       _saved={str(p): c for p, c in tree.items()},
                       message="지난 실행에서 Codex 프로세스 종료를 확인하지 못했습니다(프로그램이 강제로 꺼졌을 수 있음). "
                               "이 회차는 정리·삭제·자동 가져오기와 새 Codex 실행을 막았습니다. ‘종료 다시 확인’을 누르세요.")
        _scan_safe(rec)  # v0.4.1: 마지막 기록 뒤에 생긴 하위 프로세스(살아 있는 기록 프로세스의 자식)도 보호 대상에 더함
        states = {pid: _state(pid, ct) for pid, ct in tree.items()}
        alive = [p for p, s in states.items() if s == "alive"]
        unknown = [p for p, s in states.items() if s == "unknown"]
        rec.update(alive_pids=alive, unknown_pids=unknown)
        rec["kill_detail"] = " · ".join(x for x in (
            ("아직 실행 중 PID " + ", ".join(map(str, alive[:6]))) if alive else "",
            ("상태 확인 불가 PID " + ", ".join(map(str, unknown[:6]))) if unknown else "") if x)
        _runs[jid] = rec
        restored.append(jid)
    if broken:
        _flag_guard("corrupt", "알아볼 수 없는 항목이 있음")
    elif changed:
        with _glock:
            _guard_write(d)
    return restored


def _guard_salvage() -> tuple[dict, dict[int, int | None]]:
    """v0.4.3 복구용: 기록 파일에서 (정상 항목, 알아볼 수 있는 모든 PID {PID: 생성 시각}). 읽을 수 없으면 ({}, {})."""
    try:
        d = json.loads(_guard_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(d, dict):
        return {}, {}
    ok, known = {}, {}
    for key, g in d.items():
        if not isinstance(g, dict):
            continue
        if _guard_entry_issue(key, g) is None:
            ok[key] = g  # 정상 항목: 새 기록에 옮겨 그대로 보호(종료 확인은 restore_guards가 함)
            continue
        pids = g.get("pids") if isinstance(g.get("pids"), dict) else {}
        for k, c in pids.items():
            if isinstance(k, str) and k.isdigit() and int(k) > 0:
                known[int(k)] = int(c) if isinstance(c, (int, float)) and not isinstance(c, bool) else None
        if _is_int(g.get("parent")) and g["parent"] > 0:
            known.setdefault(g["parent"], None)
    return ok, known


def recover_guard() -> dict:
    """사용자가 누르는 ‘보호 기록 복구’. 1) 다시 읽을 수 있으면 그 기록으로 보호를 되살림(지우지 않음)
    2) 여전히 손상·읽기 실패면: 실행 중인 codex 프로세스가 없음을 확인할 수 있을 때만 손상 파일을 옆에 보관하고 새 기록을 만든다."""
    global _guard_problem
    if _guard_problem is None:
        return {"ok": True, "mode": "none", "message": "보호 기록에 문제가 없습니다."}
    prev = _guard_problem
    _guard_problem = None
    try:
        with _glock:
            _guard_load()
    except GuardProblem:
        pass
    else:
        restored = restore_guards()
        if _guard_problem is None:
            return {"ok": True, "mode": "reread", "restored": restored,
                    "message": "보호 기록을 다시 읽었습니다." + (f" 종료를 확인하지 못한 작업 {len(restored)}개는 계속 보호합니다." if restored else "")}
    _guard_problem = _guard_problem or prev
    keep_entries, known = _guard_salvage()
    alive = [pid for pid, ct in known.items() if _state(pid, ct) != "dead"]
    if alive:  # v0.4.3: 불완전한 기록에 남은 PID가 아직 살아 있거나 확인할 수 없으면 해제하지 않는다
        raise GuardProblem("보호 기록에 남은 프로세스(PID " + ", ".join(map(str, alive[:6])) + ")가 아직 실행 중이거나 상태를 확인할 수 없습니다. "
                           "보호 기록을 복구하지 않았습니다(차단 유지). 작업 관리자에서 해당 PID가 끝났는지 확인한 뒤 다시 누르세요"
                           "(PC를 다시 시작해도 됩니다).")
    procs = _codex_procs()
    if procs is None:
        raise GuardProblem("프로세스 목록을 읽지 못해 codex가 모두 끝났는지 확인할 수 없습니다. 보호 기록을 복구하지 않았습니다(차단 유지). "
                           "작업 관리자에서 codex를 확인하고 잠시 뒤 다시 시도하세요.")
    if procs:
        raise GuardProblem("아직 실행 중인 codex 프로세스가 있습니다(PID " + ", ".join(map(str, procs[:6])) + "). 보호 기록을 복구하지 않았습니다(차단 유지). "
                           "작업이 끝난 뒤 다시 누르세요. Codex 데스크톱 앱 등 다른 Codex 프로그램도 이름이 같아 구분할 수 없으니, 열려 있다면 잠시 닫고 다시 누르세요.")
    p = _guard_path()
    keep = p.with_name(f"codex_guard.broken-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with _glock:
        try:
            os.replace(p, keep)  # 손상된 원본은 지우거나 덮어쓰지 않고 보관
        except FileNotFoundError:
            keep = None
        except OSError as e:
            raise GuardProblem(f"손상된 보호 기록 파일을 옮기지 못했습니다({e.__class__.__name__}). 파일이 다른 프로그램에서 열려 있지 않은지, "
                               "데이터 폴더 권한을 확인하세요. 차단은 그대로 유지합니다.") from e
        if not _guard_write(keep_entries):  # v0.4.3: 정상 항목은 버리지 않고 새 기록에 옮긴다
            raise GuardProblem("새 보호 기록을 만들지 못했습니다. 데이터 폴더의 쓰기 권한·디스크 공간을 확인하세요. 차단은 그대로 유지합니다.")
        _guard_problem = None
    restored = restore_guards() if keep_entries else []
    return {"ok": True, "mode": "reset", "kept": str(keep) if keep else None, "restored": restored,
            "message": "실행 중인 codex 프로세스가 없음을 확인하고 새 보호 기록을 만들었습니다."
                       + (f" 손상된 기록은 {keep.name}로 보관했습니다." if keep else "")}


def _ctime(pid: int):
    """살아 있으면 생성 시각, 아니면 None(테스트·이전 코드 호환)"""
    s, c = _probe(pid)
    return c if s == "alive" else None


def is_running(job_id: int | None = None) -> bool:
    """실행 중이거나, 취소했지만 프로세스 종료를 확인하지 못한 작업(그 회차 폴더는 정리·삭제 금지)"""
    def busy(r):
        return r["state"] in ACTIVE or r.get("_finalizing") or r.get("kill_confirmed") is False
    if _guard_problem is not None:  # v0.4.2: 보호 기록을 믿을 수 없으면 어느 작업이 위험한지 모름 → 모두 보호
        return True
    if job_id is None:
        return any(busy(r) for r in _runs.values())
    r = _runs.get(job_id)
    return bool(r and busy(r))


def running_dirs() -> list[str]:
    dirs = [r["run_dir"] for r in _runs.values() if r["state"] in ACTIVE or r.get("kill_confirmed") is False]
    if _guard_problem is not None:  # v0.4.2: 보호 상태를 모르면 임시 작업 폴더 전체를 지우지 않는다
        from .config import DATA
        dirs.append(str(DATA / "work"))
    return dirs


def start(job_id: int, run: str, run_dir: Path, prompt: str, opts: dict, finish) -> dict:
    """비동기 실행. finish(rec) 는 프로세스 종료 후 결과 검증·가져오기를 맡는 콜백(rec 상태를 갱신)."""
    with _lock:
        check_guard()
        if is_running():
            raise RuntimeError("다른 Codex 작업이 실행 중이거나 종료를 확인하지 못한 작업이 있습니다. 끝나거나 취소된 뒤 시작하세요.")
        f = find_codex()
        if "error" in f:
            raise RuntimeError(f["error"])
        if not guard_writable() or not _guard_prestart(job_id, run, str(run_dir)):
            check_guard()  # 손상·읽기 실패가 원인이면 그 안내를 보여 준다
            raise RuntimeError("프로세스 보호 기록(data/codex_guard.json)을 저장할 수 없어 시작하지 않습니다. 데이터 폴더의 쓰기 권한·디스크 공간을 확인하세요.")
        rec = _new_rec(job_id, run, str(run_dir), model=opts.get("model"), effort=opts.get("effort"), kind=opts.get("kind"))
        _runs[job_id] = rec
    cdir = run_dir / "_codex"
    argv = build_argv(f["argv"], run_dir, opts)
    timeout = max(5, int(load_settings().get("codex_timeout_min") or 60)) * 60

    def add_log(msg: str):
        rec["log"].append({"t": round(time.time() - rec["started"]), "msg": _scrub(msg)})
        rec["log"] = rec["log"][-300:]

    def read_err(stream):
        try:
            for raw in iter(stream.readline, b""):
                line = _scrub(raw.decode("utf-8", errors="replace").rstrip())
                if line:
                    rec["stderr_tail"] = (rec["stderr_tail"] + [line])[-80:]
                    try:
                        with open(cdir / "stderr.log", "a", encoding="utf-8") as fh:
                            fh.write(line + "\n")
                    except OSError:
                        pass
        except (OSError, ValueError):
            pass

    def handle_line(raw_fh, raw: bytes):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            return
        safe = _scrub(line)
        try:
            raw_fh.write(safe + "\n")
        except (OSError, ValueError):
            pass
        rec["raw_tail"] = (rec["raw_tail"] + [safe[:2000]])[-60:]
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            rec["parse_errors"] += 1
            return
        if not isinstance(ev, dict):
            rec["parse_errors"] += 1
            return
        t = ev.get("type")
        if t == "thread.started":
            rec["thread_id"] = ev.get("thread_id")
        if t == "turn.completed":
            rec["turn_completed"] = True
            if isinstance(ev.get("usage"), dict):
                rec["usage"] = {k: v for k, v in ev["usage"].items() if isinstance(v, (int, float))}
        if t in ("turn.failed", "error"):
            txt = json.dumps(ev, ensure_ascii=False)
            rec["reason"] = rec["reason"] or classify(txt) or "exit"
            rec["message"] = describe(ev)
        msg = describe(ev)
        if msg:
            add_log(msg)

    def run_proc():
        with rec["_lk"]:  # 프로세스를 만들기 직전에 취소가 들어온 경우: 아예 시작하지 않음
            if rec.get("cancel_requested"):
                rec.update(state="cancelled", kill_confirmed=True, proc_exited=True, ended=time.time(),
                           message="시작 전에 취소되어 Codex를 실행하지 않았습니다.")
                return False
            cdir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(argv, cwd=str(run_dir), env=_clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            rec["proc"], rec["pid"] = proc, proc.pid
            rec["_tree"][proc.pid] = _probe(proc.pid)[1]  # 부모도 추적 대상(PID·생성 시각) — 정보가 사라져도 ‘종료됨’으로 보지 않게
            _guard_save(rec)  # 프로그램이 강제로 꺼져도 다음 실행에서 보호 상태를 되살릴 수 있게 파일에 남김
            if rec.get("guard_error"):
                # v0.4.1: PID 기록을 남기지 못한 채 계속 실행하면 강제 종료 후 보호를 되살릴 수 없다 → 바로 멈추고 종료를 확인
                rec["guard_abort"] = True
                rec["kill_confirmed"] = _kill_tree(rec)
        threading.Thread(target=_track, args=(rec,), daemon=True).start()
        if rec.get("cancel_requested"):  # 프로세스 생성과 동시에 들어온 취소
            rec["kill_confirmed"] = _kill_tree(rec)
        timer = threading.Timer(timeout, lambda: (rec.__setitem__("timed_out", True), rec.__setitem__("kill_confirmed", _kill_tree(rec))))
        timer.start()
        te = threading.Thread(target=read_err, args=(proc.stderr,), daemon=True)
        te.start()
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            rec["reason"] = rec["reason"] or "prompt"
        reader_err: list[BaseException] = []

        def read_out():
            try:
                with open(cdir / "events.jsonl", "w", encoding="utf-8") as raw_fh:
                    for raw in iter(proc.stdout.readline, b""):
                        handle_line(raw_fh, raw)
            except BaseException as e:  # noqa: BLE001 — 처리 예외는 워커로 넘겨 실패 처리
                reader_err.append(e)
                if not isinstance(e, (OSError, ValueError)):  # 더 읽지 못하면 출력이 막혀 Codex가 멈출 수 있으므로 바로 종료
                    rec["kill_confirmed"] = _kill_tree(rec)

        to = threading.Thread(target=read_out, daemon=True)
        to.start()
        try:
            proc.wait()
            # 부모가 끝났는데 출력이 계속 열려 있으면, 출력 파이프를 물려받은 하위 프로세스가 남아 있는 것 → 정리 후 마저 읽기
            to.join(timeout=3)
            if to.is_alive():
                rec["kill_confirmed"] = _kill_tree(rec)
                to.join(timeout=10)
        finally:
            timer.cancel()
            rec["_stop_track"] = True
            te.join(timeout=5)
        if reader_err and not isinstance(reader_err[0], (OSError, ValueError)):
            raise reader_err[0]
        rec["returncode"] = proc.returncode
        rec["proc_exited"] = True
        # 정상·비정상 종료 모두: 부모와 하위 프로세스가 실제로 모두 끝났는지 확인(남은 것은 정리). 확인 실패 → 가져오기·정리 차단
        rec["kill_confirmed"] = _kill_tree(rec)
        rec["ended"] = time.time()
        return True

    def judge():
        proc_rc = rec["returncode"]
        if rec.get("cancel_requested"):
            rec["state"] = "cancelled"
            rec["message"] = ("사용자가 작업을 취소했습니다. 이미 만들어진 결과물은 그대로 남겨 두었습니다."
                              if rec.get("kill_confirmed") is not False else
                              "취소했지만 일부 Codex 프로세스의 종료를 확인하지 못했습니다. 이 회차는 정리·삭제할 수 없습니다(작업 관리자에서 확인).")
        elif rec.get("guard_abort"):
            rec.update(state="failed", reason="guard", message=None)
        elif rec.get("timed_out"):
            rec.update(state="failed", reason="timeout")
        elif proc_rc != 0 or not rec["turn_completed"]:
            rec["reason"] = rec["reason"] or classify("\n".join(rec["stderr_tail"])) or ("exit" if proc_rc != 0 else "no_turn")
            rec["state"] = "failed"
        else:
            rec["state"] = "validating"
        if rec["state"] == "failed" and not rec.get("message"):
            rec["message"] = REASON_TEXT.get(rec["reason"], REASON_TEXT["exit"])
        elif rec["state"] == "failed" and rec["reason"] in ("limit", "auth", "model", "network", "timeout"):
            rec["message"] = REASON_TEXT[rec["reason"]] + (f" ({rec['message']})" if rec.get("message") else "")
        add_log(f"Codex 프로세스 종료(코드 {proc_rc}).")

    def worker():
        add_log("Codex를 실행합니다" + (f" (모델 {rec['model']}, 추론 {rec['effort'] or '모델 기본'})" if rec["model"] else " (CLI 기본 모델)") + ".")
        try:
            try:
                started = run_proc()
            except OSError as e:
                rec.update(state="failed", reason="start", message=f"{REASON_TEXT['start']} ({e.__class__.__name__})", ended=time.time(),
                           kill_confirmed=True, proc_exited=True)
                started = False
            if started:
                judge()
            # v0.9.0: judge()가 실패·취소로 확정한 뒤에도 finish(결과 확인·추천곡 예약 반납 등)가 끝날 때까지는
            # 화면·중복 실행 방지에 ‘가져오는 중’으로 보인다(끝나기 전에 ‘실패’가 공개되어 마무리와 어긋나던 문제)
            rec["_finalizing"] = True
            try:
                finish(rec)  # 실패·취소여도 기록·부분 결과 확인
            except Exception as e:  # noqa: BLE001
                rec.update(state="failed", message=f"결과물 확인 중 오류: {e.__class__.__name__}")
            finally:
                rec["_finalizing"] = False
        except Exception as e:  # noqa: BLE001 — 어떤 예외에도 ‘실행 중’이 영구히 남지 않게
            rec["message"] = f"내부 오류로 중단했습니다({e.__class__.__name__}). 결과 폴더의 파일은 그대로 남겨 두었습니다."
            if rec.get("proc") is not None:
                rec["kill_confirmed"] = _kill_tree(rec)
            rec["state"] = "failed"
        finally:
            if rec["state"] in ACTIVE:
                rec["state"] = "failed"
                rec["message"] = rec.get("message") or "작업 상태를 확정하지 못해 실패로 처리했습니다."
            rec["ended"] = rec.get("ended") or time.time()
            proc = rec.get("proc")
            if proc is not None:
                if rec.get("kill_confirmed") is not True:  # 확인되지 않았으면 다시 확인(실패하면 False 유지)
                    try:
                        rec["kill_confirmed"] = _kill_tree(rec)
                    except Exception:  # noqa: BLE001
                        rec["kill_confirmed"] = False
                rec["proc_exited"] = proc.poll() is not None
                if rec["kill_confirmed"] is False:
                    rec["message"] = (rec.get("message") or "") + " 일부 Codex 프로세스의 종료를 확인하지 못했습니다(" \
                        + (rec.get("kill_detail") or "확인 불가") + "). 이 회차는 정리·삭제할 수 없습니다."
            # 프로세스 객체·추적 정보는 지우지 않는다(종료 미확인이면 ‘종료 다시 확인’의 근거). 보호 기록 파일 갱신
            _settle(rec)

    threading.Thread(target=worker, daemon=True).start()
    return public(rec)


def cancel(job_id: int) -> dict:
    r = _runs.get(job_id)
    if not r:
        return {"state": "idle"}
    if r["state"] not in ("running", "preparing") and r.get("kill_confirmed") is not False:
        return public(r)
    with r["_lk"]:
        r["cancel_requested"] = True
        proc = r.get("proc")
    if proc is None and r["state"] in ACTIVE and r.get("pid") is None and not r.get("_tree"):  # 아직 프로세스를 만들지 않음
        r["message"] = "취소를 요청했습니다(프로세스가 아직 시작되지 않음)."
        return public(r)
    ok = _kill_tree(r)  # 추적 정보가 없으면 False — ‘정보 없음’을 ‘종료됨’으로 보지 않는다
    r["kill_confirmed"] = ok
    if not ok:
        r["message"] = ("Codex 프로세스 종료를 확인하지 못했습니다(" + (r.get("kill_detail") or "확인 불가")
                        + "). 이 회차는 정리·삭제할 수 없습니다(결과 자동 가져오기·새 Codex 실행도 막음). 작업 관리자에서 codex를 확인한 뒤 ‘종료 다시 확인’을 누르세요.")
    elif r.get("restored") or r["state"] not in ACTIVE:
        r["message"] = "Codex 프로세스가 모두 끝난 것을 확인했습니다. 이제 정리·삭제할 수 있습니다(결과는 직접 확인 후 가져오기)."
    _settle(r)
    return public(r)


def shutdown_all(wait: float = 20.0) -> dict:
    """프로그램 종료 시: 실행 중인 Codex를 모두 끝내고 종료를 확인한다."""
    targets = [jid for jid, r in _runs.items() if r["state"] in ACTIVE or r.get("kill_confirmed") is False]
    for jid in targets:
        cancel(jid)
    end = time.time() + wait
    # v0.9.0: 종료 확인 뒤 마무리(추천곡 예약 반납·결과 정리)까지 끝나기를 기다린다
    while time.time() < end and any(_runs[j]["state"] in ACTIVE or _runs[j].get("_finalizing") for j in targets):
        time.sleep(0.2)
    unconfirmed = [j for j in targets if _runs[j]["state"] in ACTIVE or _runs[j].get("kill_confirmed") is False]
    return {"stopped": len(targets) - len(unconfirmed), "unconfirmed": unconfirmed}


def public(r: dict | None) -> dict:
    if not r:
        return {"state": "idle", "label": STATE_LABEL["idle"]}
    out = {k: v for k, v in r.items() if not k.startswith("_") and k != "proc"}
    if r.get("_finalizing") and r["state"] not in ACTIVE:  # 마무리 처리 중에는 확정 상태를 아직 공개하지 않음
        out["state"] = "importing"
    out["label"] = STATE_LABEL.get(out["state"], out["state"])
    out["elapsed"] = int((r.get("ended") or time.time()) - r["started"])
    out["blocked"] = r.get("kill_confirmed") is False
    out["tracking"] = TRACKING  # windows | linux-proc | unsupported(하위 프로세스 추적 미지원 — 부모만 확인)
    return out


def run_status(job_id: int) -> dict:
    return public(_runs.get(job_id))


def summary_all() -> list[dict]:
    """모든 작업의 현재(이번 프로그램 실행 중) Codex 실행 요약 — 화면 전체 완료 알림용(기록·로그 제외)"""
    keys = ("job_id", "run", "kind", "scope", "state", "label", "started", "ended", "elapsed", "message", "blocked", "model", "effort", "import", "guard_error", "guard_abort")
    return [{k: p.get(k) for k in keys} for p in (public(r) for r in list(_runs.values()))]
