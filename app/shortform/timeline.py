"""기획안(plan) 검증 → 렌더용 타임라인, 부분수정 패치 검증·적용·비교.

- AI 결과는 정해진 스키마 데이터로만 받는다. 경로·좌표·시작/끝 프레임은 AI가 정하지 않고 이 모듈이 계산한다.
- 시간의 기준은 정수 프레임(30fps). 초는 표시용 보조 값.
- 검증에 실패하면 PlanError(한국어 문제 목록) — 렌더하지 않는다.
"""
from __future__ import annotations

import copy
import json
import math
import re
from functools import lru_cache

from PIL import ImageFont

from . import assets

TIMELINE_SCHEMA = "araetoon-shortform-timeline/1"
PLAN_SCHEMA = "araetoon-shortform-plan/1"
PATCH_SCHEMA = "araetoon-shortform-patch/1"
SCENE_ID = re.compile(r"^S\d{2}[a-z]?$")
TYPES = ("HOOK", "INTRO", "FOOD", "EXPERIENCE", "ENDING")


class PlanError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(" / ".join(problems[:8]) + (f" 외 {len(problems) - 8}건" if len(problems) > 8 else ""))


PLAN_SCHEMA_TEXT = """{
  "schema": "araetoon-shortform-plan/1",
  "status": "ok",                       // 자료 부족·기준 충족 불가면 "insufficient"
  "problems": [],                       // insufficient일 때 무엇이 부족한지(한국어)
  "hook": {"title": "도입 큰 제목(14자 이하, 음식 중심)", "question": "도입 크림 라벨 질문(18자 이하)",
           "store": "가게 이름(근거 있는 표기)", "region": "지역(근거 없으면 빈 문자열)"},
  "scenes": [                           // 7~10개, 순서대로. 첫 장면 HOOK, 둘째 INTRO, 마지막 ENDING
    {"id": "S01", "type": "HOOK|INTRO|FOOD|EXPERIENCE|ENDING", "role": "질문|위치|조리 경험|음식 단독|첫 조합|나의 선택|동행의 선택|방문 경험|인사 등",
     "frames": 45,                      // 정수 프레임(30fps). 합계 450~600, 기본 540
     "media_id": "V01",                 // 자료 목록의 ID(P..=사진, V..=영상)
     "seek": 1.1,                       // 영상 시작 초(사진은 0). seek+frames/30 ≤ 영상 길이
     "focus": [0.5, 0.5],               // 화면을 채울 때 보이는 위치(0~1, 가로·세로)
     "actor": {"asset_key": "arae_extend", "position": "intro_left"},   // 없으면 null (HOOK·음식 단독은 null)
     "lines": ["한 줄 14자 안팎", "두 줄까지"],   // 캐릭터가 없으면 []
     "sfx": {"id": "info", "offset_sec": 0.18},  // 없으면 null
     "ambient": {"use": false, "gain": 0, "reason": "사람 목소리 있음/확인 불가 등"},
     "evidence": ["질문지 D39: …", "원고 1편: …", "사진 P04"]}
  ],
  "thumbnails": [                       // 정확히 6개 A~F, 서로 실질적으로 다르게
    {"key": "A", "media_id": "P03", "second_media_id": null, "mode": "bleed|paper|postcard|duo|brown",
     "line1": "제목 첫 줄(9자 안팎)", "line2": "둘째 줄", "actor": {"asset_key": "arae_pointer", "x": 510, "width": 380},
     "focus_y": 0.5, "concept": "이 후보의 구성 의도"}
  ],
  "recommended_thumbnail": "B",
  "captions": { … 아래 ‘업로드 정보 스키마’ 그대로 … },
  "tempo_changes": ["기본 템포에서 바꾼 점과 사유(없으면 빈 목록)"]
}"""

PATCH_SCHEMA_TEXT = """{
  "schema": "araetoon-shortform-patch/1",
  "status": "ok",                       // 요청 범위 안에서 불가능하거나 대상이 모호하면 "impossible"
  "problems": [],                       // impossible일 때 이유(한국어)
  "changes": [
    {"target": "S03",                   // 장면 ID · "hook" · "thumb:A"~"thumb:F" · "captions"
     "field": "lines",                  // 바꿀 수 있는 필드 목록 참고
     "old": ["…"], "new": ["…"], "reason": "변경 이유"}
  ],
  "render_scope": "video|thumbnails|captions",
  "timing_recalc": false,               // 장면 길이(frames)를 바꾸면 true(시작·끝 프레임은 앱이 계산)
  "violations": []                      // 제작 기준을 어기게 되는 점(없으면 빈 목록)
}"""

SCENE_FIELDS = ("media_id", "seek", "focus", "frames", "actor", "position", "lines", "sfx", "ambient")
HOOK_FIELDS = ("title", "question", "store", "region")
THUMB_FIELDS = ("media_id", "second_media_id", "mode", "line1", "line2", "actor", "focus_y", "concept")
CAPTION_FIELDS = ("category", "place", "naver_clip", "youtube", "instagram", "overrides")

# 버튼 수정 유형 → 바꿀 수 있는 (대상 종류, 필드)
KINDS = {
    "intro": ("도입부", {("hook", f) for f in HOOK_FIELDS} | {("intro", f) for f in ("media_id", "seek", "focus", "actor", "position", "lines")}),
    "scene": ("장면", {("scene", f) for f in SCENE_FIELDS}),
    "media": ("사진 및 영상", {("scene", f) for f in ("media_id", "seek", "focus")}),
    "length": ("장면 길이", {("scene", "frames")}),
    "actor": ("캐릭터", {("scene", "actor")}),
    "position": ("캐릭터 등장 위치", {("scene", "position")}),
    "lines": ("캐릭터 대사", {("scene", "lines")}),
    "balloon": ("말풍선", {("scene", "position"), ("scene", "lines")}),
    "animation": ("애니메이션", {("scene", "actor")}),
    "sfx": ("효과음", {("scene", "sfx")}),
    "ambient": ("원본 음량", {("scene", "ambient")}),
    "ending": ("엔딩", {("ending", f) for f in SCENE_FIELDS}),
    "thumbnail": ("썸네일", {("thumb", f) for f in THUMB_FIELDS}),
    "captions": ("업로드 문구", {("captions", f) for f in CAPTION_FIELDS}),
    # v0.8.1(SF-03): 고른 썸네일을 영상 첫 프레임 표지로(사용자가 직접 고를 때만 — AI 수정 유형에는 없음)
    "cover": ("첫 프레임 표지", {("cover", "thumb")}),
}
AI_KINDS_EXCLUDED = {"cover"}


def std() -> dict:
    return assets.standard()


@lru_cache(4)
def _dialogue_font():
    return ImageFont.truetype(str(assets.font_path("dialogue")), std()["layout"]["dialogue"]["px"])


def line_px(line: str) -> float:
    f = _dialogue_font()
    tr = std()["layout"]["dialogue"]["tracking_px"]
    return sum(f.getlength(ch) for ch in line) + tr * max(0, len(line) - 1)


def _chars(lines: list[str]) -> int:
    return sum(len(re.sub(r"[\s.,!?~…·'\"()\-]", "", l)) for l in lines)


def readable_frames(lines: list[str]) -> int:
    """대사를 읽는 데 필요한 최소 프레임(초당 max_chars_per_sec, 말풍선 표시 구간 기준)"""
    if not lines:
        return 0
    d = std()["layout"]["dialogue"]
    sec = _chars(lines) / std()["layout"]["max_chars_per_sec"] + d["show_from_sec"] + d["hide_before_end_sec"]
    return math.ceil(sec * std()["video"]["fps"])


def _num(v, lo, hi, name, probs) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        probs.append(f"{name} 값이 숫자가 아닙니다.")
        return None
    if not (lo <= x <= hi):
        probs.append(f"{name} 값({x})이 허용 범위({lo}~{hi})를 벗어났습니다.")
        return None
    return x


def _clean_lines(v, where, probs) -> list[str]:
    if v in (None, ""):
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        probs.append(f"{where}: 대사(lines)는 문자열 목록이어야 합니다.")
        return []
    out = [x.strip() for x in v if x and x.strip()]
    dl = std()["layout"]["dialogue"]
    if len(out) > dl["max_lines"]:
        probs.append(f"{where}: 대사는 {dl['max_lines']}줄 이하입니다({len(out)}줄).")
    for l in out:
        if line_px(l) > dl["max_line_px"]:
            probs.append(f"{where}: 대사 한 줄이 너무 깁니다(‘{l}’ — 43px 기준 {round(line_px(l))}px, 최대 {dl['max_line_px']}px). 두 줄로 나누거나 줄이세요.")
    return out


def balloon_geometry(lines: list[str], position: str) -> dict:
    """승인된 위치 프리셋의 말풍선 중심을 안전 영역 안으로 맞춘다(크기는 balloon.py와 같은 계산)."""
    st = std()
    dl = st["layout"]["dialogue"]
    pr = st["positions"][position]
    width = max(line_px(l) for l in lines)
    rx = width / 2 + dl["padding_x"]
    ry = ((len(lines) - 1) * dl["line_step"] + dl["px"]) / 2 + dl["padding_y"]
    x0, y0, x1, y1 = st["layout"]["safe"]
    cx, cy = pr["balloon"]
    cx = min(max(cx, x0 + rx + 3), x1 - rx - 3)
    cy = min(max(cy, y0 + ry + 3), y1 - ry - 35)
    return {"center": [round(cx), round(cy)], "dot": pr["dot"], "rx": round(rx, 1), "ry": round(ry, 1),
            "style": "transparent-handdrawn-outline"}


def _actor(v, where, probs, allow_lines: bool) -> dict | None:
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict):
        probs.append(f"{where}: actor 형식이 잘못되었습니다.")
        return None
    key = str(v.get("asset_key") or "")
    pos = str(v.get("position") or "")
    try:
        meta = assets.actor_meta(key)
    except assets.AssetError as e:
        probs.append(f"{where}: {e}")
        return None
    if pos not in std()["positions"]:
        probs.append(f"{where}: 알 수 없는 캐릭터 위치입니다({pos}). 사용 가능: {', '.join(std()['positions'])}")
        return None
    pr = std()["positions"][pos]
    return {"asset_key": key, "asset_id": meta["asset_id"], "path": meta["path"], "character": meta["character"],
            "position": pos, "xy": list(pr["xy"]), "width": pr["width"], "loop": meta["loopable"]}


def build_scene(s: dict, idx: int, n: int, inv: dict, probs: list[str]) -> dict:
    st = std()
    fps = st["video"]["fps"]
    sid = str(s.get("id") or "")
    where = sid or f"{idx + 1}번째 장면"
    if not SCENE_ID.match(sid):
        probs.append(f"{where}: 장면 ID 형식이 잘못되었습니다(예: S01, S04b).")
    typ = str(s.get("type") or "").upper()
    exp = "HOOK" if idx == 0 else "INTRO" if idx == 1 else "ENDING" if idx == n - 1 else None
    if typ not in TYPES:
        probs.append(f"{where}: 장면 종류는 {', '.join(TYPES)} 중 하나입니다.")
    elif exp and typ != exp:
        probs.append(f"{where}: {idx + 1}번째 장면은 {exp}여야 합니다(지금 {typ}).")
    elif not exp and typ in ("HOOK", "INTRO", "ENDING"):
        probs.append(f"{where}: {typ}는 정해진 자리(첫째·둘째·마지막)에만 둡니다.")
    try:
        frames = int(s.get("frames"))
    except (TypeError, ValueError):
        frames = 0
        probs.append(f"{where}: frames는 정수 프레임이어야 합니다.")
    lo, hi = st["tempo"]["scene_frames"].get(typ, [24, 105])
    if frames and not (lo <= frames <= hi):
        probs.append(f"{where}: {typ} 장면 길이는 {lo}~{hi}프레임({lo / fps:.1f}~{hi / fps:.1f}초)입니다(지금 {frames}).")
    mid = str(s.get("media_id") or "")
    m = inv.get(mid)
    seek = 0.0
    if not m:
        probs.append(f"{where}: 자료 목록에 없는 media_id입니다({mid}).")
    elif m["kind"] == "video":
        seek = _num(s.get("seek", 0), 0, 36000, f"{where} seek", probs) or 0.0
        dur = float(m.get("duration") or 0)
        if frames and dur and seek + frames / fps > dur - 0.04:
            probs.append(f"{where}: 영상 {mid}({dur:.2f}초)에서 {seek:.2f}초부터 {frames / fps:.2f}초를 쓸 수 없습니다(영상 길이 초과).")
        if not dur:
            probs.append(f"{where}: 영상 {mid}의 길이를 확인하지 못했습니다(ffprobe).")
    focus = s.get("focus") or [0.5, 0.5]
    if not (isinstance(focus, list) and len(focus) == 2):
        probs.append(f"{where}: focus는 [가로, 세로] 두 숫자입니다.")
        focus = [0.5, 0.5]
    fx = _num(focus[0], 0, 1, f"{where} focus 가로", probs)
    fy = _num(focus[1], 0, 1, f"{where} focus 세로", probs)
    actor = _actor(s.get("actor"), where, probs, True)
    if typ == "HOOK" and actor:
        probs.append(f"{where}: 도입 첫 컷(HOOK)은 실물 음식과 질문만 둡니다(캐릭터 없음).")
    if typ == "ENDING" and not actor:
        probs.append(f"{where}: 엔딩은 실제 음식 화면 위 캐릭터의 짧은 인사입니다(캐릭터 필요).")
    lines = _clean_lines(s.get("lines"), where, probs)
    ed = st.get("ending")
    if typ == "ENDING" and ed:  # v0.8.1(기준 v2): 엔딩은 아래 캐릭터 + 고정 두 줄 본문 안내(앱이 정함 — AI 문구로 바꾸지 않음)
        if actor and not actor["asset_key"].startswith(ed["actor_prefix"]):
            probs.append(f"{where}: 엔딩은 아래 캐릭터({ed['preferred_actor']} 등 {ed['actor_prefix']}…)가 본문을 안내합니다(지금 {actor['asset_key']}).")
        if actor and actor["position"] != ed["position"]:
            pr = st["positions"][ed["position"]]
            actor.update(position=ed["position"], xy=list(pr["xy"]), width=pr["width"])
        lines = list(ed["lines"])
    if lines and not actor:
        probs.append(f"{where}: 대사는 말하는 캐릭터가 있을 때만 넣습니다.")
    if lines and frames and readable_frames(lines) > frames:
        probs.append(f"{where}: 대사를 {frames / fps:.1f}초 안에 읽기 어렵습니다(최소 {readable_frames(lines)}프레임 필요). 대사를 줄이세요.")
    sfx = None
    if s.get("sfx"):
        v = s["sfx"] if isinstance(s["sfx"], dict) else {"id": s["sfx"]}
        sid_ = str(v.get("id") or "")
        if sid_ not in st["sfx"]["files"]:
            probs.append(f"{where}: 알 수 없는 효과음 ID입니다({sid_}).")
        else:
            off = _num(v.get("offset_sec", st["sfx"]["offset_sec"]), 0, max(0.0, (frames or 30) / fps - 0.1), f"{where} 효과음 시작", probs)
            sfx = {"id": sid_, "offset_frames": round((off if off is not None else st["sfx"]["offset_sec"]) * fps),
                   "gain": st["sfx"]["gain"]}
    amb_in = s.get("ambient") or {}
    if not isinstance(amb_in, dict):
        amb_in = {}
    use = bool(amb_in.get("use"))
    gain = 0.0
    if use:
        if not m or m["kind"] != "video":
            probs.append(f"{where}: 원음은 영상 장면에서만 쓸 수 있습니다.")
            use = False
        elif not m.get("has_audio"):
            probs.append(f"{where}: 영상 {mid}에 소리가 없습니다(원음 사용 불가).")
            use = False
        elif not str(amb_in.get("reason") or "").strip():
            probs.append(f"{where}: 원음을 쓰려면 사람 목소리가 없음을 확인한 이유(reason)가 필요합니다.")
            use = False
        else:
            gain = _num(amb_in.get("gain", 0.3), 0.01, st["audio"]["ambient_gain_max"], f"{where} 원음 음량", probs) or 0.0
            use = gain > 0
    is_video = bool(m and m["kind"] == "video")
    zoom = st["layout"]["video_zoom"] if is_video else st["layout"]["still_zoom"]
    ev = s.get("evidence") or []
    if not isinstance(ev, list):
        ev = [str(ev)]
    return {"id": sid, "type": typ, "role": str(s.get("role") or "")[:20], "frames": frames,
            "media_id": mid, "media_kind": m["kind"] if m else "", "seek": round(seek, 3) if is_video else 0.0,
            "trim": [round(seek, 3), round(seek + frames / fps, 3)] if is_video else None,
            "focus": [fx if fx is not None else 0.5, fy if fy is not None else 0.5], "zoom": list(zoom),
            "actor": actor, "lines": lines, "balloon": balloon_geometry(lines, actor["position"]) if (lines and actor) else None,
            "sfx": sfx, "ambient": {"use": use, "gain": round(gain, 3), "reason": str(amb_in.get("reason") or "")[:200]},
            "overlay": None, "evidence": [str(x)[:300] for x in ev][:8]}


def _layout(tl: dict, probs: list[str]) -> None:
    """시작·끝 프레임과 도입 오버레이(앱이 계산). 도입(HOOK·INTRO) 외 장면에는 제목·지역이 없음을 보장."""
    st = std()
    pos = 0
    hook = tl["hook"]
    for i, s in enumerate(tl["scenes"]):
        s["start_frame"] = pos
        pos += s["frames"]
        s["end_frame"] = pos
        s["start_sec"] = round(s["start_frame"] / st["video"]["fps"], 3)
        if s["type"] == "HOOK":
            s["overlay"] = {"title": hook["title"], "label": hook["question"]}
        elif s["type"] == "INTRO":
            s["overlay"] = {"title": hook["store"], "label": hook["region"] or ""}
        else:
            s["overlay"] = None
    tl["total_frames"] = pos
    tl["seconds"] = round(pos / st["video"]["fps"], 3)
    intro = [s for s in tl["scenes"] if s["type"] in st["tempo"]["intro_types"]]
    tl["intro_end_frame"] = intro[-1]["end_frame"] if intro else 0
    lo, hi = st["tempo"]["allowed_frames"]
    if not (lo <= pos <= hi):
        probs.append(f"전체 길이 {pos}프레임({pos / 30:.1f}초)이 허용 범위 {lo}~{hi}프레임(15~20초)을 벗어났습니다.")
    need = st["tempo"].get("food_only_min")
    if need:  # v0.8.1(기준 v2): 중간에 음식만 보여 주는 짧은 컷(캐릭터·대사 없음)을 섞는다
        mx = st["tempo"].get("food_only_max_frames", 45)
        n = sum(1 for s in tl["scenes"] if s["type"] == "FOOD" and not s["actor"] and not s["lines"] and s["frames"] <= mx)
        if n < need:
            probs.append(f"중간에 음식만 보여 주는 짧은 컷(FOOD, 캐릭터·대사 없음, {mx}프레임 이하)이 {need}개 이상 있어야 합니다(지금 {n}개).")


def _hook(h, probs) -> dict:
    if not isinstance(h, dict):
        probs.append("hook(도입 문구)이 없습니다.")
        h = {}
    out = {k: str(h.get(k) or "").strip() for k in HOOK_FIELDS}
    if not out["title"]:
        probs.append("도입 제목(hook.title)이 비었습니다.")
    if len(out["title"]) > 14:
        probs.append(f"도입 제목이 깁니다(‘{out['title']}’ {len(out['title'])}자, 14자 이하).")
    if not out["question"]:
        probs.append("도입 질문(hook.question)이 비었습니다.")
    if len(out["question"]) > 18:
        probs.append(f"도입 질문이 깁니다(‘{out['question']}’ {len(out['question'])}자, 18자 이하).")
    if not out["store"]:
        probs.append("가게 이름(hook.store)이 비었습니다.")
    if len(out["store"]) > 20 or len(out["region"]) > 22:
        probs.append("가게 이름(20자)·지역(22자)이 너무 깁니다.")
    return out


def _thumbs(v, inv: dict, probs: list[str]) -> list[dict]:
    st = std()["thumbnails"]
    if not isinstance(v, list) or len(v) != st["count"]:
        probs.append(f"썸네일 후보는 정확히 {st['count']}개여야 합니다.")
        return []
    out = []
    for t in v:
        if not isinstance(t, dict):
            probs.append("썸네일 후보 형식이 잘못되었습니다.")
            continue
        out.append(build_thumb(t, inv, probs))
    keys = [t["key"] for t in out]
    if sorted(keys) != st["keys"]:
        probs.append(f"썸네일 키는 {'·'.join(st['keys'])} 각각 하나여야 합니다(지금 {keys}).")
    check_thumb_distinct(out, probs)
    return out


def build_thumb(t: dict, inv: dict, probs: list[str]) -> dict:
    st = std()["thumbnails"]
    key = str(t.get("key") or "")
    w = f"썸네일 {key}"
    mid = str(t.get("media_id") or "")
    if mid not in inv:
        probs.append(f"{w}: 자료 목록에 없는 media_id입니다({mid}).")
    mode = str(t.get("mode") or "")
    if mode not in st["modes"]:
        probs.append(f"{w}: 구성(mode)은 {', '.join(st['modes'])} 중 하나입니다.")
    sec = t.get("second_media_id") or None
    if mode == "duo":
        if not sec or sec not in inv:
            probs.append(f"{w}: duo 구성은 두 번째 사진(second_media_id)이 필요합니다.")
        elif sec == mid:
            probs.append(f"{w}: duo의 두 사진은 서로 달라야 합니다.")
    else:
        sec = None
    l1, l2 = str(t.get("line1") or "").strip(), str(t.get("line2") or "").strip()
    if not l1:
        probs.append(f"{w}: 제목 첫 줄이 비었습니다.")
    for l in (l1, l2):
        if len(l) > st["max_title_chars"] + 2:
            probs.append(f"{w}: 제목 줄이 깁니다(‘{l}’, {st['max_title_chars']}자 안팎).")
    a = t.get("actor") or {}
    key_a = str(a.get("asset_key") or "") if isinstance(a, dict) else ""
    actor = None
    try:
        meta = assets.actor_meta(key_a)
        x = _num(a.get("x", 100), st["actor_x"][0], st["actor_x"][1], f"{w} 캐릭터 x", probs)
        wd = _num(a.get("width", 350), st["actor_width"][0], st["actor_width"][1], f"{w} 캐릭터 크기", probs)
        actor = {"asset_key": key_a, "asset_id": meta["asset_id"], "path": meta["path"],
                 "x": int(x if x is not None else 100), "width": int(wd if wd is not None else 350)}
    except assets.AssetError as e:
        probs.append(f"{w}: 캐릭터 — {e}")
    fy = _num(t.get("focus_y", 0.5), 0, 1, f"{w} focus_y", probs)
    return {"key": key, "media_id": mid, "second_media_id": sec, "mode": mode, "line1": l1, "line2": l2, "actor": actor,
            "focus_y": fy if fy is not None else 0.5, "concept": str(t.get("concept") or "")[:200]}


def check_thumb_distinct(out: list[dict], probs: list[str]) -> None:
    """같은 사진에 색·글자 위치만 바꾼 후보를 막는다(사진·구성·캐릭터·제목 다양성)."""
    st = std()["thumbnails"]
    if len(out) != st["count"]:
        return
    photos = {t["media_id"] for t in out}
    modes = {t["mode"] for t in out}
    actors = {(t["actor"] or {}).get("asset_key") for t in out}
    titles = {(t["line1"], t["line2"]) for t in out}
    if len(photos) < st["min_distinct_photos"]:
        probs.append(f"썸네일 후보의 사진이 너무 겹칩니다(서로 다른 사진 {len(photos)}장, 최소 {st['min_distinct_photos']}장).")
    if len(modes) < st["min_distinct_modes"]:
        probs.append(f"썸네일 구성(mode)이 너무 겹칩니다({len(modes)}종, 최소 {st['min_distinct_modes']}종).")
    if len(actors) < st["min_distinct_actors"]:
        probs.append(f"썸네일 캐릭터 행동이 너무 겹칩니다({len(actors)}종, 최소 {st['min_distinct_actors']}종).")
    if len(titles) < len(out):
        probs.append("썸네일 제목이 같은 후보가 있습니다(후보마다 제목을 다르게).")
    for i, a in enumerate(out):
        for b in out[i + 1:]:
            if a["media_id"] == b["media_id"] and a["mode"] == b["mode"]:
                probs.append(f"썸네일 {a['key']}·{b['key']}는 같은 사진·같은 구성입니다(색·글자만 다른 후보 금지).")


def length_hints(tl: dict) -> list[str]:
    """v0.9.0(SHORT-02) 장면 길이 권장(사진 약 2초·실제 영상 약 2.5~3초)과 많이 다른 장면 — 경고만(등록을 막지 않음).
    도입(HOOK·INTRO)·엔딩·음식 단독 짧은 컷(캐릭터 없음)은 각자 규칙이 있어 제외한다."""
    fps = tl.get("fps") or 30
    out = []
    for s in tl.get("scenes", []):
        if s.get("type") in ("HOOK", "INTRO", "ENDING") or not s.get("actor"):
            continue
        sec = s["frames"] / fps
        if s.get("media_kind") == "video" and sec < 2.2:
            out.append(f"{s['id']}: 실제 영상 장면이 {sec:.1f}초입니다(권장 약 2.5~3초 — 영상 길이·대사·전체 템포가 허락하면 조금 더 길게).")
        elif s.get("media_kind") != "video" and sec > 3.0:
            out.append(f"{s['id']}: 사진 장면이 {sec:.1f}초입니다(권장 약 2초 — 실제 영상이 있으면 영상 장면에 시간을 더 주세요).")
    return out


def _captions(v, hook: dict, probs: list[str], keep_link: bool = True) -> dict:
    """업로드 정보 재료 검증(captions.validate). 사용자가 직접 고친 게시용 글(overrides)은 그대로 보존.
    v0.9.0(SHORT-04): 사용자가 넣은 블로그 게시물 주소(link)도 보존 — AI 기획(from_plan)의 link 는 받지 않는다(주소를 만들지 않음)."""
    from . import captions as cap
    overrides = (v or {}).get("overrides") if isinstance(v, dict) else None
    link = (v or {}).get("link") if keep_link and isinstance(v, dict) else None
    try:
        out = cap.validate(v if isinstance(v, dict) else {})
    except cap.CaptionError as e:
        probs.extend(f"업로드 정보: {p}" for p in e.problems)
        return v if isinstance(v, dict) else {}
    if isinstance(overrides, dict) and overrides:
        out["overrides"] = {}
        for p, o in overrides.items():
            if p not in cap.PLATFORMS or not isinstance(o, dict):
                continue
            keep = {k: str(x) for k, x in o.items() if k in ("body", "title", "studio_tags")}
            conf = o.get("confirmed")
            if isinstance(conf, dict) and conf.get("hash"):  # v0.8.1: 규칙 위반을 확인하고 저장한 기록(그 글의 확인값)
                keep["confirmed"] = {"hash": str(conf["hash"])[:64], "at": str(conf.get("at") or "")[:40],
                                     "violations": [str(v)[:300] for v in (conf.get("violations") or [])][:20]}
            out["overrides"][p] = keep
    if link:
        try:
            ln = cap.clean_link(link)
        except cap.CaptionError as e:
            probs.extend(f"업로드 정보: {p}" for p in e.problems)
            ln = {}
        if ln:
            out["link"] = ln | {"at": str(link.get("at") or "")[:40]}
    return out


def from_plan(plan: dict, inv_items: list[dict], job: dict, prompt_version: str) -> dict:
    """Codex 기획안 → 검증된 타임라인. 문제가 있으면 PlanError."""
    probs: list[str] = []
    st = std()
    if not isinstance(plan, dict):
        raise PlanError(["plan.json이 JSON 객체가 아닙니다."])
    if plan.get("schema") not in (PLAN_SCHEMA, None):
        probs.append(f"기획안 스키마가 다릅니다({plan.get('schema')}).")
    if plan.get("status") == "insufficient":
        ps = [str(x) for x in (plan.get("problems") or [])] or ["(이유 없음)"]
        raise PlanError(["Codex가 자료 부족·기준 충족 불가로 판단했습니다: " + " / ".join(ps)])
    if plan.get("status") not in ("ok", None):
        probs.append(f"알 수 없는 status입니다({plan.get('status')}).")
    inv = {m["id"]: m for m in inv_items}
    hook = _hook(plan.get("hook"), probs)
    scenes_in = plan.get("scenes")
    lo_n, hi_n = st["tempo"]["scene_count"]
    if not isinstance(scenes_in, list) or not (lo_n <= len(scenes_in) <= hi_n):
        raise PlanError(probs + [f"장면은 {lo_n}~{hi_n}개여야 합니다(지금 {len(scenes_in) if isinstance(scenes_in, list) else '없음'})."])
    scenes = [build_scene(s if isinstance(s, dict) else {}, i, len(scenes_in), inv, probs) for i, s in enumerate(scenes_in)]
    ids = [s["id"] for s in scenes]
    if len(set(ids)) != len(ids):
        probs.append("장면 ID가 중복됩니다.")
    nsfx = sum(1 for s in scenes if s["sfx"])
    if nsfx > st["sfx"]["max_per_video"]:
        probs.append(f"효과음이 너무 많습니다({nsfx}회, {st['sfx']['max_per_video']}회 이하 — 필요한 곳에만).")
    tl = {"schema": TIMELINE_SCHEMA, "job_id": job["id"], "job_uid": job["uid"], "version": None,
          "standard_id": st["id"], "standard_version": st["standard_version"], "tempo_id": st["tempo"]["id"],
          "prompt_version": prompt_version, "canvas": st["video"]["canvas"], "fps": st["video"]["fps"],
          "hook": hook, "scenes": scenes, "media": {m["id"]: _media_ref(m) for m in inv_items},
          "thumbnails": _thumbs(plan.get("thumbnails"), inv, probs),
          "recommended_thumbnail": str(plan.get("recommended_thumbnail") or ""),
          "captions": _captions(plan.get("captions"), hook, probs, keep_link=False),
          "tempo_changes": [str(x)[:300] for x in (plan.get("tempo_changes") or [])][:10] if isinstance(plan.get("tempo_changes"), list) else []}
    if tl["recommended_thumbnail"] not in st["thumbnails"]["keys"]:
        probs.append("추천 썸네일(recommended_thumbnail)은 A~F 중 하나여야 합니다.")
    _layout(tl, probs)
    warnings = []
    if any(m["kind"] == "video" for m in inv_items) and scenes and scenes[0]["media_kind"] != "video":
        warnings.append("영상이 있는 회차인데 첫 장면이 사진입니다(영상이 음식이 아닐 수 있어 허용).")
    warnings += length_hints(tl)
    tl["warnings"] = warnings
    if probs:
        raise PlanError(probs)
    return tl


def _media_ref(m: dict) -> dict:
    return {k: m.get(k) for k in ("id", "media_row", "name", "kind", "path", "found_by", "size", "duration", "width", "height", "has_audio", "codec", "bit_rate")}


def summary(tl: dict) -> str:
    """부분수정 프롬프트용 요약(사람·AI가 읽는 표)"""
    rows = []
    for s in tl["scenes"]:
        a = s["actor"]
        rows.append({"id": s["id"], "type": s["type"], "role": s["role"], "start_frame": s["start_frame"], "end_frame": s["end_frame"],
                     "frames": s["frames"], "sec": f"{s['start_frame'] / 30:.2f}~{s['end_frame'] / 30:.2f}",
                     "media_id": s["media_id"], "seek": s["seek"], "focus": s["focus"],
                     "actor": a["asset_key"] if a else None, "position": a["position"] if a else None, "lines": s["lines"],
                     "sfx": s["sfx"]["id"] if s["sfx"] else None, "ambient": s["ambient"]})
    th = [{k: t[k] for k in ("key", "media_id", "second_media_id", "mode", "line1", "line2", "focus_y")} | {"actor": (t["actor"] or {}).get("asset_key")}
          for t in tl["thumbnails"]]
    return json.dumps({"hook": tl["hook"], "total_frames": tl["total_frames"], "scenes": rows, "thumbnails": th,
                       "recommended_thumbnail": tl["recommended_thumbnail"], "captions": tl["captions"]}, ensure_ascii=False, indent=1)


# ───────────────────────── 부분수정
def target_scene_at(tl: dict, sec: float) -> str | None:
    f = int(round(float(sec) * tl["fps"]))
    for s in tl["scenes"]:
        if s["start_frame"] <= f < s["end_frame"]:
            return s["id"]
    return tl["scenes"][-1]["id"] if tl["scenes"] and f >= tl["total_frames"] else None


def allowed_set(tl: dict, kinds: list[str], targets: list[str]) -> set[tuple[str, str]]:
    """(대상, 필드) 허용 목록. 대상: 장면 ID·hook·thumb:X·captions. targets가 비면 해당 유형의 모든 대상."""
    out = set()
    scene_ids = [s["id"] for s in tl["scenes"]]
    intro_ids = [s["id"] for s in tl["scenes"] if s["type"] in ("HOOK", "INTRO")]
    ending_ids = [s["id"] for s in tl["scenes"] if s["type"] == "ENDING"]
    tsel = [t for t in targets if t in scene_ids]
    thsel = [t for t in targets if t.startswith("thumb:")]
    for k in kinds:
        if k not in KINDS:
            raise PlanError([f"알 수 없는 수정 유형입니다({k})."])
        for kind, f in KINDS[k][1]:
            if kind == "hook":
                out.add(("hook", f))
            elif kind == "intro":
                for sid in intro_ids:
                    out.add((sid, f))
            elif kind == "ending":
                for sid in ending_ids:
                    out.add((sid, f))
            elif kind == "scene":
                for sid in (tsel or scene_ids):
                    out.add((sid, f))
            elif kind == "thumb":
                for t in (thsel or [f"thumb:{x['key']}" for x in tl["thumbnails"]]):
                    out.add((t, f))
            elif kind == "captions":
                out.add(("captions", f))
            elif kind == "cover":
                out.add(("cover", f))
    return out


def apply_patch(tl: dict, patch: dict, allowed: set[tuple[str, str]]) -> tuple[dict, list[dict]]:
    """패치를 적용한 새 타임라인과 실제 변경 목록. 허용 밖 변경·기준 위반은 PlanError(이전 타임라인은 그대로)."""
    if not isinstance(patch, dict):
        raise PlanError(["patch.json이 JSON 객체가 아닙니다."])
    if patch.get("status") == "impossible":
        raise PlanError(["요청 범위 안에서 수정할 수 없다고 판단했습니다: " + " / ".join(str(x) for x in (patch.get("problems") or ["(이유 없음)"]))])
    changes = patch.get("changes")
    if not isinstance(changes, list) or not changes:
        raise PlanError(["바꿀 내용(changes)이 없습니다."])
    new = copy.deepcopy(tl)
    probs: list[str] = []
    inv = new["media"]
    by_id = {s["id"]: s for s in new["scenes"]}
    raw = {s["id"]: _raw_scene(s) for s in new["scenes"]}
    touched_scenes = set()
    for c in changes:
        if not isinstance(c, dict):
            probs.append("변경 항목 형식이 잘못되었습니다.")
            continue
        tgt, f = str(c.get("target") or ""), str(c.get("field") or "")
        if (tgt, f) not in allowed:
            probs.append(f"요청한 수정 유형·대상 밖의 변경입니다({tgt}.{f}) — 적용하지 않았습니다.")
            continue
        val = c.get("new")
        if tgt == "hook":
            new["hook"][f] = str(val or "").strip()
        elif tgt == "captions":
            if not isinstance(val, (str if f == "category" else dict)):
                probs.append(f"업로드 문구 {f} 형식이 잘못되었습니다.")
                continue
            new["captions"][f] = val
        elif tgt == "cover":
            key = str(val or "").strip()
            if key and key not in [x["key"] for x in new["thumbnails"]]:
                probs.append(f"없는 썸네일 후보입니다({key}).")
                continue
            if key:
                new["cover"] = {"thumb": key, "frames": COVER_FRAMES}
            else:
                new.pop("cover", None)
        elif tgt.startswith("thumb:"):
            key = tgt.split(":", 1)[1]
            t = next((x for x in new["thumbnails"] if x["key"] == key), None)
            if not t:
                probs.append(f"없는 썸네일 후보입니다({key}).")
                continue
            d = _raw_thumb(t)
            d[f] = val
            nt = build_thumb(d, inv, probs)
            new["thumbnails"][new["thumbnails"].index(t)] = nt
        elif tgt in by_id:
            r = raw[tgt]
            if f == "lines" and by_id[tgt]["type"] == "ENDING" and std().get("ending"):
                probs.append(f"{tgt}: 엔딩 대사는 제작 기준 문구(‘{' / '.join(std()['ending']['lines'])}’)로 고정되어 있어 바꾸지 않습니다.")
                continue
            if f == "position":
                if not r.get("actor"):
                    probs.append(f"{tgt}: 캐릭터가 없는 장면의 위치는 바꿀 수 없습니다.")
                    continue
                r["actor"] = dict(r["actor"], position=str(val or ""))
            elif f == "actor" and isinstance(val, dict) and "position" not in val and r.get("actor"):
                r["actor"] = dict(val, position=r["actor"]["position"])
            elif f == "actor" and isinstance(val, str):
                r["actor"] = dict(r.get("actor") or {"position": "bottom_left"}, asset_key=val)
            else:
                r[f] = val
            touched_scenes.add(tgt)
        else:
            probs.append(f"없는 대상입니다({tgt}).")
    if probs:
        raise PlanError(probs)
    n = len(new["scenes"])
    for i, s in enumerate(new["scenes"]):
        if s["id"] in touched_scenes:
            ns = build_scene(raw[s["id"]], i, n, inv, probs)
            new["scenes"][i] = ns
    new["captions"] = _captions(new["captions"], new["hook"], probs)
    _hook(new["hook"], probs)
    check_thumb_distinct(new["thumbnails"], probs)
    _layout(new, probs)
    if probs:
        raise PlanError(probs)
    diff = compare(tl, new)
    outside = [d for d in diff if (d["target"], d["field"]) not in allowed]
    if outside:
        raise PlanError([f"허용 밖 필드가 바뀌었습니다: {d['target']}.{d['field']}" for d in outside])
    if not diff:
        raise PlanError(["바뀐 내용이 없습니다(현재 값과 같음)."])
    return new, diff


def length_range(tl: dict, scene_id: str) -> dict:
    """장면 길이를 바꿀 때 가능한 범위(다른 장면은 그대로 둔다는 전제) — 자동으로 고치지 않고 안내용"""
    st = std()
    s = next(x for x in tl["scenes"] if x["id"] == scene_id)
    lo, hi = st["tempo"]["scene_frames"][s["type"]]
    other = tl["total_frames"] - s["frames"]
    alo, ahi = st["tempo"]["allowed_frames"]
    need = readable_frames(s["lines"])
    if s["media_kind"] == "video":
        m = tl["media"].get(s["media_id"]) or {}
        dur = float(m.get("duration") or 0)
        hi = min(hi, int((dur - 0.04 - s["seek"]) * st["video"]["fps"])) if dur else hi
    return {"scene": scene_id, "frames": s["frames"], "min": max(lo, alo - other, need), "max": min(hi, ahi - other),
            "reading_min": need, "other_frames": other}


def _raw_scene(s: dict) -> dict:
    a = s.get("actor")
    return {"id": s["id"], "type": s["type"], "role": s["role"], "frames": s["frames"], "media_id": s["media_id"],
            "seek": s["seek"], "focus": list(s["focus"]),
            "actor": {"asset_key": a["asset_key"], "position": a["position"]} if a else None,
            "lines": list(s["lines"]), "sfx": ({"id": s["sfx"]["id"], "offset_sec": s["sfx"]["offset_frames"] / 30} if s["sfx"] else None),
            "ambient": dict(s["ambient"]), "evidence": list(s.get("evidence") or [])}


def _raw_thumb(t: dict) -> dict:
    a = t.get("actor") or {}
    return {"key": t["key"], "media_id": t["media_id"], "second_media_id": t["second_media_id"], "mode": t["mode"],
            "line1": t["line1"], "line2": t["line2"], "actor": {"asset_key": a.get("asset_key"), "x": a.get("x"), "width": a.get("width")},
            "focus_y": t["focus_y"], "concept": t["concept"]}


def compare(old: dict, new: dict) -> list[dict]:
    """수정 전후 비교: (대상, 필드, 이전, 이후). 장면 길이 변경에 따른 시작·끝 프레임 재계산은 ‘timing’으로 따로 표시."""
    out = []
    for f in HOOK_FIELDS:
        if old["hook"].get(f) != new["hook"].get(f):
            out.append({"target": "hook", "field": f, "old": old["hook"].get(f), "new": new["hook"].get(f)})
    oi = {s["id"]: s for s in old["scenes"]}
    for s in new["scenes"]:
        o = oi.get(s["id"])
        if not o:
            out.append({"target": s["id"], "field": "scene", "old": None, "new": "추가"})
            continue
        ro, rn = _raw_scene(o), _raw_scene(s)
        for f in SCENE_FIELDS:
            if f == "position":
                vo = (ro["actor"] or {}).get("position")
                vn = (rn["actor"] or {}).get("position")
            elif f == "actor":
                vo = (ro["actor"] or {}).get("asset_key")
                vn = (rn["actor"] or {}).get("asset_key")
            else:
                vo, vn = ro.get(f), rn.get(f)
            if vo != vn:
                out.append({"target": s["id"], "field": f, "old": vo, "new": vn})
    if [s["id"] for s in old["scenes"]] != [s["id"] for s in new["scenes"]]:
        out.append({"target": "scenes", "field": "order", "old": [s["id"] for s in old["scenes"]], "new": [s["id"] for s in new["scenes"]]})
    ot = {t["key"]: _raw_thumb(t) for t in old["thumbnails"]}
    for t in new["thumbnails"]:
        rt = _raw_thumb(t)
        for f in THUMB_FIELDS:
            if ot.get(t["key"], {}).get(f) != rt.get(f):
                out.append({"target": f"thumb:{t['key']}", "field": f, "old": ot.get(t["key"], {}).get(f), "new": rt.get(f)})
    for f in CAPTION_FIELDS:
        if old["captions"].get(f) != new["captions"].get(f):
            out.append({"target": "captions", "field": f, "old": old["captions"].get(f), "new": new["captions"].get(f)})
    oc, nc = cover_key(old), cover_key(new)
    if oc != nc:
        out.append({"target": "cover", "field": "thumb", "old": oc or None, "new": nc or None})
    return out


COVER_FRAMES = 1  # 첫 프레임 1장(1/30초)만 표지로 바꾼다 — 길이·장면·소리는 그대로


def cover_key(tl: dict) -> str:
    return str((tl.get("cover") or {}).get("thumb") or "")


def timing_shift(old: dict, new: dict) -> list[str]:
    """시작·끝 프레임만 바뀐 장면(길이 변경의 후속 재계산)"""
    oi = {s["id"]: s for s in old["scenes"]}
    return [s["id"] for s in new["scenes"] if s["id"] in oi and
            (oi[s["id"]]["start_frame"], oi[s["id"]]["end_frame"]) != (s["start_frame"], s["end_frame"])]


def render_scope(diff: list[dict]) -> str:
    tg = {d["target"] for d in diff}
    if all(t.startswith("thumb:") or t == "captions" for t in tg):
        return "captions" if all(t == "captions" for t in tg) else "thumbnails"
    return "video"


def video_part(tl: dict) -> dict:
    """영상에 영향을 주는 부분만(같으면 영상을 다시 만들 필요 없음)"""
    ck = cover_key(tl)
    cov = None
    if ck:  # 표지로 쓴 썸네일이 바뀌면 영상 첫 프레임도 다시 만들어야 한다
        t = next((x for x in tl["thumbnails"] if x["key"] == ck), None)
        cov = {"thumb": ck, "frames": tl["cover"].get("frames", COVER_FRAMES), "design": _raw_thumb(t) if t else None}
    return {"hook": tl["hook"], "scenes": [{k: v for k, v in s.items() if k != "evidence"} for s in tl["scenes"]],
            "canvas": tl["canvas"], "fps": tl["fps"], "standard_id": tl["standard_id"], "cover": cov}
