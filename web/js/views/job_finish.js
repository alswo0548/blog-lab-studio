import { api, download } from '../api.js';
import { h, add, clear, toast, fmtDate, fmtSize, modal, put } from '../ui.js';
import { REVIEW_STATE, completeJob, openCleanup } from './job_extras.js';

const SRC = { template: '앱 템플릿(이전 버전)', work: 'ChatGPT Work', codex: 'Codex' };

export async function renderFinish(root, ctx) {
  let job = ctx.job;
  const statusBox = h('div');
  const saveBox = h('div', { class: 'panel stack' });
  const cleanBox = h('div', { class: 'panel stack' });

  async function paintStatus() {
    let st;
    try { st = await api.get(`/api/jobs/${job.id}/review-status`); } catch (e) { put(statusBox, h('div', { class: 'callout warn' }, e.message)); return; }
    const comp = st.completion;
    put(statusBox, h('div', { class: 'panel stack' },
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h2', {}, '편별 상태'),
        h('span', { class: `chip ${({ auto_pass: 'ok', user_approved: 'teal', needs_review: 'warn', blocked: 'err' })[st.state]}` }, REVIEW_STATE[st.state]?.[1] || st.state)),
      st.global_blocks.map(b => h('div', { class: 'callout err small' }, h('strong', {}, '완료 차단: '), b)),
      st.parts.length ? h('div', { class: 'list' }, st.parts.map(p => {
        const t = job.thumbnails?.[p.part];
        const errs = p.review.items.filter(i => i.level === 'error').length;
        return h('div', { class: 'row between', style: { padding: '10px 0', borderBottom: '1px solid var(--line-soft)' } },
          h('div', { class: 'row' }, t?.exists ? h('img', { class: 'mini-thumb', src: `/api/thumbnails/${t.id}/file`, alt: '' }) : h('div', { class: 'mini-thumb empty' }),
            h('div', {}, h('strong', {}, `${p.part}편`), h('div', { class: 'small muted' }, `원고 v${p.version}` + (t ? ` · 썸네일: ${SRC[t.source] || t.source}` : '')),
              p.blocks.length ? h('div', { class: 'small', style: { color: 'var(--err)' } }, p.blocks.join(' / ')) : null)),
          h('div', { class: 'row' },
            h('span', { class: `chip ${({ auto_pass: 'ok', user_approved: 'teal', needs_review: 'warn', blocked: 'err' })[p.state]}` }, REVIEW_STATE[p.state][1]),
            errs ? h('span', { class: 'chip' }, `형식 항목 ${errs}${p.state === 'user_approved' ? ' · 승인됨' : ''}`) : null,
            h('span', { class: `chip ${t?.exists ? 'ok' : 'warn'}` }, t?.exists ? '썸네일 있음' : '썸네일 없음')));
      })) : h('p', { class: 'muted' }, '저장된 원고가 없습니다.'),
      comp ? h('div', { class: `callout small ${comp.changed_after ? 'warn' : 'ok'}` },
        `${fmtDate(comp.at)} 완료 처리 · ${comp.by === 'user' ? '직접 승인 포함' : '자동 검수 통과'}` + (comp.changed_after ? ' — 완료 후 원고가 바뀌었습니다. 다시 확인하세요.' : '')) : null,
      h('p', { class: 'small faint', style: { margin: 0 } }, '자동 검수 통과는 형식 점검일 뿐입니다. 미리보기로 문체·사진·줄바꿈을 직접 확인한 뒤 저장하세요.'),
      h('div', { class: 'row' },
        h('button', { class: 'btn primary', onclick: async () => {
          try { if (await completeJob(job)) { job = await ctx.reload(); paintAll(); } } catch (e) { toast(e.message, 'error', 8000); }
        } }, job.status === 'done' ? '완료됨 · 다시 확인' : '완료 처리'),
        h('button', { class: 'btn ghost', onclick: () => ctx.go('result') }, '검수·승인 화면'),
        h('span', { class: 'small muted' }, '필수 항목(원고·편 수·썸네일·참조 파일)이 모두 있고, 형식 오류는 고치거나 직접 승인해야 완료됩니다.'))));
  }

  function paintSave() {
    const drafts = job.drafts.filter(d => d.version);
    const photos = h('input', { type: 'checkbox' });
    put(saveBox,
      h('h2', { style: { margin: 0 } }, '결과 저장'),
      h('p', { class: 'small muted', style: { margin: 0 } }, '원고·편집 메모·썸네일·사진 삽입 순서·검수 결과·가져온 이미지·GIF를 편별로 저장합니다. 같은 이름이 있으면 새 이름으로 저장해 기존 결과를 덮어쓰지 않습니다.'),
      h('label', { class: 'check small' }, photos, '원고에 쓴 원본 사진도 함께 저장'),
      h('div', { class: 'row' },
        h('button', { class: 'btn primary', disabled: !drafts.length, onclick: async () => {
          try {
            const r = await api.post(`/api/jobs/${job.id}/save-files`, { photos: photos.checked });
            toast(r.unchanged ? '지난 저장 이후 바뀐 내용이 없어 새로 저장하지 않았습니다.' : `결과 폴더에 ${r.files.length}개 파일을 저장했습니다.`, 'ok', 6000);
            job = await ctx.reload(); paintSave(); paintClean();
          } catch (e) { toast(e.message, 'error', 8000); }
        } }, '결과 폴더에 파일로 저장'),
        h('button', { class: 'btn', disabled: !drafts.length, onclick: async () => {
          download(`/api/jobs/${job.id}/export?part=all&photos=${photos.checked ? 1 : 0}`);
          // 내려받기 완료는 서버가 알 수 없으므로 사용자가 확인한 경우에만 ‘저장 완료’로 기록
          await new Promise(r => setTimeout(r, 1200));
          const ok = await modal('ZIP 저장 확인', h('p', {}, 'ZIP 파일이 내려받기 폴더에 저장된 것을 확인했나요? 확인하면 현재 최신 버전을 저장 완료로 기록합니다.'),
            [{ label: '아직', value: false }, { label: '저장을 확인했습니다', value: true, kind: 'primary' }]);
          if (ok) { await api.post(`/api/jobs/${job.id}/mark-saved?confirm=true`); toast('저장 완료로 기록했습니다.', 'ok'); }
          job = await ctx.reload(); paintSave(); paintClean();
        } }, '전체 ZIP 저장'),
        ...drafts.length > 1 ? drafts.map(d => h('button', { class: 'btn ghost sm', onclick: () => download(`/api/jobs/${job.id}/export?part=${d.part}&photos=${photos.checked ? 1 : 0}`) }, `${d.part}편 ZIP`)) : []),
      job.results_error ? h('div', { class: 'callout warn small' }, `결과 폴더 설정이 잘못되어 저장할 수 없습니다: ${job.results_error} 설정에서 결과 저장 위치를 고치세요.`) : null,
      h('dl', { class: 'kv' }, h('dt', {}, '결과 폴더'), h('dd', { style: { wordBreak: 'break-all' } }, job.results_dir || '(설정 오류)', ' ',
        job.results_dir ? h('button', { class: 'btn ghost sm', onclick: () => api.post(`/api/jobs/${job.id}/open-folder`, { which: 'results' }) }, '열기') : null),
        h('dt', {}, '마지막 저장'), h('dd', {}, job.exported_at ? fmtDate(job.exported_at) : '아직 없음', ' ',
          job.saved_state?.saved ? h('span', { class: 'chip ok' }, '최신 버전 저장됨')
            : job.saved_state?.changed ? h('span', { class: 'chip warn' }, '저장 후 바뀜 · 최신 버전 미저장') : null)),
      h('p', { class: 'small muted', style: { margin: 0 } }, '파일 저장은 같은 디스크면 하드 링크로 만들어 썸네일·이미지·사진을 두 번 차지하지 않습니다. ZIP은 내려받기 폴더에만 저장되고 결과 폴더에 사본을 남기지 않습니다.'),
      h('p', { class: 'small muted', style: { margin: 0 } }, '네이버 블로그 게시는 직접 진행합니다. 게시 후 위쪽 ‘게시 완료로 표시’를 누르세요(경고가 있어도 확인 후 완료할 수 있습니다).'));
  }

  async function paintClean() {
    let plan;
    try { plan = await api.get(`/api/jobs/${job.id}/cleanup`); } catch (e) { put(cleanBox, h('p', {}, e.message)); return; }
    clear(cleanBox);
    add(cleanBox, h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, '작업 종료 · 임시 자료 정리'),
      h('span', { class: `chip ${plan.total ? 'warn' : 'ok'}` }, plan.total ? `임시 자료 ${fmtSize(plan.total)}` : '정리할 임시 자료 없음')));
    if (plan.cleaned_at && !plan.total) add(cleanBox, h('p', { class: 'small muted', style: { margin: 0 } }, `${fmtDate(plan.cleaned_at)}에 정리했습니다.`));
    if (plan.items.length) {
      add(cleanBox, h('table', { class: 'tbl small' },
        h('thead', {}, h('tr', {}, h('th', {}, '삭제 대상'), h('th', {}, '파일'), h('th', {}, '용량'))),
        h('tbody', {}, plan.items.map(i => h('tr', {}, h('td', {}, i.label), h('td', {}, i.files ? `${i.files}개` : '-'), h('td', {}, fmtSize(i.bytes)))))));
    }
    add(cleanBox, h('div', { class: 'callout small' },
      h('strong', {}, '지우지 않는 것'),
      h('ul', { style: { margin: '4px 0 0', paddingLeft: '18px' } },
        h('li', {}, `PC에서 선택한 원본 사진·영상 ${plan.kept.pc_originals}개 (원래 폴더에 그대로)`),
        h('li', {}, `최종 결과 폴더 ${plan.kept.results_files}개 · ${fmtSize(plan.kept.results_bytes)}`),
        h('li', {}, plan.kept.db)),
      h('div', { class: 'muted', style: { marginTop: '6px' } }, 'ChatGPT·Claude 쪽(대화 기록, ChatGPT 라이브러리 등)에 올라간 파일은 이 앱이 지울 수 없습니다. 필요하면 해당 서비스에서 직접 확인·삭제하세요.')));
    for (const w of plan.blockers || []) add(cleanBox, h('div', { class: 'callout warn small' }, h('strong', {}, '정리할 수 없음: '), w));
    for (const w of plan.warnings) add(cleanBox, h('div', { class: 'callout warn small' }, w));
    if (plan.total && !(plan.blockers || []).length) {
      add(cleanBox, h('div', { class: 'small muted' }, `정리하면 실제로 비는 공간 약 ${fmtSize(plan.freeable ?? plan.total)}` + (plan.total - (plan.freeable ?? plan.total) > 0 ? ` (하드 링크 ${fmtSize(plan.total - plan.freeable)}는 원본·결과와 공유해 공간이 늘지 않음)` : '')),
        h('button', { class: `btn ${plan.warnings.length ? 'danger' : 'primary'}`, style: { alignSelf: 'flex-start' }, onclick: () => openCleanup(job.id, async () => { job = await ctx.reload(); paintAll(); }) }, '정리할 항목 고르기'));
    }
  }

  function paintAll() { paintStatus(); paintSave(); paintClean(); }

  root.append(h('div', { class: 'split' },
    h('div', { class: 'stack' }, statusBox, saveBox),
    h('div', { class: 'stack' }, cleanBox,
      h('div', { class: 'row' }, h('button', { class: 'btn', onclick: () => ctx.go('result') }, '이전: 결과·검수')))));
  paintAll();
}
