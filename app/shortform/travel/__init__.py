"""v1.0.0 아래툰 여행 쇼츠(국내·해외 공통) — 기존 숏폼 탭 안에서 일차별로 만든다.

- 제작 기준: shortform/standard/travel-day-v1.json(담양 v5 최종 승인 수치). 맛집 기준(food-tempo-20s-cta-v2·18s-v1)은 건드리지 않는다.
- route: 상단 U자 코스·작은 아래 화살표(ARAETOON Travel_Route_v1 PNG 재사용)
- plan: 원본 게시물(질의응답·구조화 원고·사진 폴더)에서 일차·장소·미디어를 모아 일차 단위 계획을 만든다
- people: 무료 로컬 OpenCV(Haar·HOG)로 얼굴·인물 검사(완벽하지 않음 — 판단 불확실은 사용자 확인)
- render: 도입(하이라이트+제목→코스 전환)·장면(사진·영상)·루프 엔딩·커버 3개를 그린다
- units: 일차 단위(travel_units)·버전(travel_versions) 기록과 결과 폴더(결과/<작업>/숏폼/여행/<단위>/vNNN)
"""
STANDARD_ID = "travel-day-v1"
TRAVEL_CATS = ("domestic_travel", "overseas_travel")
