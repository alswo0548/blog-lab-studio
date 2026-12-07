"""모의 Codex의 숏폼 응답(실제 Codex 호출 없음). 앱이 만든 자료/숏폼_자료목록.json만 보고 범용 기획안을 만든다.

특정 회차(장어 등)를 하드코딩하지 않는다 — 자료 목록의 사진·영상 개수·길이만으로 9장면 기획안을 만든다.
환경(또는 CODEX_HOME/mock_env.json) MOCK_SF:
  ok(기본) | badplan(검증 실패: 장면 길이 범위 밖) | noout(결과 파일 없음) | badjson(JSON 아님) | insufficient
  | badcaption(업로드 정보에 금지 브랜드명·이모지) | outside(부분수정: 요청 밖 필드 변경)
MOCK_SF_PATCH: 부분수정 패치 changes(JSON 목록)를 그대로 쓰게 함(없으면 요청 유형에 맞춰 작은 변경)
"""
import json
import os
from pathlib import Path

FR = [45, 60, 81, 30, 69, 78, 63, 84, 90]  # v0.8.1: 기준 food-tempo-20s-cta-v2(모범 영상 20초 — 엔딩 3초)
TYPES = ["HOOK", "INTRO", "FOOD", "FOOD", "FOOD", "FOOD", "FOOD", "EXPERIENCE", "ENDING"]
ROLES = ["질문", "위치", "조리 경험", "음식 단독", "첫 조합", "나의 선택", "동행의 선택", "방문 경험", "인사"]
ACT = [None, ("arae_extend", "intro_left", ["여기 소개할게요"], "info"),
       ("mollae_munch", "bottom_left_large", ["한입 먹어볼까"], None), None,
       ("geurae_smile", "mid_right", ["색이 정말 좋아요"], None),
       ("yorae_grin", "bottom_left", ["이 조합 최고야"], "happy"),
       ("mollae_cheeks", "bottom_left", ["또 먹고 싶다"], None),
       ("arae_explain", "bottom_left_large", ["천천히 즐겼어요"], None),
       ("arae_wave", "ending_cta", ["자세한 후기는", "아래 본문에서 봐요!"], None)]


def captions(store: str, bad: bool = False) -> dict:
    import re
    c = {"schema": "araetoon-shortform-captions/1", "category": "맛집",
         "place": {"name": store, "tag": store,
                   "info": [{"label": "주소", "value": "테스트시 테스트로 1", "source": "질문지(모의)", "needs_check": False},
                            {"label": "영업시간", "value": "11:00~21:00", "source": "원고 1편(모의)", "needs_check": True}]},
         "naver_clip": {"intro": f"{store} 다녀왔어요.", "story": "직접 먹어 본 메뉴를 짧게 담았어요.\n천천히 즐기기 좋았어요.",
                        "hashtags": ["#테스트맛집", "#" + re.sub(r"[^0-9A-Za-z가-힣]", "", store)]},
         "youtube": {"title": f"{store} 방문 기록", "intro": "짧게 다녀온 기록이에요.", "story": "실제로 먹은 메뉴 위주로 담았어요.",
                     "hashtags": ["#테스트맛집"], "studio_tags": ["테스트 맛집", store, "방문 기록"]},
         "instagram": {"intro": "아래툰 친구들과 다녀온 곳.", "story": "직접 먹어 본 메뉴를 담았어요.", "hashtags": ["#테스트맛집"]}}
    if bad:
        c["youtube"]["title"] = "아래툰 최고 맛집 😋"
    return c


FR_V1 = [45, 60, 81, 30, 69, 78, 63, 84, 30]  # 기준 food-tempo-18s-v1(v0.8.0) — 프롬프트가 v1이면 그대로 따름
END_V1 = ("end_wave", "ending_left", ["또 만나요"], None)


def plan(listing: dict, store: str, mode: str, legacy: bool = False) -> dict:
    media = listing["media"]
    fr_list = FR_V1 if legacy else FR
    acts = ACT[:-1] + [END_V1] if legacy else ACT
    vids = [m for m in media if m["kind"] == "video" and float(m.get("duration") or 0) > 0]
    imgs = [m for m in media if m["kind"] == "image"]
    order = (vids[:1] + imgs + vids[1:]) or media
    scenes = []
    for i, (fr, ty) in enumerate(zip(fr_list, TYPES)):
        cand = order[i % len(order)]
        if cand["kind"] == "video" and float(cand.get("duration") or 0) < fr / 30 + 0.2:
            cand = (imgs or order)[i % len(imgs or order)]
        a = acts[i]
        scenes.append({"id": f"S{i + 1:02d}", "type": ty, "role": ROLES[i], "frames": fr, "media_id": cand["id"],
                       "seek": 0.0, "focus": [0.5, 0.5],
                       "actor": {"asset_key": a[0], "position": a[1]} if a else None, "lines": a[2] if a else [],
                       "sfx": {"id": a[3], "offset_sec": 0.18} if a and a[3] else None,
                       "ambient": {"use": False, "gain": 0, "reason": "확인 불가(모의)"}, "evidence": ["모의 근거"]})
    if mode == "badplan":
        scenes[0]["frames"] = 200
    ids = [m["id"] for m in media]
    modes = ["bleed", "paper", "postcard", "duo", "brown", "postcard"]
    actors = ["arae_pointer", "mollae_munch", "geurae_smile", "yorae_grin", "arae_nod", "mollae_hug_food"]
    thumbs = []
    for k, key in enumerate("ABCDEF"):
        mid = ids[k % len(ids)]
        thumbs.append({"key": key, "media_id": mid, "second_media_id": ids[(k + 1) % len(ids)] if modes[k] == "duo" else None,
                       "mode": modes[k], "line1": f"후보{key} 제목", "line2": f"둘째줄 {k + 1}",
                       "actor": {"asset_key": actors[k], "x": 120 + k * 70, "width": 320 + k * 20}, "focus_y": 0.5, "concept": f"모의 후보 {key}"})
    return {"schema": "araetoon-shortform-plan/1", "status": "insufficient" if mode == "insufficient" else "ok",
            "problems": ["사진이 부족함(모의)"] if mode == "insufficient" else [],
            "hook": {"title": "오늘의 한 접시", "question": "여기 어디일까요?", "store": store[:20], "region": "테스트시"},
            "scenes": scenes, "thumbnails": thumbs, "recommended_thumbnail": "B",
            "captions": captions(store, mode == "badcaption"), "tempo_changes": []}


def patch(req: dict, mode: str) -> dict:
    env = os.environ.get("MOCK_SF_PATCH")
    if env:
        return {"schema": "araetoon-shortform-patch/1", "status": "ok", "changes": json.loads(env)}
    kinds, targets = req.get("kinds") or [], req.get("targets") or []
    allowed = req.get("allowed") or []
    ch = []
    sid = next((t for t in targets if t.startswith("S")), "S03")
    if "lines" in kinds:
        ch.append({"target": sid, "field": "lines", "new": ["다시 봐도 좋아요"]})
    if "intro" in kinds:
        ch.append({"target": "hook", "field": "title", "new": "다시 보는 한 접시"})
    if "thumbnail" in kinds:
        k = next((t for t in targets if t.startswith("thumb:")), "thumb:A")
        ch.append({"target": k, "field": "line1", "new": "새 제목"})
    if mode == "outside":
        ch.append({"target": "S01", "field": "frames", "new": 50})
    return {"schema": "araetoon-shortform-patch/1", "status": "ok", "changes": ch, "allowed_seen": allowed}


def run(cwd: Path, prompt: str) -> bool:
    """숏폼 작업 폴더면 결과를 만들고 True"""
    data = cwd / "자료"
    res = cwd / "결과"
    mode = os.environ.get("MOCK_SF", "ok")
    if not ((data / "숏폼_자료목록.json").is_file() or (data / "숏폼_수정요청.json").is_file() or (data / "숏폼_업로드정보요청.json").is_file()):
        return False
    res.mkdir(exist_ok=True)
    if mode == "noout":
        return True
    import re
    m = re.search(r"회차 제목:\s*([^\n]+)", prompt)
    store = re.sub(r"\[[^\]]*\]", "", os.environ.get("MOCK_SF_STORE") or (m.group(1).strip() if m else "테스트 식당")).strip()[:20]
    if (data / "숏폼_업로드정보요청.json").is_file():
        out, name = captions(store, mode == "badcaption"), "captions.json"
        out["naver_clip"]["intro"] = "다시 쓴 도입 문구예요."
    elif (data / "숏폼_수정요청.json").is_file():
        out, name = patch(json.loads((data / "숏폼_수정요청.json").read_text(encoding="utf-8")), mode), "patch.json"
    else:
        out, name = plan(json.loads((data / "숏폼_자료목록.json").read_text(encoding="utf-8")), store, mode,
                         legacy="food-tempo-18s-v1" in prompt), "plan.json"
    text = "{not json" if mode == "badjson" else json.dumps(out, ensure_ascii=False, indent=1)
    (res / name).write_text(text, encoding="utf-8")
    return True
