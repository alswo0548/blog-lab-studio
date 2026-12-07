"""여행 쇼츠 일차 계획 — 분석·기본 자동 구성·담양 v5 설정 가져오기·직접 수정·재계산·검증(AI 없이 동작).

계획(plan) 한 개 = 일차 단위 한 편(하루 또는 인접 일차 통합). 원본 게시물·여행 기록은 바꾸지 않는다(장소 제외는 계획에만 반영).
- places: 그 단위의 방문 장소 전체(제외 표시 포함, 정확한 장소명 name·짧은 장소명 short·순서)
- route: 코스에 그릴 장소(제외하지 않았고 장면이 있는 장소를 places 순서대로) — 항상 다시 계산한다
- scenes: 장면(장소·미디어·영상 시작·초점·프레임·캐릭터·대사·위치). 같은 장소 장면이 이어지면 화살표는 움직이지 않는다
- highlight(도입·엔딩 루프), covers(썸네일 후보 3개: recommended·B·C), ending(다음 일차 예고 또는 마무리)
- people: 사용 구간별 인물 검사 결과, people_override: 사용자 확인(user_ok·user_exclude)
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
from pathlib import Path

from ... import araetoon
from .. import assets
from . import STANDARD_ID, people
from .route import RouteError, T, TS, day_label, label_problems

SCHEMA = "araetoon-travel-plan/1"
IMG = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VID = {".mp4", ".mov", ".m4v"}
SIDES = ("left", "center", "right")
FOOD = ("식당", "맛집", "국수", "갈비", "음식", "라면", "고기", "회", "시장", "카페", "디저트", "빵", "젤라또", "피자", "커피", "음료",
        "밥", "푸드", "food", "레스토랑", "포차", "주점", "맥주", "소시지", "케이크", "아이스크림", "딤섬", "누들", "국밥", "치킨")
SCENIC = ("해변", "해수욕장", "바다", "숲", "오름", "공원", "길", "산", "전망", "야경", "호수", "강", "폭포", "정원", "마을", "섬", "뷰", "노을",
          "사원", "궁", "탑", "다리", "스카이워크", "가로수", "대나무", "죽녹원")
FUN = ("체험", "놀이", "카트", "레이싱", "범퍼카", "클라이밍", "뮤지엄", "전시", "테마", "쇼", "마켓", "쇼핑", "게임", "투어", "수영")
INFO = ("숙소", "펜션", "호텔", "리조트", "공항", "역", "터미널", "게스트하우스", "에어비앤비", "캠핑", "글램핑")
ACTOR_DEFAULT = {"food": ["mollae_6_13_dish", "mollae_6_20_soup"], "scenic": ["geurae_4_25_night", "geurae_4_28_deck"],
                 "fun": ["yorae_4_16_sign", "yorae_4_29_glint"], "info": ["arae_4_17_pin"]}


class PlanProblem(ValueError):
    def __init__(self, msg: str, problems: list[str] | None = None):
        super().__init__(msg)
        self.problems = problems or [msg]


# ───────────────────────── 분석(일차·장소·미디어)
_DAY_RE = re.compile(r"(?:(\d{1,2})\s*일\s*차|day\s*0?(\d{1,2}))", re.I)


def norm(s: str) -> str:
    return re.sub(r"[\s\-_·,.()\[\]~!?'\"/]+", "", str(s or "")).lower()


def day_from_path(path: str, base: str = "") -> int | None:
    rel = str(path)
    if base:
        try:
            rel = str(Path(path).resolve().relative_to(Path(base).resolve()))
        except (ValueError, OSError):
            pass
    for part in Path(rel).parts[:-1]:  # 폴더 이름에서만(파일 이름의 ‘1일차’는 썸네일일 수 있음)
        m = _DAY_RE.search(part)
        if m:
            return int(m.group(1) or m.group(2))
    return None


def parse_route_text(text: str) -> dict[int, list[str]]:
    """질문지 ‘1일차: A > B > C / 2일차: …’ → {1: [A, B, C]}. 화살표·꺾쇠로 나눈다."""
    out: dict[int, list[str]] = {}
    if not text:
        return out
    chunks = re.split(r"(?=(?:\d{1,2})\s*일\s*차\s*[:：])", str(text))
    for ch in chunks:
        m = re.match(r"\s*(\d{1,2})\s*일\s*차\s*[:：]\s*(.*)", ch, re.S)
        if not m:
            continue
        items = parse_day_route(m.group(2))
        if items:
            out[int(m.group(1))] = items
    return out


_MEAL_RE = re.compile(r"^(간단한|간단히|가볍게)?\s*(아침|점심|저녁)(식사|밥)?(먹기)?$")  # 장소 이름 없는 식사(예: 간단한아침)
_MOVE_RE = re.compile(r"(이동|타고\s*이동|복귀|취침|휴식)$")
_SKIP = {"숙소", "집", "서쪽숙소", "동쪽숙소", "북쪽숙소", "남쪽숙소", "숙소휴식", "숙소 휴식", "숙소짐풀기", "숙소 짐풀기", "호텔", "숙소복귀"}


def parse_day_route(text: str) -> list[str]:
    """해외여행 일차 시트 동선 ‘숙소 → A → 택시이동 → B → 숙소’ → [A, B]. 교통 이동·숙소 출발/복귀·취침은 코스 장소에서 뺀다
    (장소 이름 자체는 바꾸지 않는다). 같은 장소가 연달아 나오면 한 번만."""
    items = [re.sub(r"\s+", " ", x.strip(" \t\r\n.·/")) for x in re.split(r"\s*(?:>|→|->|⇒|＞|\n)\s*", str(text or ""))]
    out = []
    for x in items:
        if not x or len(x) > 60 or x in _SKIP or _MOVE_RE.search(x) or _MEAL_RE.match(x):
            continue
        if out and out[-1] == x:
            continue
        out.append(x)
    return out


def region_words(region: str) -> set[str]:
    """지역 이름 단어(‘제주도 북서쪽’ → 제주도·제주·북서쪽) — 파일 이름 맞추기에서 장소 단서로 쓰지 않는다
    (실자료 검증: ‘제주도 가는 비행기.jpg’가 ‘아르떼뮤지엄 제주’에 붙던 문제)."""
    out = set()
    for w in re.split(r"[\s,()·]+", str(region or "")):
        w = norm(w)
        if len(w) >= 2:
            out.add(w)
            if len(w) >= 3 and w[-1] in "도시군구":
                out.add(w[:-1])
    return out


def match_score(place: dict, stem: str, skip: set[str] | None = None) -> tuple[float, int]:
    """파일 이름(정규화된 줄기)과 장소의 맞음 정도 → (점수, -위치). 0이면 연결하지 않는다.
    1) 장소 이름의 단어(2자 이상)·짧은 이름이 파일 이름에 그대로 있으면 그 길이.
    2) 없으면 두 글자 조각이 겹쳐 장소 이름 글자의 절반 이상을 덮을 때만(예: 보트운하투어 ↔ 보트투어중, 왕궁관람 ↔ 왕궁 안쪽).
    같은 점수면 파일 이름에서 먼저 나오는 장소(‘디너크루저에서의 아이콘시암’ → 디너크루저).
    skip(지역 이름 단어)과 두 글자 단어(장소 이름 전체가 아닐 때)는 단서로 쓰지 않는다."""
    skip = skip or set()
    full = norm(place["name"])
    toks = [norm(t) for t in re.split(r"[\s,()·]+", place["name"]) if len(t) >= 2] + [norm(place["short"])]
    toks = [t for t in toks if t and t not in skip and (len(t) >= 3 or t == full)]
    hits = [(len(t), -stem.find(t)) for t in toks if t in stem]
    if hits:
        return max(hits)
    if len(full) < 2:
        return (0, 0)
    covered, first = set(), None
    for i in range(len(full) - 1):
        bg = full[i:i + 2]
        j = stem.find(bg)
        if j >= 0:
            covered |= {i, i + 1}
            first = j if first is None else min(first, j)
    if len(covered) >= max(2, len(full) / 2):
        return (len(covered) * 0.9, -(first or 0))
    return (0, 0)


def place_lines(name: str) -> list[str]:
    """기본 대사(사실만): 괄호 메모(‘현재폐업’·‘북쪽숙소’ 등)는 빼고, 조사가 줄 첫머리에 오지 않게 나눈다."""
    disp = re.sub(r"\s*(\(.*?\)|\[.*?\])\s*", " ", str(name)).strip() or str(name).strip()
    if len(disp) + 8 <= 15:
        return [f"{disp}에 다녀왔어요."]
    if len(disp) + 1 <= 15:
        return [f"{disp}에", "다녀왔어요."]
    return [f"{short_name(disp)}에", "다녀왔어요."]


def short_name(name: str, region: str = "") -> str:
    """짧은 장소명 기본값(사용자가 고칠 수 있음): 지역 접두어·괄호·지점명 제거 후 최대 7자."""
    s = re.sub(r"\(.*?\)|\[.*?\]", "", str(name)).strip()
    if region:
        for r in re.split(r"\s+", region.strip()):
            if r and s.startswith(r) and len(s) > len(r) + 1:
                s = s[len(r):].strip()
    s = re.sub(r"\s*(본점|[가-힣]{1,4}점)$", "", s).strip() or s
    words = s.split()
    if len(s) > 7 and len(words) > 1:
        s = max(words, key=len) if len(max(words, key=len)) >= 3 else words[0]
    return s[:7] if len(s) > 7 else s


def kind_of(name: str) -> str:
    n = str(name)
    for k, words in (("food", FOOD), ("fun", FUN), ("info", INFO), ("scenic", SCENIC)):
        if any(w in n for w in words):
            return k
    return "scenic"


def _structured_days(job: dict) -> list[dict]:
    """구조화 원고(결과/구조화원고/*.json·회차 content*.json)의 days[] — day·label·stops[name, description]·stories[media]."""
    import json
    from ... import package
    found: dict[int, dict] = {}
    paths = []
    try:
        rd = package.results_dir(job) / "구조화원고"
        if rd.is_dir():
            paths += sorted(rd.glob("*.json"))
    except Exception:  # noqa: BLE001
        pass
    for p in paths:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for day in d.get("days") or []:
            if not isinstance(day, dict) or not isinstance(day.get("day"), int):
                continue
            n = day["day"]
            cur = found.setdefault(n, {"day": n, "label": day.get("label") or "", "stops": [], "media": {}})
            for st in day.get("stops") or []:
                nm = str((st or {}).get("name") or "").strip()
                if nm and nm not in [x["name"] for x in cur["stops"]]:
                    cur["stops"].append({"name": nm, "description": str(st.get("description") or "")})
            for b in day.get("stories") or []:
                for m in b.get("media") or []:
                    fn = str((m or {}).get("filename") or "")
                    if fn:
                        cur["media"][fn.lower()] = str(b.get("title") or b.get("heading") or "")
    return [found[k] for k in sorted(found)]


def _scan_folder(d: str, known: set[str]) -> list[Path]:
    out = []
    base = len(Path(d).parts)
    for dp, dns, fns in os.walk(d):
        if len(Path(dp).parts) - base >= 2:
            dns[:] = []
        for fn in sorted(fns):
            p = Path(dp) / fn
            if p.suffix.lower() in IMG | VID and fn.lower() not in known:
                out.append(p)
    return out


def inventory(job: dict, media_dir: str = "") -> dict:
    """숏폼 자료 목록(collect.inventory — 앱 기록 원본) + 지정 폴더에만 있는 사진·영상(여행 쇼츠용 촬영본)."""
    from .. import collect
    inv = collect.inventory(job, media_dir)
    items = list(inv["items"])
    if media_dir and Path(media_dir).is_dir():
        known = {i["name"].lower() for i in items}
        n_p = sum(1 for i in items if i["kind"] == "image")
        n_v = sum(1 for i in items if i["kind"] == "video")
        for p in _scan_folder(media_dir, known):
            vid = p.suffix.lower() in VID
            if vid:
                n_v += 1
                it = {"id": f"V{n_v:02d}", "media_row": None, "name": p.name, "kind": "video", "path": str(p), "found_by": "지정 폴더",
                      "size": p.stat().st_size}
                it.update(collect.probe_video(p))
            else:
                n_p += 1
                it = {"id": f"P{n_p:02d}", "media_row": None, "name": p.name, "kind": "image", "path": str(p), "found_by": "지정 폴더",
                      "size": p.stat().st_size}
            items.append(it)
    for it in items:
        it["day"] = day_from_path(it["path"], media_dir) if media_dir else None
        it["thumb_candidate"] = bool(it.get("thumb_candidate")) or "썸네일후보" in it["name"]
    return {"items": items, "missing": inv["missing"], "searched": inv["searched"]}


def analyze(job: dict, media_dir: str = "") -> dict:
    """일차·장소·미디어 자동 분석. 근거 우선순위: 구조화 원고 days → 질문지 ‘N일차:’ 동선 → 사진 폴더 이름."""
    from ..collect import texts
    inv = inventory(job, media_dir)
    media = {i["id"]: i for i in inv["items"]}
    days: dict[int, dict] = {}
    source = ""
    for d in _structured_days(job):
        days[d["day"]] = {"day": d["day"], "label": d["label"], "places": [s["name"] for s in d["stops"]], "media_hint": d["media"]}
        source = "구조화 원고"
    if not days:
        from ... import db
        ans = db.jload(job.get("answers") or "{}")
        for v in ans.values():
            r = parse_route_text(str(v))
            if r and sum(len(x) for x in r.values()) >= 2:
                for n, pl in r.items():
                    days[n] = {"day": n, "label": "", "places": pl, "media_hint": {}}
                source = "질문지 동선"
                break
        if not days:  # 해외여행: 일차 시트마다 ‘N일차!D12’ 동선(화살표)
            for k, v in ans.items():
                m = re.match(r"^(\d{1,2})일차!D12$", str(k))
                if m:
                    pl = parse_day_route(str(v))
                    if pl:
                        days[int(m.group(1))] = {"day": int(m.group(1)), "label": "", "places": pl, "media_hint": {}}
            if days:
                source = "질문지 일차별 동선"
    folder_days = sorted({i["day"] for i in media.values() if i.get("day")})
    if not days and folder_days:
        for n in folder_days:
            days[n] = {"day": n, "label": "", "places": [], "media_hint": {}}
        source = "사진 폴더 이름"
    if not days:
        days[1] = {"day": 1, "label": "", "places": [], "media_hint": {}}
        source = "근거 없음(당일치기로 가정 — 확인 필요)"
    region = _region(job)
    out_days = []
    for n in sorted(days):
        d = days[n]
        places = []
        for i, nm in enumerate(d["places"][:12]):
            places.append({"id": f"D{n}P{i + 1}", "name": nm, "short": short_name(nm, region), "day": n, "order": i, "kind": kind_of(nm)})
        out_days.append({"day": n, "label": d["label"], "places": places, "media_hint": d["media_hint"]})
    # 미디어 → 일차·장소 연결(폴더 이름·원고 이야기의 파일 이름·파일 이름에 장소명)
    skip_words = region_words(region)
    for it in media.values():
        name = it["name"].lower()
        if not it.get("day"):
            for d in out_days:
                if name in d["media_hint"]:
                    it["day"] = d["day"]
                    break
        it["place"] = None
        cand_days = [d for d in out_days if d["day"] == it.get("day")] or out_days
        best = ((0, 0), None)
        stem = norm(Path(it["name"]).stem)
        for d in cand_days:
            for p in d["places"]:
                sc = match_score(p, stem, skip_words)
                if sc > best[0]:
                    best = (sc, p["id"])
        if best[1]:
            it["place"] = best[1]
            if not it.get("day"):
                it["day"] = int(best[1][1:best[1].index("P")])
        it["place_basis"] = "filename" if it["place"] else ""
        it["use_rule"] = use_rule(it["name"])
        it["use_size"] = _file_size(it)
    if len(out_days) == 1:
        for it in media.values():
            it["day"] = it.get("day") or out_days[0]["day"]
    apply_confirms(media, out_days, load_confirms(job))
    apply_use(job, media)
    t = texts(job)
    return {"job_id": job["id"], "category": job["category_id"], "region": region, "title": job["title"], "source": source,
            "days": [{k: v for k, v in d.items() if k != "media_hint"} for d in out_days],
            "media": media, "missing": inv["missing"], "searched": inv["searched"], "has_manuscript": t["has_manuscript"]}


# ───────────────────────── v1.0.1 미디어-장소 연결 근거(BUG-02/03)
PLACE_BASIS = {"filename": "파일 이름에 장소명", "user": "사용자 확인", "user_day": "사용자 확인(일차만 — 장소 미확인)",
               "user_exclude": "사용자 확인: 쓰지 않음", "": "장소 미확인"}


def use_rule(name: str) -> str:
    """파일 이름의 사용 표시 — 블로그와 같은 공통 기준(`app.media_use.rule`).
    ‘사용금지’+‘쇼츠·숏츠’ → shorts_only(블로그 사용 금지·쇼츠 전용 — 장소·인물 기준은 그대로), ‘사용금지’만 → banned(제외),
    용도 불명확(쇼츠 표시만·‘금지·미사용·보류’ 등) → unclear(사용자가 정하기 전에는 쓰지 않음)."""
    from ... import media_use
    return media_use.rule(name)


def _file_size(it: dict):
    try:
        return Path(it["path"]).stat().st_size
    except (OSError, KeyError, TypeError):
        return it.get("size") or ""


def apply_use(job: dict, media: dict) -> None:
    """사용자 용도 확인(`자료_사용확인.json`)을 파일 이름 기준보다 우선해 반영."""
    from ... import media_use
    dec = media_use.load(job["id"])
    for it in media.values():
        it["use_rule"] = media_use.effective(it["name"], it.get("use_size", _file_size(it)), dec)


def use_blocked(m: dict) -> bool:
    """쇼츠에 쓰지 않는 자료: 사용 금지·용도 확인 전·사용자 제외. (쇼츠 전용은 쓸 수 있음)"""
    from ... import media_use
    return media_use.shorts_blocked(m.get("use_rule") or "") or bool(m.get("user_excluded"))


def place_linked(plan: dict, mid: str, pid: str) -> bool:
    """장면 미디어가 그 장소 자료로 확인됐는가: 분석에서 연결(파일 이름·사용자 확인) 또는 계획 안 연결(승인 설정·사용자가 직접 추가한 장소)."""
    m = (plan.get("media") or {}).get(mid) or {}
    return m.get("place") == pid or (plan.get("place_links") or {}).get(mid) == pid


def confirms_file(job: dict) -> Path:
    from .. import collect
    return collect.shortform_root(job) / "여행" / "media_places.json"


def media_key(m: dict) -> str:
    try:
        size = Path(m["path"]).stat().st_size
    except (OSError, KeyError, TypeError):
        size = m.get("size") or ""
    return f"{str(m['name']).lower()}|{size}"


def load_confirms(job: dict) -> dict:
    try:
        d = json.loads(confirms_file(job).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_confirm(job: dict, m: dict, day: int | None, place: str | None, exclude: bool = False) -> dict:
    """사용자가 직접 확인한 미디어의 일차·장소(이름) — 원본 파일·게시물은 바꾸지 않고 이 작업의 확인 기록에만 남긴다.
    place=None·exclude=False면 ‘일차만 확인(장소 모름)’, exclude=True면 ‘쓰지 않음’. 같은 파일(이름+크기)의 이전 확인은 대체."""
    from ... import db
    f = confirms_file(job)
    d = load_confirms(job)
    rec = {"name": m["name"], "day": int(day) if day else None, "place": (place or None), "exclude": bool(exclude), "by": "user", "at": db.now()}
    d[media_key(m)] = rec
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
    return rec


def apply_confirms(media: dict, out_days: list[dict], conf: dict) -> None:
    """사용자 확인 기록을 분석 결과에 반영(자동 판단보다 우선). `by`가 user인 기록만 확정으로 쓴다."""
    for it in media.values():
        c = conf.get(media_key(it))
        if not c:
            continue
        if c.get("by", "user") != "user":
            # v1.0.1 보완: 사용자가 아닌 확인(개발 검증용 대리 확인 등)은 참고 정보로만 남기고 확정 장소로 쓰지 않는다
            it["proxy_note"] = {"day": c.get("day"), "place": c.get("place"), "by": c.get("by"), "note": c.get("note", "")}
            continue
        if c.get("exclude"):
            it.update(place=None, place_basis="user_exclude", user_excluded=True)
            continue
        d = next((x for x in out_days if x["day"] == c.get("day")), None)
        if not d:
            continue
        p = next((x for x in d["places"] if x["name"] == c.get("place")), None)
        it.update(day=d["day"], place=p["id"] if p else None, place_basis="user" if p else "user_day", user_excluded=False)


_STOP = {"사용", "금지", "쇼츠", "숏츠", "숏폼", "영상", "사진", "동영상", "너무", "진짜", "정말", "완전", "귀여운", "예쁜", "이쁜", "멋있는", "멋진",
         "내사랑", "우리", "에서", "에서의", "썸네일후보", "썸네일", "후보", "mp4", "mov", "용", "사용용"}


def _tokens(stem: str) -> list[str]:
    out = []
    for w in re.split(r"[\s_\-.,()\[\]~!?']+", stem):
        w = re.sub(r"\d+", "", w).strip()
        if w.lower() in _STOP:
            continue
        w = re.sub(r"(에서의|에서|이랑|하고|과|와|의|은|는|을|를)$", "", w)
        if len(w) >= 2 and w.lower() not in _STOP and not any(w.startswith(x) for x in ("사용", "쇼츠", "숏츠")):
            out.append(w)
    return out


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?~])\s+|\n+|(?<=[다요음함])\.\s*", str(text or "")) if len(x.strip()) >= 4]


def place_hints(job: dict, an: dict, mid: str, limit: int = 3) -> list[dict]:
    """장소가 확인되지 않은 미디어의 장소 ‘후보’(자동 배정하지 않음 — 사용자 확인 화면에서 근거로만 보여 준다).
    파일 이름 단어(예: 도마뱀)가 질의응답·원고의 같은 문장에 그날 장소 이름과 함께 나오면 후보로 올리고, 그 문장을 근거로 붙인다."""
    from ... import db
    m = an["media"].get(mid)
    if not m:
        return []
    toks = _tokens(Path(m["name"]).stem)
    if not toks:
        return []
    ans = db.jload(job.get("answers") or "{}")
    docs: list[tuple[int | None, str, str]] = []
    for k, v in ans.items():
        mm = re.match(r"^(\d{1,2})일차!", str(k))
        for snt in _sentences(v):
            docs.append((int(mm.group(1)) if mm else None, "질의응답", snt))
    try:
        from ..collect import texts
        for snt in _sentences(texts(job).get("manuscript") or "")[:4000]:
            docs.append((None, "원고", snt))
    except Exception:  # noqa: BLE001
        pass
    days = [d for d in an["days"] if not m.get("day") or d["day"] == m.get("day")]
    score: dict[str, dict] = {}
    for d in days:
        for p in d["places"]:
            keys = {norm(p["name"]), norm(p.get("short") or "")} - {""}
            for dday, src, snt in docs:
                if dday is not None and dday != d["day"]:
                    continue
                ns = norm(snt)
                if not any(t.lower() in ns for t in toks) or not any(k in ns for k in keys):
                    continue
                cur = score.setdefault(p["id"], {"day": d["day"], "place_id": p["id"], "place": p["name"], "count": 0, "evidence": []})
                cur["count"] += 1
                if len(cur["evidence"]) < 2:
                    cur["evidence"].append(f"{src}: {snt[:110]}")
    out = sorted(score.values(), key=lambda x: -x["count"])[:limit]
    for x in out:
        x["note"] = "후보(자동 배정 안 함) — 같은 문장에 파일 이름 단어와 장소 이름이 함께 나옴"
    return out


def apply_confirm_to_plan(plan: dict, name: str, size_key: str, day: int | None, place: str | None, exclude: bool) -> bool:
    """사용자 확인을 기존 초안(plan)의 미디어 정보에도 반영(결과 버전은 그대로). 바뀌었으면 True."""
    changed = False
    for m in (plan.get("media") or {}).values():
        if media_key(m) != size_key:
            continue
        if exclude:
            m.update(place=None, place_basis="user_exclude", user_excluded=True)
        else:
            p = next((x for x in plan.get("places") or [] if x["name"] == place and (not day or x.get("day") == day)), None)
            m.update(day=day or m.get("day"), place=p["id"] if p else None, place_basis="user" if p else "user_day", user_excluded=False)
            if day and day in (plan.get("days") or []):
                m["unassigned"] = False
        changed = True
    return changed


def _region(job: dict) -> str:
    from ... import db
    ans = db.jload(job.get("answers") or "{}")
    for k in ("국내여행!D10", "해외여행!D10", "여행공통!D10"):
        if ans.get(k):
            v = re.sub(r"\s*(해외|국내)?\s*여행\W*$", "", str(ans[k]).strip().splitlines()[0]).strip()
            return (v or str(ans[k]).strip())[:20]
    return str(job.get("title") or "").split()[0][:10] if job.get("title") else ""


def suggest_units(an: dict) -> list[dict]:
    """기본: 하루당 한 편. 콘텐츠가 부족한 일차(사용 가능한 미디어 2개 미만 또는 장소 1곳 이하)는 인접 일차 통합 ‘제안’만(자동 적용 없음)."""
    units, hints = [], []
    for d in an["days"]:
        n = d["day"]
        cnt = sum(1 for m in an["media"].values() if m.get("day") == n)
        units.append({"unit_key": f"D{n:02d}", "days": [n], "media": cnt, "places": len(d["places"])})
        if cnt < 2 or len(d["places"]) <= 1:
            hints.append(n)
    sug = []
    for n in hints:
        nb = n + 1 if any(d["day"] == n + 1 for d in an["days"]) else (n - 1 if any(d["day"] == n - 1 for d in an["days"]) else None)
        if nb:
            a, b = sorted((n, nb))
            sug.append({"days": [a, b], "unit_key": f"D{a:02d}-{b:02d}", "reason": f"{n}일차 자료가 적어 인접 일차와 합치는 것을 제안합니다(확인 후 적용)."})
    return {"units": units, "merge_suggestions": sug}


def unit_key(days: list[int]) -> str:
    days = sorted(set(int(x) for x in days))
    if len(days) > 1 and days != list(range(days[0], days[-1] + 1)):
        raise PlanProblem("인접한 일차만 하나로 합칠 수 있습니다.")
    return f"D{days[0]:02d}" if len(days) == 1 else f"D{days[0]:02d}-{days[-1]:02d}"


# ───────────────────────── 기본 자동 구성(AI 없음)
def _people_of(m: dict, start: float = 0.0, dur: float | None = None) -> dict:
    if m["kind"] == "video":
        return people.check_video(m["path"], start, dur if dur is not None else 3.0)
    return people.check_image(m["path"])


def _actor_for(kind: str, used: list[str]) -> str | None:
    for k in ACTOR_DEFAULT.get(kind, []) + ACTOR_DEFAULT["info"]:
        if araetoon.exists(k) and (k not in used[-1:]):
            return k
    return None


def _video_window(m: dict, seconds: float) -> dict | None:
    dur = float(m.get("duration") or 0)
    if dur < seconds + 0.1 or people.name_hint(m["path"]):  # 이름에 인물 단서가 있으면 자동 선택 안 함(사용자 확인 후 직접 교체)
        return None
    rows = people.scan_video(m["path"], dur)
    if not rows:
        return {"start": 0.0, "score": 0, "persons": 0, "unscanned": True} if not people.available() else None
    w = people.best_window(rows, seconds)
    # v1.0.1: 고른 구간을 실제 사용 구간 기준(고해상도 작은 얼굴 포함)으로 다시 검사 — 통과 못 하면 이 영상은 쓰지 않는다(사진으로 대체)
    if w is not None and not people.usable(people.check_video(m["path"], w["start"], seconds)["status"]):
        return None
    return w


def auto_plan(an: dict, days: list[int], target_sec: float = 22.0) -> dict:
    """AI 없이 만드는 기본 계획(사실만: 장소명·실제 미디어). 대사는 장소 안내 수준 — AI 자동 구성으로 다듬는다.
    실제 영상이 있으면 도입·본편에 먼저 쓰고(얼굴 없는 선명한 구간), 사진은 영상이 없는 장소·세부를 보완한다."""
    days = sorted(days)
    fr = T()["frames"]
    places = [copy.deepcopy(p) for d in an["days"] if d["day"] in days for p in d["places"]]
    media = {k: v for k, v in an["media"].items() if (v.get("day") in days or (not v.get("day") and len(an["days"]) == 1))
             and not use_blocked(v)}
    # 일차를 알 수 없는 자료(폴더·파일 이름에 근거 없음)는 자동 구성에 쓰지 않고 ‘직접 교체’ 후보로만 둔다(일차 혼합 금지)
    unknown_pool = {k: dict(v, unassigned=True) for k, v in an["media"].items() if not v.get("day") and len(an["days"]) > 1
                    and not use_blocked(v)}
    warnings = []
    by_place: dict[str, list[dict]] = {}
    for m in media.values():
        if m.get("place"):
            by_place.setdefault(m["place"], []).append(m)
    # 장소가 없으면(근거 부족) 미디어 묶음으로 임시 장소 1곳
    if not places:
        places = [{"id": f"D{days[0]}P1", "name": an.get("region") or an["title"], "short": short_name(an.get("region") or an["title"]),
                   "day": days[0], "order": 0, "kind": "scenic"}]
        by_place[places[0]["id"]] = list(media.values())
        region_links = {m["id"]: places[0]["id"] for m in media.values()}  # 장소 = 지역 전체(그날 자료 전부가 이 지역 자료)
        warnings.append("일차별 방문 장소를 찾지 못했습니다 — 코스 확인 화면에서 장소를 추가·수정하세요.")
    else:
        region_links = {}
    unassigned = [m for m in media.values() if not m.get("place")]
    scenes, used_actors, used_media = [], [], set()
    n_target_scenes = max(1, len(places))
    per = max(fr["scene_min"], min(fr["scene_max"], round((target_sec * 30 - fr["intro"] - fr["ending"]) / n_target_scenes)))
    for p in places:
        pool = by_place.get(p["id"], [])
        vids = [m for m in pool if m["kind"] == "video"]
        imgs = [m for m in pool if m["kind"] == "image"]
        pick = None
        for v in vids:
            w = _video_window(v, per / 30)
            if w is not None:
                pick = ("video", v, w["start"])
                break
        if not pick:
            for im in sorted(imgs, key=lambda x: (not x.get("thumb_candidate"), x["name"])):
                st = _people_of(im)
                if people.usable(st["status"]):
                    pick = ("image", im, 0.0)
                    break
        if not pick:
            p["excluded"] = True
            p["exclude_reason"] = "쓸 수 있는 사진·영상 없음(인물 노출·자료 없음)"
            continue
        kind, m, start = pick
        used_media.add(m["id"])
        actor = _actor_for(p.get("kind", "scenic"), used_actors)
        if actor:
            used_actors.append(actor)
        scenes.append({"id": f"S{len(scenes) + 1:02d}", "place": p["id"], "media": m["id"], "start": round(start, 2) if kind == "video" else 0,
                       "focus": 0.5, "frames": per, "actor": actor, "lines": place_lines(p["name"]),
                       "side": SIDES[len(scenes) % 3], "position_y": 1000, "dialogue_delay": 0})
    if not scenes:
        raise PlanProblem("이 일차에는 쓸 수 있는 사진·영상이 없습니다(인물 노출 또는 자료 없음). 자료를 추가하거나 다른 일차와 합쳐 주세요.")
    # 도입·엔딩 하이라이트: 장소가 확인된 영상 먼저, 그다음 그날 자료로 확인된 영상(일차 미확인 자료는 쓰지 않음)
    vids_all = sorted((m for m in media.values() if m["kind"] == "video"), key=lambda m: (not m.get("place"), m["name"]))
    hl = None
    for v in vids_all:
        need = (fr["intro"] + fr["ending"]) / 30
        w = _video_window(v, need)
        if w is not None:
            hl = {"media": v["id"], "start": round(max(w["start"] + fr["ending"] / 30, fr["ending"] / 30) if float(v.get("duration") or 0) >= need + w["start"] else w["start"], 2), "focus": 0.5}
            break
    if not hl:
        first = next((s for s in scenes if media[s["media"]]["kind"] == "image"), scenes[0])
        hl = {"media": first["media"], "start": first.get("start", 0), "focus": 0.5}
    covers = []
    cands = [m for m in media.values() if m["kind"] == "image" and m.get("thumb_candidate")] + \
            [media[s["media"]] for s in scenes if media[s["media"]]["kind"] == "image"] + \
            [m for m in media.values() if m["kind"] == "image"]
    seen = set()
    if media[hl["media"]]["kind"] == "image":
        cands.insert(0, media[hl["media"]])
    for m in cands:
        if m["id"] in seen or len(covers) >= 3:
            continue
        if not people.usable(_people_of(m)["status"]):
            continue
        seen.add(m["id"])
        covers.append({"key": ("recommended", "B", "C")[len(covers)], "media": m["id"], "at": 0, "focus": 0.5})
    if len(covers) < 3 and media[hl["media"]]["kind"] == "video":
        for at in (hl["start"], hl["start"] + 1.0, hl["start"] + 2.0):
            if len(covers) < 3:
                covers.append({"key": ("recommended", "B", "C")[len(covers)], "media": hl["media"], "at": round(at, 2), "focus": 0.5})
    while len(covers) < 3 and covers:
        c = dict(covers[-1])
        c["key"] = ("recommended", "B", "C")[len(covers)]
        covers.append(c)
        warnings.append("썸네일 후보로 쓸 실사가 부족해 같은 미디어를 다시 썼습니다 — 썸네일 배경을 바꿔 주세요.")
    all_days = [d["day"] for d in an["days"]]
    nxt = [d for d in all_days if d > days[-1]]
    if nxt:
        nd = next(d for d in an["days"] if d["day"] == nxt[0])
        first_next = (nd["places"][0]["name"] if nd["places"] else "")
        ending = {"lines": [f"다음 날 {short_name(first_next)}에서는" if first_next else "다음 날에는", "무슨 일이 있었을까요?"], "side": "right",
                  "actor": T()["ending"]["actor"], "next_days": [nxt[0]]}
    else:
        ending = {"lines": ["자세한 여행 후기는", "블로그에서 봐요!"], "side": "right", "actor": T()["ending"]["actor"], "next_days": []}
    nights = len(all_days) - 1
    title = f"{an.get('region') or ''} {nights}박 {nights + 1}일".strip() if nights else f"{an.get('region') or ''} 당일치기 여행".strip()
    hook = ("첫날은 어디부터 갈까?" if days[0] == 1 else f"{days[0]}일차는 어디로 갈까?") if len(all_days) > 1 else "하루 코스 따라가 봐요"
    plan = {"schema": SCHEMA, "standard_id": STANDARD_ID, "category": an["category"], "job_id": an["job_id"], "days": days,
            "day_label": day_label(days), "title": title, "hook": hook, "places": places, "scenes": scenes, "highlight": hl,
            "covers": covers, "cover_recommended": "recommended", "ending": ending,
            "media": {k: _media_ref(v) for k, v in {**unknown_pool, **media}.items()}, "people": {}, "people_override": {},
            "place_links": region_links,
            "source": "auto(기본 구성 — AI 자동 구성 전)", "warnings": warnings}
    normalize(plan)
    rebalance(plan, target_sec)
    return plan


def _media_ref(m: dict) -> dict:
    keep = ("id", "name", "kind", "path", "duration", "width", "height", "day", "place", "thumb_candidate", "size", "media_row", "found_by",
            "unassigned", "place_basis", "use_rule", "user_excluded")
    return {k: m.get(k) for k in keep}


# ───────────────────────── 담양 v5 설정 가져오기(승인 모범답안 재현용)
def from_v5(d: dict, media_dir: str, category: str = "domestic_travel", job_id: int = 0, next_days: list[int] | None = None,
            names: dict | None = None) -> dict:
    """ARAETOON Travel_Damyang_v5 production/dayN.json → 이 프로그램의 일차 계획(같은 미디어·장면 설정). names: 짧은 이름→정확한 장소명."""
    from .. import collect
    media, ids = {}, {}

    def mid(fn: str) -> str:
        if fn in ids:
            return ids[fn]
        p = Path(media_dir) / fn
        k = f"P{len(ids) + 1:02d}" if p.suffix.lower() in IMG else f"V{len(ids) + 1:02d}"
        ids[fn] = k
        it = {"id": k, "name": fn, "kind": "image" if p.suffix.lower() in IMG else "video", "path": str(p), "day": d["day"], "place": None}
        if it["kind"] == "video":
            it.update(collect.probe_video(p))
        media[k] = it
        return k
    day = int(d["day"])
    places = [{"id": f"D{day}P{i + 1}", "short": s, "name": (names or {}).get(s, s), "day": day, "order": i, "kind": kind_of(s)}
              for i, s in enumerate(d["labels"])]
    scenes = []
    for i, s in enumerate(d["scenes"]):
        scenes.append({"id": f"S{i + 1:02d}", "place": places[s["stop"]]["id"], "media": mid(s["photo"]), "start": 0, "focus": s.get("focus", .5),
                       "frames": s["frames"], "actor": s.get("actor"), "lines": list(s.get("lines") or []), "side": s.get("side", "left"),
                       "position_y": s.get("position_y", 1000), "dialogue_delay": s.get("dialogue_delay", 0)})
    covers = [{"key": k, "media": mid(fn), "at": 0, "focus": .5} for k, fn in zip(("recommended", "B", "C"), d["covers"])]
    plan = {"schema": SCHEMA, "standard_id": STANDARD_ID, "category": category, "job_id": job_id, "days": [day], "day_label": day_label([day]),
            "title": d["title"], "hook": d.get("hook", ""), "places": places, "scenes": scenes,
            "highlight": {"media": mid(d["highlight"]), "start": 0, "focus": .5}, "covers": covers, "cover_recommended": "recommended",
            "ending": {"lines": d["ending"].split("|"), "side": d.get("ending_side", "right"), "actor": "arae_wave", "next_days": next_days or []},
            "media": media, "people": {}, "people_override": {}, "source": "담양 v5 설정 가져오기", "warnings": [],
            "place_links": {s["media"]: s["place"] for s in scenes}}  # 사용자가 승인한 v5 장면 설정의 미디어-장소 연결
    normalize(plan)
    lst = Path(media_dir).parent / "people_free_media.json"
    if lst.is_file():
        import_people_list(plan, lst)
    return plan


def import_people_list(plan: dict, list_path) -> list[str]:
    """사용자가 직접 확인해 승인한 ‘인물 없음’ 목록({파일 이름: SHA-256})을 사용자 확인(user_ok)으로 가져온다.
    파일 내용(SHA-256)이 같을 때만 적용 — 자동 검출 결과가 아니라 **사용자 검토 결과**로 따로 기록한다(people_note)."""
    import hashlib
    try:
        approved = json.loads(Path(list_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    done = []
    for k, m in plan["media"].items():
        want = approved.get(m["name"])
        if not want or m["kind"] != "image":
            continue
        if hashlib.sha256(Path(m["path"]).read_bytes()).hexdigest() != want:
            continue
        plan["people_override"][k] = "user_ok"
        plan.setdefault("people_note", {})[k] = f"사용자 검토 목록({Path(list_path).name}, SHA-256 일치) — 자동 검출 결과 아님"
        done.append(k)
    return done


# ───────────────────────── 재계산·직접 수정
def normalize(plan: dict) -> dict:
    """코스(route) 다시 계산: 제외하지 않은 장소 중 장면이 있는 곳을 places 순서대로. 제외한 장소의 장면은 보관 칸(parked_scenes)으로
    옮기고(지우지 않음), 다시 포함하면 그대로 돌아온다. 장면은 코스 순서를 따른다(같은 장소 장면끼리 순서는 유지)."""
    places = plan["places"]
    for i, p in enumerate(places):
        p["order"] = i
    excluded = {p["id"] for p in places if p.get("excluded")}
    parked = plan.get("parked_scenes") or []
    alive = {p["id"] for p in places}
    back = [s for s in parked if s["place"] not in excluded and s["place"] in alive]
    plan["parked_scenes"] = [s for s in parked if s["place"] in excluded] + [s for s in plan["scenes"] if s["place"] in excluded]
    plan["scenes"] = [s for s in plan["scenes"] if s["place"] not in excluded] + back
    order = {p["id"]: p["order"] for p in places}
    plan["scenes"] = [s for _, s in sorted(enumerate(plan["scenes"]), key=lambda x: (order.get(x[1]["place"], 99), x[0]))]
    with_scene = {s["place"] for s in plan["scenes"]}
    plan["route"] = [{"id": p["id"], "short": p["short"], "name": p["name"]} for p in places if p["id"] in with_scene]
    for i, s in enumerate(plan["scenes"]):
        s["id"] = s.get("id") or f"S{i + 1:02d}"
    return plan


def rebalance(plan: dict, target_sec: float = 22.0) -> None:
    """장소 제외·추가 뒤 장면 시간을 목표 길이(기본 22초)에 가깝게 다시 나눈다(장면 최소·최대 안에서, 영상 길이 넘지 않게)."""
    fr = T()["frames"]
    sc = plan["scenes"]
    if not sc:
        return
    budget = target_sec * 30 - fr["intro"] - fr["ending"]
    cur = sum(s["frames"] for s in sc)
    if cur <= 0:
        return
    k = budget / cur
    for s in sc:
        n = round(s["frames"] * k)
        m = plan["media"].get(s["media"]) or {}
        if m.get("kind") == "video" and m.get("duration"):
            n = min(n, int((float(m["duration"]) - float(s.get("start") or 0)) * 30))
        s["frames"] = max(fr["scene_min"], min(fr["scene_max"], n))


def _scene(plan: dict, sid: str) -> dict:
    for s in plan["scenes"]:
        if s["id"] == sid:
            return s
    raise PlanProblem(f"없는 장면입니다: {sid}")


def _place(plan: dict, pid: str) -> dict:
    for p in plan["places"]:
        if p["id"] == pid:
            return p
    raise PlanProblem(f"없는 장소입니다: {pid}")


SCENE_FIELDS = {"media", "start", "focus", "frames", "actor", "lines", "side", "position_y", "dialogue_delay"}


def apply_edits(plan: dict, edits: list[dict], target_sec: float | None = None) -> tuple[dict, list[dict]]:
    """직접 수정(AI 호출 없음). 반환: (새 계획, 바뀐 항목 목록). 원래 계획은 바꾸지 않는다.
    장소 제외·추가·순서 변경은 코스·화살표 경로·장면·전체 길이를 함께 다시 계산한다(원본 게시물은 그대로)."""
    new = copy.deepcopy(plan)
    changes = []
    retime = False
    for e in edits or []:
        op = e.get("op")
        if op == "title":
            for f in ("title", "hook"):
                if f in e:
                    new[f] = str(e[f]).strip()[:40]
                    changes.append({"target": f, "value": new[f]})
        elif op == "place":
            p = _place(new, e["id"])
            for f in ("short", "name"):
                if f in e and str(e[f]).strip():
                    p[f] = str(e[f]).strip()[:40 if f == "name" else 12]
                    changes.append({"target": f"place:{p['id']}:{f}", "value": p[f]})
        elif op == "exclude":
            p = _place(new, e["id"])
            p["excluded"] = bool(e.get("value", True))
            p["exclude_reason"] = "사용자 제외" if p["excluded"] else ""
            changes.append({"target": f"place:{p['id']}:excluded", "value": p["excluded"]})
            retime = True
        elif op == "order":
            ids = list(e.get("ids") or [])
            if sorted(ids) != sorted(p["id"] for p in new["places"]):
                raise PlanProblem("장소 순서에는 모든 장소가 한 번씩 있어야 합니다.")
            new["places"] = [_place(new, i) for i in ids]
            changes.append({"target": "place_order", "value": ids})
        elif op == "add_place":
            nm = str(e.get("name") or "").strip()
            if not nm:
                raise PlanProblem("추가할 장소의 정확한 이름을 적어 주세요.")
            d = int(e.get("day") or new["days"][0])
            pid = f"D{d}P{100 + len(new['places'])}"
            new["places"].append({"id": pid, "name": nm[:40], "short": (str(e.get("short") or "").strip() or short_name(nm))[:12],
                                  "day": d, "order": len(new["places"]), "kind": kind_of(nm), "added": True})
            if e.get("media"):
                if e["media"] not in new["media"]:
                    raise PlanProblem(f"계획에 없는 미디어입니다: {e['media']}")
                new["scenes"].append({"id": f"S{90 + len(new['scenes'])}", "place": pid, "media": e["media"], "start": 0, "focus": .5,
                                      "frames": 75, "actor": None, "lines": [], "side": "left", "position_y": 1000, "dialogue_delay": 0})
                new.setdefault("place_links", {})[e["media"]] = pid  # 사용자가 장소 이름과 미디어를 함께 직접 지정
                retime = True
            changes.append({"target": f"place:{pid}", "value": "추가"})
        elif op == "scene":
            s = _scene(new, e["id"])
            for f in SCENE_FIELDS & set(e):
                s[f] = e[f]
                changes.append({"target": f"scene:{s['id']}:{f}", "value": e[f]})
        elif op == "add_scene":
            if e.get("media") not in new["media"]:
                raise PlanProblem(f"계획에 없는 미디어입니다: {e.get('media')}")
            _place(new, e["place"])
            sid = f"S{len(new['scenes']) + 1:02d}"
            while any(s["id"] == sid for s in new["scenes"]):
                sid = sid + "b"
            new["scenes"].append({"id": sid, "place": e["place"], "media": e["media"], "start": float(e.get("start") or 0), "focus": .5,
                                  "frames": int(e.get("frames") or 60), "actor": None, "lines": [], "side": "left", "position_y": 1000,
                                  "dialogue_delay": 0})
            changes.append({"target": f"scene:{sid}", "value": "추가"})
        elif op == "remove_scene":
            _scene(new, e["id"])
            new["scenes"] = [s for s in new["scenes"] if s["id"] != e["id"]]
            changes.append({"target": f"scene:{e['id']}", "value": "삭제"})
        elif op == "highlight":
            new["highlight"] = {"media": e["media"], "start": float(e.get("start") or 0), "focus": float(e.get("focus", .5))}
            changes.append({"target": "highlight", "value": new["highlight"]})
        elif op == "cover":
            for c in new["covers"]:
                if c["key"] == e["key"]:
                    c.update({"media": e["media"], "at": float(e.get("at") or 0), "focus": float(e.get("focus", .5))})
                    changes.append({"target": f"cover:{c['key']}", "value": e["media"]})
        elif op == "ending":
            for f in ("lines", "side"):
                if f in e:
                    new["ending"][f] = e[f]
            changes.append({"target": "ending", "value": new["ending"]["lines"]})
        elif op == "people":
            v = e.get("value")
            if v not in ("user_ok", "user_exclude", None):
                raise PlanProblem("인물 확인 값은 user_ok(얼굴 안 보임) 또는 user_exclude(사용 안 함)입니다.")
            if v:
                new["people_override"][e["key"]] = v
            else:
                new["people_override"].pop(e["key"], None)
            changes.append({"target": f"people:{e['key']}", "value": v})
            if v == "user_exclude":
                # v1.0.2(FIX-01): 사용자가 미리보기에서 인물을 보고 뺀 자료 → 같은 장소의 인물 없는 실제 자료로 교체, 없으면 그 장소 제외
                notes = replace_excluded(new, e["key"])
                if notes:
                    new["replace_log"] = ((new.get("replace_log") or []) + notes)[-8:]
                    changes += [{"target": "people_replace", "value": n} for n in notes]
                    retime = True
        else:
            raise PlanProblem(f"알 수 없는 수정입니다: {op}")
    normalize(new)
    if retime:
        rebalance(new, target_sec or 22.0)
    ex_names = [p["name"] for p in new["places"] if p.get("excluded")] + [p["short"] for p in new["places"] if p.get("excluded")]
    if any(n and n in " ".join(new["ending"]["lines"]) for n in ex_names):
        new.setdefault("warnings", []).append("엔딩 대사에 제외한 장소가 들어 있습니다 — 엔딩 대사를 고쳐 주세요.")
    return new, changes


def _usable_now(plan: dict, mid: str) -> bool:
    """대체 후보가 될 수 있는 자료인가: 일차 확인·사용 가능 용도·사용자 제외 아님·파일 있음·인물 검사 통과(사진)."""
    m = plan["media"].get(mid) or {}
    ov = plan.get("people_override") or {}
    if m.get("unassigned") or use_blocked(m) or ov.get(mid) == "user_exclude" or not Path(str(m.get("path") or "")).is_file():
        return False
    return m.get("kind") == "video" or people.usable(people.effective(_people_of(m)["status"], ov.get(mid)))


def _alt_for_scene(plan: dict, place_id: str, avoid: set, seconds: float) -> tuple[str, float] | None:
    """같은 장소로 확인된 자료 중 인물 없는 것(실제 영상 먼저 — 얼굴 없는 구간, 그다음 사진)."""
    cands = sorted(plan["media"].items(), key=lambda kv: (kv[1].get("kind") != "video", not kv[1].get("thumb_candidate"), str(kv[1].get("name"))))
    for mid, m in cands:
        if mid in avoid or not place_linked(plan, mid, place_id) or not _usable_now(plan, mid):
            continue
        if m.get("kind") == "video":
            w = _video_window(m, seconds)
            if w is not None:
                return mid, round(float(w["start"]), 2)
        else:
            return mid, 0.0
    return None


def replace_excluded(plan: dict, key: str) -> list[str]:
    """v1.0.2(FIX-01): 사용자가 ‘사용 안 함’으로 확인한 자료(미디어 id 또는 영상 구간 키)를 계획에서 안전하게 빼낸다.
    장면 → 같은 장소의 인물 없는 실제 자료로 교체, 없으면 그 장면을 빼고 그 장소에 다른 장면이 없으면 장소 제외.
    도입·엔딩 → 남은 장면 자료, 썸네일 → 인물 없는 다른 사진(없으면 도입 영상 장면). 결과는 초안에만(렌더된 버전은 그대로)."""
    mid = str(key).split("@")[0]
    if mid not in (plan.get("media") or {}):
        return []
    seg = "@" in str(key)
    name = plan["media"][mid].get("name", mid)
    notes = []

    def hit(media_id: str, start: float, dur: float) -> bool:
        return media_id == mid and (not seg or f"{media_id}@{start:.2f}+{dur:.2f}" == key)

    for s in list(plan["scenes"]):
        if not hit(s["media"], float(s.get("start") or 0), s["frames"] / 30):
            continue
        avoid = {mid} | {x["media"] for x in plan["scenes"] if x is not s}
        alt = _alt_for_scene(plan, s["place"], avoid, s["frames"] / 30)
        if alt:
            s["media"], s["start"] = alt
            notes.append(f"{s['id']}: ‘{name}’ 대신 같은 장소의 ‘{plan['media'][alt[0]]['name']}’로 바꿨습니다(인물 노출 — 사용자 제외).")
            continue
        plan["scenes"].remove(s)
        if any(x["place"] == s["place"] for x in plan["scenes"]):
            notes.append(f"{s['id']}: ‘{name}’ 장면을 뺐습니다(같은 장소의 다른 장면은 그대로).")
        else:
            p = _place(plan, s["place"])
            p["excluded"] = True
            p["exclude_reason"] = "인물 노출(사용자 제외) — 인물 없는 같은 장소 자료 없음"
            notes.append(f"{s['id']}: ‘{name}’을 대신할 인물 없는 같은 장소 자료가 없어 ‘{p['name']}’을 코스에서 뺐습니다.")
    fr = T()["frames"]
    hl = plan.get("highlight") or {}
    hst = float(hl.get("start") or 0)
    if hl.get("media") == mid and (not seg or key in (f"{mid}@{hst:.2f}+{fr['intro'] / 30:.2f}",
                                                    f"{mid}@{(hst - fr['ending'] / 30 if hst >= fr['ending'] / 30 else hst):.2f}+{fr['ending'] / 30:.2f}")):
        nxt = next((s for s in plan["scenes"] if s["media"] != mid), None)
        if nxt:
            plan["highlight"] = {"media": nxt["media"], "start": float(nxt.get("start") or 0), "focus": .5}
            notes.append(f"도입·엔딩: ‘{name}’ 대신 ‘{plan['media'][nxt['media']]['name']}’을 씁니다.")
    used = {c["media"] for c in plan.get("covers") or []}
    for c in plan.get("covers") or []:
        if not hit(c["media"], float(c.get("at") or 0), 0.2):
            continue
        pick = next((k for k, m in sorted(plan["media"].items(), key=lambda kv: (not kv[1].get("thumb_candidate"), str(kv[1].get("name"))))
                     if m.get("kind") == "image" and k != mid and k not in used and _usable_now(plan, k)), None)
        if pick:
            c.update(media=pick, at=0, focus=.5)
            used.add(pick)
            notes.append(f"썸네일 {c['key']}: ‘{name}’ 대신 ‘{plan['media'][pick]['name']}’을 씁니다.")
        elif plan["highlight"].get("media") != mid and (plan["media"].get(plan["highlight"]["media"]) or {}).get("kind") == "video":
            c.update(media=plan["highlight"]["media"], at=float(plan["highlight"].get("start") or 0), focus=.5)
            notes.append(f"썸네일 {c['key']}: 인물 없는 다른 사진이 없어 도입 영상 장면을 씁니다 — 썸네일 배경을 확인하세요.")
        else:
            notes.append(f"썸네일 {c['key']}: ‘{name}’을 대신할 인물 없는 사진이 없습니다 — 썸네일 배경을 직접 바꿔 주세요(렌더는 막힘).")
    return notes


# ───────────────────────── 인물 검사·검증
def usages(plan: dict) -> list[dict]:
    """렌더에 실제로 쓰는 미디어 구간 목록(인물 검사 대상) — 도입·장면·엔딩·커버."""
    fr = T()["frames"]
    out = []
    hl = plan["highlight"]
    hm = plan["media"][hl["media"]]
    if hm["kind"] == "video":
        st = float(hl.get("start") or 0)
        out.append({"key": f"{hl['media']}@{st:.2f}+{fr['intro'] / 30:.2f}", "media": hl["media"], "start": st, "dur": fr["intro"] / 30, "use": "도입"})
        es = st - fr["ending"] / 30 if st >= fr["ending"] / 30 else st
        out.append({"key": f"{hl['media']}@{es:.2f}+{fr['ending'] / 30:.2f}", "media": hl["media"], "start": es, "dur": fr["ending"] / 30, "use": "엔딩"})
    else:
        out.append({"key": hl["media"], "media": hl["media"], "use": "도입·엔딩"})
    for s in plan["scenes"]:
        m = plan["media"][s["media"]]
        if m["kind"] == "video":
            st = float(s.get("start") or 0)
            out.append({"key": f"{s['media']}@{st:.2f}+{s['frames'] / 30:.2f}", "media": s["media"], "start": st, "dur": s["frames"] / 30, "use": s["id"]})
        else:
            out.append({"key": s["media"], "media": s["media"], "use": s["id"]})
    for c in plan["covers"]:
        m = plan["media"][c["media"]]
        if m["kind"] == "video":
            out.append({"key": f"{c['media']}@{float(c.get('at') or 0):.2f}+0.20", "media": c["media"], "start": float(c.get("at") or 0),
                        "dur": 0.2, "use": f"썸네일 {c['key']}"})
        else:
            out.append({"key": c["media"], "media": c["media"], "use": f"썸네일 {c['key']}"})
    return out


def check_people(plan: dict) -> dict:
    """사용 구간마다 인물 검사(캐시 사용) → plan['people'] 갱신. 미디어·구간이 바뀌면 키가 달라져 다시 검사된다."""
    res = {}
    for u in usages(plan):
        if u["key"] in res:
            res[u["key"]]["use"] += f", {u['use']}"
            continue
        m = plan["media"][u["media"]]
        r = people.check_video(m["path"], u["start"], u["dur"]) if m["kind"] == "video" else people.check_image(m["path"])
        res[u["key"]] = dict(r, use=u["use"], media=u["media"], name=m["name"])
    plan["people"] = res
    return res


def validate(plan: dict, need_people: bool = True) -> tuple[list[str], list[str]]:
    """(막는 문제, 알림). 막는 문제가 있으면 렌더하지 않는다."""
    t = T()
    fr = t["frames"]
    probs, warns = [], list(dict.fromkeys(plan.get("warnings") or []))
    seen_u = set()
    for u in usages(plan):
        m = plan["media"].get(u["media"]) or {}
        if (u["media"], u["use"]) in seen_u:
            continue
        seen_u.add((u["media"], u["use"]))
        if m.get("unassigned"):
            probs.append(f"{u['use']}: ‘{m.get('name')}’은 어느 일차 자료인지 확인되지 않았습니다 — ‘미디어 장소 확인’에서 일차·장소를 확인한 뒤 쓸 수 있습니다.")
        if m.get("use_rule") == "unclear":
            probs.append(f"{u['use']}: ‘{m.get('name')}’은 파일 이름의 용도 표시가 불명확합니다 — ‘미디어 장소 확인’에서 용도를 정한 뒤 쓸 수 있습니다.")
        elif use_blocked(m):
            probs.append(f"{u['use']}: ‘{m.get('name')}’은 사용하지 않는 자료로 표시되어 있습니다(파일 이름 ‘사용금지’ 또는 사용자 제외).")
    route = plan.get("route") or []
    try:
        from .route import rows_for
        rows_for(len(route))
        probs += label_problems([p["short"] for p in route])
    except RouteError as e:
        probs.append(str(e))
    media = plan["media"]
    links = plan.get("place_links") or {}
    pnames = {p["id"]: p["name"] for p in plan.get("places") or []}
    for s in plan["scenes"]:
        where = f"장면 {s['id']}"
        m = media.get(s["media"])
        if not m:
            probs.append(f"{where}: 계획에 없는 미디어({s['media']})")
            continue
        if not place_linked(plan, s["media"], s["place"]):
            probs.append(f"{where}: ‘{m['name']}’이(가) ‘{pnames.get(s['place'], s['place'])}’에서 찍은 자료인지 확인되지 않았습니다 — "
                         "‘미디어 장소 확인’에서 장소를 확인하거나 이 장소의 다른 사진·영상으로 바꾸세요(장소가 확인되지 않은 자료는 쓰지 않습니다).")
        if not Path(m["path"]).is_file():
            probs.append(f"{where}: 원본 파일이 없습니다({m['name']}) — 원본 폴더를 다시 지정하거나 미디어를 바꾸세요.")
        n = int(s.get("frames") or 0)
        if not fr["scene_min"] <= n <= fr["scene_max"]:
            probs.append(f"{where}: 장면 길이 {n}프레임은 {fr['scene_min']}~{fr['scene_max']} 범위를 벗어납니다.")
        if m["kind"] == "video":
            st = float(s.get("start") or 0)
            dur = float(m.get("duration") or 0)
            if st < 0 or (dur and st + n / 30 > dur + 0.05):
                probs.append(f"{where}: 영상 구간({st:.1f}초부터 {n / 30:.1f}초)이 영상 길이 {dur:.1f}초를 넘습니다.")
        if not 0 <= float(s.get("focus", .5)) <= 1:
            probs.append(f"{where}: 초점 위치는 0~1입니다.")
        if s.get("actor") and not araetoon.exists(s["actor"]):
            probs.append(f"{where}: ARAETOON 인덱스에 없는 캐릭터({s['actor']})")
        lines = s.get("lines") or []
        if len(lines) > 2:
            probs.append(f"{where}: 대사는 두 줄까지입니다.")
        from .render import _line_w
        dl = TS()["layout"]["dialogue"]
        for ln in lines:
            if _line_w(ln) > dl["max_line_px"]:
                probs.append(f"{where}: 대사 한 줄이 깁니다(‘{ln}’) — 두 줄로 나누거나 줄여 주세요.")
        if lines and (s.get("side") not in SIDES):
            probs.append(f"{where}: 캐릭터 위치는 left·center·right 중 하나입니다.")
        lo, hi = t["speaker"]["position_y"]
        if lines and not lo <= int(s.get("position_y") or 0) <= hi:
            probs.append(f"{where}: 말풍선·캐릭터 높이는 {lo}~{hi}입니다.")
        chars = sum(len(x) for x in lines)
        if chars and n - int(s.get("dialogue_delay") or 0) < 20 + chars * 2.2:  # 담양 v5 승인 장면(2.7초·약 28자)이 통과하는 기준
            warns.append(f"{where}: 대사를 읽기에 장면이 짧을 수 있습니다({n / 30:.1f}초).")
    hl = plan.get("highlight") or {}
    if hl.get("media") not in media:
        probs.append("도입 하이라이트 미디어가 없습니다.")
    keys = [c.get("key") for c in plan.get("covers") or []]
    if keys != ["recommended", "B", "C"]:
        probs.append("썸네일 후보는 recommended·B·C 세 개여야 합니다.")
    for c in plan.get("covers") or []:
        if c.get("media") not in media:
            probs.append(f"썸네일 {c.get('key')}: 계획에 없는 미디어")
    if len({(c.get("media"), c.get("at")) for c in plan.get("covers") or []}) < 3:
        warns.append("썸네일 후보 세 개 중 같은 배경이 있습니다.")
    if not (plan.get("ending") or {}).get("lines"):
        probs.append("엔딩 대사가 없습니다.")
    if not str(plan.get("title") or "").strip():
        probs.append("제목이 없습니다.")
    total = (fr["intro"] + sum(int(s.get("frames") or 0) for s in plan["scenes"]) + fr["ending"]) / 30
    lo, hi = t["length_sec"]["hard"]
    if not lo <= total <= hi:
        probs.append(f"전체 길이 {total:.1f}초 — {lo}~{hi}초 안이어야 합니다.")
    rlo, rhi = t["length_sec"]["recommended"]
    if not rlo <= total <= rhi:
        warns.append(f"전체 길이 {total:.1f}초(권장 {rlo}~{rhi}초).")
    if not plan["scenes"]:
        probs.append("장면이 없습니다.")
    if need_people:
        res = plan.get("people") or {}
        ov = plan.get("people_override") or {}
        for u in usages(plan):
            r = res.get(u["key"])
            if not r:
                probs.append(f"{u['use']}: 인물 검사를 하지 않았습니다({media.get(u['media'], {}).get('name', u['media'])}).")
                continue
            st = people.effective(r["status"], ov.get(u["key"]) or ov.get(u["media"]))
            if not people.usable(st):
                probs.append(f"{u['use']}: {people.LABEL.get(st, st)} — {r.get('name', '')}" + (
                    f" (얼굴 검출 {', '.join(map(str, r.get('face_times', [])[:5]))}초)" if r.get("face_times") else ""))
    vid = sum(s["frames"] for s in plan["scenes"] if media.get(s["media"], {}).get("kind") == "video")
    pho = sum(s["frames"] for s in plan["scenes"] if media.get(s["media"], {}).get("kind") == "image")
    has_video = any(m["kind"] == "video" for m in media.values())
    if has_video and vid == 0:
        warns.append("실제 영상이 있지만 본편에 쓰지 않았습니다(실제 영상 우선 원칙) — 쓸 만한 구간이 없는지 확인하세요.")
    plan["usage_summary"] = {"video_sec": round(vid / 30, 2), "photo_sec": round(pho / 30, 2), "total_sec": round(total, 2),
                             "intro_kind": media.get(hl.get("media"), {}).get("kind")}
    return probs, warns


def ensure_ok(plan: dict) -> None:
    probs, _ = validate(plan)
    if probs:
        raise PlanProblem("일차 계획이 제작 기준을 통과하지 못했습니다.", probs)


def summary(plan: dict) -> str:
    total = (T()["frames"]["intro"] + sum(s["frames"] for s in plan["scenes"]) + T()["frames"]["ending"]) / 30
    return f"{plan['day_label']} · 장소 {len(plan['route'])}곳 · 장면 {len(plan['scenes'])}개 · {total:.1f}초"


def math_ok(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
