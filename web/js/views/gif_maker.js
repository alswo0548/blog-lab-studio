import { api } from '../api.js';
import { h, clear, toast, fmtSize, put, modal } from '../ui.js';

// MP4 미리보기 → 구간·크기·FPS 선택 → FFmpeg로 GIF 생성(원본 영상 유지)
export function mountGifMaker(root, job, onCreated) {
  const videos = job.media.filter(m => m.kind === 'video');
  const gifs = job.media.filter(m => m.kind === 'gif');
  if (!videos.length) {
    root.append(h('div', { class: 'empty' }, h('h3', {}, '등록된 영상이 없습니다'),
      h('p', {}, '사진·영상 단계에서 MP4를 등록하면 원하는 구간을 GIF로 만들 수 있습니다.'),
      h('a', { class: 'btn', href: `#/job/${job.id}/media` }, '사진·영상 등록')));
    return;
  }
  let cur = videos[0];
  const video = h('video', { controls: true, preload: 'metadata', style: { width: '100%', maxHeight: '420px', background: '#000', borderRadius: '8px' } });
  const opts = { start: 0, end: 3, width: 480, fps: 12, colors: 128 };
  const est = h('span', { class: 'small muted' });
  const out = h('div', { class: 'stack' });
  // 만든 GIF를 어디에 둘지: 현재 작업 / 다른 작업 / 별도 파일(작업 자료로 넣지 않음)
  let target = 'job';
  const nameIn = h('input', { class: 'field', placeholder: '파일 이름(선택, 비우면 영상 이름·구간으로)' });
  const otherSel = h('select', { class: 'field', style: { width: 'auto', maxWidth: '100%' }, disabled: true }, h('option', { value: '' }, '작업 불러오는 중…'));
  let jobsCache = null;
  const loadJobs = async () => {
    if (jobsCache) return jobsCache;
    jobsCache = (await api.get('/api/jobs')).filter(j => j.id !== job.id);
    put(otherSel, jobsCache.length ? jobsCache.map(j => h('option', { value: j.id }, `${j.category_name} · ${j.title}`)) : h('option', { value: '' }, '다른 작업이 없습니다'));
    return jobsCache;
  };
  const targetBox = h('div', { class: 'stack tight', role: 'radiogroup', 'aria-label': 'GIF 저장 위치' },
    ...[['job', '현재 작업에 추가', '작업 자료(사진·영상 목록)에 넣어 원고·AI 자료에 쓸 수 있습니다.'],
      ['other', '다른 작업에 추가', '고른 작업의 자료로 넣습니다. 이 작업에는 넣지 않습니다.'],
      ['file', '별도 파일로만 저장', '작업 자료에 넣지 않고 결과 폴더의 GIF/별도저장에만 저장합니다.']].map(([k, t, d]) =>
      h('label', { class: 'check small', style: { alignItems: 'flex-start' } },
        h('input', { type: 'radio', name: `gif-target-${job.id}`, value: k, checked: k === target, onchange: async () => { target = k; otherSel.disabled = k !== 'other'; if (k === 'other') await loadJobs(); } }),
        h('span', {}, h('strong', {}, t), h('span', { class: 'muted' }, ` — ${d}`)))),
    otherSel);
  const num = (k, label, step, min, max) => h('label', { class: 'small' }, label,
    h('input', { class: 'field', type: 'number', step, min, max, value: opts[k], 'data-k': k, oninput: (e) => { opts[k] = parseFloat(e.target.value) || 0; estimate(); } }));
  const startIn = num('start', '시작(초)', 0.1, 0);
  const endIn = num('end', '끝(초)', 0.1, 0);

  function estimate() {
    const d = Math.max(0, opts.end - opts.start);
    const ratio = (video.videoHeight || 9) / (video.videoWidth || 16);
    const bytes = d * opts.fps * opts.width * opts.width * ratio * 0.35 * (opts.colors / 256 + 0.3);
    est.textContent = `구간 ${d.toFixed(1)}초 · 예상 용량 약 ${fmtSize(bytes)} (실제와 다를 수 있음)`;
  }
  function load(m) {
    cur = m;
    video.src = `/api/media/${m.id}/file`;
    video.onloadedmetadata = () => { opts.start = 0; opts.end = Math.min(3, video.duration || 3); syncInputs(); estimate(); };
  }
  function syncInputs() {
    root.querySelectorAll('input[data-k]').forEach(i => { i.value = opts[i.dataset.k]; });
  }
  async function make(btn) {
    btn.disabled = true; btn.textContent = '변환 중…';
    try {
      if (target === 'other' && !otherSel.value) throw new Error('GIF를 넣을 작업을 고르세요.');
      const g = await api.post(`/api/media/${cur.id}/gif`, { ...opts, target, target_job: target === 'other' ? Number(otherSel.value) : undefined, name: nameIn.value.trim() || undefined });
      if (target === 'file') {
        toast(`GIF를 별도 파일로 저장했습니다: ${g.name} (${fmtSize(g.size)}) · ${g.path}`, 'ok', 9000);
      } else if (target === 'other') {
        toast(`GIF를 다른 작업에 넣었습니다: ${g.original_name} (${fmtSize(g.size)})`, 'ok', 7000);
      } else {
        toast(`GIF를 만들었습니다: ${g.original_name} (${fmtSize(g.size)})`, 'ok', 6000);
        gifs.unshift(g);
        paintOut();
        onCreated?.(g);
      }
    } catch (e) { toast(e.message, 'error', 7000); }
    btn.disabled = false; btn.textContent = 'GIF 만들기';
  }
  async function rename(g) {
    const inp = h('input', { class: 'field', value: g.original_name.replace(/\.gif$/i, '') });
    const ok = await modal('GIF 이름 바꾸기', h('div', { class: 'stack small' }, inp,
      h('p', { class: 'muted', style: { margin: 0 } }, '원고가 이미 이 이름을 쓰고 있으면 바꿀 수 없습니다(원고의 [사진: …] 표시가 깨지지 않도록). 다른 작업에 넣은 같은 GIF의 이름은 그대로입니다.')),
    [{ label: '취소', value: false }, { label: '바꾸기', value: true, kind: 'primary' }]);
    if (!ok) return;
    try {
      const r = await api.post(`/api/media/${g.id}/rename`, { name: inp.value });
      Object.assign(g, r); paintOut(); onCreated?.(r);
      toast('이름을 바꿨습니다.', 'ok');
    } catch (e) { toast(e.message, 'error', 8000); }
  }
  async function copyTo(g) {
    const list = await loadJobs();
    if (!list.length) { toast('다른 작업이 없습니다.', 'warn'); return; }
    const sel = h('select', { class: 'field' }, list.map(j => h('option', { value: j.id }, `${j.category_name} · ${j.title}`)));
    const ok = await modal('다른 작업에도 넣기', h('div', { class: 'stack small' }, sel,
      h('p', { class: 'muted', style: { margin: 0 } }, '같은 디스크면 하드 링크로 넣어 용량을 두 번 쓰지 않습니다. 이 작업의 GIF는 그대로 남고, 어느 한쪽 작업을 지워도 다른 작업의 GIF는 지워지지 않습니다.')),
    [{ label: '취소', value: false }, { label: '넣기', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { await api.post(`/api/media/${g.id}/copy-to`, { job_id: Number(sel.value) }); toast('다른 작업에 넣었습니다.', 'ok'); } catch (e) { toast(e.message, 'error', 8000); }
  }
  function paintOut() {
    put(out, ...(gifs.length ? gifs.map(g => h('figure', { style: { margin: 0 } },
      h('img', { src: `/api/media/${g.id}/file`, alt: g.original_name, loading: 'lazy', style: { maxWidth: '100%', borderRadius: '8px', border: '1px solid var(--line-soft)' } }),
      h('figcaption', { class: 'small muted', style: { wordBreak: 'break-all', marginTop: '4px' } },
        h('div', { style: { color: 'var(--text)', fontWeight: 650 } }, g.original_name),
        `${fmtSize(g.size)} · ${g.width}×${g.height}`,
        g.note ? h('div', { class: 'faint' }, g.note) : null,
        h('div', { class: 'faint' }, `원고 표기: [GIF: ${g.original_name}]`),
        h('div', { class: 'row', style: { marginTop: '6px', gap: '6px' } },
          g.source === 'gif' ? h('button', { class: 'btn ghost sm', onclick: () => rename(g) }, '이름 바꾸기') : null,
          h('button', { class: 'btn ghost sm', onclick: () => copyTo(g) }, '다른 작업에도 넣기')))))
      : [h('p', { class: 'small muted' }, '아직 만든 GIF가 없습니다.')]));
  }

  root.append(h('div', { class: 'split' },
    h('div', { class: 'stack' },
      h('select', { class: 'field', onchange: (e) => load(videos.find(v => v.id === Number(e.target.value))) },
        videos.map(v => h('option', { value: v.id }, v.original_name))),
      video,
      h('div', { class: 'row' },
        h('button', { class: 'btn sm', onclick: () => { opts.start = +video.currentTime.toFixed(1); if (opts.end <= opts.start) opts.end = opts.start + 2; syncInputs(); estimate(); } }, '현재 위치를 시작으로'),
        h('button', { class: 'btn sm', onclick: () => { opts.end = +video.currentTime.toFixed(1); syncInputs(); estimate(); } }, '현재 위치를 끝으로'),
        h('button', { class: 'btn sm ghost', onclick: () => { video.currentTime = opts.start; video.play(); const stop = () => { if (video.currentTime >= opts.end) { video.pause(); video.removeEventListener('timeupdate', stop); } }; video.addEventListener('timeupdate', stop); } }, '구간 재생')),
      h('div', { class: 'row', style: { alignItems: 'flex-end' } }, startIn, endIn,
        h('label', { class: 'small' }, '가로 크기', h('select', { class: 'field', 'data-k': 'width', onchange: (e) => { opts.width = +e.target.value; estimate(); } },
          [320, 400, 480, 600, 720].map(w => h('option', { value: w, selected: w === 480 }, `${w}px`)))),
        h('label', { class: 'small' }, 'FPS', h('select', { class: 'field', 'data-k': 'fps', onchange: (e) => { opts.fps = +e.target.value; estimate(); } },
          [8, 10, 12, 15, 20].map(f => h('option', { value: f, selected: f === 12 }, f)))),
        h('label', { class: 'small' }, '색상 수(용량)', h('select', { class: 'field', 'data-k': 'colors', onchange: (e) => { opts.colors = +e.target.value; estimate(); } },
          [64, 128, 256].map(c => h('option', { value: c, selected: c === 128 }, c))))),
      nameIn,
      h('div', { class: 'panel flat' }, h('div', { class: 'small', style: { fontWeight: 700, marginBottom: '6px' } }, '만든 GIF 저장 위치'), targetBox),
      h('div', { class: 'row between' }, est, h('button', { class: 'btn primary', onclick: (e) => make(e.currentTarget) }, 'GIF 만들기')),
      h('p', { class: 'small muted', style: { margin: 0 } }, '원본 영상은 그대로 둡니다. GIF는 결과 폴더(GIF)에 저장되어 임시 자료 정리 때 지워지지 않으며, 원본 영상 이름·구간 정보가 AI 자료의 사진 목록에 함께 전달됩니다. 30초 이하 구간만 변환합니다.')),
    h('div', { class: 'panel' }, h('h3', {}, '만든 GIF'), out)));
  load(cur);
  paintOut();
}
