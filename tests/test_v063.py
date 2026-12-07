"""v0.6.3 회귀 테스트 — ‘콘텐츠 생성’ 버튼을 눌러도 확인 창이 뜨지 않던 문제(v0.6.0~v0.6.2).

원인: codex_panel.js confirmRun()에서 v0.6.0에 추가한 ‘수정 요청’ 안내 문단이 확인 창 본문 밖, 즉 modal(title, body, actions, opts)의
actions 자리에 들어갔다. 콘텐츠 생성·편 수정에서는 actions가 null이 되어 modal()이 `actions.length`에서 TypeError를 냈고,
그 오류를 받는 곳이 없어 화면에는 아무 반응도 없었다(프로그램 안 수정 요청은 확인 창에 실행 버튼이 없었다).

화면 코드 검사는 브라우저 없이 소스 구조로 확인하고, 실행 흐름은 모의 Codex CLI로만 확인한다(실제 AI 호출 0회).
"""
from __future__ import annotations

import re
from pathlib import Path

from test_backend import C, ROOT, _codex_job, _wait_codex, codex  # noqa: F401

WEB = ROOT / "web" / "js"


def _call_args(s: str, i: int) -> list[str]:
    """s[i] == '(' 인 호출의 최상위 인수들(문자열·템플릿 리터럴·주석 안의 괄호·쉼표는 무시)."""
    depth, out, cur, j, stack = 0, [], "", i, []
    while j < len(s):
        ch = s[j]
        if stack and stack[-1] in ("'", '"', "`"):
            cur += ch
            if ch == "\\":
                cur += s[j + 1]
                j += 2
                continue
            if ch == stack[-1]:
                stack.pop()
            elif stack[-1] == "`" and s.startswith("${", j):
                stack.append("${")
                cur += "{"
                j += 2
                continue
            j += 1
            continue
        if not stack or stack[-1] == "${":
            if s.startswith("//", j):  # 줄 주석
                k = s.find("\n", j)
                j = len(s) if k < 0 else k
                continue
            if stack and ch == "}" and stack[-1] == "${":
                stack.pop()
                cur += ch
                j += 1
                continue
        if ch in ("'", '"', "`"):
            stack.append(ch)
            cur += ch
            j += 1
            continue
        if ch in "([{":
            depth += 1
            if depth == 1 and ch == "(":
                j += 1
                continue
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                out.append(cur.strip())
                return out
        if ch == "," and depth == 1:
            out.append(cur.strip())
            cur = ""
            j += 1
            continue
        cur += ch
        j += 1
    raise AssertionError("호출 괄호가 닫히지 않음")


def _modal_calls():
    for f in sorted(WEB.rglob("*.js")):
        s = f.read_text(encoding="utf-8")
        for m in re.finditer(r"(?<![\w.])modal\(", s):
            if s[max(0, m.start() - 16):m.start()].endswith("function "):
                continue  # 정의
            yield f"{f.relative_to(ROOT).as_posix()}:{s.count(chr(10), 0, m.start()) + 1}", _call_args(s, m.end() - 1)


def _is_actions(a: str) -> bool:
    """actions 인수로 맞는 모양: 배열 리터럴, 변수 이름, 또는 두 갈래가 모두 배열인 조건식."""
    if a.startswith("[") or re.fullmatch(r"[A-Za-z_$][\w$]*", a):
        return True
    m = re.fullmatch(r"[^?]+\?\s*(\[.*\])\s*:\s*(\[.*\])", a, re.S)
    return bool(m)


def test_every_modal_call_passes_an_actions_array():
    calls = list(_modal_calls())
    assert len(calls) >= 30
    bad = [(where, args[2][:80]) for where, args in calls if len(args) > 4 or (len(args) >= 3 and not _is_actions(args[2]))]
    assert not bad, f"modal()의 세 번째 인수(actions)가 버튼 배열이 아님: {bad}"


def test_codex_confirm_dialog_has_cancel_and_start_buttons_and_revise_note_in_body():
    src = (WEB / "views" / "codex_panel.js").read_text(encoding="utf-8")
    i = src.index("await modal(isRev ?")  # v0.8.0: 결과를 받아 ‘숏폼 함께 제작’을 저장하도록 `const ok = await modal(...)`로 바뀜(인수 구조 동일)
    args = _call_args(src, src.index("(", i))
    assert len(args) == 3, "확인 창 modal 인수는 제목·본문·버튼 3개"
    title, body, actions = args
    assert "콘텐츠 생성을 시작할까요?" in title
    assert actions.startswith("[") and "'취소', value: false" in actions and "콘텐츠 생성 시작" in actions and "'수정 실행'" in actions
    assert "결과는 바로 반영하지 않습니다" in body and "‘취소’를 누르면 AI를 호출하지 않습니다" in body


def test_confirm_failure_is_reported_and_double_click_ignored():
    src = (WEB / "views" / "codex_panel.js").read_text(encoding="utf-8")
    fn = src[src.index("export async function confirmRun"):src.index("export function mountCodexPanel")]
    assert "if (confirmOpen) return false" in fn                       # 확인 창이 열려 있으면 두 번째 창 없음
    assert "catch (e)" in fn and "toast(" in fn and "return false" in fn  # 오류 → 알림 + 실행 안 함
    run = src[src.index("async function run(body"):src.index("async function poll()")]
    assert "if (starting || confirming) return" in run                 # 확인 중·시작 중 추가 클릭 무시
    assert run.index("confirmRun(") < run.index("startCodex(")         # 확인 뒤에만 시작 요청
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "unhandledrejection" in app and "toast(" in app[app.index("unhandledrejection"):][:400]


def test_job9_like_state_starts_codex_once_after_confirm(codex):
    """작업 #9와 같은 상태(맛집, Work 방식 회차를 만들어 둔 ‘제작 대기’)에서 확인 후 시작 → 모의 Codex로 끝까지, 중복 시작은 거부."""
    j = _codex_job("restaurant")
    jid = j["id"]
    assert C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).status_code == 200
    gs = C.get(f"/api/jobs/{jid}").json()["gen_state"]
    assert gs["mode"] == "work" and gs["state"] == "waiting"
    # v0.7.1: 빠른 환경에서 모의 실행이 두 번째 요청 전에 끝나 버리는 시간 경쟁을 없앤다 — 모의 Codex가 이벤트마다 0.3초 쉬게 해
    # 두 번째 요청 때 첫 실행이 ‘진행 중’임을 먼저 확인한 뒤 409를 검사(검사 범위는 그대로, 실패하면 실제 중복 방지 실패)
    import os
    from app import codex_runner
    (Path(os.environ["CODEX_HOME"]) / "mock_delay.txt").write_text("0.3", encoding="utf-8")
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert r.status_code == 200, r.text
    assert C.get(f"/api/jobs/{jid}/codex").json()["run"]["state"] in codex_runner.ACTIVE
    again = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert again.status_code == 409, again.text                        # 연속 요청 → 두 번째는 거부(실행은 하나)
    run = _wait_codex(jid)["run"]
    assert run["state"] == "done", run
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["drafts"] and job["drafts"][0]["source"] == "codex" and job["gen_state"]["mode"] == "codex"
    runs = sorted(p.name for p in (Path(job["work_dir"]) / "회차").iterdir())
    assert len(runs) == 2                                               # 이전 Work 회차는 그대로 두고 새 회차 1개만
