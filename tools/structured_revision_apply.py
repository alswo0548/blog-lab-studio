"""v0.9.5 기존 작업에 고친 구조화 원고(JSON)를 ‘새 원고 버전’으로 반영(AI 호출 없음·비용 0).

    .venv\\Scripts\\python.exe tools\\structured_revision_apply.py --data data_trial --job 15 --part 1 --content <고친 content.json> [--apply]

- 기본은 확인만(--apply 없으면 아무것도 바꾸지 않고 검수 결과·바뀔 내용만 보여 줌).
- --apply: ① DB 백업(<data>/backups/before_structured_apply_<시각>/blog_lab.db) ② 그 작업의 고정 제작 기준으로 스펙 검수·앱 공통 검사
  ③ 승인 변환으로 원고를 만들어 새 버전(source=claude)으로 추가(이전 버전·Codex 결과 파일·사진은 그대로)
  ④ 승인 디자인 HTML 용 구조화 원고를 새 원고 해시로 보관(results/구조화원고/N편_<해시>.json — 기존 파일 덮어쓰지 않음)
  ⑤ 추천곡 사용 기록을 원고 곡에 맞춤(music.mark_produced — 앱이 원고를 저장할 때와 같음).
- 운영 데이터 폴더(저장소의 data/)는 거부한다. 앱이 그 데이터 폴더로 실행 중이면(포트 응답) 거부한다 — 앱을 닫고 실행.
- 같은 원고(해시)가 이미 그 편의 버전 중에 있으면 새 버전을 만들지 않는다(중복 방지).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--job", type=int, required=True)
    ap.add_argument("--part", type=int, required=True)
    ap.add_argument("--content", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--port", type=int, default=8777, help="이 데이터 폴더로 앱이 쓰는 포트(실행 중이면 거부)")
    a = ap.parse_args(argv)
    data = Path(a.data).resolve()
    if data == (ROOT / "data").resolve() or data == Path(r"C:\Projects\BLOG-LAB-STUDIO\data").resolve():
        print("운영 데이터 폴더에는 쓰지 않습니다.")
        return 2
    if not (data / "blog_lab.db").is_file():
        print(f"데이터 폴더가 아닙니다: {data}")
        return 2
    if a.apply and _port_open(a.port):
        print(f"앱이 실행 중입니다(포트 {a.port}). 앱을 닫고 다시 실행하세요.")
        return 2
    os.environ["BLOGLAB_DATA"] = str(data)
    if (data / "TRIAL_INFO.json").is_file():
        os.environ["BLOGLAB_TRIAL"] = "1"
    sys.path.insert(0, str(ROOT))
    from app import db, media, music, review
    from app.production import flow, registry

    job = db.q1("SELECT * FROM jobs WHERE id=?", (a.job,))
    if not job:
        print(f"작업 #{a.job} 이 없습니다.")
        return 2
    spec = flow.job_spec(job)
    if not spec:
        print("제작 기준(스펙) 작업이 아닙니다.")
        return 2
    d, repairs = flow.load_content(Path(a.content).read_bytes())
    s = registry.get(spec.spec_id)
    s.validate(d)
    flow.app_checks(d)
    s.render(d)
    ms = flow.to_manuscript(s.family, d)
    rows = db.q("SELECT version, source, manuscript, memo, thumb_text FROM drafts WHERE job_id=? AND part=? ORDER BY version", (a.job, a.part))
    if not rows:
        print(f"{a.part}편 원고가 없습니다(새 편은 만들지 않음).")
        return 2
    h = review.manuscript_hash(ms)
    same = next((r["version"] for r in rows if review.manuscript_hash(r["manuscript"]) == h), None)
    print(json.dumps({"job": a.job, "title": job["title"], "spec": s.spec_id, "part": a.part, "versions": [(r["version"], r["source"]) for r in rows],
                      "new_hash": h, "same_as_version": same, "repairs": repairs, "chars": len(ms)}, ensure_ascii=False))
    if same is not None:
        print(f"같은 원고가 이미 v{same} 에 있습니다 — 새 버전을 만들지 않습니다.")
        return 0
    if not a.apply:
        print("확인만 했습니다(--apply 로 반영).")
        return 0
    bdir = data / "backups" / f"before_structured_apply_{time.strftime('%Y%m%d_%H%M%S')}"
    bdir.mkdir(parents=True, exist_ok=False)
    import sqlite3
    with sqlite3.connect(str(data / "blog_lab.db")) as src, sqlite3.connect(str(bdir / "blog_lab.db")) as dst:
        src.backup(dst)
    last = rows[-1]
    with db.tx() as c:
        v = c.execute("SELECT COALESCE(MAX(version),0)+1 FROM drafts WHERE job_id=? AND part=?", (a.job, a.part)).fetchone()[0]
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, thumb_text, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (a.job, a.part, v, "claude", ms, last["memo"], last["thumb_text"], db.now()))
    out = media.results_dir(a.job) / flow.STORE_SUB / f"{a.part}편_{flow.manuscript_key(ms)}.json"
    if out.exists():
        print(f"구조화 원고 보관 파일이 이미 있습니다(덮어쓰지 않음): {out.name}")
    else:
        prev = sorted((media.results_dir(a.job) / flow.STORE_SUB).glob(f"{a.part}편_*.json"))
        base = json.loads(prev[0].read_text(encoding="utf-8")) if prev else {"spec_id": s.spec_id, "part": a.part}
        flow._atomic_write(out, json.dumps({**{k: base[k] for k in ("spec_id", "part", "run") if k in base}, "data": d,
                                            "revised": {"by": "claude", "from_version": last["version"], "at": db.now(),
                                                        "note": "v0.9.5 본문 사진·문단 배치·여행 코스 기준 반영"}},
                                           ensure_ascii=False, indent=1))
    try:
        music.mark_produced(a.job)
    except Exception as e:  # noqa: BLE001
        print(f"추천곡 기록 맞춤 실패(원고 저장은 완료): {e}")
    with db.tx() as c:
        c.execute("UPDATE jobs SET updated_at=? WHERE id=?", (db.now(), a.job))
    print(json.dumps({"saved_version": v, "source": "claude", "backup": str(bdir), "stored": out.name}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
