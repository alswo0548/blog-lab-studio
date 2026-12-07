"""스펙 팩의 새 질문지 XLSX(specs/<카테고리>/<버전>/02_prompt/*.xlsx) → app/production/questions/<카테고리>@<버전>.json

- 기존 변환기(app/excel_schema.parse_workbook)를 그대로 쓴다 → 질문지 화면·Excel 가져오기/내보내기·제작 자료가 같은 방식으로 동작.
- 기존 카테고리(categories/<id>/questions.json)가 있으면 **기존 답변 칸(시트!셀)이 하나도 사라지지 않았는지** 검사하고,
  문구가 바뀐 칸·새 칸을 함께 기록한다(compat). 사라진 칸이 있으면 만들지 않고 멈춘다(기존 답변 호환 보호).
- categories/ 는 바꾸지 않는다(기존 작업·기존 방식은 기존 질문지 그대로).

사용: .venv\\Scripts\\python.exe tools\\build_spec_questions.py [--force]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.excel_schema import parse_workbook  # noqa: E402
from app.production import registry  # noqa: E402

OUT = ROOT / "app" / "production" / "questions"


def cell_keys(schema: dict) -> dict[str, str]:
    out = {}
    for s in schema["sheets"]:
        for b in s["blocks"]:
            if b["type"] == "question":
                out[f"{s['name']}!{b['cell']}"] = f"{b.get('no')}. {b.get('question')}"
            elif b["type"] == "table":
                for c in b["columns"]:
                    for r in b["rows"]:
                        out[f"{s['name']}!{c['col']}{r}"] = f"표 {b.get('title', '')[:20]} · {c['label']}"
    return out


KIND_RE = re.compile(r"(필수|선택|조건부)")
SHORT_RE = re.compile(r"키워드|이름|제품명|모델|브랜드|유형|어디에서|결제금액|숙박비|몇 명|언제")


def _q(cell, no, kind, question, help_, input_="textarea", **kw) -> dict:
    return {"type": "question", "cell": cell, "no": str(no), "kind": kind, "input": input_,
            "input_label": {"text": "짧은 답변", "textarea": "긴 답변", "date": "날짜", "select": "선택형"}.get(input_, "긴 답변"),
            "question": question, "help": help_ or "", **kw}


def parse_simple(path: Path) -> dict:
    """v0.1 양식(번호·구분·질문·작성/답변 안내·답변 열) → 기존 질문지 스키마와 같은 모양.

    - 구분 ‘기본 · 필수’ → 섹션 ‘기본’ + 필수. 답변 열이 여럿(제품 1·2·3)이면 열마다 섹션을 나눠 같은 셀 주소를 쓴다
      (Excel 가져오기·내보내기가 원본 양식의 같은 칸을 그대로 쓴다). 2번째 열부터는 필수도 ‘조건부’(그 제품을 쓸 때만).
    """
    wb = openpyxl.load_workbook(path)
    sheets, guide = [], []
    for ws in wb.worksheets:
        rows = [[("" if c.value is None else str(c.value).strip()) for c in r] for r in ws.iter_rows()]
        if ws.title == "사용안내":
            guide = [" — ".join(x for x in r if x) for r in rows if any(r)]
            continue
        hdr = next((i for i, r in enumerate(rows) if "질문" in r and any("답변" in x and "안내" not in x for x in r)), None)
        if hdr is None:
            continue
        h = rows[hdr]
        col = {name: h.index(name) for name in ("번호", "구분", "질문") if name in h}
        help_i = next((i for i, x in enumerate(h) if "안내" in x), None)
        ans = [i for i, x in enumerate(h) if "답변" in x and "안내" not in x]
        title = next((r[0] for r in rows[:hdr] if r and r[0]), ws.title)
        notes = [r[0] for r in rows[1:hdr] if r and r[0] and r[0] != title]
        blocks = [{"type": "note", "text": t} for t in notes]
        for k, ai in enumerate(ans):
            label = h[ai].replace(" 답변", "").strip() if len(ans) > 1 else ""
            if label:
                blocks.append({"type": "section", "title": label + ("" if k == 0 else " (여러 제품일 때만)")})
            group = None
            for ri in range(hdr + 1, len(rows)):
                r = rows[ri]
                q = r[col["질문"]] if col.get("질문") is not None and col["질문"] < len(r) else ""
                g = r[col["구분"]] if col.get("구분") is not None and col["구분"] < len(r) else ""
                m = KIND_RE.search(g)
                if not q or not m:
                    continue
                grp = g.split("·")[0].strip() if "·" in g else None
                if grp and grp != group and not label:
                    blocks.append({"type": "section", "title": grp})
                group = grp
                kind = m.group(1) if k == 0 else ("조건부" if m.group(1) == "필수" else m.group(1))
                cell = f"{get_column_letter(ai + 1)}{ri + 1}"
                blocks.append(_q(cell, r[col["번호"]] if "번호" in col else "", kind, q,
                                 r[help_i] if help_i is not None and help_i < len(r) else "",
                                 "text" if SHORT_RE.search(q) else "textarea"))
        sheets.append({"name": ws.title, "title": title, "repeat_group": None, "repeat_index": None, "blocks": blocks})
    return {"sheets": sheets, "guide": guide}


def daily_schema() -> dict:
    """07 일상: 정형 질문지 XLSX 없음(스펙 input_and_data_spec.md) — 자유 입력 화면을 같은 질문지 모양으로.
    셀 주소는 가상(원본 양식 없음 → Excel 내보내기는 같은 셀 위치로 새 파일)."""
    S = "일상기록"
    blocks = [
        {"type": "note", "text": "자유롭게 적으면 됩니다. 예시 문구는 안내일 뿐 실제 기록으로 저장하지 않습니다."},
        {"type": "note", "text": "사진은 ‘사진·영상’ 단계에서 올립니다. 대표사진·썸네일 사진은 실제 사진 중에서 고릅니다(같은 사진도 가능)."},
        _q("C3", 1, "필수", "기록 날짜는 언제인가요?", "실제 기록 날짜(YYYY-MM-DD). 파일명 날짜로 추정하지 않습니다.", "date"),
        _q("C4", 2, "필수", "오늘의 기록을 자유롭게 적어 주세요.", "있었던 일·장소·느낌·대화. 원문은 그대로 보존합니다.", "textarea"),
        _q("C5", 3, "필수", "메인 키워드는 직접 정할까요, 추천받을까요?", "직접 입력이면 다음 칸에 키워드 1개.", "select",
           options=["직접 입력", "AI 추천"]),
        _q("C6", 4, "조건부", "메인 검색 키워드는 무엇인가요?", "직접 입력을 골랐을 때만. 게시물당 1개.", "text"),
        _q("C7", 5, "선택", "대표사진으로 쓸 사진의 원본 파일명은?", "비우면 올린 사진 중에서 고르고 확인을 요청합니다.", "text"),
        _q("C8", 6, "선택", "썸네일에 쓸 사진의 원본 파일명은?", "대표사진과 같아도 됩니다.", "text"),
        _q("C9", 7, "선택", "사진·영상 설명이나 순서가 있나요?", "‘파일명: 설명’ 한 줄씩. 파일명만으로 알 수 있으면 생략.", "textarea"),
        _q("C10", 8, "선택", "공개하면 안 되는 개인정보·사람·장소가 있나요?", "얼굴·이름·주소 등 가릴 것", "textarea"),
        _q("C11", 9, "선택", "썸네일 제목·부제로 넣고 싶은 문구가 있나요?", "한 줄씩. 비우면 추천합니다.", "textarea"),
        _q("C12", 10, "선택", "오늘의 아래 PICK에 넣을 음악은 무엇인가요?", "가수 – 곡명과 이유, 추천받기 또는 직접 정하기", "text"),
    ]
    return {"source_xlsx": None, "guide": ["07 일상 — 정형 질문지 없이 자유 입력(스펙 v1.0 input_and_data_spec.md)"],
            "sheets": [{"name": S, "title": "일상 기록", "repeat_group": None, "repeat_index": None, "blocks": blocks}]}


def notes_schema(cat: str) -> dict:
    """08 공부일지·09 AI 관련정보(주간 뉴스)·10 개발기록: 정형 질문지 없음(스펙 input_and_data_spec.md 입력 계약)
    — series_id·project_id·자료(files)·free_text·main_keyword(선택). 기존 게시물(existing_posts)은 앱이 제작 자료에 자동으로 넣는다."""
    title = {"ai_study": "AI·개발 공부일지", "ai_info": "주간 AI 뉴스", "dev_log": "프로젝트 개발기록"}[cat]
    S = "기록"
    blocks = [{"type": "note", "text": "학습·개발 자료(문서·코드·캡처)는 ‘사진·영상’ 단계나 자료 폴더로 넣습니다. 자유 메모와 실제 자료의 출처는 구분해 기록됩니다."}]
    n = 0

    def q(kind, question, help_, input_="textarea", **kw):
        nonlocal n
        n += 1
        blocks.append(_q(f"C{n + 2}", n, kind, question, help_, input_, **kw))
    if cat == "ai_info":
        blocks.append({"type": "note", "text": "주간 뉴스는 토요일 09:00(한국 시간)부터 이번 주차 작업을 만들 수 있습니다. 주차·기간은 앱이 정합니다."})
        q("선택", "이번 주에 꼭 다룰 소식이나 제외할 소식이 있나요?", "링크·메모. 비우면 기간 안의 주요 소식을 찾습니다.")
        q("선택", "참고할 메모가 있나요?", "선택 메모(optional_notes)")
    else:
        q("필수" if cat == "dev_log" else "선택", "시리즈(또는 프로젝트) 이름은 무엇인가요?",
          "같은 시리즈·프로젝트의 썸네일·제목 체계를 이어 씁니다." + (" 개발기록은 필수." if cat == "dev_log" else ""), "text")
        q("필수", "이번 글의 자료는 무엇인가요?", "읽은 문서·강의·코드·커밋 등(파일명 또는 설명). 실제로 읽은 자료만.")
        q("선택", "자유 메모", "배운 점·막힌 점·해결 과정·느낀 점. 원문은 그대로 보존합니다.")
        q("선택", "다룰 주제를 직접 정할까요?", "비우면 자료에서 아직 쓰지 않은 핵심 주제를 골라 제안합니다(기존 게시물과 겹치지 않게).")
    q("선택", "메인 검색 키워드가 있나요?", "게시물당 1개. 비우면 추천합니다.", "text")
    if cat != "ai_info":  # 09 주간 뉴스 원고에는 PICK(추천곡)이 없다(스펙 example — 다른 카테고리 PICK 강제 금지)
        q("선택", "오늘의 아래 PICK에 넣을 음악은 무엇인가요?", "가수 – 곡명과 이유, 추천받기 또는 직접 정하기", "text")
    return {"source_xlsx": None, "guide": [f"{title} — 정형 질문지 없이 자유 입력(스펙 v1.0 input_and_data_spec.md)"],
            "sheets": [{"name": S, "title": title, "repeat_group": None, "repeat_index": None, "blocks": blocks}]}


VIRTUAL = {"daily": daily_schema, "ai_study": lambda: notes_schema("ai_study"), "ai_info": lambda: notes_schema("ai_info"),
           "dev_log": lambda: notes_schema("dev_log")}


def build(spec, force: bool) -> dict | None:
    xs = sorted((spec.dir / "02_prompt").glob("*.xlsx"))
    if not xs and spec.category in VIRTUAL:
        out = OUT / f"{spec.spec_id}.json"
        if out.exists() and not force:
            return {"spec": spec.spec_id, "skipped": "이미 있음"}
        schema = VIRTUAL[spec.category]()
        schema.update(spec_id=spec.spec_id, compat={"base": None, "missing": [], "changed": [], "added": []})
        OUT.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"spec": spec.spec_id, "questions": sum(b["type"] == "question" for s in schema["sheets"] for b in s["blocks"]), "virtual": True}
    if not xs:
        return None
    if len(xs) > 1:
        raise SystemExit(f"{spec.spec_id}: 질문지 XLSX 가 여러 개입니다: {[x.name for x in xs]}")
    out = OUT / f"{spec.spec_id}.json"
    if out.exists() and not force:
        return {"spec": spec.spec_id, "skipped": "이미 있음"}
    schema = parse_workbook(xs[0])
    if not any(b["type"] == "question" for s in schema["sheets"] for b in s["blocks"]):
        schema = parse_simple(xs[0])  # v0.1 양식(숙소·제품)
    schema["source_xlsx"] = xs[0].relative_to(ROOT).as_posix()
    new = cell_keys(schema)
    compat = {"base": None, "missing": [], "changed": [], "added": []}
    cur_p = ROOT / "categories" / spec.category / "questions.json"
    cat_p = cur_p.with_name("category.json")
    spec_only = cat_p.exists() and json.loads(cat_p.read_text(encoding="utf-8")).get("engine") == "spec_only"
    if cur_p.exists() and not spec_only:  # 스펙 전용 카테고리의 questions.json 은 이 파일의 사본(비교 기준 아님)
        cur = cell_keys(json.loads(cur_p.read_text(encoding="utf-8")))
        compat = {"base": f"categories/{spec.category}/questions.json",
                  "missing": sorted(k for k in cur if k not in new),
                  "changed": sorted(k for k in cur if k in new and cur[k] != new[k]),
                  "added": sorted(k for k in new if k not in cur)}
        if compat["missing"]:
            raise SystemExit(f"{spec.spec_id}: 기존 답변 칸이 사라집니다(만들지 않음): {compat['missing'][:10]}")
    schema["spec_id"] = spec.spec_id
    schema["compat"] = compat
    nq = sum(1 for s in schema["sheets"] for b in s["blocks"] if b["type"] == "question")
    if not nq:  # 기존 변환기가 읽지 못하는 양식 — 빈 질문지를 만들지 않는다
        return {"spec": spec.spec_id, "skipped": "질문을 읽지 못함(양식 확인 필요)"}
    OUT.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"spec": spec.spec_id, "questions": nq, "changed": len(compat["changed"]), "added": len(compat["added"])}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    force = "--force" in sys.argv
    for s in registry.all_specs():
        r = build(s, force)
        if r:
            print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
