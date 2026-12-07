# AI·개발 공부일지 자유 입력 및 데이터 계약
학습 자료를 읽고 이전에 작성하지 않은 핵심 기술을 선정
입력: category, series_id, project_id(08/10 선택/필수), files[{relative_path, sha256, kind, read_status}], free_text, main_keyword(optional), existing_posts[{id,title,topic_id,aliases,angle,project_id,source_refs,status}]. 09는 week_id, period_start, cutoff, optional_notes. 
후보 목록: candidate_id, topic_id, title, question, evidence_refs, overlap_post_ids, novelty_reason, verification_status, selected. 미작성 후보만 기본 노출; 게시 이력 불완전 시 미작성 확정 대신 확인 필요. 사용자 선택 후 job_id 생성, 기존 작업보관함 연동. 출력 JSON example_demo.json 형식 참조, production 상태에는 원고 근거/미디어 매니페스트/검증 결과 추가. 사용자 자유 메모와 실제 원본의 출처 분리.
