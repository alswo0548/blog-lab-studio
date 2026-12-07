"""자동 검수(승인 TEMPO check.py를 옮기고 넓힘). 파일 존재만 보고 통과시키지 않는다.

영상: ffprobe(h264·1080×1920·yuv420p·30/1·프레임 수=타임라인, aac·길이=프레임/30) + 전체 디코딩(-xerror)
     + 장면별 실제 디코딩 소리 최대값(소리 없는 장면은 무음 → BGM·TTS 없음) + 장면 가운데 프레임과 인코딩 전 기준 프레임 비교(평균 차 < 9)
     + 도입 뒤 상단 제목 없음(구조) + 말풍선 안쪽 투명(실제 그림으로 확인) + 승인 글꼴 해시
썸네일: 6장·1080×1920 JPEG·서로 실질적으로 다른지(축소 이미지 평균 차) · 업로드 정보: 세 플랫폼 파일·규칙
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from array import array
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from . import assets, render
from .collect import _ffprobe

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SILENCE_MAX = 400       # AAC 부호화 잡음 허용치(소리 없는 장면)
DELTA_MAX = 9.0         # 승인 check.py 기준
THUMB_MIN_DIFF = 10.0   # 썸네일 후보 사이 최소 평균 차(108×192 축소, 0~255)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _mean_diff(a: Image.Image, b: Image.Image) -> float:
    st = ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB")))
    return sum(st.mean) / 3


def probe(mp4: Path) -> dict:
    fp = _ffprobe()
    if not fp:
        raise render.RenderError("ffprobe를 찾을 수 없습니다.")
    out = subprocess.run([fp, "-v", "error", "-count_frames", "-show_format", "-show_streams", "-of", "json", str(mp4)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN, timeout=300)
    return json.loads(out.stdout or "{}")


def balloon_transparent(s: dict) -> bool:
    """말풍선 안쪽(윤곽 바로 안, 글자 위 여백)이 완전히 투명한지 실제로 그려 확인"""
    from PIL import Image as I
    W, H = assets.standard()["video"]["canvas"]
    layer = I.new("RGBA", (W, H))
    render.draw_balloon(layer, s["lines"], s["balloon"]["center"], s["balloon"]["dot"])
    cx, cy = s["balloon"]["center"]
    ry = s["balloon"]["ry"]
    rx = s["balloon"]["rx"]
    pts = [(cx, cy - ry + 14), (cx - rx + 30, cy), (cx + rx - 30, cy), (cx, cy + ry - 12)]
    return all(layer.getpixel((round(x), round(y)))[3] == 0 for x, y in pts)


def _readable(lines: list[str]) -> int:
    from . import timeline
    return timeline.readable_frames(lines)


def _overlay_boxes(title: str, sub: str) -> dict:
    """도입 오버레이에서 로고·제목·라벨이 차지하는 세로 범위(그린 결과의 실제 픽셀로 측정)."""
    io = assets.standard()["layout"]["intro_overlay"]
    out = {}
    for key, xy, text, role, px, back in (("logo", io["brand_xy"], io["brand_text"], "title", io["brand_px"], None),
                                          ("title", io["title_xy"], title, "title", io["title_px"], None),
                                          ("label", io["label_xy"], sub, "sub", io["label_px"], True)):
        if not text:
            continue
        lay = Image.new("RGBA", tuple(assets.standard()["video"]["canvas"]))
        from PIL import ImageDraw
        c = render.colors()
        render.label(ImageDraw.Draw(lay), xy, text, role, px, c["cream"], c["cream"] if back else None, maxwidth=io["max_width"])
        bb = lay.getchannel("A").getbbox()
        out[key] = {"xy": list(xy), "bbox": list(bb) if bb else None}
    return out


def intro_title_check(rows: list[dict]) -> dict:
    """HOOK·INTRO 두 컷이 같은 타이틀 배치(같은 기준 좌표, 그린 결과의 시작 위치 같음)인지."""
    intro = [s for s in rows if s.get("overlay")]
    if len(intro) < 2:
        return {"same": False, "detail": "도입 컷이 둘이 아님", "boxes": {}}
    boxes = {s["id"]: _overlay_boxes(s["overlay"]["title"], s["overlay"]["label"]) for s in intro[:2]}
    a, b = list(boxes.values())
    same = all(k in a and k in b and a[k]["xy"] == b[k]["xy"] and a[k]["bbox"] and b[k]["bbox"]
               and abs(a[k]["bbox"][0] - b[k]["bbox"][0]) <= 3 and abs(a[k]["bbox"][1] - b[k]["bbox"][1]) <= 12 for k in ("logo", "title", "label"))
    detail = " · ".join(f"{sid}: " + ", ".join(f"{k} y{v['bbox'][1]}~{v['bbox'][3]}" for k, v in bx.items() if v["bbox"]) for sid, bx in boxes.items())
    return {"same": same, "detail": detail, "boxes": boxes}


def preview_crop_check(rows: list[dict]) -> dict:
    """업로드 카드 비율(가운데 기준 1:1·5:7 등)로 잘랐을 때 도입 타이틀 세 요소가 모두 안에 남는지."""
    st = assets.standard()
    W, H = st["video"]["canvas"]
    res, bad = [], []
    for s in [x for x in rows if x.get("overlay")][:2]:
        bx = _overlay_boxes(s["overlay"]["title"], s["overlay"]["label"])
        for c in st["layout"]["preview_crops"]:
            rw, rh = c["ratio"]
            cw = min(W, round(H * rw / rh))
            ch = min(H, round(cw * rh / rw))
            x0, y0 = (W - cw) // 2, (H - ch) // 2
            for k, v in bx.items():
                b = v["bbox"]
                if not b or not (b[0] >= x0 and b[1] >= y0 and b[2] <= x0 + cw and b[3] <= y0 + ch):
                    bad.append(f"{s['id']} {c['name']}: {k}")
            res.append(f"{s['id']} {c['name']}(y{y0}~{y0 + ch})")
    return {"pass": not bad, "detail": (" / ".join(bad) if bad else "모두 보임: " + ", ".join(res))}


def cover_frame_check(tl: dict, mp4: Path) -> dict:
    """첫 프레임 표지: 디코딩한 첫 프레임이 고른 썸네일(같은 타임라인으로 다시 그림)과 같은지."""
    import tempfile
    key = (tl.get("cover") or {}).get("thumb")
    t = next((x for x in tl["thumbnails"] if x["key"] == key), None)
    if not t:
        return {"pass": False, "detail": f"표지로 고른 썸네일 후보({key})가 없음"}
    rv = subprocess.run(render.ff("-i", mp4, "-vf", "select=eq(n\\,0),scale=216:384", "-frames:v", 1, "-pix_fmt", "rgb24",
                                  "-f", "rawvideo", "-"), capture_output=True, creationflags=NOWIN)
    if len(rv.stdout) < 216 * 384 * 3:
        return {"pass": False, "detail": "첫 프레임을 읽지 못함"}
    actual = Image.frombytes("RGB", (216, 384), rv.stdout[: 216 * 384 * 3])
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "cover.png"
        render.render_thumb(t, tl, p)
        with Image.open(p) as ref:
            diff = _mean_diff(ref.convert("RGB").resize(actual.size, Image.LANCZOS), actual)
    return {"pass": diff < DELTA_MAX, "detail": f"썸네일 {key}와 첫 프레임 평균 차 {diff:.2f}", "delta": round(diff, 3)}


def _thumb_text_boxes(t: dict, tl: dict) -> dict:
    """썸네일 글자(로고·두 줄 제목·가게 라벨)가 차지하는 영역 — 그린 결과의 실제 픽셀로 측정."""
    from PIL import ImageDraw
    st = assets.standard()
    th = st["thumbnails"]
    c = render.colors()
    hook = tl["hook"]
    lab = f"{hook['store']}  ·  {hook['region']}" if hook.get("region") else hook["store"]
    out = {}
    for key, xy, text, role, px, back in (("logo", th["brand_xy"], "ARAE TOON", "title", th["brand_px"], None),
                                          ("line1", th["line1_xy"], t["line1"], "title", th["line1_px"], None),
                                          ("line2", th["line2_xy"], t["line2"], "title", th["line2_px"], None),
                                          ("label", th["label_xy"], lab, "sub", th["label_px"], True)):
        if not text:
            continue
        lay = Image.new("RGBA", tuple(st["video"]["canvas"]))
        render.label(ImageDraw.Draw(lay), xy, text, role, px, c["cream"], c["cream"] if back else None)
        bb = lay.getchannel("A").getbbox()
        if bb:
            out[key] = list(bb)
    return out


def _crop_box(ratio: list[int]) -> tuple[int, int, int, int]:
    W, H = assets.standard()["video"]["canvas"]
    rw, rh = ratio
    cw = min(W, round(H * rw / rh))
    ch = min(H, round(cw * rh / rw))
    x0, y0 = (W - cw) // 2, (H - ch) // 2
    return x0, y0, x0 + cw, y0 + ch


def cover_safe_check(tl: dict) -> dict:
    """SF-03: 썸네일 후보·첫 프레임의 글자가 플랫폼 미리보기(가운데 기준 비율 자르기)에서 잘리는지 — 안내용(차단 아님).

    실제 플랫폼 화면은 앱·기기·시점마다 다를 수 있어 결과는 ‘미리보기 기준 추정’이다."""
    guide = assets.cover_guide()
    crops = guide["preview_crops"]
    thumbs = {}
    for t in tl["thumbnails"]:
        bx = _thumb_text_boxes(t, tl)
        res = []
        for c in crops:
            x0, y0, x1, y1 = _crop_box(c["ratio"])
            cut = [k for k, b in bx.items() if not (b[0] >= x0 and b[1] >= y0 and b[2] <= x1 and b[3] <= y1)]
            res.append({"crop": c["name"], "ratio": c["ratio"], "platforms": c.get("platforms", []), "box": [x0, y0, x1, y1], "cut": cut})
        thumbs[t["key"]] = {"boxes": bx, "crops": res, "safe": not any(r["cut"] for r in res)}
    first = {"scene": tl["scenes"][0]["id"], "crops": []}
    s0 = tl["scenes"][0]
    if s0.get("overlay"):
        bx = _overlay_boxes(s0["overlay"]["title"], s0["overlay"]["label"])
        for c in crops:
            x0, y0, x1, y1 = _crop_box(c["ratio"])
            cut = [k for k, v in bx.items() if not v["bbox"] or not (v["bbox"][0] >= x0 and v["bbox"][1] >= y0 and v["bbox"][2] <= x1 and v["bbox"][3] <= y1)]
            first["crops"].append({"crop": c["name"], "ratio": c["ratio"], "box": [x0, y0, x1, y1], "cut": cut})
    first["safe"] = not any(r["cut"] for r in first["crops"])
    ck = (tl.get("cover") or {}).get("thumb")
    return {"guide_version": guide["version"], "thumbs": thumbs, "first_frame": first, "cover": ck or None,
            "first_frame_effective": (thumbs.get(ck) if ck else first)}


def verify_video(tl: dict, mp4: Path, refs: Path, mix_peaks: dict, out_dir: Path, full_refs: Path | None = None, enc: dict | None = None) -> dict:
    st = assets.standard()
    FPS = st["video"]["fps"]
    SPF = st["video"]["samples_per_frame"]
    W, H = st["video"]["canvas"]
    rows = tl["scenes"]
    total = tl["total_frames"]
    checks, fails = {}, []

    def ok(name, cond, detail=""):
        checks[name] = {"pass": bool(cond), "detail": detail}
        if not cond:
            fails.append(f"{name}: {detail}")

    pr = probe(mp4)
    vs = [s for s in pr.get("streams", []) if s.get("codec_type") == "video"]
    au = [s for s in pr.get("streams", []) if s.get("codec_type") == "audio"]
    v = vs[0] if vs else {}
    a = au[0] if au else {}
    got = (v.get("codec_name"), v.get("width"), v.get("height"), v.get("pix_fmt"), v.get("r_frame_rate"), str(v.get("nb_read_frames")))
    want = (st["video"]["codec"], W, H, st["video"]["pix_fmt"], f"{FPS}/1", str(total))
    ok("영상 규격(h264·1080×1920·yuv420p·30fps·프레임 수)", got == want, f"실제 {got} / 기준 {want}")
    try:
        dur = float((pr.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0
    ok("오디오 AAC", a.get("codec_name") == "aac" and str(a.get("sample_rate")) == str(st["video"]["audio_rate"]),
       f"{a.get('codec_name')} {a.get('sample_rate')}Hz")
    ok("길이 = 프레임/30", abs(dur - total / FPS) < 0.02, f"{dur:.3f}초 / {total / FPS:.3f}초")
    lo, hi = st["tempo"]["allowed_frames"]
    ok("허용 길이 15~20초", lo <= total <= hi, f"{total}프레임")
    dec = subprocess.run(render.ff("-xerror", "-i", mp4, "-f", "null", "-"), capture_output=True, creationflags=NOWIN)
    ok("전체 디코딩(-xerror)", dec.returncode == 0, dec.stderr.decode("utf-8", "replace")[-200:])
    raw = subprocess.run(render.ff("-i", mp4, "-vn", "-ac", 1, "-ar", 48000, "-f", "s16le", "-"), capture_output=True, creationflags=NOWIN)
    samples = array("h")
    samples.frombytes(raw.stdout[: (len(raw.stdout) // 2) * 2])
    peaks, audio_bad = {}, []
    timings = []
    pos = 0
    sheet_paths, sheet_labels = [], []
    for i, s in enumerate(rows):
        if s["start_frame"] != pos or s["end_frame"] != pos + s["frames"]:
            audio_bad.append(f"{s['id']} 프레임 연결 불일치")
        pos += s["frames"]
        seg = samples[s["start_frame"] * SPF: s["end_frame"] * SPF]
        pk = int(max((abs(x) for x in seg), default=0))
        peaks[s["id"]] = pk
        expect = mix_peaks.get(s["id"], 0)
        if expect > 0 and pk == 0:
            audio_bad.append(f"{s['id']}: 넣은 소리가 들리지 않음")
        if expect == 0 and pk > SILENCE_MAX:
            audio_bad.append(f"{s['id']}: 소리를 넣지 않은 장면에 소리가 있음(최대 {pk})")
        loc = s["start_frame"] + s["frames"] // 2
        rv = subprocess.run(render.ff("-i", mp4, "-vf", f"select=eq(n\\,{loc}),scale=216:384", "-frames:v", 1, "-pix_fmt", "rgb24",
                                      "-f", "rawvideo", "-"), capture_output=True, creationflags=NOWIN)
        if len(rv.stdout) < 216 * 384 * 3:
            fails.append(f"{s['id']}: 가운데 프레임을 읽지 못함")
            continue
        actual = Image.frombytes("RGB", (216, 384), rv.stdout[: 216 * 384 * 3])
        with Image.open(refs / (s["id"] + ".jpg")) as ref:
            diff = _mean_diff(ref.convert("RGB").resize(actual.size), actual)
        timings.append({"id": s["id"], "frame": loc, "mean_pixel_delta": round(diff, 3)})
        if diff >= DELTA_MAX:
            fails.append(f"{s['id']}: 기준 프레임과 차이 큼({diff:.2f})")
        p = out_dir / "_check" / f"{s['id']}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        actual.save(p)
        sheet_paths.append(p)
        sheet_labels.append(f"{s['start_frame'] / FPS:.1f}s  {s['type']}")
    ok("장면 프레임 연결", not [x for x in audio_bad if "연결" in x], "")
    ok("소리 정책(효과음·확인된 원음만, 나머지 무음 — BGM·TTS 없음)", not [x for x in audio_bad if "연결" not in x],
       " / ".join(audio_bad))
    ok("장면 가운데 프레임 = 인코딩 전 기준(평균 차 < 9)", all(t["mean_pixel_delta"] < DELTA_MAX for t in timings) and len(timings) == len(rows),
       ", ".join(f"{t['id']} {t['mean_pixel_delta']}" for t in timings))
    late = [s["id"] for s in rows if s["type"] not in st["tempo"]["intro_types"] and s.get("overlay")]
    ok("도입 뒤 상단 제목·지역 없음", not late and all(s.get("overlay") for s in rows if s["type"] in st["tempo"]["intro_types"]),
       ", ".join(late))
    bl = [s["id"] for s in rows if s["lines"] and s.get("balloon") and not balloon_transparent(s)]
    ok("말풍선 안쪽 투명", not bl, ", ".join(bl))
    fonts = {r: assets.font_path(r) for r in ("title", "sub", "dialogue")}
    ok("승인 글꼴(해시 일치)", all(assets.sha256(p) == st["fonts"][r]["sha256"] for r, p in fonts.items()), "")
    ending = rows[-1]
    elo, ehi = st["tempo"]["scene_frames"]["ENDING"]
    ed = st.get("ending")
    if ed:  # v0.8.1(기준 v2): 실제 음식 위 아래 캐릭터 + 고정 두 줄 본문 안내, 한 번 편하게 읽을 시간
        dl = st["layout"]["dialogue"]
        shown = ending["frames"] / FPS - dl["show_from_sec"] - dl["hide_before_end_sec"]
        ok(f"본문 안내 엔딩(아래 캐릭터·‘{' / '.join(ed['lines'])}’·{elo / FPS:.1f}~{ehi / FPS:.1f}초)",
           ending["type"] == "ENDING" and ending.get("actor") and ending["actor"]["asset_key"].startswith(ed["actor_prefix"])
           and ending["lines"] == ed["lines"] and elo <= ending["frames"] <= ehi,
           f"{ending['frames']}프레임 · {(ending.get('actor') or {}).get('asset_key')} · {ending['lines']}")
        ok("마지막 대사 유지 시간(말풍선 표시 2.5초 이상·읽기 기준 이상)",
           shown >= ed["min_frames"] / FPS - dl["show_from_sec"] - dl["hide_before_end_sec"] and ending["frames"] >= _readable(ending["lines"]),
           f"말풍선 {shown:.2f}초 표시")
    else:
        ok(f"짧은 엔딩(캐릭터 인사, {ehi / FPS:.1f}초 이하)", ending["type"] == "ENDING" and ending.get("actor") and elo <= ending["frames"] <= ehi,
           f"{ending['frames']}프레임")
    title_check = intro_title_check(rows)
    ok("도입 두 컷 공통 타이틀(로고·제목·라벨 시작 위치 같음)", title_check["same"], title_check["detail"])
    if st["layout"].get("preview_crops"):
        crops = preview_crop_check(rows)
        ok("업로드 카드 비율 미리보기에 로고·제목·라벨이 모두 보임", crops["pass"], crops["detail"])
    if (tl.get("cover") or {}).get("thumb"):  # v0.8.1(SF-03): 사용자가 고른 표지가 실제 첫 프레임에 들어갔는지
        cv = cover_frame_check(tl, mp4)
        ok(f"첫 프레임 표지(썸네일 {tl['cover']['thumb']})", cv["pass"], cv["detail"])
    if sheet_paths:
        render.sheet(sheet_paths, sheet_labels, out_dir / "layouts.jpg", cols=4, w=216, h=384)
        for p in sheet_paths:
            p.unlink(missing_ok=True)
        try:
            (out_dir / "_check").rmdir()
        except OSError:
            pass
    qr = quality_report(tl, mp4, full_refs, enc)
    ok("화질 기준(High 프로파일·Fast Start·원본 자료)", qr["pass"], " / ".join(qr["fails"]))
    return {"pass": not fails, "fails": fails, "checks": checks, "seconds": total / FPS, "frames": total, "quality": qr,
            "aac_hz": a.get("sample_rate"), "intro_end_frame": tl["intro_end_frame"], "sfx_count": sum(1 for s in rows if s.get("sfx")),
            "ambient_scenes": [s["id"] for s in rows if s["ambient"]["use"]], "decoded_audio_peaks": peaks, "mix_peaks": mix_peaks,
            "check_frames": timings, "bytes": mp4.stat().st_size, "sha256": sha256(mp4)}


def verify_thumbs(tl: dict, thumb_dir: Path) -> dict:
    st = assets.standard()
    W, H = st["video"]["canvas"]
    fails, small = [], {}
    for k in st["thumbnails"]["keys"]:
        p = thumb_dir / f"{k}.jpg"
        if not p.is_file():
            fails.append(f"썸네일 {k} 파일 없음")
            continue
        with Image.open(p) as im:
            if im.size != (W, H) or im.format != "JPEG":
                fails.append(f"썸네일 {k} 형식 {im.format} {im.size}")
            small[k] = im.convert("RGB").resize((108, 192))
    pairs = {}
    keys = sorted(small)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            d = _mean_diff(small[a], small[b])
            pairs[f"{a}{b}"] = round(d, 2)
            if d < THUMB_MIN_DIFF:
                fails.append(f"썸네일 {a}·{b}가 너무 비슷합니다(평균 차 {d:.1f})")
    if tl.get("recommended_thumbnail") not in st["thumbnails"]["keys"]:
        fails.append("추천 썸네일 없음")
    return {"pass": not fails, "fails": fails, "pair_diff": pairs, "count": len(small)}


def verify_captions(assembled: dict, cap_dir: Path) -> dict:
    from . import captions as cap
    fails = cap.check_assembled(assembled)
    for p, r in assembled["platforms"].items():
        f = cap_dir / r["file"]
        if not f.is_file() or f.read_text(encoding="utf-8") != r["file_text"]:
            fails.append(f"{r['label']} 업로드 정보 파일이 없거나 내용이 다름")
    return {"pass": not fails, "fails": fails, "check_needed": assembled.get("check_needed", []),
            "edited_warnings": cap.edited_warnings(assembled), "unverified": assembled.get("unverified", []),
            "blog_url": assembled["blog"]["url"]}


# ───────────────────────── 화질 검수(v0.8.0 고화질 기준) — 규격 불일치는 실패, 화질 의심은 경고
PREVIEW_HINTS = ("/cache/", "/_thumbs/", "/미리보기", "/shortform_work/", "/자료/사진/", "/자료/영상/")


def _faststart(mp4: Path) -> bool:
    """moov가 mdat보다 앞에 있으면 True(게시 플랫폼 업로드·재생 시작이 빠름)"""
    with open(mp4, "rb") as f:
        pos, size = 0, mp4.stat().st_size
        while pos < size:
            f.seek(pos)
            hdr = f.read(16)
            if len(hdr) < 8:
                break
            n = int.from_bytes(hdr[:4], "big")
            typ = hdr[4:8]
            if n == 1:
                n = int.from_bytes(hdr[8:16], "big")
            if typ == b"moov":
                return True
            if typ == b"mdat":
                return False
            if n < 8:
                break
            pos += n
    return False


def _image_size(p: Path) -> tuple[int, int]:
    with Image.open(p) as im:
        w, h = im.size
        try:
            if im.getexif().get(274) in (5, 6, 7, 8):
                w, h = h, w
        except Exception:  # noqa: BLE001
            pass
    return w, h


def source_report(tl: dict) -> dict:
    """원본 자료 점검: GIF·미리보기용 사본 금지(실패), 저해상도(업스케일)·낮은 원본 영상 비트레이트(경고)"""
    st = assets.standard()
    qc = st["video"]["quality_check"]
    size = st["video"]["canvas"]
    used = {s["media_id"]: s for s in tl["scenes"]}
    rows, fails, warns = [], [], []
    for mid, s in used.items():
        m = tl["media"][mid]
        p = Path(m["path"])
        low = str(p).replace("\\", "/").lower()
        r = {"id": mid, "name": m["name"], "kind": m["kind"]}
        if p.suffix.lower() == ".gif":
            fails.append(f"{mid} {m['name']}: GIF는 영상 원본으로 쓰지 않습니다.")
        if any(h.lower() in low for h in PREVIEW_HINTS):
            fails.append(f"{mid} {m['name']}: 미리보기·캐시용 사본입니다(원본을 연결하세요).")
        try:
            if m["kind"] == "image":
                w, h = _image_size(p)
                z = max(s["zoom"])
            else:
                from .collect import probe_video
                pv = probe_video(p)
                w, h, z = pv.get("width") or 0, pv.get("height") or 0, 1.0
                r.update(codec=pv.get("codec"), mbps=round((pv.get("bit_rate") or 0) / 1e6, 2))
                if pv.get("bit_rate") and pv["bit_rate"] / 1e6 < qc["min_source_video_mbps"]:
                    warns.append(f"{mid} {m['name']}: 원본 영상 비트레이트가 낮습니다({r['mbps']}Mbps {r['codec']}) — "
                                 "이 장면 화질은 원본 한계를 넘을 수 없습니다(더 좋은 원본이 있으면 연결).")
            up = render.upscale_factor(w, h, size, z) if w and h else 99
            r.update(width=w, height=h, upscale=round(up, 3))
            if up > qc["max_upscale"]:
                warns.append(f"{mid} {m['name']}: 저해상도 원본({w}×{h}) — 화면을 채우려면 {up:.2f}배 늘어납니다"
                             "(블로그용 압축 이미지·미리보기 파일이 아닌지 확인).")
        except (OSError, ValueError) as e:
            fails.append(f"{mid} {m['name']}: 원본을 읽지 못했습니다({e.__class__.__name__}).")
        rows.append(r)
    return {"sources": rows, "fails": fails, "warnings": warns}


def _frame_png(mp4: Path, idx: int, out: Path) -> None:
    q = render.quality()
    subprocess.run(render.ff("-sws_flags", q["sws_flags"], "-i", mp4, "-vf", f"select=eq(n\\,{idx})", "-frames:v", 1, "-pix_fmt", "rgb24",
                             "-y", out), capture_output=True, creationflags=NOWIN, check=True)


def frame_metrics(mp4: Path, idx: int, ref_png: Path, work: Path) -> dict:
    """최종 해상도 무손실 기준 프레임과 인코딩된 프레임 비교(PSNR dB·SSIM) + 선명도(경계 세기 평균)"""
    import math
    from PIL import ImageFilter
    work.mkdir(parents=True, exist_ok=True)
    act = work / f"enc_{idx}.png"
    _frame_png(mp4, idx, act)
    with Image.open(ref_png) as a, Image.open(act) as b:
        a, b = a.convert("RGB"), b.convert("RGB")
        st = ImageStat.Stat(ImageChops.difference(a, b))
        mse = sum(st.sum2) / (3 * a.size[0] * a.size[1])
        psnr = 99.0 if mse == 0 else 10 * math.log10(255 * 255 / mse)
        sharp = ImageStat.Stat(b.convert("L").filter(ImageFilter.FIND_EDGES)).mean[0]
    stats = work / f"ssim_{idx}.txt"
    subprocess.run(render.ff("-i", ref_png, "-i", act, "-lavfi", f"[0:v][1:v]ssim=stats_file={stats.name}", "-f", "null", "-"),
                   capture_output=True, creationflags=NOWIN, cwd=str(work))
    ssim = None
    try:
        import re
        mm = re.search(r"All:([0-9.]+)", stats.read_text(encoding="utf-8", errors="replace"))
        ssim = float(mm.group(1)) if mm else None
    except OSError:
        pass
    act.unlink(missing_ok=True)
    stats.unlink(missing_ok=True)
    return {"psnr_db": round(psnr, 2), "ssim": round(ssim, 5) if ssim is not None else None, "edge_mean": round(sharp, 3)}


def quality_report(tl: dict, mp4: Path, full_refs: Path | None, enc: dict | None = None) -> dict:
    """화질 검수: 해상도·fps·코덱·프로파일·faststart·색 표시(실패) + 평균 비트레이트·용량·장면별 PSNR/SSIM·원본(경고)"""
    st = assets.standard()
    qc = st["video"]["quality_check"]
    pr = probe(mp4)
    v = next((x for x in pr.get("streams", []) if x.get("codec_type") == "video"), {})
    fmt = pr.get("format") or {}
    size = mp4.stat().st_size
    dur = float(fmt.get("duration") or 0) or 1
    vbr = int(v.get("bit_rate") or 0) or int(size * 8 / dur)
    fails, warns = [], []
    if (v.get("profile") or "").lower() != "high":
        fails.append(f"H.264 프로파일이 High가 아닙니다({v.get('profile')}).")
    if not _faststart(mp4):
        fails.append("Fast Start(moov 앞쪽 배치)가 적용되지 않았습니다.")
    tags = [v.get("color_space"), v.get("color_primaries"), v.get("color_transfer")]
    if any(t != "bt709" for t in tags):
        warns.append(f"색 표시(BT.709)가 빠졌거나 다릅니다({'/'.join(str(t) for t in tags)}) — 플랫폼·기기에 따라 색이 다르게 보일 수 있습니다.")
    mbps = vbr / 1e6
    if mbps < qc["min_avg_mbps_warn"]:
        warns.append(f"평균 영상 비트레이트가 낮습니다({mbps:.2f}Mbps) — 과도한 압축이 아닌지 확인(사진 위주·정지 장면이 많으면 낮을 수 있음).")
    if mbps > qc["max_avg_mbps_warn"]:
        warns.append(f"평균 영상 비트레이트가 매우 높습니다({mbps:.2f}Mbps) — 일부 플랫폼 업로드 제한을 확인하세요.")
    if (enc or {}).get("test_preset"):
        warns.append(f"테스트용 빠른 인코딩(preset {enc.get('preset')})으로 만든 결과입니다 — 게시용이 아닙니다.")
    scenes = []
    if full_refs is not None and full_refs.is_dir():
        for s in tl["scenes"]:
            ref = full_refs / f"{s['id']}.png"
            if not ref.is_file():
                continue
            m = frame_metrics(mp4, s["start_frame"] + s["frames"] // 2, ref, full_refs / "_m")
            m["id"] = s["id"]
            scenes.append(m)
            if m["psnr_db"] < qc["min_scene_psnr_db"] or (m["ssim"] is not None and m["ssim"] < qc["min_scene_ssim"]):
                warns.append(f"{s['id']}: 인코딩 손실이 큽니다(PSNR {m['psnr_db']}dB, SSIM {m['ssim']}) — 과도한 압축 의심.")
        try:
            (full_refs / "_m").rmdir()
        except OSError:
            pass
    src = source_report(tl)
    fails += src["fails"]
    warns += src["warnings"]
    return {"pass": not fails, "fails": fails, "warnings": warns, "profile": v.get("profile"), "level": v.get("level"),
            "color": [v.get("color_space"), v.get("color_primaries"), v.get("color_transfer"), v.get("color_range")],
            "faststart": _faststart(mp4), "avg_video_mbps": round(mbps, 2), "file_bytes": size, "file_mb": round(size / 1e6, 2),
            "encoder": enc or {}, "scene_metrics": scenes, "sources": src["sources"]}
