"""v0.9.3 TRIAL-01: 실사용 테스트 환경(운영 데이터 복사본) 격리.

실사용 테스트는 `tools/trial_env.py`가 만든 복사본(`data_trial`)으로만 실행한다. 복사본 DB·JSON 안의 운영 데이터 경로는
복사할 때 복사본 경로로 바꿔 두지만, 그것만 믿지 않는다 — 실행 중에도 백엔드가 모든 파일 쓰기를 검사한다.

- 판별: 데이터 폴더에 `TRIAL_INFO.json`이 있거나 환경 변수 `BLOGLAB_TRIAL=1`이면 실사용 테스트 모드.
- 시작 검사(`verify`): 복사 완료 표시·형식 2·복사본 위치 일치·DB 무결성(quick_check)·운영 경로 잔존 없음·
  심볼릭 링크/정션 없음·결과 폴더 설정이 복사본 안. 하나라도 어긋나면 프로그램을 시작하지 않는다.
- 쓰기 검사(`activate`): Python 감사 훅(sys.addaudithook)으로 파일 열기(쓰기)·삭제·이름 바꾸기·폴더 만들기·하드/심볼릭 링크·
  shutil 복사·이동·삭제·SQLite 연결·ffmpeg 출력 파일을 검사해, 복사본 데이터 폴더 밖이면 `TrialBlocked`로 막는다.
  임시 파일도 복사본 안(`<데이터>\\tmp`)으로 보낸다. 운영 폴더·블로그 연결 폴더·ARAETOON·사용자 원본 사진은 읽기만 가능.
- 운영(기본 data) 실행에는 아무 영향이 없다(훅은 실사용 테스트 모드에서만 켜짐).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from .config import DATA, ROOT

INFO_NAME = "TRIAL_INFO.json"
FORMAT = 2
REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT(심볼릭 링크·정션)
TEXT_EXT = {".json", ".jsonl", ".md", ".txt", ".csv"}
TEXT_MAX = 20 * 1024 * 1024


class TrialBlocked(PermissionError):
    """실사용 테스트 환경에서 복사본 데이터 폴더 밖에 쓰려 함."""

    def __init__(self, message: str, path: str = ""):
        super().__init__(13, message)
        self.message = message
        self.path = path

    def __str__(self) -> str:
        return self.message


class TrialInvalid(RuntimeError):
    """실사용 테스트 복사본이 불완전하거나 검사에 실패 — 시작하지 않는다."""


_state: dict = {"active": False, "data": None, "info": None, "installed": False}
_local = threading.local()


# ───────────────────────── 경로 도구
def _real(p) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(os.fsdecode(p))))


def _inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:  # 다른 드라이브
        return False


def path_variants(root: str) -> list[tuple[str, str]]:
    """경로 문자열이 저장되는 모양들: 그대로(C:\\a\\b) · JSON 이스케이프(C:\\\\a\\\\b) · 슬래시(C:/a/b)."""
    raw = str(root).rstrip("\\/")
    return [("raw", raw), ("json", raw.replace("\\", "\\\\")), ("slash", raw.replace("\\", "/"))]


def root_pattern(root: str) -> re.Pattern:
    """root(운영 데이터 폴더) 참조를 찾는 정규식 — 대소문자 무시, 바로 뒤가 구분자·따옴표·끝일 때만(‘data_old’ 제외)."""
    alts = sorted({re.escape(v) for _, v in path_variants(root)}, key=len, reverse=True)
    return re.compile(r"(?:" + "|".join(alts) + r")(?=$|[\\/\"'\s,;)\]}])", re.IGNORECASE)


def remap_text(text: str, src: str, dst: str) -> tuple[str, int]:
    """text 안의 src 참조를 같은 모양의 dst 참조로 바꾼다 → (새 텍스트, 바꾼 수)."""
    sv = path_variants(src)
    dv = dict(path_variants(dst))
    n = 0

    def sub(m):
        nonlocal n
        n += 1
        s = m.group(0)
        for kind, v in sv:
            if s.lower() == v.lower():
                return dv[kind]
        return dv["raw"]

    return root_pattern(src).sub(sub, text), n


def reparse_points(root: Path, limit: int = 20) -> list[str]:
    """root 아래의 심볼릭 링크·Windows 정션(재분석 지점) — 따라가지 않고 목록만."""
    out: list[str] = []
    for dp, dns, fns in os.walk(root, followlinks=False):
        for n in list(dns) + fns:
            p = os.path.join(dp, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if os.path.islink(p) or getattr(st, "st_file_attributes", 0) & REPARSE:
                out.append(p)
                if n in dns:
                    dns.remove(n)
                if len(out) >= limit:
                    return out
    return out


def db_refs(db_path: Path, pat: re.Pattern, ro: bool = True, limit: int = 20) -> list[str]:
    """DB 모든 표·글자 칸에서 pat(운영 경로) 참조 찾기 → ['표.열', ...]."""
    uri = f"file:{db_path.as_posix()}?mode=ro" if ro else str(db_path)
    con = sqlite3.connect(uri, uri=ro)
    found: list[str] = []
    try:
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
            for c in cols:
                for (v,) in con.execute(f'SELECT "{c}" FROM "{t}" WHERE typeof("{c}")=\'text\''):
                    if v and pat.search(v):
                        found.append(f"{t}.{c}")
                        break
                if len(found) >= limit:
                    return found
    finally:
        con.close()
    return found


def file_refs(root: Path, pat: re.Pattern, limit: int = 20) -> list[str]:
    """root 아래 글자 파일(.json 등)에서 pat 참조 찾기."""
    out = []
    for p in root.rglob("*"):
        rel = p.relative_to(root).parts
        if p.suffix.lower() not in TEXT_EXT or rel[0] in ("logs", "tmp") or p.name.startswith("TRIAL_INFO") or not p.is_file():
            continue  # 복사 기록(TRIAL_INFO)·차단 기록(logs)은 운영 경로를 ‘기록’으로 담을 수 있음
        try:
            if p.stat().st_size > TEXT_MAX:
                continue
            s = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if pat.search(s):
            out.append(str(p.relative_to(root)))
            if len(out) >= limit:
                break
    return out


# ───────────────────────── 판별·시작 검사
def info_path(data: Path | None = None) -> Path:
    return Path(data or DATA) / INFO_NAME


def is_trial(data: Path | None = None) -> bool:
    return os.environ.get("BLOGLAB_TRIAL") == "1" or info_path(data).is_file()


def active() -> bool:
    return bool(_state["active"])


def verify(data: Path | None = None) -> dict:
    """복사본 시작 검사. 실패하면 TrialInvalid(사용자에게 보여 줄 한국어 사유)."""
    data = Path(data or DATA)
    ip = info_path(data)
    redo = "  → tools\\trial_env.py --refresh 로 복사본을 다시 만드세요(기존 복사본은 지우지 않고 이름만 바꿔 보관)."
    if not ip.is_file():
        raise TrialInvalid(f"실사용 테스트 복사본 표시({INFO_NAME})가 없습니다 — 완성되지 않은 복사본일 수 있습니다: {data}" + redo)
    try:
        info = json.loads(ip.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise TrialInvalid(f"{INFO_NAME}을(를) 읽지 못했습니다({e})." + redo) from e
    if info.get("format") != FORMAT or info.get("complete") is not True:
        raise TrialInvalid("이전 방식(v0.9.2)으로 만들었거나 복사가 끝나지 않은 복사본입니다 — 운영 경로가 남아 있을 수 있습니다." + redo)
    if _real(info.get("target") or "") != _real(data):
        raise TrialInvalid(f"복사본 폴더 위치가 만들 때({info.get('target')})와 다릅니다 — 경로를 다시 맞춰야 합니다." + redo)
    src = info.get("source") or ""
    if not src or _inside(_real(data), _real(src)) or _inside(_real(src), _real(data)):
        raise TrialInvalid("복사본이 운영 데이터 폴더와 겹칩니다 — 시작하지 않습니다.")
    dbp = data / "blog_lab.db"
    if not dbp.is_file():
        raise TrialInvalid(f"복사본 DB가 없습니다: {dbp}" + redo)
    try:
        con = sqlite3.connect(f"file:{dbp.as_posix()}?mode=ro", uri=True)
        try:
            qc = con.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error as e:
        raise TrialInvalid(f"복사본 DB를 열지 못했습니다({e})." + redo) from e
    if qc != "ok":
        raise TrialInvalid(f"복사본 DB 무결성 검사 실패({qc})." + redo)
    rp = reparse_points(data, 5)
    if rp:
        raise TrialInvalid("복사본 안에 심볼릭 링크·정션이 있습니다(운영 폴더를 가리킬 수 있음): " + ", ".join(rp) + redo)
    pat = root_pattern(src)
    left = db_refs(dbp, pat) + file_refs(data, pat)
    if left:
        raise TrialInvalid("복사본에 운영 데이터 경로가 남아 있습니다: " + ", ".join(left[:8]) + redo)
    sp = data / "settings.json"
    if sp.is_file():
        try:
            s = json.loads(sp.read_text(encoding="utf-8"))
        except ValueError as e:
            raise TrialInvalid(f"복사본 설정 파일을 읽지 못했습니다({e})." + redo) from e
        for k in ("results_dir", "gif_tool_dir"):
            v = str(s.get(k) or "").strip().strip('"')
            if v and not _inside(_real(v), _real(data)):
                raise TrialInvalid(f"복사본 설정 {k}이(가) 복사본 밖({v})을 가리킵니다." + redo)
    return info


# ───────────────────────── 쓰기 검사(감사 훅)
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_PATH_EVENTS = {"os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.utime", "os.truncate", "shutil.rmtree", "os.chown"}
_EVENTS = _PATH_EVENTS | {"open", "os.rename", "os.link", "os.symlink", "shutil.copyfile", "shutil.copymode",
                          "shutil.copystat", "shutil.copytree", "shutil.move", "sqlite3.connect", "subprocess.Popen"}


_NULL_DEVICES = {"nul", "\\\\.\\nul", "//./nul", "/dev/null", os.devnull.lower()}


def _is_null_device(path) -> bool:
    """널 장치(Windows ``nul``·``\\\\.\\nul``, POSIX ``/dev/null``)인지. 경로 정규화 없이 이름 그대로만 본다(``x\\nul`` 같은 일반 경로는 아님)."""
    try:
        s = os.fsdecode(path) if not isinstance(path, int) else ""
    except (TypeError, ValueError):
        return False
    return s.strip().lower() in _NULL_DEVICES


def allowed(path) -> bool:
    """쓰기 허용: 실사용 테스트 데이터 폴더 안, 또는 파이썬 바이트코드 캐시(__pycache__). 모드가 꺼져 있으면 항상 허용."""
    if not _state["active"]:
        return True
    if _is_null_device(path):  # v0.9.3: subprocess.DEVNULL 등 널 장치는 파일이 아님(쓰기 내용 버려짐)
        return True
    try:
        r = _real(path)
    except (TypeError, ValueError):
        return True
    if _inside(r, _state["data"]):
        return True
    return "__pycache__" in Path(r).parts and _inside(r, _real(ROOT))  # 프로그램 폴더의 바이트코드 캐시만


def _record(what: str, path: str) -> None:
    try:
        d = Path(_state["data"]) / "logs"
        d.mkdir(exist_ok=True)
        with (d / "trial_blocked.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "what": what, "path": path}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _shown(p: str) -> str:
    """화면·작업 기록에 남는 경로: 운영 데이터 폴더는 ‘<운영 data>’로 줄인다(복사본 DB에 운영 경로가 다시 쌓이지 않게)."""
    src = (_state.get("info") or {}).get("source") or ""
    return root_pattern(src).sub("<운영 data>", p) if src else p


def _block(what: str, path) -> None:
    p = os.fsdecode(path) if isinstance(path, (str, bytes, os.PathLike)) else str(path)
    _local.busy = True
    try:
        _record(what, p)
    finally:
        _local.busy = False
    raise TrialBlocked(f"실사용 테스트 환경에서는 시험용 데이터 폴더 밖에 쓸 수 없습니다({what}: {_shown(p)}). "
                       "운영 폴더·블로그 연결 폴더·원본 자료는 읽기만 합니다.", _shown(p))


def _split_cmdline(s: str) -> list[str]:
    """Windows 명령줄(list2cmdline 결과)을 다시 인수 목록으로 — Microsoft C 런타임 규칙(따옴표·역슬래시). 출력 경로 확인용."""
    out: list[str] = []
    cur: list[str] = []
    inq = has = False
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "\\":
            j = i
            while j < n and s[j] == "\\":
                j += 1
            k = j - i
            if j < n and s[j] == '"':
                cur.append("\\" * (k // 2))
                if k % 2:
                    cur.append('"')
                    j += 1
            else:
                cur.append("\\" * k)
            i, has = j, True
            continue
        if ch == '"':
            inq, has = not inq, True
        elif ch in " \t" and not inq:
            if has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(ch)
            has = True
        i += 1
    if has:
        out.append("".join(cur))
    return out


def _pathlike(x) -> bool:
    return isinstance(x, (str, bytes, os.PathLike))


def _hook(event: str, args: tuple) -> None:
    if event not in _EVENTS or not _state["active"] or getattr(_local, "busy", False):
        return
    if event == "open":
        path, mode, flags = (tuple(args) + (None, None, 0))[:3]
        if not _pathlike(path):
            return
        w = bool(mode) and any(c in str(mode) for c in "wax+") if mode is not None else bool((flags or 0) & _WRITE_FLAGS)
        if w and not allowed(path):
            _block("파일 쓰기", path)
    elif event in _PATH_EVENTS:
        if args and _pathlike(args[0]) and not allowed(args[0]):
            _block({"os.remove": "삭제", "os.rmdir": "폴더 삭제", "shutil.rmtree": "폴더 삭제", "os.mkdir": "폴더 만들기"}.get(event, "변경"), args[0])
    elif event in ("os.rename", "shutil.move"):
        for p in args[:2]:
            if _pathlike(p) and not allowed(p):
                _block("이름 바꾸기·옮기기", p)
    elif event in ("os.link", "os.symlink"):
        src, dst = args[0], args[1]
        if _pathlike(dst) and not allowed(dst):
            _block("링크 만들기", dst)
        if _pathlike(src) and not allowed(src):  # 운영 파일을 가리키는 링크는 복사본에서 고치면 운영 파일이 바뀜
            _block("운영 파일 링크", src)
    elif event in ("shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.copytree"):
        if len(args) > 1 and _pathlike(args[1]) and not allowed(args[1]):
            _block("복사", args[1])
    elif event == "sqlite3.connect":
        db = args[0] if args else None
        if _pathlike(db):
            s = os.fsdecode(db)
            if s in (":memory:", "") or s.startswith("file:") and "mode=ro" in s:
                return
            if not allowed(s.split("?")[0].removeprefix("file:")):
                _block("DB 열기", s)
    elif event == "subprocess.Popen":
        exe, argv, cwd = (tuple(args) + (None, None, None))[:3]
        if _pathlike(argv):  # Windows: 감사 시점에는 이미 명령줄 문자열(list2cmdline)
            argv = _split_cmdline(os.fsdecode(argv))
        argv = [os.fsdecode(x) if _pathlike(x) else str(x) for x in (argv or [])]
        first = os.fsdecode(exe) if _pathlike(exe) else (argv[0] if argv else "")
        if "ffmpeg" in os.path.basename(first).lower() and len(argv) > 1:
            out = argv[-1]  # ffmpeg 출력 파일은 마지막 인수
            if out and out != "-" and not out.startswith("-") and not out.startswith("pipe:") and not allowed(out):
                _block("영상 변환 출력", out)


def activate(data: Path | str, info: dict | None = None) -> None:
    """실사용 테스트 쓰기 검사 켜기(한 번 설치한 훅은 상태값으로 켜고 끈다)."""
    d = _real(data)
    tmp = Path(d) / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    _state.update(active=True, data=d, info=info or {}, prev_tmp=(tempfile.tempdir, os.environ.get("TMP"), os.environ.get("TEMP")))
    tempfile.tempdir = str(tmp)  # 임시 파일도 복사본 안
    os.environ["TMP"] = os.environ["TEMP"] = str(tmp)
    os.environ["BLOGLAB_TRIAL"] = "1"
    if not _state["installed"]:
        sys.addaudithook(_hook)
        _state["installed"] = True


def deactivate() -> None:
    """(테스트용) 쓰기 검사 끄기."""
    if _state.get("prev_tmp"):
        t, a, b = _state["prev_tmp"]
        tempfile.tempdir = t
        for k, v in (("TMP", a), ("TEMP", b)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    _state.update(active=False, data=None, info=None, prev_tmp=None)
    os.environ.pop("BLOGLAB_TRIAL", None)


def check_write(path, what: str = "파일 쓰기") -> None:
    """앱 코드가 쓰기 전에 직접 확인(감사 훅과 같은 기준 — DB를 먼저 바꾸고 파일 쓰기에서 막히는 일을 막음)."""
    if _state["active"] and not allowed(path):
        _block(what, path)


def forbid(what: str) -> None:
    """실사용 테스트에서 하지 않는 동작(블로그 연결 폴더 결과 저장·옮기기·되돌리기 등)."""
    if _state["active"]:
        raise TrialBlocked(f"실사용 테스트 환경에서는 {what}을(를) 할 수 없습니다 — 블로그 연결 폴더는 읽기만 합니다(운영 프로그램에서 하세요).")


def boot() -> dict | None:
    """앱 시작(app.main 불러올 때): 실사용 테스트면 검사 후 쓰기 검사를 켠다. 검사 실패면 시작하지 않는다."""
    if not is_trial(DATA):
        return None
    if DATA.resolve() == (ROOT / "data").resolve() and not info_path(DATA).is_file():
        raise TrialInvalid("BLOGLAB_TRIAL=1 이지만 기본 data 폴더입니다 — 실사용 테스트는 복사본(data_trial)으로만 실행합니다.")
    info = verify(DATA)
    activate(DATA, info)
    return info


def status() -> dict:
    i = _state.get("info") or {}
    return {"trial": active(), "data": _state.get("data"), "source": i.get("source"), "created_at": i.get("created_at")}
