"""main 병합·운영 적용 직전 백업(원본은 읽기만). 실패하면 예외로 멈춘다(exit code != 0).

사용(프로그램 창을 닫은 뒤, 프로젝트 폴더에서):
    .venv\\Scripts\\python.exe tools\\merge_backup.py --label v0.8.1 --db-version 7

만드는 것: backup\\before_<label>_<날짜_시각>\\
  data\\                         data 폴더 전체 사본 + SHA256SUMS.txt(원본 해시) → 사본과 하나씩 비교
  blog_lab_db_sqlite_backup.db  SQLite 백업 API 사본 → 무결성·버전·표별 행 수 비교
  repo_all.bundle               git bundle --all → git bundle verify
  git_외부_원본\\                references·ui-reference·.claude·AGENTS.md → 해시 비교
  onedrive_앱결과\\              블로그 폴더 안 앱이 쓴 ‘BLOG LAB 결과’ 폴더·안내 파일 사본 → 해시 비교
  onedrive_목록.tsv             블로그 폴더 전체 파일 목록(복구 때 실제 위치 대조용, 사진 원본은 복사하지 않음)
  백업_검증결과.json · 복구_안내.txt
그리고 두 번째 위치(기본 <root>\\backup\\두번째_사본\\ — 운영 프로젝트 안, Git 제외)에 같은 폴더를 복사해 해시로 확인.
외장 드라이브 등 다른 디스크에 두려면 --second <상위 폴더>를 준다(2026-12-07부터 기본값이 프로젝트 밖 이전 개발 폴더가 아님).

- 앱 서버(기본 포트 8765)가 응답하면 시작하지 않는다(DB가 쓰이는 중이면 일관된 백업이 아님). `--allow-running`은 시험용.
- 원본(data·저장소·블로그 폴더)에는 아무것도 쓰지 않는다. 이미 같은 이름의 백업 폴더가 있으면 멈춘다(덮어쓰지 않음).
"""
import argparse
import hashlib
import json
import shutil
import socket
import sqlite3
import subprocess
import time
from pathlib import Path

RESULT_SUB = "BLOG LAB 결과"
INDEX_NAME = "BLOG LAB 결과_최신파일_안내.txt"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def manifest(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): sha(p) for p in sorted(d.rglob("*")) if p.is_file()}


def copy_verify(src: Path, dst: Path, name: str) -> dict:
    before = manifest(src) if src.is_dir() else {src.name: sha(src)}
    if src.is_dir():
        shutil.copytree(src, dst)
        after = manifest(dst)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        after = {dst.name: sha(dst)}
    if before != after:
        raise RuntimeError(f"{name} 사본 해시 불일치")
    files = [src] if src.is_file() else [p for p in src.rglob("*") if p.is_file()]
    return {"files": len(before), "bytes": sum(p.stat().st_size for p in files), "equal": True}


def counts(c) -> dict:
    ts = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in ts}


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def git(root: Path, *a: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(a)} 실패: {r.stderr.strip()}")
    return r.stdout


def main() -> None:
    ap = argparse.ArgumentParser(description="main 병합 직전 백업")
    ap.add_argument("--label", required=True, help="적용할 버전, 예: v0.8.1")
    ap.add_argument("--db-version", type=int, required=True, help="지금 운영 DB 버전(PRAGMA user_version), 다르면 멈춤")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="프로젝트 폴더(기본: 이 파일의 상위)")
    ap.add_argument("--dest", default=None, help="백업 상위 폴더(기본: <root>\\backup)")
    ap.add_argument("--second", default=None, help="두 번째 사본 상위 폴더(기본: <root>\\backup\\두번째_사본)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--allow-running", action="store_true", help="시험용: 앱 서버가 켜져 있어도 진행")
    a = ap.parse_args()

    root = Path(a.root)
    data = root / "data"
    if port_open(a.port) and not a.allow_running:
        raise SystemExit(f"앱 서버(127.0.0.1:{a.port})가 켜져 있습니다. start.bat 창을 닫은 뒤 다시 실행하세요.")
    stamp = time.strftime("%Y%m%d_%H%M")
    dst = Path(a.dest or root / "backup") / f"before_{a.label}_{stamp}"
    second = Path(a.second or root / "backup" / "두번째_사본") / dst.name
    if dst.exists() or second.exists():
        raise SystemExit(f"백업 폴더가 이미 있습니다(덮어쓰지 않음): {dst} / {second}")
    settings = json.loads((data / "settings.json").read_text(encoding="utf-8"))
    blog_root = Path(settings["blog_root"]) if settings.get("blog_root") else None
    head = git(root, "rev-parse", "--short", "HEAD").strip()
    branch = git(root, "branch", "--show-current").strip() or "(분리된 HEAD)"
    report = {"stamp": stamp, "label": a.label, "backup": str(dst), "second": str(second),
              "server_running": port_open(a.port), "checkout": {"branch": branch, "head": head}}
    dst.mkdir(parents=True)

    # 1) data 전체 + SHA256SUMS(원본 기준)
    src_man = manifest(data)
    (dst / "SHA256SUMS.txt").write_text("".join(f"{h}  data/{k}\n" for k, h in src_man.items()), encoding="utf-8")
    shutil.copytree(data, dst / "data")
    if manifest(dst / "data") != src_man:
        raise RuntimeError("data 사본 해시 불일치")
    if manifest(data) != src_man:
        raise RuntimeError("백업 중 원본 data가 바뀜(앱이 실행 중일 수 있음) — 창을 닫고 다시 실행하세요")
    report["data"] = {"files": len(src_man), "bytes": sum(p.stat().st_size for p in data.rglob("*") if p.is_file()), "sha256_equal": True}

    # 2) SQLite 백업 API
    src = sqlite3.connect(f"file:{(data / 'blog_lab.db').as_posix()}?mode=ro", uri=True)
    out = sqlite3.connect(str(dst / "blog_lab_db_sqlite_backup.db"))
    src.backup(out)
    out.close()
    oc = counts(src)
    ov = src.execute("PRAGMA user_version").fetchone()[0]
    src.close()
    chk = sqlite3.connect(f"file:{(dst / 'blog_lab_db_sqlite_backup.db').as_posix()}?mode=ro", uri=True)
    integ = chk.execute("PRAGMA integrity_check").fetchone()[0]
    bv = chk.execute("PRAGMA user_version").fetchone()[0]
    bc = counts(chk)
    chk.close()
    if not (integ == "ok" and bv == ov == a.db_version and bc == oc):
        raise RuntimeError(f"DB 백업 검증 실패: integrity={integ} 백업 버전={bv} 원본 버전={ov} 기대={a.db_version}")
    c2 = sqlite3.connect(f"file:{(dst / 'data' / 'blog_lab.db').as_posix()}?mode=ro", uri=True)
    if not (c2.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and counts(c2) == oc):
        raise RuntimeError("폴더째 복사한 DB 검증 실패")
    c2.close()
    report["db"] = {"integrity": integ, "user_version": bv, "table_counts": bc, "total_rows": sum(bc.values()), "equal_to_original": True}

    # 3) git bundle(모든 브랜치·태그)
    bundle = dst / "repo_all.bundle"
    git(root, "bundle", "create", str(bundle), "--all")
    git(root, "bundle", "verify", str(bundle))
    heads = git(root, "bundle", "list-heads", str(bundle)).splitlines()

    def ref(name: str):
        return next((l.split()[0] for l in heads if l.endswith(name)), None)

    report["git_bundle"] = {"verify": "ok", "refs": len(heads), "main": ref("refs/heads/main"),
                            a.label: ref(f"refs/heads/{a.label}")}

    # 4) Git 밖 원본
    ext = dst / "git_외부_원본"
    report["git_external"] = {}
    for name in ("references", "ui-reference", ".claude", "AGENTS.md"):
        p = root / name
        if p.exists():
            report["git_external"][name] = copy_verify(p, ext / name, name)

    # 5) OneDrive 블로그 폴더: 앱이 쓴 결과만 사본 + 전체 목록
    if blog_root and blog_root.is_dir():
        od = dst / "onedrive_앱결과"
        items = sorted([p for p in blog_root.rglob(RESULT_SUB) if p.is_dir()] + [p for p in blog_root.rglob(INDEX_NAME) if p.is_file()])
        n_files = 0
        for p in items:
            rel = p.relative_to(blog_root)
            n_files += copy_verify(p, od / rel, str(rel))["files"]
        rows = []
        for p in sorted(blog_root.rglob("*")):
            if p.is_file():
                st = p.stat()
                rows.append(f"{p.relative_to(blog_root).as_posix()}\t{st.st_size}\t{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))}")
        (dst / "onedrive_목록.tsv").write_text(f"# {blog_root} 파일 {len(rows)}개 (상대 경로\t크기\t수정 시각) — {stamp}\n" + "\n".join(rows) + "\n", encoding="utf-8")
        report["onedrive"] = {"blog_root": str(blog_root), "app_result_items": len(items), "app_result_files": n_files,
                              "listed_files": len(rows), "listed_bytes": sum(int(r.split("\t")[1]) for r in rows)}
    else:
        report["onedrive"] = {"blog_root": str(blog_root) if blog_root else None, "skipped": "블로그 폴더 없음"}

    # 6) 복구 안내
    (dst / "복구_안내.txt").write_text(f"""BLOG LAB STUDIO — {a.label} main 병합·운영 적용 직전 백업 ({stamp})

내용
- data\\ : 적용 직전 실제 data 폴더 전체 사본(파일 {len(src_man)}개, SHA256SUMS.txt로 원본과 일치 확인)
- blog_lab_db_sqlite_backup.db : SQLite 백업 API 사본(무결성 ok, DB 버전 {bv}, 표별 행 수 원본과 같음, 총 {sum(bc.values())}행)
- repo_all.bundle : Git 모든 브랜치·태그(git bundle verify 통과). 백업 때 main={report['git_bundle']['main']}
- git_외부_원본\\ : references·ui-reference·.claude·AGENTS.md
- onedrive_앱결과\\ : 블로그 폴더 안 앱이 쓴 ‘BLOG LAB 결과’ 폴더·안내 파일(원래 상대 경로 그대로)
- onedrive_목록.tsv : 이 시점 블로그 폴더 전체 파일 목록(사진 원본은 복사하지 않음 — 위치 대조용)
- 백업 때 프로젝트 폴더: 브랜치 {branch} ({head}), 앱 서버 {'켜짐(시험 실행)' if report['server_running'] else '꺼짐'}

되돌리는 방법(필요할 때만)
1. 프로그램(start.bat 창)을 닫는다.
2. 적용 뒤 블로그 폴더를 옮긴 적이 있으면 먼저: 블로그 폴더 화면의 변경 기록에서 ‘되돌리기’로 원래 위치로 돌린 뒤에
   데이터를 되돌린다(이전 DB부터 복원하면 DB 기록과 실제 폴더 위치가 어긋난다).
3. 데이터: 현재 data 폴더 이름을 data_문제발생_날짜 로 바꾸고(지우지 않음), 이 폴더의 data 를 프로젝트 폴더로 복사한다.
4. 코드: git switch {branch} (백업 때 쓰던 코드). main 이력은 지우거나 되돌리지 않는다(reset·강제 Push 금지).
5. start.bat 실행 → 왼쪽 아래 버전 확인. 버전 브랜치·태그는 지우지 않는다.
""", encoding="utf-8")
    (dst / "백업_검증결과.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    # 7) 두 번째 위치(기본: 프로젝트 backup\두번째_사본, --second로 다른 디스크 지정 가능)
    m1 = manifest(dst)
    shutil.copytree(dst, second)
    if manifest(second) != m1:
        raise RuntimeError("두 번째 위치 사본 해시 불일치")
    report["second_copy"] = {"files": len(m1), "equal": True}
    (dst / "백업_검증결과.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.copy2(dst / "백업_검증결과.json", second / "백업_검증결과.json")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    print("BACKUP_OK", dst)


if __name__ == "__main__":
    main()
