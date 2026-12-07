"""카테고리 제작 기준 로드·수정·버전 관리.

categories/<id>/ 의 파일을 수정하면 직전 내용을 categories/<id>/_versions/ 에 보관해 복구할 수 있다.
references/ 원본은 절대 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from .config import CATEGORIES, REFERENCES

EDITABLE = {"category.json", "questions.json", "prompt.txt", "example.txt"}
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


class CategoryError(ValueError):
    pass


def _dir(cid: str) -> Path:
    if not ID_RE.match(cid):
        raise CategoryError("잘못된 카테고리 ID입니다.")
    d = CATEGORIES / cid
    if not (d / "category.json").exists():
        raise CategoryError(f"카테고리를 찾을 수 없습니다: {cid}")
    return d


def list_categories() -> list[dict]:
    out = []
    for d in sorted(CATEGORIES.iterdir()):
        f = d / "category.json"
        if d.is_dir() and f.exists():
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if c.get("hidden"):  # v0.9.0 재사용 콘텐츠(작업보관함 전용 내부 카테고리) — 홈·새 작업 목록에 나오지 않음
                continue
            out.append({k: c.get(k) for k in ("id", "name", "icon", "color", "description", "order", "status", "multi_part")}
                       | ({"weekly": True} if c.get("weekly") else {}))  # v0.9.0: 09 주간 뉴스 → 홈 카드에서 주차 게이트로
    return sorted(out, key=lambda c: (c.get("order") or 99, c["id"]))


def get_category(cid: str, with_questions=True) -> dict:
    d = _dir(cid)
    c = json.loads((d / "category.json").read_text(encoding="utf-8"))
    if with_questions:
        c["questions"] = json.loads((d / "questions.json").read_text(encoding="utf-8"))
    return c


def for_job(job: dict, with_questions=True) -> dict:
    """v0.9.0: 작업 기준 카테고리 정보. 제작 기준(스펙)에 고정된 작업은 그 스펙의 질문지·검수 규칙을 쓰고,
    기존 작업은 get_category 그대로(categories/ 는 바꾸지 않는다)."""
    c = get_category(job["category_id"], with_questions)
    from .production import flow as _pflow, registry as _preg
    spec = _pflow.job_spec(job)  # 고정값을 읽지 못하면 SpecError(조용히 기존 질문지로 바꾸지 않음)
    if spec:
        c["spec"] = {"id": spec.spec_id, "label": spec.label, "version": spec.version}
        c["review"] = {**(c.get("review") or {}), **_preg.review_overrides(spec)}
        if with_questions:
            if spec.category == "reuse":  # 재사용 콘텐츠: 유형별 동적 질문(작업에 기록된 유형)
                from .production import reuse_flow
                c["questions"] = reuse_flow.questions(job)
            else:
                q = spec.questions()
                if q:
                    c["questions"] = q
    return c


def read_file(cid: str, name: str) -> str:
    if name not in EDITABLE:
        raise CategoryError("수정할 수 없는 파일입니다.")
    return (_dir(cid) / name).read_text(encoding="utf-8")


def write_file(cid: str, name: str, content: str, note: str = "") -> dict:
    if name not in EDITABLE:
        raise CategoryError("수정할 수 없는 파일입니다.")
    d = _dir(cid)
    if name.endswith(".json"):
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as e:
            raise CategoryError(f"JSON 형식 오류: {e}") from e
        if name == "category.json" and parsed.get("id") != cid:
            raise CategoryError("category.json의 id는 폴더 이름과 같아야 합니다.")
    target = d / name
    old = target.read_text(encoding="utf-8") if target.exists() else None
    if old == content:
        return {"saved": False, "message": "변경 사항이 없습니다."}
    if old is not None:
        vdir = d / "_versions"
        vdir.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        (vdir / f"{name}.{stamp}").write_text(old, encoding="utf-8")
        if note:
            (vdir / f"{name}.{stamp}.note").write_text(note, encoding="utf-8")
    target.write_text(content, encoding="utf-8")
    return {"saved": True}


def list_versions(cid: str, name: str) -> list[dict]:
    vdir = _dir(cid) / "_versions"
    if not vdir.exists():
        return []
    out = []
    for p in sorted(vdir.glob(f"{name}.*"), reverse=True):
        if p.suffix == ".note":
            continue
        stamp = p.name[len(name) + 1:]
        note_p = vdir / f"{p.name}.note"
        out.append({"stamp": stamp, "size": p.stat().st_size,
                    "note": note_p.read_text(encoding="utf-8") if note_p.exists() else ""})
    return out


def restore_version(cid: str, name: str, stamp: str) -> dict:
    if not re.match(r"^[0-9\-]+$", stamp):
        raise CategoryError("잘못된 버전입니다.")
    p = _dir(cid) / "_versions" / f"{name}.{stamp}"
    if not p.exists():
        raise CategoryError("버전을 찾을 수 없습니다.")
    return write_file(cid, name, p.read_text(encoding="utf-8"), note=f"{stamp} 버전에서 복구하기 전 상태")


def reference_files(cid: str) -> list[dict]:
    c = get_category(cid, with_questions=False)
    rdir = (CATEGORIES.parent / c["references"]["dir"]).resolve()
    if REFERENCES.resolve() not in rdir.parents or not rdir.is_dir():
        return []
    return [{"name": p.name, "size": p.stat().st_size} for p in sorted(rdir.iterdir()) if p.is_file()]


def setup_check() -> list[dict]:
    """Git으로 복제한 뒤 빠지기 쉬운 자료(references/는 Git 제외) 점검. 없으면 대체 동작을 안내한다."""
    out = []
    for c in list_categories():
        full = get_category(c["id"], with_questions=True)
        refs = full.get("references") or {}
        rdir = (CATEGORIES.parent / refs.get("dir", "_none")).resolve()
        items = []
        for key, label, fallback in (("thumbnail_example", "썸네일 예시 이미지", "제작 자료에 예시 이미지가 빠집니다"),
                                     ("thumbnail_layout", "썸네일 레이아웃 이미지", "제작 자료에 레이아웃 이미지가 빠집니다")):
            n = refs.get(key)
            if n:
                items.append({"label": label, "ok": (rdir / n).is_file(), "fallback": fallback})
        src = full["questions"].get("source_xlsx")
        if src:
            items.append({"label": "질문지 원본 Excel", "ok": (CATEGORIES.parent / src).is_file(),
                          "fallback": "Excel 내보내기는 같은 셀 위치의 새 파일로 만듭니다(원본 서식 없음)"})
        for f in ("prompt.txt", "example.txt", "questions.json"):
            items.append({"label": f, "ok": (CATEGORIES / c["id"] / f).is_file(), "fallback": "제작 자료를 만들 수 없습니다"})
        out.append({"id": c["id"], "name": c["name"], "dir": refs.get("dir", ""), "items": items,
                    "ok": all(i["ok"] for i in items)})
    return out


def reference_path(cid: str, name: str) -> Path:
    c = get_category(cid, with_questions=False)
    rdir = (CATEGORIES.parent / c["references"]["dir"]).resolve()
    p = (rdir / name).resolve()
    if p.parent != rdir or not p.exists():
        raise CategoryError("참고자료를 찾을 수 없습니다.")
    return p


def create_category(cid: str, name: str, xlsx_path: Path, prompt_text: str, example_text: str,
                    template: str | None = None) -> dict:
    """새 카테고리 등록. 사용자가 확정한 질문지 Excel·프롬프트를 받아 기존 4개와 독립된 폴더로 만든다."""
    from .excel_schema import parse_workbook

    if not ID_RE.match(cid):
        raise CategoryError("ID는 영문 소문자로 시작하는 영문·숫자·밑줄 2~41자여야 합니다.")
    d = CATEGORIES / cid
    if d.exists():
        raise CategoryError("이미 있는 카테고리 ID입니다. 기존 카테고리는 덮어쓰지 않습니다.")
    schema = parse_workbook(xlsx_path)
    d.mkdir(parents=True)
    src_dir = d / "_source"
    src_dir.mkdir()
    shutil.copyfile(xlsx_path, src_dir / "questions_template.xlsx")
    schema["source_xlsx"] = f"categories/{cid}/_source/questions_template.xlsx"
    (d / "questions.json").write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "prompt.txt").write_text(prompt_text, encoding="utf-8")
    (d / "example.txt").write_text(example_text, encoding="utf-8")
    cat = {
        "id": cid, "name": name, "order": 50, "icon": "📝", "color": "#7f8ea3",
        "description": "사용자 등록 카테고리", "status": "active", "multi_part": False,
        "references": {"dir": f"categories/{cid}/_source"},
        "title_format": "", "files": {"questions": "questions.json", "prompt": "prompt.txt", "example": "example.txt"},
        "review": {"title_bracket": True, "greeting_lines": 2, "greeting_keyword": "아래입니다", "intro_tags": 5,
                   "max_lines_after_media": 6, "pick_heading": "🎧 오늘의 아래 PICK", "oneliner_heading": "",
                   "max_line_chars": None, "require_bold": False, "bottom_tags_last": True, "media_markers": ["사진"]},
        "thumbnail": {"template": template or "none", "fields": [], "slots": [], "fonts": {}},
    }
    (d / "category.json").write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
    return cat
