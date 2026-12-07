"""Codex 자동 제작 흐름: 회차 준비 → 실행 → 결과 검증 → 자동 가져오기 → 기록.

- 프로세스 종료만으로 성공 처리하지 않는다: 종료 코드 0 + turn.completed + 필수 결과물(형식·회차 표식·정상 열림) 확인.
- 본문은 있고 썸네일이 없으면 ‘부분 완료’(이미 만든 결과는 가져오고 보존, 대체 썸네일은 만들지 않음).
- 실행 전후로 회차 입력 자료(자료·사진·수정자료), 같은 작업의 다른 회차, 최종 결과 폴더의 파일 상태를 비교해
  바뀐 것이 있으면 가져오지 않고 알린다(작업 폴더 밖 쓰기·자료 변조 감지).
- 실패·취소된 실행의 결과물은 자동으로 가져오지 않는다(남겨 두고 수동 가져오기 가능).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import HTTPException
from PIL import Image

from . import codex_runner, db, package
from .config import load_settings, results_root, save_settings

IMG_OK = {".png", ".jpg", ".jpeg"}


def _snap(paths: list[Path], skip: set[Path]) -> dict:
    out = {}
    for base in paths:
        if not base.exists():
            continue
        for f in base.rglob("*"):
            if any(s == f or s in f.parents for s in skip):
                continue
            try:
                if f.is_file() or f.is_symlink():
                    st = f.lstat()
                    out[str(f)] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
    return out


def _guard_targets(job: dict, run: str) -> tuple[list[Path], set[Path]]:
    rd = package.run_dir(job["id"], run)
    others = [p for p in (package.folder(job["id"]) / package.RUNS).glob("*") if p.is_dir() and p.name != run]
    try:
        res = [results_root() / job["uid"]]
    except ValueError:
        res = []
    return [rd, *others, *res], {rd / "결과", rd / "_codex"}


def _attachments(job: dict, run: str, kind: str, scope: str | None) -> list[str]:
    if not load_settings().get("codex_attach_images", True):
        return []
    rd = package.run_dir(job["id"], run)
    out: list[Path] = []
    if kind == "initial" or scope in ("thumbnail", "both"):
        out += [rd / "자료" / n for n in ("썸네일_예시.png", "썸네일_레이아웃.png")]
    if kind == "revision" and scope in ("thumbnail", "both"):
        out += sorted((rd / "수정자료").glob("현재썸네일_*"))
    if kind == "revise":  # v0.6.0 내부 수정 요청: 현재 썸네일·이미지와 참고 이미지(썸네일 대상이면 확정 예시도)
        req = rd / "수정자료"
        if list(req.glob("현재썸네일_*")) or "썸네일_" in (rd / package.START_FILE).read_text(encoding="utf-8", errors="replace"):
            out += [rd / "자료" / n for n in ("썸네일_예시.png", "썸네일_레이아웃.png")]
        out += sorted(req.glob("현재썸네일_*")) + sorted(req.glob("현재이미지_*")) + sorted(req.glob("참고_*"))
    if kind == "initial":  # 썸네일 후보 사진 일부(나머지 사진은 작업 폴더에서 직접 열람)
        for m in db.q("SELECT original_name FROM media WHERE job_id=? AND excluded=0 AND thumb_candidate=1 AND kind='image' ORDER BY (thumb_slot!='') DESC, sort, id",
                      (job["id"],))[:8]:
            out.append(rd / "사진" / package.safe_name(m["original_name"]))
    return [str(p) for p in out if p.is_file() and p.suffix.lower() in IMG_OK]


_starting = threading.Lock()  # ‘콘텐츠 생성 시작’ 중복 클릭: 자료 준비 중에도 두 번째 요청은 바로 거절


def start(job: dict, body: dict) -> dict:
    if not _starting.acquire(blocking=False):
        raise HTTPException(409, "이미 Codex 작업 시작을 처리하고 있습니다(중복 실행 방지).")
    try:
        from .cleanup import CleanupError, exclusive
        try:
            with exclusive("Codex 시작"):  # 정리·삭제와 겹치지 않게(시작 준비 중 폴더 삭제 방지)
                return _start(job, body)
        except CleanupError as e:
            raise HTTPException(409, str(e)) from e
    finally:
        _starting.release()


def _start(job: dict, body: dict) -> dict:
    st_all = codex_runner.status(refresh=True)
    if not st_all["installed"]:
        raise HTTPException(400, st_all["auth"]["detail"] or "Codex CLI가 설치되어 있지 않습니다.")
    if not st_all["auth"]["ok"]:
        raise HTTPException(400, st_all["auth"]["detail"])
    if not st_all["ready"]:
        raise HTTPException(400, "Codex 설정에 API 키 로그인 강제·다른 공급자 설정이 있어 시작하지 않습니다: " + ", ".join(st_all["config_risks"]))
    codex_runner.check_guard()  # v0.4.2: 보호 기록을 믿을 수 없으면 원인·복구 방법 안내 후 시작하지 않음
    if codex_runner.is_running():
        raise HTTPException(409, "다른 Codex 작업이 실행 중입니다. 끝나거나 취소한 뒤 시작하세요.")
    try:
        model, effort = codex_runner.validate_choice(body.get("model"), body.get("effort"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    which = body.get("which", "new")
    before = db.q1("SELECT status, mode, gen_state FROM jobs WHERE id=?", (job["id"],))  # 시작 실패 시 되돌릴 DB 상태
    gs = db.jload(job["gen_state"])
    planned_kind = gs.get("kind", "initial") if which == "current" else "initial"
    wk = None
    if job.get("category_id") == "ai_info" and planned_kind == "initial":
        # v0.9.1 FIX-04: 주간 AI 뉴스 새 제작은 실행 직전에 주차·실행 ID·작업·상태를 다시 확인하고 ‘제작 중’으로(부분 수정은 해당 없음)
        from .production import weekly
        try:
            wk = weekly.begin(job)
        except weekly.WeeklyBusy as e:
            raise HTTPException(409, str(e)) from e
    try:
        out = _start_run(job, model, effort, st_all, which, before, gs)
    except BaseException:
        if wk:  # 프로세스를 시작하지 못함 → ‘만들어 둠’으로 되돌려 같은 작업으로 다시 시작 가능
            from .production import weekly
            weekly.unbegin(wk["week_id"], wk["run_id"])
        raise
    if wk:
        _weekly_heartbeat(job["id"], wk)
    return out


def _weekly_heartbeat(job_id: int, wk: dict) -> None:
    """v0.9.1 FIX-04: 주간 뉴스 실행 중 lease 갱신 — Codex 가 실제로 실행 중인 동안만. 끝나거나 실행 ID 가 맞지 않으면 멈춘다."""
    from .production import weekly

    def loop():
        while True:
            time.sleep(weekly.HEARTBEAT_SEC)
            if not codex_runner.is_running(job_id) or not weekly.heartbeat(wk["week_id"], wk["run_id"]):
                return
    threading.Thread(target=loop, daemon=True, name=f"weekly-heartbeat-{job_id}").start()


def _start_run(job: dict, model, effort, st_all, which: str, before: dict, gs: dict) -> dict:
    if which == "current":
        if gs.get("mode") != "codex" or not gs.get("run") or gs.get("state") not in ("waiting", None) \
                or not (package.run_dir(job["id"], gs["run"]) / package.START_FILE).exists():
            raise HTTPException(400, "Codex로 실행할 준비된 회차가 없습니다. 먼저 ‘콘텐츠 생성’ 또는 Codex 수정 요청을 만드세요.")
        run, kind, scope = gs["run"], gs.get("kind", "initial"), gs.get("scope")
    else:
        info = package.build_package(job, "codex")
        if job["status"] == "draft":
            with db.tx() as c:
                c.execute("UPDATE jobs SET status='packaged' WHERE id=?", (job["id"],))
        run, kind, scope = info["run"], "initial", None
    m = (info.get("music") or {}) if which != "current" else {}
    new_uses = [x["use_id"] for x in (m.get("assigned") or []) + (m.get("questionnaire") or []) if x.get("use_id")]
    try:
        return _launch(job, run, kind, scope, model, effort, st_all)
    except BaseException:
        # v0.4.1: 프로세스를 시작하지 못하면 DB 실행 상태·이번에 만든 회차·이번에 예약한 곡을 시작 전으로 되돌린다
        _undo_start(job["id"], before, run if which != "current" else None, new_uses)
        raise


def _undo_start(job_id: int, before: dict, new_run: str | None, use_ids: list[int]) -> None:
    from . import music
    try:
        music.release_uses(use_ids)
    except Exception:  # noqa: BLE001
        pass
    with db.tx() as c:
        c.execute("UPDATE jobs SET status=?, mode=?, gen_state=?, updated_at=? WHERE id=?",
                  (before["status"], before["mode"], before["gen_state"], db.now(), job_id))
    if new_run and not codex_runner.is_running(job_id):
        try:
            from .cleanup import protected_paths, safe_delete
            safe_delete(package.run_dir(job_id, new_run), protected_paths(job_id))
        except Exception:  # noqa: BLE001 — 지우지 못한 임시 회차 폴더는 ‘제작 공간 관리’에서 정리
            pass


def _launch(job: dict, run: str, kind: str, scope, model, effort, st_all) -> dict:
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
    rd = package.run_dir(job["id"], run)
    # 마지막 선택 기억(처음 제작 / 부분 수정 따로)
    save_settings({"codex_model": model or "", ("codex_revision_effort" if kind in ("revision", "revise") else "codex_effort"): effort or ""})
    s = load_settings()
    targets, skip = _guard_targets(job, run)
    snapshot = _snap(targets, skip)
    opts = {"model": model, "effort": effort, "search": bool(s.get("codex_search", True)) and scope != "thumbnail",
            "images": _attachments(job, run, kind, scope),
            "windows_sandbox": st_all.get("windows_sandbox"), "kind": kind}
    gs = db.jload(job["gen_state"])
    gs["state"] = "running"
    gs["codex"] = {"state": "running", "started": time.time(), "model": model, "effort": effort}
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=?, updated_at=? WHERE id=?", (db.jdump(gs), db.now(), job["id"]))
    prompt = package.codex_prompt(run, kind, scope)

    cli_version = st_all.get("version")

    def finish(rec: dict) -> None:
        try:
            _finish(job["id"], run, kind, scope, rec, snapshot, targets, skip)
        finally:
            try:  # v0.6.4: 이 버전으로 끝까지 실행됐는지 기록(업데이트 후 첫 실행 확인용) — 기록 실패는 무시
                from . import codex_compat
                codex_compat.record_run(cli_version, rec)
            except Exception:  # noqa: BLE001
                pass

    rid = gs.get("revision_id") if kind == "revise" else None
    if rid:
        from . import revise
        revise.set_state(rid, "running", "Codex 실행 중")
    try:
        return codex_runner.start(job["id"], run, rd, prompt, opts, finish)
    except RuntimeError as e:
        if rid:
            revise.set_state(rid, "waiting", "")
        raise HTTPException(409, str(e)) from e
    except BaseException:
        if rid:
            revise.set_state(rid, "waiting", "")
        raise


def _valid_image(p: Path) -> bool:
    try:
        if p.is_symlink() or p.stat().st_size == 0:
            return False
        with Image.open(p) as im:
            im.verify()
        return True
    except Exception:  # noqa: BLE001
        return False


def _media_ok(path: Path) -> bool:
    """등록 사진·영상: 실제 파일이 있고 비어 있지 않음(일반 이미지 형식이면 열리는지까지)"""
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
    except OSError:
        return False
    return _valid_image(path) if path.suffix.lower() in package.IMG_EXT else True


def _check_refs(job_id: int, posts: list[dict], items: list[dict], imported: list[str]) -> tuple[list[str], list[str]]:
    """본문 [사진:/GIF:/영상: 이름] 참조 검사 → (쓸 수 없는 자료, 다른 편 이미지를 참조한 경우)
    인정하는 것: ① 등록 사진·영상 중 실제 파일이 있는 것 ② 이번 실행에서 실제로 가져오기에 성공한 결과 이미지
    ③ 이전에 가져와 최종 결과 폴더에 실제로 있고 열리는 이미지.
    결과 폴더에만 있고 손상·범위 밖·가져오기 실패인 파일, 등록만 되어 있고 파일이 없는 사진은 인정하지 않는다."""
    from . import media as media_mod, media_use
    # v1.0.2(FIX-02): 블로그 사용 금지 자료(쇼츠 전용·사용 금지·용도 확인 전)를 본문이 참조하면 ‘쓸 수 없는 자료’
    ok_media = {m["original_name"] for m in media_use.filter_rows(job_id, db.q("SELECT * FROM media WHERE job_id=?", (job_id,)), "blog")
                if _media_ok(media_mod.media_path(dict(m)))}
    ok_prev = {r["name"] for r in db.q("SELECT name, path FROM result_files WHERE job_id=?", (job_id,))
               if _valid_image(Path(r["path"]))}
    got = set(imported)
    now: dict[str, int | None] = {}  # 이번에 가져온 이미지 이름 → 파일 이름에 적힌 편 번호(없으면 None)
    for it in items:
        if it["action"] in ("thumbnail", "image") and it["name"] in got:
            pm = package.PART_RE.search(Path(it["name"]).stem)
            now[Path(it["name"]).name] = int(pm.group(1)) if pm else None
    lost, wrong = [], []
    for p in posts:
        for ref in package.referenced_media(p["manuscript"]):
            name = Path(ref).name
            if name in now:
                if now[name] is not None and now[name] != p["part"]:
                    wrong.append(f"{p['part']}편→{name}")
            elif ref not in ok_media and name not in ok_media and name not in ok_prev:
                lost.append(name)
    return sorted(set(lost)), sorted(set(wrong))


def _finish(job_id: int, run: str, kind: str, scope: str | None, rec: dict, snapshot: dict, targets, skip, recheck: bool = False) -> None:
    """recheck=True(v0.9.4 ‘결과 다시 검수해 가져오기’): Codex 를 다시 실행하지 않고 끝난 회차의 결과 폴더만 다시 검수·가져온다.
    이때는 추천곡 예약·주간 뉴스 기록·숏폼 이어 제작을 건드리지 않는다(새 실행이 아니므로 — 사용량 0)."""
    from .main import import_items  # 순환 참조 방지(수동 가져오기와 같은 검사 사용)
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        rec.update(state="failed", message="작업이 삭제되었습니다.")
        return
    after = _snap(targets, skip)
    changed = sorted({k for k in set(snapshot) | set(after) if snapshot.get(k) != after.get(k)})
    production = None
    if rec.get("kill_confirmed") is not False and not changed and db.jload(job["gen_state"]).get("run") == run:
        try:  # v0.9.0 제작 기준 작업: 프로세스 종료 확인 뒤 결과/content_N편.json → 검수 → result.md(실행 중 확인은 건너뜀)
            from .production import flow as pflow
            production = pflow.materialize(job, run, force=True)
        except Exception as e:  # noqa: BLE001
            production = {"state": "error", "message": f"구조화 원고 변환 중 오류({e.__class__.__name__})"}
    files = package.scan_results(job)["files"] if db.jload(job["gen_state"]).get("run") == run else []
    found = [f["name"] for f in files]
    summary = {"found": found, "imported": [], "skipped": [], "missing": [], "protect_changed": [Path(x).name for x in changed[:10]]}
    if rec.get("kill_confirmed") is False:  # 프로세스 종료를 확인하지 못함 → 결과 파일이 아직 바뀔 수 있으므로 가져오지 않음
        if rec["state"] not in ("failed", "cancelled"):
            rec["state"] = "failed"
        rec["message"] = ((rec.get("message") or "") + " Codex 프로세스 종료를 확인하지 못해 결과를 자동으로 가져오지 않았습니다"
                          "(‘종료 다시 확인’으로 종료를 확인한 뒤 직접 가져오기).").strip()
    elif changed:
        rec["state"] = "failed"
        rec["message"] = ("작업 폴더의 입력 자료·다른 회차·최종 결과 폴더에서 바뀐 파일이 감지되어 결과를 자동으로 가져오지 않았습니다: "
                          + ", ".join(summary["protect_changed"]))
    elif rec["state"] in ("failed", "cancelled"):
        if found:
            rec["message"] = (rec.get("message") or "") + f" 결과 폴더에 남은 파일 {len(found)}개는 그대로 두었습니다(필요하면 직접 확인 후 가져오기)."
    elif kind == "revise":  # v0.6.0: 바로 반영하지 않고 수정 후보로만 모은다(승인한 항목만 반영)
        from . import revise
        summary["revise"] = revise.finish_codex(job_id, run, rec)
    else:
        rec["state"] = "importing"
        st = db.jload(job["gen_state"])
        rp = st.get("part")
        expected = package.expected_posts(job) if kind == "initial" else ({"exact_parts": [rp]} if scope in ("manuscript", "both") else None)
        items, parts, review = [], [], []
        ms_posts: list[dict] = []
        ms_missing: list[int] = []
        for f in files:
            path = package.run_dir(job_id, run) / "결과" / f["name"]
            if f["kind"] == "manuscript":
                if scope == "thumbnail":
                    summary["skipped"].append(f"{f['name']}(썸네일만 수정 요청 — 원고는 가져오지 않음)")
                    continue
                if not f.get("run_ok") or not f.get("posts"):
                    summary["skipped"].append(f"{f['name']}(회차 표식·형식 확인 실패)")
                    continue
                if f["imported"]:
                    summary["skipped"].append(f"{f['name']}(이미 가져옴)")
                    continue
                if ms_posts:
                    summary["skipped"].append(f"{f['name']}(원고 파일이 여러 개 — 직접 확인)")
                    review.append("원고 파일이 여러 개입니다.")
                    continue
                posts = package.parse_result(path.read_text(encoding="utf-8", errors="replace"))
                chk = package.check_posts(posts, expected if kind == "initial" else None,
                                          target_parts=[rp] if kind == "revision" and rp else None)
                if kind == "revision" and scope in ("manuscript", "both") and [p["part"] for p in posts] != [rp]:
                    summary["skipped"].append(f"{f['name']}(수정 요청한 {rp}편만 있어야 함 — 직접 확인)")
                    review.append(f"수정 결과에 {rp}편 외 원고가 있습니다.")
                    continue
                if chk["fatal"]:
                    summary["skipped"].append(f"{f['name']}(" + "; ".join(chk["issues"]) + ")")
                    review += chk["issues"]
                    continue
                review += chk["issues"]  # 편수 부족 등은 가져오되 검수 필요
                ms_missing = list(chk["missing_parts"])  # 아래에서(다시 검수면 이미 있는 편 제외) 기록
                ms_posts = posts
                items.append({"name": f["name"], "action": "manuscript"})
                parts += chk["parts"]
            elif f["kind"] in ("thumbnail", "image"):
                if scope == "manuscript":
                    summary["skipped"].append(f"{f['name']}(원고만 수정 요청 — 이미지는 가져오지 않음)")
                elif scope == "thumbnail" and f["kind"] == "image":
                    summary["skipped"].append(f"{f['name']}(썸네일만 수정 요청 — 본문 이미지는 가져오지 않음)")
                elif f["imported"]:
                    summary["skipped"].append(f"{f['name']}(이미 가져옴)")
                elif not _valid_image(path):
                    summary["skipped"].append(f"{f['name']}(이미지를 열 수 없음)")
                elif f.get("part_mismatch") or (kind == "revision" and rp and f.get("part") not in (None, rp)):
                    summary["skipped"].append(f"{f['name']}(수정 요청한 {rp}편과 다른 편)")
                else:
                    items.append({"name": f["name"], "action": f["kind"], "part": f.get("part") or 1})
        if ms_posts:
            if kind == "initial" and parts:  # 다른(없는) 편의 이미지·썸네일은 가져오지 않음
                keep = []
                for it in items:
                    if it["action"] != "manuscript" and int(it.get("part") or 1) not in parts:
                        summary["skipped"].append(f"{it['name']}(원고에 없는 {it.get('part')}편 이미지)")
                    else:
                        keep.append(it)
                items = keep
        if items:
            try:
                r = import_items(job, items, False, auto=True)  # v0.9.4: 이 회차에서 이미 가져온 편은 건너뜀(사용자 수정 보호)
                summary["imported"] = r.get("imported", [])
                if r.get("skipped_posts"):
                    summary["skipped"] += r["skipped_posts"]
                if r.get("scope_review"):
                    summary["scope_review"] = r["scope_review"]
                    sr = r["scope_review"]
                    if sr.get("available") and sr.get("outside_lines"):
                        review.append(f"고칠 부분 밖에서 {sr['outside_lines']}줄이 바뀌었습니다(수정 전과 비교해 검수하세요).")
            except HTTPException as e:
                summary["skipped"].append(f"자동 가져오기 보류: {e.detail}")
        # 본문이 참조한 자료가 실제로 쓸 수 있는지(v0.3.2): 이름만 보지 않고 실제 파일·열림·가져오기 성공·편 일치까지 확인
        if ms_posts:
            lost, wrong = _check_refs(job_id, ms_posts, items, summary["imported"])
            if lost:
                summary["missing"].append("본문에서 참조한 자료 " + ", ".join(lost[:8]))
                review.append("본문이 참조한 자료를 쓸 수 없습니다(없음·손상·가져오기 실패·범위 밖): " + ", ".join(lost[:8]))
            if wrong:
                summary["missing"].append("편이 맞지 않는 참조 이미지 " + ", ".join(wrong[:8]))
                review.append("다른 편의 이미지를 참조했습니다: " + ", ".join(wrong[:8]))
        got_ms = any(i["action"] == "manuscript" for i in items if i["name"] in summary["imported"])
        summary["manuscript_imported"] = got_ms  # v0.8.1: 이번 제작에서 원고를 실제로 가져왔는지(숏폼 자동 이어 제작 판단)
        got_th = {int(i.get("part") or 1) for i in items if i["action"] == "thumbnail" and i["name"] in summary["imported"]}
        have_ms = set()
        if recheck:  # v0.9.4 다시 검수: 이미 등록된 정상 썸네일·원고는 ‘없음’으로 표시하지 않는다(이번에 새로 가져오지 않았어도)
            for t in db.q("SELECT part, file FROM thumbnails WHERE job_id=?", (job_id,)):
                if t["file"] and Path(t["file"]).is_file() and _valid_image(Path(t["file"])):
                    got_th.add(int(t["part"] or 1))
            have_ms = {int(r["part"]) for r in db.q("SELECT DISTINCT part FROM drafts WHERE job_id=?", (job_id,))}
        ms_missing = [x for x in ms_missing if x not in have_ms]
        if ms_missing:
            summary["missing"].insert(0, "원고 " + ", ".join(f"{x}편" for x in ms_missing))
        need_ms = kind == "initial" or scope in ("manuscript", "both")
        exp_parts = parts
        if kind == "initial" and expected and "exact" in expected:
            exp_parts = list(range(1, expected["exact"] + 1))
        elif kind == "initial" and expected and "min" in expected:
            exp_parts = sorted(set(parts) | set(range(1, expected["min"] + 1)))
        need_th = (sorted(set(exp_parts) or {1}) if kind == "initial" else ([rp] if scope in ("thumbnail", "both") else []))
        if production and production.get("state") in ("error", "conflict", "partial"):  # v0.9.0: 구조화 원고 검수 실패 사유를 그대로 알림(v0.9.4: 일부 편만 통과도)
            summary["production"] = production
            review.append(production.get("message") or "구조화 원고를 확인하세요.")
        if need_ms and not got_ms and not (recheck and have_ms and set(exp_parts or [1]) <= have_ms) and not any(x.startswith("원고") for x in summary["missing"]):
            summary["missing"].append("원고(content_N편.json)" if production and production.get("spec_id") else "원고(result.md)")
        miss_th = [p for p in need_th if p not in got_th]
        if miss_th:
            # v0.6.4: Codex가 이미지를 만들고도 결과 폴더에 저장하지 않은 경우(작업 #9) — 그 사실과 직접 고르는 방법을 알린다(자동 반영 없음)
            from . import codex_images
            gen = codex_images.count_for_run(job_id, run)
            summary["generated_images"] = gen
            from .production import lettering as _let
            if _let.applies(job):  # v0.9.4 여행: 썸네일은 앱이 실제 사진 + 레터링으로 합성(AI 완성 이미지 없음이 정상)
                lets = [f["text"] for f in _let.list_result_letterings(db.q1("SELECT * FROM jobs WHERE id=?", (job_id,)))]
                summary["missing"].append("썸네일 " + ", ".join(f"{p}편" for p in miss_th) + " (앱 합성 대기 — ‘결과·검수 → 썸네일 → 썸네일 합성’에서 실제 사진·레터링으로 확정"
                                          + (f", 이번 결과 레터링: {' · '.join(lets)}" if lets else ", 이번 결과에 레터링 PNG 없음") + ")")
            else:
                summary["missing"].append("썸네일 " + ", ".join(f"{p}편" for p in miss_th) + (
                    f" (최종 썸네일은 없고 검토용 썸네일 후보 {gen}장이 있습니다 — 기준 미충족 사유는 후보 .txt·MEMO, ‘결과·검수 → 썸네일’에서 직접 보고 고를 수 있음)"
                    if gen else " (이미지 생성 미지원·실패 가능)"))
        summary["review"] = review
        summary["expected"] = expected
        if not summary["imported"]:
            rec["state"] = "failed" if not review else "review"
            rec["message"] = ("가져올 수 있는 결과물이 없습니다: " if not review else "결과 형식에 문제가 있어 자동으로 가져오지 않았습니다(결과 파일은 그대로 남김): ") \
                + ", ".join(summary["missing"] + review + summary["skipped"])[:700]
        elif summary["missing"]:
            rec["state"] = "partial"
            rec["message"] = ("일부만 완성되었습니다. 없는 결과물: " + ", ".join(summary["missing"])
                              + (". 확인할 점: " + " / ".join(review) if review else "") + ". 가져온 결과는 보존되며 아직 최종 저장 전입니다.")[:900]
        elif review:
            rec["state"] = "review"
            rec["message"] = "결과물을 가져왔지만 검수가 필요합니다: " + " / ".join(review)[:600] + " (아직 최종 저장 전)"
        else:
            rec["state"] = "done"
            rec["message"] = "제작이 끝나 결과물을 가져왔습니다. 검수 후 최종 저장하세요(아직 저장 전)."
    rec["import"] = summary
    if kind == "revise" and rec["state"] in ("failed", "cancelled") and not summary.get("revise"):
        from . import revise
        gs0 = db.jload(job["gen_state"])
        if gs0.get("run") == run and gs0.get("revision_id"):
            revise.set_state(gs0["revision_id"], rec["state"], rec.get("message") or "")
    if kind == "initial" and not recheck:
        try:  # v0.9.0 주간 AI 뉴스: 주차 기록을 실행 결과로(완료·실패·취소·결과 확인 필요)
            from .production import weekly
            weekly.on_codex_finished(job, rec["state"], rec.get("message") or "")
        except Exception:  # noqa: BLE001 — 주차 기록 실패가 결과 가져오기를 막지 않게(lease 만료 시 ‘복구 필요’로 드러남)
            pass
    if kind == "initial" and rec["state"] in ("failed", "cancelled") and not recheck:
        try:  # 제작 실패·취소: 자동 선택으로 예약한 곡을 미사용으로 되돌린다(직접 지정한 곡은 유지)
            from . import music
            music.release(job_id, only_auto=True)
        except Exception:  # noqa: BLE001
            pass
    entry = {"run": run, "kind": kind, "scope": scope, "model": rec.get("model") or "(CLI 기본)", "effort": rec.get("effort") or "(기본)",
             "started": rec["started"], "ended": rec.get("ended") or time.time(), "state": rec["state"], "reason": rec.get("reason"),
             "returncode": rec.get("returncode"), "usage": rec.get("usage"), "imported": summary["imported"], "missing": summary["missing"]}
    if recheck:
        entry["recheck"] = True  # Codex 실행 없이 결과 폴더만 다시 검수(사용량 0)
    entry["seconds"] = int(entry["ended"] - entry["started"])
    j = db.q1("SELECT extra, gen_state FROM jobs WHERE id=?", (job_id,))
    extra, gs = db.jload(j["extra"]), db.jload(j["gen_state"])
    extra["codex_runs"] = (extra.get("codex_runs", []) + [entry])[-50:]
    if gs.get("run") == run:
        gs["codex"] = {k: entry[k] for k in ("state", "model", "effort", "seconds", "usage")} | {"message": rec.get("message")}
        gs["state"] = "imported" if summary["imported"] else "codex_" + rec["state"]
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=?, gen_state=? WHERE id=?", (db.jdump(extra), db.jdump(gs), job_id))
    if recheck:
        return  # 다시 검수는 숏폼 이어 제작(새 Codex 실행)을 시작하지 않는다
    try:  # v0.8.0: ‘아래툰 숏폼 함께 제작’을 고른 맛집 작업이면 블로그가 끝난 뒤 숏폼을 따로 이어서 시작(블로그 결과는 그대로)
        from .shortform import flow as sf_flow
        sf_flow.after_blog(job_id, kind, rec)
    except Exception:  # noqa: BLE001 — 숏폼 시작 실패가 블로그 결과에 영향을 주지 않음
        pass
    try:  # v1.0.0: 정상 완료·원고를 실제로 가져왔을 때만 소재 추천을 ‘대기’로 한 번 등록(Codex가 쉴 때 실행 — 원고 결과에는 영향 없음)
        from . import derive
        derive.after_blog(job_id, kind, rec, bool(summary.get("manuscript_imported")))
    except Exception:  # noqa: BLE001
        pass


def recheck(job: dict) -> dict:
    """v0.9.4 실패 결과 복구: 끝난 Codex 회차의 결과 폴더를 지금 규칙으로 다시 검수해, 아직 가져오지 않은 결과만 가져온다.
    Codex 를 다시 실행하지 않는다(사용량 0). 결과 폴더의 원고 JSON·썸네일 후보·레터링은 지우거나 바꾸지 않는다.
    가져올 새 결과가 없으면 상태를 바꾸지 않고 409."""
    from .cleanup import CleanupError, exclusive
    if not _starting.acquire(blocking=False):
        raise HTTPException(409, "Codex 작업 시작을 처리하는 중입니다. 잠시 뒤 다시 시도하세요.")
    try:
        try:
            with exclusive("결과 다시 검수"):
                return _recheck(job["id"])
        except CleanupError as e:
            raise HTTPException(409, str(e)) from e
    finally:
        _starting.release()


def _recheck(job_id: int) -> dict:
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    gs = db.jload(job["gen_state"])
    run, kind, scope = gs.get("run"), gs.get("kind", "initial"), gs.get("scope")
    if gs.get("mode") != "codex" or not run or kind not in ("initial", "revision"):
        raise HTTPException(400, "다시 검수할 Codex 제작 회차가 없습니다(내부 수정 요청은 ‘수정 요청’ 화면에서 확인).")
    if codex_runner.is_running(job_id) or codex_runner.run_status(job_id).get("blocked"):
        raise HTTPException(409, "Codex 가 실행 중이거나 종료를 확인하지 못했습니다. 끝난 것을 확인한 뒤 다시 검수하세요.")
    if gs.get("state") in ("waiting", "running", None) or not (gs.get("codex") or {}).get("state"):
        raise HTTPException(409, "아직 Codex 실행이 끝나지 않은 회차입니다.")
    scan = package.scan_results(job)  # 지금 규칙으로 구조화 원고를 다시 검수(규칙이 바뀌었으면 다시 검사)
    from .main import _post_plan

    def new_posts(f) -> bool:  # 결과 파일이 다시 만들어졌어도(해시 변경) 아직 가져오지 않은 편이 있을 때만 새 결과(v0.9.4)
        text = (package.run_dir(job_id, run) / "결과" / f["name"]).read_text(encoding="utf-8", errors="replace")
        return bool(_post_plan(job, run, package.parse_result(text))[0])
    todo = [f for f in scan["files"] if not f["imported"] and not f.get("candidate")
            and (f["kind"] in ("thumbnail", "image") or (f["kind"] == "manuscript" and f.get("run_ok") and f.get("posts") and new_posts(f)))]
    if not todo:
        prod = scan.get("production") or {}
        raise HTTPException(409, "다시 가져올 새 결과가 없습니다." + (f" 구조화 원고 검수: {prod.get('message')}" if prod.get("message") else ""))
    prev = gs.get("codex") or {}
    now = time.time()
    rec = {"state": "done", "kill_confirmed": True, "started": now, "ended": now, "model": "(Codex 실행 없음 · 결과 다시 검수)",
           "effort": "-", "usage": None, "returncode": None, "message": ""}
    _finish(job_id, run, kind, scope, rec, {}, [], set(), recheck=True)
    out = {"state": rec["state"], "message": rec.get("message"), "import": rec.get("import"), "previous": prev.get("state")}
    return out
