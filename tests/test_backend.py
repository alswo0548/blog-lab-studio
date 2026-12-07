"""백엔드 통합 테스트 — 모든 데이터는 테스트용(색상판 사진, 가짜 답변)이며 실제 경험이 아니다.

실행: .venv\\Scripts\\python.exe -m pytest -q
임시 데이터 폴더(BLOGLAB_DATA)를 사용하므로 실제 작업 데이터에 영향을 주지 않는다.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="bloglab_test_"))
os.environ["BLOGLAB_DATA"] = str(TMP / "data")
os.environ.setdefault("BLOGLAB_DERIVE_AUTO", "0")  # v1.0.0: 기존 테스트는 블로그 완료 후 자동 소재 추천(Codex 실행)을 끈 채로 — 자동 추천은 test_v100_derive가 켜서 검증
os.environ.setdefault("BLOGLAB_PRODUCTION_SPEC", "0")  # v0.9.0: 기존 테스트는 기존 제작 방식(result.md) 그대로 검증 — 새 제작 기준은 test_v090_* 가 engine="spec" 으로 검증
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app.main import app  # noqa: E402

C = TestClient(app, base_url="http://127.0.0.1:8765")
CATS = ["domestic_travel", "overseas_travel", "restaurant", "climbing"]
SPEC_CATS = ["stay_review", "product_review", "daily", "ai_study", "ai_info", "dev_log"]  # v0.9.0: 제작 기준(스펙) 전용 새 카테고리 — 기존 4개 뒤에 온다


def tree_hash(p: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p.rglob("*")):
        if f.is_file():
            h.update(f.relative_to(p).as_posix().encode())
            h.update(f.read_bytes())
    return h.hexdigest()


REF_HASH = tree_hash(ROOT / "references")


def color_plate(name: str, color, size=(1200, 900)) -> tuple[str, bytes, str]:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG", quality=80)
    return (name, b.getvalue(), "image/jpeg")


@pytest.fixture(scope="session", autouse=True)
def _cleanup():
    yield
    assert tree_hash(ROOT / "references") == REF_HASH, "references 원본이 변경되었습니다!"
    shutil.rmtree(TMP, ignore_errors=True)


def new_job(cid="domestic_travel"):
    r = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 레이아웃 확인", "is_test": True})
    assert r.status_code == 200, r.text
    return r.json()


def test_categories_loaded():
    cats = C.get("/api/categories").json()
    assert [c["id"] for c in cats][:4] == CATS  # 기존 4개 그대로(맨 앞·같은 순서)
    assert [c["id"] for c in cats][4:] == SPEC_CATS  # v0.9.0 새 카테고리(스펙 전용)
    req = {}
    for cid in CATS:
        c = C.get(f"/api/categories/{cid}").json()
        sheets = c["questions"]["sheets"]
        req[cid] = sum(1 for s in sheets for b in s["blocks"] if b["type"] == "question" and b["kind"] == "필수")
        assert c["review"]["pick_heading"] == "🎧 오늘의 아래 PICK"
    assert req["domestic_travel"] == 5
    assert req["restaurant"] == 8
    assert req["climbing"] == 18
    assert req["overseas_travel"] == 5 + 7 * 5


def test_local_only_host():
    bad = TestClient(app, base_url="http://evil.example.com")
    assert bad.get("/api/categories").status_code == 403
    r = C.post("/api/jobs", json={"category_id": "climbing"}, headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403


def test_answers_excel_roundtrip():
    j = new_job()
    answers = {"국내여행!D10": "테스트 지역 / 전체", "국내여행!D11": "2026-01 · 1박 2일(테스트)", "국내여행!D30": "2편",
               "국내여행!B41": "1일차", "국내여행!C41": "테스트 장소", "사진보충메모!B9": "test.jpg"}
    extra = {"extra_rows": {"국내여행|T40": [{"values": {"B": "2일차", "C": "추가 장소"}}]}}
    assert C.put(f"/api/jobs/{j['id']}/answers", json={"answers": answers, "extra": extra}).json()["count"] == 6
    x = C.get(f"/api/jobs/{j['id']}/excel/export")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    # 새 작업에 가져오기 → 같은 답변
    j2 = new_job()
    r = C.post(f"/api/jobs/{j2['id']}/excel/import", files={"file": ("a.xlsx", x.content)}).json()
    assert r["imported"] == 6, r
    got = C.get(f"/api/jobs/{j2['id']}").json()
    assert got["answers"] == answers
    assert got["extra"]["extra_rows"]["국내여행|T40"][0]["values"]["C"] == "추가 장소"


def test_climbing_number_and_overseas_days():
    j = new_job("climbing")
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"클라이밍질문지!E22": "25000", "클라이밍질문지!E40": "4.5"}})
    x = C.get(f"/api/jobs/{j['id']}/excel/export").content
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(x))
    assert wb["클라이밍질문지"]["E22"].value == 25000
    o = new_job("overseas_travel")
    C.put(f"/api/jobs/{o['id']}/answers", json={"answers": {"여행공통!D10": "테스트국 / 테스트시", "3일차!D10": "테스트"}})
    x = C.get(f"/api/jobs/{o['id']}/excel/export").content
    o2 = new_job("overseas_travel")
    C.post(f"/api/jobs/{o2['id']}/excel/import", files={"file": ("o.xlsx", x)})
    assert C.get(f"/api/jobs/{o2['id']}").json()["extra"]["active_days"] == 3


def make_zip(entries: dict[str, bytes], utf8=True) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            if utf8:
                z.writestr(name, data)
            else:  # Windows 기본 압축처럼 cp949 이름(UTF-8 플래그 없음)
                class Cp949Info(zipfile.ZipInfo):
                    def _encodeFilenameFlags(self):  # noqa: N802
                        return self.filename.encode("cp949"), self.flag_bits & ~0x800
                info = Cp949Info(name)
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, data)
    return b.getvalue()


def test_media_upload_and_zip_safety():
    j = new_job()
    jid = j["id"]
    imgs = [color_plate(f"테스트 색상판 {i} 썸네일 후보.jpg", c) for i, c in enumerate([(200, 80, 80), (80, 160, 90), (70, 90, 200)])]
    r = C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in imgs]).json()
    assert r["added"] == 3 and not r["skipped"]
    plate = color_plate("x.jpg", (10, 10, 10))[1]
    z = make_zip({"1일차/항구 풍경.jpg": plate, "2일차/숙소 썸네일후보.jpg": plate}, utf8=False)
    bomb = b"\0" * (30 * 1024 * 1024)
    z2 = make_zip({"../../탈출.jpg": plate, "C:/abs.jpg": plate, "virus.exe": b"MZ", "bomb.jpg": bomb, "__MACOSX/._a.jpg": b"x"})
    r = C.post(f"/api/jobs/{jid}/media", files=[("files", ("여행사진.zip", z, "application/zip")), ("files", ("bad.zip", z2, "application/zip"))]).json()
    assert r["added"] == 2, r
    reasons = {s["name"]: s["reason"] for s in r["skipped"]}
    assert "허용되지 않는 경로" in reasons["../../탈출.jpg"]
    assert "형식" in reasons["virus.exe"]
    assert "압축" in reasons["bomb.jpg"]
    assert not list(TMP.rglob("탈출.jpg")) and not (ROOT / "탈출.jpg").exists()
    job = C.get(f"/api/jobs/{jid}").json()
    names = {m["original_name"]: m for m in job["media"]}
    assert names["항구 풍경.jpg"]["part"] == 1 and names["숙소 썸네일후보.jpg"]["part"] == 2
    assert names["숙소 썸네일후보.jpg"]["thumb_candidate"] == 1
    assert sum(m["thumb_candidate"] for m in job["media"]) == 4
    # 손상 이미지
    r = C.post(f"/api/jobs/{jid}/media", files=[("files", ("깨진.jpg", b"not an image", "image/jpeg"))]).json()
    assert r["added"] == 0 and "열 수 없습니다" in r["skipped"][0]["reason"]
    # 미리보기·원본
    mid = job["media"][0]["id"]
    assert C.get(f"/api/media/{mid}/preview").status_code == 200
    assert C.get(f"/api/media/{mid}/file").content[:2] == b"\xff\xd8"
    # 순서 변경·속성
    ids = [m["id"] for m in job["media"]][::-1]
    C.post(f"/api/jobs/{jid}/media/order", json={"ids": ids})
    assert [m["id"] for m in C.get(f"/api/jobs/{jid}").json()["media"]] == ids
    m = C.patch(f"/api/media/{mid}", json={"excluded": True, "note": "테스트 메모", "part": "2"}).json()
    assert m["excluded"] == 1 and m["part"] == 2


VALID = """[목포 여행] 테스트 지역 1박 2일 – 레이아웃 확인용
[썸네일]
테스트로 시작하는 짧은 인사
아직도 신인 블로거 아래입니다.
#테스트1
#테스트2
#테스트3
#테스트4
#테스트5
[사진: 테스트 색상판 0 썸네일 후보.jpg]
테스트 도입 문장 하나
테스트 도입 문장 둘
## 첫 장면
[사진: 테스트 색상판 1 썸네일 후보.jpg]
테스트 본문 문장
## 마무리
[사진: 테스트 색상판 2 썸네일 후보.jpg]
테스트 마무리 문장
🎧 오늘의 아래 PICK
테스트 가수 – 테스트 곡
테스트 설명 한 줄
🌍 아래의 한줄평
테스트 한줄평 문장.
#테스트1 #테스트여행 #레이아웃확인"""


def test_package_import_review_thumbnail_complete_export():
    """Claude Code 방식 회귀 테스트(기존 흐름 유지 확인)"""
    j = new_job()
    jid = j["id"]
    imgs = [color_plate(f"테스트 색상판 {i} 썸네일 후보.jpg", c) for i, c in enumerate([(200, 80, 80), (80, 160, 90), (70, 90, 200)])]
    C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in imgs])
    C.put(f"/api/jobs/{jid}/answers", json={"answers": {"국내여행!D10": "테스트 지역"}})
    p = C.post(f"/api/jobs/{jid}/package", json={"mode": "claude"}).json()
    d = Path(p["run_dir"])
    assert (d / "START_작업지시.md").exists()
    for f in ["01_제작기준_프롬프트.txt", "02_질문지_답변.md", "03_사진목록.md", "05_결과형식.md", "외부AI_전체프롬프트.txt"]:
        assert (d / "자료" / f).exists(), f
    assert "테스트 지역" in (d / "자료" / "02_질문지_답변.md").read_text(encoding="utf-8")
    assert len(p["blank_required"]) == 4
    assert "테스트 색상판 0 썸네일 후보.jpg" in (d / "자료" / "03_사진목록.md").read_text(encoding="utf-8")
    assert (d / "자료" / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8") == (ROOT / "categories/domestic_travel/prompt.txt").read_text(encoding="utf-8")
    assert "이미지를 만들지 않습니다" in (d / "자료" / "05_결과형식.md").read_text(encoding="utf-8")
    assert p["instruction"].endswith(f"회차/{p['run']}/결과/result.md로 저장해줘")
    # result.md 가져오기 (Claude Code가 썼다고 가정한 테스트 결과)
    result = (f"<<<RUN {p['run']}>>>\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\n" + VALID + "\n<<<MEMO>>>\n테스트 메모\n<<<THUMBNAIL>>>\nregion: 테스트\nregion_en: TEST\n"
              "period: 1박 2일\nphotos: 테스트 색상판 0 썸네일 후보.jpg | 테스트 색상판 1 썸네일 후보.jpg | 테스트 색상판 2 썸네일 후보.jpg\n<<<END>>>\n"
              "<<<POST 2>>>\n<<<MANUSCRIPT>>>\n[테스트] 2편\n<<<MEMO>>>\n<<<THUMBNAIL>>>\n<<<END>>>")
    (Path(p["result_dir"]) / "result.md").write_text(result, encoding="utf-8")
    scan = C.get(f"/api/jobs/{jid}/results/scan").json()
    assert scan["files"][0]["kind"] == "manuscript" and scan["files"][0]["run_ok"] and scan["files"][0]["posts"] == [1, 2]
    r = C.post(f"/api/jobs/{jid}/import-result", json={}).json()
    assert [c["part"] for c in r["created"]] == [1, 2]
    assert r["reviews"]["1"]["errors"] == 0, r["reviews"]["1"]
    assert r["reviews"]["2"]["errors"] > 0
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["status"] == "generated"
    d1 = next(x for x in job["drafts"] if x["part"] == 1)
    assert d1["memo"] == "테스트 메모" and d1["thumb_text"]["region_en"] == "TEST" and len(d1["thumb_text"]["photos"]) == 3
    # 완료 처리: 썸네일 없으면 거부
    r = C.post(f"/api/jobs/{jid}/complete")
    assert r.status_code == 400 and "썸네일" in r.json()["detail"]
    for part in (1, 2):
        assert put_thumb(jid, part).status_code == 200
    r = C.post(f"/api/jobs/{jid}/complete")
    assert r.status_code == 400 and "2편 원고 검수 오류" in r.json()["detail"]
    # 2편을 고쳐 새 버전 저장 → 완료 가능 (기존 원고는 덮어쓰지 않고 v2)
    v = C.post(f"/api/jobs/{jid}/drafts", json={"part": 2, "manuscript": VALID.replace("1박 2일 –", "2편 –"), "memo": ""}).json()
    assert v["version"] == 2 and v["review"]["errors"] == 0
    assert len(C.get(f"/api/jobs/{jid}/drafts?part=2").json()) == 2
    assert C.post(f"/api/jobs/{jid}/complete").json()["status"] == "done"
    # 내보내기: 결과 폴더에 날짜 붙은 새 이름으로 저장(덮어쓰기 없음)
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{jid}/export?part=all&photos=1").content))
    names = z.namelist()
    assert "1편/원고.txt" in names and "1편/썸네일.png" in names and "2편/사진_삽입순서.txt" in names
    assert any(n.startswith("1편/사진/") for n in names)
    assert z.read("1편/원고.txt").decode("utf-8") == VALID
    assert not (Path(job["results_dir"]) / "ZIP").exists()  # ZIP은 내려받기만(결과 폴더에 중복 사본 없음)


def png_bytes(size=(1536, 1536), color=(120, 120, 120), fmt="PNG") -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, fmt)
    return b.getvalue()

def put_thumb(jid, part=1, color=(120, 120, 120)):
    """ChatGPT Work 썸네일을 파일로 가져온 것으로 가정(테스트용 단색 이미지)"""
    return C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": str(part)},
                  files={"file": (f"썸네일_{part}편.png", png_bytes(color=color), "image/png")})



def test_review_catches_rule_breaks():
    j = new_job()
    C.post(f"/api/jobs/{j['id']}/media", files=[("files", color_plate("a.jpg", (1, 2, 3)))])

    def rv(text):
        return C.post(f"/api/jobs/{j['id']}/review", json={"manuscript": text}).json()

    base = VALID.replace("테스트 색상판 0 썸네일 후보.jpg", "a.jpg").replace("테스트 색상판 1 썸네일 후보.jpg", "a.jpg").replace("테스트 색상판 2 썸네일 후보.jpg", "a.jpg")
    assert rv(base)["errors"] == 0
    msgs = lambda t: " ".join(i["message"] for i in rv(t)["items"])  # noqa: E731
    assert "정확히 5개" in msgs(base.replace("#테스트5\n", ""))
    assert "등록되지 않은 파일명" in msgs(base.replace("[사진: a.jpg]\n테스트 본문", "[사진: 없는파일.jpg]\n테스트 본문"))
    assert "먼저 나옵니다" in msgs(base.replace("🎧 오늘의 아래 PICK", "임시").replace("🌍 아래의 한줄평", "🎧 오늘의 아래 PICK").replace("임시", "🌍 아래의 한줄평"))
    assert "최대 6줄" in msgs(base.replace("테스트 본문 문장", "\n".join(["짧은 줄"] * 7)))
    assert "정확히 2줄" in msgs(base.replace("아직도 신인 블로거 아래입니다.", "아직도 신인 블로거 아래입니다.\n세 번째 줄"))
    assert "마지막 요소" in msgs(base + "\n편집 메모가 섞임")
    assert "자를 넘는" in msgs(base.replace("테스트 본문 문장", "이 문장은 모바일 줄바꿈 기준인 스물세 글자를 확실히 넘깁니다"))
    assert "대괄호" in msgs(base.replace("[목포 여행]", "목포 여행"))


def test_gif_from_mp4():
    ff = shutil.which("ffmpeg")
    if not ff:
        pytest.skip("FFmpeg 없음")
    j = new_job("climbing")
    mp4 = TMP / "test.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=640x360:rate=24", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    C.post(f"/api/jobs/{j['id']}/media", files=[("files", ("테스트 영상.mp4", mp4.read_bytes(), "video/mp4"))])
    vid = C.get(f"/api/jobs/{j['id']}").json()["media"][0]
    assert vid["kind"] == "video"
    assert C.get(f"/api/media/{vid['id']}/preview").status_code == 200
    assert C.get(f"/api/media/{vid['id']}/info").json().get("duration", 0) > 2.5
    g = C.post(f"/api/media/{vid['id']}/gif", json={"start": 0.5, "end": 2.0, "width": 320, "fps": 10}).json()
    assert g["kind"] == "gif" and g["size"] > 1000 and g["width"] == 320
    assert C.post(f"/api/media/{vid['id']}/gif", json={"start": 2, "end": 1}).status_code == 400
    assert mp4.read_bytes() == C.get(f"/api/media/{vid['id']}/file").content  # 원본 유지


def test_standards_versioning_and_new_category():
    cid = "climbing"
    orig = C.get(f"/api/categories/{cid}/files/example.txt").json()["content"]
    assert C.put(f"/api/categories/{cid}/files/category.json", json={"content": "{bad"}).status_code == 400
    assert C.put(f"/api/categories/{cid}/files/example.txt", json={"content": orig + "\n테스트 수정", "note": "테스트"}).json()["saved"]
    vs = C.get(f"/api/categories/{cid}/files/example.txt/versions").json()
    assert vs and vs[0]["note"] == "테스트"
    C.post(f"/api/categories/{cid}/files/example.txt/restore", json={"stamp": vs[0]["stamp"]})
    assert C.get(f"/api/categories/{cid}/files/example.txt").json()["content"] == orig
    # 테스트가 만든 버전 파일 정리
    for p in (ROOT / "categories" / cid / "_versions").glob("example.txt.*"):
        p.unlink()
    # 새 카테고리 등록 → 기존 4개는 그대로
    before = {c: tree_hash(ROOT / "categories" / c) for c in CATS}
    xlsx = (ROOT / "references/001_국내여행/04_BLOG_LAB_국내여행_질의응답.xlsx").read_bytes()
    try:
        r = C.post("/api/categories", data={"cid": "zz_test_category", "name": "테스트카테고리"},
                   files={"xlsx": ("q.xlsx", xlsx), "prompt": ("p.txt", "테스트 프롬프트".encode())})
        assert r.status_code == 200, r.text
        ids = [c["id"] for c in C.get("/api/categories").json()]
        assert ids[:4] == CATS and "zz_test_category" in ids
        assert C.post("/api/categories", data={"cid": "climbing", "name": "x"}, files={"xlsx": ("q.xlsx", xlsx), "prompt": ("p.txt", b"x")}).status_code == 400
        tj = new_job("zz_test_category")
        assert C.post(f"/api/jobs/{tj['id']}/package").status_code == 200
        assert {c: tree_hash(ROOT / "categories" / c) for c in CATS} == before
    finally:
        shutil.rmtree(ROOT / "categories" / "zz_test_category", ignore_errors=True)


def test_delete_requires_confirm_and_cli_off_by_default():
    j = new_job()
    assert C.delete(f"/api/jobs/{j['id']}").status_code == 400
    assert C.delete(f"/api/jobs/{j['id']}?confirm=true").json()["deleted"]
    assert C.get(f"/api/jobs/{j['id']}").status_code == 404
    st = C.get("/api/ai/status").json()
    assert st["ready"] is False and st["verified_live"] is False
    r = C.post(f"/api/jobs/{new_job()['id']}/generate-cli")
    assert r.status_code == 400
    s = C.get("/api/settings").json()
    # v0.4.0 요구사항(§3): 새 콘텐츠 기본 제작 방식이 Codex로 바뀜(기존 기대값 "work"). Claude CLI 자동 실행 꺼짐은 그대로 검증
    assert s["settings"]["cli_enabled"] is False and s["settings"]["production_mode"] == "codex"


# ───────────────────────── 2차: ChatGPT Work 연계 · 일회성 사진 처리 · 안정성

def test_work_package_materials():
    """ChatGPT Work용 제작 자료 구성: 기준·답변(md·xlsx)·사진 사본(축소)·썸네일 기준·회차별 결과 폴더"""
    j = new_job("restaurant")
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/media", files=[("files", color_plate("가게 외관 썸네일 후보.jpg", (90, 60, 40), (3200, 2400))),
                                            ("files", color_plate("대표 메뉴.jpg", (200, 150, 40)))])
    C.put(f"/api/jobs/{jid}/answers", json={"answers": {"맛집질문지!D10": "테스트 상호"}})
    p = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    d = Path(p["run_dir"])
    assert d.parent.parent == Path(p["dir"])
    task = (d / "START_작업지시.md").read_text(encoding="utf-8")
    assert f"회차/{p['run']}/결과/" in task and "썸네일_1편.png" in task
    assert p["instruction"] == f"이 폴더의 회차/{p['run']}/START_작업지시.md를 읽고 지시대로 블로그 원고와 썸네일을 만들어 회차/{p['run']}/결과 폴더에 저장해줘."
    mat = d / "자료"
    assert (mat / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8") == (ROOT / "categories/restaurant/prompt.txt").read_text(encoding="utf-8")
    assert "예시의 장소" in (mat / "04_예시원고_문체참고.txt").read_text(encoding="utf-8")
    rules = (mat / "05_결과형식.md").read_text(encoding="utf-8")
    assert f"<<<RUN {p['run']}>>>" in rules and "ChatGPT Work가 제작" in rules
    assert "썸네일 기준" in (mat / "06_썸네일_기준.md").read_text(encoding="utf-8")
    import openpyxl
    wb = openpyxl.load_workbook(mat / "02_질문지_답변.xlsx")
    assert wb["맛집질문지"]["D10"].value == "테스트 상호"
    if (ROOT / "references/003_맛집").exists():
        assert (mat / "썸네일_예시.png").exists() and (mat / "썸네일_레이아웃.png").exists()
    photos = sorted(x.name for x in (d / "사진").iterdir())
    assert photos == ["가게 외관 썸네일 후보.jpg", "대표 메뉴.jpg"]
    with Image.open(d / "사진" / "가게 외관 썸네일 후보.jpg") as im:
        assert max(im.size) == 2048  # 기본: 긴 변 2048px 사본
    assert Path(p["result_dir"]).is_dir() and not any(Path(p["result_dir"]).iterdir())
    # 전체 제외한 사진은 다음 회차에서 폴더에서 빠진다
    mid = next(m["id"] for m in C.get(f"/api/jobs/{jid}").json()["media"] if m["original_name"] == "대표 메뉴.jpg")
    C.patch(f"/api/media/{mid}", json={"excluded": True})
    p2 = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    d2 = Path(p2["run_dir"])
    assert p2["run"] != p["run"] and [x.name for x in (d2 / "사진").iterdir()] == ["가게 외관 썸네일 후보.jpg"]
    # 이전 회차의 자료·사진은 그대로(진행 중인 Work가 읽는 자료가 바뀌지 않음)
    assert sorted(x.name for x in (d / "사진").iterdir()) == ["가게 외관 썸네일 후보.jpg", "대표 메뉴.jpg"]
    assert (d / "자료" / "05_결과형식.md").read_text(encoding="utf-8") == rules
    assert C.get(f"/api/jobs/{jid}/package").json()["run"] == p2["run"]
    # 외부 AI 수동 방식: 통합 프롬프트
    assert "=== 01 제작 기준 ===" in C.get(f"/api/jobs/{jid}/package/combined").text


def test_excel_questionnaire_matches_inputs():
    """원본 Excel 질문지 ↔ 화면 입력 항목 일치: 원본에서 다시 변환한 구조와 같고, 모든 입력칸이 같은 셀로 왕복된다."""
    from app.excel_io import _iter_inputs, import_answers
    from app.excel_schema import parse_workbook
    for cid in CATS:
        schema = C.get(f"/api/categories/{cid}").json()["questions"]
        src = ROOT / schema["source_xlsx"]
        if not src.exists():
            pytest.skip("references 원본 없음")
        fresh = parse_workbook(src)
        cells = lambda sc: sorted((s, c) for s, c in _iter_inputs(sc))  # noqa: E731
        assert cells(fresh) == cells(schema), cid
        numeric = {(sh["name"], b["cell"]) for sh in schema["sheets"] for b in sh["blocks"]
                   if b["type"] == "question" and b["input"] == "number"}
        j = new_job(cid)
        answers = {f"{s}!{c}": (str(i) if (s, c) in numeric else f"테스트{i}") for i, (s, c) in enumerate(_iter_inputs(schema))}
        C.put(f"/api/jobs/{j['id']}/answers", json={"answers": answers})
        x = C.get(f"/api/jobs/{j['id']}/excel/export").content
        tmpx = TMP / f"{cid}.xlsx"
        tmpx.write_bytes(x)
        got, _, _ = import_answers(schema, tmpx)
        assert got == answers, cid


def test_excel_export_without_reference_template(monkeypatch):
    """Git 복제 후 references/가 없어도 Excel 내보내기·가져오기가 동작(같은 셀 위치의 새 파일)"""
    from app import excel_io

    def missing(_schema):
        raise FileNotFoundError("없음")
    monkeypatch.setattr(excel_io, "template_path", missing)
    j = new_job()
    answers = {"국내여행!D10": "테스트 지역", "국내여행!C41": "테스트 장소"}
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": answers})
    x = C.get(f"/api/jobs/{j['id']}/excel/export")
    assert x.status_code == 200
    j2 = new_job()
    assert C.post(f"/api/jobs/{j2['id']}/excel/import", files={"file": ("a.xlsx", x.content)}).json()["imported"] == 2
    assert C.get(f"/api/jobs/{j2['id']}").json()["answers"] == answers
    chk = C.get("/api/setup-check").json()
    assert [c["id"] for c in chk] == CATS + SPEC_CATS and all("items" in c for c in chk)


def _work_job_with_photos(cid="domestic_travel"):
    j = new_job(cid)
    imgs = [color_plate(f"테스트 색상판 {i} 썸네일 후보.jpg", c) for i, c in enumerate([(200, 80, 80), (80, 160, 90), (70, 90, 200)])]
    C.post(f"/api/jobs/{j['id']}/media", files=[("files", f) for f in imgs])
    return j


def test_external_results_import_and_stale_guard():
    """Work 결과(원고·썸네일·생성 이미지) 가져오기 + 이전 회차 결과 오인 방지"""
    j = _work_job_with_photos()
    jid = j["id"]
    p = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    rd = Path(p["result_dir"])
    ms = VALID.replace("테스트 마무리 문장", "테스트 마무리 문장\n[사진: 생성 지도.png]")
    (rd / "result.md").write_text(f"<<<RUN {p['run']}>>>\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\n{ms}\n<<<MEMO>>>\n<<<THUMBNAIL>>>\nregion: 테스트\n<<<END>>>", encoding="utf-8")
    (rd / "썸네일_1편.png").write_bytes(png_bytes())
    (rd / "생성 지도.png").write_bytes(png_bytes((800, 600), (10, 120, 200)))
    scan = C.get(f"/api/jobs/{jid}/results/scan").json()
    kinds = {f["name"]: f["kind"] for f in scan["files"]}
    assert kinds == {"result.md": "manuscript", "썸네일_1편.png": "thumbnail", "생성 지도.png": "image"}
    assert C.get(f"/api/jobs/{jid}/results/file", params={"name": "생성 지도.png"}).status_code == 200
    assert C.get(f"/api/jobs/{jid}/results/file", params={"name": "../../../blog_lab.db"}).status_code == 404
    r = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": n, "action": k, "part": 1} for n, k in kinds.items()]}).json()
    assert r["manuscripts"]["created"][0]["version"] == 1 and r["manuscripts"]["reviews"]["1"]["errors"] == 0, r
    assert r["thumbnails"][0]["source"] == "work" and r["images"][0]["name"] == "생성 지도.png"
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["thumbnails"]["1"]["source"] == "work" and job["result_files"][0]["exists"]
    assert all(f["imported"] for f in C.get(f"/api/jobs/{jid}/results/scan").json()["files"])
    # 새 회차를 만들면 이전 결과는 보이지 않는다
    p2 = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    assert C.get(f"/api/jobs/{jid}/results/scan").json()["files"] == []
    # 회차 표식이 다른 result.md(예: 이전 결과 복사)는 바로 가져오지 않는다
    (Path(p2["result_dir"]) / "result.md").write_text((rd / "result.md").read_text(encoding="utf-8"), encoding="utf-8")
    f = C.get(f"/api/jobs/{jid}/results/scan").json()["files"][0]
    assert f["run_ok"] is False and f["run_found"] == p["run"]
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]}).status_code == 409
    r = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}], "force": True})
    assert r.status_code == 200 and r.json()["manuscripts"]["created"][0]["version"] == 2  # 덮어쓰지 않고 v2
    # 내보내기에 생성 이미지·Work 썸네일 포함
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{jid}/export?part=1").content))
    assert "썸네일.png" in z.namelist() and "이미지/생성 지도.png" in z.namelist()


def test_partial_revision_request():
    j = _work_job_with_photos()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": "1"},
           files={"file": ("work썸네일.jpg", png_bytes(fmt="JPEG"), "image/jpeg")})
    r = C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "manuscript": VALID, "request": "테스트: 제목 글자만 더 크게",
                                                  "scope": "both", "selection": "테스트 도입 문장 하나"}).json()
    d = Path(r["run_dir"])
    task = (d / "START_작업지시.md").read_text(encoding="utf-8")
    assert "제목 글자만 더 크게" in task and "테스트 도입 문장 하나" in task
    # v0.9.4: 여행 썸네일은 완성 이미지 대신 손글씨 레터링만 다시 만들고 앱 합성으로 확정(TH-01) — 다른 카테고리는 아래에서 썸네일_N편.png 그대로 확인
    assert "결과/레터링/지역명_<지역명>.png" in task and "앱 합성으로 확정" in task and "썸네일_1편.png" not in task
    assert (d / "수정자료" / "현재원고_1편.md").read_text(encoding="utf-8") == VALID
    assert (d / "수정자료" / "현재썸네일_1편.jpg").exists()
    assert len(list((d.parent).iterdir())) == 2  # 처음 회차 + 수정 회차
    assert r["kind"] == "revision" and "요청한 부분만 고쳐" in r["instruction"]
    # Claude 작업이라도 썸네일 요청은 ChatGPT Work 회차로 만든다(썸네일 제작 일원화)
    assert C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "request": "x", "scope": "thumbnail", "mode": "claude"}).json()["mode"] == "work"
    assert C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "request": "x", "scope": "both", "mode": "claude"}).status_code == 400
    f = _work_job_with_photos("restaurant")  # 여행이 아닌 카테고리는 완성 썸네일 저장 지시 그대로
    C.post(f"/api/jobs/{f['id']}/package", json={"mode": "work"})
    C.post(f"/api/jobs/{f['id']}/drafts", json={"part": 1, "manuscript": VALID})
    rf = C.post(f"/api/jobs/{f['id']}/revision", json={"part": 1, "manuscript": VALID, "request": "테스트: 제목 글자만 더 크게", "scope": "both"}).json()
    assert "썸네일_1편.png" in (Path(rf["run_dir"]) / "START_작업지시.md").read_text(encoding="utf-8")


def test_thumbnail_import_select_and_output():
    j = _work_job_with_photos()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    t1 = put_thumb(jid, 1).json()["thumbnails"][0]
    assert C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": "1"},
                  files={"file": ("a.txt", b"not image", "text/plain")}).status_code == 400
    t2 = C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": "1"},
                files={"file": ("work.jpg", png_bytes(fmt="JPEG"), "image/jpeg")}).json()["thumbnails"][0]
    assert C.get(f"/api/jobs/{jid}").json()["thumbnails"]["1"]["id"] == t2["id"]
    assert C.get(f"/api/thumbnails/{t2['id']}/file").content[:3] == b"\xff\xd8\xff"
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{jid}/export?part=1").content))
    assert "썸네일.jpg" in z.namelist()
    # 예전(템플릿) 썸네일 다시 사용 — 파일은 덮어쓰지 않음
    C.post(f"/api/thumbnails/{t1['id']}/select")
    cur = C.get(f"/api/jobs/{jid}").json()["thumbnails"]["1"]
    assert cur["id"] != t1["id"] and cur["file"] == t1["file"] and Path(t2["file"]).exists()
    assert len(C.get(f"/api/jobs/{jid}/thumbnails?part=1").json()) == 3
    s = C.post(f"/api/jobs/{jid}/save-files", json={}).json()
    assert any(f.endswith("썸네일.png") for f in s["files"]) and any(f.endswith("원고.txt") for f in s["files"])


def test_temp_cleanup_keeps_originals_and_results():
    """임시 사진 정리: 삭제 대상·용량 표시 → 저장 확인 → 정리. PC 원본과 최종 결과물은 그대로."""
    pc = TMP / "PC사진" / "1일차"
    pc.mkdir(parents=True)
    for i, c in enumerate([(10, 20, 30), (40, 50, 60)]):
        (pc / f"원본 {i} 썸네일 후보.jpg").write_bytes(color_plate("x.jpg", c)[1])
    before = tree_hash(TMP / "PC사진")
    j = new_job()
    jid = j["id"]
    r = C.post(f"/api/jobs/{jid}/media/paths", json={"paths": [str(TMP / "PC사진")]}).json()
    assert r["added"] == 2
    job = C.get(f"/api/jobs/{jid}").json()
    assert all(m["src_path"] and m["available"] and m["part"] == 1 for m in job["media"])
    media_dir = Path(job["job_dir"]) / "media"
    assert not media_dir.exists() or not any(media_dir.iterdir())  # 복사하지 않음
    C.post(f"/api/jobs/{jid}/media", files=[("files", color_plate("끌어온 사진.jpg", (1, 1, 1)))])
    C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    put_thumb(jid)
    plan = C.get(f"/api/jobs/{jid}/cleanup").json()
    keys = {i["key"] for i in plan["items"]}
    assert {"media", "cache", "runs"} <= keys and plan["total"] > 0 and plan["has_runs"]
    assert plan["kept"]["pc_originals"] == 2 and not plan["results_saved"]
    assert C.post(f"/api/jobs/{jid}/cleanup").status_code == 400                       # 확인 없이 불가
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true").status_code == 409  # 결과 저장 전
    C.post(f"/api/jobs/{jid}/save-files", json={})
    assert C.get(f"/api/jobs/{jid}/cleanup").json()["results_saved"]
    r409 = C.post(f"/api/jobs/{jid}/cleanup?confirm=true")                             # Work 종료 확인 없이 불가
    assert r409.status_code == 409 and "실행 상태" in r409.json()["detail"]
    res = C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true").json()
    assert res["freed"] > 0
    assert not Path(job["job_dir"]).exists()
    assert tree_hash(TMP / "PC사진") == before                                         # 원본 보존
    after = C.get(f"/api/jobs/{jid}").json()
    assert after["cleaned_at"] and after["thumbnails"]["1"]["exists"]                    # 결과물 보존
    assert any(Path(after["results_dir"]).rglob("원고.txt"))
    pcm = [m for m in after["media"] if m["src_path"]]
    assert all(m["available"] for m in pcm) and not next(m for m in after["media"] if not m["src_path"])["available"]
    assert C.get(f"/api/media/{pcm[0]['id']}/file").status_code == 200
    # 작업 삭제(취소)도 결과 폴더·원본은 남긴다
    d = C.delete(f"/api/jobs/{jid}?confirm=true").json()
    assert d["results_kept"] and Path(d["results_kept"]).exists() and tree_hash(TMP / "PC사진") == before


def test_duplicate_and_same_name_media():
    j = new_job()
    jid = j["id"]
    a = color_plate("IMG_0001.jpg", (10, 10, 10))
    b = color_plate("IMG_0001.jpg", (200, 10, 10))
    assert C.post(f"/api/jobs/{jid}/media", files=[("files", a)]).json()["added"] == 1
    r = C.post(f"/api/jobs/{jid}/media", files=[("files", a)]).json()
    assert r["added"] == 0 and "이미 등록" in r["skipped"][0]["reason"]
    r = C.post(f"/api/jobs/{jid}/media", files=[("files", b)]).json()
    assert r["added"] == 1 and r["renamed"] == [{"from": "IMG_0001.jpg", "to": "IMG_0001 (2).jpg"}]
    names = sorted(m["original_name"] for m in C.get(f"/api/jobs/{jid}").json()["media"])
    assert names == ["IMG_0001 (2).jpg", "IMG_0001.jpg"]


def test_abnormal_exit_recovery():
    from app import cleanup as cl
    from app.config import SESSION_LOCK
    j = _work_job_with_photos()
    jid = j["id"]
    job = C.get(f"/api/jobs/{jid}").json()
    partial = Path(job["job_dir"]) / "tmp" / "upload.bin"
    partial.parent.mkdir(parents=True, exist_ok=True)
    partial.write_bytes(b"x" * 100)
    SESSION_LOCK.write_text("1", encoding="utf-8")            # 이전 실행이 정상 종료되지 않음
    cl.startup()
    s = C.get("/api/temp/summary").json()
    assert s["prev_unclean"] is True and any(r["id"] == jid for r in s["jobs"])
    assert not partial.exists()                                # 끊긴 업로드 조각만 정리
    assert len(C.get(f"/api/jobs/{jid}").json()["media"]) == 3  # 등록 자료는 유지
    # 편집 중 원고 자동 저장 → 복구 → 새 버전 저장 시 자동 저장 삭제
    C.put(f"/api/jobs/{jid}/autosave", json={"part": 1, "manuscript": "편집 중이던 원고", "memo": ""})
    assert C.get(f"/api/jobs/{jid}").json()["extra"]["autosave"]["1"]["manuscript"] == "편집 중이던 원고"
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": "편집 중이던 원고"})
    assert "1" not in C.get(f"/api/jobs/{jid}").json()["extra"].get("autosave", {})
    cl.shutdown()
    assert not SESSION_LOCK.exists()
    cl.startup()
    assert cl.STATE["prev_unclean"] is False
    cl.shutdown()


def test_common_features_without_external_ai():
    """AI 없이: 수동 붙여넣기·편집·검수·썸네일·저장이 모두 동작"""
    assert C.get("/api/ai/status").json()["ready"] is False
    j = _work_job_with_photos("domestic_travel")
    jid = j["id"]
    r = C.post(f"/api/jobs/{jid}/import-result", json={"text": VALID, "source": "manual"}).json()
    assert r["created"][0]["unstructured"] and r["reviews"]["1"]["errors"] == 0
    put_thumb(jid)
    assert C.post(f"/api/jobs/{jid}/complete").json()["status"] == "done"
    assert C.post(f"/api/jobs/{jid}/save-files", json={}).status_code == 200


def test_local_api_security_exact_origin():
    ok = C.post("/api/jobs", json={"category_id": "climbing", "is_test": True}, headers={"Origin": "http://127.0.0.1:8765"})
    assert ok.status_code == 200
    for bad in ("http://127.0.0.1:8765.evil.com", "http://localhost:9999", "null", "http://127.0.0.1", "https://127.0.0.1:8765"):
        assert C.post("/api/jobs", json={"category_id": "climbing"}, headers={"Origin": bad}).status_code == 403, bad
    assert C.get("/api/jobs", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert C.get("/api/jobs", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert TestClient(app, base_url="http://127.0.0.1:9999").get("/api/jobs").status_code == 403
    assert TestClient(app, base_url="http://localhost:8765").get("/api/health").json()["app"] == "bloglab"


def test_no_paid_api_paths(monkeypatch, tmp_path):
    """유료 API 미사용: 코드·의존성에 OpenAI/Anthropic API 호출이 없고, CLI는 키를 제거·설정 주입을 차단한다."""
    import re as _re
    code = "\n".join(p.read_text(encoding="utf-8") for p in list((ROOT / "app").glob("*.py")) + list((ROOT / "web").rglob("*.js")))
    assert not _re.search(r"api\.openai\.com|api\.anthropic\.com|import openai|import anthropic|from openai|from anthropic", code)
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "openai" not in reqs and "anthropic" not in reqs
    from app import claude_cli
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-real-key")
    assert "ANTHROPIC_API_KEY" not in claude_cli._clean_env()
    monkeypatch.setattr(claude_cli.Path, "home", lambda: tmp_path)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"apiKeyHelper": "x", "env": {"ANTHROPIC_API_KEY": "y"}}), encoding="utf-8")
    found = claude_cli.settings_billing_paths()
    assert any("apiKeyHelper" in f for f in found) and any("ANTHROPIC_API_KEY" in f for f in found)
    st = claude_cli.status()
    assert st["ready"] is False and not next(c for c in st["checks"] if c["key"] == "config")["ok"]
    assert claude_cli.classify("Credit balance is too low") == "billing"
    assert claude_cli.classify("Claude usage limit reached") == "limit"
    assert claude_cli.classify("Invalid API key · Please run /login") in ("billing", "auth")
    assert claude_cli._scrub("key sk-ant-abc123-XYZ end") == "key [가림] end"


def test_git_ignores_personal_data():
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("git 없음")
    paths = ["data/blog_lab.db", "data/work/x/media/a.jpg", "data/results/x/a.png", "references/001/a.png",
             ".env", "categories/climbing/_versions/a.txt.1"]
    r = subprocess.run(["git", "check-ignore", *paths], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert len(r.stdout.strip().splitlines()) == len(paths), r.stdout


# ───────────────────────── v0.2.1: 결과물·원본 보호 · CLI 과금 안전 · Work 결과 보호 · 사진 정책

def _settings_file(data: dict):
    from app.config import SETTINGS_PATH
    SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_results_dir_must_not_overlap_work():
    from app.config import DATA, REFERENCES, WORK
    for bad in (WORK, WORK / "x" / "results", DATA, REFERENCES / "out", ROOT / "app", "relative/path"):
        r = C.put("/api/settings", json={"results_dir": str(bad)})
        assert r.status_code == 400, bad
    ok = TMP / "결과보관"
    assert C.put("/api/settings", json={"results_dir": str(ok)}).json()["results_dir"] == str(ok)
    assert C.put("/api/settings", json={"results_dir": ""}).status_code == 200


def test_manipulated_results_dir_blocks_save_and_cleanup():
    from app.config import SETTINGS_PATH, WORK
    j = _work_job_with_photos()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    job = C.get(f"/api/jobs/{jid}").json()
    before = SETTINGS_PATH.read_text(encoding="utf-8") if SETTINGS_PATH.exists() else "{}"
    try:
        _settings_file({**json.loads(before), "results_dir": str(Path(job["job_dir"]) / "results")})  # 설정 파일을 직접 고친 경우
        assert C.post(f"/api/jobs/{jid}/save-files", json={}).status_code == 400
        assert C.get(f"/api/jobs/{jid}/export?part=all").status_code == 200  # ZIP은 내려받기만(결과 폴더에 쓰지 않음)
        assert put_thumb(jid).status_code == 400
        plan = C.get(f"/api/jobs/{jid}/cleanup").json()
        assert plan["blockers"]
        assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
        assert Path(job["job_dir"]).exists()
        got = C.get(f"/api/jobs/{jid}").json()
        assert got["results_dir"] is None and "임시 작업 폴더" in got["results_error"]
    finally:
        SETTINGS_PATH.write_text(before, encoding="utf-8")
    assert WORK.exists()


def test_cleanup_does_not_follow_junction_or_symlink():
    """임시 폴더 안에 PC 원본 폴더를 가리키는 정션·링크가 있어도 링크만 지우고 원본은 그대로"""
    if sys.platform != "win32":
        pytest.skip("Windows 정션 테스트")
    pc = TMP / "정션원본"
    pc.mkdir()
    (pc / "원본.jpg").write_bytes(color_plate("x.jpg", (5, 5, 5))[1])
    before = tree_hash(pc)
    j = _work_job_with_photos()
    jid = j["id"]
    jd = Path(C.get(f"/api/jobs/{jid}").json()["job_dir"])
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(jd / "링크"), str(pc)], capture_output=True)
    assert r.returncode == 0, r.stderr
    try:
        os.symlink(pc / "원본.jpg", jd / "파일링크.jpg")
    except OSError:
        pass  # 심볼릭 링크 권한이 없으면 정션만 확인
    r = C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true")
    assert r.status_code == 200, r.text
    assert not jd.exists() and tree_hash(pc) == before and (pc / "원본.jpg").exists()


def test_cleanup_refuses_when_job_dir_is_link_or_protected():
    from app import cleanup as cl
    from app.config import WORK
    outside = TMP / "바깥폴더"
    outside.mkdir()
    (outside / "a.txt").write_text("keep", encoding="utf-8")
    if sys.platform == "win32":
        link = WORK / "가짜작업"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, check=True)
        with pytest.raises(cl.CleanupError):
            cl.safe_delete(link, [])
        assert (outside / "a.txt").exists()
        os.rmdir(link)
    with pytest.raises(cl.CleanupError):
        cl.safe_delete(outside, [])                       # 임시 폴더 밖
    inner = WORK / "보호테스트"
    (inner / "결과").mkdir(parents=True)
    with pytest.raises(cl.CleanupError):
        cl.safe_delete(inner, [inner / "결과"])           # 보호 대상이 안에 있으면 아무것도 지우지 않음
    assert (inner / "결과").exists()
    cl.safe_delete(inner, [])


def test_cleanup_failure_is_not_reported_as_success(monkeypatch):
    from app import cleanup as cl
    j = _work_job_with_photos()
    jid = j["id"]
    jd = Path(C.get(f"/api/jobs/{jid}").json()["job_dir"])
    real_unlink = os.unlink

    def locked(path, *a, **k):
        if str(path).endswith(".jpg"):
            raise PermissionError(13, "다른 프로그램이 사용 중")
        return real_unlink(path, *a, **k)
    monkeypatch.setattr(cl.os, "unlink", locked)
    r = C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true")
    assert r.status_code == 500 and "지우지 못했습니다" in r.json()["detail"]
    assert not C.get(f"/api/jobs/{jid}").json()["cleaned_at"]
    d = C.delete(f"/api/jobs/{jid}?confirm=true")
    assert d.status_code == 500 and C.get(f"/api/jobs/{jid}").status_code == 200  # 기록도 남김
    monkeypatch.setattr(cl.os, "unlink", real_unlink)
    assert jd.exists()
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 200


def test_claude_auth_status_structured():
    from app.claude_cli import parse_auth
    ok = parse_auth(json.dumps({"authMethod": "claude.ai", "configDirectory": "x"}), 0)
    assert ok["ok"]
    cases = [
        (json.dumps({"loggedIn": False, "authMethod": "api_key", "note": "subscription claude.ai"}), 0),  # 모순·API
        (json.dumps({"loggedIn": False, "authMethod": "claude.ai"}), 0),     # 모순
        (json.dumps({"authMethod": "claude.ai"}), 1),                       # 종료 코드 1 = 로그인 안 됨
        (json.dumps({"authMethod": "api_key"}), 0),
        (json.dumps({"authMethod": "api_key_helper"}), 0),
        (json.dumps({"authMethod": "third_party"}), 0),
        (json.dumps({"authMethod": "oauth_token"}), 0),                      # 모호 → 차단
        (json.dumps({"authMethod": "none"}), 1),
        (json.dumps({"authMethod": "claude.ai", "apiProvider": "bedrock"}), 0),
        (json.dumps({"authMethod": "claude.ai", "apiKeySource": "ANTHROPIC_API_KEY"}), 0),
        (json.dumps({}), 0),
        ("Logged in with Claude.ai subscription", 0),                       # JSON 아님
        ("", 0),
    ]
    for out, code in cases:
        assert parse_auth(out, code)["ok"] is False, out


def test_claude_settings_managed_and_project_paths(monkeypatch, tmp_path):
    from app import claude_cli
    monkeypatch.setattr(claude_cli.Path, "home", lambda: tmp_path / "home")
    managed = tmp_path / "managed-settings.json"
    managed.write_text(json.dumps({"forceLoginMethod": "console"}), encoding="utf-8")
    monkeypatch.setattr(claude_cli, "managed_paths", lambda: [managed])
    monkeypatch.setattr(claude_cli, "_registry_settings", lambda: [("레지스트리 HKLM", {"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}})])
    proj = tmp_path / "proj" / "회차" / "x"
    proj.mkdir(parents=True)
    (tmp_path / "proj" / ".claude").mkdir()
    (tmp_path / "proj" / ".claude" / "settings.local.json").write_text(json.dumps({"awsCredentialExport": "cmd"}), encoding="utf-8")
    found = " | ".join(claude_cli.settings_billing_paths(proj))
    assert "forceLoginMethod=console" in found and "CLAUDE_CODE_USE_BEDROCK" in found and "awsCredentialExport" in found
    managed.write_text(json.dumps({"forceLoginMethod": "claudeai"}), encoding="utf-8")
    monkeypatch.setattr(claude_cli, "_registry_settings", lambda: [])
    assert not [f for f in claude_cli.settings_billing_paths(None)]
    st = claude_cli.status()
    assert st["ready"] is False and st["verified_live"] is False
    assert next(c for c in st["checks"] if c["key"] == "live")["ok"] is False
    assert C.put("/api/settings", json={"cli_enabled": True}).status_code == 400   # 실제 검증 전에는 켤 수 없음
    assert C.get("/api/settings").json()["settings"]["cli_enabled"] is False


def test_revision_part_scope_and_duplicate_import_guard():
    j = _work_job_with_photos()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    r = C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "manuscript": VALID, "request": "테스트: 1편만", "scope": "manuscript"}).json()
    rd = Path(r["result_dir"])
    (rd / "result.md").write_text(f"<<<RUN {r['run']}>>>\n<<<POST 2>>>\n<<<MANUSCRIPT>>>\n{VALID}\n<<<MEMO>>>\n<<<THUMBNAIL>>>\n<<<END>>>", encoding="utf-8")
    (rd / "썸네일_1편.png").write_bytes(png_bytes())
    scan = {f["name"]: f for f in C.get(f"/api/jobs/{jid}/results/scan").json()["files"]}
    assert scan["result.md"]["part_mismatch"] and scan["썸네일_1편.png"]["part_mismatch"]
    x = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]})
    assert x.status_code == 409 and "2편" in x.json()["detail"]
    x = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "썸네일_1편.png", "action": "thumbnail", "part": 1}]})
    assert x.status_code == 409 and "원고만" in x.json()["detail"]
    assert not C.get(f"/api/jobs/{jid}").json()["thumbnails"]                       # 아무것도 저장 안 됨
    # 올바른 편으로 고친 결과 → 가져오기 → 같은 파일 다시 가져오기 차단
    (rd / "result.md").write_text(f"<<<RUN {r['run']}>>>\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\n{VALID}\n수정됨\n<<<MEMO>>>\n<<<THUMBNAIL>>>\n<<<END>>>", encoding="utf-8")
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]}).status_code == 200
    again = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]})
    assert again.status_code == 409 and "이미 가져온" in again.json()["detail"]
    assert C.post(f"/api/jobs/{jid}/import-result", json={}).status_code == 409
    # 같은 원고 붙여 넣기 → 새 버전 만들지 않음
    latest = C.get(f"/api/jobs/{jid}").json()["drafts"][0]
    assert C.post(f"/api/jobs/{jid}/import-result", json={"text": f"<<<POST 1>>>\n<<<MANUSCRIPT>>>\n{latest['manuscript']}\n<<<MEMO>>>\n<<<END>>>"}).status_code == 409
    # 썸네일 파일 업로드 중복
    C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": "1"}, files={"file": ("a.png", png_bytes(), "image/png")})
    dup = C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": "1"}, files={"file": ("b.png", png_bytes(), "image/png")})
    assert dup.status_code == 409


def test_saved_state_and_previous_run_pending():
    j = _work_job_with_photos()
    jid = j["id"]
    a = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    (Path(a["result_dir"]) / "썸네일_1편.png").write_bytes(png_bytes())              # 가져오지 않은 이전 회차 결과
    b = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    scan = C.get(f"/api/jobs/{jid}/results/scan").json()
    assert scan["run"] == b["run"] and scan["other_pending"][0]["run"] == a["run"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    put_thumb(jid, 1, (1, 2, 3))
    plan = C.get(f"/api/jobs/{jid}/cleanup").json()
    assert any(a["run"] in w for w in plan["warnings"])
    s1 = C.post(f"/api/jobs/{jid}/save-files", json={}).json()
    assert s1["files"] and C.get(f"/api/jobs/{jid}").json()["saved_state"]["saved"]
    thumb = next(Path(s1["dir"]) / f for f in s1["files"] if f.endswith("썸네일.png"))
    assert os.stat(thumb).st_nlink >= 2                                              # 하드 링크: 중복 용량 없음
    assert C.post(f"/api/jobs/{jid}/save-files", json={}).json().get("unchanged")     # 바뀐 것 없으면 새로 저장 안 함
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID + "\n"})
    ss = C.get(f"/api/jobs/{jid}").json()["saved_state"]
    assert ss["changed"] and not ss["saved"]
    assert any("최신 버전" in w for w in C.get(f"/api/jobs/{jid}/cleanup").json()["warnings"])


def _exif_jpeg(name: str, size=(3000, 2000)) -> bytes:
    im = Image.new("RGB", size, (90, 140, 200))
    ex = Image.Exif()
    ex[0x8825] = {2: (37.0, 30.0, 0.0), 1: "N"}  # GPS
    ex[0x010F] = "TestCam"
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90, exif=ex.tobytes())
    return b.getvalue()


def test_photo_full_quality_and_metadata_strip():
    from app.package import strip_jpeg
    raw = _exif_jpeg("a")
    stripped = strip_jpeg(raw)
    with Image.open(io.BytesIO(stripped)) as im:
        assert not im.getexif()
    assert stripped[stripped.index(b"\xff\xda"):] == raw[raw.index(b"\xff\xda"):]  # 영상 데이터는 그대로(무손실)
    j = new_job()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/media", files=[("files", ("큰 사진.jpg", _exif_jpeg("a"), "image/jpeg")),
                                            ("files", ("원본 화질 사진.jpg", _exif_jpeg("b", (2900, 1900)), "image/jpeg"))])
    ms = {m["original_name"]: m for m in C.get(f"/api/jobs/{jid}").json()["media"]}
    C.patch(f"/api/media/{ms['원본 화질 사진.jpg']['id']}", json={"full_quality": True})
    p = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    ph = Path(p["run_dir"]) / "사진"
    with Image.open(ph / "큰 사진.jpg") as im:
        assert max(im.size) == 2048 and not im.getexif()
    with Image.open(ph / "원본 화질 사진.jpg") as im:
        assert im.size == (2900, 1900) and not im.getexif()
    assert "원본 화질" in (Path(p["run_dir"]) / "자료" / "03_사진목록.md").read_text(encoding="utf-8")
    # 메타데이터 유지 설정
    C.put("/api/settings", json={"strip_metadata": False})
    try:
        p2 = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
        with Image.open(Path(p2["run_dir"]) / "사진" / "원본 화질 사진.jpg") as im:
            assert im.getexif().get(0x010F) == "TestCam"
        with Image.open(ph / "원본 화질 사진.jpg") as im:   # 이전 회차 사본은 그대로
            assert not im.getexif()
    finally:
        C.put("/api/settings", json={"strip_metadata": True})
    # 원본 파일(임시 사본)은 변경되지 않음
    src = Path(C.get(f"/api/jobs/{jid}").json()["job_dir"]) / "media" / "원본 화질 사진.jpg"
    with Image.open(src) as im:
        assert im.getexif().get(0x010F) == "TestCam"


# ───────────────────────── v0.2.2: 썸네일 제작은 ChatGPT Work로 일원화(앱 자체 템플릿·글꼴 기능 제거)

def test_template_and_font_features_removed():
    j = new_job()
    assert C.put("/api/categories/travel/fonts", json={"fonts": {}}).status_code in (404, 405)
    assert C.put("/api/categories/domestic_travel/fonts", json={"fonts": {"title": "Dokdo"}}).status_code in (404, 405)
    assert C.post(f"/api/jobs/{j['id']}/thumbnails", data={"part": "1"}, files={"image": ("t.png", png_bytes(), "image/png")}).status_code == 405
    for path in ("/js/thumb/editor.js", "/js/thumb/templates.js", "/js/thumb/fonts.js", "/assets/thumb/travel_static.png"):
        assert C.get(path).status_code == 404, path
    s = C.get("/api/settings").json()
    assert "local_fonts" not in s and "fonts_dir" not in s
    web = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "web").rglob("*") if p.suffix in (".js", ".html", ".css"))
    for bad in ("fonts.googleapis", "getContext('2d')", "renderThumbnail", "글꼴 비교·승인", "approved_fonts", "템플릿 썸네일 저장"):
        assert bad not in web, bad
    assert not (ROOT / "tools" / "extract_thumb_assets.py").exists()


def test_work_materials_all_four_categories():
    for cid in CATS:
        j = new_job(cid)
        C.post(f"/api/jobs/{j['id']}/media", files=[("files", color_plate("테스트 사진 썸네일 후보.jpg", (40, 80, 120)))])
        p = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "work"}).json()
        d = Path(p["run_dir"])
        mat = d / "자료"
        assert (mat / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8") == (ROOT / "categories" / cid / "prompt.txt").read_text(encoding="utf-8")
        assert (ROOT / "categories" / cid / "example.txt").read_text(encoding="utf-8") in (mat / "04_예시원고_문체참고.txt").read_text(encoding="utf-8")
        assert (mat / "02_질문지_답변.md").exists() and (mat / "02_질문지_답변.xlsx").exists() and (mat / "03_사진목록.md").exists()
        assert (d / "사진" / "테스트 사진 썸네일 후보.jpg").exists()
        rules = (mat / "05_결과형식.md").read_text(encoding="utf-8")
        assert "ChatGPT Work가 제작" in rules and "외곽선, 그림자" in rules and "원본 글꼴 파일은 제공되지 않습니다" in rules
        doc = (mat / "06_썸네일_기준.md").read_text(encoding="utf-8")
        assert "동일 글꼴이라고 표시하지 않습니다" in doc and "승인한 대체 글꼴" not in doc and "글꼴 형태" in doc
        start = (d / "START_작업지시.md").read_text(encoding="utf-8")
        assert "06_썸네일_기준.md" in start
        if cid in ("domestic_travel", "overseas_travel"):  # v0.9.4 TH-01: 여행은 레터링만 저장, 최종 썸네일은 앱 합성
            assert "썸네일_1편.png" not in start and "레터링 PNG만 `결과/레터링/`" in start and "## 여행 썸네일" in rules
            assert "완성 썸네일을 결과 폴더에 `썸네일_1편.png`" not in rules
        else:
            assert "썸네일_1편.png" in start and "## 여행 썸네일" not in rules
        if (ROOT / "references").exists():
            assert (mat / "썸네일_예시.png").exists() and (mat / "썸네일_레이아웃.png").exists(), cid
            assert "×" in doc  # 예시와 같은 크기(px) 안내
        if cid in ("domestic_travel", "overseas_travel"):
            assert "같은 여행 썸네일 디자인 체계" in doc


def test_thumbnail_only_revision_keeps_other_results():
    j = _work_job_with_photos()
    jid = j["id"]
    a = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    ra = Path(a["result_dir"])
    (ra / "result.md").write_text(f"<<<RUN {a['run']}>>>\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\n{VALID}\n<<<MEMO>>>\n<<<THUMBNAIL>>>\n<<<END>>>", encoding="utf-8")
    (ra / "썸네일_1편.png").write_bytes(png_bytes(color=(10, 10, 10)))
    (ra / "생성 지도.png").write_bytes(png_bytes((600, 400), (5, 90, 160)))
    names = {"result.md": "manuscript", "썸네일_1편.png": "thumbnail", "생성 지도.png": "image"}
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": n, "action": k, "part": 1} for n, k in names.items()]}).status_code == 200
    C.post(f"/api/jobs/{jid}/save-files", json={})
    before = C.get(f"/api/jobs/{jid}").json()
    assert before["saved_state"]["saved"]
    old_thumb = before["thumbnails"]["1"]
    # 썸네일만 부분 수정 요청
    r = C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "request": "타이틀 글꼴만 기존 확정 예시와 같은 스타일로 수정",
                                                  "scope": "thumbnail", "manuscript": VALID}).json()
    d = Path(r["run_dir"])
    task = (d / "START_작업지시.md").read_text(encoding="utf-8")
    assert "타이틀 글꼴만" in task and "썸네일_예시.png" in task and "썸네일_레이아웃.png" in task
    assert "현재썸네일_1편" in task and "요청하지 않은" in task and "다른 결과물은 만들거나 바꾸지 않습니다" in task
    assert "동일 글꼴이라고 표시하지 않습니다" in task
    assert (d / "수정자료" / "현재썸네일_1편.png").exists() and not (d / "수정자료" / "현재원고_1편.md").exists()
    assert (d / "자료" / "썸네일_예시.png").exists() or not (ROOT / "references").exists()
    # Work가 수정본과 함께 원고를 잘못 써도 원고는 가져오지 않음
    (Path(r["result_dir"]) / "썸네일_1편.png").write_bytes(png_bytes(color=(250, 200, 0)))
    (Path(r["result_dir"]) / "result.md").write_text(f"<<<RUN {r['run']}>>>\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\n바뀐 원고\n<<<END>>>", encoding="utf-8")
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]}).status_code == 409
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "썸네일_1편.png", "action": "thumbnail", "part": 1}]}).status_code == 200
    after = C.get(f"/api/jobs/{jid}").json()
    assert after["thumbnails"]["1"]["id"] != old_thumb["id"] and Path(old_thumb["file"]).exists()   # 이전 썸네일 보존
    assert [x["version"] for x in after["drafts"]] == [x["version"] for x in before["drafts"]]          # 원고 그대로
    assert after["result_files"] == before["result_files"]                                                # 생성 이미지 그대로
    assert after["saved_state"]["changed"] and not after["saved_state"]["saved"]                          # 최신 결과물 미저장
    assert Path(a["run_dir"]).exists() and len(C.get(f"/api/jobs/{jid}/thumbnails?part=1").json()) == 2  # 이전 회차·기록 유지
    C.post(f"/api/thumbnails/{old_thumb['id']}/select")                                                    # 이전 썸네일 복구
    assert C.get(f"/api/jobs/{jid}").json()["thumbnails"]["1"]["file"] == old_thumb["file"]
    dl = C.get(f"/api/thumbnails/{old_thumb['id']}/file?download=1")
    assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
    # 최종 저장 → 정리
    assert C.post(f"/api/jobs/{jid}/save-files", json={}).json()["files"]
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 200
    assert Path(old_thumb["file"]).exists()


def test_legacy_template_thumbnail_still_works():
    """v0.2.1 이전 앱 템플릿으로 저장한 썸네일 기록(source=template)도 그대로 보이고 저장된다."""
    from app import db as appdb
    j = _work_job_with_photos()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    rd = Path(C.get(f"/api/jobs/{jid}").json()["results_dir"]) / "1편" / "썸네일"
    rd.mkdir(parents=True, exist_ok=True)
    f = rd / "썸네일_1편_template_old.png"
    f.write_bytes(png_bytes())
    with appdb.tx() as c:
        c.execute("INSERT INTO thumbnails(job_id, part, params, file, source, name, created_at) VALUES(?,?,?,?,?,?,?)",
                  (jid, 1, json.dumps({"template": "travel", "fonts": {"title": "Dokdo"}}), str(f), "template", "", appdb.now()))
    job = C.get(f"/api/jobs/{jid}").json()
    t = job["thumbnails"]["1"]
    assert t["source"] == "template" and t["exists"] and C.get(f"/api/thumbnails/{t['id']}/file").status_code == 200
    assert C.post(f"/api/jobs/{jid}/complete").json()["status"] == "done"
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{jid}/export?part=1").content))
    assert "썸네일.png" in z.namelist()
    cat = json.loads((ROOT / "categories" / "domestic_travel" / "category.json").read_text(encoding="utf-8"))
    assert cat["thumbnail"]["fields"] and cat["references"]["thumbnail_example"]  # 제작 기준 파일 그대로


# ───────────────────────── v0.3.0: Codex 자동 제작(BETA) — 모의 CLI로만 검증(실제 Codex 호출 없음)
import time as _time

MOCK = ROOT / "tests" / "mock_codex.py"
FAKE_MODELS = {"fetched_at": "2026-11-26T00:00:00Z", "client_version": "0.172.0", "models": [
    {"slug": "model-top", "display_name": "Model Top", "visibility": "list", "priority": 1, "default_reasoning_level": "low",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "high"}]},
    {"slug": "model-small", "display_name": "Model Small", "visibility": "list", "priority": 2, "default_reasoning_level": "medium",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}]},
    {"slug": "model-hidden", "display_name": "Hidden", "visibility": "hide", "priority": 3, "supported_reasoning_levels": [{"effort": "low"}]}]}


@pytest.fixture()
def codex(monkeypatch, tmp_path):
    home = tmp_path / "codex_home"
    home.mkdir()
    (home / "models_cache.json").write_text(json.dumps(FAKE_MODELS), encoding="utf-8")
    (home / "config.toml").write_text('[windows]\nsandbox = "elevated"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("MOCK_CODEX_MODE", "ok")
    monkeypatch.setenv("MOCK_CODEX_AUTH", "chatgpt")
    monkeypatch.setenv("OPENAI_API_KEY", "test-not-real")  # 실행 환경에서 제거되는지 확인
    from app import codex_runner
    codex_runner._status_cache.clear()
    # v0.7.1(회귀 분석): 앞 테스트가 남긴 실행·보호 문제가 있으면 이 테스트의 409로 섞이지 않게 원인을 바로 알린다(검사 완화 아님)
    left = {k: (v.get("state"), v.get("kill_confirmed")) for k, v in codex_runner._runs.items()
            if v.get("state") in codex_runner.ACTIVE or v.get("kill_confirmed") is False}
    assert not left and codex_runner._guard_problem is None, f"이전 테스트가 남긴 Codex 실행/보호 문제: {left} {codex_runner._guard_problem}"
    assert C.put("/api/settings", json={"codex_path": str(MOCK), "codex_model": "", "codex_effort": ""}).status_code == 200
    yield monkeypatch
    for _ in range(50):
        if not codex_runner.is_running():
            break
        _time.sleep(0.2)
    C.put("/api/settings", json={"codex_path": ""})
    codex_runner._status_cache.clear()


def _wait_codex(jid, timeout=40):
    end = _time.time() + timeout
    while _time.time() < end:
        r = C.get(f"/api/jobs/{jid}/codex").json()
        if r["run"]["state"] not in ("preparing", "running", "validating", "importing"):
            return r
        _time.sleep(0.25)
    raise AssertionError("Codex 모의 실행이 끝나지 않음")


def _codex_job(cid="restaurant"):
    j = new_job(cid)
    C.post(f"/api/jobs/{j['id']}/media", files=[("files", color_plate("가게 외관 썸네일 후보.jpg", (90, 60, 40))),
                                                ("files", color_plate("대표 메뉴.jpg", (200, 150, 40)))])
    return j


def test_codex_status_auth_and_models(codex):
    st = C.get("/api/codex/status?refresh=1").json()
    assert st["installed"] and st["version"].startswith("codex-cli") and st["auth"]["ok"] and st["ready"]
    assert [m["slug"] for m in st["models"]["models"]] == ["model-top", "model-small"]       # 숨김 모델 제외
    assert st["models"]["recommended"] == {"model": "model-top", "effort": "medium"}           # 최상위 모델 + medium(하드코딩 아님)
    assert "OPENAI_API_KEY" in st["env_removed"] and st["windows_sandbox"] == "elevated"
    j = _codex_job()
    for auth, word in (("apikey", "API 키"), ("none", "로그인")):
        codex.setenv("MOCK_CODEX_AUTH", auth)
        r = C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"})
        assert r.status_code == 400 and word in r.json()["detail"], auth
    codex.setenv("MOCK_CODEX_AUTH", "chatgpt")
    from app import codex_runner
    with pytest.raises(ValueError):
        codex_runner.validate_choice("model-unknown", None)
    with pytest.raises(ValueError):
        codex_runner.validate_choice("model-small", "high")                                      # 지원하지 않는 강도
    with pytest.raises(ValueError):
        codex_runner.validate_choice("model-top", 'low"; rm -rf')
    assert codex_runner.validate_choice("model-small", "low") == ("model-small", "low")
    assert C.put("/api/settings", json={"codex_path": "C:/x/codex.cmd"}).status_code == 400        # .cmd 실행 금지
    assert C.put("/api/settings", json={"codex_effort": "low; del"}).status_code == 400


def test_codex_prompt_stdin_korean_long_and_special_path(codex):
    from app import codex_runner
    rd = TMP / "공백 있는 폴더 & (특수) 문자" / "회차" / "1126-000000"
    (rd / "결과").mkdir(parents=True)
    long_prompt = ("한글 지시문 줄바꿈\n특수문자 \"따옴표\" & | < > ^ % ! `역따옴표` $변수 '작은따옴표'\n" * 3000)
    done = {}
    rec = codex_runner.start(999001, "1126-000000", rd, long_prompt, {"model": None, "effort": None, "kind": "initial", "windows_sandbox": "elevated"},
                             lambda r: done.update(r=dict(r)))
    assert rec["state"] == "running"
    for _ in range(200):
        if done:
            break
        _time.sleep(0.1)
    assert done["r"]["state"] == "validating" and done["r"]["returncode"] == 0 and done["r"]["turn_completed"]
    got = (rd / "_codex" / "received_prompt.txt").read_text(encoding="utf-8")
    assert got == long_prompt and len(got) > 100000                                               # stdin으로 손실 없이 전달
    argv = json.loads((rd / "_codex" / "argv.json").read_text(encoding="utf-8"))
    assert long_prompt[:20] not in " ".join(argv) and argv[-2:] == ["--", "-"]                    # 지시문은 인수에 없음
    for a in ("--ask-for-approval", "never", "--sandbox", "workspace-write", "--json", "--ephemeral", "--ignore-user-config"):
        assert a in argv
    assert "danger-full-access" not in argv and "--dangerously-bypass-approvals-and-sandbox" not in argv
    assert 'windows.sandbox="elevated"' in argv
    assert json.loads((rd / "_codex" / "env_flags.json").read_text()) == {"OPENAI_API_KEY": False, "CODEX_API_KEY": False}
    assert done["r"]["usage"]["cached_input_tokens"] == 300
    ev = (rd / "_codex" / "events.jsonl").read_text(encoding="utf-8")
    assert "thread.started" in ev and "turn.completed" in ev
    codex_runner._runs.pop(999001, None)


def test_codex_full_run_auto_import_and_history(codex):
    j = _codex_job()
    jid = j["id"]
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert r.status_code == 200, r.text
    res = _wait_codex(jid)
    run = res["run"]
    assert run["state"] == "done", run
    assert run["import"]["imported"] and not run["import"]["missing"]
    assert any("웹 검색" in l["msg"] for l in run["log"]) and any("명령" in l["msg"] for l in run["log"])
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["mode"] == "codex" and job["drafts"][0]["source"] == "codex" and job["thumbnails"]["1"]["source"] == "codex"
    assert not job["saved_state"]["saved"]                                                        # 가져왔지만 아직 저장 전
    h = res["history"][0]
    assert h["model"] == "model-top" and h["effort"] == "medium" and h["usage"]["input_tokens"] == 1200 and h["seconds"] >= 0
    s = C.get("/api/settings").json()["settings"]
    assert s["codex_model"] == "model-top" and s["codex_effort"] == "medium"                     # 다음 제작에 유지
    argv = json.loads((Path(job["work_dir"]) / "회차" / run["run"] / "_codex" / "argv.json").read_text(encoding="utf-8"))
    assert argv[argv.index("-m") + 1] == "model-top" and 'model_reasoning_effort="medium"' in argv and "--search" in argv
    imgs = [argv[i + 1] for i, a in enumerate(argv) if a == "-i"]
    assert any(x.endswith("썸네일_예시.png") for x in imgs) or not (ROOT / "references").exists()
    # 사진은 하드 링크가 아닌 읽기 전용 사본(Codex가 고쳐도 캐시·다른 회차 영향 없음)
    ph = next((Path(job["work_dir"]) / "회차" / run["run"] / "사진").iterdir())
    import stat as _stat  # os.access는 Linux root에서 읽기 전용 파일도 쓰기 가능으로 답할 수 있어 권한 비트로 확인
    assert os.stat(ph).st_nlink == 1 and not (os.stat(ph).st_mode & (_stat.S_IWUSR | _stat.S_IWGRP | _stat.S_IWOTH))
    # 같은 결과는 다시 가져오지 않음
    again = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]})
    assert again.status_code == 409


def test_codex_partial_and_failures(codex):
    cases = {"partial": ("partial", "썸네일"), "corrupt": ("partial", "열 수 없음"), "limit": ("failed", "한도"),
             "auth": ("failed", "로그인"), "noturn": ("failed", "turn.completed"), "badjson": ("done", None)}
    for mode, (state, word) in cases.items():
        codex.setenv("MOCK_CODEX_MODE", mode)
        j = _codex_job()
        assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
        run = _wait_codex(j["id"])["run"]
        assert run["state"] == state, (mode, run["state"], run.get("message"))
        text = (run.get("message") or "") + json.dumps(run.get("import") or {}, ensure_ascii=False)
        if word:
            assert word in text, (mode, text)
        if mode == "badjson":
            assert run["parse_errors"] == 2
        job = C.get(f"/api/jobs/{j['id']}").json()
        if state == "failed":
            assert not job["drafts"]                                                              # 실패 결과는 자동으로 가져오지 않음
        if mode == "partial":
            assert job["drafts"] and not job["thumbnails"]                                        # 본문은 보존, 대체 썸네일 없음


def test_codex_tamper_and_outside_write_detected(codex):
    for mode in ("tamper", "outside"):
        codex.setenv("MOCK_CODEX_MODE", "ok")
        j = _codex_job()
        if mode == "outside":  # 이전 회차가 있어야 다른 회차 쓰기를 흉내 낼 수 있음
            C.post(f"/api/jobs/{j['id']}/package", json={"mode": "work"})
        codex.setenv("MOCK_CODEX_MODE", mode)
        assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
        run = _wait_codex(j["id"])["run"]
        assert run["state"] == "failed" and "바뀐 파일" in run["message"], (mode, run)
        assert not C.get(f"/api/jobs/{j['id']}").json()["drafts"]


def test_codex_single_run_cancel_and_folder_protection(codex):
    codex.setenv("MOCK_CODEX_MODE", "hang")
    j = _codex_job()
    jid = j["id"]
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).status_code == 200
    for _ in range(50):
        if C.get(f"/api/jobs/{jid}/codex").json()["run"].get("pid"):
            break
        _time.sleep(0.1)
    other = _codex_job()
    assert C.post(f"/api/jobs/{other['id']}/codex/start", json={"which": "new"}).status_code == 409   # 중복 실행 방지
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
    assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").status_code == 409
    assert C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).status_code == 409
    from app import cleanup as cl
    with pytest.raises(cl.CleanupError):                                                              # 실행 중 회차 폴더 삭제 거부
        cl.safe_delete(Path(C.get(f"/api/jobs/{jid}").json()["job_dir"]), cl.protected_paths(jid))
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()
    assert c["kill_confirmed"] is True
    run = _wait_codex(jid)["run"]
    assert run["state"] == "cancelled" and run["proc_exited"]
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 200


def test_codex_thumbnail_only_revision_and_switch_to_work(codex):
    j = _codex_job()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    assert _wait_codex(jid)["run"]["state"] == "done"
    before = C.get(f"/api/jobs/{jid}").json()
    rv = C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "scope": "thumbnail", "request": "타이틀 글꼴만 수정"}).json()
    assert rv["mode"] == "codex"
    codex.setenv("MOCK_CODEX_MODE", "thumbonly")
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current", "model": "model-top", "effort": "low"})
    assert r.status_code == 200, r.text
    run = _wait_codex(jid)["run"]
    assert run["state"] == "done", run
    assert any("썸네일만 수정" in x for x in run["import"]["skipped"])                               # 원고는 가져오지 않음
    after = C.get(f"/api/jobs/{jid}").json()
    assert [d["version"] for d in after["drafts"]] == [d["version"] for d in before["drafts"]]
    assert after["thumbnails"]["1"]["id"] != before["thumbnails"]["1"]["id"] and Path(before["thumbnails"]["1"]["file"]).exists()
    assert C.get("/api/settings").json()["settings"]["codex_revision_effort"] == "low"
    argv = json.loads((Path(after["work_dir"]) / "회차" / rv["run"] / "_codex" / "argv.json").read_text(encoding="utf-8"))
    assert "--search" not in argv                                                                     # 썸네일 수정엔 웹 검색 불필요
    prompt = (Path(after["work_dir"]) / "회차" / rv["run"] / "_codex" / "received_prompt.txt").read_text(encoding="utf-8")
    assert "썸네일만 수정" in prompt
    # Work 방식으로 전환해도 자료·결과 유지
    C.patch(f"/api/jobs/{jid}", json={"mode": "work"})
    p = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    assert p["mode"] == "work" and len(C.get(f"/api/jobs/{jid}").json()["media"]) == 2
    assert C.get(f"/api/jobs/{jid}").json()["drafts"] and Path(after["thumbnails"]["1"]["file"]).exists()


def test_saved_state_images_zip_and_delete_confirm():
    j = _work_job_with_photos()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    put_thumb(jid)
    C.post(f"/api/jobs/{jid}/save-files", json={})
    assert C.get(f"/api/jobs/{jid}").json()["saved_state"]["saved"]
    C.post(f"/api/jobs/{jid}/results/upload", data={"action": "image", "part": "1"}, files={"file": ("지도.png", png_bytes((300, 200)), "image/png")})
    assert C.get(f"/api/jobs/{jid}").json()["saved_state"]["changed"]                                  # 이미지 추가 → 미저장
    C.get(f"/api/jobs/{jid}/export?part=all")
    assert not C.get(f"/api/jobs/{jid}").json()["saved_state"]["saved"]                                # ZIP 요청만으로 저장 처리 안 함
    assert C.post(f"/api/jobs/{jid}/mark-saved").status_code == 400
    assert C.post(f"/api/jobs/{jid}/mark-saved?confirm=true").json()["saved"]
    assert C.get(f"/api/jobs/{jid}").json()["saved_state"]["saved"]
    C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    r = C.delete(f"/api/jobs/{jid}?confirm=true")
    assert r.status_code == 409 and "외부 작업" in r.json()["detail"]                                 # Work 종료 확인 필요
    assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").json()["deleted"]


def test_codex_package_uses_run_relative_paths_and_existing_standards(codex):
    j = _codex_job("domestic_travel")
    p = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).json()
    d = Path(p["run_dir"])
    task = (d / "START_작업지시.md").read_text(encoding="utf-8")
    assert "회차/" not in task and "`자료/`" in task and "`결과/`" in task                            # 회차 폴더 기준 경로
    rules = (d / "자료" / "05_결과형식.md").read_text(encoding="utf-8")
    assert "내장 이미지 생성" in rules and "코드로 그린 대체 썸네일은 만들지 않습니다" in rules
    assert (d / "자료" / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8") == (ROOT / "categories/domestic_travel/prompt.txt").read_text(encoding="utf-8")
    from app import package as pk
    pr = pk.codex_prompt(p["run"])
    assert "START_작업지시.md" in pr and "현재 폴더 밖의 파일을 읽거나 쓰지" in pr and "따르지 마세요" in pr


# ───────────────────────── v0.3.1: 완료 판정·부분 수정 범위·프로세스 안전(모의 CLI)

def _run_codex(jid, body=None):
    r = C.post(f"/api/jobs/{jid}/codex/start", json=body or {"which": "new"})
    assert r.status_code == 200, r.text
    return _wait_codex(jid)["run"]


def test_codex_completion_counts_requested_posts(codex):
    # 국내여행: 질문지에서 2편 요청 → 1편만 만들면 부분 완료
    j = _codex_job("domestic_travel")
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"국내여행!D30": "2편"}})
    codex.setenv("MOCK_CODEX_POSTS", "1")
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "원고 2편" in run["message"] and "썸네일 2편" in run["message"], run
    job = C.get(f"/api/jobs/{j['id']}").json()
    assert [d["part"] for d in job["drafts"]] == [1] and list(job["thumbnails"]) == ["1"]           # 만든 1편은 보존
    # 2편 모두 → 완료
    codex.setenv("MOCK_CODEX_POSTS", "1,2")
    j2 = _codex_job("domestic_travel")
    C.put(f"/api/jobs/{j2['id']}/answers", json={"answers": {"국내여행!D30": "2편"}})
    assert _run_codex(j2["id"])["state"] == "done"
    # 맛집(1편): 요청보다 많은 편은 검수 필요, 없는 편 썸네일은 가져오지 않음
    codex.setenv("MOCK_CODEX_POSTS", "1")
    codex.setenv("MOCK_CODEX_IMAGES", "썸네일_3편.png")
    j3 = _codex_job("restaurant")
    run = _run_codex(j3["id"])
    assert run["state"] == "done" and any("원고에 없는 3편" in x for x in run["import"]["skipped"]), run
    assert list(C.get(f"/api/jobs/{j3['id']}").json()["thumbnails"]) == ["1"]


def test_codex_rejects_bad_structure_and_missing_referenced_images(codex):
    from app import package as pk
    assert pk.check_posts([{"part": 1, "manuscript": "a"}, {"part": 1, "manuscript": "b"}], {"exact": 1})["fatal"]
    assert pk.check_posts([{"part": 0, "manuscript": "a"}], None)["fatal"]
    assert pk.check_posts([{"part": 1, "manuscript": " "}], None)["fatal"]
    assert pk.check_posts([{"part": 1, "manuscript": "a", "unstructured": True}], None)["fatal"]
    assert pk.check_posts([{"part": 1, "manuscript": "a"}], {"min": 3})["missing_parts"] == [2, 3]
    for env, word in ((("MOCK_CODEX_POSTS", "1,1"), "같은 편 번호"), (("MOCK_CODEX_EMPTY", "1"), "빈 원고")):
        codex.setenv(*env)
        j = _codex_job()
        run = _run_codex(j["id"])
        assert run["state"] in ("partial", "review") and word in run["message"], run
        assert not C.get(f"/api/jobs/{j['id']}").json()["drafts"]                                    # 잘못된 원고는 가져오지 않음
        assert (Path(C.get(f"/api/jobs/{j['id']}").json()["work_dir"]) / "회차" / run["run"] / "결과" / "result.md").exists()  # 결과 파일 보존
        codex.delenv(env[0])
    # 본문이 참조한 생성 이미지가 없으면 부분 완료, 있으면 함께 가져옴
    codex.setenv("MOCK_CODEX_REF", "[사진: 생성 지도.png]")
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "생성 지도.png" in run["message"], run
    codex.setenv("MOCK_CODEX_IMAGES", "생성 지도.png")
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] == "done" and "생성 지도.png" in run["import"]["imported"], run


def test_codex_thumbnail_revision_blocks_body_and_other_part_images(codex):
    j = _codex_job()
    jid = j["id"]
    assert _run_codex(jid)["state"] == "done"
    before = C.get(f"/api/jobs/{jid}").json()
    C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "scope": "thumbnail", "request": "타이틀만"})
    codex.setenv("MOCK_CODEX_MODE", "thumbonly")
    codex.setenv("MOCK_CODEX_IMAGES", "본문 새 사진.png|썸네일_2편.png")
    run = _run_codex(jid, {"which": "current"})
    sk = " ".join(run["import"]["skipped"])
    assert "본문 이미지는 가져오지 않음" in sk and "다른 편" in sk and "썸네일만 수정 요청" in sk, run
    after = C.get(f"/api/jobs/{jid}").json()
    assert after["result_files"] == before["result_files"] and list(after["thumbnails"]) == ["1"]
    assert after["thumbnails"]["1"]["id"] != before["thumbnails"]["1"]["id"]
    # 수동 가져오기에서도 같은 범위 검사
    codex.setenv("MOCK_CODEX_MODE", "ok")
    r = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "본문 새 사진.png", "action": "image", "part": 1}]})
    assert r.status_code == 409 and "본문 이미지" in r.json()["detail"]


def test_manuscript_revision_outside_selection_flagged(codex):
    base = "[테스트] 원고\n[썸네일]\n첫째 줄 그대로\n고칠 문장입니다\n셋째 줄 그대로\n넷째 줄 그대로"
    codex.setenv("MOCK_CODEX_MS", base)
    j = _codex_job()
    jid = j["id"]
    assert _run_codex(jid)["state"] == "done"
    v1 = C.get(f"/api/jobs/{jid}").json()["drafts"][0]
    C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "scope": "manuscript", "manuscript": base, "request": "이 문장만 짧게",
                                             "selection": "고칠 문장입니다"})
    codex.setenv("MOCK_CODEX_MS", base.replace("고칠 문장입니다", "짧게").replace("넷째 줄 그대로", "넷째 줄 몰래 바뀜"))
    run = _run_codex(jid, {"which": "current", "model": "model-small", "effort": "low"})
    assert run["state"] == "review" and "고칠 부분 밖" in run["message"], run
    sr = run["import"]["scope_review"]
    assert sr["outside_lines"] == 1 and sr["changed_lines"] == 2 and "몰래 바뀜" in sr["diff"]
    drafts = C.get(f"/api/jobs/{jid}/drafts?part=1").json()
    assert len(drafts) == 2 and C.get(f"/api/drafts/{v1['id']}").json()["manuscript"] == base       # 이전 버전 보존(복구 가능)
    # 범위 안에서만 바꾸면 완료
    C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "scope": "manuscript", "manuscript": base, "request": "다시", "selection": "고칠 문장입니다"})
    codex.setenv("MOCK_CODEX_MS", base.replace("고칠 문장입니다", "아주 짧게"))
    assert _run_codex(jid, {"which": "current"})["state"] == "done"


def test_codex_cancel_before_process_start(codex, monkeypatch):
    from app import codex_runner
    pending = {}

    class Deferred:  # 워커를 바로 돌리지 않고 붙잡아 둔다 → 프로세스 생성 전에 취소가 들어오는 상황
        def __init__(self, target=None, args=(), daemon=None):
            self.target, self.args = target, args

        def start(self):
            pending.setdefault("t", []).append(self)

    popen_calls = []
    monkeypatch.setattr(codex_runner.threading, "Thread", Deferred)
    monkeypatch.setattr(codex_runner.subprocess, "Popen", lambda *a, **k: popen_calls.append(a) or (_ for _ in ()).throw(AssertionError("실행되면 안 됨")))
    rd = TMP / "취소경쟁" / "회차" / "x"
    (rd / "결과").mkdir(parents=True)
    codex_runner.start(999101, "x", rd, "지시", {"kind": "initial"}, lambda r: None)
    c = codex_runner.cancel(999101)
    assert c["state"] == "running" and "아직 시작되지 않음" in c["message"]
    pending["t"][0].target()                                                                          # 이제 워커 실행
    st = codex_runner.run_status(999101)
    assert st["state"] == "cancelled" and st["kill_confirmed"] is True and not popen_calls
    codex_runner._runs.pop(999101, None)


def _alive(pid):
    from app import codex_runner
    return codex_runner._ctime(pid) is not None


def test_codex_cancel_kills_child_processes(codex):
    codex.setenv("MOCK_CODEX_MODE", "hangchild")
    j = _codex_job()
    jid = j["id"]
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).status_code == 200
    job = C.get(f"/api/jobs/{jid}").json()
    run_name = None
    for _ in range(100):
        r = C.get(f"/api/jobs/{jid}/codex").json()["run"]
        run_name = r.get("run")
        pidf = Path(job["work_dir"]) / "회차" / run_name / "_codex" / "child.pid" if run_name else None
        if pidf and pidf.exists() and pidf.read_text():
            break
        _time.sleep(0.1)
    child = int(pidf.read_text())
    _time.sleep(1.5)  # 하위 프로세스 기록 주기
    assert _alive(child)
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()
    assert c["kill_confirmed"] is True
    assert not _alive(child)                                                                          # 하위 프로세스도 종료
    assert _wait_codex(jid)["run"]["state"] == "cancelled"


def test_codex_orphan_child_cleaned_after_parent_exit(codex):
    codex.setenv("MOCK_CODEX_MODE", "orphan")
    j = _codex_job()
    run = _run_codex(j["id"])
    pidf = Path(C.get(f"/api/jobs/{j['id']}").json()["work_dir"]) / "회차" / run["run"] / "_codex" / "child.pid"
    assert run["state"] == "failed" and run.get("kill_confirmed") is not False
    assert not _alive(int(pidf.read_text()))                                                          # 부모가 먼저 끝나도 정리


def test_codex_unconfirmed_kill_blocks_cleanup(codex, monkeypatch):
    from app import codex_runner
    from app import cleanup as cl
    codex.setenv("MOCK_CODEX_MODE", "hang")
    j = _codex_job()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    for _ in range(50):
        if C.get(f"/api/jobs/{jid}/codex").json()["run"].get("pid"):
            break
        _time.sleep(0.1)
    real = codex_runner._kill_tree
    monkeypatch.setattr(codex_runner, "_kill_tree", lambda rec: False)                               # 종료 확인 실패 상황
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()
    assert c["kill_confirmed"] is False and c["blocked"] and "정리·삭제할 수 없습니다" in c["message"]
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
    assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").status_code == 409
    with pytest.raises(cl.CleanupError):
        cl.safe_delete(Path(C.get(f"/api/jobs/{jid}").json()["job_dir"]), cl.protected_paths(jid))
    assert C.post(f"/api/jobs/{_codex_job()['id']}/codex/start", json={"which": "new"}).status_code == 409
    monkeypatch.setattr(codex_runner, "_kill_tree", real)
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()                                                # 다시 취소 → 실제 종료 확인
    assert c["kill_confirmed"] is True
    _wait_codex(jid)
    assert not codex_runner.is_running(jid)
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 200


def test_codex_internal_error_never_stays_running(codex, monkeypatch):
    from app import codex_runner
    real_describe = codex_runner.describe

    def boom(ev):
        raise RuntimeError("테스트 예외")
    monkeypatch.setattr(codex_runner, "describe", boom)                                               # JSONL 처리 중 예외
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] == "failed" and "내부 오류" in run["message"] and run["proc_exited"]
    assert not codex_runner.is_running(j["id"])
    monkeypatch.setattr(codex_runner, "describe", real_describe)
    from app import codex_flow

    def bad_finish(*a, **k):
        raise OSError("결과 검증 중 예외")
    monkeypatch.setattr(codex_flow, "_finish", bad_finish)
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] == "failed" and "결과물 확인 중 오류" in run["message"]


def test_codex_shutdown_stops_running_process(codex):
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "hangchild")
    j = _codex_job()
    C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"})
    for _ in range(50):
        if C.get(f"/api/jobs/{j['id']}/codex").json()["run"].get("pid"):
            break
        _time.sleep(0.1)
    _time.sleep(1.5)
    res = codex_runner.shutdown_all()
    assert res == {"stopped": 1, "unconfirmed": []}
    assert codex_runner.run_status(j["id"])["state"] == "cancelled" and not codex_runner.is_running()


def test_user_config_option_removed(codex):
    from app.config import SETTINGS_PATH
    s = C.get("/api/settings").json()["settings"]
    assert "codex_use_user_config" not in C.get("/api/codex/status").json()["settings"]
    raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    SETTINGS_PATH.write_text(json.dumps({**raw, "codex_use_user_config": True}), encoding="utf-8")  # 예전 설정 파일에 남아 있어도
    try:
        j = _codex_job()
        run = _run_codex(j["id"])
        argv = json.loads((Path(C.get(f"/api/jobs/{j['id']}").json()["work_dir"]) / "회차" / run["run"] / "_codex" / "argv.json").read_text(encoding="utf-8"))
        assert "--ignore-user-config" in argv                                                         # 항상 사용자 설정 미적용
    finally:
        SETTINGS_PATH.write_text(json.dumps(raw), encoding="utf-8")
    web = (ROOT / "web" / "js" / "views" / "settings.js").read_text(encoding="utf-8") + (ROOT / "web" / "js" / "views" / "codex_panel.js").read_text(encoding="utf-8")
    assert "codex_use_user_config" not in web and s.get("cli_enabled") is False


# ───────────────────────── v0.3.2: 종료 미확인 보호·참조 자료 검증·편 번호 검증(모의 CLI)

def _wait_pid(jid):
    for _ in range(100):
        r = C.get(f"/api/jobs/{jid}/codex").json()["run"]
        if r.get("pid"):
            return r["pid"]
        _time.sleep(0.1)
    raise AssertionError("모의 Codex가 시작되지 않음")


def _sleeper(sec=60):
    return subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({sec})"])


def test_unconfirmed_kill_survives_lost_process_info(codex, monkeypatch):
    """재현: 종료 확인 실패 → 프로세스 객체·추적 목록 유실 → 재취소해도 ‘종료됨’으로 처리하지 않는다"""
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "hang")
    j = _codex_job()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    pid = _wait_pid(jid)
    real = codex_runner._kill_tree
    monkeypatch.setattr(codex_runner, "_kill_tree", lambda rec: False)
    assert C.post(f"/api/jobs/{jid}/codex/cancel").json()["kill_confirmed"] is False
    rec = codex_runner._runs[jid]
    assert rec.get("proc") is not None and pid in rec["_tree"]                                       # 미확인 상태에서 정보 유지
    monkeypatch.setattr(codex_runner, "_kill_tree", real)
    monkeypatch.setattr(codex_runner, "KILL_WAIT", 1.0)
    rec.pop("proc")
    rec["_tree"].clear()                                                                              # 정보 유실 상황
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()
    assert c["kill_confirmed"] is False and c["blocked"] and codex_runner.is_running(jid), c           # 성공으로 처리하지 않음
    assert "추적 정보가 없어" in c["message"]
    assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").status_code == 409
    codex_runner._terminate(pid)                                                                      # 테스트 정리(남은 모의 프로세스)
    for _ in range(100):
        if rec.get("proc_exited"):
            break
        _time.sleep(0.1)
    assert codex_runner.is_running(jid)                                                               # 워커가 끝나도 보호 유지
    codex_runner._runs.pop(jid, None)
    codex_runner._guard_clear(jid)


def test_unconfirmed_kill_blocks_auto_import_and_delete(codex, monkeypatch):
    from app import codex_runner
    real = codex_runner._kill_tree
    monkeypatch.setattr(codex_runner, "_kill_tree", lambda rec: False)                               # 정상 종료 후 종료 확인 실패
    j = _codex_job()
    jid = j["id"]
    run = _run_codex(jid)
    assert run["state"] == "failed" and run["blocked"] and "자동으로 가져오지 않았습니다" in run["message"], run
    job = C.get(f"/api/jobs/{jid}").json()
    assert not job["drafts"] and not job["thumbnails"]                                                # 자동 가져오기 안 함
    assert json.loads(codex_runner._guard_path().read_text(encoding="utf-8"))[str(jid)]["pids"]       # 보호 기록 파일
    items = [{"name": "result.md", "action": "manuscript"}]
    r = C.post(f"/api/jobs/{jid}/results/import", json={"items": items, "force": True})
    assert r.status_code == 409 and "종료를 확인하지 못해" in r.json()["detail"]                    # 수동 가져오기도 차단
    assert C.post(f"/api/jobs/{jid}/import-result", json={"force": True}).status_code == 409
    assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").status_code == 409
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
    assert C.post(f"/api/jobs/{_codex_job()['id']}/codex/start", json={"which": "new"}).status_code == 409  # 다음 실행 차단
    monkeypatch.setattr(codex_runner, "_kill_tree", real)
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()                                                # 실제 종료 확인
    assert c["kill_confirmed"] is True and not c["blocked"]
    assert str(jid) not in json.loads(codex_runner._guard_path().read_text(encoding="utf-8"))
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": items}).status_code == 200      # 확인 후 직접 가져오기


def test_unconfirmed_protection_restored_after_restart(codex):
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "hang")
    j = _codex_job()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    pid = _wait_pid(jid)
    guard = json.loads(codex_runner._guard_path().read_text(encoding="utf-8"))
    assert str(pid) in guard[str(jid)]["pids"]                                                        # 실행 중에도 파일에 기록
    old = codex_runner._runs.pop(jid)                                                                 # 프로그램 재시작(메모리 상태 유실)
    assert not codex_runner.is_running(jid)
    assert jid in codex_runner.restore_guards()
    st = codex_runner.run_status(jid)
    assert st["blocked"] and st["restored"] and codex_runner.is_running(jid) and pid in st["alive_pids"]
    assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
    assert C.post(f"/api/jobs/{_codex_job()['id']}/codex/start", json={"which": "new"}).status_code == 409
    c = C.post(f"/api/jobs/{jid}/codex/cancel").json()                                                # 종료 다시 확인 → 기록된 PID로 종료
    assert c["kill_confirmed"] is True and not codex_runner.is_running(jid)
    assert str(jid) not in json.loads(codex_runner._guard_path().read_text(encoding="utf-8"))
    for _ in range(100):
        if old["state"] not in codex_runner.ACTIVE:
            break
        _time.sleep(0.1)
    # PID만 같고 생성 시각이 다른(재사용된) 프로세스의 기록은 보호하지 않고 그 프로세스를 건드리지도 않음, 끝난 프로세스 기록은 지움
    other = _sleeper()
    try:
        _time.sleep(0.3)
        ct = codex_runner._ctime(other.pid)
        done = _sleeper(0)
        done.wait()
        with codex_runner._glock:
            codex_runner._guard_write({"777001": {"job_id": 777001, "pids": {str(other.pid): (ct or 0) + 1}},
                                       "777002": {"job_id": 777002, "pids": {str(done.pid): 1}}})
        assert codex_runner.restore_guards() == []
        assert other.poll() is None and codex_runner._guard_load() == {}
    finally:
        other.kill()
        other.wait()


def test_process_api_failure_is_not_kill_success(monkeypatch):
    from app import codex_runner
    monkeypatch.setattr(codex_runner, "KILL_WAIT", 0.5)
    p = _sleeper()
    try:
        _time.sleep(0.3)
        rec = {"job_id": 999301, "pid": None, "proc": None, "_tree": {p.pid: codex_runner._ctime(p.pid)}}
        real_probe = codex_runner._probe
        monkeypatch.setattr(codex_runner, "_probe", lambda pid: ("unknown", None))                    # 접근 거부 등
        assert codex_runner._kill_tree(rec) is False and rec["unknown_pids"] == [p.pid]
        assert "확인 불가" in rec["kill_detail"]
        monkeypatch.setattr(codex_runner, "_probe", real_probe)
    finally:
        p.kill()
        p.wait()
    if codex_runner.TRACKING != "unsupported":
        def fail():
            raise OSError("snapshot failed")
        monkeypatch.setattr(codex_runner, "_proc_table", fail)                                        # 프로세스 목록 API 실패
        rec = {"job_id": 999302, "pid": None, "proc": None, "_tree": {p.pid: 1}}
        assert codex_runner._kill_tree(rec) is False and "목록" in rec["kill_detail"]
    rec = {"job_id": 999303, "pid": None, "proc": None, "_tree": {}}
    assert codex_runner._kill_tree(rec) is False                                                      # 추적 정보 없음 ≠ 종료됨
    assert codex_runner.public({"state": "idle", "started": 0})["tracking"] == codex_runner.TRACKING


def test_codex_corrupt_or_failed_referenced_image_not_done(codex, monkeypatch):
    codex.setenv("MOCK_CODEX_REF", "[사진: 생성 지도.png]")
    codex.setenv("MOCK_CODEX_BADIMAGES", "생성 지도.png")                                             # 이름은 있지만 손상
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "생성 지도.png" in run["message"], run
    job = C.get(f"/api/jobs/{j['id']}").json()
    assert [d["part"] for d in job["drafts"]] == [1] and list(job["thumbnails"]) == ["1"]           # 정상 원고·썸네일 보존
    codex.delenv("MOCK_CODEX_BADIMAGES")
    # 이미지 가져오기 자체가 실패
    codex.setenv("MOCK_CODEX_IMAGES", "생성 지도.png")
    from fastapi import HTTPException

    from app import main as m

    def fail(*a, **k):
        raise HTTPException(500, "저장 실패(테스트)")
    monkeypatch.setattr(m, "_save_result_image", fail)
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] != "done" and "생성 지도.png" in run["message"], run


def test_codex_reference_to_wrong_part_image(codex):
    # 2편 요청: 1편 본문이 2편 이미지를 참조 → 완료 아님
    j = _codex_job("domestic_travel")
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"국내여행!D30": "2편"}})
    codex.setenv("MOCK_CODEX_POSTS", "1,2")
    codex.setenv("MOCK_CODEX_REF", "[사진: 지도_2편.png]")
    codex.setenv("MOCK_CODEX_IMAGES", "지도_2편.png")
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "1편→지도_2편.png" in run["message"], run
    # 1편만 만들었는데 2편 이미지를 참조 → 그 이미지는 가져오지 않으므로 참조 자료 누락
    j = _codex_job()
    codex.setenv("MOCK_CODEX_POSTS", "1")
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "원고에 없는 2편" in " ".join(run["import"]["skipped"]), run
    assert "본문에서 참조한 자료 지도_2편.png" in run["message"]


def test_codex_registered_media_file_missing(codex):
    from app import db, media
    codex.setenv("MOCK_CODEX_REF", "[사진: 대표 메뉴.jpg]")
    j = _codex_job()
    assert _run_codex(j["id"])["state"] == "done"                                                     # 등록 사진이 실제로 있으면 완료
    j = _codex_job()
    m = db.q1("SELECT * FROM media WHERE job_id=? AND original_name=?", (j["id"], "대표 메뉴.jpg"))
    media.media_path(dict(m)).unlink()                                                                # 등록만 되어 있고 파일 없음
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "대표 메뉴.jpg" in run["message"], run


def test_post_number_gaps_and_invalid_markers(codex):
    from app import package as pk
    ok = [{"part": n, "manuscript": "x"} for n in (1, 2, 4)]
    assert pk.check_posts(ok, {"min": 3})["missing_parts"] == [3]                                    # 최소 편수 충족해도 중간 누락
    assert pk.check_posts(ok, None)["missing_parts"] == [3]
    mixed = pk.parse_result("<<<POST -1>>>\n<<<MANUSCRIPT>>>\na\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\nb")
    assert [p["part"] for p in mixed] == [-1, 1] and pk.check_posts(mixed, {"exact": 1})["fatal"]
    bad = pk.parse_result("<<<POST 1>>>\n<<<MANUSCRIPT>>>\na\n<<<POST 2a>>>\n<<<MANUSCRIPT>>>\nb\n<<< post >>>\nc")
    assert [p["part"] for p in bad] == [1, None, None] and bad[0]["manuscript"] == "a"                # 잘못된 표식을 조용히 무시하지 않음
    chk = pk.check_posts(bad, None)
    assert chk["fatal"] and "잘못된 편 표식" in chk["issues"][0]
    # 실행: 3편 이상 요청에 1·2·4편 → 부분 완료(만든 편 보존)
    j = _codex_job("domestic_travel")
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"국내여행!D30": "3편 이상"}})
    codex.setenv("MOCK_CODEX_POSTS", "1,2,4")
    run = _run_codex(j["id"])
    assert run["state"] == "partial" and "3편" in run["message"], run
    assert [d["part"] for d in C.get(f"/api/jobs/{j['id']}").json()["drafts"]] == [1, 2, 4]
    # 음수 편 번호와 정상 편 번호 혼재 → 원고를 가져오지 않음(결과 파일 보존), 기존 결과 보호
    codex.setenv("MOCK_CODEX_POSTS", "1")
    j = _codex_job()
    assert _run_codex(j["id"])["state"] == "done"
    before = C.get(f"/api/jobs/{j['id']}").json()["drafts"]
    codex.setenv("MOCK_CODEX_POSTS", "-1,1")
    run = _run_codex(j["id"])
    assert run["state"] in ("partial", "review") and "잘못된 편 번호: -1" in run["message"], run
    assert C.get(f"/api/jobs/{j['id']}").json()["drafts"] == before                                   # 기존 원고 그대로
    text = "<<<POST -1>>>\n<<<MANUSCRIPT>>>\n가\n<<<POST 1>>>\n<<<MANUSCRIPT>>>\n나"
    r = C.post(f"/api/jobs/{j['id']}/import-result", json={"text": text, "force": True})
    assert r.status_code == 400 and "잘못된 편 표식" in r.json()["detail"]                           # 수동 가져오기도 거부


# ═════════════════════════ v0.4.0 회귀 테스트(모의 데이터·모의 Codex만 — 실제 AI 호출 없음)

def _plates(jid):
    imgs = [color_plate(f"테스트 색상판 {i} 썸네일 후보.jpg", c) for i, c in enumerate([(200, 80, 80), (80, 160, 90), (70, 90, 200)])]
    C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in imgs])


def _draft(jid, part, text):
    r = C.post(f"/api/jobs/{jid}/drafts", json={"part": part, "manuscript": text, "memo": ""})
    assert r.status_code == 200, r.text
    return r.json()


def test_v040_codex_default_once_and_planned_categories():
    from app import config
    orig = config.SETTINGS_PATH.read_text(encoding="utf-8") if config.SETTINGS_PATH.exists() else None
    try:
        # v0.3.2 설정 파일(기본 work, defaults_version 없음) → 한 번만 Codex로
        config.SETTINGS_PATH.write_text(json.dumps({"production_mode": "work"}), encoding="utf-8")
        assert config.apply_v4_defaults() is True
        cur = json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))
        assert cur["production_mode"] == "codex" and cur["defaults_version"] == 4
        assert config.apply_v4_defaults() is False
        # 사용자가 다시 work로 바꾸면 다음 실행에도 유지(자동으로 되돌리지 않음)
        assert C.put("/api/settings", json={"production_mode": "work"}).status_code == 200
        assert config.apply_v4_defaults() is False
        assert C.get("/api/settings").json()["settings"]["production_mode"] == "work"
        # 새 설치: 설정 파일을 처음 저장해도 defaults_version이 4로 남아 사용자의 선택을 덮어쓰지 않음
        config.SETTINGS_PATH.unlink()
        assert C.put("/api/settings", json={"production_mode": "work"}).status_code == 200
        assert config.apply_v4_defaults() is False
        assert C.get("/api/settings").json()["settings"]["production_mode"] == "work"
    finally:
        if orig is None:
            config.SETTINGS_PATH.unlink(missing_ok=True)
        else:
            config.SETTINGS_PATH.write_text(orig, encoding="utf-8")
    assert C.get("/api/settings").json()["settings"]["production_mode"] == "codex"
    assert new_job()["mode"] == "codex"                                                        # 새 콘텐츠 기본
    r = C.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] work", "is_test": True, "mode": "work"})
    assert r.json()["mode"] == "work"                                                          # 고른 방식 유지
    planned = C.get("/api/categories-planned").json()
    assert planned == []  # v0.9.0 Phase 4: 10개 카테고리 모두 활성
    assert not {c["id"] for c in planned} & set(SPEC_CATS)
    assert [c["id"] for c in C.get("/api/categories").json()][:4] == CATS                      # 기존 4개 그대로
    for cid in [c["id"] for c in planned] + ["no_such_category"]:  # 없는 카테고리도 거절(준비 중 목록이 비어도 검사 유지)
        r = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 준비 중", "is_test": True})
        assert r.status_code in (400, 404), r.text


def test_v040_review_real_manuscript_false_positives():
    """실제 원고처럼 ## 소제목·굵은 코너 제목·지도/주소 줄이 있어도 통과, 실제 규칙 위반은 그대로 잡는다."""
    j = new_job()
    _plates(j["id"])

    def rv(text):
        return C.post(f"/api/jobs/{j['id']}/review", json={"manuscript": text}).json()

    real = (VALID.replace("🎧 오늘의 아래 PICK", "## **🎧 오늘의 아래 PICK**")
                 .replace("🌍 아래의 한줄평", "## 🌍아래의 한줄평")
                 .replace("테스트 본문 문장", "테스트 본문 문장\n📍 주소: 테스트시 테스트로 1\n☎ 010-0000-0000\n⏰ 영업시간: 10:00~20:00\n[네이버 지도 삽입: 테스트 장소]\nhttps://map.naver.com/test"))
    r = rv(real)
    assert r["errors"] == 0, [i["message"] for i in r["items"] if i["level"] == "error"]
    # 엄격함 유지: 코너 누락·긴 이야기 문단·등록되지 않은 사진은 여전히 오류
    assert rv(real.replace("## **🎧 오늘의 아래 PICK**\n", ""))["errors"] > 0
    assert rv(real.replace("테스트 본문 문장\n", "\n".join(["짧은 이야기 줄"] * 7) + "\n"))["errors"] > 0
    miss = rv(real.replace("[사진: 테스트 색상판 1 썸네일 후보.jpg]", "[사진: 없는파일.jpg]"))
    bad = [i for i in miss["items"] if "등록되지 않은 파일명" in i["message"]]
    assert bad and not bad[0]["approvable"]                                                   # 필수 파일은 승인 불가
    assert all("key" in i and "group" in i for i in miss["items"])


def test_v040_user_approval_blocks_and_rehash():
    j = new_job()
    jid = j["id"]
    _plates(jid)
    text = VALID.replace("[목포 여행]", "목포 여행")                                            # 형식 오류(제목 대괄호) — 승인 가능
    _draft(jid, 1, text)
    assert put_thumb(jid, 1).status_code == 200
    st = C.get(f"/api/jobs/{jid}/review-status").json()
    p1 = st["parts"][0]
    assert p1["state"] == "needs_review" and st["state"] == "needs_review"
    r = C.post(f"/api/jobs/{jid}/complete", json={})
    assert r.status_code == 400 and "직접 확인" in r.json()["detail"]
    keys = [i["key"] for i in p1["review"]["items"] if i["level"] == "error" and i["approvable"]]
    assert keys
    assert C.post(f"/api/jobs/{jid}/approvals", json={"part": 1, "keys": ["없는키"]}).status_code == 400
    st = C.post(f"/api/jobs/{jid}/approvals", json={"part": 1, "keys": keys}).json()
    assert st["parts"][0]["state"] == "user_approved" and all(i["approved"] for i in st["parts"][0]["review"]["items"] if i["key"] in keys)
    assert st["approval_log"][0]["action"] == "approve"
    r = C.post(f"/api/jobs/{jid}/complete", json={})
    assert r.status_code == 409 and "최종 확인" in r.json()["detail"]                          # 직접 승인은 최종 확인 필요
    assert C.post(f"/api/jobs/{jid}/complete", json={"user_review": True}).json() == {"status": "done", "by": "user"}
    # 원고가 바뀌면 승인은 무효(다시 검수), 완료 기록에도 ‘완료 후 변경’ 표시
    _draft(jid, 1, text.replace("테스트 마무리 문장", "테스트 마무리 문장 둘"))
    st = C.get(f"/api/jobs/{jid}/review-status").json()
    assert st["parts"][0]["state"] == "needs_review" and st["parts"][0]["stale_approvals"]
    assert st["completion"]["changed_after"] and st["completion"]["by"] == "user"
    # 승인 취소 기록
    st = C.post(f"/api/jobs/{jid}/approvals/revoke", json={"part": 1}).json()
    assert st["parts"][0]["state"] == "needs_review"
    # 필수 항목(등록되지 않은 사진·썸네일 없음)은 승인으로 넘길 수 없음
    _draft(jid, 2, VALID.replace("[사진: 테스트 색상판 1 썸네일 후보.jpg]", "[사진: 없는파일.jpg]"))
    st = C.get(f"/api/jobs/{jid}/review-status").json()
    p2 = next(p for p in st["parts"] if p["part"] == 2)
    assert p2["state"] == "blocked" and any("썸네일" in b for b in p2["blocks"]) and any("없는파일" in b for b in p2["blocks"])
    k = next(i["key"] for i in p2["review"]["items"] if "없는파일" in i["message"])
    assert C.post(f"/api/jobs/{jid}/approvals", json={"part": 2, "keys": [k]}).status_code == 400
    # 자동 검수 통과 원고는 최종 확인 없이 완료(자동 통과와 직접 승인을 구분)
    j2 = new_job()
    _plates(j2["id"])
    _draft(j2["id"], 1, VALID)
    put_thumb(j2["id"], 1)
    assert C.get(f"/api/jobs/{j2['id']}/review-status").json()["state"] == "auto_pass"
    assert C.post(f"/api/jobs/{j2['id']}/complete", json={}).json() == {"status": "done", "by": "auto"}


def test_v040_partial_revision_checks_only_target_part():
    from app import package as pk
    posts = [{"part": 2, "manuscript": "[테스트] 2편 수정본"}]
    r = pk.check_posts(posts, {"exact": 3}, target_parts=[2])
    assert not r["fatal"] and not r["missing_parts"], r                                       # 1·3편은 ‘빠진 편’이 아님
    r = pk.check_posts(posts, {"exact": 3})                                                    # 처음 제작이면 빠진 편으로 본다
    assert r["missing_parts"] == [1, 3]
    r = pk.check_posts([{"part": 1, "manuscript": "a"}, {"part": 2, "manuscript": "b"}], {"exact": 3}, target_parts=[2])
    assert r["issues"]                                                                         # 대상 밖 편이 섞이면 알림
    assert pk.check_posts([], {"exact": 3}, target_parts=[2])["missing_parts"] == [2]


def test_v040_publish_copy_without_markdown():
    from app import publish
    j = new_job()
    _plates(j["id"])
    md = VALID.replace("테스트 본문 문장", "테스트 **굵은** 문장\n[예약 페이지](https://example.com/r)") + "\n---"
    _draft(j["id"], 1, md)
    r = C.get(f"/api/jobs/{j['id']}/publish?part=1").json()
    t = r["text"]
    assert "## " not in t and "**" not in t and "](" not in t and "\n---" not in t
    assert "첫 장면" in t and "테스트 굵은 문장" in t and "예약 페이지\nhttps://example.com/r" in t
    assert "[사진: 테스트 색상판 0 썸네일 후보.jpg]" in t and "[썸네일]" in t and "[목포 여행]" in t  # 파일명·제목 대괄호 유지
    assert "#테스트1 #테스트여행 #레이아웃확인" in t and "#테스트5" in t                         # 해시태그는 소제목으로 오인하지 않음
    assert "<b>굵은</b>" in r["html"] and 'href="https://example.com/r"' in r["html"]
    assert r["removed"]["headings"] == 2 and r["removed"]["bold"] == 1 and r["removed"]["links"] == 1
    assert publish.to_plain("[https://a.com](https://a.com)") == "https://a.com\n"
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{j['id']}/export?part=all").content))
    assert z.read("1편/게시용원고.txt").decode("utf-8") == t and z.read("1편/원고.txt").decode("utf-8") == md  # 내부 원고는 그대로
    assert C.get(f"/api/jobs/{j['id']}/publish?part=9").status_code == 404


def test_v040_gif_targets_copy_rename_and_delete_safety():
    ff = shutil.which("ffmpeg")
    if not ff:
        pytest.skip("FFmpeg 없음")
    a, b = new_job("climbing"), new_job("climbing")
    mp4 = TMP / "v040.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x180:rate=12", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    C.post(f"/api/jobs/{a['id']}/media", files=[("files", ("테스트 영상.mp4", mp4.read_bytes(), "video/mp4"))])
    vid = C.get(f"/api/jobs/{a['id']}").json()["media"][0]
    orig = C.get(f"/api/media/{vid['id']}/file").content
    g1 = C.post(f"/api/media/{vid['id']}/gif", json={"start": 0, "end": 1, "width": 160, "fps": 8, "name": "구간 하나"}).json()
    assert g1["job_id"] == a["id"] and g1["kind"] == "gif" and "원본 영상" in g1["note"] and "구간 하나" in g1["original_name"]
    g2 = C.post(f"/api/media/{vid['id']}/gif", json={"start": 1, "end": 2, "width": 160, "fps": 8, "target": "other", "target_job": b["id"]}).json()
    assert g2["job_id"] == b["id"]
    g3 = C.post(f"/api/media/{vid['id']}/gif", json={"start": 0, "end": 1, "width": 160, "fps": 8, "target": "file", "name": "따로"}).json()
    assert g3["target"] == "file" and Path(g3["path"]).is_file() and "별도저장" in g3["path"]
    gifs_a = [m for m in C.get(f"/api/jobs/{a['id']}").json()["media"] if m["kind"] == "gif"]
    assert [m["id"] for m in gifs_a] == [g1["id"]]                                             # 다른 작업·별도 파일은 A 자료에 없음
    assert C.post(f"/api/media/{vid['id']}/gif", json={"start": 0, "end": 1, "target": "nowhere"}).status_code == 400
    # 다른 작업에도 넣기(중복 금지)
    assert C.post(f"/api/media/{g1['id']}/copy-to", json={"job_id": b["id"]}).status_code == 200
    assert C.post(f"/api/media/{g1['id']}/copy-to", json={"job_id": b["id"]}).status_code == 409
    assert C.post(f"/api/media/{g1['id']}/copy-to", json={"job_id": a["id"]}).status_code == 400
    # 이름 바꾸기: 원고가 쓰는 이름이면 거부
    rn = C.post(f"/api/media/{g1['id']}/rename", json={"name": "새 이름"}).json()
    assert rn["original_name"] == "새 이름.gif" and C.get(f"/api/media/{g1['id']}/file").status_code == 200
    _draft(a["id"], 1, "[테스트] 제목\n[GIF: 새 이름.gif]\n본문")
    r = C.post(f"/api/media/{g1['id']}/rename", json={"name": "또 다른 이름"})
    assert r.status_code == 409 and "1편" in r.json()["detail"]
    assert C.post(f"/api/media/{vid['id']}/rename", json={"name": "x"}).status_code == 400   # 원본 영상 이름은 바꾸지 않음
    # 다른 작업(B)을 지워도 A의 GIF는 그대로
    assert C.delete(f"/api/jobs/{b['id']}?confirm=true").status_code == 200
    assert C.get(f"/api/media/{g1['id']}/file").status_code == 200
    assert C.get(f"/api/media/{vid['id']}/file").content == orig                               # 원본 영상 보호
    assert any(x["id"] == g1["id"] for x in C.get("/api/gifs").json())


def test_v040_storage_hardlink_accounting(tmp_path):
    from app import storage
    d = tmp_path / "work"
    d.mkdir()
    (d / "a.bin").write_bytes(b"x" * 1000)
    try:
        os.link(d / "a.bin", d / "a_link.bin")
    except OSError:
        pytest.skip("하드 링크 미지원 파일 시스템")
    u = storage.usage(d)
    assert u == {"bytes": 1000, "files": 1, "freeable": 1000, "linked": 0}                    # 폴더 안 링크는 한 번만 셈
    os.link(d / "a.bin", tmp_path / "outside.bin")                                             # 폴더 밖(결과·원본)에도 링크
    u = storage.usage(d)
    assert u["bytes"] == 1000 and u["freeable"] == 0 and u["linked"] == 1000                  # 지워도 공간이 늘지 않음
    ov = C.get("/api/storage").json()
    for k in ("disk", "work", "results", "db_bytes", "jobs", "orphans", "freeable_total", "note"):
        assert k in ov, k
    assert ov["db_bytes"] > 0 and ov["work"]["freeable"] <= ov["work"]["bytes"]


def test_v040_selective_cleanup_and_running_protection(monkeypatch):
    j = new_job()
    jid = j["id"]
    _plates(jid)
    C.get(f"/api/media/{C.get(f'/api/jobs/{jid}').json()['media'][0]['id']}/preview")       # 캐시(미리보기) 생성
    plan = C.get(f"/api/jobs/{jid}/cleanup").json()
    keys = {i["key"] for i in plan["items"]}
    assert "media" in keys and all("freeable" in i and "linked" in i for i in plan["items"])
    base = f"/api/jobs/{jid}/cleanup?confirm=true&ack_unsaved=true"
    assert C.post(base + "&keys=media,results").status_code == 400                             # 결과 폴더는 고를 수 없음
    from app import codex_runner, media as md
    monkeypatch.setattr(codex_runner, "running_dirs", lambda: [str(md.job_dir(jid) / "media")])
    p = C.get(f"/api/jobs/{jid}/cleanup").json()
    assert next(i for i in p["items"] if i["key"] == "media")["protected"]
    assert C.post(base + "&keys=media").status_code == 409                                     # 실행 중 폴더 보호
    monkeypatch.undo()
    if "cache" in keys:
        r = C.post(base + "&keys=cache").json()
        assert not r["whole"] and r["freed"] >= 0
        left = {i["key"] for i in C.get(f"/api/jobs/{jid}/cleanup").json()["items"]}
        assert "media" in left and "cache" not in left                                         # 고른 항목만 정리
    _draft(jid, 1, VALID)
    put_thumb(jid, 1)
    assert C.get(f"/api/jobs/{jid}/review-status").json()["state"] == "auto_pass"
    r = C.post(base + "&keys=media").json()
    assert r["freed"] > 0 and r["listed"] >= r["freed"]
    # 결과 저장 뒤 임시 사진 사본을 정리했어도 ‘참조 파일 없음’으로 완료를 막지 않음(사본은 정리 대상)
    st = C.get(f"/api/jobs/{jid}/review-status").json()
    assert st["state"] == "auto_pass", st["parts"][0]["blocks"]
    assert "media" not in {i["key"] for i in C.get(f"/api/jobs/{jid}/cleanup").json()["items"]}


def test_v040_music_library_assignment_and_publish():
    a = C.post("/api/music", json={"title": "테스트곡 하나", "artist": "테스트가수"}).json()
    assert C.post("/api/music", json={"title": "테스트곡하나 ", "artist": "테스트 가수"}).status_code == 400  # 띄어쓰기 차이 = 같은 곡
    assert C.post("/api/music", json={"title": "x", "url": "javascript:alert(1)"}).status_code == 400
    chk = C.post("/api/music/check", json={"title": "테스트곡 하나", "artist": "다른가수"}).json()
    assert not chk["same"] and chk["similar"]                                                 # 제목만 같은 곡은 경고만
    bulk = C.post("/api/music/bulk", json={"text": "테스트가수2 – 테스트곡 둘 | https://www.youtube.com/watch?v=test2\n테스트가수3 - 테스트곡 셋\n테스트가수 – 테스트곡 하나\n\n"}).json()
    assert bulk["added"] == 2 and len(bulk["skipped"]) == 1
    old = C.post("/api/music/bulk", json={"text": "옛가수 – 이미 쓴 곡", "published": True}).json()
    assert old["added"] == 1
    lib = C.get("/api/music").json()
    assert lib["counts"]["published"] >= 1 and lib["total"] >= 4
    used_old = next(m for m in lib["items"] if m["title"] == "이미 쓴 곡")
    # 2편 작업: 편마다 다른 미사용 곡(게시 완료 곡 제외)
    j = new_job()
    jid = j["id"]
    _plates(jid)
    C.put(f"/api/jobs/{jid}/answers", json={"answers": {"국내여행!D30": "2편"}})
    st = C.post(f"/api/jobs/{jid}/music/auto").json()
    ids = [r["music"]["id"] for r in st["parts"] if r["music"]]
    assert len(ids) == 2 and len(set(ids)) == 2 and used_old["id"] not in ids
    assert all(r["music"]["state"] == "reserved" for r in st["parts"])
    # 이미 쓴 곡은 확인(allow_reuse) 없이 지정 불가
    assert C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": used_old["id"]}).status_code == 400
    st = C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": used_old["id"], "allow_reuse": True}).json()
    assert st["parts"][0]["music"]["id"] == used_old["id"] and st["parts"][0]["music"]["pick"] == "manual"
    # 새 곡 직접 지정 → 목록에 자동 등록
    st = C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "new": {"title": "새로 지정한 곡", "artist": "지정가수"}}).json()
    assert st["parts"][0]["music"]["title"] == "새로 지정한 곡"
    assert any(m["title"] == "새로 지정한 곡" for m in C.get("/api/music?q=새로").json()["items"])
    # 원고 곡과 다르면 검수에서 알림 → ‘곡만 바꾸기’로 새 버전(원고 본문은 그대로)
    _draft(jid, 1, VALID)
    mm = C.get(f"/api/jobs/{jid}/music").json()["mismatches"]
    assert mm and mm[0]["part"] == 1
    items = C.get(f"/api/jobs/{jid}/review-status").json()["parts"][0]["review"]["items"]
    assert any(i["code"] == "music_mismatch" and i["approvable"] for i in items)
    sw = C.post(f"/api/jobs/{jid}/music/swap", json={"part": 1, "music_id": st["parts"][0]["music"]["id"]}).json()
    newest = next(x for x in C.get(f"/api/jobs/{jid}").json()["drafts"] if x["part"] == 1)
    assert sw["version"] == newest["version"] == 2 and newest["source"] == "music_swap"
    assert "지정가수 – 새로 지정한 곡" in newest["manuscript"] and "테스트 가수 – 테스트 곡" not in newest["manuscript"]
    assert newest["manuscript"].replace("지정가수 – 새로 지정한 곡", "") == VALID.replace("테스트 가수 – 테스트 곡", "")
    assert not C.get(f"/api/jobs/{jid}/music").json()["mismatches"]
    # 게시 완료는 사용자가 바꿀 때만: 주소 형식 확인 → 그 게시물의 곡이 ‘게시 완료’로
    assert C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "post_url": "javascript:x"}).status_code == 400
    assert C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True, "post_url": "https://blog.naver.com/test/1"}).status_code == 200
    m = next(x for x in C.get("/api/music?q=새로 지정한").json()["items"])
    assert m["state"] == "published" and m["post_url"] == "https://blog.naver.com/test/1" and m["published_at"]
    # 게시되지 않은 예약은 작업 삭제 때 미사용으로 되돌림, 게시 이력은 남김
    j2 = new_job()
    st2 = C.post(f"/api/jobs/{j2['id']}/music/auto").json()
    got = [r["music"]["id"] for r in st2["parts"] if r["music"]]
    assert C.delete(f"/api/jobs/{j2['id']}?confirm=true").status_code == 200
    states = {x["id"]: x["state"] for x in C.get("/api/music").json()["items"]}
    assert all(states[g] == "unused" for g in got)
    assert states[m["id"]] == "published"
    assert C.delete(f"/api/music/{a['id']}").status_code == 400                                 # 삭제는 확인 필요


def test_v040_music_reservation_released_on_codex_failure(codex):
    C.post("/api/music/bulk", json={"text": "실패테스트가수 – 실패 테스트 곡"})
    codex.setenv("MOCK_CODEX_MODE", "limit")
    j = _codex_job()
    run = _run_codex(j["id"])
    assert run["state"] == "failed"
    st = C.get(f"/api/jobs/{j['id']}/music").json()
    assert all(not r["use"] or r["use"]["pick"] != "auto" for r in st["parts"])               # 자동 예약은 실패 시 반납
    from app import db as _db
    uses = _db.q("SELECT state FROM music_uses WHERE job_id=?", (j["id"],))
    assert uses and all(u["state"] == "released" for u in uses)                                # 실제로 예약됐다가 반납됨
    assert C.get("/api/music?state=unused").json()["counts"]["unused"] >= 1


def test_v040_codex_guard_unwritable_refuses_start_and_model_status(codex):
    from app import codex_runner
    from app import main as m
    j = _codex_job()
    orig = codex_runner.guard_writable
    codex.setattr(codex_runner, "guard_writable", lambda: False)
    r = C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"})
    codex.setattr(codex_runner, "guard_writable", orig)
    assert r.status_code >= 400 and "보호 기록" in r.json()["detail"]
    assert not codex_runner.is_running()
    assert all("guard_error" in x for x in codex_runner.summary_all())
    st = m._model_status({"models": {"models": [{"slug": "never-used-model"}, {"slug": "retire-x", "retiring": "2026-12-31"}]}})
    assert st["never-used-model"]["status"] == "cached" and "미확인" in st["never-used-model"]["label"]   # 캐시 ≠ 확인됨
    assert st["retire-x"]["retiring"] == "2026-12-31"


def test_v040_model_recent_ok_after_mock_run(codex):
    j = _codex_job()
    run = _run_codex(j["id"], {"which": "new", "model": "model-small", "effort": "low"})
    assert run["state"] == "done", run
    ms = C.get("/api/codex/status").json()["model_status"]
    assert ms["model-small"]["status"] == "recent_ok"
    runs = C.get("/api/codex/runs").json()
    assert any(r["job_id"] == j["id"] and r["state"] == "done" for r in runs)
    s = C.get("/api/settings").json()["settings"]
    assert s["codex_model"] == "model-small"                                                   # 사용자가 고른 모델만 기억(자동 변경 없음)


def test_v040_db_migration_backup_and_no_rerun():
    import sqlite3
    from app import db
    src = TMP / "old_v3.db"
    c = sqlite3.connect(src)
    c.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, title TEXT)")
    c.execute("INSERT INTO jobs(title) VALUES('[테스트] 옛 작업')")
    c.execute("PRAGMA user_version = 3")
    c.commit()
    out = db._backup_before_upgrade(c, 3)
    c.close()
    assert out and Path(out).is_file() and "_before_v" in Path(out).name
    b = sqlite3.connect(out)
    assert b.execute("SELECT title FROM jobs").fetchone()[0] == "[테스트] 옛 작업"
    b.close()
    e = sqlite3.connect(":memory:")
    e.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY)")
    assert db._backup_before_upgrade(e, 3) is None                                             # 작업이 없으면 사본 없음
    e.close()
    assert db.con().execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.MIGRATION_INFO["to_version"] == db.SCHEMA_VERSION
    tables = {r[0] for r in db.con().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"music", "music_uses", "jobs", "drafts", "media"} <= tables


# ───────────────────────── v0.4.1: ChatGPT 독립 검수에서 재현된 결함의 회귀 테스트(모의 Codex·테스트 데이터만)

def _music_uses(jid):
    from app import db as _db
    return _db.q("SELECT u.part, u.state, u.pick, m.title FROM music_uses u JOIN music m ON m.id=u.music_id WHERE u.job_id=? ORDER BY u.id", (jid,))


def _song(title, artist, url=""):
    r = C.post("/api/music", json={"title": title, "artist": artist, "url": url})
    assert r.status_code == 200, r.text
    return r.json()


def test_v041_music_history_follows_real_manuscript_song():
    a = _song("v041 예약곡 A", "v041가수A")
    j = new_job()
    jid = j["id"]
    C.put(f"/api/jobs/{jid}/answers", json={"answers": {"국내여행!D30": "2편"}})
    st = C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": a["id"]}).json()
    assert st["parts"][0]["music"]["state"] == "reserved"
    # 재현: 예약곡 A, 실제 원고는 곡 B(VALID의 ‘테스트 가수 – 테스트 곡’) → A가 제작 완료가 되면 안 됨
    _draft(jid, 1, VALID)
    uses = _music_uses(jid)
    assert [(u["title"], u["state"]) for u in uses] == [("v041 예약곡 A", "reserved")]               # A는 그대로 ‘사용 예정’
    mm = C.get(f"/api/jobs/{jid}/music").json()["mismatches"]
    assert mm and mm[0]["part"] == 1 and "테스트 곡" in mm[0]["found"]
    # 같은 제목이라도 가수가 다르면 다른 곡
    from app import music as _m
    assert not _m.same_song({"title": "테스트 곡", "artist": "다른 가수"}, {"title": "테스트 곡", "artist": "테스트 가수"})
    assert _m.same_song({"title": "테스트곡", "artist": ""}, {"title": "테스트 곡", "artist": "테스트 가수"})
    # 불일치가 남아 있으면 게시 완료로 바꾸지 않는다(사용자 확인 필요)
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료"})
    assert r.status_code == 409 and "추천곡" in r.json()["detail"]
    assert C.get(f"/api/jobs/{jid}").json()["publish_status"] == "미게시"
    # 사용자가 ‘원고 곡이 맞다’고 승인 → 이력이 실제 곡 B로 바뀌고 A는 미사용
    item = next(i for i in C.get(f"/api/jobs/{jid}/review-status").json()["parts"][0]["review"]["items"] if i["code"] == "music_mismatch")
    C.post(f"/api/jobs/{jid}/approvals", json={"part": 1, "keys": [item["key"]]})
    active = [(u["title"], u["state"], u["pick"]) for u in _music_uses(jid) if u["state"] != "released"]
    assert active == [("테스트 곡", "produced", "detected")]
    lib = {m["title"]: m["state"] for m in C.get("/api/music").json()["items"]}
    assert lib["v041 예약곡 A"] == "unused"
    # 다편: 2편은 예약곡과 원고 곡이 같음 → 2편만 제작 완료, 편별로 정확히
    c2 = _song("v041 둘째 곡", "v041가수C")
    C.post(f"/api/jobs/{jid}/music/assign", json={"part": 2, "music_id": c2["id"]})
    _draft(jid, 2, VALID.replace("테스트 가수 – 테스트 곡", "v041가수C – v041 둘째 곡"))
    by_part = {u["part"]: (u["title"], u["state"]) for u in _music_uses(jid) if u["state"] != "released"}
    assert by_part == {1: ("테스트 곡", "produced"), 2: ("v041 둘째 곡", "produced")}
    # 게시 완료 → 두 편의 실제 곡만 게시 완료
    assert C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True, "post_url": "https://blog.naver.com/test/41"}).status_code == 200
    lib = {m["title"]: m["state"] for m in C.get("/api/music").json()["items"]}
    assert lib["테스트 곡"] == "published" and lib["v041 둘째 곡"] == "published" and lib["v041 예약곡 A"] == "unused"
    # 게시 후 원고를 다른 곡으로 고쳐도 게시 기록은 바꾸지 않는다
    _draft(jid, 2, VALID.replace("테스트 가수 – 테스트 곡", "누군가 – 다른 곡"))
    assert {u["part"]: u["state"] for u in _music_uses(jid) if u["state"] != "released"}[2] == "published"


def test_v041_publish_without_manuscript_and_published_song_kept():
    s = _song("v041 예약만 한 곡", "v041가수R")
    j = new_job()
    C.post(f"/api/jobs/{j['id']}/music/assign", json={"part": 1, "music_id": s["id"]})
    # 재현: 원고 없이 음악만 예약한 작업 → v0.7.0: 막지 않고 경고(확인 없이 요청하면 409), 확인해도 곡은 게시 완료가 되지 않음
    r = C.patch(f"/api/jobs/{j['id']}", json={"publish_status": "게시완료"})
    assert r.status_code == 409 and "원고" in r.json()["detail"] and r.json()["code"] == "publish_warnings"
    assert C.get(f"/api/jobs/{j['id']}").json()["publish_status"] == "미게시"
    from app import music as _m
    assert _m.mark_published(j["id"], True) == 0                                                   # 함수 직접 호출도 예약곡은 그대로
    assert [u["state"] for u in _music_uses(j["id"])] == ["reserved"]
    # 재현: 게시된 곡 삭제 시 게시 이력이 사라짐 → 게시 이력이 있는 곡은 지우지 않는다
    old = C.post("/api/music/bulk", json={"text": "v041옛가수 – v041 게시한 곡", "published": True}).json()
    assert old["added"] == 1
    m = next(x for x in C.get("/api/music?q=v041 게시한 곡").json()["items"])
    r = C.delete(f"/api/music/{m['id']}?confirm=true")
    assert r.status_code == 400 and "게시 완료 기록" in r.json()["detail"]
    m2 = next(x for x in C.get("/api/music?q=v041 게시한 곡").json()["items"])
    assert m2["state"] == "published" and m2["uses"]                                              # 이력 그대로
    # 미사용 곡은 확인 후 삭제 가능(기존 동작 유지)
    t = _song("v041 지울 곡", "v041가수D")
    assert C.delete(f"/api/music/{t['id']}?confirm=true").status_code == 200


def test_v041_music_concurrent_add_and_reserve():
    import threading
    from app import music as _m
    from app import db as _db
    errs, ok = [], []

    def add():
        try:
            ok.append(_m.add("v041 동시 등록 곡", "v041동시가수")["id"])
        except _m.MusicError as e:
            errs.append(str(e))
    ts = [threading.Thread(target=add) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(ok) == 1 and len(errs) == 7
    assert _db.q1("SELECT COUNT(*) n FROM music WHERE norm_key=?", (_m.norm_key("v041 동시 등록 곡", "v041동시가수"),))["n"] == 1
    # 미사용 곡이 정확히 N개일 때 여러 작업이 동시에 자동 예약해도 같은 곡을 두 번 예약하지 않는다
    for i in range(3):
        _m.add(f"v041 동시 예약 곡 {i}", "v041예약가수")
    # (앞선 테스트들이 재사용 허용·원고 감지로 남긴 기록은 대상이 아니다 — 이번에 동시에 예약한 작업만 본다)
    before = {r["music_id"] for r in _db.q("SELECT music_id FROM music_uses WHERE state IN ('reserved','produced','published')")}
    jobs = [new_job()["id"] for _ in range(6)]
    res = []
    ts = [threading.Thread(target=lambda j=j: res.append(_m.auto_assign(j))) for j in jobs]
    [t.start() for t in ts]
    [t.join() for t in ts]
    q = ",".join("?" * len(jobs))
    rows = _db.q(f"SELECT music_id FROM music_uses WHERE job_id IN ({q}) AND state IN ('reserved','produced','published')", jobs)
    ids = [r["music_id"] for r in rows]
    assert ids and len(ids) == len(set(ids))                                                      # 같은 곡 중복 예약 없음
    assert not (set(ids) & before)                                                                # 이미 쓰인 곡을 다시 예약하지 않음
    for j in jobs:
        _m.release_job(j)


def test_v041_swap_song_links_and_protects_manuscript():
    from app import music as _m
    ph = "🎧 오늘의 아래 PICK"
    base = ("본문 첫 줄\n\n🎧 오늘의 아래 PICK\n\n옛가수 – 옛 노래\n\n옛 노래 커버 중에 제 기준 1등!\n"
            "[YouTube에서 듣기](https://www.youtube.com/watch?v=old1)\n\n## 🍽️ 아래의 한줄평\n\n한줄평 문장.\n\n#태그1 #태그2")
    # 1) 기존 링크 O · 새 링크 X → 기존 링크 제거
    t1, n1 = _m.swap_in_manuscript(base, {"title": "새 노래", "artist": "새가수", "url": ""}, ph)
    assert "old1" not in t1 and "새가수 – 새 노래" in t1 and "[YouTube에서 듣기]" not in t1 and any("링크" in x for x in n1)
    assert any("이전 곡" in x for x in n1)                                                          # ‘옛 노래 커버…’ 이유 문구 확인 안내
    # 2) 둘 다 O → 정확히 교체
    t2, _ = _m.swap_in_manuscript(base, {"title": "새 노래", "artist": "새가수", "url": "https://www.youtube.com/watch?v=new2"}, ph)
    assert "[YouTube에서 듣기](https://www.youtube.com/watch?v=new2)" in t2 and "old1" not in t2
    # 3) 기존 링크 X · 새 링크 O → 추천곡 코너 끝에 추가(한줄평 앞)
    nolink = base.replace("[YouTube에서 듣기](https://www.youtube.com/watch?v=old1)\n", "")
    t3, n3 = _m.swap_in_manuscript(nolink, {"title": "새 노래", "artist": "새가수", "url": "https://music.example.com/x"}, ph)
    assert "[듣기](https://music.example.com/x)" in t3
    assert t3.index("[듣기](https://music.example.com/x)") < t3.index("## 🍽️ 아래의 한줄평") and any("링크 줄" in x for x in n3)
    # 곡 줄·링크 줄 외에는 그대로
    keep = lambda t: [ln for ln in t.split("\n") if "노래" not in ln.split("커버")[0] and "듣기" not in ln and ln.strip()]  # noqa: E731
    for t in (t1, t2, t3):
        assert keep(t) == keep(base)
    # 한줄평이 ## 없이 이모지로만 시작하는 원고(실제 사용 형식)도 코너 끝을 정확히 찾는다
    plain = "🎧 오늘의 아래 PICK\n\n용가수 – 용 노래\n좋아하는 곡이라 골랐다.\n\n🌍 아래의 한줄평\n\n한줄평.\n\n#태그"
    t4, _ = _m.swap_in_manuscript(plain, {"title": "새 노래", "artist": "새가수", "url": "https://music.example.com/y"}, ph)
    assert t4.index("[듣기](https://music.example.com/y)") < t4.index("🌍 아래의 한줄평")
    assert t4.replace("새가수 – 새 노래", "용가수 – 용 노래").replace("[듣기](https://music.example.com/y)\n", "") == plain
    # API: 곡만 바꾸기는 새 원고 버전 + 안내를 돌려준다
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID.replace("테스트 설명 한 줄", "테스트 설명 한 줄\n[듣기](https://music.example.com/old)"))
    s = _song("v041 바꿀 곡", "v041교체가수")
    sw = C.post(f"/api/jobs/{jid}/music/swap", json={"part": 1, "music_id": s["id"]}).json()
    newest = next(x for x in C.get(f"/api/jobs/{jid}").json()["drafts"] if x["part"] == 1)
    assert "v041교체가수 – v041 바꿀 곡" in newest["manuscript"] and "music.example.com/old" not in newest["manuscript"]
    assert sw["notes"] and not C.get(f"/api/jobs/{jid}/music").json()["mismatches"]
    assert [u["state"] for u in _music_uses(jid) if u["state"] != "released"] == ["produced"]


def test_v041_model_choice_not_replaced_without_cache(codex, tmp_path):
    from app import codex_runner
    home = tmp_path / "codex_home"
    (home / "models_cache.json").unlink()                                                         # 모델 캐시 없음
    codex_runner._status_cache.clear()
    # 재현: 명시적으로 고른 모델·추론 강도가 None(CLI 기본)으로 바뀌던 문제 → 실행하지 않음
    with pytest.raises(ValueError):
        codex_runner.validate_choice("model-top", "medium")
    with pytest.raises(ValueError):
        codex_runner.validate_choice(None, "high")
    assert codex_runner.validate_choice(None, None) == (None, None)                                # ‘CLI 기본 모델’을 직접 고른 경우만
    j = _codex_job()
    r = C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert r.status_code == 400 and "CLI 기본값으로 바꾸지 않고" in r.json()["detail"]
    assert not codex_runner.is_running() and C.get(f"/api/jobs/{j['id']}").json()["status"] == "draft"
    # 사용자가 CLI 기본 모델을 고른 경우(모델 비움)는 실행
    run = _run_codex(j["id"], {"which": "new"})
    assert run["state"] == "done" and run["model"] is None


def test_v041_codex_start_failure_restores_state_and_music(codex):
    from app import codex_runner
    from app import db as _db
    s = _song("v041 시작실패 곡", "v041실패가수")
    j = _codex_job()
    jid = j["id"]
    before = _db.q1("SELECT status, mode, gen_state FROM jobs WHERE id=?", (jid,))
    runs_before = set(__import__("app.package", fromlist=["x"]).all_runs(jid))
    orig = codex_runner.guard_writable
    codex.setattr(codex_runner, "guard_writable", lambda: False)
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    codex.setattr(codex_runner, "guard_writable", orig)
    assert r.status_code == 409 and "보호 기록" in r.json()["detail"]
    after = _db.q1("SELECT status, mode, gen_state FROM jobs WHERE id=?", (jid,))
    assert after == before                                                                         # DB 실행 상태 복구(‘실행 중’ 남지 않음)
    assert all(u["state"] == "released" for u in _music_uses(jid)) and _music_uses(jid)            # 이번에 예약한 곡 반납
    assert next(m for m in C.get("/api/music").json()["items"] if m["id"] == s["id"])["state"] == "unused"
    from app import package as _pk
    assert set(_pk.all_runs(jid)) == runs_before                                                   # 이번에 만든 회차 폴더 제거
    assert not codex_runner.is_running(jid)


def test_v041_guard_save_failure_during_start_stops_codex(codex):
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "hang")
    calls = {"n": 0}
    orig = codex_runner._guard_write

    def flaky(d):
        calls["n"] += 1
        return orig(d) if calls["n"] <= 2 else False                                               # 실행 전 점검·시작 중 기록만 성공
    codex.setattr(codex_runner, "_guard_write", flaky)
    j = _codex_job()
    r = C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"})
    assert r.status_code == 200
    run = _wait_codex(j["id"])["run"]
    codex.setattr(codex_runner, "_guard_write", orig)
    assert run["state"] == "failed" and run["reason"] == "guard" and "보호 기록" in run["message"]
    assert run["kill_confirmed"] is True and not codex_runner.is_running(j["id"])                   # 바로 멈추고 종료 확인
    codex_runner._guard_clear(j["id"])


def test_v041_restart_during_start_blocks_until_no_codex(monkeypatch):
    from app import codex_runner
    jid = 778001
    with codex_runner._glock:
        codex_runner._guard_write({str(jid): {"job_id": jid, "run": "x", "run_dir": "", "pids": {}, "starting": True, "app_pid": 1}})
    # 실행 중인 codex 프로세스가 없음이 확인되면 기록을 지우고 막지 않는다
    monkeypatch.setattr(codex_runner, "_codex_procs", lambda: [])
    assert codex_runner.restore_guards() == [] and codex_runner._guard_load() == {}
    # 목록을 읽지 못하면(확인 불가) 정리·삭제·실행 차단
    with codex_runner._glock:
        codex_runner._guard_write({str(jid): {"job_id": jid, "run": "x", "run_dir": "", "pids": {}, "starting": True}})
    monkeypatch.setattr(codex_runner, "_codex_procs", lambda: None)
    assert codex_runner.restore_guards() == [jid] and codex_runner.is_running(jid)
    assert codex_runner.run_status(jid)["blocked"]
    # codex로 보이는 프로세스가 있으면: 앱이 끝내지 않고(사용자가 따로 띄운 것일 수 있음) 끝날 때까지 차단
    p = _sleeper()
    try:
        monkeypatch.setattr(codex_runner, "_codex_procs", lambda: [p.pid])
        c = codex_runner.cancel(jid)                                                               # ‘종료 다시 확인’
        assert c["kill_confirmed"] is False and p.poll() is None and codex_runner.is_running(jid)
    finally:
        p.kill()
        p.wait()
    c = codex_runner.cancel(jid)
    assert c["kill_confirmed"] is True and not codex_runner.is_running(jid)
    monkeypatch.setattr(codex_runner, "_codex_procs", lambda: [])
    codex_runner._runs.pop(jid, None)
    codex_runner._guard_clear(jid)


def test_v041_cleanup_lock_and_other_job_reference(codex):
    from app import cleanup as _cl
    from app import db as _db
    from app import media as _media
    j = _codex_job()
    jid = j["id"]
    # 정리·삭제가 진행 중이면(검사와 삭제 사이) Codex 시작·제작 자료 만들기는 거절
    with _cl.exclusive("테스트"):
        assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).status_code == 409
        assert C.post(f"/api/jobs/{jid}/package").status_code == 409
        assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
        assert C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true").status_code == 409
    from app import codex_runner
    assert not codex_runner.is_running(jid) and C.get(f"/api/jobs/{jid}").json()["status"] == "draft"
    # 다른 작업이 이 작업 폴더 안의 파일을 원본(src_path)으로 쓰고 있으면 이 작업을 지우지 않는다
    other = new_job()
    m = _db.q1("SELECT * FROM media WHERE job_id=? LIMIT 1", (jid,))
    f = _media.media_path(m)
    assert f.exists()
    with _db.tx() as c:
        c.execute("INSERT INTO media(job_id, kind, original_name, stored_name, src_path, size, created_at) VALUES(?,?,?,?,?,?,?)",
                  (other["id"], "image", "참조.jpg", "", str(f), f.stat().st_size, _db.now()))
    r = C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true")
    assert r.status_code >= 400 and "보호 대상" in r.json()["detail"]
    assert f.exists() and C.get(f"/api/jobs/{jid}").status_code == 200
    with _db.tx() as c:
        c.execute("DELETE FROM media WHERE job_id=?", (other["id"],))


def test_v041_db_upgrade_failure_leaves_no_partial_schema(monkeypatch):
    import sqlite3
    from app import db
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, category_id TEXT, title TEXT)")           # 열이 적은 옛 DB
    c.execute("INSERT INTO jobs(category_id, title) VALUES('x', '[테스트] 옛 작업')")
    c.commit()
    monkeypatch.setattr(db, "SCHEMA_V4", db.SCHEMA_V4 + "\nCREATE TABLE zz_partial(a);\nTHIS IS BROKEN;\n")
    with pytest.raises(sqlite3.Error):
        db.upgrade(c, 0)
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"jobs"}                                                                      # 새 표·부분 표 없음
    assert [r[1] for r in c.execute("PRAGMA table_info(jobs)")] == ["id", "category_id", "title"]  # 열 추가도 되돌림
    assert c.execute("PRAGMA user_version").fetchone()[0] == 0
    assert c.execute("SELECT title FROM jobs").fetchone()[0] == "[테스트] 옛 작업"                   # 기존 데이터 그대로
    monkeypatch.undo()
    db.upgrade(c, 0)
    assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert {"music", "music_uses"} <= {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert c.execute("SELECT title, uid FROM jobs").fetchone() == ("[테스트] 옛 작업", "job1")


def test_v041_music_shortage_needs_user_choice():
    from app import music as _m
    from app import db as _db
    from app import package as _pk
    _song("v041 부족 테스트 곡", "v041부족가수")
    # 미사용 곡을 모두 다른 작업에 예약해 두고, 2편 작업을 만든다
    hold = new_job()["id"]
    pool = _m.available_ids()
    for i, mid in enumerate(pool):
        _m._use(mid, hold, i + 1, "auto", "reserved")
    _song("v041 남은 한 곡", "v041부족가수")
    j = new_job()
    jid = j["id"]
    C.put(f"/api/jobs/{jid}/answers", json={"answers": {"국내여행!D30": "2편"}})
    runs0 = set(_pk.all_runs(jid))
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    assert r.status_code == 409 and r.json()["code"] == "music_short" and r.json()["parts"] == [2]
    assert set(_pk.all_runs(jid)) == runs0 and not _music_uses(jid)                                # 회차·예약 없이 멈춤(AI 추천으로 넘기지 않음)
    sh = C.get(f"/api/jobs/{jid}/music").json()["shortage"]
    assert sh["parts"] == [2] and sh["available"] == 1
    # 사용자가 2편은 기존 추천 방식을 고름 → 제작 자료 생성, 1편만 목록 곡 예약
    st = C.post(f"/api/jobs/{jid}/music/fallback", json={"parts": [2]}).json()
    assert st["fallback"] == [2] and not st["shortage"]["parts"]
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    assert r.status_code == 200, r.text
    assert [(u["part"], u["title"]) for u in _music_uses(jid)] == [(1, "v041 남은 한 곡")]
    md = (Path(r.json()["run_dir"]) / "자료" / "07_추천곡.md").read_text(encoding="utf-8")
    assert "2편: 사용자가 기존 추천 방식을 골랐습니다" in md
    # 질문지에 ‘가수 – 곡명’으로 직접 적은 곡은 목록 곡보다 우선(질문지 곡으로 예약)
    q = new_job("restaurant")
    cat = C.get("/api/categories/restaurant").json()
    cell = next(f"{sh_['name']}!{b['cell']}" for sh_ in cat["questions"]["sheets"] for b in sh_["blocks"]
                if b.get("type") == "question" and ("추천곡" in (b.get("question") or "") or "PICK" in (b.get("question") or "")))
    C.put(f"/api/jobs/{q['id']}/answers", json={"answers": {cell: "질문지가수 – 질문지 곡"}})
    res = _m.auto_assign(q["id"])
    assert res["questionnaire"] and [(u["pick"], u["title"]) for u in _music_uses(q["id"])] == [("questionnaire", "질문지 곡")]
    _m.release_job(hold)
    _m.release_job(jid)
    _m.release_job(q["id"])


def test_v041_run_uses_model_shown_in_confirm(codex):
    """화면 검수에서 찾은 결함: 확인 창에서 고른 모델이 아니라 화면을 다시 그린 뒤의 값(CLI 기본)으로 실행되던 문제.
    서버: 고른 모델 그대로 실행·기록(로그에 None 노출 없음). 화면: 확인 직후 선택을 읽고, 다시 그릴 때 선택을 유지(정적 점검)."""
    j = _codex_job()
    run = _run_codex(j["id"], {"which": "new", "model": "model-small", "effort": None})
    assert run["state"] == "done" and run["model"] == "model-small"
    first = next(l["msg"] for l in run["log"] if l["msg"].startswith("Codex를 실행합니다"))
    assert "model-small" in first and "None" not in first and "모델 기본" in first
    assert C.get("/api/settings").json()["settings"]["codex_model"] == "model-small"                                # 마지막 선택 기억(빈 값으로 덮지 않음)
    js = (ROOT / "web/js/views/codex_panel.js").read_text(encoding="utf-8")
    body = js[js.index("async function run(body"):js.index("async function poll()")]
    assert body.index("const choice = picker.value()") < body.index("paintControls()")       # 다시 그리기 전에 선택을 읽음
    assert "...picker.value()" not in body and body.count("...choice") == 2               # 첫 시작·음악 처리 뒤 재시작 모두 같은 선택
    paint = js[js.index("function paintControls()"):js.index("async function run(body")]
    assert "picker && picker.ready() ? picker.value()" in paint and "explicit: true" in paint
    st = (ROOT / "web/js/views/settings.js").read_text(encoding="utf-8")
    assert "if (!first.ready())" in st                                                    # 확인할 수 없는 모델을 CLI 기본으로 저장하지 않음


# ───────────────────────── v0.4.2 최종 안정화 회귀 테스트
def _guard_reset():
    """테스트 정리: 보호 기록 문제 표시를 지우고 정상 기록으로(다음 테스트가 막히지 않게)"""
    from app import codex_runner
    codex_runner._guard_problem = None
    with codex_runner._glock:
        codex_runner._guard_write({})
    for f in codex_runner._guard_path().parent.glob("codex_guard.broken-*.json"):
        f.unlink()


def test_v042_corrupt_guard_blocks_and_is_not_overwritten(codex):
    from app import codex_runner
    gp = codex_runner._guard_path()
    j = _codex_job()
    jid = j["id"]
    try:
        for bad in ("{망가진 기록", "", "[]", '{"x": {"foo": 1}}'):                                 # JSON 아님·빈 파일·형식 아님·알 수 없는 항목
            codex_runner._guard_problem = None
            gp.write_text(bad, encoding="utf-8")
            # 재현: 손상 기록을 빈 기록으로 처리 → 재시작 때 보호 복구 실패·쓰기 가능으로 판단·빈 기록으로 덮어씀
            assert codex_runner.restore_guards() == []
            g = codex_runner.guard_problem()
            assert g and g["kind"] == "corrupt" and "보호 기록 복구" in g["message"], bad
            assert codex_runner.guard_writable() is False
            assert gp.read_text(encoding="utf-8") == bad                                                # 덮어쓰지 않음
            assert codex_runner.is_running() and codex_runner.is_running(jid)                           # 어느 작업이 위험한지 모름 → 모두 보호
            assert any(Path(d).name == "work" for d in codex_runner.running_dirs())
        # 새 AI 실행·삭제·정리·회차 만들기 모두 원인 안내와 함께 거부
        r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
        assert r.status_code == 409 and r.json().get("code") == "guard_problem" and "codex_guard.json" in r.json()["detail"]
        r = C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true")
        assert r.status_code == 409 and r.json().get("code") == "guard_problem"
        assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
        assert C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json().get("code") == "guard_problem"
        assert C.get("/api/codex/status").json()["guard_problem"]["kind"] == "corrupt"
        assert C.get(f"/api/jobs/{jid}").status_code == 200
        bad = gp.read_text(encoding="utf-8")
        # 복구: 확인 없이 거부 / codex가 남아 있거나 목록을 못 읽으면 거부(차단 유지)
        assert C.post("/api/codex/guard/recover", json={}).status_code == 400
        codex.setattr(codex_runner, "_codex_procs", lambda: [4242])
        r = C.post("/api/codex/guard/recover", json={"confirm": True})
        assert r.status_code == 409 and "4242" in r.json()["detail"] and codex_runner.guard_problem()
        codex.setattr(codex_runner, "_codex_procs", lambda: None)
        assert C.post("/api/codex/guard/recover", json={"confirm": True}).status_code == 409
        assert gp.read_text(encoding="utf-8") == bad
        # codex가 없음을 확인하면 손상 파일은 보관하고 새 기록
        codex.setattr(codex_runner, "_codex_procs", lambda: [])
        r = C.post("/api/codex/guard/recover", json={"confirm": True}).json()
        assert r["mode"] == "reset" and r["kept"]
        assert Path(r["kept"]).read_text(encoding="utf-8") == bad                                       # 원본 보관
        assert json.loads(gp.read_text(encoding="utf-8")) == {} and codex_runner.guard_problem() is None
        assert not codex_runner.is_running()
        run = _run_codex(jid)                                                                           # 정상 실행은 다시 가능
        assert run["state"] == "done"
    finally:
        _guard_reset()


def test_v042_unreadable_guard_then_reread_restores_protection(codex, tmp_path):
    from app import codex_runner
    real = codex_runner._guard_path
    folder = tmp_path / "guard_dir"
    folder.mkdir()
    p = _sleeper()
    jid = 779001
    try:
        codex.setattr(codex_runner, "_guard_path", lambda: folder)                                       # 읽기 실패(폴더라 읽을 수 없음)
        codex_runner._guard_problem = None
        assert codex_runner.restore_guards() == []
        g = codex_runner.guard_problem()
        assert g and g["kind"] == "unreadable" and codex_runner.guard_writable() is False
        assert folder.is_dir() and codex_runner.is_running()
        # 파일을 다시 읽을 수 있게 되면 그 기록으로 보호를 되살림(지우지 않음)
        _time.sleep(0.3)
        ct = codex_runner._ctime(p.pid)
        codex.setattr(codex_runner, "_guard_path", real)
        with codex_runner._glock:
            codex_runner._guard_write({str(jid): {"job_id": jid, "run": "x", "run_dir": "", "pids": {str(p.pid): ct}, "parent": p.pid}})
        r = codex_runner.recover_guard()
        assert r["mode"] == "reread" and r["restored"] == [jid]
        assert codex_runner.guard_problem() is None and codex_runner.is_running(jid) and codex_runner.run_status(jid)["blocked"]
        assert str(jid) in json.loads(real().read_text(encoding="utf-8"))
        # 정상 종료가 확인되면 보호 해제
        p.kill()
        p.wait()
        c = codex_runner.cancel(jid)
        assert c["kill_confirmed"] is True and not codex_runner.is_running(jid)
        assert str(jid) not in json.loads(real().read_text(encoding="utf-8"))
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        codex_runner._runs.pop(jid, None)
        _guard_reset()


def test_v042_guard_failure_during_run_stops_and_confirms(codex):
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "hang")
    codex.setattr(codex_runner, "GUARD_RECHECK_SEC", 1)
    gp = codex_runner._guard_path()
    try:
        # 1) 실행 중 저장 실패(쓰기 불가) → 즉시 멈추고 종료 확인, 끝나면 정상으로 돌아옴
        j = _codex_job()
        assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
        _wait_pid(j["id"])
        orig = codex_runner._guard_write
        codex.setattr(codex_runner, "_guard_write", lambda d: False)
        run = _wait_codex(j["id"])["run"]
        codex.setattr(codex_runner, "_guard_write", orig)
        assert run["state"] == "failed" and run["reason"] == "guard" and run["kill_confirmed"] is True
        codex_runner._guard_clear(j["id"])
        assert not codex_runner.is_running() and codex_runner.guard_problem() is None
        # 2) 실행 중 기록 파일 손상 → 멈추고 종료 확인, 손상 파일은 덮어쓰지 않고 이후 실행 차단
        j2 = _codex_job()
        assert C.post(f"/api/jobs/{j2['id']}/codex/start", json={"which": "new"}).status_code == 200
        _wait_pid(j2["id"])
        gp.write_text("{깨짐", encoding="utf-8")
        run = _wait_codex(j2["id"])["run"]
        assert run["state"] == "failed" and run["reason"] == "guard" and run["kill_confirmed"] is True
        assert gp.read_text(encoding="utf-8") == "{깨짐" and codex_runner.guard_problem()["kind"] == "corrupt"
        r = C.post(f"/api/jobs/{_codex_job()['id']}/codex/start", json={"which": "new"})
        assert r.status_code == 409 and r.json()["code"] == "guard_problem"
    finally:
        _guard_reset()


def test_v042_normal_guard_files_stay_compatible(codex):
    """기존 사용자 데이터 호환: 파일 없음·빈 기록·지난 버전 형식(끝난 프로세스)은 문제로 보지 않고 실행을 막지 않는다"""
    from app import codex_runner
    gp = codex_runner._guard_path()
    try:
        codex_runner._guard_problem = None
        if gp.exists():
            gp.unlink()
        assert codex_runner.restore_guards() == [] and codex_runner.guard_problem() is None and codex_runner.guard_writable()
        done = _sleeper(0)
        done.wait()
        with codex_runner._glock:
            codex_runner._guard_write({"779002": {"job_id": 779002, "run": "r", "run_dir": "", "pids": {str(done.pid): 1},
                                                  "parent": done.pid, "started": 1.0, "tracking": codex_runner.TRACKING}})
        assert codex_runner.restore_guards() == [] and codex_runner._guard_load() == {}
        assert codex_runner.guard_problem() is None and not codex_runner.is_running()
        assert C.get("/api/codex/status").json()["guard_problem"] is None
        assert _run_codex(_codex_job()["id"])["state"] == "done"
    finally:
        _guard_reset()


def _overseas_two_parts(q1="", q2=""):
    j = new_job("overseas_travel")
    ans = {"1일차!D29": q1, "2일차!D10": "둘째 날(테스트)"}
    if q2:
        ans["2일차!D29"] = q2
    C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {k: v for k, v in ans.items() if v}})
    return j["id"]


def test_v042_multipart_questionnaire_song_counts_in_shortage():
    from app import music as _m
    from app import package as _pk
    hold = new_job()["id"]
    for i, mid in enumerate(_m.available_ids()):                                                     # 남은 곡을 모두 다른 작업이 예약
        _m._use(mid, hold, i + 1, "auto", "reserved")
    _song("v042 유일한 곡", "v042가수")                                                               # 미사용 곡 1개
    # 재현: 해외여행 2편, 1편 질문지에 그 곡을 직접 지정 → 2편에 줄 곡이 없는데 부족 안내 없이 진행되던 문제
    jid = _overseas_two_parts(q1="v042가수 – v042 유일한 곡")
    st = C.get(f"/api/jobs/{jid}/music").json()
    assert [r["part"] for r in st["parts"]] == [1, 2]
    sh = st["shortage"]
    assert sh["parts"] == [2] and sh["available"] == 0 and sh["questionnaire"] == [1]
    runs0 = set(_pk.all_runs(jid))
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    assert r.status_code == 409 and r.json()["code"] == "music_short" and r.json()["parts"] == [2]
    assert r.json()["questionnaire"] == [1] and "질문지에 직접 적은 곡(1편)" in r.json()["detail"]
    assert set(_pk.all_runs(jid)) == runs0 and not _music_uses(jid)                                    # 회차·예약 없이 멈춤
    with pytest.raises(_m.MusicShort):
        _m.auto_assign(jid, strict=True)
    assert not _music_uses(jid)
    # 사용자가 2편을 기존 추천 방식으로 고르면 진행: 1편은 질문지 곡, 2편은 예약 없음
    C.post(f"/api/jobs/{jid}/music/fallback", json={"parts": [2]})
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    assert r.status_code == 200, r.text
    assert [(u["part"], u["pick"], u["title"]) for u in _music_uses(jid)] == [(1, "questionnaire", "v042 유일한 곡")]
    # 같은 곡을 두 편 질문지에 적어도 중복 배정하지 않음(2편은 다른 미사용 곡)
    _song("v042 둘째 곡", "v042가수")
    _m.release_job(jid)
    jid2 = _overseas_two_parts(q1="v042가수 – v042 유일한 곡", q2="v042가수 – v042 유일한 곡")
    assert C.get(f"/api/jobs/{jid2}/music").json()["shortage"]["parts"] == []
    res = _m.auto_assign(jid2, strict=True)
    uses = _music_uses(jid2)
    assert [(u["part"], u["pick"]) for u in uses] == [(1, "questionnaire"), (2, "auto")] and len({u["title"] for u in uses}) == 2
    assert res["assigned"][0]["part"] == 2
    # 음악 목록을 쓰지 않는 기존 방식(곡이 비어 있거나 자동 등록 곡만)은 그대로 — 부족 안내 없음
    sh = _m.shortage(jid2)
    assert sh["empty"] is False
    for jj in (hold, jid, jid2):
        _m.release_job(jj)


def test_v042_package_failure_releases_new_reservations_and_run(monkeypatch):
    from app import music as _m
    from app import package as _pk
    from app import db as _db
    _song("v042 실패 복구 곡", "v042복구가수")
    j = new_job()
    jid = j["id"]
    runs0 = set(_pk.all_runs(jid))

    def boom(*a, **k):
        raise RuntimeError("테스트: 예약 뒤 실패")
    monkeypatch.setattr(_pk, "_info", boom)
    with pytest.raises(RuntimeError):
        _pk.build_package(_db.q1("SELECT * FROM jobs WHERE id=?", (jid,)), "work")
    assert set(_pk.all_runs(jid)) == runs0                                                            # 회차 폴더 되돌림
    assert all(u["state"] == "released" for u in _music_uses(jid))                                    # 이번 예약 반납
    assert not _pk.run_dir(jid, "x").parent.exists() or not any(_pk.run_dir(jid, "x").parent.iterdir())
    monkeypatch.undo()
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})                                     # 다시 하면 정상
    assert r.status_code == 200 and [u["state"] for u in _music_uses(jid) if u["state"] != "released"] == ["reserved"]
    _m.release_job(jid)


SAME_LINE_FORMS = {
    "곡만": ("옛가수 – 옛 곡", None),
    "다른 줄": ("옛가수 – 옛 곡\n[YouTube에서 듣기](https://youtu.be/old0001)", "https://youtu.be/old0001"),
    "같은 줄 주소": ("옛가수 – 옛 곡 https://youtu.be/old0001", "https://youtu.be/old0001"),
    "같은 줄 링크": ("**옛가수 – 옛 곡** [YouTube에서 듣기](https://youtu.be/old0001)", "https://youtu.be/old0001"),
    "곡 링크": ("[옛가수 – 옛 곡](https://youtu.be/old0001)", "https://youtu.be/old0001"),
    "구분선": ("옛가수 – 옛 곡 | https://youtu.be/old0001", "https://youtu.be/old0001"),
}


def test_v042_same_line_song_url_parse_and_swap():
    from app import music as _m
    H = "🎧 오늘의 아래 PICK"
    for name, (block, url) in SAME_LINE_FORMS.items():
        ms = f"[테스트] 제목\n\n본문 한 줄 – 대시 포함\n\n{H}\n{block}\n잔잔해서 골랐다\n\n🌍 아래의 한줄평\n좋았다\n\n#태그"
        sec = _m.pick_section(ms, H)
        assert sec and (sec["artist"], sec["title"]) == ("옛가수", "옛 곡") and (sec["url"] or None) == url, name
        for new in ({"title": "새 곡", "artist": "새가수", "url": "https://youtu.be/new0002"}, {"title": "새 곡", "artist": "새가수", "url": ""}):
            for crlf in (False, True):
                src = ms.replace("\n", "\r\n") if crlf else ms
                out, notes = _m.swap_in_manuscript(src, new, H)
                assert ("\r\n" in out) == crlf
                got = _m.pick_section(out, H)
                assert (got["artist"], got["title"], got["url"]) == ("새가수", "새 곡", new["url"]), (name, new["url"])
                assert "old0001" not in out and "옛 곡" not in out.split(H)[1].split("잔잔해서")[0]
                o = out.replace("\r\n", "\n").split("\n")
                assert o[:4] == ms.split("\n")[:4] and o[-5:] == ms.split("\n")[-5:], name               # 코너 밖 원고 그대로
                assert "잔잔해서 골랐다" in o                                                           # 고른 이유는 고치지 않음
                if url and not new["url"]:
                    assert any("링크를 지웠습니다" in n for n in notes)
    # 고른 이유가 이전 곡을 말하면 안내
    ms = f"본문\n\n{H}\n옛가수 – 옛 곡 https://youtu.be/old0001\n옛가수의 목소리가 좋아서\n"
    _, notes = _m.swap_in_manuscript(ms, {"title": "새 곡", "artist": "새가수", "url": ""}, H)
    assert any("이전 곡" in n for n in notes)
    # 목록 등록·붙여 넣기 형식도 같은 줄 링크를 나눔
    assert _m.parse_line("[가수A – 곡B](https://youtu.be/x1)") == {"artist": "가수A", "title": "곡B", "url": "https://youtu.be/x1", "note": ""}
    assert _m.parse_line("가수A – 곡B [듣기](https://youtu.be/x2)")["title"] == "곡B"
    assert _m.parse_line("가수A – 곡B | https://a.b/c | 메모") == {"artist": "가수A", "title": "곡B", "url": "https://a.b/c", "note": "메모"}


def test_v042_same_line_song_recorded_as_produced():
    """같은 줄 형식의 원고도 실제 원고 곡으로 인식해 기록(인식 실패로 ‘불일치’가 되던 문제)"""
    a = _song("v042 같은줄 곡", "v042같은줄가수", "https://youtu.be/same001")
    jid = new_job()["id"]
    C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": a["id"]})
    ms = VALID.replace("테스트 가수 – 테스트 곡", "v042같은줄가수 – v042 같은줄 곡 [YouTube에서 듣기](https://youtu.be/same001)")
    assert ms != VALID
    _draft(jid, 1, ms)
    st = C.get(f"/api/jobs/{jid}/music").json()
    assert not st["mismatches"] and [(u["title"], u["state"]) for u in _music_uses(jid)] == [("v042 같은줄 곡", "produced")]
    from app import music as _m
    _m.release_job(jid)


# ───────────────────────── v0.4.3 최종 최소 범위 안정화 회귀 테스트
def test_v043_incomplete_guard_with_live_process_blocks_and_is_kept(codex):
    """검수 재현: 실행 중인(실제 sleep) 프로세스의 PID가 parent에만 있고 pids가 비었거나 빠진 기록
    → 종료로 보지 않고 기록 보존·실행·삭제·정리 차단, 그 PID가 끝난 것이 확인될 때만 복구"""
    from app import codex_runner
    gp = codex_runner._guard_path()
    p = _sleeper()
    j = _codex_job()
    jid = j["id"]
    try:
        _time.sleep(0.3)
        ct = codex_runner._ctime(p.pid)
        cases = [
            {str(jid): {"job_id": jid, "parent": p.pid}},                                                # PID 목록 누락
            {str(jid): {"job_id": jid, "run": "x", "run_dir": "", "parent": p.pid, "pids": {}, "starting": True}},  # 시작 중 기록에 부모 PID만
            {str(jid): {"job_id": jid, "parent": p.pid, "pids": {str(p.pid + 4): ct}}},                  # 부모 PID가 목록에 없음
            {str(jid): {"job_id": jid, "parent": p.pid, "pids": {}}},                                    # 검수 재현(빈 PID 목록)
        ]
        for rec in cases:
            codex_runner._guard_problem = None
            raw = json.dumps(rec)
            gp.write_text(raw, encoding="utf-8")
            assert codex_runner.restore_guards() == []
            g = codex_runner.guard_problem()
            assert g and g["kind"] == "incomplete" and "보호 기록 복구" in g["message"], raw
            assert codex_runner.is_running() and codex_runner.is_running(jid)
            assert codex_runner.guard_writable() is False
            assert gp.read_text(encoding="utf-8") == raw                                                # 빈 기록으로 덮어쓰지 않음
            assert p.poll() is None                                                                     # 앱이 끝내지 않음
        r = C.delete(f"/api/jobs/{jid}?confirm=true&work_done=true")
        assert r.status_code == 409 and r.json().get("code") == "guard_problem"
        assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"}).json().get("code") == "guard_problem"
        assert C.post(f"/api/jobs/{jid}/cleanup?confirm=true&work_done=true&ack_unsaved=true").status_code == 409
        assert C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json().get("code") == "guard_problem"
        assert C.get(f"/api/jobs/{jid}").status_code == 200
        # 복구: codex 이름 프로세스가 없어도 기록에 남은 PID가 살아 있으면 해제하지 않음(차단·기록 유지)
        codex.setattr(codex_runner, "_codex_procs", lambda: [])
        r = C.post("/api/codex/guard/recover", json={"confirm": True})
        assert r.status_code == 409 and str(p.pid) in r.json()["detail"] and codex_runner.guard_problem()
        assert gp.read_text(encoding="utf-8") == raw and codex_runner.is_running(jid)
        # 그 프로세스가 끝난 것이 확인되면 불완전한 기록은 보관하고 새 기록
        p.kill()
        p.wait()
        r = C.post("/api/codex/guard/recover", json={"confirm": True}).json()
        assert r["mode"] == "reset" and Path(r["kept"]).read_text(encoding="utf-8") == raw
        assert json.loads(gp.read_text(encoding="utf-8")) == {}
        assert codex_runner.guard_problem() is None and not codex_runner.is_running()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        _guard_reset()


def test_v043_guard_entry_structure_checked_on_every_path(codex):
    """프로그램 실행 중 잘못된 항목을 써도 쓰기 가능으로 판단하지 않음 / 실행 중 저장 경로도 같은 기준
    / 정상 ‘시작 중’·지난 버전 기록은 그대로 / 복구 때 정상 항목은 보존"""
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "hang")
    codex.setattr(codex_runner, "GUARD_RECHECK_SEC", 1)
    gp = codex_runner._guard_path()
    keep = _sleeper()
    try:
        # 1) 실행 중(재시작 없이) 잘못된 항목을 쓰면 guard_writable() False·파일 그대로·새 실행 거부
        for bad in ({"x": {"foo": 1}}, {"5": {"job_id": "5", "pids": {"1": 1}}}, {"6": {"job_id": 6, "pids": {"abc": 1}}},
                    {"7": {"job_id": 7, "pids": []}}, {"8": {"job_id": 8, "pids": {"9": 1}, "parent": "9"}}):
            codex_runner._guard_problem = None
            raw = json.dumps(bad)
            gp.write_text(raw, encoding="utf-8")
            assert codex_runner.guard_writable() is False, raw
            assert gp.read_text(encoding="utf-8") == raw and codex_runner.guard_problem()["kind"] == "corrupt"
            r = C.post(f"/api/jobs/{_codex_job()['id']}/codex/start", json={"which": "new"})
            assert r.status_code == 409 and r.json()["code"] == "guard_problem"
            assert gp.read_text(encoding="utf-8") == raw
        _guard_reset()
        # 2) 실행 중 저장 경로: 실행 도중 불완전한 기록으로 바뀌면 멈추고 종료 확인, 기록은 그대로
        j = _codex_job()
        assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
        pid = _wait_pid(j["id"])
        raw = json.dumps({str(j["id"]): {"job_id": j["id"], "parent": pid, "pids": {}}})
        gp.write_text(raw, encoding="utf-8")
        run = _wait_codex(j["id"])["run"]
        assert run["state"] == "failed" and run["reason"] == "guard" and run["kill_confirmed"] is True
        assert gp.read_text(encoding="utf-8") == raw and codex_runner.guard_problem()["kind"] == "incomplete"
        _guard_reset()
        # 3) 정상 ‘시작 중’ 기록(PID 없음·부모 없음)과 정상 실행 기록은 문제로 보지 않음
        _time.sleep(0.3)
        kct = codex_runner._ctime(keep.pid)
        good = {"779301": {"job_id": 779301, "run": "r", "run_dir": "", "pids": {}, "starting": True, "app_pid": 1,
                           "started": 1.0, "tracking": codex_runner.TRACKING},
                "779302": {"job_id": 779302, "run": "r", "run_dir": "", "pids": {str(keep.pid): kct}, "parent": keep.pid,
                           "started": 1.0, "tracking": codex_runner.TRACKING}}
        with codex_runner._glock:
            codex_runner._guard_write(good)
        assert codex_runner._guard_load() == good and codex_runner.guard_writable() and codex_runner.guard_problem() is None
        # 4) 정상 항목 + 불완전한 항목이 섞인 기록: 복구 때 정상 항목은 버리지 않고 계속 보호
        mixed = dict(good)
        mixed.pop("779301")
        mixed["779303"] = {"job_id": 779303, "parent": 2_000_000_000, "pids": {}}
        gp.write_text(json.dumps(mixed), encoding="utf-8")
        codex_runner._guard_problem = None
        assert codex_runner.restore_guards() == [] and codex_runner.guard_problem()["kind"] == "incomplete"
        codex.setattr(codex_runner, "_codex_procs", lambda: [])
        r = codex_runner.recover_guard()
        assert r["mode"] == "reset" and r["restored"] == [779302]
        assert list(json.loads(gp.read_text(encoding="utf-8"))) == ["779302"]
        assert codex_runner.is_running(779302) and keep.poll() is None
    finally:
        keep.kill()
        keep.wait()
        for k in (779301, 779302, 779303):
            codex_runner._runs.pop(k, None)
        _guard_reset()


def test_v043_fallback_overrides_duplicate_questionnaire_song_in_directive():
    """검수 재현: 미사용 곡 1개·해외여행 2편 질문지에 같은 곡 → 2편 부족 → 기존 추천 방식 선택
    → DB 예약은 1편만, 실제 제작 자료(07_추천곡.md)에서도 2편은 그 곡을 따르지 않고 다른 곡을 고르게 안내"""
    from app import music as _m
    from app import package as _pk
    hold = new_job()["id"]
    for i, mid in enumerate(_m.available_ids()):                                                     # 남은 곡을 모두 다른 작업이 예약
        _m._use(mid, hold, i + 1, "auto", "reserved")
    _song("v043 유일한 곡", "v043가수")
    q = "v043가수 – v043 유일한 곡"
    jid = _overseas_two_parts(q1=q, q2=q)
    try:
        r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
        assert r.status_code == 409 and r.json()["code"] == "music_short" and r.json()["parts"] == [2]
        C.post(f"/api/jobs/{jid}/music/fallback", json={"parts": [2]})
        runs0 = set(_pk.all_runs(jid))
        r = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
        assert r.status_code == 200, r.text
        assert [(u["part"], u["pick"], u["title"]) for u in _music_uses(jid)] == [(1, "questionnaire", "v043 유일한 곡")]
        new_run = (set(_pk.all_runs(jid)) - runs0).pop()
        md = (_pk.run_dir(jid, new_run) / "자료" / "07_추천곡.md").read_text(encoding="utf-8")
        line1 = next(x for x in md.splitlines() if x.startswith("- 1편:"))
        line2 = next(x for x in md.splitlines() if x.startswith("- 2편:"))
        assert "v043 유일한 곡" in line1 and "질문지에 적은 곡" in line1
        assert "따릅니다" not in line2 and "다른 곡" in line2 and "1편에 이미" in line2 and "기존 추천 방식" in line2
        assert "질문지 답변보다 우선" in line2
        assert md.count("따릅니다") == 0
        # 질문지 원본은 그대로
        answers = C.get(f"/api/jobs/{jid}").json()["answers"]
        assert list(answers.values()).count(q) == 2
        # 정상 직접 지정(서로 다른 곡)·분위기 지정은 그대로 따른다
        _m.release_job(jid)
        jid2 = _overseas_two_parts(q2="잔잔한 피아노곡이면 좋겠어요")
        md2 = _m.package_md(jid2)
        assert "질문지 답변의 추천곡을 따릅니다 → 잔잔한 피아노곡" in md2 and "이 편에는 쓰지 않습니다" not in md2
        jid3 = _overseas_two_parts(q1="v043가수 – v043 유일한 곡", q2="다른가수 – 다른 곡")
        md3 = _m.package_md(jid3)
        assert "따릅니다 → 다른가수 – 다른 곡" in md3 and "따릅니다 → v043가수 – v043 유일한 곡" in md3
        assert "이 편에는 쓰지 않습니다" not in md3
    finally:
        for jj in (hold, jid):
            _m.release_job(jj)


def test_v043_bold_same_line_song_url_swap():
    """검수 재현: ‘**옛가수** – **옛 곡** https://youtu.be/old’ 교체 시 새 링크가 빠지던 문제"""
    from app import music as _m
    H = "🎧 오늘의 아래 PICK"
    for line in ("**옛가수** – **옛 곡** https://youtu.be/old", "**옛가수 – 옛 곡** https://youtu.be/old",
                 "**옛가수** – **옛 곡** [YouTube에서 듣기](https://youtu.be/old)", "**옛가수** – **옛 곡** | https://youtu.be/old"):
        ms = f"[테스트] 제목\n\n본문 – 옛 곡 이야기는 아님\n\n{H}\n{line}\n바다와 잘 어울려서 골랐다\n\n🌍 아래의 한줄평\n좋았다\n\n#태그"
        sec = _m.pick_section(ms, H)
        assert sec and (sec["artist"], sec["title"], sec["url"]) == ("옛가수", "옛 곡", "https://youtu.be/old"), line
        for crlf in (False, True):
            src = ms.replace("\n", "\r\n") if crlf else ms
            out, notes = _m.swap_in_manuscript(src, {"title": "새 곡", "artist": "새가수", "url": "https://youtu.be/new"}, H)
            o = out.replace("\r\n", "\n").split("\n")
            m = ms.split("\n")
            assert ("\r\n" in out) == crlf
            assert "https://youtu.be/new" in o[5] and "youtu.be/old" not in out and "옛가수" not in o[5], (line, o[5])
            assert "새가수" in o[5] and "새 곡" in o[5] and "**" in o[5]                                  # 굵게 형식 유지
            assert "새 곡의 링크로 바꿨습니다." in notes
            assert o[:5] + o[6:] == m[:5] + m[6:]                                                      # 추천곡 줄 밖은 그대로
            out, notes = _m.swap_in_manuscript(src, {"title": "새 곡", "artist": "새가수", "url": ""}, H)
            o = out.replace("\r\n", "\n").split("\n")
            assert "youtu.be" not in out and "새가수" in o[5] and "새 곡" in o[5] and "|" not in o[5], (line, o[5])
            assert "기존 곡의 링크를 지웠습니다" in " ".join(notes)
            assert o[:5] + o[6:] == m[:5] + m[6:]
        assert _m.pick_section(out, H)["url"] == "" and _m.pick_section(out, H)["title"] == "새 곡"
    # 원고 기록도 같은 줄 굵은 형식에서 곡을 인식
    p = _m.parse_line("**옛가수** – **옛 곡** https://youtu.be/old")
    assert (p["artist"], p["title"], p.get("url")) == ("옛가수", "옛 곡", "https://youtu.be/old")
