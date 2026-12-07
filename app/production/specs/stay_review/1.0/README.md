# ARAE STAY 05 v1.0 — Claude Code 전달용
사용자 디자인 승인 2026-12-04. 숙소 리뷰 신규 카테고리. 최종 종합 패키지까지 보관, 현재 앱 수정 금지.
- 01_design 승인 HTML 원본, 고정 조각, 기존 A 복사 shell
- 02_prompt 통합 프롬프트, 승인 질문지 원본(XLSX v0.1 내부 라벨 보존), 질문 JSON 27문항, 데이터 명세
- 03_data 가상 예시 JSON, Python 표준 라이브러리 참조 렌더러, 모범 HTML/TXT
- 04_reference 승인 썸네일 원본, 빈 SVG 초안, 외관/객실 사진 원본, 폰트 공식 링크 및 설치 지침
- 05_validation 통합·검수 기준 및 실행 결과
실행: `python 03_data/render.py 03_data/example_demo.json output.html`. 가상 원고 발행 금지. 실제 렌더러는 구조 검증용이며 사진 실물/사실 검수와 네이버 적용은 별도. 기존 승인 디자인 유지, 별점 없음, Q&A 포함.
