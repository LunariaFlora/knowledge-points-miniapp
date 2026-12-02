const api = require('../../utils/api');
require('../../utils/reading-mode').register({
  data: { loading:true, error:'', state:{}, questions:[], submitting:false, feedback:'', passed:false },
  onLoad(options) { this.videoId=Number(options.id); this.answers={}; this.load(); },
  async load() {
    this.setData({loading:true,error:'',feedback:''});
    try {
      const state=await api.request(`/api/videos/${this.videoId}/quiz`);
      this.answers={};
      this.setData({state,questions:state.questions || [],passed:state.passed,loading:false,
        remainingMinutes:Math.ceil(Math.max(0,state.requiredSeconds-state.validSeconds)/60)});
    } catch(error) { this.setData({loading:false,error:error.message || '题目加载失败，请重试'}); }
  },
  choose(event) {
    if(this.data.submitting || this.data.passed) return;
    this.requestId="";this.submittedAnswers=null;
    const {qid,oid}=event.currentTarget.dataset;
    const question=this.data.questions.find(q=>q.id===qid);
    if(!question) return;
    const prior=this.answers[qid] || [];
    this.answers[qid]=question.type==='single'?[oid]:prior.includes(oid)?prior.filter(id=>id!==oid):[...prior,oid];
    this.setData({questions:this.data.questions.map(q=>q.id===qid?{...q,options:q.options.map(o=>({...o,selected:this.answers[qid].includes(o.id)}))}:q),feedback:''});
  },
  fill(event) { this.requestId="";this.submittedAnswers=null;this.answers[event.currentTarget.dataset.qid]=event.detail.value; this.setData({feedback:''}); },
  async submit() {
    if(this.data.submitting || this.data.passed) return;
    if(this.data.questions.some(q=>!this.answers[q.id] || !this.answers[q.id].length)) return this.setData({feedback:'请先完成全部题目。'});
    this.setData({submitting:true,feedback:''});
    // Keep this request identity until a reply is received, including network retries.
    this.requestId=this.requestId || `quiz:${this.videoId}:${Date.now()}:${Math.random().toString(36).slice(2)}`;
    this.submittedAnswers=this.submittedAnswers || JSON.parse(JSON.stringify(this.answers));
    try {
      const state=await api.request(`/api/videos/${this.videoId}/quiz`,{method:'POST',data:{revision:this.data.state.revision,requestId:this.requestId,answers:this.submittedAnswers}});
      this.requestId='';this.submittedAnswers=null;
      api.markSnapshotStale();
      this.setData({state,passed:state.passed,feedback:state.correct ? `回答正确，已发放 ${state.awardedPoints} 积分。` : '还有答案不正确，请检查后重试。'});
    } catch(error) {
      if(error.statusCode && error.statusCode<500){this.requestId='';this.submittedAnswers=null;}
      this.setData({feedback:error.message || '提交失败，请重试'});
      if(error.code==='QUIZ_VERSION_CONFLICT') this.setData({error:error.message});
    } finally {this.setData({submitting:false});}
  },
  goBack() { wx.navigateBack({delta:1,fail:()=>wx.redirectTo({url:`/pages/player/player?id=${this.videoId}`})}); }
});
