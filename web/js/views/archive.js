// 작업 보관함(v0.6.0): 앱에서 만든 작업 + 실제 네이버 게시물(앱 밖에서 쓴 기존 글 포함)을 한 목록으로.
// 게시일은 실제 게시물에서 확인한 값만 보여 준다(모르면 ‘게시일 모름’). 생성일·수정일·게시일은 따로 표시한다.
import { api } from '../api.js';
import { h, put, toast, fmtDate, debounce, confirmDialog } from '../ui.js';
import { icon, catIcon, emptyArt } from '../art.js';
import { reuseDialog } from './reuse.js';
import { syncBar, postDate, linkJobDialog, linkPostDialog, unlinkPost, editPostDialog, songDialog, missingDialog, mergeNotice } from './blog_sync.js';

const SORTS = [['published', '게시일순'], ['updated', '수정일순'], ['created', '생성일순']];
// v0.7.0 통합 보관함: 블로그 · 쇼츠 · 인스타툰 · 스레드(쇼츠 등은 기획·게시 기록만 — 자동 게시 없음, 링크는 선택)
const KINDS = [['blog', '블로그'], ['shorts', '쇼츠'], ['instatoon', '인스타툰'], ['thread', '스레드']];

async function contentsTable(box, ctype) {
  let r;
  try { r = await api.get(`/api/contents?ctype=${ctype}`); } catch (e) { put(box, h('div', { class: 'callout err' }, e.message)); return; }
  if (!r.items.length) {
    put(box, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '기록이 없습니다'), h('p', {}, '해당 메뉴(준비 중)에서 기획을 기록하면 여기에 함께 보입니다.'),
      h('a', { class: 'btn', href: `#/${ctype}` }, '메뉴로 가기')));
    return;
  }
  const plat = (c) => ctype === 'shorts'
    ? Object.entries(r.platforms).map(([k, l]) => {
      const p = c.platforms[k] || { state: 'none' };
      return h('div', { class: 'small' }, `${l}: `, p.url ? h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, r.platform_states[p.state]) : r.platform_states[p.state]);
    })
    : h('span', { class: 'small faint' }, '-');
  put(box, h('div', { class: 'table-wrap', style: { border: 0, margin: 0 } }, h('table', { class: 'tbl arc' },
    h('thead', {}, h('tr', {}, ['제목', '상태', '플랫폼', '생성·수정'].map(t => h('th', {}, t)))),
    h('tbody', {}, r.items.map(c => h('tr', {},
      h('td', { class: 'arc-title' }, h('a', { class: 'title', href: `#/${ctype}` }, c.title), c.note ? h('span', { class: 'sub' }, c.note.slice(0, 60)) : null),
      h('td', {}, h('span', { class: 'chip' }, c.state_label)),
      h('td', {}, plat(c)),
      h('td', { class: 'small num faint' }, h('div', {}, fmtDate(c.created_at).slice(0, 10)), h('div', {}, `수정 ${fmtDate(c.updated_at).slice(2, 10)}`))))))));
}

export async function openFolder(link) {
  try { await api.post('/api/folders/open', { link_id: link.id }); }
  catch (e) { toast(e.message, 'error', 7000); }
}

export async function renderArchive(view) {
  const cats = await api.get('/api/categories');
  const f = { kind: '', state: '', category: '', blog_category: '', status: '', date_from: '', date_to: '', sort: 'published', q: '' };
  const listBox = h('div');
  const countBox = h('span', { class: 'small muted' });
  const blogCatSel = h('select', { class: 'field', 'aria-label': '블로그 카테고리', onchange: (e) => { f.blog_category = e.target.value; load(); } });

  let sfMap = {};  // v0.8.0 작업별 아래툰 숏폼 상태
  let refreshMerge = null;  // v0.7.1(BUG-09) 아래에서 정함(목록을 다시 읽을 때 합치기 후보도 다시 확인)
  async function load() {
    refreshMerge?.();
    let r;
    try { r = await api.get('/api/archive?' + new URLSearchParams(f)); } catch (e) { put(listBox, h('div', { class: 'callout err' }, e.message)); return; }
    try { sfMap = await api.get('/api/shortform/jobs'); } catch { sfMap = {}; }
    if (blogCatSel.options.length !== r.blog_categories.length + 1) {
      put(blogCatSel, h('option', { value: '' }, '전체 블로그 카테고리'), r.blog_categories.map(c => h('option', { value: c, selected: c === f.blog_category }, c)));
    }
    put(countBox, `${r.items.length}개` + (r.items.length !== r.total ? ` / 전체 ${r.total}개` : ''));
    if (!r.items.length) {
      put(listBox, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, r.total ? '조건에 맞는 글이 없습니다' : '아직 작업이 없습니다'),
        h('p', {}, r.total ? '필터를 바꿔 보세요.' : '새 글을 만들거나, 위의 ‘처음 동기화’로 블로그에 이미 올린 글을 불러오세요.'),
        r.total ? null : h('a', { class: 'btn primary', href: '#/' }, '새 글 만들기')));
      return;
    }
    put(listBox, h('div', { class: 'table-wrap', style: { border: 0, margin: 0 } }, h('table', { class: 'tbl arc' },
      h('thead', {}, h('tr', {}, ['글', '블로그 카테고리', '실제 게시', '상태', '생성·수정', ''].map((t, i) => h('th', { class: i === 5 ? 'r' : '' }, t)))),
      h('tbody', {}, r.items.map(row)))));
  }

  function postsCell(i) {
    if (!i.posts.length) {
      // v0.7.1(BUG-01): 링크 없이 게시 완료한 작업도 사용자가 정한 게시일을 보여 준다(날짜 필터·정렬과 같은 값)
      return i.kind === 'app' && i.publish_status === '게시완료'
        ? h('div', { class: 'arc-posts' }, i.published_at ? h('div', { class: 'arc-post' }, postDate({ published_at: i.published_at, date_source: 'manual' }),
          h('span', { class: 'small faint' }, '직접 게시 완료로 표시')) : null, h('span', { class: 'small faint' }, '게시물 연결 안 됨'))
        : h('span', { class: 'small faint' }, '게시 전');
    }
    return h('div', { class: 'arc-posts' },
      i.publish_date_conflict ? h('div', { class: 'small', title: '게시 완료 확인 창에서 직접 정한 게시일이 목록·날짜 필터에 쓰입니다' },
        h('span', { class: 'chip warn' }, '게시일 직접 지정'), ` ${String(i.published_at_user || '').replaceAll('-', '.')}`) : null,
      i.posts.map(p => h('div', { class: 'arc-post' },
      i.posts.length > 1 || (i.kind === 'app' && i.parts > 1) ? h('b', {}, `${p.part || 1}편`) : null,
      postDate(p),
      p.url ? h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer', title: p.title }, '게시물 열기') : h('span', { class: 'faint' }, '주소 없음'),
      i.kind === 'app' ? h('button', { class: 'icon-btn', title: '연결 해제', 'aria-label': '연결 해제', onclick: () => unlinkPost(p, load) }, '✕') : null)),
    i.kind === 'app' && i.parts > i.posts.length ? h('span', { class: 'small faint' }, `${i.parts - i.posts.length}편 미연결`) : null);
  }

  function row(i) {
    const p0 = i.posts[0];
    const title = i.kind === 'app'
      ? h('a', { class: 'title', href: `#/job/${i.id}` }, i.title)
      : (p0.url ? h('a', { class: 'title', href: p0.url, target: '_blank', rel: 'noopener noreferrer' }, i.title) : h('span', { class: 'title' }, i.title));
    const sub = i.kind === 'app'
      ? h('span', { class: 'sub' }, h('span', { class: 'cat' }, catIcon(i.category_id), i.category_name), i.parts > 1 ? ` · ${i.parts}편` : '', i.is_test ? ' · 테스트' : '')
      : h('span', { class: 'sub' }, i.source === 'sync' ? '블로그에서 확인' : i.source === 'csv' ? 'CSV·Excel에서 가져옴' : '직접 등록',
        p0.music_state === 'found' ? ` · 🎧 ${p0.music_line}` : p0.music_state === 'unclear' ? ' · 🎧 곡 확인 필요' : '');
    const state = i.kind === 'app'
      ? [h('span', { class: `chip ${{ done: 'ok', generated: 'teal', packaged: 'warn' }[i.status] || ''}` }, i.status_label), ' ',
        h('span', { class: `chip ${i.published ? 'ok' : ''}` }, i.published ? '게시됨' : '게시 전')]
      : [h('span', { class: 'chip' }, '기존 게시물')];
    const sf = i.kind === 'app' ? sfMap[String(i.id)] : null;
    const sfBtn = i.kind === 'app' && i.category_id === 'restaurant' && (i.status === 'done' || i.published)
      ? h('a', { class: 'btn ghost sm', href: `#/job/${i.id}/shortform`, title: sf ? `아래툰 숏폼: ${sf.label}` : '이 작품으로 아래툰 숏폼 만들기' },
        sf?.has_current ? `숏폼 v${String(sf.version).padStart(3, '0')}` : '이 작품으로 숏폼 제작') : null;
    const acts = i.kind === 'app'
      ? [sfBtn, h('button', { class: 'btn ghost sm', onclick: () => linkJobDialog(i, load) }, i.posts.length ? '편 연결' : '게시물 연결')]
      : [h('button', { class: 'btn ghost sm', onclick: () => linkPostDialog(p0, load) }, '작업과 연결'),
        p0.music_state === 'unclear' || p0.music_state === 'none' ? h('button', { class: 'btn ghost sm', onclick: () => songDialog(p0, load) }, '곡 입력') : null,
        h('button', { class: 'btn ghost sm', onclick: () => editPostDialog(p0, load) }, '정보'),
        p0.source !== 'sync' ? h('button', { class: 'btn ghost sm', onclick: () => delPost(p0) }, '삭제') : null];
    return h('tr', {},
      h('td', { class: 'arc-title' }, h('div', { class: 'row nowrap', style: { gap: '6px' } }, title,
        i.kind === 'app' ? h('span', { class: 'chip teal', title: 'BLOG LAB STUDIO에서 만든 글' }, '앱 제작') : null), sub),
      h('td', { class: 'small' }, i.blog_category || h('span', { class: 'faint' }, '-')),
      h('td', {}, postsCell(i)),
      h('td', {}, state),
      h('td', { class: 'small num faint' }, i.created_at ? h('div', { title: '생성일' }, fmtDate(i.created_at).slice(0, 10)) : h('div', {}, '-'),
        h('div', { title: '마지막 수정' }, `수정 ${fmtDate(i.updated_at).slice(2, 10)}`)),
      h('td', { class: 'r' }, h('div', { class: 'row', style: { justifyContent: 'flex-end', gap: '2px', flexWrap: 'nowrap' } },
        i.folder ? h('button', { class: 'btn ghost sm', title: i.folder.path, onclick: () => openFolder(i.folder) }, icon('folder'), '폴더') : null, acts)));
  }

  async function delPost(p) {
    if (!await confirmDialog('게시물 기록 삭제', `‘${p.title}’ 기록을 앱에서 지울까요?\n네이버 블로그의 글은 그대로입니다. 이 게시물로 기록한 추천곡 사용 기록도 정리됩니다.`, '삭제', true)) return;
    try { await api.del(`/api/blog/posts/${p.id}?confirm=true`); toast('삭제했습니다.', 'ok'); load(); } catch (e) { toast(e.message, 'error', 7000); }
  }

  const sel = (key, opts, label) => h('select', { class: 'field', 'aria-label': label, onchange: (e) => { f[key] = e.target.value; load(); } },
    opts.map(([v, l]) => h('option', { value: v, selected: f[key] === v }, l)));
  const date = (key, label) => h('input', { class: 'field', type: 'date', 'aria-label': label, title: label, onchange: (e) => { f[key] = e.target.value; load(); } });
  const search = h('input', { class: 'field', type: 'search', placeholder: '제목 검색', 'aria-label': '제목 검색', oninput: debounce((e) => { f.q = e.target.value; load(); }, 250) });
  const bar = syncBar(load);
  let kind = 'blog';
  const kindTabs = h('div', { class: 'row', role: 'tablist', style: { gap: '6px', marginBottom: '12px' } });
  const blogArea = h('div');
  const otherArea = h('div', { class: 'panel hidden' });
  const paintKinds = () => put(kindTabs, KINDS.map(([k, l]) => h('button', { class: `tab ${kind === k ? 'active' : ''}`, role: 'tab', 'aria-selected': kind === k,
    onclick: () => {
      kind = k; paintKinds();
      blogArea.classList.toggle('hidden', k !== 'blog');
      otherArea.classList.toggle('hidden', k === 'blog');
      if (k !== 'blog') contentsTable(otherArea, k);
    } }, l, k !== 'blog' ? h('span', { class: 'soon-dot', title: '준비 중 — 기록만' }, '') : null)));
  paintKinds();

  view.append(
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, '작업 보관함'), h('p', {}, '앱에서 만든 글과 블로그에 이미 올린 글을 함께 봅니다. 게시일은 실제 게시물에서 확인한 날짜입니다.')),
      h('div', { class: 'row', style: { gap: '8px' } },
        // v0.9.0 재사용 콘텐츠 5종 — 작업보관함 전용(게시 완료 글을 읽기 전용으로 모아 새 글)
        h('button', { class: 'btn sm', title: '게시 완료한 글을 모아 새 글(맛집 TOP·오전/오후·비 오는 날·해외 주의사항·여행 꿀팁)을 만듭니다', onclick: () => reuseDialog() }, '재사용 콘텐츠 만들기'),
        h('button', { class: 'btn ghost sm', title: '동기화로 찾지 못한 게시물을 직접 기록합니다', onclick: () => missingDialog(load) }, '누락건 등록'))),
    kindTabs,
    otherArea,
    blogArea);
  const mergeBox = h('div');  // v0.7.1(BUG-09) 직접 등록 기록과 같은 글일 수 있는 게시물 알림(자동으로 합치지 않음)
  refreshMerge = () => { put(mergeBox, mergeNotice(load)); bar.refresh?.(); };  // 목록을 다시 읽을 때 위쪽 게시물 수도 함께
  blogArea.append(
    bar,
    mergeBox,
    h('div', { class: 'panel', style: { marginTop: '14px' } },
      h('div', { class: 'toolbar arc-tools' },
        h('div', { class: 'search' }, icon('search'), search),
        sel('kind', [['', '모든 글'], ['app', '앱에서 만든 글'], ['external', '기존 게시물']], '글 종류'),
        sel('state', [['', '게시 여부 전체'], ['published', '게시됨'], ['unpublished', '게시 전']], '게시 여부'),
        sel('category', [['', '전체 제작 카테고리'], ...cats.map(c => [c.id, c.name])], '제작 카테고리'),
        blogCatSel,
        h('span', { class: 'arc-period', title: '정렬 기준 날짜(게시일·수정일·생성일)로 기간을 거릅니다' }, date('date_from', '기간 시작'), '~', date('date_to', '기간 끝')),
        sel('sort', SORTS, '정렬'),
        h('span', { class: 'grow' }), countBox),
      listBox));
  await load();
  return () => bar.stop();
}
