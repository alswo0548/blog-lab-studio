"""v0.9.1 FIX-04 — 주간 AI 뉴스 게이트·실행 보호(독립 검수 P1).

검수에서 재현된 우회: /api/weekly/ai_info/start 후 /api/jobs(category_id=ai_info) 두 번 → 주차 기록 없는 작업 2개.
여기서는 우회 차단, 실행 직전 주차·실행 ID 검증, 예약(제작 전)과 제작 중 구분, 완료 주차 재제작 차단, 이전 시도 작업 권한 박탈,
부분 수정 허용, heartbeat 실제 연결, 앱 재시작 정리, 토요일 09:00 경계, 주차 전환, 동시 실행을 직접 검사한다.
"""
from __future__ import annotations

import json
import threading
import time as _time
from datetime import datetime, timedelta

import pytest

from test_backend import C, _wait_codex, codex  # noqa: F401
from app import codex_flow, db
from app.production import weekly
from app.production.weekly import KST, WeeklyBusy


@pytest.fixture(autouse=True)
def _clean():
    with db.tx() as c:
        c.execute("DELETE FROM weekly_runs")
    yield
    with db.tx() as c:
        c.execute("DELETE FROM weekly_runs")


def t(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=KST)


def fake(jid: int, w: dict) -> dict:
    return {"id": jid, "extra": json.dumps({"weekly": {"week_id": w["week_id"], "run_id": w["run_id"]}})}


def row():
    return db.q1("SELECT * FROM weekly_runs")


def gate():
    r = C.post("/api/weekly/ai_info/start", json={})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


# ───────────────────────── 일반 생성 우회 차단(검수 재현 경로)

def test_reproduced_bypass_is_blocked():
    jid = gate()  # 1) 게이트 — 200
    n = len(C.get("/api/jobs").json())
    for _ in range(2):  # 2)·3) 일반 생성 API 두 번 — 이제 409, 작업 생기지 않음
        r = C.post("/api/jobs", json={"category_id": "ai_info"})
        assert r.status_code == 409, r.text
    assert len(C.get("/api/jobs").json()) == n
    assert db.q1("SELECT COUNT(*) n FROM jobs WHERE category_id='ai_info' AND id>?", (jid,))["n"] == 0
    assert db.q1("SELECT COUNT(*) n FROM weekly_runs")["n"] == 1 and row()["job_id"] == jid


def test_legacy_ai_info_job_without_weekly_cannot_start_new_production(codex):
    """게이트 밖에서 만들어진 09 작업(이전 버전 우회로 생긴 작업)은 열람은 되지만 새 제작은 거절, 주차 기록도 만들지 않음."""
    with db.tx() as c:
        cur = c.execute("INSERT INTO jobs(category_id, title, is_test, extra, uid, mode, created_at, updated_at) VALUES('ai_info','우회 작업',1,'{}',?,?,?,?)",
                        (db.new_uid(), "codex", db.now(), db.now()))
        jid = cur.lastrowid
    assert C.get(f"/api/jobs/{jid}").status_code == 200
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    assert r.status_code == 409 and "게이트" in r.json()["detail"]
    assert row() is None


# ───────────────────────── 예약(제작 전) ↔ 제작 중 구분, 실행 직전 검증

def test_reserved_is_not_running_and_begin_checks_ids():
    now = t("2026-12-05 10:00:00")
    w = weekly.claim(11, now)
    st = weekly.status(now)
    assert st["state"] == "reserved" and st["state_label"].startswith("만들어 둠") and not st["available"]
    assert row()["lease_until"] is None  # 제작 전에는 lease 없음(오래 열어 둬도 ‘복구 필요’로 바뀌지 않음)
    assert weekly.status(now + timedelta(days=5))["state"] == "reserved"
    with pytest.raises(WeeklyBusy, match="게이트"):
        weekly.begin({"id": 11, "extra": "{}"}, now)
    with pytest.raises(WeeklyBusy, match="실행 권한"):
        weekly.begin(fake(11, {**w, "run_id": "0" * 16}), now)  # 다른 실행 ID
    with pytest.raises(WeeklyBusy, match="실행 권한"):
        weekly.begin(fake(12, w), now)  # 다른 작업이 같은 ID 를 들고 옴
    b = weekly.begin(fake(11, w), now)
    assert weekly.status(now)["state"] == "running" and row()["lease_until"] == b["lease_until"]
    with pytest.raises(WeeklyBusy, match="이미 제작 중"):
        weekly.begin(fake(11, w), now)  # 같은 작업 두 번째 실행
    assert weekly.unbegin(w["week_id"], w["run_id"], now)  # 프로세스 시작 실패 → 만들어 둠으로
    assert weekly.status(now)["state"] == "reserved"
    assert not weekly.unbegin(w["week_id"], w["run_id"], now)  # 두 번 되돌리지 않음
    weekly.begin(fake(11, w), now)


def test_success_week_blocks_new_production_and_new_week():
    now = t("2026-12-05 10:00:00")
    w = weekly.claim(21, now)
    weekly.begin(fake(21, w), now)
    assert weekly.finish(w["week_id"], w["run_id"], "success", now=now)
    with pytest.raises(WeeklyBusy, match="이미 완료"):
        weekly.begin(fake(21, w), now + timedelta(hours=1))  # 완료 작업으로 새 제작 금지
    with pytest.raises(WeeklyBusy):
        weekly.claim(22, now + timedelta(hours=1))
    assert not weekly.finish(w["week_id"], w["run_id"], "failed", now=now + timedelta(hours=2))  # 끝난 실행 상태 변경 금지
    assert not weekly.heartbeat(w["week_id"], w["run_id"], now + timedelta(hours=2))
    assert row()["state"] == "success"


def test_failed_attempt_job_loses_rights_to_retry_job():
    now = t("2026-12-05 10:00:00")
    a = weekly.claim(31, now)
    weekly.begin(fake(31, a), now)
    weekly.finish(a["week_id"], a["run_id"], "failed", "검증 실패", now=now)
    with pytest.raises(WeeklyBusy, match="실패"):
        weekly.begin(fake(31, a), now)  # 실패한 시도 작업은 같은 실행 ID 로 다시 제작하지 않음(홈에서 다시 시도)
    b = weekly.claim(32, now + timedelta(minutes=1))
    with pytest.raises(WeeklyBusy, match="실행 권한"):
        weekly.begin(fake(31, a), now + timedelta(minutes=2))
    weekly.begin(fake(32, b), now + timedelta(minutes=2))
    assert not weekly.heartbeat(a["week_id"], a["run_id"], now + timedelta(minutes=3))  # 오래된 실행 ID heartbeat 무시
    assert not weekly.finish(a["week_id"], a["run_id"], "success", now=now + timedelta(minutes=3))
    r = row()
    assert r["job_id"] == 32 and r["run_id"] == b["run_id"] and r["state"] == "running" and r["attempts"] == 2
    hist = json.loads(r["history"])
    assert hist[-1]["job_id"] == 31 and hist[-1]["state"] == "failed" and hist[-1]["run_id"] == a["run_id"]


# ───────────────────────── 토요일 09:00 KST 경계·주차 전환

def test_saturday_0900_boundary_and_week_rollover():
    before = t("2026-12-05 08:59:59")
    w = weekly.claim(41, before)
    assert w["week_id"] == "2026-11-28"
    weekly.begin(fake(41, w), before)  # 같은 주차 안에서는 시작 가능
    weekly.finish(w["week_id"], w["run_id"], "success", now=before)
    at = t("2026-12-05 09:00:00")
    st = weekly.status(at)
    assert st["week_id"] == "2026-12-05" and st["available"] and st["state"] is None  # 09:00 정각에 새 주차
    with pytest.raises(WeeklyBusy):
        weekly.claim(42, t("2026-12-05 08:59:59"))  # 경계 1초 전은 지난 주차(이미 완료)
    assert weekly.claim(43, at)["week_id"] == "2026-12-05"


def test_reserved_job_from_last_week_cannot_start_after_rollover():
    w = weekly.claim(51, t("2026-12-05 08:59:00"))
    assert w["week_id"] == "2026-11-28"
    with pytest.raises(WeeklyBusy, match="지난 주차"):
        weekly.begin(fake(51, w), t("2026-12-05 09:00:00"))  # 경계를 넘긴 예약 작업은 소급 제작 안 함
    assert weekly.status(t("2026-12-05 09:00:00"))["available"]  # 새 주차는 따로 만들 수 있음
    w2 = weekly.claim(52, t("2026-12-05 09:00:00"))
    assert w2["week_id"] == "2026-12-05"
    weekly.begin(fake(52, w2), t("2026-12-05 09:00:01"))
    assert db.q1("SELECT COUNT(*) n FROM weekly_runs")["n"] == 2  # 지난 주차 예약 기록은 그대로 남음(자동 처리 없음)


def test_claim_boundary_exact_second():
    assert weekly.claim(61, t("2026-12-05 08:59:59"))["week_id"] == "2026-11-28"
    assert weekly.claim(62, t("2026-12-05 09:00:00"))["week_id"] == "2026-12-05"
    with pytest.raises(WeeklyBusy):
        weekly.claim(63, t("2026-12-11 23:59:59"))  # 같은 주차 끝까지 막힘
    assert weekly.claim(64, t("2026-12-12 09:00:00"))["week_id"] == "2026-12-12"


# ───────────────────────── 동시 실행

def test_concurrent_claims_only_one_wins():
    now = t("2026-12-05 10:00:00")
    ok, busy, barrier = [], [], threading.Barrier(8)

    def go(i):
        barrier.wait()
        try:
            ok.append(weekly.claim(700 + i, now))
        except WeeklyBusy:
            busy.append(i)
    th = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [x.start() for x in th]
    [x.join() for x in th]
    assert len(ok) == 1 and len(busy) == 7
    assert db.q1("SELECT COUNT(*) n FROM weekly_runs")["n"] == 1


def test_concurrent_begin_only_one_runs():
    now = t("2026-12-05 10:00:00")
    w = weekly.claim(71, now)
    ok, busy, barrier = [], [], threading.Barrier(6)

    def go():
        barrier.wait()
        try:
            ok.append(weekly.begin(fake(71, w), now))
        except WeeklyBusy:
            busy.append(1)
    th = [threading.Thread(target=go) for _ in range(6)]
    [x.start() for x in th]
    [x.join() for x in th]
    assert len(ok) == 1 and len(busy) == 5 and row()["state"] == "running"


def test_concurrent_gate_api_creates_one_job():
    n = db.q1("SELECT COUNT(*) n FROM jobs WHERE category_id='ai_info'")["n"]
    codes, barrier = [], threading.Barrier(5)

    def go():
        barrier.wait()
        codes.append(C.post("/api/weekly/ai_info/start", json={}).status_code)
    th = [threading.Thread(target=go) for _ in range(5)]
    [x.start() for x in th]
    [x.join() for x in th]
    assert sorted(codes).count(200) == 1 and all(c in (200, 409) for c in codes), codes
    assert db.q1("SELECT COUNT(*) n FROM jobs WHERE category_id='ai_info'")["n"] == n + 1


# ───────────────────────── 재시작·lease·heartbeat·복구

def test_restart_reconcile_running_without_process():
    now = t("2026-12-05 10:00:00")
    # 원고가 없는 작업 ID — 전체 테스트에서는 공유 DB 에 다른 테스트의 실제 작업(원고 있음)이 쌓이므로 쓰이지 않는 번호로
    jid = (db.q1("SELECT MAX(id) m FROM jobs")["m"] or 0) + 100000
    w = weekly.claim(jid, now)
    weekly.begin(fake(jid, w), now)
    assert weekly.reconcile_startup(lambda j: j == jid, now) == []  # 실제로 실행 중이면 그대로
    assert row()["state"] == "running"
    assert weekly.reconcile_startup(lambda jid: False, now) == [w["week_id"]]  # 앱 재시작 후 실행 중인 Codex 없음
    r = row()
    assert r["state"] == "recovery_required" and "다시 시작" in r["message"] and r["lease_until"] is None
    assert not weekly.finish(w["week_id"], w["run_id"], "success", now=now)  # 늦게 도착한 결과로 자동 완료 안 됨
    with pytest.raises(WeeklyBusy, match="복구"):
        weekly.begin(fake(jid, w), now)
    with pytest.raises(WeeklyBusy, match="원고가 없어"):
        weekly.confirm(w["week_id"], now)  # 빈 작업을 완료로 확정하지 않음
    st = weekly.recover(w["week_id"], "확인함", now)
    assert st["available"] and st["state"] == "failed"


def test_reconcile_keeps_reserved_and_finished():
    now = t("2026-12-05 10:00:00")
    weekly.claim(91, now)
    assert weekly.reconcile_startup(lambda jid: False, now) == []
    assert row()["state"] == "reserved"


def test_confirm_after_recovery_needs_imported_draft():
    now = t("2026-12-05 10:00:00")
    with db.tx() as c:
        jid = c.execute("INSERT INTO jobs(category_id, title, is_test, extra, uid, mode, created_at, updated_at) VALUES('ai_info','확정 시험',1,'{}',?,?,?,?)",
                        (db.new_uid(), "codex", db.now(), db.now())).lastrowid
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,1,1,'codex','원고',?)", (jid, db.now()))
    w = weekly.claim(jid, now)
    weekly.begin(fake(jid, w), now)
    weekly.finish(w["week_id"], w["run_id"], "recovery_required", "결과 확인 필요", now=now)
    assert weekly.confirm(w["week_id"], now)["state"] == "success"
    with pytest.raises(WeeklyBusy):
        weekly.claim(jid + 1, now)


def test_heartbeat_extends_lease_and_expired_lease_stops_it():
    now = t("2026-12-05 10:00:00")
    w = weekly.claim(101, now)
    weekly.begin(fake(101, w), now, lease_min=10)
    for m in (8, 16, 24):  # 갱신이 이어지면 처음 lease(10분)를 넘겨도 제작 중
        assert weekly.heartbeat(w["week_id"], w["run_id"], now + timedelta(minutes=m), lease_min=10)
        assert weekly.status(now + timedelta(minutes=m + 1))["state"] == "running"
    assert not weekly.heartbeat(w["week_id"], w["run_id"], now + timedelta(minutes=40), lease_min=10)  # 갱신이 끊겼다 돌아옴
    assert row()["state"] == "recovery_required"


def test_heartbeat_thread_is_wired_to_real_codex_run(codex, monkeypatch):
    """codex_flow 가 실제 실행 중에 heartbeat 를 돌리는지(모의 Codex ‘hang’) — lease·heartbeat_at 이 실행 중 갱신된다."""
    monkeypatch.setattr(weekly, "HEARTBEAT_SEC", 0.2)
    codex.setenv("MOCK_CODEX_MODE", "hang")
    jid = gate()
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).status_code == 200
    first = row()["heartbeat_at"]
    assert row()["state"] == "running"
    seen = set()
    for _ in range(40):
        _time.sleep(0.1)
        seen.add(row()["heartbeat_at"])
    # 초 단위 기록이라 2초 이상 지켜보면 갱신된 시각이 보인다
    for _ in range(30):
        if len(seen | {first}) > 1:
            break
        _time.sleep(0.1)
        seen.add(row()["heartbeat_at"])
    assert len(seen | {first}) > 1, "heartbeat 가 실행 중 갱신되지 않음"
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()
    assert c["kill_confirmed"] is True
    assert _wait_codex(jid)["run"]["state"] == "cancelled"
    assert row()["state"] == "cancelled" and weekly.status()["available"]  # 취소 → 같은 주차 다시 시도 가능


# ───────────────────────── API 흐름(모의 Codex)

def test_api_launch_failure_returns_to_reserved(codex, monkeypatch):
    jid = gate()

    def boom(*a, **k):
        raise RuntimeError("시작 실패(시험)")
    monkeypatch.setattr(codex_flow, "_start_run", boom)
    with pytest.raises(RuntimeError):
        C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    assert row()["state"] == "reserved" and row()["job_id"] == jid  # 같은 작업으로 다시 시작 가능
    monkeypatch.undo()


def test_api_success_then_duplicate_blocked_and_revision_allowed(codex):
    jid = gate()
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).status_code == 200
    run = _wait_codex(jid)["run"]
    st = C.get("/api/weekly/ai_info").json()
    assert st["state"] in ("success", "recovery_required"), (run["state"], st)
    if st["state"] == "recovery_required":  # 모의 결과가 검수 필요로 끝난 경우 사용자 확정 경로
        assert C.post("/api/weekly/ai_info/confirm", json={"week_id": st["week_id"]}).status_code == 200
    assert C.get("/api/weekly/ai_info").json()["state"] == "success"
    # 성공한 같은 주차: 게이트·일반 생성·같은 작업 새 제작 모두 거절, 작업 수 그대로
    n = db.q1("SELECT COUNT(*) n FROM jobs")["n"]
    assert C.post("/api/weekly/ai_info/start", json={}).status_code == 409
    assert C.post("/api/jobs", json={"category_id": "ai_info"}).status_code == 409
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    assert r.status_code == 409 and "이미 완료" in r.json()["detail"]
    assert db.q1("SELECT COUNT(*) n FROM jobs")["n"] == n
    # 부분 수정은 주차 기록과 무관하게 허용(새 주차 생성과 구분) — 실행 직전 주차 검사를 거치지 않는다
    called = {}

    def fake_run(job, model, effort, st_all, which, before, gs):
        called["kind"] = gs.get("kind")
        return {"ok": True}
    import app.codex_flow as cf
    orig = cf._start_run
    cf._start_run = fake_run
    try:
        with db.tx() as c:
            gs = json.loads(db.q1("SELECT gen_state FROM jobs WHERE id=?", (jid,))["gen_state"] or "{}")
            gs.update(kind="revision", state="waiting")
            c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (json.dumps(gs), jid))
        r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current"})
        assert r.status_code == 200, r.text
        assert called["kind"] == "revision"
    finally:
        cf._start_run = orig
    assert C.get("/api/weekly/ai_info").json()["state"] == "success"  # 수정 요청은 주차 상태를 바꾸지 않음
    assert C.get(f"/api/jobs/{jid}").status_code == 200  # 열람 그대로


def test_api_delete_reserved_job_releases_week():
    jid = gate()
    assert C.post("/api/weekly/ai_info/start", json={}).status_code == 409
    assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").status_code == 200
    st = C.get("/api/weekly/ai_info").json()
    assert st["state"] == "cancelled" and st["available"]
    jid2 = gate()
    assert jid2 != jid and row()["attempts"] == 2


def test_lifespan_wires_restart_reconcile():
    """앱 시작(lifespan)에 재시작 정리가 실제로 연결되어 있는지 — 동작 자체는 test_restart_reconcile_* 에서 검사."""
    import inspect
    from app import main
    src = inspect.getsource(main.lifespan)
    assert "reconcile_startup(codex_runner.is_running)" in src
    assert src.index("restore_guards") < src.index("reconcile_startup")  # 보호 기록을 되살린 뒤(실행 중 판단이 정확할 때) 정리
