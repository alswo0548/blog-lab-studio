"""v1.0.1 — AI 요청에 넣을 ‘원본 자료’ 고르기(검수 4번 항목: 첨부·원본 정보 활용).

원칙
- 필요한 부분만 짧게: 문서는 앞부분 발췌(문서당·전체 글자 수 한도), 질의응답은 답이 있는 칸만(한도), 사진·영상은 이름·메모만(파일 자체를 보내지 않음).
- 같은 문서를 반복 분석하지 않는다: 문서 글자 추출 결과는 파일 크기·수정 시각·SHA-256(첨부 기록)으로 캐시(data/cache/doc_text/).
- 읽을 수 없는 첨부는 숨기지 않고 ‘AI가 읽지 못함’과 이유를 돌려준다(화면·요청에 그대로 표시).
- 새 패키지·유료 서비스 없음: txt·md(UTF-8/CP949), docx·pptx(ZIP 안 XML 글자), xlsx(openpyxl — 이미 쓰는 패키지)만. PDF·HWP·이미지 글자(OCR)는 읽지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

from . import db
from .config import DATA

CACHE = DATA / "cache" / "doc_text"
MAX_DOC_BYTES = 20 * 1024 ** 2
READABLE = {".txt": "글", ".md": "글", ".docx": "Word", ".pptx": "PowerPoint", ".xlsx": "Excel"}
UNREADABLE = {".pdf": "PDF는 글자 추출 도구가 없어 읽지 않습니다(필요한 내용은 본문·메모에 붙여 넣어 주세요).",
              ".hwp": "한글(HWP) 문서는 읽지 않습니다(필요한 내용은 본문·메모에 붙여 넣어 주세요).",
              ".doc": "예전 Word(.doc)는 읽지 않습니다(.docx로 저장하거나 내용을 붙여 넣어 주세요).",
              ".xls": "예전 Excel(.xls)은 읽지 않습니다(.xlsx로 저장해 주세요)."}
KIND_NOTE = {"video": "영상은 AI에게 보내지 않습니다(이름·메모만 참고).", "link": "링크 주소만 전달합니다(AI가 페이지를 열지 않음)."}


def readable(a: dict) -> tuple[bool, str]:
    """첨부를 AI가 ‘내용까지’ 읽을 수 있는가 → (가능, 설명). 사진·참고 이미지는 사진으로 전달(작업마다 장수 한도)."""
    kind = a.get("kind")
    if kind in ("photo", "image_ref"):
        return True, "사진으로 전달(장수 한도 안에서)"
    if kind in KIND_NOTE:
        return False, KIND_NOTE[kind]
    ext = Path(str(a.get("path") or a.get("name") or "")).suffix.lower()
    if ext in READABLE:
        return True, f"{READABLE[ext]} 문서 — 앞부분 글자만 발췌해 전달"
    return False, UNREADABLE.get(ext, f"‘{ext or '확장자 없음'}’ 파일은 읽지 않습니다(필요한 내용은 본문·메모에 붙여 넣어 주세요).")


def _xml_text(z: zipfile.ZipFile, names: list[str]) -> str:
    """docx·pptx 안 XML에서 글자만: 문단 끝을 줄바꿈으로 바꾼 뒤 태그를 지운다."""
    import html  # noqa: PLC0415
    out = []
    for n in names:
        try:
            x = z.read(n).decode("utf-8", "ignore")
        except KeyError:
            continue
        x = re.sub(r"</w:p>|</a:p>|<w:br\s*/>|<w:tab\s*/>", "\n", x)
        out.append(html.unescape(re.sub(r"<[^>]+>", "", x)))
    return "\n".join(out)


def _extract(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in (".txt", ".md"):
        raw = p.read_bytes()[:2 * 1024 ** 2]
        for enc in ("utf-8-sig", "cp949"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "ignore")
    if ext == ".docx":
        with zipfile.ZipFile(p) as z:
            return _xml_text(z, ["word/document.xml"])
    if ext == ".pptx":
        with zipfile.ZipFile(p) as z:
            slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
            return _xml_text(z, slides[:60])
    if ext == ".xlsx":
        import openpyxl  # noqa: PLC0415
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        rows = []
        try:
            for ws in wb.worksheets[:6]:
                for r in ws.iter_rows(max_row=300, values_only=True):
                    vals = [str(v).strip() for v in r if v not in (None, "") and str(v).strip()]
                    if vals:
                        rows.append(" | ".join(vals)[:400])
        finally:
            wb.close()
        return "\n".join(rows)
    return ""


def doc_text(a: dict) -> tuple[str, str]:
    """첨부 문서의 글자(정리) → (글자, 문제 설명). 캐시: 같은 파일(크기·수정 시각·SHA-256)은 다시 추출하지 않는다."""
    ok, why = readable(a)
    if not ok or a.get("kind") in ("photo", "image_ref"):
        return "", why
    p = Path(str(a.get("path") or ""))
    if a.get("missing") or not p.is_file():
        return "", "원본 파일을 찾을 수 없습니다(연결 끊김)."
    st = p.stat()
    if st.st_size > MAX_DOC_BYTES:
        return "", f"문서가 너무 큽니다({st.st_size // 1024 ** 2}MB > 20MB) — 필요한 부분만 붙여 넣어 주세요."
    key = hashlib.sha256(f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}|{a.get('sha256', '')}".encode()).hexdigest()[:32]
    cf = CACHE / f"{key}.txt"
    if cf.is_file():
        return cf.read_text(encoding="utf-8"), ""
    try:
        txt = _extract(p)
    except Exception as e:  # noqa: BLE001 — 손상·암호 문서 등
        return "", f"문서를 읽지 못했습니다({e.__class__.__name__})."
    txt = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", txt)).strip()
    CACHE.mkdir(parents=True, exist_ok=True)
    cf.write_text(txt, encoding="utf-8")
    return txt, ("" if txt else "문서에서 글자를 찾지 못했습니다(그림만 있는 문서일 수 있음).")


def attachments_ctx(m: dict | None, budget: int = 6000, per_doc: int = 2500) -> dict:
    """소재 첨부 → AI 요청용 {documents: [{name, note, text, truncated}], links, unreadable: [{name, reason}]}.
    문서는 첨부 순서대로 글자 한도 안에서만(앞부분 발췌). 사진은 각 기능의 사진 전달 방식(장수 한도)을 그대로 쓴다."""
    docs, links, bad = [], [], []
    left = budget
    for a in (m or {}).get("attachments") or []:
        kind = a.get("kind")
        if kind == "link":
            links.append({"url": a.get("url"), "note": a.get("note", "")})
            continue
        if kind in ("photo", "image_ref"):
            if a.get("missing"):
                bad.append({"name": a.get("name"), "reason": "원본 사진을 찾을 수 없습니다(연결 끊김)."})
            continue
        if kind == "video":
            bad.append({"name": a.get("name"), "reason": KIND_NOTE["video"]})
            continue
        txt, why = doc_text(a)
        if not txt:
            bad.append({"name": a.get("name"), "reason": why})
            continue
        if left <= 200:
            bad.append({"name": a.get("name"), "reason": "문서 글자 한도를 넘어 이번 요청에는 넣지 않았습니다(앞 문서 우선)."})
            continue
        cut = min(per_doc, left)
        docs.append({"name": a.get("name"), "note": a.get("note", ""), "text": txt[:cut], "truncated": len(txt) > cut, "chars": len(txt)})
        left -= min(len(txt), cut)
    return {"documents": docs, "links": links[:10], "unreadable": bad}


def qa_excerpt(job_id: int | None, budget: int = 2500) -> str:
    """원본 작업의 질의응답(답이 있는 칸만) 앞부분 — 원고에 없는 실제 경험·메모를 AI가 참고하게. 없으면 빈 문자열."""
    if not job_id:
        return ""
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        return ""
    try:
        from . import categories as cats  # noqa: PLC0415
        from .package import _answers_md  # noqa: PLC0415
        qa, _blanks = _answers_md(cats.for_job(j), j)
    except Exception:  # noqa: BLE001
        ans = db.jload(j.get("answers") or "{}")
        qa = "\n".join(f"- {k}: {v}" for k, v in ans.items() if str(v).strip())
    return (qa or "")[:budget]


def job_media(job_id: int | None, limit: int = 40) -> list[dict]:
    """원본 작업의 사진·영상 목록(이름·종류·편·썸네일 후보 표시만 — 파일·경로는 보내지 않음)."""
    if not job_id:
        return []
    from . import media_use  # noqa: PLC0415
    rows = db.q("SELECT original_name, kind, part, thumb_candidate, size FROM media WHERE job_id=? AND excluded=0 AND kind IN ('image','video')"
                " ORDER BY sort, id", (job_id,))
    # v1.0.2(FIX-02): 파생 추천·인스타툰은 쇼츠 제작이 아님 — 사용 금지·쇼츠 전용·용도 확인 전 자료는 목록에 넣지 않는다
    rows = media_use.filter_rows(job_id, rows, "other")[:limit]
    return [{"name": r["original_name"], "kind": r["kind"], "part": r["part"], "thumb_candidate": bool(r["thumb_candidate"])} for r in rows]


def source_media_attachments(job_id: int, limit: int = 12) -> list[dict]:
    """‘원본 글 사진 불러오기’: 원본 작업의 실제 사진 경로(찾은 것만)를 첨부 형식으로 — 복사하지 않고 경로만, 썸네일 후보 먼저."""
    from .shortform import collect  # noqa: PLC0415
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        return []
    inv = collect.inventory(j, probe=False, purpose="other")  # v1.0.2(FIX-02): 블로그 기준 차단 자료 제외
    items = [i for i in inv["items"] if i["kind"] == "image"]
    items.sort(key=lambda i: (not i.get("thumb_candidate"), "썸네일" not in i["name"], i["name"]))
    return [{"path": i["path"], "kind": "photo", "note": "원본 글 사진"} for i in items[:limit]]
