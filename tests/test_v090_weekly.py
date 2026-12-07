"""v0.9.0 Phase 4 — 주간 AI 뉴스 주차 게이트(app/production/weekly.py).

스펙 05_validation/weekly_integration.md: 토요일 09:00 KST 기준, 주차 ID, 실행 중·완료·복구 필요는 비활성, 실패·취소는 같은 주차 재시도,
놓친 주차 자동 소급 없음, DB UNIQUE 로 중복 생성 금지, lease 만료 → 복구 필요(자동 재개 없음), 시계를 되돌려도 완료 주차 재생성 없음.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from test_backend import C, codex  # noqa: F401 — 임시 데이터 폴더·앱 초기화, 모의 Codex
from app import db
from app.production import weekly
from app.production.weekly import KST, WeeklyBusy


def _clear():
    with db.tx() as c:
        c.execute("DELETE FROM weekly_runs")


@pytest.fixture(autouse=True)
def _clean():
    _clear()
    yield
    _clear()


def t(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=KST)


def job(jid: int, w: dict) -> dict:
    """weekly.begin 에 넘길 작업(게이트가 작업 extra 에 적는 주차·실행 ID 와 같은 모양)"""
    import json
    return {"id": jid, "extra": json.dumps({"weekly": {"week_id": w["week_id"], "run_id": w["run_id"]}})}


@pytest.mark.parametrize("now,week", [
    ("2026-12-05 09:00:00", "2026-12-05"),   # 토요일 09:00 정각부터 새 주차
    ("2026-12-05 08:59:59", "2026-11-28"),   # 직전까지는 지난 주차
    ("2026-12-04 23:00:00", "2026-11-28"),   # 금요일
    ("2026-12-06 10:00:00", "2026-12-05"),   # 일요일
    ("2026-12-11 23:59:59", "2026-12-05"),
])
def test_slot_saturday_0900_kst(now, week):
    wid, start, r, nxt = weekly.slot(t(now))
    assert wid == week and r - start == timedelta(days=7) and nxt - r == timedelta(days=7)
    assert r.weekday() == 5 and (r.hour, r.minute) == (9, 0)


def test_slot_uses_kst_not_pc_timezone():
    # UTC 2026-12-05 00:00 = KST 09:00 (토)
    assert weekly.slot(datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc))[0] == "2026-12-05"
    assert weekly.slot(datetime(2026, 12, 4, 23, 59, tzinfo=timezone.utc))[0] == "2026-11-28"
    with pytest.raises(ValueError):
        weekly.slot(datetime(2026, 12, 5, 9, 0))  # timezone 없는 시각 거부


def test_claim_once_per_week_and_retry_after_failure():
    now = t("2026-12-05 09:30:00")
    assert weekly.status(now)["available"] is True
    a = weekly.claim(101, now)
    assert a["week_id"] == "2026-12-05"
    st = weekly.status(now)
    assert st["state"] == "reserved" and st["available"] is False  # v0.9.1: 만들어 둠(제작 전)도 새로 만들 수 없음
    with pytest.raises(WeeklyBusy):
        weekly.claim(102, now)  # 동시 클릭·두 번째 요청
    assert not weekly.finish(a["week_id"], a["run_id"], "failed", now=now)  # 제작을 시작하지 않은 예약은 결과 기록 대상 아님
    weekly.begin(job(101, a), now)
    assert weekly.status(now)["state"] == "running"
    with pytest.raises(WeeklyBusy):
        weekly.claim(102, now)
    assert weekly.finish(a["week_id"], a["run_id"], "failed", "검증 실패", now=now)
    assert weekly.status(now)["available"] is True  # 실패 → 같은 주차 다시 시도
    b = weekly.claim(103, now + timedelta(minutes=5))
    assert weekly.status(now)["attempts"] == 2
    with pytest.raises(WeeklyBusy):
        weekly.begin(job(101, a), now + timedelta(minutes=6))  # 이전 시도 작업은 실행 권한 없음
    weekly.begin(job(103, b), now + timedelta(minutes=6))
    assert not weekly.finish(a["week_id"], a["run_id"], "success", now=now + timedelta(minutes=7))  # 이전 실행 ID 로는 바꿀 수 없음
    assert weekly.finish(b["week_id"], b["run_id"], "success", now=now + timedelta(minutes=7))
    st = weekly.status(now + timedelta(days=2))
    assert st["state"] == "success" and st["available"] is False and st["next_at"].startswith("2026-12-12T09:00")
    with pytest.raises(WeeklyBusy):
        weekly.claim(104, now + timedelta(days=3))
    # 다음 주 토요일 09:00 부터 새 주차
    assert weekly.status(t("2026-12-12 09:00:00"))["available"] is True
    # 시계를 되돌려도 완료한 주차는 다시 만들지 않음
    with pytest.raises(WeeklyBusy):
        weekly.claim(105, t("2026-12-06 12:00:00"))


def test_db_unique_blocks_duplicate_rows():
    weekly.claim(201, t("2026-12-05 10:00:00"))
    with pytest.raises(sqlite3.IntegrityError):
        with db.tx() as c:
            c.execute("INSERT INTO weekly_runs(category, week_id, state, created_at, updated_at) VALUES('ai_info','2026-12-05','running','x','x')")


def test_lease_expiry_needs_recovery_not_auto_resume():
    now = t("2026-12-05 10:00:00")
    a = weekly.claim(301, now)
    weekly.begin(job(301, a), now, lease_min=30)
    assert weekly.heartbeat(a["week_id"], a["run_id"], now + timedelta(minutes=20), lease_min=30)
    later = now + timedelta(minutes=80)  # 마지막 갱신(20분) + 30분 지남
    st = weekly.status(later)
    assert st["state"] == "recovery_required" and st["available"] is False and "복구" in st["message"]
    with pytest.raises(WeeklyBusy):
        weekly.claim(302, later)
    assert not weekly.finish(a["week_id"], a["run_id"], "success", now=later)  # 만료된 실행은 성공 처리 안 됨
    st = weekly.recover(a["week_id"], "결과 폴더 확인", now=later)
    assert st["state"] == "failed" and st["available"] is True
    weekly.claim(303, later)
    assert weekly.status(later)["attempts"] == 2


def test_missed_weeks_are_not_backfilled():
    st = weekly.status(t("2026-12-19 10:00:00"))
    assert st["week_id"] == "2026-12-19" and st["available"] is True
    assert db.q1("SELECT COUNT(*) n FROM weekly_runs")["n"] == 0  # 지난 주차(12-05·12-12)를 만들지 않음


# ───────────────────────── API·작업 흐름(모의 Codex)

def test_weekly_api_start_once_and_codex_result(codex, tmp_path):
    st = C.get("/api/weekly/ai_info").json()
    assert st["available"] is True and st["state"] is None
    r = C.post("/api/weekly/ai_info/start", json={})
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["category_id"] == "ai_info" and job["extra"]["production"]["spec_id"] == "ai_info@1.0"
    assert job["extra"]["weekly"]["week_id"] == st["week_id"] and job["title"].endswith(st["week_id"])
    from app.production.history import week_label
    assert week_label(st["week_id"]) in job["title"]
    # 제작 자료: 주차·기간(앱이 정함)과 이전 주차 원고(중복 사건 방지)
    assert C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"}).status_code == 200
    from app import db, package
    run = db.jload(db.q1("SELECT gen_state FROM jobs WHERE id=?", (jid,))["gen_state"])["run"]
    h = (package.run_dir(jid, run) / "자료" / "08_기존글_중복확인.md").read_text(encoding="utf-8")
    assert week_label(st["week_id"]) in h and st["period_start"] in h and "이전 주차 원고" in h
    assert C.get("/api/weekly/ai_info").json()["state"] == "reserved"  # v0.9.1: 만들어 둠 — 제작 전
    # 같은 주차 두 번째 시작 → 409, 작업도 새로 만들지 않음
    n = len(C.get("/api/jobs").json())
    assert C.post("/api/weekly/ai_info/start", json={}).status_code == 409
    assert len(C.get("/api/jobs").json()) == n
    # Codex 실패 → 같은 주차 다시 시도 가능
    codex.setenv("MOCK_CODEX_MODE", "auth")  # 로그인 오류로 실패
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).status_code == 200
    from test_backend import _wait_codex
    _wait_codex(jid)
    st = C.get("/api/weekly/ai_info").json()
    assert st["state"] == "failed" and st["available"] is True, st
    r2 = C.post("/api/weekly/ai_info/start", json={})
    assert r2.status_code == 200 and r2.json()["job_id"] != jid  # 이전 실패 작업·산출물은 그대로 두고 새 작업
    assert C.get(f"/api/jobs/{jid}").status_code == 200
    assert C.get("/api/weekly/ai_info").json()["attempts"] == 2
    # v0.9.1: 이전 실패 작업은 새 제작 권한이 없음(오래된 실행 ID) — 주차 기록도 그대로
    codex.setenv("MOCK_CODEX_MODE", "ok")
    old = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    assert old.status_code == 409 and "실행 권한" in old.json()["detail"], old.text
    assert C.get("/api/weekly/ai_info").json()["state"] == "reserved"


def test_weekly_category_cards_and_regular_create_blocked():
    """09 는 홈 카드 → 주간 게이트로만. v0.9.1(FIX-04): 일반 작업 생성 API 로는 만들 수 없다(작업·주차 기록 모두 생기지 않음)."""
    ids = [c["id"] for c in C.get("/api/categories").json()]
    assert {"ai_study", "ai_info", "dev_log"} <= set(ids)
    assert C.get("/api/categories-planned").json() == []
    n = len(C.get("/api/jobs").json())
    for body in ({"category_id": "ai_info"}, {"category_id": "ai_info", "title": "우회", "is_test": True}, {"category_id": "ai_info", "engine": "spec"}):
        r = C.post("/api/jobs", json=body)
        assert r.status_code == 409 and "주차" in r.json()["detail"], r.text
    assert len(C.get("/api/jobs").json()) == n
    assert db.q1("SELECT COUNT(*) n FROM weekly_runs")["n"] == 0
    assert C.post("/api/jobs", json={"category_id": "ai_study", "is_test": True}).status_code == 200  # 다른 새 카테고리는 그대로


# ───────────────────────── DB 7 → 8(주간 기록 표만 추가 — 기존 작업·원고·게시 상태 그대로)
def test_db_upgrade_v7_to_v8_keeps_data(tmp_path):
    p = tmp_path / "v7.db"
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    for s in (db._statements(db.SCHEMA) + db._statements(db.SCHEMA_V4) + db._statements(db.SCHEMA_V5)
              + db._statements(db.SCHEMA_V6) + db._statements(db.SCHEMA_V7)):
        c.execute(s)
    db._migrate(c)
    c.execute("INSERT INTO jobs(category_id, title, publish_status, created_at, updated_at) VALUES('restaurant','기존 작업','게시 완료','x','x')")
    c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(1,1,1,'work','기존 원고','x')")
    c.execute("PRAGMA user_version = 7")
    c.commit()
    assert "weekly_runs" not in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    db.upgrade(c, 7)
    assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 9  # v1.0.0: DB 9(표 추가만 — 주간 기록 표는 그대로)
    assert "weekly_runs" in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tuple(c.execute("SELECT title, publish_status FROM jobs").fetchone()) == ("기존 작업", "게시 완료")
    assert c.execute("SELECT manuscript FROM drafts").fetchone()[0] == "기존 원고"
    db.upgrade(c, 8)  # 다시 실행해도 안전
    c.close()
