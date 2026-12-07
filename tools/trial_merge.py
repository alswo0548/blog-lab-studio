"""실사용 테스트 데이터(data_trial)의 실제 제작물을 운영 data 로 합친다(운영 환경 단일화, 2026-12-07).

DB 파일을 덮어쓰거나 폴더를 통째로 합치지 않는다. 표마다 행 단위로 비교한다(3자 비교):
  - 기준(base) = data_trial 을 만들 때 복사한 운영 DB(백업 사본, TRIAL_INFO.json 의 source_db_sha256 으로 확인)
  - 운영과 체험이 같으면 그대로
  - 체험에만 있는 행은 같은 ID로 추가(그 ID가 운영에 이미 있으면 충돌 → 멈춤)
  - 체험에서만 바뀐 행(운영 = 기준)은 체험 값으로 갱신, 운영에서만 바뀐 행은 운영 값 유지
  - 둘 다 다르게 바뀌면 충돌 → 아무것도 쓰지 않고 멈춤
  - 체험에서 지운 행은 운영에서 지우지 않음(보고만)
체험 폴더 절대 경로(TRIAL_INFO target)는 대상 data 경로로 바꿔 넣는다(app.trial.remap_text).
파일: 체험에만 있는 파일만 복사(이미 있는 파일은 절대 덮어쓰지 않음 — 다르면 보고만).
      제외: TRIAL_INFO.json·.running·backups\\(체험 DB 자동 백업 — 통합 백업에만 보관)·work\\gif_tool\\(임시).

사용(앱 창을 모두 닫은 뒤, 프로젝트 폴더에서):
  .venv\\Scripts\\python.exe tools\\trial_merge.py backup --data data --trial data_trial --out backup\\before_unify_<시각>
  .venv\\Scripts\\python.exe tools\\trial_merge.py plan   --data data --trial data_trial --base <기준 DB> --report r.json
  .venv\\Scripts\\python.exe tools\\trial_merge.py apply  --data data --trial data_trial --base <기준 DB> --report r.json
격리 검증은 data·data_trial 사본 폴더를 --data/--trial 로 주면 된다(경로는 대상 --data 기준으로 바뀜).
"""
import argparse
import hashlib
import json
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
SKIP_TOP = {"TRIAL_INFO.json", ".running", DB, DB + "-wal", DB + "-shm", DB + "-journal"}
SKIP_DIRS = ("backups/", "work/gif_tool/")
TEXT_EXT = {".json", ".jsonl", ".md", ".txt", ".html", ".csv", ".log"}
# 참조 순서(부모 먼저)
ORDER = ["jobs", "music", "blog_posts", "materials", "contents", "drafts", "media", "thumbnails", "result_files",
         "revisions", "folder_links", "folder_log", "music_uses", "shortforms", "shortform_versions", "shortform_log",
         "content_versions", "derive_runs", "travel_units", "travel_versions", "weekly_runs"]


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def listing(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): (p.stat().st_size, sha(p)) for p in sorted(d.rglob("*")) if p.is_file()}


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ro(p: Path):
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def tables(c) -> list:
    return [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]


def cols_pk(c, t):
    info = c.execute(f'PRAGMA table_info("{t}")').fetchall()
    return [r[1] for r in info], [r[1] for r in info if r[5]]


def rows(c, t, cols, pk):
    q = f'SELECT {",".join(chr(34) + x + chr(34) for x in cols)} FROM "{t}"'
    i = cols.index(pk)
    return {r[i]: dict(zip(cols, r)) for r in c.execute(q)}


def counts(c) -> dict:
    return {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in sorted(tables(c))}


def text_hits(c, needle: str) -> int:
    n = 0
    for t in tables(c):
        for col in cols_pk(c, t)[0]:
            n += c.execute(f'SELECT COUNT(*) FROM "{t}" WHERE instr(lower(CAST("{col}" AS TEXT)), ?) > 0', (needle.lower(),)).fetchone()[0]
    return n


def guard_closed():
    for p in (8765, 8777):
        if port_open(p):
            raise SystemExit(f"앱(127.0.0.1:{p})이 켜져 있습니다. start.bat·start_trial.bat 창을 모두 닫은 뒤 다시 실행하세요.")


# ───────────────────────── 백업
def cmd_backup(a):
    guard_closed()
    data, tr, out = Path(a.data).resolve(), Path(a.trial).resolve(), Path(a.out).resolve()
    if out.exists():
        raise SystemExit(f"백업 폴더가 이미 있습니다(덮어쓰지 않음): {out}")
    out.mkdir(parents=True)
    rep = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "data": str(data), "trial": str(tr)}
    for name, src in (("data", data), ("data_trial", tr)):
        man = listing(src)
        (out / f"{name}_SHA256SUMS.txt").write_text("".join(f"{h}  {k}\n" for k, (_, h) in man.items()), encoding="utf-8")
        shutil.copytree(src, out / name)
        if listing(out / name) != man:
            raise RuntimeError(f"{name} 사본 해시 불일치")
        if listing(src) != man:
            raise RuntimeError(f"백업 중 {name} 원본이 바뀜 — 앱을 닫고 다시 실행하세요")
        s = ro(src / DB)
        b = sqlite3.connect(str(out / f"{name}_sqlite_backup.db"))
        s.backup(b)
        b.close()
        c = ro(out / f"{name}_sqlite_backup.db")
        integ = c.execute("PRAGMA integrity_check").fetchone()[0]
        ok = integ == "ok" and counts(c) == counts(s)
        rep[name] = {"files": len(man), "bytes": sum(v[0] for v in man.values()), "sha256_equal": True,
                     "db_version": c.execute("PRAGMA user_version").fetchone()[0], "db_integrity": integ,
                     "db_counts": counts(c), "db_equal": ok}
        c.close()
        s.close()
        if not ok:
            raise RuntimeError(f"{name} DB 백업 검증 실패")
    (out / "백업_검증결과.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    print("BACKUP_OK", out)


# ───────────────────────── 계획(쓰기 없음)
def make_plan(a) -> dict:
    data, tr, base = Path(a.data).resolve(), Path(a.trial).resolve(), Path(a.base).resolve()
    info = json.loads((tr / "TRIAL_INFO.json").read_text(encoding="utf-8"))
    rec = info["target"]                       # 체험 DB·파일에 기록된 체험 폴더 경로
    aspath = a.as_path or str(data)            # DB·파일에 적을 운영 data 경로(격리 검증 때는 실제 운영 경로)
    if sha(base) != info.get("source_db_sha256"):
        raise SystemExit("기준 DB 해시가 TRIAL_INFO.json 의 source_db_sha256 과 다릅니다 — 체험 사본을 만들 때의 운영 DB가 아닙니다.")
    P, T, B = ro(data / DB), ro(tr / DB), ro(base)
    for n, c in (("운영", P), ("체험", T)):
        if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SystemExit(f"{n} DB 무결성 검사 실패")
    if P.execute("PRAGMA user_version").fetchone()[0] != T.execute("PRAGMA user_version").fetchone()[0]:
        raise SystemExit("운영·체험 DB 버전이 다릅니다(같은 버전으로 연 뒤 다시).")

    def remap(v):
        return trial.remap_text(v, rec, aspath)[0] if isinstance(v, str) else v

    btabs = set(tables(B))
    plan = {"recorded_trial": rec, "target": str(data), "as_path": aspath, "inserts": {}, "updates": {}, "same": {}, "prod_only": {},
            "trial_deleted": {}, "conflicts": []}
    ptabs = tables(P)
    if set(ptabs) != set(tables(T)):
        raise SystemExit(f"표 구성이 다릅니다: {set(ptabs) ^ set(tables(T))}")
    for t in sorted(ptabs, key=lambda x: ORDER.index(x) if x in ORDER else 99):
        pc, ppk = cols_pk(P, t)
        tc, _ = cols_pk(T, t)
        if set(pc) != set(tc) or len(ppk) != 1:
            plan["conflicts"].append(f"{t}: 열 구성이 다르거나 기본 키가 하나가 아님")
            continue
        pk = ppk[0]
        pr, trr = rows(P, t, pc, pk), {k: {c: remap(v) for c, v in r.items()} for k, r in rows(T, t, pc, pk).items()}
        br = {}
        if t in btabs:
            bc, _ = cols_pk(B, t)
            br = rows(B, t, bc, pk)
        ins, upd, same = [], [], 0
        for k, tv in trr.items():
            if k not in pr:
                if k in br:
                    plan["conflicts"].append(f"{t} id={k}: 운영에서 지운 행을 체험이 갖고 있음(자동 결정하지 않음)")
                else:
                    ins.append(tv)
                continue
            pv = pr[k]
            if pv == tv:
                same += 1
                continue
            changed = [c for c in pc if pv[c] != tv[c]]
            bv = br.get(k)
            prod_unchanged = bv is not None and all(pv[c] == bv[c] for c in changed if c in bv) \
                and all(c in bv for c in changed)
            if prod_unchanged:
                upd.append({"id": k, "set": {c: tv[c] for c in changed}, "before": {c: pv[c] for c in changed}})
            else:
                plan["conflicts"].append(f"{t} id={k}: 운영·체험이 서로 다르게 바뀜 {changed}")
        plan["inserts"][t] = ins
        plan["updates"][t] = upd
        plan["same"][t] = same
        plan["prod_only"][t] = sorted(k for k in pr if k not in trr)
        plan["trial_deleted"][t] = sorted(k for k in br if k not in trr and k in pr)
        plan.setdefault("pk", {})[t] = pk
    # 파일
    pl, tl = listing(data), listing(tr)
    copy, differ = [], []
    for rel, (size, h) in tl.items():
        top = rel.split("/")[0]
        if rel in SKIP_TOP or top in SKIP_TOP or rel.startswith(SKIP_DIRS):
            continue
        if rel in pl:
            if pl[rel][1] != h:
                differ.append(rel)
            continue
        copy.append({"rel": rel, "size": size, "sha": h})
    plan["files_copy"] = copy
    plan["files_differ_kept_prod"] = differ
    plan["files_skipped"] = sorted(r for r in tl if r not in pl and (r in SKIP_TOP or r.split("/")[0] in SKIP_TOP or r.startswith(SKIP_DIRS)))
    plan["counts_before"] = counts(P)
    plan["trial_counts"] = counts(T)
    plan["needle_before"] = text_hits(P, rec)
    P.close(); T.close(); B.close()
    return plan


def summary(plan) -> dict:
    return {"inserts": {t: [r[plan["pk"][t]] for r in v] for t, v in plan["inserts"].items() if v},
            "updates": {t: [(u["id"], sorted(u["set"])) for u in v] for t, v in plan["updates"].items() if v},
            "trial_deleted(유지)": {t: v for t, v in plan["trial_deleted"].items() if v},
            "prod_only(유지)": {t: len(v) for t, v in plan["prod_only"].items() if v},
            "files_copy": len(plan["files_copy"]), "files_copy_bytes": sum(f["size"] for f in plan["files_copy"]),
            "files_differ_kept_prod": plan["files_differ_kept_prod"], "files_skipped": plan["files_skipped"],
            "conflicts": plan["conflicts"]}


def cmd_plan(a):
    guard_closed()
    plan = make_plan(a)
    s = summary(plan)
    Path(a.report).write_text(json.dumps({"summary": s, "plan": plan}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=1))
    print("PLAN_OK" if not plan["conflicts"] else "PLAN_CONFLICT")


# ───────────────────────── 적용
def cmd_apply(a):
    guard_closed()
    plan = make_plan(a)
    if plan["conflicts"]:
        raise SystemExit("충돌이 있어 적용하지 않습니다: " + "; ".join(plan["conflicts"]))
    data, tr = Path(a.data).resolve(), Path(a.trial).resolve()
    rec = plan["recorded_trial"]
    for f in plan["files_copy"]:
        if (data / f["rel"]).exists():
            raise SystemExit(f"대상에 이미 파일이 있습니다(덮어쓰지 않음): {f['rel']}")
    copied = []
    try:
        for f in plan["files_copy"]:
            src, dst = tr / f["rel"], data / f["rel"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.suffix.lower() in TEXT_EXT:
                raw = src.read_bytes()
                try:
                    txt = raw.decode("utf-8")
                    new, n = trial.remap_text(txt, rec, plan["as_path"])
                except UnicodeDecodeError:
                    n = 0
                if n:
                    dst.write_bytes(new.encode("utf-8"))
                    shutil.copystat(src, dst)
                    f["remapped"] = n
                    copied.append(dst)
                    continue
            shutil.copy2(src, dst)
            copied.append(dst)
            if sha(dst) != f["sha"]:
                raise RuntimeError(f"복사 해시 불일치: {f['rel']}")
        con = sqlite3.connect(str(data / DB), isolation_level=None)
        try:
            con.execute("BEGIN IMMEDIATE")
            for t in sorted(plan["inserts"], key=lambda x: ORDER.index(x) if x in ORDER else 99):
                for r in plan["inserts"][t]:
                    cs = list(r)
                    con.execute(f'INSERT INTO "{t}" ({",".join(chr(34) + c + chr(34) for c in cs)}) VALUES ({",".join("?" * len(cs))})',
                                [r[c] for c in cs])
                pk = plan["pk"][t]
                for u in plan["updates"][t]:
                    cur = con.execute(f'SELECT {",".join(chr(34) + c + chr(34) for c in u["before"])} FROM "{t}" WHERE "{pk}"=?', (u["id"],)).fetchone()
                    if list(cur) != list(u["before"].values()):
                        raise RuntimeError(f"{t} id={u['id']} 운영 값이 계획 뒤 바뀜")
                    con.execute(f'UPDATE "{t}" SET {",".join(chr(34) + c + chr(34) + "=?" for c in u["set"])} WHERE "{pk}"=?',
                                [*u["set"].values(), u["id"]])
            # 같은 트랜잭션 안에서 결과 확인
            exp = dict(plan["counts_before"])
            for t, v in plan["inserts"].items():
                exp[t] += len(v)
            if counts(con) != exp:
                raise RuntimeError(f"행 수가 예상과 다름: {counts(con)} != {exp}")
            for t, v in plan["inserts"].items():
                pk = plan["pk"][t]
                for r in v:
                    got = con.execute(f'SELECT {",".join(chr(34) + c + chr(34) for c in r)} FROM "{t}" WHERE "{pk}"=?', (r[pk],)).fetchone()
                    if list(got) != list(r.values()):
                        raise RuntimeError(f"{t} id={r[pk]} 추가 값 불일치")
            if text_hits(con, rec) != plan["needle_before"]:
                raise RuntimeError("체험 폴더 경로가 DB에 남음")
            fk = con.execute("PRAGMA foreign_key_check").fetchall()
            if fk:
                raise RuntimeError(f"참조 관계 오류: {fk[:5]}")
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()
    except Exception:
        for p in copied:          # 이번에 새로 만든 파일만 되돌림(원래 없던 파일)
            p.unlink(missing_ok=True)
        raise
    # 적용 뒤 확인
    c = ro(data / DB)
    res = {"integrity": c.execute("PRAGMA integrity_check").fetchone()[0], "foreign_key_check": c.execute("PRAGMA foreign_key_check").fetchall(),
           "counts_after": counts(c), "trial_path_left": text_hits(c, rec)}
    # 이번에 추가한 행이 가리키는 파일이 실제로 있는지(기존 운영 행은 정리 기능으로 work 사본이 없을 수 있어 대상 아님)
    missing = []
    uids = dict(c.execute("SELECT id, uid FROM jobs").fetchall())

    def real(s):             # 기록 경로(as_path 기준)를 이번에 쓴 data 폴더 위치로
        ap = plan["as_path"]
        return data / s[len(ap):].lstrip("\\/") if s.lower().startswith(ap.lower()) else Path(s)
    for r in plan["inserts"].get("thumbnails", []):
        if r.get("file") and not real(r["file"]).is_file():
            missing.append(("thumbnails", r["file"]))
    for r in plan["inserts"].get("result_files", []):
        if r.get("path") and not real(r["path"]).is_file():
            missing.append(("result_files", r["path"]))
    for r in plan["inserts"].get("media", []):
        if not r.get("src_path") and r.get("stored_name"):
            p = data / "work" / uids[r["job_id"]] / "media" / r["stored_name"]
            if not p.is_file():
                missing.append(("media", str(p)))
    c.close()
    res["missing_files"] = missing
    res["ok"] = res["integrity"] == "ok" and not res["foreign_key_check"] and not missing
    out = {"summary": summary(plan), "result": res, "files": plan["files_copy"], "plan": plan}
    Path(a.report).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"summary": summary(plan), "result": res}, ensure_ascii=False, indent=1, default=str))
    print("APPLY_OK" if res["ok"] else "APPLY_CHECK_FAILED")


def main():
    ap = argparse.ArgumentParser(description="data_trial 실제 제작물을 운영 data 로 합치기")
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("backup")
    b.add_argument("--data", required=True)
    b.add_argument("--trial", required=True)
    b.add_argument("--out", required=True)
    for n in ("plan", "apply"):
        p = sp.add_parser(n)
        p.add_argument("--data", required=True)
        p.add_argument("--trial", required=True)
        p.add_argument("--base", required=True, help="체험 사본을 만들 때의 운영 DB 사본")
        p.add_argument("--report", required=True)
        p.add_argument("--as-path", default=None, help="격리 검증용: DB·파일에 적을 운영 data 경로(기본: --data)")
    a = ap.parse_args()
    {"backup": cmd_backup, "plan": cmd_plan, "apply": cmd_apply}[a.cmd](a)


if __name__ == "__main__":
    main()
