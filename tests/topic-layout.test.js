const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
let page, rects, queries = 0;
const context = {getApp: () => ({}), require: name => name.includes('reading-mode') ? {register: options => {page = options;}} : {}, wx: {
  nextTick: callback => callback(), getWindowInfo: () => ({windowHeight: 800}),
  createSelectorQuery() {queries++; return {in() {return this;}, select() {return this;}, boundingClientRect() {return this;}, exec(callback) {callback(rects);}};}
}};
vm.runInNewContext(fs.readFileSync('微信小程序/pages/videos/videos.js','utf8'), context);
page.setData = function(data, callback) {Object.assign(this.data, data); if (callback) callback();};
page.data.topicExpanded = true;
rects = [{height:200}, {height:1200}]; page.measureTopics();
assert.equal(page.data.topicChoicesHeight, '200px'); assert.equal(page.data.topicSortHeight, '352px');
rects = [{height:320}, {height:280}]; page.measureTopics();
assert.equal(page.data.topicChoicesHeight, '320px'); assert.equal(page.data.topicSortHeight, '280px');
rects = [{height:0}, null]; page.measureTopics(); assert.equal(page.data.topicChoicesHeight, '60px');
page.data.topicExpanded = false; const before = queries; page.measureTopics(); assert.equal(queries,before);
console.log('PASS: short content shrinks, long content caps, changed font height recalculates, empty and closed panels');
