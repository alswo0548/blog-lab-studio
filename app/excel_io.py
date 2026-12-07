"""질문지 답변 ↔ Excel. 원본 양식(references/)을 읽어 사본에 답변만 채워 내보낸다(원본 미수정)."""
from __future__ import annotations

from pathlib import Path

import openpyxl

from .config import ROOT

EXTRA_SUFFIX = "_추가행"


def _iter_inputs(schema: dict):
    """(시트명, 셀주소) 목록 — 질문 답변칸과 표의 입력칸"""
    for sh in schema["sheets"]:
        for b in sh["blocks"]:
            if b["type"] == "question" and b["input"] != "computed":
                yield sh["name"], b["cell"]
            elif b["type"] == "table":
                for r in b["rows"]:
                    for c in b["columns"]:
                        yield sh["name"], f"{c['col']}{r}"


def template_path(schema: dict) -> Path:
    if not schema.get("source_xlsx"):  # v0.9.0: 원본 양식이 없는 질문지(일상 자유 입력) → 같은 셀 위치로 새 파일
        raise FileNotFoundError("원본 질문지 양식이 없는 질문지입니다.")
    p = (ROOT / schema["source_xlsx"]).resolve()
    if not p.exists():
        raise FileNotFoundError(f"질문지 원본을 찾을 수 없습니다: {schema['source_xlsx']}")
    return p


def _fallback_workbook(schema: dict):
    """원본 양식(references/)이 없을 때: 같은 시트·같은 셀 위치로 새 통합문서를 만든다(가져오기 호환)."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sh in schema["sheets"]:
        ws = wb.create_sheet(sh["name"][:31])
        for b in sh["blocks"]:
            if b["type"] == "question" and b["input"] != "computed":
                col = "".join(ch for ch in b["cell"] if ch.isalpha())
                row = int("".join(ch for ch in b["cell"] if ch.isdigit()))
                if col != "A":
                    ws[f"A{row}"] = f"{b.get('no', '')}. {b.get('question', '')}"
            elif b["type"] == "table" and b["rows"]:
                hr = b["rows"][0] - 1
                for c in b["columns"]:
                    if hr >= 1:
                        ws[f"{c['col']}{hr}"] = c["label"]
    return wb


def export_answers(schema: dict, answers: dict, extra_rows: dict, out_path: Path, return_fallback: bool = False):
    fallback = False
    try:
        wb = openpyxl.load_workbook(template_path(schema))
    except FileNotFoundError:
        wb, fallback = _fallback_workbook(schema), True
    for sheet, cell in _iter_inputs(schema):
        v = answers.get(f"{sheet}!{cell}")
        if v not in (None, ""):
            ws = wb[sheet]
            num = _as_number(v) if _is_number_cell(schema, sheet, cell) else None
            ws[cell].value = num if num is not None else v
    # 양식의 기본 행 수를 넘는 표 행은 별도 시트에 기록(원본 양식의 안내문을 덮지 않기 위해)
    for table_key, rows in (extra_rows or {}).items():
        rows = [r for r in rows if any(str(v).strip() for v in r.get("values", {}).values())]
        if not rows:
            continue
        sheet, tid = table_key.split("|", 1)
        table = _find_table(schema, sheet, tid)
        if not table:
            continue
        ws = wb.create_sheet(f"{sheet}{EXTRA_SUFFIX}"[:31])
        ws.append(["순서"] + [c["label"] for c in table["columns"]])
        for i, r in enumerate(rows, start=len(table["rows"]) + 1):
            ws.append([i] + [r["values"].get(c["col"], "") for c in table["columns"]])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return (out_path, fallback) if return_fallback else out_path


def import_answers(schema: dict, xlsx_path: Path) -> tuple[dict, dict, list[str]]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    answers, extra, warnings = {}, {}, []
    names = set(wb.sheetnames)
    for sheet, cell in _iter_inputs(schema):
        if sheet not in names:
            continue
        v = wb[sheet][cell].value
        if v is None:
            continue
        s = str(v).strip()
        if isinstance(v, float) and v.is_integer():
            s = str(int(v))
        if hasattr(v, "strftime"):
            s = v.strftime("%Y-%m-%d")
        if s:
            answers[f"{sheet}!{cell}"] = s
    missing = [s["name"] for s in schema["sheets"] if s["name"] not in names]
    if missing:
        warnings.append("Excel에 없는 시트(건너뜀): " + ", ".join(missing))
    for sh in schema["sheets"]:
        xs = f"{sh['name']}{EXTRA_SUFFIX}"[:31]
        if xs not in names:
            continue
        for b in sh["blocks"]:
            if b["type"] != "table":
                continue
            ws = wb[xs]
            rows = []
            for row in ws.iter_rows(min_row=2, values_only=True):
                vals = {c["col"]: ("" if v is None else str(v)) for c, v in zip(b["columns"], row[1:])}
                if any(vals.values()):
                    rows.append({"values": vals})
            extra[f"{sh['name']}|{b['id']}"] = rows
            break
    if not answers:
        warnings.append("가져온 답변이 없습니다. 같은 카테고리의 질문지 양식인지 확인해주세요.")
    return answers, extra, warnings


def _find_table(schema, sheet, tid):
    for sh in schema["sheets"]:
        if sh["name"] == sheet:
            for b in sh["blocks"]:
                if b["type"] == "table" and b["id"] == tid:
                    return b
    return None


def _is_number_cell(schema, sheet, cell):
    for sh in schema["sheets"]:
        if sh["name"] == sheet:
            for b in sh["blocks"]:
                if b["type"] == "question" and b["cell"] == cell:
                    return b["input"] == "number"
    return False


def _as_number(v):
    try:
        f = float(str(v).replace(",", ""))
        return int(f) if f.is_integer() else f
    except ValueError:
        return None
