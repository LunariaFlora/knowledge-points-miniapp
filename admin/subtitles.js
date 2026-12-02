/* Plain text only: never inject subtitle markup into HTML. */
function parseSubtitles(source) {
  const timestamp = value => {
    const parts = value.replace(',', '.').split(':').map(Number);
    if (parts.length < 2 || parts.length > 3 || parts.some(n => !Number.isFinite(n) || n < 0) || parts.slice(1).some(n => n >= 60)) throw new Error('字幕时间格式无效');
    return parts.reduce((sum,n) => sum * 60 + n, 0);
  };
  const cues = [];
  for (const block of source.replace(/^\uFEFF/,'').replace(/\r/g,'').trim().split(/\n\s*\n/)) {
    const lines = block.split('\n');
    if (/^(WEBVTT|NOTE|STYLE|REGION)(\s|$)/.test(lines[0])) continue;
    const index = lines.findIndex(line => line.includes('-->'));
    if (index < 0) throw new Error('字幕缺少时间轴');
    const match = lines[index].match(/^\s*([\d:.,]+)\s+-->\s+([\d:.,]+)(?:\s.*)?$/);
    if (!match) throw new Error('字幕时间轴格式无效');
    const start = timestamp(match[1]), end = timestamp(match[2]);
    const text = lines.slice(index+1).join('\n').replace(/<[^>]*>/g,'').trim();
    if (start >= end || !text || text.length > 500 || (cues.length && start < cues[cues.length-1].start)) throw new Error('字幕顺序或内容无效');
    cues.push({ start, end, text });
  }
  if (!cues.length || cues.length > 10000) throw new Error('字幕为空或条目过多');
  return cues;
}
if (typeof module !== 'undefined') module.exports = { parseSubtitles };
