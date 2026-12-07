// 음악 관리(v0.4.0 → v0.7.0): 블로그 음악/쇼츠 음악 탭, 상태 직접 변경(자동 기록이 덮어쓰지 않음), 제목·가수 바꾸기.
// 곡을 지어내지 않고, 음원 파일을 내려받거나 영상에 넣지 않는다.
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate, confirmDialog, debounce } from '../ui.js';
import { icon, emptyArt } from '../art.js';
import { songDialog, postDate } from './blog_sync.js';

const STATES = [['', '전체'], ['unused', '미사용'], ['reserved', '사용 예정'], ['produced', '원고 제작 완료'], ['published', '게시 완료']];
const CHIP = { unused: 'ok', reserved: 'warn', produced: 'teal', published: '' };
const PLATFORMS = { reels: '인스타 릴스', youtube: '유튜브 쇼츠', clip: '네이버 클립' };
const SCOPES = [['blog', '블로그 음악'], ['shorts', '쇼츠 음악']];

export async function renderMusic(view) {
  let q = '';
  let state = '';
  let scope = 'blog';
  try { scope = localStorage.getItem('bls.music.scope') === 'shorts' ? 'shorts' : 'blog'; } catch { /* 저장소 없음 */ }
  const tabs = h('div', { class: 'row', role: 'tablist', style: { gap: '6px' } });
  const filters = h('div', { class: 'pills', style: { margin: 0 } });
  const tableBox = h('div');
  const unclearBox = h('div');
  const search = h('input', { class: 'field', type: 'search', placeholder: '곡명·가수 검색', 'aria-label': '곡 검색', oninput: debounce((e) => { q = e.target.value; load(); }, 250) });

  function paintTabs() {
    put(tabs, SCOPES.map(([k, l]) => h('button', { class: `tab ${scope === k ? 'active' : ''}`, role: 'tab', 'aria-selected': scope === k,
      onclick: () => { scope = k; state = ''; try { localStorage.setItem('bls.music.scope', k); } catch { /* */ } paintTabs(); load(); loadUnclear(); } }, l)));
  }

  async function load() {
    let r;
    try { r = await api.get(`/api/music?q=${encodeURIComponent(q)}&state=${state}&scope=${scope}`); } catch (e) { put(tableBox, h('div', { class: 'callout err' }, e.message)); return; }
    put(filters, STATES.map(([k, l]) => h('button', { class: `pill ${state === k ? 'on' : ''}`, onclick: () => { state = k; load(); } },
      l, h('b', {}, k ? r.counts[k] : r.total))));
    if (!r.total) {
      put(tableBox, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, scope === 'shorts' ? '등록된 쇼츠 음악이 없습니다' : '등록된 곡이 없습니다'),
        h('p', {}, scope === 'shorts' ? '쇼츠에 쓴 곡(실제 곡명·가수)과 사용한 영상·플랫폼을 기록합니다. 음원 파일은 다루지 않습니다.'
          : '추천곡을 한 곡씩 추가하거나 ‘가수 – 곡명 | 링크’ 형식으로 여러 곡을 붙여 넣으세요.'),
        h('div', { class: 'row', style: { justifyContent: 'center' } }, h('button', { class: 'btn primary', onclick: () => edit() }, '곡 추가'),
          scope === 'blog' ? h('button', { class: 'btn', onclick: bulk }, '여러 곡 붙여 넣기') : null)));
      return;
    }
    const head = scope === 'shorts' ? ['곡', '상태', '사용한 영상', '플랫폼', ''] : ['곡', '상태', '관련 게시물', '마지막 게시', ''];
    put(tableBox, r.items.length ? h('div', { class: 'table-wrap', style: { border: 0 } }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {}, head.map(t => h('th', {}, t)))),
      h('tbody', {}, r.items.map(m => h('tr', {},
        h('td', {}, h('div', { style: { fontWeight: 650 } }, m.title, m.variant ? h('span', { class: 'chip', style: { marginLeft: '6px' } }, m.variant) : null,
          m.suspect ? h('span', { class: 'chip warn', style: { marginLeft: '6px' }, title: '곡명·가수 칸에 문장이 들어간 것 같습니다. ‘수정’에서 고쳐 주세요.' }, '확인 필요') : null),
          h('div', { class: 'small muted' }, m.artist || '가수 미입력'),
          m.url ? h('a', { class: 'small', href: m.url, target: '_blank', rel: 'noopener noreferrer', style: { color: 'var(--primary)' } }, '링크') : null,
          m.note ? h('div', { class: 'small faint' }, m.note) : null),
        h('td', {}, stateCell(m)),
        ...(scope === 'shorts'
          ? [h('td', { class: 'small' }, m.extra?.video_url ? h('a', { href: m.extra.video_url, target: '_blank', rel: 'noopener noreferrer', class: 'clip1' }, m.extra.video || m.extra.video_url) : (m.extra?.video || h('span', { class: 'faint' }, '-'))),
            h('td', { class: 'small' }, Object.entries(PLATFORMS).filter(([k]) => m.extra?.platforms?.[k]).map(([, l]) => h('span', { class: 'chip', style: { marginRight: '4px' } }, l)))]
          : [h('td', { class: 'small' }, postLinks(m)),
            h('td', { class: 'small num' }, m.last_used ? fmtDate(m.last_used).slice(0, 10) : (m.published_at ? fmtDate(m.published_at).slice(0, 10) : '-'))]),
        h('td', { class: 'r' }, h('div', { class: 'row', style: { justifyContent: 'flex-end', gap: '4px', flexWrap: 'nowrap' } },
          h('button', { class: 'btn ghost sm', onclick: () => edit(m) }, '수정'),
          h('button', { class: 'btn ghost sm', onclick: () => del(m) }, '삭제')))))))) : h('p', { class: 'muted' }, '조건에 맞는 곡이 없습니다.'));
  }

  // 상태 칸: 바로 바꾸는 선택 상자. 직접 정한 상태는 자동 기록이 바꾸지 않는다(‘자동 기록 따르기’로 해제).
  function stateCell(m) {
    const sel = h('select', { class: `field state-sel st-${m.state}`, 'aria-label': '상태', onchange: async (e) => {
      try { await api.patch(`/api/music/${m.id}`, { state: e.target.value }); toast('상태를 바꿨습니다.', 'ok'); load(); }
      catch (er) { toast(er.message, 'error', 7000); load(); }
    } },
    STATES.slice(1).map(([k, l]) => h('option', { value: k, selected: m.state === k }, l)),
    m.manual ? h('option', { value: 'auto' }, `자동 기록 따르기(${m.auto_state_label})`) : null);
    return h('div', { class: 'stack tight' }, sel,
      m.manual ? h('span', { class: 'small faint', title: `사용 기록 기준 상태: ${m.auto_state_label}` }, '직접 지정') :
        (m.state_label !== (STATES.find(s => s[0] === m.state) || [])[1] ? h('span', { class: 'small faint' }, m.state_label) : null));
  }

  function postLinks(m) {
    const pend = m.pending || [];
    const ps = m.posts?.length ? m.posts : (m.related || []).filter(p => p.title || p.url);
    if (!ps.length && !pend.length) return h('span', { class: 'faint' }, '-');
    const one = (p) => p.url
      ? h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer', class: 'clip1', title: `${p.title || ''}${p.verify_label ? ` · ${p.verify_label}` : ''}` }, p.title || p.url)
      : h(p.job_id ? 'a' : 'span', { class: 'clip1', href: p.job_id ? `#/job/${p.job_id}` : undefined, title: p.title || '' }, p.title || '(이전 게시물)');
    // v0.7.1(BUG-03): 앱 밖 게시물로 직접 등록한 기록은 여기서 고친다(작업·블로그 게시물 기록은 각 화면에서 — 같은 정보를 두 곳에서 바꾸지 않게)
    return h('div', { class: 'stack tight' }, ps.slice(0, 3).map(p => p.editable && p.use_id
      ? h('div', { class: 'row', style: { gap: '4px', flexWrap: 'nowrap' } }, one(p),
        h('button', { class: 'btn ghost sm', title: '직접 등록한 관련 게시물 정보 고치기', onclick: () => editUse(p) }, '고치기'))
      : one(p)),
      ps.length > 3 ? h('span', { class: 'faint' }, `외 ${ps.length - 3}개`) : null,
      pend.map(p => h('div', { class: 'row', style: { gap: '4px', flexWrap: 'nowrap' } },
        h('span', { class: 'chip warn', title: '게시물은 연결됐지만 게시물 안의 추천곡을 아직 확인하지 못했습니다' }, '곡 확인 필요'),
        h('button', { class: 'btn ghost sm', title: '실제 게시물에 이 곡이 들어간 것을 확인했을 때만 누르세요', onclick: () => confirmUse(p) }, '게시 확인'))));
  }

  async function editUse(p) {
    const t = h('input', { class: 'field', value: p.title || '' });
    const u = h('input', { class: 'field', type: 'url', value: p.url || '', placeholder: 'https://… (선택)' });
    const d = h('input', { class: 'field', type: 'date', value: (p.published_at || '').slice(0, 10) });
    const act = await modal('관련 게시물 고치기', h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, '앱 밖에서 쓴 게시물로 직접 등록한 기록입니다. 기록에서 빼도 행은 지우지 않고 ‘사용 안 함’으로 남깁니다.'),
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '게시물 제목'), t),
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '게시물 주소'), u),
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '게시일'), d)),
    [{ label: '이 기록 빼기', value: 'release', kind: 'ghost' }, { label: '취소', value: false }, { label: '저장', value: 'save', kind: 'primary' }]);
    if (!act) return;
    try {
      if (act === 'release') {
        if (!await confirmDialog('관련 게시물 기록 빼기', `‘${p.title || '(이전 게시물)'}’ 기록을 이 곡의 사용 기록에서 뺄까요? 다른 게시물 기록은 그대로입니다.`, '빼기')) return;
        await api.patch(`/api/music/uses/${p.use_id}`, { release: true });
      } else {
        await api.patch(`/api/music/uses/${p.use_id}`, { post_title: t.value, post_url: u.value, published_at: d.value });
      }
      toast('관련 게시물 기록을 저장했습니다.', 'ok'); load();
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  async function confirmUse(p) {
    if (!await confirmDialog('추천곡 게시 확인', `‘${p.title}’ 게시물에 이 곡이 실제로 들어간 것을 확인했나요?\n확인하면 이 곡을 게시 완료로 기록합니다.`, '게시 확인')) return;
    try { await api.post(`/api/music/uses/${p.use_id}/confirm`); toast('게시 완료로 기록했습니다.', 'ok'); load(); } catch (err) { toast(err.message, 'error', 7000); }
  }

  async function loadUnclear() {
    if (scope !== 'blog') { put(unclearBox); return; }
    let ps = [];
    try { ps = await api.get('/api/blog/posts?music_state=unclear'); } catch { /* 동기화 전 */ }
    put(unclearBox, ps.length ? h('div', { class: 'callout warn', style: { marginBottom: '14px' } },
      h('strong', {}, `추천곡을 읽지 못한 게시물 ${ps.length}개`), ' — 게시물을 열어 확인한 뒤 직접 입력하세요.',
      h('ul', {}, ps.map(p => h('li', {}, h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, p.title), ' ', h('span', { class: 'small muted' }, postDate(p)), ' ',
        h('button', { class: 'btn sm', onclick: () => songDialog(p, () => { load(); loadUnclear(); }) }, '곡 입력'))))) : null);
  }

  async function edit(m = null) {
    const sc = m?.scope || scope;
    const f = { title: h('input', { class: 'field', value: m?.title || '' }), artist: h('input', { class: 'field', value: m?.artist || '' }),
      variant: h('input', { class: 'field', value: m?.variant || '', placeholder: '예: Live, 커버, 리믹스' }),
      url: h('input', { class: 'field', type: 'url', value: m?.url || '', placeholder: 'https://www.youtube.com/…' }), note: h('textarea', { class: 'field', rows: 2 }, m?.note || '') };
    const st = h('select', { class: 'field' }, h('option', { value: m?.manual ? m.state : '', selected: true }, m ? (m.manual ? `${m.state_label}(직접 지정)` : `자동 기록 따르기(${m.auto_state_label})`) : '자동(미사용)'),
      STATES.slice(1).map(([k, l]) => h('option', { value: k }, l)), m?.manual ? h('option', { value: 'auto' }, `자동 기록 따르기(${m.auto_state_label})`) : null);
    const ex = m?.extra || {};
    const video = h('input', { class: 'field', value: ex.video || '', placeholder: '예: 제주 여행 쇼츠 1편' });
    const videoUrl = h('input', { class: 'field', type: 'url', value: ex.video_url || '', placeholder: 'https://… (선택)' });
    const plat = Object.fromEntries(Object.keys(PLATFORMS).map(k => [k, h('input', { type: 'checkbox', checked: !!ex.platforms?.[k] })]));
    const post = { title: h('input', { class: 'field', placeholder: '게시물 제목' }), url: h('input', { class: 'field', type: 'url', placeholder: '게시물 주소(선택)' }), date: h('input', { class: 'field', type: 'date' }) };
    const dup = h('div', { class: 'small' });
    const check = debounce(async () => {
      if (!f.title.value.trim()) { put(dup); return; }
      const d = await api.post('/api/music/check', { title: f.title.value, artist: f.artist.value, variant: f.variant.value, exclude: m?.id, scope: sc }).catch(() => null);
      if (!d) return;
      put(dup, d.same.length ? h('div', { class: 'callout err small' }, `이미 등록된 곡입니다: ${d.same[0].artist} – ${d.same[0].title}`)
        : d.similar.length ? h('div', { class: 'callout warn small' }, `제목이 같은 곡: ${d.similar.map(x => `${x.artist || '가수 없음'} – ${x.title}`).join(', ')} — 가수·버전이 다르면 그대로 등록해도 됩니다.`) : null);
    }, 250);
    ['title', 'artist', 'variant'].forEach(k => f[k].addEventListener('input', check));
    const lbl = (t, el) => h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, t), el);
    const swap = h('button', { class: 'btn ghost sm', type: 'button', title: '곡명과 가수가 거꾸로 들어갔을 때', onclick: () => { const t = f.title.value; f.title.value = f.artist.value; f.artist.value = t; check(); } }, '곡명↔가수 바꾸기');
    const ok = await modal(m ? '곡 수정' : (sc === 'shorts' ? '쇼츠 음악 추가' : '곡 추가'), h('div', { class: 'stack' },
      h('div', { class: 'row nowrap', style: { alignItems: 'flex-end' } }, h('div', { class: 'grow' }, lbl('곡명', f.title)), h('div', { class: 'grow' }, lbl('가수', f.artist))),
      h('div', { class: 'row', style: { justifyContent: 'space-between' } }, swap, h('span', { class: 'small faint' }, '설명 문장은 곡명에 넣지 말고 메모에 적으세요.')),
      h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, lbl('상태', st)), h('div', { class: 'grow' }, lbl('버전 구분(선택)', f.variant))),
      lbl('곡 링크(선택)', f.url),
      sc === 'shorts' ? h('div', { class: 'stack tight' }, lbl('사용한 영상', video), lbl('영상 주소(선택)', videoUrl),
        h('div', { class: 'row' }, Object.entries(PLATFORMS).map(([k, l]) => h('label', { class: 'check' }, plat[k], l)))) : null,
      sc === 'blog' ? h('details', { class: 'fold' }, h('summary', { class: 'small' }, '관련 게시물 직접 추가(선택 — 앱 밖에서 쓴 게시물)'),
        h('div', { class: 'stack tight', style: { marginTop: '8px' } }, post.title, h('div', { class: 'row nowrap' }, h('div', { class: 'grow' }, post.url), post.date))) : null,
      lbl('메모(선택)', f.note), dup,
      h('p', { class: 'small faint', style: { margin: 0 } }, '링크는 직접 확인한 주소만 넣으세요(앱이 링크를 찾거나 만들지 않습니다). 상태를 직접 정하면 자동 기록이 덮어쓰지 않습니다.')),
    [{ label: '취소', value: false }, { label: m ? '저장' : '추가', value: true, kind: 'primary' }]);
    if (!ok) return;
    const body = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]));
    body.scope = sc;
    if (st.value) body.state = st.value;
    if (sc === 'shorts') body.extra = { video: video.value, video_url: videoUrl.value, platforms: Object.fromEntries(Object.entries(plat).map(([k, el]) => [k, el.checked])) };
    try {
      const r = m ? await api.patch(`/api/music/${m.id}`, body) : await api.post('/api/music', body);
      if (sc === 'blog' && (post.title.value.trim() || post.url.value.trim()))
        await api.post(`/api/music/${r.id}/published`, { post_title: post.title.value, post_url: post.url.value, published_at: post.date.value });
      toast(m ? '곡 정보를 저장했습니다.' : '곡을 추가했습니다.', 'ok'); load();
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  async function del(m) {
    if (!await confirmDialog('곡 삭제', `‘${m.artist ? m.artist + ' – ' : ''}${m.title}’을(를) 목록에서 지울까요?\n작성 중인 작업에 예약·사용된 곡이나 게시 기록이 있는 곡은 지울 수 없습니다(‘수정’에서 상태를 바꾸세요).`, '삭제', true)) return;
    try { await api.del(`/api/music/${m.id}?confirm=true`); toast('삭제했습니다.', 'ok'); load(); } catch (e) { toast(e.message, 'error', 7000); }
  }

  async function bulk() {
    const ta = h('textarea', { class: 'field', rows: 10, placeholder: '아이유 – 밤편지 | https://www.youtube.com/watch?v=… | 메모\n잔나비 - 주저하는 연인들을 위해\n(한 줄에 한 곡 · 가수 – 곡명 · | 로 링크·메모 구분)' });
    const pub = h('input', { type: 'checkbox' });
    const ok = await modal('여러 곡 붙여 넣기', h('div', { class: 'stack small' }, ta,
      h('label', { class: 'check' }, pub, '이미 블로그에 게시한 곡들입니다(게시 완료로 등록 — 무작위 선택에서 제외)'),
      h('p', { class: 'muted', style: { margin: 0 } }, '이미 있는 곡은 건너뜁니다.')),
    [{ label: '취소', value: false }, { label: '등록', value: true, kind: 'primary' }]);
    if (!ok) return;
    try {
      const r = await api.post('/api/music/bulk', { text: ta.value, published: pub.checked });
      toast(`${r.added}곡 등록` + (r.skipped.length ? ` · ${r.skipped.length}줄 건너뜀(중복 등)` : ''), r.skipped.length ? 'warn' : 'ok', 7000);
      load();
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  async function scan() {
    if (!await confirmDialog('기존 원고에서 추천곡 찾기', '저장된 원고의 ‘오늘의 아래 PICK’ 코너에서 ‘가수 – 곡명’을 읽어 목록에 연결합니다. 직접 정한 상태는 바꾸지 않습니다. AI를 호출하지 않습니다.', '찾기')) return;
    try { const r = await api.post('/api/music/scan-jobs'); toast(r.linked ? `${r.linked}편의 추천곡을 연결했습니다.` : '새로 연결할 추천곡이 없습니다.', 'ok'); load(); } catch (e) { toast(e.message, 'error'); }
  }

  paintTabs();
  view.append(
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, '음악 관리'), h('p', {}, '블로그 추천곡과 쇼츠 음악 목록입니다. 상태는 직접 바꿀 수 있습니다.')),
      h('div', { class: 'row' },
        h('button', { class: 'btn ghost', onclick: scan }, '기존 원고에서 찾기'),
        h('button', { class: 'btn', onclick: bulk }, '여러 곡 붙여 넣기'),
        h('button', { class: 'btn primary', onclick: () => edit() }, icon('music'), '곡 추가'))),
    unclearBox,
    h('div', { class: 'panel' },
      h('div', { class: 'toolbar', style: { flexWrap: 'wrap', gap: '10px' } }, tabs, h('div', { class: 'search' }, icon('search'), search), filters),
      tableBox));
  await Promise.all([load(), loadUnclear()]);
}
