// v0.9.1 FIX-03 재사용 콘텐츠 후보 고르기 — 원본 분석 → 후보·근거 미리보기 → 고르기·제외·이름 고치기 → 부족한 정보만 답하기.
// 분석은 앱 안 규칙으로만(비용 0, 외부 호출 없음). 원본 게시물·사진·게시 상태는 읽기만 한다.
// 고른 후보의 ID·이름이 제작 자료로 넘어가고, 원고는 그 ID 와 정확히 맞아야 가져온다.
// v0.9.2: 후보 사진은 (원본 ID, 파일 이름)으로 확정 — 원고에 연결된 사진이 없거나 모자라면 그 후보 원본 사진에서 직접 고른다.
import { api } from '../api.js';
import { h, put, toast, modal } from '../ui.js';

const STATE = { known: ['ok', '원본 확인'], user_confirmed: ['teal', '직접 답함'], unknown: ['warn', '확인 안 됨'], conflict: ['err', '원본끼리 다름'] };
const ITEM_TYPES = ['04_caution', '05_tips'];

export function mountReusePanel(box, jobId, onChange) {
  let st = null;
  let busy = false;
  let picked = [];          // 고른 후보 ID(순서는 순위가 아님)
  let excluded = new Set();
  let edits = {};           // {id: 이름}
  let showExcluded = false;
  const drafts = {};        // 답 입력 중인 값 {`${cid}|${field}`: 값}

  const unit = () => (ITEM_TYPES.includes(st?.type) ? '항목' : '곳');

  async function load() {
    try { st = await api.get(`/api/jobs/${jobId}/reuse/candidates`); } catch (e) {
      if (e.status === 404) { box.classList.add('hidden'); return; }
      put(box, h('p', { class: 'muted' }, e.message)); return;
    }
    box.classList.remove('hidden');
    const sel = st.selection;
    if (sel && !st.stale) {
      picked = [...sel.ids];
      excluded = new Set(sel.excluded || []);
      edits = Object.fromEntries(Object.entries(sel.edits || {}).map(([k, v]) => [k, v.name]));
    }
    paint();
  }

  async function analyze(force = false) {
    busy = true; paint();
    try {
      const r = await api.post(`/api/jobs/${jobId}/reuse/candidates/analyze`, { force });
      st = r.status;
      toast(r.reused_analysis ? '원본이 그대로라 저장된 분석 결과를 다시 보여 줍니다.'
        : `원본 ${st.analysis.posts.length}개에서 후보 ${st.analysis.candidates.length}개를 찾았습니다.`, 'ok');
    } catch (e) { toast(e.message, 'error', 8000); }
    busy = false;
    paint();
  }

  async function confirm() {
    const body = { ids: picked, excluded: [...excluded], edits: Object.fromEntries(picked.filter(id => edits[id]).map(id => [id, { name: edits[id] }])) };
    try {
      st = await api.post(`/api/jobs/${jobId}/reuse/candidates/select`, body);
      toast(st.pending.length ? `${picked.length}${unit()}을 확정했습니다. 아래 비어 있는 정보 ${st.pending.length}개만 답해 주세요.`
        : `${picked.length}${unit()}을 확정했습니다. 더 물을 것이 없어 바로 제작할 수 있습니다.`, 'ok', 7000);
      paint(); if (st.ready) onChange?.(st);
    } catch (e) { toast(e.message, 'error', 9000); }
  }

  async function saveAnswers() {
    const answers = {}; const job = {};
    for (const [k, v] of Object.entries(drafts)) {
      const [cid, field] = k.split('|');
      if (cid === 'job') job[field] = v; else (answers[cid] ||= {})[field] = v;
    }
    try {
      st = await api.post(`/api/jobs/${jobId}/reuse/candidates/answers`, { answers, job });
      for (const k of Object.keys(drafts)) delete drafts[k];
      toast(st.ready ? '필요한 정보가 모두 채워졌습니다. 제작을 시작할 수 있습니다.' : `아직 ${st.pending.length}개가 비어 있습니다.`, st.ready ? 'ok' : 'warn');
      paint(); if (st.ready) onChange?.(st);
    } catch (e) { toast(e.message, 'error', 8000); }
  }

  function toggle(c) {
    if (picked.includes(c.id)) picked = picked.filter(x => x !== c.id);
    else { picked = [...picked, c.id]; excluded.delete(c.id); }
    paint();
  }

  // 확정 후보면 확정 사진(사용자가 고른 최신 기록 포함), 아니면 원고에서 연결된 사진
  const photosOf = (c) => (st.confirmed || []).find(x => x.id === c.id)?.photos || c.photos;
  const saved = (c) => !!st.selection && !st.stale && (st.selection.ids || []).includes(c.id);

  async function choosePhotos(c) {
    const srcs = new Set(c.sources.map(s => s.source_id));
    const pool = (st.analysis?.posts || []).filter(p => srcs.has(p.source_id))
      .flatMap(p => (p.media_files || []).map(fn => ({ source_id: p.source_id, filename: fn, title: p.title })));
    const cur = photosOf(c);
    const on = new Set(cur.map(p => `${p.source_id}|${p.filename}`));
    const auto = new Set(c.photos.map(p => `${p.source_id}|${p.filename}`));
    const grid = h('div', { class: 'rpk-pool' }, pool.map(p => {
      const k = `${p.source_id}|${p.filename}`;
      const id = st.media?.[p.filename];
      return h('label', { class: 'rpk-pool-item' },
        h('input', { type: 'checkbox', checked: on.has(k), onchange: (e) => { if (e.target.checked) on.add(k); else on.delete(k); } }),
        id ? h('img', { src: `/api/media/${id}/preview`, alt: '', loading: 'lazy' }) : h('div', { class: 'rpk-nophoto small muted' }, '미리보기 없음'),
        h('span', { class: 'small' }, p.filename, auto.has(k) ? h('span', { class: 'chip ok' }, '원고 연결') : null),
        h('span', { class: 'small muted' }, `${p.source_id} · ${p.title}`));
    }));
    const body = h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, `‘${edits[c.id] ?? c.name}’의 실제 사진을 이 곳 원본 글의 사진 중에서 고릅니다. 같은 글이라도 다른 곳 사진은 고르지 마세요. 원본 사진·원본 글은 바뀌지 않습니다.`),
      pool.length ? grid : h('p', { class: 'muted' }, '원본 글에 고를 수 있는 사진이 없습니다.'));
    const v = await modal('이 곳 사진 고르기', body, [
      { label: '원고 연결 사진으로 되돌리기', value: 'reset' }, { label: '취소', value: null }, { label: '이 사진으로 저장', value: 'save', kind: 'primary' }], { wide: true });
    if (!v) return;
    const photos = v === 'reset' ? [] : pool.filter(p => on.has(`${p.source_id}|${p.filename}`)).map(p => ({ source_id: p.source_id, filename: p.filename }));
    if (v === 'save' && !photos.length) { toast('사진을 한 장 이상 고르거나 ‘되돌리기’를 눌러 주세요.', 'warn'); return; }
    try {
      st = await api.post(`/api/jobs/${jobId}/reuse/candidates/photos`, { candidate_id: c.id, photos });
      toast(v === 'reset' ? '원고에 연결된 사진으로 되돌렸습니다.' : `사진 ${photos.length}장을 이 곳 사진으로 저장했습니다.`, 'ok');
      paint(); if (st.ready) onChange?.(st);
    } catch (e) { toast(e.message, 'error', 8000); }
  }

  function thumbs(c) {
    const ids = photosOf(c).slice(0, 4).map(p => st.media?.[p.filename]).filter(Boolean);
    if (!ids.length) return h('div', { class: 'rpk-nophoto small muted' }, c.blocked ? '사진 없음' : '연결된 사진 없음');
    return h('div', { class: 'rpk-thumbs' }, ids.map(id => h('img', { src: `/api/media/${id}/preview`, alt: '', loading: 'lazy' })));
  }

  function card(c) {
    const on = picked.includes(c.id);
    const ex = excluded.has(c.id);
    const nameIn = h('input', { class: 'field rpk-name', value: edits[c.id] ?? c.name, maxlength: 60, 'aria-label': '이름(고칠 수 있음)',
      oninput: (e) => { const v = e.target.value; if (v.trim() && v.trim() !== c.name) edits[c.id] = v; else delete edits[c.id]; } });
    const chips = [
      h('span', { class: 'chip' }, `원본 ${c.sources.length}개`),
      h('span', { class: `chip ${photosOf(c).length ? '' : 'warn'}` }, `사진 ${photosOf(c).length}장`),
      (st.selection?.photos || {})[c.id] && saved(c) ? h('span', { class: 'chip teal' }, '사진 직접 고름') : null,
      c.fields.name.state === 'unknown' ? h('span', { class: 'chip warn' }, '이름 확인 필요') : null,
      c.fields.address?.state === 'conflict' ? h('span', { class: 'chip err' }, '주소 충돌') : null,
      c.similar?.length ? h('span', { class: 'chip warn', title: '이름이 비슷한 후보가 있습니다 — 같은 곳이면 하나만 고르세요' }, '비슷한 이름') : null,
      c.blocked ? h('span', { class: 'chip err' }, '넣을 수 없음') : null,
    ];
    return h('div', { class: `rpk-card ${on ? 'on' : ''} ${ex ? 'off' : ''}` },
      h('input', { type: 'checkbox', checked: on, disabled: !!c.blocked, 'aria-label': `${c.name} 고르기`, onchange: () => toggle(c) }),
      thumbs(c),
      h('div', { class: 'rpk-body' },
        on ? nameIn : h('strong', {}, edits[c.id] ?? c.name),
        h('div', { class: 'row wrap', style: { gap: '4px' } }, ...chips),
        h('div', { class: 'small muted' }, h('b', {}, '추천 근거 '), c.reason),
        c.experience[0] ? h('div', { class: 'small' }, h('b', {}, c.experience[0].negative ? '실제 경험(부정적 평가 — 추천 이유로 안 씀) ' : '실제 경험 '), `“${c.experience[0].text}”`) : null,
        h('div', { class: 'small muted' }, h('b', {}, '원본 '), c.sources.map(s => `${s.title}${s.headings?.length ? ` › ${s.headings[0]}` : ''}`).join(' · ')),
        (() => { const ns = c.notes.filter(n => !((st.selection?.photos || {})[c.id] && saved(c) && n.startsWith('이 곳 사진을 원고에서'))); return ns.length ? h('div', { class: 'small warn-text' }, ns.join(' ')) : null; })(),
        h('details', { class: 'tpk-ev' }, h('summary', {}, '원본에서 확인한 정보'),
          h('div', { class: 'rpk-fields' }, Object.entries(c.fields).filter(([k]) => k !== 'photo').map(([k, f]) => {
            const [cls, label] = STATE[f.state] || ['', f.state];
            return h('div', { class: 'small' }, h('span', { class: `chip ${cls}` }, label), ` ${f.label}: ${f.value || (f.values?.length ? f.values.join(' / ') : '—')}`);
          })))),
      h('div', { class: 'rpk-act' },
        on ? null : h('button', { class: 'btn ghost sm', onclick: () => { if (ex) excluded.delete(c.id); else excluded.add(c.id); paint(); } }, ex ? '되살리기' : '제외'),
        on && saved(c) ? h('button', { class: 'btn ghost sm', onclick: () => choosePhotos(c) }, '사진 고르기') : null));
  }

  function question(q) {
    const [cls0, label0] = STATE[q.state] || ['', q.state];
    if (q.kind === 'photo') {  // 사진은 글로 답하지 않고 원본 사진에서 고른다
      const c = (st.analysis?.candidates || []).find(x => x.id === q.candidate_id);
      return h('div', { class: 'rpk-q' },
        h('div', { class: 'small' }, h('b', {}, `${q.name} · ${q.label}`), ' ', h('span', { class: `chip ${cls0}` }, label0)),
        h('div', { class: 'small muted' }, q.reason),
        c ? h('div', {}, h('button', { class: 'btn sm', onclick: () => choosePhotos(c) }, '원본 사진에서 고르기')) : null);
    }
    const key = `${q.candidate_id || 'job'}|${q.field}`;
    const cur = drafts[key] ?? '';
    const on = (e) => { drafts[key] = e.target.value; };
    const input = q.options?.length
      ? h('select', { class: 'field', onchange: on }, h('option', { value: '' }, '골라 주세요'), q.options.map(o => h('option', { value: o, selected: cur === o }, o)))
      : h('input', { class: 'field', value: cur || (q.field === 'name' ? q.value : ''), placeholder: q.field === 'name' ? '정확한 이름' : '짧게 적어 주세요(모르면 ‘모름’)', oninput: on });
    if (q.field === 'name' && !(key in drafts)) drafts[key] = q.value;
    const [cls, label] = STATE[q.state] || ['', q.state];
    return h('div', { class: 'rpk-q' },
      h('div', { class: 'small' }, h('b', {}, `${q.name} · ${q.label}`), ' ', h('span', { class: `chip ${cls}` }, label)),
      h('div', { class: 'small muted' }, q.reason), input);
  }

  function paint() {
    if (!st?.enabled) return;
    const a = st.analysis;
    const n = st.target_count;
    const all = a?.candidates || [];
    const visible = all.filter(c => showExcluded || !excluded.has(c.id));
    const hiddenN = all.length - visible.length;
    const ready = st.ready && !st.stale;
    const dirty = st.selection && (JSON.stringify(st.selection.ids) !== JSON.stringify(picked)
      || JSON.stringify(Object.fromEntries(Object.entries(st.selection.edits || {}).map(([k, v]) => [k, v.name]))) !== JSON.stringify(Object.fromEntries(picked.filter(id => edits[id]).map(id => [id, edits[id]]))));
    const count = h('div', { class: `rpk-count ${picked.length === n ? 'ok' : ''}`, 'aria-live': 'polite' },
      h('b', {}, `${picked.length} / ${n}`), ` ${unit()} 고름`,
      picked.length > n ? h('span', { class: 'small' }, ` — ${picked.length - n}개를 빼 주세요`) : picked.length < n ? h('span', { class: 'small' }, ` — ${n - picked.length}개 더`) : null);
    put(box,
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h2', {}, `원고에 넣을 ${unit()} 고르기`),
        h('span', { class: 'small muted' }, '원본 글에서 찾은 후보 · 고른 것만 원고에 들어갑니다')),
      st.type === '01_food_top5' ? h('div', { class: 'small muted' }, 'TOP 목록은 순위가 아닙니다. 고르는 순서와 소개 순서는 순위와 무관합니다.') : null,
      st.stale ? h('div', { class: 'callout warn' }, '분석 방식이 바뀌어 후보를 다시 확인해야 합니다. 아래에서 다시 고른 뒤 확정해 주세요.')
        : ready ? h('div', { class: 'callout ok' }, h('b', {}, `확정 ${st.confirmed.length}${unit()}: `), st.confirmed.map(c => c.name).join(', '),
          st.region?.value ? ` · 지역 ${st.region.value}` : '', h('div', { class: 'small' }, '부족한 정보가 없습니다. 제작을 시작하면 이 후보만 씁니다.'))
          : h('div', { class: 'callout warn' }, a ? (st.selection ? `확정한 후보에 비어 있는 정보 ${st.pending.length}개를 답하면 제작할 수 있습니다.` : `후보 중 ${n}${unit()}을 골라 확정해 주세요.`)
            : '원본 글을 분석해 후보를 만든 뒤 고릅니다. 분석은 이 PC 안에서만 하며 원본은 바뀌지 않습니다.'),
      h('div', { class: 'row wrap' },
        h('button', { class: `btn ${a ? 'sm' : 'primary'}`, disabled: busy, onclick: () => analyze(false) }, busy ? '분석 중…' : (a ? '후보 새로 고침' : '원본 분석해 후보 보기')),
        a ? h('button', { class: 'btn ghost sm', disabled: busy, onclick: () => analyze(true) }, '처음부터 다시 분석') : null,
        a ? h('span', { class: 'small muted' }, a.posts.map(p => `${p.title}: ${p.found}개`).join(' · ')) : null),
      a ? h('div', { class: 'stack', style: { gap: '8px' } },
        h('div', { class: 'row between wrap rpk-bar' }, count,
          h('div', { class: 'row wrap' },
            hiddenN || excluded.size ? h('label', { class: 'row small' }, h('input', { type: 'checkbox', checked: showExcluded, onchange: (e) => { showExcluded = e.target.checked; paint(); } }), `제외한 후보 보기(${excluded.size})`) : null,
            h('button', { class: 'btn primary', disabled: picked.length !== n || busy, onclick: confirm },
              st.selection && !dirty && !st.stale ? '다시 확정' : `이 ${picked.length}${unit()}으로 확정`))),
        visible.length ? h('div', { class: 'rpk-list' }, visible.map(card)) : h('p', { class: 'muted' }, '찾은 후보가 없습니다. 원본 글에 장소(지도 삽입·소제목)가 있는지 확인하거나 다른 원본으로 다시 만드세요.')) : null,
      st.selection && !st.stale && st.pending.length ? h('div', { class: 'stack rpk-qs' },
        h('h3', { style: { margin: 0 } }, `부족한 정보 ${st.pending.length}개만 답해 주세요`),
        h('div', { class: 'small muted' }, '원본에서 확인된 내용은 다시 묻지 않습니다. 모르는 것은 ‘모름’이라고 적어 주세요 — 지어내지 않습니다.'),
        ...st.pending.map(question),
        st.pending.some(q => q.kind !== 'photo') ? h('div', { class: 'row' }, h('button', { class: 'btn primary', onclick: saveAnswers }, '답 저장')) : null) : null);
  }

  load();
  return { reload: load };
}

// 서버 409 code=reuse_selection_missing → 후보 고르기 창. 준비되면 true(다시 시도)
export async function resolveReuseMissing(e, jobId) {
  if (e?.data?.code !== 'reuse_selection_missing') return false;
  let ok = false;
  const box = h('div', { class: 'stack' });
  let close = null;
  mountReusePanel(box, jobId, () => { ok = true; close?.(true); });
  await modal('원고에 넣을 후보 고르기', box, [{ label: '닫기', value: null }], { wide: true, bind: (c) => { close = c; } });
  if (!ok) toast('후보 확정·필요한 정보가 끝나지 않아 제작을 시작하지 않았습니다.', 'info');
  return ok;
}
