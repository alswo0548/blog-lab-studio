import { api } from '../api.js';
import { h, clear, toast, confirmDialog, fmtSize, modal, put } from '../ui.js';
import { openThumbPicker } from './thumb_picker.js';
import { openHeroPicker } from './hero_picker.js';
import { pickPendingFolder, openFolder } from './folder_pick.js';

const ACCEPT = '.jpg,.jpeg,.png,.webp,.gif,.zip,.mp4,.mov,.m4v';
const KIND = { image: '사진', gif: 'GIF', video: '영상' };
// v1.0.1 보완: 파일 이름 용도 표시(사용금지·쇼츠) — 블로그·여행 쇼츠 공통 기준
const USE_CHIP = { shorts_only: ['', '쇼츠 전용 · 블로그 사용 안 함'], banned: ['', '사용금지 · 제작 제외'], unclear: ['warn', '용도 확인 필요'] };
const USE_CHOICE = { all: '블로그·쇼츠 모두 사용', shorts_only: '쇼츠 전용(블로그 사용 금지)', banned: '사용하지 않음' };

export function uploadFiles(jobId, files, onProgress) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    [...files].forEach(f => fd.append('files', f, f.name));
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `/api/jobs/${jobId}/media`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch { /* 빈 응답 */ }
      xhr.status < 300 ? resolve(data) : reject(new Error(data.detail || `업로드 실패 (${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error('업로드 중 연결이 끊겼습니다.'));
    xhr.send(fd);
  });
}

export async function renderMedia(root, ctx) {
  const job = ctx.job;
  let media = job.media;
  const thumbSlots = ctx.cat.thumbnail?.slots?.length || 0;
  const filter = { mode: 'all', part: '' };
  const grid = h('div', { class: 'media-grid' });
  const summary = h('div', { class: 'stack' });
  const prog = h('div', { class: 'progress hidden', style: { marginTop: '10px' } }, h('i', { style: { width: '0%' } }));
  const fileIn = h('input', { type: 'file', multiple: true, accept: ACCEPT, class: 'hidden', onchange: (e) => { doUpload(e.target.files); e.target.value = ''; } });

  async function refresh() {
    const j = await ctx.reload();
    media = j.media;
    paint();
  }

  function report(r) {
    toast(`${r.added}개 파일을 등록했습니다.` + (r.skipped.length ? ` ${r.skipped.length}개는 건너뛰었습니다.` : ''), r.skipped.length ? 'warn' : 'ok');
    if (r.skipped.length || r.renamed?.length) {
      modal('등록 결과 확인', h('div', { class: 'stack small' },
        r.renamed?.length ? h('div', {}, h('strong', {}, '이름이 같은 다른 파일이라 이름을 구분했습니다'),
          h('ul', {}, r.renamed.map(x => h('li', {}, `${x.from} → ${x.to}`)))) : null,
        r.skipped.length ? h('div', {}, h('strong', {}, '건너뛴 파일'), h('ul', {}, r.skipped.slice(0, 80).map(s => h('li', {}, `${s.name} — ${s.reason}`)))) : null),
      [{ label: '확인', value: true, kind: 'primary' }]);
    }
  }

  async function doUpload(files) {
    if (!files?.length) return;
    prog.classList.remove('hidden');
    const bar = prog.firstChild;
    try {
      const r = await uploadFiles(job.id, files, (p) => { bar.style.width = `${Math.round(p * 100)}%`; });
      report(r);
      await refresh();
    } catch (e) { toast(e.message, 'error', 7000); }
    prog.classList.add('hidden'); bar.style.width = '0%';
  }

  async function pickFromPC(mode) {
    toast('Windows 파일 선택 창을 열었습니다. 창이 안 보이면 작업 표시줄을 확인하세요.', 'info', 5000);
    try {
      const r = await api.post(`/api/jobs/${job.id}/media/pick`, { mode });
      if (r.cancelled) return;
      report(r);
      await refresh();
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  // v0.7.0(BL-07) 업로드 예정 폴더에서 고르기 · 연결된 폴더 표시
  const linkedBox = h('div', { class: 'small pc-linked' });
  async function paintLinked() {
    let r;
    try { r = await api.get('/api/folders/pending-list'); } catch { put(linkedBox); return; }
    const mine = (r.items || []).filter(i => i.job_id === job.id);
    put(linkedBox, mine.map(i => h('div', { class: 'row', style: { gap: '6px', flexWrap: 'nowrap' } },
      h('span', { class: 'muted' }, '연결된 폴더'), h('span', { class: 'mono-path', title: i.path }, `${i.category} › ${i.name}`),
      h('button', { class: 'btn ghost sm', onclick: () => openFolder(i.path) }, '탐색기에서 열기'))));
  }
  async function pickPending() {
    const r = await pickPendingFolder(job);
    if (!r) return;
    report(r);
    await refresh();
    paintLinked();
  }

  const patch = async (m, body) => {
    try {
      const nm = await api.patch(`/api/media/${m.id}`, body);
      Object.assign(m, nm);
      paintSummary();
    } catch (e) { toast(e.message, 'error'); }
  };

  const pickThumbs = () => {
    if (!media.some(m => m.kind === 'image')) { toast('먼저 사진을 등록하세요.', 'warn'); return; }
    openThumbPicker({ ...job, media }, ctx.cat, async (changed) => { if (changed) await refresh(); });
  };

  // v0.9.1 FIX-02: 본문 대표사진(첫 사진) — 썸네일 후보와 별개로 사용자가 직접 고른다
  const heroBox = h('div', { class: 'panel hidden' });
  async function paintHero() {
    let st;
    try { st = await api.get(`/api/jobs/${job.id}/hero`); } catch { heroBox.classList.add('hidden'); return; }
    if (!st.enabled) { heroBox.classList.add('hidden'); return; }
    heroBox.classList.remove('hidden');
    const miss = Object.keys(st.missing || {});
    put(heroBox, h('h3', {}, '본문 대표사진'),
      h('div', { class: 'stack small', style: { gap: '4px', overflowWrap: 'anywhere' } }, st.parts.map(p => h('div', {},
        h('b', {}, `${p.part}편: `), p.pick ? p.pick.name : '아직 고르지 않음',
        p.problem ? ` — ${p.problem}` : '', p.pick && p.draft_version && !p.applied && !p.problem ? ' — 원고에 아직 반영 안 됨' : ''))),
      miss.length && st.required ? h('div', { class: 'callout warn' }, `${miss.map(x => `${x}편`).join(', ')} 대표사진을 고르기 전에는 제작을 시작하지 않습니다.`) : null,
      h('button', { class: `btn ${miss.length ? 'primary' : ''}`, style: { width: '100%', marginTop: '8px' },
        onclick: async () => { if (await openHeroPicker(job.id)) paintHero(); } }, '대표사진 고르기'));
  }

  // 파일 이름에 용도 표시가 있는 파일: 파일 이름 기준(쇼츠 전용·사용금지·용도 확인 필요)을 보여 주고 사용자가 용도를 정한다
  function useRow(m) {
    const box = h('div', { class: 'row small', style: { gap: '4px', flexWrap: 'wrap' } });
    const paintUse = () => {
      const [cls, label] = USE_CHIP[m.use.effective] || ['ok', '블로그·쇼츠 사용'];
      const sel = h('select', { class: 'field', 'aria-label': '용도', title: '파일 이름·원본은 바꾸지 않고 이 작업의 확인 기록에만 남깁니다' },
        h('option', { value: '' }, '파일 이름 기준 따르기'),
        ...Object.entries(USE_CHOICE).map(([k, v]) => h('option', { value: k, selected: m.use.decided === k }, v)));
      sel.onchange = async () => {
        try {
          const r = await api.post(`/api/media/${m.id}/use`, { use: sel.value });
          m.use = r.use; paintUse(); paintSummary();
          toast('용도를 저장했습니다.', 'ok');
        } catch (e) { toast(e.message, 'error'); }
      };
      put(box, h('span', { class: `chip ${cls}`, title: m.use.label || '' }, m.use.decided ? `${label} (직접 정함)` : label), sel);
    };
    paintUse();
    return box;
  }

  let dragId = null;
  function card(m) {
    const el = h('div', { class: `mcard ${m.excluded ? 'excluded' : ''}`, draggable: 'true', 'data-id': m.id,
      ondragstart: (e) => { dragId = m.id; el.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; },
      ondragend: () => { el.classList.remove('dragging'); grid.querySelectorAll('.drop-target').forEach(x => x.classList.remove('drop-target')); },
      ondragover: (e) => { if (dragId && dragId !== m.id) { e.preventDefault(); el.classList.add('drop-target'); } },
      ondragleave: () => el.classList.remove('drop-target'),
      ondrop: async (e) => {
        e.preventDefault();
        if (!dragId || dragId === m.id) return;
        const ids = media.map(x => x.id).filter(id => id !== dragId);
        ids.splice(ids.indexOf(m.id), 0, dragId);
        dragId = null;
        await api.post(`/api/jobs/${job.id}/media/order`, { ids });
        await refresh();
      } },
      h('div', { class: 'mthumb' },
        h('img', { src: `/api/media/${m.id}/preview`, alt: m.original_name, loading: 'lazy', onerror: (e) => { e.target.style.visibility = 'hidden'; } }),
        m.thumb_candidate ? h('span', { class: 'chip teal badge' }, m.thumb_slot ? `썸네일 후보 · ${(ctx.cat.thumbnail?.slots || []).find(x => x.key === m.thumb_slot)?.label || m.thumb_slot}` : '썸네일 후보') : null,
        m.kind !== 'image' ? h('span', { class: 'chip kind' }, KIND[m.kind]) : null,
        m.available === false ? h('span', { class: 'chip err missing' }, '원본 없음') : null),
      h('div', { class: 'mname', title: m.rel_path ? `${m.rel_path}/${m.original_name}` : m.original_name }, m.original_name),
      m.use && (m.use.rule || m.use.decided) ? useRow(m) : null,
      h('div', { class: 'mctl' },
        h('span', { class: 'faint' }, [m.width ? `${m.width}×${m.height}` : '', fmtSize(m.size), m.rel_path].filter(Boolean).join(' · ')),
        h('span', { class: 'faint', title: m.src_path || '작업별 임시 폴더의 사본 — 작업 정리 때 삭제됩니다' }, m.source === 'gif' ? '결과 폴더(GIF)' : m.src_path ? 'PC 원본 참조' : '임시 사본'),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!m.thumb_candidate, onchange: (e) => { patch(m, { thumb_candidate: e.target.checked }); paint(); } }), '후보'),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!m.excluded, onchange: (e) => { patch(m, { excluded: e.target.checked }); el.classList.toggle('excluded', e.target.checked); } }), '전체 제외'),
        m.kind === 'image' ? h('label', { class: 'check', title: '제작 자료에 축소하지 않은 원본 크기로 넣습니다(위치 정보 제거 설정은 그대로 적용)' },
          h('input', { type: 'checkbox', checked: !!m.full_quality, onchange: (e) => patch(m, { full_quality: e.target.checked }) }), '원본 화질') : null,
        h('label', { class: 'check' }, '편', h('input', { type: 'number', min: 1, max: 20, value: m.part ?? '', style: { width: '52px' }, onchange: (e) => patch(m, { part: e.target.value }) })),
        h('input', { type: 'text', placeholder: '묶음 이름 (여러 장 묶음)', value: m.group_name, onchange: (e) => patch(m, { group_name: e.target.value }) }),
        h('input', { type: 'text', placeholder: '보충 메모 (파일명으로 모를 때만)', value: m.note, onchange: (e) => patch(m, { note: e.target.value }) }),
        h('div', { class: 'row between', style: { width: '100%' } },
          h('a', { class: 'btn ghost sm', href: `/api/media/${m.id}/file`, target: '_blank' }, '원본 보기'),
          h('button', { class: 'btn ghost sm', onclick: async () => {
            if (!await confirmDialog('작업에서 빼기', `‘${m.original_name}’을 이 작업에서 뺄까요?\n${m.src_path ? 'PC의 원래 파일은 그대로 둡니다(목록에서만 빠짐).' : '작업별 임시 사본만 삭제됩니다. PC의 원래 파일과는 관계없습니다.'}`, '빼기', true)) return;
            await api.del(`/api/media/${m.id}`); await refresh();
          } }, '빼기'))));
    return el;
  }

  function filtered() {
    return media.filter(m =>
      (filter.mode === 'all' || (filter.mode === 'cand' && m.thumb_candidate) || (filter.mode === 'excl' && m.excluded) || (filter.mode === 'video' && m.kind !== 'image'))
      && (!filter.part || String(m.part ?? '') === filter.part));
  }

  function paintSummary() {
    const cand = media.filter(m => m.thumb_candidate && !m.excluded).length;
    const parts = [...new Set(media.map(m => m.part).filter(Boolean))].sort((a, b) => a - b);
    const dupNames = media.filter((m, i) => media.findIndex(x => x.original_name === m.original_name) !== i);
    put(summary, 
      h('dl', { class: 'kv' },
        h('dt', {}, '전체'), h('dd', {}, `${media.length}개 (사진 ${media.filter(m => m.kind === 'image').length} · 영상 ${media.filter(m => m.kind === 'video').length} · GIF ${media.filter(m => m.kind === 'gif').length})`),
        h('dt', {}, '썸네일 후보'), h('dd', {}, `${cand}장`),
        h('dt', {}, '전체 제외'), h('dd', {}, `${media.filter(m => m.excluded).length}개`),
        h('dt', {}, '편 지정'), h('dd', {}, parts.length ? parts.map(p => `${p}편`).join(', ') : '없음')),
      thumbSlots >= 3 && cand < 3 ? h('div', { class: 'callout warn' }, `썸네일 후보가 ${cand}장입니다. 이 카테고리 썸네일은 후보 사진 안에서 고르므로 파일명에 ‘썸네일 후보’를 붙이거나 ‘후보’를 체크해 3장 이상 지정하세요.`) : null,
      dupNames.length ? h('div', { class: 'callout warn' }, `같은 원본 파일명이 ${dupNames.length}개 있습니다. 원고의 [사진: 파일명] 표시가 모호해질 수 있습니다.`) : null,
      media.some(m => m.available === false) ? h('div', { class: 'callout warn' }, `원본을 찾을 수 없는 파일이 ${media.filter(m => m.available === false).length}개 있습니다. 원래 폴더에서 옮겼거나 임시 자료를 정리한 경우입니다. 다시 등록하거나 작업에서 빼세요.`) : null,
      h('p', { class: 'small muted', style: { margin: 0 } }, '파일명에 ‘썸네일 후보’(띄어쓰기 무관)가 있으면 자동으로 후보 표시됩니다. 후보 사진도 본문에 쓸 수 있습니다. ZIP 안의 ‘1일차’ 같은 폴더는 편 번호로 연결됩니다.'));
    const partSel = root.querySelector('#part-filter');
    if (partSel) {
      const cur = filter.part;
      put(partSel, h('option', { value: '' }, '모든 편'), parts.map(p => h('option', { value: String(p), selected: cur === String(p) }, `${p}편`)));
    }
  }

  function paint() {
    const list = filtered();
    put(grid, ...(list.length ? list.map(card) : [h('p', { class: 'muted' }, media.length ? '조건에 맞는 파일이 없습니다.' : '아직 등록한 사진이 없습니다.')]));
    paintSummary();
  }

  const drop = h('div', { class: 'drop', tabindex: 0, role: 'button',
    onclick: () => fileIn.click(), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileIn.click(); } },
    ondragover: (e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); drop.classList.add('over'); } },
    ondragleave: () => drop.classList.remove('over'),
    ondrop: (e) => { e.preventDefault(); drop.classList.remove('over'); doUpload(e.dataTransfer.files); } },
    h('strong', {}, '사진·영상·ZIP을 끌어다 놓거나 클릭해 선택'),
    h('span', {}, 'JPG · PNG · WEBP · GIF · MP4 · MOV · ZIP — 브라우저로 받은 파일은 이 작업의 임시 사본으로 두고 작업 정리 때 지웁니다.'));
  const pcBox = h('div', { class: 'pc-pick' },
    h('div', {}, h('strong', {}, 'PC에서 바로 등록 (복사 없음 · 권장)'),
      h('div', { class: 'small muted' }, '원본은 원래 폴더에 그대로 두고 위치만 기억합니다. 압축하거나 옮길 필요가 없습니다. 폴더를 고르면 하위 ‘1일차’ 같은 폴더가 편 번호로 연결됩니다.')),
    h('div', { class: 'row' },
      h('button', { class: 'btn primary sm', onclick: () => pickFromPC('folder') }, '폴더 선택'),
      h('button', { class: 'btn sm', onclick: () => pickFromPC('files') }, '파일 선택'),
      h('button', { class: 'btn sm', title: '블로그 관리 폴더의 ‘업로드 예정’ 글 폴더 목록에서 고릅니다', onclick: pickPending }, '업로드 예정 폴더에서')),
    linkedBox);

  const modeBtns = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } }, [['all', '전체'], ['cand', '썸네일 후보'], ['excl', '제외'], ['video', '영상·GIF']].map(([k, l]) =>
    h('button', { class: `tab ${filter.mode === k ? 'active' : ''}`, onclick: (e) => { filter.mode = k; modeBtns.querySelectorAll('.tab').forEach(t => t.classList.remove('active')); e.target.classList.add('active'); paint(); } }, l)));

  root.append(h('div', { class: 'split' },
    h('div', {},
      h('div', { class: 'panel stack' }, pcBox, drop, prog, fileIn),
      h('div', { class: 'row between', style: { marginTop: '16px' } }, modeBtns,
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', onclick: pickThumbs }, '후보 크게 보기'),
          h('select', { id: 'part-filter', class: 'field', style: { width: 'auto' }, onchange: (e) => { filter.part = e.target.value; paint(); } }),
          h('span', { class: 'small faint' }, '카드를 끌어 순서 변경'))),
      grid),
    h('div', { class: 'sticky stack' },
      h('div', { class: 'panel' }, h('h3', {}, '등록 현황'), summary,
        h('button', { class: 'btn primary', style: { width: '100%', marginTop: '12px' }, onclick: pickThumbs }, '썸네일 후보 크게 보며 고르기')),
      heroBox,
      h('div', { class: 'row' },
        h('button', { class: 'btn', onclick: () => ctx.go('form') }, '이전: 질문지'),
        h('button', { class: 'btn primary grow', onclick: () => ctx.go('generate') }, '다음: 제작 자료')))));
  paint();
  paintLinked();
  paintHero();
}
