import { api } from '../api.js';
import { h, clear, toast, copyText, debounce, modal, fmtDate, confirmDialog, put } from '../ui.js';
import { mountRevise } from './job_revise.js';
import { mountThumbReview, SRC_LABEL } from './thumb_review.js';
import { mountGifMaker } from './gif_maker.js';
import { paintApproval, paintPublish, paintMusic, clip } from './job_extras.js';
import { previewHTML } from './preview.js';
import { composeBox } from './compose_dialog.js';
import { mountJobDerive } from './derive_panel.js';

// v0.7.0: 게시물 미리보기는 게시용 원고 탭에서도 쓰므로 preview.js로 옮겼다(내용 그대로)
export { previewHTML };

export async function renderResult(root, ctx) {
  let job = ctx.job;
  const rules = ctx.cat.review || {};
  const parts = () => [...new Set([...job.drafts.map(d => d.part), ...Object.keys(job.thumbnails || {}).map(Number)])].sort((a, b) => a - b);
  let part = parts()[0] || 1;
  // v0.6.1: 저장된 원고가 있으면 ‘게시용 원고’로 바로 연다(편집·Markdown 원문은 ‘원고 편집·검수’ 탭에서 필요할 때만)
  let tab = job.drafts.some(d => d.version) ? 'publish' : 'manuscript';
  try { const t = sessionStorage.getItem('bl_result_tab'); if (t) { tab = t; sessionStorage.removeItem('bl_result_tab'); } } catch { /* 없음 */ }
  let revisePreset = null;
  let reviseStop = null;
  let editorState = { dirty: false };
  let autosaveTimer = null;

  const partBar = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } });
  const tabBar = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } });
  const body = h('div', { style: { marginTop: '16px' } });

  async function guardLeave() {
    if (editorState.dirty && await confirmDialog('저장하지 않은 원고', '수정한 원고를 새 버전으로 저장할까요?\n(저장하지 않아도 자동 저장본은 남아 다음에 복구할 수 있습니다.)', '저장')) await editorState.save();
  }

  function paintBars() {
    put(partBar, ...parts().map(p => h('button', { class: `tab ${p === part ? 'active' : ''}`, onclick: async () => { await guardLeave(); part = p; paintBars(); paint(); } }, `${p}편`)),
      h('button', { class: 'tab', title: '원고를 직접 쓰거나 붙여 넣을 새 편', onclick: async () => {
        await guardLeave();
        part = (parts().at(-1) || 0) + 1;
        job.drafts.push({ part, manuscript: '', memo: '', version: 0, thumb_text: {} });
        paintBars(); paint();
      } }, '+ 편 추가'));
    put(tabBar, ...[['publish', '게시용 원고'], ['manuscript', '원고 편집·검수'], ['thumbnail', '썸네일'], ['gif', 'GIF'], ['music', '추천곡'], ['revise', '수정 요청']].map(([k, l]) =>
      h('button', { class: `tab ${k === tab ? 'active' : ''}`, onclick: async () => { await guardLeave(); tab = k; paintBars(); paint(); } }, l)));
  }

  async function reload() { job = await ctx.reload(); }

  // ───── 원고 탭
  function manuscriptTab() {
    const d = job.drafts.find(x => x.part === part) || { manuscript: '', memo: '', version: 0 };
    const ta = h('textarea', { class: 'ms-editor', spellcheck: 'false', 'aria-label': `${part}편 원고` }, d.manuscript);
    const memo = h('textarea', { class: 'field', rows: 4, placeholder: '편집 메모 (원고에 넣지 않는 확인 사항)' }, d.memo || '');
    const phone = h('div', { class: 'phone' });
    const reviewBox = h('div', { class: 'review-list' });
    const reviewMeta = h('span', { class: 'small muted' });
    const restoreBox = h('div');
    const verLabel = h('span', { class: 'small muted' }, d.version ? `v${d.version} · ${SRC_LABEL[d.source] || d.source || ''} · ${fmtDate(d.created_at)}` : '저장된 원고 없음');
    const doReview = debounce(async () => {
      phone.innerHTML = previewHTML(ta.value, job, part, rules);
      try {
        const r = await api.post(`/api/jobs/${job.id}/review`, { part, manuscript: ta.value });
        const cur = job.drafts.find(x => x.part === part) || d;
        const dirty = !cur.version || ta.value !== cur.manuscript;
        reviewMeta.textContent = `도입 태그 ${r.intro_tags.length}개 · 하단 태그 ${r.bottom_tags.length}개 · 사진 ${r.used_media.length}곳 · 소제목 ${r.headings ?? 0}개`;
        await paintApproval(reviewBox, job, part, { dirty, live: r, jumpTo });
      } catch (e) { put(reviewBox, h('p', { class: 'small' }, e.message)); }
    }, 400);
    function jumpTo(line) {
      const lines = ta.value.split('\n');
      const pos = lines.slice(0, line - 1).join('\n').length + (line > 1 ? 1 : 0);
      ta.focus(); ta.setSelectionRange(pos, pos + (lines[line - 1] || '').length);
      ta.scrollTop = Math.max(0, (line - 4) * 23);
    }
    const save = async () => {
      if (!ta.value.trim()) { toast('빈 원고는 저장하지 않습니다.', 'warn'); return; }
      const r = await api.post(`/api/jobs/${job.id}/drafts`, { part, manuscript: ta.value, memo: memo.value, thumb_text: d.thumb_text || {}, source: 'edit' });
      editorState.dirty = false;
      clearTimeout(autosaveTimer);
      toast(`${part}편 원고를 v${r.version}으로 저장했습니다.`, 'ok');
      await reload();
      const nd = job.drafts.find(x => x.part === part);
      verLabel.textContent = `v${nd.version} · 직접 편집 · ${fmtDate(nd.created_at)}`;
      put(restoreBox);
      doReview.flush();
    };
    editorState = { dirty: false, save };
    // 자동 저장(비정상 종료 대비): 입력이 멈추고 2초 뒤 서버에 보관
    const autosave = () => {
      clearTimeout(autosaveTimer);
      autosaveTimer = setTimeout(() => api.put(`/api/jobs/${job.id}/autosave`, { part, manuscript: ta.value, memo: memo.value, base_version: d.version || 0 }).catch(() => {}), 2000);
    };
    const onEdit = () => { editorState.dirty = true; doReview(); autosave(); };
    ta.addEventListener('input', onEdit);
    memo.addEventListener('input', () => { editorState.dirty = true; autosave(); });

    const auto = job.extra?.autosave?.[String(part)];
    if (auto && (auto.manuscript !== d.manuscript || auto.memo !== (d.memo || ''))) {
      put(restoreBox, h('div', { class: 'callout warn row between' },
        h('span', { class: 'small' }, `저장하지 않은 편집 내용이 있습니다 (자동 저장 ${fmtDate(auto.at)}, v${auto.base_version || 0} 기준).`),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm primary', onclick: () => { ta.value = auto.manuscript; memo.value = auto.memo; onEdit(); put(restoreBox); toast('자동 저장본을 불러왔습니다. 확인 후 새 버전으로 저장하세요.', 'info'); } }, '복구'),
          h('button', { class: 'btn sm', onclick: async () => { await api.put(`/api/jobs/${job.id}/autosave`, { part, clear: true }); put(restoreBox); } }, '버리기'))));
    }

    const showVersions = async () => {
      const vs = await api.get(`/api/jobs/${job.id}/drafts?part=${part}`);
      const v = await modal(`${part}편 원고 버전`, vs.length ? h('div', { class: 'list' }, vs.map(x => h('div', { class: 'row between', style: { padding: '8px 0', borderBottom: '1px solid var(--line-soft)' } },
        h('span', {}, `v${x.version} · ${SRC_LABEL[x.source] || x.source} · ${fmtDate(x.created_at)} · ${x.chars}자`),
        h('button', { class: 'btn sm', onclick: () => document.dispatchEvent(new CustomEvent('pick-version', { detail: x.id })) }, '불러오기'))))
        : h('p', {}, '저장된 버전이 없습니다.'), [], { bind: (close) => document.addEventListener('pick-version', (e) => close(e.detail), { once: true }) });
      if (v) {
        const dd = await api.get(`/api/drafts/${v}`);
        ta.value = dd.manuscript; memo.value = dd.memo; onEdit();
        toast(`v${dd.version}을 불러왔습니다. 저장하면 새 버전으로 기록됩니다.`, 'info');
      }
    };
    const copyPublish = async () => {
      if (editorState.dirty) { toast('저장하지 않은 편집이 있습니다. 새 버전으로 저장한 뒤 복사하면 최신 내용이 복사됩니다.', 'warn', 5000); return; }
      try {
        const r = await api.get(`/api/jobs/${job.id}/publish?part=${part}`);
        toast((await clip(r.text)) ? '게시용 원고(기호 없음)를 복사했습니다.' : '복사하지 못했습니다.', 'ok');
      } catch (e) { toast(e.message, 'error'); }
    };
    const revise = async () => {  // v0.6.0: 프로그램 안 ‘수정 요청’ 탭으로(고른 문장이 든 문단을 대상으로)
      const selText = ta.value.slice(ta.selectionStart, ta.selectionEnd);
      await guardLeave();
      revisePreset = { part, selection: selText };
      tab = 'revise'; paintBars(); paint();
    };

    body.append(restoreBox, h('div', { class: 'ms-layout' },
      h('div', { class: 'stack' },
        h('div', { class: 'row between' }, verLabel, h('div', { class: 'row' },
          h('button', { class: 'btn sm', title: '##·** 같은 기호를 뺀 게시용 원고(제목+본문)를 복사합니다. 제목·본문 따로는 ‘게시용 원고’ 탭.', onclick: copyPublish }, '게시용 복사'),
          h('button', { class: 'btn ghost sm', title: '내부 원고(Markdown 기호 포함) 그대로 — 다른 AI에 넘길 때만 쓰세요.', onclick: () => copyText(ta.value) }, 'Markdown 원문'),
          h('button', { class: 'btn sm', onclick: showVersions }, '버전 기록'),
          h('button', { class: 'btn sm', title: '원고에서 고칠 부분을 선택한 뒤 누르면 그 문장이 든 문단이 수정 대상으로 골라집니다(수정 요청 탭)', onclick: revise }, '부분 수정 요청'),
          h('button', { class: 'btn primary sm', onclick: save }, '새 버전으로 저장'))),
        ta,
        h('label', { class: 'small muted' }, '편집 메모 (원고와 분리 보관)'), memo,
        h('div', { class: 'panel stack' }, h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h3', {}, '자동 검수 · 직접 승인'), reviewMeta), reviewBox)),
      h('div', { class: 'sticky' }, h('div', { class: 'phone-wrap' }, phone))));
    doReview.flush();
  }

  // ───── 썸네일 탭: ChatGPT Work 썸네일 검수(기존 예시와 비교 · 부분 수정 요청 · 가져오기 · 복구)
  function thumbnailTab() {
    mountThumbReview(body, { job, cat: ctx.cat, part, reload: async () => { await reload(); return job; }, go: ctx.go });
  }

  function gifTab() {
    mountGifMaker(body, job, () => reload());
  }

  function publishTab() {
    if (!job.drafts.some(d => d.part === part && d.version)) { body.append(h('div', { class: 'callout' }, '저장된 원고가 있어야 게시용 원고를 만들 수 있습니다.')); return; }
    paintPublish(body, job, part);
  }

  function musicTab() {
    paintMusic(body, ctx, part, async () => { await reload(); });
  }

  function reviseTab() {
    const preset = revisePreset;
    revisePreset = null;
    reviseStop = mountRevise(body, ctx, { job, part, preset, reload: async () => { await reload(); return job; } });
  }

  function paint() {
    reviseStop?.(); reviseStop = null;
    clear(body);
    editorState = { dirty: false };
    if (!job.drafts.length && tab === 'manuscript') {
      body.append(h('div', { class: 'callout', style: { marginBottom: '14px' } }, '아직 가져온 원고가 없습니다. 제작 자료 단계에서 결과를 가져오거나, 여기서 직접 작성해 저장할 수 있습니다.',
        h('div', { style: { marginTop: '8px' } }, h('button', { class: 'btn sm', onclick: () => ctx.go('generate') }, '제작 자료 단계로'))));
      job.drafts.push({ part: 1, manuscript: '', memo: '', version: 0, thumb_text: {} });
      paintBars();
    }
    ({ manuscript: manuscriptTab, publish: publishTab, thumbnail: thumbnailTab, gif: gifTab, music: musicTab, revise: reviseTab }[tab] || manuscriptTab)();
  }

  // v0.9.0 TH-01: 여행 썸네일 레터링 확인(확인 전에는 완료로 보지 않음 — 앱은 글자를 그리지 않음)
  const letterBox = h('div');
  async function paintLettering() {
    let s;
    try { s = await api.get(`/api/jobs/${job.id}/lettering`); } catch { return; }
    if (!s.applies || !s.pending.length) { letterBox.replaceChildren(); return; }
    letterBox.replaceChildren(h('div', { class: 'callout warn small', style: { marginBottom: '12px' } },
      h('div', {}, h('strong', {}, '여행 썸네일 레터링 확인 필요'), ' — 지역명(흰 손글씨)·부제(검은 손글씨)가 승인 썸네일과 같은 스타일인지 확인하기 전에는 완료로 보지 않습니다. 대체 글꼴로 마무리하지 않습니다.'),
      h('div', { class: 'row', style: { marginTop: '6px', flexWrap: 'wrap' } }, ...s.thumbnails.filter(t => s.pending.includes(t.id)).map(t =>
        h('button', { class: 'btn sm', onclick: () => letteringDialog(s, t) }, `${t.part}편 레터링 확인`)))));
  }
  async function letteringDialog(s, t) {
    const checks = Object.fromEntries(Object.keys(s.checks).map(k => [k, h('input', { type: 'checkbox' })]));
    const saves = s.result_letterings.map(f => ({ f, box: h('input', { type: 'checkbox', checked: !!f.kind }) }));
    const ok = await modal(`${t.part}편 여행 썸네일 레터링 확인`, h('div', { class: 'stack small' },
      h('img', { src: `/api/thumbnails/${t.id}/file`, alt: `${t.part}편 썸네일`, style: { maxWidth: '100%', maxHeight: '320px', objectFit: 'contain', alignSelf: 'center' } }),
      h('div', { class: 'stack tight' }, ...Object.entries(s.checks).map(([k, label]) => h('label', { class: 'check' }, checks[k], label))),
      saves.length ? h('div', { class: 'stack tight' }, h('strong', {}, '보관함에 넣을 레터링(같은 지역명·부제는 다음 작업에서 다시 씀)'),
        ...saves.map(({ f, box }) => h('label', { class: 'check' }, box,
          h('img', { src: `/api/jobs/${job.id}/results/file?name=${encodeURIComponent(f.name)}`, alt: f.text, style: { height: '40px', background: '#888', borderRadius: '4px' } }),
          ` ${f.kind === 'region' ? '지역명' : f.kind === 'subtitle' ? '부제' : '이름 형식 아님'} · ${f.text}`)))
        : h('p', { class: 'muted', style: { margin: 0 } }, '이번 결과에 따로 저장된 레터링 PNG(결과/레터링/)가 없습니다.'),
      h('p', { class: 'muted', style: { margin: 0 } }, '하나라도 맞지 않으면 체크하지 말고 썸네일 수정 요청으로 다시 만드세요(확인 필요 상태로 남습니다).')),
      [{ label: '닫기', value: false }, { label: '확인됨으로 저장', value: true, kind: 'primary' }]);
    if (!ok) return;
    try {
      const r = await api.post(`/api/jobs/${job.id}/thumbnails/${t.id}/lettering`, {
        checks: Object.fromEntries(Object.entries(checks).map(([k, el]) => [k, el.checked])),
        save: saves.filter(x => x.box.checked).map(x => x.f.name) });
      toast(`레터링을 확인했습니다.${r.saved.length ? ` 보관함에 ${r.saved.length}개 저장.` : ''}`, 'ok');
      paintLettering();
    } catch (e) { toast(e.message, 'error', 9000); }
  }
  paintLettering();
  // v0.9.0: 숙소·제품·일상·여행 — 승인 레이아웃·고정 글꼴·레터링 PNG로 앱이 합성(새 썸네일 버전으로만 저장)
  const composeEl = composeBox(job, () => part, async () => { await reload(); paintLettering(); if (tab === 'thumbnail') paint(); });

  root.append(letterBox, composeEl, h('div', { class: 'row between' }, partBar, tabBar), body,
    mountJobDerive(job.id),  // v1.0.0 인스타툰·스레드 소재 추천(펼칠 때만 불러옴 — 추천만, 고른 것만 저장)
    h('div', { class: 'row', style: { marginTop: '18px', justifyContent: 'flex-end' } },
      h('button', { class: 'btn', onclick: () => ctx.go('generate') }, '이전: 제작 자료'),
      h('button', { class: 'btn primary', onclick: () => ctx.go('finish') }, '다음: 저장·정리')));
  paintBars();
  paint();
  return guardLeave;
}
