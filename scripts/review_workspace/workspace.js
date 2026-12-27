"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="kynly-workspace-token"]').content;
let selected = null, view = null, current = null, loading = false, requestKey = crypto.randomUUID(), jobSignature = null;
const statusNames = {
  queued:"Queued", running:"Running", passed:"Completed", failed:"Failed",
  timed_out:"Timed out", cancelled:"Cancelled", interrupted:"Interrupted",
  author_clarification_required:"Clarification required",
  audit_integrity_review_required:"Audit needs inspection",
  human_review_required:"Human review required", revision_required:"Revision required"
};
const label = value => statusNames[value] || (value ? String(value).replaceAll("_"," ") : "—");
const stageName = stage => String(stage || "").split("_").map(s => s.charAt(0).toUpperCase()+s.slice(1)).join(" ");
function txt(id, value) { const el=$(id), s=String(value ?? ""); if(el.textContent!==s) el.textContent=s; }
function node(tag, cls, text) {
  const el=document.createElement(tag);
  if(cls) el.className=cls;
  if(text!==undefined) el.textContent=String(text ?? "");
  return el;
}
function badge(value, name) {
  const safe=["queued","running","passed","failed","interrupted","timed_out","good","warn","info"].includes(value)?value:"";
  return node("span","pill "+safe,name || label(value));
}
function notify(message, error=false) {
  const el=$("notice"); el.hidden=!message; el.className=error?"error":""; el.textContent=message || "";
}
function display(name) {
  view=name;
  for(const id of ["compose","detail","empty"]) $(id).hidden=id!==name;
}
function date(value) {
  if(!value) return "";
  const d=new Date(value);
  return Number.isNaN(d.getTime())?String(value):d.toLocaleString(undefined,{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
}
async function api(path, body) {
  const options={headers:{"X-Kynly-Workspace":token},cache:"no-store",credentials:"same-origin"};
  if(body!==undefined){options.method="POST";options.headers["Content-Type"]="application/json";options.body=JSON.stringify(body);}
  const response=await fetch(path,options);
  const data=await response.json();
  if(!response.ok) throw new Error(data.error || "Request failed");
  return data;
}
function renderJobs(jobs) {
  const signature=JSON.stringify([selected,jobs]);
  if(signature===jobSignature) return;
  jobSignature=signature;
  const list=$("jobs"); list.replaceChildren();
  if(!jobs.length) list.append(node("p","muted","No submitted reviews."));
  for(const job of jobs) {
    const button=node("button","job");
    button.type="button";
    button.setAttribute("aria-current",String(job.job_id===selected));
    const top=node("span","job-top");
    top.append(node("span","job-id",job.job_id.slice(-8)),badge(job.status));
    button.append(top,node("span","job-date",date(job.created_at)));
    button.addEventListener("click",()=>selectJob(job.job_id));
    list.append(button);
  }
}
function updateCount(){txt("count",Array.from($("prompt").value).length.toLocaleString()+" / 12,000");}
function showNew(value="") {
  selected=null;current=null;display("compose");notify("");
  $("prompt").value=value;$("authorized").checked=false;requestKey=crypto.randomUUID();updateCount();
  $("prompt").focus(); refresh();
}
async function selectJob(id) {
  selected=id;current=null;display("detail");notify("");
  txt("review-title","Loading review…");txt("review-id",id);
  $("cancel").hidden=true;$("revise").disabled=true;$("copy").disabled=true;
  for(const field of ["queue-status","review-status","call-count","cleanup","duration","decision-count",
     "question-note","audit-summary","audit-feedback","report-path"]) txt(field,"—");
  for(const field of ["timeline","questions","votes","warnings"]) $(field).replaceChildren();
  txt("original","Loading original…");txt("candidate","Loading candidate…");
  try {
    const data=await api("/api/jobs/"+id);
    if(selected===id && view==="detail") renderDetail(data);
  } catch(error){if(selected===id) notify(error.message,true);}
  refresh();
}
function metric(id,value,kind) {txt(id,value);$(id).className=kind || "";}
function renderDetail(data) {
  current=data;
  const {job,progress,report}=data;
  const audit=report?.final_audit || {}, consensus=report?.consensus || {};
  const calls=Array.isArray(progress.calls)?progress.calls:[];
  txt("review-title","Review "+job.job_id.slice(-8));
  txt("review-id",job.job_id+" · "+date(job.created_at));
  $("cancel").hidden=job.status!=="queued";$("revise").disabled=typeof data.original!=="string";
  metric("queue-status",label(job.status),job.status==="passed"?"good":job.status==="running"?"info":"");
  const outcome=progress.review_status || consensus.status;
  metric("review-status",outcome?label(outcome):job.status==="failed"?"Execution failed":"Pending",
    progress.ready_for_human_review===true?"good":outcome?"warn":"");
  metric("call-count",calls.filter(c=>c.status==="returned").length+" / "+calls.length);
  const cleanup=progress.cleanup;
  metric("cleanup",cleanup?.exit_code===0?
    (cleanup.output==="LM Studio reports no loaded models."?"Confirmed empty":"Check complete"):
    cleanup?"Needs inspection":"Pending",
    cleanup?.exit_code===0?"good":cleanup?"warn":"");
  const seconds=calls.reduce((n,c)=>n+(Number.isFinite(c.elapsed_seconds)?c.elapsed_seconds:0),0);
  const rounded=Math.round(seconds);
  txt("duration",Math.floor(rounded/60)+"m "+rounded%60+"s recorded");
  const timeline=$("timeline");timeline.replaceChildren();
  if(!calls.length) timeline.append(node("li","muted",job.status==="queued"?"Waiting for an enabled worker.":"No agent calls recorded."));
  for(const call of calls) {
    const row=node("li","call");
    const dot=node("span","dot "+(["returned","running","error"].includes(call.status)?call.status:""));
    const main=node("div");
    main.append(node("div","call-name",stageName(call.stage)),
      node("div","call-detail",(call.model || "")+" · Round "+(call.round || 1)+" · Attempt "+(call.attempt || 1)));
    row.append(dot,main,node("span","call-time",Number.isFinite(call.elapsed_seconds)?call.elapsed_seconds.toFixed(1)+"s":label(call.status)));
    timeline.append(row);
  }
  const ledger=Array.isArray(report?.question_ledger)?report.question_ledger:[];
  const resolutions=new Map((audit.resolutions || []).map(r=>[r.id,r]));
  const questions=ledger.filter(q=>resolutions.get(q.id)?.status!=="resolved");
  for(const text of [...(audit.open_questions || []),...(consensus.open_questions || [])]){
    if(!questions.some(q=>q.question===text)) questions.push({id:null,question:text});
  }
  const qbox=$("questions");qbox.replaceChildren();
  txt("decision-count",report?questions.length+" open":"");
  for(const question of questions){
    const box=node("article","question"),head=node("div","question-head");
    if(question.id) head.append(node("span","qid",question.id));
    head.append(badge("warn","Open"));box.append(head,node("p","",question.question));
    const resolution=resolutions.get(question.id);
    if(resolution?.evidence){
      const details=node("details");details.append(node("summary","","Audit evidence"),node("p","",resolution.evidence));box.append(details);
    }
    qbox.append(box);
  }
  if(!questions.length) qbox.append(node("p","muted",report?"No open decisions listed in this report.":"Questions appear when the report is saved."));
  txt("question-note",questions.length?"Use Edit original to address these decisions and queue a new review. The current report is retained.":"");
  txt("original",data.original ?? "Original input unavailable.");
  txt("candidate",report?.final_prompt ?? "A final candidate is not available yet.");
  $("copy").disabled=typeof report?.final_prompt!=="string";
  txt("audit-summary",report?("Audit: "+label(audit.verdict)+" · "+(audit.questions_audited ?? 0)+" of "+(audit.questions_total ?? 0)+" IDs audited."):"Waiting for the final report.");
  const votes=$("votes");votes.replaceChildren();
  for(const vote of consensus.votes || []) {
    const item=node("span","vote");item.append(node("span","",stageName(vote.role)+" "),badge(vote.verdict==="pass"?"good":"warn",label(vote.verdict)));votes.append(item);
  }
  txt("audit-feedback",audit.feedback || report?.error || data.report_notice || "");
  const warnings=$("warnings");warnings.replaceChildren();
  for(const warning of [...(audit.audit_warnings || []),...(audit.evidence_warnings || [])]) warnings.append(node("li","",warning));
  txt("report-path",progress.report || "Created when the worker starts.");
}
async function refresh() {
  if(loading) return;
  loading=true;
  try {
    const data=await api("/api/jobs");
    txt("connection","Connected");
    if(view===null){
      if(data.jobs.length) {selected=data.jobs[0].job_id;display("detail");}
      else display("empty");
    }
    renderJobs(data.jobs);
    const id=selected;
    if(view==="detail" && id) {
      const review=await api("/api/jobs/"+id);
      if(selected===id && view==="detail") renderDetail(review);
    }
  } catch(error) {txt("connection","Disconnected");notify(error.message,true);}
  finally {loading=false;}
}
$("new").addEventListener("click",()=>showNew());
$("empty-new").addEventListener("click",()=>showNew());
$("prompt").addEventListener("input",()=>{requestKey=crypto.randomUUID();updateCount();});
$("revise").addEventListener("click",()=>{if(current?.original!==null && current?.original!==undefined)showNew(current.original);});
$("copy").addEventListener("click",async()=>{
  try {await navigator.clipboard.writeText(current.report.final_prompt);notify("Candidate copied.");}
  catch(error){notify("Clipboard unavailable. Select the candidate text and copy it manually.",true);}
});
$("submission").addEventListener("submit",async event=>{
  event.preventDefault();const button=$("submit");button.disabled=true;notify("");
  try {
    const job=await api("/api/jobs",{prompt:$("prompt").value,request_key:requestKey,independent_content:$("authorized").checked});
    requestKey=crypto.randomUUID();await selectJob(job.job_id);notify("Review queued. Start or keep the local worker running.");
  } catch(error){notify(error.message,true);}
  finally{button.disabled=false;}
});
$("cancel").addEventListener("click",async()=>{
  if(!selected) return;
  const id=selected;$("cancel").disabled=true;
  try {await api("/api/jobs/"+id+"/cancel",{});notify("Queued review cancelled.");await refresh();}
  catch(error){notify(error.message,true);}
  finally{$("cancel").disabled=false;}
});
refresh();
setInterval(refresh,2500);
