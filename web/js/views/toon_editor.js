// v1.0.0 인스타툰 — 목록·편집기. 왼쪽 페이지 목록 / 가운데 미리보기(4:5·모바일·전체) / 오른쪽 장면·캡션·자연어 수정.
// 직접 편집은 AI 0회: 저장하면 바뀐 페이지(와 번호 표기 페이지)만 다시 그려 새 판본. 이전 판본은 그대로(되살리기 가능).
// AI(Codex)는 ‘자동 제작’과 ‘자연어 수정’ 버튼을 눌렀을 때만 — 수정 결과는 후보로 먼저 보여 주고 ‘적용’해야 새 판본.
import { api, download } from '../api.js';
import { h, put, toast, modal, confirmDialog, fmtDate, copyText, debounce } from '../ui.js';
import { icon, emptyArt } from '../art.js';
import { aiPicker, pickerOk, errText } from './ai_choice.js';

const TSTATE = { review: ['검수 필요', 'warn'], needs_asset: ['에셋 필요', 'err'], error: ['고칠 곳 있음', 'err'], complete: ['완성 확정', 'ok'] };
const CSTATE = { draft: ['기획', ''], doing: ['제작 중', 'warn'], made: ['완성', 'teal'], posted: ['게시 완료', 'ok'] };
const KIND = { create: 'AI 제작', edit: '직접 편집', ai_patch: '자연어 수정', asset: '에셋', rerender: '다시 그리기', restore: '되살리기', import: '가져오기' };
const LTYPE = { text: '글자', bubble: '말풍선', actor: '캐릭터', photo: '사진', rect: '네모', ellipse: '원', polygon: '도형', line: '선' };
const STAGE = { preparing: '준비', codex: 'Codex 작성 중', validating: '구조 확인', rendering: '그리는 중' };
const clone = (o) => JSON.parse(JSON.stringify(o));
const chip = (pair) => (pair ? h('span', { class: `chip ${pair[1]}` }, pair[0]) : null);

// ───────────────────────── 목록
export async function renderToonList(view, query = {}) {
  if (query.material) {
    const mid = Number(query.material);
    const ex = (await api.get(`/api/toon?material_id=${mid}`)).items;
    if (ex.length) { location.hash = `#/instatoon/${ex[0].id}`; return; }
    const c = await api.post('/api/toon', { material_id: mid });
    location.hash = `#/instatoon/${c.id}`;
    return;
  }
  const box = h('div');
  async function load() {
    const items = (await api.get('/api/toon')).items;
    if (!items.length) {
      put(box, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '아직 인스타툰이 없습니다'),
        h('p', {}, '소재 보관함에서 인스타툰 대상 소재의 ‘인스타툰 제작’을 누르거나, 여기서 새로 만드세요.'),
        h('button', { class: 'btn primary', onclick: () => create() }, '새 인스타툰')));
      return;
    }
    put(box, h('div', { class: 'mat-list' }, items.map(c => h('article', { class: 'mat-card' },
      h('div', { class: 'row between nowrap' }, h('strong', { class: 'mat-title' }, c.title),
        h('span', { class: 'row', style: { gap: '6px' } }, chip(CSTATE[c.state]), c.version ? chip(TSTATE[c.toon_state]) : h('span', { class: 'chip' }, '제작 전'))),
      h('div', { class: 'small muted' }, c.version ? `판본 v${String(c.version).padStart(3, '0')}` : '아직 만든 판본 없음',
        c.running ? ' · AI 작업 중' : '', c.error ? ` · 마지막 작업 실패: ${c.error.slice(0, 60)}` : '',
        c.platforms?.instagram ? ` · 게시 v${String(c.platforms.instagram.version).padStart(3, '0')}` : ''),
      h('div', { class: 'row mat-meta' }, h('span', { class: 'grow' }), h('span', { class: 'small faint num' }, `수정 ${fmtDate(c.updated_at).slice(2, 10)}`),
        h('a', { class: 'btn sm primary', href: `#/instatoon/${c.id}` }, '열기'))))));
  }
  async function create() {
    let mats = [];
    try { mats = (await api.get('/api/materials?target=instatoon')).items; } catch { /* 소재 없이 */ }
    const mat = h('select', { class: 'field' }, h('option', { value: '' }, '소재 없이(제목만)'), mats.map(m => h('option', { value: m.id }, m.title)));
    const title = h('input', { class: 'field', maxlength: 80, placeholder: '제목(소재를 고르면 비워도 됨)' });
    const ok = await modal('새 인스타툰', h('div', { class: 'stack' },
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '소재'), mat),
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '제목'), title),
      h('p', { class: 'small muted', style: { margin: 0 } }, '만든 뒤 편집기에서 ‘자동 제작’을 누르면 Codex(기존 구독)가 장면을 짜고, 그림은 이 PC에서 그립니다.')),
    [{ label: '취소', value: false }, { label: '만들기', value: true, kind: 'primary' }]);
    if (!ok) return;
    try {
      const c = await api.post('/api/toon', { material_id: mat.value ? Number(mat.value) : null, title: title.value });
      location.hash = `#/instatoon/${c.id}`;
    } catch (e) { toast(errText(e), 'error'); }
  }
  view.append(h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, '인스타툰'), h('p', {}, '아래툰 캐릭터·실제 사진으로 만드는 1080×1350 인스타툰. 자동 게시는 없습니다 — 완성 후 직접 올리고 기록만 남깁니다.')),
    h('div', { class: 'row' }, h('a', { class: 'btn ghost', href: '#/materials' }, icon('bookmark'), '소재 보관함'),
      h('button', { class: 'btn primary', onclick: () => create() }, '새 인스타툰'))), box);
  await load();
}

// ───────────────────────── 편집기
export async function renderToonEditor(view, cid) {
  let data = null;
  let doc = null;
  let base = null;
  let viewVersion = null;  // 이전 판본 보기(편집 불가)
  let dirty = false;
  let sel = null;
  let mode = 'page';  // page | mobile | all
  let tab = 'scene';
  let detail = false;
  let poll = null;
  const live = {};  // page_id → { image, issues }
  const root = h('div', { class: 'toon-root' });

  async function load(version = null) {
    data = await api.get(`/api/toon/${cid}${version ? `?version=${version}` : ''}`);
    viewVersion = version && data.version !== data.versions[0]?.version ? data.version : null;
    doc = data.doc ? clone(data.doc) : null;
    base = data.versions[0]?.version ?? null;
    dirty = false;
    Object.keys(live).forEach(k => delete live[k]);
    if (!doc || !doc.pages.some(p => p.page_id === sel)) sel = doc?.pages[0]?.page_id || null;
    draw();
    const t = data.content.task;
    clearTimeout(poll);
    if (t && t.state === 'running') poll = setTimeout(watch, 1500);
  }

  async function watch() {
    try {
      const r = await api.get(`/api/toon/${cid}/task`);
      if (r.task?.state === 'running') { data.content.task = r.task; drawHead(); poll = setTimeout(watch, 1500); return; }
      if (r.task?.state === 'done') toast(r.task.message || '끝났습니다.', 'ok', 6000);
      else if (r.task) toast(r.task.message || '작업이 끝나지 않았습니다.', 'error', 9000);
      await load();
    } catch (e) { toast(e.message, 'error'); }
  }

  const page = () => doc?.pages.find(p => p.page_id === sel) || null;
  const man = () => data.manifest;
  const mrow = (pid) => man()?.pages.find(p => p.page_id === pid);
  const imgUrl = (pid) => {
    const r = mrow(pid);
    return r && r.file ? `/api/toon/${cid}/v/${data.version}/${r.file}` : null;
  };
  const touch = (pid = sel) => {
    if (viewVersion) return;
    dirty = true;
    if (pid) refreshPreview(pid);
    drawHead();
    drawList();
  };
  const refreshPreview = debounce(async (pid) => {
    try {
      const r = await api.post(`/api/toon/${cid}/preview`, { doc, page_id: pid, scale: 0.5 });
      live[pid] = r;
    } catch (e) { live[pid] = { image: '', issues: [{ level: 'error', message: errText(e) }] }; }
    if (pid === sel) drawCenter();
    drawList();
  }, 450);

  // ── 머리(상태·버튼·작업·후보·에셋 요청)
  const head = h('div');
  const banners = h('div', { class: 'stack' });
  function drawHead() {
    const c = data.content;
    const t = c.task;
    const running = t && t.state === 'running';
    const vsel = data.versions.length ? h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '판본', onchange: async (e) => {
      if (dirty && !await confirmDialog('판본 바꾸기', '저장하지 않은 변경이 있습니다. 버리고 다른 판본을 볼까요?', '버리기', true)) { e.target.value = String(data.version); return; }
      load(Number(e.target.value) === base ? null : Number(e.target.value));
    } }, data.versions.map(v => h('option', { value: v.version, selected: v.version === data.version },
      `v${String(v.version).padStart(3, '0')} · ${KIND[v.kind] || v.kind} · ${fmtDate(v.created_at).slice(5, 16)}${v.state === 'complete' ? ' · 완성' : ''}`))) : null;
    put(head, h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, c.title, ' ', chip(CSTATE[c.state]), ' ', data.version ? chip(TSTATE[man()?.state]) : null),
        h('p', {}, data.material ? h('span', {}, '소재: ', h('a', { href: '#/materials' }, data.material.title), ' · ') : null,
          data.dir ? h('span', { class: 'small faint' }, `출력 폴더 ${data.dir}`) : '아직 만든 판본이 없습니다.')),
      h('div', { class: 'row' }, vsel,
        dirty ? h('span', { class: 'chip warn' }, '저장 안 됨') : null,
        dirty ? h('button', { class: 'btn ghost sm', onclick: async () => { if (await confirmDialog('변경 버리기', '저장하지 않은 변경을 버릴까요?', '버리기', true)) load(); } }, '변경 버리기') : null,
        doc && !viewVersion ? h('button', { class: 'btn primary sm', disabled: !dirty || running, onclick: save }, '저장(새 판본)') : null,
        viewVersion ? h('button', { class: 'btn sm primary', onclick: restore }, `v${String(viewVersion).padStart(3, '0')} 되살리기`) : null,
        h('button', { class: 'btn sm', disabled: running, onclick: () => startCreate(!!data.version) }, icon('spark'), data.version ? '새 버전으로 다시 제작' : '자동 제작'),
        data.version ? h('button', { class: 'btn ghost sm', onclick: () => download(`/api/toon/${cid}/export${viewVersion ? `?version=${viewVersion}` : ''}`) }, 'ZIP') : null,
        data.version && !viewVersion ? moreMenu() : null)));
    const bs = [];
    if (running) {
      bs.push(h('div', { class: 'callout stack tight' }, h('div', { class: 'row' }, h('span', { class: 'spin' }),
        h('strong', {}, `${t.label} — ${STAGE[t.stage] || t.stage}`), h('span', { class: 'small muted num' }, `${t.elapsed}초`), h('span', { class: 'grow' }),
        h('button', { class: 'btn ghost sm', onclick: async () => { await api.post(`/api/toon/${cid}/cancel`); toast('취소를 요청했습니다.', 'info'); } }, '취소')),
        h('div', { class: 'small muted' }, 'Codex(기존 구독)가 장면 JSON을 쓰고, 그림은 이 PC에서 그립니다. 자동 재시도는 없습니다.')));
    } else if (c.error) {
      bs.push(h('div', { class: 'callout err stack tight' }, h('strong', {}, '마지막 AI 작업이 반영되지 않았습니다(이전 판본 그대로)'), h('div', { class: 'small' }, c.error),
        (data.problems || []).length ? h('ul', { class: 'small' }, data.problems.slice(0, 8).map(p => h('li', {}, p))) : null));
    }
    if (data.candidate && !viewVersion) bs.push(candidateBox(data.candidate));
    const reqs = (doc?.asset_requests || []).filter(r => r.status === 'open' || r.status === 'uploaded');
    if (reqs.length && !viewVersion) bs.push(requestsBox(reqs));
    if (man()?.checks?.length) bs.push(h('div', { class: 'callout warn small' }, man().checks.join(' ')));
    if (data.version && man()?.state === 'review' && c.state !== 'made' && c.state !== 'posted' && !viewVersion) {
      bs.push(h('div', { class: 'callout small row' }, h('span', { class: 'grow' }, '모든 페이지를 그렸고 자동 검사에 걸린 곳이 없습니다. 모바일·전체 미리보기로 화자·줄바꿈·크롭을 직접 확인한 뒤 완성으로 확정하세요(자동 검사는 시각 검수를 대신하지 않습니다).'),
        h('button', { class: 'btn sm primary', disabled: dirty, onclick: complete }, '완성 확정')));
    }
    put(banners, ...bs);
  }

  function moreMenu() {
    const c = data.content;
    const sel2 = h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '더 보기', onchange: async (e) => {
      const v = e.target.value;
      e.target.value = '';
      if (v === 'rerender') rerender();
      if (v === 'uncomplete') { try { await api.post(`/api/toon/${cid}/complete`, { undo: true }); load(); } catch (er) { toast(errText(er), 'error'); } }
      if (v === 'publish') publish();
      if (v === 'unpublish') { try { await api.post(`/api/toon/${cid}/publish`, { posted: false }); toast('미게시로 돌렸습니다.', 'ok'); load(); } catch (er) { toast(errText(er), 'error'); } }
    } }, h('option', { value: '' }, '더 보기…'), h('option', { value: 'rerender' }, '전체 다시 그리기(새 판본)'),
      c.state === 'made' || c.state === 'posted' ? h('option', { value: 'uncomplete' }, '완성 확정 취소') : null,
      c.state === 'posted' ? h('option', { value: 'unpublish' }, '미게시로 돌리기') : h('option', { value: 'publish' }, '게시 완료 기록…'));
    return sel2;
  }

  function candidateBox(cd) {
    const cm = cd.manifest;
    const changedPages = cm.pages.filter(p => cd.changed.includes(p.page_id));
    return h('div', { class: 'callout stack' },
      h('div', { class: 'row' }, h('strong', { class: 'grow' }, '자연어 수정 후보 — 적용해야 새 판본이 됩니다'),
        h('button', { class: 'btn ghost sm', onclick: async () => { await api.del(`/api/toon/${cid}/candidate`); toast('후보를 버렸습니다.', 'info'); load(); } }, '버리기'),
        h('button', { class: 'btn primary sm', disabled: dirty, title: dirty ? '저장하지 않은 직접 편집이 있으면 먼저 저장하거나 버리세요' : '', onclick: async () => {
          try { const r = await api.post(`/api/toon/${cid}/candidate/accept`); toast(`v${String(r.version).padStart(3, '0')}로 적용했습니다.`, 'ok'); load(); } catch (e) { toast(errText(e), 'error', 9000); load(); }
        } }, '적용')),
      h('div', { class: 'small muted' }, `요청: ${cd.instruction}`, cd.summary ? ` · AI 메모: ${cd.summary}` : ''),
      cd.notes.length ? h('ul', { class: 'small' }, cd.notes.map(n => h('li', {}, n))) : null,
      h('div', { class: 'toon-cand' }, changedPages.map(p => h('figure', {},
        h('div', { class: 'row', style: { gap: '6px' } },
          imgUrl(p.page_id) ? h('img', { src: imgUrl(p.page_id), alt: `${p.page_id} 지금`, loading: 'lazy' }) : h('div', { class: 'toon-ph' }, '지금 없음'),
          p.file ? h('img', { src: `/api/toon/${cid}/candidate/${p.file}?t=${Date.now()}`, alt: `${p.page_id} 후보` }) : h('div', { class: 'toon-ph' }, '그리지 못함')),
        h('figcaption', { class: 'small' }, `${p.page_id} · 지금 → 후보`, p.issues?.length ? ` · ${p.issues.map(i => i.message).join(' / ')}` : '')))),
      cd.changed.includes('caption') ? h('div', { class: 'small' }, '캡션·태그도 바뀝니다.') : null);
  }

  function requestsBox(reqs) {
    return h('div', { class: 'callout err stack' },
      h('strong', {}, `새 에셋이 필요한 곳 ${reqs.length}개 — 그 페이지는 에셋이 준비될 때까지 그리지 않습니다`),
      h('div', { class: 'small muted' }, '이 프로그램에는 이미지 자동 생성 기능이 없습니다(구독 안에서 공식 지원되는 생성 경로를 확인하지 못함). 기존 에셋으로 대신하거나, ChatGPT 등에서 직접 만든 PNG를 올려 주세요. 올린 이미지는 후보로만 두고, 작품 사용 승인과 ARAETOON 공식 등록은 따로 정합니다.'),
      reqs.map(r => {
        const file = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp', style: { display: 'none' }, onchange: async () => {
          if (!file.files[0]) return;
          const fd = new FormData();
          fd.append('file', file.files[0]);
          try { const m = await api.form(`/api/toon/${cid}/requests/${r.id}/upload`, fd); toast('후보로 올렸습니다. 확인 후 승인하세요.', 'ok'); if (m.checks.length) toast(m.checks.join(' '), 'warn', 9000); load(); } catch (e) { toast(errText(e), 'error'); }
        } });
        const pend = (data.pending || []).filter(p => p.request_id === r.id);
        return h('div', { class: 'toon-req stack tight' },
          h('div', {}, h('strong', {}, r.purpose || r.key), ` · ${r.pages.map(pid => { const i = doc.pages.findIndex(p => p.page_id === pid); return i < 0 ? pid : i === 0 ? '표지' : `${i + 1}장`; }).join(', ') || '페이지 없음'}`, r.reusable ? h('span', { class: 'chip', style: { marginLeft: '6px' } }, '다시 쓸 만함') : null),
          h('div', { class: 'small' }, `모습: ${r.look || '-'} · 규격: ${r.spec || '-'}`), r.reason ? h('div', { class: 'small muted' }, `이유: ${r.reason}`) : null,
          r.candidates.length ? h('div', { class: 'stack tight' }, h('span', { class: 'small muted' }, '기존 에셋으로 대신하기(생성 없음):'),
            h('div', { class: 'toon-assets' }, r.candidates.map(k => h('button', { class: 'toon-asset', title: k, onclick: async () => {
              if (!await confirmDialog('기존 에셋으로 대신', `‘${k}’로 이 자리를 채울까요? 새 판본으로 저장됩니다.`, '바꾸기')) return;
              try { await api.post(`/api/toon/${cid}/requests/${r.id}/use`, { key: k }); load(); } catch (e) { toast(errText(e), 'error'); }
            } }, h('img', { src: `/api/toon/assets/file?key=${encodeURIComponent(k)}`, alt: k, loading: 'lazy' }), h('span', {}, k))))) : null,
          h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => file.click() }, '직접 만든 이미지 올리기'), file,
            h('button', { class: 'btn ghost sm', onclick: async () => {
              if (!await confirmDialog('요청 취소', '이 자리를 쓰는 레이어를 장면에서 뺍니다(새 판본, 이전 판본 그대로).', '빼기', true)) return;
              try { await api.post(`/api/toon/${cid}/requests/${r.id}/drop`); load(); } catch (e) { toast(errText(e), 'error'); }
            } }, '요청 취소')),
          pend.map(pendingRow));
      }));
  }

  function pendingRow(m) {
    return h('div', { class: 'row toon-pend' },
      h('img', { src: `/api/toon/pending/${m.id}/file`, alt: '후보' }),
      h('div', { class: 'grow small stack tight' }, h('span', {}, `${m.filename || '이미지'} · ${m.info.w}×${m.info.h}${m.info.alpha ? ' · 투명' : ''}`),
        m.checks.length ? h('span', { class: 'chip warn' }, m.checks.join(' ')) : null,
        h('span', { class: 'muted' }, { pending: '후보(아직 어디에도 안 씀)', approved_work: '이 작품에서 사용 중', registered: `ARAETOON 등록됨(${m.registered?.key})` }[m.state] || m.state)),
      m.state === 'pending' ? h('button', { class: 'btn sm primary', onclick: async () => {
        if (!await confirmDialog('작품 사용 승인', '이 이미지를 이 인스타툰에서만 씁니다. ARAETOON 공식 라이브러리에는 등록하지 않습니다.', '승인')) return;
        try { await api.post(`/api/toon/pending/${m.id}/approve`); toast('승인했습니다. 그 페이지를 다시 그렸습니다.', 'ok'); load(); } catch (e) { toast(errText(e), 'error'); }
      } }, '작품에 사용 승인') : null,
      m.state === 'approved_work' ? h('button', { class: 'btn sm', onclick: () => register(m) }, 'ARAETOON 공식 등록…') : null);
  }

  async function register(m) {
    const f = (ph) => h('input', { class: 'field', placeholder: ph });
    const key = f('에셋 키(영문 소문자·숫자·밑줄, 예: arae_umbrella_run)');
    const ch = h('select', { class: 'field' }, ['', '아래', '요래', '그래', '몰래'].map(c => h('option', { value: c }, c || '캐릭터 없음(배경·소품)')));
    const emo = f('감정(예: 기쁨)');
    const act = f('행동(예: 우산 들고 걷기)');
    const kw = f('검색어(띄어쓰기로)');
    const agree = h('input', { type: 'checkbox' });
    const ok = await modal('ARAETOON 공식 라이브러리 등록', h('div', { class: 'stack' },
      h('div', { class: 'callout warn small' }, 'ARAETOON 폴더에 파일을 복사하고 캐릭터 인덱스(asset_catalog.json)에 한 줄을 추가합니다. 인덱스는 먼저 앱 데이터에 백업하고, 같은 이름이 있으면 등록하지 않습니다. 등록 후 다른 작품에서도 검색해 쓸 수 있습니다.'),
      key, ch, emo, act, kw, h('label', { class: 'check small' }, agree, '공식 등록을 승인합니다')),
    [{ label: '취소', value: false }, { label: '등록', value: true, kind: 'primary' }]);
    if (!ok) return;
    if (!agree.checked) { toast('승인 확인란을 체크해야 등록합니다.', 'warn'); return; }
    try {
      const r = await api.post(`/api/toon/pending/${m.id}/register`, { confirm: true, key: key.value.trim(), character: ch.value, emotion: emo.value, action: act.value, keywords: kw.value });
      toast(`등록했습니다: ${r.registered.path}`, 'ok', 8000);
      load();
    } catch (e) { toast(errText(e), 'error', 9000); }
  }

  // ── 왼쪽 페이지 목록
  const list = h('aside', { class: 'toon-list', 'aria-label': '페이지' });
  function drawList() {
    if (!doc) { put(list); return; }
    let dragFrom = null;
    put(list, doc.pages.map((p, i) => {
      const lv = live[p.page_id];
      const r = mrow(p.page_id);
      const src = lv?.image || imgUrl(p.page_id);
      const bad = (lv?.issues || r?.issues || []).some(x => x.level === 'error') || r?.state === 'needs_asset';
      return h('button', { class: `toon-thumb${p.page_id === sel ? ' on' : ''}${bad ? ' bad' : ''}`, draggable: !viewVersion, 'aria-label': `${i + 1}장 ${p.label || ''}`,
        onclick: () => { sel = p.page_id; drawList(); drawCenter(); drawSide(); },
        ondragstart: () => { dragFrom = i; }, ondragover: (e) => e.preventDefault(),
        ondrop: (e) => { e.preventDefault(); if (dragFrom === null || dragFrom === i) return; const [m] = doc.pages.splice(dragFrom, 1); doc.pages.splice(i, 0, m); touch(null); drawCenter(); } },
      src ? h('img', { src, alt: '' }) : h('div', { class: 'toon-ph' }, r?.state === 'needs_asset' ? '에셋 필요' : '그리기 전'),
      h('span', { class: 'toon-no' }, i === 0 ? '표지' : String(i + 1)), p.label && i ? h('span', { class: 'toon-lbl' }, p.label) : null);
    }), viewVersion ? null : h('div', { class: 'stack tight', style: { marginTop: '8px' } },
      h('button', { class: 'btn ghost sm', onclick: () => addPage(false) }, '+ 빈 페이지'),
      h('button', { class: 'btn ghost sm', disabled: !sel, onclick: () => addPage(true) }, '이 페이지 복제'),
      h('div', { class: 'row', style: { gap: '4px' } },
        h('button', { class: 'btn ghost sm', disabled: !sel, 'aria-label': '앞으로', onclick: () => movePage(-1) }, '▲'),
        h('button', { class: 'btn ghost sm', disabled: !sel, 'aria-label': '뒤로', onclick: () => movePage(1) }, '▼'),
        h('button', { class: 'btn ghost sm', disabled: !sel || doc.pages.length < 2, onclick: delPage }, '삭제'))));
  }
  function newPid() {
    const n = Math.max(0, ...doc.pages.map(p => Number((p.page_id.match(/\d+/) || ['0'])[0]))) + 1;
    let id = `p${String(n).padStart(2, '0')}`;
    while (doc.pages.some(p => p.page_id === id)) id += 'b';
    return id;
  }
  const newSeed = () => Math.max(740, ...doc.pages.map(p => p.seed || 0)) + 1;
  function addPage(dup) {
    const cur = page();
    const p = dup && cur ? { ...clone(cur), page_id: newPid(), seed: newSeed(), label: '' }
      : { page_id: newPid(), label: '', type: 'A', background: cur?.background || '#fbf5e8', seed: newSeed(),
        layers: [{ layer_id: 'L01', type: 'text', x: 540, y: 640, value: '새 페이지', size: 64, style: 'title', color: '#42372f', anchor: 'mm' }] };
    const at = doc.pages.findIndex(x => x.page_id === sel);
    doc.pages.splice(at + 1, 0, p);
    sel = p.page_id;
    touch(p.page_id);
    drawCenter(); drawSide();
  }
  function movePage(d) {
    const i = doc.pages.findIndex(p => p.page_id === sel);
    const j = i + d;
    if (j < 0 || j >= doc.pages.length) return;
    [doc.pages[i], doc.pages[j]] = [doc.pages[j], doc.pages[i]];
    touch(null); drawCenter();
  }
  async function delPage() {
    if (!await confirmDialog('페이지 삭제', '이 페이지를 새 판본에서 뺍니다. 이전 판본에는 그대로 남습니다.', '빼기', true)) return;
    const i = doc.pages.findIndex(p => p.page_id === sel);
    doc.pages.splice(i, 1);
    sel = doc.pages[Math.max(0, i - 1)].page_id;
    touch(null); drawCenter(); drawSide();
  }

  // ── 가운데 미리보기
  const center = h('section', { class: 'toon-center', 'aria-label': '미리보기' });
  function drawCenter() {
    if (!doc) {
      put(center, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '아직 그린 페이지가 없습니다'),
        h('p', {}, '‘자동 제작’을 누르면 Codex가 소재로 이야기·페이지를 짜고, 이 PC에서 그립니다. 필요한 에셋이 없으면 그 페이지만 ‘에셋 필요’로 남깁니다.'),
        h('button', { class: 'btn primary', onclick: () => startCreate(false) }, icon('spark'), '자동 제작')));
      return;
    }
    const modes = h('div', { class: 'seg-toggle' }, [['page', '페이지'], ['mobile', '모바일(390px)'], ['all', '전체']].map(([k, l]) =>
      h('button', { class: `tab${mode === k ? ' active' : ''}`, onclick: () => { mode = k; drawCenter(); } }, l)));
    const p = page();
    const lv = live[p?.page_id];
    const r = mrow(p?.page_id);
    const src = lv?.image || imgUrl(p?.page_id);
    const issues = lv ? lv.issues : (r?.issues || []);
    let body;
    if (mode === 'all') {
      body = h('div', { class: 'toon-all' }, doc.pages.map((q, i) => {
        const s = live[q.page_id]?.image || imgUrl(q.page_id);
        return h('figure', { onclick: () => { sel = q.page_id; mode = 'page'; draw(); } }, s ? h('img', { src: s, alt: `${i + 1}장` }) : h('div', { class: 'toon-ph' }, '그리기 전'),
          h('figcaption', { class: 'small faint' }, i === 0 ? '표지' : `${i + 1}`));
      }));
    } else {
      body = h('div', { class: mode === 'mobile' ? 'toon-phone' : 'toon-stage' },
        src ? h('img', { src, alt: `${p.page_id} 미리보기` }) : h('div', { class: 'toon-ph big' }, r?.state === 'needs_asset' ? '새 에셋이 준비되면 그립니다' : '저장하면 그립니다'));
    }
    put(center, h('div', { class: 'row between' }, modes, lv ? h('span', { class: 'chip warn' }, '저장 전 미리보기(축소)') : null), body,
      mode !== 'all' && issues.length ? h('ul', { class: 'toon-issues small' }, issues.map(i => h('li', { class: i.level === 'error' ? 'err' : 'warn' }, i.message))) : null);
  }

  // ── 오른쪽 편집
  const side = h('aside', { class: 'toon-side', 'aria-label': '편집' });
  function drawSide() {
    if (!doc) { put(side); return; }
    const tabs = h('div', { class: 'seg-toggle' }, [['scene', '장면'], ['caption', '캡션·태그'], ['ai', '자연어 수정']].map(([k, l]) =>
      h('button', { class: `tab${tab === k ? ' active' : ''}`, onclick: () => { tab = k; drawSide(); } }, l)));
    const body = tab === 'scene' ? sceneTab() : tab === 'caption' ? captionTab() : aiTab();
    put(side, tabs, viewVersion ? h('div', { class: 'callout small' }, '이전 판본을 보는 중입니다(편집 불가). 되살리면 새 판본으로 이어서 고칠 수 있습니다.') : null, body);
  }

  const num = (layer, k, opts = {}) => h('label', { class: 'toon-num' }, h('span', {}, opts.label || k),
    h('input', { class: 'field', type: 'number', value: layer[k] ?? '', step: opts.step || 1, disabled: !!viewVersion,
      onchange: (e) => { const v = Number(e.target.value); if (Number.isFinite(v)) { layer[k] = opts.step && opts.step < 1 ? v : Math.round(v); touch(); } } }));
  const boxNums = (layer, k, names) => h('div', { class: 'row', style: { gap: '4px' } }, names.map((n, i) => h('label', { class: 'toon-num' }, h('span', {}, n),
    h('input', { class: 'field', type: 'number', value: layer[k][i], disabled: !!viewVersion, onchange: (e) => { layer[k][i] = Math.round(Number(e.target.value)); touch(); } }))));
  const chk = (layer, k, label) => h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: !!layer[k], disabled: !!viewVersion, onchange: (e) => { layer[k] = e.target.checked; touch(); } }), label);
  const color = (obj, k, label) => h('label', { class: 'toon-num' }, h('span', {}, label), h('input', { type: 'color', value: (obj[k] || '#ffffff').length === 4 ? '#ffffff' : (obj[k] || '#ffffff'), disabled: !!viewVersion, onchange: (e) => { obj[k] = e.target.value; touch(); } }));

  function sceneTab() {
    const p = page();
    if (!p) return null;
    const words = p.layers.filter(l => l.type === 'text' || l.type === 'bubble');
    const actors = p.layers.filter(l => l.type === 'actor');
    const photos = p.layers.filter(l => l.type === 'photo');
    return h('div', { class: 'stack' },
      h('div', { class: 'row' }, h('label', { class: 'toon-num grow' }, h('span', {}, '페이지 이름'), h('input', { class: 'field', value: p.label || '', maxlength: 40, disabled: !!viewVersion, onchange: (e) => { p.label = e.target.value; touch(); } })),
        color(p, 'background', '배경'), h('label', { class: 'toon-num' }, h('span', {}, '유형'), h('input', { class: 'field', value: p.type || 'A', maxlength: 12, style: { width: '64px' }, disabled: !!viewVersion, onchange: (e) => { p.type = e.target.value; touch(); } }))),
      h('h3', { class: 'toon-h' }, '대사·글자'),
      words.length ? words.map(l => /\{\{(page|total)\}\}/.test(l.value) ? h('div', { class: 'small faint' }, `페이지 번호 표기 “${l.value}” — 순서·장수에 맞춰 자동으로 채웁니다(상세 편집에서 위치·크기 조정).`) : h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, `${LTYPE[l.type]}${l.speaker ? ` · ${l.speaker}` : ''}${l.style === 'title' ? ' · 제목체' : ''}`),
        h('textarea', { class: 'field', rows: Math.min(4, String(l.value).split('\n').length + 1), disabled: !!viewVersion, oninput: (e) => { l.value = e.target.value; touch(); } }, l.value))) : h('p', { class: 'small faint' }, '글자 레이어가 없습니다.'),
      h('h3', { class: 'toon-h' }, '캐릭터'),
      actors.length ? actors.map(l => h('div', { class: 'row toon-actor' },
        h('img', { src: assetSrc(l.asset), alt: l.asset }), h('span', { class: 'grow small' }, l.asset),
        viewVersion ? null : h('button', { class: 'btn ghost sm', onclick: () => pickAsset(l) }, '교체'),
        viewVersion ? null : h('button', { class: 'btn ghost sm', onclick: () => { l.flip = !l.flip; touch(); } }, '좌우 반전'))) : h('p', { class: 'small faint' }, '캐릭터가 없는 페이지입니다(풍경·소품 페이지도 괜찮습니다).'),
      photos.length ? h('h3', { class: 'toon-h' }, '사진') : null,
      photos.map(l => h('div', { class: 'stack tight' }, h('div', { class: 'row' }, h('img', { class: 'toon-photo-th', src: assetSrc(l.asset), alt: '' }), h('span', { class: 'grow small' }, doc.assets[l.asset]?.label || l.asset),
        viewVersion ? null : h('button', { class: 'btn ghost sm', onclick: () => pickPhoto(l) }, '사진 바꾸기')),
      cropEditor(l))),
      viewVersion ? null : h('div', { class: 'row' }, h('button', { class: 'btn ghost sm', onclick: () => addLayer('bubble') }, '+ 말풍선'), h('button', { class: 'btn ghost sm', onclick: () => addLayer('text') }, '+ 글자'),
        h('button', { class: 'btn ghost sm', onclick: () => addLayer('actor') }, '+ 캐릭터'), h('button', { class: 'btn ghost sm', onclick: () => addLayer('photo') }, '+ 사진')),
      h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: detail, onchange: (e) => { detail = e.target.checked; drawSide(); } }), '상세 편집(레이어·위치·크기·회전·반전·투명도·그림자·말풍선 방향·글꼴 역할)'),
      detail ? layerEditor(p) : null);
  }

  function assetSrc(key) {
    const e = doc.assets[key];
    if (!e) return '';
    if (e.source === 'araetoon') return `/api/toon/assets/file?key=${encodeURIComponent(e.ref)}`;
    return data.doc?.assets?.[key] ? `/api/toon/${cid}/asset/${encodeURIComponent(key)}?version=${data.version}` : '';
  }

  function cropEditor(l) {
    const c = l.crop || [0, 0, 1, 1];
    const s = (i, label) => h('label', { class: 'toon-num' }, h('span', {}, label), h('input', { type: 'range', min: 0, max: 1, step: 0.01, value: c[i], disabled: !!viewVersion,
      oninput: (e) => { const v = [...(l.crop || [0, 0, 1, 1])]; v[i] = Number(e.target.value); if (v[0] < v[2] - 0.02 && v[1] < v[3] - 0.02) { l.crop = v; touch(); } } }));
    return h('div', { class: 'row', style: { gap: '6px' } }, s(0, '왼'), s(1, '위'), s(2, '오른'), s(3, '아래'),
      h('select', { class: 'field', style: { width: 'auto' }, disabled: !!viewVersion, onchange: (e) => { l.fit = e.target.value; touch(); } },
        h('option', { value: 'cover', selected: l.fit !== 'contain' }, '꽉 채우기'), h('option', { value: 'contain', selected: l.fit === 'contain' }, '전체 보이기')));
  }

  function layerEditor(p) {
    return h('div', { class: 'stack toon-layers' }, p.layers.map((l, i) => h('details', { class: 'toon-layer' },
      h('summary', {}, `${i + 1}. ${LTYPE[l.type] || l.type}`, l.value ? ` — ${String(l.value).slice(0, 14)}` : l.asset ? ` — ${l.asset}` : ''),
      h('div', { class: 'stack tight' },
        (l.type === 'text') ? h('div', { class: 'row' }, num(l, 'x'), num(l, 'y'), num(l, 'size', { label: '크기' }),
          h('select', { class: 'field', style: { width: 'auto' }, disabled: !!viewVersion, onchange: (e) => { l.style = e.target.value; touch(); } }, [['title', '제목체'], ['dialogue', '대사체'], ['strong', '강조 제목']].map(([k, n]) => h('option', { value: k, selected: (l.style || 'dialogue') === k }, n))),
          h('select', { class: 'field', style: { width: 'auto' }, disabled: !!viewVersion, onchange: (e) => { l.anchor = e.target.value; touch(); } }, [['lm', '왼쪽'], ['mm', '가운데'], ['rm', '오른쪽']].map(([k, n]) => h('option', { value: k, selected: (l.anchor || 'mm') === k }, n))),
          color(l, 'color', '색')) : null,
        (l.type === 'bubble') ? h('div', { class: 'stack tight' }, boxNums(l, 'coords', ['x1', 'y1', 'x2', 'y2']), h('div', { class: 'row' }, h('span', { class: 'small' }, '꼬리 끝'), boxNums(l, 'tip', ['x', 'y']),
          h('select', { class: 'field', style: { width: 'auto' }, disabled: !!viewVersion, onchange: (e) => { l.side = e.target.value; touch(); } }, [['top', '위'], ['bottom', '아래'], ['left', '왼쪽'], ['right', '오른쪽']].map(([k, n]) => h('option', { value: k, selected: l.side === k }, `꼬리 ${n}`))),
          num(l, 'size', { label: '크기' }), h('select', { class: 'field', style: { width: 'auto' }, disabled: !!viewVersion, onchange: (e) => { l.speaker = e.target.value; touch(); } }, ['', '아래', '요래', '그래', '몰래'].map(s => h('option', { value: s, selected: (l.speaker || '') === s }, s || '화자 없음'))), color(l, 'fill', '바탕'))) : null,
        (l.type === 'actor') ? h('div', { class: 'stack tight' }, h('div', { class: 'row' }, num(l, 'x', { label: '가로 중앙' }), num(l, 'bottom', { label: '발밑' }), num(l, 'w', { label: '최대 너비' }), num(l, 'h', { label: '최대 높이' })),
          h('div', { class: 'row' }, h('label', { class: 'toon-num' }, h('span', {}, `회전 ${l.rotation || 0}°`), h('input', { type: 'range', min: -45, max: 45, value: l.rotation || 0, disabled: !!viewVersion, oninput: (e) => { l.rotation = Number(e.target.value); touch(); } })),
            h('label', { class: 'toon-num' }, h('span', {}, `투명도 ${Math.round((l.opacity ?? 1) * 100)}%`), h('input', { type: 'range', min: 0.1, max: 1, step: 0.05, value: l.opacity ?? 1, disabled: !!viewVersion, oninput: (e) => { l.opacity = Number(e.target.value); touch(); } })),
            chk(l, 'flip', '좌우 반전'), chk(l, 'shadow', '접지 그림자'), chk(l, 'clip_ok', '잘림 허용'))) : null,
        (l.type === 'photo') ? h('div', { class: 'row' }, boxNums(l, 'coords', ['x1', 'y1', 'x2', 'y2']), num(l, 'r', { label: '모서리' })) : null,
        (l.type === 'rect' || l.type === 'ellipse') ? h('div', { class: 'row' }, boxNums(l, 'coords', ['x1', 'y1', 'x2', 'y2']), color(l, 'fill', '채움')) : null,
        viewVersion ? null : h('div', { class: 'row' },
          h('button', { class: 'btn ghost sm', disabled: i === 0, onclick: () => { [p.layers[i - 1], p.layers[i]] = [p.layers[i], p.layers[i - 1]]; touch(); drawSide(); } }, '뒤로(아래 층)'),
          h('button', { class: 'btn ghost sm', disabled: i === p.layers.length - 1, onclick: () => { [p.layers[i + 1], p.layers[i]] = [p.layers[i], p.layers[i + 1]]; touch(); drawSide(); } }, '앞으로(위 층)'),
          h('button', { class: 'btn ghost sm', onclick: () => { p.layers.splice(i, 1); touch(); drawSide(); } }, '레이어 삭제'))))));
  }

  function newLid(p) {
    let n = p.layers.length + 1;
    while (p.layers.some(l => l.layer_id === `N${n}`)) n++;
    return `N${n}`;
  }
  async function addLayer(type) {
    const p = page();
    if (type === 'text') p.layers.push({ layer_id: newLid(p), type: 'text', x: 540, y: 200, value: '글자', size: 48, style: 'dialogue', color: '#42372f', anchor: 'mm' });
    if (type === 'bubble') p.layers.push({ layer_id: newLid(p), type: 'bubble', coords: [180, 260, 620, 380], tip: [400, 470], side: 'bottom', value: '대사', size: 40, fill: '#ffffff', speaker: '' });
    if (type === 'actor') { const l = { layer_id: newLid(p), type: 'actor', asset: '', x: 540, bottom: 1150, w: 500, h: 560, shadow: true, flip: false }; if (!await pickAsset(l)) return; p.layers.push(l); }
    if (type === 'photo') { const l = { layer_id: newLid(p), type: 'photo', asset: '', coords: [120, 220, 960, 1000], r: 24 }; if (!await pickPhoto(l)) return; p.layers.push(l); }
    touch(); drawSide();
  }

  async function pickAsset(layer) {
    const q = h('input', { class: 'field', placeholder: '감정·행동·상황(예: 놀람, 지도, 먹기)' });
    const chSel = h('select', { class: 'field', style: { width: 'auto' } }, ['', '아래', '요래', '그래', '몰래'].map(c => h('option', { value: c }, c || '모든 캐릭터')));
    const grid = h('div', { class: 'toon-assets big' });
    let close = null;
    const search = async () => {
      try {
        const r = await api.get(`/api/toon/assets/search?q=${encodeURIComponent(q.value)}&character=${encodeURIComponent(chSel.value)}&limit=24`);
        put(grid, r.items.length ? r.items.map(it => h('button', { class: 'toon-asset', title: `${it.emotion} · ${it.action}`, onclick: () => close(it.key) },
          h('img', { src: `/api/toon/assets/file?key=${encodeURIComponent(it.key)}`, alt: it.key, loading: 'lazy' }), h('span', {}, it.key))) : h('p', { class: 'small faint' }, '맞는 에셋이 없습니다. 다른 말로 찾거나, 꼭 필요하면 자연어 수정으로 새 에셋 요청을 받으세요.'));
      } catch (e) { put(grid, h('div', { class: 'callout err small' }, errText(e))); }
    };
    q.addEventListener('input', debounce(search, 300));
    chSel.addEventListener('change', search);
    search();
    const key = await modal('캐릭터 에셋 고르기(ARAETOON 인덱스 — 읽기만)', h('div', { class: 'stack' }, h('div', { class: 'row' }, q, chSel), grid), [{ label: '취소', value: null }], { wide: true, bind: (c) => { close = c; } });
    if (!key) return false;
    if (!doc.assets[key]) doc.assets[key] = { source: 'araetoon', ref: key, sha256: '', kind: 'actor', status: 'official', label: key, request_id: '' };
    layer.asset = key;
    touch(); drawSide();
    return true;
  }

  async function pickPhoto(layer) {
    const atts = (data.material?.attachments || []).filter(a => (a.kind === 'photo' || a.kind === 'image_ref') && !a.missing);
    const file = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp', style: { display: 'none' } });
    let close = null;
    file.addEventListener('change', async () => {
      if (!file.files[0]) return;
      const fd = new FormData();
      fd.append('file', file.files[0]);
      try { close(await api.form(`/api/toon/${cid}/upload-photo`, fd)); } catch (e) { toast(errText(e), 'error'); }
    });
    const entry = await modal('사진 고르기', h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, '실제 경험 콘텐츠는 실제 사진을 우선합니다. 고른 사진만 이 작품의 재렌더용으로 보관하고 원본은 그대로 둡니다. 사람 얼굴이 보이면 게시 전에 꼭 확인하세요.'),
      atts.length ? h('div', { class: 'stack tight' }, h('span', { class: 'small' }, '소재 첨부'), atts.map(a => h('button', { class: 'btn ghost sm', style: { justifyContent: 'flex-start' }, onclick: async () => {
        try { close(await api.post(`/api/toon/${cid}/material-photo`, { attachment_id: a.id })); } catch (e) { toast(errText(e), 'error'); }
      } }, a.name))) : h('p', { class: 'small faint' }, '소재에 사진 첨부가 없습니다.'),
      h('button', { class: 'btn sm', onclick: () => file.click() }, '이 PC에서 사진 올리기'), file),
    [{ label: '취소', value: null }], { bind: (c) => { close = c; } });
    if (!entry) return false;
    const k = `photo_${entry.sha256.slice(0, 10)}`;
    delete entry.info;
    doc.assets[k] = entry;
    layer.asset = k;
    touch(); drawSide();
    return true;
  }

  function captionTab() {
    const cap = h('textarea', { class: 'field', rows: 12, disabled: !!viewVersion, oninput: (e) => { doc.caption = e.target.value; dirty = true; drawHead(); } }, doc.caption || '');
    const tags = h('input', { class: 'field', value: (doc.hashtags || []).map(t => `#${t}`).join(' '), disabled: !!viewVersion,
      onchange: (e) => { doc.hashtags = e.target.value.split(/[\s,]+/).map(t => t.replace(/^#/, '')).filter(Boolean); dirty = true; drawHead(); } });
    const mbti = h('input', { type: 'checkbox', checked: !!doc.mbti, disabled: !!viewVersion, onchange: (e) => { doc.mbti = e.target.checked; dirty = true; drawHead(); } });
    const full = () => `${doc.caption || ''}${doc.hashtags?.length ? `\n\n${doc.hashtags.map(t => `#${t}`).join(' ')}` : ''}`;
    return h('div', { class: 'stack' },
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, `캡션 (${(doc.caption || '').length}자)`), cap),
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, `해시태그 ${doc.hashtags?.length || 0}개 — 5개 내외 권장(강제 아님)`), tags),
      h('label', { class: 'check small' }, mbti, 'MBTI 소재(이때만 마지막 페이지·캡션에 ‘가볍게 재미로’ 안내)'),
      doc.mbti && !/MBTI/.test(doc.caption || '') && !viewVersion ? h('button', { class: 'btn ghost sm', onclick: () => {
        doc.caption = `${(doc.caption || '').trimEnd()}\n\n${data.design.mbti_notice.replace('{name}', doc.mbti_name || '아래')}`;
        dirty = true; drawHead(); drawSide();
      } }, 'MBTI 안내 넣기') : null,
      h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: async () => { await copyText(full()); toast('캡션과 태그를 복사했습니다.', 'ok'); } }, '캡션+태그 복사'),
        h('span', { class: 'small faint' }, '캡션만 바꾸면 그림은 다시 그리지 않습니다.')));
  }

  function aiTab() {
    const instr = h('textarea', { class: 'field', rows: 5, placeholder: '예: 3장 아래의 대사를 더 짧고 귀엽게, 몰래는 말없이 과자만 먹게', disabled: !!viewVersion });
    const picks = new Set(sel ? [sel] : []);
    let capScope = false;
    return h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, '고른 범위만 Codex(기존 구독)에 보냅니다. 결과는 ‘수정 후보’로 먼저 보여 주고, 적용해야 새 판본이 됩니다. 범위 밖 페이지는 바꾸지 않습니다(이야기 연결 영향은 알림만).'),
      instr,
      h('div', { class: 'stack tight' }, h('span', { class: 'small' }, '범위'),
        h('div', { class: 'toon-scope' }, doc.pages.map((p, i) => h('label', { class: 'check small' },
          h('input', { type: 'checkbox', checked: picks.has(p.page_id), onchange: (e) => { if (e.target.checked) picks.add(p.page_id); else picks.delete(p.page_id); } }), i === 0 ? '표지' : `${i + 1}장`))),
        h('label', { class: 'check small' }, h('input', { type: 'checkbox', onchange: (e) => { capScope = e.target.checked; } }), '캡션·태그')),
      h('button', { class: 'btn primary sm', disabled: !!viewVersion, onclick: () => startPatch(instr.value, [...picks], capScope) }, icon('spark'), '수정 후보 받기'));
  }

  // ── 동작
  async function save() {
    try {
      const r = await api.put(`/api/toon/${cid}/doc`, { doc, base, note: '직접 편집' });
      toast(`v${String(r.version).padStart(3, '0')} 저장 — 다시 그린 페이지 ${r.manifest.rendered}장, 그대로 쓴 페이지 ${r.manifest.reused}장`, 'ok', 6000);
      await load();
    } catch (e) {
      if (e.status === 409) { if (await confirmDialog('먼저 저장된 판본이 있습니다', `${e.message}\n지금 고친 내용은 버리고 새로 불러올까요?`, '새로 불러오기', true)) load(); return; }
      toast(errText(e), 'error', 10000);
    }
  }
  async function restore() {
    try { const r = await api.post(`/api/toon/${cid}/restore`, { version: viewVersion }); toast(`v${String(r.version).padStart(3, '0')}로 되살렸습니다.`, 'ok'); load(); } catch (e) { toast(errText(e), 'error'); }
  }
  async function rerender() {
    if (!await confirmDialog('전체 다시 그리기', '모든 페이지를 새로 그려 새 판본을 만듭니다(AI 호출 없음). 글꼴·에셋 파일이 바뀌었을 때 씁니다.', '다시 그리기')) return;
    try { const r = await api.post(`/api/toon/${cid}/rerender`, { base }); toast(`v${String(r.version).padStart(3, '0')} — ${r.manifest.rendered}장 그림`, 'ok'); load(); } catch (e) { toast(errText(e), 'error'); }
  }
  async function complete() {
    try { const r = await api.post(`/api/toon/${cid}/complete`, {}); toast('완성으로 확정했습니다. 인스타그램에는 직접 올리세요.', 'ok', 6000); if (r.checks?.length) toast(r.checks.join(' '), 'warn', 9000); load(); } catch (e) { toast(errText(e), 'error'); }
  }
  async function publish() {
    const url = h('input', { class: 'field', type: 'url', placeholder: 'https://www.instagram.com/p/… (선택)' });
    const ok = await modal('게시 완료 기록', h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, `앱은 게시하지 않습니다. 직접 올린 뒤 기록만 남깁니다. 게시 판본: v${String(data.content.complete_version || data.version).padStart(3, '0')}`), url),
    [{ label: '취소', value: false }, { label: '기록', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { await api.post(`/api/toon/${cid}/publish`, { posted: true, url: url.value.trim() }); toast('게시 완료로 기록했습니다.', 'ok'); load(); } catch (e) { toast(errText(e), 'error'); }
  }
  async function startCreate(again) {
    if (dirty && !await confirmDialog('저장하지 않은 변경', '저장하지 않은 직접 편집이 있습니다. 그대로 두고 AI 제작을 시작할까요? (편집 내용은 반영되지 않습니다)', '시작', true)) return;
    let pk;
    try { pk = await aiPicker('toon_create'); } catch (e) { toast(errText(e), 'error'); return; }
    const note = h('textarea', { class: 'field', rows: 3, placeholder: '추가로 강조할 점·피할 점(선택)' });
    const ok = await modal(again ? '새 버전으로 다시 제작할까요?' : '인스타툰 자동 제작을 시작할까요?', h('div', { class: 'stack' },
      h('dl', { class: 'sum-grid' }, h('div', {}, h('dt', {}, '소재'), h('dd', {}, data.material?.title || data.content.title)),
        h('div', {}, h('dt', {}, '첨부'), h('dd', {}, `사진 ${(data.material?.attachments || []).filter(a => a.kind === 'photo' || a.kind === 'image_ref').length}장 (최대 10장만 전달)`))),
      pk.el, note,
      h('div', { class: 'callout small' }, 'Codex가 이야기·페이지 구성·장면 JSON·캡션을 쓰고, 이 PC가 V2 공용 렌더러로 그립니다. 캐릭터 에셋은 인덱스에서 고른 후보 몇 개만 보내고, 맞는 것이 없으면 ‘새 에셋 요청’으로 남깁니다(이미지 자동 생성 없음).'),
      again ? h('p', { class: 'small muted', style: { margin: 0 } }, '지금 판본은 그대로 남고, 새 판본이 추가됩니다.') : null),
    [{ label: '취소', value: false }, { label: '제작 시작', value: true, kind: 'primary' }]);
    if (!ok || !pickerOk(pk)) return;
    try { await api.post(`/api/toon/${cid}/create`, { ...pk.value(), note: note.value }); toast('인스타툰 제작을 시작했습니다.', 'ok'); load(); } catch (e) { toast(errText(e), 'error', 9000); }
  }
  async function startPatch(instruction, pages, caption) {
    if (!instruction.trim()) { toast('무엇을 어떻게 고칠지 적어 주세요.', 'warn'); return; }
    if (!pages.length && !caption) { toast('고칠 범위(페이지 또는 캡션)를 고르세요.', 'warn'); return; }
    if (dirty) { toast('저장하지 않은 직접 편집이 있습니다. 먼저 저장하거나 버리세요(수정 요청은 저장된 판본 기준).', 'warn', 8000); return; }
    if (data.candidate && !await confirmDialog('기존 수정 후보', '아직 적용하지 않은 수정 후보가 있습니다. 새 요청 결과로 바꿀까요?', '바꾸기', true)) return;
    let pk;
    try { pk = await aiPicker('toon_revise'); } catch (e) { toast(errText(e), 'error'); return; }
    const ok = await modal('자연어 수정 요청', h('div', { class: 'stack' },
      h('div', { class: 'small' }, `범위: ${pages.map(pid => { const i = doc.pages.findIndex(p => p.page_id === pid); return i === 0 ? '표지' : `${i + 1}장`; }).join(', ') || '없음'}${caption ? ' + 캡션·태그' : ''}`),
      h('div', { class: 'small muted' }, instruction), pk.el),
    [{ label: '취소', value: false }, { label: '요청', value: true, kind: 'primary' }]);
    if (!ok || !pickerOk(pk)) return;
    try { await api.post(`/api/toon/${cid}/patch`, { ...pk.value(), instruction, pages, caption }); toast('수정 후보를 만드는 중입니다.', 'ok'); load(); } catch (e) { toast(errText(e), 'error', 9000); }
  }

  function draw() {
    drawHead(); drawList(); drawCenter(); drawSide();
  }
  put(root, head, banners, h('div', { class: 'toon-grid' }, list, center, side));
  view.append(h('div', { class: 'row', style: { marginBottom: '8px' } }, h('a', { class: 'btn ghost sm', href: '#/instatoon' }, '← 인스타툰 목록')), root);
  await load();
  return async () => {
    clearTimeout(poll);
    if (dirty && await confirmDialog('저장하지 않은 변경', '인스타툰 편집 내용을 새 판본으로 저장할까요?', '저장')) await save();
  };
}
