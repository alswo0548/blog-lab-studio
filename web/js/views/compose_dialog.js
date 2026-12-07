// v0.9.0 앱 합성 썸네일(숙소·제품·일상·여행) — 승인 레이아웃·고정 글꼴·레터링 PNG로 실제 사진 위에 합성.
// 미리보기는 저장하지 않는다. 저장하면 새 썸네일 버전이 생기고 기존 썸네일·원본 사진은 그대로다.
import { api } from '../api.js';
import { h, toast, modal } from '../ui.js';

export function composeBox(job, getPart, onSaved) {
  const box = h('div');
  api.get(`/api/jobs/${job.id}/compose`).then(o => {
    if (!o.kind) return;
    box.replaceChildren(h('div', { class: 'callout small', style: { marginBottom: '12px' } },
      h('div', { class: 'row between' },
        h('span', {}, h('strong', {}, '앱 합성 썸네일'), ` — ${o.note}`),
        h('button', { class: 'btn sm', onclick: () => openCompose(job, o, getPart(), onSaved) }, '썸네일 합성')),
      o.fonts.ok ? null : h('div', { class: 'muted', style: { marginTop: '4px' } }, `글꼴 준비 필요: ${o.fonts.message}`)));
  }).catch(() => {});
  return box;
}

async function openCompose(job, o, part, onSaved) {
  const photos = o.photos.filter(p => p.available);
  // v0.9.4 여행: 이번 원고에서 AI가 고른 실제 사진·영문 지역명·레터링을 기본값으로(자동 저장 없음 — 미리보기 후 사용자가 저장)
  const sug = (o.suggest || {})[String(part)] || {};
  const sugPhotos = (sug.photos || []).filter(id => photos.some(p => p.id === id));
  const photoSel = o.photo_slots.map((label, i) => h('select', { class: 'field', 'aria-label': `사진 — ${label}` },
    ...photos.map((p, k) => h('option', { value: p.id, selected: sugPhotos.length === o.photo_slots.length ? p.id === sugPhotos[i] : k === Math.min(i, photos.length - 1) },
      `${p.name}${p.part ? ` (${p.part}편)` : ''}`))));
  const inputs = Object.fromEntries(o.fields.map(f => [f.key, h('input', { class: 'field', value: (sug[f.key] ?? f.default) || '', 'aria-label': f.label })]));
  const letSel = (kind, label, pick) => h('select', { class: 'field', 'aria-label': label },
    h('option', { value: '' }, '— 레터링 PNG 고르기 —'),
    ...o.letterings.filter(l => l.kind === kind).map(l => h('option', { value: l.src, selected: !!pick && l.src === pick }, `${l.text} · ${l.label}`)));
  const regionLet = o.kind === 'travel' ? letSel('region', '지역명 레터링', sug.region_lettering) : null;
  const subLet = o.kind === 'travel' ? letSel('subtitle', '부제 레터링', sug.subtitle_lettering) : null;
  const img = h('img', { alt: '합성 미리보기', style: { maxWidth: '100%', maxHeight: '420px', objectFit: 'contain', display: 'none', alignSelf: 'center' } });
  const msg = h('div');
  const payload = () => ({ part, photos: photoSel.map(s => Number(s.value)),
    ...Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value])),
    region_lettering: regionLet?.value || '', subtitle_lettering: subLet?.value || '' });

  const body = h('div', { class: 'stack small' },
    h('p', { class: 'muted', style: { margin: 0 } }, `${part}편 썸네일 · ${o.note}`),
    sug.source === 'ai_selection' ? h('div', { class: 'callout small' }, '이번 원고에서 AI가 고른 실제 사진·영문 지역명·레터링으로 채웠습니다. 미리보기로 확인한 뒤 저장하세요.') : null,
    photos.length ? null : h('div', { class: 'callout warn' }, '이 작업에 올린 사진이 없거나 임시 자료가 정리됐습니다. 사진·영상 단계에서 사진을 다시 올리세요.'),
    h('div', { class: 'stack tight' }, ...o.photo_slots.map((label, i) => h('label', { class: 'row' }, h('span', { style: { width: '90px' } }, label), photoSel[i]))),
    ...o.fields.map(f => h('label', { class: 'row' }, h('span', { style: { width: '180px' } }, f.label), inputs[f.key])),
    regionLet ? h('label', { class: 'row' }, h('span', { style: { width: '180px' } }, '지역명 레터링(흰 손글씨)'), regionLet) : null,
    subLet ? h('label', { class: 'row' }, h('span', { style: { width: '180px' } }, '부제 레터링(검은 손글씨)'), subLet) : null,
    o.kind === 'travel' ? h('p', { class: 'muted', style: { margin: 0 } },
      '손글씨는 글꼴로 그리지 않습니다. 이번 결과/레터링/ 또는 보관함의 승인 레터링 PNG만 씁니다. 저장 후 ‘레터링 확인 필요’ 상태가 됩니다.') : null,
    msg, img);

  async function preview() {
    msg.replaceChildren();
    try {
      const r = await fetch(`/api/jobs/${job.id}/compose`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...payload(), preview: true }) });
      if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || `미리보기 실패 (${r.status})`); }
      const url = URL.createObjectURL(await r.blob());
      if (img.src) URL.revokeObjectURL(img.src);
      img.src = url; img.style.display = '';
      return true;
    } catch (e) { msg.replaceChildren(h('div', { class: 'callout err small' }, e.message)); return false; }
  }
  async function save() {
    try {
      const r = await api.post(`/api/jobs/${job.id}/compose`, payload());
      toast(`${part}편 썸네일을 새 버전으로 저장했습니다(기존 썸네일은 그대로).`, 'ok', 6000);
      onSaved?.(r.thumbnail);
      return true;
    } catch (e) { msg.replaceChildren(h('div', { class: 'callout err small' }, e.message)); return false; }
  }

  let closeFn = null;
  modal('앱 합성 썸네일', body, [], { bind: (c) => { closeFn = c; } });
  body.closest('.modal')?.append(h('div', { class: 'modal-foot' },
    h('button', { class: 'btn', onclick: () => { if (img.src) URL.revokeObjectURL(img.src); closeFn?.(null); } }, '닫기'),
    h('button', { class: 'btn', onclick: preview }, '미리보기'),
    h('button', { class: 'btn primary', onclick: async () => { if (await save()) { if (img.src) URL.revokeObjectURL(img.src); closeFn?.(true); } } }, '새 썸네일로 저장')));
}
