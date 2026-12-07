"""v0.9.x 실사용 테스트 환경 준비 — 운영 데이터를 읽기 전용으로 복사해 별도 데이터 폴더를 만든다.

운영(v0.8.1, `C:\\Projects\\BLOG-LAB-STUDIO\\data`)은 읽기만 한다(DB 는 SQLite 읽기 전용 연결 + backup API, 실행 전후 SHA-256 비교).

v0.9.3(TRIAL-01) — 복사본이 운영 파일을 건드리지 않도록:
- 복사본 DB의 모든 글자 칸과 복사본 안 글자 파일(.json·.jsonl·.md·.txt·.csv)에서 운영 데이터 폴더 경로를
  복사본 경로로 바꾼다(thumbnails.file·result_files.path·shortform_versions.dir·shortforms.media_dir·media.src_path·
  jobs.extra 안 JSON·숏폼 current.json/selection.json 등 — 표·열 목록에 의존하지 않고 전부 검사). 바꾼 뒤 남은 참조가 있으면 실패.
- 설정: GIF 변환 저장 위치(gif_tool_dir) 초기화, 결과 폴더(results_dir)는 운영 data 안이면 복사본 경로로 바꾸고 밖이면 비움,
  블로그 관리 폴더 설정 비움, 바탕화면 캐릭터 자동 시작 끔.
- 블로그 연결 폴더(folder_links 등 운영 data 밖 경로)는 그대로 둔다 — 읽기 전용 참조. 쓰기·옮기기·결과 저장은 앱이 실사용 모드에서 막는다.
- 운영 data 안에 심볼릭 링크·정션이 있으면 복사하지 않고 멈춘다(복사본이 운영 폴더를 가리키게 될 수 있음).
- 복사는 `<대상>.partial_<시각>`에 하고, 경로 변경·무결성·잔존 경로·링크 검사를 모두 통과한 뒤에만 `<대상>`으로 이름을 바꾼다
  (불완전한 복사본으로는 앱이 시작하지 않음 — app/trial.py 시작 검사). `TRIAL_INFO.json`(format 2, complete)이 완성 표시.
복사하지 않는 것: data\\backups\\(운영 백업), .running(실행 표시), 0바이트 bloglab.db(사용하지 않는 빈 파일), tmp\\.

    .venv\\Scripts\\python.exe tools\\trial_env.py            # 기본: 운영 data → 이 폴더의 data_trial
    .venv\\Scripts\\python.exe tools\\trial_env.py --refresh  # 기존 data_trial 은 지우지 않고 data_trial_old_<시각>으로 이름만 바꾼 뒤 새로 복사

운영에서 블로그 폴더 옮기기가 진행 중인 기록이 있으면 복사하지 않고 멈춘다(먼저 운영에서 정리).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import trial  # noqa: E402  (경로 변환·검사 규칙을 앱 시작 검사와 같이 쓴다)

PROD_DATA = Path(r"C:\Projects\BLOG-LAB-STUDIO\data")
DB_NAME = "blog_lab.db"
SKIP_TOP = {"backups", ".running", DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm", "bloglab.db", "tmp", trial.INFO_NAME}
SAFE_SETTINGS = {"blog_root": "", "blog_pending_dir": "", "blog_uploaded_dir": "", "gif_tool_dir": ""}
SAFE_DESKTOP = {"enabled": False, "start_with_app": False, "autostart": False}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tree_sig(d: Path) -> list[tuple[str, int, int]]:
    """원본 불변 확인용(크기·수정 시각) — 큰 사진을 모두 해시하지 않고 비교."""
    return sorted((str(p.relative_to(d)), p.stat().st_size, p.stat().st_mtime_ns) for p in d.rglob("*")
                  if p.is_file() and p.relative_to(d).parts[0] not in SKIP_TOP)


def remap_db(db: Path, src: str, dst: str) -> dict[str, int]:
    """복사본 DB 모든 표·글자 칸의 운영 데이터 경로 → 복사본 경로. {표.열: 바꾼 칸 수}."""
    pat = trial.root_pattern(src)
    out: dict[str, int] = {}
    con = sqlite3.connect(db)
    try:
        with con:
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
                for c in cols:
                    rows = con.execute(f'SELECT rowid, "{c}" FROM "{t}" WHERE typeof("{c}")=\'text\'').fetchall()
                    for rid, v in rows:
                        if v and pat.search(v):
                            nv, _n = trial.remap_text(v, src, dst)
                            con.execute(f'UPDATE "{t}" SET "{c}"=? WHERE rowid=?', (nv, rid))
                            out[f"{t}.{c}"] = out.get(f"{t}.{c}", 0) + 1
    finally:
        con.close()
    return out


def remap_files(root: Path, src: str, dst: str) -> dict[str, int]:
    pat = trial.root_pattern(src)
    out = {}
    for p in root.rglob("*"):
        if p.suffix.lower() not in trial.TEXT_EXT or not p.is_file() or p.stat().st_size > trial.TEXT_MAX:
            continue
        b = p.read_bytes()
        try:
            s = b.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not pat.search(s):
            continue
        ns, n = trial.remap_text(s, src, dst)
        st = p.stat()
        p.write_bytes(ns.encode("utf-8"))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))  # 수정 시각 유지(결과 목록 순서·변경 감지에 영향 없게)
        out[str(p.relative_to(root))] = n
    return out


def external_refs(db: Path) -> dict[str, int]:
    """운영 data 밖 절대 경로(블로그 연결 폴더 등) — 그대로 두는 읽기 전용 참조 개수."""
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        out = {}
        for t, c in (("folder_links", "path"), ("folder_log", "src"), ("folder_log", "dst")):
            try:
                out[f"{t}.{c}"] = con.execute(f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" IS NOT NULL AND "{c}"<>\'\'').fetchone()[0]
            except sqlite3.OperationalError:
                pass
        return out
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="운영 데이터를 읽기 전용으로 복사해 실사용 테스트 데이터 폴더를 만든다.")
    ap.add_argument("--from", dest="src", default=str(PROD_DATA))
    ap.add_argument("--to", dest="dst", default=str(ROOT / "data_trial"))
    ap.add_argument("--refresh", action="store_true", help="기존 복사본은 이름만 바꿔 보관하고 새로 복사")
    a = ap.parse_args(argv)
    src, dst = Path(a.src).resolve(), Path(a.dst).resolve()
    if not (src / DB_NAME).is_file():
        print(f"운영 DB 를 찾지 못했습니다: {src / DB_NAME}")
        return 2
    if dst == src or src in dst.parents or dst in src.parents:
        print("복사 위치가 운영 데이터 폴더와 겹칩니다 — 멈춥니다.")
        return 2
    if dst == (ROOT / "data").resolve():
        print("이 폴더의 기본 data 에는 복사하지 않습니다(--to 로 다른 폴더를 지정).")
        return 2
    if dst.exists() and not a.refresh:
        print(f"이미 있습니다: {dst}\n새로 받으려면 --refresh(기존 것은 지우지 않고 이름만 바꿔 보관).")
        return 1
    rp = [p for p in trial.reparse_points(src, 10) if Path(p).relative_to(src).parts[0] not in SKIP_TOP]
    if rp:
        print("운영 data 안에 심볼릭 링크·정션이 있어 복사하지 않습니다(복사본이 운영 폴더를 가리킬 수 있음):\n  " + "\n  ".join(rp))
        return 6

    db_before = sha(src / DB_NAME)
    files_before = tree_sig(src)
    work = dst.with_name(f"{dst.name}.partial_{datetime.now():%Y%m%d_%H%M%S}")
    ro = sqlite3.connect(f"file:{(src / DB_NAME).as_posix()}?mode=ro", uri=True)
    try:
        ver = ro.execute("PRAGMA user_version").fetchone()[0]
        try:
            busy = ro.execute("SELECT COUNT(*) FROM folder_log WHERE action IN ('move','undo') AND state IN ('pending','moved')").fetchone()[0]
        except sqlite3.OperationalError:
            busy = 0
        if busy:
            print(f"운영 DB 에 끝나지 않은 블로그 폴더 옮기기 기록이 {busy}개 있습니다 — 운영 앱 ‘블로그 폴더’ 화면에서 먼저 정리한 뒤 다시 실행하세요.")
            return 3
        work.mkdir(parents=True)
        out = sqlite3.connect(work / DB_NAME)
        with out:
            ro.backup(out)
        out.close()
    finally:
        ro.close()

    for p in src.iterdir():
        if p.name in SKIP_TOP:
            continue
        if p.is_dir():
            shutil.copytree(p, work / p.name, symlinks=True)  # 링크는 따라가지 않음(위에서 없음을 확인)
        else:
            shutil.copy2(p, work / p.name, follow_symlinks=False)

    # 운영 데이터 경로 → 복사본 경로(최종 위치 기준)
    s_src, s_dst = str(src), str(dst)
    remapped_db = remap_db(work / DB_NAME, s_src, s_dst)
    remapped_files = remap_files(work, s_src, s_dst)

    changed = {}
    sp = work / "settings.json"
    if sp.is_file():
        s = json.loads(sp.read_text(encoding="utf-8"))
        rd = str(s.get("results_dir") or "").strip().strip('"')
        reset = dict(SAFE_SETTINGS)
        if rd and not trial._inside(trial._real(rd), trial._real(s_dst)):
            reset["results_dir"] = ""  # 운영 data 밖 결과 폴더는 복사하지 않음 — 복사본은 data_trial\results 사용(밖은 읽기 전용)
        changed["settings.json"] = {k: s.get(k) for k in reset if s.get(k)}
        s.update(reset)
        sp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    dp = work / "desktop_character.json"
    if dp.is_file():
        s = json.loads(dp.read_text(encoding="utf-8"))
        changed["desktop_character.json"] = {k: s.get(k) for k in SAFE_DESKTOP if s.get(k)}
        s.update(SAFE_DESKTOP)
        dp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")

    con = sqlite3.connect(work / DB_NAME)
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    pat = trial.root_pattern(s_src)
    left = trial.db_refs(work / DB_NAME, pat) + trial.file_refs(work, pat)
    links = trial.reparse_points(work, 5)

    db_after = sha(src / DB_NAME)
    same = db_before == db_after and files_before == tree_sig(src)
    info = {"format": trial.FORMAT, "complete": False, "created_at": datetime.now().isoformat(timespec="seconds"),
            "source": s_src, "target": s_dst, "source_db_version": ver, "source_db_sha256": db_before, "source_unchanged": same,
            "copy_integrity": ok, "remapped_db": remapped_db, "remapped_files": len(remapped_files),
            "left_source_refs": left, "links_in_copy": links, "external_refs_read_only": external_refs(work / DB_NAME),
            "disabled_in_copy": changed,
            "note": "실사용 테스트용 복사본입니다. 운영 데이터가 아닙니다. 운영 data 경로는 이 복사본 경로로 바꿨고, 블로그 연결 폴더 등 "
                    "복사본 밖 경로는 읽기만 합니다(앱이 쓰기를 막음). 첫 실행 때 v0.9.x 가 이 복사본만 DB 8로 올립니다."}
    problems = []
    if ok != "ok":
        problems.append(f"복사본 DB 무결성 검사 실패({ok})")
    if left:
        problems.append("운영 경로가 남음: " + ", ".join(left[:8]))
    if links:
        problems.append("복사본에 링크·정션: " + ", ".join(links))
    if not same:
        problems.append("복사 중 운영 데이터가 바뀜(운영 앱이 쓰는 중이었을 수 있음 — 운영 앱을 닫고 다시)")
    if problems:
        (work / "TRIAL_INFO.partial.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        print("복사본을 완성하지 않았습니다(앱은 이 폴더로 시작하지 않습니다):\n  " + "\n  ".join(problems) + f"\n  임시 폴더: {work}")
        return 4 if not same else 5
    info["complete"] = True
    (work / trial.INFO_NAME).write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    if dst.exists():
        old = dst.with_name(f"{dst.name}_old_{datetime.now():%Y%m%d_%H%M%S}")
        dst.rename(old)
        print(f"기존 복사본 보관: {old}")
    work.rename(dst)
    try:
        trial.verify(dst)  # 앱 시작 검사와 같은 기준으로 한 번 더
    except trial.TrialInvalid as e:
        print(f"완성 후 검사 실패 — 앱이 시작하지 않습니다: {e}")
        return 5
    print(json.dumps(info, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
