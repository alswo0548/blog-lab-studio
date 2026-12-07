"""v1.0.1 — 독립 검수 4번: 첨부·원본 정보 활용(인스타툰·스레드·파생 추천 요청에 필요한 부분만).

실제 Codex 호출 없음. 요청 JSON을 만드는 함수만 직접 시험한다.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import openpyxl

from test_backend import C, new_job  # noqa: F401
from app import source_ctx


def _docx(p: Path, paras: list[str]):
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in paras)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="x"><w:body>{body}</w:body></w:document>')


def test_readable_kinds_and_reasons(tmp_path):
    assert source_ctx.readable({"kind": "photo", "path": "a.jpg"})[0]
    assert not source_ctx.readable({"kind": "video", "path": "a.mp4"})[0]
    for ext in (".txt", ".md", ".docx", ".pptx", ".xlsx"):
        assert source_ctx.readable({"kind": "doc", "path": f"a{ext}"})[0], ext
    for ext in (".pdf", ".hwp", ".doc"):
        ok, why = source_ctx.readable({"kind": "doc", "path": f"a{ext}"})
        assert not ok and "읽지 않습니다" in why, ext


def test_doc_text_formats_and_cache(tmp_path, monkeypatch):
    d = tmp_path / "메모.docx"
    _docx(d, ["첫 문단 &amp; 내용", "둘째 문단"])
    t = tmp_path / "일기.txt"
    t.write_bytes("비 오는 날 우산을 세 개 챙겼다".encode("cp949"))
    x = tmp_path / "표.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["장소", "느낌"])
    wb.active.append(["죽녹원", "시원함"])
    wb.save(x)
    assert source_ctx.doc_text({"kind": "doc", "path": str(d)})[0] == "첫 문단 & 내용\n둘째 문단"
    assert "우산을 세 개" in source_ctx.doc_text({"kind": "doc", "path": str(t)})[0]
    assert "죽녹원 | 시원함" in source_ctx.doc_text({"kind": "doc", "path": str(x)})[0]
    # 같은 파일은 다시 추출하지 않는다(캐시)
    monkeypatch.setattr(source_ctx, "_extract", lambda p: (_ for _ in ()).throw(AssertionError("다시 추출함")))
    assert source_ctx.doc_text({"kind": "doc", "path": str(d)})[0].startswith("첫 문단")
    pdf = tmp_path / "자료.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    txt, why = source_ctx.doc_text({"kind": "doc", "path": str(pdf)})
    assert txt == "" and "PDF" in why


def test_attachments_ctx_budget_and_unreadable(tmp_path):
    a = tmp_path / "긴 문서.txt"
    a.write_text("가" * 5000, encoding="utf-8")
    b = tmp_path / "둘째.txt"
    b.write_text("나" * 5000, encoding="utf-8")
    m = {"attachments": [{"kind": "doc", "path": str(a), "name": a.name}, {"kind": "doc", "path": str(b), "name": b.name},
                         {"kind": "doc", "path": str(tmp_path / "x.hwp"), "name": "x.hwp"}, {"kind": "video", "path": "v.mp4", "name": "v.mp4"},
                         {"kind": "link", "url": "https://example.com", "note": "참고"}]}
    r = source_ctx.attachments_ctx(m, budget=3000, per_doc=2500)
    assert [d["name"] for d in r["documents"]] == ["긴 문서.txt", "둘째.txt"]
    assert len(r["documents"][0]["text"]) == 2500 and r["documents"][0]["truncated"]
    assert sum(len(d["text"]) for d in r["documents"]) <= 3000
    names = {u["name"]: u["reason"] for u in r["unreadable"]}
    assert "x.hwp" in names and "v.mp4" in names and r["links"][0]["url"] == "https://example.com"


def test_toon_and_thread_requests_carry_documents_and_qa(tmp_path):
    from app.toon import flow as tf
    from app import threads, db
    j = new_job("domestic_travel")
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"국내여행!D10": "담양", "국내여행!D14": "죽녹원 대나무숲 바람이 정말 시원했다"}})
    doc = tmp_path / "메모.docx"
    _docx(doc, ["우산 세 개를 챙긴 이유는 아래가 걱정이 많아서다."])
    hwp = tmp_path / "기획.hwp"
    hwp.write_bytes(b"x")
    r = C.post("/api/materials", json={"title": "[테스트] 우산 세 개", "body": "비 오는 날", "targets": ["instatoon", "thread"], "job_id": j["id"],
                                       "attachments": [{"path": str(doc)}, {"path": str(hwp)}]})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    mat = C.get(f"/api/materials/{mid}").json()
    flags = {a["name"]: a["ai_readable"] for a in mat["attachments"]}
    assert flags == {"메모.docx": True, "기획.hwp": False}  # 화면에 ‘AI가 내용을 읽지 않음’ 표시 근거
    c = {"material_id": mid, "title": "우산", "job_id": None}
    rd = tmp_path / "rd"
    (rd / "자료").mkdir(parents=True)
    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(tf, "candidates", lambda text: {})  # 캐릭터 후보(ARAETOON 인덱스)는 이 시험과 무관
    try:
        req, _ = tf.build_request(c, {"note": "아래 시점으로"}, rd)
    finally:
        mp.undo()
    assert req["material"]["documents"][0]["text"].startswith("우산 세 개를 챙긴")  # 예전: 이름도 안 들어감(종류 값 불일치)
    assert any(u["name"] == "기획.hwp" for u in req["material"]["unreadable"])
    assert "죽녹원 대나무숲" in req["source_qa_excerpt"] and req["user_note"] == "아래 시점으로"
    tr = threads.build_request(c, {"note": ""})
    assert tr["attachments"]["documents"] and "죽녹원" in tr["source_qa_excerpt"]
    assert len(tr["attachments"]["documents"][0]["text"]) <= 1500


def test_derive_request_has_qa_and_media_names():
    from app import derive, db
    j = new_job("domestic_travel")
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"국내여행!D10": "담양", "국내여행!D14": "메타세쿼이아 길에서 자전거를 탔다"}})
    with db.tx() as c:
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, created_at) VALUES(?,?,?,?,?,?,?)",
                  (j["id"], 1, 1, "test", "담양 여행 원고입니다. 죽녹원에 갔어요.", "", db.now()))
        c.execute("INSERT INTO media(job_id, original_name, stored_name, kind, size, created_at) VALUES(?,?,?,?,?,?)", (j["id"], "죽녹원_썸네일후보.jpg", "x.jpg", "image", 10, db.now()))
    src = derive.source_of(j["id"])
    req = derive._request(src)
    assert "자전거" in req["qa_excerpt"] and req["media"][0]["name"] == "죽녹원_썸네일후보.jpg"
    assert "path" not in req["media"][0]  # 파일·경로는 보내지 않음
    items, notes = derive.validate_items({"items": [{"id": "c1", "target_types": ["thread"], "title": "자전거 탄 날", "story_direction": "길",
                                                     "reason": "r", "hook": "h", "evidence_refs": ["메타세쿼이아 길에서 자전거를 탔다"],
                                                     "fact_mode": "real"}]},
                                         src["text"] + "\n" + req["qa_excerpt"])
    assert items and items[0]["fact_mode"] == "real", notes  # 질의응답 문장도 근거로 인정
