"""v1.0.0 인스타툰 작품 문서(toon-v1) 구조 검증·정리.

작품 문서 = {schema, title, mbti, mbti_name, fact_mode, canvas, pages[], assets{}, caption, hashtags[], story{}, evidence_refs[],
            asset_requests[], warnings[], qa_notes[]}
- page = {page_id(고정), label, type(A/B/C/D 섞기 가능), background, seed(종이 질감 — 만들 때 정해 고정), layers[]}
- layer = {layer_id(고정), type, …} — type: text·bubble·rect·ellipse·polygon·line·photo·actor. 자산은 문서 assets의 키로만 가리킨다
  (경로 문자열·실행 코드 불가). 알 수 없는 속성은 버리고 경고한다.
- assets[key] = {source: araetoon(공식 인덱스 키)|araetoon_path(ARAETOON 안 상대 경로+해시 — 작품 전용·승인 대기)|work(작품 폴더의
  해시 이름 파일 — 사용자가 올린 사진·승인한 새 에셋), ref, sha256, kind(actor/photo/background), status, label, request_id}
"""
from __future__ import annotations

import math
import re

SCHEMA = "toon-v1"
LAYER_TYPES = ("text", "bubble", "rect", "ellipse", "polygon", "line", "photo", "actor")
STYLES = ("title", "dialogue", "strong")
ANCHORS = {a + b for a in "lmr" for b in "atmsbd"}
SIDES = ("top", "bottom", "left", "right")
SOURCES = ("araetoon", "araetoon_path", "work")
ASSET_KINDS = ("actor", "photo", "background", "prop")
FACT_MODES = ("", "real", "mixed", "fiction", "hypothetical", "unconfirmed")
ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
KEY_RE = re.compile(r"^[A-Za-z0-9_\-.가-힣]{1,80}$")
COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
MAX_PAGES = 30
MAX_LAYERS = 80
MAX_TEXT = 300

FIELDS = {
    "text": {"x": "num", "y": "num", "value": "str", "size": "size", "style": "style", "color": "color", "anchor": "anchor"},
    "bubble": {"coords": "box", "tip": "pt", "side": "side", "value": "str", "size": "size", "fill": "color", "speaker": "name"},
    "rect": {"coords": "box", "r": "len", "fill": "color?", "outline": "color?", "width": "width"},
    "ellipse": {"coords": "box", "fill": "color?", "outline": "color?", "width": "width"},
    "polygon": {"points": "pts", "fill": "color?"},
    "line": {"points": "pts", "color": "color", "width": "width"},
    "photo": {"asset": "asset", "coords": "ibox", "crop": "crop?", "r": "len", "fit": "fit", "pad": "color"},
    "actor": {"asset": "asset", "x": "int", "bottom": "int", "w": "dim", "h": "dim", "flip": "bool", "rotation": "deg",
              "opacity": "unit", "shadow": "bool", "clip_ok": "bool"},
}
REQUIRED = {"text": ("x", "y", "value", "size"), "bubble": ("coords", "tip", "side", "value"), "rect": ("coords",), "ellipse": ("coords",),
            "polygon": ("points",), "line": ("points", "color"), "photo": ("asset", "coords"), "actor": ("asset", "x", "bottom", "w", "h")}
DEFAULTS = {"bubble": {"size": 34, "fill": "#ffffff"}, "rect": {"r": 0, "fill": None, "outline": None, "width": 1},
            "ellipse": {"fill": None, "outline": None, "width": 1}, "line": {"width": 2}, "photo": {"r": 0}, "actor": {"shadow": False, "flip": False}}


class SchemaError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems[:5]))
        self.problems = problems


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check(kind: str, v, W: int, H: int, assets: dict) -> tuple[bool, object]:
    """(ok, 정리된 값) — 범위는 캔버스의 ±절반까지(의도적인 걸침 허용, 잘림은 렌더러가 경고)."""
    lo_x, hi_x, lo_y, hi_y = -W / 2, W * 1.5, -H / 2, H * 1.5
    opt = kind.endswith("?")
    k = kind.rstrip("?")
    if opt and v is None:
        return True, None
    if k == "num":
        return (_num(v) and -2 * max(W, H) <= v <= 3 * max(W, H)), v
    if k == "int":
        return (_num(v) and -2 * max(W, H) <= v <= 3 * max(W, H)), round(v) if _num(v) else v
    if k == "str":
        return isinstance(v, str) and len(v) <= MAX_TEXT, v
    if k == "name":
        return isinstance(v, str) and len(v) <= 20, v
    if k == "size":
        return _num(v) and 8 <= v <= 300, int(round(v)) if _num(v) else v
    if k == "len":
        return _num(v) and 0 <= v <= 600, int(round(v)) if _num(v) else v
    if k == "width":
        return _num(v) and 0 <= v <= 80, int(round(v)) if _num(v) else v
    if k == "dim":
        return _num(v) and 4 <= v <= 4000, int(round(v)) if _num(v) else v
    if k == "deg":
        return _num(v) and -360 <= v <= 360, v
    if k == "unit":
        return _num(v) and 0 <= v <= 1, v
    if k == "bool":
        return isinstance(v, bool), v
    if k == "style":
        return v in STYLES, v
    if k == "anchor":
        return v in ANCHORS, v
    if k == "side":
        return v in SIDES, v
    if k == "fit":
        return v in ("cover", "contain"), v
    if k == "color":
        return isinstance(v, str) and bool(COLOR_RE.match(v)), v
    if k == "asset":
        return isinstance(v, str) and v in assets, v
    if k in ("box", "ibox"):
        if not (isinstance(v, (list, tuple)) and len(v) == 4 and all(_num(t) for t in v)):
            return False, v
        x, y, x2, y2 = v
        ok = x < x2 and y < y2 and lo_x <= x and x2 <= hi_x and lo_y <= y and y2 <= hi_y
        return ok, [int(round(t)) for t in v] if k == "ibox" else list(v)
    if k == "pt":
        return (isinstance(v, (list, tuple)) and len(v) == 2 and all(_num(t) for t in v)
                and lo_x <= v[0] <= hi_x and lo_y <= v[1] <= hi_y), list(v) if isinstance(v, (list, tuple)) else v
    if k == "pts":
        ok = (isinstance(v, (list, tuple)) and 2 <= len(v) <= 64
              and all(isinstance(p, (list, tuple)) and len(p) == 2 and all(_num(t) for t in p) for p in v))
        return ok, [list(p) for p in v] if ok else v
    if k == "crop":
        ok = isinstance(v, (list, tuple)) and len(v) == 4 and all(_num(t) and 0 <= t <= 1 for t in v) and v[0] < v[2] and v[1] < v[3]
        return ok, list(v) if ok else v
    return False, v


def clean_page(p: dict, W: int, H: int, assets: dict, problems: list[str], warnings: list[str], used_ids: set) -> dict | None:
    if not isinstance(p, dict):
        problems.append("페이지 형식이 잘못되었습니다.")
        return None
    pid = str(p.get("page_id") or "")
    if not ID_RE.match(pid):
        problems.append(f"페이지 ID가 없거나 형식이 잘못되었습니다: {pid[:20]!r}")
        return None
    if pid in used_ids:
        problems.append(f"페이지 ID가 겹칩니다: {pid}")
        return None
    used_ids.add(pid)
    bg = p.get("background") or "#fbf5e8"
    if not (isinstance(bg, str) and COLOR_RE.match(bg)):
        problems.append(f"{pid}: 배경색 형식이 잘못되었습니다.")
        bg = "#fbf5e8"
    seed = p.get("seed")
    if not (isinstance(seed, int) and not isinstance(seed, bool) and 0 <= seed < 2 ** 31):
        problems.append(f"{pid}: 종이 질감 시드(seed)가 없습니다.")
        seed = 0
    layers_in = p.get("layers")
    if not isinstance(layers_in, list) or len(layers_in) > MAX_LAYERS:
        problems.append(f"{pid}: 레이어 목록이 없거나 너무 많습니다(최대 {MAX_LAYERS}).")
        layers_in = []
    layers, lids = [], set()
    for i, l in enumerate(layers_in):
        if not isinstance(l, dict) or l.get("type") not in LAYER_TYPES:
            problems.append(f"{pid}: 알 수 없는 레이어 종류({(l or {}).get('type') if isinstance(l, dict) else type(l).__name__})")
            continue
        t = l["type"]
        lid = str(l.get("layer_id") or f"L{i + 1:02}")
        if not ID_RE.match(lid) or lid in lids:
            problems.append(f"{pid}: 레이어 ID가 잘못되었거나 겹칩니다: {lid[:20]!r}")
            continue
        lids.add(lid)
        out = {"layer_id": lid, "type": t, **{k: v for k, v in DEFAULTS.get(t, {}).items()}}
        if isinstance(l.get("label"), str):
            out["label"] = l["label"][:40]
        missing = [f for f in REQUIRED[t] if f not in l]
        if missing:
            problems.append(f"{pid}/{lid}: 필수 값 없음 — {', '.join(missing)}")
            continue
        extra = [k for k in l if k not in FIELDS[t] and k not in ("layer_id", "type", "label")]
        if extra:
            warnings.append(f"{pid}/{lid}: 쓰지 않는 속성을 버렸습니다 — {', '.join(map(str, extra[:5]))}")
        bad = False
        for f, kind in FIELDS[t].items():
            if f not in l:
                continue
            ok, val = _check(kind, l[f], W, H, assets)
            if not ok:
                problems.append(f"{pid}/{lid}: {f} 값이 잘못되었습니다" + (" (문서 assets에 없는 자산)" if kind == "asset" else ""))
                bad = True
            else:
                out[f] = val
        if not bad:
            layers.append(out)
    return {"page_id": pid, "label": str(p.get("label") or "")[:40], "type": str(p.get("type") or "A")[:12], "background": bg,
            "seed": seed, "layers": layers}


def clean_assets(a, problems: list[str]) -> dict:
    out = {}
    if not isinstance(a, dict):
        problems.append("assets 형식이 잘못되었습니다.")
        return out
    for k, v in a.items():
        if not (isinstance(k, str) and KEY_RE.match(k)) or not isinstance(v, dict):
            problems.append(f"자산 키 형식이 잘못되었습니다: {str(k)[:30]!r}")
            continue
        src = v.get("source")
        ref = str(v.get("ref") or "")
        if src not in SOURCES or not ref or len(ref) > 300:
            problems.append(f"자산 {k}: 출처(source)·참조(ref)가 잘못되었습니다.")
            continue
        if src == "work" and not re.match(r"^[0-9a-f]{64}\.(png|jpg|jpeg|webp)$", ref):
            problems.append(f"자산 {k}: 작품 자산 이름이 해시 형식이 아닙니다.")
            continue
        if src == "araetoon_path" and (ref.startswith(("/", "\\")) or ":" in ref or ".." in re.split(r"[\\/]", ref)):
            problems.append(f"자산 {k}: ARAETOON 밖을 가리키는 경로입니다.")
            continue
        sha = str(v.get("sha256") or "")
        if src != "araetoon" and not re.match(r"^[0-9a-f]{64}$", sha):
            problems.append(f"자산 {k}: 해시(sha256)가 없습니다.")
            continue
        kind = v.get("kind") if v.get("kind") in ASSET_KINDS else "actor"
        out[k] = {"source": src, "ref": ref, "sha256": sha, "kind": kind, "status": str(v.get("status") or "")[:40],
                  "label": str(v.get("label") or "")[:80], "request_id": str(v.get("request_id") or "")[:40]}
    return out


def clean_requests(rs, problems: list[str]) -> list[dict]:
    out = []
    for i, r in enumerate(rs if isinstance(rs, list) else []):
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or f"R{i + 1}")
        if not ID_RE.match(rid):
            problems.append(f"에셋 요청 ID 형식이 잘못되었습니다: {rid[:20]!r}")
            continue
        key = str(r.get("key") or f"new_{rid}")
        if not KEY_RE.match(key):
            problems.append(f"에셋 요청 {rid}: 자리 키 형식이 잘못되었습니다.")
            continue
        out.append({"id": rid, "key": key, "kind": r.get("kind") if r.get("kind") in ASSET_KINDS else "actor",
                    "purpose": str(r.get("purpose") or "")[:300], "reason": str(r.get("reason") or "")[:300],
                    "look": str(r.get("look") or "")[:400], "spec": str(r.get("spec") or "")[:200],
                    "reusable": bool(r.get("reusable")), "pages": [str(p)[:40] for p in (r.get("pages") or [])][:30],
                    "status": r.get("status") if r.get("status") in ("open", "uploaded", "approved", "replaced", "dropped") else "open",
                    "candidates": [str(c)[:80] for c in (r.get("candidates") or [])][:8],
                    "pending_id": str(r.get("pending_id") or "")[:80]})
    return out


def normalize(doc: dict) -> tuple[dict, list[str], list[str]]:
    """(정리된 문서, 문제(저장 불가), 경고) — 문제가 있으면 렌더·저장하지 않는다."""
    problems: list[str] = []
    warnings: list[str] = []
    if not isinstance(doc, dict):
        raise SchemaError(["작품 문서가 JSON 객체가 아닙니다."])
    canvas = doc.get("canvas") or [1080, 1350]
    if not (isinstance(canvas, list) and len(canvas) == 2 and all(isinstance(t, int) and 200 <= t <= 4000 for t in canvas)):
        problems.append("canvas는 [가로, 세로] 정수여야 합니다.")
        canvas = [1080, 1350]
    W, H = canvas
    requests = clean_requests(doc.get("asset_requests"), problems)
    assets = clean_assets(doc.get("assets") or {}, problems)
    placeholders = {r["key"] for r in requests if r["status"] in ("open", "uploaded") and r["key"] not in assets}
    known = {**assets, **{k: {"placeholder": True} for k in placeholders}}
    pages_in = doc.get("pages")
    if not isinstance(pages_in, list) or not pages_in:
        problems.append("페이지가 없습니다(1장 이상).")
        pages_in = []
    if len(pages_in) > MAX_PAGES:
        problems.append(f"페이지가 너무 많습니다(최대 {MAX_PAGES}장).")
        pages_in = pages_in[:MAX_PAGES]
    used: set = set()
    pages = [p for p in (clean_page(p, W, H, known, problems, warnings, used) for p in pages_in) if p]
    fm = doc.get("fact_mode") if doc.get("fact_mode") in FACT_MODES else "unconfirmed"
    tags = []
    for t in doc.get("hashtags") or []:
        t = str(t).strip().lstrip("#").replace(" ", "")[:40]
        if t and t not in tags:
            tags.append(t)
    out = {"schema": SCHEMA, "title": str(doc.get("title") or "").strip()[:80], "mbti": bool(doc.get("mbti")),
           "mbti_name": str(doc.get("mbti_name") or "")[:20], "fact_mode": fm, "canvas": canvas, "pages": pages, "assets": assets,
           "caption": str(doc.get("caption") or "")[:3000], "hashtags": tags[:30],
           "story": doc.get("story") if isinstance(doc.get("story"), dict) else {},
           "evidence_refs": [str(e)[:300] for e in (doc.get("evidence_refs") or [])][:20],
           "asset_requests": requests,
           "warnings": [str(w)[:300] for w in (doc.get("warnings") or [])][:30],
           "qa_notes": [str(w)[:300] for w in (doc.get("qa_notes") or [])][:30]}
    unused = [k for k in assets if not any(l.get("asset") == k for p in pages for l in p["layers"])]
    if unused:
        warnings.append(f"쓰지 않는 자산 {len(unused)}개(문서에만 남김): {', '.join(unused[:5])}")
    return out, problems, warnings


def missing_assets(page: dict, doc: dict) -> list[str]:
    """아직 파일이 없는 새 에셋 자리(요청만 있음)를 쓰는 레이어의 자산 키."""
    return sorted({l["asset"] for l in page["layers"] if l.get("asset") and l["asset"] not in doc["assets"]})


def mbti_check(doc: dict) -> list[str]:
    cap = doc.get("caption") or ""
    has = "MBTI" in cap and ("재미" in cap or "가볍게" in cap)
    if doc.get("mbti") and not has:
        return ["MBTI 소재인데 캡션에 MBTI 안내(가볍게 재미로)가 없습니다."]
    if not doc.get("mbti") and has:
        return ["MBTI 소재가 아닌데 캡션에 MBTI 안내가 들어 있습니다."]
    return []
