import { api } from '../api.js';
import { h, clear, add, put, toast, copyText, fmtDate, fmtSize, modal } from '../ui.js';
import { mountCodexPanel } from './codex_panel.js';
import { icon, modeArt } from '../art.js';
import { resolveMusicShort } from './job_extras.js';
import { resolveHeroMissing } from './hero_picker.js';
import { mountTopicPanel, resolveTopicMissing } from './topic_picker.js';
import { mountReusePanel, resolveReuseMissing } from './reuse_picker.js';

export const MODES = {
  codex: { label: 'Codex 자동 제작', badge: 'BETA · 기본', desc: '버튼 한 번으로 공식 Codex CLI가 이 앱 안에서 제작 자료를 읽고 원고·썸네일을 만들며, 끝나면 결과를 자동으로 가져옵니다. ChatGPT 구독 로그인만 사용합니다. 품질은 실사용 검증 중입니다.' },
  work: { label: 'ChatGPT Work', badge: '폴더 방식', desc: 'ChatGPT 데스크톱 앱의 Work가 제작 자료 폴더를 직접 읽고 원고·썸네일을 만들어 결과 폴더에 저장합니다. 기존 BLOG LAB 제작 방식 그대로입니다.' },
  claude: { label: 'Claude Code', badge: '보조', desc: '정식 Claude Code 세션에서 같은 폴더를 열어 원고를 작성합니다. 썸네일은 ChatGPT Work에 따로 요청합니다.' },
  manual: { label: '외부 AI 수동', badge: '수동', desc: '통합 프롬프트를 복사해 원하는 대화창에 붙여 넣고 사진을 직접 첨부합니다. 받은 결과를 붙여 넣거나 파일로 가져옵니다.' },
};
const KIND_LABEL = { manuscript: '원고', thumbnail: '썸네일', image: '본문 이미지', other: '기타', skip: '가져오지 않음' };

export async function renderGenerate(root, ctx) {
  let job = ctx.job;
  let mode = job.mode || 'codex';
  let pkg = null;           // 이번 화면에서 만든 회차 정보
  let state = await api.get(`/api/jobs/${job.id}/package`);
  let timer = null;
  const choices = {};       // 결과 파일별 가져오기 선택

  const modeBox = h('div', { class: 'mode-grid', role: 'radiogroup', 'aria-label': '제작 방식' });
  const prepBox = h('div', { class: 'stack' });
  const resultBox = h('div', { class: 'stack' });   // 5초마다 다시 그림(결과 폴더 목록)
  const extraBox = h('div', { class: 'stack' });    // 파일·붙여넣기 가져오기(입력 중 내용 유지)
  const sideBox = h('div', { class: 'stack' });

  function paintModes() {
    const pick = async (k) => {
      if (k === mode) return;
      mode = k;
      await api.patch(`/api/jobs/${job.id}`, { mode: k });
      paintModes(); paintPrep(); paintSide(); paintExtra(); checkResults();
    };
    const card = (k, wide = false) => {
      const m = MODES[k];
      const chk = h('span', { class: 'mc-check' }, icon('check'));
      if (wide) {
        return h('button', { class: `mode-card wide ${k === mode ? 'sel' : ''}`, role: 'radio', 'aria-checked': k === mode, onclick: () => pick(k) },
          modeArt(k), h('div', { class: 'grow' }, h('strong', {}, m.label, h('span', { class: 'chip' }, m.badge)), h('p', {}, m.desc)), chk);
      }
      return h('button', { class: `mode-card ${k === mode ? 'sel' : ''}`, role: 'radio', 'aria-checked': k === mode, onclick: () => pick(k) },
        h('div', { class: 'mc-top' }, modeArt(k), chk),
        h('strong', {}, m.label, h('span', { class: `chip ${k === 'codex' ? 'teal' : ''}` }, m.badge)),
        h('p', {}, m.desc));
    };
    put(modeBox, card('codex'), card('work'), card('claude'), card('manual', true));
  }

  async function prepare(retry = true) {
    try {
      try { pkg = await api.post(`/api/jobs/${job.id}/package`, { mode }); }
      catch (e) {
        if (e.data?.code === 'topic_missing') {  // v0.9.1: 공부일지 주제를 정한 뒤에만 다시
          if (await resolveTopicMissing(e, job.id)) return prepare(retry);
          return;
        }
        if (e.data?.code === 'reuse_selection_missing') {  // v0.9.1 FIX-03: 재사용 후보 확정·부족한 정보 답한 뒤에만 다시
          if (await resolveReuseMissing(e, job.id)) return prepare(retry);
          return;
        }
        if (e.data?.code === 'hero_missing') {  // v0.9.1: 대표사진을 고른 뒤에만 다시(고르지 않으면 시작하지 않음)
          if (await resolveHeroMissing(e, job.id)) return prepare(retry);
          return;
        }
        if (retry && await resolveMusicShort(e, job.id)) return prepare(false);  // 사용자가 처리 방법을 고른 뒤 다시
        if (e.data?.code === 'music_short') return;
        throw e;
      }
      state = await api.get(`/api/jobs/${job.id}/package`);
      job = await ctx.reload();
      toast(`제작 자료를 준비했습니다 (회차 ${pkg.run}).`, 'ok');
      paintPrep(); paintSide(); checkResults();
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  const cmd = (text) => h('div', { class: 'cmd' }, h('span', {}, text), h('button', { class: 'btn sm', onclick: () => copyText(text) }, '복사'));
  const openDir = (which) => api.post(`/api/jobs/${job.id}/open-folder`, { which }).catch(e => toast(e.message, 'error'));

  let codexStop = null;
  function paintPrep() {
    codexStop?.(); codexStop = null;
    clear(prepBox);
    if (mode === 'codex') { codexStop = mountCodexPanel(prepBox, ctx); return; }
    // 썸네일 수정 회차는 작업의 제작 방식과 달라도(Claude 작업의 썸네일 → Work) 그 회차 방식으로 안내
    const ready = state.exists && (state.mode === mode || state.kind === 'revision');
    const m = ready ? state.mode : mode;
    add(prepBox, h('div', { class: 'row between' },
      h('h2', { style: { margin: 0 } }, '제작 자료 준비'),
      h('button', { class: `btn ${ready ? '' : 'primary'}`, onclick: prepare }, ready ? '새 회차로 다시 준비 (답변·사진 변경 반영)' : '제작 자료 준비')));
    if (pkg?.blank_required?.length) {
      add(prepBox, h('div', { class: 'callout warn' }, h('strong', {}, `비어 있는 필수 질문 ${pkg.blank_required.length}개`),
        h('div', { class: 'small' }, pkg.blank_required.join(' / ')),
        h('div', { class: 'small muted' }, '비워 둔 채 진행하면 AI는 해당 내용을 지어내지 않고 메모로 남기도록 지시됩니다.')));
    }
    if (pkg?.photos?.skipped?.length) add(prepBox, h('div', { class: 'callout warn small' }, '폴더에 넣지 않은 파일: ' + pkg.photos.skipped.join(' / ')));
    if (pkg?.xlsx_note) add(prepBox, h('div', { class: 'callout small' }, pkg.xlsx_note));
    if (!ready) {
      add(prepBox, h('p', { class: 'small muted', style: { margin: 0 } },
        `${ctx.cat.name} 제작 기준·예시 원고·썸네일 예시와 레이아웃·작성한 답변(화면 + Excel)·사진 사본을 한 폴더로 묶습니다. 매번 프롬프트·Excel·사진을 첨부할 필요가 없습니다.`));
      return;
    }
    add(prepBox, h('dl', { class: 'kv' },
      h('dt', {}, '제작 자료 폴더'), h('dd', { style: { wordBreak: 'break-all' } }, h('span', {}, ctx.job.work_dir || job.work_dir), ' ',
        h('button', { class: 'btn ghost sm', onclick: () => copyText(job.work_dir) }, '경로 복사')),
      h('dt', {}, '현재 회차'), h('dd', {}, `${state.run} · ${state.kind === 'revise' ? `수정 요청(대상 ${state.targets || '?'}개)` : state.kind === 'revision' ? `${state.part}편 수정 요청` : '처음 제작'} · ${fmtDate(new Date(state.built_at * 1000).toISOString())}`),
      pkg ? h('dt', {}, '사진') : null, pkg ? h('dd', {}, `${pkg.photos.count}개 · ${fmtSize(pkg.photos.bytes)}` + (pkg.photos.resized ? ` (이번에 ${pkg.photos.resized}개 축소)` : '')) : null));

    if (m === 'work') {
      add(prepBox,
        h('ol', { class: 'steps-list' },
          h('li', {}, h('strong', {}, 'ChatGPT 데스크톱 앱을 직접 엽니다.'), h('div', { class: 'small muted' }, '왼쪽 메뉴에서 ChatGPT를 고르고 위쪽 전환에서 Work를 선택합니다.')),
          h('li', {}, h('strong', {}, '로컬 폴더로 제작 자료 폴더를 엽니다.'), h('div', { class: 'small muted' }, 'Work가 폴더 접근 권한을 물으면 이 폴더만 허용합니다. ', h('button', { class: 'btn ghost sm', onclick: () => openDir('work') }, '폴더 열기'))),
          h('li', {}, h('strong', {}, '아래 지시문을 붙여 넣어 실행합니다.'), cmd(state.instruction)),
          h('li', {}, h('strong', {}, '결과가 저장되면 아래 ‘결과 가져오기’에 나타납니다.'), h('div', { class: 'small muted' }, `저장 위치: 회차/${state.run}/결과`))),
        h('div', { class: 'callout small' },
          'BLOG LAB STUDIO는 ChatGPT를 대신 실행·조작하지 않고, Work가 아직 작업 중인지 끝났는지도 알 수 없습니다. 결과 파일이 보여도 Work 화면에서 작업이 끝났는지 확인한 뒤 가져오세요. Work가 로컬 폴더에 결과 파일을 저장하는 동작은 실제 계정으로 아직 확인하지 않았습니다. 폴더에 저장되지 않으면 대화창에서 결과를 내려받아 아래 ‘파일로 가져오기’를 사용하세요.'),
        h('p', { class: 'small muted', style: { margin: 0 } }, '회차마다 자료가 따로 있어, 새 회차를 준비해도 진행 중인 이전 회차의 자료는 바뀌지 않습니다.'));
    } else if (m === 'claude') {
      add(prepBox,
        h('ol', { class: 'steps-list' },
          h('li', {}, h('strong', {}, 'Claude 데스크톱 앱(Code) 또는 터미널 Claude Code에서 제작 자료 폴더를 엽니다.'), h('div', {}, h('button', { class: 'btn ghost sm', onclick: () => openDir('work') }, '폴더 열기'))),
          h('li', {}, h('strong', {}, '아래 문장을 붙여 넣어 실행합니다.'), cmd(state.instruction)),
          h('li', {}, h('strong', {}, 'result.md가 저장되면 아래에서 가져옵니다.'), h('div', { class: 'small muted' }, '썸네일은 ChatGPT Work(또는 Codex 자동 제작)에 따로 요청합니다.'))));
    } else {
      add(prepBox,
        h('ol', { class: 'steps-list' },
          h('li', {}, h('strong', {}, '통합 프롬프트를 복사해 대화창에 붙여 넣습니다.'), h('div', {}, h('button', { class: 'btn sm', onclick: async () => copyText(await api.get(`/api/jobs/${job.id}/package/combined`)) }, '통합 프롬프트 복사'))),
          h('li', {}, h('strong', {}, '사진과 썸네일 예시를 대화창에 첨부합니다.'), h('div', { class: 'small muted' }, '축소된 사진 사본이 제작 자료 폴더의 ‘사진’에 있습니다. ', h('button', { class: 'btn ghost sm', onclick: () => openDir('photos') }, '사진 폴더 열기'), ' ', h('button', { class: 'btn ghost sm', onclick: () => openDir('work') }, '자료 폴더 열기'))),
          h('li', {}, h('strong', {}, '받은 원고는 붙여 넣고, 썸네일·이미지는 내려받아 파일로 가져옵니다.'))));
    }
  }

  async function importScan(force = false) {
    const items = Object.entries(choices).map(([name, c]) => ({ name, action: c.action, part: c.part })).filter(i => i.action !== 'skip');
    if (!items.length) { toast('가져올 파일을 선택하세요.', 'warn'); return; }
    try {
      const r = await api.post(`/api/jobs/${job.id}/results/import`, { items, force });
      const parts = [];
      if (r.manuscripts) parts.push('원고 ' + r.manuscripts.created.map(c => `${c.part}편 v${c.version}`).join(', '));
      if (r.thumbnails.length) parts.push(`썸네일 ${r.thumbnails.length}개`);
      if (r.images.length) parts.push(`이미지 ${r.images.length}개`);
      const errs = r.manuscripts ? Object.values(r.manuscripts.reviews).reduce((a, x) => a + x.errors, 0) : 0;
      toast('가져왔습니다: ' + parts.join(' · ') + (errs ? ` · 자동 검수 오류 ${errs}건` : ''), errs ? 'warn' : 'ok', 6000);
      const sr = r.scope_review;
      if (sr?.available && (sr.outside_lines || !sr.has_selection)) {  // 원고 부분 수정: 수정 전과 비교해 범위 밖 변경 검수
        await modal('수정 전과 비교', h('div', { class: 'stack small' },
          h('p', { style: { margin: 0 } }, `바뀐 줄 ${sr.changed_lines}개` + (sr.has_selection ? ` · 고칠 부분 밖 ${sr.outside_lines}줄` : '') + '. 새 버전으로 저장되었고 이전 버전은 버전 기록에서 되돌릴 수 있습니다.'),
          h('pre', { class: 'codex-raw' }, sr.diff || '(차이 없음)')), [{ label: '확인', value: true, kind: 'primary' }]);
      }
      job = await ctx.reload();
      ctx.go('result');
    } catch (e) {
      if (/그래도 가져오기/.test(e.message)) {
        const ok = await modal('가져오기 전에 확인하세요', h('p', {}, e.message.replace(' 내용을 확인한 뒤 ‘그래도 가져오기’를 누르세요.', '')), [{ label: '취소', value: false }, { label: '그래도 가져오기', value: true, kind: 'primary' }]);
        if (ok) importScan(true);
      } else toast(e.message, 'error', 7000);
    }
  }

  async function checkResults() {
    let scan;
    try { scan = await api.get(`/api/jobs/${job.id}/results/scan`); } catch { return; }
    clear(resultBox);
    add(resultBox, h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, '결과 가져오기'),
      scan.run ? h('button', { class: 'btn ghost sm', onclick: () => openDir('run') }, '결과 폴더 열기') : null));
    if (mode !== 'manual') {
      if (scan.other_pending?.length) add(resultBox, h('div', { class: 'callout warn small' }, `이전 회차에 가져오지 않은 결과가 있습니다: ${scan.other_pending.slice(0, 5).map(f => `${f.run}/${f.name}`).join(', ')}${scan.other_pending.length > 5 ? ' …' : ''} (필요 없으면 무시해도 됩니다. 정리 전에 다시 알려드립니다.)`));
      if (scan.kind === 'revise') {  // v0.6.0 내부 수정 요청: 여기서 가져오지 않고 수정 요청 탭에서 비교·승인
        add(resultBox, h('div', { class: 'callout small' }, '이번 회차는 프로그램 안 수정 요청입니다. 결과는 바로 가져오지 않고, 결과 화면의 ‘수정 요청’ 탭에서 수정 전·후를 비교한 뒤 승인한 항목만 반영합니다.',
          h('div', { style: { marginTop: '8px' } }, h('button', { class: 'btn sm primary', onclick: () => { try { sessionStorage.setItem('bl_result_tab', 'revise'); } catch { /* 없음 */ } ctx.go('result'); } }, '수정 요청 탭으로'))));
        return;
      }
      if (scan.kind === 'revision') add(resultBox, h('p', { class: 'small muted', style: { margin: 0 } }, `이번 회차는 ${scan.part}편 ${({ manuscript: '원고', thumbnail: '썸네일', both: '원고와 썸네일' })[scan.scope] || ''} 수정 요청입니다. 다른 편·범위의 결과는 확인 후에만 가져옵니다.`));
      if (!scan.run) add(resultBox, h('p', { class: 'small muted', style: { margin: 0 } }, '제작 자료를 준비하면 이번 회차의 결과 폴더를 5초마다 확인합니다.'));
      else if (!scan.files.length) add(resultBox, h('p', { class: 'small muted', style: { margin: 0 } }, `회차/${scan.run}/결과 폴더가 아직 비어 있습니다. (5초마다 확인)`));
      else {
        const rows = scan.files.map(f => {
          const c = choices[f.name] = choices[f.name] || { action: f.imported ? 'skip' : (f.kind === 'other' ? 'skip' : f.kind), part: f.part || 1 };
          const kinds = f.kind === 'manuscript' ? ['manuscript', 'skip'] : f.kind === 'other' ? ['skip'] : ['thumbnail', 'image', 'skip'];
          return h('div', { class: 'res-row' },
            ['thumbnail', 'image'].includes(f.kind) ? h('img', { src: `/api/jobs/${job.id}/results/file?name=${encodeURIComponent(f.name)}&t=${f.mtime}`, alt: '' }) : h('div', { class: 'res-ic' }, f.kind === 'manuscript' ? '원고' : '파일'),
            h('div', { class: 'grow' },
              h('div', { style: { wordBreak: 'break-all' } }, f.name, f.imported ? h('span', { class: 'chip ok', style: { marginLeft: '6px' } }, '가져옴') : null),
              h('div', { class: 'small muted' }, `${fmtSize(f.size)} · ${fmtDate(new Date(f.mtime * 1000).toISOString())}` + (f.posts ? ` · ${f.posts.map(p => p + '편').join(', ')}` : '')),
              f.kind === 'manuscript' && !f.run_ok ? h('div', { class: 'small', style: { color: 'var(--warn)' } }, `회차 표식이 다릅니다(${f.run_found || '없음'}) — 이전 결과일 수 있습니다.`) : null,
              f.part_mismatch ? h('div', { class: 'small', style: { color: 'var(--warn)' } }, '수정 요청한 편·범위와 다른 결과입니다.') : null,
              f.changed_after_import ? h('div', { class: 'small muted' }, '가져온 뒤 파일이 바뀌었습니다.') : null),
            h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '가져오기 종류', onchange: (e) => { c.action = e.target.value; } },
              kinds.map(k => h('option', { value: k, selected: c.action === k }, KIND_LABEL[k]))),
            f.kind !== 'manuscript' ? h('label', { class: 'check small' }, '편', h('input', { type: 'number', min: 1, max: 20, value: c.part, style: { width: '52px' }, onchange: (e) => { c.part = Number(e.target.value) || 1; } })) : null);
        });
        add(resultBox, h('div', { class: 'res-list' }, rows), h('button', { class: 'btn primary', style: { alignSelf: 'flex-start' }, onclick: () => importScan(false) }, '선택한 결과 가져오기'));
      }
    }
  }

  // 파일로 가져오기 · 붙여 넣기 (모든 방식 공통)
  function paintExtra() {
    const kindSel = h('select', { class: 'field', style: { width: 'auto' } }, ['thumbnail', 'image', 'manuscript'].map(k => h('option', { value: k }, KIND_LABEL[k] + (k === 'manuscript' ? ' (.md/.txt)' : ''))));
    const partIn = h('input', { class: 'field', type: 'number', min: 1, max: 20, value: 1, style: { width: '70px' } });
    const fileIn = h('input', { type: 'file', accept: '.png,.jpg,.jpeg,.webp,.md,.txt', class: 'hidden', onchange: async (e) => {
      const f = e.target.files[0]; e.target.value = '';
      if (!f) return;
      const fd = new FormData();
      fd.append('action', kindSel.value); fd.append('part', partIn.value || '1'); fd.append('file', f, f.name);
      try { await api.form(`/api/jobs/${job.id}/results/upload`, fd); toast(`${f.name}을(를) 가져왔습니다.`, 'ok'); job = await ctx.reload(); } catch (er) { toast(er.message, 'error', 7000); }
    } });
    const paste = h('textarea', { class: 'field', rows: mode === 'manual' ? 10 : 6, placeholder: '<<<POST 1>>> 로 시작하는 결과를 붙여 넣으세요. 표식이 없으면 전체를 1편 원고로 가져옵니다.' });
    const extra = h('div', { class: 'stack' },
      h('div', { class: 'row' }, h('span', { class: 'small' }, '파일로 가져오기'), kindSel, h('label', { class: 'check small' }, '편', partIn),
        h('button', { class: 'btn sm', onclick: () => fileIn.click() }, '파일 선택'), fileIn),
      paste,
      h('div', { class: 'row' }, h('button', { class: `btn ${mode === 'manual' ? 'primary' : ''}`, onclick: async () => {
        if (!paste.value.trim()) { toast('붙여 넣은 결과가 없습니다.', 'warn'); return; }
        try {
          const r = await api.post(`/api/jobs/${job.id}/import-result`, { text: paste.value, source: mode === 'manual' ? 'manual' : mode + '_paste' });
          toast('원고를 가져왔습니다: ' + r.created.map(c => `${c.part}편 v${c.version}`).join(', '), 'ok');
          if (r.created.some(c => c.unstructured)) toast('결과 형식 표식이 없어 전체를 1편 원고로 가져왔습니다.', 'warn', 6000);
          job = await ctx.reload(); ctx.go('result');
        } catch (e) { toast(e.message, 'error', 7000); }
      } }, '붙여 넣은 원고 가져오기')));
    put(extraBox, mode === 'manual' ? extra : h('details', {}, h('summary', { class: 'small', style: { cursor: 'pointer' } }, '다른 곳에 저장된 결과 가져오기 (파일 · 붙여 넣기)'), extra));
  }

  // Claude CLI 자동 실행(선택 기능, 기본 꺼짐)
  const cliBox = h('div', { class: 'stack' });
  async function pollCli() {
    const s = await api.get(`/api/jobs/${job.id}/generate-cli`);
    clear(cliBox);
    const label = { idle: '대기', running: `실행 중 (${s.elapsed || 0}초)`, done: '완료', failed: '실패', limit: '사용량 한도 — 중단', auth: '인증 오류 — 중단', billing: '과금 안내 감지 — 중단', timeout: '시간 초과', cancelled: '취소됨' }[s.state] || s.state;
    add(cliBox, h('div', { class: 'row' }, h('span', { class: `chip ${s.state === 'done' ? 'ok' : s.state === 'running' ? 'teal' : s.state === 'idle' ? '' : 'err'}` }, label),
      s.state === 'running' ? h('button', { class: 'btn sm danger', onclick: async () => { await api.post(`/api/jobs/${job.id}/generate-cli/cancel`); pollCli(); } }, '취소')
        : h('button', { class: 'btn sm', onclick: async () => { try { await api.post(`/api/jobs/${job.id}/generate-cli`); state = await api.get(`/api/jobs/${job.id}/package`); paintPrep(); pollCli(); } catch (e) { toast(e.message, 'error'); } } }, 'CLI로 실행')),
    ['limit', 'auth', 'billing'].includes(s.state) ? h('div', { class: 'callout warn small' }, '즉시 중단했습니다. 유료 API로 넘어가지 않습니다. 작업은 저장되어 있으니 원인을 해결한 뒤 다시 실행하거나 폴더 방식으로 이어가세요.') : null,
    s.log ? h('details', {}, h('summary', { class: 'small' }, '실행 기록'), h('pre', { class: 'small muted', style: { whiteSpace: 'pre-wrap' } }, s.log)) : null);
    if (s.state === 'running') setTimeout(pollCli, 3000); else checkResults();
  }

  async function paintSide() {
    clear(sideBox);
    const ms = job.media || [];
    const used = ms.filter(m => !m.excluded);
    const photos = used.filter(m => m.kind === 'image').length;
    const videos = used.filter(m => m.kind === 'video').length;
    const gifs = used.filter(m => m.kind === 'gif').length;
    const answers = Object.keys(job.answers || {}).length;
    let mus = null;
    try { mus = await api.get(`/api/jobs/${job.id}/music`); } catch { /* 음악 목록 없음 */ }
    const songs = mus ? mus.parts.filter(p => p.music).length : 0;
    add(sideBox, h('div', { class: 'panel stack small' },
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h3', {}, 'AI에 전달되는 자료')),
      h('ul', { class: 'info-list' },
        h('li', {}, icon('book'), h('span', {}, h('b', {}, ctx.cat.name), ' 제작 기준·예시 원고·썸네일 예시')),
        h('li', {}, icon('pen'), h('span', {}, '질문지 답변 ', h('b', {}, answers), '개(빈칸 제외)')),
        h('li', {}, icon('image'), h('span', {}, '사진 ', h('b', {}, photos), '장',
          videos ? [' · 영상 ', h('b', {}, videos), '개'] : '',
          gifs ? [' · GIF ', h('b', {}, gifs), '개(만든 구간 정보 포함)'] : '',
          ms.length - used.length ? h('span', { class: 'faint' }, ` · 제외 ${ms.length - used.length}`) : '')),
        h('li', {}, icon('music'), h('span', {}, songs ? ['추천곡 ', h('b', {}, songs), '편 지정(다른 곡으로 바꾸지 말라고 지시)']
          : (mus && mus.library ? '추천곡: 제작 자료 준비 때 음악 목록에서 배정' : '추천곡: 질문지 답변·제작 기준대로')))),
      h('p', { class: 'muted', style: { margin: 0 } }, mode === 'codex'
        ? 'Codex는 ChatGPT 구독 로그인으로 실행되며, 위 자료와 사진을 OpenAI 서버로 보내 처리합니다. 사진은 이번 회차 폴더에 읽기 전용 사본으로 넣어 원본이 바뀌지 않게 합니다.'
        : mode === 'work'
          ? '공식 도움말: Work를 로컬에서 실행해도 메시지·작업 맥락은 클라우드에 저장될 수 있습니다. ChatGPT 라이브러리에 남는 파일은 이 앱이 지울 수 없으니 ChatGPT에서 직접 확인하세요.'
          : mode === 'claude' ? '실행하는 Claude Code 세션이 위 자료를 Anthropic 서버로 보내 처리합니다.' : '붙여 넣고 첨부한 자료는 사용하는 대화 서비스로 전송됩니다.')));
    if (mode === 'claude') {
      const ai = await api.get('/api/ai/status');
      add(sideBox, h('div', { class: 'panel stack' }, h('h3', {}, 'CLI 자동 실행 (선택)'),
        ai.ready ? cliBox : h('div', { class: 'small muted' }, '꺼져 있습니다(기본). 설정의 고급 항목에서 점검·사용 설정을 모두 마쳐야 동작하며, 실제 계정으로는 아직 검증하지 않은 기능입니다.')));
      if (ai.ready) pollCli();
    }
    add(sideBox, h('div', { class: 'row nowrap' },
      h('button', { class: 'btn', onclick: () => ctx.go('media') }, '이전'),
      h('button', { class: 'btn primary grow', onclick: () => ctx.go('result') }, '다음: 결과·검수')));
    const hist = (job.extra?.codex_runs || []).slice(-1)[0];
    const RS = { done: '완료', partial: '부분 완료', review: '검수 필요', failed: '실패', cancelled: '취소' };
    add(sideBox, h('div', { class: 'panel stack small' },
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h3', {}, '작업 현황')),
      h('dl', { class: 'kv' },
        h('dt', {}, '상태'), h('dd', {}, job.status_label),
        h('dt', {}, '원고'), h('dd', {}, job.drafts.length ? `${job.drafts.length}편` : '아직 없음'),
        h('dt', {}, '썸네일'), h('dd', {}, Object.keys(job.thumbnails || {}).length ? `${Object.keys(job.thumbnails).length}개` : '아직 없음'),
        hist ? h('dt', {}, '최근 Codex') : null,
        hist ? h('dd', {}, `${RS[hist.state] || hist.state} · ${fmtDate(new Date(hist.ended * 1000).toISOString())}`) : null)),
    h('div', { class: 'panel stack small' },
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h3', {}, '작업 팁')),
      h('p', { class: 'tip', style: { margin: 0 } }, mode === 'codex'
        ? '실행 중에도 다른 화면으로 이동할 수 있습니다. 끝나면 화면 오른쪽 위에 완료 알림이 뜹니다.'
        : '새 회차를 준비해도 진행 중인 이전 회차의 자료는 바뀌지 않습니다.')));
  }

  const topicBox = h('div', { class: 'panel stack hidden' });  // v0.9.1 FIX-01: 공부일지만(제작 전 주제 정하기)
  mountTopicPanel(topicBox, job.id);
  const reuseBox = h('div', { class: 'panel stack hidden' });  // v0.9.1 FIX-03: 재사용(후보 선택 방식)만
  if (ctx.cat.id === 'reuse') mountReusePanel(reuseBox, job.id);
  root.append(h('div', { class: 'split' },
    h('div', { class: 'stack' },
      topicBox, reuseBox,
      h('div', { class: 'panel stack' }, h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h2', {}, '제작 방식'), h('span', { class: 'small muted' }, '작업마다 바꿀 수 있습니다 · 유료 방식으로 자동 전환하지 않음')), modeBox),
      h('div', { class: 'panel stack' }, prepBox),
      h('div', { class: 'panel stack' }, resultBox, extraBox)),
    h('div', { class: 'sticky side-panel' }, sideBox)));
  paintModes(); paintPrep(); paintSide(); paintExtra();
  await checkResults();
  timer = setInterval(() => { if (mode !== 'manual' && !document.querySelector('.res-list select:focus')) checkResults(); }, 5000);
  return () => { clearInterval(timer); codexStop?.(); };
}
