"""v0.9.3 TRIAL-01 — 실사용 테스트 환경이 운영 파일을 건드리지 않는지(가상 운영 폴더·가상 블로그 폴더·가상 GIF 폴더로만 확인).

실제 운영 data·실제 블로그 폴더는 쓰지 않는다. 앱은 하위 프로세스(tests/trial_scenario.py)로 실행해 실제 시작 검사·감사 훅을 그대로 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
sys.path.insert(0, str(ROOT / "tools"))
import trial_env  # noqa: E402
from app import trial  # noqa: E402


def _env(data: Path, trial_mode: bool) -> dict:
    e = {k: v for k, v in os.environ.items() if k not in ("BLOGLAB_DATA", "BLOGLAB_PORT", "BLOGLAB_TRIAL")}
    e.update(BLOGLAB_DATA=str(data), PYTHONIOENCODING="utf-8", BLOGLAB_PRODUCTION_SPEC="0")
    if trial_mode:
        e["BLOGLAB_TRIAL"] = "1"
    return e


def _scenario(data: Path, trial_mode: bool, *args) -> dict:
    r = subprocess.run([PY, str(ROOT / "tests" / "trial_scenario.py"), *map(str, args)], env=_env(data, trial_mode),
                       capture_output=True, text=True, encoding="utf-8", timeout=600, cwd=str(ROOT))
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")), None)
    assert r.returncode == 0 and line, r.stdout[-3000:] + r.stderr[-3000:]
    return json.loads(line[7:])


def _tree(*dirs: Path) -> dict[str, str]:
    """가상 운영 파일 전체(DB 포함) 해시."""
    out = {}
    for d in dirs:
        for p in sorted(d.rglob("*")):
            if p.is_file():
                out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    w = tmp_path_factory.mktemp("trial_world")
    prod, blog, gifd, dst = w / "prod", w / "blog" / "001_국내여행" / "261126_테스트 글", w / "prod_gif", w / "data_trial"
    seeded = _scenario(prod, False, "seed", prod, blog, gifd)
    before = _tree(prod, blog.parent.parent, gifd)
    assert trial_env.main(["--from", str(prod), "--to", str(dst)]) == 0
    args = w / "args.json"
    args.write_text(json.dumps({"src": str(prod), "blog": str(blog), "gif": str(gifd), "job_id": seeded["job_id"]}, ensure_ascii=False),
                    encoding="utf-8")
    return {"w": w, "prod": prod, "blog": blog, "gif": gifd, "dst": dst, "args": args, "before": before, "seed": seeded}


def test_copy_remaps_every_stored_production_path(world):
    info = json.loads((world["dst"] / "TRIAL_INFO.json").read_text(encoding="utf-8"))
    assert info["format"] == 2 and info["complete"] is True and info["left_source_refs"] == [] and info["links_in_copy"] == []
    for col in ("thumbnails.file", "result_files.path", "shortforms.media_dir", "shortform_versions.dir", "jobs.extra"):
        assert info["remapped_db"].get(col) == 1, col  # DB 안 JSON(jobs.extra)까지
    assert info["remapped_files"] >= 1  # 숏폼 current.json
    assert info["external_refs_read_only"]["folder_links.path"] == 1  # 블로그 연결 폴더는 그대로(읽기 전용)
    s = json.loads((world["dst"] / "settings.json").read_text(encoding="utf-8"))
    assert s["gif_tool_dir"] == "" and s["blog_root"] == ""
    c = sqlite3.connect(world["dst"] / "blog_lab.db")
    dirs = [r[0] for r in c.execute("SELECT dir FROM shortform_versions")] + [r[0] for r in c.execute("SELECT file FROM thumbnails")]
    assert all(str(world["dst"]) in d for d in dirs) and c.execute("SELECT path FROM folder_links").fetchone()[0] == str(world["blog"])
    c.close()
    cur = json.loads(next((world["dst"] / "results").rglob("current.json")).read_text(encoding="utf-8"))
    assert cur["dir"].startswith(str(world["dst"]))
    trial.verify(world["dst"])  # 앱 시작 검사 통과


def test_trial_actions_never_touch_production_and_restart_keeps_isolation(world):
    out = _scenario(world["dst"], True, "trial", world["args"])
    assert out["active"] and out["health_trial"]
    # 1) 숏폼 썸네일 변경 — 복사본 selection.json만
    assert out["select"] == 200 and out["trial_selection"] == "C" and out["sf_dir_in_trial"] and out["sf_media_in_trial"]
    # 2) 원고·이미지 수정 — 복사본 결과만
    assert out["draft"] == out["thumb_select"] == out["save_files"] == 200
    assert out["thumb_in_trial"] and out["result_in_trial"] and out["save_dir_in_trial"]
    # 3) GIF 변환 — 시험용 폴더에만, 밖으로 바꾸는 설정은 거부(설정 파일을 직접 고쳐도 백엔드가 거부)
    assert out["gif_out_dir_in_trial"] and out["gif_setting_outside"] == 400 and out["results_setting_outside"] == 400
    if out["ffmpeg"]:
        assert out["gif_convert"] == 200 and out["gif_made_in_trial"] and out["gif_convert_forced_outside"] == 400
        assert out["ffmpeg_out_outside"] == "blocked"
    # 4) 블로그 연결 폴더 결과 저장·옮기기·되돌리기 차단(연결 정보는 읽기 전용으로 유지)
    assert out["link_path_kept"]
    assert out["export"] == out["move"] == out["undo"] == [403, "trial_blocked"]
    d = out["direct"]
    assert all(d[k] == "blocked" for k in d if not k.endswith("_ok")), d  # 열기(쓰기)·삭제·이름 바꾸기·복사·폴더·링크·DB
    assert d["read_prod_ok"] == d["write_inside_ok"] == "allowed"  # 운영은 읽기만, 복사본 안은 쓰기 가능
    # 5) 시험용 작업 정리·삭제
    assert out["cleanup"] == 200 and out["delete"] == 200 and out["blocked_log"]
    # 7) 앱 종료·재시작 후에도 격리
    again = _scenario(world["dst"], True, "again", world["args"])
    assert again["active"] and again["health_trial"] and again["open_w_prod"] == again["write_blog"] == "blocked" and again["jobs"] == 200
    assert again["devnull_open"] == again["devnull_subprocess"] == "allowed" and again["prod_nul_name"] == "blocked"
    # 6) 가상 운영 DB·전체 가상 운영 파일 전후 해시 같음
    after = _tree(world["prod"], world["blog"].parent.parent, world["gif"])
    assert after == world["before"]


# ───────────────────────── 불완전·검사 실패 복사본은 시작하지 않음
def _copy(world, tmp_path, name) -> Path:
    d = tmp_path / name
    assert trial_env.main(["--from", str(world["prod"]), "--to", str(d)]) == 0
    return d


def _refused(d: Path, needle: str):
    with pytest.raises(trial.TrialInvalid) as e:
        trial.verify(d)
    assert needle in str(e.value), str(e.value)


def test_verify_refuses_incomplete_or_broken_copies(world, tmp_path):
    d = _copy(world, tmp_path, "c1")
    ip = d / "TRIAL_INFO.json"
    info = json.loads(ip.read_text(encoding="utf-8"))
    ip.unlink()
    _refused(d, "완성되지 않은")
    ip.write_text(json.dumps({**info, "complete": False}), encoding="utf-8")
    _refused(d, "복사가 끝나지 않은")
    v092 = {k: v for k, v in info.items() if k != "format"}  # v0.9.2 방식(경로 변환 없음)
    ip.write_text(json.dumps(v092), encoding="utf-8")
    _refused(d, "이전 방식")
    ip.write_text(json.dumps({**info, "target": str(tmp_path / "다른곳")}), encoding="utf-8")
    _refused(d, "위치가")
    ip.write_text(json.dumps(info), encoding="utf-8")
    # 운영 경로가 다시 들어감(DB 칸·JSON 파일)
    c = sqlite3.connect(d / "blog_lab.db")
    c.execute("UPDATE shortform_versions SET dir=?", (str(world["prod"] / "results" / "x"),))
    c.commit()
    c.close()
    _refused(d, "shortform_versions.dir")


def test_verify_refuses_leftover_path_in_json_settings_and_corrupt_db(world, tmp_path):
    d = _copy(world, tmp_path, "c2")
    (d / "results" / "남은경로.json").write_text(json.dumps({"dir": str(world["prod"] / "results")}), encoding="utf-8")
    _refused(d, "남은경로.json")
    (d / "results" / "남은경로.json").unlink()
    sp = d / "settings.json"
    s = json.loads(sp.read_text(encoding="utf-8"))
    sp.write_text(json.dumps({**s, "gif_tool_dir": str(world["gif"])}), encoding="utf-8")
    _refused(d, "gif_tool_dir")
    sp.write_text(json.dumps(s), encoding="utf-8")
    trial.verify(d)
    raw = bytearray((d / "blog_lab.db").read_bytes())
    raw[100:4096] = b"\x00" * (4096 - 100)  # 첫 페이지 손상
    (d / "blog_lab.db").write_bytes(bytes(raw))
    with pytest.raises(trial.TrialInvalid):
        trial.verify(d)


def test_verify_refuses_junction_inside_copy(world, tmp_path):
    d = _copy(world, tmp_path, "c3")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(d / "results" / "운영연결"), str(world["prod"] / "results")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    try:
        _refused(d, "정션")
    finally:
        os.rmdir(d / "results" / "운영연결")  # 정션만 지움(가리키는 가상 운영 폴더는 그대로)
    assert (world["prod"] / "results").is_dir()


def test_trial_env_refuses_source_with_junction_and_leaves_no_copy(tmp_path):
    src = tmp_path / "prod"
    src.mkdir()
    c = sqlite3.connect(src / "blog_lab.db")
    c.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, title TEXT)")
    c.commit()
    c.close()
    (tmp_path / "outside").mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(src / "results"), str(tmp_path / "outside")], check=True, capture_output=True)
    try:
        assert trial_env.main(["--from", str(src), "--to", str(tmp_path / "trial")]) == 6
        assert not (tmp_path / "trial").exists() and not list(tmp_path.glob("trial.partial_*"))
    finally:
        os.rmdir(src / "results")


def test_failed_copy_stays_partial_and_app_refuses_to_start(tmp_path, monkeypatch):
    src = tmp_path / "prod"
    src.mkdir()
    c = sqlite3.connect(src / "blog_lab.db")
    c.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, title TEXT)")
    c.commit()
    c.close()
    dst = tmp_path / "trial"
    monkeypatch.setattr(trial_env, "remap_db", lambda *a: {})  # 경로 변환이 빠진 상황(가상) → 잔존 경로 검사에서 실패해야 함
    c = sqlite3.connect(src / "blog_lab.db")
    c.execute("INSERT INTO jobs(title) VALUES(?)", (str(src / "results" / "a.png"),))
    c.commit()
    c.close()
    assert trial_env.main(["--from", str(src), "--to", str(dst)]) == 5
    assert not dst.exists()
    part = next(tmp_path.glob("trial.partial_*"))
    assert not (part / "TRIAL_INFO.json").exists() and (part / "TRIAL_INFO.partial.json").exists()
    # 불완전한 폴더로 실행하면: 앱 불러오기·run.py 모두 시작하지 않음
    r = subprocess.run([PY, "-c", "import app.main"], env=_env(part, True), capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert r.returncode != 0 and "TrialInvalid" in r.stderr
    r = subprocess.run([PY, "run.py", "--no-browser"], env={**_env(part, True), "BLOGLAB_PORT": "8799"}, capture_output=True, text=True,
                       encoding="utf-8", cwd=str(ROOT), timeout=60)
    assert r.returncode == 3 and "시작하지 않습니다" in r.stdout
    assert not (part / "tmp").exists()  # 검사 실패면 아무것도 만들지 않음


def test_trial_flag_on_default_data_is_refused(tmp_path):
    e = _env(ROOT / "data", True)
    e.pop("BLOGLAB_DATA")
    r = subprocess.run([PY, "-c", "import app.main"], env=e, capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert r.returncode != 0 and "TrialInvalid" in r.stderr


def test_external_results_dir_is_not_kept_and_refresh_keeps_old(world, tmp_path):
    d = _copy(world, tmp_path, "c4")
    (d / "내 테스트 결과.txt").write_text("보관", encoding="utf-8")
    assert trial_env.main(["--from", str(world["prod"]), "--to", str(d), "--refresh"]) == 0
    olds = list(tmp_path.glob("c4_old_*"))
    assert len(olds) == 1 and (olds[0] / "내 테스트 결과.txt").exists()  # 지우지 않고 이름만 바꿔 보관
    trial.verify(d)


def test_command_line_split_matches_list2cmdline():
    for a in (["C:/ff/ffmpeg.exe", "-i", "a b.mp4", "-vf", "x=1,y", r"C:\Users\u\새 폴더\out.mp4"], ["ffmpeg", "-", "pipe:1"],
              ["ffmpeg", "-y", 'x"q.mp4'], ["ffmpeg", "", "C:\\a b\\\\"]):
        assert trial._split_cmdline(subprocess.list2cmdline(a)) == a


def test_remap_text_only_whole_root():
    src, dst = r"C:\P\BLOG\data", r"D:\T\data_trial"
    txt = json.dumps({"a": src + r"\results\x.png", "b": src + "_old\\y", "c": "C:/P/BLOG/data/z", "d": src.lower()})
    new, n = trial.remap_text(txt, src, dst)
    v = json.loads(new)
    assert v["a"] == dst + r"\results\x.png" and v["b"] == src + "_old\\y" and v["c"] == "D:/T/data_trial/z" and v["d"] == dst and n == 3


def test_start_trial_bat_sets_trial_flag_and_checks_marker():
    b = (ROOT / "start_trial.bat").read_text(encoding="utf-8")
    assert "BLOGLAB_TRIAL=1" in b and "TRIAL_INFO.json" in b and "--refresh" in b and "run.py %* || goto :fail" in b
    assert "data_trial.partial_*/" in (ROOT / ".gitignore").read_text(encoding="utf-8")
