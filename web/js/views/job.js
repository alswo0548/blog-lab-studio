import { api, jobCategory } from '../api.js';
import { h, clear, toast, confirmDialog, modal, put } from '../ui.js';
import { renderForm } from './job_form.js';
import { renderMedia } from './job_media.js';
import { renderGenerate } from './job_generate.js';
import { renderResult } from './job_result.js';
import { renderFinish } from './job_finish.js';
import { renderShortform } from './job_shortform.js';
import { renderTravelShorts } from './travel_shorts.js';
import { MODES } from './job_generate.js';
import { catIcon } from '../art.js';
import { openPublishDialog } from './publish_dialog.js';

const STEPS = [
  ['form', '질문지'],
  ['media', '사진·영상'],
  ['generate', '제작 자료'],
  ['result', '결과·검수'],
  ['finish', '저장·정리'],
];

export async function renderJob(view, jobId, step) {
  let job = await api.get(`/api/jobs/${jobId}`);
  const cat = await jobCategory(jobId);
  if (!step) step = job.drafts.length ? 'result' : (job.media.length ? 'generate' : 'form');

  // v0.8.0: 맛집 작업에만 ‘아래툰 숏폼’ 탭(블로그 단계와 별개)
  // v1.0.0: 국내·해외여행 작업에는 ‘여행 쇼츠’ 탭(일차별 쇼츠 — 블로그 단계와 별개)
  const TRAVEL = ['domestic_travel', 'overseas_travel'].includes(cat.id);
  const steps = cat.id === 'restaurant' ? [...STEPS, ['shortform', '아래툰 숏폼']] : TRAVEL ? [...STEPS, ['travel', '여행 쇼츠']] : STEPS;
  const body = h('div');
  let stepCleanup = null;
  const ctx = {
    get job() { return job; },
    cat,
    async reload() { job = await api.get(`/api/jobs/${jobId}`); paintSteps(); return job; },
    go(s) { location.hash = `#/job/${jobId}/${s}`; },
  };

  const title = h('input', { class: 'job-title', value: job.title, 'aria-label': '작업 제목',
    onchange: async (e) => { try { await api.patch(`/api/jobs/${jobId}`, { title: e.target.value }); toast('제목을 저장했습니다.', 'ok'); } catch (er) { toast(er.message, 'error'); } } });
  // v0.7.0(BL-01): 게시 완료는 확인 창에서(경고만 보여 주고 사용자가 결정) — 게시 뒤에도 게시일·주소 수정·되돌리기
  const pub = h('button', { class: 'btn sm', title: '게시 상태(네이버에 직접 게시한 뒤 표시)', onclick: async () => {
    const r = await openPublishDialog(jobId);
    if (r) { job.publish_status = r.publish_status; job.published_at = r.published_at; job.post_url = r.post_url; paintPub(); }
  } });
  function paintPub() {
    const done = job.publish_status === '게시완료';
    pub.className = 'btn sm ' + (done ? 'pub-done' : '');
    pub.textContent = done ? `게시 완료${job.published_at ? ' · ' + job.published_at.slice(0, 10) : ''}` : '게시 완료로 표시';
  }
  paintPub();
  const statusChip = h('button', { class: 'chip chip-btn', title: '작업 상태 직접 바꾸기', onclick: async () => {
    const opts = [['draft', '작성 중'], ['generated', '결과 있음'], ['done', '완료']];
    let pick = job.status;
    const ok = await modal('작업 상태', h('div', { class: 'stack small' },
      h('p', { style: { margin: 0 } }, '작업 상태를 직접 정합니다. 원고·사진·결과 파일은 바뀌지 않습니다.'),
      opts.map(([v, l]) => h('label', { class: 'check' }, h('input', { type: 'radio', name: 'job-st', checked: job.status === v, onchange: () => { pick = v; } }), l))),
      [{ label: '취소', value: false }, { label: '저장', value: true, kind: 'primary' }]);
    if (!ok || pick === job.status) return;
    try { const r = await api.patch(`/api/jobs/${jobId}`, { status: pick }); job.status = r.status; job.status_label = r.status_label; paintSteps(); toast('작업 상태를 바꿨습니다.', 'ok'); }
    catch (er) { toast(er.message, 'error'); }
  } });
  const modeChip = h('span', { class: 'chip', title: '제작 방식' });
  const cleanChip = h('span', { class: 'chip hidden', title: '임시 사진·자료를 정리한 작업' }, '임시 자료 정리됨');
  const stepsBar = h('div', { class: 'steps', role: 'tablist' });
  const reuseBox = h('div');

  function paintSteps() {
    statusChip.textContent = job.status_label;
    statusChip.className = 'chip ' + ({ done: 'ok', generated: 'teal', packaged: 'warn' }[job.status] || '');
    modeChip.textContent = MODES[job.mode]?.label || '';
    cleanChip.classList.toggle('hidden', !job.cleaned_at);
    const done = {
      form: Object.keys(job.answers || {}).length > 0,
      media: job.media.length > 0,
      generate: job.drafts.length > 0,
      result: job.drafts.length > 0 && Object.keys(job.thumbnails || {}).length > 0,
      finish: job.status === 'done',
      shortform: false,
      travel: false,
    };
    put(stepsBar, ...steps.map(([k, label], i) =>
      h('button', { class: `step ${k === step ? 'active' : ''} ${done[k] ? 'done' : ''}`, role: 'tab', 'aria-selected': k === step,
        onclick: () => ctx.go(k) }, h('span', { class: 'n' }, done[k] && k !== step ? '✓' : i + 1), label)));
  }

  view.append(
    h('div', { class: 'job-top' }, h('div', { class: 'job-head' },
      h('span', { class: 'job-ic', title: cat.name }, catIcon(cat.id)),
      h('div', { class: 'grow' }, title, h('div', { class: 'row small muted', style: { marginTop: '2px' } },
        h('span', {}, `${cat.name} · 작업 #${job.id}`), statusChip, modeChip, cleanChip,
        job.is_test ? h('span', { class: 'chip test' }, '테스트 작업') : null)),
      pub,
      h('button', { class: 'btn ghost sm', onclick: async () => {
        const workDone = h('input', { type: 'checkbox' });
        const ok = await modal('작업 삭제', h('div', { class: 'stack small' },
          h('p', { style: { margin: 0 } }, `‘${job.title}’ 작업을 삭제할까요? 질문지 답변·원고 버전 기록과 임시 사진·제작 자료가 삭제되며 되돌릴 수 없습니다.`),
          h('p', { class: 'muted', style: { margin: 0 } }, '삭제하지 않는 것: PC의 원래 사진 파일, 최종 결과 폴더(저장한 원고·썸네일), references 원본.'),
          h('label', { class: 'check' }, workDone, 'ChatGPT Work 등 외부에서 이 작업의 제작이 모두 끝났음을 확인했습니다(앱은 외부 실행 상태를 알 수 없습니다)')),
          [{ label: '취소', value: false }, { label: '삭제', value: true, kind: 'danger' }]);
        if (!ok) return;
        if (!workDone.checked) { toast('외부 작업이 끝났는지 확인한 뒤 체크해 주세요.', 'warn', 6000); return; }
        const r = await api.del(`/api/jobs/${jobId}?confirm=true&work_done=true`);
        toast('작업을 삭제했습니다.' + (r.results_kept ? ` 결과 폴더는 남겨 두었습니다: ${r.results_kept}` : ''), 'ok', 7000);
        location.hash = '#/archive';
      } }, '삭제')),
    stepsBar), reuseBox, body);
  paintSteps();
  // v0.9.0 재사용 작업: 원본 글(읽기 전용) 연결 상태 — 원본이 지워지거나 게시 취소되면 ‘누락’만 표시(재연결·삭제 없음)
  if (cat.id === 'reuse') api.get(`/api/jobs/${jobId}/reuse`).then(r => {
    const bad = r.sources.filter(s => s.state !== 'ok');
    reuseBox.replaceChildren(h('div', { class: `callout small ${bad.length || r.snapshot_error ? 'warn' : ''}`, style: { margin: '0 0 12px' } },
      h('div', {}, `재사용 · ${r.reuse.label}${r.reuse.period ? ' · ' + r.reuse.period : ''} · 목표 ${r.reuse.target_count}개 — 원본 ${r.sources.length}개(읽기 전용 스냅샷, 원본은 바뀌지 않음)`),
      ...r.sources.map(s => h('div', {}, `· #${s.job_id} ${s.title || '(원본 작업 없음)'}`,
        s.state === 'ok' ? '' : h('strong', {}, s.state === 'missing' ? ' — 연결 누락(원본이 지워짐)' : ' — 원본이 게시 완료 상태가 아님'))),
      r.snapshot_error ? h('div', {}, r.snapshot_error) : null));
  }).catch(() => {});

  const renderers = { form: renderForm, media: renderMedia, generate: renderGenerate, result: renderResult, finish: renderFinish,
    ...(cat.id === 'restaurant' ? { shortform: renderShortform } : {}),
    ...(TRAVEL ? { travel: renderTravelShorts } : {}) };
  stepCleanup = await (renderers[step] || renderForm)(body, ctx);
  return stepCleanup;
}
