// v1.0.0 스레드 — 목록·편집기. 기본 한 편, 필요할 때만 연결 글. 직접 수정·복사·TXT는 AI 0회.
// 길이는 권장(100~300자)·앱 경고 기준만 보여 주고 글을 자르지 않는다(플랫폼 공식 한도는 게시 화면에서 확인).
import { api, download } from '../api.js';
import { h, put, toast, modal, confirmDialog, fmtDate, copyText } from '../ui.js';
import { icon, emptyArt } from '../art.js';
import { aiPicker, pickerOk, errText } from './ai_choice.js';

const CSTATE = { draft: ['작성 전', ''], doing: ['제작 중', 'warn'], made: ['완성', 'teal'], posted: ['게시 완료', 'ok'] };
const KIND = { create: 'AI 작성', edit: '직접 수정', ai_patch: '자연어 수정', restore: '되살리기' };
const chip = (p) => (p ? h('span', { class: `chip ${p[1]}` }, p[0]) : null);
const clone = (o) => JSON.parse(JSON.stringify(o));
const v3 = (n) => `v${String(n).padStart(3, '0')}`;

export async function renderThreadList(view, query = {}) {
  if (query.material) {
    const mid = Number(query.material);
    const ex = (await api.get(`/api/thread?material_id=${mid}`)).items;
    location.hash = ex.length ? `#/thread/${ex[0].id}` : `#/thread/${(await api.post('/api/thread', { material_id: mid })).id}`;
    return;
  }
  const box = h('div');
  const items = (await api.get('/api/thread')).items;
  put(box, items.length ? h('div', { class: 'mat-list' }, items.map(c => h('article', { class: 'mat-card' },
    h('div', { class: 'row between nowrap' }, h('strong', { class: 'mat-title' }, c.title), chip(CSTATE[c.state])),
    h('div', { class: 'small muted' }, c.version ? v3(c.version) : '아직 쓴 글 없음', c.running ? ' · AI 작업 중' : '', c.error ? ` · 마지막 작업 실패` : '',
      c.platforms?.threads ? ` · 게시 ${v3(c.platforms.threads.version)}` : ''),
    h('div', { class: 'row mat-meta' }, h('span', { class: 'grow' }), h('span', { class: 'small faint num' }, `수정 ${fmtDate(c.updated_at).slice(2, 10)}`),
      h('a', { class: 'btn sm primary', href: `#/thread/${c.id}` }, '열기'))))) :
    h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '아직 스레드가 없습니다'), h('p', {}, '소재 보관함에서 스레드 대상 소재의 ‘스레드 제작’을 누르거나 여기서 새로 만드세요.')));
  async function create() {
    let mats = [];
    try { mats = (await api.get('/api/materials?target=thread')).items; } catch { /* 소재 없이 */ }
    const mat = h('select', { class: 'field' }, h('option', { value: '' }, '소재 없이(제목만)'), mats.map(m => h('option', { value: m.id }, m.title)));
    const title = h('input', { class: 'field', maxlength: 80, placeholder: '제목(내부 관리용)' });
    const ok = await modal('새 스레드', h('div', { class: 'stack' }, mat, title), [{ label: '취소', value: false }, { label: '만들기', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { const c = await api.post('/api/thread', { material_id: mat.value ? Number(mat.value) : null, title: title.value }); location.hash = `#/thread/${c.id}`; } catch (e) { toast(errText(e), 'error'); }
  }
  view.append(h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, '스레드'), h('p', {}, '소재로 쓰는 독립 짧은 글. 기본 한 편, 필요할 때만 연결 글. 자동 게시는 없습니다.')),
    h('div', { class: 'row' }, h('a', { class: 'btn ghost', href: '#/materials' }, icon('bookmark'), '소재 보관함'), h('button', { class: 'btn primary', onclick: create }, '새 스레드'))), box);
}

export async function renderThreadEditor(view, cid) {
  let data = null;
  let doc = null;
  let base = null;
  let viewVersion = null;
  let dirty = false;
  let poll = null;
  const picks = new Set();
  const root = h('div');

  async function load(version = null) {
    data = await api.get(`/api/thread/${cid}${version ? `?version=${version}` : ''}`);
    base = data.versions[0]?.version ?? null;
    viewVersion = version && version !== base ? version : null;
    doc = data.doc ? clone(data.doc) : null;
    dirty = false;
    picks.clear();
    draw();
    clearTimeout(poll);
    if (data.content.task?.state === 'running') poll = setTimeout(watch, 1500);
  }
  async function watch() {
    const r = await api.get(`/api/thread/${cid}/task`).catch(() => null);
    if (r?.task?.state === 'running') { data.content.task = r.task; draw(); poll = setTimeout(watch, 1500); return; }
    if (r?.task?.state === 'done') toast(r.task.message || '끝났습니다.', 'ok', 6000);
    else if (r?.task) toast(r.task.message || '작업이 끝나지 않았습니다.', 'error', 9000);
    load();
  }
  const mark = () => { if (!viewVersion) { dirty = true; draw(); } };
  const lenCls = (n) => (n > data.warn_chars ? 'err' : n >= data.recommended[0] && n <= data.recommended[1] ? 'ok' : '');

  function draw() {
    const c = data.content;
    const t = c.task;
    const running = t?.state === 'running';
    const head = h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, c.title, ' ', chip(CSTATE[c.state])),
        h('p', {}, data.material ? h('span', {}, '소재: ', h('a', { href: '#/materials' }, data.material.title)) : '소재 없음',
          data.dir ? h('span', { class: 'small faint' }, ` · 저장 폴더 ${data.dir}`) : '')),
      h('div', { class: 'row' },
        data.versions.length ? h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '판본', onchange: async (e) => {
          if (dirty && !await confirmDialog('판본 바꾸기', '저장하지 않은 변경을 버릴까요?', '버리기', true)) { e.target.value = String(data.version); return; }
          load(Number(e.target.value));
        } }, data.versions.map(v => h('option', { value: v.version, selected: v.version === data.version }, `${v3(v.version)} · ${KIND[v.kind] || v.kind} · ${fmtDate(v.created_at).slice(5, 16)}${v.state === 'complete' ? ' · 완성' : ''}`))) : null,
        dirty ? h('span', { class: 'chip warn' }, '저장 안 됨') : null,
        doc && !viewVersion ? h('button', { class: 'btn primary sm', disabled: !dirty || running, onclick: save }, '저장(새 판본)') : null,
        viewVersion ? h('button', { class: 'btn primary sm', onclick: restore }, `${v3(viewVersion)} 되살리기`) : null,
        h('button', { class: 'btn sm', disabled: running, onclick: () => startCreate(!!data.version) }, icon('spark'), data.version ? '새 버전으로 다시 작성' : '자동 작성'),
        doc ? h('button', { class: 'btn ghost sm', onclick: async () => { await copyText(data.text); toast('전체를 복사했습니다(저장된 판본 기준).', 'ok'); } }, icon('copy'), '전체 복사') : null,
        doc ? h('button', { class: 'btn ghost sm', onclick: () => download(`/api/thread/${cid}/export${viewVersion ? `?version=${viewVersion}` : ''}`) }, 'TXT') : null,
        doc && doc.posts.length > 1 ? h('button', { class: 'btn ghost sm', onclick: () => download(`/api/thread/${cid}/export?fmt=zip${viewVersion ? `&version=${viewVersion}` : ''}`) }, '블록별 ZIP') : null,
        doc && !viewVersion ? statusMenu() : null));
    const bs = [];
    if (running) bs.push(h('div', { class: 'callout row' }, h('span', { class: 'spin' }), h('strong', {}, `${t.label} — ${t.stage}`), h('span', { class: 'small muted num' }, `${t.elapsed}초`), h('span', { class: 'grow' }),
      h('button', { class: 'btn ghost sm', onclick: () => api.post(`/api/thread/${cid}/cancel`) }, '취소')));
    else if (c.error) bs.push(h('div', { class: 'callout err small stack tight' }, h('strong', {}, '마지막 AI 작업이 반영되지 않았습니다(이전 판본 그대로)'), c.error,
      c.problems?.length ? h('ul', {}, c.problems.slice(0, 6).map(p => h('li', {}, p))) : null));
    if (data.candidate && !viewVersion) bs.push(candBox(data.candidate));
    if (!doc) {
      put(root, head, ...bs, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '아직 쓴 글이 없습니다'),
        h('p', {}, '‘자동 작성’을 누르면 Codex(기존 구독)가 소재로 독립 짧은 글을 씁니다. 직접 쓰려면 아래에서 시작하세요.'),
        h('div', { class: 'row', style: { justifyContent: 'center' } }, h('button', { class: 'btn primary', onclick: () => startCreate(false) }, icon('spark'), '자동 작성'),
          h('button', { class: 'btn', onclick: () => { doc = { title: c.title, posts: [{ block_id: 'b1', text: '' }], narrator: 'auto', tone: 'auto', topic_tag: '', media_refs: [] }; dirty = true; draw(); } }, '직접 쓰기'))));
      return;
    }
    const photos = (data.material?.attachments || []).filter(a => a.kind === 'photo' || a.kind === 'image_ref');
    const blocks = doc.posts.map((p, i) => {
      const n = p.text.length;
      const counter = h('span', { class: `chip ${lenCls(n)}` }, `${n}자`);
      return h('div', { class: 'thread-block' },
        h('div', { class: 'row' }, h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: picks.has(p.block_id), disabled: !!viewVersion, onchange: (e) => { if (e.target.checked) picks.add(p.block_id); else picks.delete(p.block_id); } }), doc.posts.length > 1 ? `${i + 1}/${doc.posts.length}` : '본문'),
          counter, h('span', { class: 'grow' }),
          h('button', { class: 'btn ghost sm', onclick: async () => { await copyText(p.text); toast(`${i + 1}번째 글을 복사했습니다.`, 'ok'); } }, '복사'),
          viewVersion ? null : h('button', { class: 'btn ghost sm', disabled: i === 0, 'aria-label': '위로', onclick: () => { [doc.posts[i - 1], doc.posts[i]] = [doc.posts[i], doc.posts[i - 1]]; mark(); } }, '▲'),
          viewVersion ? null : h('button', { class: 'btn ghost sm', disabled: i === doc.posts.length - 1, 'aria-label': '아래로', onclick: () => { [doc.posts[i + 1], doc.posts[i]] = [doc.posts[i], doc.posts[i + 1]]; mark(); } }, '▼'),
          viewVersion || doc.posts.length < 2 ? null : h('button', { class: 'btn ghost sm', onclick: () => { doc.posts.splice(i, 1); mark(); } }, '삭제')),
        h('textarea', { class: 'field thread-text', rows: Math.max(4, Math.min(14, Math.ceil(n / 38) + p.text.split('\n').length)), disabled: !!viewVersion,
          oninput: (e) => { p.text = e.target.value; counter.textContent = `${p.text.length}자`; counter.className = `chip ${lenCls(p.text.length)}`; if (!dirty) { const pos = e.target.selectionStart; dirty = true; draw(); const ta = root.querySelectorAll('.thread-text')[i]; ta?.focus(); ta?.setSelectionRange(pos, pos); } } }, p.text),
        n > data.warn_chars && !viewVersion && /\n\s*\n/.test(p.text) ? h('div', { class: 'row small' }, h('span', { class: 'chip err' }, `앱 경고 기준 ${data.warn_chars}자 초과`),
          h('button', { class: 'btn ghost sm', onclick: () => split(i) }, '문단으로 나누기(연결 글로)')) : n > data.warn_chars ? h('div', { class: 'small', style: { color: 'var(--err)' } }, `앱 경고 기준 ${data.warn_chars}자 초과 — 실제 게시 화면에서 한도를 확인하세요. 앱은 글을 자르지 않습니다.`) : null);
    });
    const side = h('aside', { class: 'stack thread-side' },
      h('div', { class: 'stack tight' }, h('strong', {}, '설정'),
        h('label', { class: 'thread-field' }, h('span', {}, '화자'), h('select', { class: 'field', disabled: !!viewVersion, onchange: (e) => { doc.narrator = e.target.value; mark(); } }, data.narrators.map(n => h('option', { value: n, selected: doc.narrator === n }, n === 'auto' ? '자동' : n)))),
        h('label', { class: 'thread-field' }, h('span', {}, '방향'), h('select', { class: 'field', disabled: !!viewVersion, onchange: (e) => { doc.tone = e.target.value; mark(); } }, Object.entries(data.tones).map(([k, l]) => h('option', { value: k, selected: doc.tone === k }, l)))),
        h('label', { class: 'thread-field' }, h('span', {}, '주제 태그(선택 0~1개)'), h('input', { class: 'field', value: doc.topic_tag ? `#${doc.topic_tag}` : '', disabled: !!viewVersion, onchange: (e) => { doc.topic_tag = e.target.value.replace(/^#/, '').trim().split(/\s+/)[0] || ''; mark(); } })),
        h('div', { class: 'small faint' }, `권장 ${data.recommended[0]}~${data.recommended[1]}자(강제 아님) · 앱 경고 기준 ${data.warn_chars}자(설정에서 변경)`)),
      photos.length ? h('div', { class: 'stack tight' }, h('strong', {}, '함께 올릴 사진(원본 연결만)'), photos.map(a => h('label', { class: 'check small' },
        h('input', { type: 'checkbox', checked: doc.media_refs.includes(a.id), disabled: !!viewVersion, onchange: (e) => { doc.media_refs = e.target.checked ? [...doc.media_refs, a.id] : doc.media_refs.filter(x => x !== a.id); mark(); } }),
        a.name, a.missing ? h('span', { class: 'chip err' }, '원본 없음') : null)), h('div', { class: 'small faint' }, '새 이미지는 만들지 않습니다. 게시할 때 원본 파일을 직접 고르세요.')) : null,
      doc.evidence_refs?.length ? h('details', {}, h('summary', { class: 'small' }, `근거 ${doc.evidence_refs.length}개`), h('ul', { class: 'small' }, doc.evidence_refs.map(e => h('li', {}, e)))) : null,
      (doc.warnings?.length || doc.questions?.length) ? h('div', { class: 'callout warn small' }, [...(doc.warnings || []), ...(doc.questions || [])].join(' · ')) : null,
      viewVersion ? null : h('div', { class: 'stack tight' }, h('strong', {}, '자연어 수정(고른 글만)'),
        aiBox()));
    put(root, head, ...bs, viewVersion ? h('div', { class: 'callout small' }, '이전 판본을 보는 중입니다(편집 불가).') : null,
      h('div', { class: 'thread-grid' }, h('div', { class: 'stack' }, blocks,
        viewVersion ? null : h('div', { class: 'row' }, h('button', { class: 'btn ghost sm', onclick: () => { let k = doc.posts.length + 1; while (doc.posts.some(p => p.block_id === `b${k}`)) k++; doc.posts.push({ block_id: `b${k}`, text: '' }); mark(); } }, '+ 연결 글 추가')),
        (data.checks || []).length ? h('ul', { class: 'small toon-issues' }, data.checks.map(x => h('li', { class: x.level === 'warn' ? 'warn' : '' }, x.message))) : null), side));
  }

  function aiBox() {
    const instr = h('textarea', { class: 'field', rows: 3, placeholder: '예: 첫 글을 더 담백하게, 마지막 문장은 질문 말고 마무리로' });
    return h('div', { class: 'stack tight' }, instr, h('div', { class: 'small faint' }, '왼쪽에서 고칠 글을 체크하세요. 결과는 후보로 먼저 보여 줍니다.'),
      h('button', { class: 'btn sm', onclick: () => startPatch(instr.value) }, icon('spark'), '수정 후보 받기'));
  }

  function candBox(cd) {
    const old = Object.fromEntries((data.doc?.posts || []).map(p => [p.block_id, p.text]));
    return h('div', { class: 'callout stack' }, h('div', { class: 'row' }, h('strong', { class: 'grow' }, '자연어 수정 후보 — 적용해야 새 판본이 됩니다'),
      h('button', { class: 'btn ghost sm', onclick: async () => { await api.del(`/api/thread/${cid}/candidate`); load(); } }, '버리기'),
      h('button', { class: 'btn primary sm', disabled: dirty, onclick: async () => { try { const r = await api.post(`/api/thread/${cid}/candidate/accept`); toast(`${v3(r.version)}로 적용했습니다.`, 'ok'); load(); } catch (e) { toast(errText(e), 'error'); load(); } } }, '적용')),
      h('div', { class: 'small muted' }, `요청: ${cd.instruction}`), cd.notes?.length ? h('ul', { class: 'small' }, cd.notes.map(n => h('li', {}, n))) : null,
      cd.doc.posts.filter(p => cd.changed.includes(p.block_id)).map(p => h('div', { class: 'thread-diff' },
        h('div', {}, h('div', { class: 'small faint' }, '지금'), h('pre', {}, old[p.block_id] || '')), h('div', {}, h('div', { class: 'small faint' }, '후보'), h('pre', {}, p.text)))));
  }

  function statusMenu() {
    const c = data.content;
    return h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '상태', onchange: async (e) => {
      const v = e.target.value;
      e.target.value = '';
      try {
        if (v === 'complete') await api.post(`/api/thread/${cid}/complete`, {});
        if (v === 'uncomplete') await api.post(`/api/thread/${cid}/complete`, { undo: true });
        if (v === 'unpublish') await api.post(`/api/thread/${cid}/publish`, { posted: false });
        if (v === 'publish') {
          const url = h('input', { class: 'field', type: 'url', placeholder: 'https://www.threads.net/… (선택)' });
          const ok = await modal('게시 완료 기록', h('div', { class: 'stack' }, h('p', { class: 'small muted', style: { margin: 0 } }, '앱은 게시하지 않습니다. 직접 올린 뒤 기록만 남깁니다.'), url),
            [{ label: '취소', value: false }, { label: '기록', value: true, kind: 'primary' }]);
          if (!ok) return;
          await api.post(`/api/thread/${cid}/publish`, { posted: true, url: url.value.trim() });
        }
        load();
      } catch (er) { toast(errText(er), 'error'); }
    } }, h('option', { value: '' }, '상태…'),
    c.state !== 'made' && c.state !== 'posted' ? h('option', { value: 'complete', disabled: dirty }, '완성 확정') : h('option', { value: 'uncomplete' }, '완성 취소'),
    c.state === 'posted' ? h('option', { value: 'unpublish' }, '미게시로 돌리기') : h('option', { value: 'publish' }, '게시 완료 기록…'));
  }

  function split(i) {
    const parts = doc.posts[i].text.split(/\n\s*\n/).map(s => s.trim()).filter(Boolean);
    if (parts.length < 2) return;
    const ids = new Set(doc.posts.map(p => p.block_id));
    const fresh = parts.slice(1).map(t => { let k = doc.posts.length + 1; while (ids.has(`b${k}`)) k++; ids.add(`b${k}`); return { block_id: `b${k}`, text: t }; });
    doc.posts[i].text = parts[0];
    doc.posts.splice(i + 1, 0, ...fresh);
    toast(`문단 ${parts.length}개로 나눴습니다(내용은 그대로).`, 'ok');
    mark();
  }

  async function save() {
    try { const r = await api.put(`/api/thread/${cid}/doc`, { doc, base }); toast(`${v3(r.version)} 저장했습니다.`, 'ok'); load(); } catch (e) {
      if (e.status === 409) { if (await confirmDialog('먼저 저장된 판본이 있습니다', `${e.message}\n지금 고친 내용은 버리고 새로 불러올까요?`, '새로 불러오기', true)) load(); return; }
      toast(errText(e), 'error', 9000);
    }
  }
  async function restore() {
    try { const r = await api.post(`/api/thread/${cid}/restore`, { version: viewVersion }); toast(`${v3(r.version)}로 되살렸습니다.`, 'ok'); load(); } catch (e) { toast(errText(e), 'error'); }
  }
  async function startCreate(again) {
    if (dirty && !await confirmDialog('저장하지 않은 변경', '저장하지 않은 수정이 있습니다. 그대로 두고 AI 작성을 시작할까요?', '시작', true)) return;
    let pk;
    try { pk = await aiPicker('thread_create'); } catch (e) { toast(errText(e), 'error'); return; }
    const nar = h('select', { class: 'field', style: { width: 'auto' } }, data.narrators.map(n => h('option', { value: n }, n === 'auto' ? '자동' : n)));
    const tone = h('select', { class: 'field', style: { width: 'auto' } }, Object.entries(data.tones).map(([k, l]) => h('option', { value: k }, l)));
    const chain = h('input', { type: 'checkbox', checked: true });
    const note = h('textarea', { class: 'field', rows: 2, placeholder: '강조할 점·피할 점(선택)' });
    const ok = await modal(again ? '새 버전으로 다시 쓸까요?' : '스레드 자동 작성을 시작할까요?', h('div', { class: 'stack' },
      h('div', { class: 'row' }, h('span', { class: 'small' }, '화자'), nar, h('span', { class: 'small' }, '방향(선택)'), tone),
      h('label', { class: 'check small' }, chain, '필요하면 연결 글(2~4개) 허용 — 기본은 한 편'), note, pk.el,
      h('div', { class: 'callout small' }, '블로그 원고를 줄이거나 인스타툰 대사를 옮기지 않고, 이 플랫폼만 읽어도 자연스러운 글로 씁니다. 새 이미지는 만들지 않습니다.'),
      again ? h('p', { class: 'small muted', style: { margin: 0 } }, '지금 판본은 그대로 남습니다.') : null),
    [{ label: '취소', value: false }, { label: '작성 시작', value: true, kind: 'primary' }]);
    if (!ok || !pickerOk(pk)) return;
    try { await api.post(`/api/thread/${cid}/create`, { ...pk.value(), narrator: nar.value, tone: tone.value, allow_chain: chain.checked, note: note.value }); toast('스레드 작성을 시작했습니다.', 'ok'); load(); } catch (e) { toast(errText(e), 'error', 9000); }
  }
  async function startPatch(instruction) {
    if (!instruction.trim()) { toast('무엇을 어떻게 고칠지 적어 주세요.', 'warn'); return; }
    if (!picks.size) { toast('고칠 글을 왼쪽에서 체크하세요.', 'warn'); return; }
    if (dirty) { toast('저장하지 않은 수정이 있습니다. 먼저 저장하거나 버리세요.', 'warn'); return; }
    let pk;
    try { pk = await aiPicker('thread_revise'); } catch (e) { toast(errText(e), 'error'); return; }
    const ok = await modal('자연어 수정 요청', h('div', { class: 'stack' }, h('div', { class: 'small' }, `고른 글 ${picks.size}개 · ${instruction}`), pk.el),
      [{ label: '취소', value: false }, { label: '요청', value: true, kind: 'primary' }]);
    if (!ok || !pickerOk(pk)) return;
    try { await api.post(`/api/thread/${cid}/patch`, { ...pk.value(), instruction, blocks: [...picks] }); toast('수정 후보를 만드는 중입니다.', 'ok'); load(); } catch (e) { toast(errText(e), 'error', 9000); }
  }

  view.append(h('div', { class: 'row', style: { marginBottom: '8px' } }, h('a', { class: 'btn ghost sm', href: '#/thread' }, '← 스레드 목록')), root);
  await load();
  return async () => {
    clearTimeout(poll);
    if (dirty && await confirmDialog('저장하지 않은 변경', '스레드 수정 내용을 새 판본으로 저장할까요?', '저장')) await save();
  };
}
