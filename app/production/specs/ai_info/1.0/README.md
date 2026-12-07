# ARAE 09 AI 관련정보 v1.0 Claude 전달용
기존 승인 디자인을 기반으로 한 구현 명세 및 구조 검수용 패키지. 프로그램 자체는 변경하지 않음.
01_design 기존 A 복사 + 템플릿; 02_prompt 제작 프롬프트와 공통 규칙; 03_data 예시 JSON/참조 렌더러; 04_reference 실제 기존 참조 또는 누락 명세; 05_validation 실행 테스트/통합 검수/Notion 기록.
실행: python 03_data/render.py, python 05_validation/test_reference.py. 예시 텍스트·파일명은 실제 게시물이 아님. 기존 포스트와 프로젝트를 확인해 생산용 JSON 생성.
뉴스 실제 썸네일 및 예약 프롬프트 확보 실패: 기존 로컬 자료 확인 필수. 프로그램 정상 검증 뒤 기존 예약 전환.
