/* Same page for direct navigation and video-detail links. Answers never enter public video data. */
const QuizEditor = (() => {
  let videos = [], model = null, dirty = false, busy = false, generation = 0;
  let importDraft = null;
  const el = id => document.getElementById(id);
  const uid = () => `q${Date.now().toString(36)}${Math.random().toString(36).slice(2,9)}`;
  const error = message => { el('quiz-error').textContent = message || ''; };
  const mark = () => { dirty = true; el('quiz-status').textContent = '有未保存的修改'; };
  function options() {
    el('quiz-add').disabled = !model || busy || !!importDraft; el('quiz-save').disabled = !model || busy || !!importDraft;
    el('quiz-workflow').disabled = !model || busy;
    el('quiz-editor').disabled = busy || !!importDraft;
    el('quiz-editor').hidden = !model || !!importDraft;
    el('quiz-import-questions').disabled = busy;
    el('quiz-import-reviewed').disabled = busy;
    el('quiz-add').hidden = !!importDraft; el('quiz-save').hidden = !!importDraft;
    el('quiz-video').disabled = busy;
    el('quiz-import-save').disabled = busy || !importDraft || !el('quiz-import-reviewed').checked;
    el('quiz-import-cancel').disabled = busy;
    el('quiz-video').innerHTML = '<option value="">点击选择，可搜索视频标题</option>' + videos
      .map(v => `<option value="${v.id}">${escapeHtml(v.title)} · ${v.quizQuestionCount ? `已设 ${v.quizQuestionCount} 题` : '未设题目'}</option>`).join('');
    el('quiz-video').value = model?.videoId || '';
    if (typeof refreshEnhancedSelects === 'function') refreshEnhancedSelects(el('quiz-section'));
  }
  async function load(videoId) {
    if (busy) return;
    if ((dirty || importDraft) && !await askConfirmation('放弃未保存的题目修改？','切换视频前，请确认是否放弃当前修改。','放弃修改')) { options(); return; }
    const request = ++generation;
    busy = true; error(''); el('quiz-editor').hidden = true;
    clearPreview(); options();
    el('quiz-srt-file').value = ''; el('quiz-task-status').textContent = ''; el('quiz-task-next').hidden = true;
    el('quiz-status').textContent = '正在读取题目…';
    try {
      if (!videoId) { model = null; dirty = false; el('quiz-status').textContent = ''; return; }
      const result = await api(`/api/admin/videos/${videoId}/quiz`);
      if (request !== generation) return;
      model = result; dirty = false; render();
      updateQuestionCount();
      el('quiz-status').textContent = result.questions.length ? '已保存的题目' : '尚未设置题目';
    } catch (failure) { model = null; error(failure.message); }
    finally { busy = false; options(); }
  }
  function render() {
    el('quiz-editor').hidden = !model;
    if (!model) return;
    el('quiz-current-title').textContent = model.title;
    el('quiz-percent').value = model.unlockPercent;
    el('quiz-questions').innerHTML = questionCards(model.questions);
    if (typeof refreshEnhancedSelects === 'function') refreshEnhancedSelects(el('quiz-editor'));
  }
  function questionCards(questions, imported=false) {
    return questions.map((q,i) => `<article class="quiz-question" data-index="${i}">
      <div class="quiz-question-head"><h3>第 ${i+1} 题</h3><div class="quiz-actions"><button type="button" class="ghost" data-action="up" ${i===0?'disabled':''}>上移</button><button type="button" class="ghost" data-action="down" ${i===questions.length-1?'disabled':''}>下移</button><button type="button" class="ghost" data-action="remove" ${imported && questions.length<=3?'disabled':''}>删除</button></div></div>
      <label>题型<select data-field="type"><option value="single" ${q.type==='single'?'selected':''}>单选题</option>${imported?'':`<option value="multiple" ${q.type==='multiple'?'selected':''}>多选题</option>`}<option value="text" ${q.type==='text'?'selected':''}>填空题</option></select></label>
      <label>题目<textarea data-field="prompt" maxlength="2000" rows="3">${escapeHtml(q.prompt)}</textarea></label>
      ${q.type==='text' ? `<label>可接受的答案（每行一个）<textarea data-field="answers" maxlength="10000" rows="3">${escapeHtml(q.answers.join('\n'))}</textarea></label><label class="quiz-check"><input type="checkbox" data-field="caseSensitive" ${q.caseSensitive?'checked':''}>区分英文字母大小写</label>` : `<p class="muted">勾选正确答案${q.type==='multiple'?'，多选题需全部选对':''}</p><div class="quiz-options">${q.options.map((o,j) => `<div class="quiz-option"><input aria-label="将选项${j+1}设为正确答案" type="${q.type==='single'?'radio':'checkbox'}" name="${imported?'import':'saved'}-correct-${q.id}" data-option="${j}" data-field="correct" ${q.answers.includes(o.id)?'checked':''}><input aria-label="选项${j+1}内容" data-option="${j}" data-field="option" maxlength="500" value="${escapeHtml(o.text)}"><button type="button" class="ghost" data-action="remove-option" data-option="${j}" ${q.options.length<=2?'disabled':''}>删除选项</button></div>`).join('')}</div><button type="button" class="ghost" data-action="add-option" ${q.options.length>=10?'disabled':''}>＋ 添加选项</button>`}
      ${imported?`<label>答案说明<textarea data-field="explanation" maxlength="2000" rows="3">${escapeHtml(q.explanation)}</textarea></label><blockquote><strong>视频 ${minute(q.evidence.startSeconds)}—${minute(q.evidence.endSeconds)}</strong><br>${escapeHtml(q.evidence.quote)}</blockquote>`:''}
      </article>`).join('') || '<p class="muted">添加题目后，用户达到观看比例即可作答。</p>';
  }
  function renderImport() {
    el('quiz-import-summary').textContent = `${model.title} · 当前 ${model.questions.length} 题 → 导入 ${importDraft.items[0].questions.length} 题。保存后替换当前题目。`;
    el('quiz-import-questions').innerHTML = questionCards(importDraft.items[0].questions, true);
    if (typeof refreshEnhancedSelects === 'function') refreshEnhancedSelects(el('quiz-import-questions'));
  }
  function markImport() {
    el('quiz-import-reviewed').checked = false;
    el('quiz-import-save').disabled = true;
    el('quiz-status').textContent = '导入题目已修改，尚未保存';
  }
  async function open(videoId) {
    if (!videos.length) videos = (await api('/api/admin/videos')).items;
    options();
    if (videoId && Number(videoId) !== model?.videoId) await load(Number(videoId));
  }
  function updateQuestionCount() {
    const video = videos.find(v => v.id === model?.videoId);
    if (video) video.quizQuestionCount = model.questions.length;
  }
  function clearPreview() {
    importDraft = null;
    el('quiz-import-preview').hidden = true;
    el('quiz-import-reviewed').checked = false;
    el('quiz-import-questions').replaceChildren();
  }
  const minute = value => `${Math.floor(value / 60)}:${String(Math.floor(value % 60)).padStart(2,'0')}`;
  async function previewImport(content) {
    if (!model || busy) return;
    busy = true; options(); error('');
    try {
      if (new TextEncoder().encode(content).length > 900 * 1024) throw new Error('题库文件太大，请选择小于 900KB 的 JSON 文件');
      let draft;
      try { draft = JSON.parse(content.replace(/^\uFEFF/,'')); }
      catch { throw new Error('文件内容不是完整的题库 JSON，请选择 AI 生成的题库文件'); }
      const result = await api(`/api/admin/videos/${model.videoId}/quiz/import-preview`,{method:'POST',body:JSON.stringify({draft})});
      if ((dirty || importDraft) && !await askConfirmation('用导入题目替换当前编辑？','当前有未保存的修改。确认导入后将以文件中的题目为准。','继续预览')) return;
      clearPreview();
      importDraft = draft;
      importDraft.items[0].questions = result.questions.map((q,i)=>({...q, explanation:result.evidence[i].explanation, evidence:{startSeconds:result.evidence[i].startSeconds,endSeconds:result.evidence[i].endSeconds,quote:result.evidence[i].quote}}));
      el('quiz-import-old').innerHTML = result.previousQuestions.map(q=>`<li>${escapeHtml(q.prompt)}</li>`).join('') || '<li>尚未设置题目</li>';
      renderImport();
      el('quiz-import-preview').hidden = false;
      el('quiz-import-preview').scrollIntoView({behavior:'smooth',block:'start'});
      el('quiz-status').textContent = '题目已预览，尚未保存';
    } catch (failure) { error(failure.message); }
    finally { busy = false; options(); }
  }
  async function readImport(file) {
    if (!model || busy || !file) return;
    try {
      if (!/\.json$/i.test(file.name)) throw new Error('请选择 JSON 题库文件，字幕 SRT 请放在左边');
      if (file.size > 900 * 1024) throw new Error('题库文件不能超过 900KB');
      const selectedId = model.videoId;
      const content = await file.text();
      if (model?.videoId !== selectedId) throw new Error('视频已切换，请重新选择题库文件');
      await previewImport(content);
    } catch (failure) { error(failure.message); }
  }
  el('quiz-import-drop').addEventListener('click',()=>el('quiz-import-file').click());
  el('quiz-import-file').addEventListener('change',event=>{readImport(event.target.files[0]);event.target.value='';});
  const drop = el('quiz-import-drop');
  for (const name of ['dragenter','dragover']) drop.addEventListener(name,event=>{event.preventDefault();if(model&&!busy)drop.classList.add('dragging');});
  drop.addEventListener('dragleave',()=>drop.classList.remove('dragging'));
  drop.addEventListener('drop',event=>{event.preventDefault();drop.classList.remove('dragging');if(event.dataTransfer.files.length!==1){error('每次请放入一份题库文件');return;}readImport(event.dataTransfer.files[0]);});
  el('quiz-import-paste').addEventListener('click',()=>previewImport(el('quiz-import-text').value));
  el('quiz-import-reviewed').addEventListener('change',options);
  el('quiz-import-cancel').addEventListener('click',()=>{clearPreview();render();options();el('quiz-status').textContent=dirty?'有未保存的修改':'已取消导入';});
  el('quiz-import-save').addEventListener('click',async()=>{
    if (busy || !importDraft || !el('quiz-import-reviewed').checked) return;
    busy=true;options();error('');
    try {
      const result=await api(`/api/admin/videos/${model.videoId}/quiz/import`,{method:'POST',body:JSON.stringify({draft:importDraft,confirmed:true})});
      model=result;dirty=false;clearPreview();render();updateQuestionCount();el('quiz-status').textContent=`已导入并保存 ${result.questions.length} 道题`;toast('题目已导入');
      el('quiz-import-text').value='';
    } catch(failure){error(failure.message);}
    finally{busy=false;options();}
  });
  function downloadPackage(result) {
    const bytes=Uint8Array.from(atob(result.contentBase64),c=>c.charCodeAt(0));
    const url=URL.createObjectURL(new Blob([bytes],{type:'application/zip'}));
    const link=document.createElement('a');link.href=url;link.download=result.filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  el('quiz-srt-file').addEventListener('change',()=>{el('quiz-task-next').hidden=true;el('quiz-task-status').textContent='';});
  el('quiz-task-download').addEventListener('click',async()=>{
    if (!model || busy) return;
    const file=el('quiz-srt-file').files[0];
    if (!file) {error('请先选择听悟导出的 SRT 字幕');return;}
    if (!/\.srt$/i.test(file.name)||file.size>2*1024*1024){error('请选择不超过 2MB 的 SRT 字幕');return;}
    if(dirty){error('请先保存或取消当前题目修改，再下载出题材料');return;}
    busy=true;options();error('');el('quiz-task-next').hidden=true;el('quiz-task-status').textContent='正在准备…';
    try {
      const result=await api(`/api/admin/videos/${model.videoId}/quiz/task`,{method:'POST',body:JSON.stringify({subtitleText:await file.text()})});
      downloadPackage(result);
      el('quiz-ai-prompt').textContent=result.prompt;
      el('quiz-task-status').textContent='已下载';el('quiz-task-next').hidden=false;
    }catch(failure){error(failure.message);el('quiz-task-status').textContent='材料未生成，请检查后重试。';}
    finally{busy=false;options();}
  });
  el('quiz-copy-prompt').addEventListener('click',async()=>{
    try{await navigator.clipboard.writeText(el('quiz-ai-prompt').textContent);toast('已复制，请带上出题材料粘贴到 AI 对话');}
    catch{error('复制未成功，请选中上方文字手动复制');}
  });
  el('quiz-video').addEventListener('change', e => load(Number(e.target.value)));
  el('quiz-percent').addEventListener('input', e => { model.unlockPercent = Number(e.target.value); mark(); });
  el('quiz-add').addEventListener('click', () => {
    if (!model || busy || model.questions.length>=30) return;
    model.questions.push({id:uid(),type:'single',prompt:'',options:Array.from({length:4},()=>({id:uid(),text:''})),answers:[]});mark();render();
  });
  function bindQuestions(container, imported=false) {
    const questions=()=>imported?importDraft.items[0].questions:model.questions;
    const changed=imported?markImport:mark, redraw=imported?renderImport:render;
    el(container).addEventListener('input', e => {
    const card=e.target.closest('[data-index]'), field=e.target.dataset.field;
    if (!card || !field || busy) return;
    const q=questions()[Number(card.dataset.index)], index=Number(e.target.dataset.option);
    if(field==='explanation' && imported) q.explanation=e.target.value;
    if(field==='prompt') q.prompt=e.target.value;
    if(field==='option') q.options[index].text=e.target.value;
    if(field==='answers') q.answers=e.target.value.split('\n').map(s=>s.trim()).filter(Boolean);
    if(field==='caseSensitive') q.caseSensitive=e.target.checked;
    if(field==='correct') {
      const id=q.options[index].id;
      q.answers=q.type==='single'?[id]:e.target.checked?[...new Set([...q.answers,id])]:q.answers.filter(v=>v!==id);
    }
    changed();
  });
    el(container).addEventListener('change', e => {
    if(e.target.dataset.field!=='type' || busy) return;
    const q=questions()[Number(e.target.closest('[data-index]').dataset.index)];
    if(imported && !['single','text'].includes(e.target.value)) return;
    q.type=e.target.value; q.answers=[];
    if(q.type==='text'){q.caseSensitive=false;delete q.options;}else{delete q.caseSensitive;}
    if(q.type!=='text' && !q.options) q.options=Array.from({length:q.type==='single'?4:2},()=>({id:uid(),text:''}));
    changed(); redraw();
  });
    el(container).addEventListener('click', e => {
    const button=e.target.closest('[data-action]'); if(!button || busy) return;
    const i=Number(button.closest('[data-index]').dataset.index), q=questions()[i], action=button.dataset.action;
    if(action==='remove' && (!imported || questions().length>3)) questions().splice(i,1);
    if(action==='up' && i>0) [questions()[i-1],questions()[i]]=[q,questions()[i-1]];
    if(action==='down' && i<questions().length-1) [questions()[i+1],questions()[i]]=[q,questions()[i+1]];
    if(action==='add-option' && q.options.length<10) q.options.push({id:uid(),text:''});
    if(action==='remove-option' && q.options.length>2) { const [o]=q.options.splice(Number(button.dataset.option),1);q.answers=q.answers.filter(a=>a!==o.id); }
    changed(); redraw();
  });
  }
  bindQuestions('quiz-questions');
  bindQuestions('quiz-import-questions',true);
  el('quiz-save').addEventListener('click', async () => {
    if (!model || busy || importDraft) return;
    busy=true;options();error('');
    try {
      model=await api(`/api/admin/videos/${model.videoId}/quiz`,{method:'PUT',body:JSON.stringify({revision:model.revision,unlockPercent:model.unlockPercent,questions:model.questions})});
      dirty=false; render();updateQuestionCount();el('quiz-status').textContent='已保存';toast('题目已保存');
    } catch(failure) { error(failure.message); }
    finally {busy=false;options();}
  });
  el('video-quiz-link').addEventListener('click', async () => {
    const id=Number(document.getElementById('video-form').elements.id.value);
    if(!id) return toast('请先保存视频，再设置题目',true);
    document.getElementById('video-dialog').close();
    await switchSection('quiz');await open(id);
  });
  window.addEventListener('beforeunload',event=>{if(dirty||importDraft){event.preventDefault();event.returnValue='';}});
  return {open, async refresh(){videos=(await api('/api/admin/videos')).items;options();}};
})();
