"""v0.9.2 실사용 테스트 환경 준비(tools/trial_env.py · start_trial.bat) — 운영 데이터는 읽기만, 복사본에서만 위험한 설정을 끈다."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import trial_env  # noqa: E402


def _fake_prod(d: Path, pending_move: bool = False) -> Path:
    d.mkdir(parents=True)
    c = sqlite3.connect(d / "blog_lab.db")
    c.execute("PRAGMA user_version=7")
    c.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, title TEXT)")
    c.execute("INSERT INTO jobs(title) VALUES('운영 작업')")
    c.execute("CREATE TABLE folder_log(id INTEGER PRIMARY KEY, action TEXT, state TEXT)")
    if pending_move:
        c.execute("INSERT INTO folder_log(action, state) VALUES('move','pending')")
    c.commit()
    c.close()
    (d / "settings.json").write_text(json.dumps({"blog_root": r"C:\블로그", "blog_pending_dir": "003", "blog_uploaded_dir": "000",
                                                 "codex_model": "m", "araetoon_dir": r"C:\A"}, ensure_ascii=False), encoding="utf-8")
    (d / "desktop_character.json").write_text(json.dumps({"enabled": True, "autostart": True, "start_with_app": True, "size": 3}), encoding="utf-8")
    (d / "results" / "1").mkdir(parents=True)
    (d / "results" / "1" / "a.txt").write_text("결과", encoding="utf-8")
    (d / "backups").mkdir()
    (d / "backups" / "old.db").write_bytes(b"x")
    (d / ".running").write_text("1")
    return d


def _run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["trial_env.py", *args])
    return trial_env.main()


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_copy_is_read_only_and_disables_outward_settings(tmp_path, monkeypatch):
    src = _fake_prod(tmp_path / "prod")
    before = {p.name: _sha(p) for p in src.iterdir() if p.is_file()}
    dst = tmp_path / "trial"
    assert _run(monkeypatch, "--from", str(src), "--to", str(dst)) == 0
    assert {p.name: _sha(p) for p in src.iterdir() if p.is_file()} == before  # 운영 파일 그대로
    c = sqlite3.connect(dst / "blog_lab.db")
    assert c.execute("SELECT title FROM jobs").fetchall() == [("운영 작업",)] and c.execute("PRAGMA user_version").fetchone()[0] == 7
    c.close()
    s = json.loads((dst / "settings.json").read_text(encoding="utf-8"))
    assert s["blog_root"] == s["blog_pending_dir"] == s["blog_uploaded_dir"] == "" and s["codex_model"] == "m" and s["araetoon_dir"] == r"C:\A"
    dc = json.loads((dst / "desktop_character.json").read_text(encoding="utf-8"))
    assert dc["enabled"] is dc["autostart"] is dc["start_with_app"] is False and dc["size"] == 3
    assert (dst / "results" / "1" / "a.txt").read_text(encoding="utf-8") == "결과"
    assert not (dst / "backups").exists() and not (dst / ".running").exists()
    info = json.loads((dst / "TRIAL_INFO.json").read_text(encoding="utf-8"))
    assert info["source_unchanged"] and info["copy_integrity"] == "ok" and info["disabled_in_copy"]["settings.json"]["blog_root"] == r"C:\블로그"


def test_refuses_overwrite_and_refresh_keeps_old_copy(tmp_path, monkeypatch):
    src = _fake_prod(tmp_path / "prod")
    dst = tmp_path / "trial"
    assert _run(monkeypatch, "--from", str(src), "--to", str(dst)) == 0
    (dst / "내가_만든_것.txt").write_text("테스트 중 만든 자료", encoding="utf-8")
    assert _run(monkeypatch, "--from", str(src), "--to", str(dst)) == 1  # 덮어쓰지 않음
    assert (dst / "내가_만든_것.txt").exists()
    assert _run(monkeypatch, "--from", str(src), "--to", str(dst), "--refresh") == 0
    olds = list(tmp_path.glob("trial_old_*"))
    assert len(olds) == 1 and (olds[0] / "내가_만든_것.txt").exists()  # 지우지 않고 이름만 바꿔 보관
    assert not (dst / "내가_만든_것.txt").exists()


def test_refuses_overlap_and_pending_folder_move(tmp_path, monkeypatch):
    src = _fake_prod(tmp_path / "prod", pending_move=True)
    assert _run(monkeypatch, "--from", str(src), "--to", str(src / "inner")) == 2
    assert _run(monkeypatch, "--from", str(src), "--to", str(tmp_path / "trial")) == 3  # 운영에서 옮기기 진행 중
    assert not (tmp_path / "trial").exists()


def test_trial_does_not_delete_production_startup_shortcut(tmp_path, monkeypatch):
    from app.desktop import manager
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.delenv("BLOGLAB_STARTUP_DIR", raising=False)
    monkeypatch.setenv("BLOGLAB_DATA", str(tmp_path / "data_trial"))
    lnk = manager.shortcut_path()
    assert str(lnk).startswith(str(appdata))
    lnk.parent.mkdir(parents=True)
    lnk.write_bytes(b"production shortcut")
    r = manager.set_autostart(False)
    assert lnk.exists() and r["autostart"] is True and r.get("skipped")  # 운영 바로가기 그대로
    with pytest.raises(Exception):
        manager.set_autostart(True)  # 기존 규칙: 테스트 데이터로는 만들지도 않음


def test_start_trial_bat_uses_separate_data_and_port():
    b = (ROOT / "start_trial.bat").read_text(encoding="utf-8")
    assert 'BLOGLAB_DATA=%~dp0data_trial' in b and 'BLOGLAB_PORT=8777' in b and "tools\\trial_env.py" in b
    assert "8765" not in b.replace("운영 앱(8765)", "").replace("8765,", "")
    assert "data_trial/" in (ROOT / ".gitignore").read_text(encoding="utf-8")
