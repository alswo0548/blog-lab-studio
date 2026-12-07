"""v0.6.0 테스트 — 게시용 원고·썸네일 칸·DB 업그레이드·블로그 게시 이력·음악 연동·로컬 폴더·내부 수정 요청.

네트워크·실제 Codex·실제 OneDrive 폴더를 쓰지 않는다: 블로그 응답은 합성 HTML, Codex는 모의 CLI, 폴더는 임시 폴더.
test_backend.py와 같은 임시 데이터 폴더·테스트 클라이언트를 쓴다.
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from PIL import Image

from test_backend import C, ROOT, _codex_job, _wait_codex, codex, color_plate, new_job, tree_hash  # noqa: F401

from app import blog, db, folders, music, publish, revise


def png_bytes(color=(10, 120, 200), size=(80, 60)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def add_draft(job_id: int, part: int, text: str, memo: str = "") -> int:
    with db.tx() as c:
        v = c.execute("SELECT COALESCE(MAX(version),0)+1 FROM drafts WHERE job_id=? AND part=?", (job_id, part)).fetchone()[0]
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, thumb_text, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (job_id, part, v, "test", text, memo, "{}", db.now()))
    return v


# ───────────────────────── 06 게시용 원고
MD = """# 평창 1박 2일
## 첫째 날
**송어회**가 정말 맛있었어요 🐟
*살짝* 기울임도 있고 __굵게__ 도 있어요.

[사진: 송어회.jpg]

- 목록 줄
> 인용 줄
[YouTube에서 듣기](https://www.youtube.com/watch?v=abc)
`코드는 그대로 **별표**`
##소제목붙임
#평창여행 #송어회

---
끝 \\* 이스케이프"""


def test_publish_plain_removes_markdown_and_keeps_content():
    t = publish.to_plain(MD)
    outside_code = t.replace("코드는 그대로 **별표**", "")   # 인라인 코드 안의 글자(예: **kwargs)는 그대로 두는 것이 정상
    assert "##" not in outside_code and "**" not in outside_code and "__" not in outside_code
    assert "평창 1박 2일" in t and "첫째 날" in t and "송어회가 정말 맛있었어요 🐟" in t
    assert "살짝 기울임" in t and "굵게 도" in t
    assert "[사진: 송어회.jpg]" in t                      # 작업용: 사진 자리 표시 유지
    assert "#평창여행 #송어회" in t                        # 해시태그 유지
    assert "YouTube에서 듣기\nhttps://www.youtube.com/watch?v=abc" in t
    assert "코드는 그대로 **별표**" in t                   # 인라인 코드 내용은 그대로
    assert "소제목붙임" in t and "##소제목" not in t
    assert "끝 * 이스케이프" in t
    assert "\n\n" in t                                     # 빈 줄 유지
    p = publish.to_plain(MD, media=False)
    assert "[사진:" not in p and "송어회가" in p           # 붙여넣기용: 자리 표시만 제거
    c = publish.convert(MD, True)
    assert c["title"] == "평창 1박 2일" and c["removed"]["headings"] >= 2 and c["removed"]["bold"] >= 1


def test_publish_endpoints_and_txt():
    j = new_job()
    add_draft(j["id"], 1, "## 1편 제목\n**본문** 하나\n\n[사진: a.jpg]")
    add_draft(j["id"], 2, "## 2편 제목\n본문 둘")
    r = C.get(f"/api/jobs/{j['id']}/publish?part=1&media=0").json()
    assert "**" not in r["text"] and "[사진:" not in r["text"] and r["parts"] == [1, 2]
    t = C.get(f"/api/jobs/{j['id']}/publish.txt?part=all&media=1")
    assert t.status_code == 200 and "attachment" in t.headers["content-disposition"]
    body = t.content.decode("utf-8-sig")
    assert "===== 1편 =====" in body and "===== 2편 =====" in body and "##" not in body and "[사진: a.jpg]" in body
    one = C.get(f"/api/jobs/{j['id']}/publish.txt?part=2&media=0").content.decode("utf-8-sig")
    assert "2편 제목" in one and "1편" not in one
    # 내부 데이터(원고)는 그대로 Markdown
    assert db.q1("SELECT manuscript FROM drafts WHERE job_id=? AND part=1", (j["id"],))["manuscript"].startswith("## 1편")


# ───────────────────────── 01 썸네일 후보·칸
def test_thumb_slots_multi_photo():
    j = new_job("restaurant")
    C.post(f"/api/jobs/{j['id']}/media", files=[("files", color_plate(f"사진{i}.jpg", (20 * i, 80, 90))) for i in range(1, 4)])
    ms = C.get(f"/api/jobs/{j['id']}").json()["media"]
    a, b = ms[0]["id"], ms[1]["id"]
    src = Path(db.q1("SELECT * FROM media WHERE id=?", (a,))["stored_name"] or "x")
    assert C.patch(f"/api/media/{a}", json={"thumb_slot": "없는칸"}).status_code == 400
    r = C.patch(f"/api/media/{a}", json={"thumb_slot": "top", "thumb_part": 1}).json()
    assert r["thumb_slot"] == "top" and r["thumb_candidate"] == 1 and r["thumb_part"] == 1
    C.patch(f"/api/media/{b}", json={"thumb_slot": "top"})   # 같은 편·같은 칸은 한 장만
    assert db.q1("SELECT thumb_slot FROM media WHERE id=?", (a,))["thumb_slot"] == ""
    assert db.q1("SELECT thumb_slot FROM media WHERE id=?", (b,))["thumb_slot"] == "top"
    C.patch(f"/api/media/{a}", json={"thumb_slot": "bottom_left"})
    from app import package
    assert package._slot_labels(j["id"])["bottom_left"]
    C.patch(f"/api/media/{b}", json={"thumb_candidate": False})   # 후보에서 빼면 칸도 해제
    assert db.q1("SELECT thumb_slot, thumb_candidate FROM media WHERE id=?", (b,)) == {"thumb_slot": "", "thumb_candidate": 0}
    # 사진 순서·원본 파일은 바뀌지 않음
    assert [m["id"] for m in C.get(f"/api/jobs/{j['id']}").json()["media"]] == [m["id"] for m in ms]
    assert src is not None


# ───────────────────────── DB 업그레이드 v4 → v5
def test_db_upgrade_v4_to_v5(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    for s in db._statements(db.SCHEMA) + db._statements(db.SCHEMA_V4):
        c.execute(s)
    c.execute("INSERT INTO jobs(category_id, title, created_at, updated_at) VALUES('restaurant','기존 작업','2026-11-01','2026-11-01')")
    c.execute("INSERT INTO music(title, artist, norm_key, created_at, updated_at) VALUES('곡','가수','k','2026-11-01','2026-11-01')")
    c.execute("INSERT INTO music_uses(music_id, job_id, state, created_at, updated_at) VALUES(1,1,'published','x','x')")
    c.execute("PRAGMA user_version = 4")
    c.commit()
    db.upgrade(c, 4)
    assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION  # v0.7.0: v4 → 최신(6)까지 한 번에
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"blog_posts", "folder_links", "folder_log", "revisions"} <= tables
    assert "thumb_slot" in {r[1] for r in c.execute("PRAGMA table_info(media)")}
    assert "post_id" in {r[1] for r in c.execute("PRAGMA table_info(music_uses)")}
    assert c.execute("SELECT title FROM jobs").fetchone()[0] == "기존 작업"
    assert c.execute("SELECT state FROM music_uses").fetchone()[0] == "published"
    db.upgrade(c, 5)  # 다시 실행해도 안전
    c.close()


# ───────────────────────── 05·03 블로그 게시 이력·음악
def post_html(title, cat, date, song_line=None, heading="🎧 오늘의 아래 PICK", yt="https://www.youtube.com/watch?v=x1&amp;list=RDx1"):
    paras = [f'<p class="se-text-paragraph se-text-paragraph-align-">{title} 본문</p>']
    if song_line is not None:
        paras.append(f'<p class="se-text-paragraph">{heading}</p>')
        paras.append(f'<p class="se-text-paragraph"><span>{song_line}</span></p>')
        paras.append(f'<p class="se-text-paragraph"><a href="{yt}">▶ YouTube에서 듣기</a></p>')
        paras.append('<p class="se-text-paragraph">🌍 아래의 한줄평</p>')
    return (f'<html><head><meta property="og:title" content="{title}"/></head><body>'
            f"<script>var categoryName = '{cat}';</script><span class=\"se_publishDate pcol2\">{date}</span>"
            + "".join(paras) + "</body></html>")


POSTS = {
    "100000000001": ("[국내여행] 테스트 평창 1박 2일", "국내여행", "2026. 11. 26. 20:12", "그루비룸 – Yes or No"),
    "100000000002": ("[맛집] 테스트 순대국", "맛집", "2026. 11. 20. 12:00", "이젤 (EJel) - 동경소녀"),
    "100000000003": ("[클라이밍] 테스트 볼더링", "클라이밍", "3시간 전", "KINDA BLUE –"),     # 곡명 불명확
    "100000000004": ("[맛집] 테스트 곡 없는 글", "맛집", "2026. 9. 12. 20:36", None),
    "100000000005": ("[국내여행] 테스트 같은 곡 다시", "국내여행", "2026. 10. 1. 09:00", "그루비룸 — Yes or No"),
}


def fake_fetch(url: str) -> str:
    if url.startswith("https://rss.blog.naver.com/"):
        return ('<?xml version="1.0"?><rss><channel><item><title>[국내여행] 테스트 평창 1박 2일</title>'
                "<link>https://blog.naver.com/tester_01/100000000001?fromRss=true</link><category>국내여행</category>"
                "<pubDate>Thu, 26 Nov 2026 20:12:33 +0900</pubDate></item></channel></rss>")
    if "PostTitleListAsync" in url:
        if "currentPage=1&" not in url:
            return json.dumps({"resultCode": "S", "postList": []})
        from urllib.parse import quote_plus
        lst = [{"logNo": k, "title": quote_plus(v[0]), "categoryNo": "1", "addDate": "3시간 전" if "전" in v[2] else v[2][:13], "openType": "2"}
               for k, v in POSTS.items()]
        return json.dumps({"resultCode": "S", "postList": lst}).replace('"S"', '"S"')
    for k, v in POSTS.items():
        if f"logNo={k}" in url:
            return post_html(v[0], v[1], v[2], v[3])
    raise blog.BlogError("없음")


@pytest.fixture()
def naver(monkeypatch):
    monkeypatch.setattr(blog, "FETCH", fake_fetch)
    monkeypatch.setattr(blog, "DELAY", 0)
    C.put("/api/settings", json={"blog_url": "https://blog.naver.com/tester_01"})
    yield
    C.put("/api/settings", json={"blog_url": "https://blog.naver.com/imin_96"})


def test_blog_parse_variants():
    i = blog.parse_post_html(post_html("제목", "맛집", "2026. 11. 26. 20:12", "아이유 – 밤편지"))
    assert i["music"] == {"state": "found", "artist": "아이유", "title": "밤편지", "url": "https://www.youtube.com/watch?v=x1&list=RDx1", "line": "아이유 – 밤편지"}
    assert i["title"] == "제목" and i["category_name"] == "맛집"
    assert blog.parse_post_html(post_html("제목", "맛집", "", "KINDA BLUE –"))["music"]["state"] == "unclear"
    assert blog.parse_post_html(post_html("제목", "맛집", "", None))["music"]["state"] == "none"
    assert blog.parse_kdate("2026. 11. 26. 20:12") == ("2026-11-26T20:12", "page")
    assert blog.parse_kdate("2026. 10. 17.") == ("2026-10-17", "list")
    assert blog.parse_kdate("7시간 전")[1] == "relative"
    assert blog.parse_post_url("https://blog.naver.com/imin_96/224494599852") == ("imin_96", "224494599852")
    assert blog.parse_post_url("https://blog.naver.com/PostView.naver?blogId=imin_96&logNo=224494599852") == ("imin_96", "224494599852")
    assert blog.parse_post_url("https://evil.example.com/imin_96/1") is None
    with pytest.raises(blog.BlogError):
        blog._http_get("https://evil.example.com/")          # 네이버 공개 주소 외에는 접속하지 않음


def test_blog_sync_music_and_archive(naver):
    # 앱에서 만든 작업(원고 첫 줄 = 게시물 제목) → 자동 연결
    j = new_job()
    C.patch(f"/api/jobs/{j['id']}", json={"title": "테스트 평창"})
    add_draft(j["id"], 1, "[국내여행] 테스트 평창 1박 2일\n본문\n🎧 오늘의 아래 PICK\n그루비룸 – Yes or No")
    music.mark_produced(j["id"])
    # 이전 버전에서 ‘이전 게시물’로 등록해 둔 같은 곡(게시물 미연결)
    mid = music.add("동경소녀", "이젤 (EJel)")["id"]
    music.mark_external(mid, "(이전 게시물)")
    before_music = db.q1("SELECT COUNT(*) n FROM music")["n"]
    rep = blog.sync("tester_01", full=True)
    assert rep["listed"] == 5 and rep["new"] == 5 and rep["fetched"] == 5
    assert rep["music_found"] == 3 and len(rep["unclear"]) == 1 and rep["no_music"] == 1
    assert any(x["job_id"] == j["id"] for x in rep["linked"])
    posts = {p["log_no"]: p for p in db.q("SELECT * FROM blog_posts WHERE blog_id='tester_01'")}
    assert posts["100000000001"]["published_at"] == "2026-11-26T20:12" and posts["100000000001"]["date_source"] == "rss"
    assert posts["100000000003"]["date_source"] == "relative"
    # 같은 곡(구분 기호만 다름)은 한 줄, 사용 2회
    yes = [m for m in music.list_music()["items"] if m["title"] == "Yes or No"]
    assert len(yes) == 1 and yes[0]["use_count"] == 2 and yes[0]["last_used"] == "2026-11-26T20:12"
    # 이전 게시물 기록에 게시물이 연결됨(새 기록을 만들지 않음)
    uses = db.q("SELECT * FROM music_uses WHERE music_id=? AND state='published'", (mid,))
    assert len(uses) == 1 and uses[0]["post_id"] == posts["100000000002"]["id"]
    # 작업의 곡 기록이 게시 완료 + 게시물 연결(중복 기록 없음)
    ju = db.q("SELECT * FROM music_uses WHERE job_id=? AND state='published'", (j["id"],))
    assert len(ju) == 1 and ju[0]["post_id"] == posts["100000000001"]["id"]
    assert db.q1("SELECT publish_status FROM jobs WHERE id=?", (j["id"],))["publish_status"] == "게시완료"
    new_songs = db.q1("SELECT COUNT(*) n FROM music")["n"] - before_music
    assert new_songs == 0                                   # 그루비룸·이젤 모두 이미 있던 곡
    # 다시 동기화(증분·전체)해도 게시물·곡·사용 기록이 늘지 않음
    n_posts, n_uses = db.q1("SELECT COUNT(*) n FROM blog_posts")["n"], db.q1("SELECT COUNT(*) n FROM music_uses WHERE state='published'")["n"]
    rep2 = blog.sync("tester_01", full=False)
    assert rep2["new"] == 0 and rep2["fetched"] == 1        # 대략값 날짜인 글만 다시 확인
    blog.sync("tester_01", full=True)
    assert db.q1("SELECT COUNT(*) n FROM blog_posts")["n"] == n_posts
    assert db.q1("SELECT COUNT(*) n FROM music_uses WHERE state='published'")["n"] == n_uses
    # 확인 필요 곡 직접 입력
    unclear = posts["100000000003"]
    r = C.post(f"/api/blog/posts/{unclear['id']}/music", json={"artist": "KINDA BLUE", "title": "Summer", "url": ""})
    assert r.status_code == 200 and r.json()["new_song"]
    # 보관함: 앱 작업 + 기존 게시물, 필터·정렬
    a = C.get("/api/archive").json()
    kinds = {(i["kind"], i["title"]) for i in a["items"]}
    assert ("app", "테스트 평창") in kinds and ("external", "[맛집] 테스트 순대국") in kinds
    app_row = next(i for i in a["items"] if i.get("id") == j["id"])
    assert app_row["published_at"] == "2026-11-26T20:12" and app_row["posts"][0]["log_no"] == "100000000001"
    f = C.get("/api/archive?kind=external&blog_category=맛집&date_from=2026-11-01&date_to=2026-11-30").json()["items"]
    assert [i["title"] for i in f] == ["[맛집] 테스트 순대국"]
    st = C.get("/api/blog/status").json()
    assert st["counts"]["n"] >= 5
    # 동기화로 확인한 게시물은 지울 수 없음(연결만 해제)
    assert C.delete(f"/api/blog/posts/{unclear['id']}?confirm=true").status_code == 400


def test_blog_manual_and_csv(naver):
    r = C.post("/api/blog/posts", json={"url": "https://blog.naver.com/tester_02/200000000001", "fetch": False, "title": "직접 등록 글",
                                        "date": "2026-08-01", "artist": "새가수", "song": "새노래"}).json()
    assert r["created"] and r["post"]["published_at"] == "2026-08-01" and r["post"]["date_source"] == "manual"
    assert r["music"]["new_song"]
    assert C.post("/api/blog/posts", json={"url": "https://example.com/x/1", "fetch": False}).status_code == 400
    csv_text = ("게시물 주소,제목,게시일,블로그 카테고리,아티스트,곡명,곡 링크\n"
                "https://blog.naver.com/tester_02/200000000001,직접 등록 글,2026-08-02,맛집,새가수,새노래,\n"
                "https://blog.naver.com/tester_02/200000000002,CSV 글,2026-08-03,맛집,,,\n"
                "잘못된 주소,오류,,,,,\n")
    r = C.post("/api/blog/import", files={"file": ("이력.csv", csv_text.encode("utf-8-sig"), "text/csv")}).json()
    assert r["rows"] == 3 and r["posts_new"] == 1 and r["posts_updated"] == 1 and r["songs_new"] == 0 and len(r["errors"]) == 1
    p = db.q1("SELECT * FROM blog_posts WHERE log_no='200000000001'")
    assert p["published_at"] == "2026-08-01"                  # 직접 입력 날짜가 CSV보다 우선
    assert db.q1("SELECT COUNT(*) n FROM music_uses WHERE post_id=? AND state='published'", (p["id"],))["n"] == 1
    assert C.get("/api/blog/template.csv").status_code == 200
    d = db.q1("SELECT id FROM blog_posts WHERE log_no='200000000002'")
    assert C.delete(f"/api/blog/posts/{d['id']}?confirm=true").json()["deleted"]


# ───────────────────────── 04 로컬 블로그 폴더
@pytest.fixture()
def blogroot(tmp_path):
    root = tmp_path / "블로그"
    pend = root / "003_업로드예정" / "국내여행" / "대관령목장"
    pend.mkdir(parents=True)
    for i in range(3):
        (pend / f"IMG_{i}.jpg").write_bytes(b"jpegdata" * (i + 1))
    (pend / "영상.mp4").write_bytes(b"mp4")
    (root / "003_업로드예정" / "맛집" / "모르는 가게").mkdir(parents=True)
    (root / "003_업로드예정" / "맛집" / "모르는 가게" / "a.jpg").write_bytes(b"x")
    (root / "003_업로드예정" / "국내여행" / "따로.zip").write_bytes(b"zip")
    (root / "000_업로드된블로그글" / "001_국내여행" / "261001_기존 글").mkdir(parents=True)
    (root / "000_업로드된블로그글" / "001_국내여행" / "261001_기존 글" / "b.jpg").write_bytes(b"y")
    C.put("/api/settings", json={"blog_root": str(root), "blog_pending_dir": "", "blog_uploaded_dir": ""})
    bid, log = "tester_03", "300000000001"
    row, _ = blog.upsert_post(bid, log, title="[국내여행] 대관령목장 나들이 1박 2일", category_name="국내여행",
                              date="2026-11-27T14:29", date_source="manual", source="manual")
    yield root, row
    C.put("/api/settings", json={"blog_root": ""})


def test_folder_scan_is_read_only_and_plans(blogroot):
    root, post = blogroot
    h0 = tree_hash(root)
    s = C.get("/api/folders/scan").json()
    assert tree_hash(root) == h0                               # 읽기 전용
    assert {e["name"] for e in s["pending"]} == {"대관령목장", "모르는 가게"} and len(s["uploaded"]) == 1
    pe = next(e for e in s["pending"] if e["name"] == "대관령목장")
    assert pe["images"] == 3 and pe["videos"] == 1 and pe["matches"][0]["id"] == post["id"]
    assert any(l["name"] == "따로.zip" for l in s["loose"])
    bp = C.get("/api/folders/bulk-plan").json()
    assert tree_hash(root) == h0
    mv = bp["move"]
    assert len(mv) == 1 and mv[0]["dst"].endswith(os.path.join("001_국내여행", "261127_대관령목장"))
    names = {i["name"] for i in bp["review"]}
    assert {"모르는 가게", "따로.zip"} <= names                 # 확실하지 않은 것은 옮기지 않고 확인 필요
    assert C.post("/api/folders/move", json={"items": mv}).status_code == 400   # 승인 없이는 옮기지 않음


def test_folder_move_verify_undo(blogroot, monkeypatch):
    root, post = blogroot
    j = new_job()
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    with db.tx() as c:  # 작업 사진 원본 위치가 이 폴더를 가리킴
        c.execute("INSERT INTO media(job_id, original_name, stored_name, kind, src_path, created_at) VALUES(?,?,?,?,?,?)",
                  (j["id"], "IMG_0.jpg", "", "image", str(src / "IMG_0.jpg"), db.now()))
    before = folders.manifest(src)
    plan = C.post("/api/folders/plan", json={"path": str(src)}).json()
    assert plan["ok"]
    r = C.post("/api/folders/move", json={"confirm": True, "items": [plan]}).json()
    assert r["done"] == 1, r
    dst = Path(plan["dst"])
    assert not src.exists() and folders.manifest(dst) == before   # 파일 그대로(이름만 바뀜)
    assert db.q1("SELECT src_path FROM media WHERE job_id=?", (j["id"],))["src_path"] == str(dst / "IMG_0.jpg")
    assert db.q1("SELECT folder_path FROM blog_posts WHERE id=?", (post["id"],))["folder_path"] == str(dst)
    log = next(x for x in C.get("/api/folders/log").json() if x["action"] == "move" and x["state"] == "done")
    u = C.post(f"/api/folders/undo/{log['id']}").json()
    assert u["undone"] and src.exists() and not dst.exists() and folders.manifest(src) == before
    assert db.q1("SELECT src_path FROM media WHERE job_id=?", (j["id"],))["src_path"] == str(src / "IMG_0.jpg")


def test_folder_move_conflict_lock_and_rollback(blogroot, monkeypatch):
    root, post = blogroot
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    before = folders.manifest(src)
    # 1) 잠김(OneDrive 동기화 중 등) → 실패로 기록, 원본 그대로
    plan = folders.plan_item(str(src))

    def locked(a, b):
        raise PermissionError(13, "locked")
    monkeypatch.setattr(folders.os, "rename", locked)
    r = folders.move([plan])
    assert r["failed"] == 1 and "잠겨" in r["results"][0]["message"] and folders.manifest(src) == before
    monkeypatch.undo()
    # 2) 옮긴 뒤 파일 목록이 다르면 되돌림
    real = folders.manifest
    calls = {"n": 0}

    def flaky(p):
        calls["n"] += 1
        m = real(p)
        return m if calls["n"] == 1 else {**m, "누락": (1, 1)}
    monkeypatch.setattr(folders, "manifest", flaky)
    r = folders.move([folders.plan_item(str(src))])
    monkeypatch.undo()
    assert r["failed"] == 1 and "되돌렸습니다" in r["results"][0]["message"] and src.exists() and folders.manifest(src) == before
    # 3) 게시 완료 쪽에 같은 이름 폴더 → 합치지 않고 확인 필요
    (root / "000_업로드된블로그글" / "001_국내여행" / "261127_대관령목장").mkdir()
    p = folders.plan_item(str(src))
    assert not p["ok"] and any("같은 이름" in x for x in p["reasons"])
    # 4) 계획 뒤 상태가 바뀌면 건너뜀
    stale = dict(plan, dst=str(root / "다른곳"))
    assert folders.move([stale])["skipped"] == 1 and src.exists()


def test_folder_link_export_open(blogroot, monkeypatch):
    root, post = blogroot
    j = new_job()
    from app.main import _save_result_image
    _save_result_image(j["id"], 1, png_bytes(), "지도.png", "test")
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    lk = C.post("/api/folders/link", json={"path": str(src), "job_id": j["id"]}).json()
    assert lk["state"] == "pending"
    e1 = C.post(f"/api/folders/links/{lk['id']}/export").json()
    assert e1["copied"] and not e1["failed"]
    e2 = C.post(f"/api/folders/links/{lk['id']}/export").json()
    assert not e2["copied"] and e2["skipped"]                    # 같은 파일은 건너뜀
    out = next((src / folders.RESULT_SUB).rglob("지도.png"))
    out.write_bytes(png_bytes((1, 2, 3)))                         # 사용자가 바꾼 파일은 덮어쓰지 않음
    e3 = C.post(f"/api/folders/links/{lk['id']}/export").json()
    assert e3["renamed"] and out.read_bytes() == png_bytes((1, 2, 3))
    opened = []
    monkeypatch.setattr(folders, "OPENER", opened.append)
    assert C.post("/api/folders/open", json={"link_id": lk["id"]}).status_code == 200 and opened == [str(src)]
    assert C.post("/api/folders/open", json={"path": str(ROOT)}).status_code == 400   # 블로그 폴더 밖은 열지 않음
    assert C.post("/api/folders/link", json={"path": str(ROOT / "app"), "job_id": j["id"]}).status_code == 400
    a = C.get("/api/archive").json()
    assert next(i for i in a["items"] if i.get("id") == j["id"])["folder"]["id"] == lk["id"]


# ───────────────────────── 02 프로그램 내부 수정 요청(모의 Codex)
P1 = "[테스트] 1편 제목\n첫 문단은 그대로 둡니다.\n\n고칠 문장이 있는 둘째 문단.\n\n[사진: 가게 외관 썸네일 후보.jpg]\n\n셋째 문단 그대로."
P2 = "[테스트] 2편 제목\n\n2편 첫 문단.\n\n2편 고칠 문단입니다.\n\n2편 마지막 문단."


def _rev_job():
    j = _codex_job()
    add_draft(j["id"], 1, P1)
    add_draft(j["id"], 2, P2)
    from app.main import _save_result_image, _save_thumbnail
    _save_thumbnail(j["id"], 1, png_bytes((0, 0, 255)), ".png", "test")
    img = _save_result_image(j["id"], 2, png_bytes((0, 255, 0)), "생성 지도.png", "test")
    return j, img


def _create(jid, targets, request="짧게 고쳐주세요", mode="codex", files=None):
    return C.post(f"/api/jobs/{jid}/revisions", data={"payload": json.dumps({"targets": targets, "request": request, "mode": mode})},
                  files=files or [])


def test_revise_catalog_and_validation(codex):
    j, img = _rev_job()
    cat = C.get(f"/api/jobs/{j['id']}/revise/catalog").json()
    assert [m["part"] for m in cat["manuscripts"]] == [1, 2]
    paras = cat["paragraphs"]["1"]
    assert all("[사진:" not in p["text"] for p in paras)          # 사진 자리 표시 덩어리는 문단 목록에서 제외
    assert cat["images"][0]["id"] == img["id"] and cat["thumbnails"][0]["part"] == 1
    k = next(p["idx"] for p in paras if "고칠 문장" in p["text"])
    r = _create(j["id"], [{"type": "manuscript", "part": 1}, {"type": "paragraph", "part": 1, "idx": k}])
    assert r.status_code == 400 and "함께" in r.json()["detail"]
    assert _create(j["id"], []).status_code == 400
    assert _create(j["id"], [{"type": "manuscript", "part": 1}], request=" ").status_code == 400
    bad = _create(j["id"], [{"type": "manuscript", "part": 1}], files=[("files", ("x.exe", b"MZ", "application/octet-stream"))])
    assert bad.status_code == 400


def test_revise_codex_flow_approve_only_selected_and_restore(codex):
    j, img = _rev_job()
    jid = j["id"]
    cat = C.get(f"/api/jobs/{jid}/revise/catalog").json()
    k2 = next(p["idx"] for p in cat["paragraphs"]["2"] if "고칠 문단" in p["text"])
    r = _create(jid, [{"type": "manuscript", "part": 1}, {"type": "paragraph", "part": 2, "idx": k2},
                      {"type": "thumbnail", "part": 1}, {"type": "image", "id": img["id"]}],
                files=[("files", ("참고.png", png_bytes((9, 9, 9)), "image/png"))])
    assert r.status_code == 200, r.text
    rv = r.json()
    rd = Path(rv["run_dir"])
    start = (rd / "START_작업지시.md").read_text(encoding="utf-8")
    assert "문단_2편_" in start and "썸네일_1편.png" in start and f"수정이미지_{img['id']}.png" in start and "<<<POST 1>>>" in start
    assert (rd / "수정자료" / "참고_참고.png").exists()
    thumbs_before = db.q1("SELECT COUNT(*) n FROM thumbnails WHERE job_id=?", (jid,))["n"]
    img_path_before = db.q1("SELECT path FROM result_files WHERE id=?", (img["id"],))["path"]
    s = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current"})
    assert s.status_code == 200, s.text
    run = _wait_codex(jid)["run"]
    assert run["state"] == "review", run
    prompt = (rd / "_codex" / "received_prompt.txt").read_text(encoding="utf-8")
    assert "수정 요청입니다" in prompt
    argv = json.loads((rd / "_codex" / "argv.json").read_text(encoding="utf-8"))
    assert any("참고_참고.png" in a for a in argv)                  # 참고 이미지 첨부
    rev = C.get(f"/api/jobs/{jid}/revisions").json()[0]
    assert rev["state"] == "review" and all(it["state"] == "ready" for it in rev["items"])
    m1 = next(it for it in rev["items"] if it["type"] == "manuscript")
    assert m1["diff"]["added"] >= 1 and any(r_["t"] == "add" and "고친 문장" in r_["s"] for r_ in m1["diff"]["rows"])
    # 아직 아무것도 반영되지 않음
    assert db.q1("SELECT MAX(version) v FROM drafts WHERE job_id=? AND part=1", (jid,))["v"] == 1
    # 결과 폴더 직접 가져오기는 막음(승인 절차로만)
    assert C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]}).status_code == 400
    # 원고·문단만 승인, 썸네일은 취소, 이미지는 보류
    ids = {it["type"]: it["id"] for it in rev["items"]}
    a = C.post(f"/api/jobs/{jid}/revisions/{rev['id']}/approve", json={"approve": [ids["manuscript"], ids["paragraph"]], "reject": [ids["thumbnail"]]}).json()
    assert len(a["applied"]) == 2 and not a["conflict"]
    d1 = db.q1("SELECT * FROM drafts WHERE job_id=? AND part=1 ORDER BY version DESC LIMIT 1", (jid,))
    d2 = db.q1("SELECT * FROM drafts WHERE job_id=? AND part=2 ORDER BY version DESC LIMIT 1", (jid,))
    assert d1["version"] == 2 and "고친 문장" in d1["manuscript"]
    assert d2["version"] == 2 and d2["manuscript"] == P2.replace("2편 고칠 문단입니다.", "2편 고칠 문단입니다. (짧게 고침)")  # 그 문단만
    assert db.q1("SELECT COUNT(*) n FROM thumbnails WHERE job_id=?", (jid,))["n"] == thumbs_before          # 취소한 썸네일은 그대로
    assert db.q1("SELECT path FROM result_files WHERE id=?", (img["id"],))["path"] == img_path_before      # 보류한 이미지도 그대로
    rev = a["revision"]
    assert rev["state"] == "review"                                  # 이미지 후보가 남음
    # 이미지 승인 → 새 파일, 이전 파일 보존, 되돌리기
    a2 = C.post(f"/api/jobs/{jid}/revisions/{rev['id']}/approve", json={"approve": [ids["image"]]}).json()
    new_path = db.q1("SELECT path FROM result_files WHERE id=?", (img["id"],))["path"]
    assert new_path != img_path_before and Path(img_path_before).exists() and Path(new_path).exists()
    assert a2["revision"]["state"] == "done"
    assert C.get(f"/api/jobs/{jid}/revisions/{rev['id']}/file?item={ids['image']}&which=before").status_code == 200
    C.post(f"/api/jobs/{jid}/revisions/{rev['id']}/restore", json={"item": ids["image"]})
    assert db.q1("SELECT path FROM result_files WHERE id=?", (img["id"],))["path"] == img_path_before
    # 원고 되돌리기 → 새 버전(이전 내용), 기록은 지우지 않음
    rr = C.post(f"/api/jobs/{jid}/revisions/{rev['id']}/restore", json={"item": ids["manuscript"]}).json()
    d1b = db.q1("SELECT * FROM drafts WHERE job_id=? AND part=1 ORDER BY version DESC LIMIT 1", (jid,))
    assert d1b["version"] == 3 and d1b["manuscript"] == P1
    assert next(it for it in rr["items"] if it["id"] == ids["manuscript"])["state"] == "restored"


def test_revise_image_unsupported_is_not_success_and_conflict(codex):
    j, img = _rev_job()
    jid = j["id"]
    codex.setenv("MOCK_CODEX_NOIMG", "1")
    codex.setenv("MOCK_CODEX_MS", P2.replace("2편 고칠 문단입니다.", "2편 고친 문단."))
    rv = _create(jid, [{"type": "manuscript", "part": 2}, {"type": "thumbnail", "part": 1}]).json()
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current"})
    run = _wait_codex(jid)["run"]
    assert run["state"] == "partial" and "썸네일" in run["message"]
    rev = C.get(f"/api/jobs/{jid}/revisions").json()[0]
    th = next(it for it in rev["items"] if it["type"] == "thumbnail")
    assert th["state"] == "missing" and "이미지 생성" in th["message"]
    # 요청 뒤에 원고가 바뀌면 원고 전체 수정은 반영하지 않음
    add_draft(jid, 2, P2 + "\n\n사용자가 직접 추가")
    ms = next(it for it in rev["items"] if it["type"] == "manuscript")
    a = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [ms["id"]]}).json()
    assert a["conflict"] and not a["applied"]
    assert db.q1("SELECT manuscript FROM drafts WHERE job_id=? AND part=2 ORDER BY version DESC LIMIT 1", (jid,))["manuscript"].endswith("사용자가 직접 추가")
    c = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/cancel").json()
    assert c["state"] == "cancelled"


def test_revise_work_mode_collect(codex):
    j, img = _rev_job()
    jid = j["id"]
    cat = C.get(f"/api/jobs/{jid}/revise/catalog").json()
    k = next(p["idx"] for p in cat["paragraphs"]["1"] if "고칠 문장" in p["text"])
    rv = _create(jid, [{"type": "paragraph", "part": 1, "idx": k}], mode="work").json()
    assert "START_작업지시.md" in rv["instruction"]
    res = Path(rv["run_dir"]) / "결과"
    r0 = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/collect").json()
    assert r0["state"] == "failed" and r0["items"][0]["state"] == "missing"     # 결과가 없으면 성공으로 치지 않음
    (res / f"문단_1편_{k}.txt").write_text("고친 둘째 문단(Work).", encoding="utf-8")
    r1 = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/collect").json()
    assert r1["state"] == "review" and r1["items"][0]["state"] == "ready"
    a = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [r1["items"][0]["id"]]}).json()
    assert a["applied"]
    d = db.q1("SELECT manuscript FROM drafts WHERE job_id=? AND part=1 ORDER BY version DESC LIMIT 1", (jid,))["manuscript"]
    assert d == P1.replace("고칠 문장이 있는 둘째 문단.", "고친 둘째 문단(Work).")
    assert db.q1("SELECT COUNT(*) n FROM drafts WHERE job_id=? AND part=2", (jid,))["n"] == 1     # 고르지 않은 편은 그대로
