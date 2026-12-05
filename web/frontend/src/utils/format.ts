export function escapeHtml(str: unknown): string {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

export function formatBytes(bytes?: number | null): string {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return '0 B';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatShortSessionTime(dtStr?: string): string {
  if (!dtStr) return '';
  const parts = dtStr.trim().split(' ');
  const datePart = parts[0] || '';
  const timePart = (parts[1] || '').slice(0, 5);
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  const today = `${y}-${m}-${d}`;

  const yestDate = new Date(now.getTime() - 86400_000);
  const yesterday = `${yestDate.getFullYear()}-${String(yestDate.getMonth() + 1).padStart(2, '0')}-${String(yestDate.getDate()).padStart(2, '0')}`;

  if (datePart === today) return timePart;
  if (datePart === yesterday) return '昨天';
  if (datePart.slice(0, 4) === String(y)) return datePart.slice(5);
  return datePart.slice(2);
}

const AVATAR_PALETTE = [
  '#2F6F5E', // 墨绿松石
  '#3B6998', // 霁蓝
  '#5B5EA6', // 靛青
  '#7A5C61', // 暮紫檀
  '#4A7C59', // 竹青
  '#8C6A43', // 琥珀茶棕
  '#2E7D8B', // 沧浪青
  '#6B5B95', // 烟紫
];

export function getAvatarBg(seed?: string): string {
  const s = String(seed || 'W');
  let hash = 0;
  for (let i = 0; i < s.length; i++) {
    hash = s.charCodeAt(i) + ((hash << 5) - hash);
  }
  return AVATAR_PALETTE[Math.abs(hash) % AVATAR_PALETTE.length];
}

export function getInitialChar(name?: string): string {
  const trimmed = String(name || '').trim();
  if (!trimmed) return '微';
  const chars = Array.from(trimmed);
  return (chars[0] || '微').toUpperCase();
}

export async function copyToClipboard(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    return true;
  } catch {
    return false;
  }
}

export interface LegacyRichParsed {
  kind: 'quote' | 'appmsg' | 'text';
  text: string;
  referUser?: string;
  referContent?: string;
  title?: string;
  desc?: string;
  url?: string;
}

export function parseLegacyRichContent(raw?: string): LegacyRichParsed {
  if (!raw) return { kind: 'text', text: '' };
  const cleaned = String(raw).replace(/<a\b[^>]*>([\s\S]*?)<\/a>/gi, '$1');
  const quoteMatch = cleaned.match(
    /^「([\s\S]*?)」\s*↳\s*引用\s*@([^：“]+)[：“]+([\s\S]*?)(?:”|$)/,
  );
  if (quoteMatch) {
    let referContent = quoteMatch[3].trim();
    if (referContent.endsWith('”')) referContent = referContent.slice(0, -1);
    return {
      kind: 'quote',
      text: quoteMatch[1].trim(),
      referUser: quoteMatch[2].trim(),
      referContent,
    };
  }
  const cardMatch = cleaned.match(/^\[([\s\S]*?)\]\s*([\s\S]*?)(?:\n(https?:\/\/\S+))?$/);
  if (cardMatch && cardMatch[3]) {
    return {
      kind: 'appmsg',
      text: cleaned,
      title: cardMatch[1].trim(),
      desc: cardMatch[2].trim(),
      url: cardMatch[3].trim(),
    };
  }
  return { kind: 'text', text: cleaned };
}

function formatInlineMarkdown(text: string): string {
  if (!text) return '';
  const codeSlots: string[] = [];
  const linkSlots: string[] = [];
  let s = String(text).replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = codeSlots.length;
    codeSlots.push(`<code class="md-inline-code">${escapeHtml(code)}</code>`);
    return `\x00MDCODE${idx}\x00`;
  });
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    const idx = linkSlots.length;
    linkSlots.push(
      `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`,
    );
    return `\x00MDLINK${idx}\x00`;
  });
  s = escapeHtml(s);
  s = s.replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/__([^_\n]+?)__/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>');
  s = s.replace(/~~([^~\n]+?)~~/g, '<del>$1</del>');
  s = s.replace(/\x00MDLINK(\d+)\x00/g, (_, idx) => linkSlots[Number(idx)] || '');
  s = s.replace(/\x00MDCODE(\d+)\x00/g, (_, idx) => codeSlots[Number(idx)] || '');
  return s;
}

export function renderSafeMarkdownHtml(raw?: string | null): string {
  if (!raw) return '';
  const normalized = String(raw).replace(/\r\n/g, '\n').trim();
  if (!normalized) return '';

  const fenceBlocks: string[] = [];
  const withoutFences = normalized.replace(
    /```(?:[a-zA-Z0-9_+-]*)?\n([\s\S]*?)```/g,
    (_, code) => {
      const idx = fenceBlocks.length;
      fenceBlocks.push(
        `<pre class="md-code-block"><code>${escapeHtml(String(code).replace(/\n$/, ''))}</code></pre>`,
      );
      return `\n@@MDFENCE_${idx}@@\n`;
    },
  );

  const lines = withoutFences.split('\n');
  const out: string[] = [];
  let listMode: 'ul' | 'ol' | null = null;
  const closeList = () => {
    if (listMode) {
      out.push(`</${listMode}>`);
      listMode = null;
    }
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) {
      closeList();
      continue;
    }

    const fenceMatch = trimmed.match(/^@@MDFENCE_(\d+)@@$/);
    if (fenceMatch) {
      closeList();
      out.push(fenceBlocks[Number(fenceMatch[1])] || '');
      continue;
    }

    if (
      trimmed.startsWith('|') &&
      trimmed.endsWith('|') &&
      i + 1 < lines.length &&
      /^\s*\|[\s\-:|]+\|\s*$/.test(lines[i + 1])
    ) {
      closeList();
      const parseRow = (r: string) =>
        r
          .trim()
          .slice(1, -1)
          .split('|')
          .map((c) => formatInlineMarkdown(c.trim()));
      const headers = parseRow(trimmed);
      i += 2;
      const bodyRows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim().startsWith('|') &&
        lines[i].trim().endsWith('|')
      ) {
        bodyRows.push(parseRow(lines[i]));
        i++;
      }
      i--;
      out.push(
        `<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers
          .map((h) => `<th>${h}</th>`)
          .join('')}</tr></thead><tbody>${bodyRows
          .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`)
          .join('')}</tbody></table></div>`,
      );
      continue;
    }

    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      closeList();
      const lvl = headingMatch[1].length;
      out.push(
        `<div class="md-heading md-h${lvl}">${formatInlineMarkdown(headingMatch[2])}</div>`,
      );
      continue;
    }

    if (/^([-*_]){3,}$/.test(trimmed)) {
      closeList();
      out.push('<hr class="md-hr" />');
      continue;
    }

    const quoteMatch = trimmed.match(/^>\s?(.*)$/);
    if (quoteMatch) {
      closeList();
      out.push(`<blockquote class="md-quote">${formatInlineMarkdown(quoteMatch[1])}</blockquote>`);
      continue;
    }

    const ulMatch = line.match(/^\s*[-*•]\s+(.+)$/);
    if (ulMatch) {
      if (listMode !== 'ul') {
        closeList();
        out.push('<ul class="md-list">');
        listMode = 'ul';
      }
      out.push(`<li>${formatInlineMarkdown(ulMatch[1])}</li>`);
      continue;
    }

    const olMatch = line.match(/^\s*(\d+)[.)、]\s+(.+)$/);
    if (olMatch) {
      if (listMode !== 'ol') {
        closeList();
        out.push('<ol class="md-list">');
        listMode = 'ol';
      }
      out.push(`<li value="${Number(olMatch[1])}">${formatInlineMarkdown(olMatch[2])}</li>`);
      continue;
    }

    closeList();
    out.push(`<p class="md-p">${formatInlineMarkdown(trimmed)}</p>`);
  }
  closeList();
  return out.join('');
}

export function getFileBadgeStyle(ext?: string): { label: string; bg: string; color: string } {
  const e = String(ext || 'file').toLowerCase();
  if (e === 'pdf') return { label: 'PDF', bg: '#FEE2E2', color: '#DC2626' };
  if (e === 'xlsx' || e === 'xls' || e === 'csv')
    return { label: e.toUpperCase(), bg: '#DCFCE7', color: '#15803D' };
  if (e === 'doc' || e === 'docx')
    return { label: 'DOC', bg: '#DBEAFE', color: '#1D4ED8' };
  if (e === 'ppt' || e === 'pptx')
    return { label: 'PPT', bg: '#FFEDD5', color: '#C2410C' };
  if (e === 'zip' || e === 'rar' || e === '7z')
    return { label: e.toUpperCase(), bg: '#F3E8FF', color: '#7E22CE' };
  if (e === 'md' || e === 'txt' || e === 'json')
    return { label: e.toUpperCase(), bg: '#F1F5F9', color: '#475569' };
  return { label: (e || 'FILE').slice(0, 4).toUpperCase(), bg: '#E2E8F0', color: '#334155' };
}
