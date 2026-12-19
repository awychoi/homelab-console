// A small, safe Markdown-to-HTML renderer for release notes. Release bodies
// come from GitHub as untrusted text, so every raw HTML tag is escaped; only
// the links and formatting this module builds itself become markup.

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ESCAPES[char]);

function anchor(location, label) {
  return `<a href="${location}" target="_blank" rel="noopener noreferrer">${label}</a>`;
}

function inlineMarkdown(source) {
  const stash = [];
  const keep = (html) => `\u0000${stash.push(html) - 1}\u0000`;
  let text = escapeHtml(source);
  text = text.replace(/`([^`\n]+)`/g, (_, code) => keep(`<code>${code}</code>`));
  text = text.replace(/!\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)/g, (_, alt, url) =>
    keep(anchor(url, alt ? `Image: ${alt}` : 'Image')));
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) =>
    keep(anchor(url, label)));
  text = text.replace(/&lt;(https?:\/\/[^\s]+?)&gt;/g, (_, url) => keep(anchor(url, url)));
  text = text.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  text = text.replace(/__([^_\n]+)__/g, '<strong>$1</strong>');
  text = text.replace(/~~([^~\n]+)~~/g, '<del>$1</del>');
  text = text.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  text = text.replace(/\n/g, '<br>');
  return text.replace(/\u0000(\d+)\u0000/g, (_, index) => stash[Number(index)]);
}

function imageAttributes(tag, name) {
  const match = new RegExp(
    `\\b${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`,
    'i',
  ).exec(tag);
  return (match?.[1] ?? match?.[2] ?? match?.[3] ?? '').trim();
}

function imageTagToMarkdown(tag) {
  const location = imageAttributes(tag, 'src');
  if (!/^https?:\/\//i.test(location)) return '';
  const alt = imageAttributes(tag, 'alt').replace(/[\[\]\n]/g, ' ').slice(0, 300);
  return `\n\n![${alt || 'image'}](${location})\n\n`;
}

function renderBlocks(source) {
  const lines = source.split('\n');
  let html = '';
  let paragraph = [];
  let index = 0;
  const flush = () => {
    if (!paragraph.length) return;
    html += `<p>${inlineMarkdown(paragraph.join('\n'))}</p>`;
    paragraph = [];
  };

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      flush();
      index += 1;
      continue;
    }

    const fence = /^\s*(`{3,}|~{3,})(.*)$/.exec(line);
    if (fence) {
      flush();
      const marker = fence[1];
      const language = fence[2].trim().split(/\s+/)[0].replace(/[^A-Za-z0-9_+-]/g, '');
      const code = [];
      index += 1;
      while (index < lines.length) {
        const candidate = lines[index].trim();
        if (candidate.length >= marker.length && [...candidate].every((char) => char === marker[0])) break;
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      html += `<pre class="md-code"><code${language ? ` data-lang="${escapeHtml(language)}"` : ''}>${escapeHtml(code.join('\n'))}</code></pre>`;
      continue;
    }

    const heading = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (heading) {
      flush();
      const level = heading[1].length;
      const text = heading[2];
      const breaking = /breaking/i.test(text);
      html += `<h${level} class="md-heading${breaking ? ' md-breaking' : ''}">${inlineMarkdown(text)}</h${level}>`;
      index += 1;
      continue;
    }

    if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
      flush();
      html += '<hr>';
      index += 1;
      continue;
    }

    if (/^\s{0,3}>/.test(line)) {
      flush();
      const quoted = [];
      while (index < lines.length && /^\s{0,3}>/.test(lines[index])) {
        quoted.push(lines[index].replace(/^\s{0,3}>\s?/, ''));
        index += 1;
      }
      html += `<blockquote>${renderBlocks(quoted.join('\n'))}</blockquote>`;
      continue;
    }

    const listItem = /^(\s*)([-+*]|\d+[.)])\s+(.*)$/.exec(line);
    if (listItem) {
      flush();
      const ordered = /\d/.test(listItem[2]);
      const items = [];
      while (index < lines.length) {
        const match = /^\s*([-+*]|\d+[.)])\s+(.*)$/.exec(lines[index]);
        if (!match || /\d/.test(match[1]) !== ordered) break;
        items.push(match[2]);
        index += 1;
      }
      const tag = ordered ? 'ol' : 'ul';
      html += `<${tag}>${items.map((item) => `<li>${inlineMarkdown(item)}</li>`).join('')}</${tag}>`;
      continue;
    }

    paragraph.push(line);
    index += 1;
  }
  flush();
  return html;
}

export function renderReleaseNotes(markdown) {
  let source = String(markdown || '').replace(/\r\n?/g, '\n');
  source = source
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<img\b[^>]*>/gi, (tag) => imageTagToMarkdown(tag))
    .replace(/<\/?(?:details|summary)\b[^>]*>/gi, '\n')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
  return renderBlocks(source);
}
