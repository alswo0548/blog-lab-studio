"""v0.8.1 AI-01/02 — 작업별 모델·추론 강도 추천.

- 추천은 ‘작업 종류 → 추론 강도(Low/Medium/High)’ 표를 이 PC Codex CLI의 모델 캐시(models_cache.json, 표시 대상만)에 맞춰
  실제 모델 ID(slug)·지원 추론 강도로 바꾼 것이다. 화면 이름(display_name)과 모델 ID가 다를 수 있어 항상 slug로 저장·실행한다.
- 모델은 코드에 고정하지 않는다: 캐시 목록의 우선순위가 가장 높고 종료 예정이 아닌 모델(codex_runner.models()의 추천 모델).
- 원하는 추론 강도를 그 모델이 지원하지 않으면 가장 가까운 지원 값으로 바꾸고 그 사실을 안내한다(몰래 바꾸지 않음).
- 사용자는 언제든 다른 모델·강도를 고를 수 있고, ‘추천값으로 복원’으로 되돌린다. 고른 값은 작업마다(jobs.extra.ai_choice) 저장한다.
- AI를 쓰지 않는 작업(직접 수정·렌더)은 모델을 고르지 않는다.
"""
from __future__ import annotations

from fastapi import HTTPException

from . import codex_runner, db

LEVELS = ["low", "medium", "high", "xhigh", "max", "ultra"]

# 작업 종류 → (화면 이름, 추론 강도, 이유). 강도 None = AI를 쓰지 않음
TASKS: dict[str, tuple[str, str | None, str]] = {
    "blog_general": ("일반 블로그(맛집·등산·여행)", "medium", "질문지·사진에 근거한 정해진 형식의 글 — 중간 강도로 충분하고 사용량을 아낍니다."),
    "blog_ai_dev": ("AI·개발 블로그", "high", "기술 내용의 정확성·논리 확인이 필요합니다(해당 카테고리는 아직 준비 중)."),
    "dev_log": ("개발 일지", "high", "변경 내용·원인·결과를 빠짐없이 정리해야 합니다(해당 카테고리는 아직 준비 중)."),
    "sf_create_new": ("새 숏폼 기획", "high", "자료를 보고 장면·대사·썸네일 6종·업로드 정보를 처음부터 짜고 제작 기준 검증을 통과해야 합니다."),
    "sf_create_repeat": ("숏폼 템플릿 반복(같은 회차 새 버전)", "medium", "이미 같은 기준으로 만든 회차를 다시 만드는 반복 작업입니다."),
    "sf_captions": ("업로드 정보 다시 쓰기", "medium", "짧은 글이지만 고정 태그·📍·안내 문구 규칙을 지켜야 해서 Medium을 권장합니다(짧은 다듬기는 Low도 가능)."),
    "instatoon_story": ("인스타툰 스토리", "high", "이야기 흐름·컷 구성을 새로 만들어야 합니다(자동 제작은 아직 없음 — 안내만)."),
    "sf_revise_complex": ("복합 검수·여러 부분 수정", "high", "여러 장면·도입·자료를 함께 바꾸며 기준 검증을 다시 통과해야 합니다."),
    "sf_revise_simple": ("간단 수정(대사·말풍선·효과음 등 한 곳)", "low", "바꿀 곳이 좁고 정해져 있습니다."),
    "travel_plan": ("여행 쇼츠 AI 자동 구성", "medium", "앱이 만든 기본 구성(장소·실제 미디어)을 바탕으로 대사·캐릭터·썸네일만 다듬습니다."),
    "travel_revise": ("여행 쇼츠 자연어 수정", "low", "요청한 곳만 바꾸는 좁은 수정입니다."),
    "toon_create": ("인스타툰 새로 만들기", "high", "이야기 흐름·페이지 구성·캐릭터 배치를 처음부터 짭니다."),
    "toon_revise": ("인스타툰 페이지 수정 요청", "medium", "선택한 페이지·요소만 바꾸되 레이어 구조를 지켜야 합니다."),
    "thread_create": ("스레드 글 만들기", "medium", "짧은 글이지만 경험·공감·캐릭터 말투를 살려야 합니다."),
    "thread_revise": ("스레드 글 부분 수정", "low", "고른 블록만 고치는 간단한 수정입니다."),
    "derive": ("파생 소재 추천", "medium", "완성 원고에서 후보 3~5개를 고르는 짧은 작업입니다(같은 원고는 다시 부르지 않음)."),
    "direct_edit": ("직접 수정·렌더", None, "AI를 부르지 않습니다(버튼형 직접 수정·다시 렌더)."),
}
SIMPLE_KINDS = {"lines", "balloon", "sfx", "ambient", "position", "thumbnail", "animation"}


def _nearest(want: str, have: list[str]) -> str | None:
    if not have:
        return None
    if want in have:
        return want
    wi = LEVELS.index(want) if want in LEVELS else 1
    ranked = sorted((x for x in have if x in LEVELS), key=lambda x: (abs(LEVELS.index(x) - wi), LEVELS.index(x) < wi))
    return ranked[0] if ranked else have[0]


def recommend(task: str, ms: dict | None = None) -> dict:
    if task not in TASKS:
        raise HTTPException(400, f"알 수 없는 작업 종류입니다: {task}")
    label, want, reason = TASKS[task]
    out = {"task": task, "label": label, "level": want, "reason": reason, "no_ai": want is None, "model": None, "model_name": None,
           "effort": None, "note": ""}
    if want is None:
        return out
    ms = ms if ms is not None else codex_runner.models()
    rec = ms.get("recommended")
    if not rec:
        out["note"] = "이 PC의 Codex 모델 목록(models_cache.json)이 없어 모델을 추천할 수 없습니다. Codex를 한 번 실행하면 목록이 생깁니다."
        return out
    m = next((x for x in ms["models"] if x["slug"] == rec["model"]), None)
    eff = _nearest(want, m["efforts"] if m else [])
    out.update({"model": rec["model"], "model_name": m["name"] if m else rec["model"], "effort": eff})
    if eff and eff != want:
        out["note"] = f"{out['model_name']}은(는) {want}를 지원하지 않아 가장 가까운 {eff}로 추천합니다."
    return out


def table() -> dict:
    ms = codex_runner.models()
    return {"tasks": [recommend(t, ms) for t in TASKS], "source": ms.get("source"), "fetched_at": ms.get("fetched_at"),
            "client_version": ms.get("client_version"),
            "models": [{"slug": m["slug"], "name": m["name"], "efforts": m["efforts"], "default_effort": m["default_effort"],
                        "retiring": m["retiring"]} for m in ms.get("models", [])],
            "note": "모델 이름은 Codex CLI 캐시의 화면 이름이고, 실행에는 모델 ID(slug)를 씁니다. 목록에 있어도 이 계정에서 실행된다는 공식 확인은 아닙니다."}


def revise_task(kinds: list[str], targets: list[str]) -> str:
    return "sf_revise_simple" if kinds and set(kinds) <= SIMPLE_KINDS and len(targets) <= 1 else "sf_revise_complex"


def saved(job: dict, task: str) -> dict | None:
    ex = db.jload(job.get("extra"))
    v = (ex.get("ai_choice") or {}).get(task)
    return v if isinstance(v, dict) else None


def resolve(job: dict, task: str, body: dict) -> dict:
    """요청 본문의 선택(없으면 이 작업에 저장된 선택 → 추천) → 검증된 {model, effort, source, recommended}.
    목록에 없는 모델·지원하지 않는 강도는 ValueError(안내 문구) — 앱이 다른 모델로 바꾸지 않는다."""
    rec = recommend(task)
    if "model" in body or "effort" in body:
        model, effort, src = body.get("model") or None, body.get("effort") or None, "user"
    elif saved(job, task):
        sv = saved(job, task)
        model, effort, src = sv.get("model") or None, sv.get("effort") or None, "saved"
    else:
        model, effort, src = rec["model"], rec["effort"], "recommended"
    try:
        model, effort = codex_runner.validate_choice(model, effort)
    except ValueError as e:
        raise ValueError(f"{e} — 목록에서 다시 고르거나 ‘추천값으로 복원’을 누르세요"
                         + (f"(추천: {rec['model_name']} · {rec['effort']})." if rec.get("model") else ".")) from e
    if src == "user" and model == rec["model"] and effort == rec["effort"]:
        src = "recommended"
    return {"task": task, "model": model, "effort": effort, "source": src,
            "recommended": {"model": rec["model"], "effort": rec["effort"], "level": rec["level"]}}


def remember(job_id: int, choice: dict) -> None:
    """작업별로 마지막 선택 저장(다음에 같은 작업 종류를 열 때 기본값)."""
    with db.tx() as c:
        r = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
        ex = db.jload(r["extra"] if r else None)
        ex.setdefault("ai_choice", {})[choice["task"]] = {"model": choice["model"], "effort": choice["effort"], "source": choice["source"],
                                                          "at": db.now()}
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), job_id))
