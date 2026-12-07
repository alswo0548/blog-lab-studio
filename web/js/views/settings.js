import { api } from '../api.js';
import { h, toast, confirmDialog, put, fmtSize, fmtDate, modal } from '../ui.js';
import { MODES } from './job_generate.js';
import { modelPicker } from './codex_panel.js';

// Codex 자동 제작(BETA) 설정: 상태(읽기 전용) · 기본 모델/추론 강도(처음 제작·부분 수정) · 웹 검색 · 이미지 첨부 · 제한 시간 · 사용자 설정 사용
function codexPanel(cx, st, save) {
  if (!cx) return h('div', { class: 'panel small muted' }, 'Codex 상태를 확인하지 못했습니다.');
  const first = modelPicker(cx, { model: st.codex_model || undefined, effort: st.codex_effort || undefined });
  const rev = modelPicker(cx, { model: st.codex_model || undefined, effort: st.codex_revision_effort || 'low', revision: true });
  const toggle = (key, label) => h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: !!st[key], onchange: async (e) => {
    save({ [key]: e.target.checked });
  } }), label);
  return h('div', { class: 'panel stack' },
    h('div', { class: 'panel-title' }, h('h2', {}, 'Codex 자동 제작 (BETA)'), h('span', { class: `chip ${cx.ready ? 'ok' : 'warn'}` }, cx.ready ? '사용 가능' : '확인 필요')),
    h('dl', { class: 'kv' },
      h('dt', {}, 'CLI'), h('dd', {}, cx.installed ? `${cx.version || ''} (${cx.kind === 'exe' ? 'codex.exe' : cx.kind})` : '찾을 수 없음'),
      h('dt', {}, '인증'), h('dd', {}, cx.auth.detail),
      h('dt', {}, '모델 목록'), h('dd', {}, cx.models?.models?.length ? `${cx.models.models.length}개 (이 계정의 Codex CLI 모델 목록)` : (cx.models?.note || '없음')),
      h('dt', {}, '프로세스 종료 확인'), h('dd', {}, ({ windows: 'Codex와 하위 프로세스까지 확인(Windows)', 'linux-proc': 'Codex와 하위 프로세스까지 확인(Linux /proc)' })[cx.process_tracking]
        || '하위 프로세스 추적 미지원 — Codex 본 프로세스만 확인')),
    h('div', { class: 'small' }, '처음 제작 기본값'), first.el,
    h('div', { class: 'small' }, '부분 수정 기본값(낮은 추론 강도 권장)'), rev.el,
    h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => {
      if (!first.ready()) { toast('처음 제작 기본 모델을 먼저 고르세요. 저장된 모델을 확인할 수 없을 때 CLI 기본값으로 바꿔 저장하지 않습니다.', 'warn', 7000); return; }
      const a = first.value(), b = rev.value();
      save({ codex_model: a.model || '', codex_effort: a.effort || '', codex_revision_effort: (b.model === a.model ? b.effort : '') || '' }, 'Codex 기본 모델·추론 강도를 저장했습니다.');
    } }, '기본값 저장'), h('span', { class: 'small muted' }, '목록에 없는 모델·강도는 실행 시 거부합니다. 비우면 CLI 기본값.')),
    toggle('codex_search', '내장 웹 검색 사용(영업시간·주차·가격 등 확인 — 샌드박스 네트워크와 별개)'),
    toggle('codex_attach_images', '썸네일 예시·후보 사진을 실행 때 첨부'),
    h('label', { class: 'small' }, '실행 제한 시간(분) ', h('input', { class: 'field', type: 'number', min: 5, max: 240, value: st.codex_timeout_min, style: { width: '90px' },
      onchange: (e) => save({ codex_timeout_min: Number(e.target.value) }) })),
    h('ul', { class: 'small muted', style: { margin: 0, paddingLeft: '18px' } },
      h('li', {}, 'ChatGPT 계정 로그인만 사용합니다. API 키 입력 기능은 없고, API 키 로그인이 감지되면 시작하지 않습니다.'),
      h('li', {}, '구독 사용량을 다 쓰면 추가 결제 없이 중단합니다. 크레딧 구매·자동 충전 설정은 앱이 바꾸지 않습니다(ChatGPT 설정에서 직접 확인).'),
      h('li', {}, '구독 잔여량은 공식 조회 방법이 없어 표시하지 않습니다. 토큰 수는 참고용입니다.'),
      h('li', {}, '사용자 Codex 설정(config.toml의 MCP 서버·플러그인)은 자동 제작에 적용하지 않습니다(설정으로 바꿀 수 없음).')));
}

// v0.8.1 AI-01/02: 작업별 추천 모델·추론 강도 표(이 PC Codex CLI 모델 캐시의 모델 ID로 바꾼 결과) — 읽기 전용
function aiPolicyPanel() {
  const box = h('div', { class: 'small muted' }, '불러오는 중…');
  const LV = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'XHigh', max: 'Max', ultra: 'Ultra' };
  api.get('/api/ai/policy').then(r => put(box, h('div', { class: 'stack tight' },
    h('table', { class: 'tbl small' }, h('thead', {}, h('tr', {}, ...['작업', '추천 강도', '실제 실행 값(모델 ID · 강도)', '이유'].map(x => h('th', {}, x)))),
      h('tbody', {}, ...r.tasks.map(t => h('tr', {},
        h('td', {}, t.label), h('td', {}, t.no_ai ? 'AI 사용 안 함' : LV[t.level] || t.level),
        h('td', {}, t.no_ai ? '-' : t.model ? `${t.model_name} (${t.model}) · ${LV[t.effort] || t.effort}${t.note ? ` — ${t.note}` : ''}` : (t.note || 'CLI 기본')),
        h('td', {}, t.reason))))),
    h('div', { class: 'small faint' }, `${r.note} 목록: ${r.source || '없음'}${r.fetched_at ? ` · ${fmtDate(r.fetched_at)}` : ''}${r.client_version ? ` · CLI ${r.client_version}` : ''}`),
    h('details', {}, h('summary', { class: 'small' }, `모델 목록 ${r.models.length}개(화면 이름 → 모델 ID · 지원 강도)`),
      h('ul', { class: 'small', style: { margin: 0, paddingLeft: '18px' } }, ...r.models.map(m => h('li', {}, `${m.name} → ${m.slug} · ${m.efforts.map(e => LV[e] || e).join('/')}${m.retiring ? ' · 종료 예정' : ''}`))))))).catch(e => put(box, e.message));
  return h('div', { class: 'panel stack' },
    h('h2', { style: { margin: 0 } }, '작업별 추천 모델·추론 강도'),
    h('p', { class: 'small muted', style: { margin: 0 } }, '숏폼 제작·AI 수정·업로드 정보 확인 창에서 이 추천이 기본으로 선택되고, 바꾸면 작업마다 저장됩니다(‘추천값으로 복원’ 가능). 블로그와 숏폼을 함께 만들 때 숏폼은 숏폼 추천을 따로 씁니다.'),
    box);
}

// v0.8.1 DT-01: 바탕화면 캐릭터(Windows) — 기본 꺼짐. Windows 로그인 시 자동 시작은 여기서 직접 켤 때만 만든다.
function desktopCharacterPanel() {
  const box = h('div', { class: 'stack' }, h('div', { class: 'small muted' }, '불러오는 중…'));
  const run = async (fn, okMsg) => { try { const r = await fn(); toast(okMsg, 'ok'); paint(r.settings ? r : await api.get('/api/desktop-character')); } catch (e) { toast(e.message, 'error', 9000); } };
  const save = (patch, msg = '저장했습니다.') => run(() => api.put('/api/desktop-character/settings', patch), msg);
  function paint(o) {
    const s = o.settings, stt = o.status;
    const chip = { running: 'ok', unresponsive: 'warn', stopped: '' }[stt.state];
    const chk = (k, label, extra = {}) => h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: !!s[k], onchange: (e) => save({ [k]: e.target.checked }), ...extra }), label);
    const chars = h('div', { class: 'row' }, ...o.characters.map(c => h('label', { class: 'check small' },
      h('input', { type: 'checkbox', checked: s.characters.includes(c), onchange: (e) => {
        const next = e.target.checked ? [...s.characters, c] : s.characters.filter(x => x !== c);
        if (!next.length) { e.target.checked = true; toast('캐릭터를 하나 이상 고르세요.', 'warn'); return; }
        save({ characters: o.characters.filter(x => next.includes(x)), count: Math.min(s.count, next.length) || next.length });
      } }), c)));
    const num = (k, min, max, step) => h('input', { class: 'field', type: 'number', min, max, step, value: s[k], style: { width: '90px' }, onchange: (e) => save({ [k]: Number(e.target.value) }) });
    put(box,
      h('div', { class: 'row' },
        h('span', { class: `chip ${chip}` }, `상태: ${stt.label}`),
        stt.pid ? h('span', { class: 'small faint' }, `PID ${stt.pid}`) : null,
        stt.paused_reason ? h('span', { class: 'chip warn' }, `잠시 숨김 — ${stt.paused_reason}`) : null,
        stt.server ? h('span', { class: 'chip teal' }, `BLOG LAB ${stt.server}`) : null,
        stt.error ? h('span', { class: 'chip err' }, stt.error) : null),
      (stt.characters || []).length ? h('div', { class: 'small muted' }, '보이는 캐릭터: ' + stt.characters.map(c => `${c.character}(${c.action})`).join(' · ')) : null,
      h('div', { class: 'row' },
        h('button', { class: 'btn primary sm', onclick: () => run(() => api.post('/api/desktop-character/start', {}), '바탕화면 캐릭터를 켰습니다.') }, '켜기'),
        h('button', { class: 'btn sm', onclick: () => run(() => api.post('/api/desktop-character/stop', {}), '바탕화면 캐릭터를 껐습니다.') }, '끄기'),
        h('button', { class: 'btn ghost sm', onclick: () => run(() => api.post('/api/desktop-character/restart', {}), '다시 시작했습니다.') }, '다시 시작'),
        h('button', { class: 'btn ghost sm', onclick: async () => paint(await api.get('/api/desktop-character')) }, '상태 새로 보기'),
        h('button', { class: 'btn ghost sm', onclick: diag }, '진단')),
      h('div', { class: 'stack tight' }, h('span', { class: 'small muted' }, '보여 줄 캐릭터'), chars),
      h('div', { class: 'row' },
        h('label', { class: 'small' }, '개수 ', num('count', 1, s.characters.length, 1)),
        h('label', { class: 'small' }, '크기(px) ', num('size', 80, 320, 10)),
        h('label', { class: 'small' }, '위치 ', h('select', { class: 'field', style: { width: 'auto' }, onchange: (e) => save({ position: e.target.value }) },
          ...Object.entries(o.positions).map(([k, l]) => h('option', { value: k, selected: s.position === k }, l)))),
        h('label', { class: 'small' }, '가장자리 여백(px) ', num('margin', 0, 400, 4))),
      h('div', { class: 'stack tight' },
        chk('hidden', '숨기기(프로그램은 켜 둔 채 화면에서만 숨김)'),
        chk('topmost', '항상 위에 표시'),
        chk('pause_fullscreen', '다른 창이 전체 화면일 때(게임·동영상) 자동으로 숨기고 멈추기'),
        chk('low_cpu', 'CPU 아끼기(움직임을 절반 속도로)'),
        chk('start_with_app', 'BLOG LAB을 켤 때 함께 켜기'),
        h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: !!s.autostart, onchange: async (e) => {
          if (e.target.checked) {
            const ok = await modal('Windows 로그인 때 자동 시작', h('p', {}, `Windows 시작프로그램 폴더에 바로가기를 만듭니다: ${o.shortcut}. 끄면 이 바로가기만 지웁니다(레지스트리·작업 스케줄러는 쓰지 않음).`),
              [{ label: '취소', value: false }, { label: '만들기', value: true, kind: 'primary' }]);
            if (!ok) { e.target.checked = false; return; }
          }
          save({ autostart: e.target.checked }, e.target.checked ? '자동 시작 바로가기를 만들었습니다.' : '자동 시작 바로가기를 지웠습니다.');
        } }), 'Windows에 로그인하면 자동으로 켜기(직접 켤 때만 바로가기 생성)')),
      h('p', { class: 'small faint', style: { margin: 0 } }, `캐릭터를 누르면 ${o.url}를 엽니다. 꺼져 있으면 평소처럼 start.bat로 켠 뒤 열립니다(중복 실행 없음). 오른쪽 클릭: 열기·숨기기·끝내기. 캐릭터 그림은 ARAETOON 폴더의 승인 애니메이션을 읽기만 합니다.`));
  }
  async function diag() {
    try {
      const d = await api.get('/api/desktop-character/diagnostics');
      await modal('바탕화면 캐릭터 진단', h('div', { class: 'stack small' },
        d.problems.length ? h('div', { class: 'callout warn' }, ...d.problems.map(p => h('div', {}, p))) : h('div', { class: 'callout' }, '확인한 범위에서 문제가 없습니다.'),
        h('dl', { class: 'kv' },
          h('dt', {}, '실행 파일'), h('dd', {}, d.argv.join(' ')),
          h('dt', {}, '투명 창'), h('dd', {}, d.layered_window ? 'Windows 계층 창(픽셀 단위 투명)' : '지원 안 함'),
          h('dt', {}, 'tkinter'), h('dd', {}, d.tk ? '사용 가능' : '없음'),
          h('dt', {}, '자동 시작 바로가기'), h('dd', {}, `${d.shortcut.exists ? '있음' : '없음'} · ${d.shortcut.path}`),
          h('dt', {}, '앱 주소'), h('dd', {}, d.url),
          ...Object.entries(d.assets).flatMap(([c, a]) => [h('dt', {}, c), h('dd', {}, `${a.asset_key || '-'} · ${a.action || '-'} · ${a.frames || 0}프레임 · ${a.exists ? '파일 있음' : '파일 없음'}`)]))),
        [{ label: '닫기', value: true }]);
    } catch (e) { toast(e.message, 'error'); }
  }
  api.get('/api/desktop-character').then(paint).catch(e => put(box, h('div', { class: 'callout warn small' }, e.message)));
  return h('div', { class: 'panel stack' },
    h('h2', { style: { margin: 0 } }, '바탕화면 캐릭터 (Windows)'),
    h('p', { class: 'small muted', style: { margin: 0 } }, '아래·요래·그래·몰래가 바탕화면 구석에서 가만히 움직입니다. 기본은 꺼져 있습니다.'),
    box);
}

// v0.6.0 블로그 연동: 게시 이력 동기화 주소 · 로컬 블로그 관리 폴더(OneDrive 등)
function blogPanel(st, save) {
  const url = h('input', { class: 'field', value: st.blog_url || '', placeholder: 'https://blog.naver.com/아이디' });
  const root = h('input', { class: 'field', value: st.blog_root || '', placeholder: '예: C:\\Users\\이름\\OneDrive\\문서\\블로그' });
  const pend = h('input', { class: 'field', value: st.blog_pending_dir || '', placeholder: '자동(‘업로드예정’이 들어간 폴더)', style: { width: '220px' } });
  const up = h('input', { class: 'field', value: st.blog_uploaded_dir || '', placeholder: '자동(‘업로드된’이 들어간 폴더)', style: { width: '220px' } });
  const lbl = (t, ...el) => h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, t), h('div', { class: 'row nowrap' }, ...el));
  return h('div', { class: 'panel stack' },
    h('h2', { style: { margin: 0 } }, '블로그 연동'),
    lbl('블로그 주소 (게시 이력·추천곡 이력 동기화)', url, h('button', { class: 'btn sm', onclick: () => save({ blog_url: url.value.trim() }, '블로그 주소를 저장했습니다.') }, '적용')),
    h('p', { class: 'small faint', style: { margin: 0 } }, '공개 글만 읽습니다. 로그인·비밀번호를 묻지 않고, 네이버에 글을 올리거나 고치지 않습니다.'),
    lbl('블로그 관리 폴더 (사진·결과 폴더 정리)', root,
      h('button', { class: 'btn sm', onclick: () => save({ blog_root: root.value.trim() }, '블로그 관리 폴더를 저장했습니다. 폴더 관리 화면에서 먼저 읽기 전용으로 확인하세요.') }, '적용'),
      st.blog_root ? h('button', { class: 'btn ghost sm', onclick: () => save({ blog_root: '' }, '폴더 연결을 껐습니다(폴더 안의 파일은 그대로).') }, '끄기') : null),
    h('div', { class: 'row' },
      h('label', { class: 'small' }, '업로드 예정 폴더 이름 ', pend),
      h('label', { class: 'small' }, '게시 완료 폴더 이름 ', up),
      h('button', { class: 'btn sm', onclick: () => save({ blog_pending_dir: pend.value.trim(), blog_uploaded_dir: up.value.trim() }, '폴더 이름을 저장했습니다.') }, '적용')),
    h('p', { class: 'small faint', style: { margin: 0 } }, '폴더를 연결해도 앱이 스스로 파일을 옮기지 않습니다. ‘블로그 폴더’ 화면에서 변경 예정 목록을 확인하고 승인한 것만 옮깁니다(삭제·덮어쓰기 없음).'),
    st.blog_root ? h('a', { class: 'btn sm', href: '#/folders', style: { alignSelf: 'flex-start' } }, '블로그 폴더 관리 열기') : null);
}

// v0.8.0 아래툰 숏폼: ARAETOON 폴더(읽기만)·프로필 링크 설정 여부(업로드 정보 경고용)
function shortformPanel(st, save, sfa) {
  const dir = h('input', { class: 'field', value: st.araetoon_dir || sfa?.suggest || '', placeholder: '예: C:\\Projects\\ARAETOON' });
  const prof = st.sf_profile_link || {};
  const yt = h('input', { type: 'checkbox', checked: !!prof.youtube });
  const ig = h('input', { type: 'checkbox', checked: !!prof.instagram });
  return h('div', { class: 'panel stack' },
    h('div', { class: 'panel-title' }, h('h2', {}, '아래툰 숏폼'), h('span', { class: `chip ${sfa?.ok ? 'ok' : 'warn'}` }, sfa?.ok ? `연결됨 · 캐릭터 ${sfa.actors}개` : '확인 필요')),
    h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, 'ARAETOON 폴더 (글꼴·효과음·캐릭터 인덱스를 경로로 읽기만 함 · 복사·수정하지 않음)'),
      h('div', { class: 'row nowrap' }, dir,
        h('button', { class: 'btn sm', onclick: () => save({ araetoon_dir: dir.value.trim() }, 'ARAETOON 폴더를 연결했습니다.') }, '적용'),
        st.araetoon_dir ? h('button', { class: 'btn ghost sm', onclick: () => save({ araetoon_dir: '' }, 'ARAETOON 폴더 연결을 껐습니다(파일은 그대로).') }, '끄기') : null)),
    sfa && !sfa.ok ? h('div', { class: 'callout warn small stack tight' }, ...(sfa.problems || []).map(p => h('div', {}, p))) : null,
    h('div', { class: 'small muted' }, '프로필에 아래 BLOG 링크를 설정했나요? (업로드 정보 경고에만 씀)'),
    h('div', { class: 'row' }, h('label', { class: 'check small' }, yt, '유튜브 채널 프로필'), h('label', { class: 'check small' }, ig, '인스타그램 프로필'),
      h('button', { class: 'btn sm', onclick: () => save({ sf_profile_link: { youtube: yt.checked, instagram: ig.checked } }, '프로필 링크 설정을 저장했습니다.') }, '저장')),
    h('p', { class: 'small faint', style: { margin: 0 } }, '브랜드·고정 해시태그·블로그 유도 문구는 프로그램 내장 설정(app/shortform/standard/platforms_v1.json)을 씁니다. 실제 게시·계정 로그인은 앱이 하지 않습니다.'));
}

// v0.7.0 새 콘텐츠 기반: 캐릭터 에셋 폴더(읽기 전용)·바탕화면 캐릭터 바로가기 주소(미정은 비워 둠)
function studioPanel(st, save) {
  const dir = h('input', { class: 'field', value: st.character_dir || '', placeholder: '예: C:\\Users\\이름\\OneDrive\\캐릭터 에셋' });
  const links = st.desktop_links || {};
  const li = (k, label) => h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, label),
    h('input', { class: 'field', 'data-k': k, value: links[k] || '', placeholder: k === 'blog' ? 'https://blog.naver.com/…' : '미정(비워 두면 버튼이 꺼짐)' }));
  const linkBox = h('div', { class: 'stack tight' }, li('blog', '블로그'), li('instatoon', '인스타툰'), li('youtube', '유튜브'));
  return h('div', { class: 'panel stack' },
    h('div', { class: 'panel-title' }, h('h2', {}, '새 콘텐츠 기반'), h('span', { class: 'chip' }, '준비 중')),
    h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '캐릭터 에셋 폴더 (asset_catalog.csv를 읽기만 함 · 덮어쓰지 않음)'),
      h('div', { class: 'row nowrap' }, dir,
        h('button', { class: 'btn sm', onclick: () => save({ character_dir: dir.value.trim() }, '캐릭터 에셋 폴더를 저장했습니다.') }, '적용'),
        st.character_dir ? h('button', { class: 'btn ghost sm', onclick: () => save({ character_dir: '' }, '캐릭터 에셋 폴더 연결을 껐습니다(파일은 그대로).') }, '끄기') : null)),
    h('div', { class: 'small muted' }, '바탕화면 캐릭터 바로가기 주소'),
    linkBox,
    h('button', { class: 'btn sm', style: { alignSelf: 'flex-start' }, onclick: () => {
      const v = {};
      linkBox.querySelectorAll('input[data-k]').forEach(i => { v[i.dataset.k] = i.value.trim(); });
      save({ desktop_links: v }, '바로가기 주소를 저장했습니다.');
    } }, '주소 저장'),
    h('p', { class: 'small faint', style: { margin: 0 } }, '바탕화면 캐릭터 켜기·끄기·위치·Windows 자동 시작은 아래 ‘바탕화면 캐릭터 (Windows)’에서 정합니다(자동 시작은 직접 켤 때만 시작프로그램 바로가기를 만듭니다).'));
}

// v1.0.0 소재 추천·스레드: 자동 추천(기존 구독 Codex 사용량을 씀)과 스레드 길이 경고 기준
function contentPanel(st, save) {
  const warn = h('input', { class: 'field', type: 'number', min: 50, max: 5000, step: 10, value: st.thread_warn_chars ?? 500, style: { width: '110px' } });
  return h('div', { class: 'panel stack' },
    h('h2', { style: { margin: 0 } }, '소재 추천·스레드'),
    h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.derive_auto !== false, onchange: (e) => save({ derive_auto: e.target.checked }, e.target.checked ? '원고가 완성되면 자동으로 소재를 추천합니다.' : '자동 소재 추천을 껐습니다.') }),
      '블로그 원고를 Codex로 가져오면 파생 소재(인스타툰·스레드) 추천을 자동으로 1번 실행'),
    h('p', { class: 'small faint', style: { margin: 0 } }, '기존 ChatGPT 구독 사용량을 씁니다(추가 비용 없음). 같은 원고는 다시 추천하지 않고, 실패해도 자동으로 다시 시도하지 않습니다. 끄면 결과 화면에서 직접 누를 때만 추천합니다.'),
    h('div', { class: 'row' }, h('label', { class: 'small' }, '스레드 글 경고 기준(자) ', warn),
      h('button', { class: 'btn sm', onclick: () => save({ thread_warn_chars: Number(warn.value) }, '스레드 경고 기준을 저장했습니다.') }, '적용')),
    h('p', { class: 'small faint', style: { margin: 0 } }, '이 글자 수를 넘으면 경고만 보여 주고 글을 자르지 않습니다. 앱이 정한 기준이며 Threads의 공식 한도가 아닙니다(게시 화면에서 확인하세요).'));
}

export async function renderSettings(view) {
  const box = h('div');
  view.append(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, '설정'), h('p', {}, '기본 제작 방식, 사진 처리, 저장 위치, 임시 자료를 관리합니다.'))), box);

  async function paint() {
    const [s, temp, setup, cx, sfa] = await Promise.all([api.get('/api/settings'), api.get('/api/temp/summary'), api.get('/api/setup-check'), api.get('/api/codex/status').catch(() => null), api.get('/api/shortform/assets').catch(() => null)]);
    const st = s.settings;
    const save = async (patch, msg = '저장했습니다.') => { try { await api.put('/api/settings', patch); toast(msg, 'ok'); paint(); } catch (e) { toast(e.message, 'error'); } };
    const resultsIn = h('input', { class: 'field', value: st.results_dir || '', placeholder: s.results_dir });

    put(box, h('div', { class: 'split' },
      h('div', { class: 'stack' },
        h('div', { class: 'panel stack' },
          h('h2', { style: { margin: 0 } }, '기본 제작 방식'),
          h('p', { class: 'small muted', style: { margin: 0 } }, '새 작업에 적용됩니다. 작업마다 ‘제작 자료’ 단계에서 바꿀 수 있습니다.'),
          h('div', { class: 'mode-grid' }, Object.entries(MODES).map(([k, m]) => h('button', { class: `mode-card ${st.production_mode === k ? 'sel' : ''}`, 'aria-pressed': st.production_mode === k, onclick: () => save({ production_mode: k }, `기본 제작 방식: ${m.label}`) },
            h('div', { class: 'row between' }, h('strong', {}, m.label), h('span', { class: `chip ${k === 'codex' ? 'teal' : ''}` }, m.badge)),
            h('p', { class: 'small muted', style: { margin: '6px 0 0' } }, m.desc)))),
          h('p', { class: 'small faint', style: { margin: 0 } }, '앱이 제작 방식을 스스로 바꾸지 않습니다. Codex 인증·사용량 문제로 실패해도 다른 방식(유료 포함)으로 자동 전환하지 않습니다.')),
        h('div', { class: 'panel stack' },
          h('h2', { style: { margin: 0 } }, '화면·알림'),
          h('label', { class: 'small' }, '홈 인사말에 쓸 이름 ',
            h('input', { class: 'field', value: st.user_name || '', maxlength: 20, placeholder: '아래', style: { width: '160px', marginLeft: '8px' },
              onchange: (e) => save({ user_name: e.target.value.trim() }, '이름을 저장했습니다.') })),
          h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.log_follow !== false, onchange: (e) => {
            try { localStorage.setItem('bl_log_follow', e.target.checked ? '1' : '0'); } catch { /* 저장소를 못 쓰면 이번 화면에만 적용 */ }
            save({ log_follow: e.target.checked });
          } }), 'Codex 실행 기록을 새 줄이 올라올 때 자동으로 따라가기(위로 스크롤하면 잠시 멈춤)'),
          h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: !!st.notify_browser, onchange: async (e) => {
            if (e.target.checked) {
              if (!('Notification' in window)) { toast('이 브라우저는 알림을 지원하지 않습니다. 앱 안 팝업만 표시합니다.', 'warn', 6000); e.target.checked = false; return; }
              const perm = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
              if (perm !== 'granted') { toast('브라우저 알림 권한이 허용되지 않았습니다. 앱 안 팝업은 그대로 표시합니다.', 'warn', 7000); e.target.checked = false; return; }
            }
            save({ notify_browser: e.target.checked });
          } }), '제작이 끝나면 브라우저 알림도 보내기(앱 안 완료 팝업은 항상 표시)'),
          h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.music_auto !== false, onchange: (e) => save({ music_auto: e.target.checked }) }),
            '제작 자료를 만들 때 음악 관리의 미사용 곡을 편마다 하나씩 무작위로 예약해 AI에 전달'),
          h('p', { class: 'small faint', style: { margin: 0 } }, '추천곡 목록은 왼쪽 ‘음악 관리’에서 관리합니다. 곡이 부족하면 AI에 직접 고르도록 안내하고, 곡을 지어내지 말라고 전달합니다.')),
        codexPanel(cx, st, save),
        aiPolicyPanel(),
        contentPanel(st, save),
        desktopCharacterPanel(),
        h('div', { class: 'panel stack' },
          h('h2', { style: { margin: 0 } }, '사진 처리'),
          h('label', { class: 'small' }, '제작 자료 폴더에 넣는 사진 크기 (AI 업로드량)',
            h('select', { class: 'field', style: { width: 'auto', marginLeft: '8px' }, onchange: (e) => save({ ai_image_max: Number(e.target.value) }) },
              [[1600, '긴 변 1600px'], [2048, '긴 변 2048px (권장)'], [2560, '긴 변 2560px'], [0, '원본 그대로']].map(([v, l]) => h('option', { value: v, selected: Number(st.ai_image_max) === v }, l)))),
          h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.strip_metadata !== false, onchange: (e) => save({ strip_metadata: e.target.checked }) }),
            '제작 자료 사본에서 위치(GPS)·카메라 등 촬영 정보 제거 (권장 · 원본 파일은 그대로)'),
          h('ul', { class: 'small muted', style: { margin: 0, paddingLeft: '18px' } },
            h('li', {}, '사진별로 ‘원본 화질’을 체크하면 그 사진만 축소하지 않고 원본 크기로 넣습니다(사진·영상 단계).'),
            h('li', {}, '사진·영상 내용은 DB에 넣지 않습니다. ‘PC에서 등록’한 원본은 원래 폴더에 그대로 두고 위치만 기억합니다.'),
            h('li', {}, '끌어다 놓기·ZIP으로 받은 파일, 미리보기, 축소 사본은 작업별 임시 폴더에만 있고 작업 정리 때 삭제됩니다.'),
            h('li', {}, 'JPEG는 화질 손실 없이 정보만 빼고, 방향 정보가 있는 사진은 회전해 고화질로 다시 저장합니다. 영상은 FFmpeg로 메타데이터만 뺍니다. 원본 파일은 바꾸지 않습니다.'))),
        h('div', { class: 'panel stack' },
          h('h2', { style: { margin: 0 } }, '결과 저장 위치'),
          h('p', { class: 'small muted', style: { margin: 0 } }, `최종 결과(원고·썸네일·가져온 이미지·GIF·ZIP)는 정리 기능이 지우지 않습니다. 현재: ${s.results_dir}`),
          h('div', { class: 'row' }, resultsIn,
            h('button', { class: 'btn sm', onclick: () => save({ results_dir: resultsIn.value.trim() }, '결과 저장 위치를 바꿨습니다. 이후 저장부터 적용됩니다.') }, '적용'),
            st.results_dir ? h('button', { class: 'btn ghost sm', onclick: () => save({ results_dir: '' }, '기본 위치로 되돌렸습니다.') }, '기본값') : null)),
        blogPanel(st, save),
        shortformPanel(st, save, sfa),
        studioPanel(st, save),
        h('div', { class: 'panel stack' },
          h('div', { class: 'panel-title' }, h('h2', {}, '비용 안전장치'), h('span', { class: 'chip ok' }, '추가 비용 0원 구조')),
          h('ul', { class: 'small', style: { margin: 0, paddingLeft: '18px' } },
            h('li', {}, '앱은 OpenAI·Anthropic API를 호출하지 않고 API 키·로그인 토큰을 받거나 저장하지 않습니다.'),
            h('li', {}, 'ChatGPT Work·Claude Code는 사용자가 직접 실행하며 각 구독에 포함된 사용량을 씁니다. 앱이 대신 실행·로그인하지 않습니다.'),
            h('li', {}, 'ChatGPT: 공식 도움말상 Work 사용량은 Codex와 같은 구조이며, 포함된 사용량 이후의 추가 사용은 사용자가 선택해 구매하는 크레딧 방식입니다. 크레딧 구매·자동 충전 설정은 ChatGPT 설정에서 직접 확인하세요.'),
            h('li', {}, 'Claude: claude.ai 설정에서 추가 사용량(extra usage)·자동 충전이 꺼져 있는지 직접 확인하세요.')),
          h('p', { class: 'small faint', style: { margin: 0 } }, '정책 확인일 2026-11-25 · 요금제 정책은 바뀔 수 있으니 각 서비스 설정에서 직접 확인하세요.')),
        h('details', { class: 'panel' },
          h('summary', { style: { cursor: 'pointer' } }, h('strong', {}, '고급: Claude Code CLI 자동 실행 (선택 · 기본 꺼짐)')),
          h('div', { class: 'stack', style: { marginTop: '12px' } },
            h('p', { class: 'small muted', style: { margin: 0 } }, 'Claude Code 방식에서만 쓰는 보조 기능입니다. 공식 `claude auth status` 결과가 Claude.ai 구독 로그인일 때만, 설정·관리 정책에 API 키 주입이 없을 때만 동작하고, 실행 중 인증 오류·사용량 한도·과금 안내가 보이면 즉시 중단합니다. 실제 계정 검증 전이라 지금은 켤 수 없습니다. ChatGPT Work 방식에는 영향이 없습니다.'),
            h('ul', { class: 'check-list' }, s.ai.checks.map(c => h('li', {}, h('span', { class: `ic ${c.ok ? 'ok' : 'no'}` }, c.ok ? '✓' : '•'),
              h('div', {}, h('div', {}, c.label), h('div', { class: 'small muted' }, c.detail))))),
            h('label', { class: 'small' }, 'CLI 경로 (자동으로 못 찾을 때만)', h('input', { class: 'field', value: st.cli_path, placeholder: 'C:\\Users\\...\\claude.exe', onchange: (e) => save({ cli_path: e.target.value.trim() }) })),
            h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: st.cli_extra_usage_confirmed, onchange: (e) => save({ cli_extra_usage_confirmed: e.target.checked }) }),
              'claude.ai 설정에서 추가 사용량·자동 충전이 꺼져 있음을 직접 확인했습니다'),
            h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: st.cli_enabled, disabled: !s.ai.verified_live, onchange: async (e) => {
              if (e.target.checked && !await confirmDialog('CLI 자동 실행 켜기', '이 PC의 Claude Code CLI를 실행해 구독 사용량을 사용합니다.\nAPI 키 환경변수는 제거하고, 설정 파일의 API 키 주입·Console 로그인이 보이면 실행하지 않습니다.\n계정의 추가 사용량 설정은 앱이 확인할 수 없습니다. 켤까요?', '켜기')) { e.target.checked = false; return; }
              save({ cli_enabled: e.target.checked });
            } }), 'CLI 자동 실행 사용' + (s.ai.verified_live ? '' : ' (실제 계정 인증 검증 전이라 켤 수 없음)'))))),
      h('div', { class: 'stack' },
        h('div', { class: 'panel stack' },
          h('div', { class: 'panel-title' }, h('h2', {}, '임시 자료'), h('span', { class: `chip ${temp.total ? 'warn' : 'ok'}` }, temp.total ? fmtSize(temp.total) : '없음')),
          h('p', { class: 'small muted', style: { margin: 0 } }, temp.jobs.length
            ? `임시 사진·제작 자료가 남은 작업 ${temp.jobs.length}개` + (temp.orphans.length ? ` · 작업 목록에 없는 임시 폴더 ${temp.orphans.length}개` : '')
            : '임시 사진·제작 자료가 남은 작업이 없습니다.'),
          h('a', { class: 'btn sm', href: '#/storage', style: { alignSelf: 'flex-start' } }, '제작 공간 관리에서 확인·정리'),
          temp.legacy ? h('div', { class: 'callout small' }, `1차 버전 작업 폴더가 남아 있습니다: ${temp.legacy.path} (${fmtSize(temp.legacy.bytes)}). 필요한 결과를 옮긴 뒤 직접 삭제하세요.`) : null,
          h('p', { class: 'small muted', style: { margin: 0 } }, `임시 폴더: ${s.work_dir}`)),
        h('div', { class: 'panel stack' },
          h('h3', { style: { margin: 0 } }, '필수 자료 점검'),
          ...setup.map(c => h('div', { class: 'small' }, h('strong', {}, c.name), ' ',
            h('span', { class: `chip ${c.ok ? 'ok' : 'warn'}` }, c.ok ? '모두 있음' : '빠진 자료 있음'),
            c.ok ? null : h('ul', { style: { margin: '4px 0 0', paddingLeft: '18px' } }, c.items.filter(i => !i.ok).map(i => h('li', {}, `${i.label} 없음 → ${i.fallback}`))))),
          setup.every(c => c.ok) ? null : h('p', { class: 'small muted', style: { margin: 0 } }, 'references 폴더는 개인 자료라 Git에 올리지 않습니다. 새 PC에서는 원본 references 폴더를 프로젝트 폴더에 복사하세요.')),
        h('div', { class: 'panel' }, h('h3', {}, '실행 환경'),
          h('dl', { class: 'kv' },
            h('dt', {}, '주소'), h('dd', {}, location.origin + ' (이 PC 전용)'),
            h('dt', {}, '데이터 폴더'), h('dd', { style: { wordBreak: 'break-all' } }, s.data_dir),
            h('dt', {}, '버전'), h('dd', {}, s.version ? `v${s.version}` : '-'),
            h('dt', {}, 'Python'), h('dd', {}, s.python),
            h('dt', {}, 'FFmpeg'), h('dd', { style: { wordBreak: 'break-all' } }, s.ffmpeg || '찾을 수 없음 (GIF 기능 사용 불가)'))),
        h('div', { class: 'panel small' }, h('h3', {}, '백업'),
          h('p', { class: 'muted', style: { margin: 0 } }, '프로그램을 종료한 상태에서 data 폴더의 blog_lab.db·settings.json·results와 categories 폴더를 복사하면 작업 기록·원고·결과물·제작 기준이 보존됩니다. 임시 폴더(work)는 백업하지 않아도 됩니다.')))));
  }
  await paint();
}
