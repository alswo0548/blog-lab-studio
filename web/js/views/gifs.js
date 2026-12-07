// GIF·영상 변환(v0.7.0 BL-04): 작업과 무관한 단독 변환기가 기본. 영상을 끌어다 놓으면 블로그용 기본값으로 바로 변환한다.
// 원본 영상은 바꾸지 않는다(올린 사본만 사용). 작업 영상에서 만드는 기존 기능은 ‘작업 영상에서 만들기’ 탭에 그대로.
import { api, download } from '../api.js';
import { h, clear, put, toast, fmtSize, fmtDate, modal } from '../ui.js';
import { mountGifMaker } from './gif_maker.js';

export async function renderGifs(view, jobId) {
  const box = h('div');
  const tabs = h('div', { class: 'row', role: 'tablist', style: { gap: '6px' } },
    h('a', { class: `tab ${jobId ? '' : 'active'}`, href: '#/gifs', role: 'tab', 'aria-selected': !jobId }, '영상 올려서 변환'),
    h('a', { class: `tab ${jobId ? 'active' : ''}`, href: '#/gifs/job', role: 'tab', 'aria-selected': !!jobId }, '작업 영상에서 만들기'));
  view.append(h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, 'GIF·영상 변환'), h('p', {}, '영상을 올리면 블로그에 맞는 GIF로 바로 바꿉니다. 원본 영상은 바뀌지 않습니다.')), tabs), box);
  if (jobId) return renderJobMode(box, jobId === 'job' ? null : Number(jobId));
  return renderStandalone(box);
}

async function renderJobMode(box, jobId) {
  const jobs = await api.get('/api/jobs');
  const sel = h('select', { class: 'field', style: { width: 'auto', maxWidth: '420px' }, 'aria-label': '작업 선택', onchange: (e) => { location.hash = e.target.value ? `#/gifs/${e.target.value}` : '#/gifs/job'; } },
    h('option', { value: '' }, '작업 선택(영상이 있는 작업)'), jobs.map(j => h('option', { value: j.id, selected: j.id === jobId }, `${j.category_name} · ${j.title}`)));
  box.append(h('div', { class: 'row', style: { marginBottom: '14px' } }, sel,
    h('span', { class: 'small muted' }, '작업에 등록한 영상에서 구간을 골라 GIF를 만들고 작업 자료에 넣습니다.')));
  if (!jobId) return;
  const job = await api.get(`/api/jobs/${jobId}`);
  const inner = h('div');
  box.append(inner);
  mountGifMaker(inner, job);
}

function renderStandalone(box) {
  const opt = { width: 480, fps: 12, seconds: 6, auto: true };
  const items = [];               // {id, name, size, duration, start, end, state, gif, error}
  let busy = false;
  let outDir = '';
  const queue = h('div', { class: 'stack' });
  const progress = h('div', { class: 'gt-progress hidden' });
  const results = h('div');
  const dirLine = h('div', { class: 'small muted' });
  const file = h('input', { type: 'file', accept: 'video/mp4,video/quicktime,.mp4,.mov,.m4v', multiple: true, class: 'hidden', onchange: (e) => upload([...e.target.files]) });
  const drop = h('div', { class: 'drop', role: 'button', tabindex: '0', onclick: () => file.click(), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); file.click(); } } },
    h('strong', {}, '영상을 여기에 끌어다 놓거나 눌러서 고르세요'), 'MP4 · MOV · M4V, 여러 개 가능');
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); upload([...e.dataTransfer.files]); });

  const sel = (k, label, values, fmt) => h('label', { class: 'stack tight small' }, h('span', { class: 'muted' }, label),
    h('select', { class: 'field', style: { width: 'auto' }, onchange: (e) => { opt[k] = Number(e.target.value); } },
      values.map(v => h('option', { value: v, selected: opt[k] === v }, fmt(v)))));
  const autoBox = h('input', { type: 'checkbox', checked: true, onchange: (e) => { opt.auto = e.target.checked; } });
  const settings = h('div', { class: 'row', style: { gap: '14px', alignItems: 'flex-end', flexWrap: 'wrap' } },
    sel('width', '가로 크기', [320, 480, 640, 720], v => `${v}px${v === 480 ? '(블로그 권장)' : ''}`),
    sel('fps', '초당 장면(FPS)', [8, 10, 12, 15, 20], v => `${v}${v === 12 ? '(권장)' : ''}`),
    sel('seconds', '최대 길이', [3, 4, 6, 8, 10, 15], v => `${v}초${v === 6 ? '(권장)' : ''}`),
    h('label', { class: 'check small' }, autoBox, '올리면 바로 변환'));

  async function upload(files) {
    if (!files.length) return;
    const fd = new FormData();
    files.forEach(f => fd.append('files', f));
    toast(`영상 ${files.length}개를 올리는 중…`, 'info');
    let r;
    try { r = await api.form('/api/gif-tool/upload', fd); } catch (e) { toast(e.message, 'error', 7000); return; }
    r.skipped.forEach(s => toast(`${s.name}: ${s.reason}`, 'warn', 7000));
    for (const it of r.items) {
      const dur = it.duration || opt.seconds;
      items.push({ ...it, start: 0, end: Math.min(dur, opt.seconds), state: opt.auto ? 'wait' : 'ready', width: opt.width, fps: opt.fps });
    }
    paintQueue();
    if (opt.auto) runQueue();
  }

  async function runQueue() {
    if (busy) return;
    busy = true;
    try {
      for (const it of items) {
        if (it.state !== 'wait') continue;
        it.state = 'run'; paintQueue();
        try {
          it.gif = await api.post(`/api/gif-tool/convert/${it.id}`, { start: it.start, end: it.end, width: it.width, fps: it.fps });
          it.state = 'done';
        } catch (e) { it.state = 'fail'; it.error = e.message; }
        paintQueue();
      }
    } finally { busy = false; loadResults(); }
  }

  function paintQueue() {
    const total = items.length;
    const done = items.filter(i => i.state === 'done' || i.state === 'fail').length;
    const running = items.some(i => i.state === 'run' || i.state === 'wait');
    progress.classList.toggle('hidden', !total);
    put(progress, h('div', { class: 'row small', style: { justifyContent: 'space-between' } },
      h('span', {}, running ? `변환 중 ${done}/${total}` : `완료 ${items.filter(i => i.state === 'done').length}/${total}`),
      items.some(i => i.state === 'fail') ? h('span', { style: { color: 'var(--err)' } }, `실패 ${items.filter(i => i.state === 'fail').length}개`) : null),
    h('div', { class: 'progress' }, h('i', { style: { width: `${total ? Math.round(done / total * 100) : 0}%` } })));
    put(queue, items.map(it => itemRow(it)));
  }

  function itemRow(it) {
    const label = { wait: '대기', run: '변환 중…', done: '완료', fail: '실패', ready: '변환 전' }[it.state];
    const chip = { done: 'ok', fail: 'err', run: 'teal', wait: '', ready: 'warn' }[it.state];
    const num = (k, step) => h('input', { class: 'field gt-num', type: 'number', step, min: 0, value: it[k], disabled: it.state === 'run' || it.state === 'wait',
      oninput: (e) => { it[k] = parseFloat(e.target.value) || 0; } });
    return h('div', { class: 'gt-item' },
      h('div', { class: 'gt-prev' }, it.gif ? h('img', { src: `${it.gif.url}&t=${Date.now()}`, alt: `${it.name} GIF 미리보기` })
        : h('video', { src: `/api/gif-tool/source/${it.id}#t=0.5`, preload: 'metadata', muted: true })),
      h('div', { class: 'stack tight grow', style: { minWidth: 0 } },
        h('div', { class: 'row', style: { gap: '8px' } }, h('strong', { class: 'clip1' }, it.name), h('span', { class: `chip ${chip}` }, label)),
        h('div', { class: 'small muted' }, `${fmtSize(it.size)}${it.duration ? ` · ${it.duration.toFixed(1)}초` : ''}${it.width ? '' : ''}`,
          it.gif ? ` → ${it.gif.name} (${fmtSize(it.gif.size)})` : ''),
        it.error ? h('div', { class: 'small', style: { color: 'var(--err)' } }, it.error) : null,
        h('div', { class: 'row small', style: { gap: '8px', flexWrap: 'wrap' } },
          h('label', { class: 'row', style: { gap: '4px' } }, '시작', num('start', 0.1), '초'),
          h('label', { class: 'row', style: { gap: '4px' } }, '끝', num('end', 0.1), '초'),
          h('label', { class: 'row', style: { gap: '4px' } }, '가로', h('select', { class: 'field gt-num', onchange: (e) => { it.width = Number(e.target.value); } },
            [320, 480, 640, 720].map(v => h('option', { value: v, selected: it.width === v }, `${v}px`)))),
          h('label', { class: 'row', style: { gap: '4px' } }, 'FPS', h('select', { class: 'field gt-num', onchange: (e) => { it.fps = Number(e.target.value); } },
            [8, 10, 12, 15, 20].map(v => h('option', { value: v, selected: it.fps === v }, v)))))),
      h('div', { class: 'stack tight', style: { alignItems: 'flex-end' } },
        it.gif ? h('button', { class: 'btn sm primary', onclick: () => download(`${it.gif.url}&download=1`) }, '내려받기') : null,
        it.state !== 'run' && it.state !== 'wait' ? h('button', { class: 'btn sm', onclick: () => { it.state = 'wait'; it.error = ''; paintQueue(); runQueue(); } }, it.gif ? '다시 변환' : '변환') : null,
        it.state !== 'run' && it.state !== 'wait' ? h('button', { class: 'btn ghost sm', title: '목록에서 빼고 올린 사본을 지웁니다(만든 GIF·PC 원본은 그대로)', onclick: async () => {
          await api.del(`/api/gif-tool/upload/${it.id}`).catch(() => null);
          items.splice(items.indexOf(it), 1); paintQueue();
        } }, '빼기') : null));
  }

  const picked = new Set();
  async function loadResults() {
    let r;
    try { r = await api.get('/api/gif-tool/results'); } catch (e) { put(results, h('div', { class: 'callout err' }, e.message)); return; }
    outDir = r.dir;
    put(dirLine, '저장 위치: ', h('span', { class: 'mono-path' }, outDir));
    for (const n of [...picked]) if (!r.items.some(g => g.name === n)) picked.delete(n);
    const zipBtn = h('button', { class: 'btn sm', disabled: !picked.size, onclick: async () => {
      try {
        const res = await fetch('/api/gif-tool/zip', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ names: [...picked] }) });
        if (!res.ok) throw new Error((await res.json()).detail || '내려받기 실패');
        const url = URL.createObjectURL(await res.blob());
        const a = h('a', { href: url, download: 'GIF 변환.zip' }); document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
      } catch (e) { toast(e.message, 'error'); }
    } }, `선택한 ${picked.size}개 내려받기(ZIP)`);
    put(results, h('div', { class: 'panel-title' }, h('h2', {}, '만든 GIF'),
      h('div', { class: 'row', style: { gap: '6px' } },
        r.items.length ? h('button', { class: 'btn ghost sm', onclick: () => { if (picked.size === r.items.length) picked.clear(); else r.items.forEach(g => picked.add(g.name)); loadResults(); } }, picked.size === r.items.length ? '선택 해제' : '모두 선택') : null,
        zipBtn)),
    r.items.length ? h('div', { class: 'media-grid', style: { marginTop: 0 } }, r.items.map(g => h('div', { class: `mcard ${picked.has(g.name) ? 'gt-picked' : ''}` },
      h('div', { class: 'mthumb', style: { cursor: 'pointer' }, onclick: () => modal(g.name, h('img', { src: g.url, alt: g.name, style: { maxWidth: '100%', display: 'block', margin: '0 auto' } })) },
        h('img', { src: g.url, alt: '', loading: 'lazy' })),
      h('div', { class: 'mname', title: g.name }, g.name),
      h('div', { class: 'mctl' },
        h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: picked.has(g.name), onchange: (e) => { if (e.target.checked) picked.add(g.name); else picked.delete(g.name); loadResults(); } }), fmtSize(g.size)),
        h('button', { class: 'btn ghost sm', onclick: () => download(`${g.url}&download=1`) }, '받기')),
      h('div', { class: 'small faint', style: { padding: '0 10px 8px' } }, fmtDate(new Date(g.mtime * 1000).toISOString())))))
      : h('p', { class: 'muted small' }, '아직 만든 GIF가 없습니다. 위에 영상을 올려 보세요.'));
  }

  async function changeDir() {
    const s = (await api.get('/api/settings')).settings;
    const inp = h('input', { class: 'field', value: s.gif_tool_dir || '', placeholder: '비우면 결과 폴더\\GIF 변환' });
    const ok = await modal('GIF 저장 위치', h('div', { class: 'stack small' },
      h('p', { style: { margin: 0 } }, '변환한 GIF를 둘 폴더의 전체 경로를 적으세요. 같은 이름이 있으면 덮어쓰지 않고 번호를 붙입니다.'), inp,
      h('p', { class: 'muted', style: { margin: 0 } }, '임시 작업 폴더·프로그램 폴더·원본 참고자료 폴더는 쓸 수 없습니다.')),
    [{ label: '취소', value: false }, { label: '저장', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { await api.put('/api/settings', { gif_tool_dir: inp.value.trim() }); toast('저장 위치를 바꿨습니다.', 'ok'); loadResults(); } catch (e) { toast(e.message, 'error', 7000); }
  }

  clear(box);
  box.append(
    h('div', { class: 'split gt-split' },
      h('div', { class: 'stack' },
        h('div', { class: 'panel stack' }, drop, file, settings, progress, queue)),
      h('div', { class: 'panel stack small' },
        h('h3', { style: { margin: 0 } }, '저장'),
        dirLine,
        h('div', { class: 'row', style: { gap: '6px' } },
          h('button', { class: 'btn sm', onclick: () => api.post('/api/gif-tool/open').catch(e => toast(e.message, 'error')) }, '폴더 열기'),
          h('button', { class: 'btn ghost sm', onclick: changeDir }, '저장 위치 바꾸기')),
        h('p', { class: 'muted', style: { margin: 0 } }, '블로그 기본값: 가로 480px · 12FPS · 6초 이하. 길이·크기·FPS는 영상마다 바꿔 다시 변환할 수 있습니다.'))),
    h('div', { class: 'panel', style: { marginTop: '16px' } }, results));
  loadResults();
}
