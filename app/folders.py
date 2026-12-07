"""로컬 블로그 관리 폴더(OneDrive 동기화 폴더 포함) 연결·정리(v0.6.0).

안전 원칙(파일 손실·충돌 방지 최우선):
- 확인(scan)은 읽기 전용: 폴더 목록과 파일 크기·수정 시각만 읽는다(파일 내용을 열지 않아 OneDrive가 내려받기를 시작하지 않음).
- 옮기기는 사용자가 변경 예정 목록을 보고 승인한 항목만, 같은 드라이브 안에서 폴더 이름 바꾸기(os.rename)로 한다.
  복사 후 삭제를 하지 않으므로 원본이 지워지지 않는다. 다른 드라이브로는 옮기지 않는다.
- 대상에 같은 이름이 있으면 덮어쓰지 않고 ‘ (2)’를 붙인다. 폴더를 합치지 않는다.
- 옮기기 전후 파일 목록(상대 경로·크기·수정 시각)을 비교하고, 다르면 되돌린다. 되돌리기도 실패하면 그대로 두고 알린다.
- 잠김(OneDrive 동기화 중·다른 프로그램 사용 중) 오류는 실패로 기록하고 원본을 그대로 둔다.
- 게시물과의 관계가 확실하지 않은 폴더는 옮기지 않고 ‘확인 필요’로 표시한다.
- 결과 내보내기는 복사만(원본 결과 유지), 같은 이름이 있으면 새 이름, 복사 후 SHA-256 비교.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
import unicodedata
from pathlib import Path

from . import db
from .config import is_within, load_settings

IMG = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".bmp"}
VID = {".mp4", ".mov", ".m4v", ".avi", ".mkv"}
DOC = {".txt", ".md", ".xlsx", ".xls", ".csv", ".docx", ".pdf", ".zip", ".json"}
CLOUD_ATTRS = 0x1000 | 0x40000 | 0x400000   # OFFLINE · RECALL_ON_OPEN · RECALL_ON_DATA_ACCESS(클라우드 전용 자리 표시 파일)
RESULT_SUB = "BLOG LAB 결과"
GENERIC = {"여행", "맛집", "후기", "리뷰", "사진", "국내", "해외", "투어", "클라이밍", "기록", "방문", "일상"}
_lock = threading.Lock()


class FolderLinkedOther(ValueError):
    """v0.7.1(BUG-10): 다른 작업에 이미 연결된 폴더 — 사용자가 확인(relink)하기 전에는 연결을 바꾸지 않는다"""
    def __init__(self, other_job: int, other_title: str):
        self.other_job, self.other_title = other_job, other_title
        super().__init__(f"이 폴더는 이미 다른 작업(#{other_job} {other_title})에 연결되어 있습니다. "
                         "이 작업으로 연결을 옮기려면 확인 후 다시 진행하세요(사진·파일은 바뀌지 않음).")


class FolderError(ValueError):
    pass


# ───────────────────────── 경로
def roots() -> dict:
    s = load_settings()
    r = (s.get("blog_root") or "").strip()
    if not r:
        raise FolderError("설정에서 블로그 관리 폴더를 먼저 연결하세요.")
    root = Path(r)
    if not root.is_dir():
        raise FolderError(f"블로그 관리 폴더를 찾을 수 없습니다: {root}")

    def pick(name: str, key: str) -> Path | None:
        if name:
            p = root / name
            return p if p.is_dir() else None
        cands = [c for c in sorted(root.iterdir()) if c.is_dir() and key in c.name.replace(" ", "")]
        return cands[0] if len(cands) == 1 else None
    return {"root": root, "pending": pick(s.get("blog_pending_dir") or "", "업로드예정"),
            "uploaded": pick(s.get("blog_uploaded_dir") or "", "업로드된")}


def _inside_root(p: Path) -> bool:
    try:
        return is_within(p, roots()["root"])
    except FolderError:
        return False


def strip_no(name: str) -> str:
    """‘001_국내여행’ → ‘국내여행’"""
    return re.sub(r"^\d{2,4}[_\s.-]+", "", name).strip()


def folder_date(name: str) -> str | None:
    """‘261127_평창여행’ → 2026-11-27 (날짜로 읽을 수 없으면 None — ‘260000’ 같은 값은 날짜 아님)"""
    m = re.match(r"^(\d{2})(\d{2})(\d{2})[_\s]", name)
    if not m:
        return None
    y, mo, d = 2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def core_name(name: str) -> str:
    n = re.sub(r"^\d{6}[_\s]+", "", name)
    return unicodedata.normalize("NFC", n).strip()


def _n(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return "".join(ch for ch in s if unicodedata.category(ch)[0] in ("L", "N"))


def keywords(name: str) -> list[str]:
    """폴더 이름에서 게시물 제목과 비교할 낱말(‘평창여행’ → ‘평창’)"""
    words = re.split(r"[\s_\-·,()\[\]]+", core_name(name))
    out = []
    for w in words:
        for g in sorted(GENERIC, key=len, reverse=True):
            if w.endswith(g) and len(w) > len(g):
                w = w[: -len(g)]
        if len(_n(w)) >= 2 and w not in GENERIC:
            out.append(w)
    return out


# ───────────────────────── 읽기 전용 확인
def manifest(p: Path) -> dict[str, tuple[int, int]]:
    """폴더 안 파일 목록(상대 경로 → (크기, 수정 시각 ns)). 내용은 읽지 않는다."""
    out = {}
    for dp, dns, fns in os.walk(p):
        dns[:] = [d for d in dns if not d.startswith(".")]
        for fn in fns:
            fp = Path(dp) / fn
            try:
                st = fp.stat()
            except OSError:
                out[str(fp.relative_to(p))] = (-1, -1)
                continue
            out[str(fp.relative_to(p))] = (st.st_size, st.st_mtime_ns)
    return out


def stats(p: Path) -> dict:
    s = {"files": 0, "bytes": 0, "images": 0, "videos": 0, "docs": 0, "other": 0, "cloud_only": 0, "unreadable": 0}
    for dp, dns, fns in os.walk(p):
        for fn in fns:
            fp = Path(dp) / fn
            try:
                st = fp.stat()
            except OSError:
                s["unreadable"] += 1
                continue
            s["files"] += 1
            s["bytes"] += st.st_size
            ext = fp.suffix.lower()
            s["images" if ext in IMG else "videos" if ext in VID else "docs" if ext in DOC else "other"] += 1
            if getattr(st, "st_file_attributes", 0) & CLOUD_ATTRS:
                s["cloud_only"] += 1
    return s


def _posts() -> list[dict]:
    return db.q("SELECT * FROM blog_posts WHERE link_state!='merged' ORDER BY COALESCE(published_at,'') DESC")


def match_posts(name: str, category: str, posts: list[dict]) -> list[dict]:
    """폴더 이름 낱말이 제목에 모두 들어 있는 게시물(카테고리가 같으면 우선). 확인용 제안일 뿐 — 확정은 사용자."""
    kws = [_n(k) for k in keywords(name)]
    fd = folder_date(name)
    out = []
    for p in posts:
        t = _n(p["title"])
        hit = bool(kws) and all(k in t for k in kws)
        dm = bool(fd) and (p["published_at"] or "")[:10] == fd
        if hit or (dm and kws and any(k in t for k in kws)):
            same_cat = bool(category) and _n(strip_no(category)) == _n(p["category_name"] or "")
            out.append({"id": p["id"], "title": p["title"], "published_at": p["published_at"], "category_name": p["category_name"],
                        "url": p["url"], "job_id": p["job_id"], "part": p["part"], "same_category": same_cat, "date_match": dm})
    out.sort(key=lambda x: (not x["date_match"], not x["same_category"], x["published_at"] or ""))
    return out


def _link_by_path() -> dict[str, dict]:
    return {os.path.normcase(r["path"]): r for r in db.q("SELECT * FROM folder_links")}


def scan() -> dict:
    """읽기 전용 확인: 게시 완료·업로드 예정 폴더의 구조와 게시물 후보. 아무것도 바꾸지 않는다."""
    r = roots()
    posts = _posts()
    links = _link_by_path()
    jobs_by_src = {}
    for m in db.q("SELECT job_id, src_path FROM media WHERE src_path!=''"):
        jobs_by_src.setdefault(os.path.normcase(str(Path(m["src_path"]).parent)), set()).add(m["job_id"])

    def jobs_for(p: Path) -> list[int]:
        key = os.path.normcase(str(p))
        return sorted({j for k, js in jobs_by_src.items() if k == key or k.startswith(key + os.sep) for j in js})

    def entry(p: Path, cat: str, area: str) -> dict:
        st = stats(p)
        lk = links.get(os.path.normcase(str(p)))
        return {"name": p.name, "path": str(p), "category": strip_no(cat), "category_dir": cat, "area": area,
                "date": folder_date(p.name), **st, "link": lk, "jobs": jobs_for(p),
                "matches": match_posts(p.name, cat, posts)[:5]}

    out = {"root": str(r["root"]), "pending_dir": str(r["pending"]) if r["pending"] else None,
           "uploaded_dir": str(r["uploaded"]) if r["uploaded"] else None, "uploaded": [], "pending": [], "loose": [], "problems": []}
    if not r["pending"]:
        out["problems"].append("업로드 예정 폴더를 찾지 못했습니다(설정에서 폴더 이름을 지정하세요).")
    if not r["uploaded"]:
        out["problems"].append("게시 완료 폴더를 찾지 못했습니다(설정에서 폴더 이름을 지정하세요).")
    for area, base in (("uploaded", r["uploaded"]), ("pending", r["pending"])):
        if not base:
            continue
        for cat in sorted(base.iterdir(), key=lambda x: x.name):
            if cat.is_file():
                out["loose"].append({"name": cat.name, "path": str(cat), "area": area, "category": "", "bytes": cat.stat().st_size})
                continue
            for p in sorted(cat.iterdir(), key=lambda x: x.name):
                if p.is_dir():
                    out[area].append(entry(p, cat.name, area))
                else:
                    try:
                        size = p.stat().st_size
                    except OSError:
                        size = 0
                    out["loose"].append({"name": p.name, "path": str(p), "area": area, "category": strip_no(cat.name), "bytes": size})
    # 업로드 예정 폴더와 같은 이름이 게시 완료 쪽에도 있는지(중복 의심 — 합치지 않음)
    up_names = {}
    for e in out["uploaded"]:
        up_names.setdefault(_n(core_name(e["name"])), []).append(e["path"])
    for e in out["pending"] + out["loose"]:
        stem = Path(e["name"]).stem if e in out["loose"] else e["name"]
        e["same_in_uploaded"] = up_names.get(_n(core_name(stem)), [])
    return out


# ───────────────────────── 연결
def check_relink(path: str, job_id: int | None, relink: bool = False) -> None:
    """v0.7.1(BUG-10): 이 폴더가 다른 작업에 연결되어 있으면(사용자 확인 전) FolderLinkedOther — 아무것도 바꾸지 않는다"""
    if not job_id or relink:
        return
    cur = db.q1("SELECT job_id FROM folder_links WHERE path=?", (str(Path(path)),))
    if cur and cur["job_id"] and int(cur["job_id"]) != int(job_id):
        j = db.q1("SELECT title FROM jobs WHERE id=?", (cur["job_id"],))
        raise FolderLinkedOther(int(cur["job_id"]), (j or {}).get("title") or "삭제된 작업")


def link(path: str, job_id: int | None = None, post_id: int | None = None, note: str = "", relink: bool = False) -> dict:
    """폴더를 작업·게시물과 연결(파일은 건드리지 않음). v0.7.1: 다른 작업에 연결된 폴더는 relink=True(사용자 확인)일 때만 옮긴다."""
    p = Path(path)
    if not p.is_dir():
        raise FolderError("폴더를 찾을 수 없습니다.")
    if not _inside_root(p):
        raise FolderError("블로그 관리 폴더 안의 폴더만 연결할 수 있습니다.")
    if job_id and not db.q1("SELECT id FROM jobs WHERE id=?", (job_id,)):
        raise FolderError("작업을 찾을 수 없습니다.")
    if post_id and not db.q1("SELECT id FROM blog_posts WHERE id=?", (post_id,)):
        raise FolderError("게시물을 찾을 수 없습니다.")
    check_relink(str(p), job_id, relink)
    r = roots()
    state = "published" if r["uploaded"] and is_within(p, r["uploaded"]) else "pending"
    with db.tx() as c:
        cur = c.execute("SELECT * FROM folder_links WHERE path=?", (str(p),)).fetchone()
        if cur:
            c.execute("UPDATE folder_links SET job_id=COALESCE(?, job_id), post_id=COALESCE(?, post_id), state=?, note=CASE WHEN ?!='' THEN ? ELSE note END,"
                      " updated_at=? WHERE id=?", (job_id, post_id, state, note, note, db.now(), cur["id"]))
            lid = cur["id"]
        else:
            lid = c.execute("INSERT INTO folder_links(job_id, post_id, path, state, note, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                            (job_id, post_id, str(p), state, note, db.now(), db.now())).lastrowid
        if post_id:
            c.execute("UPDATE blog_posts SET folder_path=?, updated_at=? WHERE id=?", (str(p), db.now(), post_id))
        moved_from = cur["job_id"] if cur and cur["job_id"] and job_id and cur["job_id"] != job_id else None
        c.execute("INSERT INTO folder_log(link_id, job_id, action, src, state, message, created_at) VALUES(?,?,?,?,?,?,?)",
                  (lid, job_id, "link", str(p), "done",
                   f"작업 #{moved_from}에서 이 작업으로 연결을 옮김(사용자 확인)" if moved_from else "작업·게시물과 폴더 연결", db.now()))
    return db.q1("SELECT * FROM folder_links WHERE id=?", (lid,))


def unlink(link_id: int) -> dict:
    lk = _link(link_id)
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET folder_path='' WHERE folder_path=?", (lk["path"],))
        c.execute("DELETE FROM folder_links WHERE id=?", (link_id,))
        c.execute("INSERT INTO folder_log(link_id, job_id, action, src, state, message, created_at) VALUES(?,?,?,?,?,?,?)",
                  (link_id, lk["job_id"], "unlink", lk["path"], "done", "연결만 해제(폴더·파일은 그대로)", db.now()))
    return {"unlinked": True}


def _link(link_id: int) -> dict:
    lk = db.q1("SELECT * FROM folder_links WHERE id=?", (link_id,))
    if not lk:
        raise FolderError("폴더 연결 기록을 찾을 수 없습니다.")
    return lk


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _unique(d: Path, name: str) -> Path:
    p = d / name
    if not p.exists():
        return p
    stem, suf = Path(name).stem, Path(name).suffix
    i = 2
    while (d / f"{stem} ({i}){suf}").exists():
        i += 1
    return d / f"{stem} ({i}){suf}"


HISTORY_SUB = "_검토용_이전기록"


def latest_result_files(job_id: int) -> list[tuple[str, bytes | Path]]:
    """v0.6.1: 블로그 폴더로 보낼 ‘최신 결과’ 목록 [(상대 경로, 내용 또는 원본 경로)].
    최종 저장·ZIP과 같은 선택 규칙(main._part_files)을 그대로 쓴다 — 편마다 최신 원고(최신 버전 = 승인된 원고)·게시용 원고·
    최신 썸네일·현재 결과 이미지(승인한 수정만 반영된 것)·원고에 쓰인 GIF·사진 삽입 순서·검수 결과.
    이전 저장본·수정 후보(_수정후보)·같은 파일 중복은 넣지 않는다. 사진 원본은 이미 블로그 폴더에 있으므로 넣지 않는다."""
    from . import main as _m  # main이 이 모듈을 불러오므로 함수 안에서만(순환 방지)
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise FolderError("작업을 찾을 수 없습니다.")
    from .media import safe_name
    drafts = _m._latest_drafts(job_id)
    thumbs = _m._latest_thumbs(job_id)
    ms = {m["original_name"]: m for m in db.q("SELECT * FROM media WHERE job_id=?", (job_id,))}
    rfs = _m._result_files(job_id)
    out: list[tuple[str, bytes | Path]] = []
    seen: set[str] = set()
    seen_src: set[str] = set()

    def add(rel: str, content: bytes | Path) -> None:
        key = os.path.normcase(str(content)) if isinstance(content, Path) else None
        if rel in seen or (key and key in seen_src):  # 같은 이름·같은 원본 파일은 한 번만(중복 제외)
            return
        seen.add(rel)
        if key:
            seen_src.add(key)
        out.append((rel, content))

    for d in drafts:
        for name, content in _m._part_files(j, d, thumbs, ms, [x for x in rfs if x["part"] == d["part"]] or rfs, False):
            add(f"{d['part']}편/{name}", content)
    # 원고에 아직 쓰이지 않은 현재 결과 이미지·원고 없는 편의 최신 썸네일도 최신 결과로 포함
    # (결과 이미지 기록은 승인한 현재 파일만 가리킨다 — 이전 버전·수정 후보는 기록에 없으므로 들어가지 않음)
    for r in rfs:
        if r["exists"]:
            add(f"{r['part']}편/이미지/{safe_name(r['name'])}", Path(r["path"]))
    for part, t in thumbs.items():
        if t.get("exists"):
            add(f"{part}편/썸네일{Path(t['file']).suffix.lower()}", Path(t["file"]))
    return out


def _history_files(job_id: int) -> list[tuple[str, Path]]:
    """선택 사항: 이전 저장본(편/저장_시각/…)을 검토용으로 따로. 수정 후보는 넣지 않는다."""
    from .media import results_dir
    src = results_dir(job_id)
    if not src.is_dir():
        return []
    return [(f"{HISTORY_SUB}/{f.relative_to(src).as_posix()}", f) for f in sorted(src.rglob("*"))
            if f.is_file() and "_수정후보" not in f.parts and not f.name.endswith(".bloglab-tmp")]


INDEX_NAME = f"{RESULT_SUB}_최신파일_안내.txt"  # 결과 폴더 옆(작업 폴더 맨 위)에서 바로 보이게


def _family(target_dir: Path, name: str) -> list[Path]:
    """같은 결과 파일의 이름 충돌 사본들: ‘원고.txt’, ‘원고 (2).txt’, ‘원고 (3).txt’ …(번호 순)"""
    stem, suf = Path(name).stem, Path(name).suffix
    pat = re.compile(rf"^{re.escape(stem)} \((\d+)\){re.escape(suf)}$")
    out: list[tuple[int, Path]] = []
    try:
        for p in target_dir.iterdir():
            if not p.is_file():
                continue
            if p.name == name:
                out.append((1, p))
            elif (m := pat.match(p.name)):
                out.append((int(m.group(1)), p))
    except OSError:
        return []
    return [p for _, p in sorted(out)]


def _write_new(target_dir: Path, name: str, content: bytes | Path, rep: dict, rel: str) -> None:
    """한 파일 복사(덮어쓰기·삭제 없음, 복사 후 SHA-256 비교).
    v0.6.2: 같은 이름뿐 아니라 이전에 이름 충돌로 저장한 사본(‘원고 (2).txt’ 등)까지 내용을 비교해, 같은 내용이 이미 있으면
    새로 만들지 않고 그 파일을 ‘최신’으로 표시한다(수정 → 다시 저장 → 변경 없이 다시 저장해도 사본이 늘지 않음).
    원고·게시용 원고·썸네일·이미지·GIF·영상 모두 같은 규칙."""
    target_dir.mkdir(parents=True, exist_ok=True)
    data = content if isinstance(content, bytes) else None
    sh = hashlib.sha256(data).hexdigest() if data is not None else _sha(content)
    size = len(data) if data is not None else content.stat().st_size
    fam = _family(target_dir, name)
    for f in fam:
        try:
            if f.stat().st_size == size and _sha(f) == sh:
                rep["skipped"].append(rel)
                rep["latest"][rel] = f
                rep["older"][rel] = [x for x in fam if x != f]
                return
        except OSError:
            continue
    target = target_dir / name
    if target.exists():
        target = _unique(target_dir, name)
        rep["renamed"].append(f"{rel} → {target.name}")
    tmp = target.with_name(target.name + ".bloglab-tmp")
    if tmp.exists():
        tmp = _unique(target_dir, tmp.name)
    if data is not None:
        tmp.write_bytes(data)
    else:
        shutil.copy2(content, tmp)
    if _sha(tmp) != sh:
        tmp.unlink(missing_ok=True)
        raise OSError("복사본 확인값이 원본과 다름")
    if target.exists():  # 그 사이 같은 이름이 생겼으면 덮어쓰지 않는다
        tmp.unlink(missing_ok=True)
        raise OSError("복사하는 사이 같은 이름의 파일이 생겨 저장하지 않았습니다")
    os.replace(tmp, target)
    rep["copied"].append(rel)
    rep["latest"][rel] = target
    rep["older"][rel] = fam


def _write_index(dst_root: Path, rep: dict, link_id: int, job: dict | None) -> None:
    """‘BLOG LAB 결과_최신파일_안내.txt’(결과 폴더 옆): 결과마다 지금 최신 파일과 이전에 내보낸 버전을 적는다(앱이 만든 안내 파일).
    내용이 같으면 쓰지 않고, 바뀌었으면 앱이 마지막으로 쓴 그대로일 때만 새 내용으로 바꾼다(사용자가 고쳤거나 출처를 모르면 새 이름)."""
    def rp(p: Path) -> str:
        return p.relative_to(dst_root.parent).as_posix()
    lines = ["BLOG LAB STUDIO 최신 결과 안내 (앱이 만든 파일 — 결과 저장 때마다 갱신)",
             f"작업: {job['title'] if job else ''}",
             "‘최신’ 파일이 지금 작업의 최종 결과입니다. 이름 뒤에 (2)·(3)이 붙은 파일 중 ‘이전 버전’으로 적힌 것은 예전에 내보낸 것입니다(앱은 지우지 않음).",
             ""]
    for rel in sorted(rep["latest"]):
        if rel.startswith(HISTORY_SUB + "/"):
            continue
        old = rep["older"].get(rel) or []
        lines.append(f"{RESULT_SUB}/{rel}  →  최신: {rp(rep['latest'][rel])}" + (f"   (이전 버전: {', '.join(rp(o) for o in old)})" if old else ""))
    if any(r.startswith(HISTORY_SUB + "/") for r in rep["latest"]):
        lines += ["", f"{HISTORY_SUB}/ 안의 파일은 검토용 이전 저장 기록입니다(최신 결과 아님)."]
    data = ("\n".join(lines) + "\n").encode("utf-8-sig")
    sh = hashlib.sha256(data).hexdigest()
    prev = db.q1("SELECT detail FROM folder_log WHERE link_id=? AND action='export' AND detail!='' ORDER BY id DESC LIMIT 1", (link_id,))
    last_sha = (db.jload(prev["detail"]) or {}).get("index_sha") if prev else None
    rep["index_sha"] = sh
    fam = [(f, _sha(f)) for f in _family(dst_root.parent, INDEX_NAME)]
    same = next((f for f, h in fam if h == sh), None)
    if same:  # 내용이 같은 안내 파일이 이미 있음
        rep["index"] = str(same)
        return
    # 앱이 마지막으로 쓴 그대로인 안내 파일만 새 내용으로 바꾼다. 사용자가 고친 것·출처를 모르는 것은 두고 새 이름
    mine = next((f for f, h in fam if last_sha and h == last_sha), None)
    target = mine or (_unique(dst_root.parent, INDEX_NAME) if (dst_root.parent / INDEX_NAME).exists() else dst_root.parent / INDEX_NAME)
    tmp = target.with_name(target.name + ".bloglab-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)  # 새 이름이거나, 앱이 마지막으로 쓴 그대로인 안내 파일만 교체
    rep["index"] = str(target)


def export_results(link_id: int, history: bool = False) -> dict:
    """작업의 최신 결과만 연결된 폴더의 ‘BLOG LAB 결과’ 안으로 복사(v0.6.1). 원본 결과는 그대로.
    history=True면 이전 저장본을 ‘BLOG LAB 결과/_검토용_이전기록’에 따로 복사(검토용 — 최신 결과와 섞지 않음).
    같은 이름·같은 내용이면 건너뛰고, 같은 이름·다른 내용이면 새 이름으로 복사(덮어쓰지·지우지 않음)."""
    from . import trial
    trial.forbid("블로그 연결 폴더에 결과 저장")  # v0.9.3 TRIAL-01: 실사용 테스트에서는 연결 폴더 읽기만
    lk = _link(link_id)
    if not lk["job_id"]:
        raise FolderError("작업과 연결된 폴더에만 결과를 저장할 수 있습니다.")
    folder = Path(lk["path"])
    if not folder.is_dir():
        raise FolderError("연결된 폴더를 찾을 수 없습니다(옮겨졌거나 OneDrive에서 내려받지 않았을 수 있음).")
    files: list[tuple[str, bytes | Path]] = latest_result_files(lk["job_id"])
    if not files:
        raise FolderError("저장할 최종 결과가 없습니다.")
    if history:
        files += _history_files(lk["job_id"])
    dst_root = folder / RESULT_SUB
    rep = {"copied": [], "skipped": [], "renamed": [], "failed": [], "dir": str(dst_root), "history": bool(history),
           "latest": {}, "older": {}}
    from .media import results_dir
    src = results_dir(lk["job_id"])
    with _lock:
        for rel, content in files:
            rp = Path(rel)
            try:
                if isinstance(content, Path) and not content.is_file():
                    raise OSError(f"원본 파일이 없습니다: {content.name}")
                _write_new(dst_root / rp.parent, rp.name, content, rep, rel)
            except OSError as e:
                rep["failed"].append(f"{rel}: {_oserr(e)}")
        try:
            _write_index(dst_root, rep, link_id, db.q1("SELECT title FROM jobs WHERE id=?", (lk["job_id"],)))
        except OSError as e:
            rep["failed"].append(f"{INDEX_NAME}: {_oserr(e)}")
    latest = {k: v.relative_to(dst_root).as_posix() for k, v in rep["latest"].items()}
    with db.tx() as c:
        c.execute("INSERT INTO folder_log(link_id, job_id, action, src, dst, files, state, message, detail, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (link_id, lk["job_id"], "export", str(src), str(dst_root), len(rep["copied"]), "failed" if rep["failed"] else "done",
                   f"복사 {len(rep['copied'])} · 같은 파일 건너뜀 {len(rep['skipped'])} · 새 이름 {len(rep['renamed'])} · 실패 {len(rep['failed'])}",
                   db.jdump({"latest": latest, "index_sha": rep.get("index_sha")}), db.now()))
    rep["latest"] = latest
    rep["older"] = {k: [p.relative_to(dst_root).as_posix() for p in v] for k, v in rep["older"].items() if v}
    return rep


def _oserr(e: OSError) -> str:
    if isinstance(e, PermissionError) or getattr(e, "winerror", None) in (5, 32, 33):
        return "파일이 잠겨 있습니다(OneDrive 동기화 중이거나 다른 프로그램이 사용 중일 수 있음). 잠시 뒤 다시 시도하세요."
    return f"{type(e).__name__}: {e.strerror or e}"


# ───────────────────────── 옮기기 계획
def _uploaded_cat_dir(uploaded: Path, category: str) -> tuple[Path, bool]:
    """게시 완료 폴더 안에서 같은 카테고리 폴더(‘001_국내여행’). 없으면 다음 번호로 만들 경로(만들기는 승인 후)."""
    cats = [c for c in uploaded.iterdir() if c.is_dir()]
    for c in cats:
        if _n(strip_no(c.name)) == _n(category):
            return c, False
    nums = [int(m.group(1)) for c in cats if (m := re.match(r"^(\d{2,4})_", c.name))]
    width = max((len(re.match(r"^(\d+)", c.name).group(1)) for c in cats if re.match(r"^\d+_", c.name)), default=3)
    return uploaded / f"{(max(nums) + 1 if nums else 1):0{width}d}_{category}", True


def _job_publish_date(job_id: int | None, assume_date: str | None) -> str | None:
    """v0.7.0(BL-07): 사용자가 작업을 게시 완료로 표시한 날짜(게시물 주소 없이 게시 완료한 작업도 옮길 수 있게).
    assume_date: 게시 완료 확인 창에서 미리 보여 줄 때(아직 저장 전)의 날짜."""
    if not job_id:
        return None
    if assume_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", assume_date[:10]):
        return assume_date[:10]
    from .blog import user_publish_date
    # v0.7.1(BUG-01): 보관함·상세와 같은 기준(blog.user_publish_date). 게시물 동기화가 자동으로 게시 완료로 바꾼 작업은 None —
    # 게시물 게시일 확인 규칙(v0.6.1)을 그대로 따른다.
    return user_publish_date(db.q1("SELECT * FROM jobs WHERE id=?", (job_id,)))


def parts_confirmed(job_id: int, assume_parts: list[int] | None = None) -> set[int]:
    """v0.7.1(BUG-02) 사용자가 ‘게시했다’고 직접 확인한 편(게시 완료 확인 창의 편별 확인). assume_parts: 저장 전 미리 보기."""
    if assume_parts is not None:
        return {int(x) for x in assume_parts}
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (job_id,))
    return {int(x) for x in ((db.jload((j or {}).get("extra")).get("parts_posted") or {}).get("parts") or [])}


def plan_item(path: str, post_ids: list[int] | None = None, assume_date: str | None = None,
              assume_parts: list[int] | None = None) -> dict:
    """업로드 예정 폴더 하나를 게시 완료 폴더로 옮기는 계획. 게시물 연결이 확실할 때만 ok=True.
    v0.7.0: 폴더가 작업에 연결되어 있고 사용자가 그 작업을 게시 완료로 표시했다면(게시일 포함) 게시물 주소 없이도
    그 게시일로 옮길 수 있다. 실제 게시물 게시일이 모두 확실하면 그 날짜가 우선.
    v0.7.1(BUG-02): 여러 편 글은 게시 완료 표시만으로 전체 편 게시를 확인한 것으로 보지 않는다 — 각 편마다 연결된 게시물이 있거나
    사용자가 그 편을 ‘게시함’으로 직접 확인해야 옮긴다(링크는 강제하지 않음). 1편 글은 게시 완료 표시가 곧 확인.
    (BUG-01) 날짜 우선순위는 보관함과 같다: 사용자가 정한 게시일 > 연결 게시물 중 가장 이른 날."""
    r = roots()
    p = Path(path)
    it = {"src": str(p), "name": p.name, "ok": False, "reasons": [], "warnings": []}
    if not r["pending"] or not r["uploaded"]:
        it["reasons"].append("업로드 예정·게시 완료 폴더를 모두 찾아야 옮길 수 있습니다.")
        return it
    if not p.is_dir() or not is_within(p, r["pending"]) or p.parent.parent != r["pending"]:
        it["reasons"].append("업로드 예정 폴더의 ‘카테고리\\글 폴더’만 옮길 수 있습니다.")
        return it
    category = strip_no(p.parent.name)
    lk = db.q1("SELECT * FROM folder_links WHERE path=?", (str(p),))
    job_pub = _job_publish_date((lk or {}).get("job_id"), assume_date)
    posts: list[dict] = []
    if post_ids:
        posts = [x for x in (db.q1("SELECT * FROM blog_posts WHERE id=?", (i,)) for i in post_ids) if x]
    elif lk and lk["job_id"]:
        posts = db.q("SELECT * FROM blog_posts WHERE job_id=? ORDER BY part", (lk["job_id"],))
    elif lk and lk["post_id"]:
        posts = db.q("SELECT * FROM blog_posts WHERE id=?", (lk["post_id"],))
    else:
        m = match_posts(p.name, p.parent.name, _posts())
        same = [x for x in m if x["same_category"]]
        if len(same) == 1 and not (same[0]["job_id"] and len(_need_parts(same[0]["job_id"])) > 1):
            posts = [db.q1("SELECT * FROM blog_posts WHERE id=?", (same[0]["id"],))]
            it["warnings"].append("폴더 이름과 게시물 제목으로 찾은 후보입니다 — 맞는지 확인하세요.")
        elif len(m) > 1:
            it["reasons"].append(f"비슷한 게시물이 {len(m)}개라 어느 글인지 정할 수 없습니다.")
        else:
            it["reasons"].append("이 폴더의 게시물을 찾지 못했습니다(아직 게시 전이거나 제목이 다름).")
        it["candidates"] = m[:5]
    job_id = (lk or {}).get("job_id") or (posts[0]["job_id"] if posts else None)
    if job_id and (posts or job_pub):
        # v0.6.1: 연결된 게시물 ‘개수’가 아니라 필요한 ‘편 번호’마다 게시물이 있는지 확인(98·99편 같은 잘못된 번호는 인정 안 함)
        from .blog import publish_coverage
        cov = publish_coverage(job_id)
        if cov["invalid"]:
            it["reasons"].append("작업에 없는 편 번호로 연결된 게시물이 있습니다: "
                                 + ", ".join(f"{x['part']}편({x['title'] or '제목 없음'})" for x in cov["invalid"][:3])
                                 + " — 작업 보관함에서 연결을 고친 뒤 다시 확인하세요.")
        ok_parts = parts_confirmed(job_id, assume_parts)
        if job_pub and len(cov["need"]) <= 1:
            ok_parts |= set(cov["need"])  # 1편 글: 게시 완료 표시가 곧 그 편의 게시 확인
        miss = [x for x in cov["missing"] if x not in ok_parts]
        if miss:
            it["reasons"].append(f"작업 {len(cov['need'])}편 중 " + ", ".join(f"{x}편" for x in miss)
                                 + " 게시가 확인되지 않았습니다(모든 편이 게시된 뒤 옮김 — 게시 완료 확인 창에서 게시한 편을 직접 확인할 수 있습니다).")
        if not cov["sure"] and not job_pub:
            it["reasons"].append("이 작업이 몇 편인지 확인할 수 없습니다(원고·질문지 편수 없음) — 직접 확인하세요.")
        posts = db.q("SELECT * FROM blog_posts WHERE job_id=? AND link_state!='merged' ORDER BY part", (job_id,))
        it["parts_need"], it["parts_missing"] = cov["need"], miss
    if posts:
        it["posts"] = [{"id": x["id"], "title": x["title"], "published_at": x["published_at"], "part": x["part"], "url": x["url"]} for x in posts]
        reliable = all(x["published_at"] and (x.get("date_source") or "") != "relative" for x in posts)
        if not job_pub and any(not x["published_at"] for x in posts):
            it["reasons"].append("게시일을 확인하지 못한 게시물이 있습니다(게시 이력 동기화 후 다시 시도).")
        elif not job_pub and any((x.get("date_source") or "") == "relative" for x in posts):
            it["reasons"].append("게시일이 ‘몇 시간 전’ 같은 상대 표시로만 확인되었습니다(전체 다시 확인 후 옮김).")
        dates = sorted(str(x["published_at"])[:10] for x in posts if x["published_at"])
        if job_pub:
            it["date"] = job_pub
            if not reliable:
                it["warnings"].append(f"게시물 게시일을 모두 확인하지 못해 게시 완료로 표시한 날짜({job_pub})로 옮깁니다.")
            elif dates and dates[0] != job_pub:
                it["warnings"].append(f"게시 완료로 표시한 날짜({job_pub})가 연결된 게시물 게시일({dates[0]})과 다릅니다 — 직접 정한 날짜로 옮깁니다.")
        else:
            it["date"] = dates[0] if dates else None
        it["job_id"] = job_id
    elif job_pub:
        it.update(posts=[], date=job_pub, job_id=lk["job_id"])
        it["warnings"].append(f"게시물 주소 없이 게시 완료로 표시한 날짜({job_pub}) 기준으로 옮깁니다.")
    elif lk and lk.get("job_id"):
        it["job_id"] = lk["job_id"]
        it["reasons"].append("연결된 작업이 아직 게시 완료로 표시되지 않았습니다(게시 완료로 표시할 때 함께 옮길 수 있습니다).")
    if p.name.startswith(".") or not any(p.iterdir()):
        it["reasons"].append("빈 폴더입니다.")
    same_up = [e for c in r["uploaded"].iterdir() if c.is_dir() for e in c.iterdir()
               if e.is_dir() and _n(core_name(e.name)) == _n(core_name(p.name))]
    if same_up:
        it["reasons"].append(f"게시 완료 폴더에 같은 이름의 폴더가 이미 있습니다({same_up[0].parent.name}\\{same_up[0].name}) — 합치지 않습니다. 직접 확인하세요.")
    busy = _busy_jobs_in(p)
    if busy:
        it["reasons"].append(busy)
    st = stats(p)
    it.update(files=st["files"], bytes=st["bytes"], cloud_only=st["cloud_only"])
    if st["unreadable"]:
        it["reasons"].append(f"읽을 수 없는 파일 {st['unreadable']}개(잠김·권한).")
    if st["cloud_only"]:
        it["warnings"].append(f"OneDrive에서 아직 내려받지 않은 파일 {st['cloud_only']}개 — 이름 바꾸기만 하므로 내려받지 않지만, 동기화가 끝난 뒤 옮기는 것이 안전합니다.")
    if it.get("date") and not it["reasons"]:
        catdir, new_cat = _uploaded_cat_dir(r["uploaded"], category)
        yymmdd = it["date"][2:4] + it["date"][5:7] + it["date"][8:10]
        name = core_name(p.name)
        dst = _unique(catdir, f"{yymmdd}_{name}") if catdir.exists() else catdir / f"{yymmdd}_{name}"
        if dst.name != f"{yymmdd}_{name}":
            it["warnings"].append(f"같은 이름이 있어 ‘{dst.name}’(으)로 옮깁니다.")
        if new_cat:
            it["warnings"].append(f"게시 완료 폴더에 ‘{category}’ 카테고리 폴더가 없어 ‘{catdir.name}’을(를) 새로 만듭니다.")
        try:
            if os.stat(p).st_dev != os.stat(r["uploaded"]).st_dev:
                it["reasons"].append("업로드 예정 폴더와 게시 완료 폴더가 다른 드라이브입니다(복사·삭제 방식은 쓰지 않음).")
        except OSError as e:
            it["reasons"].append(_oserr(e))
        it.update(dst=str(dst), new_category_dir=str(catdir) if new_cat else None)
        it["ok"] = not it["reasons"]
        if it["ok"]:  # v0.6.1: 승인 뒤 폴더 내용·게시물 연결이 바뀌었는지 옮기기 직전에 비교할 확인값
            it["sig"] = _plan_sig(p, it)
            it["files_sig"] = files_sig(p)  # v0.7.1(BUG-10): 폴더 안 파일만의 확인값(게시 상태·날짜 변화와 구분)
    return it


def files_sig(p: Path) -> str:
    """폴더 안 파일 목록(이름·크기·수정 시각)만의 확인값 — 게시 상태·게시물 연결이 바뀌어도 그대로, 파일이 바뀌면 달라짐"""
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(p):
        dns[:] = sorted(d for d in dns if not d.startswith("."))
        for fn in sorted(fns):
            fp = Path(dp) / fn
            try:
                st = fp.stat()
                meta = f"{st.st_size}:{st.st_mtime_ns}"
            except OSError:
                meta = "?"
            h.update(f"F|{fp.relative_to(p).as_posix()}|{meta}\n".encode("utf-8"))
    return h.hexdigest()[:32]


def _plan_sig(p: Path, it: dict) -> str:
    """계획 확인값: 폴더 안 파일 목록(이름·크기·수정 시각) + 게시물(id·편·게시일·주소) + 대상 위치"""
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(p):
        dns[:] = sorted(d for d in dns if not d.startswith("."))
        for fn in sorted(fns):
            fp = Path(dp) / fn
            try:
                st = fp.stat()
                meta = f"{st.st_size}:{st.st_mtime_ns}"
            except OSError:
                meta = "?"
            h.update(f"F|{fp.relative_to(p).as_posix()}|{meta}\n".encode("utf-8"))
    for x in it.get("posts") or []:
        h.update(f"P|{x['id']}|{x.get('part')}|{x.get('published_at')}|{x.get('url')}\n".encode("utf-8"))
    h.update(f"J|{it.get('job_id')}|D|{it.get('dst')}".encode("utf-8"))
    return h.hexdigest()[:32]


def _busy_jobs_in(p: Path) -> str | None:
    """AI 실행 중(또는 종료를 확인하지 못한) 작업이 이 폴더의 사진·연결을 쓰고 있으면 이유 문자열"""
    from . import claude_cli, codex_runner
    if codex_runner.guard_problem():
        return "Codex 보호 기록을 확인할 수 없어(설정 화면의 안내 참고) AI 작업이 쓰는 폴더인지 알 수 없습니다 — 옮기지 않습니다."
    try:
        from .shortform import flow as sf_flow
        sf = sf_flow.busy_reason(p)  # v0.8.0: 숏폼 제작·수정이 이 폴더의 사진·영상을 쓰는 중
    except Exception:  # noqa: BLE001
        sf = None
    if sf:
        return sf
    busy = {jid for jid, r in list(codex_runner._runs.items())
            if r.get("state") in codex_runner.ACTIVE or r.get("kill_confirmed") is False}
    busy |= {jid for jid, r in list(claude_cli._runs.items()) if r.get("state") == "running"}
    if not busy:
        return None
    hit = set()
    for jid in busy:
        lk = db.q1("SELECT id FROM folder_links WHERE job_id=? AND path=?", (jid, str(p)))
        if lk or any(is_within(Path(m["src_path"]), p)
                     for m in db.q("SELECT src_path FROM media WHERE job_id=? AND src_path!=''", (jid,))):
            hit.add(jid)
    if not hit:
        return None
    return "AI 작업(" + ", ".join(f"작업 {x}" for x in sorted(hit)) + ")이 실행 중이며 이 폴더의 사진을 씁니다 — 끝난 뒤 옮기세요."



def _need_parts(job_id: int) -> list[int]:
    from .blog import required_parts
    try:
        return required_parts(job_id)["parts"]
    except ValueError:
        return [1]


def bulk_plan() -> dict:
    """최초 일괄 정리 계획: 업로드 예정 폴더 전체를 보고 옮길 수 있는 것과 확인이 필요한 것을 나눈다(아무것도 옮기지 않음)."""
    s = scan()
    items = [plan_item(e["path"]) for e in s["pending"]]
    review = [i for i in items if not i["ok"]]
    for lf in s["loose"]:
        if lf["area"] == "pending":
            review.append({"src": lf["path"], "name": lf["name"], "ok": False, "loose": True, "bytes": lf["bytes"],
                           "reasons": ["카테고리 폴더 안에 따로 있는 파일입니다 — 어느 글 자료인지 앱이 정하지 않습니다."]
                           + ([f"게시 완료 폴더에 같은 이름의 폴더가 있습니다: {Path(lf['same_in_uploaded'][0]).name}"] if lf.get("same_in_uploaded") else []),
                           "warnings": []})
    return {"move": [i for i in items if i["ok"]], "review": review, "scanned": {"uploaded": len(s["uploaded"]), "pending": len(s["pending"]), "loose": len(s["loose"])}}


# ───────────────────────── 옮기기·되돌리기
def _log(action, src, dst, files, size, state, message, link_id=None, job_id=None, detail: dict | None = None) -> int:
    with db.tx() as c:
        return c.execute("INSERT INTO folder_log(link_id, job_id, action, src, dst, files, bytes, state, message, detail, created_at)"
                         " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (link_id, job_id, action, src, dst, files, size, state, message, db.jdump(detail or {}), db.now())).lastrowid


def _set_log(log_id: int, state: str, message: str, link_id: int | None = None) -> None:
    with db.tx() as c:
        c.execute("UPDATE folder_log SET state=?, message=?, link_id=COALESCE(?, link_id) WHERE id=?", (state, message, link_id, log_id))


def _rename_checked(src: Path, dst: Path) -> tuple[bool, str]:
    """같은 드라이브 안에서 폴더 이름 바꾸기 + 전후 파일 목록 비교. 다르면 되돌린다. (성공 여부, 메시지)"""
    before = manifest(src)
    if any(v == (-1, -1) for v in before.values()):
        return False, "읽을 수 없는 파일이 있어 옮기지 않았습니다(잠김·권한)."
    if dst.exists():
        return False, "대상 위치에 같은 이름이 생겨 옮기지 않았습니다(덮어쓰지 않음)."
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, dst)  # 같은 드라이브: 이름만 바뀜(복사·삭제 없음). 대상이 있으면 Windows는 실패한다.
    except OSError as e:
        return False, _oserr(e)
    after = manifest(dst)
    if after != before:
        try:
            os.rename(dst, src)
            return False, "옮긴 뒤 파일 목록이 달라 원래 위치로 되돌렸습니다(OneDrive 동기화 중일 수 있음)."
        except OSError as e:
            return False, f"옮긴 뒤 파일 목록이 달랐고 되돌리기에도 실패했습니다 — 파일은 {dst} 에 있습니다. ({_oserr(e)})"
    return True, f"파일 {len(after)}개 확인"


def _finish_move(src: Path, dst: Path, job_id: int | None, post_ids: list[int]) -> tuple[int, int]:
    """옮긴 뒤 기록 갱신(작업 사진 위치·폴더 연결·게시물 폴더)을 한 묶음으로. 같은 일을 두 번 해도 결과가 같다(중단 후 마무리용).
    반환 (사진 위치 갱신 수, 폴더 연결 id)"""
    with db.tx() as c:
        n = _repoint_media(src, dst, c)
        row = c.execute("SELECT id FROM folder_links WHERE path=?", (str(dst),)).fetchone()
        if row:
            lid = row[0]
        else:
            lid = c.execute("INSERT INTO folder_links(job_id, post_id, path, state, note, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                            (job_id, post_ids[0] if post_ids else None, str(dst), "published" if _is_uploaded(dst) else "pending",
                             "", db.now(), db.now())).lastrowid
        for pid in post_ids:
            c.execute("UPDATE blog_posts SET folder_path=?, updated_at=? WHERE id=?", (str(dst), db.now(), pid))
    return n, lid


def _finish_undo(src: Path, dst: Path, undo_of: int | None) -> int:
    """되돌린 뒤 기록 갱신(작업 사진 위치·폴더 연결·게시물 폴더 + 원래 옮기기 기록 ‘되돌림’)을 한 묶음으로. 두 번 해도 같다."""
    with db.tx() as c:
        n = _repoint_media(src, dst, c)
        if undo_of:
            c.execute("UPDATE folder_log SET state='undone' WHERE id=? AND action='move'", (undo_of,))
    return n


def _repoint_media(old: Path, new: Path, c=None) -> int:
    """작업 사진 원본 위치(src_path)·폴더 연결·게시물 폴더를 새 경로로 고친다(파일은 이미 옮겨짐).
    v0.6.2: c(바깥 묶음)를 받으면 그 안에서만 바꾼다 — 중간에 따로 저장(커밋)되지 않아 기록 갱신이 한꺼번에 되거나 전혀 안 된다."""
    if c is None:
        with db.tx() as c2:
            return _repoint_media(old, new, c2)
    o = str(old)
    n = 0
    for m in c.execute("SELECT id, src_path FROM media WHERE src_path!=''").fetchall():
        sp = m["src_path"]
        if os.path.normcase(sp).startswith(os.path.normcase(o + os.sep)):
            c.execute("UPDATE media SET src_path=? WHERE id=?", (str(new) + sp[len(o):], m["id"]))
            n += 1
    c.execute("UPDATE folder_links SET path=?, state=?, updated_at=? WHERE path=?",
              (str(new), "published" if _is_uploaded(new) else "pending", db.now(), o))
    c.execute("UPDATE blog_posts SET folder_path=? WHERE folder_path=?", (str(new), o))
    return n


def _is_uploaded(p: Path) -> bool:
    try:
        up = roots()["uploaded"]
        return bool(up) and is_within(p, up)
    except FolderError:
        return False


def move(items: list[dict]) -> dict:
    """승인된 항목만 옮긴다. 각 항목은 계획 시점의 src·dst를 그대로 다시 확인한다(그 사이 바뀌었으면 건너뜀).
    v0.6.2: 정리·삭제·AI 제작 시작과 동시에 하지 않는다(cleanup.exclusive)."""
    from . import trial
    trial.forbid("블로그 폴더 옮기기")  # v0.9.3 TRIAL-01
    from .cleanup import exclusive
    if not _lock.acquire(blocking=False):
        raise FolderError("다른 폴더 작업이 진행 중입니다.")
    try:
        with exclusive("폴더 옮기기"):
            return _move_all(items)
    finally:
        _lock.release()


def _where(src: Path, dst: Path) -> str:
    """v0.7.1(BUG-10) 결과 메시지는 실제 파일 위치 기준: src(원래 위치) / dst(옮길 위치) / both / none"""
    a, b = src.exists(), dst.exists()
    return "both" if a and b else ("src" if a else ("dst" if b else "none"))


def _move_all(items: list[dict]) -> dict:
    out = []
    for req in items:
        if req.get("files_sig"):  # v0.7.1(BUG-10): 사용자가 승인한 폴더 안 파일과 지금 파일이 같은지 먼저(다르면 다시 확인)
            sp = Path(req.get("src", ""))
            if sp.is_dir() and files_sig(sp) != req["files_sig"]:
                why = "승인한 뒤 폴더 안 파일이 바뀌었습니다(추가·삭제·수정) — 바뀐 내용을 확인한 뒤 다시 승인해야 옮깁니다."
                _log("move", str(sp), req.get("dst", ""), 0, 0, "skipped", why)
                out.append({"src": str(sp), "dst": req.get("dst", ""), "state": "skipped", "reason": "files_changed", "message": why,
                            "location": _where(sp, Path(req.get("dst") or sp))})
                continue
        fresh = plan_item(req.get("src", ""), req.get("post_ids"))
        if not fresh["ok"] or fresh.get("dst") != req.get("dst"):
            why = "; ".join(fresh["reasons"]) or "계획을 만든 뒤 폴더 상태가 바뀌었습니다 — 변경 예정 목록을 다시 만드세요."
            _log("move", fresh["src"], req.get("dst", ""), fresh.get("files", 0), fresh.get("bytes", 0), "skipped", why, job_id=fresh.get("job_id"))
            out.append({"src": fresh["src"], "state": "skipped", "message": why, "reason": "plan_changed",
                        "location": _where(Path(fresh["src"]), Path(req.get("dst") or fresh["src"]))})
            continue
        if not req.get("sig") or req.get("sig") != fresh.get("sig"):  # v0.6.1: 승인한 뒤 폴더 내용·게시물 연결이 바뀜
            why = "승인한 뒤 폴더 안 파일이나 게시물 연결이 바뀌었습니다 — 변경 예정 목록을 다시 만들어 확인하세요."
            _log("move", fresh["src"], req.get("dst", ""), fresh.get("files", 0), fresh.get("bytes", 0), "skipped", why, job_id=fresh.get("job_id"))
            out.append({"src": fresh["src"], "state": "skipped", "message": why, "reason": "sig_changed",
                        "location": _where(Path(fresh["src"]), Path(fresh["dst"]))})
            continue
        res = _move_one(fresh)
        res["location"] = _where(Path(res["src"]), Path(res["dst"]))  # 성공·실패 모두 실제 위치로 알린다
        out.append(res)
    return {"results": out, "done": sum(1 for x in out if x["state"] == "done"), "failed": sum(1 for x in out if x["state"] in ("failed", "needs_recovery")),
            "skipped": sum(1 for x in out if x["state"] == "skipped")}


def _move_one(fresh: dict) -> dict:
    """승인된 한 항목 옮기기(v0.6.1 기록 방식).
    1) ‘진행 중(pending)’ 기록을 먼저 남김 → 2) 같은 드라이브 이름 바꾸기 + 전후 파일 목록 비교 → 3) ‘옮김(moved)’
    → 4) 작업 사진 위치·폴더 연결·게시물 폴더 갱신(한 묶음) → 5) ‘완료(done)’.
    4)가 실패하면 폴더를 원래 위치로 되돌리고(rolled_back), 되돌리기도 실패하면 ‘복구 필요(needs_recovery)’와 실제 위치를 남긴다.
    프로그램이 도중에 꺼지면 다음 실행 때 recover_pending()이 기록을 보고 마무리하거나 상태를 알려 준다."""
    r = roots()
    src, dst = Path(fresh["src"]), Path(fresh["dst"])
    job_id = fresh.get("job_id")
    post_ids = [x["id"] for x in fresh.get("posts") or []]
    if not (r["pending"] and is_within(src, r["pending"]) and r["uploaded"] and is_within(dst, r["uploaded"])):
        msg = "설정된 블로그 관리 폴더 밖으로는 옮기지 않습니다."
        _log("move", str(src), str(dst), fresh.get("files", 0), fresh.get("bytes", 0), "skipped", msg, job_id=job_id)
        return {"src": str(src), "dst": str(dst), "state": "skipped", "message": msg}
    lg = _log("move", str(src), str(dst), fresh["files"], fresh["bytes"], "pending",
              "옮기는 중 — 끝나지 않았다면 다음 실행 때 확인합니다.", job_id=job_id,
              detail={"post_ids": post_ids, "sig": fresh.get("sig")})
    ok, msg = _rename_checked(src, dst)
    if not ok:
        state = "needs_recovery" if "되돌리기에도 실패" in msg else "failed"
        _set_log(lg, state, msg)
        return {"src": str(src), "dst": str(dst), "state": state, "message": msg, "log_id": lg}
    _set_log(lg, "moved", msg + " · 기록 갱신 중")
    try:
        n, lid = _finish_move(src, dst, job_id, post_ids)
    except Exception as e:  # noqa: BLE001 — 기록 갱신 실패: 폴더를 원래 자리로
        why = f"{type(e).__name__}: {e}"
        back_ok, back_msg = _rename_checked(dst, src)
        if back_ok:
            m = f"옮긴 뒤 기록 갱신에 실패해({why}) 폴더를 원래 위치로 되돌렸습니다. 파일은 {src} 에 그대로 있습니다."
            _set_log(lg, "rolled_back", m)
            return {"src": str(src), "dst": str(dst), "state": "failed", "message": m, "log_id": lg}
        m = (f"옮긴 뒤 기록 갱신에 실패했고({why}) 원래 위치로 되돌리지도 못했습니다({back_msg}). "
             f"파일은 지금 {dst if dst.exists() else src} 에 있습니다 — 변경 기록의 ‘복구 필요’를 확인하세요.")
        _set_log(lg, "needs_recovery", m)
        return {"src": str(src), "dst": str(dst), "state": "needs_recovery", "message": m, "log_id": lg}
    msg += f" · 작업 사진 위치 {n}개 갱신" if n else ""
    _set_log(lg, "done", msg, lid)
    return {"src": str(src), "dst": str(dst), "state": "done", "message": msg, "log_id": lg}


def recover_pending() -> list[dict]:
    """프로그램이 옮기기 도중에 꺼졌을 때(기록이 ‘진행 중’·‘옮김’으로 남음) 실제 폴더 위치를 보고 정리한다.
    - 대상 위치에만 있으면: 기록 갱신을 마저 하고 완료로(같은 일을 두 번 해도 안전)
    - 원래 위치에만 있으면: 옮기기 전에 멈춘 것 — 실패로(폴더 그대로)
    - 둘 다 있거나 둘 다 없으면: ‘복구 필요’로 남기고 실제 위치를 알려 줌(앱이 임의로 고치지 않음)"""
    from . import trial
    if trial.active():  # v0.9.3 TRIAL-01: 실사용 테스트에서는 블로그 폴더를 옮기거나 되돌리지 않음(복사 때 진행 중 기록이 없음을 확인)
        return []
    if not _lock.acquire(blocking=False):  # 옮기는 중이면 건드리지 않는다
        return []
    out = []
    try:
        for lg in db.q("SELECT * FROM folder_log WHERE action IN ('move','undo') AND state IN ('pending','moved') ORDER BY id"):
            src, dst = Path(lg["src"]), Path(lg["dst"])
            det = db.jload(lg.get("detail")) or {}
            s_ok, d_ok = src.is_dir(), dst.is_dir()
            if d_ok and not src.exists():
                try:
                    if lg["action"] == "undo":  # v0.6.2: 되돌리기 도중 종료
                        _finish_undo(src, dst, det.get("undo_of"))
                        _set_log(lg["id"], "done", f"프로그램이 되돌리는 도중 종료되어 다음 실행 때 기록 갱신을 마무리했습니다. 폴더 위치: {dst}")
                    else:
                        _n, lid = _finish_move(src, dst, lg["job_id"], [int(x) for x in det.get("post_ids") or []])
                        _set_log(lg["id"], "done", f"프로그램이 옮기는 도중 종료되어 다음 실행 때 기록 갱신을 마무리했습니다. 폴더 위치: {dst}", lid)
                    out.append({"id": lg["id"], "state": "done"})
                except Exception as e:  # noqa: BLE001
                    _set_log(lg["id"], "needs_recovery", f"중단된 옮기기를 마무리하지 못했습니다({type(e).__name__}: {e}). 폴더는 {dst} 에 있습니다.")
                    out.append({"id": lg["id"], "state": "needs_recovery"})
            elif s_ok and not dst.exists():
                _set_log(lg["id"], "failed", f"{'되돌리기' if lg['action'] == 'undo' else '옮기기'} 전에 프로그램이 종료되었습니다. "
                                             f"폴더는 원래 위치({src})에 그대로 있습니다.")
                out.append({"id": lg["id"], "state": "failed"})
            else:
                where = " / ".join(x for x in (f"원래 위치에 있음: {src}" if src.exists() else "",
                                               f"대상 위치에 있음: {dst}" if dst.exists() else "") if x) or "두 위치 모두에서 찾지 못함"
                _set_log(lg["id"], "needs_recovery", f"옮기기가 도중에 끊겼고 폴더 위치를 확정할 수 없습니다({where}). 직접 확인하세요 — 앱은 지우거나 합치지 않습니다.")
                out.append({"id": lg["id"], "state": "needs_recovery"})
    finally:
        _lock.release()
    return out


def undo(log_id: int) -> dict:
    """옮기기 되돌리기: 옮긴 폴더를 원래 위치로(원래 위치에 같은 이름이 생겼으면 되돌리지 않음).
    v0.6.2: 옮기기와 같은 보호 — 폴더 작업·정리·AI 시작과 동시에 하지 않고, 잠근 뒤 지금 상태를 다시 확인하며,
    AI 실행 중(또는 종료 미확인) 작업이 이 폴더의 사진을 쓰면 거부한다. 기록은 옮기기와 같은 pending → moved → done 방식."""
    from . import trial
    trial.forbid("블로그 폴더 옮기기 되돌리기")  # v0.9.3 TRIAL-01
    from .cleanup import exclusive
    if not _lock.acquire(blocking=False):
        raise FolderError("다른 폴더 작업이 진행 중입니다.")
    try:
        with exclusive("폴더 되돌리기"):
            return _undo_locked(log_id)
    finally:
        _lock.release()


def _undo_locked(log_id: int) -> dict:
    lg = db.q1("SELECT * FROM folder_log WHERE id=?", (log_id,))  # 잠근 뒤 다시 읽어 확인
    if not lg or lg["action"] != "move" or lg["state"] != "done":
        raise FolderError("되돌릴 수 있는 옮기기 기록이 아닙니다(이미 되돌렸거나 진행 중일 수 있음).")
    src, dst = Path(lg["dst"]), Path(lg["src"])
    r = roots()
    if not (r["uploaded"] and is_within(src, r["uploaded"]) and r["pending"] and is_within(dst, r["pending"])):
        raise FolderError("설정된 블로그 관리 폴더 밖의 기록이라 되돌리지 않습니다(블로그 폴더 설정이 바뀌었을 수 있음).")
    for u in db.q("SELECT detail FROM folder_log WHERE action='undo' AND state IN ('pending','moved','needs_recovery')"):
        if (db.jload(u["detail"]) or {}).get("undo_of") == log_id:
            raise FolderError("이 옮기기의 되돌리기 기록이 끝나지 않았습니다(진행 중 또는 복구 필요) — 변경 기록을 확인하세요.")
    if not src.is_dir():
        raise FolderError("옮긴 폴더를 찾을 수 없습니다(그 뒤에 다시 옮겼거나 이름을 바꿨을 수 있음).")
    if dst.exists():
        raise FolderError("원래 위치에 같은 이름의 폴더가 있어 되돌리지 않습니다(덮어쓰지 않음).")
    busy = _busy_jobs_in(src)
    if busy:
        raise FolderError(busy.replace("옮기세요", "되돌리세요").replace("옮기지 않습니다", "되돌리지 않습니다"))
    st = stats(src)
    if st["unreadable"]:
        raise FolderError(f"읽을 수 없는 파일 {st['unreadable']}개(잠김·권한) — 되돌리지 않았습니다.")
    ul = _log("undo", str(src), str(dst), st["files"], st["bytes"], "pending", "되돌리는 중 — 끝나지 않았다면 다음 실행 때 확인합니다.",
              lg["link_id"], lg["job_id"], detail={"undo_of": log_id})
    ok, msg = _rename_checked(src, dst)
    if not ok:
        state = "needs_recovery" if "되돌리기에도 실패" in msg else "failed"
        where = dst if dst.exists() and not src.exists() else src
        _set_log(ul, state, f"{msg} 파일 위치: {where}")
        raise FolderError(f"{msg} 파일 위치: {where}")
    _set_log(ul, "moved", msg + " · 기록 갱신 중")
    try:
        n = _finish_undo(src, dst, log_id)
    except Exception as e:  # noqa: BLE001 — 기록 갱신 실패: 폴더를 다시 게시 완료 쪽으로(파일 위치와 기록을 맞춤)
        why = f"{type(e).__name__}: {e}"
        back_ok, back_msg = _rename_checked(dst, src)
        if back_ok:
            m = f"되돌린 뒤 기록 갱신에 실패해({why}) 폴더를 다시 게시 완료 위치로 두었습니다. 파일은 {src} 에 있습니다."
            _set_log(ul, "rolled_back", m)
        else:
            m = (f"되돌린 뒤 기록 갱신에 실패했고({why}) 다시 옮기지도 못했습니다({back_msg}). "
                 f"파일은 지금 {dst if dst.exists() else src} 에 있습니다 — 변경 기록의 ‘복구 필요’를 확인하세요.")
            _set_log(ul, "needs_recovery", m)
        raise FolderError(m) from e
    msg += f" · 작업 사진 위치 {n}개 갱신" if n else ""
    _set_log(ul, "done", msg)
    return {"undone": True, "message": msg, "log_id": ul}


def history(limit: int = 200) -> list[dict]:
    try:
        recover_pending()  # 중단된 옮기기 기록이 있으면 먼저 정리(옮기는 중이면 건너뜀)
    except FolderError:
        pass
    return db.q("SELECT l.*, j.title AS job_title FROM folder_log l LEFT JOIN jobs j ON j.id=l.job_id ORDER BY l.id DESC LIMIT ?", (limit,))


def links() -> list[dict]:
    rows = db.q("SELECT f.*, j.title AS job_title, p.title AS post_title FROM folder_links f LEFT JOIN jobs j ON j.id=f.job_id"
                " LEFT JOIN blog_posts p ON p.id=f.post_id ORDER BY f.updated_at DESC")
    for r in rows:
        r["exists"] = Path(r["path"]).is_dir()
    return rows


def pending_list() -> dict:
    """v0.7.0(BL-07) 사진 단계에서 고를 업로드 예정 폴더 목록(읽기 전용 — 파일 내용을 열지 않음)"""
    try:
        r = roots()
    except FolderError as e:
        return {"enabled": False, "message": str(e), "items": []}
    if not r["pending"]:
        return {"enabled": False, "message": "업로드 예정 폴더를 찾지 못했습니다(설정에서 폴더 이름을 지정하세요).", "items": []}
    links = _link_by_path()
    items = []
    for cat in sorted(r["pending"].iterdir(), key=lambda x: x.name):
        if not cat.is_dir():
            continue
        for p in sorted(cat.iterdir(), key=lambda x: x.name):
            if p.is_dir():
                st = stats(p)
                lk = links.get(os.path.normcase(str(p)))
                items.append({"name": p.name, "path": str(p), "category": strip_no(cat.name), "files": st["files"], "bytes": st["bytes"],
                              "cloud_only": st["cloud_only"], "job_id": (lk or {}).get("job_id")})
    return {"enabled": True, "pending_dir": str(r["pending"]), "items": items}


def job_plan(job_id: int, assume_date: str | None = None, assume_parts: list[int] | None = None) -> dict:
    """v0.7.0(BL-07) 게시 완료 확인 창: 이 작업에 연결된 업로드 예정 폴더를 게시 완료 폴더로 옮길 계획(아무것도 옮기지 않음)."""
    try:
        r = roots()
    except FolderError as e:
        return {"enabled": False, "message": str(e), "items": []}
    from .blog import publish_coverage, required_parts
    rows = db.q("SELECT * FROM folder_links WHERE job_id=?", (job_id,))
    items = [plan_item(x["path"], assume_date=assume_date, assume_parts=assume_parts) for x in rows
             if r["pending"] and Path(x["path"]).is_dir() and is_within(Path(x["path"]), r["pending"])]
    try:
        parts = required_parts(job_id)["parts"]
    except ValueError:
        parts = [1]
    cov = publish_coverage(job_id)
    ok_parts = parts_confirmed(job_id, assume_parts)
    unconfirmed = [x for x in cov["missing"] if x not in ok_parts]
    return {"enabled": bool(r["pending"] and r["uploaded"]), "items": items, "parts": len(parts),
            "parts_need": parts, "parts_linked": cov["linked"], "parts_confirmed": sorted(ok_parts), "parts_unconfirmed": unconfirmed,
            "all_posted": len(parts) <= 1 or cov["complete"] or not unconfirmed,
            "moved": [x["path"] for x in rows if r["uploaded"] and is_within(Path(x["path"]), r["uploaded"])]}


OPENER = None  # 테스트에서 바꿔 끼움


def open_folder(link_id: int | None = None, path: str = "") -> dict:
    """탐색기로 폴더 열기 — 연결된 폴더 또는 블로그 관리 폴더 안만"""
    p = Path(_link(link_id)["path"]) if link_id else Path(path)
    if not link_id and not _inside_root(p):
        raise FolderError("블로그 관리 폴더 안의 폴더만 열 수 있습니다.")
    if not p.is_dir():
        raise FolderError("폴더를 찾을 수 없습니다(옮겨졌거나 이름이 바뀌었을 수 있음).")
    (OPENER or getattr(os, "startfile", None) or (lambda x: None))(str(p))
    return {"opened": str(p)}
