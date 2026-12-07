// v0.9.1 FIX-01 AI·개발 공부일지 주제 고르기 — 제작과 분리된 단계.
// 학습 자료(폴더·파일)는 경로만 등록하고 읽기만 한다. 앱이 실제 코드·문서에서 후보를 만들고(비용 0, 외부 호출 없음),
// 사용자가 고르거나 고친 주제만 제작에 쓴다. 직접 입력도 그대로 쓸 수 있다.
import { api } from '../api.js';
import { h, put, toast, modal } from '../ui.js';

const STATUS_CHIP = { new: ['ok', '안 쓴 주제'], suspect: ['warn', '겹침 의심'], written: ['err', '이미 쓴 주제'] };

export function mountTopicPanel(box, jobId, onChange) {
  let st = null;
  let showAll = false;
  let pickId = null;
  let busy = false;
  const form = { title: '', question: '', episode: '' };

  async function load() {
    try { st = await api.get(`/api/jobs/${jobId}/topic`); } catch (e) { put(box, h('p', { class: 'muted' }, e.message)); return; }
    if (!st.enabled) { box.classList.add('hidden'); return; }
    box.classList.remove('hidden');
    paint();
  }

  async function addSources(body, url = `/api/jobs/${jobId}/topic/sources`) {
    try {
      const r = await api.post(url, body);
      if (r.cancelled) return;
      toast(`자료 ${r.added}개를 등록했습니다(원본은 읽기만 합니다)` + (r.skipped?.length ? ` · 제외 ${r.skipped.length}개: ${r.skipped.slice(0, 3).map(s => `${s.name.split(/[\\/]/).pop()}(${s.reason})`).join(', ')}` : ''), r.added ? 'ok' : 'warn', 8000);
      await load();
    } catch (e) { toast(e.message, 'error', 8000); }
  }

  async function analyze(force = false) {
    busy = true; paint();
    try {
      const a = await api.post(`/api/jobs/${jobId}/topic/analyze`, { force });
      const s = a.stats || {};
      toast(a.reused_analysis ? '자료와 기존 글이 그대로라 저장된 분석 결과를 다시 보여 줍니다.'
        : `후보 ${a.candidates.length}개를 만들었습니다(새로 읽은 파일 ${s.parsed} · 저장된 분석 재사용 ${s.reused}).`, 'ok');
    } catch (e) { toast(e.message, 'error', 8000); }
    busy = false;
    await load();
  }

  async function select(extra = {}) {
    const body = { candidate_id: pickId || undefined, title: form.title.trim(), question: form.question.trim(), episode: form.episode || undefined, ...extra };
    if (!body.candidate_id && !body.title && !st.direct_topic) { toast('후보를 고르거나 주제를 직접 입력하세요.', 'warn'); return; }
    try {
      const r = await api.post(`/api/jobs/${jobId}/topic/select`, body);
      st = r.status;
      toast(`이번 글 주제를 「${r.selected.title}」(으)로 정했습니다` + (r.selected.episode ? ` · ${r.selected.series} ${r.selected.episode}회` : '') + '. 아래에서 바로 제작을 시작할 수 있습니다.', 'ok', 7000);
      paint(); onChange?.(r.selected);
    } catch (e) {
      if (e.status === 409 && /이미 쓴/.test(e.message)) {
        const ok = await modal('이미 쓴 주제입니다', h('p', { class: 'modal-text' }, `${e.message}\n\n기존 글과 다른 점을 분명히 할 수 있을 때만 사용하세요.`),
          [{ label: '취소', value: false }, { label: '겹쳐도 사용', value: true, kind: 'danger' }]);
        if (ok) return select({ allow_overlap: true });
        return;
      }
      toast(e.message, 'error', 8000);
    }
  }

  function candCard(c) {
    const on = pickId === c.candidate_id;
    const [cls, label] = STATUS_CHIP[c.status] || ['', c.status];
    return h('label', { class: `tpk-card ${on ? 'on' : ''}` },
      h('input', { type: 'radio', name: `topic-${jobId}`, checked: on,
        onchange: () => { pickId = c.candidate_id; form.title = c.title; form.question = c.question; paint(); } }),
      h('div', { class: 'tpk-body' },
        h('div', { class: 'row wrap', style: { gap: '6px' } }, h('strong', {}, c.title), h('span', { class: `chip ${cls}` }, label)),
        h('div', { class: 'small' }, c.question),
        h('div', { class: 'small muted' }, h('b', {}, '추천 이유 '), c.reason),
        h('div', { class: 'small muted' }, h('b', {}, '기존 글과 차이 '), c.novelty_reason),
        h('div', { class: 'small muted' }, h('b', {}, '확인 '), c.verification_status),
        ...c.evidence_refs.map(e => h('details', { class: 'tpk-ev' },
          h('summary', {}, `근거: ${e.path} ${e.line}행 · ${e.symbol || ''}`),
          h('pre', {}, e.excerpt || '(발췌 없음)')))));
  }

  function paint() {
    if (!st?.enabled) return;
    const a = st.analysis;
    const sel = st.selected;
    const cands = (a?.candidates || []).filter(c => showAll || c.status !== 'written');
    const hidden = (a?.candidates || []).length - cands.length;
    const pathIn = h('input', { class: 'field', placeholder: '폴더나 파일 경로를 붙여 넣기(예: C:\\Projects\\공부)', style: { flex: 1 } });
    const titleIn = h('input', { class: 'field', value: form.title, placeholder: st.direct_topic || '주제(후보를 고르면 채워짐 — 고쳐도 됨)', oninput: (e) => { form.title = e.target.value; } });
    const qIn = h('input', { class: 'field', value: form.question, placeholder: '핵심 질문(선택)', oninput: (e) => { form.question = e.target.value; } });
    const epIn = h('input', { class: 'field', type: 'number', min: 1, value: form.episode, style: { width: '110px' },
      placeholder: st.next_episode ? `${st.next_episode}(자동)` : '자동', disabled: !st.series, oninput: (e) => { form.episode = e.target.value; } });
    put(box,
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h2', {}, '이번 글 주제'),
        h('span', { class: 'small muted' }, '자료에서 아직 쓰지 않은 주제를 추천 · 고른 주제만 제작에 사용')),
      sel ? h('div', { class: 'callout ok' }, h('b', {}, '정한 주제: '), sel.title,
        sel.episode ? ` · ${sel.series} ${sel.episode}회` : '', sel.question ? h('div', { class: 'small' }, sel.question) : null)
        : h('div', { class: 'callout warn' }, '아직 주제를 정하지 않았습니다. 자료를 등록해 추천을 받거나 직접 입력하세요. 정하기 전에는 제작을 시작하지 않습니다.'
          + (st.direct_topic ? ` (질문지에 적은 주제 「${st.direct_topic}」를 그대로 쓰려면 ‘직접 입력 주제로 정하기’)` : '')),
      h('div', { class: 'stack', style: { gap: '6px' } },
        h('b', { class: 'small' }, `학습 자료 ${st.sources.length}개`),
        st.sources.length ? h('div', { class: 'small muted tpk-src' }, st.sources.slice(0, 8).map(s => s.rel).join(' · ') + (st.sources.length > 8 ? ` 외 ${st.sources.length - 8}개` : '')) : null,
        h('div', { class: 'row wrap' },
          h('button', { class: 'btn sm', onclick: () => addSources({ mode: 'folder' }, `/api/jobs/${jobId}/topic/sources/pick`) }, '폴더 선택'),
          h('button', { class: 'btn sm', onclick: () => addSources({ mode: 'files' }, `/api/jobs/${jobId}/topic/sources/pick`) }, '파일 선택'),
          pathIn, h('button', { class: 'btn sm', onclick: () => { if (pathIn.value.trim()) addSources({ paths: [pathIn.value.trim()] }); } }, '경로 추가')),
        h('p', { class: 'small muted', style: { margin: 0 } }, '원본은 복사·수정하지 않고 읽기만 합니다. .env·키·인증서처럼 인증 정보로 보이는 파일은 등록하지 않습니다.')),
      h('div', { class: 'row wrap' },
        h('button', { class: 'btn primary', disabled: busy || !st.sources.length, onclick: () => analyze(false) }, busy ? '분석 중…' : (a ? '추천 다시 보기' : '자료 분석해 주제 추천받기')),
        a ? h('button', { class: 'btn sm', disabled: busy, onclick: () => analyze(true) }, '처음부터 다시 분석') : null,
        a ? h('span', { class: 'small muted' }, `비교한 기존 글 ${a.compared_posts}건` + (a.history_complete ? '' : ' · 블로그 공개 글을 동기화하지 않아 ‘확인 필요’')) : null),
      a ? h('div', { class: 'stack', style: { gap: '8px' } },
        h('label', { class: 'row small' }, h('input', { type: 'checkbox', checked: showAll, onchange: (e) => { showAll = e.target.checked; paint(); } }),
          `이미 쓴 주제도 보기${hidden ? `(${hidden}개 숨김)` : ''}`),
        cands.length ? h('div', { class: 'tpk-list' }, cands.map(candCard)) : h('p', { class: 'muted' }, '보여 줄 후보가 없습니다.')) : null,
      h('div', { class: 'stack', style: { gap: '6px' } },
        h('b', { class: 'small' }, pickId ? '고른 후보(고쳐서 쓸 수 있음)' : '직접 입력'),
        titleIn, qIn,
        h('div', { class: 'row wrap' },
          h('span', { class: 'small' }, st.series ? `시리즈 「${st.series}」 회차` : '회차 번호는 시리즈 이름(질문지 1번)이 있을 때만'), epIn,
          st.used_episodes?.length ? h('span', { class: 'small muted' }, `이미 쓴 번호: ${st.used_episodes.join(', ')}`) : null),
        h('div', { class: 'row wrap' },
          h('button', { class: 'btn primary', onclick: () => select() }, pickId ? '이 후보로 정하기' : '이 주제로 정하기'),
          pickId ? h('button', { class: 'btn sm', onclick: () => { pickId = null; form.title = ''; form.question = ''; paint(); } }, '후보 선택 풀기') : null,
          !pickId && st.direct_topic && !form.title ? h('button', { class: 'btn sm', onclick: () => select({ title: '' }) }, '직접 입력 주제로 정하기') : null)));
  }

  load();
  return { reload: load };
}

// 서버 409 code=topic_missing → 주제 고르기 창. 정하면 true(다시 시도)
export async function resolveTopicMissing(e, jobId) {
  if (e?.data?.code !== 'topic_missing') return false;
  let chosen = null;
  const box = h('div', { class: 'stack' });
  let close = null;
  mountTopicPanel(box, jobId, (sel) => { chosen = sel; close?.(true); });
  await modal('이번 글 주제 정하기', box, [{ label: '닫기', value: null }], { wide: true, bind: (c) => { close = c; } });
  if (!chosen) toast('주제를 정하지 않아 제작을 시작하지 않았습니다.', 'info');
  return !!chosen;
}
