"""v1.0.2 운영 적용: 실사용 테스트 복사본(data_trial)을 다른 폴더로 옮긴다 — 원본은 읽기만, 새 위치에서만 경로를 바꾼다.

사용(두 앱 창을 모두 닫은 뒤, 프로젝트 폴더에서):
    .venv\\Scripts\\python.exe tools\\trial_relocate.py --src C:\\Projects\\BLOG-LAB-STUDIO-v090\\data_trial --dst C:\\Projects\\BLOG-LAB-STUDIO\\data_trial

하는 일
1. 원본 목록(상대 경로·크기·SHA-256)·DB 표별 행 수·옛 위치 참조 개수를 기록한다(원본에는 쓰지 않음).
2. <dst>.partial 로 폴더째 복사 → 모든 파일 SHA-256 비교.
3. 복사본 DB의 옛 위치 경로(그대로·JSON·슬래시 모양)를 새 위치로 — 한 트랜잭션, 바꾼 칸 수가 1번 기록과 같을 때만.
4. 복사본 글자 파일(.json 등)의 옛 위치 경로를 새 위치로(수정 시각 유지). logs\\·tmp\\·TRIAL_INFO.json 은 기록이므로 그대로.
5. TRIAL_INFO.json 의 target 을 새 위치로 하고 옮긴 기록(relocated)을 남긴다.
6. <dst>.partial → <dst> 이름 바꾸기 → 앱의 시작 검사(trial.verify)·무결성·행 수·바뀐 칸 대조·남은 옛 경로 0 확인.
실패하면 <dst>.partial 을 남기고 멈춘다(원본은 그대로). --refresh(운영 데이터를 새로 복사)와 다르다 — 복사본에만 있는 제작물을 그대로 옮긴다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import trial  # noqa: E402

DB = "blog_lab.db"
KEEP_AS_RECORD = {"logs", "tmp"}  # 기록·임시 — 경로를 바꾸지 않음(trial.file_refs 도 건너뜀)


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def listing(d: Path) -> dict[str, tuple[int, str]]:
    return {p.relative_to(d).as_posix(): (p.stat().st_size, sha(p)) for p in sorted(d.rglob("*")) if p.is_file()}


def db_info(p: Path) -> dict:
    c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    try:
        return {"user_version": c.execute("PRAGMA user_version").fetchone()[0],
                "integrity": c.execute("PRAGMA integrity_check").fetchone()[0],
                "tables": {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                           for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")}}
    finally:
        c.close()


def db_cells(p: Path, pat) -> dict[tuple[str, str, int], str]:
    """옛 위치를 담은 글자 칸 {(표, 열, rowid): 값}."""
    c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    out = {}
    try:
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            for col in [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]:
                for rid, v in c.execute(f'SELECT rowid, "{col}" FROM "{t}" WHERE typeof("{col}")=\'text\''):
                    if v and pat.search(v):
                        out[(t, col, rid)] = v
    finally:
        c.close()
    return out


def text_files(d: Path, pat) -> dict[str, str]:
    out = {}
    for p in sorted(d.rglob("*")):
        rel = p.relative_to(d)
        if (not p.is_file() or p.suffix.lower() not in trial.TEXT_EXT or rel.parts[0] in KEEP_AS_RECORD
                or p.name.startswith("TRIAL_INFO") or p.stat().st_size > trial.TEXT_MAX):
            continue
        try:
            s = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if pat.search(s):
            out[rel.as_posix()] = s
    return out


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="data_trial 위치 옮기기(원본 읽기만)")
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--report", default="")
    a = ap.parse_args(argv)
    src, dst = Path(a.src).resolve(), Path(a.dst).resolve()
    part = dst.with_name(dst.name + ".partial")
    for port in (8765, 8777):
        if port_open(port):
            raise SystemExit(f"앱이 켜져 있습니다(127.0.0.1:{port}). 창을 닫고 다시 실행하세요.")
    if dst.exists() or part.exists():
        raise SystemExit(f"대상이 이미 있습니다(덮어쓰지 않음): {dst} / {part}")
    info = json.loads((src / trial.INFO_NAME).read_text(encoding="utf-8"))
    if info.get("complete") is not True or trial._real(info.get("target") or "") != trial._real(src):
        raise SystemExit("원본이 완성된 실사용 복사본이 아니거나 target이 원본 위치와 다릅니다.")
    old, new = str(src), str(dst)
    pat_old = trial.root_pattern(old)
    rep: dict = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "src": old, "dst": new}

    # 1) 원본 기록(읽기만)
    before = listing(src)
    bdb = db_info(src / DB)
    cells = db_cells(src / DB, pat_old)
    files = text_files(src, pat_old)
    rep["before"] = {"files": len(before), "bytes": sum(s for s, _ in before.values()), "db": bdb,
                     "old_path_db_cells": len(cells), "old_path_db_by_column": _by_col(cells), "old_path_text_files": sorted(files)}

    # 2) 복사 + 해시 비교
    shutil.copytree(src, part)
    if listing(part) != before:
        raise SystemExit(f"복사본 해시가 원본과 다릅니다 — {part} 를 확인하세요(원본 그대로).")
    if listing(src) != before:
        raise SystemExit("복사 중 원본이 바뀌었습니다(앱이 켜져 있었을 수 있음).")

    # 3) DB 경로 — 한 트랜잭션, 개수 확인 후에만 확정
    con = sqlite3.connect(part / DB)
    changed = {}
    try:
        con.execute("BEGIN")
        for (t, col, rid), v in cells.items():
            nv, n = trial.remap_text(v, old, new)
            con.execute(f'UPDATE "{t}" SET "{col}"=? WHERE rowid=?', (nv, rid))
            changed[(t, col, rid)] = (v, nv, n)
        left = db_cells_con(con, pat_old)
        if left or len(changed) != len(cells):
            con.execute("ROLLBACK")
            raise SystemExit(f"DB 경로 변환 개수가 맞지 않습니다(남은 칸 {len(left)}) — 되돌림.")
        con.execute("COMMIT")
    finally:
        con.close()
    rep["db_changed"] = [{"table": t, "column": c, "rowid": r, "refs": n, "before": v, "after": nv} for (t, c, r), (v, nv, n) in changed.items()]

    # 4) 글자 파일
    tf = []
    for rel, s in files.items():
        p = part / rel
        st = p.stat()
        ns, n = trial.remap_text(s, old, new)
        p.write_bytes(ns.encode("utf-8"))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        tf.append({"file": rel, "refs": n})
    rep["text_changed"] = tf

    # 5) TRIAL_INFO
    ip = part / trial.INFO_NAME
    st = ip.stat()
    info2 = dict(info)
    info2["target"] = new
    info2.setdefault("relocated", []).append({"at": rep["at"], "from": old, "to": new, "db_cells": len(changed),
                                              "text_files": len(tf), "tool": "tools/trial_relocate.py"})
    ip.write_text(json.dumps(info2, ensure_ascii=False, indent=1), encoding="utf-8")
    os.utime(ip, ns=(st.st_atime_ns, st.st_mtime_ns))

    # 6) 이름 바꾸기 → 검증
    part.rename(dst)
    after = listing(dst)
    expect_changed = {DB, trial.INFO_NAME, *files}
    diff = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    adb = db_info(dst / DB)
    pat_new = trial.root_pattern(new)
    verify_cells = {}
    for (t, col, rid), (v, nv, n) in changed.items():
        c = sqlite3.connect(f"file:{(dst / DB).as_posix()}?mode=ro", uri=True)
        cur = c.execute(f'SELECT "{col}" FROM "{t}" WHERE rowid=?', (rid,)).fetchone()[0]
        c.close()
        verify_cells[f"{t}.{col}#{rid}"] = (cur == nv and bool(pat_new.search(cur)) and not pat_old.search(cur))
    generic_left = db_cells(dst / DB, re.compile(r"BLOG-LAB-STUDIO-v090", re.I)) if "BLOG-LAB-STUDIO-v090" in old else {}
    try:
        trial.verify(dst)
        vok, vmsg = True, "ok"
    except trial.TrialInvalid as e:
        vok, vmsg = False, str(e)
    rep["after"] = {"files": len(after), "bytes": sum(s for s, _ in after.values()), "db": adb,
                    "changed_files": diff, "only_expected_files_changed": set(diff) <= expect_changed and not (set(before) ^ set(after)),
                    "row_counts_equal": adb["tables"] == bdb["tables"], "integrity": adb["integrity"],
                    "db_cells_verified": all(verify_cells.values()), "db_cells_checked": len(verify_cells),
                    "old_path_left_db": len(db_cells(dst / DB, pat_old)), "old_path_left_text": sorted(text_files(dst, pat_old)),
                    "old_project_name_left_db": len(generic_left), "trial_verify": vmsg}
    ok = (vok and rep["after"]["only_expected_files_changed"] and rep["after"]["row_counts_equal"] and adb["integrity"] == "ok"
          and rep["after"]["db_cells_verified"] and not rep["after"]["old_path_left_db"] and not rep["after"]["old_path_left_text"]
          and not generic_left)
    rep["ok"] = ok
    out = Path(a.report) if a.report else dst.parent / "docs" / "v1.0.2" / "data_trial_이전_결과.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("src", "dst", "ok")} | {"after": {k: v for k, v in rep["after"].items() if k != "db"}}, ensure_ascii=False, indent=1))
    print("RELOCATE_OK" if ok else "RELOCATE_CHECK_FAILED", out)
    return 0 if ok else 1


def db_cells_con(con, pat) -> list:
    out = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        for col in [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]:
            for (v,) in con.execute(f'SELECT "{col}" FROM "{t}" WHERE typeof("{col}")=\'text\''):
                if v and pat.search(v):
                    out.append((t, col))
    return out


def _by_col(cells: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for t, c, _r in cells:
        out[f"{t}.{c}"] = out.get(f"{t}.{c}", 0) + 1
    return out


if __name__ == "__main__":
    raise SystemExit(main())
