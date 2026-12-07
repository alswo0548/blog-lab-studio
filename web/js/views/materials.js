// v0.7.0(§14) 콘텐츠 소재 보관함 → v1.0.0 확장: 자유 텍스트·첨부(원본 경로 참조만 — 복사 없음)·제작 대상(인스타툰·스레드 여러 개)·
// 플랫폼별 상태·사실 구분·보관(숨김)·추천에서 저장한 소재 표시·기존 원고에서 발굴(파생 소재 추천).
// 비슷한 제목은 알려 주기만 하고 막지 않는다. 기존 한 종류(ctype)·상태(state) 기록은 그대로 보인다.
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate, confirmDialog, debounce } from '../ui.js';
import { icon, emptyArt } from '../art.js';
import { openDeriveDialog, recentRuns } from './derive_panel.js';

const TABS = [['', '전체'], ['instatoon', '인스타툰'], ['thread', '스레드'], ['shorts', '쇼츠']];
const STATES = [['', '모든 상태'], ['todo', '미제작'], ['doing', '제작 중'], ['made', '제작 완료'], ['posted', '게시 완료']];
const TARGET = { instatoon: '인스타툰', thread: '스레드' };
const PLAT = [['todo', '미제작'], ['doing', '진행 중'], ['review', '검수'], ['made', '완료'], ['posted', '게시']];
const FACT = [['', '사실 구분 없음'], ['real', '실제 경험'], ['mixed', '실제+가상'], ['fiction', '가상'], ['hypothetical', '가정'], ['unconfirmed', '미확인']];
const AKIND = { photo: '사진', video: '영상', image_ref: '참고 이미지', doc: '문서', link: '링크' };

function err(e) { return e?.data?.detail || e?.message || String(e); }

export async function renderMaterials(view) {
  const f = { q: '', tab: '', state: '', favorite: '', sort: 'updated', archived: '0', source: '' };
  try { Object.assign(f, JSON.parse(localStorage.getItem('bls.materials.f2') || '{}'), { q: '' }); } catch { /* 저장소 없음 */ }
  const tabs = h('div', { class: 'row', role: 'tablist', style: { gap: '6px' } });
  const listBox = h('div');
  const runsBox = h('div');
  const countBox = h('span', { class: 'small muted' });
  const remember = () => { try { localStorage.setItem('bls.materials.f2', JSON.stringify({ ...f, q: '' })); } catch { /* */ } };

  function paintTabs() {
    put(tabs, TABS.map(([k, l]) => h('button', { class: `tab ${f.tab === k ? 'active' : ''}`, role: 'tab', 'aria-selected': f.tab === k,
      onclick: () => { f.tab = k; remember(); paintTabs(); load(); } }, l)));
  }

  function query() {
    const q = { q: f.q, state: f.state, favorite: f.favorite, sort: f.sort, archived: f.archived, source: f.source };
    if (f.tab === 'shorts') q.ctype = 'shorts';
    else if (f.tab) q.target = f.tab;
    return new URLSearchParams(q);
  }

  async function load() {
    let r;
    try { r = await api.get('/api/materials?' + query()); } catch (e) { put(listBox, h('div', { class: 'callout err' }, err(e))); return; }
    put(countBox, `${r.items.length}개`);
    recentRuns(runsBox, load);
    if (!r.items.length) {
      const any = f.q || f.state || f.favorite || f.tab || f.source || f.archived === '1';
      put(listBox, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, any ? '조건에 맞는 소재가 없습니다' : '아직 모은 소재가 없습니다'),
        h('p', {}, any ? '필터를 바꿔 보세요.' : '떠오른 인스타툰·스레드 소재를 자유롭게 적어 두거나, 완성한 블로그 원고에서 추천을 받아 보세요.'),
        any ? null : h('div', { class: 'row', style: { justifyContent: 'center' } },
          h('button', { class: 'btn primary', onclick: () => edit() }, '소재 추가'),
          h('button', { class: 'btn', onclick: () => openDeriveDialog(load) }, '기존 원고에서 발굴'))));
      return;
    }
    put(listBox, h('div', { class: 'mat-list' }, r.items.map(card)));
  }

  function card(m) {
    const lines = (m.body || '').split('\n').filter(Boolean);
    const att = m.attachments || [];
    const broken = att.filter(a => a.missing).length;
    return h('article', { class: `mat-card ${m.favorite ? 'fav' : ''}` },
      h('div', { class: 'row between nowrap', style: { alignItems: 'flex-start' } },
        h('div', { class: 'stack tight', style: { minWidth: 0 } },
          h('div', { class: 'row', style: { gap: '6px', flexWrap: 'wrap' } },
            ...(m.targets.length ? m.targets.map(t => h('span', { class: `chip ${t === 'instatoon' ? 'teal' : ''}` }, TARGET[t])) : [h('span', { class: 'chip' }, m.ctype_label)]),
            m.fact_mode ? h('span', { class: `chip ${m.fact_mode === 'real' ? 'ok' : 'warn'}` }, m.fact_label) : null,
            m.source === 'derive' ? h('span', { class: 'chip', title: '블로그 원고 추천에서 고른 소재' }, '추천에서 저장') : null,
            m.archived ? h('span', { class: 'chip' }, '보관됨') : null,
            h('strong', { class: 'mat-title' }, m.title)),
          lines.length ? h('div', { class: 'small', style: { whiteSpace: 'pre-wrap' } }, lines.slice(0, 3).join('\n') + (lines.length > 3 ? ' …' : '')) : null,
          m.direction ? h('div', { class: 'small muted', style: { whiteSpace: 'pre-wrap' } }, m.direction) : null),
        h('button', { class: `icon-btn star ${m.favorite ? 'on' : ''}`, 'aria-pressed': m.favorite, 'aria-label': '즐겨찾기', title: '즐겨찾기',
          onclick: () => patch(m, { favorite: !m.favorite }) }, m.favorite ? '★' : '☆')),
      m.memo ? h('div', { class: 'small muted', style: { whiteSpace: 'pre-wrap' } }, m.memo) : null,
      m.targets.length ? h('div', { class: 'row small', style: { gap: '10px', flexWrap: 'wrap' } }, ...m.targets.map(t => h('label', { class: 'row nowrap', style: { gap: '4px' } },
        `${TARGET[t]}`, h('select', { class: 'field', 'aria-label': `${TARGET[t]} 상태`, onchange: (e) => patch(m, { plat_state: { [t]: e.target.value } }) },
          PLAT.map(([k, l]) => h('option', { value: k, selected: m.plat_state[t] === k }, l)))))) : null,
      h('div', { class: 'row mat-meta', style: { gap: '8px', flexWrap: 'wrap' } },
        m.targets.length ? null : h('select', { class: `field state-sel st-${m.state}`, 'aria-label': '상태', onchange: (e) => patch(m, { state: e.target.value }) },
          STATES.slice(1).map(([k, l]) => h('option', { value: k, selected: m.state === k }, l))),
        att.length ? h('span', { class: `small ${broken ? 'warn' : 'faint'}`, title: att.map(a => a.name).join(', ') }, `첨부 ${att.length}개${broken ? ` · 연결 끊김 ${broken}` : ''}`) : null,
        m.job ? h('a', { class: 'btn ghost sm', href: `#/job/${m.job.id}`, title: m.job.title }, icon('archive'), '원본 작업') : null,
        m.post_url ? h('a', { class: 'btn ghost sm', href: m.post_url, target: '_blank', rel: 'noopener noreferrer' }, '게시물') : null,
        m.targets.includes('instatoon') ? h('a', { class: 'btn ghost sm', href: `#/instatoon?material=${m.id}` }, '인스타툰 제작') : null,
        m.targets.includes('thread') ? h('a', { class: 'btn ghost sm', href: `#/thread?material=${m.id}` }, '스레드 제작') : null,
        h('span', { class: 'grow' }),
        h('span', { class: 'small faint num', title: `만든 날 ${fmtDate(m.created_at)}` }, `수정 ${fmtDate(m.updated_at).slice(2, 10)}`),
        h('button', { class: 'btn ghost sm', onclick: () => edit(m) }, '수정'),
        h('button', { class: 'btn ghost sm', onclick: () => patch(m, { archived: !m.archived }) }, m.archived ? '꺼내기' : '보관'),
        h('button', { class: 'btn ghost sm', onclick: () => del(m) }, '삭제')));
  }

  async function patch(m, body) {
    try { await api.patch(`/api/materials/${m.id}`, body); load(); } catch (e) { toast(err(e), 'error'); }
  }

  async function del(m) {
    if (!await confirmDialog('소재 삭제', `‘${m.title}’ 소재 기록을 지울까요?\n원본 작업·게시물·첨부 원본 파일·이미 만든 결과는 그대로입니다(연결만 끊김). 숨기기만 하려면 ‘보관’을 쓰세요.`, '삭제', true)) return;
    try { await api.del(`/api/materials/${m.id}`); toast('삭제했습니다.', 'ok'); load(); } catch (e) { toast(err(e), 'error'); }
  }

  function attachEditor(list, getJob = null) {
    const rows = h('div', { class: 'stack tight' });
    const items = list.map(a => ({ ...a }));
    function paint() {
      put(rows, items.length ? items.map((a, i) => h('div', { class: 'row nowrap', style: { gap: '6px' } },
        h('span', { class: 'chip' }, AKIND[a.kind] || (a.url ? '링크' : '파일')),
        a.id ? h('span', { class: `small ${a.missing ? 'warn' : ''}`, style: { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }, title: a.path || a.url },
          (a.name || a.url) + (a.missing ? ' (원본 없음 — 연결 끊김)' : ''))
          : null,
        a.id && a.ai_readable === false ? h('span', { class: 'chip warn', title: a.ai_note || '' }, 'AI가 내용을 읽지 않음') : null,
        a.id ? null
          : h('input', { class: 'field grow', value: a.url || a.path || '', placeholder: a.url !== undefined ? 'https://…' : '파일 전체 경로(예: C:\\…\\사진.jpg)',
            oninput: (e) => { if (a.url !== undefined) a.url = e.target.value; else a.path = e.target.value; } }),
        h('input', { class: 'field', style: { maxWidth: '160px' }, value: a.note || '', placeholder: '메모', oninput: (e) => { a.note = e.target.value; } }),
        h('button', { class: 'btn ghost sm', 'aria-label': '첨부 빼기', onclick: () => { items.splice(i, 1); paint(); } }, '빼기')))
        : h('div', { class: 'small faint' }, '첨부 없음'));
    }
    paint();
    const el = h('div', { class: 'stack tight' }, rows,
      h('div', { class: 'row', style: { gap: '6px' } },
        h('button', { class: 'btn ghost sm', onclick: () => { items.push({ path: '', note: '' }); paint(); } }, '파일 경로 추가'),
        h('button', { class: 'btn ghost sm', onclick: () => { items.push({ url: '', note: '' }); paint(); } }, '링크 추가'),
        h('button', { class: 'btn ghost sm', title: '연결한 블로그 작업의 실제 사진(썸네일 후보 먼저 12장)을 첨부 후보로 넣습니다 — 저장해야 기록됩니다.', onclick: async () => {
          const jid = getJob?.();
          if (!jid) { toast('먼저 ‘연결 작업’을 고르세요.', 'warn'); return; }
          try {
            const r = await api.get(`/api/materials/source-media?job_id=${jid}`);
            const have = new Set(items.map(a => (a.path || '').toLowerCase()));
            const add = r.items.filter(a => !have.has(a.path.toLowerCase()));
            items.push(...add); paint();
            toast(add.length ? `원본 글 사진 ${add.length}장을 넣었습니다(저장해야 기록됩니다).` : '새로 넣을 사진이 없습니다.', add.length ? 'ok' : 'warn');
          } catch (e) { toast(e.message, 'err'); }
        } }, '원본 글 사진 불러오기'),
        h('span', { class: 'small muted' }, '사진·영상·참고 이미지·문서는 원본 위치만 기록합니다(복사·이동하지 않음). AI에게는 사진(장수 한도)과 txt·md·docx·pptx·xlsx 문서의 앞부분 글자만 전달하고, PDF·HWP·영상은 내용을 읽지 않습니다.')));
    return { el, value: () => items.filter(a => (a.url || a.path || '').trim()).map(a => {
      const o = { ...a };
      delete o.missing;
      return o;
    }) };
  }

  async function edit(m = null) {
    let jobs = [];
    try { jobs = await api.get('/api/jobs'); } catch { /* 목록 없이 */ }
    const title = h('input', { class: 'field', value: m?.title || '', maxlength: 200, placeholder: '예: 비 오는 날 우산 세 개 챙긴 날' });
    const startT = m ? m.targets : (f.tab === 'thread' ? ['thread'] : f.tab === 'shorts' ? [] : ['instatoon']);
    const tg = Object.fromEntries(Object.keys(TARGET).map(k => [k, h('input', { type: 'checkbox', checked: startT.includes(k) })]));
    const shorts = h('input', { type: 'checkbox', checked: m ? m.ctype === 'shorts' && !m.targets.length : f.tab === 'shorts' });
    const body = h('textarea', { class: 'field', rows: 6, placeholder: '자유롭게 적으세요 — 있었던 일, 떠오른 장면, 하고 싶은 말, 참고할 점 등(정해진 질문 없음)' }, m?.body || '');
    const fact = h('select', { class: 'field' }, FACT.map(([k, l]) => h('option', { value: k, selected: (m?.fact_mode || '') === k }, l)));
    const dir = h('textarea', { class: 'field', rows: 2, placeholder: '방향(선택 — 컷 구성·말투 등)' }, m?.direction || '');
    const memo = h('textarea', { class: 'field', rows: 2, placeholder: '메모' }, m?.memo || '');
    const url = h('input', { class: 'field', type: 'url', value: m?.post_url || '', placeholder: 'https://… (선택)' });
    const job = h('select', { class: 'field' }, h('option', { value: '' }, '연결 안 함'),
      jobs.map(j => h('option', { value: j.id, selected: m?.job_id === j.id }, `${j.id} · ${j.title}${j.is_test ? ' (테스트)' : ''}`)));
    const fav = h('input', { type: 'checkbox', checked: !!m?.favorite });
    const att = attachEditor(m?.attachments || [], () => job.value);
    const simBox = h('div');
    const checkSim = debounce(async () => {
      const t = title.value.trim();
      if (t.length < 2) { put(simBox); return; }
      try {
        const r = await api.get(`/api/materials/similar?title=${encodeURIComponent(t)}&exclude=${m?.id || 0}`);
        put(simBox, r.items.length ? h('div', { class: 'callout warn small' }, '비슷한 소재가 있습니다(그래도 저장할 수 있습니다): ',
          r.items.map((x, i) => [i ? ', ' : '', `‘${x.title}’`])) : null);
      } catch { put(simBox); }
    }, 300);
    title.addEventListener('input', checkSim);
    checkSim();
    const lbl = (t, el) => h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, t), el);
    const form = h('div', { class: 'stack' }, lbl('제목', title), simBox,
      h('div', { class: 'stack tight' }, h('span', { class: 'small muted' }, '만들 콘텐츠(여러 개 가능)'),
        h('div', { class: 'row', style: { gap: '12px' } }, ...Object.keys(TARGET).map(k => h('label', { class: 'check small' }, tg[k], TARGET[k])),
          h('label', { class: 'check small', title: '기존 쇼츠 소재 기록' }, shorts, '쇼츠(기존)'), h('label', { class: 'check small' }, fav, '즐겨찾기'))),
      lbl('내용', body),
      h('div', { class: 'stack tight' }, h('span', { class: 'small muted' }, '첨부(사진·영상·참고 이미지·문서·링크)'), att.el),
      h('div', { class: 'row', style: { gap: '12px' } }, lbl('사실 구분', fact), lbl('원본 작업(선택)', job)),
      lbl('원본 게시물 주소(선택)', url), lbl('방향', dir), lbl('메모', memo));
    const ok = await modal(m ? '소재 수정' : '소재 추가', form, [{ label: '취소', value: false }, { label: '저장', value: true, kind: 'primary' }], { wide: true });
    if (!ok) return;
    const targets = Object.keys(TARGET).filter(k => tg[k].checked);
    if (!targets.length && !shorts.checked) { toast('만들 콘텐츠를 하나 이상 고르세요.', 'warn'); return; }
    const payload = { title: title.value, targets, body: body.value, fact_mode: fact.value, direction: dir.value, memo: memo.value,
      post_url: url.value.trim(), job_id: job.value ? Number(job.value) : null, favorite: fav.checked, attachments: att.value() };
    if (!targets.length) payload.ctype = 'shorts';
    try {
      if (m) await api.patch(`/api/materials/${m.id}`, payload);
      else await api.post('/api/materials', payload);
      toast('저장했습니다.', 'ok');
      load();
    } catch (e) { toast(err(e), 'error', 7000); }
  }

  async function importJson() {
    const file = h('input', { type: 'file', accept: '.json,application/json', class: 'field' });
    const out = h('div');
    let data = null;
    file.addEventListener('change', async () => {
      data = null;
      const fl = file.files?.[0];
      if (!fl) return;
      try { data = JSON.parse(await fl.text()); } catch { put(out, h('div', { class: 'callout err' }, 'JSON 파일을 읽지 못했습니다.')); return; }
      try {
        const r = await api.post('/api/materials/import', { data });
        put(out, h('div', { class: 'stack tight small' },
          h('div', { class: 'callout' }, `추가할 수 있는 소재 ${r.valid}개 · 중복 ${r.duplicates.length}개 · 형식 오류 ${r.invalid.length}개`),
          r.preview.length ? h('ul', {}, r.preview.slice(0, 12).map(x => h('li', {}, `[${x.ctype}] ${x.title}`))) : null,
          r.duplicates.length ? h('details', {}, h('summary', {}, '중복이라 건너뛸 항목'), h('ul', {}, r.duplicates.map(x => h('li', {}, `${x.title} — ${x.reason}`)))) : null,
          r.invalid.length ? h('details', {}, h('summary', {}, '형식 오류'), h('ul', {}, r.invalid.map(x => h('li', {}, `${x.index + 1}번 ${x.title || ''} — ${x.reason}`)))) : null));
      } catch (e) { data = null; put(out, h('div', { class: 'callout err' }, err(e))); }
    });
    const ok = await modal('소재 JSON 가져오기', h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, '소재 목록(JSON)을 검사해 새 소재만 추가합니다. 같은 key·같은 제목은 건너뜁니다.'),
      file, out, h('a', { class: 'small', href: '/api/materials/import-spec', target: '_blank' }, 'JSON 형식 보기')),
    [{ label: '취소', value: false }, { label: '검사한 소재 추가', value: true, kind: 'primary' }]);
    if (!ok || !data) return;
    try {
      const r = await api.post('/api/materials/import', { data, confirm: true });
      toast(`${r.added.length}개 소재를 추가했습니다.`, 'ok');
      load();
    } catch (e) { toast(err(e), 'error', 7000); }
  }

  const search = h('input', { class: 'field', type: 'search', placeholder: '제목·내용·방향·메모 검색', 'aria-label': '소재 검색', oninput: debounce((e) => { f.q = e.target.value; load(); }, 250) });
  const sel = (key, opts, label) => h('select', { class: 'field', 'aria-label': label, onchange: (e) => { f[key] = e.target.value; remember(); load(); } },
    opts.map(([v, l]) => h('option', { value: v, selected: f[key] === v }, l)));

  paintTabs();
  view.append(
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, '소재 보관함'), h('p', {}, '인스타툰·스레드로 만들 소재를 자유롭게 모아 두고 플랫폼별 진행 상태를 관리합니다.')),
      h('div', { class: 'row' },
        h('button', { class: 'btn ghost sm', onclick: importJson }, 'JSON 가져오기'),
        h('button', { class: 'btn', onclick: () => openDeriveDialog(load) }, '기존 원고에서 발굴'),
        h('button', { class: 'btn primary', onclick: () => edit() }, '소재 추가'))),
    tabs,
    runsBox,
    h('div', { class: 'panel', style: { marginTop: '12px' } },
      h('div', { class: 'toolbar' },
        h('div', { class: 'search' }, icon('search'), search),
        sel('state', STATES, '상태'),
        sel('favorite', [['', '전체'], ['1', '즐겨찾기만']], '즐겨찾기'),
        sel('source', [['', '모든 출처'], ['derive', '추천에서 저장'], ['manual', '직접 추가']], '출처'),
        sel('archived', [['0', '보관 안 한 소재'], ['1', '보관한 소재'], ['all', '모두']], '보관'),
        sel('sort', [['updated', '수정일순'], ['created', '만든 날순'], ['title', '제목순']], '정렬'),
        h('span', { class: 'grow' }), countBox),
      listBox));
  await load();
}
