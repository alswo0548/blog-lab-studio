"""모의 Codex v1.0.0 — 파생 소재 추천·인스타툰·스레드 응답(실제 Codex 호출 없음).

자료/<요청>.json만 보고 결과/<출력>.json을 만든다. MOCK_STUDIO: ok | bad | noout | zero(추천 0개)
"""
import json
import re
from pathlib import Path


def _w(cwd: Path, name: str, data) -> None:
    (cwd / "결과").mkdir(exist_ok=True)
    (cwd / "결과" / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _sentences(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("[", "#", "!", "<")):
            continue
        for s in re.split(r"(?<=[.!?요다])\s+", line):
            s = s.strip()
            if 8 <= len(s) <= 110:
                out.append(s)
    return out


def _derive(cwd: Path, req: dict, mode: str) -> None:
    sents = _sentences(req["manuscript"])
    title = req["source"]["title"] or "글"
    if mode == "zero" or not sents:
        _w(cwd, "소재추천.json", {"items": [], "note": "원고에서 따로 떼어 낼 만한 갈등·공감·정보 순간을 찾지 못했어요(모의)."})
        return
    items = [
        {"id": "c1", "target_types": ["instatoon"], "title": f"{title[:20]} — 기대와 현실", "story_direction": "기대했던 장면과 실제 장면을 대비하는 4~6장 툰",
         "reason": "원고에 기대와 다른 순간이 있음", "hook": "생각했던 거랑 달랐어요", "evidence_refs": [sents[0]], "fact_mode": "real",
         "optional_media_refs": [], "missing_facts": [], "warnings": []},
        {"id": "c2", "target_types": ["thread"], "title": f"{title[:20]} 꿀팁 한 줄", "story_direction": "실제로 도움이 된 팁 하나를 짧은 글로",
         "reason": "정보 가치", "hook": "이건 알고 가면 좋아요", "evidence_refs": [sents[min(1, len(sents) - 1)]], "fact_mode": "real",
         "optional_media_refs": [], "missing_facts": ["정확한 가격은 원고에 없음"], "warnings": []},
        {"id": "c3", "target_types": ["instatoon", "thread"], "title": f"{title[:20]} 친구 반응", "story_direction": "함께 간 사람의 반응을 상상해 확장",
         "reason": "공감", "hook": "", "evidence_refs": [], "fact_mode": "hypothetical", "optional_media_refs": [], "missing_facts": [], "warnings": []},
    ]
    for s in req.get("saved_material_titles") or []:  # 이미 저장된 소재와 같은 제목은 넣지 않음(실제 지침과 같게)
        items = [i for i in items if i["title"] != s]
    if mode == "bad":
        items += [{"id": "x1", "title": "대상 없는 후보", "target_types": ["shorts"]},
                  {"id": "x2", "title": items[0]["title"], "target_types": ["thread"]},
                  {"id": "x3", "title": "지어낸 근거", "target_types": ["thread"], "evidence_refs": ["원고에 없는 문장입니다"], "fact_mode": "real"},
                  "문자열 후보"] + [{"id": f"y{i}", "title": f"넘치는 후보 {i}", "target_types": ["thread"], "fact_mode": "idea"} for i in range(5)]
    _w(cwd, "소재추천.json", {"items": items, "note": ""})


def _toon(cwd: Path, req: dict, mode: str) -> None:
    cands = req["asset_candidates"]
    arae = (cands.get("아래") or [{}])[0].get("key", "")
    yorae = (cands.get("요래") or [{}])[0].get("key", "")
    title = (req["material"].get("title") or "인스타툰")[:20]
    hdr = lambda t: [{"layer_id": "H1", "type": "text", "x": 82, "y": 85, "value": t, "size": 32, "style": "title", "color": "#325c50", "anchor": "lm"},
                     {"layer_id": "H2", "type": "text", "x": 998, "y": 85, "value": "{{page}} / {{total}}", "size": 27, "style": "title", "color": "#325c50", "anchor": "rm"}]
    pages = [
        {"page_id": "p01", "label": "표지", "type": "A", "background": "#fbf5e8", "layers": hdr("아래툰") + [
            {"layer_id": "T1", "type": "text", "x": 540, "y": 300, "value": title, "size": 70, "style": "title", "color": "#42372f"},
            {"layer_id": "A1", "type": "actor", "asset": arae, "x": 540, "bottom": 1150, "w": 600, "h": 600, "shadow": True}]},
        {"page_id": "p02", "label": "", "type": "A", "background": "#f1f2e7", "layers": hdr("그날") + [
            {"layer_id": "B1", "type": "bubble", "coords": [140, 300, 640, 420], "tip": [420, 520], "side": "bottom", "value": "생각보다 좋았어!", "size": 40, "fill": "#ffffff", "speaker": "아래"},
            {"layer_id": "A1", "type": "actor", "asset": arae, "x": 400, "bottom": 1150, "w": 480, "h": 520, "shadow": True},
            {"layer_id": "A2", "type": "actor", "asset": yorae, "x": 780, "bottom": 1150, "w": 360, "h": 420, "shadow": True, "flip": True}]},
    ]
    reqs = []
    if req.get("photos"):
        pages.append({"page_id": "p03", "label": "실제 사진", "type": "C", "background": "#fbf5e8", "layers": hdr("실제로는") + [
            {"layer_id": "P1", "type": "photo", "asset": "photo:" + req["photos"][0]["id"], "coords": [120, 220, 960, 1000], "r": 24},
            {"layer_id": "T1", "type": "text", "x": 540, "y": 1120, "value": "진짜 이랬어요", "size": 48}]})
    if mode == "needasset":
        reqs.append({"id": "R1", "key": "new_arae_umbrella", "kind": "actor", "purpose": "비 오는 장면", "reason": "우산 든 아래가 인덱스에 없음",
                     "look": "우산 든 아래 전신", "spec": "투명 PNG 600px 이상", "reusable": True, "pages": ["p04"]})
        pages.append({"page_id": "p04", "label": "", "type": "A", "background": "#eef0e4", "layers": hdr("비") + [
            {"layer_id": "A1", "type": "actor", "asset": "new_arae_umbrella", "x": 540, "bottom": 1150, "w": 500, "h": 600}]})
    if mode == "unknown":
        next(l for l in pages[1]["layers"] if l["type"] == "actor")["asset"] = "arae_flying_dragon"
    if mode == "bad":
        pages[0]["layers"].append({"layer_id": "X1", "type": "script", "value": "rm -rf"})
        pages[1]["layers"][0]["coords"] = [700, 300, 100, 400]
    mb = "MBTI" in (req["material"].get("title") or "") + (req["material"].get("body") or "")
    cap = "모의 캡션입니다." + ("\n\n※ 아래의 성격을 바탕으로 구성한 이야기입니다.\nMBTI는 가볍게 재미로 즐겨주세요 :)" if mb else "")
    _w(cwd, "인스타툰.json", {"title": title, "mbti": mb, "mbti_name": "아래" if mb else "", "fact_mode": "real",
                             "story": {"hook": "모의", "development": "", "ending": "", "real_or_fiction": "real"},
                             "pages": pages, "caption": cap, "hashtags": ["아래툰", "인스타툰"], "evidence_refs": [],
                             "asset_requests": reqs, "warnings": [], "qa_notes": ["모의 결과"]})


def _toon_patch(cwd: Path, req: dict, mode: str) -> None:
    pages = []
    for p in req["pages"]:
        p = json.loads(json.dumps(p))
        for l in p["layers"]:
            if l["type"] in ("bubble",):
                l["value"] = "수정했어요!"
                break
        else:
            p["background"] = "#eef0e4"
        pages.append(p)
    out = {"pages": pages, "notes": "모의 수정", "affects_other_pages": [{"page_id": "p01", "reason": "모의 알림"}]}
    if mode == "outscope":
        out["pages"].append({"page_id": "p01", "background": "#000000", "layers": []})
    if req["scope"]["caption"]:
        out["caption"] = "고친 캡션"
        out["hashtags"] = ["아래툰", "고침"]
    _w(cwd, "인스타툰수정.json", out)


def _thread(cwd: Path, req: dict, mode: str) -> None:
    title = (req["material"].get("title") or "스레드")[:30]
    nar = req["options"]["narrator"]
    body = f"{title} 다녀왔어요. 생각보다 바람이 시원해서 한참 걸었어요. 다음엔 아침 일찍 가 볼래요."
    posts = [{"block_id": "b1", "text": body}]
    if mode == "chain" and req["options"]["allow_chain"]:
        posts = [{"block_id": "b1", "text": body}, {"block_id": "b2", "text": "주차는 입구 쪽이 편했어요."}, {"block_id": "b3", "text": "끝으로, 너무 덥지 않을 때 가세요."}]
    if mode == "long":
        posts = [{"block_id": "b1", "text": ("아주 긴 문단입니다. " * 40).strip() + "\n\n" + ("두 번째 문단도 깁니다. " * 20).strip()}]
    if mode == "bad":
        posts = [{"block_id": "b1", "text": ""}]
    refs = [p["id"] for p in req.get("photos_available") or []][:1] + ["없는사진"]
    _w(cwd, "스레드.json", {"title": title, "mode": "chain" if len(posts) > 1 else "single", "narrator": "아래" if nar == "auto" else nar,
                           "tone": req["options"]["tone"], "posts": posts, "optional_topic_tag": "담양여행",
                           "optional_media_refs": refs, "evidence_refs": [], "fact_mode": "real", "warnings": [], "questions": []})


def _thread_patch(cwd: Path, req: dict, mode: str) -> None:
    out = {"posts": [{"block_id": b["block_id"], "text": b["text"] + " (고침)"} for b in req["blocks"]], "notes": "모의 수정",
           "affects_other_blocks": [{"block_id": "b9", "reason": "모의 알림"}]}
    if mode == "outscope" and req["others"]:
        out["posts"].append({"block_id": req["others"][0]["block_id"], "text": "범위 밖"})
    _w(cwd, "스레드수정.json", out)


def run(cwd: Path, prompt: str, mode: str) -> bool:
    d = cwd / "자료"
    if (d / "소재추천요청.json").is_file():
        if mode != "noout":
            _derive(cwd, json.loads((d / "소재추천요청.json").read_text(encoding="utf-8")), mode)
        return True
    for name, fn in (("인스타툰요청.json", "_toon"), ("인스타툰수정요청.json", "_toon_patch"), ("스레드요청.json", "_thread"),
                     ("스레드수정요청.json", "_thread_patch")):
        if (d / name).is_file():
            f = globals().get(fn)
            if f and mode != "noout":
                f(cwd, json.loads((d / name).read_text(encoding="utf-8")), mode)
            return True
    return False
