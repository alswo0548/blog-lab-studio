// v0.8.0 아래툰 맛집 숏폼 — 작업 화면 ‘아래툰 숏폼’ 탭.
// 블로그 원고·썸네일·게시 상태는 읽기만 한다. 숏폼 상태(미제작·제작 중·제작 완료·수정 중·제작 실패)와
// ‘유효한 현재 결과가 있는지’는 따로 보여 준다. 덮어쓰지 않고 새 버전으로만 쌓는다.
import { api, download } from '../api.js';
import { h, put, toast, modal, fmtDate } from '../ui.js';
import { modelPicker, effortLabel } from './codex_panel.js';

const STATE_CHIP = { none: '', running: 'teal', revising: 'teal', done: 'ok', failed: 'err' };
const PLAT = [['naver_clip', '네이버 클립'], ['youtube', '유튜브 쇼츠'], ['instagram', '인스타그램 릴스']];
const REVISE_KINDS = ['intro', 'scene', 'media', 'length', 'actor', 'position', 'lines', 'balloon', 'animation', 'sfx', 'ambient', 'ending', 'thumbnail'];
const KIND_LABEL = { create: '처음 제작', revise: '부분 수정', captions: '업로드 정보' };

async function copy(text, what) {
  try { await navigator.clipboard.writeText(text); toast(`${what}을(를) 복사했습니다.`, 'ok'); }
  catch {
    const ta = h('textarea', { style: { position: 'fixed', left: '-9999px' } }, text);
    document.body.append(ta); ta.select();
    const ok = document.execCommand('copy'); ta.remove();
    toast(ok ? `${what}을(를) 복사했습니다.` : '복사하지 못했습니다. 글을 직접 선택해 복사하세요.', ok ? 'ok' : 'warn');
  }
}
const sec = (f) => `${(f / 30).toFixed(1)}초`;
// 제작 기준 요약(길이·화면·엔딩 문구는 기준 값에서 — v0.8.1)
const stdSummary = (st) => {
  const len = st.seconds ? `${st.seconds[0]}~${st.seconds[1]}초` : '';
  const cv = st.canvas ? `${st.canvas[0]}×${st.canvas[1]}` : '1080×1920';
  const end = (st.ending_lines || []).length ? `엔딩 ‘${st.ending_lines.join(' / ')}’` : '';
  return [len, cv, `${st.fps || 30}fps`, '고화질', end].filter(Boolean).join(' · ');
};

export async function renderShortform(body, ctx) {
  const jid = ctx.job.id;
  let st = null;
  let meta = null;
  let timer = null;
  let stopped = false;
  let tab = 'naver_clip';
  let edits = {};
  const head = h('div', { class: 'stack' });
  const main = h('div', { class: 'stack' });
  put(body, h('div', { class: 'stack' }, head, main));

  async function load() {
    try {
      [st, meta] = await Promise.all([api.get(`/api/jobs/${jid}/shortform`), meta ? Promise.resolve(meta) : api.get('/api/shortform/meta')]);
    } catch (e) { put(main, h('div', { class: 'callout warn' }, e.message)); return; }
    paint();
    clearTimeout(timer);
    if (!stopped && st.task?.state === 'running') timer = setTimeout(load, 1500);
  }

  function paint() {
    const lt = st.last_task || {};
    put(head, h('div', { class: 'panel' },
      h('div', { class: 'panel-title' },
        h('h2', {}, '아래툰 숏폼'),
        h('div', { class: 'row' },
          h('span', { class: `chip ${STATE_CHIP[st.state] || ''}` }, st.state_label),
          st.has_current ? h('span', { class: 'chip ok' }, `현재 결과 v${String(st.current_version).padStart(3, '0')}`) : h('span', { class: 'chip' }, '완성된 결과 없음'),
          // 현재 결과는 그 결과를 만든 기준으로, 새 제작 기준이 다르면 따로 표시(과거 결과의 기준을 바꿔 보이지 않게)
          st.current?.standard && !st.current.standard.is_current
            ? h('span', { class: 'chip', title: '현재 결과를 만든 기준(이 결과의 수정도 이 기준으로 검수)' }, `결과 기준 ${st.current.standard.id} · ${st.current.standard.version}`)
            : null,
          h('span', { class: 'chip', title: meta.standard.approval?.note || '' },
            `${st.current?.standard && !st.current.standard.is_current ? '새 제작 기준' : '기준'} ${meta.standard.id} · ${meta.standard.version}`))),
      h('p', { class: 'small muted', style: { margin: 0 } }, '블로그 원고·썸네일·게시 상태는 바꾸지 않습니다. 결과는 결과 폴더의 ‘숏폼/v번호’에 버전별로 쌓이고, 덮어쓰지 않습니다. 실제 플랫폼 게시는 직접 합니다(자동 게시·로그인 없음).'),
      !st.eligible ? h('div', { class: 'callout warn small' }, '아래툰 숏폼은 지금 맛집 카테고리에서만 만들 수 있습니다.') : null,
      lt.state === 'failed' && st.task?.state !== 'running' ? h('div', { class: 'callout warn small stack tight' },
        h('strong', {}, `마지막 작업 실패${lt.ended ? ` · ${fmtDate(lt.ended)}` : ''}`), h('div', {}, lt.message || ''),
        ...(lt.problems || []).slice(0, 12).map(p => h('div', {}, `· ${p}`)),
        st.has_current ? h('div', {}, '이전 완성본은 그대로 남아 있습니다.') : null) : null,
      st.chain ? h('div', { class: 'small muted' }, `블로그와 함께 제작: ${st.chain.message}`) : null,
      st.codex?.blocked ? h('div', { class: 'callout warn small row' }, h('span', { class: 'grow' }, st.codex.message || '숏폼 Codex 프로세스 종료를 확인하지 못했습니다.'),
        h('button', { class: 'btn sm', onclick: async () => { await api.post(`/api/jobs/${jid}/shortform/codex/recheck`); load(); } }, '종료 다시 확인')) : null));
    if (!st.eligible) { put(main); return; }
    const parts = [];
    if (st.task?.state === 'running') parts.push(taskPanel());
    if (st.has_current) parts.push(resultPanel(), captionsPanel(), revisePanel(), platformPanel(), versionsPanel());
    else if (st.task?.state !== 'running') parts.push(createPanel());
    put(main, ...parts);
  }

  function taskPanel() {
    const t = st.task;
    return h('div', { class: 'panel stack' },
      h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, `${KIND_LABEL[t.kind] || t.kind} 진행 중`),
        h('button', { class: 'btn danger sm', onclick: async () => { const r = await api.post(`/api/jobs/${jid}/shortform/cancel`); toast(r.message || '취소를 요청했습니다.', 'info'); load(); } }, '취소')),
      h('div', { class: 'row small' }, h('span', { class: 'spin' }), `${t.stage_label} · ${t.elapsed}초 경과${t.progress ? ` · ${t.progress}%` : ''}`),
      h('p', { class: 'small muted', style: { margin: 0 } }, '검수를 모두 통과해야 결과로 등록됩니다. 실패·취소·프로그램 종료 시 미완성 결과는 등록하지 않고 이전 완성본을 그대로 둡니다.'));
  }

  // ── 처음 제작
  function createPanel() {
    const box = h('div', { class: 'stack' }, h('div', { class: 'row small muted' }, h('span', { class: 'spin' }), '쓸 수 있는 사진·영상을 찾는 중…'));
    const panel = h('div', { class: 'panel stack' }, h('div', { class: 'panel-title' }, h('h3', {}, '이 작품으로 숏폼 제작')), box);
    (async () => {
      let a; let m;
      try { [a, m] = await Promise.all([api.get('/api/shortform/assets'), api.get(`/api/jobs/${jid}/shortform/media`)]); }
      catch (e) { put(box, h('div', { class: 'callout warn small' }, e.message)); return; }
      put(box, ...mediaBlock(m),
        !a.ok ? h('div', { class: 'callout warn small stack tight' }, h('strong', {}, '아래툰 자산을 쓸 수 없습니다'), ...a.problems.map(p => h('div', {}, p)),
          h('a', { href: '#/settings', class: 'small' }, '설정 → 아래툰 숏폼에서 ARAETOON 폴더 연결')) : null,
        h('div', { class: 'callout small' }, h('strong', {}, 'ChatGPT 구독 사용량을 씁니다(Codex 1회). '), '추가 결제·API 요금은 없습니다. 한도·인증 문제로 멈추면 자동으로 다시 시도하지 않습니다.'),
        h('div', { class: 'row' },
          h('button', { class: 'btn primary', disabled: !a.ok || m.items.length < 3, onclick: () => startCreate(m, false) }, st.versions.length ? '다시 제작' : '숏폼 제작 시작')));
    })();
    return panel;
  }

  function mediaBlock(m) {
    const dir = h('input', { class: 'field grow', placeholder: '원본 사진·영상이 있는 PC 폴더 전체 경로', value: m.media_dir || '' });
    const files = h('input', { type: 'file', multiple: true, accept: 'image/*,video/mp4,video/quicktime', class: 'hidden' });
    files.onchange = async () => {
      if (!files.files.length) return;
      const fd = new FormData();
      [...files.files].forEach(f => fd.append('files', f));
      try { const r = await api.form(`/api/jobs/${jid}/shortform/supplement`, fd); toast(`보충 자료 ${r.saved.length}개 저장${r.skipped.length ? ` · 건너뜀 ${r.skipped.length}` : ''}`, 'ok'); load(); }
      catch (e) { toast(e.message, 'error'); }
    };
    const img = m.items.filter(x => x.kind === 'image').length;
    const vid = m.items.filter(x => x.kind === 'video').length;
    return [
      h('dl', { class: 'kv' }, h('dt', {}, '쓸 수 있는 자료'), h('dd', {}, `사진 ${img}장 · 영상 ${vid}개`),
        h('dt', {}, '찾은 위치'), h('dd', { class: 'small' }, [...new Set(m.items.map(x => x.found_by))].join(', ') || '없음')),
      m.missing.length ? h('div', { class: 'callout warn small stack tight' },
        h('strong', {}, `찾지 못한 원본 ${m.missing.length}개 — 정말 없는 것만 연결하면 됩니다`),
        h('div', {}, m.missing.slice(0, 12).map(x => x.name).join(', ') + (m.missing.length > 12 ? ' …' : '')),
        h('div', { class: 'muted' }, `찾아본 곳: ${(m.searched || []).join(' · ')}`)) : null,
      m.items.length < 3 ? h('div', { class: 'callout warn small' }, '사진·영상이 3개 이상 있어야 만들 수 있습니다.') : null,
      h('div', { class: 'row' }, dir,
        h('button', { class: 'btn sm', onclick: async () => { try { await api.post(`/api/jobs/${jid}/shortform/media-dir`, { path: dir.value }); toast('원본 폴더를 연결했습니다.', 'ok'); load(); } catch (e) { toast(e.message, 'error'); } } }, '원본 폴더 지정'),
        h('button', { class: 'btn sm', onclick: () => files.click() }, '보충 자료 올리기'), files),
      h('p', { class: 'small muted', style: { margin: 0 } }, `보충 자료는 ${m.supplement_dir}에 저장합니다(같은 이름은 덮어쓰지 않음). 원본 파일은 옮기거나 바꾸지 않습니다.`)];
  }

  // v0.8.1 AI-01/02: 작업 종류별 추천 모델·추론 강도(이 PC Codex CLI 모델 캐시의 모델 ID) + 지난번 선택 + ‘추천값으로 복원’
  async function aiPicker(task, q = '') {
    const [cx, ch] = await Promise.all([api.get('/api/codex/status').catch(() => null), api.get(`/api/jobs/${jid}/ai-choice?task=${task}${q}`)]);
    const rec = ch.recommend;
    const st = cx ? { ...cx, models: { ...(cx.models || {}), recommended: rec.model ? { model: rec.model, effort: rec.effort } : cx.models?.recommended } } : { models: { models: [] } };
    const init = ch.saved ? { model: ch.saved.model || '', effort: ch.saved.effort || '', explicit: true } : { model: rec.model || undefined, effort: rec.effort || undefined, explicit: false };
    let p = modelPicker(st, init);
    const holder = h('div', {}, p.el);
    const reset = () => { p = modelPicker(st, { model: rec.model || '', effort: rec.effort || '', explicit: true }); put(holder, p.el); toast('추천값으로 되돌렸습니다.', 'info'); };
    const el = h('div', { class: 'stack tight' },
      h('div', { class: 'callout small stack tight' },
        h('strong', {}, `추천(${rec.label}): ${rec.model_name || 'CLI 기본 모델'} · ${rec.effort ? effortLabel(rec.effort) : '모델 기본'}`),
        h('div', {}, rec.reason), rec.note ? h('div', { class: 'muted' }, rec.note) : null,
        ch.saved ? h('div', { class: 'muted' }, `이 작업에서 지난번 고른 값: ${ch.saved.model || 'CLI 기본 모델'} · ${ch.saved.effort ? effortLabel(ch.saved.effort) : '기본'}`) : null),
      holder, h('div', { class: 'row' }, h('button', { class: 'btn ghost sm', type: 'button', onclick: reset }, '추천값으로 복원')));
    return { el, task: ch.task, ready: () => p.ready(), value: () => p.value() };
  }
  const pickerOk = (pk) => { if (pk.ready()) return true; toast('모델을 먼저 고르세요. 확인할 수 없는 모델로 바꿔 실행하지 않습니다.', 'warn', 8000); return false; };

  async function startCreate(m, newVersion) {
    let pk;
    try { pk = await aiPicker(newVersion ? 'sf_create_repeat' : 'sf_create_new'); } catch (e) { toast(e.message, 'error'); return; }
    const ok = await modal(newVersion ? '새 버전으로 다시 제작할까요?' : '숏폼 제작을 시작할까요?', h('div', { class: 'stack' },
      h('dl', { class: 'sum-grid' },
        h('div', {}, h('dt', {}, '작업'), h('dd', {}, ctx.job.title)),
        h('div', {}, h('dt', {}, '제작 기준'), h('dd', {}, `${meta.standard.id} (${stdSummary(meta.standard)})`)),
        h('div', {}, h('dt', {}, '자료'), h('dd', {}, m ? `사진 ${m.items.filter(x => x.kind === 'image').length}장 · 영상 ${m.items.filter(x => x.kind === 'video').length}개` : '현재 버전 자료')),
      ),
      pk.el,
      h('div', { class: 'callout small' }, 'Codex가 기획안(장면·대사·썸네일 6종·업로드 정보)을 만들고, 앱이 제작 기준으로 검증한 뒤 영상·썸네일을 렌더하고 자동 검수합니다. 블로그 결과는 바꾸지 않습니다.'),
      newVersion ? h('p', { class: 'small muted', style: { margin: 0 } }, '현재 버전은 그대로 남고, 새 버전이 통과하면 현재 결과로 바뀝니다.') : null),
      [{ label: '취소', value: false }, { label: '제작 시작', value: true, kind: 'primary' }]);
    if (!ok || !pickerOk(pk)) return;
    try { await api.post(`/api/jobs/${jid}/shortform/create`, { ...pk.value(), new_version: newVersion }); toast('숏폼 제작을 시작했습니다.', 'ok'); load(); }
    catch (e) { toast(e.message, 'error', 9000); }
  }

  // ── 결과(영상·썸네일·화질)
  const fileUrl = (p, dl) => `/api/jobs/${jid}/shortform/file?path=${encodeURIComponent(p)}&v=${st.current_version}${dl ? '&download=1' : ''}`;

  function resultPanel() {
    const c = st.current;
    const q = c.quality || {};
    const thumbs = h('div', { class: 'sf-thumbs' }, ...c.thumbnails.map(t => h('button', {
      class: `sf-thumb ${c.selected === t.key ? 'on' : ''}`, title: t.concept || '', onclick: async () => {
        try { await api.post(`/api/jobs/${jid}/shortform/select`, { key: c.selected === t.key ? '' : t.key }); load(); } catch (e) { toast(e.message, 'error'); }
      } },
      h('img', { src: fileUrl(`thumbnails/${t.key}.jpg`), alt: `썸네일 후보 ${t.key}`, loading: 'lazy' }),
      h('span', { class: 'row small' }, h('strong', {}, t.key), c.recommended === t.key ? h('span', { class: 'chip teal' }, '추천') : null,
        c.selected === t.key ? h('span', { class: 'chip ok' }, '선택') : null))));
    return h('div', { class: 'panel stack' },
      h('div', { class: 'panel-title' }, h('h3', {}, `현재 결과 v${String(c.version).padStart(3, '0')} · ${c.seconds.toFixed(1)}초`),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/shortform/download?what=video&v=${c.version}`) }, '영상 받기'),
          h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/shortform/download?what=thumbs&v=${c.version}`) }, '썸네일 받기'),
          h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/shortform/download?what=all&v=${c.version}`) }, '전체 받기'),
          h('button', { class: 'btn ghost sm', onclick: () => startCreate(null, true) }, '새 버전으로 다시 제작'))),
      h('div', { class: 'sf-result' },
        h('video', { class: 'sf-video', controls: true, preload: 'metadata', src: fileUrl(`video/${c.video}`) }),
        h('div', { class: 'stack grow' },
          h('dl', { class: 'kv' },
            h('dt', {}, '도입'), h('dd', {}, `${c.hook.title} / ${c.hook.question}`),
            h('dt', {}, '가게'), h('dd', {}, `${c.hook.store}${c.hook.region ? ` · ${c.hook.region}` : ''}`),
            h('dt', {}, '규격'), h('dd', {}, q.spec_pass ? `1080×1920 · 30fps · H.264 ${q.profile || ''} · AAC` : (q.spec || '확인 필요')),
            h('dt', {}, '화질'), h('dd', {}, q.avg_video_mbps != null ? `평균 ${q.avg_video_mbps}Mbps · ${q.file_mb}MB · ${q.encoder?.preset || ''} CRF ${q.encoder?.crf ?? ''}${q.reused_from ? ` · 영상 ${q.reused_from} 그대로` : ''}` : '기록 없음'),
            h('dt', {}, '썸네일'), h('dd', {}, `추천 ${c.recommended}${c.selected ? ` · 선택 ${c.selected}` : ' · 아직 선택 안 함(눌러서 선택)'}`)),
          (q.warnings || []).length ? h('div', { class: 'callout warn small stack tight' }, h('strong', {}, '화질 확인'), ...q.warnings.map(w => h('div', {}, w))) : null,
          (c.warnings || []).length ? h('div', { class: 'small muted' }, c.warnings.join(' · ')) : null,
          h('details', {}, h('summary', { class: 'small' }, '장면 구성·화질 수치 보기'), sceneTable(c, q)),
          h('a', { class: 'small', href: fileUrl('layouts.jpg'), target: '_blank' }, '장면별 검수 화면(layouts.jpg) 열기'))),
      h('h4', { style: { margin: '4px 0 0' } }, '썸네일 후보 6종'), thumbs, coverPanel(c));
  }

  // ── SF-03 표지(커버): 선택 썸네일 한 장 받기·플랫폼별 안내·미리보기 잘림 확인·첫 프레임 표지(사용자 선택 시에만 새 버전)
  const PART = { logo: '로고', line1: '제목 첫 줄', line2: '제목 둘째 줄', label: '가게 라벨', title: '제목' };
  const EXT = { supported: ['ok', '외부 이미지 가능'], frame_only: ['', '영상 프레임만'], check_needed: ['warn', '확인 필요'] };
  function coverPanel(c) {
    const box = h('div', { class: 'stack' }, h('p', { class: 'small muted', style: { margin: 0 } }, '표지 안내를 불러오는 중…'));
    api.get(`/api/jobs/${jid}/shortform/cover?v=${c.version}`).then(info => put(box, coverBody(c, info))).catch(e => put(box, h('div', { class: 'callout warn small' }, e.message)));
    return h('div', { class: 'stack' }, h('h4', { style: { margin: '8px 0 0' } }, '표지(커버) — 플랫폼별 안내'), box);
  }
  function cropPreview(src, crops, title) {
    const frame = h('div', { style: { position: 'relative', width: '150px', aspectRatio: '9 / 16', flex: 'none' } },
      h('img', { src, alt: title, style: { width: '100%', height: '100%', display: 'block', borderRadius: '6px' } }),
      ...crops.map(r => h('div', { title: r.crop, style: {
        position: 'absolute', left: `${r.box[0] / 10.8}%`, top: `${r.box[1] / 19.2}%`, width: `${(r.box[2] - r.box[0]) / 10.8}%`, height: `${(r.box[3] - r.box[1]) / 19.2}%`,
        border: `2px ${r.cut.length ? 'dashed' : 'solid'} ${r.cut.length ? 'var(--danger, #c0392b)' : 'var(--primary, #2f7d4f)'}`, boxSizing: 'border-box', pointerEvents: 'none' } })));
    return h('div', { class: 'row', style: { alignItems: 'flex-start', gap: '12px' } }, frame,
      h('div', { class: 'stack tight small' }, h('strong', {}, title),
        ...crops.map(r => h('div', {}, `${r.crop}: `, r.cut.length ? h('span', { class: 'chip warn' }, `${r.cut.map(k => PART[k] || k).join('·')} 잘림`) : h('span', { class: 'chip ok' }, '모두 보임')))));
  }
  function coverBody(c, info) {
    const g = info.guide, chk = info.check;
    const sel = info.selected;
    const pick = sel || info.recommended;
    const tc = chk.thumbs[pick];
    const plat = h('table', { class: 'tbl small' }, h('thead', {}, h('tr', {}, ...['플랫폼', '외부 이미지', '올리는 방법', '미리보기'].map(x => h('th', {}, x)))),
      h('tbody', {}, ...PLAT.map(([k]) => {
        const p = g.platforms[k];
        if (!p) return null;
        const [cls, lab] = EXT[p.external_image] || ['', p.external_image];
        return h('tr', {}, h('td', {}, p.label), h('td', { title: p.external_image_label }, h('span', { class: `chip ${cls}` }, lab)), h('td', {}, p.how), h('td', {}, p.preview));
      })));
    const coverBtn = c.cover
      ? h('button', { class: 'btn ghost sm', onclick: () => setCover('') }, `첫 프레임 표지 해제(새 버전)`)
      : h('button', { class: 'btn sm', disabled: !sel, title: sel ? '' : '먼저 썸네일 후보를 하나 고르세요', onclick: () => setCover(sel) }, sel ? `썸네일 ${sel}을 첫 프레임 표지로(새 버전)` : '첫 프레임 표지로(썸네일 먼저 선택)');
    return h('div', { class: 'stack' },
      h('div', { class: 'row' },
        h('button', { class: 'btn sm', disabled: !sel, title: sel ? '' : '먼저 썸네일 후보를 하나 고르세요', onclick: () => download(`/api/jobs/${jid}/shortform/download?what=thumb&v=${c.version}`) },
          sel ? `선택 썸네일 ${sel} 받기(JPG 1장)` : '선택 썸네일 받기(먼저 선택)'),
        coverBtn,
        h('span', { class: 'chip' }, c.cover ? `첫 프레임 표지: 썸네일 ${c.cover}` : '첫 프레임 표지: 없음(영상 첫 장면 그대로)')),
      h('p', { class: 'small muted', style: { margin: 0 } }, `추천 ${info.recommended || '-'}과 선택 ${sel || '없음'}은 따로 기록됩니다. 썸네일을 고르기만 해서는 영상을 다시 만들지 않습니다. ${g.first_frame_cover.note}`),
      plat,
      h('div', { class: 'callout small' }, g.verified ? '' : '플랫폼 안내는 실제 업로드 화면으로 확인하지 않은 일반 안내입니다(확인 필요). 앱은 플랫폼에 아무것도 올리지 않습니다.'),
      h('div', { class: 'row', style: { alignItems: 'flex-start', gap: '24px', flexWrap: 'wrap' } },
        tc ? cropPreview(fileUrl(`thumbnails/${pick}.jpg`), tc.crops, `${sel ? '선택' : '추천'} 썸네일 ${pick} — 가운데 기준 미리보기`) : null,
        (info.cover ? chk.thumbs[info.cover]?.crops : chk.first_frame.crops)?.length
          ? cropPreview(`/api/jobs/${jid}/shortform/frame0?v=${c.version}`, info.cover ? chk.thumbs[info.cover].crops : chk.first_frame.crops,
            info.cover ? `영상 첫 프레임(표지 썸네일 ${info.cover})` : `영상 첫 프레임(${chk.first_frame.scene} 타이틀)`) : null),
      h('p', { class: 'small muted', style: { margin: 0 } }, '실선은 글자가 모두 보이는 비율, 점선은 일부 글자가 잘리는 비율입니다(가운데 기준 추정 — 실제 앱 화면은 다를 수 있음). 썸네일 디자인은 바꾸지 않았습니다.'));
  }
  async function setCover(key) {
    const msg = key
      ? `영상의 첫 1프레임(1/30초)만 썸네일 ${key}로 바꾼 새 버전을 만듭니다. 길이·장면·소리는 그대로이고 현재 버전은 지우지 않습니다. 영상을 다시 인코딩하므로 몇 분 걸립니다.`
      : '첫 프레임 표지를 뺀 새 버전을 만듭니다(현재 버전은 그대로). 영상을 다시 인코딩하므로 몇 분 걸립니다.';
    const ok = await modal(key ? '첫 프레임 표지 만들기' : '첫 프레임 표지 해제', h('p', {}, msg), [{ label: '취소', value: false }, { label: '새 버전 만들기', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { await api.post(`/api/jobs/${jid}/shortform/revise`, { mode: 'direct', kinds: ['cover'], targets: [], changes: [{ target: 'cover', field: 'thumb', new: key }] }); toast('새 버전을 만들고 있습니다.', 'ok'); load(); }
    catch (e) { toast(e.message, 'error'); }
  }

  function sceneTable(c, q) {
    const qm = Object.fromEntries((q.scene_metrics || []).map(m => [m.id, m]));
    return h('table', { class: 'tbl small' }, h('thead', {}, h('tr', {}, ...['장면', '시간', '종류', '자료', '캐릭터·위치', '대사', '효과음', 'PSNR·SSIM'].map(x => h('th', {}, x)))),
      h('tbody', {}, ...c.scenes.map(s => h('tr', {},
        h('td', {}, s.id), h('td', {}, `${sec(s.start_frame)}~${sec(s.end_frame)}`), h('td', {}, s.type), h('td', {}, `${s.media_id} ${s.media_name || ''}`),
        h('td', {}, s.actor ? `${s.actor} · ${s.position}` : '-'), h('td', {}, s.lines.join(' / ') || '-'), h('td', {}, s.sfx || '-'),
        h('td', {}, qm[s.id] ? `${qm[s.id].psnr_db}dB · ${qm[s.id].ssim}` : '-')))));
  }

  // ── 업로드 정보(플랫폼별)
  function captionsPanel() {
    const cap = st.current.captions || {};
    const ps = cap.platforms || {};
    const r = ps[tab];
    const tabs = h('div', { class: 'form-sheet-tabs', role: 'tablist' }, ...PLAT.map(([k, l]) =>
      h('button', { class: `tab ${tab === k ? 'active' : ''}`, role: 'tab', 'aria-selected': tab === k, onclick: () => { tab = k; paint(); } }, l, ps[k]?.edited ? h('span', { class: 'cnt' }, '직접 수정') : null)));
    if (!r) return h('div', { class: 'panel' }, tabs, h('div', { class: 'callout warn small' }, '업로드 정보가 없습니다.'));
    const ed = edits[tab] || (edits[tab] = { body: r.body, title: r.title || '', studio_tags: r.studio_tags || '' });
    const ta = h('textarea', { class: 'field sf-caption', rows: 14, oninput: (e) => { ed.body = e.target.value; } }, ed.body);
    const ti = tab === 'youtube' ? h('input', { class: 'field', value: ed.title, oninput: (e) => { ed.title = e.target.value; } }) : null;
    const tg = tab === 'youtube' ? h('input', { class: 'field', value: ed.studio_tags, oninput: (e) => { ed.studio_tags = e.target.value; } }) : null;
    const blog = cap.blog?.url || '';
    const changed = () => ed.body !== r.body || (tab === 'youtube' && (ed.title !== r.title || ed.studio_tags !== r.studio_tags));
    const req = h('input', { class: 'field grow', placeholder: '업로드 정보만 다시 만들 때 요청(선택) — 예: 도입을 더 담백하게' });
    // v0.8.1(SF-06): 직접 고친 글도 같은 규칙으로 검사 — 다르면 위반 내용을 보여 주고 확인한 경우에만 고친 글 그대로 저장
    async function saveEdit(o, confirmRules = false) {
      try {
        await api.post(`/api/jobs/${jid}/shortform/captions`, { mode: 'edit', overrides: { [tab]: o }, confirm_rules: confirmRules });
        edits = {}; toast('저장을 시작했습니다(영상은 그대로, 업로드 정보만 새 버전).', 'ok'); load();
      } catch (e) {
        const d = e.data?.detail;
        if (e.status === 409 && d?.code === 'caption_rules' && !confirmRules) {
          const v = d.violations?.[tab] || Object.values(d.violations || {}).flat();
          const ok = await modal('기본 규칙과 다른 글입니다', h('div', { class: 'stack small' },
            h('p', { style: { margin: 0 } }, d.message),
            h('ul', { style: { margin: 0, paddingLeft: '18px' } }, ...v.map(x => h('li', {}, x))),
            h('p', { class: 'muted', style: { margin: 0 } }, '‘그대로 저장’을 누르면 고친 글을 바꾸지 않고 저장하고, 확인한 내용을 기록합니다. 업로드 정보 화면에는 계속 경고로 표시됩니다.')),
            [{ label: '돌아가서 고치기', value: false }, { label: '그대로 저장', value: true, kind: 'primary' }]);
          if (ok) await saveEdit(o, true);
          return;
        }
        toast(e.message, 'error', 8000);
      }
    }
    return h('div', { class: 'panel stack' },
      h('div', { class: 'panel-title' }, h('h3', {}, '플랫폼별 업로드 정보'),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/shortform/captions/${tab}?v=${st.current_version}`) }, '이 플랫폼 받기'),
          h('button', { class: 'btn sm', onclick: () => download(`/api/jobs/${jid}/shortform/download?what=captions&v=${st.current_version}`) }, '전체 받기'))),
      tabs,
      h('div', { class: 'row small muted' }, `브랜드 ${r.brand}`, '·', r.link_guide),
      // v0.9.0(SHORT-03): 플랫폼별 해시태그 개수·우선순위
      r.hashtag_max ? h('div', { class: 'small muted' }, `해시태그 ${r.hashtags?.length || 0}/${r.hashtag_max}개(고정 태그 포함)`, r.hashtag_rule ? ` · ${r.hashtag_rule}` : '') : null,
      // v0.9.0(SHORT-04): 인스타·유튜브 ‘상세 후기’ 줄 아래 블로그 게시물 주소 — 작업 게시 정보 주소가 있으면 자동, 직접 넣거나 고칠 수 있음(주소를 만들지 않음)
      tab === 'youtube' || tab === 'instagram' ? (() => {
        const li = h('input', { class: 'field grow', type: 'url', value: blog, placeholder: '블로그 게시물 주소를 붙여 넣으세요 (https://…)', 'aria-label': '블로그 게시물 링크' });
        return h('div', { class: 'stack tight' },
          h('label', { class: 'small muted' }, '블로그 게시물 링크', cap.blog?.source ? ` · ${cap.blog.source}` : ' · 아직 없음'),
          h('div', { class: 'row' }, li, h('button', { class: 'btn sm', onclick: async () => {
            const v = li.value.trim();
            if (v === blog) { toast('주소가 지금과 같습니다.', 'info'); return; }
            try { await api.post(`/api/jobs/${jid}/shortform/captions`, { mode: 'edit', blog_url: v }); edits = {}; toast(v ? '블로그 링크를 넣습니다(영상 그대로, 업로드 정보만 새 버전).' : '직접 넣은 링크를 지웁니다.', 'ok'); load(); }
            catch (e) { toast(e.message, 'error', 8000); }
          } }, '링크 저장')),
          h('div', { class: 'small faint' }, '플랫폼에서 링크가 눌리지 않을 수 있어 프로필 안내 문구도 함께 둡니다. 작업 게시 정보의 주소는 바뀌지 않습니다.'));
      })() : null,
      r.warnings?.length ? h('div', { class: 'callout warn small stack tight' }, ...r.warnings.map(w => h('div', {}, w))) : null,
      cap.check_needed?.length ? h('div', { class: 'callout warn small stack tight' }, h('strong', {}, '게시 전 직접 확인(바뀔 수 있는 정보)'), ...cap.check_needed.map(w => h('div', {}, w))) : null,
      tab === 'youtube' ? h('div', { class: 'stack tight' }, h('label', { class: 'small muted' }, '쇼츠 제목'), h('div', { class: 'row' }, ti, h('button', { class: 'btn sm', onclick: () => copy(ed.title, '제목') }, '제목 복사'))) : null,
      h('div', { class: 'stack tight' }, h('label', { class: 'small muted' }, tab === 'youtube' ? '쇼츠 설명란' : '소개글'), ta),
      tab === 'youtube' ? h('div', { class: 'stack tight' }, h('label', { class: 'small muted' }, '유튜브 스튜디오 태그(쉼표로 구분)'), h('div', { class: 'row' }, tg, h('button', { class: 'btn sm', onclick: () => copy(ed.studio_tags, '태그') }, '태그 복사'))) : null,
      tab === 'naver_clip' ? h('dl', { class: 'kv' },
        h('dt', {}, '장소 태그'), h('dd', {}, r.guide.place_tag), h('dt', {}, '콘텐츠 카테고리'), h('dd', {}, r.guide.category),
        h('dt', {}, '블로그 게시글'), h('dd', {}, r.guide.blog_url || h('span', { class: 'muted' }, r.guide.blog_url_note))) : null,
      h('div', { class: 'row' },
        h('button', { class: 'btn primary sm', onclick: () => copy(ed.body, tab === 'youtube' ? '설명란' : '소개글') }, tab === 'youtube' ? '설명란 복사' : '소개글 복사'),
        blog ? h('button', { class: 'btn sm', onclick: () => copy(blog, '블로그 링크') }, '블로그 링크 복사') : null,
        h('button', { class: 'btn sm', onclick: async () => {
          if (!changed()) { toast('바뀐 내용이 없습니다.', 'info'); return; }
          const o = { body: ed.body };
          if (tab === 'youtube') Object.assign(o, { title: ed.title, studio_tags: ed.studio_tags });
          await saveEdit(o);
        } }, '수정 저장'),
        r.edited ? h('button', { class: 'btn ghost sm', onclick: async () => {
          try { await api.post(`/api/jobs/${jid}/shortform/captions`, { mode: 'edit', reset: [tab] }); edits = {}; load(); } catch (e) { toast(e.message, 'error'); }
        } }, '자동 작성본으로 되돌리기') : null,
        st.current.blog_link_changed ? h('button', { class: 'btn sm', onclick: async () => {
          try { await api.post(`/api/jobs/${jid}/shortform/captions`, { mode: 'link' }); toast('블로그 링크를 반영합니다(영상 그대로).', 'ok'); load(); } catch (e) { toast(e.message, 'error', 8000); }
        } }, '블로그 링크 반영') : null),
      h('div', { class: 'row' }, req, h('button', { class: 'btn sm', onclick: async () => {
        const editedNames = PLAT.filter(([k]) => ps[k]?.edited).map(([, l]) => l);
        const repl = h('input', { type: 'checkbox' });
        let pk;
        try { pk = await aiPicker('sf_captions'); } catch (e) { toast(e.message, 'error'); return; }
        const ok = await modal('업로드 정보만 다시 만들까요?', h('div', { class: 'stack small' },
          h('p', { style: { margin: 0 } }, 'Codex로 세 플랫폼 업로드 정보만 다시 씁니다. 영상·썸네일은 그대로이고 새 버전으로 저장됩니다.'),
          editedNames.length ? h('label', { class: 'row' }, repl, h('span', {}, `직접 고친 글(${editedNames.join(', ')})도 새로 쓴 글로 바꾸기 — 고르지 않으면 직접 고친 글은 그대로 둡니다(이전 버전에는 항상 남음).`)) : null,
          pk.el,
          h('p', { class: 'muted', style: { margin: 0 } }, 'ChatGPT 구독 사용량을 씁니다. 추가 결제 없음.')),
          [{ label: '취소', value: false }, { label: '다시 만들기', value: true, kind: 'primary' }]);
        if (!ok || !pickerOk(pk)) return;
        try { await api.post(`/api/jobs/${jid}/shortform/captions`, { mode: 'ai', request: req.value, replace_edited: repl.checked, ...pk.value() }); edits = {}; load(); } catch (e) { toast(e.message, 'error', 8000); }
      } }, '업로드 정보만 다시 만들기')));
  }

  // ── 부분 수정
  function revisePanel() {
    const c = st.current;
    const picked = new Set();
    const targets = new Set();
    const kindBtns = h('div', { class: 'row' }, ...REVISE_KINDS.map(k => {
      const b = h('button', { class: 'tab', onclick: () => { picked.has(k) ? picked.delete(k) : picked.add(k); b.classList.toggle('active', picked.has(k)); } }, meta.kinds[k] || k);
      return b;
    }));
    const sceneBtns = h('div', { class: 'row' }, ...c.scenes.map(s => {
      const b = h('button', { class: 'tab', title: `${sec(s.start_frame)}~${sec(s.end_frame)} · ${s.type}`, onclick: () => { targets.has(s.id) ? targets.delete(s.id) : targets.add(s.id); b.classList.toggle('active', targets.has(s.id)); } }, `${s.id} ${sec(s.start_frame)}`);
      return b;
    }), ...c.thumbnails.map(t => {
      const id = `thumb:${t.key}`;
      const b = h('button', { class: 'tab', onclick: () => { targets.has(id) ? targets.delete(id) : targets.add(id); b.classList.toggle('active', targets.has(id)); } }, `썸네일 ${t.key}`);
      return b;
    }));
    const time = h('input', { class: 'field', type: 'number', min: 0, step: 0.1, placeholder: '초', style: { width: '90px' } });
    const reqT = h('textarea', { class: 'field', rows: 3, placeholder: '무엇을 어떻게 바꿀지 적어 주세요. 예: 3초 지점 대사를 더 짧게 / 엔딩 캐릭터를 손 흔드는 동작으로' });
    return h('div', { class: 'panel stack' },
      h('div', { class: 'panel-title' }, h('h3', {}, '부분 수정'), h('span', { class: 'small muted' }, '고른 유형·대상만 바뀌고, 나머지는 그대로 새 버전으로 만듭니다.')),
      h('div', { class: 'small muted' }, '수정 유형'), kindBtns,
      h('div', { class: 'small muted' }, '대상(고르지 않으면 유형의 모든 대상) · 또는 시간 지정'), sceneBtns,
      h('div', { class: 'row' }, h('span', { class: 'small muted' }, '시간'), time, h('span', { class: 'small muted' }, '초 지점 장면')),
      reqT,
      h('div', { class: 'row' },
        h('button', { class: 'btn primary sm', onclick: async () => {
          if (!picked.size) { toast('수정 유형을 하나 이상 고르세요.', 'warn'); return; }
          let pk;
          try { pk = await aiPicker('sf_revise', `&kinds=${encodeURIComponent([...picked].join(','))}&targets=${encodeURIComponent([...targets].join(','))}`); } catch (e) { toast(e.message, 'error'); return; }
          const ok = await modal('AI로 부분 수정할까요?', h('div', { class: 'stack small' },
            h('p', { style: { margin: 0 } }, `유형: ${[...picked].map(k => meta.kinds[k]).join(', ')} · 대상: ${[...targets].join(', ') || (time.value ? `${time.value}초 지점` : '유형의 모든 대상')}`),
            pk.el,
            h('p', { class: 'muted', style: { margin: 0 } }, 'Codex(구독 사용량)를 씁니다. 요청 밖 변경은 앱이 막고, 검수를 통과해야 새 버전으로 등록됩니다.')),
            [{ label: '취소', value: false }, { label: '수정 실행', value: true, kind: 'primary' }]);
          if (!ok || !pickerOk(pk)) return;
          try { await api.post(`/api/jobs/${jid}/shortform/revise`, { mode: 'ai', kinds: [...picked], targets: [...targets], time_sec: time.value === '' ? null : Number(time.value), request: reqT.value, ...pk.value() }); load(); }
          catch (e) { toast(e.message, 'error', 9000); }
        } }, 'AI로 수정'),
        h('button', { class: 'btn sm', onclick: () => directEdit([...targets][0]) }, '직접 수정(Codex 없이)')));
  }

  async function directEdit(first) {  // first: 위에서 고른 첫 대상(장면·썸네일)으로 바로 열기
    const c = st.current;
    const sel = h('select', { class: 'field' }, h('option', { value: 'hook' }, '도입 문구'), ...c.scenes.map(s => h('option', { value: s.id }, `${s.id} · ${s.type} · ${sec(s.start_frame)}`)),
      ...c.thumbnails.map(t => h('option', { value: `thumb:${t.key}` }, `썸네일 ${t.key}`)));
    const form = h('div', { class: 'stack tight' });
    let collect = () => null;
    function paintForm() {
      const v = sel.value;
      if (v === 'hook') {
        const t = h('input', { class: 'field', value: c.hook.title, maxlength: 14 });
        const q = h('input', { class: 'field', value: c.hook.question, maxlength: 18 });
        put(form, h('label', { class: 'small muted' }, '큰 제목(14자)'), t, h('label', { class: 'small muted' }, '질문 라벨(18자)'), q);
        collect = () => ({ kinds: ['intro'], targets: [], changes: [['title', t.value], ['question', q.value]].filter(([f, x]) => x !== c.hook[f]).map(([f, x]) => ({ target: 'hook', field: f, new: x })) });
        return;
      }
      if (v.startsWith('thumb:')) {
        const t = c.thumbnails.find(x => `thumb:${x.key}` === v);
        const l1 = h('input', { class: 'field', value: t.line1 });
        const l2 = h('input', { class: 'field', value: t.line2 });
        put(form, h('label', { class: 'small muted' }, '제목 첫 줄'), l1, h('label', { class: 'small muted' }, '둘째 줄'), l2, h('p', { class: 'small muted', style: { margin: 0 } }, '썸네일만 바꾸면 영상은 다시 만들지 않습니다.'));
        collect = () => ({ kinds: ['thumbnail'], targets: [v], changes: [['line1', l1.value], ['line2', l2.value]].filter(([f, x]) => x !== t[f]).map(([f, x]) => ({ target: v, field: f, new: x })) });
        return;
      }
      const s = c.scenes.find(x => x.id === v);
      const lines = h('textarea', { class: 'field', rows: 2, disabled: !s.actor }, s.lines.join('\n'));
      const pos = h('select', { class: 'field', disabled: !s.actor }, ...Object.entries(meta.positions).map(([k, p]) => h('option', { value: k, selected: k === s.position }, `${k}${p.approved ? '' : ' (승인 영상에 없던 위치)'}`)));
      const lr = s.length_range;
      const frames = h('input', { class: 'field', type: 'number', min: lr.min, max: lr.max, step: 1, value: s.frames });
      const sfx = h('select', { class: 'field' }, h('option', { value: '' }, '없음'), ...meta.sfx.map(x => h('option', { value: x, selected: x === s.sfx }, x)));
      const amb = h('input', { type: 'checkbox', checked: !!s.ambient?.use, disabled: c.media[s.media_id]?.kind !== 'video' });
      put(form,
        h('label', { class: 'small muted' }, `대사(두 줄까지)${s.actor ? '' : ' — 캐릭터 없는 장면'}`), lines,
        h('label', { class: 'small muted' }, '캐릭터 위치'), pos,
        h('label', { class: 'small muted' }, `장면 길이(프레임, ${lr.min}~${lr.max} · 30프레임=1초)`), frames,
        h('label', { class: 'small muted' }, '효과음'), sfx,
        h('label', { class: 'check small' }, amb, '이 장면 원본 소리 쓰기(사람 목소리가 없는 것을 확인한 영상만)'));
      collect = () => {
        const ch = [];
        const kinds = new Set();
        const nl = lines.value.split('\n').map(x => x.trim()).filter(Boolean);
        if (s.actor && nl.join('\n') !== s.lines.join('\n')) { ch.push({ target: v, field: 'lines', new: nl }); kinds.add('lines'); }
        if (s.actor && pos.value !== s.position) { ch.push({ target: v, field: 'position', new: pos.value }); kinds.add('position'); }
        if (Number(frames.value) !== s.frames) { ch.push({ target: v, field: 'frames', new: Number(frames.value) }); kinds.add('length'); }
        if ((sfx.value || null) !== (s.sfx || null)) { ch.push({ target: v, field: 'sfx', new: sfx.value ? { id: sfx.value, offset_sec: 0.18 } : null }); kinds.add('sfx'); }
        if (amb.checked !== !!s.ambient?.use) { ch.push({ target: v, field: 'ambient', new: amb.checked ? { use: true, gain: 0.3, reason: '사용자가 사람 목소리 없음 확인' } : { use: false, gain: 0, reason: '사용자가 음소거' } }); kinds.add('ambient'); }
        return { kinds: [...kinds], targets: [v], changes: ch };
      };
    }
    if (first && [...sel.options].some(o => o.value === first)) sel.value = first;
    sel.onchange = paintForm;
    paintForm();
    const ok = await modal('직접 수정', h('div', { class: 'stack' }, sel, form,
      h('p', { class: 'small muted', style: { margin: 0 } }, 'Codex를 쓰지 않습니다. 바꾼 항목만 새 버전에 반영하고, 제작 기준(길이·대사 길이·위치 등) 검사를 통과해야 등록됩니다.')),
      [{ label: '취소', value: false }, { label: '새 버전 만들기', value: true, kind: 'primary' }]);
    if (!ok) return;
    const b = collect();
    if (!b.changes.length) { toast('바뀐 내용이 없습니다.', 'info'); return; }
    try { await api.post(`/api/jobs/${jid}/shortform/revise`, { mode: 'direct', ...b }); load(); }
    catch (e) { toast(e.data?.detail?.problems ? `${e.data.detail.message} ${e.data.detail.problems.join(' / ')}` : e.message, 'error', 10000); }
  }

  // ── 플랫폼 게시 확인(직접 게시 후 표시)
  function platformPanel() {
    const pl = st.platforms || {};
    return h('div', { class: 'panel stack' },
      h('div', { class: 'panel-title' }, h('h3', {}, '플랫폼 게시 확인'), h('span', { class: 'small muted' }, '직접 올린 뒤 표시합니다(자동 게시 없음).')),
      ...PLAT.map(([k, l]) => {
        const p = pl[k] || {};
        const cb = h('input', { type: 'checkbox', checked: !!p.posted });
        const url = h('input', { class: 'field grow', placeholder: '게시 주소(선택, https://)', value: p.url || '' });
        const save = async () => { try { await api.post(`/api/jobs/${jid}/shortform/platform`, { platform: k, posted: cb.checked, url: url.value }); toast(`${l} 게시 확인을 저장했습니다.`, 'ok'); load(); } catch (e) { toast(e.message, 'error'); } };
        cb.onchange = save;
        return h('div', { class: 'row' }, h('label', { class: 'check', style: { minWidth: '150px' } }, cb, l), url,
          h('button', { class: 'btn sm', onclick: save }, '저장'), p.posted && p.at ? h('span', { class: 'small muted' }, `${fmtDate(p.at)}${p.version ? ` · v${String(p.version).padStart(3, '0')}` : ''}`) : null);
      }));
  }

  // ── 버전 기록
  function versionsPanel() {
    const list = h('div', { class: 'stack tight' });
    for (const v of st.versions) {
      const diffBox = h('div', { class: 'small hidden' });
      list.append(h('div', { class: 'sf-ver' },
        h('div', { class: 'row' },
          h('strong', {}, `v${String(v.version).padStart(3, '0')}`), h('span', { class: 'chip' }, KIND_LABEL[v.kind] || v.kind),
          v.version === st.current_version ? h('span', { class: 'chip ok' }, '현재') : null,
          v.pass === false ? h('span', { class: 'chip err' }, '검수 실패') : null,
          h('span', { class: 'small muted grow' }, `${fmtDate(v.created_at)}${v.parent ? ` · v${String(v.parent).padStart(3, '0')}에서` : ''}${v.request?.mode ? ` · ${({ direct: '직접', ai: 'AI', captions_ai: 'AI', captions_edit: '직접' })[v.request.mode] || ''}` : ''}`),
          v.parent ? h('button', { class: 'btn ghost sm', onclick: async () => {
            if (!diffBox.classList.contains('hidden')) { diffBox.classList.add('hidden'); return; }
            const d = await api.get(`/api/jobs/${jid}/shortform/compare?v=${v.version}`);
            put(diffBox, ...(d.diff.length ? d.diff.map(x => h('div', {}, `${x.target}.${x.field}: ${JSON.stringify(x.old)} → ${JSON.stringify(x.new)}`)) : [h('div', { class: 'muted' }, '타임라인 변경 없음(업로드 정보·링크만)')]));
            diffBox.classList.remove('hidden');
          } }, '바뀐 점') : null,
          v.version !== st.current_version ? h('button', { class: 'btn ghost sm', onclick: async () => {
            try { await api.post(`/api/jobs/${jid}/shortform/current`, { version: v.version }); toast(`v${String(v.version).padStart(3, '0')}을(를) 현재 결과로 바꿨습니다(파일은 그대로).`, 'ok'); load(); } catch (e) { toast(e.message, 'error'); }
          } }, '현재로 사용') : null),
        diffBox));
    }
    return h('div', { class: 'panel stack' }, h('div', { class: 'panel-title' }, h('h3', {}, '버전 기록'), h('span', { class: 'small muted' }, '모든 버전 폴더는 남아 있습니다.')), list);
  }

  await load();
  return () => { stopped = true; clearTimeout(timer); };
}
