// 모바일 게시물 미리보기(v0.4.0~ 원고 편집 화면의 미리보기와 같은 것 — v0.7.0 BL-08에서 게시용 원고 탭에도 다시 표시)
const esc = (s) => s.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const MEDIA_RE = /^\[(사진|GIF|영상)\s*:\s*(.+?)\s*\]$/;

// 모바일 원고 미리보기(네이버 블로그 가운데 정렬 기준의 근사치)
export function previewHTML(text, job, part, rules) {
  const byName = new Map(job.media.map(m => [m.original_name, m]));
  const rfByName = new Map((job.result_files || []).map(r => [r.name, r]));
  const thumb = job.thumbnails?.[part];
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  let titleDone = false;
  const out = [];
  for (const raw of lines) {
    const t = raw.trim().replace(/[​﻿]/g, '');
    if (!titleDone && t) { out.push(`<div class="p-title">${esc(t)}</div>`); titleDone = true; continue; }
    if (!t) { out.push('<div class="p-line"></div>'); continue; }
    if (t === '[썸네일]' || t === '[썸네일 자리]') {
      out.push(thumb?.exists ? `<div class="p-img"><img src="/api/thumbnails/${thumb.id}/file" alt="썸네일"></div>`
        : '<div class="p-missing">썸네일 자리 — ChatGPT Work 썸네일을 가져오면 여기에 표시됩니다.</div>');
      continue;
    }
    const m = t.match(MEDIA_RE);
    if (m) {
      const md = byName.get(m[2]);
      const rf = rfByName.get(m[2]);
      if (!md && rf) out.push(`<div class="p-img"><img src="/api/result-files/${rf.id}/file" alt="" loading="lazy"><div class="cap">${esc(rf.name)} · 가져온 이미지</div></div>`);
      else if (!md) out.push(`<div class="p-missing">등록되지 않은 파일: ${esc(m[2])}</div>`);
      else if (md.available === false) out.push(`<div class="p-missing">${esc(md.original_name)} — 원본 파일 없음(이동·삭제 또는 임시 자료 정리됨)</div>`);
      else if (md.kind === 'video') out.push(`<div class="p-img"><video src="/api/media/${md.id}/file" controls preload="none" style="width:100%"></video><div class="cap">${esc(md.original_name)}</div></div>`);
      else out.push(`<div class="p-img"><img src="/api/media/${md.id}/${md.kind === 'gif' ? 'file' : 'preview'}" alt="" loading="lazy"><div class="cap">${esc(md.original_name)}${md.excluded ? ' · 전체 제외 표시된 파일' : ''}</div></div>`);
      continue;
    }
    const hm = t.match(/^#{1,6}\s+(.+)$/);
    if (hm && !/^(#[^\s#]+\s*)+$/.test(t)) { out.push(`<div class="p-h">${esc(hm[1].replace(/\*\*/g, ''))}</div>`); continue; }
    const body = esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<u>$1</u>');
    if (/^(#[^\s#]+\s*)+$/.test(t)) { out.push(`<div class="p-line p-tags">${body}</div>`); continue; }
    if (t.startsWith(rules.pick_heading || '🎧') || (rules.oneliner_heading && t.startsWith(rules.oneliner_heading))) { out.push(`<div class="p-corner">${body}</div>`); continue; }
    out.push(`<div class="p-line">${body}</div>`);
  }
  return out.join('');
}

