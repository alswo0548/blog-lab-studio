# ARAE CLIMBING 04 v1.0 — Claude Code 전달용
2026-12-04 사용자 디자인 승인: B안 개선형 그대로, 독립 Q&A 제외. 맛집 v1.3 A 복사 방식 재사용. 이 ZIP은 10개 카테고리 최종 통합용으로 보관; 지금 앱을 수정하지 않는다.

- 01_design: 사용자 승인 테스트 HTML 원본, 고정 fragments, 복사 shell
- 02_prompt: 최신 우선 제작 지시+기존 프롬프트 원문, 59문항 XLSX/JSON, 데이터 명세
- 03_data: 가상 JSON 예시, 오프라인 Python 렌더러, 렌더링 HTML
- 04_reference: 원본 TXT/XLSX 및 기존 썸네일 유지 기준(실물 미첨부)
- 05_validation: 통합 명세, 검수 결과

실행: `python 03_data/render.py 03_data/example_demo.json output.html` (표준 라이브러리만, 유료 API 없음). 승인 HTML은 디자인 기준, 생성 HTML은 참조 예시. 실사용은 실제 입력/미디어 파일만. 네이버 직접 붙여넣기 및 앱 회귀 검수 미실행.
