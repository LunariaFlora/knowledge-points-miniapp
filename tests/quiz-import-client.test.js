const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

function harness() {
  const nodes = new Map(), calls = [], downloads = [], copied = [];
  const el = id => {
    if (!nodes.has(id)) nodes.set(id, { value:'', checked:false, hidden:false, disabled:false, textContent:'',innerHTML:'',files:[],handlers:{},
      addEventListener(name, fn){this.handlers[name]=fn;},replaceChildren(){this.innerHTML='';},scrollIntoView(){},
      classList:{add(){},remove(){}},click(){return this.handlers.click?.({});} });
    return nodes.get(id);
  };
  const model = { videoId:1,title:'真实视频',revision:0,unlockPercent:80,questions:[] };
  let conflict=false, confirm=true;
  const questions = [{id:'q1',type:'single',prompt:'<img src=x>',options:[{id:'a',text:'甲'},{id:'b',text:'乙'},{id:'c',text:'丙'}],answers:['a']},...['q2','q3','q4'].map(id=>({id,type:'text',prompt:'填____。',answers:['答案']}))];
  const ctx = {document:{getElementById:el,body:{append(){}},createElement(){return {click(){downloads.push(this.download);},remove(){}};}},window:{addEventListener(){}},TextEncoder,console,
    atob:s=>Buffer.from(s,'base64').toString('binary'),Blob,URL:{createObjectURL:()=> 'blob:test',revokeObjectURL(){}},setTimeout(){},
    navigator:{clipboard:{writeText:async s=>copied.push(s)}},
    escapeHtml:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
    askConfirmation:async()=>confirm,toast(){},api:async(url,options)=>{
      calls.push({url,options});
      if (url==='/api/admin/videos') return {items:[{id:1,title:model.title}]};
      if (url==='/api/admin/quiz/toolkit') return {filename:'视频出题工具A-0.3.zip',contentBase64:'eA=='};
      if (url.endsWith('/task')) return {filename:'任务B-真实视频-v1-0123456789.zip',contentBase64:'eA==',prompt:'只处理 v1-0123456789',outputFilename:'题库-真实视频-v1-0123456789.json'};
      if(url.endsWith('/import-preview')) return {...model,previousQuestions:[],questions:JSON.parse(JSON.stringify(questions)),evidence:questions.map((q,i)=>({quote:'<script>原文</script>'+q.id,explanation:'解释',startSeconds:i*3,endSeconds:i*3+3}))};
      if(url.endsWith('/import')) {
        if(conflict) throw Error('题目已被修改');
        return {...model,revision:1,questions:[{id:'q1',type:'text',prompt:'题目',answers:['答案']}]};
      }
      return {...model,questions:[]};
    }};
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../admin/quiz.js'),'utf8')+';globalThis.editor=QuizEditor;',ctx);
  return {el,calls,downloads,copied,editor:ctx.editor,conflict:()=>{conflict=true;},refuse:()=>{confirm=false;}};
}

test('B supplies task-specific prompt and Chinese result name; toolkit is not downloaded in routine flow',async()=>{
  const h=harness();
  await h.editor.open(1);
  h.el('quiz-srt-file').files=[{name:'字幕.srt',size:80,text:async()=> '字幕'}];
  await h.el('quiz-task-download').click();
  assert.equal(h.downloads[0],'任务B-真实视频-v1-0123456789.zip');
  assert.equal(h.el('quiz-task-status').textContent,'已下载');
  await h.el('quiz-copy-prompt').click();
  assert.deepEqual(h.copied,['只处理 v1-0123456789']);
  h.el('quiz-srt-file').handlers.change();
  assert.equal(h.el('quiz-task-next').hidden,true);
  assert.equal(h.calls.filter(c=>c.url==='/api/admin/quiz/toolkit').length,0);
});

test('file preview never saves; explicit review saves and removes pending preview',async()=>{
  const h=harness();await h.editor.open(1);
  h.el('quiz-import-text').value='{"schemaVersion":1,"items":[{"questions":[]}]}';
  await h.el('quiz-import-paste').click();
  assert.equal(h.el('quiz-import-preview').hidden,false);
  assert.equal(h.el('quiz-import-save').disabled,true);
  assert.equal(h.el('quiz-save').disabled,true);
  assert.match(h.el('quiz-import-questions').innerHTML,/&lt;img/);
  assert.doesNotMatch(h.el('quiz-import-questions').innerHTML,/<script>/);
  assert.equal(h.calls.filter(c=>c.url.endsWith('/import')).length,0);
  await h.el('quiz-import-save').click();
  assert.equal(h.calls.filter(c=>c.url.endsWith('/import')).length,0);
  h.el('quiz-import-reviewed').checked=true;
  h.el('quiz-import-reviewed').handlers.change();
  await h.el('quiz-import-save').click();
  assert.equal(h.calls.filter(c=>c.url.endsWith('/import')).length,1);
  assert.equal(h.el('quiz-import-preview').hidden,true);
  assert.equal(h.el('quiz-save').disabled,false);
});

test('invalid file and stale revision show a recoverable error without success',async()=>{
  const h=harness();await h.editor.open(1);
  h.el('quiz-import-text').value='bad';await h.el('quiz-import-paste').click();
  assert.match(h.el('quiz-error').textContent,/JSON/);
  assert.equal(h.el('quiz-workflow').disabled,false);
  h.el('quiz-import-text').value='{"items":[{"questions":[]}]}';await h.el('quiz-import-paste').click();
  h.el('quiz-import-reviewed').checked=true;h.conflict();
  await h.el('quiz-import-save').click();
  assert.match(h.el('quiz-error').textContent,/已被修改/);
  assert.equal(h.el('quiz-import-preview').hidden,false);
  h.el('quiz-import-cancel').click();
  assert.equal(h.el('quiz-import-preview').hidden,true);
  assert.equal(h.el('quiz-save').disabled,false);
});

async function preview(h) {
  await h.editor.open(1);
  h.el('quiz-import-text').value=JSON.stringify({schemaVersion:1,items:[{videoId:1,expectedRevision:0,questions:[]}]});
  await h.el('quiz-import-paste').click();
}
function input(h, field, value, index=0, option=0, container='quiz-import-questions') {
  h.el(container).handlers.input({target:{dataset:{field,option:String(option)},value,checked:true,closest:()=>({dataset:{index:String(index)}})}});
}
function action(h, name, index=0) {
  const button={dataset:{action:name},closest:()=>({dataset:{index:String(index)}})};
  h.el('quiz-import-questions').handlers.click({target:{closest:()=>button}});
}
function review(h) {h.el('quiz-import-reviewed').checked=true;h.el('quiz-import-reviewed').handlers.change();}

test('new single questions and fill-in conversions start with four choices without changing imported choices',async()=>{
  const h=harness();await h.editor.open(1);h.el('quiz-add').click();
  assert.equal((h.el('quiz-questions').innerHTML.match(/data-field="option"/g)||[]).length,4);
  await preview(h);
  assert.equal((h.el('quiz-import-questions').innerHTML.match(/data-field="option"/g)||[]).length,3);
  for(const value of ['text','single']) h.el('quiz-import-questions').handlers.change({target:{dataset:{field:'type'},value,closest:()=>({dataset:{index:'0'}})}});
  assert.equal((h.el('quiz-import-questions').innerHTML.match(/data-field="option"/g)||[]).length,4);
  review(h);await h.el('quiz-import-save').click();
  const q=JSON.parse(h.calls.find(c=>c.url.endsWith('/import')).options.body).draft.items[0].questions[0];
  assert.equal(new Set(q.options.map(o=>o.id)).size,4);
  assert.deepEqual(q.answers,[]);
});

test('imported edits, selected answer and explanation are submitted, and editing revokes review',async()=>{
  const h=harness();await preview(h);
  assert.equal(h.el('quiz-editor').hidden,true);
  assert.match(h.el('quiz-import-questions').innerHTML,/data-field="option"/);
  review(h);
  input(h,'prompt','修改后的题干');input(h,'option','修改后的选项',0,1);input(h,'correct','',0,1);input(h,'explanation','修改说明');
  assert.equal(h.el('quiz-import-reviewed').checked,false);
  assert.equal(h.el('quiz-import-save').disabled,true);
  await h.el('quiz-import-save').click();
  assert.equal(h.calls.filter(c=>c.url.endsWith('/import')).length,0);
  review(h);await h.el('quiz-import-save').click();
  const draft=JSON.parse(h.calls.find(c=>c.url.endsWith('/import')).options.body).draft;
  const q=draft.items[0].questions[0];
  assert.equal(q.prompt,'修改后的题干');assert.equal(q.options[1].text,'修改后的选项');assert.deepEqual(q.answers,['b']);assert.equal(q.explanation,'修改说明');
  assert.equal(q.evidence.quote,'<script>原文</script>q1');assert.equal(draft.items[0].expectedRevision,0);
});

test('reorder and delete preserve evidence with its question and enforce minimum count',async()=>{
  const h=harness();await preview(h);
  action(h,'down');action(h,'remove',3);action(h,'remove',2);
  assert.match(h.el('quiz-import-summary').textContent,/导入 3 题/);
  review(h);await h.el('quiz-import-save').click();
  const qs=JSON.parse(h.calls.find(c=>c.url.endsWith('/import')).options.body).draft.items[0].questions;
  assert.equal(qs.length,3);assert.equal(qs[1].id,'q1');assert.equal(qs[1].evidence.quote,'<script>原文</script>q1');
});

test('invalid replacement or refused navigation preserves imported edits; cancel restores manual editor',async()=>{
  const h=harness();await h.editor.open(1);h.el('quiz-add').click();input(h,'prompt','手工草稿',0,0,'quiz-questions');
  await preview(h);input(h,'prompt','导入修改');
  h.el('quiz-import-text').value='bad';await h.el('quiz-import-paste').click();
  assert.equal(h.el('quiz-import-preview').hidden,false);
  h.refuse();await h.editor.open(2);assert.equal(h.el('quiz-import-preview').hidden,false);
  h.el('quiz-import-cancel').click();assert.equal(h.el('quiz-editor').hidden,false);
  assert.match(h.el('quiz-questions').innerHTML,/手工草稿/);
});

test('imported question can become a fill-in question using the manual editor controls',async()=>{
  const h=harness();await preview(h);
  h.el('quiz-import-questions').handlers.change({target:{dataset:{field:'type'},value:'text',closest:()=>({dataset:{index:'0'}})}});
  input(h,'prompt','这是____。');input(h,'answers','答案一\n答案二');review(h);await h.el('quiz-import-save').click();
  const q=JSON.parse(h.calls.find(c=>c.url.endsWith('/import')).options.body).draft.items[0].questions[0];
  assert.equal(q.type,'text');assert.deepEqual(q.answers,['答案一','答案二']);assert.equal(q.options,undefined);
});
