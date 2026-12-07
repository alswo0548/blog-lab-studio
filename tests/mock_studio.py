"""모의 Codex의 v1.0.0 응답(실제 Codex 호출 없음) — 여행 쇼츠 구성·수정, 인스타툰, 스레드, 파생 소재 추천.

앱이 만든 자료/<요청>.json만 보고 결과/<출력>.json을 만든다(특정 회차를 하드코딩하지 않음).
환경(또는 CODEX_HOME/mock_env.json) MOCK_STUDIO: ok(기본) | bad(모르는 장면·캐릭터·허용 안 된 op 섞기) | noout(결과 없음)
"""
import json
import os
from pathlib import Path


def _w(cwd: Path, name: str, data) -> None:
    (cwd / "결과").mkdir(exist_ok=True)
    (cwd / "결과" / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _travel(cwd: Path, req: dict, out: str, mode: str) -> None:
    places = {p["id"]: p for p in req["places"]}
    if req["kind"] == "revise":
        s0 = req["scenes"][0]
        data = {"edits": [{"op": "scene", "id": s0["id"], "lines": ["요청대로 바꾼 대사예요."]}], "note": "첫 장면 대사만 바꿨어요(모의)."}
        if mode == "bad":
            data["edits"].append({"op": "remove_scene", "id": s0["id"]})
        _w(cwd, out, data)
        return
    scenes = []
    for s in req["scenes"]:
        p = places.get(s["place"], {})
        scenes.append({"id": s["id"], "lines": [f"{p.get('short', '여기')}에 들렀어요.", "천천히 둘러봤어요."], "side": s.get("side") or "left"})
    usable = [k for k, m in req["media"].items() if m["people"] in ("clear", "user_ok")]
    data = {"title": req["title"], "hook": req.get("hook") or "", "scenes": scenes,
            "ending": {"lines": req["ending"]["lines"]}, "covers": [{"key": k, "media": usable[i % len(usable)]} for i, k in enumerate(("recommended", "B", "C"))] if usable else []}
    if mode == "bad":
        data["scenes"].append({"id": "S99", "lines": ["없는 장면"]})
        data["scenes"][0]["actor"] = "없는_캐릭터_키"
    _w(cwd, out, data)


def run(cwd: Path, prompt: str) -> bool:
    mode = os.environ.get("MOCK_STUDIO", "ok")
    d = cwd / "자료"
    for req_name, out_name in (("여행_기획요청.json", "여행_기획.json"), ("여행_수정요청.json", "여행_수정.json")):
        if (d / req_name).is_file():
            if mode != "noout":
                _travel(cwd, json.loads((d / req_name).read_text(encoding="utf-8")), out_name, mode)
            return True
    try:
        import mock_studio_content  # 인스타툰·스레드·파생 소재(있을 때)
    except ImportError:
        return False
    return mock_studio_content.run(cwd, prompt, mode)
