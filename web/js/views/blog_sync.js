// v0.6.0 실제 블로그 게시 이력: 동기화(공개 글 읽기 전용)·직접 등록·CSV/Excel 가져오기·작업 연결
// 네이버에 글을 올리거나 고치지 않는다. 확인하지 못한 정보는 만들지 않는다(게시일·곡이 불확실하면 그대로 ‘확인 필요’).
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate, confirmDialog } from '../ui.js';
import { icon } from '../art.js';

export const DATE_NOTE = {
  relative: '네이버에 ‘N시간 전’으로만 표시되어 대략값입니다. 다음 동기화 때 정확한 시각으로 바뀝니다.',
  list: '날짜만 확인됨(시각 모름)', csv: 'CSV·Excel에서 가져온 날짜', manual: '직접 입력한 날짜', rss: 'RSS 게시 시각', page: '게시물 화면의 게시 시각',
};

export function postDate(p) {
  if (!p?.published_at) return h('span', { class: 'faint' }, '게시일 모름');
  const s = p.published_at.length > 10 ? fmtDate(p.published_at) : p.published_at.replaceAll('-', '.');
  return h('span', { class: 'num', title: DATE_NOTE[p.date_source] || '' }, p.date_source === 'relative' ? `약 ${s}` : s);
}

// 동기화 상태 줄 + 시작 버튼. onDone: 동기화가 끝나면 목록 다시 읽기
export function syncBar(onDone) {
  const box = h('div', { class: 'blog-sync' });
  let timer = null;
  let wasRunning = false;

  async function paint() {
    let st;
    try { st = await api.get('/api/blog/status'); } catch (e) { put(box, h('div', { class: 'callout err small' }, e.message)); return; }
    const s = st.sync || {};
    const running = s.state === 'running';
    const c = st.counts;
    const last = st.last;
    const info = running
      ? [h('span', { class: 'spin' }), h('b', {}, s.step || '동기화 중'), s.total ? h('span', { class: 'muted' }, ` ${s.done}/${s.total}`) : null]
      : s.state === 'failed'
        ? [h('b', { style: { color: 'var(--err)' } }, '동기화 실패'), h('span', { class: 'muted' }, ` ${s.message || ''}`)]
        : [h('b', {}, `게시물 ${c.n}개`), h('span', { class: 'muted' }, ` · 작업 연결 ${c.linked} · 추천곡 확인 ${c.music}`),
          c.unclear ? h('span', { class: 'chip warn', style: { marginLeft: '6px' } }, `곡 확인 필요 ${c.unclear}`) : null,
          h('span', { class: 'small faint', style: { marginLeft: '8px' } }, last?.at ? `마지막 동기화 ${fmtDate(last.at)}` : '아직 동기화하지 않음')];
    put(box,
      h('div', { class: 'blog-sync-info' }, icon('spark'), h('div', {}, ...info,
        h('div', { class: 'small faint' }, st.blog_url ? `${st.blog_url} 의 공개 글만 읽습니다(로그인 없음, 네이버에 쓰지 않음).` : '설정에서 블로그 주소를 입력하세요.'))),
      h('div', { class: 'row', style: { gap: '6px' } },
        h('button', { class: 'btn primary sm', disabled: running || !st.blog_url, onclick: () => start(false), title: '새 글과 아직 확인하지 못한 글만 확인합니다' }, running ? '동기화 중…' : (c.n ? '새 글 동기화' : '처음 동기화')),
        c.n ? h('button', { class: 'btn ghost sm', disabled: running, onclick: () => start(true), title: '모든 공개 글을 다시 확인합니다(직접 입력한 정보는 덮어쓰지 않음)' }, '전체 다시 확인') : null,
        h('button', { class: 'btn ghost sm', onclick: () => addPostDialog(onDone) }, '주소로 등록'),
        h('button', { class: 'btn ghost sm', onclick: () => importDialog(onDone) }, 'CSV·Excel')));
    if (running) { wasRunning = true; timer = setTimeout(paint, 1500); }
    else if (wasRunning) {
      wasRunning = false;
      if (s.state === 'done' && s.report) {
        const r = s.report;
        toast(`동기화 완료 — 글 ${r.listed}개(새 글 ${r.new}) · 곡 새로 등록 ${r.music_registered} · 작업 연결 ${r.linked.length}` +
          (r.unclear.length ? ` · 곡 확인 필요 ${r.unclear.length}` : '') + (r.errors.length ? ` · 읽지 못한 글 ${r.errors.length}` : '')
          + (r.merge_candidates ? ` · 직접 등록 기록과 같은 글일 수 있는 게시물 ${r.merge_candidates}건(확인 필요)` : ''), r.errors.length || r.merge_candidates ? 'warn' : 'ok', 9000);
      }
      onDone?.();
    }
  }

  async function start(full) {
    if (full && !await confirmDialog('전체 다시 확인', '블로그의 모든 공개 글 화면을 다시 읽어 게시일·추천곡을 확인합니다.\n글 수만큼 시간이 걸립니다(글마다 잠깐씩 쉬어 갑니다). 직접 입력한 게시일·곡은 바꾸지 않습니다.', '시작')) return;
    try { await api.post('/api/blog/sync', { full }); paint(); } catch (e) { toast(e.message, 'error', 7000); }
  }

  paint();
  box.stop = () => clearTimeout(timer);
  box.refresh = () => { if (!wasRunning) paint(); };  // v0.7.1: 합치기·누락건 등록 뒤 게시물 수를 다시 읽는다(동기화 중이면 이미 다시 그림)
  return box;
}

const lbl = (t, el, hint) => h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, t), el, hint ? h('span', { class: 'small faint' }, hint) : null);

export async function addPostDialog(onDone) {
  const f = {
    url: h('input', { class: 'field', type: 'url', placeholder: 'https://blog.naver.com/아이디/글번호' }),
    title: h('input', { class: 'field', placeholder: '비우면 게시물에서 읽음' }),
    date: h('input', { class: 'field', type: 'date' }),
    category: h('input', { class: 'field', placeholder: '예: 국내여행' }),
    artist: h('input', { class: 'field' }), song: h('input', { class: 'field' }), song_url: h('input', { class: 'field', type: 'url', placeholder: 'https://www.youtube.com/…' }),
  };
  const fetchOn = h('input', { type: 'checkbox', checked: true });
  const ok = await modal('게시물 주소로 등록', h('div', { class: 'stack' },
    lbl('게시물 주소', f.url),
    h('label', { class: 'check small' }, fetchOn, '이 게시물 화면 하나만 읽어 제목·게시일·추천곡을 채우기(공개 글만)'),
    h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, lbl('제목(선택)', f.title)), h('div', {}, lbl('게시일(선택)', f.date))),
    lbl('블로그 카테고리(선택)', f.category),
    h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, lbl('추천곡 가수(선택)', f.artist)), h('div', { class: 'grow' }, lbl('곡명(선택)', f.song))),
    lbl('곡 링크(선택)', f.song_url),
    h('p', { class: 'small faint', style: { margin: 0 } }, '직접 적은 게시일·곡은 게시물에서 읽은 값보다 우선합니다. 확인하지 않은 정보는 비워 두세요.')),
  [{ label: '취소', value: false }, { label: '등록', value: true, kind: 'primary' }]);
  if (!ok) return;
  try {
    const r = await api.post('/api/blog/posts', { ...Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value])), fetch: fetchOn.checked });
    toast((r.created ? '게시물을 등록했습니다.' : '이미 있는 게시물이라 정보를 보완했습니다.') + (r.fetch_error ? ` (게시물을 읽지 못함: ${r.fetch_error})` : ''), r.fetch_error ? 'warn' : 'ok', 7000);
    onDone?.();
  } catch (e) { toast(e.message, 'error', 7000); }
}

export async function importDialog(onDone) {
  const file = h('input', { type: 'file', accept: '.csv,.xlsx,.xlsm', class: 'field' });
  const ok = await modal('CSV·Excel로 게시 이력 가져오기', h('div', { class: 'stack small' },
    h('p', { style: { margin: 0 } }, '블로그 동기화가 안 될 때 쓰는 방법입니다. 첫 줄 머리글: 게시물 주소, 제목, 게시일, 블로그 카테고리, 아티스트, 곡명, 곡 링크 (게시물 주소만 필수).'),
    h('a', { href: '/api/blog/template.csv', class: 'btn sm', style: { alignSelf: 'flex-start' } }, '양식 내려받기'),
    file,
    h('p', { class: 'faint', style: { margin: 0 } }, '같은 게시물·같은 곡은 다시 만들지 않고 비어 있는 정보만 채웁니다. 가져오기는 인터넷에 접속하지 않습니다.')),
  [{ label: '취소', value: false }, { label: '가져오기', value: true, kind: 'primary' }]);
  if (!ok || !file.files[0]) return;
  const fd = new FormData();
  fd.append('file', file.files[0]);
  try {
    const r = await api.form('/api/blog/import', fd);
    toast(`${r.rows}줄 — 게시물 새로 ${r.posts_new} · 보완 ${r.posts_updated} · 곡 ${r.songs}(새 곡 ${r.songs_new})` + (r.errors.length ? ` · 오류 ${r.errors.length}줄: ${r.errors.slice(0, 2).join(' / ')}` : ''), r.errors.length ? 'warn' : 'ok', 10000);
    onDone?.();
  } catch (e) { toast(e.message, 'error', 7000); }
}

// 작업 → 게시물 연결(편별). 제안은 제목 낱말이 겹치는 게시물 — 자동으로 연결하지 않고 사용자가 고른다.
export async function linkJobDialog(job, onDone) {
  let d;
  try { d = await api.get(`/api/blog/suggest/${job.id}`); } catch (e) { toast(e.message, 'error'); return; }
  const parts = Math.max(1, job.parts || 1);
  const partSel = h('select', { class: 'field', style: { width: 'auto' } }, Array.from({ length: parts }, (_, i) => h('option', { value: i + 1 }, `${i + 1}편`)));
  const url = h('input', { class: 'field', type: 'url', placeholder: 'https://blog.naver.com/아이디/글번호' });
  let chosen = null;
  const list = h('div', { class: 'stack tight' }, d.suggestions.length ? d.suggestions.map(p => h('label', { class: 'link-cand' },
    h('input', { type: 'radio', name: 'cand', onchange: () => { chosen = p.id; } }),
    h('div', {}, h('div', {}, p.title), h('div', { class: 'small muted' }, postDate(p), ` · ${p.category_name || '카테고리 모름'} · 겹친 낱말: ${p.hits.join(', ')}`))))
    : [h('p', { class: 'small muted', style: { margin: 0 } }, '제목이 비슷한 게시물을 찾지 못했습니다. 아래에 게시물 주소를 직접 넣으세요.')]);
  const ok = await modal(`게시물 연결 — ${job.title}`, h('div', { class: 'stack' },
    d.linked.length ? h('div', { class: 'callout small' }, '연결된 게시물: ', d.linked.map(p => `${p.part}편 ${p.title}`).join(' / ')) : null,
    h('div', { class: 'row' }, h('span', { class: 'small muted' }, '연결할 편'), partSel),
    h('div', { class: 'small muted' }, '비슷한 게시물(제목 기준 — 맞는지 확인하고 고르세요)'), list,
    lbl('또는 게시물 주소', url, '주소를 넣으면 그 게시물 하나만 읽어 등록한 뒤 연결합니다.')),
  [{ label: '취소', value: false }, { label: '연결', value: true, kind: 'primary' }]);
  if (!ok) return;
  try {
    let pid = chosen;
    if (url.value.trim()) pid = (await api.post('/api/blog/posts', { url: url.value.trim() })).post.id;
    if (!pid) { toast('연결할 게시물을 고르거나 주소를 넣으세요.', 'warn'); return; }
    await api.post(`/api/blog/posts/${pid}/link`, { job_id: job.id, part: Number(partSel.value) });
    toast('게시물을 연결했습니다.', 'ok');
    onDone?.();
  } catch (e) { toast(e.message, 'error', 7000); }
}

// 기존 게시물 → 작업 연결
export async function linkPostDialog(post, onDone) {
  const jobs = (await api.get('/api/jobs')).filter(j => !j.is_test);
  const sel = h('select', { class: 'field' }, h('option', { value: '' }, '작업 선택'), jobs.map(j => h('option', { value: j.id }, `${j.title} (${j.category_name}, ${j.parts || 1}편)`)));
  const part = h('input', { class: 'field', type: 'number', min: 1, max: 20, value: post.part || 1, style: { width: '80px' } });
  const ok = await modal('작업과 연결', h('div', { class: 'stack' },
    h('p', { class: 'small', style: { margin: 0 } }, post.title),
    lbl('BLOG LAB STUDIO에서 만든 작업', sel), h('div', { class: 'row' }, h('span', { class: 'small muted' }, '몇 편인지'), part),
    h('p', { class: 'small faint', style: { margin: 0 } }, '연결해도 원고·제작 기록은 새로 만들지 않습니다. 모든 편이 연결되면 작업이 게시 완료로 바뀝니다.')),
  [{ label: '취소', value: false }, { label: '연결', value: true, kind: 'primary' }]);
  if (!ok || !sel.value) return;
  try { await api.post(`/api/blog/posts/${post.id}/link`, { job_id: Number(sel.value), part: Number(part.value) || 1 }); toast('연결했습니다.', 'ok'); onDone?.(); }
  catch (e) { toast(e.message, 'error', 7000); }
}

export async function unlinkPost(post, onDone) {
  if (!await confirmDialog('연결 해제', `‘${post.title}’과(와) 작업의 연결을 풀까요?\n게시물 기록과 추천곡 기록은 남습니다. 자동 연결도 다시 하지 않습니다.`, '연결 해제')) return;
  try { await api.post(`/api/blog/posts/${post.id}/link`, { job_id: null }); toast('연결을 풀었습니다.', 'ok'); onDone?.(); } catch (e) { toast(e.message, 'error'); }
}

export async function editPostDialog(post, onDone) {
  const date = h('input', { class: 'field', type: 'date', value: (post.published_at || '').slice(0, 10) });
  const cat = h('input', { class: 'field', value: post.category_name || '' });
  const note = h('textarea', { class: 'field', rows: 2 }, post.note || '');
  const ok = await modal('게시물 정보 고치기', h('div', { class: 'stack' }, h('p', { class: 'small', style: { margin: 0 } }, post.title),
    lbl('실제 게시일', date, '직접 고친 날짜는 동기화가 덮어쓰지 않습니다.'), lbl('블로그 카테고리', cat), lbl('메모', note)),
  [{ label: '취소', value: false }, { label: '저장', value: true, kind: 'primary' }]);
  if (!ok) return;
  const body = { category_name: cat.value, note: note.value };
  if (date.value !== (post.published_at || '').slice(0, 10)) body.published_at = date.value;
  try { await api.patch(`/api/blog/posts/${post.id}`, body); toast('저장했습니다.', 'ok'); onDone?.(); } catch (e) { toast(e.message, 'error', 7000); }
}

export async function songDialog(post, onDone) {
  const artist = h('input', { class: 'field' });
  const title = h('input', { class: 'field' });
  const url = h('input', { class: 'field', type: 'url', placeholder: 'https://www.youtube.com/…' });
  const ok = await modal('추천곡 직접 확인', h('div', { class: 'stack' },
    h('p', { class: 'small', style: { margin: 0 } }, h('a', { href: post.url, target: '_blank', rel: 'noopener noreferrer' }, post.title), ' — 게시물을 열어 추천곡을 확인한 뒤 입력하세요.'),
    post.music_line ? h('div', { class: 'callout warn small' }, `게시물에서 읽은 줄: ${post.music_line}`) : null,
    h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, lbl('가수', artist)), h('div', { class: 'grow' }, lbl('곡명', title))), lbl('곡 링크(선택)', url)),
  [{ label: '취소', value: false }, { label: '게시 완료로 기록', value: true, kind: 'primary' }]);
  if (!ok) return;
  try { await api.post(`/api/blog/posts/${post.id}/music`, { artist: artist.value, title: title.value, url: url.value }); toast('추천곡을 기록했습니다.', 'ok'); onDone?.(); }
  catch (e) { toast(e.message, 'error', 7000); }
}

// v0.7.0(BL-06) 누락건 등록: 동기화로 못 찾은 게시물을 직접 기록(주소는 선택). 모르는 정보는 비워 둔다.
export async function missingDialog(onDone) {
  const jobs = await api.get('/api/jobs').catch(() => []);
  const f = {
    url: h('input', { class: 'field', type: 'url', placeholder: 'https://blog.naver.com/아이디/글번호 (선택)' }),
    title: h('input', { class: 'field', placeholder: '주소가 없으면 필수' }),
    date: h('input', { class: 'field', type: 'date' }),
    category: h('input', { class: 'field', placeholder: '예: 국내여행' }),
    artist: h('input', { class: 'field' }), song: h('input', { class: 'field' }), song_url: h('input', { class: 'field', type: 'url', placeholder: 'https://www.youtube.com/…' }),
  };
  const job = h('select', { class: 'field' }, h('option', { value: '' }, '연결 안 함'), jobs.map(j => h('option', { value: j.id }, `#${j.id} ${j.title} (${j.parts || 1}편)`)));
  const part = h('input', { class: 'field', type: 'number', min: 1, max: 20, value: 1, style: { width: '80px' } });
  const fetchOn = h('input', { type: 'checkbox' });
  const body = h('div', { class: 'stack' },
    h('p', { class: 'small muted', style: { margin: 0 } }, '동기화로 찾지 못한 게시물을 직접 기록합니다. 확인한 정보만 넣고 모르는 칸은 비워 두세요.'),
    lbl('게시물 주소(선택)', f.url),
    h('label', { class: 'check small' }, fetchOn, '주소가 있으면 그 게시물 화면 하나만 읽어 빈 정보를 채우기'),
    h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, lbl('제목', f.title)), h('div', {}, lbl('게시일', f.date))),
    lbl('블로그 카테고리(선택)', f.category),
    h('div', { class: 'row nowrap', style: { alignItems: 'flex-end' } }, h('div', { class: 'grow' }, lbl('연결할 작업(선택)', job)), h('div', {}, lbl('편', part))),
    h('details', { class: 'fold' }, h('summary', { class: 'small' }, '추천곡(선택)'),
      h('div', { class: 'stack tight', style: { marginTop: '8px' } },
        h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, lbl('가수', f.artist)), h('div', { class: 'grow' }, lbl('곡명', f.song))), lbl('곡 링크', f.song_url))));
  const ok = await modal('누락건 등록', body, [{ label: '취소', value: false }, { label: '등록', value: true, kind: 'primary' }]);
  if (!ok) return;
  const payload = { ...Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value.trim()])), fetch: fetchOn.checked,
    job_id: job.value ? Number(job.value) : null, part: Number(part.value) || 1 };
  const send = async (force) => {
    try {
      const r = await api.post('/api/blog/missing', { ...payload, force });
      toast((r.created ? '게시물을 기록했습니다.' : '이미 있는 게시물이라 빈 정보만 채웠습니다.') + (r.fetch_error ? ` (게시물을 읽지 못함: ${r.fetch_error})` : ''), r.fetch_error ? 'warn' : 'ok', 7000);
      if (r.merge_candidates?.length) await mergeDialog(r.merge_candidates[0], onDone);  // v0.7.1(BUG-09) 이미 동기화된 같은 글일 수 있음
      onDone?.();
    } catch (e) {
      if (e.data?.code === 'duplicate' && !force) {
        if (await confirmDialog('같은 제목의 기록', `${e.message}\n그래도 새로 기록할까요?`, '그래도 기록')) return send(true);
        return;
      }
      toast(e.message, 'error', 7000);
    }
  };
  await send(false);
}

// v0.7.1(BUG-09) 주소 없이 직접 등록한 게시물 ↔ 동기화로 찾은 실제 게시물. 제목·게시일·카테고리로 후보만 보여 주고,
// 사용자가 ‘같은 게시물’로 확인할 때만 합친다(작업 연결·추천곡 이력은 직접 등록한 기록 쪽을 보존, 동기화 쪽 줄은 지우지 않음).
export async function mergeDialog(item, onDone) {
  const m = item.manual;
  let pick = item.candidates.find(c => !c.blocked) || null;
  const rows = item.candidates.map(c => h('label', { class: 'res-row', style: { cursor: c.blocked ? 'not-allowed' : 'pointer' } },
    h('input', { type: 'radio', name: 'merge-pick', disabled: !!c.blocked, checked: pick === c, onchange: () => { pick = c; } }),
    h('div', { class: 'grow' },
      h('div', {}, c.title || '(제목 없음)'),
      h('div', { class: 'small muted' }, postDate(c), c.category_name ? ` · ${c.category_name}` : '', c.job_id ? ` · 작업 #${c.job_id} ${c.part}편` : ''),
      h('div', { class: 'small faint' }, `근거: ${c.reasons.join(', ')}`),
      c.url ? h('a', { class: 'small', href: c.url, target: '_blank', rel: 'noopener noreferrer' }, c.url) : null,
      c.blocked ? h('div', { class: 'small', style: { color: 'var(--err)' } }, c.blocked) : null)));
  const ok = await modal('같은 게시물인지 확인', h('div', { class: 'stack' },
    h('div', { class: 'callout small' }, h('strong', {}, '직접 등록한 기록: '), m.title || '(제목 없음)', ' · ', postDate(m),
      m.category_name ? ` · ${m.category_name}` : '', m.job_id ? ` · 작업 #${m.job_id} ${m.part}편` : '', m.music_line ? ` · 추천곡 ${m.music_line}` : ''),
    h('p', { class: 'small muted', style: { margin: 0 } }, '아래는 동기화로 찾은 실제 게시물 중 같은 글일 수 있는 후보입니다. 게시물을 열어 같은 글인지 확인한 뒤에만 합치세요. 제목·날짜가 같아도 자동으로 합치지 않습니다.'),
    rows,
    h('p', { class: 'small faint', style: { margin: 0 } }, '합치면 직접 등록한 기록에 실제 글 번호·주소·게시일이 들어가고, 작업 연결·추천곡 기록·폴더 연결은 그대로 이어집니다. 동기화로 따로 생긴 줄은 지우지 않고 ‘합쳐짐’으로 남깁니다.')),
  [{ label: '나중에', value: false }, { label: '같은 게시물로 합치기', value: true, kind: 'primary' }]);
  if (!ok) return false;
  if (!pick) { toast('합칠 게시물을 고르세요.', 'warn'); return false; }
  try {
    const r = await api.post('/api/blog/merge', { manual_id: m.id, post_id: pick.id, confirm: true });
    toast(r.message ? `합쳤습니다 — ${r.message}` : '같은 게시물로 합쳤습니다.', r.music_conflict ? 'warn' : 'ok', 9000);
    onDone?.();
    return true;
  } catch (e) { toast(e.message, 'error', 8000); return false; }
}

/** 합칠 후보가 있으면 알림 줄(없으면 빈 칸). onDone: 합친 뒤 목록 다시 읽기 */
export function mergeNotice(onDone) {
  const box = h('div');
  (async () => {
    let r;
    try { r = await api.get('/api/blog/merge-candidates'); } catch { return; }
    if (!r.items?.length) return;
    put(box, h('div', { class: 'callout warn small', style: { marginBottom: '12px' } },
      h('strong', {}, `같은 게시물일 수 있는 기록 ${r.items.length}건`), ' — 주소 없이 직접 등록한 게시물과 비슷한 실제 게시물이 있습니다. 확인 후에만 합칩니다.',
      h('ul', {}, r.items.map(it => h('li', {}, it.manual.title || '(제목 없음)', ' ',
        h('button', { class: 'btn sm', onclick: async () => { if (await mergeDialog(it, onDone)) put(box); } }, '확인하기'))))));
  })();
  return box;
}
