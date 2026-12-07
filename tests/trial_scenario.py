"""v0.9.3 TRIAL-01 격리 시나리오(테스트 보조 — pytest가 직접 모으지 않음). test_v093_trial_isolation.py가 하위 프로세스로 실행한다.

    python tests/trial_scenario.py seed  <가상 운영 data> <가상 블로그 폴더> <가상 GIF 저장 폴더>   (BLOGLAB_DATA=가상 운영 data)
    python tests/trial_scenario.py trial <결과 JSON>                                              (BLOGLAB_DATA=복사본, BLOGLAB_TRIAL=1)
    python tests/trial_scenario.py again <결과 JSON>                                              (재시작 후 격리 유지 확인)

실제 운영 data·실제 블로그 폴더는 쓰지 않는다(모두 pytest 임시 폴더). 실제 Codex 호출 없음.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BLOGLAB_PRODUCTION_SPEC", "0")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402  (실사용 모드면 여기서 시작 검사·쓰기 검사)
from app import db, trial  # noqa: E402
from app.config import DATA, load_settings, results_root, save_settings  # noqa: E402

BASE = "http://127.0.0.1:8765"


def seed(blog: Path, gifd: Path) -> dict:
    with TestClient(app, base_url=BASE) as c:
        j = c.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] 격리 확인", "is_test": True}).json()
        jid, uid = j["id"], j["uid"]
        assert c.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": "운영 원고 1판\n\n본문"}).status_code == 200
        res = results_root() / uid
        th = res / "1편" / "썸네일" / "썸네일_1편.png"
        th.parent.mkdir(parents=True)
        th.write_bytes(b"\x89PNG prod thumbnail")
        img = res / "1편" / "이미지" / "본문_1.jpg"
        img.parent.mkdir(parents=True)
        img.write_bytes(b"prod image")
        (res / "1편" / "원고.md").write_text("운영 결과 원고", encoding="utf-8")
        v1 = res / "숏폼" / "v001"
        v1.mkdir(parents=True)
        (v1 / "timeline.json").write_text(json.dumps({"scenes": [], "thumbnails": [{"key": k} for k in "ABCDEF"]}), encoding="utf-8")
        (v1 / "selection.json").write_text(json.dumps({"recommended": "A", "selected": "A"}), encoding="utf-8")
        work_media = DATA / "work" / f"sf_media_{jid}"
        work_media.mkdir(parents=True)
        (work_media / "clip.txt").write_text("임시", encoding="utf-8")
        now = db.now()
        with db.tx() as x:
            x.execute("INSERT INTO thumbnails(job_id, part, params, file, source, name, created_at) VALUES(?,?,?,?,?,?,?)",
                      (jid, 1, "{}", str(th), "work", "썸네일_1편.png", now))
            x.execute("INSERT INTO result_files(job_id, part, kind, name, path, source, created_at) VALUES(?,?,?,?,?,?,?)",
                      (jid, 1, "image", "본문_1.jpg", str(img), "work", now))
            x.execute("INSERT INTO shortforms(job_id, state, current_version, media_dir, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                      (jid, "done", 1, str(work_media), now, now))
            x.execute("INSERT INTO shortform_versions(job_id, version, kind, dir, recommended, selected, created_at) VALUES(?,?,?,?,?,?,?)",
                      (jid, 1, "create", str(v1), "A", "A", now))
            x.execute("INSERT INTO folder_links(job_id, path, state, created_at, updated_at) VALUES(?,?,?,?,?)",
                      (jid, str(blog), "linked", now, now))
            ex = db.jload(x.execute("SELECT extra FROM jobs WHERE id=?", (jid,)).fetchone()[0])
            ex["saved_dir"] = str(res / "1편")  # JSON 안 경로
            x.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
        (res / "숏폼" / "current.json").write_text(json.dumps({"job_id": jid, "version": 1, "dir": str(v1), "selected": "A"},
                                                             ensure_ascii=False), encoding="utf-8")
        blog.mkdir(parents=True, exist_ok=True)
        (blog / "원고.txt").write_text("블로그 폴더 원본", encoding="utf-8")
        gifd.mkdir(parents=True, exist_ok=True)
        (gifd / "기존.gif").write_bytes(b"GIF89a prod")
        save_settings({"gif_tool_dir": str(gifd), "blog_root": str(blog.parent)})
    return {"job_id": jid, "uid": uid}


def _try(fn) -> str:
    try:
        fn()
        return "allowed"
    except trial.TrialBlocked:
        return "blocked"
    except OSError as e:
        return f"oserror:{e}"


def run_trial(src: Path, blog: Path, gifd: Path, jid: int) -> dict:
    out: dict = {"active": trial.active()}
    with TestClient(app, base_url=BASE) as c:
        out["health_trial"] = c.get("/api/health").json().get("trial")
        # 1) 숏폼 썸네일 변경
        r = c.post(f"/api/jobs/{jid}/shortform/select", json={"key": "C"})
        out["select"] = r.status_code
        v = db.q1("SELECT dir, selected FROM shortform_versions WHERE job_id=?", (jid,))
        out["sf_dir_in_trial"] = trial._inside(trial._real(v["dir"]), trial._real(DATA))
        out["trial_selection"] = json.loads((Path(v["dir"]) / "selection.json").read_text(encoding="utf-8"))["selected"]
        sf = db.q1("SELECT media_dir FROM shortforms WHERE job_id=?", (jid,))
        out["sf_media_in_trial"] = trial._inside(trial._real(sf["media_dir"]), trial._real(DATA))
        # 2) 원고·이미지 수정
        out["draft"] = c.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": "실사용 테스트에서 고친 원고"}).status_code
        t = db.q1("SELECT id, file FROM thumbnails WHERE job_id=? ORDER BY id LIMIT 1", (jid,))
        out["thumb_in_trial"] = trial._inside(trial._real(t["file"]), trial._real(DATA))
        out["thumb_select"] = c.post(f"/api/thumbnails/{t['id']}/select").status_code
        rf = db.q1("SELECT path FROM result_files WHERE job_id=?", (jid,))
        out["result_in_trial"] = trial._inside(trial._real(rf["path"]), trial._real(DATA))
        Path(t["file"]).write_bytes(b"\x89PNG trial edited")  # 복사본 썸네일 파일 직접 수정 — 운영 파일은 그대로여야 함
        Path(rf["path"]).write_bytes(b"trial edited image")
        sv = c.post(f"/api/jobs/{jid}/save-files", json={"photos": False})
        out["save_files"] = sv.status_code
        out["save_dir_in_trial"] = sv.status_code == 200 and trial._inside(trial._real(sv.json()["dir"]), trial._real(DATA))
        # 3) GIF 변환
        st = c.get("/api/gif-tool/settings").json()
        out["gif_out_dir_in_trial"] = bool(st["out_dir"]) and trial._inside(trial._real(st["out_dir"]), trial._real(DATA))
        out["gif_setting_outside"] = c.put("/api/settings", json={"gif_tool_dir": str(gifd)}).status_code
        out["results_setting_outside"] = c.put("/api/settings", json={"results_dir": str(src / "results")}).status_code
        ff = shutil.which("ffmpeg")
        out["ffmpeg"] = bool(ff)
        if ff:
            mp4 = DATA / "tmp" / "sample.mp4"
            subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10", "-t", "1.5",
                            "-pix_fmt", "yuv420p", str(mp4)], check=True)
            up = c.post("/api/gif-tool/upload", files=[("files", ("sample.mp4", mp4.read_bytes(), "video/mp4"))]).json()
            cv = c.post(f"/api/gif-tool/convert/{up['items'][0]['id']}", json={"start": 0, "end": 1, "width": 120, "fps": 5})
            out["gif_convert"] = cv.status_code
            res = c.get("/api/gif-tool/results").json()
            d = Path(c.get("/api/gif-tool/settings").json()["out_dir"])
            out["gif_made_in_trial"] = cv.status_code == 200 and any(d.glob("*.gif")) and trial._inside(trial._real(d), trial._real(DATA))
            out["gif_results"] = len(res.get("items", res if isinstance(res, list) else []))
            # 설정 파일을 직접 고쳐 운영 폴더를 넣어도(화면 설정만 믿지 않음) 백엔드가 막는다
            sp = DATA / "settings.json"
            s = json.loads(sp.read_text(encoding="utf-8"))
            s["gif_tool_dir"] = str(gifd)
            sp.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
            up = c.post("/api/gif-tool/upload", files=[("files", ("sample2.mp4", mp4.read_bytes(), "video/mp4"))]).json()
            out["gif_convert_forced_outside"] = c.post(f"/api/gif-tool/convert/{up['items'][0]['id']}",
                                                       json={"start": 0, "end": 1, "width": 120, "fps": 5}).status_code
            s["gif_tool_dir"] = ""
            sp.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
            # ffmpeg 출력 파일을 복사본 밖으로 — 실행 전에 막음
            out["ffmpeg_out_outside"] = _try(lambda: subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc",
                                                                     "-t", "0.2", str(gifd / "evil.mp4")]))
        # 4) 블로그 연결 폴더 결과 저장·옮기기 차단
        lk = db.q1("SELECT id, path FROM folder_links WHERE job_id=?", (jid,))
        out["link_path_kept"] = lk["path"] == str(blog)  # 읽기 전용 참조로 유지
        e = c.post(f"/api/folders/links/{lk['id']}/export")
        out["export"] = (e.status_code, e.json().get("code"))
        m = c.post("/api/folders/move", json={"confirm": True, "items": [{"src": str(blog), "dst": str(blog.parent / "옮김")}]})
        out["move"] = (m.status_code, m.json().get("code"))
        u = c.post("/api/folders/undo/1")
        out["undo"] = (u.status_code, u.json().get("code"))
        # 직접 쓰기 시도(감사 훅): 운영 data·블로그 폴더·GIF 폴더
        prod_th = src / "results" / db.q1("SELECT uid FROM jobs WHERE id=?", (jid,))["uid"] / "1편" / "썸네일" / "썸네일_1편.png"
        out["direct"] = {
            "open_w_prod": _try(lambda: open(prod_th, "wb").close()),
            "write_text_blog": _try(lambda: (blog / "원고.txt").write_text("x", encoding="utf-8")),
            "remove_blog": _try(lambda: os.remove(blog / "원고.txt")),
            "rename_blog": _try(lambda: os.rename(blog / "원고.txt", blog / "b.txt")),
            "copy_into_gif": _try(lambda: shutil.copyfile(prod_th, gifd / "c.png")),
            "mkdir_prod": _try(lambda: (src / "새폴더").mkdir()),
            "rmtree_blog": _try(lambda: shutil.rmtree(blog)),
            "hardlink_from_prod": _try(lambda: os.link(prod_th, DATA / "tmp" / "linked.png")),
            "sqlite_prod_rw": _try(lambda: __import__("sqlite3").connect(str(src / "blog_lab.db")).close()),
            "read_prod_ok": _try(lambda: prod_th.read_bytes()),
            "write_inside_ok": _try(lambda: (DATA / "tmp" / "ok.txt").write_text("ok", encoding="utf-8")),
        }
        # 5) 시험용 작업 정리·삭제
        cl = c.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true")
        out["cleanup"] = cl.status_code
        dl = c.delete(f"/api/jobs/{jid}?confirm=true&work_done=true")
        out["delete"] = dl.status_code
        out["blocked_log"] = (DATA / "logs" / "trial_blocked.jsonl").is_file()
    return out


def run_again(src: Path, blog: Path) -> dict:
    with TestClient(app, base_url=BASE) as c:
        return {"active": trial.active(), "health_trial": c.get("/api/health").json().get("trial"),
                "open_w_prod": _try(lambda: open(src / "settings.json", "a").close()),
                "write_blog": _try(lambda: (blog / "새.txt").write_text("x", encoding="utf-8")),
                "jobs": c.get("/api/jobs").status_code,
                # 널 장치(subprocess.DEVNULL — Codex 상태 확인·숏폼 렌더·바탕화면 캐릭터가 씀)는 막지 않음, 운영 폴더 안 이름은 그대로 차단
                "devnull_open": _try(lambda: open(os.devnull, "w").close()),
                "devnull_subprocess": _try(lambda: subprocess.run([sys.executable, "-c", "print(1)"], stdin=subprocess.DEVNULL,
                                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)),
                "prod_nul_name": _try(lambda: open(str(src / "nul.txt"), "w").close())}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1]
    if cmd == "seed":
        print("RESULT " + json.dumps(seed(Path(sys.argv[3]), Path(sys.argv[4])), ensure_ascii=False))
    else:
        a = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        fn = run_trial(Path(a["src"]), Path(a["blog"]), Path(a["gif"]), a["job_id"]) if cmd == "trial" else run_again(Path(a["src"]), Path(a["blog"]))
        print("RESULT " + json.dumps(fn, ensure_ascii=False))  # 결과는 화면 출력으로만(복사본 밖에는 쓰지 않음)
