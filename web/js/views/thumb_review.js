// 썸네일 검수·관리: ChatGPT Work가 만든 썸네일을 기존 확정 예시와 나란히 비교하고,
// 부분 수정 요청·수정본 가져오기·이전 썸네일 복구·개별 저장을 한다. 앱은 썸네일을 그리지 않는다.
import { api } from '../api.js';
import { h, clear, toast, fmtDate, put, confirmDialog } from '../ui.js';
import { requestRevision } from './revision.js';

export const SRC_LABEL = { template: '앱 템플릿(이전 버전)', work: 'ChatGPT Work', codex: 'Codex', codex_upload: 'Codex(파일)', work_upload: 'Work(파일)', manual_upload: '외부 AI(파일)', codex_generated: 'Codex 생성(직접 고름)',
  claude_upload: '파일', claude: 'Claude Code', manual: '외부 AI' };

export function refImage(cat, key) {
  const n = cat.references?.[key];
  return n ? `/api/categories/${cat.id}/references/${encodeURIComponent(n)}` : null;
}

// 확정 예시 / 사진 없는 레이아웃 전환 보기
export function referencePanel(cat, initial = 'thumbnail_example') {
  let which = initial;
  const box = h('div', { class: 'stack' });
  const paint = () => {
    const src = refImage(cat, which);
    put(box,
      h('div', { class: 'row between' }, h('strong', { class: 'small' }, `${cat.name} 기존 기준`),
        h('div', { class: 'row', style: { gap: '4px' } },
          [['thumbnail_example', '확정 예시'], ['thumbnail_layout', '레이아웃']].map(([k, l]) =>
            h('button', { class: `btn sm ${k === which ? 'primary' : 'ghost'}`, onclick: () => { which = k; paint(); } }, l)))),
      src ? h('img', { class: 'th-big', src, alt: which === 'thumbnail_example' ? '확정 썸네일 예시' : '사진 없는 레이아웃',
        onerror: (e) => e.target.replaceWith(h('div', { class: 'th-empty th-big' }, '참고 이미지가 없습니다(references 폴더 확인)')) })
        : h('div', { class: 'th-empty th-big' }, '참고 이미지 없음'));
  };
  paint();
  return box;
}

// job·part의 썸네일 검수 화면. reload(): 작업을 다시 불러와 반환하는 함수
export function mountThumbReview(root, { job, cat, part, reload, go }) {
  const ctx = { go };
  const wrap = h('div', { class: 'stack' });
  root.append(wrap);

  async function paint() {
    const cur = job.thumbnails?.[part];
    const hist = await api.get(`/api/jobs/${job.id}/thumbnails?part=${part}`);
    // v0.6.4: Codex가 만들었지만 결과 폴더에 저장하지 않은 이미지(읽기 전용 목록, AI 호출 없음). 못 읽으면 표시만 생략
    const gen = await api.get(`/api/jobs/${job.id}/codex/generated`).catch(() => null);
    const genItems = (gen?.items || []).filter(x => !x.saved_in_results);
    const fileIn = h('input', { type: 'file', accept: '.png,.jpg,.jpeg,.webp', class: 'hidden', onchange: async (e) => {
      const f = e.target.files[0]; e.target.value = '';
      if (!f) return;
      const fd = new FormData();
      fd.append('action', 'thumbnail'); fd.append('part', String(part)); fd.append('file', f, f.name);
      try { await api.form(`/api/jobs/${job.id}/results/upload`, fd); toast(`${part}편 썸네일을 가져왔습니다. 최신 결과물은 아직 저장 전입니다.`, 'ok', 6000); job = await reload(); paint(); }
      catch (er) { toast(er.message, 'error', 7000); }
    } });
    const d = job.drafts.find(x => x.part === part);
    const revise = () => requestRevision(ctx, job, part, { scope: 'thumbnail', manuscript: d?.manuscript || '', memo: d?.memo || '' });
    clear(wrap);
    wrap.append(
      h('div', { class: 'callout small' }, '썸네일은 ChatGPT Work가 기존 확정 예시를 보고 만듭니다. 이 화면에서는 예시와 나란히 비교하고, 고칠 점을 부분 수정 요청으로 Work에 전달합니다. 원본 글꼴 파일은 없으므로 동일 글꼴 여부는 눈으로 비교해 판단하세요.'),
      h('div', { class: 'th-compare' },
        h('div', { class: 'stack' },
          h('div', { class: 'row between' }, h('strong', { class: 'small' }, `${part}편 현재 썸네일`),
            cur ? h('span', { class: 'small muted' }, h('span', { class: 'chip teal' }, SRC_LABEL[cur.source] || cur.source), ` ${fmtDate(cur.created_at)}`) : null),
          cur?.exists ? h('img', { class: 'th-big', src: `/api/thumbnails/${cur.id}/file`, alt: `${part}편 현재 썸네일` })
            : h('div', { class: 'th-empty th-big' }, cur ? '썸네일 파일을 찾을 수 없습니다' : '아직 썸네일이 없습니다'),
          job.saved_state?.changed ? h('div', { class: 'small', style: { color: 'var(--warn)' } }, '저장 후 바뀜 · 최신 결과물은 아직 저장 전입니다(저장·정리 단계에서 저장).') : null),
        referencePanel(cat)),
      h('div', { class: 'row', style: { flexWrap: 'wrap' } },
        h('button', { class: 'btn primary', onclick: revise }, cur ? '썸네일 부분 수정 요청' : '썸네일 제작 요청 (ChatGPT Work)'),
        h('button', { class: 'btn', onclick: () => go('generate') }, '수정본 가져오기 (결과 폴더)'),
        h('button', { class: 'btn', onclick: () => fileIn.click() }, '이미지 파일로 가져오기'), fileIn,
        cur?.exists ? h('a', { class: 'btn ghost', href: `/api/thumbnails/${cur.id}/file?download=1` }, '이 썸네일 내려받기') : null),
      hist.length > 1 ? h('div', { class: 'stack' },
        h('strong', { class: 'small' }, `이전 썸네일 ${hist.length - 1}개 (회차별 결과 보관 · 다시 사용 가능)`),
        h('div', { class: 'th-hist' }, hist.slice(1).filter(x => x.exists).map(x => h('div', { class: 'th-hist-item' },
          h('a', { href: `/api/thumbnails/${x.id}/file`, target: '_blank', title: '크게 보기' }, h('img', { src: `/api/thumbnails/${x.id}/file`, alt: '' })),
          h('div', { class: 'small muted' }, `${SRC_LABEL[x.source] || x.source} · ${fmtDate(x.created_at)}`),
          h('button', { class: 'btn ghost sm', onclick: async () => { await api.post(`/api/thumbnails/${x.id}/select`); toast('이 썸네일을 다시 최종본으로 정했습니다. 최신 결과물은 아직 저장 전입니다.', 'ok', 6000); job = await reload(); paint(); } }, '이걸로 사용'))))) : null,
      genItems.length ? h('div', { class: 'stack' },
        h('strong', { class: 'small' }, `Codex 썸네일 후보 ${genItems.length}장 (최종 결과 아님)`),
        h('div', { class: 'callout warn small' }, 'Codex가 제작 기준을 다 맞추지 못했다고 판단해 후보로 남긴 이미지, 또는 만들었지만 결과 폴더에 저장하지 않은 이미지입니다(사유는 각 후보 아래·그 회차의 MEMO). 자동으로 쓰지 않습니다. 확정 예시·원본 사진과 직접 비교해 쓸 만한 것만 고르세요. 고르면 새 썸네일 기록으로 추가되고 이전 썸네일과 Codex 원본 파일은 그대로 남습니다.'),
        h('div', { class: 'th-hist' }, genItems.map(x => {
          const src = `/api/jobs/${job.id}/codex/generated/file?id=${encodeURIComponent(x.id)}`;
          return h('div', { class: 'th-hist-item' },
            h('a', { href: src, target: '_blank', title: '크게 보기' }, h('img', { src, alt: `Codex 생성 이미지 ${x.name}` })),
            h('div', { class: 'small muted' }, `회차 ${x.run} · ${x.source === 'results' ? '후보 파일' : '저장 안 된 생성 이미지'} · ${x.w}×${x.h} · ${fmtDate(new Date(x.mtime * 1000).toISOString())}`),
            x.reason ? h('details', { class: 'small' }, h('summary', { style: { cursor: 'pointer' } }, '기준 미충족 사유'), h('div', { style: { whiteSpace: 'pre-wrap' } }, x.reason)) : null,
            x.used ? h('span', { class: 'chip ok small' }, '썸네일로 사용함') : h('button', { class: 'btn ghost sm', onclick: async () => {
              if (!await confirmDialog(`${part}편 썸네일로 사용할까요?`, `Codex가 만든 이미지(회차 ${x.run})를 ${part}편의 새 썸네일로 추가합니다.
원본 사진과 세부가 다를 수 있으니 크게 보기로 먼저 확인하세요. 이전 썸네일은 목록에 남습니다.`, '썸네일로 사용')) return;
              try { await api.post(`/api/jobs/${job.id}/codex/generated/adopt`, { id: x.id, part, confirm: true }); toast(`${part}편 썸네일로 추가했습니다. 최신 결과물은 아직 저장 전입니다.`, 'ok', 6000); job = await reload(); paint(); }
              catch (er) { toast(er.message, 'error', 8000); }
            } }, `${part}편 썸네일로 사용`));
        }))) : null);
  }
  paint();
  return { refresh: async () => { job = await reload(); paint(); } };
}
