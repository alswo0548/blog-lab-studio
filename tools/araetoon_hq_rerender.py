"""승인된 아래툰 숏폼(TEMPO 형식 timeline.json)을 원본 사진·영상에서 고화질로 다시 출력하고, 기존 완성 MP4와 같은 장면을 비교한다.

- 기존 완성 MP4를 다시 인코딩하지 않는다(원본 사진·영상 + 같은 타임라인으로 처음부터 렌더).
- 구성·장면·대사·캐릭터·글꼴·말풍선·효과음·길이·템포는 timeline.json 값 그대로(위치·말풍선 중심도 그대로).
- 아래툰 폴더는 읽기만 한다. 결과는 --out 폴더(새 폴더)에만 쓴다 — 이미 있으면 멈춘다(덮어쓰기 없음).
- 유료 API·외부 업로드 없음. 앱 데이터(data/)를 쓰지 않도록 임시 데이터 폴더로 실행한다.

사용:
  .venv\\Scripts\\python.exe tools\\araetoon_hq_rerender.py --out dist\\v0.8.0_review\\ARAETOON_001_TEMPO_HQ
  (--variants crf18-slow,crf17-slow,crf16-slow 로 인코딩 비교 · --final crf16-slow 가 게시용(기준 CRF 16))
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARAE_DEFAULT = Path(r"C:\Projects\ARAETOON")
TEMPO_REL = "04_숏폼_제작/ARAETOON_001_TEMPO"
MEDIA_REL = "04_숏폼_제작/001_의당임꺽정장어집/01_원본자료"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--araetoon", type=Path, default=ARAE_DEFAULT)
    ap.add_argument("--timeline", type=Path, default=None)
    ap.add_argument("--media", type=Path, default=None)
    ap.add_argument("--reference", type=Path, default=None, help="비교할 기존 완성 MP4(읽기만)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--variants", default="crf16-slow", help="쉼표로: crf18-slow,crf17-slow,crf16-slow 등")
    ap.add_argument("--final", default="crf16-slow")
    ap.add_argument("--name", default="ARAETOON_001_TEMPO_HQ")
    ap.add_argument("--sheet-only", action="store_true", help="이미 만든 --out 폴더의 장면 비교 그림만 다시 만듦(영상·보고서는 그대로)")
    ap.add_argument("--standard", default="food-tempo-18s-v1",
                    help="v0.8.1: 렌더할 제작 기준(기본 v1 = 기존 001 재현). 모범 영상 기준은 food-tempo-20s-cta-v2 — 타이틀 좌표·엔딩은 기준 파일 값(타임라인의 title_offset_y 같은 추가 오프셋은 쓰지 않음)")
    a = ap.parse_args()
    arae = a.araetoon
    tl_path = a.timeline or arae / TEMPO_REL / "source" / "timeline.json"
    media_dir = a.media or arae / MEDIA_REL
    ref_mp4 = a.reference or arae / TEMPO_REL / "review" / "ARAETOON_001_TEMPO.mp4"
    out = a.out if a.out.is_absolute() else ROOT / a.out
    if out.exists() and not a.sheet_only:
        print(f"이미 있는 폴더입니다(덮어쓰지 않음): {out}")
        return 2
    if a.sheet_only and not (out / f"{a.name}.mp4").is_file():
        print(f"고화질 영상이 없습니다: {out / (a.name + '.mp4')}")
        return 2
    protect = {p: sha256(p) for p in (tl_path, ref_mp4)}

    data = Path(tempfile.mkdtemp(prefix="bloglab_hq_"))
    (data / "settings.json").write_text(json.dumps({"araetoon_dir": str(arae)}), encoding="utf-8")
    os.environ["BLOGLAB_DATA"] = str(data)
    os.environ.pop("BLOGLAB_SF_PRESET", None)
    sys.path.insert(0, str(ROOT))
    from app.shortform import assets, render, timeline as T, verify  # noqa: E402

    assets.set_active(a.standard)
    st = assets.standard()
    W, H = st["video"]["canvas"]
    rows = json.loads(tl_path.read_text(encoding="utf-8"))
    media, scenes = {}, []
    by_file = {}
    for r in rows:
        f = r["file"]
        if f not in by_file:
            p = media_dir / f
            if not p.is_file():
                print(f"원본을 찾을 수 없습니다: {p}")
                return 3
            mid = ("V" if p.suffix.lower() == ".mp4" else "P") + f"{len(by_file) + 1:02d}"
            by_file[f] = mid
            m = {"id": mid, "name": f, "kind": "video" if p.suffix.lower() == ".mp4" else "image", "path": str(p), "size": p.stat().st_size}
            if m["kind"] == "video":
                from app.shortform.collect import probe_video
                m.update(probe_video(p))
            media[mid] = m
    pos = 0
    hook = {"title": rows[0].get("title", ""), "question": rows[0].get("opening_label", ""), "store": rows[1].get("title", ""),
            "region": rows[1].get("region", "")}
    for r in rows:
        mid = by_file[r["file"]]
        m = media[mid]
        actor = None
        if r.get("actor"):
            meta = assets.actor_meta(r["actor"])
            actor = {"asset_key": r["actor"], "asset_id": meta["asset_id"], "path": meta["path"], "character": meta["character"],
                     "position": "timeline", "xy": list(r["xy"]), "width": r["width"], "loop": meta["loopable"]}
        lines = list(r.get("lines") or [])
        balloon = None
        if lines and actor:
            g = T.balloon_geometry(lines, "intro_left")
            balloon = dict(g, center=list(r["dialogue_center"]), dot=r["dot_side"])
        sfx = {"id": r["sound"], "offset_frames": round(r.get("sound_offset", 0.18) * 30), "gain": r.get("sound_gain", 0.59)} if r.get("sound") else None
        amb = float(r.get("ambient_gain") or 0)
        n = r["frames"]
        s = {"id": r["id"], "type": r["type"], "role": "", "frames": n, "media_id": mid, "media_kind": m["kind"],
             "seek": float(r.get("seek") or 0), "focus": list(r.get("focus") or [0.5, 0.5]), "zoom": list(r.get("zoom") or [1, 1]),
             "actor": actor, "lines": lines, "balloon": balloon, "sfx": sfx,
             "ambient": {"use": amb > 0, "gain": amb, "reason": "승인 타임라인 값"}, "overlay": None, "evidence": [],
             "start_frame": pos, "end_frame": pos + n}
        pos += n
        scenes.append(s)
    tl = {"schema": T.TIMELINE_SCHEMA, "job_id": 0, "job_uid": "araetoon-001", "standard_id": st["id"], "fps": 30, "canvas": [W, H],
          "hook": hook, "scenes": scenes, "media": media, "thumbnails": [], "total_frames": pos, "seconds": pos / 30}
    probs: list[str] = []
    T._layout(tl, probs)
    if probs:
        print("타임라인 문제:", probs)
        return 4

    if a.sheet_only:
        fin = json.loads((out / "화질비교.json").read_text(encoding="utf-8")).get("final", "")
        _side_by_side(tl, ref_mp4, out / f"{a.name}.mp4", out / "장면비교_기존_vs_고화질.png", verify, fin)
        shutil.rmtree(data, ignore_errors=True)
        print("장면 비교 그림만 다시 만듦:", out)
        return 0
    out.mkdir(parents=True)
    work = out / "_work"
    report = {"source_timeline": str(tl_path), "source_timeline_sha256": protect[tl_path], "reference_mp4": str(ref_mp4),
              "reference_sha256": protect[ref_mp4], "media_dir": str(media_dir), "variants": {}, "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    base_q = dict(st["video"])
    full = work / "fullref"
    final_path = None
    for var in [v.strip() for v in a.variants.split(",") if v.strip()]:
        rc, preset = var.split("-")
        if rc.startswith("abr"):  # 평균 비트레이트 지정 비교(예: abr16-slow = 평균 16Mbps, 최대 24Mbps)
            mb = int(rc[3:])
            q = dict(base_q, bitrate=f"{mb}M", maxrate=f"{round(mb * 1.5)}M", bufsize=f"{mb * 3}M", preset=preset)
        else:
            q = dict(base_q, crf=int(rc.replace("crf", "")), preset=preset)
        render.quality = lambda q=q: q  # 이 실행에서만 인코딩 값 비교(코드·기준 파일은 그대로)
        dst = out / (f"{a.name}.mp4" if var == a.final else f"비교용_{var}.mp4")
        t0 = time.time()
        r = render.render_video(tl, dst, work / f"layout_{var}", None, None, full_refs=full if not full.exists() or var == a.final else None)
        secs = round(time.time() - t0, 1)
        qr = verify.quality_report(tl, dst, full, r["quality"])
        report["variants"][var] = {"file": dst.name, "render_sec": secs, **{k: qr[k] for k in ("avg_video_mbps", "file_mb", "profile", "level", "color",
                                                                                                   "faststart", "scene_metrics", "warnings", "fails")},
                                   "sha256": sha256(dst)}
        print(var, report["variants"][var]["avg_video_mbps"], "Mbps", report["variants"][var]["file_mb"], "MB", secs, "s")
        if var == a.final:
            final_path = dst
            report["final"] = var
            report["final_check"] = verify.verify_video(tl, dst, work / f"layout_{var}", r["mix_peaks"], work / "check", full, r["quality"])
            report["final_check"].pop("quality", None)
            report["sources"] = qr["sources"]
    # 기존 완성 MP4(같은 장면 같은 프레임) 비교 — 같은 무손실 기준 프레임과 비교
    old = verify.quality_report(tl, ref_mp4, full, {"note": "기존 승인 영상(veryfast CRF18)"})
    report["reference"] = {k: old[k] for k in ("avg_video_mbps", "file_mb", "profile", "level", "color", "faststart", "scene_metrics")}
    _side_by_side(tl, ref_mp4, final_path, out / "장면비교_기존_vs_고화질.png", verify, a.final)
    report["protected_unchanged"] = all(sha256(p) == h for p, h in protect.items())
    (out / "화질비교.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "화질비교.md").write_text(_md(report), encoding="utf-8")
    if (work / "check" / "layouts.jpg").is_file():
        shutil.copyfile(work / "check" / "layouts.jpg", out / "layouts.jpg")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(data, ignore_errors=True)
    print("완료:", out, "원본 보존:", report["protected_unchanged"])
    return 0 if report["protected_unchanged"] and report["final_check"]["pass"] else 5


def _side_by_side(tl, old_mp4: Path, new_mp4: Path, dest: Path, verify, final: str = "") -> None:
    """같은 장면 가운데 프레임의 같은 부분(가운데 540×540)을 원래 크기로 나란히(왼쪽 기존 · 오른쪽 고화질)"""
    from PIL import Image, ImageDraw
    tiles = []
    tmp = dest.parent / "_sbs"
    tmp.mkdir(exist_ok=True)
    for s in tl["scenes"]:
        idx = s["start_frame"] + s["frames"] // 2
        pair = []
        for k, mp4 in (("old", old_mp4), ("new", new_mp4)):
            p = tmp / f"{s['id']}_{k}.png"
            verify._frame_png(mp4, idx, p)
            with Image.open(p) as im:
                pair.append(im.convert("RGB").crop((270, 600, 810, 1140)))
        tiles.append((s["id"], pair))
    from app.shortform import render
    fnt = render.font("dialogue", 18)  # 한글 라벨(기본 글꼴은 한글이 네모로 나옴)
    sheet = Image.new("RGB", (1100, 570 * len(tiles)), (245, 240, 230))
    d = ImageDraw.Draw(sheet)
    for i, (sid, (o, n)) in enumerate(tiles):
        y = i * 570
        sheet.paste(o, (0, y + 24))
        sheet.paste(n, (560, y + 24))
        d.text((6, y + 2), f"{sid}  기존 승인 영상(veryfast CRF 18, 5.74Mbps)", fill=(60, 40, 30), font=fnt)
        d.text((566, y + 2), f"{sid}  고화질({final.replace('-', ' ').replace('crf', 'CRF ')})", fill=(60, 40, 30), font=fnt)
    sheet.save(dest, optimize=True)
    shutil.rmtree(tmp, ignore_errors=True)


def _md(r: dict) -> str:
    fin = r["variants"][r["final"]]
    ref = r["reference"]
    lines = ["# ARAETOON_001_TEMPO 고화질 재출력 — 화질 비교", "",
             f"- 만든 시각: {r['created']}",
             "- 방법: 기존 완성 MP4를 다시 인코딩하지 않고, 원본 사진·영상과 승인 타임라인(source/timeline.json)으로 처음부터 렌더",
             f"- 원본 보존(타임라인·기존 MP4 해시 동일): {'예' if r['protected_unchanged'] else '아니오'}", "",
             "## 파일 비교", "", "| 항목 | 기존 승인 영상 | 고화질(게시용) |", "|---|---|---|",
             f"| 파일 | ARAETOON_001_TEMPO.mp4 | {fin['file']} |",
             f"| 프로파일 | {ref['profile']} | {fin['profile']} (level {fin['level']}) |",
             f"| 평균 영상 비트레이트 | {ref['avg_video_mbps']} Mbps | {fin['avg_video_mbps']} Mbps |",
             f"| 용량 | {ref['file_mb']} MB | {fin['file_mb']} MB |",
             f"| 색 표시 | {ref['color']} | {fin['color']} |",
             f"| Fast Start | {ref['faststart']} | {fin['faststart']} |", "",
             "## 같은 장면 비교(장면 가운데 프레임, 최종 해상도 무손실 기준 프레임과 비교)", "",
             "| 장면 | 기존 PSNR | 고화질 PSNR | 기존 SSIM | 고화질 SSIM | 기존 경계 세기 | 고화질 경계 세기 |", "|---|---|---|---|---|---|---|"]
    om = {m["id"]: m for m in ref["scene_metrics"]}
    for m in fin["scene_metrics"]:
        o = om.get(m["id"], {})
        lines.append(f"| {m['id']} | {o.get('psnr_db')} | {m['psnr_db']} | {o.get('ssim')} | {m['ssim']} | {o.get('edge_mean')} | {m['edge_mean']} |")
    lines += ["", "- 기준 프레임은 고화질 렌더의 인코딩 전 프레임(LANCZOS 크기 조정)이므로, 기존 영상 수치에는 인코딩 손실과 이전 크기 조정(BILINEAR)의 부드러움이 함께 들어 있습니다.",
              "- 경계 세기: 디코딩 프레임의 경계 검출 평균(높을수록 세부 묘사가 남아 있음). 샤프닝은 적용하지 않았습니다.", "",
              "## 인코딩 비교", "", "| 설정 | 평균 Mbps | 용량 MB | 장면 평균 PSNR | 장면 최소 SSIM | 렌더 초 |", "|---|---|---|---|---|---|"]
    for k, v in r["variants"].items():
        ps = [m["psnr_db"] for m in v["scene_metrics"]]
        ss = [m["ssim"] for m in v["scene_metrics"] if m["ssim"] is not None]
        lines.append(f"| {k} | {v['avg_video_mbps']} | {v['file_mb']} | {round(sum(ps) / len(ps), 2) if ps else '-'} | {min(ss) if ss else '-'} | {v['render_sec']} |")
    lines += ["", "## 원본 자료", ""]
    for s in r.get("sources", []):
        lines.append(f"- {s['id']} {s['name']}: {s.get('width')}×{s.get('height')} 확대 {s.get('upscale')}배" + (f" · {s.get('codec')} {s.get('mbps')}Mbps" if s.get("codec") else ""))
    w = fin["warnings"]
    lines += ["", "## 경고", ""] + ([f"- {x}" for x in w] or ["- 없음"])
    fc = r["final_check"]
    lines += ["", "## 자동 검수(게시용)", "", f"- 통과: {'예' if fc['pass'] else '아니오'}"] + [f"- 실패: {x}" for x in fc["fails"]]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
