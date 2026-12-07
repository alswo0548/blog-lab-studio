"""프로그램 내부 수정 요청(v0.6.0): 대상 선택 → 요청·참고 파일 → Codex(또는 ChatGPT Work) 실행 →
수정 전/후 비교 → 항목별 승인·취소 → 승인한 항목만 반영 → 이전 버전 복원.

- 대상: 원고 전체(편별), 특정 문단, 썸네일(편별), 생성 이미지(결과 이미지). 여러 개를 함께 고를 수 있다.
- 결과는 바로 반영하지 않는다. 회차 결과 폴더에서 정해진 이름의 파일만 읽어 ‘수정 후보’로 보관하고(최종 결과 폴더 안
  `_수정후보/<회차>`), 사용자가 승인한 항목만 새 버전으로 저장한다. 고르지 않은 원고·이미지·회차는 바꾸지 않는다.
- 원고·문단은 새 원고 버전으로, 썸네일은 새 썸네일 기록으로 저장(이전 버전 보존). 결과 이미지는 새 파일로 저장하고
  이전 파일 위치를 기록해 두어 되돌릴 수 있다. 어떤 경우에도 이전 파일을 지우지 않는다.
- 결과 파일이 없거나(이미지 생성 미지원·실패 포함) 형식이 틀리면 그 항목은 ‘결과 없음/형식 오류’로 표시하고 성공으로 치지 않는다.
- 문단 수정은 결과로 받은 문단만 원래 문단 자리에 넣는다(나머지 원고는 글자 하나도 바꾸지 않음).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import shutil
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import db, package
from .config import load_settings, results_root

MAX_REFS = 10
REF_MAX = 20 * 1024**2
REF_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".txt", ".md", ".pdf", ".csv", ".xlsx"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
TYPE_LABEL = {"manuscript": "원고", "paragraph": "문단", "thumbnail": "썸네일", "image": "이미지"}


class ReviseError(ValueError):
    pass


# v0.6.1: 반영·되돌리기·취소·결과 확인은 한 번에 하나만(같은 후보를 두 번 반영하거나 반영 중 되돌리는 충돌 방지)
_op_lock = threading.Lock()


@contextmanager
def _one_at_a_time(what: str):
    if not _op_lock.acquire(blocking=False):
        raise ReviseError(f"다른 수정 반영·되돌리기가 진행 중입니다. 끝난 뒤 다시 {what}하세요.")
    try:
        yield
    finally:
        _op_lock.release()


def _file_hash(p: str | Path | None) -> str | None:
    """기준 파일 확인용 SHA-256(파일이 없으면 None)"""
    if not p:
        return None
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


# ───────────────────────── 대상 목록
def _latest_drafts(job_id: int) -> dict[int, dict]:
    rows = db.q("SELECT d.* FROM drafts d JOIN (SELECT part, MAX(version) v FROM drafts WHERE job_id=? GROUP BY part) x"
                " ON d.part=x.part AND d.version=x.v WHERE d.job_id=? ORDER BY d.part", (job_id, job_id))
    return {r["part"]: r for r in rows}


def _latest_thumbs(job_id: int) -> dict[int, dict]:
    out = {}
    for t in db.q("SELECT * FROM thumbnails WHERE job_id=? ORDER BY id", (job_id,)):
        out[t["part"]] = t
    return out


def paragraphs(manuscript: str) -> list[dict]:
    """빈 줄로 나뉜 글 덩어리(사진 자리 표시·코너 제목 한 줄은 제외). 번호는 원고 안 순서(1부터)."""
    out = []
    k = 0
    for blk in re.split(r"\n[ \t]*\n", manuscript or ""):
        t = blk.strip("\n")
        if not t.strip():
            continue
        k += 1
        lines = [l for l in t.split("\n") if l.strip()]
        if all(package.MEDIA_REF_RE.match(l) or re.match(r"^\s*\[(썸네일|네이버 지도)", l) for l in lines):
            continue
        if len(lines) == 1 and re.match(r"^\s*#{1,6}\s", lines[0]) and len(t) < 60:
            continue
        out.append({"idx": k, "text": t, "preview": re.sub(r"\s+", " ", t)[:90]})
    return out


def catalog(job_id: int) -> dict:
    drafts = _latest_drafts(job_id)
    thumbs = _latest_thumbs(job_id)
    imgs = db.q("SELECT * FROM result_files WHERE job_id=? AND kind IN ('image','gif') ORDER BY part, id", (job_id,))
    return {
        "manuscripts": [{"part": p, "version": d["version"], "chars": len(d["manuscript"]),
                         "title": next((l.strip() for l in d["manuscript"].split("\n") if l.strip()), "")[:80]} for p, d in drafts.items()],
        "paragraphs": {p: paragraphs(d["manuscript"]) for p, d in drafts.items()},
        "thumbnails": [{"part": p, "id": t["id"], "exists": Path(t["file"]).is_file()} for p, t in sorted(thumbs.items())],
        "images": [{"id": r["id"], "part": r["part"], "name": r["name"], "kind": r["kind"], "exists": Path(r["path"]).is_file()} for r in imgs],
    }


def _norm_targets(job_id: int, targets: list[dict]) -> list[dict]:
    drafts = _latest_drafts(job_id)
    thumbs = _latest_thumbs(job_id)
    items: list[dict] = []
    seen = set()

    def add(it):
        if it["id"] not in seen:
            seen.add(it["id"])
            items.append(it)

    for t in targets or []:
        typ = t.get("type")
        if typ == "manuscript":
            parts = sorted(drafts) if t.get("part") in (None, "all") else [int(t["part"])]
            for p in parts:
                if p not in drafts:
                    raise ReviseError(f"{p}편 원고가 없습니다.")
                add({"id": f"m{p}", "type": "manuscript", "part": p, "label": f"{p}편 원고 전체", "base_version": drafts[p]["version"]})
        elif typ == "paragraph":
            p, k = int(t.get("part") or 1), int(t.get("idx") or 0)
            if p not in drafts:
                raise ReviseError(f"{p}편 원고가 없습니다.")
            para = next((x for x in paragraphs(drafts[p]["manuscript"]) if x["idx"] == k), None)
            if not para:
                raise ReviseError(f"{p}편 {k}번째 문단을 찾을 수 없습니다(원고가 바뀌었을 수 있음 — 목록을 새로 불러오세요).")
            add({"id": f"p{p}-{k}", "type": "paragraph", "part": p, "idx": k, "label": f"{p}편 {k}번째 문단",
                 "base_version": drafts[p]["version"], "base_text": para["text"]})
        elif typ == "thumbnail":
            parts = sorted(set(drafts) | set(thumbs)) if t.get("part") in (None, "all") else [int(t["part"])]
            for p in parts:
                th = thumbs.get(p)
                bf = th["file"] if th and Path(th["file"]).is_file() else None
                add({"id": f"t{p}", "type": "thumbnail", "part": p, "label": f"{p}편 썸네일" + ("" if th else " (새로 제작)"),
                     "base_ref": th["id"] if th else None, "base_file": bf, "base_hash": _file_hash(bf)})
        elif typ == "image":
            rid = int(t.get("id") or 0)
            r = db.q1("SELECT * FROM result_files WHERE id=? AND job_id=?", (rid, job_id))
            if not r or not Path(r["path"]).is_file():
                raise ReviseError("수정할 이미지 파일을 찾을 수 없습니다.")
            if Path(r["path"]).suffix.lower() not in IMG_EXT:
                raise ReviseError(f"{r['name']}: GIF·영상은 이 기능으로 수정할 수 없습니다(GIF·영상 변환 화면을 쓰세요).")
            add({"id": f"i{rid}", "type": "image", "part": r["part"], "label": f"{r['part']}편 이미지 {r['name']}", "base_ref": rid,
                 "base_file": r["path"], "base_hash": _file_hash(r["path"]), "name": r["name"]})
        else:
            raise ReviseError("알 수 없는 수정 대상입니다.")
    if not items:
        raise ReviseError("수정할 대상을 하나 이상 고르세요.")
    full = {i["part"] for i in items if i["type"] == "manuscript"}
    if any(i["type"] == "paragraph" and i["part"] in full for i in items):
        raise ReviseError("같은 편의 ‘원고 전체’와 ‘문단’을 함께 고를 수 없습니다. 원고 전체만 고르거나 문단만 고르세요.")
    return items


# ───────────────────────── 회차 만들기
def _safe(name: str) -> str:
    from .media import safe_name
    return safe_name(name)


def create(job: dict, targets: list[dict], request: str, refs: list[tuple[str, bytes]] | None = None, mode: str = "codex") -> dict:
    request = (request or "").strip()
    if not request:
        raise ReviseError("수정 요청 내용을 적어주세요.")
    if mode not in ("codex", "work"):
        raise ReviseError("수정 요청은 Codex 자동 제작 또는 ChatGPT Work로 실행합니다.")
    refs = refs or []
    if len(refs) > MAX_REFS:
        raise ReviseError(f"참고 파일은 {MAX_REFS}개까지 첨부할 수 있습니다.")
    for name, data in refs:
        if Path(name).suffix.lower() not in REF_EXT:
            raise ReviseError(f"{name}: 첨부할 수 없는 형식입니다(이미지·텍스트·PDF·CSV·Excel).")
        if len(data) > REF_MAX:
            raise ReviseError(f"{name}: 파일이 너무 큽니다(20MB 이하).")
    items = _norm_targets(job["id"], targets)
    drafts = _latest_drafts(job["id"])
    run = package._new_run(job["id"])
    b = package._base_materials(job, run, copy=(mode == "codex"))
    rd = b["run_dir"]
    R = package.prefix(mode, run)
    (rd / "자료" / "05_결과형식.md").write_text(package._rules(b, mode, run), encoding="utf-8")
    req = rd / "수정자료"
    req.mkdir(parents=True, exist_ok=True)
    cur_lines, out_lines, ms_parts = [], [], []
    for it in items:
        p = it["part"]
        if it["type"] in ("manuscript", "paragraph"):
            f = req / f"현재원고_{p}편.md"
            if not f.exists():
                f.write_text(drafts[p]["manuscript"], encoding="utf-8")
                cur_lines.append(f"- {p}편 현재 원고: `{R}수정자료/{f.name}`")
        if it["type"] == "manuscript":
            ms_parts.append(p)
            it["out"] = package.RESULT_FILE
        elif it["type"] == "paragraph":
            (req / f"고칠문단_{p}편_{it['idx']}.txt").write_text(it["base_text"], encoding="utf-8")
            it["out"] = f"문단_{p}편_{it['idx']}.txt"
            cur_lines.append(f"- {it['label']}: `{R}수정자료/고칠문단_{p}편_{it['idx']}.txt`")
            out_lines.append(f"- {it['label']}: 고친 문단만 `{R}결과/{it['out']}` 에 저장(앞뒤 문단·제목·표식 없이 그 문단 글만).")
        elif it["type"] == "thumbnail":
            it["out"] = f"썸네일_{p}편.png"
            if it.get("base_file"):
                tf = req / f"현재썸네일_{p}편{Path(it['base_file']).suffix.lower()}"
                shutil.copyfile(it["base_file"], tf)
                cur_lines.append(f"- {p}편 현재 썸네일: `{R}수정자료/{tf.name}`")
            out_lines.append(f"- {it['label']}: `{R}결과/{it['out']}` 로 저장(내장 이미지 생성으로만. 만들 수 없으면 파일을 만들지 말고 보고).")
        elif it["type"] == "image":
            ext = Path(it["base_file"]).suffix.lower()
            cf = req / f"현재이미지_{it['base_ref']}{ext}"
            shutil.copyfile(it["base_file"], cf)
            it["out"] = f"수정이미지_{it['base_ref']}.png"
            cur_lines.append(f"- {it['label']}: `{R}수정자료/{cf.name}`")
            out_lines.append(f"- {it['label']}: 같은 비율로 고친 이미지를 `{R}결과/{it['out']}` 로 저장(내장 이미지 생성·편집으로만. 할 수 없으면 파일을 만들지 말고 보고).")
        it["state"] = "pending"
    if ms_parts:
        out_lines.insert(0, f"- 원고 전체 수정({', '.join(f'{p}편' for p in ms_parts)}): `{R}결과/{package.RESULT_FILE}` 에 05 형식으로 저장 — 첫 줄 `<<<RUN {run}>>>`, "
                            f"{', '.join(f'<<<POST {p}>>>' for p in ms_parts)} 블록만. 다른 편은 쓰지 않습니다.")
    ref_names = []
    for name, data in refs:
        dst = package.run_dir(job["id"], run) / "수정자료" / f"참고_{_safe(Path(name).name).removeprefix('참고_')}"
        i = 2
        while dst.exists():
            dst = dst.with_name(f"참고_{i}_{_safe(Path(name).name).removeprefix('참고_')}")
            i += 1
        dst.write_bytes(data)
        ref_names.append(dst.name)
    task = f"""# BLOG LAB STUDIO 수정 요청 — 작업 #{job['id']} · 대상 {len(items)}개 · 회차 {run}

`{R}자료/` 의 기준(01~06)과 `{R}사진/` 을 그대로 따르면서, 아래 대상만 요청대로 고쳐주세요.
대상이 아닌 원고·문단·썸네일·이미지는 만들거나 바꾸지 않습니다. 요청 범위 밖의 문장·구조·사진 배치·디자인은 그대로 둡니다.
답변·사진에 없는 내용을 새로 만들지 않습니다.

## 수정 대상
{chr(10).join(f'- {it["label"]}' for it in items)}

## 현재 결과물
{chr(10).join(cur_lines) or '- (없음)'}

## 수정 요청
{request}

## 참고 파일
{chr(10).join(f'- `{R}수정자료/{n}`' for n in ref_names) or '- 없음'}

## 저장 (이 이름 그대로 — 다른 파일은 만들지 않음)
{chr(10).join(out_lines)}
- 썸네일·이미지는 내장 이미지 생성 기능으로만 만듭니다. Python·SVG·HTML 등 코드로 그리지 않습니다.
- 할 수 없었던 대상은 결과 파일을 만들지 말고 `{R}결과/수정메모.txt` 에 이유를 적습니다.
- 썸네일 글꼴·스타일은 확정 예시(`{R}자료/썸네일_예시.png`)와 비교해 {package.THUMB_STYLE_KEEP}을(를) 맞춥니다. 원본 글꼴 파일은 없으므로 동일 글꼴이라고 표시하지 않습니다.
"""
    (rd / package.START_FILE).write_text(task, encoding="utf-8")
    combined = task.replace(f"`{R}수정자료/", "(첨부) `")
    (rd / "자료" / "외부AI_전체프롬프트.txt").write_text(combined, encoding="utf-8")
    with db.tx() as c:
        rid = c.execute("INSERT INTO revisions(job_id, run, mode, state, request, targets, refs, base, items, message, created_at, updated_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (job["id"], run, mode, "waiting", request[:4000], json.dumps(targets, ensure_ascii=False)[:4000],
                         json.dumps(ref_names, ensure_ascii=False), json.dumps({p: d["version"] for p, d in drafts.items()}),
                         json.dumps(items, ensure_ascii=False), "", db.now(), db.now())).lastrowid
    package._set_state(job["id"], {"mode": mode, "run": run, "kind": "revise", "revision_id": rid, "targets": len(items),
                                   "built_at": datetime.now().timestamp(), "state": "waiting"})
    return get(rid) | {"instruction": package.instruction(mode, run, "revise"), "run_dir": str(rd)}


def codex_prompt_extra() -> str:
    return ("\n\n이번 회차는 프로그램 내부 수정 요청입니다. START_작업지시.md의 ‘수정 대상’만 고치고, ‘저장’에 적힌 파일 이름으로만 결과/에 저장하세요. "
            "현재 결과물은 수정자료/ 에 있습니다. 대상이 아닌 원고·썸네일·이미지는 만들지 마세요.")


# ───────────────────────── 조회
def _row(rid: int) -> dict:
    r = db.q1("SELECT * FROM revisions WHERE id=?", (rid,))
    if not r:
        raise ReviseError("수정 요청을 찾을 수 없습니다.")
    return r


def get(rid: int) -> dict:
    r = _row(rid)
    r["items"] = json.loads(r["items"] or "[]")
    r["refs"] = json.loads(r["refs"] or "[]")
    for it in r["items"]:
        it["type_label"] = TYPE_LABEL.get(it["type"], it["type"])
    if r["mode"] == "work":  # 화면이 다시 열려도 Work에 붙여 넣을 지시문을 보여 줄 수 있게
        r["instruction"] = package.instruction("work", r["run"], "revise")
    return r


def list_for(job_id: int) -> list[dict]:
    return [get(r["id"]) for r in db.q("SELECT id FROM revisions WHERE job_id=? ORDER BY id DESC LIMIT 30", (job_id,))]


def _save(rid: int, items: list[dict], state: str | None = None, message: str | None = None) -> None:
    with db.tx() as c:
        sets, args = ["items=?", "updated_at=?"], [json.dumps(items, ensure_ascii=False), db.now()]
        if state:
            sets.append("state=?")
            args.append(state)
        if message is not None:
            sets.append("message=?")
            args.append(message[:1500])
        c.execute(f"UPDATE revisions SET {', '.join(sets)} WHERE id=?", (*args, rid))


def set_state(rid: int, state: str, message: str = "") -> None:
    with db.tx() as c:
        c.execute("UPDATE revisions SET state=?, message=?, updated_at=? WHERE id=?", (state, message[:1500], db.now(), rid))


# ───────────────────────── 결과 확인 → 수정 후보
def _stage_dir(job: dict, run: str) -> Path:
    d = results_root() / job["uid"] / "_수정후보" / run
    d.mkdir(parents=True, exist_ok=True)
    return d


def _valid_image(p: Path) -> bool:
    from .codex_flow import _valid_image as v
    return v(p)


def _diff(a: str, b: str) -> dict:
    al, bl = a.split("\n"), b.split("\n")
    sm = difflib.SequenceMatcher(None, al, bl, autojunk=False)
    rows, add, rem = [], 0, 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            seg = al[i1:i2]
            if len(seg) > 6:
                rows += [{"t": "eq", "s": x} for x in seg[:2]] + [{"t": "skip", "s": f"… 같은 줄 {len(seg) - 4}줄 …"}] + [{"t": "eq", "s": x} for x in seg[-2:]]
            else:
                rows += [{"t": "eq", "s": x} for x in seg]
        else:
            rows += [{"t": "del", "s": x} for x in al[i1:i2]] + [{"t": "add", "s": x} for x in bl[j1:j2]]
            rem += i2 - i1
            add += j2 - j1
    return {"rows": rows[:1500], "added": add, "removed": rem, "same": a == b}


def collect(job_id: int, rid: int | None = None) -> dict:
    with _one_at_a_time("결과 확인"):
        return _collect(job_id, rid)


def _collect(job_id: int, rid: int | None = None) -> dict:
    """회차 결과 폴더에서 대상별 정해진 이름의 파일만 읽어 수정 후보로 보관. 아무것도 반영하지 않는다."""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise ReviseError("작업을 찾을 수 없습니다.")
    if rid is None:
        gs = db.jload(job["gen_state"])
        rid = gs.get("revision_id")
        if not rid:
            raise ReviseError("확인할 수정 요청이 없습니다.")
    r = get(rid)
    if r["job_id"] != job_id:
        raise ReviseError("이 작업의 수정 요청이 아닙니다.")
    if r["state"] in ("done", "cancelled"):
        raise ReviseError("이미 끝났거나 취소한 수정 요청입니다.")
    rd = package.run_dir(job_id, r["run"])
    res = rd / "결과"
    stage = _stage_dir(job, r["run"])
    drafts = _latest_drafts(job_id)
    posts, ms_err = None, ""
    rf = res / package.RESULT_FILE
    if any(it["type"] == "manuscript" for it in r["items"]):
        if rf.is_file():
            text = rf.read_text(encoding="utf-8", errors="replace")
            if package.parse_run(text) != r["run"]:
                ms_err = f"result.md 첫 줄의 회차 표식이 이번 회차({r['run']})와 다릅니다."
            else:
                posts = {p["part"]: p for p in package.parse_result(text) if p.get("part")}
        else:
            ms_err = "result.md가 없습니다."
    memo = ""
    if (res / "수정메모.txt").is_file():
        memo = (res / "수정메모.txt").read_text(encoding="utf-8", errors="replace")[:2000]
    ready = 0
    for it in r["items"]:
        if it["state"] in ("applied", "rejected", "restored"):
            continue
        it.pop("message", None)
        p = it["part"]
        if it["type"] == "manuscript":
            post = (posts or {}).get(p)
            if not post:
                it.update(state="missing", message=ms_err or f"result.md에 {p}편 블록이 없습니다.")
                continue
            chk = package.check_posts([post], None, target_parts=[p])
            if chk["fatal"]:
                it.update(state="invalid", message="; ".join(chk["issues"]))
                continue
            base = drafts[p]["manuscript"] if p in drafts else ""
            it.update(state="ready", cand_text=post["manuscript"], cand_memo=post.get("memo") or "", cand_thumb=post.get("thumb") or {},
                      diff=_diff(base, post["manuscript"]), message="; ".join(chk["issues"]))
            if it["diff"]["same"]:
                it.update(state="invalid", message="수정 전과 같습니다(바뀐 내용 없음).")
        elif it["type"] == "paragraph":
            f = res / it["out"]
            if not f.is_file():
                it.update(state="missing", message=f"{it['out']} 파일이 없습니다.")
                continue
            new = f.read_text(encoding="utf-8", errors="replace").strip("\n").strip("﻿")
            if not new.strip() or "<<<" in new or len(new) > len(it["base_text"]) * 5 + 2000:
                it.update(state="invalid", message="문단 결과 형식이 맞지 않습니다(비어 있음·표식 포함·지나치게 김).")
                continue
            it.update(state="ready", cand_text=new, diff=_diff(it["base_text"], new))
            if it["diff"]["same"]:
                it.update(state="invalid", message="수정 전과 같습니다(바뀐 내용 없음).")
        else:
            cands = [res / it["out"]] + [res / (Path(it["out"]).stem + e) for e in (".jpg", ".jpeg", ".webp")]
            f = next((x for x in cands if x.is_file()), None)
            if not f:
                it.update(state="missing", message="결과 이미지가 없습니다(이미지 생성 미지원·실패 가능 — 수정메모를 확인하세요).")
                continue
            if not _valid_image(f):
                it.update(state="invalid", message="결과 이미지를 열 수 없습니다.")
                continue
            dst = stage / f"{it['id']}{f.suffix.lower()}"
            shutil.copyfile(f, dst)
            it.update(state="ready", cand_file=str(dst))
        if it["state"] == "ready":
            ready += 1
    state = "review" if ready else "failed"
    msg = (f"수정 후보 {ready}개 — 비교한 뒤 승인한 항목만 반영됩니다." if ready else "확인할 수 있는 수정 결과가 없습니다.")
    miss = [it["label"] for it in r["items"] if it["state"] in ("missing", "invalid")]
    if miss:
        msg += " 결과 없음·형식 오류: " + ", ".join(miss[:8])
    if memo:
        msg += f" (수정메모: {memo[:300]})"
    _save(rid, r["items"], state, msg)
    return get(rid) | {"memo": memo}


def finish_codex(job_id: int, run: str, rec: dict) -> dict:
    """Codex 실행이 끝난 뒤(codex_flow에서 보호 검사를 통과한 경우만) 결과를 수정 후보로 모은다."""
    gs = db.jload((db.q1("SELECT gen_state FROM jobs WHERE id=?", (job_id,)) or {}).get("gen_state"))
    rid = gs.get("revision_id") if gs.get("run") == run else None
    if not rid:
        row = db.q1("SELECT id FROM revisions WHERE job_id=? AND run=?", (job_id, run))
        rid = row["id"] if row else None
    if not rid:
        rec.update(state="failed", message="수정 요청 기록을 찾을 수 없습니다.")
        return {}
    if rec["state"] in ("failed", "cancelled"):
        set_state(rid, "failed" if rec["state"] == "failed" else "cancelled", rec.get("message") or "")
        return {}
    try:
        with _one_at_a_time("결과 확인"):
            r = _collect(job_id, rid)
    except ReviseError as e:
        rec.update(state="failed", message=str(e))
        set_state(rid, "failed", str(e))
        return {}
    ready = [it for it in r["items"] if it["state"] == "ready"]
    missing = [it["label"] for it in r["items"] if it["state"] in ("missing", "invalid")]
    if not ready:
        rec.update(state="failed", message="수정 결과를 확인할 수 없습니다: " + ", ".join(missing[:8]))
    elif missing:
        rec.update(state="partial", message=f"수정 후보 {len(ready)}개를 만들었습니다(아직 반영 전). 결과 없음·형식 오류: " + ", ".join(missing[:8]))
    else:
        rec.update(state="review", message=f"수정 후보 {len(ready)}개를 만들었습니다. 결과 화면에서 비교하고 승인한 항목만 반영하세요(아직 반영 전).")
    return {"ready": len(ready), "missing": missing}


# ───────────────────────── 승인·취소·복원
def _insert_draft(c, job_id: int, part: int, text: str, memo: str, thumb: dict, source: str) -> int:
    v = c.execute("SELECT COALESCE(MAX(version),0)+1 FROM drafts WHERE job_id=? AND part=?", (job_id, part)).fetchone()[0]
    c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, thumb_text, created_at) VALUES(?,?,?,?,?,?,?,?)",
              (job_id, part, v, source, text, memo, db.jdump(thumb or {}), db.now()))
    return v


def approve(job_id: int, rid: int, approve_ids: list[str], reject_ids: list[str] | None = None) -> dict:
    with _one_at_a_time("반영"):
        return _approve(job_id, rid, approve_ids, reject_ids)


def _approve(job_id: int, rid: int, approve_ids: list[str], reject_ids: list[str] | None = None) -> dict:
    from .main import _save_thumbnail, _touch, _unique_file
    from . import media, music
    r = get(rid)
    if r["job_id"] != job_id:
        raise ReviseError("이 작업의 수정 요청이 아닙니다.")
    if r["state"] not in ("review", "partial"):
        raise ReviseError("승인할 수정 후보가 없습니다.")
    reject_ids = set(reject_ids or [])
    image_changed = False
    want = set(approve_ids or [])
    by = {it["id"]: it for it in r["items"]}
    bad = [i for i in want | reject_ids if i not in by]
    if bad:
        raise ReviseError("알 수 없는 항목입니다: " + ", ".join(bad))
    out = {"applied": [], "rejected": [], "conflict": []}
    drafts = _latest_drafts(job_id)
    # 같은 편 문단은 한 번에 새 버전 하나로
    by_part_para: dict[int, list] = {}
    with db.tx() as c:
        for iid in want:
            it = by[iid]
            if it["state"] != "ready":
                out["conflict"].append(f"{it['label']}: 승인할 수 있는 상태가 아닙니다")
                continue
            p = it["part"]
            if it["type"] == "manuscript":
                cur = drafts.get(p)
                if not cur or cur["version"] != it["base_version"]:
                    it["message"] = "수정 요청 뒤에 원고가 바뀌어 반영하지 않았습니다(새로 요청하세요)."
                    out["conflict"].append(f"{it['label']}: 원고가 그 사이 바뀜")
                    continue
                thumb = it.get("cand_thumb") or db.jload(cur["thumb_text"])
                nv = _insert_draft(c, job_id, p, it["cand_text"], it.get("cand_memo") or cur["memo"], thumb, "codex-revise")
                it.update(state="applied", applied={"version": nv, "prev_version": cur["version"], "at": db.now()})
                drafts[p] = {**cur, "version": nv, "manuscript": it["cand_text"]}
                out["applied"].append(it["label"])
            elif it["type"] == "paragraph":
                by_part_para.setdefault(p, []).append(it)
        for p, its in by_part_para.items():
            cur = drafts.get(p)
            text = cur["manuscript"] if cur else ""
            done = []
            for it in sorted(its, key=lambda x: x["idx"]):
                if text.count(it["base_text"]) != 1:
                    it["message"] = "원래 문단을 현재 원고에서 정확히 한 곳으로 찾지 못해 반영하지 않았습니다."
                    out["conflict"].append(f"{it['label']}: 원래 문단을 찾지 못함")
                    continue
                text = text.replace(it["base_text"], it["cand_text"], 1)
                done.append(it)
            if done:
                nv = _insert_draft(c, job_id, p, text, cur["memo"], db.jload(cur["thumb_text"]), "codex-revise")
                for it in done:
                    it.update(state="applied", applied={"version": nv, "prev_version": cur["version"], "at": db.now()})
                    out["applied"].append(it["label"])
                drafts[p] = {**cur, "version": nv, "manuscript": text}
    for iid in want:
        it = by[iid]
        if it["state"] != "ready" or it["type"] not in ("thumbnail", "image"):
            continue
        src = Path(it.get("cand_file") or "")
        if not src.is_file() or not _valid_image(src):
            it["message"] = "수정 후보 이미지를 찾을 수 없습니다."
            out["conflict"].append(f"{it['label']}: 후보 파일 없음")
            continue
        stale = _stale_image_base(job_id, it)
        if stale:  # v0.6.1: 요청 뒤에 썸네일·이미지가 바뀌었으면 오래된 후보로 최신 결과물을 덮지 않는다
            it["message"] = stale
            out["conflict"].append(f"{it['label']}: {stale}")
            continue
        if it["type"] == "thumbnail":
            prev = _latest_thumbs(job_id).get(it["part"])
            t = _save_thumbnail(job_id, it["part"], src.read_bytes(), src.suffix.lower(), "codex-revise",
                                prev["params"] if prev else "{}", (prev or {}).get("name") or "")
            it.update(state="applied", applied={"thumb_id": t["id"], "prev_thumb_id": prev["id"] if prev else None,
                                                "hash": _file_hash(t.get("file")), "at": db.now()})
        else:
            row = db.q1("SELECT * FROM result_files WHERE id=? AND job_id=?", (it["base_ref"], job_id))
            if not row:
                it["message"] = "원래 이미지 기록이 없어 반영하지 않았습니다."
                out["conflict"].append(f"{it['label']}: 원래 기록 없음")
                continue
            stem = Path(row["name"]).stem
            dst = _unique_file(media.results_dir(job_id) / f"{row['part']}편" / "이미지", f"{stem}_수정{src.suffix.lower()}")
            shutil.copyfile(src, dst)
            with db.tx() as c:  # 원고가 이름으로 참조하므로 이름은 그대로, 파일 위치만 새 파일로(이전 파일은 그대로 남김)
                c.execute("UPDATE result_files SET path=? WHERE id=?", (str(dst), row["id"]))
            it.update(state="applied", applied={"path": str(dst), "prev_path": row["path"], "hash": _file_hash(dst),
                                                "prev_hash": _file_hash(row["path"]), "at": db.now()})
            image_changed = True
        out["applied"].append(it["label"])
    for iid in reject_ids - want:
        it = by[iid]
        if it["state"] in ("ready", "missing", "invalid"):
            it["state"] = "rejected"
            out["rejected"].append(it["label"])
    left = [it for it in r["items"] if it["state"] == "ready"]
    _save(rid, r["items"], "review" if left else "done",
          f"반영 {len(out['applied'])} · 취소 {len(out['rejected'])}" + (f" · 반영 못함 {len(out['conflict'])}" if out["conflict"] else ""))
    if image_changed:  # v0.6.2: 이전 버전 저장 기록이면 ‘저장 필요’ 표시
        from .cleanup import mark_images_changed
        mark_images_changed(job_id)
    if out["applied"]:
        _touch(job_id)
        try:
            music.mark_produced(job_id)
        except Exception:  # noqa: BLE001
            pass
    return out | {"revision": get(rid)}


def cancel(job_id: int, rid: int) -> dict:
    with _one_at_a_time("취소"):
        return _cancel(job_id, rid)


def _cancel(job_id: int, rid: int) -> dict:
    """수정 요청 전체 취소: 아직 반영하지 않은 후보를 모두 버린다(이미 반영한 항목은 그대로 — 필요하면 ‘되돌리기’)."""
    from . import codex_runner
    r = get(rid)
    if r["job_id"] != job_id:
        raise ReviseError("이 작업의 수정 요청이 아닙니다.")
    if r["state"] == "running" or (codex_runner.is_running(job_id) and db.jload(db.q1("SELECT gen_state FROM jobs WHERE id=?", (job_id,))["gen_state"]).get("revision_id") == rid):
        raise ReviseError("실행 중인 수정 요청은 Codex 실행 화면에서 먼저 취소하세요.")
    for it in r["items"]:
        if it["state"] in ("pending", "ready", "missing", "invalid"):
            it["state"] = "rejected"
    _save(rid, r["items"], "cancelled", "사용자가 수정 요청을 취소했습니다(반영하지 않은 후보는 버림).")
    gs = db.jload(db.q1("SELECT gen_state FROM jobs WHERE id=?", (job_id,))["gen_state"])
    if gs.get("revision_id") == rid and gs.get("state") in ("waiting", None):
        gs["state"] = "cancelled"
        package._set_state(job_id, gs)
    return get(rid)


def restore(job_id: int, rid: int, item_id: str) -> dict:
    with _one_at_a_time("되돌리기"):
        return _restore(job_id, rid, item_id)


def _restore(job_id: int, rid: int, item_id: str) -> dict:
    """반영한 항목을 이전 버전으로 되돌린다(새 버전으로 이전 내용을 저장 — 기록은 지우지 않음)."""
    from .main import _touch
    r = get(rid)
    if r["job_id"] != job_id:
        raise ReviseError("이 작업의 수정 요청이 아닙니다.")
    it = next((x for x in r["items"] if x["id"] == item_id), None)
    if not it or it["state"] != "applied":
        raise ReviseError("되돌릴 수 있는 항목이 아닙니다.")
    ap = it["applied"]
    if it["type"] in ("manuscript", "paragraph"):
        cur = _latest_drafts(job_id).get(it["part"])
        if not cur or cur["version"] != ap["version"]:
            raise ReviseError("반영한 뒤 원고가 또 바뀌어 자동으로 되돌리지 않습니다. 결과 화면의 원고 버전 기록에서 직접 고르세요.")
        prev = db.q1("SELECT * FROM drafts WHERE job_id=? AND part=? AND version=?", (job_id, it["part"], ap["prev_version"]))
        if not prev:
            raise ReviseError("이전 원고 버전을 찾을 수 없습니다.")
        with db.tx() as c:
            nv = _insert_draft(c, job_id, it["part"], prev["manuscript"], prev["memo"], db.jload(prev["thumb_text"]), "restore")
        for x in r["items"]:  # 같은 버전에 함께 반영된 문단도 함께 되돌아감
            if x["state"] == "applied" and x["type"] in ("manuscript", "paragraph") and x["part"] == it["part"] and x["applied"]["version"] == ap["version"]:
                x.update(state="restored", restored={"version": nv, "at": db.now()})
    elif it["type"] == "thumbnail":
        latest = _latest_thumbs(job_id).get(it["part"])
        if not latest or latest["id"] != ap.get("thumb_id") or (ap.get("hash") and _file_hash(latest["file"]) != ap["hash"]):
            raise ReviseError("반영한 뒤 썸네일이 또 바뀌어 자동으로 되돌리지 않습니다(최신 썸네일 보호). 썸네일 탭의 이전 썸네일 목록에서 직접 고르세요.")
        prev = db.q1("SELECT * FROM thumbnails WHERE id=?", (ap.get("prev_thumb_id"),)) if ap.get("prev_thumb_id") else None
        if not prev or not Path(prev["file"]).is_file():
            raise ReviseError("이전 썸네일 파일이 없어 되돌릴 수 없습니다(새로 만든 썸네일이었다면 이전 버전이 없습니다).")
        with db.tx() as c:
            c.execute("INSERT INTO thumbnails(job_id, part, params, file, source, name, created_at) VALUES(?,?,?,?,?,?,?)",
                      (job_id, prev["part"], prev["params"], prev["file"], "restore", prev.get("name") or "", db.now()))
        it.update(state="restored", restored={"at": db.now()})
    else:
        if not Path(ap["prev_path"]).is_file():
            raise ReviseError("이전 이미지 파일이 없어 되돌릴 수 없습니다.")
        row = db.q1("SELECT path FROM result_files WHERE id=? AND job_id=?", (it["base_ref"], job_id))
        if not row or row["path"] != ap["path"] or (ap.get("hash") and _file_hash(row["path"]) != ap["hash"]):
            raise ReviseError("반영한 뒤 이 이미지가 또 바뀌어 자동으로 되돌리지 않습니다(이후 변경 보호).")
        if ap.get("prev_hash") and _file_hash(ap["prev_path"]) != ap["prev_hash"]:
            raise ReviseError("이전 이미지 파일 내용이 그 사이 바뀌어 되돌리지 않습니다.")
        with db.tx() as c:
            c.execute("UPDATE result_files SET path=? WHERE id=? AND job_id=?", (ap["prev_path"], it["base_ref"], job_id))
        it.update(state="restored", restored={"at": db.now()})
        from .cleanup import mark_images_changed
        mark_images_changed(job_id)  # v0.6.2: 이전 버전 저장 기록이면 ‘저장 필요’ 표시
    _save(rid, r["items"])
    _touch(job_id)
    return get(rid)


def _stale_image_base(job_id: int, it: dict) -> str | None:
    """썸네일·이미지 후보의 기준(요청 시점 기록 id·파일 경로·해시)이 지금도 같은지. 다르면 이유(반영 차단)."""
    if it["type"] == "thumbnail":
        cur = _latest_thumbs(job_id).get(it["part"])
        if it.get("base_ref") is None:
            return "수정 요청 뒤에 이 편 썸네일이 새로 저장되어 반영하지 않았습니다(새로 요청하세요)." if cur else None
        if not cur or cur["id"] != it["base_ref"]:
            return "수정 요청 뒤에 썸네일이 바뀌어 반영하지 않았습니다(최신 썸네일 보호 — 새로 요청하세요)."
        if it.get("base_hash") and _file_hash(cur["file"]) != it["base_hash"]:
            return "수정 요청 뒤에 썸네일 파일 내용이 바뀌어 반영하지 않았습니다."
        return None
    row = db.q1("SELECT * FROM result_files WHERE id=? AND job_id=?", (it.get("base_ref"), job_id))
    if not row:
        return "원래 이미지 기록이 없어 반영하지 않았습니다."
    if row["path"] != it.get("base_file"):
        return "수정 요청 뒤에 이 이미지가 바뀌어 반영하지 않았습니다(최신 이미지 보호 — 새로 요청하세요)."
    if it.get("base_hash") and _file_hash(row["path"]) != it["base_hash"]:
        return "수정 요청 뒤에 이미지 파일 내용이 바뀌어 반영하지 않았습니다."
    return None


def file_for(job_id: int, rid: int, item_id: str, which: str) -> Path:
    """비교 화면용 이미지(수정 전/후)"""
    r = get(rid)
    if r["job_id"] != job_id:
        raise ReviseError("이 작업의 수정 요청이 아닙니다.")
    it = next((x for x in r["items"] if x["id"] == item_id), None)
    if not it or it["type"] not in ("thumbnail", "image"):
        raise ReviseError("이미지 항목이 아닙니다.")
    p = it.get("cand_file") if which == "after" else ((it.get("applied") or {}).get("prev_path") or it.get("base_file"))
    if not p or not Path(p).is_file():
        raise ReviseError("파일이 없습니다.")
    return Path(p)


def mode_ok() -> str:
    return load_settings().get("production_mode", "codex")
