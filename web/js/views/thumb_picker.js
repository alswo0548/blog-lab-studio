// v0.6.0 썸네일 후보 고르기: 큰 미리보기(원본 비율) · 확대 보기 · 이전/다음 · 후보 표시 · 여러 장 썸네일 칸 지정
// 사진 원본 파일·해상도는 바꾸지 않는다(후보·칸 지정은 DB 표시만). 사진 순서는 등록 순서 그대로.
import { api } from '../api.js';
import { h, put, toast } from '../ui.js';
import { icon } from '../art.js';

export function openThumbPicker(job, cat, onClose) {
  const slots = cat.thumbnail?.slots || [];
  const multi = slots.length > 1;
  const slotLabel = Object.fromEntries(slots.map(s => [s.key, s.label]));
  let list = job.media.filter(m => m.kind === 'image');
  const parts = [...new Set(list.map(m => m.part).filter(Boolean))].sort((a, b) => a - b);
  const f = { mode: 'all', part: '' };
  let size = 'l';
  let cur = -1;          // 확대 보기 중인 사진(보이는 목록 기준 위치)
  let changed = false;

  const shown = () => list.filter(m => (f.mode === 'all' || (f.mode === 'cand' ? m.thumb_candidate : !m.thumb_candidate))
    && (!f.part || String(m.part ?? '') === f.part));

  async function patch(m, body) {
    try {
      const nm = await api.patch(`/api/media/${m.id}`, body);
      if (body.thumb_slot) list.forEach(x => { if (x.id !== m.id && x.thumb_slot === nm.thumb_slot && (x.thumb_part || 1) === (nm.thumb_part || 1)) { x.thumb_slot = ''; x.thumb_part = null; } });
      Object.assign(m, nm);
      changed = true;
    } catch (e) { toast(e.message, 'error'); }
  }

  const grid = h('div', { class: 'tp-grid' });
  const stat = h('div', { class: 'tp-stat' });
  const lb = h('div', { class: 'tp-lightbox hidden', role: 'dialog', 'aria-modal': 'true', 'aria-label': '사진 확대 보기' });

  function slotText(m) {
    return m.thumb_slot ? `${m.thumb_part || 1}편 · ${slotLabel[m.thumb_slot] || m.thumb_slot}` : '';
  }

  function tile(m, i) {
    const on = !!m.thumb_candidate;
    return h('figure', { class: `tp-tile ${on ? 'on' : ''} ${m.excluded ? 'excluded' : ''}`, tabindex: 0, 'data-id': m.id,
      onclick: () => openLb(i), onkeydown: (e) => { if (e.key === 'Enter') openLb(i); if (e.key === ' ') { e.preventDefault(); toggle(m); } } },
      h('div', { class: 'tp-img' },
        h('img', { src: `/api/media/${m.id}/preview`, alt: m.original_name, loading: 'lazy', onerror: (e) => { e.target.style.visibility = 'hidden'; } }),
        on ? h('span', { class: 'tp-check', 'aria-label': '썸네일 후보' }, icon('check')) : null,
        m.thumb_slot ? h('span', { class: 'tp-slot' }, slotText(m)) : null,
        m.available === false ? h('span', { class: 'chip err tp-missing' }, '원본 없음') : null),
      h('figcaption', {},
        h('span', { class: 'tp-name', title: m.original_name }, m.original_name),
        h('span', { class: 'tp-meta' }, [m.part ? `${m.part}편` : '', m.width ? `${m.width}×${m.height}` : '', m.excluded ? '전체 제외' : ''].filter(Boolean).join(' · ')),
        h('button', { class: `btn sm ${on ? 'primary' : ''}`, onclick: (e) => { e.stopPropagation(); toggle(m); } }, on ? '후보 ✓' : '후보로')));
  }

  async function toggle(m) {
    await patch(m, { thumb_candidate: !m.thumb_candidate });
    paint();
    if (cur >= 0) paintLb();
  }

  function paint() {
    const s = shown();
    const cand = list.filter(m => m.thumb_candidate && !m.excluded).length;
    put(stat, h('b', {}, `후보 ${cand}장`), ` / 사진 ${list.length}장`,
      multi ? h('span', { class: 'muted' }, ` · 칸 지정 ${list.filter(m => m.thumb_slot).length}곳`) : null);
    grid.className = `tp-grid size-${size}`;
    put(grid, ...(s.length ? s.map(tile) : [h('p', { class: 'muted' }, '조건에 맞는 사진이 없습니다.')]));
  }

  function openLb(i) { cur = i; lb.classList.remove('hidden'); paintLb(); lb.focus(); }
  function closeLb() { cur = -1; lb.classList.add('hidden'); const t = grid.querySelectorAll('.tp-tile')[0]; t?.blur(); }
  function step(d) { const s = shown(); if (!s.length) return; cur = (cur + d + s.length) % s.length; paintLb(); }

  function paintLb() {
    const s = shown();
    const m = s[cur];
    if (!m) { closeLb(); return; }
    const on = !!m.thumb_candidate;
    const slotSel = multi ? h('div', { class: 'tp-slotpick' },
      h('span', { class: 'small' }, '여러 장 썸네일 칸'),
      h('select', { class: 'field', onchange: async (e) => { await patch(m, e.target.value ? { thumb_slot: e.target.value, thumb_part: Number(partIn.value) || m.part || 1 } : { thumb_slot: '' }); paint(); paintLb(); } },
        h('option', { value: '' }, '지정 안 함 (AI가 후보 중에서 고름)'),
        slots.map(x => h('option', { value: x.key, selected: m.thumb_slot === x.key }, x.label)))) : null;
    const partIn = h('input', { type: 'number', min: 1, max: 20, class: 'field', value: m.thumb_part || m.part || 1, style: { width: '64px' },
      title: '몇 편 썸네일의 칸인지', onchange: async (e) => { if (m.thumb_slot) { await patch(m, { thumb_slot: m.thumb_slot, thumb_part: Number(e.target.value) || 1 }); paint(); paintLb(); } } });
    put(lb,
      h('div', { class: 'tp-lb-top' },
        h('div', { class: 'tp-lb-title' }, h('b', {}, m.original_name),
          h('span', {}, `${cur + 1} / ${s.length}`), on ? h('span', { class: 'chip ok' }, '썸네일 후보') : h('span', { class: 'chip' }, '후보 아님'),
          m.thumb_slot ? h('span', { class: 'chip teal' }, slotText(m)) : null),
        h('button', { class: 'icon-btn tp-close', 'aria-label': '확대 보기 닫기', onclick: closeLb }, '✕')),
      h('div', { class: 'tp-lb-stage' },
        h('button', { class: 'tp-nav prev', 'aria-label': '이전 사진', onclick: () => step(-1) }, '‹'),
        h('img', { src: `/api/media/${m.id}/file`, alt: m.original_name }),
        h('button', { class: 'tp-nav next', 'aria-label': '다음 사진', onclick: () => step(1) }, '›')),
      h('div', { class: 'tp-lb-bar' },
        h('span', { class: 'small muted' }, [m.width ? `${m.width}×${m.height}` : '', m.part ? `${m.part}편` : '', m.rel_path].filter(Boolean).join(' · ') || ' '),
        h('div', { class: 'row' },
          slotSel, multi ? h('label', { class: 'small row', style: { gap: '6px' } }, '편', partIn) : null,
          h('button', { class: `btn ${on ? '' : 'primary'}`, onclick: () => toggle(m) }, on ? '후보에서 빼기' : '썸네일 후보로 선택'))),
      h('p', { class: 'tp-keys' }, '← → 이전·다음 · 스페이스 후보 선택/해제 · Esc 닫기'));
  }

  lb.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
    else if (e.key === ' ' && e.target.tagName !== 'SELECT' && e.target.tagName !== 'INPUT') { e.preventDefault(); const m = shown()[cur]; if (m) toggle(m); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeLb(); }
  });
  lb.tabIndex = -1;

  const modeTabs = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } },
    [['all', '전체'], ['cand', '후보만'], ['rest', '후보 아님']].map(([k, l]) =>
      h('button', { class: `tab ${f.mode === k ? 'active' : ''}`, onclick: (e) => { f.mode = k; modeTabs.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t === e.target)); paint(); } }, l)));
  const sizeTabs = h('div', { class: 'seg-toggle' }, [['m', '보통'], ['l', '크게'], ['xl', '아주 크게']].map(([k, l]) =>
    h('button', { class: `tab ${size === k ? 'active' : ''}`, onclick: (e) => { size = k; sizeTabs.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t === e.target)); paint(); } }, l)));

  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); onClose?.(changed); };
  const onKey = (e) => { if (e.key === 'Escape' && cur < 0) close(); };
  const back = h('div', { class: 'tp-back' },
    h('div', { class: 'tp-panel', role: 'dialog', 'aria-modal': 'true', 'aria-label': '썸네일 후보 고르기' },
      h('div', { class: 'tp-head' },
        h('div', {}, h('h2', {}, '썸네일 후보 고르기'),
          h('p', { class: 'small muted', style: { margin: 0 } },
            multi ? `이 카테고리 썸네일은 사진 ${slots.length}장(${slots.map(s => s.label).join(' · ')})을 씁니다. 후보를 넉넉히 고르고, 원하면 확대 보기에서 칸을 직접 지정하세요.`
              : '사진을 눌러 크게 보고 후보를 고르세요. 원본 파일과 사진 순서는 바뀌지 않습니다.')),
        h('div', { class: 'row' }, stat, h('button', { class: 'btn primary', onclick: close }, '완료'))),
      h('div', { class: 'tp-tools' }, modeTabs,
        h('div', { class: 'row' },
          parts.length ? h('select', { class: 'field', style: { width: 'auto' }, onchange: (e) => { f.part = e.target.value; paint(); } },
            h('option', { value: '' }, '모든 편'), parts.map(p => h('option', { value: String(p) }, `${p}편`))) : null,
          sizeTabs)),
      h('div', { class: 'tp-body' }, grid)),
    lb);
  document.body.append(back);
  document.addEventListener('keydown', onKey);
  paint();
}
