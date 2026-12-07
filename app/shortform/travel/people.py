"""인물·얼굴 노출 검사(무료 로컬 — OpenCV 4.x Haar 얼굴(정면·옆) + HOG 사람 형태). 유료·외부 서비스 없음.

**자동 검출은 완벽하지 않다**(작은 얼굴·어두운 사진·모자·마스크·옆모습을 놓치거나, 무늬를 얼굴로 볼 수 있음). 그래서 상태를 넷으로 나눈다.
- clear       자동 검출에서 인물 없음(검출 한계 있음 — 보고서·화면에 그대로 표시)
- face        얼굴(정면·옆얼굴)이 보임 → 자동 구성에서 제외. 사용자가 직접 보고 ‘얼굴 안 보임’으로 확인해야만 사용
- back_review 사람 형태는 있으나 얼굴은 안 잡힘 → ‘뒷모습 예외’ 검토(대안이 없을 때만, 사용자 확인 필요)
- uncertain   검출기를 쓸 수 없거나 파일을 읽지 못함 → 사용자 확인 필요
- small_face  (v1.0.1) 고해상도 분할 검사에서만 작은 얼굴 후보(피부색 비율 높음)가 잡힘 → 자동 구성 제외·사용자 확인 필요
  (실자료 검수: 방콕 ‘아이콘시암 쑥시암 야시장 2.jpg’ — 960px 축소 검사로는 인파 속 정면 얼굴을 놓쳤다)
- crowd       (v1.0.1) 시장·거리·쇼핑몰 같은 혼잡한 장소 이름 + 약한 인물 신호, 또는 1600px 사람 신호 여러 개(아주 작은 인물이 많은 장면)
              (v1.0.2) 범퍼카·카트·놀이기구 같은 탑승·체험 시설 이름도 같은 단서(실자료: ‘9.81파크 제주 범퍼카.jpg’ — 앉은 이용객·마스크 옆얼굴을 놓침).
              그래도 놓치는 인물은 있다 → 초안 ‘인물 노출 검사’ 미리보기에서 사용자가 ‘사용 안 함’을 누르면 같은 장소의 다른 자료로 바꾸고,
              대체 자료가 없으면 그 장소를 뺀다(`plan.replace_excluded`).
              → 자동 검사가 ‘인물 없음’이어도 사용자 확인 필요(실자료: ‘아이콘시암 7층 실내 뷰 2’ — 작은 인물이 많은데 얼굴·사람 검출 0)
- name_review 자동 검출은 ‘인물 없음’이지만 파일 이름에 인물 단서(‘…에서의 나’·셀카·친구·가족 등)가 있음 → 사용자 확인 필요
  (어두운 실루엣·작은 인물은 검출기가 놓친다 — 실자료 검증에서 ‘아르떼뮤지엄 제주에서의 나 3.jpg’가 clear로 나온 사례)
검사 단계(v1.0.1): ① 긴 변 960px 정면·옆얼굴(기존) ② 긴 변 2400px(영상은 원본 해상도, 최대 1920px) 1000px 조각을 겹쳐 작은 얼굴 찾기
+ 피부색 비율로 무늬 오검출 거르기 ③ 사람 형태(HOG) 두 배율 ④ 혼잡 장소 단서. 자동 사용은 clear·user_ok만 — 나머지는 대안 미디어를 먼저 쓰고,
대안이 없으면 그 장면(장소)을 자동 구성에서 뺀다. **얼굴이 보이는 정면 장면은 쓰지 않는다** — 뒷모습 예외는 얼굴이 안 보일 때 사용자 확인으로만.
영상은 **실제로 쓰는 구간 전체**를 초당 5장(0.2초 간격)으로 검사하고, 그중 0.4초 간격 프레임은 고해상도 분할 검사도 한다. 구간이 바뀌면 다시 검사.
결과는 파일(경로·크기·수정 시각)+구간 기준으로 data/travel/people_cache.json에 캐시한다(같은 구간은 다시 계산하지 않음).
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path

from ...config import DATA, ffmpeg_path

DETECTOR = "opencv-haar(frontal-alt2,profile)+tiled-small-face(skin)+hog-people(3 scales)+crowd-density v4(activity)"
SAMPLE_FPS = 5
_lock = threading.Lock()
_cv = {}
CACHE = DATA / "travel" / "people_cache.json"
LABEL = {"clear": "인물 없음(자동 검출)", "face": "얼굴 노출 — 사용 제외", "back_review": "뒷모습 예외 검토 필요",
         "small_face": "작은 얼굴 의심 — 사용자 확인 필요", "crowd": "혼잡한 장소 — 사용자 확인 필요",
         "uncertain": "판단 불확실 — 사용자 확인 필요", "name_review": "파일 이름에 인물 단서 — 사용자 확인 필요", "user_ok": "사용자 확인: 얼굴 안 보임", "user_exclude": "사용자 확인: 사용 안 함"}


def _cv2():
    if "mod" not in _cv:
        try:
            import cv2  # noqa: PLC0415
            d = Path(cv2.data.haarcascades)
            _cv["mod"] = cv2
            _cv["front"] = cv2.CascadeClassifier(str(d / "haarcascade_frontalface_alt2.xml"))
            _cv["profile"] = cv2.CascadeClassifier(str(d / "haarcascade_profileface.xml"))
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            _cv["hog"] = hog
            if _cv["front"].empty() or _cv["profile"].empty():
                _cv["mod"] = None
        except Exception:  # noqa: BLE001 — 없으면 ‘판단 불확실’로만(통과로 간주하지 않음)
            _cv["mod"] = None
    return _cv["mod"]


def available() -> bool:
    return _cv2() is not None


def version() -> str:
    m = _cv2()
    return f"{DETECTOR} · OpenCV {m.__version__}" if m else "검출기 없음(OpenCV 미설치)"


def _detect_gray(gray) -> dict:
    """gray: 긴 변 960px 이하. 얼굴 박스 수(정면·옆·좌우반전 옆)와 사람 형태 수(축소 배율 >0.6 + 960px 배율 >1.2)."""
    cv2 = _cv2()
    h, w = gray.shape[:2]
    mins = max(24, int(min(h, w) * 0.045))
    with _lock:  # CascadeClassifier는 스레드 안전이 보장되지 않음
        front = _cv["front"].detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(mins, mins))
        prof = _cv["profile"].detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(mins, mins))
        flip = _cv["profile"].detectMultiScale(cv2.flip(gray, 1), scaleFactor=1.1, minNeighbors=6, minSize=(mins, mins))
        small = cv2.resize(gray, (max(64, w // 2), max(128, h // 2)))
        rects, weights = _cv["hog"].detectMultiScale(small, winStride=(8, 8), padding=(8, 8), scale=1.05)
        # v1.0.1: 축소본(창 128px)보다 작은 인물(긴 변 960 기준 130~250px)을 놓치던 문제 — 960px 배율도 본다(오검출을 줄이려 기준 높임)
        _r2, w2 = _cv["hog"].detectMultiScale(gray, winStride=(8, 8), padding=(8, 8), scale=1.05)
    weights = [float(x) for x in (weights.ravel() if hasattr(weights, "ravel") else weights)]
    w2 = [float(x) for x in (w2.ravel() if hasattr(w2, "ravel") else w2)]
    persons = sum(1 for wt in weights if wt > 0.6) + sum(1 for wt in w2 if wt > 1.2)
    weak = any(wt > 0.3 for wt in weights + w2)
    return {"faces": len(front) + len(prof) + len(flip), "persons": persons, "weak_person": weak,
            "face_boxes": [list(map(int, b)) for b in list(front)[:4] + list(prof)[:4]]}


SKIN_MIN = 0.45   # 작은 얼굴 후보 상자 안 피부색 비율(YCrCb) — 간판·무늬·음식 오검출 거르기(실측: 진짜 얼굴 0.8 내외, 오검출 0~0.31)
TILE = 1000


def _skin_ratio(rgb) -> float:
    cv2 = _cv2()
    if rgb is None or rgb.size == 0:
        return 0.0
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    cr, cb = ycc[..., 1], ycc[..., 2]
    return float(((cr >= 135) & (cr <= 175) & (cb >= 85) & (cb <= 130)).mean())


def _small_faces(rgb) -> list[dict]:
    """고해상도 컬러 영상(긴 변 ≤2400)을 1000px 조각(20% 겹침)으로 나눠 작은 정면 얼굴 후보를 찾는다. 피부색 비율이 낮은 후보는 버린다."""
    cv2 = _cv2()
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape[:2]
    step = int(TILE * 0.8)
    out = []
    ys = list(range(0, max(1, h - TILE + step), step)) or [0]
    xs = list(range(0, max(1, w - TILE + step), step)) or [0]
    for y in ys:
        for x in xs:
            t = gray[y:y + TILE, x:x + TILE]
            if t.shape[0] < 40 or t.shape[1] < 40:
                continue
            with _lock:
                boxes = _cv["front"].detectMultiScale(t, scaleFactor=1.08, minNeighbors=6, minSize=(22, 22), maxSize=(220, 220))
            for (a, b, c, e) in boxes:
                sk = _skin_ratio(rgb[y + b:y + b + e, x + a:x + a + c])
                if sk >= SKIN_MIN:
                    out.append({"box": [int(x + a), int(y + b), int(c), int(e)], "skin": round(sk, 2)})
    # 조각 겹침으로 같은 얼굴이 두 번 잡힌 것 합치기
    uniq = []
    for f in out:
        bx = f["box"]
        if not any(abs(bx[0] - u["box"][0]) < bx[2] * .6 and abs(bx[1] - u["box"][1]) < bx[3] * .6 for u in uniq):
            uniq.append(f)
    return uniq


CROWD_HINT = re.compile(r"(야시장|시장|거리|골목|축제|공연|콘서트|광장|공항|역\b|터미널|번화가|인파|퍼레이드|마켓|market"
                        r"|쇼핑몰|백화점|아울렛|실내|로비|플라자|마트|몰(?=[\s_\-\d.]|$)|mall"
                        # v1.0.2(FIX-01): 탑승·체험 시설 — 다른 이용객이 앉아 있거나(HOG는 선 사람 위주) 마스크·옆모습이라 얼굴 검출이 놓친다
                        # (실자료: ‘9.81파크 제주 범퍼카.jpg’ — 범퍼카에 앉은 이용객 여럿·마스크 옆얼굴인데 얼굴 0·사람 0)
                        r"|범퍼카|카트|레이싱|놀이공원|놀이기구|테마파크|워터파크|롤러코스터|관람차|아쿠아리움|동물원|키즈카페|수영장"
                        r"|스케이트장|썰매장|체험관|체험장)", re.IGNORECASE)
CROWD_DENSE = 2      # (v1.0.1 실자료) 1600px HOG 사람 신호(가중치 >0.5)가 이 수 이상이면 이름과 관계없이 ‘혼잡’ — 아주 작은 인물이 많은 장면
HOG_WIDE = 1600


def _hog_wide(rgb) -> tuple[int, int]:
    """긴 변 1600px 회색조에서 HOG 사람 신호 → (가중치 >0.3 수, >0.5 수). 960px 검사로는 너무 작아 안 잡히는 인물(쇼핑몰·광장 인파)용."""
    cv2 = _cv2()
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    k = min(1.0, HOG_WIDE / max(g.shape[:2]))
    if k < 1.0:
        g = cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    with _lock:
        _r, wt = _cv["hog"].detectMultiScale(g, winStride=(8, 8), padding=(8, 8), scale=1.05)
    wt = [float(x) for x in (wt.ravel() if hasattr(wt, "ravel") else wt)]
    return sum(1 for x in wt if x > 0.3), sum(1 for x in wt if x > 0.5)


def crowd_hint(path: str) -> bool:
    return bool(CROWD_HINT.search(Path(path).stem))


NAME_HINT = re.compile(r"(에서의?\s*나(?=[\s_\-\d.(]|$)|^나[\s_\-\d]|나와|[와과]\s*나(?=[\s_\-\d.]|$)|셀카|셀피|selfie|인물|얼굴|친구|가족|본인|우리\s*둘"
                       r"|엄마|아빠|부모님|누나|언니|오빠|동생|커플|사람들|영웅들|에서의\s*우리)",
                       re.IGNORECASE)


def name_hint(path: str) -> bool:
    """파일 이름(확장자 제외)에 인물 단서가 있는가 — 검출 결과를 바꾸지 않고 ‘사용자 확인’으로만 올린다."""
    return bool(NAME_HINT.search(Path(path).stem))


def _with_hint(path: str, out: dict) -> dict:
    if out.get("status") == "clear" and name_hint(path):
        return dict(out, status="name_review", reason="파일 이름에 인물 단서")
    return out


def _status(faces: int, persons: int, small: int = 0, crowd: bool = False) -> str:
    """얼굴(960px) > 작은 얼굴 의심(고해상도 조각) > 사람 형태(뒷모습 검토) > 혼잡 장소 단서 > 인물 없음."""
    if faces:
        return "face"
    if small:
        return "small_face"
    if persons:
        return "back_review"
    return "crowd" if crowd else "clear"


def _gray_from_path(path: str):
    from PIL import Image, ImageOps  # EXIF 회전 반영(OpenCV imread는 경로의 한글을 못 읽을 수 있음)
    import numpy as np
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("L")
        im.thumbnail((960, 960))
        return np.asarray(im)


def _rgb_from_path(path: str, long_edge: int = 2400):
    from PIL import Image, ImageOps
    import numpy as np
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((long_edge, long_edge))
        return np.asarray(im)


def _key(path: str, extra: str = "") -> str:
    p = Path(path)
    st = p.stat()
    return f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}|{extra}|{DETECTOR}"  # 검출기가 바뀌면 예전 판정(캐시)을 쓰지 않는다


def _cache_get(key: str):
    try:
        return json.loads(CACHE.read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError):
        return None


def _cache_put(key: str, val: dict) -> None:
    with _lock:
        try:
            d = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d[key] = val
        if len(d) > 4000:  # 오래된 것부터 정리(캐시일 뿐 — 지워도 다시 계산)
            for k in list(d)[:1000]:
                d.pop(k, None)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)


def check_image(path: str) -> dict:
    return _with_hint(path, _check_image(path))


def check_video(path: str, start: float, dur: float) -> dict:
    return _with_hint(path, _check_video(path, start, dur))


def _check_image(path: str) -> dict:
    if not available():
        return {"status": "uncertain", "reason": "검출기 없음", "detector": version()}
    try:
        key = _key(path, "img")
    except OSError:
        return {"status": "uncertain", "reason": "파일을 찾을 수 없음", "detector": version()}
    hit = _cache_get(key)
    if hit:
        return hit
    try:
        r = _detect_gray(_gray_from_path(path))
        sm, wide = [], (0, 0)
        if not r["faces"]:
            rgb = _rgb_from_path(path)
            sm = _small_faces(rgb)
            wide = _hog_wide(rgb)
        # 혼잡: ① 혼잡 장소 이름 + 약한 인물 신호(960 또는 1600) ② 이름과 관계없이 1600px 인물 신호가 여럿(아주 작은 인물이 많은 장면)
        crowd = (crowd_hint(path) and (r["weak_person"] or wide[0] > 0)) or wide[1] >= CROWD_DENSE
        out = {"status": _status(r["faces"], r["persons"], len(sm), crowd), "faces": r["faces"], "persons": r["persons"],
               "small_faces": sm[:8], "crowd_hint": crowd, "wide_person_signals": wide[1], "face_boxes": r["face_boxes"],
               "detector": version(), "samples": 1}
    except Exception as e:  # noqa: BLE001
        out = {"status": "uncertain", "reason": f"읽기 실패({e.__class__.__name__})", "detector": version()}
    _cache_put(key, out)
    return out


def _src_dims(path: str) -> tuple[int, int] | None:
    from ..collect import probe_video
    d = probe_video(Path(path))
    w, h = d.get("width"), d.get("height")
    return (int(w), int(h)) if w and h else None


def _fit(w: int, h: int, long_edge: int) -> tuple[int, int]:
    k = min(1.0, long_edge / max(w, h))
    return max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)


def _dims(path: str) -> tuple[int, int] | None:
    d = _src_dims(path)
    if not d:
        return None
    w, h = d
    if w >= h:
        return 960, max(2, round(h * 960 / w / 2) * 2)
    return max(2, round(w * 960 / h / 2) * 2), 960


def _frames(path: str, start: float, dur: float, hires: bool = False):
    """[start, start+dur]를 초당 5장(회전 메타 반영 — 표시 크기 기준). hires=False: 긴 변 960 회색조.
    hires=True: (시각, 960 회색조, 원본 해상도(최대 1920) 컬러) — 작은 얼굴 검사용."""
    import numpy as np
    exe = ffmpeg_path()
    src = _src_dims(path) if exe else None
    if not src:
        return
    w, h = _dims(path)
    W, H = _fit(*src, 1920) if hires else (w, h)
    fmt = "rgb24" if hires else "gray"
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}", "-i", path, "-t", f"{max(0.2, dur):.3f}", "-an",
           "-vf", f"fps={SAMPLE_FPS},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", fmt, "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    n = W * H * (3 if hires else 1)
    try:
        i = 0
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            t = start + i / SAMPLE_FPS
            if hires:
                import cv2  # noqa: PLC0415
                rgb = np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 3)
                gray = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (w, h), interpolation=cv2.INTER_AREA)
                yield t, gray, rgb
            else:
                yield t, np.frombuffer(buf, dtype=np.uint8).reshape(h, w)
            i += 1
    finally:
        p.stdout.close()
        p.kill() if p.poll() is None else None
        p.wait()


def _check_video(path: str, start: float, dur: float) -> dict:
    """실제 사용 구간 전체 검사 결과 — 얼굴이 한 프레임이라도 잡히면 face(그 시각 기록)."""
    if not available():
        return {"status": "uncertain", "reason": "검출기 없음", "detector": version()}
    seg = f"vid:{round(start, 2)}:{round(dur, 2)}"
    try:
        key = _key(path, seg)
    except OSError:
        return {"status": "uncertain", "reason": "파일을 찾을 수 없음", "detector": version()}
    hit = _cache_get(key)
    if hit:
        return hit
    n, n_hi, face_t, small_t, person_t, weak, dense_t = 0, 0, [], [], [], False, []
    try:
        for i, (t, g, rgb) in enumerate(_frames(path, start, dur, hires=True)):
            n += 1
            r = _detect_gray(g)
            weak = weak or r["weak_person"]
            if r["faces"]:
                face_t.append(round(t, 2))
                continue
            if i % 2 == 0:  # 0.4초 간격 고해상도 조각 검사(작은 얼굴)
                n_hi += 1
                if _small_faces(rgb):
                    small_t.append(round(t, 2))
                    continue
                wide = _hog_wide(rgb)
                weak = weak or wide[0] > 0
                if wide[1] >= CROWD_DENSE:
                    dense_t.append(round(t, 2))
            if r["persons"]:
                person_t.append(round(t, 2))
    except Exception as e:  # noqa: BLE001
        return {"status": "uncertain", "reason": f"영상 읽기 실패({e.__class__.__name__})", "detector": version()}
    if not n:
        out = {"status": "uncertain", "reason": "검사할 프레임을 읽지 못함", "detector": version(), "samples": 0}
    else:
        crowd = (crowd_hint(path) and weak) or bool(dense_t)
        out = {"status": _status(len(face_t), len(person_t), len(small_t), crowd), "samples": n, "hires_samples": n_hi,
               "face_times": face_t[:40], "small_face_times": small_t[:40], "person_times": person_t[:40], "crowd_hint": crowd,
               "crowd_times": dense_t[:40],
               "start": round(start, 2), "dur": round(dur, 2), "detector": version()}
    _cache_put(key, out)
    return out


def scan_video(path: str, duration: float, cancel=None) -> list[dict]:
    """영상 전체를 초당 5장 훑어 구간 고르기용 표(시각·얼굴·사람·선명도·움직임). 하이라이트·장면 구간 자동 선택에 쓴다."""
    import numpy as np
    if not available():
        return []
    try:
        key = _key(path, f"scan:{round(duration, 2)}")
    except OSError:
        return []
    hit = _cache_get(key)
    if hit:
        return hit["rows"]
    cv2 = _cv2()
    rows, prev = [], None
    for t, g in _frames(path, 0.0, duration):
        if cancel is not None and cancel.is_set():
            return []
        r = _detect_gray(g)
        sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
        small = cv2.resize(g, (96, 170)).astype(np.int16)
        motion = float(np.abs(small - prev).mean()) if prev is not None else 0.0
        prev = small
        rows.append({"t": round(t, 2), "faces": r["faces"], "persons": r["persons"], "sharp": round(sharp, 1), "motion": round(motion, 2)})
    _cache_put(key, {"rows": rows})
    return rows


def best_window(rows: list[dict], seconds: float, avoid_people: bool = True) -> dict | None:
    """길이 seconds의 구간 중 얼굴 없음·선명·흔들림 적은 곳(점수 최고). 얼굴이 없는 구간이 없으면 None."""
    if not rows:
        return None
    step = 1 / SAMPLE_FPS
    need = max(1, int(round(seconds / step)))
    best = None
    sharp_all = sorted(r["sharp"] for r in rows)
    med = sharp_all[len(sharp_all) // 2] or 1.0
    for i in range(0, max(1, len(rows) - need + 1)):
        win = rows[i:i + need]
        if len(win) < need and len(rows) >= need:
            continue
        if any(r["faces"] for r in win):
            continue
        persons = sum(1 for r in win if r["persons"])
        if avoid_people and persons:
            continue
        sharp = sum(r["sharp"] for r in win) / len(win) / med
        shake = sum(r["motion"] for r in win) / len(win)
        score = sharp - 0.08 * max(0.0, shake - 6.0) - (0.5 if persons else 0)
        if best is None or score > best["score"]:
            best = {"start": win[0]["t"], "score": round(score, 3), "persons": persons, "shake": round(shake, 2)}
    return best


def effective(status: str, override: str | None) -> str:
    """사용자 확인이 자동 결과보다 우선(얼굴 안 보임 확인 user_ok / 사용 안 함 user_exclude)."""
    return override if override in ("user_ok", "user_exclude") else status


def usable(status: str) -> bool:
    return status in ("clear", "user_ok")
