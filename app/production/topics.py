"""v0.9.1 FIX-01: 08 AI·개발 공부일지 — 주제 추천·선택(제작과 분리된 단계).

흐름: 학습 자료(문서·코드·프로젝트 폴더) 등록(읽기 전용, 복사 없음) → 앱이 실제 파일에서 함수·클래스·문서 제목·사용 라이브러리 추출
→ 기존 글·예정 회차와 비교해 겹치지 않는 후보(이유·근거 파일과 줄·기존 글과 차이) → 사용자가 고르거나 고쳐서 확정
→ 확정한 주제만 제작 자료(10_주제_선택.md)로 Codex/Work 에 전달. 직접 입력 주제(질문지 C6)도 그대로 쓸 수 있다.

- 비용 0: 분석은 앱이 로컬에서 한다(외부 API·AI 호출 없음). 의미 해석·문장 다듬기는 하지 않는다(후보 제목은 사용자가 고칠 수 있음).
- 재사용: 파일 분석 결과는 내용 해시(sha256)로 data/cache/study_index 에 저장 — 바뀐 파일만 다시 읽는다. 후보 목록은 jobs.extra.study_analysis
  에 저장하고, 자료·기존 글이 그대로면 다시 계산하지 않는다.
- 시리즈 번호: 같은 시리즈 이름(질문지 C3) 안에서 회차 번호는 하나만(다른 작업이 이미 쓴 번호는 거절). 비우면 다음 빈 번호.
- 인증 정보로 보이는 파일(.env·키·인증서 등)은 등록·분석하지 않고, 발췌에서는 키처럼 보이는 문자열을 가린다.
- DB 구조 변경 없음(jobs.extra 만 사용).
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
from pathlib import Path

from .. import db

CATEGORY = "ai_study"
ANALYZER = "study-index-v1"
SERIES_CELL = "기록!C3"
DIRECT_CELL = "기록!C6"
TOPIC_FILE = "10_주제_선택.md"
MAX_FILES = 1500
MAX_BYTES = 1_000_000           # 1MB 넘는 파일은 분석하지 않음(목록에는 남김)
MAX_CANDIDATES = 24
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".idea", ".vscode",
             ".mypy_cache", ".pytest_cache", "site-packages", ".next", "target", "out", "coverage", "data", "data_test"}
CODE_EXT = {".py": "python", ".js": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js", ".jsx": "js",
            ".java": "c", ".kt": "c", ".go": "c", ".rs": "c", ".c": "c", ".h": "c", ".cpp": "c", ".hpp": "c", ".cs": "c",
            ".rb": "c", ".php": "c", ".swift": "c", ".dart": "c", ".sql": "sql", ".html": "markup", ".css": "css"}
DOC_EXT = {".md": "doc", ".markdown": "doc", ".txt": "doc", ".rst": "doc"}
SECRET_NAME = re.compile(r"(^\.env(\..*)?$|\.pem$|\.key$|\.p12$|\.pfx$|^id_(rsa|dsa|ecdsa|ed25519)|credential|secret|token|password|"
                         r"\.kdbx$|auth\.json$)", re.I)
SECRET_VALUE = re.compile(r"(sk-[A-Za-z0-9_\-]{12,}|sk-ant-[A-Za-z0-9_\-]{6,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|xox[bap]-[A-Za-z0-9\-]{10,}|"
                          r"AIza[0-9A-Za-z_\-]{20,}|(?i:(?:api[_-]?key|secret|token|password)\s*[:=]\s*)['\"]?[^\s'\"]{6,})")
STOP = {"the", "and", "for", "with", "from", "this", "that", "get", "set", "self", "init", "main", "test", "tests", "data", "def",
        "function", "class", "return", "none", "true", "false", "app", "src", "lib", "util", "utils", "index", "file", "files",
        "하는", "있는", "정리", "공부", "기록", "공부일지", "개발", "아래", "그리고", "관련", "사용", "방법"}


class TopicError(ValueError):
    """잘못된 요청 — 400(번호 중복·제작 중은 409)"""

    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


class TopicMissing(Exception):
    """공부일지인데 주제를 정하지 않음 — 409(화면이 주제 고르기를 연다)"""

    def __init__(self):
        super().__init__("이번 글의 주제를 아직 정하지 않았습니다. ‘주제 고르기’에서 추천 후보를 고르거나 직접 입력한 뒤 다시 시작하세요"
                         "(질문지 ‘다룰 주제를 직접 정할까요?’에 적어도 됩니다).")


# ───────────────────────── 공통

def _job(job_id: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise TopicError("작업을 찾을 수 없습니다.", 404)
    return j


def _extra(job: dict) -> dict:
    return db.jload(job.get("extra") or "{}") or {}


def enabled(job: dict) -> bool:
    if job["category_id"] != CATEGORY:
        return False
    from . import flow
    try:
        return flow.job_spec(job) is not None
    except Exception:  # noqa: BLE001
        return False


def _save_extra(job_id: int, **kv) -> dict:
    with db.tx() as c:
        ex = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()[0])
        ex.update(kv)
        c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(ex), db.now(), job_id))
    return ex


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def norm_series(s: str) -> str:
    import unicodedata
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "")).strip().lower()


def series_of(job: dict) -> str:
    return str((db.jload(job.get("answers") or "{}") or {}).get(SERIES_CELL) or "").strip()


def direct_topic(job: dict) -> str:
    return str((db.jload(job.get("answers") or "{}") or {}).get(DIRECT_CELL) or "").strip()


def mask(text: str) -> str:
    return SECRET_VALUE.sub("‹가림›", text)


# ───────────────────────── 학습 자료 등록(읽기 전용)

def _kind(p: Path) -> str | None:
    e = p.suffix.lower()
    return CODE_EXT.get(e) or DOC_EXT.get(e)


def _walk(root: Path):
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(fns):
            yield Path(dp) / fn


def add_sources(job_id: int, paths: list[str]) -> dict:
    """파일·폴더 경로 등록. 원본은 복사하지 않고 경로·크기·해시만 기록한다."""
    job = _job(job_id)
    if not enabled(job):
        raise TopicError("주제 추천은 AI·개발 공부일지(제작 기준 작업)에서만 씁니다.")
    cur = {s["path"]: s for s in _extra(job).get("study_sources") or []}
    added, skipped = [], []
    for raw in paths:
        p = Path(str(raw).strip().strip('"'))
        if not str(raw).strip():
            continue
        if not p.exists():
            skipped.append({"name": str(p), "reason": "경로를 찾을 수 없습니다"})
            continue
        root = p if p.is_dir() else p.parent
        files = list(_walk(p)) if p.is_dir() else [p]
        for f in files:
            if len(cur) >= MAX_FILES:
                skipped.append({"name": str(f), "reason": f"자료는 최대 {MAX_FILES}개까지 등록합니다"})
                break
            if SECRET_NAME.search(f.name):
                skipped.append({"name": f.name, "reason": "인증 정보로 보이는 파일이라 등록하지 않았습니다"})
                continue
            k = _kind(f)
            if not k:
                if not p.is_dir():
                    skipped.append({"name": f.name, "reason": "분석할 수 없는 형식입니다(코드·문서 파일만)"})
                continue
            key = str(f.resolve())
            if key in cur:
                continue
            try:
                st = f.stat()
            except OSError as e:
                skipped.append({"name": f.name, "reason": f"읽을 수 없습니다({e.__class__.__name__})"})
                continue
            rel = f.relative_to(root).as_posix() if p.is_dir() else f.name
            cur[key] = {"path": key, "root": str(root.resolve()), "rel": (root.name + "/" + rel) if p.is_dir() else rel,
                        "kind": k, "size": st.st_size, "added_at": db.now()}
            added.append(cur[key]["rel"])
    _save_extra(job_id, study_sources=list(cur.values()))
    return {"added": len(added), "names": added[:50], "skipped": skipped[:50], "total": len(cur)}


def remove_source(job_id: int, path: str) -> dict:
    job = _job(job_id)
    src = [s for s in _extra(job).get("study_sources") or [] if s["path"] != path and not s["path"].startswith(path.rstrip("\\/") + os.sep)]
    _save_extra(job_id, study_sources=src)
    return {"total": len(src)}


# ───────────────────────── 파일 분석(내용 해시로 저장·재사용)

def _cache_dir() -> Path:
    from ..config import DATA
    d = DATA / "cache" / "study_index"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _doc1(s: str | None) -> str:
    return (s or "").strip().splitlines()[0].strip()[:120] if (s or "").strip() else ""


def _py(text: str) -> dict:
    out = {"symbols": [], "imports": [], "headings": []}
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return out
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            size = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
            branches = sum(isinstance(n, (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.comprehension, ast.Match))
                           for n in ast.walk(node))
            out["symbols"].append({"kind": "class" if isinstance(node, ast.ClassDef) else "function", "name": node.name,
                                   "line": node.lineno, "end": getattr(node, "end_lineno", node.lineno), "size": size,
                                   "branches": branches, "doc": _doc1(ast.get_docstring(node)),
                                   "methods": [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))][:12]
                                   if isinstance(node, ast.ClassDef) else []})
        elif isinstance(node, ast.Import):
            out["imports"] += [(a.name.split(".")[0], node.lineno) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out["imports"].append((node.module.split(".")[0], node.lineno))
    out["module_doc"] = _doc1(ast.get_docstring(tree))
    return out


JS_SYM = re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\s*\*?\s*([A-Za-z_$][\w$]*)|class\s+([A-Za-z_$][\w$]*)|"
                    r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)")
JS_IMP = re.compile(r"""(?:import\s[^'"]*from\s*|import\s*\(|require\s*\()\s*['"]([^'"]+)['"]""")
C_SYM = re.compile(r"^\s*(?:pub\s+|public\s+|private\s+|static\s+|export\s+)*(?:def|func|fn|function|class|struct|interface|enum|trait)\s+([A-Za-z_]\w*)")
HEAD = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")


def _regex(text: str, kind: str) -> dict:
    lines = text.splitlines()
    out = {"symbols": [], "imports": [], "headings": []}
    starts = []
    for i, ln in enumerate(lines, 1):
        if kind == "js":
            m = JS_SYM.match(ln)
            if m:
                name = next(g for g in m.groups() if g)
                starts.append((i, "class" if m.group(2) else "function", name))
            for im in JS_IMP.findall(ln):
                if not im.startswith("."):
                    out["imports"].append((im.split("/")[0], i))
        elif kind == "c":
            m = C_SYM.match(ln)
            if m:
                starts.append((i, "class" if re.search(r"\b(class|struct|interface|enum|trait)\b", ln) else "function", m.group(1)))
        elif kind == "doc":
            m = HEAD.match(ln)
            if m:
                out["headings"].append({"level": len(m.group(1)), "text": m.group(2)[:120], "line": i})
    for k, (line, sk, name) in enumerate(starts):
        end = (starts[k + 1][0] - 1) if k + 1 < len(starts) else len(lines)
        body = "\n".join(lines[line - 1:end])
        prev = lines[line - 2].strip() if line >= 2 else ""
        doc = re.sub(r"^(//+|#+|/\*+|\*+)\s*", "", prev).rstrip("*/ ").strip() if prev.startswith(("//", "#", "/*", "*")) else ""
        out["symbols"].append({"kind": sk, "name": name, "line": line, "end": end, "size": end - line + 1,
                               "branches": len(re.findall(r"\b(if|for|while|switch|catch|case)\b", body)), "doc": doc[:120], "methods": []})
    return out


def analyze_file(path: Path, kind: str) -> dict:
    """한 파일 분석. 같은 내용(해시)이면 저장된 결과를 다시 쓴다. 반환에 reused 표시."""
    data = path.read_bytes()
    sha = _sha(data)
    cp = _cache_dir() / sha[:2] / f"{sha}.json"
    if cp.is_file():
        try:
            r = json.loads(cp.read_text(encoding="utf-8"))
            if r.get("analyzer") == ANALYZER:
                return r | {"reused": True}
        except (OSError, ValueError):
            pass
    if len(data) > MAX_BYTES:
        r = {"analyzer": ANALYZER, "sha256": sha, "too_large": True, "symbols": [], "imports": [], "headings": [], "lines": 0}
    else:
        text = data.decode("utf-8", errors="replace")
        r = _py(text) if kind == "python" else _regex(text, kind)
        r.update(analyzer=ANALYZER, sha256=sha, lines=text.count("\n") + 1)
        r["imports"] = sorted({(a, ln) for a, ln in r["imports"]}, key=lambda x: (x[1], x[0]))
    cp.parent.mkdir(parents=True, exist_ok=True)
    tmp = cp.with_name(cp.name + ".tmp")
    tmp.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cp)
    return r | {"reused": False}


# ───────────────────────── 기존 글·예정 회차

def _tokens(s: str) -> set[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s or "")
    out = set()
    for w in re.findall(r"[A-Za-z][A-Za-z0-9]+|[가-힣]{2,}|[0-9]+", s.replace("_", " ")):
        w = w.lower()
        if len(w) >= 2 and w not in STOP and not w.isdigit():
            out.add(w)
    return out


def existing_posts(job: dict) -> list[dict]:
    """비교 대상: 같은 카테고리·개발기록의 다른 작업(제목·원고 제목·소제목·확정 주제) + 블로그 공개 글(카테고리 이름 단서)."""
    from .history import BLOG_HINTS
    out = []
    for r in db.q("SELECT id, title, category_id, publish_status, extra, is_test FROM jobs WHERE category_id IN ('ai_study','dev_log') AND id<>?",
                  (job["id"],)):
        if r["is_test"] and not job["is_test"]:
            continue
        e = db.jload(r["extra"] or "{}") or {}
        d = db.q1("SELECT manuscript FROM drafts WHERE job_id=? ORDER BY part, version DESC LIMIT 1", (r["id"],))
        ms = (d or {}).get("manuscript") or ""
        heads = [ln[3:].strip() for ln in ms.splitlines() if ln.startswith("## ")][:12]
        t = e.get("study_topic") or {}
        state = "게시됨" if (r["publish_status"] or "") in ("published", "게시 완료", "done") else ("원고 있음" if ms else "예정·작업 중")
        out.append({"id": f"job:{r['id']}", "title": r["title"] or "", "manuscript_title": (ms.splitlines() or [""])[0][:120],
                    "headings": heads, "topic_id": t.get("topic_id"), "topic_title": t.get("title"), "series": t.get("series"),
                    "episode": t.get("episode"), "state": state, "category": r["category_id"]})
    hints = BLOG_HINTS.get(CATEGORY, ()) + BLOG_HINTS.get("dev_log", ())
    for b in db.q("SELECT id, title, url, category_name FROM blog_posts"):
        if any(h.lower() in (b.get("category_name") or "").lower() for h in hints):
            out.append({"id": f"blog:{b['id']}", "title": b["title"] or "", "manuscript_title": "", "headings": [], "topic_id": None,
                        "topic_title": None, "series": None, "episode": None, "state": "블로그 공개 글", "category": b.get("category_name"),
                        "url": b.get("url")})
    return out


def _history_complete() -> bool:
    return bool(db.q1("SELECT COUNT(*) n FROM blog_posts")["n"])


# ───────────────────────── 후보 만들기

def _cand_id(topic_id: str) -> str:
    return "c_" + hashlib.sha1(topic_id.encode("utf-8")).hexdigest()[:10]


def _excerpt(path: Path, line: int, end: int | None = None, n: int = 14) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    a = max(1, line)
    b = min(len(lines), (end or line + n - 1), a + n - 1)
    return mask("\n".join(f"{i:>4}: {lines[i - 1]}" for i in range(a, b + 1)))


def _overlap(keys: set[str], topic_id: str, posts: list[dict]) -> tuple[list[dict], str]:
    hits = []
    for p in posts:
        if p.get("topic_id") and p["topic_id"] == topic_id:
            hits.append({"id": p["id"], "title": p.get("topic_title") or p["title"], "state": p["state"], "why": "같은 주제를 이미 골랐습니다",
                         "strong": True})
            continue
        text = " ".join([p["title"], p.get("manuscript_title") or "", p.get("topic_title") or "", *p.get("headings", [])])
        common = keys & _tokens(text)
        if keys and (len(common) >= 2 or (len(common) == 1 and len(keys) <= 2)):
            hits.append({"id": p["id"], "title": p["title"] or p.get("topic_title") or "", "state": p["state"],
                         "why": "공통 핵심어: " + ", ".join(sorted(common)[:5]), "strong": False})
    if any(h["strong"] for h in hits):
        return hits, "written"
    return hits, ("suspect" if hits else "new")


def _label_status(status: str, complete: bool) -> str:
    return {"written": "이미 쓴(또는 예정) 주제", "suspect": "기존 글과 겹침 의심 — 차이 확인 필요",
            "new": "기존 글과 겹치는 핵심어 없음" + ("" if complete else " (게시 이력이 불완전해 확인 필요)")}[status]


def analyze(job_id: int, force: bool = False) -> dict:
    """등록한 자료로 후보 만들기. 자료·기존 글이 그대로면 저장된 결과를 그대로 돌려준다(force 로 다시)."""
    job = _job(job_id)
    if not enabled(job):
        raise TopicError("주제 추천은 AI·개발 공부일지(제작 기준 작업)에서만 씁니다.")
    ex = _extra(job)
    srcs = ex.get("study_sources") or []
    if not srcs:
        raise TopicError("먼저 학습 자료(문서·코드·프로젝트 폴더)를 등록하세요.")
    posts = existing_posts(job)
    files, stats = [], {"files": len(srcs), "parsed": 0, "reused": 0, "missing": 0, "too_large": 0}
    for s in srcs:
        p = Path(s["path"])
        if not p.is_file():
            stats["missing"] += 1
            continue
        try:
            r = analyze_file(p, s["kind"])
        except OSError:
            stats["missing"] += 1
            continue
        stats["reused" if r["reused"] else "parsed"] += 1
        stats["too_large"] += bool(r.get("too_large"))
        files.append((s, p, r))
    sig = _sha(json.dumps([[s["path"], r["sha256"]] for s, _, r in files] +
                          [[p["id"], p["title"], p.get("topic_id"), p.get("manuscript_title"), p.get("headings")] for p in posts],
                          ensure_ascii=False, sort_keys=True).encode("utf-8"))
    prev = ex.get("study_analysis") or {}
    if not force and prev.get("sig") == sig and prev.get("analyzer") == ANALYZER:
        return prev | {"reused_analysis": True, "stats": prev.get("stats", {}) | {"parsed": 0, "reused": stats["reused"] + stats["parsed"]}}
    complete = _history_complete()
    cands: dict[str, dict] = {}

    def add(topic_id, title, question, reason, keys, evidence, weight):
        hits, status = _overlap(keys, topic_id, posts)
        c = cands.get(topic_id)
        if c:
            c["evidence_refs"] = (c["evidence_refs"] + evidence)[:4]
            c["weight"] += weight
            return
        cands[topic_id] = {"candidate_id": _cand_id(topic_id), "topic_id": topic_id, "title": title, "question": question,
                           "reason": reason, "evidence_refs": evidence[:4], "overlap_post_ids": [h["id"] for h in hits],
                           "overlaps": hits[:5], "status": status, "verification_status": _label_status(status, complete),
                           "novelty_reason": ("기존 글: " + "; ".join(f"{h['title']}({h['state']}, {h['why']})" for h in hits[:3]) +
                                              " — 이 글은 아래 근거 코드의 구현 방식에 집중해 차이를 밝혀야 합니다." if hits else
                                              f"비교한 기존 글 {len(posts)}건과 겹치는 핵심어가 없습니다."),
                           "keys": sorted(keys)[:12], "weight": weight}

    lib_use: dict[str, list] = {}
    for s, p, r in files:
        stem = p.stem
        for sym in r.get("symbols", []):
            if sym["name"].startswith("_") and sym["size"] < 25:
                continue
            w = sym["size"] + 4 * sym["branches"] + (10 if sym["doc"] else 0) + (5 * len(sym.get("methods") or []))
            if w < 18:
                continue
            what = sym["doc"] or (f"{stem} 의 {sym['name']} 클래스" if sym["kind"] == "class" else f"{stem} 의 {sym['name']} 함수")
            title = f"{sym['name']} — {what}" if sym["doc"] else what
            q = (f"{sym['name']}은(는) 어떤 문제를 어떤 순서로 해결할까?" if sym["kind"] == "function"
                 else f"{sym['name']} 클래스는 어떤 책임을 나눠 맡을까? (메서드: {', '.join(sym['methods'][:5]) or '없음'})")
            reason = (f"실제 코드 {sym['size']}줄·분기 {sym['branches']}개" + (f"·메서드 {len(sym['methods'])}개" if sym.get("methods") else "")
                      + (" · 설명 주석 있음" if sym["doc"] else "") + " — 핵심 동작이 모여 있는 부분입니다.")
            ev = [{"path": s["rel"], "abs": s["path"], "line": sym["line"], "end": sym["end"], "symbol": sym["name"]}]
            add(f"code:{stem}.{sym['name']}".lower(), title, q, reason, _tokens(sym["name"] + " " + sym["doc"] + " " + stem), ev, w)
        for lib, ln in r.get("imports", []):
            lib_use.setdefault(lib, []).append({"path": s["rel"], "abs": s["path"], "line": ln, "end": ln, "symbol": f"import {lib}"})
        for hd in r.get("headings", []):
            if hd["level"] > 2 or len(hd["text"]) < 3:
                continue
            ev = [{"path": s["rel"], "abs": s["path"], "line": hd["line"], "end": hd["line"] + 12, "symbol": hd["text"]}]
            add(f"doc:{hd['text']}".lower(), hd["text"], f"「{hd['text']}」에서 꼭 기억할 핵심은 무엇일까?",
                f"학습 자료 {s['rel']} 의 제목입니다(자료에서 직접 다룬 주제).", _tokens(hd["text"]), ev, 20 + 5 * (3 - hd["level"]))
    std = {"os", "sys", "re", "json", "typing", "pathlib", "time", "datetime", "collections", "functools", "itertools", "math",
           "__future__", "dataclasses", "abc", "enum", "io", "shutil", "hashlib", "logging", "copy", "string", "random", "react"}
    for lib, ev in lib_use.items():
        if lib in std or len(ev) < 2:
            continue
        add(f"lib:{lib}".lower(), f"{lib} 를 프로젝트에서 어떻게 쓰고 있을까", f"{lib}의 어떤 기능을 왜 골라 썼을까?",
            f"자료 {len({e['path'] for e in ev})}개 파일에서 함께 쓰는 라이브러리입니다.", _tokens(lib), ev, 15 + 3 * len(ev))
    order = {"new": 0, "suspect": 1, "written": 2}
    out = sorted(cands.values(), key=lambda c: (order[c["status"]], -c["weight"], c["title"]))[:MAX_CANDIDATES]
    for c in out:
        for e in c["evidence_refs"]:
            e["excerpt"] = _excerpt(Path(e["abs"]), e["line"], e.get("end"))
    res = {"analyzer": ANALYZER, "sig": sig, "created_at": db.now(), "stats": stats, "history_complete": complete,
           "compared_posts": len(posts), "candidates": out}
    _save_extra(job_id, study_analysis=res)
    return res | {"reused_analysis": False}


# ───────────────────────── 회차 번호·확정

def used_episodes(job: dict, series: str) -> dict[int, int]:
    """같은 시리즈에서 다른 작업이 쓴 회차 번호 {번호: 작업 id}"""
    key = norm_series(series)
    out = {}
    for r in db.q("SELECT id, extra FROM jobs WHERE category_id=? AND id<>?", (CATEGORY, job["id"])):
        t = (db.jload(r["extra"] or "{}") or {}).get("study_topic") or {}
        if t.get("episode") and norm_series(t.get("series") or "") == key:
            out[int(t["episode"])] = r["id"]
    return out


def next_episode(job: dict, series: str) -> int:
    used = used_episodes(job, series)
    n = 1
    while n in used:
        n += 1
    return n


def select(job_id: int, body: dict) -> dict:
    """후보 선택(그대로·고쳐서) 또는 직접 입력 확정. 확정한 주제만 제작에 쓴다."""
    from .. import codex_runner
    job = _job(job_id)
    if not enabled(job):
        raise TopicError("주제 고르기는 AI·개발 공부일지(제작 기준 작업)에서만 씁니다.")
    if codex_runner.is_running(job_id):
        raise TopicError("Codex 제작 중에는 주제를 바꿀 수 없습니다.", 409)
    ex = _extra(job)
    title = str(body.get("title") or "").strip()[:200]
    question = str(body.get("question") or "").strip()[:400]
    cid = body.get("candidate_id")
    cand = None
    if cid:
        cand = next((c for c in (ex.get("study_analysis") or {}).get("candidates", []) if c["candidate_id"] == cid), None)
        if not cand:
            raise TopicError("저장된 분석에 없는 후보입니다. 자료를 다시 분석한 뒤 고르세요.")
        if cand["status"] == "written" and not body.get("allow_overlap"):
            raise TopicError("이미 쓴(또는 다른 작업에서 고른) 주제입니다. 다른 후보를 고르거나, 차이를 확인한 뒤 ‘겹쳐도 사용’으로 고르세요.", 409)
    elif not title:
        title = direct_topic(job)
        if not title:
            raise TopicError("후보를 고르거나 주제를 직접 입력하세요.")
    series = str(body.get("series") if body.get("series") is not None else series_of(job)).strip()[:80]
    ep = body.get("episode")
    with db.tx() as c:  # 번호 확인과 저장을 한 트랜잭션에서(동시에 같은 번호를 잡지 않게)
        jr = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        used = used_episodes(dict(jr), series) if series else {}
        if ep in (None, "", 0, "0"):
            episode = None
            if series:
                episode = 1
                while episode in used:
                    episode += 1
        else:
            try:
                episode = int(ep)
            except (TypeError, ValueError) as e:
                raise TopicError("회차 번호는 1 이상의 숫자여야 합니다.") from e
            if episode < 1 or episode > 9999:
                raise TopicError("회차 번호는 1 이상의 숫자여야 합니다.")
            if not series:
                raise TopicError("회차 번호를 쓰려면 시리즈 이름(질문지 1번)을 먼저 적으세요.")
            if episode in used:
                raise TopicError(f"‘{series}’ {episode}회는 이미 작업 #{used[episode]}에서 쓰고 있습니다. 다른 번호를 고르세요"
                                 f"(다음 빈 번호: {next_episode(dict(jr), series)}).", 409)
        rec = {"source": ("edited" if cand and (title and title != cand["title"] or question and question != cand["question"]) else
                          "candidate") if cand else ("direct" if not body.get("title") else "typed"),
               "candidate_id": cand["candidate_id"] if cand else None, "topic_id": cand["topic_id"] if cand else "typed:" + norm_series(title),
               "title": title or cand["title"], "question": question or (cand["question"] if cand else ""),
               "reason": cand["reason"] if cand else "사용자가 직접 정한 주제", "evidence_refs": cand["evidence_refs"] if cand else [],
               "overlaps": cand["overlaps"] if cand else [], "series": series, "episode": episode, "chosen_at": db.now(),
               "analysis_sig": (ex.get("study_analysis") or {}).get("sig") if cand else None}
        e2 = db.jload(jr["extra"])
        prev = e2.get("study_topic")
        e2["study_topic"] = rec
        e2.setdefault("study_topic_log", []).append({"before": (prev or {}).get("title"), "after": rec["title"], "episode": episode, "at": rec["chosen_at"]})
        e2["study_topic_log"] = e2["study_topic_log"][-30:]
        c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(e2), db.now(), job_id))
    return rec


def topic(job: dict) -> dict | None:
    return _extra(job).get("study_topic")


def gate(job: dict) -> dict | None:
    """제작 전: 확정 주제가 없으면 질문지 직접 입력(C6)을 사용자 주제로 확정, 둘 다 없으면 TopicMissing."""
    if not enabled(job):
        return None
    t = topic(job)
    if t:
        return t
    if direct_topic(job):
        return select(job["id"], {})
    raise TopicMissing()


def status(job_id: int) -> dict:
    job = _job(job_id)
    if not enabled(job):
        return {"enabled": False}
    ex = _extra(job)
    series = series_of(job)
    a = ex.get("study_analysis")
    return {"enabled": True, "sources": [{k: s[k] for k in ("path", "rel", "kind", "size")} for s in ex.get("study_sources") or []],
            "analysis": a, "selected": ex.get("study_topic"), "direct_topic": direct_topic(job), "series": series,
            "next_episode": next_episode(job, series) if series else None,
            "used_episodes": sorted(used_episodes(job, series)) if series else []}


def package_md(job: dict) -> str:
    t = topic(job)
    if not t:
        return ""
    lines = ["# 이번 글의 주제(사용자가 확정 — 이 주제만 다룹니다)", "",
             f"- 주제: **{t['title']}**"]
    if t.get("question"):
        lines.append(f"- 핵심 질문: {t['question']}")
    if t.get("series"):
        lines.append(f"- 시리즈: {t['series']}" + (f" · {t['episode']}회" if t.get("episode") else ""))
    lines.append(f"- 정한 방식: {({'candidate': '추천 후보 그대로', 'edited': '추천 후보를 고쳐서', 'direct': '질문지에 직접 입력', 'typed': '직접 입력'}).get(t['source'], t['source'])}")
    lines += ["", "다른 후보·주제로 바꾸지 않습니다. 자료에 근거가 없는 내용은 지어내지 않고 MEMO 에 ‘확인 필요’로 남깁니다.", ""]
    if t.get("overlaps"):
        lines += ["## 겹침이 의심되는 기존 글(차이를 분명히)", ""] + [f"- {o['title']} ({o['state']}) — {o['why']}" for o in t["overlaps"]] + [""]
    if t.get("evidence_refs"):
        lines += ["## 근거 자료(실제 파일·줄 — 발췌는 앱이 읽어 넣음, 키처럼 보이는 값은 가림)", ""]
        for e in t["evidence_refs"]:
            lines += [f"### {e['path']} {e['line']}행 · {e.get('symbol', '')}", "", "```text", (e.get("excerpt") or "").replace("```", "ʼʼʼ"), "```", ""]
    return "\n".join(lines).rstrip() + "\n"
