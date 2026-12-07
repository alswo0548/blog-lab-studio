"""임시 작업 자료 정리 · 비정상 종료 감지.

정리 대상은 data/work/<작업ID>/ (사진·영상 임시 사본, 미리보기·변환 캐시, 제작 자료 폴더) 뿐이다.
- 최종 결과 폴더(results)와 사용자가 PC에서 선택한 원본 파일(src_path)은 절대 삭제하지 않는다.
  삭제 직전에 실제 경로(링크·정션을 푼 경로)로 다시 확인하고, 하나라도 겹치면 아무것도 지우지 않는다.
- 폴더 안의 심볼릭 링크·Windows 정션은 따라 들어가지 않고 링크 자체만 지운다(가리키는 원본은 그대로).
- 삭제 중 하나라도 실패하면 성공으로 표시하지 않는다.
- ChatGPT·Claude 서버나 ChatGPT 라이브러리에 올라간 파일은 이 앱이 지울 수 없다(사용자가 직접 확인).
"""
from __future__ import annotations

import os
import stat
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import db
from .config import CATEGORIES, DATA, LEGACY_JOBS, REFERENCES, SESSION_LOCK, WORK, is_within, real, results_root
from .media import dir_size, job_dir, media_path
from .package import FOLDER, _scan_run, all_runs

STATE = {"prev_unclean": False, "started": 0.0}


class CleanupError(RuntimeError):
    pass


class CleanupBusy(CleanupError):
    """다른 정리·삭제·AI 시작을 처리하는 중(409)"""


_op_lock = threading.Lock()


@contextmanager
def exclusive(what: str = "작업"):
    """v0.4.1: 정리·삭제와 AI 제작 시작(회차 폴더 만들기)이 동시에 일어나지 않게 한다.
    삭제 대상을 검사한 뒤 지우기 전에 Codex가 시작되거나, 시작 준비 중에 폴더가 지워지는 일을 막는다(기다리지 않고 바로 거절)."""
    if not _op_lock.acquire(blocking=False):
        raise CleanupBusy(f"다른 정리·삭제 또는 AI 제작 시작을 처리하고 있어 {what}을(를) 지금 할 수 없습니다. 잠시 뒤 다시 시도하세요.")
    try:
        yield
    finally:
        _op_lock.release()


def startup() -> None:
    """실행 시작: 지난 실행의 정상 종료 여부 확인, 업로드 중 끊긴 조각 파일 삭제."""
    DATA.mkdir(parents=True, exist_ok=True)
    STATE["prev_unclean"] = SESSION_LOCK.exists()
    STATE["started"] = time.time()
    SESSION_LOCK.write_text(str(os.getpid()), encoding="utf-8")
    if WORK.exists():
        for tmp in WORK.glob("*/tmp"):
            try:
                safe_delete(tmp, [])  # 업로드·압축 해제 중 끊긴 조각(완성 파일 아님)
            except (CleanupError, ValueError):
                pass


def shutdown() -> None:
    SESSION_LOCK.unlink(missing_ok=True)


def _is_link(p: str | Path) -> bool:
    p = str(p)
    return os.path.islink(p) or (hasattr(os.path, "isjunction") and os.path.isjunction(p))


def protected_paths(job_id: int | None = None) -> list[Path]:
    """어떤 경우에도 지우면 안 되는 위치: 결과 폴더, references, categories, PC 원본 사진(모든 작업 — v0.4.1부터
    다른 작업이 이 작업 폴더 안의 파일을 원본으로 등록한 경우도 겹치면 지우지 않는다), Codex 실행 중·종료 미확인 회차"""
    out = [REFERENCES, CATEGORIES]
    try:
        out.append(results_root())
    except ValueError:
        pass  # 결과 폴더 설정이 잘못됐으면 아래 safe_delete가 거부한다(plan/run에서 먼저 막음)
    rows = db.q("SELECT src_path FROM media WHERE src_path!=''")
    out += [Path(r["src_path"]) for r in rows]
    from .codex_runner import running_dirs
    out += [Path(d) for d in running_dirs()]  # Codex 실행 중인 회차 폴더는 지우지 않는다
    return out


def safe_delete(target: Path, protect: list[Path]) -> dict:
    """임시 폴더 안의 대상만 지운다. 링크는 따라가지 않는다. 실패가 하나라도 있으면 CleanupError."""
    target = Path(os.path.abspath(target))
    if not target.exists() and not _is_link(target):
        return {"removed": 0}
    if _is_link(target):
        raise CleanupError("정리 대상 폴더 자체가 링크(정션)입니다. 안전을 위해 지우지 않습니다.")
    if not is_within(target, WORK) or real(target) == real(WORK):
        raise CleanupError("정리 대상이 임시 작업 폴더(data\\work) 안에 있지 않습니다.")
    for p in protect:
        if not p:
            continue
        if is_within(p, target) or is_within(target, p):
            raise CleanupError(f"보호 대상과 겹쳐 지우지 않았습니다: {p}")
    existed = [p for p in protect if p and Path(p).exists()]
    errors: list[str] = []
    removed = 0

    def rm(path: str) -> None:
        nonlocal removed
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError as e:
            errors.append(f"{path}: {e.strerror}")
            return
        for e in entries:
            try:
                if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                    try:
                        os.rmdir(e.path)   # 폴더 링크·정션: 링크만 제거
                    except OSError:
                        os.unlink(e.path)  # 파일 링크
                elif e.is_dir(follow_symlinks=False):
                    rm(e.path)
                    os.rmdir(e.path)
                else:
                    try:
                        os.unlink(e.path)
                    except PermissionError:
                        os.chmod(e.path, stat.S_IWRITE)  # 읽기 전용 파일
                        os.unlink(e.path)
                    removed += 1
            except OSError as ex:
                errors.append(f"{e.name}: {ex.strerror or ex}")

    rm(str(target))
    try:
        os.rmdir(target)
    except OSError as ex:
        errors.append(f"{target.name}: {ex.strerror or ex}")
    lost = [str(p) for p in existed if not Path(p).exists()]
    if lost:
        errors.append("보호 대상이 사라졌습니다: " + ", ".join(lost))
    if errors or target.exists():
        raise CleanupError("일부를 지우지 못했습니다(파일이 열려 있을 수 있음): " + "; ".join(errors[:5]))
    return {"removed": removed}


def _image_digest(job_id: int) -> str | None:
    """v0.6.1: 결과 이미지의 실제 상태(기록 id·편·이름·파일 경로·크기·수정 시각) 요약.
    부분 수정 승인·되돌리기는 기록 id를 그대로 두고 파일 경로만 바꾸므로 개수·최대 id만으로는 바뀐 것을 알 수 없다."""
    import hashlib
    rows = db.q("SELECT id, part, name, path FROM result_files WHERE job_id=? ORDER BY id", (job_id,))
    if not rows:
        return None
    h = hashlib.sha256()
    for r in rows:
        try:
            st = os.stat(r["path"])
            meta = f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            meta = "missing"
        h.update(f"{r['id']}|{r['part']}|{r['name']}|{os.path.normcase(r['path'])}|{meta}\n".encode("utf-8"))
    return h.hexdigest()[:32]


def sig_equal(saved: dict | None, cur: dict) -> bool:
    """저장했을 때의 상태와 지금 상태 비교. 이전 버전(v0.6.0 이하)이 남긴 기록에는 이미지 요약(images_v)이 없으므로
    그 기록끼리는 예전 방식으로 비교한다(업데이트만으로 ‘저장 필요’가 되지 않게). 이후 저장부터 새 방식."""
    if not saved:
        return False
    if "images_v" not in saved:
        return saved == {k: v for k, v in cur.items() if k != "images_v"}
    return saved == cur


def save_signature(job_id: int) -> dict:
    """현재 최종본 상태 {편: [원고 버전, 썸네일 기록 id], images: [개수, 최대 id], images_v: 이미지 내용 요약}
    — 저장 이후 바뀌었는지 비교용"""
    sig = {}
    for r in db.q("SELECT part, MAX(version) v FROM drafts WHERE job_id=? GROUP BY part", (job_id,)):
        sig[str(r["part"])] = [r["v"], None]
    for t in db.q("SELECT part, MAX(id) i FROM thumbnails WHERE job_id=? GROUP BY part", (job_id,)):
        sig.setdefault(str(t["part"]), [None, None])[1] = t["i"]
    rf = db.q1("SELECT COUNT(*) n, COALESCE(MAX(id),0) m FROM result_files WHERE job_id=?", (job_id,))
    if rf and rf["n"]:
        sig["images"] = [rf["n"], rf["m"]]
        sig["images_v"] = _image_digest(job_id)
    return sig


LEGACY_CHANGED = "이전기록-이후이미지변경"  # v0.6.2: 이전 저장 기록 뒤 이미지 수정 반영·되돌리기가 있었다는 표시
_same_cache: dict = {}


def _same_content(a: Path, b: Path) -> bool:
    """두 파일 내용이 같은지(같은 파일·하드 링크면 바로 True, 크기가 다르면 바로 False, 그 외 SHA-256 — 결과는 크기·수정 시각으로 캐시)"""
    import hashlib
    try:
        sa, sb = a.stat(), b.stat()
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    try:
        if os.path.samefile(a, b):
            return True
    except OSError:
        return False
    key = (os.path.normcase(str(a)), sa.st_size, sa.st_mtime_ns, os.path.normcase(str(b)), sb.st_mtime_ns)
    if key not in _same_cache:
        def sha(p: Path) -> str:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for blk in iter(lambda: f.read(1 << 20), b""):
                    h.update(blk)
            return h.hexdigest()
        try:
            _same_cache[key] = sha(a) == sha(b)
        except OSError:
            return False
        if len(_same_cache) > 2000:
            _same_cache.clear()
    return _same_cache.get(key, False)


def _legacy_images_saved(job_id: int, extra: dict) -> bool:
    """v0.6.2: 이전 버전(v0.6.0 이하) 저장 기록에는 이미지 요약이 없다. 저장한 폴더의 이미지 사본과 지금 결과 이미지를
    직접 비교해 모두 같을 때만 ‘저장됨’. 저장 폴더가 없거나(ZIP 내려받기 기록 포함) 사본을 찾을 수 없으면 확인할 수 없으므로
    안전하게 ‘저장 필요’(False). 사용자 데이터는 바꾸지 않는다(읽기만)."""
    rows = db.q("SELECT id, part, name, path FROM result_files WHERE job_id=?", (job_id,))
    if not rows:
        return True
    sd = extra.get("saved_dir")
    if not sd or not Path(sd).is_dir():
        return False
    stamp, base = Path(sd).name, Path(sd).parent.parent  # results/<작업>/<N편>/저장_시각
    try:
        dirs = [d / stamp for d in base.iterdir() if d.is_dir() and (d / stamp).is_dir()]
    except OSError:
        return False
    from .media import safe_name
    for r in rows:
        copies = [d / "이미지" / safe_name(r["name"]) for d in dirs]
        copies = [c for c in copies if c.is_file()]
        if not copies or not any(_same_content(Path(r["path"]), c) for c in copies):
            return False
    return True


def mark_images_changed(job_id: int) -> None:
    """이미지 수정 반영·되돌리기 직후 호출: 저장 기록이 이전 버전 형식(이미지 요약 없음)이면 ‘이후 이미지 변경’ 표시를 붙여
    다음 저장 전까지 ‘저장 필요’가 되게 한다. 새 형식 기록은 이미지 요약으로 이미 바뀜을 알 수 있으므로 그대로 둔다."""
    with db.tx() as c:
        r = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not r:
            return
        extra = db.jload(r[0])
        saved = extra.get("saved_sig")
        if saved and "images_v" not in saved:
            saved["images_v"] = LEGACY_CHANGED
            extra["saved_sig"] = saved
            c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), job_id))


def saved_state(job: dict) -> dict:
    extra = db.jload(job["extra"])
    cur = save_signature(job["id"])
    saved = extra.get("saved_sig")
    same = sig_equal(saved, cur)
    legacy = bool(saved) and "images_v" not in saved
    if same and legacy and cur.get("images"):  # v0.6.2: 이전 기록은 저장한 이미지 사본과 직접 비교(확인 못 하면 저장 필요)
        same = _legacy_images_saved(job["id"], extra)
    return {"saved": bool(saved) and same, "ever": bool(extra.get("exported_at")),
            "changed": bool(saved) and not same, "exported_at": extra.get("exported_at"),
            "legacy": legacy}


def pending_results(job: dict) -> list[dict]:
    st = db.jload(job["gen_state"])
    out = []
    for r in all_runs(job["id"]):
        out += [{"run": r, "name": f["name"]} for f in _scan_run(job, r, st)
                if not f["imported"] and f["kind"] in ("manuscript", "thumbnail", "image")]
    return out


def plan(job_id: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    d = job_dir(job_id)
    wf = d / FOLDER
    items = []
    seen: set = set()  # 하드 링크 중복 계산 방지

    from .codex_runner import running_dirs
    from .storage import usage
    busy = [Path(x) for x in running_dirs()]

    def add(key, label, path):
        b, n = dir_size(path, seen)
        if n:
            u = usage(path)  # 하드 링크가 폴더 밖에도 있으면(PC 원본·결과 파일) 지워도 공간이 늘지 않음
            lock = next((str(x) for x in busy if is_within(x, path) or is_within(path, x)), None)
            items.append({"key": key, "label": label, "path": str(path), "bytes": b, "files": n,
                          "freeable": u["freeable"], "linked": u["linked"],
                          "protected": "Codex 실행 중(또는 종료 미확인) 회차 폴더가 들어 있어 정리할 수 없습니다." if lock else None})

    add("media", "끌어다 놓기·ZIP으로 받은 사진·영상 임시 사본", d / "media")
    add("cache", "미리보기·AI용 사본 캐시", d / "cache")
    add("runs", f"제작 자료 회차 {len(all_runs(job_id))}개(자료·사진 링크·AI 결과 원본)", wf)
    known = {d / "media", d / "cache", wf}
    rest = 0
    if d.exists():
        for f in d.rglob("*"):
            if f.is_file() and not any(k == f or k in f.parents for k in known):
                rest += f.stat().st_size
    if rest:
        items.append({"key": "other", "label": "기타 임시 파일(전체 정리 때만)", "path": str(d), "bytes": rest, "files": 0,
                      "freeable": rest, "linked": 0, "protected": None})
    warnings, blockers = [], []
    pend = pending_results(j)
    if pend:
        warnings.append("아직 가져오지 않은 AI 결과가 있습니다: " + ", ".join(f"{p['run']}/{p['name']}" for p in pend[:6])
                        + (" …" if len(pend) > 6 else ""))
    try:  # v0.6.5: 고르지 않은 썸네일 후보는 회차 폴더를 정리하면 앱에서 사라진다 — 알리기만(차단 아님)
        from .codex_images import pending_count
        nc = pending_count(job_id)
    except Exception:  # noqa: BLE001 — 후보 확인 실패가 정리 계획을 막지 않음
        nc = 0
    if nc:
        warnings.append(f"아직 고르지 않은 썸네일 후보 {nc}장이 있습니다(결과·검수 → 썸네일). "
                        "제작 자료 회차를 정리하면 후보 파일이 지워지거나 앱에서 더 이상 보이지 않습니다.")
    ss = saved_state(j)
    if not ss["saved"]:
        warnings.append("저장 이후 원고·썸네일·이미지가 바뀌었거나(이전 버전 저장 기록은 확인할 수 없으면 포함) 최신본이 저장되지 않았습니다. "
                        "최신 버전을 다시 저장하세요." if ss["changed"]
                        else "아직 최종 결과를 저장(ZIP 또는 결과 파일 저장)하지 않았습니다.")
    try:
        rd = results_root() / j["uid"]
        rb, rn = dir_size(rd)
    except ValueError as e:
        blockers.append(f"결과 폴더 설정이 잘못되어 정리할 수 없습니다: {e}")
        rd, rb, rn = None, 0, 0
    pc = db.q1("SELECT COUNT(*) n FROM media WHERE job_id=? AND src_path!=''", (job_id,))["n"]
    extra = db.jload(j["extra"])
    return {"job_id": job_id, "uid": j["uid"], "dir": str(d), "items": items, "total": sum(i["bytes"] for i in items),
            "freeable": sum(i["freeable"] for i in items),
            "warnings": warnings, "blockers": blockers, "results_saved": ss["saved"], "saved_state": ss,
            "pending_results": pend, "has_runs": bool(all_runs(job_id)),
            "kept": {"results_dir": str(rd) if rd else None, "results_bytes": rb, "results_files": rn, "pc_originals": pc,
                     "db": "질문지 답변·원고 버전·썸네일 기록(텍스트)"},
            "cleaned_at": extra.get("cleaned_at")}


def run(job_id: int, keys: list[str] | None = None) -> dict:
    """keys가 없으면 작업 임시 폴더 전체, 있으면 고른 항목(media·cache·runs)만 지운다.
    freed = 하드 링크를 뺀 예상치, measured = 실제 디스크 남은 공간 변화(다른 프로그램 영향으로 다를 수 있음)."""
    from .storage import free_bytes
    p = plan(job_id)
    if p["blockers"]:
        raise CleanupError(" / ".join(p["blockers"]))
    d = job_dir(job_id)
    allk = {i["key"] for i in p["items"]}
    sel = [i for i in p["items"] if keys is None or i["key"] in keys]
    if keys is not None:
        bad = set(keys) - {"media", "cache", "runs"}
        if bad:
            raise CleanupError("선택 정리는 사진·영상 임시 사본, 캐시, 제작 자료 회차만 고를 수 있습니다.")
    locked = [i for i in sel if i.get("protected")]
    if locked:
        raise CleanupError(locked[0]["protected"])
    before = free_bytes(WORK)
    protect = protected_paths(job_id)
    whole = keys is None or set(keys) >= allk
    if whole:
        safe_delete(d, protect)  # 실패하면 예외 → 정리 완료로 기록하지 않음
    else:
        for i in sel:
            safe_delete(Path(i["path"]), protect)
    after = free_bytes(WORK)
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (job_id,))
    extra = db.jload(j["extra"])
    if whole:
        extra["cleaned_at"] = db.now()
    extra.setdefault("cleanup_log", []).append({"at": db.now(), "keys": sorted(i["key"] for i in sel),
                                                "freed": sum(i["freeable"] for i in sel)})
    extra["cleanup_log"] = extra["cleanup_log"][-20:]
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(extra), db.now(), job_id))
    measured = (after - before) if before is not None and after is not None else None
    return {"freed": sum(i["freeable"] for i in sel), "listed": sum(i["bytes"] for i in sel),
            "measured": measured if measured is None or measured >= 0 else 0, "whole": whole,
            "removed": [i["key"] for i in sel], "kept": p["kept"]}


def summary() -> dict:
    jobs = db.q("SELECT id, uid, title, status, category_id, updated_at, extra FROM jobs ORDER BY updated_at DESC")
    rows = []
    uids = set()
    for j in jobs:
        uids.add(j["uid"])
        b, n = dir_size(WORK / j["uid"])
        if n:
            rows.append({"id": j["id"], "title": j["title"], "status": j["status"], "category_id": j["category_id"],
                         "updated_at": j["updated_at"], "bytes": b, "files": n})
    orphans = []
    if WORK.exists():
        for d in WORK.iterdir():
            if d.is_dir() and d.name not in uids:
                b, n = dir_size(d)
                orphans.append({"name": d.name, "bytes": b, "files": n, "label": "GIF 변환기에 올린 영상 사본" if d.name == "gif_tool" else ""})
    legacy = None
    if LEGACY_JOBS.exists():
        b, n = dir_size(LEGACY_JOBS)
        if n:
            legacy = {"path": str(LEGACY_JOBS), "bytes": b, "files": n}
    return {"jobs": rows, "total": sum(r["bytes"] for r in rows) + sum(o["bytes"] for o in orphans),
            "orphans": orphans, "legacy": legacy, "prev_unclean": STATE["prev_unclean"]}


def remove_orphan(name: str) -> dict:
    with exclusive("남은 폴더 삭제"):
        from .codex_runner import check_guard
        check_guard()
        if db.q1("SELECT id FROM jobs WHERE uid=?", (name,)):
            raise ValueError("작업 목록에 있는 폴더입니다. 작업 화면에서 정리하세요.")
        d = WORK / name
        if d.parent != WORK or name in ("", ".", ".."):
            raise ValueError("잘못된 폴더입니다.")
        b, _ = dir_size(d)
        safe_delete(d, protected_paths())
    return {"freed": b}


def delete_temp_copy(m: dict) -> None:
    """작업에서 뺀 사진의 임시 사본 1개 삭제(PC 원본은 대상 아님)"""
    if m.get("src_path"):
        return
    p = media_path(m)
    if p.exists() and not _is_link(p) and is_within(p, WORK):
        p.unlink()
