// The mini-program runtime has no browser atob. Markdown-it uses it for its bundled Unicode tables.
(function (root) {
  if (typeof root.atob === 'function') return;
  root.atob = function (input) {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
    const source = String(input).replace(/\s/g, '').replace(/=+$/, '');
    let bits = 0, value = 0, output = '';
    for (let index = 0; index < source.length; index += 1) {
      const digit = alphabet.indexOf(source[index]);
      if (digit < 0) throw new Error('Invalid base64');
      value = (value << 6) | digit; bits += 6;
      if (bits >= 8) { bits -= 8; output += String.fromCharCode((value >> bits) & 255); }
    }
    return output;
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
// Shared with admin/markdown.js; use the same renderer for editing and reading.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./vendor/markdown-it.min.js'));
  else root.ActivityMarkdown = factory(root.markdownit);
})(typeof globalThis !== 'undefined' ? globalThis : this, function (MarkdownIt) {
  function render(source) {
    const md = new MarkdownIt({ html: false, breaks: true, linkify: false, typographer: false });
    const styles = {
      h1: 'font-size:1.4em;line-height:1.4;margin:1em 0 .55em;font-weight:800;color:#203f37',
      h2: 'font-size:1.25em;line-height:1.45;margin:1em 0 .55em;font-weight:800;color:#203f37',
      h3: 'font-size:var(--activity-h3-size,1.15em);line-height:1.45;margin:1em 0 .55em;font-weight:750;color:#203f37',
      h4: 'font-size:1.08em;margin:1em 0 .5em;font-weight:750',
      h5: 'font-size:1em;margin:1em 0 .5em;font-weight:750',
      h6: 'font-size:1em;margin:1em 0 .5em;font-weight:750',
      p: 'margin:.6em 0;line-height:1.85;overflow-wrap:break-word',
      ul: 'padding-left:1.4em;margin:.6em 0', ol: 'padding-left:1.6em;margin:.6em 0',
      li: 'margin:.35em 0;line-height:1.8',
      blockquote: 'margin:.8em 0;padding:.35em .7em;border-left:4px solid #198f9b;background:#edf5f2;color:#40564f',
      table: 'width:100%;table-layout:fixed;border-collapse:collapse;margin:1em 0;font-size:1em',
      th: 'border:1px solid #b9ccc5;padding:.4em;word-break:break-all;background:#edf5f2;font-weight:700',
      td: 'border:1px solid #b9ccc5;padding:.4em;word-break:break-all',
      a: 'color:#146b78;text-decoration:underline;overflow-wrap:anywhere',
      hr: 'border:0;border-top:1px solid #b9ccc5;margin:1em 0',
      img: 'max-width:100%;height:auto;border-radius:10px',
      strong: 'font-weight:800', em: 'font-style:italic', s: 'text-decoration:line-through'
    };
    Object.keys(styles).forEach(tag => {
      const rule = tag === 'img' ? 'image' : tag === 'hr' ? 'hr' : tag === 'a' ? 'link_open' : tag + '_open';
      const original = md.renderer.rules[rule];
      md.renderer.rules[rule] = function (tokens, idx, options, env, renderer) {
        tokens[idx].attrJoin('style', styles[tag]);
        if (tag === 'a') { tokens[idx].attrSet('target', '_blank'); tokens[idx].attrSet('rel', 'noopener noreferrer'); }
        if (tag === 'img' && !/^https:\/\//i.test(tokens[idx].attrGet('src') || '')) return md.utils.escapeHtml(tokens[idx].content || '');
        return original ? original(tokens, idx, options, env, renderer) : renderer.renderToken(tokens, idx, options);
      };
    });
    md.renderer.rules.code_inline = (tokens, idx) => '<code style="background:#edf2ef;padding:.1em .25em;font-size:1em;word-break:break-all">' + md.utils.escapeHtml(tokens[idx].content) + '</code>';
    const codeBlock = (tokens, idx) => '<pre style="white-space:pre-wrap;word-break:break-all;background:#edf2ef;padding:.7em;border-radius:10px;font-size:1em;line-height:1.65"><code>' + md.utils.escapeHtml(tokens[idx].content) + '</code></pre>';
    md.renderer.rules.fence = codeBlock;
    md.renderer.rules.code_block = codeBlock;
    return md.render(String(source || '').slice(0, 10000));
  }
  return { render };
});
