const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const renderer = require('../微信小程序/utils/markdown');
const source = '# 活动规则\n\n## 首次学习\n**加粗**与*斜体*和~~删除~~\n\n1. 第一项\n2. 第二项\n   - 子项目\n\n> 注意领取期限\n\n| 礼品 | 积分 |\n| --- | --- |\n| 杯子 | 100 |\n\n```text\n<script>alert(1)</script>\n```\n\n[帮助](https://example.com)\n\n![门店](https://example.com/photo.png)';
const html = renderer.render(source);
for (const tag of ['h1','h2','strong','em','s','ol','ul','blockquote','table','th','td','pre','a','img']) {
  assert.ok(html.includes('<'+tag), tag);
}
assert.ok(!html.includes('<script>'));
assert.ok(html.includes('&lt;script&gt;'));
const hostile = renderer.render('<img src=x onerror=alert(1)>\n\n[x](javascript:alert(1))\n\n![x](data:image/svg+xml,test)');
assert.ok(!/<img\s|<script\s|href="javascript:|src="data:/i.test(hostile));
assert.ok(renderer.render('普通文字\n下一行').includes('<br>'));
assert.equal(renderer.render('a'.repeat(11000)), renderer.render('a'.repeat(10000)));
assert.equal(fs.readFileSync('admin/markdown.js','utf8'),fs.readFileSync('微信小程序/utils/markdown.js','utf8'));
const browser={atob};vm.createContext(browser);
vm.runInContext(fs.readFileSync('admin/vendor/markdown-it.min.js','utf8'),browser);
vm.runInContext(fs.readFileSync('admin/markdown.js','utf8'),browser);
assert.equal(browser.ActivityMarkdown.render(source),html);
console.log('PASS: Markdown structure, nested lists, tables, safe HTML, source limit, browser/mini-program parity');

const mini={};vm.createContext(mini);
const helper=fs.readFileSync('微信小程序/utils/markdown.js','utf8');
vm.runInContext(helper.slice(0,helper.indexOf('// Shared with')),mini);
vm.runInContext(fs.readFileSync('微信小程序/utils/vendor/markdown-it.min.js','utf8'),mini);
vm.runInContext(helper,mini);
assert.equal(mini.ActivityMarkdown.render(source),html);
console.log('PASS: mini-program without native atob');
