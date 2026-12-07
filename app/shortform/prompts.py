"""내장 프롬프트 조합과 Codex 작업 자료 만들기.

Codex 작업 폴더(DATA/shortform_work/<작업>/<회차>/)에만 쓴다:
  START_작업지시.md(조합한 프롬프트 사본) · 자료/숏폼_자료목록.json · 자료/사진/P01.jpg…(긴 변 1024px 사본)
  자료/영상/V01_시트.jpg(0.5초 간격 장면) · 자료/전체_미리보기.jpg · 자료/캐릭터_후보.jpg · 자료/승인_예시.jpg · 결과/
원본 사진·영상·ARAETOON 파일은 읽기만 한다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from . import assets, captions, timeline
from .render import NOWIN, ff, font

START_FILE = "START_작업지시.md"
LIST_FILE = "숏폼_자료목록.json"
REVISE_FILE = "숏폼_수정요청.json"
CAPTION_FILE = "숏폼_업로드정보요청.json"


def _thumb(src: Path, size: int) -> Image.Image:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((size, size))
        return im.copy()


def _grid(cells: list[tuple[Image.Image, str]], cw: int, ch: int, cols: int, out: Path) -> None:
    rows = max(1, (len(cells) + cols - 1) // cols)
    sheet = Image.new("RGB", (cols * cw, rows * (ch + 30)), (255, 248, 237))
    d = ImageDraw.Draw(sheet)
    f = font("sub", 20)
    for i, (im, cap) in enumerate(cells):
        x, y = (i % cols) * cw, (i // cols) * (ch + 30)
        im = im.copy()
        im.thumbnail((cw - 8, ch - 8))
        sheet.paste(im, (x + (cw - im.width) // 2, y + (ch - im.height) // 2))
        d.text((x + 6, y + ch + 4), cap[:22], font=f, fill=(89, 67, 51))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=85)


def video_sheet(m: dict, out: Path, step: float = 0.5, maxn: int = 30) -> None:
    dur = float(m.get("duration") or 0)
    n = max(1, min(maxn, int(dur / step)))
    cells = []
    for i in range(n):
        t = i * step
        r = subprocess.run(ff("-ss", f"{t:.2f}", "-i", m["path"], "-frames:v", 1, "-vf", "scale=240:-2", "-f", "image2pipe", "-vcodec", "png", "-"),
                           capture_output=True, creationflags=NOWIN)
        if r.returncode or not r.stdout:
            continue
        import io
        cells.append((Image.open(io.BytesIO(r.stdout)).convert("RGB"), f"{m['id']} {t:.1f}s"))
    if cells:
        _grid(cells, 250, 330, 6, out)


def actor_sheet(cands: list[dict], out: Path) -> None:
    base = assets.root()
    cells = []
    for c in cands:
        a = assets.actor_meta(c["asset_key"])
        try:
            p = assets.resolve(a["path"], base)
            with Image.open(p) as im:
                im.seek(0)
                fr = im.convert("RGBA")
            bg = Image.new("RGB", fr.size, (235, 225, 210))
            bg.paste(fr, (0, 0), fr)
            cells.append((bg, c["asset_key"]))
        except (OSError, assets.AssetError):
            continue
    if cells:
        _grid(cells, 200, 170, 8, out)


def prepare(run_dir: Path, inv: dict, cands: list[dict], with_media: bool = True) -> list[str]:
    """작업 자료를 만들고 첨부할 이미지 경로 목록을 돌려준다."""
    data = run_dir / "자료"
    (run_dir / "결과").mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    (data / LIST_FILE).write_text(json.dumps({"media": [{k: m.get(k) for k in ("id", "kind", "name", "note", "group", "duration", "has_audio", "width", "height", "thumb_candidate")}
                                                        for m in inv["items"]], "actors": cands,
                                              "positions": list(assets.standard()["positions"]), "sfx": [s["id"] for s in assets.sfx_list()]},
                                             ensure_ascii=False, indent=1), encoding="utf-8")
    attach = []
    if with_media:
        cells = []
        for m in inv["items"]:
            try:
                if m["kind"] == "image":
                    im = _thumb(Path(m["path"]), 1024)
                    (data / "사진").mkdir(exist_ok=True)
                    im.save(data / "사진" / f"{m['id']}.jpg", quality=85)
                    cells.append((im, f"{m['id']} {m['name']}"))
                else:
                    video_sheet(m, data / "영상" / f"{m['id']}_시트.jpg")
                    sh = data / "영상" / f"{m['id']}_시트.jpg"
                    if sh.is_file():
                        cells.append((_thumb(sh, 400), f"{m['id']} 영상 {m.get('duration') or 0:.1f}초"))
            except OSError:
                continue
        if cells:
            _grid(cells, 260, 300, 6, data / "전체_미리보기.jpg")
            attach.append(str(data / "전체_미리보기.jpg"))
    actor_sheet(cands, data / "캐릭터_후보.jpg")
    if (data / "캐릭터_후보.jpg").is_file():
        attach.append(str(data / "캐릭터_후보.jpg"))
    for rel in assets.standard()["assets"]["reference_images"]:
        try:
            src = assets.resolve(rel)
            if src.is_file():
                shutil.copyfile(src, data / "승인_예시.jpg")
                attach.append(str(data / "승인_예시.jpg"))
        except assets.AssetError:
            pass
    return attach


def _media_table(inv: dict) -> str:
    rows = []
    for m in inv["items"]:
        if m["kind"] == "video":
            rows.append(f"- {m['id']} | 영상 {float(m.get('duration') or 0):.2f}초 | 소리 {'있음' if m.get('has_audio') else '없음'} | {m['name']}"
                        + (f" | 메모: {m['note']}" if m.get("note") else ""))
        else:
            rows.append(f"- {m['id']} | 사진 | {m['name']}" + (" | 썸네일 후보" if m.get("thumb_candidate") else "")
                        + (f" | 메모: {m['note']}" if m.get("note") else ""))
    if inv.get("missing"):
        rows.append(f"- (찾지 못해 쓸 수 없는 자료 {len(inv['missing'])}개: " + ", ".join(x["name"] for x in inv["missing"][:10]) + ")")
    return "\n".join(rows)


def _standard_text() -> str:
    st = assets.standard()
    t = st["tempo"]
    lay = st["layout"]
    keep = {"tempo_id": t["id"], "기본_프레임": t["reference_frames"], "슬롯_역할": t["roles"], "슬롯_종류": t["types"],
            "기본_총프레임": t["target_frames"], "허용_총프레임": t["allowed_frames"], "장면_수": t["scene_count"],
            "종류별_장면_프레임": t["scene_frames"], "fps": st["video"]["fps"], "화면": st["video"]["canvas"],
            "안전_영역_x0y0x1y1": lay["safe"], "대사": {"글꼴": "Pretendard SemiBold", "크기px": lay["dialogue"]["px"], "줄수_최대": lay["dialogue"]["max_lines"],
                                                    "한줄_최대px": lay["dialogue"]["max_line_px"], "초당_최대글자": lay["max_chars_per_sec"]},
            "도입": "HOOK·INTRO 두 컷만 ARAE TOON·큰 제목·크림 라벨(앱이 같은 위치에 그림). 기본 %.1f초(%d프레임)" % (t["intro_end_frame_default"] / st["video"]["fps"], t["intro_end_frame_default"]),
            "소리": "BGM·TTS·내레이션 없음. 효과음 최대 %d회(필요한 곳만). 원음은 사람 목소리 없음을 확인한 영상만" % st["sfx"]["max_per_video"],
            "썸네일": {"개수": 6, "구성": st["thumbnails"]["modes"], "제목_줄_글자": st["thumbnails"]["max_title_chars"],
                    "캐릭터_x범위": st["thumbnails"]["actor_x"], "캐릭터_크기범위": st["thumbnails"]["actor_width"],
                    "최소_서로다른_사진": st["thumbnails"]["min_distinct_photos"], "최소_서로다른_구성": st["thumbnails"]["min_distinct_modes"],
                    "최소_서로다른_캐릭터": st["thumbnails"]["min_distinct_actors"]}}
    if t.get("food_only_min"):
        keep["음식_단독_컷"] = f"FOOD·캐릭터/대사 없음·{t.get('food_only_max_frames', 45)}프레임 이하 {t['food_only_min']}개 이상"
    # v0.9.0(SHORT-02): 실제 영상은 정적인 사진보다 조금 더 길게 — 권장일 뿐 획일 고정 아님(15~20초·도입·엔딩 규칙이 먼저)
    fps = st["video"]["fps"]
    keep["장면_길이_권장"] = {
        "사진": f"약 2초(약 {2 * fps}프레임)",
        "실제_영상": f"약 2.5~3초(약 {int(2.5 * fps)}~{3 * fps}프레임) — 영상의 핵심 동작이 끝까지 보이게",
        "조정": "모든 장면을 같은 길이로 고정하지 말고 영상의 핵심 동작·캐릭터 대사 길이·화면 전환·전체 템포에 맞춰 조정. "
                "승인된 15~20초 길이와 도입(HOOK·INTRO)·엔딩 규칙, 음식 단독 짧은 컷 규칙을 먼저 지킨다(영상을 늘린 만큼 다른 컷·대사를 줄임).",
        "영상이_없을_때": "사진을 자연스럽게 쓴다. 관련 없는 영상이나 가짜 방문 영상을 만들거나 끌어오지 않는다.",
    }
    if st.get("ending"):
        e = st["ending"]
        keep["엔딩"] = {"대사_고정": e["lines"], "캐릭터": f"{e['actor_prefix']}로 시작(권장 {e['preferred_actor']})", "위치": e["position"],
                      "프레임": t["scene_frames"]["ENDING"], "화면": e["media"]}
    return json.dumps(keep, ensure_ascii=False, indent=1)


def _positions_text() -> str:
    return "\n".join(f"- {k}: {v['note']}{'' if v['approved'] else ' (승인 영상에는 없던 위치 — 필요할 때만)'}"
                     for k, v in assets.standard()["positions"].items())


def _actors_text(cands: list[dict], recent: list[dict] | None = None) -> str:
    rows = "\n".join(f"- {c['asset_key']} | {c['character']}({c['role']}) | {c['action']} | {c['emotion']} | {c['situation']}"
                     + (f" | 음식 {c['food']}" if c["food"] else "") + f" | {'반복' if c['loop'] else '1회'} {c['sec']}초"
                     + (f" | 최근 3편에서 같은 동작군 {c['recent']}회 사용" if c.get("recent") else "") for c in cands)
    return rows + _recent_text(recent)


def _recent_text(recent: list[dict] | None) -> str:
    """v0.9.0(SHORT-01): 최근 제작 완료 3편(작업 단위 — 플랫폼별 게시는 한 편)의 캐릭터·동작 이력."""
    if recent is None:
        return ""
    head = ("\n\n캐릭터 다양성(SHORT-01): 아래툰 4종(아래·요래·그래·몰래)을 상황·분위기에 맞게 고르세요. "
            "최근 3편에서 쓴 같은 캐릭터의 같은 동작·표정(파일 이름만 다른 변형 포함 — 동작군)은 되도록 반복하지 말고 상황에 맞는 다른 캐릭터·행동을 먼저 찾습니다. "
            "다양성만을 위해 맥락에 맞지 않는 캐릭터를 억지로 넣지는 않습니다.")
    if not recent:
        return head + "\n- (최근 제작 완료한 숏폼 없음)"
    lines = []
    for r in recent:
        acts = ", ".join(f"{a['character']} {a['action'] or a['asset_key']}" + (f"×{a['count']}" if a["count"] > 1 else "") for a in r["actors"]) or "(캐릭터 없음)"
        lines.append(f"- 작업 #{r['job_id']} v{r['version']:03d} {r['title'][:30]}: {acts}")
    return head + "\n최근 3편:\n" + "\n".join(lines)


def _sfx_text() -> str:
    return "\n".join(f"- {s['id']}: {s['role']}" for s in assets.sfx_list())


def _captions_rules(job_texts: dict, blog: dict) -> str:
    cfg = captions.config()
    lines = ["업로드 정보 작성 규칙(앱이 플랫폼별 글로 조립 — 재료만 씁니다)",
             "- 순서: 짧은 도입 문구 → 실제 방문 경험·영상 주요 내용 → 장소 기본 정보 → 블로그 유도 문구 → 해시태그. 장소 정보·블로그 유도 문구·고정 해시태그(있는 플랫폼만)는 앱이 붙입니다.",
             "- 장소 정보는 이 콘텐츠에 필요한 항목만(장소명·주소·영업시간·전화번호·주차·가격·예약/방문 참고). 모든 항목을 억지로 넣지 않습니다.",
             "- 블로그 원고와 질의응답을 먼저 씁니다. 확인되지 않은 정보는 넣지 않습니다. 각 항목에 근거(source)를 적고, 가격·영업시간처럼 바뀔 수 있거나 근거가 약하면 needs_check=true.",
             "- 실제 방문하지 않은 장소·먹지 않은 음식·확인되지 않은 맛 평가를 쓰지 않습니다. 과도한 광고·낚시성 제목·과장 표현 금지.",
             "- 이모티콘은 쓰지 않습니다(📍도 앱이 장소명 앞에만 붙임). 마크다운·작성 설명·내부 검수 메모를 넣지 않습니다. 주소(URL)를 넣지 않습니다.",
             "- 해시태그는 플랫폼마다 따로 고릅니다(아래 플랫폼별 개수·우선순위). 지역·장소명·대표 메뉴·여행지·콘텐츠 주제 중심, 같은 태그 반복·무관한 인기 태그 금지. "
             "고정 태그가 있는 플랫폼은 앱이 붙이므로 넣지 않습니다. 관련성이 높은 순서로 쓰세요 — 개수를 넘기면 앞에서부터만 씁니다.",
             "- 인스타그램·유튜브 소개글 끝의 ‘프로필의 아래 BLOG 안내 → 장소명 상세 후기 → 블로그 게시물 주소’ 줄은 앱이 붙입니다(주소를 쓰거나 만들지 않음).",
             "- 줄바꿈으로 모바일에서 읽기 편하게(story는 2~4문장)."]
    for p, pc in cfg["platforms"].items():
        lines.append(f"- {pc['label']}: 브랜드 ‘{pc['brand']}’, 고정 태그 {' '.join(pc['fixed_hashtags']) or '없음'}, 끝 문구 ‘{pc['cta']}’, 문체: {pc['tone']}."
                     + (f" 쓰지 않는 이름: {', '.join(pc['forbidden_words'])}." if pc["forbidden_words"] else "")
                     + f" 해시태그는 고정 태그 포함 최대 {pc['hashtag_max']}개 → 직접 고를 태그 최대 {captions.content_tag_room(p)}개"
                     + (f"({pc['hashtag_rule']})." if pc.get("hashtag_rule") else "."))
    lines.append(f"- 블로그 게시글: {blog['url'] or '아직 게시 전(주소를 만들지 않음)'}")
    lines.append("- 업로드 정보 스키마(captions 값):\n" + captions.CAPTIONS_SCHEMA_TEXT)
    return "\n".join(lines)


def _store_text(t: dict, blog: dict) -> str:
    return "\n".join([f"- 회차 제목: {t['title']}", f"- 블로그 게시: {blog['url'] or '게시 전'}" + (f" ({t['published_at']})" if t.get("published_at") else ""),
                      "- 가게 이름·지역은 질의응답·원고에 적힌 표기를 근거와 함께 씁니다(추정 금지)."])


def auto_prompt(job: dict, t: dict, inv: dict, cands: list[dict], blog: dict, recent: list[dict] | None = None) -> tuple[str, str]:
    body, ver = assets.prompt_text("auto")
    qa = t["qa"] or "(질의응답 없음)"
    if t.get("blanks"):
        qa += "\n(비어 있는 필수 문항: " + ", ".join(t["blanks"][:10]) + ")"
    rep = {"<<STORE>>": _store_text(t, blog), "<<QA>>": qa, "<<MANUSCRIPT>>": t["manuscript"], "<<MEDIA>>": _media_table(inv),
           "<<STANDARD>>": _standard_text(), "<<ACTORS>>": _actors_text(cands, recent), "<<POSITIONS>>": _positions_text(), "<<SFX>>": _sfx_text(),
           "<<SCHEMA>>": timeline.PLAN_SCHEMA_TEXT + "\n\n" + _captions_rules(t, blog)}
    for k, v in rep.items():
        body = body.replace(k, v)
    if "<<" in body:
        raise RuntimeError("프롬프트에 채우지 못한 자리가 있습니다: " + body[body.index("<<"):body.index("<<") + 30])
    return body, ver


def revise_prompt(tl: dict, kinds: list[str], targets: list[str], request: str, allowed: set, cands: list[dict],
                  recent: list[dict] | None = None) -> tuple[str, str]:
    body, ver = assets.prompt_text("revise")
    fields = {}
    for tgt, f in sorted(allowed):
        fields.setdefault(tgt, []).append(f)
    media = "\n".join(f"- {k} | {'영상 %.2f초' % float(m.get('duration') or 0) if m['kind'] == 'video' else '사진'} | {m['name']}" for k, m in tl["media"].items())
    rep = {"<<KINDS>>": ", ".join(timeline.KINDS[k][0] for k in kinds), "<<TARGET>>": ", ".join(targets) or "(유형의 모든 대상)",
           "<<REQUEST>>": request.strip() or "(자연어 요청 없음 — 수정 유형에 맞춰 가장 작은 변경)", "<<TIMELINE>>": timeline.summary(tl),
           "<<FIELDS>>": json.dumps(fields, ensure_ascii=False), "<<MEDIA>>": media, "<<ACTORS>>": _actors_text(cands, recent),
           "<<POSITIONS>>": _positions_text(), "<<SFX>>": _sfx_text(), "<<SCHEMA>>": timeline.PATCH_SCHEMA_TEXT}
    for k, v in rep.items():
        body = body.replace(k, v)
    return body, ver


def captions_prompt(job: dict, t: dict, tl: dict, blog: dict, request: str) -> tuple[str, str]:
    body, ver = assets.prompt_text("captions")
    rep = {"<<STORE>>": _store_text(t, blog), "<<QA>>": t["qa"] or "(질의응답 없음)", "<<MANUSCRIPT>>": t["manuscript"],
           "<<TIMELINE>>": timeline.summary(tl), "<<REQUEST>>": request.strip() or "(추가 요청 없음)",
           "<<CURRENT>>": json.dumps({k: v for k, v in tl["captions"].items() if k != "overrides"}, ensure_ascii=False, indent=1),
           "<<RULES>>": _captions_rules(t, blog)}
    for k, v in rep.items():
        body = body.replace(k, v)
    return body, ver
