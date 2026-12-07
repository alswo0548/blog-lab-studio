"""v1.0.0 — 인물 검출기(OpenCV, 무료 로컬)가 없을 때: 통과로 보지 않고 ‘판단 불확실 — 사용자 확인 필요’로만 처리."""
from __future__ import annotations

from PIL import Image

from app.shortform.travel import people


def test_no_opencv_means_uncertain(tmp_path, monkeypatch):
    p = tmp_path / "풍경.jpg"
    Image.new("RGB", (320, 240), "skyblue").save(p)
    monkeypatch.setattr(people, "_cv", {"mod": None})
    assert not people.available() and "미설치" in people.version()
    img = people.check_image(str(p))
    vid = people.check_video(str(p), 0.0, 1.0)
    assert img["status"] == "uncertain" and img["reason"] == "검출기 없음"
    assert vid["status"] == "uncertain" and vid["reason"] == "검출기 없음"
