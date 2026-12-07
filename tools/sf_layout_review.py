"""숏폼 MP4 배치 검수 그림 만들기(읽기 전용 — 입력 MP4·타임라인은 바꾸지 않는다).

만드는 것(--out 폴더):
- 도입_첫컷_둘째컷_비교.png : 첫 음식 후킹 컷과 가게 소개 컷을 같은 크기로 나란히, 기준 좌표 안내선 포함
- 업로드카드_미리보기.png    : 제작 기준 preview_crops 비율(가운데 기준)로 잘라 본 도입 두 컷
- 엔딩_프레임.png            : 엔딩 시작·가운데·끝 프레임
- 타이틀_기존_vs_새.png      : (--before가 있을 때) 이전 영상과 새 영상의 첫 컷 비교
- 배치검수.json / 배치검수.md : 실제 프레임에서 잰 글자 줄 위치, 엔딩 길이, 전체 디코딩 결과

타임라인은 BLOG LAB timeline.json(dict, scenes) 또는 TEMPO 형식(list, start_frame/frames) 둘 다 읽는다.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ff(name: str) -> str:
    from app import config  # noqa: E402
    from app.shortform import collect  # noqa: E402
    return config.ffmpeg_path() if name == "ffmpeg" else collect._ffprobe()


def _scenes(tl_path: Path) -> list[dict]:
    t = json.loads(tl_path.read_text(encoding="utf-8"))
    rows = t["scenes"] if isinstance(t, dict) else t
    out = []
    for r in rows:
        st = r.get("start_frame", 0)
        out.append({"id": r["id"], "type": r["type"], "start": st, "frames": r["frames"], "lines": list(r.get("lines") or [])})
    return out


def _frame(mp4: Path, n: int, dest: Path) -> Image.Image:
    subprocess.run([_ff("ffmpeg"), "-v", "error", "-y", "-i", str(mp4), "-vf", f"select=eq(n\\,{n})", "-fps_mode", "passthrough", "-frames:v", "1", str(dest)],
                   check=True)
    return Image.open(dest).convert("RGB")


def _font(px: int):
    for f in ("C:/Windows/Fonts/malgunbd.ttf", "C:/Windows/Fonts/malgun.ttf"):
        if os.path.isfile(f):
            return ImageFont.truetype(f, px)
    return ImageFont.load_default()


CREAM = (255, 248, 237)


def _text_rows(im: Image.Image, x0=84, x1=420, y0=380, y1=820) -> list[list[int]]:
    """타이틀 글자·라벨 색(크림 #FFF8ED 근처)이 있는 가로줄 묶음(위·아래 y)을 실제 픽셀로 잰다.

    사진 속 밝은 간판·조명에 덜 흔들리도록 글자가 시작하는 왼쪽 영역(x84~420)과 크림색 근처(채널별 ±14)만 본다."""
    px = im.load()
    hits = []
    for y in range(y0, y1):
        c = 0
        for x in range(x0, x1):
            r, g, b = px[x, y]
            if abs(r - CREAM[0]) <= 14 and abs(g - CREAM[1]) <= 14 and abs(b - CREAM[2]) <= 14:
                c += 1
        hits.append(c >= 4)
    segs, start = [], None
    for i, h in enumerate(hits + [False]):
        y = y0 + i
        if h and start is None:
            start = y
        elif not h and start is not None:
            if y - start >= 8:
                segs.append([start, y - 1])
            start = None
    # 가까운 묶음(같은 글자 줄 안의 틈) 합치기
    merged = []
    for s in segs:
        if merged and s[0] - merged[-1][1] <= 6:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return merged


def _guides(im: Image.Image, ys: list[tuple[int, str]]) -> Image.Image:
    im = im.copy()
    d = ImageDraw.Draw(im)
    for y, name in ys:
        d.line([(0, y), (im.width, y)], fill=(255, 64, 64), width=3)
        d.text((im.width - 330, y + 4), f"{name} y={y}", fill=(255, 64, 64), font=_font(30))
    return im


def _row(ims: list[Image.Image], caps: list[str], h: int = 960) -> Image.Image:
    sc = [im.resize((round(im.width * h / im.height), h), Image.LANCZOS) for im in ims]
    W = sum(i.width for i in sc) + 24 * (len(sc) + 1)
    out = Image.new("RGB", (W, h + 90), (245, 245, 245))
    d = ImageDraw.Draw(out)
    x = 24
    for im, cap in zip(sc, caps):
        out.paste(im, (x, 70))
        d.text((x, 18), cap, fill=(30, 30, 30), font=_font(30))
        x += im.width + 24
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp4", type=Path, required=True)
    ap.add_argument("--timeline", type=Path, required=True)
    ap.add_argument("--standard", default=None)
    ap.add_argument("--before", type=Path, default=None, help="비교할 이전 MP4(같은 장면 구성)")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()

    from app.shortform import assets  # noqa: E402
    if a.standard:
        assets.set_active(a.standard)
    st = assets.standard()
    io = st["layout"]["intro_overlay"]
    W, H = st["video"]["canvas"]
    rows = _scenes(a.timeline)
    a.out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="sf_review_"))
    rep: dict = {"mp4": str(a.mp4), "timeline": str(a.timeline), "standard": st["id"], "coords": {
        "logo": io["brand_xy"], "title": io["title_xy"], "label": io["label_xy"]}}
    try:
        intro = [r for r in rows if r["type"] in ("HOOK", "INTRO")][:2]
        fr = [r["start"] + r["frames"] // 2 for r in intro]
        ims = [_frame(a.mp4, n, tmp / f"i{k}.png") for k, n in enumerate(fr)]
        rows_px = [_text_rows(im) for im in ims]
        rep["intro"] = [{"scene": r["id"], "frame": n, "text_rows_y": seg} for r, n, seg in zip(intro, fr, rows_px)]
        # 위에서부터 세 줄(로고·제목·라벨)의 시작 높이만 비교 — 그 아래 줄은 사진 속 간판·조명일 수 있다
        same = len(rows_px) == 2 and all(len(r) >= 3 for r in rows_px) and all(
            abs(p[0] - q[0]) <= 3 for p, q in zip(rows_px[0][:3], rows_px[1][:3]))
        rep["intro_same_height"] = same
        g = [(io["brand_xy"][1], "로고"), (io["title_xy"][1], "제목"), (io["label_xy"][1], "라벨")]
        _row([_guides(im, g) for im in ims], [f"{r['id']}({r['type']}) 프레임 {n}" for r, n in zip(intro, fr)]).save(a.out / "도입_첫컷_둘째컷_비교.png")

        crops, caps, crop_res = [], [], []
        for c in st["layout"].get("preview_crops") or []:
            rw, rh = c["ratio"]
            cw = min(W, round(H * rw / rh))
            ch = min(H, round(cw * rh / rw))
            x0, y0 = (W - cw) // 2, (H - ch) // 2
            for r, im, seg in zip(intro, ims, rows_px):
                crops.append(im.crop((x0, y0, x0 + cw, y0 + ch)))
                caps.append(f"{r['id']} {c['name']}")
                inside = bool(seg) and all(s[0] >= y0 and s[1] <= y0 + ch for s in seg[:3])
                crop_res.append({"scene": r["id"], "crop": c["name"], "y": [y0, y0 + ch], "three_inside": inside})
        if crops:
            _row(crops, caps, h=620).save(a.out / "업로드카드_미리보기.png")
        rep["preview_crops"] = crop_res

        end = next((r for r in rows if r["type"] == "ENDING"), None)
        if end:
            ns = [end["start"] + 3, end["start"] + end["frames"] // 2, end["start"] + end["frames"] - 3]
            eims = [_frame(a.mp4, n, tmp / f"e{k}.png") for k, n in enumerate(ns)]
            _row(eims, [f"엔딩 프레임 {n}" for n in ns]).save(a.out / "엔딩_프레임.png")
            dl = st["layout"]["dialogue"]
            vis = end["frames"] / st["video"]["fps"] - float(dl.get("show_from_sec", 0)) - float(dl.get("hide_before_end_sec", 0))
            rep["ending"] = {"scene": end["id"], "frames": end["frames"], "seconds": round(end["frames"] / st["video"]["fps"], 2),
                             "lines": end["lines"], "dialogue_visible_sec": round(vis, 2),
                             "min_frames": (st.get("ending") or {}).get("min_frames")}

        if a.before:
            b = _frame(a.before, fr[0], tmp / "b0.png")
            bseg = _text_rows(b, y0=150)
            rep["before"] = {"mp4": str(a.before), "frame": fr[0], "text_rows_y": bseg}
            _row([_guides(b, [(s[0], f"줄{k + 1}") for k, s in enumerate(bseg[:3])]), _guides(ims[0], g)],
                 ["이전 영상(조정 전)", "새 영상(모범 영상 좌표)"]).save(a.out / "타이틀_기존_vs_새.png")

        p = subprocess.run([_ff("ffmpeg"), "-v", "error", "-i", str(a.mp4), "-f", "null", "-"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        q = subprocess.run([_ff("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                            "stream=nb_read_frames,nb_frames", "-of", "json", str(a.mp4)], capture_output=True, text=True)
        s0 = json.loads(q.stdout)["streams"][0]
        rep["decode"] = {"errors": p.stderr.strip()[:2000], "ok": p.returncode == 0 and not p.stderr.strip(),
                         "read_frames": int(s0.get("nb_read_frames", 0)), "declared_frames": int(s0.get("nb_frames", 0))}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (a.out / "배치검수.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["# 숏폼 배치 검수", "", f"- 영상: {a.mp4.name} · 제작 기준 {rep['standard']}",
          f"- 기준 좌표(1080×1920): 로고 {io['brand_xy']} · 제목 {io['title_xy']} · 라벨 {io['label_xy']}",
          f"- 도입 두 컷 글자 줄 높이 일치(±3px): {'예' if rep['intro_same_height'] else '아니요'}"]
    for i in rep["intro"]:
        md.append(f"  - {i['scene']} 프레임 {i['frame']}: " + ", ".join(f"y{s[0]}~{s[1]}" for s in i["text_rows_y"]))
    for c in rep["preview_crops"]:
        md.append(f"- {c['scene']} {c['crop']}(y{c['y'][0]}~{c['y'][1]}): 세 요소 모두 보임 {'예' if c['three_inside'] else '아니요'}")
    if rep.get("ending"):
        e = rep["ending"]
        md.append(f"- 엔딩 {e['scene']}: {e['frames']}프레임({e['seconds']}초) · 대사 표시 약 {e['dialogue_visible_sec']}초 · " + " / ".join(e["lines"]))
    d = rep["decode"]
    md.append(f"- 전체 디코딩: {'정상' if d['ok'] else '오류'} · 읽은 프레임 {d['read_frames']} / 표시 {d['declared_frames']}")
    if rep.get("before"):
        md.append("- 이전 영상 첫 컷 글자 줄: " + ", ".join(f"y{s[0]}~{s[1]}" for s in rep["before"]["text_rows_y"]))
    (a.out / "배치검수.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0 if rep["intro_same_height"] and rep["decode"]["ok"] and all(c["three_inside"] for c in rep["preview_crops"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
