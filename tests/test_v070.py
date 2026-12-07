"""v0.7.0 — 실사용 안정화(BL-01~08)·통합 스튜디오 기반. 실제 AI·네트워크 호출 없음(모의 데이터만)."""
from __future__ import annotations

from test_backend import C, VALID, new_job, _draft  # noqa: F401
from app import db, music


def _uses(jid):
    return db.q("SELECT u.*, m.title FROM music_uses u JOIN music m ON m.id=u.music_id WHERE u.job_id=? ORDER BY u.id", (jid,))


# ───────────────────────── BL-01 게시 완료
def test_bl01_publish_without_link_after_warning_and_undo():
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)                                  # 썸네일 없음 → 자동 검수 경고
    chk = C.get(f"/api/jobs/{jid}/publish-check").json()
    assert any(w["level"] == "warn" for w in chk["warnings"])
    assert any(w["code"] == "no_link" and w["level"] == "info" for w in chk["warnings"])   # 링크 없음은 안내일 뿐
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료"})                 # 확인 없이 → 바꾸지 않고 경고 목록
    assert r.status_code == 409 and r.json()["code"] == "publish_warnings" and r.json()["warnings"]
    assert C.get(f"/api/jobs/{jid}").json()["publish_status"] == "미게시"
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True, "published_at": "2026-11-30"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["publish_status"] == "게시완료" and s["published_at"] == "2026-11-30" and s["post_url"] == ""
    # 게시 완료 뒤 다시 편집: 게시일·주소 수정
    r = C.patch(f"/api/jobs/{jid}", json={"published_at": "2026-11-29", "post_url": "https://blog.naver.com/test/7001"})
    assert r.json()["published_at"] == "2026-11-29" and r.json()["post_url"] == "https://blog.naver.com/test/7001"
    assert C.patch(f"/api/jobs/{jid}", json={"published_at": "어제"}).status_code == 400
    # 되돌리기
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "미게시"})
    assert r.json()["publish_status"] == "미게시" and r.json()["published_at"] is None
    log = db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"])["publish_log"]
    # v0.7.1(BUG-03): 게시 완료 뒤 게시일·주소 수정도 ‘edit’로 기록(수정 전 값 포함) — 이전에는 기록이 없었다
    assert [x["action"] for x in log] == ["publish", "edit", "unpublish"] and log[0]["warnings"]
    assert log[1]["before"] == {"date": "2026-11-30", "url": ""} and log[1]["date"] == "2026-11-29"


def test_bl01_music_mismatch_is_warning_and_manuscript_song_recorded():
    a = music.add("v070 예약곡", "v070가수A")
    j = new_job()
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": a["id"]})
    _draft(jid, 1, VALID)                                  # 원고 곡은 ‘테스트 가수 – 테스트 곡’
    chk = C.get(f"/api/jobs/{jid}/publish-check").json()
    assert chk["mismatches"] and any(w["code"] == "music_mismatch" for w in chk["warnings"])
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True})
    assert r.status_code == 200
    active = {(u["title"], u["state"]) for u in _uses(jid) if u["state"] != "released"}
    assert ("테스트 곡", "published") in active and not any(t == "v070 예약곡" for t, _ in active)


def test_bl01_manual_job_status():
    j = new_job()
    r = C.patch(f"/api/jobs/{j['id']}", json={"status": "done"})
    assert r.json()["status"] == "done"
    assert C.patch(f"/api/jobs/{j['id']}", json={"status": "weird"}).json()["status"] == "done"   # 모르는 값은 무시


# ───────────────────────── BL-02/03 음악
def test_bl02_manual_state_survives_automation_and_selection():
    m = music.add("v070 수동곡", "v070가수M")
    assert m["id"] in music.available_ids()
    C.patch(f"/api/music/{m['id']}", json={"state": "published"})
    row = next(x for x in C.get("/api/music?q=v070 수동곡").json()["items"])
    assert row["state"] == "published" and row["manual"] and row["auto_state"] == "unused"
    assert m["id"] not in music.available_ids()                     # 직접 ‘게시 완료’로 정한 곡은 무작위 선택 제외
    C.post("/api/music/scan-jobs")                                  # 자동 기록 다시 실행 → 직접 정한 상태 그대로
    assert next(x for x in C.get("/api/music?q=v070 수동곡").json()["items"])["state"] == "published"
    # 사용 기록이 있는 곡을 ‘미사용’으로 직접 정하면 다시 고를 수 있다
    j = new_job()
    C.post(f"/api/jobs/{j['id']}/music/assign", json={"part": 1, "music_id": m["id"], "allow_reuse": True})
    C.patch(f"/api/music/{m['id']}", json={"state": "unused"})
    assert m["id"] in music.available_ids()
    C.patch(f"/api/music/{m['id']}", json={"state": "auto"})        # 자동 기록 따르기 → 사용 예정
    row = next(x for x in C.get("/api/music?q=v070 수동곡").json()["items"])
    assert not row["manual"] and row["state"] == "reserved"
    assert C.patch(f"/api/music/{m['id']}", json={"state": "nope"}).status_code == 400


def test_bl02_swap_scope_and_questionnaire_sentence():
    m = music.add("v070가수S", "v070 뒤집힌 곡")                    # 곡명·가수가 거꾸로 등록됨
    r = C.patch(f"/api/music/{m['id']}", json={"swap": True}).json()
    assert r["title"] == "v070 뒤집힌 곡" and r["artist"] == "v070가수S"
    # 쇼츠 음악: 블로그 목록·무작위 선택과 분리, 같은 곡을 각각 등록 가능
    s = C.post("/api/music", json={"title": "v070 뒤집힌 곡", "artist": "v070가수S", "scope": "shorts",
                                   "extra": {"video": "제주 쇼츠 1편", "platforms": {"reels": True, "clip": True}}}).json()
    assert s["id"] not in music.available_ids()
    shorts = C.get("/api/music?scope=shorts").json()["items"]
    one = next(x for x in shorts if x["id"] == s["id"])
    assert one["extra"]["platforms"] == {"reels": True, "youtube": False, "clip": True} and one["extra"]["video"] == "제주 쇼츠 1편"
    assert all(x["scope"] == "blog" for x in C.get("/api/music?scope=blog").json()["items"])
    # 질문지 자유 문장은 곡으로 등록하지 않고, ‘가수 – 곡 / 메모’는 메모를 떼어 낸다
    assert music._questionnaire_song("98.1 파크 들어가는 편에 한요한 - 범퍼카 사용해주고") is None
    p = music._questionnaire_song("환승연애 – 키드와인 / 이거 장어집 환승해야하나..?")
    assert p["title"] == "키드와인" and p["artist"] == "환승연애" and "장어집" in p["note"]
    assert music.looks_like_sentence("키드와인 / 이거 장어집 환승해야하나..?")


# ───────────────────────── BL-07 블로그 폴더 연동
import os  # noqa: E402
from pathlib import Path  # noqa: E402

from app import folders  # noqa: E402
from test_v060 import blogroot, png_bytes, tree_hash  # noqa: E402,F401


def _pend(root):
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    for i in range(3):  # 고정 자료의 가짜 JPG를 실제 이미지로(사진 등록은 이미지를 열어 확인한다)
        (src / f"IMG_{i}.jpg").write_bytes(png_bytes((10 * i, 120, 200)))
    return src


def test_bl07_pick_pending_folder_imports_without_copy_and_links(blogroot):
    root, _post = blogroot
    src = _pend(root)
    h0 = tree_hash(root)
    lst = C.get("/api/folders/pending-list").json()
    assert lst["enabled"] and {i["name"] for i in lst["items"]} == {"대관령목장", "모르는 가게"}
    files = C.get("/api/folders/files", params={"path": str(src)}).json()["items"]
    assert len(files) == 4
    j = new_job()
    r = C.post(f"/api/jobs/{j['id']}/media/from-folder", json={"path": str(src), "exclude": ["IMG_1.jpg"]}).json()
    assert r["added"] == 3 and r["linked"] and r["excluded"] == 1, r
    assert tree_hash(root) == h0                                       # 복사·이동 없음(원본 그대로)
    names = {m["original_name"] for m in db.q("SELECT original_name FROM media WHERE job_id=?", (j["id"],))}
    assert "IMG_1.jpg" not in names and "IMG_0.jpg" in names
    assert next(i for i in C.get("/api/folders/pending-list").json()["items"] if i["name"] == "대관령목장")["job_id"] == j["id"]
    # 업로드 예정 폴더 밖은 거부
    assert C.post(f"/api/jobs/{j['id']}/media/from-folder", json={"path": str(root)}).status_code == 400
    assert C.get("/api/folders/files", params={"path": str(root / "000_업로드된블로그글")}).status_code == 400


def test_bl07_publish_without_link_moves_folder_once(blogroot):
    root, _post = blogroot
    src = _pend(root)
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    C.post(f"/api/jobs/{jid}/media/from-folder", json={"path": str(src)})
    # 게시 완료 전: 옮길 수 없음(이유 표시) · 확인 창 미리 보기(가정한 게시일)로는 옮길 위치 표시
    p0 = C.get(f"/api/jobs/{jid}/folder-plan").json()
    assert not p0["items"][0]["ok"] and any("게시 완료로 표시되지" in x for x in p0["items"][0]["reasons"])
    pv = C.get(f"/api/jobs/{jid}/folder-plan", params={"date": "2026-11-30"}).json()
    it = pv["items"][0]
    assert it["ok"] and it["dst"].endswith(os.path.join("001_국내여행", "261130_대관령목장")) and pv["all_posted"]
    before = folders.manifest(src)
    assert C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True, "published_at": "2026-11-30"}).status_code == 200
    assert src.exists()                                                 # 게시 완료 표시만으로는 옮기지 않음(독립)
    fresh = C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]
    assert fresh["ok"] and fresh["dst"] == it["dst"]
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": fresh["src"], "dst": fresh["dst"], "sig": fresh["sig"]}]}).json()
    assert r["done"] == 1, r
    dst = Path(fresh["dst"])
    assert not src.exists() and folders.manifest(dst) == before          # 삭제 없이 이름 바꾸기
    assert all(m["src_path"].startswith(str(dst)) for m in db.q("SELECT src_path FROM media WHERE job_id=?", (jid,)))
    # 두 번 옮기기 방지: 같은 요청을 다시 보내도 건너뜀, 계획에는 ‘이미 옮김’
    again = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": fresh["src"], "dst": fresh["dst"], "sig": fresh["sig"]}]}).json()
    assert again["skipped"] == 1 and dst.exists()
    p2 = C.get(f"/api/jobs/{jid}/folder-plan").json()
    assert not p2["items"] and p2["moved"] == [str(dst)]
    states = [x["state"] for x in C.get("/api/folders/log").json() if x["action"] == "move" and x["src"] == str(src)]
    assert "done" in states                                            # 전후 기록


def test_bl07_multi_part_and_collision(blogroot):
    root, _post = blogroot
    src = _pend(root)
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    _draft(jid, 2, VALID)                                               # 2편 글
    C.post(f"/api/jobs/{jid}/media/from-folder", json={"path": str(src)})
    pv = C.get(f"/api/jobs/{jid}/folder-plan", params={"date": "2026-11-30"}).json()
    assert pv["parts"] == 2 and not pv["all_posted"]                    # 모든 편 게시 확인 전 → 화면은 기본 선택 안 함
    # 게시 완료 쪽에 같은 이름 폴더가 있으면 합치거나 덮어쓰지 않는다
    (root / "000_업로드된블로그글" / "001_국내여행" / "261201_대관령목장").mkdir()
    pv = C.get(f"/api/jobs/{jid}/folder-plan", params={"date": "2026-11-30"}).json()
    assert not pv["items"][0]["ok"] and any("같은 이름" in x for x in pv["items"][0]["reasons"])
    assert src.exists()


# ───────────────────────── BL-06 누락건 등록
def test_bl06_missing_post_without_url_and_duplicate():
    j = new_job()
    r = C.post("/api/blog/missing", json={"title": "v070 누락 게시물", "date": "2026-11-20", "category": "국내여행",
                                          "job_id": j["id"], "part": 1, "artist": "v070가수M", "song": "v070 누락곡"})
    assert r.status_code == 200, r.text
    p = db.q1("SELECT * FROM blog_posts WHERE title=?", ("v070 누락 게시물",))
    assert p["job_id"] == j["id"] and p["source"] == "manual" and p["url"] in ("", None)
    d = C.post("/api/blog/missing", json={"title": "v070 누락 게시물", "date": "2026-11-20"})
    assert d.status_code == 409 and d.json()["code"] == "duplicate"   # 같은 제목은 확인 후에만
    assert C.post("/api/blog/missing", json={"title": "v070 누락 게시물", "date": "2026-11-21", "force": True}).status_code == 200


# ───────────────────────── BL-04 GIF 변환기(FFmpeg 없는 환경에서도 업로드·목록·보호 확인)
def test_bl04_gif_tool_upload_and_guards(tmp_path):
    s = C.get("/api/gif-tool/settings").json()
    assert s["defaults"]["width"] == 480 and s["defaults"]["fps"] == 12
    r = C.post("/api/gif-tool/upload", files=[("files", ("클립.mp4", b"not-a-real-video", "video/mp4")),
                                               ("files", ("메모.txt", b"x", "text/plain"))]).json()
    assert len(r["items"]) == 1 and r["skipped"][0]["name"] == "메모.txt"
    iid = r["items"][0]["id"]
    assert C.get(f"/api/gif-tool/source/{iid}").status_code == 200
    assert C.get("/api/gif-tool/file", params={"name": "../settings.json"}).status_code == 404     # 결과 폴더 밖 차단
    assert C.post("/api/gif-tool/zip", json={"names": []}).status_code == 400
    assert C.delete(f"/api/gif-tool/upload/{iid}").json()["removed"]
    assert C.get(f"/api/gif-tool/source/{iid}").status_code == 404
    assert C.get("/api/gif-tool/source/..%2F..").status_code in (400, 404)


# ───────────────────────── §14 소재 보관함 · §25 기반
import json as _json  # noqa: E402

from app import studio  # noqa: E402

SAMPLE = Path(__file__).parent / "fixtures" / "materials_sample.json"


def test_materials_crud_similar_filter():
    j = new_job()
    a = C.post("/api/materials", json={"title": "[v070] 우산 세 개 챙긴 날", "ctype": "instatoon", "direction": "4컷", "job_id": j["id"]}).json()
    assert a["state"] == "todo" and a["job"]["id"] == j["id"] and a["similar"] == []
    b = C.post("/api/materials", json={"title": "[v070]우산 세 개 챙긴 날!", "ctype": "thread"}).json()     # 비슷한 제목 → 알림만, 저장은 됨
    assert b["id"] and any(x["id"] == a["id"] and x["same"] for x in b["similar"])
    assert C.post("/api/materials", json={"title": " "}).status_code == 400
    assert C.post("/api/materials", json={"title": "x", "ctype": "podcast"}).status_code == 400
    assert C.post("/api/materials", json={"title": "x", "post_url": "blog.naver.com/x"}).status_code == 400
    r = C.patch(f"/api/materials/{a['id']}", json={"state": "posted", "favorite": True, "results": [{"label": "인스타 1화", "url": "https://example.com/1"}]}).json()
    assert r["state"] == "posted" and r["favorite"] and r["results"][0]["label"] == "인스타 1화"
    assert [x["id"] for x in C.get("/api/materials", params={"favorite": "1", "q": "우산"}).json()["items"]] == [a["id"]]
    assert {x["id"] for x in C.get("/api/materials", params={"ctype": "thread", "q": "우산"}).json()["items"]} == {b["id"]}
    assert C.get("/api/materials", params={"job_id": j["id"]}).json()["items"][0]["id"] == a["id"]
    c = C.post("/api/contents", json={"ctype": "instatoon", "title": "우산 툰", "material_id": b["id"]}).json()
    assert C.get("/api/materials", params={"q": "우산", "ctype": "thread"}).json()["items"][0]["state"] == "doing"   # 기획 시작 → 제작 중
    assert C.delete(f"/api/materials/{b['id']}").json()["deleted"]
    assert db.q1("SELECT material_id FROM contents WHERE id=?", (c["id"],))["material_id"] is None             # 콘텐츠 기록은 남고 연결만 끊김


def test_material_json_import_validate_dedupe():
    data = _json.loads(SAMPLE.read_text(encoding="utf-8"))
    dry = C.post("/api/materials/import", json={"data": data}).json()
    assert dry["dry_run"] and dry["valid"] == 3 and not dry["added"]
    assert len(dry["duplicates"]) == 2 and len(dry["invalid"]) == 3
    assert not db.q1("SELECT id FROM materials WHERE ext_key='sample-001'")                  # 미리 보기는 저장 안 함
    done = C.post("/api/materials/import", json={"data": data, "confirm": True}).json()
    assert len(done["added"]) == 3
    again = C.post("/api/materials/import", json={"data": data, "confirm": True}).json()       # 다시 가져와도 중복 없음
    assert again["added"] == [] and len(again["duplicates"]) == 5
    assert C.post("/api/materials/import", json={"data": {"items": []}}).status_code == 400
    assert C.get("/api/materials/import-spec").json()["format"] == "bloglab.materials"


def test_contents_shorts_platforms_and_defaults():
    s = C.post("/api/contents", json={"ctype": "shorts", "title": "v070 제주 쇼츠"}).json()
    assert s["options"]["narration"] is False and s["options"]["bgm"] is False and s["options"]["size"] == "1080x1920"
    r = C.patch(f"/api/contents/{s['id']}", json={"platforms": {"reels": {"state": "posted"}, "clip": {"state": "planned", "url": "https://clip.example/1"},
                                                                 "tiktok": {"state": "posted"}}, "ctype": "thread"}).json()
    assert r["ctype"] == "shorts" and set(r["platforms"]) == {"reels", "clip"} and r["platforms"]["reels"]["url"] == ""   # 링크 없이 게시 완료 가능
    assert C.patch(f"/api/contents/{s['id']}", json={"platforms": {"reels": {"state": "auto"}}}).status_code == 400
    assert C.post("/api/contents", json={"ctype": "blog", "title": "x"}).status_code == 400
    assert any(x["id"] == s["id"] for x in C.get("/api/contents", params={"ctype": "shorts"}).json()["items"])


def test_prompt_library_versions_and_corrupt_file_not_overwritten():
    studio.PROMPTS_PATH.unlink(missing_ok=True)
    d = C.get("/api/prompts").json()
    assert {x["id"] for x in d["items"]} >= {"shorts_common", "instatoon_common", "thread_common"}
    assert all(x["status"] == "draft" and not x["versions"] for x in d["items"])                 # 내용은 앱이 지어내지 않음
    C.put("/api/prompts/shorts_common", json={"text": "v1 내용"})
    C.put("/api/prompts/shorts_common", json={"text": "v1 내용"})                                 # 같은 내용은 새 버전 안 만듦
    r = C.put("/api/prompts/shorts_common", json={"text": "v2 내용", "status": "ready", "note": "확정"}).json()
    assert [v["v"] for v in r["versions"]] == [1, 2] and r["current"]["text"] == "v2 내용" and r["status_label"] == "사용 가능"
    n = C.put("/api/prompts/new", json={"name": "공통 말투", "ctype": "common"}).json()
    assert n["id"].startswith("p") and n["status"] == "draft"
    studio.PROMPTS_PATH.write_text("{깨짐", encoding="utf-8")
    assert C.get("/api/prompts").status_code == 400
    assert C.put("/api/prompts/shorts_common", json={"text": "x"}).status_code == 400
    assert studio.PROMPTS_PATH.read_text(encoding="utf-8") == "{깨짐"                         # 손상 파일을 덮어쓰지 않음
    studio.PROMPTS_PATH.unlink()


def test_character_assets_read_only(tmp_path):
    d = tmp_path / "캐릭터"
    (d / "아래").mkdir(parents=True)
    (d / "아래" / "기본.png").write_bytes(png_bytes())
    (d / "asset_catalog.csv").write_text("file,name,category\n아래/기본.png,아래 기본,표정\n아래/없음.png,아래 웃음,표정\n../밖.png,밖,기타\n", encoding="utf-8")
    h0 = tree_hash(d)
    assert not C.get("/api/characters").json()["enabled"]
    assert C.put("/api/settings", json={"character_dir": str(d)}).status_code == 200
    try:
        r = C.get("/api/characters").json()
        assert r["enabled"] and r["catalog"] and r["group_by"] == "category" and len(r["items"]) == 3
        assert r["items"][0]["file"] == "아래/기본.png" and r["items"][1]["missing"] and r["items"][2]["file"] == ""
        assert C.get("/api/characters/file", params={"rel": "아래/기본.png"}).status_code == 200
        assert C.get("/api/characters/file", params={"rel": "asset_catalog.csv"}).status_code == 404
        assert C.get("/api/characters/file", params={"rel": "../../x.png"}).status_code == 404
        assert tree_hash(d) == h0                                                                  # 읽기만
        assert C.put("/api/settings", json={"character_dir": "상대경로"}).status_code == 400
    finally:
        C.put("/api/settings", json={"character_dir": ""})


def test_travel_part_number_rule_only_for_travel():
    from app import categories as cats, package
    dom = package._thumb_spec(cats.get_category("domestic_travel"))[2]
    ovs = package._thumb_spec(cats.get_category("overseas_travel"))[2]
    rest = package._thumb_spec(cats.get_category("restaurant"))[2]
    for doc in (dom, ovs):
        assert "제목·원고·썸네일의 편 번호를 같게" in doc and "일차" in doc and "한 편짜리 글은" in doc
    assert "편 번호" not in rest


def test_desktop_character_tool_has_no_autostart():
    path = Path(__file__).parents[1] / "tools" / "desktop_character_check.py"
    src = path.read_text(encoding="utf-8")
    for bad in ("winreg", "CurrentVersion", "schtasks", "shell:startup", "Start Menu"):
        assert bad not in src
    import importlib.util
    spec = importlib.util.spec_from_file_location("dcc", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.find_character_png("") is None
