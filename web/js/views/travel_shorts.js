// v1.0.0 아래툰 여행 쇼츠 — 국내여행·해외여행 작업 화면 ‘여행 쇼츠’ 탭.
// 일차 단위(D01, D02 …)마다 초안 → 렌더 → 자동 검수 → 버전. 블로그 원고·게시 상태는 읽기만 한다.
// 기본 구성·직접 수정·렌더는 AI를 부르지 않는다. ‘AI 자동 구성’·‘AI 수정 요청’만 확인 창을 거쳐 Codex를 1회 실행한다.
import { api, download } from '../api.js';
import { h, put, toast, modal, fmtDate } from '../ui.js';

const STATE_CHIP = { draft: '', running: 'teal', done: 'ok', failed: 'err' };
const SIDE = [['left', '왼쪽'], ['center', '가운데'], ['right', '오른쪽']];
const PEOPLE_CHIP = { clear: 'ok', user_ok: 'ok', face: 'err', small_face: 'err', back_review: 'warn', crowd: 'warn', uncertain: 'warn', name_review: 'warn', user_exclude: '' };
const USE_RULE = { shorts_only: '쇼츠 전용(블로그 사용 금지)', banned: '사용 금지 — 제작에서 제외', unclear: '용도 불명확 — 확인 전에는 쓰지 않음' };
const USE_CHOICE = { all: '블로그·쇼츠 모두 사용', shorts_only: '쇼츠 전용(블로그 사용 금지)', banned: '사용하지 않음' };
const CHANGE_LABEL = { all: '전체(새로 만들기)', title: '제목', hook: '후킹 문구', course: '코스', highlight: '하이라이트', ending: '엔딩', cover: '썸네일' };
const v3 = (n) => `v${String(n).padStart(3, '0')}`;

export async function renderTravelShorts(body, ctx) {
  const jid = ctx.job.id;
  let st = null;
  let an = null;
  let sel = null;
  let draft = null;
  let timer = null;
  let stopped = false;
  const head = h('div', { class: 'stack' });
  const main = h('div', { class: 'stack' });
  put(body, h('div', { class: 'stack' }, head, main));

  const call = async (fn, okMsg) => {
    try { const r = await fn(); if (okMsg) toast(okMsg, 'ok'); return r; }
    catch (e) {
      const d = e.detail || e.data?.detail;
      if (d && typeof d === 'object' && d.problems) {
        modal('렌더하지 않았습니다', h('div', { class: 'stack tight small' }, h('div', {}, d.message || ''), ...d.problems.map(p => h('div', {}, `· ${p}`))),
          [{ label: '닫기', value: true }]);
      } else toast(e.message, 'err');
      return null;
    }
  };

  async function load() {
    try { st = await api.get(`/api/jobs/${jid}/travel`); }
    catch (e) { put(main, h('div', { class: 'callout warn' }, e.message)); return; }
    if (!sel && st.units.length) sel = st.units[0].unit_key;
    if (sel && st.units.some(u => u.unit_key === sel && u.has_draft)) {
      try { draft = await api.get(`/api/jobs/${jid}/travel/${sel}/draft`); } catch { draft = null; }
    } else draft = null;
    paint();
    clearTimeout(timer);
    if (!stopped && st.task?.state === 'running') timer = setTimeout(load, 1500);
  }

  function paint() {
    put(head, h('div', { class: 'panel' },
      h('div', { class: 'panel-title' }, h('h2', {}, '여행 쇼츠'),
        h('div', { class: 'row' }, h('span', { class: 'chip' }, `기준 ${st.standard_id}`), h('span', { class: 'chip', title: '인물 노출 검사기(무료 로컬)' }, st.people_detector))),
      h('p', { class: 'small muted', style: { margin: 0 } },
        '하루 한 편(20~25초 권장)이 기본입니다. 기본 구성·직접 수정·렌더는 AI를 쓰지 않습니다. 결과는 ‘숏폼/여행/일차/v번호’에 버전별로 쌓이고 덮어쓰지 않습니다. 게시는 직접 합니다.')));
    const parts = [];
    if (st.task?.state === 'running') parts.push(taskPanel());
    parts.push(mediaPanel());
    parts.push(placePanel());
    if (!st.units.length) parts.push(analyzePanel());
    else parts.push(unitTabs(), ...unitPanels(), analyzePanel(true));
    put(main, ...parts);
  }

  function taskPanel() {
    const t = st.task;
    return h('div', { class: 'panel stack tight' },
      h('div', { class: 'row' }, h('strong', { class: 'grow' }, `${t.unit} · ${t.stage_label}`), h('span', { class: 'small muted' }, `${t.elapsed}초`),
        h('button', { class: 'btn sm', onclick: async () => { await call(() => api.post(`/api/jobs/${jid}/travel/cancel`)); load(); } }, '취소')),
      h('div', { class: 'progress' }, h('div', { class: 'bar', style: { width: `${t.progress || 0}%` } })),
      t.message ? h('div', { class: 'small muted' }, t.message) : null);
  }

  function mediaPanel() {
    const inp = h('input', { class: 'field', placeholder: '원본 사진·영상 폴더 전체 경로(예: …\\태국 방콕 사진)', 'aria-label': '원본 폴더' });
    const info = h('div', { class: 'small muted' });
    api.get(`/api/jobs/${jid}/travel/media`).then(m => {
      inp.value = m.media_dir || '';
      const v = m.items.filter(x => x.kind === 'video').length;
      put(info, `찾은 자료 ${m.items.length}개(영상 ${v}개)${m.unassigned ? ` · 일차 미확인 ${m.unassigned}개(직접 교체 후보)` : ''}${m.missing.length ? ` · 못 찾은 자료 ${m.missing.length}개` : ''} — 원본은 읽기만 합니다.`);
    }).catch(() => {});
    return h('details', { class: 'panel' }, h('summary', {}, h('strong', {}, '원본 사진·영상 폴더')),
      h('div', { class: 'stack tight', style: { marginTop: '8px' } },
        h('div', { class: 'row' }, inp, h('button', { class: 'btn sm', onclick: async () => {
          if (await call(() => api.post(`/api/jobs/${jid}/travel/media-dir`, { path: inp.value }), '폴더를 지정했습니다.')) { an = null; load(); }
        } }, '지정')), info,
        h('div', { class: 'small muted' }, '일차는 ‘1일차·DAY 1’ 폴더 이름, 원고·질문지 동선, 파일 이름의 장소명으로 나눕니다. 일차를 알 수 없는 자료는 자동 구성에 쓰지 않고 직접 교체할 때만 고를 수 있습니다.')));
  }

  // v1.0.1 미디어 장소 확인(검수 BUG-02·03): 장소가 확인되지 않은 영상은 자동 구성에 쓰지 않는다 — 장면을 보고 사용자가 장소를 고른다.
  function placePanel() {
    const box = h('div', { class: 'stack tight', style: { marginTop: '8px' } }, h('div', { class: 'small muted' }, '불러오는 중…'));
    const chip = h('span', { class: 'chip' }, '…');
    const det = h('details', { class: 'panel' }, h('summary', {}, h('strong', {}, '미디어 장소 확인'), ' ', chip), box);
    const paintRows = (r) => {
      put(chip, `영상 장소 확인 ${r.videos_linked}/${r.videos_total}`);
      const need = r.items.filter(x => x.needs_confirm);
      if (need.some(x => x.kind === 'video')) det.open = true;
      const vids = r.items.filter(x => x.kind === 'video');
      const imgs = r.items.filter(x => x.kind !== 'video');
      put(box,
        h('div', { class: 'small muted' }, '장소가 확인되지 않은 사진·영상은 자동 구성에 쓰지 않습니다. 장면을 보고 찍은 장소를 고르면, 그 장소 장면에 실제 영상이 사진보다 먼저 쓰입니다. ‘후보’는 질의응답·원고 문장에 파일 이름 단어와 장소 이름이 함께 나온 것일 뿐 자동으로 정하지 않습니다. 원본 파일·블로그 글은 바꾸지 않습니다.'),
        vids.length ? null : h('div', { class: 'small' }, '확인할 영상이 없습니다.'),
        ...vids.map(m => itemCard(m, r)),
        imgs.length ? h('details', {}, h('summary', { class: 'small' }, `장소 미확인 사진 ${imgs.filter(x => x.needs_confirm).length}장`), h('div', { class: 'stack tight' }, ...imgs.map(m => itemCard(m, r)))) : null);
    };
    const itemCard = (m, r) => {
      const days = r.days;
      const daySel = h('select', { class: 'field', 'aria-label': '일차' }, h('option', { value: '' }, '일차 선택'),
        ...days.map(d => h('option', { value: d.day, selected: d.day === m.day }, `${d.day}일차`)));
      const placeSel = h('select', { class: 'field', 'aria-label': '찍은 장소' });
      const fillPlaces = () => {
        const d = days.find(x => String(x.day) === daySel.value);
        const cur = m.place && d ? (d.places.find(p => p.id === m.place) || {}).name : '';
        put(placeSel, h('option', { value: '' }, '장소 모름(일차만 확인)'), ...(d ? d.places : []).map(p => h('option', { value: p.name, selected: p.name === cur }, p.name)));
      };
      daySel.onchange = fillPlaces; fillPlaces();
      const send = async (body, msg) => {
        const res = await call(() => api.post(`/api/jobs/${jid}/travel/media-place`, { media: m.id, ...body }), msg);
        if (res) { paintRows(res); if (res.drafts_updated?.length) load(); }
      };
      const frames = m.kind === 'video' ? m.frames : [0];
      return h('div', { class: 'card stack tight' },
        h('div', { class: 'row' }, h('strong', { class: 'grow' }, m.name),
          m.duration ? h('span', { class: 'chip' }, `${Number(m.duration).toFixed(1)}초`) : null,
          h('span', { class: `chip ${m.needs_confirm ? 'warn' : 'ok'}` }, m.needs_confirm ? '장소 미확인' : (m.basis_label || '확인됨')),
          m.use_rule ? h('span', { class: 'chip' }, USE_RULE[m.use_rule] || m.use_rule) : null),
        h('div', { class: 'row', style: { gap: '4px', flexWrap: 'wrap' } }, ...frames.map(t => h('img', {
          src: `/api/jobs/${jid}/travel/media-frame/${encodeURIComponent(m.id)}?t=${t}`, loading: 'lazy', alt: `${m.name} ${t}초 장면`,
          style: { height: '120px', borderRadius: '6px', background: 'var(--surface-2, #eee)' } }))),
        ...(m.hints || []).map(x => h('div', { class: 'small callout' }, `후보: ${x.day}일차 ${x.place} — `, ...x.evidence.map(ev => h('div', { class: 'muted' }, ev)))),
        m.proxy_note ? h('div', { class: 'small callout warn' }, `참고(사용자 확인 아님): ${m.proxy_note.day || '?'}일차 ${m.proxy_note.place || '장소 없음'} — ${m.proxy_note.note || m.proxy_note.by}. 확정하려면 직접 확인하세요.`) : null,
        h('div', { class: 'row' }, daySel, placeSel,
          h('button', { class: 'btn sm primary', onclick: () => {
            if (!daySel.value) { toast('일차를 고르세요.', 'warn'); return; }
            send({ day: Number(daySel.value), place: placeSel.value }, placeSel.value ? `${placeSel.value} 영상으로 확인했습니다.` : '일차만 확인했습니다(장소 미확인 — 장면에는 쓰지 않음).');
          } }, '확인'),
          h('button', { class: 'btn sm', onclick: () => send({ exclude: true }, '이 자료는 쓰지 않습니다.') }, '쓰지 않음')),
        m.file_rule ? useRow(m) : null);
    };
    // v1.0.1 보완: 파일 이름에 용도 표시(사용금지·쇼츠)가 있는 자료 — 용도만 정한다(장소·인물 기준은 그대로)
    const useRow = (m) => {
      const sel = h('select', { class: 'field', 'aria-label': '용도' },
        h('option', { value: '' }, '파일 이름 기준 따르기'),
        ...Object.entries(USE_CHOICE).map(([k, v]) => h('option', { value: k, selected: m.use_decided === k }, v)));
      return h('div', { class: 'row small' },
        m.use_rule === 'unclear' ? h('span', { class: 'chip warn' }, '용도 확인 필요') : null,
        h('span', { class: 'muted grow' }, '용도'), sel,
        h('button', { class: 'btn sm', onclick: async () => {
          const res = await call(() => api.post(`/api/jobs/${jid}/travel/media-use`, { media: m.id, use: sel.value }), '용도를 저장했습니다.');
          if (res) { paintRows(res); if (res.drafts_updated?.length) load(); }
        } }, '용도 저장'));
    };
    api.get(`/api/jobs/${jid}/travel/media-places`).then(paintRows).catch(e => put(box, h('div', { class: 'small muted' }, e.message)));
    return det;
  }

  function analyzePanel(collapsed = false) {
    const box = h('div', { class: 'stack tight' });
    const run = async () => {
      put(box, h('div', { class: 'small muted' }, '분석 중…'));
      an = await call(() => api.get(`/api/jobs/${jid}/travel/analyze`));
      if (an) paintAnalysis(box);
    };
    if (an) paintAnalysis(box);
    const inner = h('div', { class: 'stack tight' }, h('div', { class: 'row' },
      h('span', { class: 'grow small muted' }, '일차·장소·사진/영상을 자동으로 나눕니다(AI 없음 · 아무것도 바꾸지 않음).'),
      h('button', { class: 'btn sm', onclick: run }, an ? '다시 분석' : '자동 분석')), box);
    return collapsed ? h('details', { class: 'panel' }, h('summary', {}, h('strong', {}, '일차 분석·단위 추가')), inner)
      : h('div', { class: 'panel stack tight' }, h('h3', {}, '1. 일차 분석'), inner);
  }

  function paintAnalysis(box) {
    const have = new Set((an.existing || []).map(u => u.unit_key));
    const picks = {};
    an.units.forEach(u => { picks[u.unit_key] = !have.has(u.unit_key); });
    const merges = {};
    put(box,
      h('div', { class: 'small' }, `근거: ${an.source}${an.region ? ` · 지역 ${an.region}` : ''} · 자료 ${an.media.length}개`),
      ...an.days.map(d => {
        const media = an.media.filter(m => m.day === d.day);
        return h('div', { class: 'card stack tight' },
          h('div', { class: 'row' }, h('strong', {}, `${d.day}일차`), h('span', { class: 'small muted' }, `사진 ${media.filter(m => m.kind === 'image').length} · 영상 ${media.filter(m => m.kind === 'video').length}`)),
          h('div', { class: 'small' }, d.places.length ? d.places.map(p => p.name).join(' → ') : '장소를 찾지 못했습니다(코스 확인 화면에서 추가)'));
      }),
      an.media.some(m => !m.day) ? h('div', { class: 'callout warn small' }, `일차를 알 수 없는 자료 ${an.media.filter(m => !m.day).length}개 — 자동 구성에는 쓰지 않습니다.`) : null,
      h('h4', {}, '만들 단위(하루 한 편)'),
      ...an.units.map(u => h('label', { class: 'row small' },
        h('input', { type: 'checkbox', checked: picks[u.unit_key], disabled: have.has(u.unit_key), onchange: (e) => { picks[u.unit_key] = e.target.checked; } }),
        h('span', {}, `${u.unit_key} — 자료 ${u.media}개 · 장소 ${u.places}곳${have.has(u.unit_key) ? ' (이미 있음)' : ''}`))),
      ...(an.merge_suggestions || []).map(s => h('label', { class: 'row small callout' },
        h('input', { type: 'checkbox', onchange: (e) => { merges[s.unit_key] = e.target.checked ? s.days : null; } }),
        h('span', {}, `합치기 제안 ${s.unit_key}: ${s.reason}`))),
      h('div', { class: 'row' }, h('button', { class: 'btn primary', onclick: async () => {
        const merged = Object.values(merges).filter(Boolean);
        const inMerge = new Set(merged.flat());
        const groups = [...merged, ...an.units.filter(u => picks[u.unit_key] && !u.days.some(d => inMerge.has(d))).map(u => u.days)];
        if (!groups.length) { toast('만들 단위를 고르세요.', 'warn'); return; }
        const r = await call(() => api.post(`/api/jobs/${jid}/travel/units`, { groups }));
        if (r) { toast(r.created.length ? `${r.created.join(', ')}을(를) 만들었습니다.` : '새로 만든 단위가 없습니다.', 'ok'); sel = r.created[0] || sel; an = null; load(); }
      } }, '단위 만들기')));
  }

  function unitTabs() {
    return h('div', { class: 'row', role: 'tablist' }, ...st.units.map(u => h('button', {
      class: `btn sm ${u.unit_key === sel ? 'primary' : ''}`, role: 'tab', 'aria-selected': u.unit_key === sel,
      onclick: () => { sel = u.unit_key; load(); },
    }, u.unit_key, ' ', h('span', { class: `chip ${STATE_CHIP[u.state] || ''}` }, u.current_version ? v3(u.current_version) : (u.has_draft || u.state === 'running' ? u.state_label : '새로')))));
  }

  function unitPanels() {
    const u = st.units.find(x => x.unit_key === sel);
    if (!u) return [];
    const busy = st.task?.state === 'running';
    const lt = u.last_task || {};
    const out = [];
    out.push(h('div', { class: 'panel stack tight' },
      h('div', { class: 'panel-title' }, h('h3', {}, `${u.unit_key} · DAY ${u.days.map(d => String(d).padStart(2, '0')).join('–')}`),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', disabled: busy, onclick: async () => {
            if (u.has_draft && !(await modal('기본 구성으로 다시', h('p', {}, '지금 초안을 기본 구성으로 바꿉니다(결과 버전은 그대로). 계속할까요?'), [{ label: '취소', value: false }, { label: '바꾸기', value: true, kind: 'primary' }]))) return;
            if (await call(() => api.post(`/api/jobs/${jid}/travel/${u.unit_key}/auto`, {}), '기본 구성을 만들었습니다(AI 없음).')) load();
          } }, '기본 구성(AI 없음)'),
          h('button', { class: 'btn sm', disabled: busy, onclick: () => aiDialog(u, '') }, 'AI 자동 구성'),
          h('button', { class: 'btn sm primary', disabled: busy || !u.has_draft || (draft?.problems || []).length > 0, onclick: async () => {
            if (await call(() => api.post(`/api/jobs/${jid}/travel/${u.unit_key}/render`, {}))) load();
          } }, '렌더(새 버전)'))),
      lt.state === 'failed' && !busy ? h('div', { class: 'callout warn small stack tight' }, h('strong', {}, `마지막 작업 실패${lt.ended ? ` · ${fmtDate(lt.ended)}` : ''}`),
        h('div', {}, lt.message || ''), ...(lt.problems || []).slice(0, 10).map(p => h('div', {}, `· ${p}`))) : null,
      lt.state === 'done' && lt.message && !busy ? h('div', { class: 'small muted' }, lt.message) : null));
    if (draft?.plan) out.push(draftPanel(u));
    else out.push(h('div', { class: 'panel' }, h('div', { class: 'small muted' }, '아직 초안이 없습니다. ‘기본 구성’ 또는 ‘AI 자동 구성’을 누르세요.')));
    if (u.version) out.push(resultPanel(u));
    return out;
  }

  async function edit(edits, msg) {
    const r = await call(() => api.post(`/api/jobs/${jid}/travel/${sel}/edit`, { edits }), msg);
    if (r) { draft = r; paint(); }
  }

  function draftPanel(u) {
    const p = draft.plan;
    const media = Object.fromEntries(draft.media.map(m => [m.id, m]));
    const title = h('input', { class: 'field', value: p.title, 'aria-label': '제목' });
    const hook = h('input', { class: 'field', value: p.hook || '', 'aria-label': '후킹 문구' });
    const req = h('textarea', { class: 'field', rows: 2, placeholder: '예: 2번 장면 대사를 더 짧게, 썸네일 B를 야경 사진으로', 'aria-label': 'AI 수정 요청' });
    const places = p.places;
    const order = (i, d) => {
      const ids = places.map(x => x.id);
      const j = i + d;
      if (j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      edit([{ op: 'order', ids }], '순서를 바꿨습니다.');
    };
    return h('div', { class: 'panel stack' },
      h('div', { class: 'row' }, h('h3', { class: 'grow' }, '초안'), h('span', { class: 'chip' }, `${draft.seconds}초`), h('span', { class: 'chip' }, p.source || '')),
      draft.problems.length ? h('div', { class: 'callout err small stack tight' }, h('strong', {}, '렌더 전에 고칠 곳'), ...draft.problems.map(x => h('div', {}, `· ${x}`))) : null,
      draft.warnings.length || draft.route_problems.length ? h('div', { class: 'callout warn small stack tight' }, ...[...draft.route_problems, ...draft.warnings].map(x => h('div', {}, `· ${x}`))) : null,
      h('div', { class: 'grid2' },
        h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '제목(정보형)'), title),
        h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '후킹 문구'), hook)),
      h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => edit([{ op: 'title', title: title.value, hook: hook.value }], '제목을 바꿨습니다.') }, '제목 적용')),
      h('h4', {}, `코스(${(p.route || []).length}곳 · 1~9곳)`),
      h('div', { class: 'stack tight' }, ...places.map((pl, i) => h('div', { class: `row small ${pl.excluded ? 'muted' : ''}` },
        h('span', { class: 'grow' }, `${i + 1}. ${pl.name}`, pl.short !== pl.name ? h('span', { class: 'muted' }, ` (${pl.short})`) : null,
          pl.excluded ? h('span', { class: 'chip', style: { marginLeft: '6px' } }, pl.exclude_reason || '제외') : null),
        h('button', { class: 'btn sm', 'aria-label': '위로', onclick: () => order(i, -1) }, '↑'),
        h('button', { class: 'btn sm', 'aria-label': '아래로', onclick: () => order(i, 1) }, '↓'),
        h('button', { class: 'btn sm', onclick: () => edit([{ op: 'exclude', id: pl.id, value: !pl.excluded }], pl.excluded ? '다시 넣었습니다.' : '코스에서 뺐습니다.') }, pl.excluded ? '다시 넣기' : '빼기')))),
      h('h4', {}, '장면'),
      ...p.scenes.map(s => sceneCard(s, media)),
      h('h4', {}, '하이라이트·썸네일·엔딩'),
      h('div', { class: 'row small' }, h('span', { class: 'grow' }, `도입·엔딩 하이라이트: ${media[p.highlight.media]?.name || p.highlight.media}`),
        mediaSelect(p.highlight.media, (v) => edit([{ op: 'highlight', media: v, start: 0 }], '하이라이트를 바꿨습니다.'))),
      ...p.covers.map(c => h('div', { class: 'row small' }, h('span', { class: 'grow' }, `썸네일 ${c.key === 'recommended' ? '추천' : c.key}: ${media[c.media]?.name || c.media}`),
        mediaSelect(c.media, (v) => edit([{ op: 'cover', key: c.key, media: v }], '썸네일 후보를 바꿨습니다.'), 'image'))),
      endingRow(p),
      peoplePanel(),
      h('h4', {}, 'AI 수정 요청(선택)'),
      req, h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => { if (!req.value.trim()) { toast('바꿀 내용을 적어 주세요.', 'warn'); return; } aiDialog(u, req.value.trim()); } }, 'AI 수정 요청')));

    function mediaSelect(cur, onpick, only) {
      const s = h('select', { class: 'field', style: { width: 'auto', maxWidth: '260px' }, 'aria-label': '미디어' },
        ...draft.media.filter(m => !only || m.kind === only).map(m => h('option', { value: m.id, selected: m.id === cur },
          `${m.kind === 'video' ? '🎬 ' : ''}${m.name}${m.unassigned ? ' (일차 미확인)' : ''}`)));
      s.onchange = () => onpick(s.value);
      return s;
    }

    function sceneCard(s, mediaMap) {
      const m = mediaMap[s.media] || {};
      const lines = h('textarea', { class: 'field', rows: 2, 'aria-label': '대사' }, (s.lines || []).join('\n'));
      const side = h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '말풍선 위치' }, ...SIDE.map(([v, l]) => h('option', { value: v, selected: v === s.side }, l)));
      const start = m.kind === 'video' ? h('input', { class: 'field', type: 'number', step: '0.1', min: 0, value: s.start || 0, style: { width: '90px' }, 'aria-label': '영상 시작(초)' }) : null;
      const place = places.find(x => x.id === s.place);
      return h('div', { class: 'card row', style: { alignItems: 'flex-start', gap: '12px' } },
        h('img', { src: `/api/jobs/${jid}/travel/${sel}/media/${encodeURIComponent(s.media)}`, alt: m.name || '', loading: 'lazy',
          style: { width: '72px', height: '128px', objectFit: 'cover', borderRadius: '6px', background: 'var(--surface-2, #eee)' } }),
        h('div', { class: 'stack tight grow' },
          h('div', { class: 'row small' }, h('strong', {}, s.id), h('span', {}, place?.name || s.place), h('span', { class: 'muted' }, `${(s.frames / 30).toFixed(1)}초`),
            h('span', { class: 'chip' }, m.kind === 'video' ? '실제 영상' : '사진')),
          h('div', { class: 'row small' }, '미디어 ', mediaSelect(s.media, (v) => edit([{ op: 'scene', id: s.id, media: v, start: 0 }], '미디어를 바꿨습니다.')),
            start ? h('span', {}, ' 시작 ', start, '초') : null),
          lines,
          h('div', { class: 'row small' }, '위치 ', side, h('span', { class: 'muted' }, ` 캐릭터 ${s.actor || '없음'}`),
            h('button', { class: 'btn sm', onclick: () => {
              const e = { op: 'scene', id: s.id, lines: lines.value.split('\n').map(x => x.trim()).filter(Boolean).slice(0, 2), side: side.value };
              if (start) e.start = Number(start.value || 0);
              edit([e], `${s.id}을(를) 고쳤습니다.`);
            } }, '이 장면 적용'))));
    }

    function endingRow(pl) {
      const t = h('textarea', { class: 'field', rows: 2, 'aria-label': '엔딩 대사' }, (pl.ending.lines || []).join('\n'));
      return h('div', { class: 'stack tight' }, h('span', { class: 'small muted' }, pl.ending.next_days?.length ? `엔딩(다음 날 예고 — ${pl.ending.next_days[0]}일차)` : '엔딩(블로그 안내)'), t,
        h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => edit([{ op: 'ending', lines: t.value.split('\n').map(x => x.trim()).filter(Boolean).slice(0, 2) }], '엔딩을 바꿨습니다.') }, '엔딩 적용')));
    }
  }

  function peoplePanel() {
    const rows = Object.entries(draft.people || {});
    if (!rows.length) return null;
    // v1.0.2(FIX-01): 렌더 전 최종 미리보기 — 자동 검출이 놓친 인물(앉은 사람·마스크·옆모습)을 사용자가 직접 보고 뺄 수 있게 항상 펼친다
    const preview = r => h('img', { src: r.kind === 'video' ? `/api/jobs/${jid}/travel/media-frame/${encodeURIComponent(r.media)}?t=${Number(r.start || 0)}`
      : `/api/jobs/${jid}/travel/${sel}/media/${encodeURIComponent(r.media)}`, alt: `${r.use} 미리보기`, loading: 'lazy',
      style: 'width:72px;height:96px;object-fit:cover;border-radius:6px;flex:none' });
    const log = draft.plan?.replace_log || [];
    return h('details', { class: 'card', open: true },
      h('summary', {}, h('strong', {}, '인물 노출 검사·최종 미리보기'), ` — 쓰는 구간 ${rows.length}곳, 확인 필요 ${rows.filter(([, r]) => !r.usable).length}곳`),
      h('div', { class: 'small muted' }, '자동 검출은 완벽하지 않습니다(작은 얼굴·옆모습·마스크·앉은 사람을 놓치거나 무늬를 얼굴로 볼 수 있음). 렌더 전에 아래 미리보기를 직접 보고, 사람이 보이면 ‘사용 안 함’을 누르세요 — 같은 장소의 인물 없는 다른 자료로 바꾸고, 없으면 그 장소를 뺍니다. 직접 보고 확인한 경우에만 ‘얼굴 안 보임’을 누르세요.'),
      log.length ? h('div', { class: 'callout warn small' }, ...log.map(x => h('div', {}, x))) : null,
      ...rows.map(([k, r]) => h('div', { class: 'row small' }, preview(r),
        h('span', { class: 'grow' }, `${r.use} · ${r.name}`, r.samples ? h('span', { class: 'muted' }, ` (${r.samples}장 검사)`) : null,
          r.note ? h('span', { class: 'muted' }, ` · ${r.note}`) : null),
        h('span', { class: `chip ${PEOPLE_CHIP[r.effective] || ''}` }, r.label),
        h('button', { class: 'btn sm', onclick: () => edit([{ op: 'people', key: r.media, value: 'user_ok' }], '사용자 확인으로 기록했습니다.') }, '얼굴 안 보임'),
        h('button', { class: 'btn sm', onclick: () => edit([{ op: 'people', key: r.media, value: 'user_exclude' }], '사용하지 않음으로 기록했습니다.') }, '사용 안 함'))));
  }

  async function aiDialog(u, request) {
    let choice = null;
    try { choice = await api.get(`/api/jobs/${jid}/ai-choice?task=${request ? 'travel_revise' : 'travel_plan'}`); } catch { /* 표시만 */ }
    const rec = choice?.recommend || {};
    const ok = await modal(request ? 'AI 수정 요청' : 'AI 자동 구성', h('div', { class: 'stack tight small' },
      h('p', {}, request ? `요청: “${request}”` : '기본 구성(장소·실제 사진/영상)을 바탕으로 대사·캐릭터·제목·엔딩·썸네일 고르기를 다듬습니다.'),
      h('p', {}, '기존 ChatGPT 로그인으로 Codex를 1회 실행합니다(API 키·추가 결제 없음). 결과는 초안에만 들어가고, 렌더해야 새 버전이 됩니다.'),
      rec.model ? h('p', { class: 'muted' }, `추천: ${rec.model_name || rec.model} · ${rec.effort} — ${rec.reason || ''}`) : h('p', { class: 'muted' }, rec.note || '')),
      [{ label: '취소', value: false }, { label: '실행', value: true, kind: 'primary' }]);
    if (!ok) return;
    if (await call(() => api.post(`/api/jobs/${jid}/travel/${u.unit_key}/ai`, request ? { request } : {}), 'Codex 실행을 시작했습니다.')) load();
  }

  function resultPanel(u) {
    const v = u.version;
    const ver = v.verification || {};
    const base = `/api/jobs/${jid}/travel/${u.unit_key}/file`;
    return h('div', { class: 'panel stack' },
      h('div', { class: 'panel-title' }, h('h3', {}, `결과 ${v3(v.version)}`),
        h('div', { class: 'row' },
          h('span', { class: `chip ${ver.pass ? 'ok' : 'err'}` }, ver.pass ? '자동 검수 통과' : '검수 실패'),
          h('span', { class: 'chip' }, `${ver.seconds}초 · ${ver.frames}프레임`),
          ver.segments?.reused?.length ? h('span', { class: 'chip', title: '바뀌지 않은 조각은 다시 그리지 않았습니다' }, `조각 재사용 ${ver.segments.reused.length}/${ver.segments.reused.length + ver.segments.rendered.length}`) : null)),
      v.exists ? h('video', { src: `${base}?path=video.mp4&v=${v.version}`, controls: true, preload: 'metadata', style: { width: '270px', height: '480px', background: '#000', borderRadius: '8px' } })
        : h('div', { class: 'callout warn small' }, '결과 영상 파일을 찾을 수 없습니다(폴더가 옮겨졌을 수 있음).'),
      (ver.warnings || []).length ? h('div', { class: 'callout warn small' }, ...ver.warnings.map(x => h('div', {}, `· ${x}`))) : null,
      h('h4', {}, '썸네일 후보'),
      h('div', { class: 'row', style: { gap: '12px', alignItems: 'flex-start' } }, ...v.covers.map(k => h('div', { class: 'stack tight', style: { alignItems: 'center' } },
        h('img', { src: `${base}?path=covers/${k}.jpg&v=${v.version}`, alt: `썸네일 ${k}`, style: { width: '135px', height: '240px', objectFit: 'cover', borderRadius: '6px',
          outline: v.selected === k ? '3px solid var(--primary)' : 'none' } }),
        h('div', { class: 'row small' }, k === v.recommended ? h('span', { class: 'chip ok' }, '추천') : null, h('span', {}, k === 'recommended' ? '추천안' : k)),
        h('button', { class: `btn sm ${v.selected === k ? 'primary' : ''}`, onclick: async () => { if (await call(() => api.post(`/api/jobs/${jid}/travel/${u.unit_key}/cover`, { key: k }), '썸네일을 골랐습니다.')) load(); } },
          v.selected === k ? '선택됨' : '이것으로')))),
      h('div', { class: 'row' },
        h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/travel/download?unit=${u.unit_key}&what=video`) }, '영상 내려받기'),
        h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/travel/download?unit=${u.unit_key}&what=all`) }, '이 일차 전체(ZIP)'),
        h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/travel/download`) }, '모든 일차(ZIP)')),
      (v.changes || []).length ? h('div', { class: 'small muted' }, '바뀐 곳: ', v.changes.map(c => CHANGE_LABEL[c.target] || (/^S\d+$/.test(c.target) ? `장면 ${c.target}` : c.target)).join(', ')) : null,
      h('details', {}, h('summary', { class: 'small' }, `버전 기록(${u.versions.length})`),
        ...u.versions.map(x => h('div', { class: 'row small' },
          h('span', { class: 'grow' }, `${v3(x.version)} · ${x.kind === 'create' ? '처음' : '수정'}${x.parent ? `(${v3(x.parent)}에서)` : ''} · ${fmtDate(x.created_at)}`),
          x.version === u.current_version ? h('span', { class: 'chip ok' }, '현재') : h('button', { class: 'btn sm', onclick: async () => {
            if (!(await modal('되돌리기', h('p', {}, `${v3(x.version)}을 현재 결과로 표시하고 초안도 그 버전으로 바꿉니다. 파일은 지우거나 덮어쓰지 않습니다.`), [{ label: '취소', value: false }, { label: '되돌리기', value: true, kind: 'primary' }]))) return;
            if (await call(() => api.post(`/api/jobs/${jid}/travel/${u.unit_key}/restore/${x.version}`), '되돌렸습니다.')) load();
          } }, '이 버전으로')))));
  }

  await load();
  return () => { stopped = true; clearTimeout(timer); };
}
