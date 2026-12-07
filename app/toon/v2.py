"""V2(ARAE_TOON_ISFJ_01_V2) 폴더 → toon-v1 작품 문서 변환(읽기만).

- scenes/NN.json의 레이어를 그대로 옮기고 page_id(p01…)·layer_id(L01…)·seed(740+번호 — V2와 같은 종이 질감)를 붙인다.
- ‘02 / 07’처럼 페이지 번호/총 장수를 쓴 글자는 {{page}} / {{total}}로 바꿔, 순서를 바꾸면 그 페이지만 다시 그린다(그린 결과는 같음).
- 자산: 폴더가 ARAETOON 안이면 araetoon_path(경로+해시, 복사 없음), 밖이면 작품 자산(work)으로 보관.
  V2 assets/는 공식 원본을 손질(여백·마스킹)한 작품용 사본이라 공식 인덱스 파일과 해시가 다르다 — 픽셀 재현을 위해 V2 사본을 쓴다.
- coast.png는 V2에서 ‘승인 대기’ 배경 — 상태를 그대로 표시한다(공식 등록하지 않음).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..shortform import assets as sfa
from . import assets as ta


def _read(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def _caption(path: Path) -> tuple[str, list[str]]:
    if not path.is_file():
        return "", []
    lines = path.read_text(encoding="utf-8-sig").rstrip().splitlines()
    tags: list[str] = []
    while lines and re.fullmatch(r"\s*(#\S+\s*)+", lines[-1]):
        tags = re.findall(r"#(\S+)", lines.pop()) + tags
    return "\n".join(lines).rstrip(), tags


def import_dir(folder: Path, title: str = "") -> dict:
    folder = Path(folder)
    scenes = sorted((folder / "scenes").glob("*.json"))
    if not scenes:
        raise ta.ToonAssetError("scenes/ 폴더에 장면 JSON이 없습니다.")
    usage = {r["key"]: r for r in _read(folder / "ASSET_USAGE.json")}
    root = sfa.root(required=False)
    inside = False
    if root:
        try:
            folder.resolve().relative_to(root.resolve())
            inside = True
        except ValueError:
            inside = False
    total = len(scenes)
    pages, used = [], set()
    for sp in scenes:
        s = _read(sp)
        n = int(s["id"])
        layers = []
        for i, l in enumerate(s["layers"]):
            l = dict(l)
            if l["type"] == "text" and str(l.get("value")) == f"{n:02} / {total:02}":
                l["value"] = "{{page}} / {{total}}"
            if l.get("asset"):
                used.add(l["asset"])
            layers.append({"layer_id": f"L{i + 1:02}", **l})
        pages.append({"page_id": f"p{n:02}", "label": "표지" if n == 1 else "", "type": s.get("type", "A"), "background": s["background"],
                      "seed": 740 + n, "layers": layers})
    assets = {}
    for k in sorted(used):
        r = usage[k]
        p = folder / r["path"]
        kind = "photo" if any(l.get("asset") == k and l["type"] == "photo" for pg in pages for l in pg["layers"]) else "actor"
        status = "pending_official" if r.get("status") or str(r.get("asset_id", "")).find("/pending/") >= 0 else "work_copy"
        if inside:
            rel = p.resolve().relative_to(root.resolve()).as_posix()
            assets[k] = {"source": "araetoon_path", "ref": rel, "sha256": ta.file_sha(p), "kind": kind, "status": status,
                         "label": r.get("asset_id", ""), "request_id": ""}
        else:
            e = ta.store_work_file(p, kind, r.get("asset_id", k))
            e.pop("info", None)
            e["status"] = status
            assets[k] = e
    caption, tags = _caption(folder / "Caption.txt")
    spec = _read(folder / "DESIGN_SPEC.json") if (folder / "DESIGN_SPEC.json").is_file() else {}
    return {"schema": "toon-v1", "title": title or "아래툰 · ISFJ가 친구들이랑 여행을 가면?", "mbti": "MBTI" in caption, "mbti_name": "아래",
            "fact_mode": "fiction", "canvas": spec.get("canvas") or [1080, 1350], "pages": pages, "assets": assets,
            "caption": caption, "hashtags": tags, "story": {"source": "V2 가져오기", "folder": folder.name},
            "evidence_refs": [], "asset_requests": [], "warnings": [], "qa_notes": []}
