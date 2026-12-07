"""Excel 질문지 → 폼 스키마 변환기 (시트·섹션·질문·필수/선택·드롭다운·표).

각 입력 항목은 원본 셀 주소를 키로 가져, Excel 가져오기/내보내기에서 같은 셀을 사용한다.
"""
from __future__ import annotations

import re
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter, range_boundaries

KINDS = {"필수", "선택", "조건부", "자동"}
SECTION_RE = re.compile(r"^(\d{2}\s{1,4}\S.*|문제\s*\d+)$")
INPUT_MAP = {
    "짧은 답변": "text",
    "긴 답변": "textarea",
    "날짜": "date",
    "선택형": "select",
    "숫자(원)": "number",
    "숫자(%)": "number",
    "링크": "url",
    "별점": "select",
    "자동 계산": "computed",
    "자동 확인": "computed",
}


def sval(v):
    if v is None:
        return ""
    return str(v).strip()


def dv_map(ws):
    """셀 주소 -> 드롭다운 선택지 / 숫자 제한"""
    out = {}
    for dv in ws.data_validations.dataValidation:
        info = None
        if dv.type == "list" and dv.formula1:
            f = dv.formula1.strip('"')
            info = {"options": [o.strip() for o in f.split(",") if o.strip()]}
        elif dv.type in ("whole", "decimal"):
            info = {"numeric": dv.type}
        if not info:
            continue
        for rng in str(dv.sqref).split():
            c0, r0, c1, r1 = range_boundaries(rng)
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    out[f"{get_column_letter(c)}{r}"] = info
    return out


def row_cells(ws, r):
    return {get_column_letter(c): sval(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)}


def parse_sheet(ws):
    dvs = dv_map(ws)
    blocks = []
    header = None  # 질문 헤더의 열 매핑
    r = 1
    maxr = ws.max_row
    while r <= maxr:
        cells = row_cells(ws, r)
        filled = {k: v for k, v in cells.items() if v}
        if not filled:
            r += 1
            continue
        texts = list(filled.values())
        # 질문 헤더
        if any(v == "질문" for v in texts) and any("답변 작성란" in v for v in texts):
            header = {}
            for col, v in filled.items():
                if v == "번호":
                    header["no"] = col
                elif v in ("작성 구분", "구분"):
                    header["kind"] = col
                elif v == "입력 방식":
                    header["input"] = col
                elif v == "질문":
                    header["q"] = col
                elif "답변 작성란" in v:
                    header["a"] = col
                elif "작성 도움" in v or "작성 가이드" in v:
                    header["help"] = col
            r += 1
            continue
        # 질문 행
        if header and filled.get(header.get("kind", "B")) in KINDS and header.get("q") in filled:
            kind = filled[header["kind"]]
            acell = f"{header['a']}{r}"
            raw_input = filled.get(header.get("input", ""), "")
            itype = INPUT_MAP.get(raw_input, "textarea")
            dv = dvs.get(acell, {})
            if dv.get("options"):
                itype = "select"
            if dv.get("numeric") and itype not in ("number",):
                itype = "number"
            q = {
                "type": "question",
                "cell": acell,
                "no": filled.get(header["no"], ""),
                "kind": kind,
                "input": itype,
                "input_label": raw_input,
                "question": filled[header["q"]],
                "help": filled.get(header.get("help", ""), ""),
            }
            if dv.get("options"):
                q["options"] = dv["options"]
            if kind == "자동":
                q["input"] = "computed"
                q["formula"] = sval(ws[acell].value)
            blocks.append(q)
            r += 1
            continue
        # 표(장면표·메뉴별기록·사진보충메모)
        first = filled.get("A", "")
        is_table_header = (
            len(filled) >= 3
            and "답변 작성란" not in texts
            and (first in ("순서", "번호", "일차") or any("원본 파일명" in v for v in texts))
            and not first.isdigit()
        )
        if is_table_header:
            cols = [c for c in filled if not (c == "A" and first in ("순서", "번호"))]
            numbered = first in ("순서", "번호")
            rows = []
            rr = r + 1
            if numbered:
                while rr <= maxr:
                    rc = row_cells(ws, rr)
                    if rc.get("A", "").isdigit() and not any(rc.get(c) for c in cols):
                        rows.append(rr)
                        rr += 1
                    else:
                        break
            else:
                dv_rows = [int(re.sub(r"\D", "", k)) for k in dvs if re.sub(r"\d", "", k) in cols]
                last = max(dv_rows) if dv_rows else r + 20
                while rr <= last:
                    rc = row_cells(ws, rr)
                    if any(rc.values()):
                        break
                    rows.append(rr)
                    rr += 1
            # 바로 앞의 안내 문단 1~2개를 표 제목·설명으로 묶는다
            title, desc = "", ""
            pre = []
            while blocks and blocks[-1]["type"] == "note" and len(pre) < 2:
                pre.insert(0, blocks.pop()["text"])
            if pre:
                title = pre[0]
                desc = " ".join(pre[1:])
            columns = []
            for c in cols:
                col = {"col": c, "label": filled[c]}
                opts = next((dvs[f"{c}{x}"]["options"] for x in rows if dvs.get(f"{c}{x}", {}).get("options")), None)
                if opts:
                    col["options"] = opts
                columns.append(col)
            blocks.append({
                "type": "table",
                "id": f"T{r}",
                "title": title,
                "desc": desc,
                "header_row": r,
                "columns": columns,
                "rows": rows,
                "numbered": numbered,
            })
            r = rr
            continue
        # 섹션 / 안내 문구
        only_a = set(filled) == {"A"}
        if only_a and SECTION_RE.match(first) and header is not None:
            blocks.append({"type": "section", "title": re.sub(r"\s{2,}", "  ", first)})
        elif r <= 2 and only_a:
            blocks.append({"type": "title", "text": first})
        else:
            # 수식 셀(필수 입력 현황 등)은 앱에서 직접 계산하므로 문구만 남긴다
            txt = " · ".join(v for v in texts if not v.startswith("="))
            if txt and txt not in ("필수 입력 현황", "기록한 메뉴"):
                blocks.append({"type": "note", "text": txt})
        r += 1
    return blocks


def guide_text(ws):
    lines = []
    for r in range(1, ws.max_row + 1):
        vals = [sval(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
        vals = [v for v in vals if v and not v.startswith("=")]
        if vals:
            lines.append(" — ".join(vals))
    return lines



def parse_workbook(path: Path) -> dict:
    wb = openpyxl.load_workbook(path)
    sheets, guide = [], []
    for ws in wb.worksheets:
        if ws.title == "사용안내":
            guide = guide_text(ws)
            continue
        blocks = parse_sheet(ws)
        title = next((b["text"] for b in blocks if b["type"] == "title"), ws.title)
        m = re.match(r"^(\d+)일차$", ws.title)
        sheets.append({
            "name": ws.title,
            "title": title,
            "repeat_group": "일차" if m else None,
            "repeat_index": int(m.group(1)) if m else None,
            "blocks": [b for b in blocks if b["type"] != "title"],
        })
    return {"source_xlsx": str(path), "guide": guide, "sheets": sheets}
