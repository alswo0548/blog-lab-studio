// v0.9.1 FIX-02 본문 대표사진(첫 사진)·대표 GIF 고르기 — 썸네일 후보 고르기와 별개의 화면.
// 후보는 실제로 첨부한 사진(클라이밍만 GIF·영상도). 가로 비율은 사용자가 고를 때만 자르고(기본: 원본 비율 그대로),
// 미리보기는 저장하지 않는다. 원본 사진 파일은 바꾸지 않는다(자른 것은 결과 폴더의 새 파일).
import { api } from '../api.js';
import { h, put, toast, modal } from '../ui.js';

export async function openHeroPicker(jobId, opts = {}) {
  let st;
  try { st = await api.get(`/api/jobs/${jobId}/hero`); } catch (e) { toast(e.message, 'error'); return false; }
  if (!st.enabled) { toast('이 카테고리는 본문 대표사진을 따로 고르지 않습니다.', 'info'); return false; }
  if (!st.parts.length) { toast('먼저 사진을 등록하세요.', 'warn'); return false; }
  let part = opts.part || (Object.keys(st.missing || {})[0] ? Number(Object.keys(st.missing)[0]) : st.parts[0].part);
  let changed = false;
  const sel = { media_id: null, ratio: 'original', cx: 0.5, cy: 0.5 };

  const tabs = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } });
  const grid = h('div', { class: 'hp-grid' });
  const side = h('div', { class: 'hp-side stack' });
  const pinfo = () => st.parts.find(p => p.part === part);

  function startFromPick() {
    const p = pinfo()?.pick;
    Object.assign(sel, p ? { media_id: p.media_id, ratio: p.ratio || 'original', cx: p.cx ?? 0.5, cy: p.cy ?? 0.5 }
      : { media_id: null, ratio: 'original', cx: 0.5, cy: 0.5 });
  }

  function paintTabs() {
    put(tabs, st.parts.map(p => h('button', { class: `tab ${p.part === part ? 'active' : ''}`,
      onclick: () => { part = p.part; startFromPick(); paint(); } },
      `${p.part}편`, p.pick && !p.problem ? ' ✓' : (st.missing?.[String(p.part)] ? ' · 고르기 필요' : ''))));
  }

  function tile(c) {
    const on = sel.media_id === c.media_id;
    const chosen = pinfo()?.pick?.media_id === c.media_id;
    return h('button', { class: `hp-tile ${on ? 'on' : ''}`, 'aria-pressed': on, title: c.name,
      onclick: () => { Object.assign(sel, { media_id: c.media_id, ratio: 'original', cx: 0.5, cy: 0.5 }); paint(); } },
      h('div', { class: 'hp-img' },
        c.kind === 'video' ? h('span', { class: 'hp-video' }, '영상')
          : h('img', { src: `/api/media/${c.media_id}/preview`, alt: c.name, loading: 'lazy' }),
        chosen ? h('span', { class: 'chip teal hp-badge' }, '현재 대표사진') : null,
        c.kind !== 'image' ? h('span', { class: 'chip hp-kind' }, c.kind === 'gif' ? 'GIF' : '영상') : null),
      h('span', { class: 'hp-name' }, c.name),
      h('span', { class: 'hp-meta' }, [c.width ? `${c.width}×${c.height}` : '', c.portrait ? '세로 사진' : '', c.part ? `${c.part}편 지정` : ''].filter(Boolean).join(' · ')));
  }

  function previewSrc(c) {
    if (c.kind === 'gif') return `/api/media/${c.media_id}/file`;
    if (c.kind === 'video') return null;
    const q = new URLSearchParams({ media_id: c.media_id, ratio: sel.ratio, cx: sel.cx, cy: sel.cy });
    return `/api/jobs/${jobId}/hero/preview?${q}`;
  }

  let timer = null;
  function paintSide() {
    const p = pinfo();
    const c = p?.candidates.find(x => x.media_id === sel.media_id);
    const cur = p?.pick;
    const status = h('div', { class: 'stack', style: { gap: '6px' } },
      cur ? h('div', { class: `callout ${p.problem ? 'warn' : 'ok'}` },
        h('b', {}, `${part}편 현재 대표사진: `), cur.name,
        cur.derived ? h('span', { class: 'small muted' }, ` (원본 ${cur.original_name} · ${st.ratios.find(r => r.key === cur.ratio)?.label || cur.ratio})`) : null,
        p.problem ? h('div', {}, `다시 골라야 합니다 — ${p.problem}`) : null)
        : h('div', { class: 'callout warn' }, `${part}편 대표사진을 아직 고르지 않았습니다.` + (st.required ? ' 고르기 전에는 제작을 시작하지 않습니다.' : '')),
      p?.draft_version && cur && !p.problem ? (p.applied
        ? h('p', { class: 'small muted', style: { margin: 0 } }, `최신 원고(v${p.draft_version})의 첫 사진과 같습니다.`)
        : h('div', { class: 'callout warn' }, `최신 원고(v${p.draft_version})의 첫 사진은 ${p.manuscript_hero || '없음'}입니다. `,
          h('button', { class: 'btn sm primary', onclick: applyToDraft }, '원고에 반영(새 버전)'))) : null);
    if (!c) {
      put(side, status, h('p', { class: 'muted' }, '왼쪽에서 본문 첫 사진으로 쓸 사진을 고르세요. 썸네일(네이버 대표 이미지)과는 다른 선택입니다.'));
      return;
    }
    const isImg = c.kind === 'image';
    const ratioBtns = h('div', { class: 'row wrap', role: 'radiogroup', 'aria-label': '비율' },
      st.ratios.map(r => h('button', { class: `btn sm ${sel.ratio === r.key ? 'primary' : ''}`, role: 'radio', 'aria-checked': sel.ratio === r.key,
        disabled: !isImg && r.key !== 'original', onclick: () => { sel.ratio = r.key; paintSide(); } }, r.label)));
    const slider = (k, label) => h('label', { class: 'hp-slider' }, h('span', {}, label),
      h('input', { type: 'range', min: 0, max: 1, step: 0.01, value: sel[k], 'aria-label': label,
        oninput: (e) => { sel[k] = Number(e.target.value); clearTimeout(timer); timer = setTimeout(() => { img.src = previewSrc(c); }, 150); } }));
    const src = previewSrc(c);
    const img = src ? h('img', { class: 'hp-preview', src, alt: `${c.name} 미리보기`, onerror: () => toast('미리보기를 만들지 못했습니다.', 'error') })
      : h('div', { class: 'hp-preview hp-video' }, '영상은 원본 그대로 씁니다(미리보기 없음)');
    put(side, status,
      h('h3', { style: { margin: '4px 0 0' } }, c.name),
      img,
      h('div', { class: 'small muted' }, sel.ratio === 'original' ? '원본 비율 그대로 씁니다(파일 변경 없음).'
        : '미리보기는 저장하지 않습니다. 정하면 이 비율로 자른 새 파일을 결과 폴더에 만들고, 원본 사진은 그대로 둡니다.'),
      h('div', { class: 'stack', style: { gap: '6px' } }, h('b', { class: 'small' }, '비율'), ratioBtns,
        !isImg ? h('p', { class: 'small muted', style: { margin: 0 } }, 'GIF·영상은 자르지 않고 원본 비율 그대로 씁니다.') : null,
        c.portrait && sel.ratio === 'original' ? h('p', { class: 'small warn-text', style: { margin: 0 } }, '세로 사진입니다. 가로로 쓰려면 비율을 고르세요(직접 고를 때만 자릅니다).') : null),
      isImg && sel.ratio !== 'original' ? h('div', { class: 'stack', style: { gap: '4px' } }, slider('cx', '가로 위치'), slider('cy', '세로 위치')) : null,
      h('button', { class: 'btn primary', onclick: () => save(c) }, `${part}편 대표사진으로 정하기`));
  }

  async function save(c) {
    try {
      const r = await api.post(`/api/jobs/${jobId}/hero`, { part, media_id: c.media_id, ratio: sel.ratio, cx: sel.cx, cy: sel.cy });
      st = r.status; changed = true;
      toast(`${part}편 대표사진을 ${r.pick.name}(으)로 정했습니다.`, 'ok');
      paint();
    } catch (e) { toast(e.message, 'error', 8000); }
  }

  async function applyToDraft() {
    try {
      const r = await api.post(`/api/jobs/${jobId}/hero/apply`, { part });
      toast(r.mode === 'same' ? r.message : `${part}편 원고 v${r.version}을 만들어 대표사진을 반영했습니다(이전 버전은 그대로).`, 'ok');
      st = await api.get(`/api/jobs/${jobId}/hero`); changed = true;
      paint();
    } catch (e) { toast(e.message, 'error', 8000); }
  }

  function paint() {
    paintTabs();
    const p = pinfo();
    put(grid, ...(p?.candidates.length ? p.candidates.map(tile)
      : [h('p', { class: 'muted' }, '이 편에 쓸 수 있는 사진이 없습니다(전체 제외·원본 없음·다른 편 지정 제외).')]));
    paintSide();
  }

  startFromPick();
  const body = h('div', { class: 'stack' },
    h('p', { class: 'small muted', style: { margin: 0 } },
      '본문 맨 앞에 들어갈 대표사진을 직접 고릅니다. AI는 고른 파일을 그대로 쓰고, 다른 사진이면 원고를 만들지 않습니다.',
      st.motion ? ' 클라이밍은 대표 GIF·영상도 고를 수 있습니다.' : ''),
    st.parts.length > 1 ? tabs : null,
    h('div', { class: 'hp-wrap' }, grid, side));
  paint();
  await modal('본문 대표사진 고르기', body, [{ label: '닫기', value: null }], { wide: true });
  return changed;
}

// 서버 409 code=hero_missing → 대표사진 고르기 창을 열고, 모두 고르면 true(다시 시도), 아니면 false(시작하지 않음)
export async function resolveHeroMissing(e, jobId) {
  const d = e?.data;
  if (!d || d.code !== 'hero_missing') return false;
  toast(d.detail, 'warn', 8000);
  await openHeroPicker(jobId, { part: d.parts?.[0] });
  try {
    const st = await api.get(`/api/jobs/${jobId}/hero`);
    if (Object.keys(st.missing || {}).length) { toast('대표사진을 고르지 않은 편이 있어 제작을 시작하지 않았습니다.', 'info'); return false; }
    return true;
  } catch { return false; }
}
