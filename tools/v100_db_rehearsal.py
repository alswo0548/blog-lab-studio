"""v1.0.0 DB 업그레이드 리허설 — 운영 DB는 읽기 전용으로 복사만 하고, 복사본에서만 DB 9 업그레이드·복구를 확인한다.

    .venv\\Scripts\\python.exe tools\\v100_db_rehearsal.py <작업 폴더> [<원본 DB> ...]

원본 DB 기본값: 운영 data\\blog_lab.db(DB 7). 원본은 SQLite 읽기 전용 연결(mode=ro) + backup API로만 읽고, 실행 전후 SHA-256을 비교한다.
확인: ① 업그레이드 후 user_version=9·무결성 ② 기존 표 행 수 그대로 ③ 업그레이드 전 백업 생성·백업 무결성·백업 버전=원래 버전
④ 두 번째 시작 때 추가 백업 없음(이미 9) ⑤ 백업으로 되돌리면 원래 버전·행 수 그대로(되돌리기 절차 확인).
결과는 <작업 폴더>/rehearsal_result.json 으로 저장한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROD_DB = Path(r"C:\Projects\BLOG-LAB-STUDIO\data\blog_lab.db")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def ro_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def info(db: Path) -> dict:
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {"user_version": c.execute("PRAGMA user_version").fetchone()[0],
                "integrity": c.execute("PRAGMA integrity_check").fetchone()[0],
                "counts": {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}}
    finally:
        c.close()


def start_app(data: Path) -> dict:
    """앱의 실제 DB 시작 경로(db.con → 백업 → 업그레이드)를 별도 프로세스에서 실행(BLOGLAB_DATA=복사본)."""
    code = ("import json; from app import db; db.con(); "
            "print(json.dumps({k: (str(v) if v is not None else None) for k, v in db.MIGRATION_INFO.items()}))")
    env = {**os.environ, "BLOGLAB_DATA": str(data), "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    if r.returncode != 0:
        raise SystemExit(f"앱 DB 시작 실패:\n{r.stderr[-2000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def rehearse(src: Path, work: Path, name: str) -> dict:
    before_sha = sha(src)
    data = work / name / "data"
    if data.exists():
        shutil.rmtree(data)
    db = data / "blog_lab.db"
    ro_copy(src, db)
    orig = info(db)
    m1 = start_app(data)
    up = info(db)
    backups = sorted((data / "backups").rglob("*.db")) if (data / "backups").exists() else []
    bk = info(backups[-1]) if backups else None
    m2 = start_app(data)
    backups2 = sorted((data / "backups").rglob("*.db")) if (data / "backups").exists() else []
    # 되돌리기 절차: 앱 종료 상태에서 백업 파일을 blog_lab.db로 복사
    restored = None
    if backups:
        rdb = work / name / "restored" / "blog_lab.db"
        rdb.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backups[-1], rdb)
        restored = info(rdb)
    after_sha = sha(src)
    common = {t: n for t, n in orig["counts"].items()}
    checks = {
        "source_unchanged": before_sha == after_sha,
        "upgraded_to_9": up["user_version"] == 9,
        "integrity_ok": up["integrity"] == "ok",
        "row_counts_kept": all(up["counts"].get(t) == n for t, n in common.items()),
        "backup_created": bool(backups) if orig["user_version"] < 9 else True,
        "backup_matches_original": (bk is not None and bk["user_version"] == orig["user_version"] and bk["counts"] == orig["counts"]
                                    and bk["integrity"] == "ok") if orig["user_version"] < 9 else True,
        "second_start_no_new_backup": len(backups2) == len(backups),
        "restore_matches_original": (restored is not None and restored["counts"] == orig["counts"]
                                     and restored["user_version"] == orig["user_version"]) if orig["user_version"] < 9 else True,
    }
    return {"source": str(src), "source_sha256_prefix": before_sha[:16], "original": orig, "upgraded": up,
            "new_tables": sorted(set(up["counts"]) - set(orig["counts"])), "migration_first": m1, "migration_second": m2,
            "backups": [str(b) for b in backups2], "checks": checks, "ok": all(checks.values())}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    work = Path(sys.argv[1]).absolute()
    srcs = [Path(p) for p in sys.argv[2:]] or [PROD_DB]
    if any(work == s.parent or s.parent in work.parents for s in srcs):
        raise SystemExit("작업 폴더는 원본 data 폴더 밖이어야 합니다.")
    out = {f"src{i + 1}": rehearse(s, work, f"src{i + 1}") for i, s in enumerate(srcs)}
    (work / "rehearsal_result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, r in out.items():
        print(k, r["source"], "v%d -> v%d" % (r["original"]["user_version"], r["upgraded"]["user_version"]), "OK" if r["ok"] else "FAIL",
              {c: v for c, v in r["checks"].items() if not v} or "")
    return 0 if all(r["ok"] for r in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
