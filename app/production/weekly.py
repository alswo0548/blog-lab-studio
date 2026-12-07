"""v0.9.0 09 AI 관련정보 — 주간 AI 뉴스 주차 게이트(스펙 reference/weekly_gate.py + 05_validation/weekly_integration.md).

- 기준시각 R = 현재 시각 이하 가장 최근 토요일 09:00 KST(timezone-aware). 주차 ID = R 의 날짜(YYYY-MM-DD), 구간 [R-7일, R).
- 같은 주차는 한 번만: DB UNIQUE(category, week_id) + 트랜잭션으로 상태 차지(claim). 예약·실행 중·성공·복구 필요면 비활성.
  실패·취소는 같은 주차로 다시 시도(새 작업·새 실행 ID — 이전 산출물 보존). 놓친 주차를 자동 소급 실행하지 않는다(가장 최근 주차만).
- v0.9.1(FIX-04) 상태 구분: 게이트로 작업을 만들면 ‘reserved(만들어 둠 — 제작 전)’. 실제 Codex 실행 직전(`begin`)에
  주차 ID·실행 ID·작업 ID·현재 주차를 다시 확인한 뒤에만 ‘running(제작 중)’으로 바꾸고 lease 를 건다.
  실행 중에는 codex_flow 가 heartbeat 로 lease 를 갱신한다. 이전 시도 작업(실행 ID 가 바뀐 작업)·지난 주차 작업·완료 주차는
  새로 제작하지 못한다(부분 수정 요청은 주차 기록과 무관하게 허용).
- 앱이 꺼졌다 켜지면(`reconcile_startup`) 실제 실행 중이 아닌 ‘running’은 자동 재개하지 않고 ‘복구 필요’로 —
  사용자가 결과를 확인한 뒤 복구(재시도 가능)하거나 완료 확정한다. lease 가 지난 ‘running’도 같은 처리.
- 시계를 되돌려도 이미 성공한 week_id 는 다시 만들지 않는다(행이 남아 있으므로).
- 일반 작업 생성 API 로는 09 작업을 만들 수 없다(main.api_job_create) — 주간 뉴스는 이 게이트로만.
- 기존 ChatGPT Work 주간 예약은 이 앱이 건드리지 않는다(사용자가 전환을 승인할 때만 — 지금은 변경 금지).
"""
from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from .. import db

# Asia/Seoul — 1988년 이후 서머타임 없음 → UTC+9 고정(Windows 는 시간대 DB(tzdata)가 없어 ZoneInfo 를 쓰지 않음)
KST = timezone(timedelta(hours=9), "KST")
CATEGORY = "ai_info"
BLOCKING = {"reserved", "running", "success", "recovery_required"}
LEASE_MIN = 20  # 실행 중 lease — codex_flow 가 HEARTBEAT_SEC 마다 갱신. 갱신이 끊기면 이 시간 뒤 ‘복구 필요’
HEARTBEAT_SEC = 60
STATE_LABEL = {"reserved": "만들어 둠(제작 시작 전)", "running": "제작 중", "success": "이번 주 완료",
               "failed": "실패(다시 시도 가능)", "cancelled": "취소(다시 시도 가능)", "recovery_required": "복구 필요"}


class WeeklyBusy(RuntimeError):
    pass


def _aware(now: datetime | None) -> datetime:
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        raise ValueError("timezone required")
    return now


def slot(now: datetime | None = None) -> tuple[str, datetime, datetime, datetime]:
    """(week_id, 구간 시작 R-7일, 기준시각 R, 다음 활성 R+7일) — 참조 weekly_gate.slot 그대로"""
    t = _aware(now).astimezone(KST)
    r = (t - timedelta(days=(t.weekday() - 5) % 7)).replace(hour=9, minute=0, second=0, microsecond=0)
    if r > t:
        r -= timedelta(days=7)
    return r.date().isoformat(), r - timedelta(days=7), r, r + timedelta(days=7)


def _iso(t: datetime) -> str:
    return t.astimezone(KST).isoformat(timespec="seconds")


def _row(week_id: str, c=None) -> dict | None:
    q = "SELECT * FROM weekly_runs WHERE category=? AND week_id=?"
    if c is not None:
        r = c.execute(q, (CATEGORY, week_id)).fetchone()
        return dict(r) if r else None
    return db.q1(q, (CATEGORY, week_id))


def _expire(c, row: dict, now: datetime) -> dict:
    """lease 가 지난 ‘실행 중’ → ‘복구 필요’(자동 재개하지 않음)"""
    if row["state"] == "running" and row.get("lease_until") and datetime.fromisoformat(row["lease_until"]) < now:
        msg = "실행 중 기록이 갱신되지 않았습니다(앱 종료·중단 가능). 결과 폴더를 확인한 뒤 복구하세요."
        c.execute("UPDATE weekly_runs SET state='recovery_required', message=?, updated_at=? WHERE id=?", (msg, _iso(now), row["id"]))
        row = {**row, "state": "recovery_required", "message": msg}
    return row


def _hist(row: dict) -> str:
    return db.jdump(db.jload(row.get("history") or "[]") + [{"state": row["state"], "job_id": row.get("job_id"), "run_id": row.get("run_id"),
                                                             "message": row.get("message"), "at": row.get("updated_at")}])


def status(now: datetime | None = None) -> dict:
    now = _aware(now)
    week_id, start, r, nxt = slot(now)
    with db.tx() as c:
        row = _row(week_id, c)
        if row:
            row = _expire(c, row, now)
    st = row["state"] if row else None
    return {"category": CATEGORY, "week_id": week_id, "period_start": _iso(start), "period_end": _iso(r), "next_at": _iso(nxt),
            "state": st, "state_label": STATE_LABEL.get(st, "아직 만들지 않음"), "available": st not in BLOCKING,
            "job_id": row.get("job_id") if row else None, "attempts": row.get("attempts", 0) if row else 0,
            "message": (row or {}).get("message", "")}


def claim(job_id: int, now: datetime | None = None, c=None) -> dict:
    """이번 주차를 원자적으로 차지(‘만들어 둠’). 이미 예약·실행 중·완료·복구 필요면 WeeklyBusy.
    c: 작업 INSERT 와 같은 트랜잭션(실패하면 작업도 만들어지지 않음). 반환: {week_id, run_id}"""
    now = _aware(now)
    week_id, *_ = slot(now)
    run_id = secrets.token_hex(8)
    try:
        if c is not None:
            _claim(c, job_id, now, week_id, run_id)
        else:
            with db.tx() as c2:
                _claim(c2, job_id, now, week_id, run_id)
    except sqlite3.IntegrityError as e:  # 다른 프로세스가 같은 주차를 먼저 차지(UNIQUE)
        raise WeeklyBusy(f"{week_id} 주차는 이미 다른 곳에서 시작했습니다.") from e
    return {"week_id": week_id, "run_id": run_id}


def _claim(c, job_id: int, now: datetime, week_id: str, run_id: str) -> None:
    row = _row(week_id, c)
    if row:
        row = _expire(c, row, now)
        if row["state"] in BLOCKING:
            raise WeeklyBusy(f"{week_id} 주차는 {STATE_LABEL[row['state']]} 상태라 새로 만들 수 없습니다.")
        n = c.execute("UPDATE weekly_runs SET state='reserved', job_id=?, run_id=?, lease_until=NULL, heartbeat_at=NULL, attempts=attempts+1,"
                      " message='', history=?, updated_at=? WHERE id=? AND state IN ('failed','cancelled')",
                      (job_id, run_id, _hist(row), _iso(now), row["id"])).rowcount
        if n != 1:
            raise WeeklyBusy(f"{week_id} 주차 상태가 방금 바뀌었습니다. 다시 확인하세요.")
    else:
        # UNIQUE(category, week_id) — 다른 프로세스가 먼저 넣었으면 IntegrityError(중복 생성 없음)
        c.execute("INSERT INTO weekly_runs(category, week_id, state, job_id, run_id, created_at, updated_at)"
                  " VALUES(?,?,?,?,?,?,?)", (CATEGORY, week_id, "reserved", job_id, run_id, _iso(now), _iso(now)))


def job_weekly(job: dict) -> dict:
    return (db.jload(job.get("extra") or "{}") or {}).get("weekly") or {}


def begin(job: dict, now: datetime | None = None, lease_min: int = LEASE_MIN) -> dict:
    """새 제작(Codex 처음 제작) 직전 검증 + ‘제작 중’ 전환. 통과하지 못하면 WeeklyBusy(사유 안내, 아무것도 바꾸지 않음).
    확인: 게이트로 만든 작업인지 · 지금 주차와 같은지 · 이 주차를 차지한 작업·실행 ID 가 맞는지 · ‘만들어 둠’ 상태인지."""
    now = _aware(now)
    w = job_weekly(job)
    if not w.get("week_id") or not w.get("run_id"):
        raise WeeklyBusy("주간 AI 뉴스 게이트로 만든 작업이 아니라 새로 제작할 수 없습니다. 홈의 ‘AI 관련정보’ 카드에서 이번 주를 만드세요.")
    cur, *_ = slot(now)
    if w["week_id"] != cur:
        raise WeeklyBusy(f"지난 주차({w['week_id']}) 작업이라 새로 제작할 수 없습니다(지금 주차 {cur} — 지난 주차는 소급 제작하지 않음). "
                         "결과 열람·부분 수정 요청은 그대로 할 수 있습니다.")
    with db.tx() as c:
        row = _row(w["week_id"], c)
        if not row:
            raise WeeklyBusy("이 주차 기록이 없습니다. 홈에서 이번 주를 다시 만드세요.")
        row = _expire(c, row, now)
        if row.get("job_id") != job["id"] or row.get("run_id") != w["run_id"]:
            raise WeeklyBusy("이 작업은 이 주차의 실행 권한이 없습니다(이전 시도 작업이거나 다른 작업이 이 주차를 맡고 있음). "
                             "결과 열람·부분 수정 요청은 그대로 할 수 있습니다.")
        if row["state"] != "reserved":
            why = {"success": "이미 완료된 주차입니다 — 같은 주차를 새로 만들지 않습니다(고칠 곳은 수정 요청으로).",
                   "running": "이미 제작 중입니다.",
                   "recovery_required": "복구가 필요한 주차입니다 — 홈에서 결과를 확인하고 복구하거나 완료로 확정하세요.",
                   "failed": "이 시도는 실패로 끝났습니다 — 홈에서 ‘다시 시도’로 새 작업을 만드세요.",
                   "cancelled": "이 시도는 취소되었습니다 — 홈에서 ‘다시 시도’로 새 작업을 만드세요."}
            raise WeeklyBusy(f"{w['week_id']} 주차: " + why.get(row["state"], row["state"]))
        lease = _iso(now + timedelta(minutes=lease_min))
        n = c.execute("UPDATE weekly_runs SET state='running', lease_until=?, heartbeat_at=?, message='', updated_at=? WHERE id=?"
                      " AND state='reserved' AND job_id=? AND run_id=?",
                      (lease, _iso(now), _iso(now), row["id"], job["id"], w["run_id"])).rowcount
        if n != 1:
            raise WeeklyBusy("주차 상태가 방금 바뀌었습니다. 다시 확인하세요.")
    return {"week_id": w["week_id"], "run_id": w["run_id"], "lease_until": lease}


def unbegin(week_id: str, run_id: str, now: datetime | None = None) -> bool:
    """Codex 프로세스를 시작하지 못했을 때: ‘제작 중’ → ‘만들어 둠’(같은 작업으로 다시 시작 가능)."""
    now = _aware(now)
    with db.tx() as c:
        n = c.execute("UPDATE weekly_runs SET state='reserved', lease_until=NULL, heartbeat_at=NULL, updated_at=? WHERE category=?"
                      " AND week_id=? AND run_id=? AND state='running'", (_iso(now), CATEGORY, week_id, run_id)).rowcount
    return n == 1


def heartbeat(week_id: str, run_id: str, now: datetime | None = None, lease_min: int = LEASE_MIN) -> bool:
    """실행 중 lease 갱신. 실행 ID 가 다르거나 이미 끝났거나 lease 가 지났으면(복구 필요로 바뀜) False."""
    now = _aware(now)
    with db.tx() as c:
        row = _row(week_id, c)
        if row:
            _expire(c, row, now)
        n = c.execute("UPDATE weekly_runs SET lease_until=?, heartbeat_at=?, updated_at=? WHERE category=? AND week_id=? AND run_id=?"
                      " AND state='running'", (_iso(now + timedelta(minutes=lease_min)), _iso(now), _iso(now), CATEGORY, week_id, run_id)).rowcount
    return n == 1


def finish(week_id: str, run_id: str, state: str, message: str = "", now: datetime | None = None) -> bool:
    """실행 결과 기록. success 는 원고·이미지 검증을 통과했을 때만 부른다. 다른(오래된) 실행 ID·lease 만료면 바꾸지 않음."""
    if state not in ("success", "failed", "cancelled", "recovery_required"):
        raise ValueError(state)
    now = _aware(now)
    with db.tx() as c:
        row = _row(week_id, c)
        if row:
            _expire(c, row, now)
        n = c.execute("UPDATE weekly_runs SET state=?, message=?, lease_until=NULL, updated_at=? WHERE category=? AND week_id=?"
                      " AND run_id=? AND state='running'", (state, message[:500], _iso(now), CATEGORY, week_id, run_id)).rowcount
    return n == 1


def release_job(job_id: int, now: datetime | None = None) -> bool:
    """작업 삭제: 이 작업이 ‘만들어 둠’으로 차지한 주차를 ‘취소’로(같은 주차 다시 만들 수 있게). 실행 중·완료 기록은 그대로."""
    now = _aware(now)
    with db.tx() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM weekly_runs WHERE category=? AND job_id=? AND state='reserved'", (CATEGORY, job_id))]
        for row in rows:
            c.execute("UPDATE weekly_runs SET state='cancelled', message='작업 삭제로 예약 해제', history=?, updated_at=? WHERE id=? AND state='reserved'",
                      (_hist(row), _iso(now), row["id"]))
    return bool(rows)


def reconcile_startup(is_running, now: datetime | None = None) -> list[str]:
    """앱 시작 시: ‘제작 중’인데 실제로 실행 중인 Codex 가 없으면 자동 재개하지 않고 ‘복구 필요’로."""
    now = _aware(now)
    out = []
    with db.tx() as c:
        for row in [dict(r) for r in c.execute("SELECT * FROM weekly_runs WHERE category=? AND state='running'", (CATEGORY,))]:
            if row.get("job_id") and is_running(row["job_id"]):
                continue
            c.execute("UPDATE weekly_runs SET state='recovery_required', message=?, lease_until=NULL, updated_at=? WHERE id=? AND state='running'",
                      ("앱이 다시 시작될 때 이 주차 제작이 끝나지 않은 상태였습니다(앱 종료·강제 종료). 결과 폴더를 확인한 뒤 복구하거나 완료로 확정하세요.",
                       _iso(now), row["id"]))
            out.append(row["week_id"])
    return out


def recover(week_id: str, note: str = "", now: datetime | None = None) -> dict:
    """사용자가 결과를 확인한 뒤: 복구 필요 → 실패(같은 주차 다시 시도 가능). 산출물은 지우지 않는다."""
    now = _aware(now)
    with db.tx() as c:
        row = _row(week_id, c)
        if not row:
            raise ValueError("해당 주차 기록이 없습니다.")
        row = _expire(c, row, now)
        if row["state"] != "recovery_required":
            raise WeeklyBusy(f"{week_id} 주차는 복구할 상태가 아닙니다({STATE_LABEL.get(row['state'], row['state'])}).")
        c.execute("UPDATE weekly_runs SET state='failed', message=?, updated_at=? WHERE id=? AND state='recovery_required'",
                  (("사용자 확인 후 복구: " + note)[:500], _iso(now), row["id"]))
    return status(now)


def confirm(week_id: str, now: datetime | None = None) -> dict:
    """결과 확인이 필요한 주차(가져왔지만 검수 필요·일부만 완성·앱 재시작으로 중단)를 사용자가 최종 검수 후 ‘이번 주 완료’로 확정.
    그 주차를 맡은 작업에 가져온 원고가 있어야 한다(빈 작업을 완료로 만들지 않음)."""
    now = _aware(now)
    with db.tx() as c:
        row = _row(week_id, c)
        if row:
            row = _expire(c, row, now)
        if not row or row["state"] != "recovery_required":
            raise WeeklyBusy(f"{week_id} 주차는 완료로 확정할 상태가 아닙니다.")
        if not c.execute("SELECT 1 FROM drafts WHERE job_id=? LIMIT 1", (row.get("job_id"),)).fetchone():
            raise WeeklyBusy(f"{week_id} 주차 작업에 가져온 원고가 없어 완료로 확정할 수 없습니다(복구 후 다시 시도하세요).")
        c.execute("UPDATE weekly_runs SET state='success', message='사용자 최종 검수 후 완료 확정', updated_at=? WHERE id=? AND state='recovery_required'",
                  (_iso(now), row["id"]))
    return status(now)


def on_codex_finished(job: dict, run_state: str, message: str = "") -> str | None:
    """Codex 처음 제작이 끝났을 때(codex_flow._finish): 주간 작업이면 주차 기록을 실행 결과로 갱신(이 작업의 실행 ID 일 때만).
    done → success(원고·썸네일 가져오기와 검수까지 통과), failed/cancelled → 같은 주차 재시도 가능,
    review/partial → ‘복구 필요(결과 확인)’ — 사용자가 검수 후 완료 확정하거나 복구해 다시 만든다."""
    w = job_weekly(job)
    if not w.get("week_id") or not w.get("run_id"):
        return None
    st = {"done": "success", "failed": "failed", "cancelled": "cancelled"}.get(run_state, "recovery_required")
    msg = message if st != "recovery_required" else "결과 확인 필요: " + (message or "검수 후 완료 확정 또는 복구")
    return st if finish(w["week_id"], w["run_id"], st, msg) else None
