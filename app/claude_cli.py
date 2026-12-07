"""선택 기능: 공식 Claude Code CLI(`claude -p`)로 제작 자료 폴더를 실행한다. 기본값은 꺼짐.

확인한 공식 문서(2026-11-25, code.claude.com cli-reference · authentication · settings · managed-settings)
- `claude auth status`: 기본 JSON 출력, 로그인 상태면 종료 코드 0, 아니면 1.
  authMethod 값: none | claude.ai | oauth_token | api_key | api_key_helper | third_party
- 인증 우선순위: 클라우드 공급자(Bedrock·Vertex·Foundry) > ANTHROPIC_AUTH_TOKEN > ANTHROPIC_API_KEY > apiKeyHelper
  > CLAUDE_CODE_OAUTH_TOKEN > Anthropic 프로필 > 구독 로그인(/login). 위쪽이 있으면 구독보다 먼저 쓰인다.
- 설정 위치: 사용자 ~/.claude/settings.json, 프로젝트 .claude/settings(.local).json,
  관리 정책 C:\\Program Files\\ClaudeCode\\managed-settings.json(+ managed-settings.d), 레지스트리 HKLM/HKCU\\SOFTWARE\\Policies\\ClaudeCode
- 키 주입·로그인 방식 관련 설정: env, apiKeyHelper, forceLoginMethod, awsAuthRefresh, awsCredentialExport, forceLoginGatewayUrl

이 모듈의 원칙
- 실행 환경에서 API 키·외부 공급자·프로필 변수를 제거한다.
- 사용자·프로젝트·관리 정책 설정에서 키 주입·외부 공급자·Console 로그인 강제가 보이면 실행하지 않는다.
- `claude auth status` JSON이 authMethod == "claude.ai" 이고 종료 코드 0이며 모순되는 표시가 없을 때만 통과.
  JSON이 아니거나, 값이 모호하거나, 서로 모순되면(예: loggedIn=false) 항상 실패.
- 실제 계정으로 인증 검증을 마치기 전에는(CLI_LIVE_VERIFIED=False) 자동 실행을 켤 수 없다.
- 실행 중 인증 오류·사용량 한도·크레딧/과금 문구가 보이면 즉시 중단한다(유료 API로 넘어가지 않음).
토큰 추출·OAuth 우회·자격증명 저장은 하지 않는다. 자격증명 파일(.credentials.json)은 읽지 않는다. 출력의 키 형태 문자열은 가린다.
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

from . import db
from .config import load_settings

# 실제 Claude 구독 계정으로 `claude auth status` 출력과 과금 경로를 사용자와 함께 확인하기 전까지 False 유지
CLI_LIVE_VERIFIED = False

BILLING_ENV = [
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_VERTEX_PROJECT_ID",
    "ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_FOUNDRY_RESOURCE", "ANTHROPIC_PROFILE",
]
RISKY_SETTING_KEYS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "forceLoginGatewayUrl")
LIMIT_HINTS = ("usage limit", "limit reached", "rate limit", "5-hour limit", "weekly limit", "사용량 한도", "한도에 도달")
AUTH_HINTS = ("invalid api key", "not logged in", "please run /login", "authentication", "unauthorized", "oauth token",
              "로그인이 필요")
BILLING_HINTS = ("credit balance", "insufficient credit", "billing", "api usage", "purchase credits", "extra usage")
SECRET_RE = re.compile(r"(sk-ant-[\w\-]+|[A-Za-z0-9_\-]{40,})")

_runs: dict[int, dict] = {}
_auth_cache: dict = {}


def find_cli() -> str | None:
    s = load_settings()
    if s.get("cli_path") and Path(s["cli_path"]).exists():
        return s["cli_path"]
    found = shutil.which("claude")
    if found:
        return found
    for p in (Path.home() / ".local" / "bin" / "claude.exe", Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"):
        if p.exists():
            return str(p)
    return None


def _scrub(text: str) -> str:
    return SECRET_RE.sub("[가림]", text or "")


def managed_paths() -> list[Path]:
    base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ClaudeCode"
    out = [base / "managed-settings.json"]
    d = base / "managed-settings.d"
    if d.is_dir():
        out += sorted(d.glob("*.json"))
    return out


def _registry_settings() -> list[tuple[str, dict]]:
    if sys.platform != "win32":
        return []
    import winreg
    out = []
    for hive, name in ((winreg.HKEY_LOCAL_MACHINE, "HKLM"), (winreg.HKEY_CURRENT_USER, "HKCU")):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Policies\ClaudeCode") as k:
                val, _ = winreg.QueryValueEx(k, "Settings")
            out.append((f"레지스트리 {name}", json.loads(os.path.expandvars(str(val)))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def settings_files(work_dir: Path | None = None) -> list[Path]:
    """CLI가 읽을 수 있는 설정 파일 후보(사용자 → 실행 폴더부터 위쪽 프로젝트 → 관리 정책)"""
    files = [Path.home() / ".claude" / "settings.json", Path.home() / ".claude" / "settings.local.json"]
    if work_dir:
        d = Path(work_dir).resolve()
        for p in [d, *d.parents]:
            files += [p / ".claude" / "settings.json", p / ".claude" / "settings.local.json"]
    return files + managed_paths()


def _risky(label: str, data: dict) -> list[str]:
    found = []
    env = data.get("env") or {}
    keys = [k for k in env if k in BILLING_ENV]
    if keys:
        found.append(f"{label}의 env: {', '.join(keys)}")
    for k in RISKY_SETTING_KEYS:
        if data.get(k):
            found.append(f"{label}의 {k}")
    flm = data.get("forceLoginMethod")
    if flm and flm != "claudeai":
        found.append(f"{label}의 forceLoginMethod={flm}")
    return found


def settings_billing_paths(work_dir: Path | None = None) -> list[str]:
    """설정에서 API 키 주입·외부 공급자·Console 로그인 강제를 찾는다(값은 보관·출력하지 않음)"""
    found = []
    for p in settings_files(work_dir):
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            found.append(f"{p}: 읽을 수 없음(확인 불가 → 실행 안 함)")
            continue
        if isinstance(data, dict):
            found += _risky(str(p), data)
    for label, data in _registry_settings():
        if isinstance(data, dict):
            found += _risky(label, data)
    return found


def parse_auth(stdout: str, returncode: int) -> dict:
    """`claude auth status` JSON 검증. 구독 로그인(authMethod == claude.ai)이 분명할 때만 ok."""
    try:
        data = json.loads(stdout.strip())
    except (json.JSONDecodeError, AttributeError):
        return {"ok": False, "method": "unknown", "detail": "로그인 상태 응답이 JSON이 아니어서 판별할 수 없습니다 → 실행하지 않습니다."}
    if not isinstance(data, dict):
        return {"ok": False, "method": "unknown", "detail": "로그인 상태 응답 형식을 알 수 없습니다 → 실행하지 않습니다."}
    method = data.get("authMethod")
    problems = []
    if returncode != 0:
        problems.append("로그인되어 있지 않음(종료 코드 1)")
    if method != "claude.ai":
        problems.append(f"authMethod={method!r} (구독 로그인 claude.ai 아님)")
    if "loggedIn" in data and data.get("loggedIn") is not True:
        problems.append("loggedIn이 true가 아님")
    provider = data.get("apiProvider")
    if provider not in (None, "firstParty"):
        problems.append(f"apiProvider={provider!r}")
    if data.get("apiKeySource") not in (None, "", "none"):
        problems.append("API 키 출처가 표시됨")
    if problems:
        api_like = method in ("api_key", "api_key_helper", "third_party") or provider not in (None, "firstParty")
        return {"ok": False, "method": method or "unknown",
                "detail": ("API 요금 경로로 보입니다: " if api_like else "구독 로그인이 분명하지 않습니다: ") + "; ".join(problems) + " → 실행하지 않습니다."}
    return {"ok": True, "method": "claude.ai", "detail": "Claude.ai 구독 로그인(authMethod=claude.ai)"}


def auth_status(cli: str | None, refresh: bool = False) -> dict:
    """`claude auth status`(공식, 기본 JSON)로 로그인 방식을 확인. 실패·불명확하면 실행하지 않음."""
    if not cli:
        return {"ok": False, "method": "none", "detail": "CLI 없음"}
    if _auth_cache.get("cli") == cli and not refresh and time.time() - _auth_cache.get("at", 0) < 300:
        return _auth_cache["res"]
    try:
        r = subprocess.run([cli, "auth", "status"], env=_clean_env(), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        res = parse_auth(r.stdout, r.returncode)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "method": "unknown", "detail": f"로그인 방식을 확인하지 못했습니다({e.__class__.__name__})."}
    _auth_cache.update(cli=cli, at=time.time(), res=res)
    return res


def status(refresh: bool = False, work_dir: Path | None = None) -> dict:
    s = load_settings()
    cli = find_cli()
    env_flags = [k for k in BILLING_ENV if os.environ.get(k)]
    cfg = settings_billing_paths(work_dir)
    auth = auth_status(cli, refresh) if cli and s.get("cli_enabled") else {"ok": False, "method": "skip",
                                                                         "detail": "CLI 사용을 켜면 확인합니다."}
    checks = [
        {"key": "live", "ok": CLI_LIVE_VERIFIED, "label": "실제 계정 인증 검증",
         "detail": "완료" if CLI_LIVE_VERIFIED else "아직 실제 Claude 구독 계정으로 인증·과금 경로를 확인하지 않아 자동 실행을 쓸 수 없습니다(작업 폴더 방식은 사용 가능)."},
        {"key": "cli", "ok": bool(cli), "label": "Claude Code CLI 설치 확인",
         "detail": cli or "PATH에서 claude 명령을 찾지 못했습니다(선택 사항 — 작업 폴더 방식은 CLI 없이 동작)."},
        {"key": "env", "ok": True, "label": "API 키·외부 공급자 환경변수",
         "detail": ("앱 프로세스에 설정된 변수(값은 표시 안 함): " + ", ".join(env_flags) + " → CLI 실행 시 모두 제거합니다.")
         if env_flags else "설정된 과금 관련 환경변수가 없습니다."},
        {"key": "config", "ok": not cfg, "label": "설정 파일·관리 정책의 API 키 주입·외부 공급자",
         "detail": ("발견: " + "; ".join(cfg) + " → 정리하기 전에는 실행하지 않습니다.") if cfg else "없음(사용자·프로젝트·관리 정책·레지스트리)"},
        {"key": "auth", "ok": auth["ok"], "label": "로그인 방식 = Claude.ai 구독", "detail": auth["detail"]},
        {"key": "extra", "ok": bool(s.get("cli_extra_usage_confirmed")), "label": "추가 사용량(extra usage) 꺼짐 — 사용자 확인",
         "detail": "claude.ai 설정 > 사용량에서 추가 사용량·자동 충전이 꺼져 있는지 직접 확인한 뒤 체크하세요."},
        {"key": "enabled", "ok": bool(s.get("cli_enabled")), "label": "CLI 자동 실행 사용 설정", "detail": "기본값은 꺼짐"},
    ]
    return {"ready": all(c["ok"] for c in checks), "checks": checks, "cli": cli, "verified_live": CLI_LIVE_VERIFIED}


def _clean_env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in BILLING_ENV}


def classify(log: str) -> str | None:
    low = log.lower()
    if any(h in low for h in BILLING_HINTS):
        return "billing"
    if any(h in low for h in LIMIT_HINTS):
        return "limit"
    if any(h in low for h in AUTH_HINTS):
        return "auth"
    return None


def start(job_id: int, work_dir: Path, result_file: Path, prompt: str) -> dict:
    st = status(refresh=True, work_dir=work_dir)
    if not st["ready"]:
        raise RuntimeError("CLI 자동 실행 조건이 충족되지 않았습니다. 설정 화면의 점검 항목을 확인하세요.")
    if any(r.get("state") == "running" for r in _runs.values()):
        raise RuntimeError("다른 작업의 CLI 실행이 진행 중입니다. 끝난 뒤 다시 시도하세요.")
    timeout = int(load_settings().get("cli_timeout_sec") or 900)
    run_rec = {"state": "running", "started": time.time(), "log": "", "returncode": None, "proc": None, "result": str(result_file)}
    _runs[job_id] = run_rec

    def worker():
        reason = None
        try:
            proc = subprocess.Popen(
                [st["cli"], "-p", prompt, "--output-format", "text", "--allowedTools", "Read,Write,Glob,Grep"],
                cwd=str(work_dir), env=_clean_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            run_rec["proc"] = proc
            timer = threading.Timer(timeout, lambda: (run_rec.__setitem__("timed_out", True), proc.kill()))
            timer.start()
            buf = []
            for line in proc.stdout:  # 한 줄씩 보며 인증·한도·과금 문구가 나오면 즉시 중단
                buf.append(_scrub(line))
                run_rec["log"] = "".join(buf)[-8000:]
                reason = classify(line)
                if reason:
                    proc.kill()
                    break
            proc.wait()
            timer.cancel()
            run_rec["returncode"] = proc.returncode
            if run_rec.get("timed_out"):
                run_rec["state"] = "timeout"
            elif run_rec["state"] == "cancelled":
                pass
            elif reason or (proc.returncode != 0 and classify(run_rec["log"])):
                run_rec["state"] = reason or classify(run_rec["log"])
            elif proc.returncode != 0:
                run_rec["state"] = "failed"
            elif not result_file.exists():
                run_rec["state"] = "failed"
                run_rec["log"] += "\n[앱] result.md가 만들어지지 않았습니다."
            else:
                run_rec["state"] = "done"
        except Exception as e:  # noqa: BLE001
            run_rec["state"] = "failed"
            run_rec["log"] += f"\n[앱] 실행 오류: {e.__class__.__name__}"
        finally:
            j = db.q1("SELECT gen_state FROM jobs WHERE id=?", (job_id,))
            if j:
                gs = db.jload(j["gen_state"])
                gs["cli_state"] = run_rec["state"]
                with db.tx() as c:
                    c.execute("UPDATE jobs SET gen_state=?, updated_at=? WHERE id=?", (db.jdump(gs), db.now(), job_id))

    threading.Thread(target=worker, daemon=True).start()
    return {"state": "running"}


def run_status(job_id: int) -> dict:
    r = _runs.get(job_id)
    if not r:
        return {"state": "idle"}
    return {k: v for k, v in r.items() if k not in ("proc",)} | {"elapsed": int(time.time() - r["started"])}


def cancel(job_id: int) -> dict:
    r = _runs.get(job_id)
    if r and r.get("proc") and r["state"] == "running":
        r["state"] = "cancelled"
        r["proc"].kill()
    return run_status(job_id)
