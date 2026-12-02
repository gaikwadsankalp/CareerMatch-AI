const $ = id => document.getElementById(id);
const views = {search:"Search", memory:"Preference memory", chat:"Conversation", evaluation:"Evaluation"};
let key = "", conversation = null, savedRemote = null, version = null, busy = false;
const waits = new Map();
const notes = {401:"Your demo identity is unavailable. Start a new identity.",
  403:"This identity is not authorized for that action.",404:"The requested record is unavailable.",
  409:"The request conflicts with existing state.",422:"Check the entered fields and try again.",
  502:"The agent could not validate its response.",503:"The service is currently unavailable.",
  504:"The request timed out. Try again when ready."};
const codes = {provider_data_not_authorized:"Live inference is disabled. No model request was made.",
  feedback_exists:"Feedback was already recorded for this recommendation.",
  conversation_busy:"This conversation already has a turn in progress.",
  unsupported_remote_constraint:"Remote work cannot be verified. Clear this requirement in preference memory."};

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function notice(text = "", error = false) {
  const node = $("notice");
  node.hidden = !text; node.textContent = text; node.dataset.error = String(error);
}
function controls() {
  $("identity").textContent = key ? "New demo identity" : "Start demo identity";
  $("identity-state").textContent = key ? "Demo identity active" : "Anonymous";
  $("mode").options[1].disabled = !key;
  $("pref-fields").disabled = !key || version === null || busy;
  document.querySelectorAll("button").forEach(b => {
    b.disabled = busy || (!key && (b.closest("#chat-form") || b.closest("details")));
  });
}
function clearIdentity() {
  key = ""; conversation = null; version = null; savedRemote = null;
  $("messages").replaceChildren(); $("message").value = ""; $("prefs-form").reset();
  $("version").textContent = "Identity required"; $("clear-remote-wrap").hidden = true;
  $("mode").value = "anonymous"; resetResults(); controls();
}
async function request(path, {method="GET", body, auth=true, bucket="authenticated"} = {}) {
  const remaining = Math.ceil(((waits.get(bucket) || 0) - Date.now()) / 1000);
  if (remaining > 0) throw new Error("Rate limit reached. Try again in " + remaining + " seconds.");
  const headers = {};
  if (auth && key) headers.Authorization = "Bearer " + key;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {method, headers, cache:"no-store", credentials:"omit",
    body:body === undefined ? undefined : JSON.stringify(body)});
  if (response.ok) return response.json();
  const detail = await response.json().catch(() => ({}));
  if (response.status === 429) {
    const delay = Math.max(1, Number(response.headers.get("Retry-After")) || 60);
    waits.set(bucket, Date.now() + delay * 1000);
    throw new Error("Rate limit reached. Try again in " + delay + " seconds.");
  }
  if (response.status === 401 && auth) clearIdentity();
  throw new Error(codes[detail.detail?.code] || notes[response.status] || "The request could not be completed.");
}
async function action(work) {
  if (busy) return;
  busy = true; controls(); notice();
  try { await work(); }
  catch (error) { notice(error instanceof TypeError ? "Connection unavailable. Try again when ready." : error.message, true); }
  finally { busy = false; controls(); }
}
function resetResults(message="Search to see matching postings.") {
  $("results").replaceChildren(element("p",message,"empty")); $("count").textContent="";
}
function lines(id) { return $(id).value.split("\n").map(s=>s.trim()).filter(Boolean); }
function terms(id) {
  return lines(id).map(line => {
    const index = line.indexOf("=");
    if(index < 1 || !line.slice(index+1).trim()) throw new Error("Use field=value for each preference term.");
    return {field:line.slice(0,index).trim(),value:line.slice(index+1).trim()};
  });
}
function showPreferences(snap) {
  version = snap.version;
  const p = snap.preferences;
  for (const id of ["roles","locations","must_have_skills"]) $(id).value = p[id].join("\n");
  for (const id of ["dealbreakers","nice_to_have"]) $(id).value = p[id].map(t=>t.field+"="+t.value).join("\n");
  $("min_salary").value = p.min_salary ?? "";
  savedRemote = p.remote; $("clear-remote-wrap").hidden = savedRemote === null; $("clear-remote").checked=false;
  $("version").textContent = "Persisted version " + version;
}
$("identity").onclick = () => action(async () => {
  if (key && !window.confirm("Start a new identity? This tab will lose access to the current identity.")) return;
  const created = await request("/v1/users",{method:"POST",auth:false,bucket:"provision"});
  clearIdentity(); key = created.api_key; $("mode").value="personalized";
  waits.delete("authenticated"); waits.delete("chat"); controls();
  showPreferences(await request("/v1/preferences"));
  notice("Demo identity ready. Reloading this page clears its key.");
});
$("prefs-form").onsubmit = event => { event.preventDefault(); action(async () => {
  const body={roles:lines("roles"),locations:lines("locations"),must_have_skills:lines("must_have_skills"),
    dealbreakers:terms("dealbreakers"),nice_to_have:terms("nice_to_have"),
    min_salary:$("min_salary").value === "" ? null : Number($("min_salary").value),
    remote:$("clear-remote").checked ? null : savedRemote};
  showPreferences(await request("/v1/preferences",{method:"PUT",body}));
  resetResults("Preferences changed. Search again for current recommendations."); notice("Preferences saved.");
});};
function feedback(id) {
  const box=element("details"), summary=element("summary","Rate this recommendation");
  const label=element("label","Optional note"), input=element("input"); input.maxLength=500;
  label.append(input); box.append(summary,label);
  for (const [caption,rating] of [["Helpful",1],["Not helpful",-1]]) {
    const button=element("button",caption);button.type="button";box.append(button);
    button.onclick=()=>action(async()=>{
      await request("/v1/feedback",{method:"POST",body:{match_event_id:id,rating,note:input.value.trim()||null}});
      box.replaceWith(element("p","Feedback saved · "+caption,"hint"));notice("Feedback saved.");
    });
  }
  return box;
}
const money=new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",maximumFractionDigits:0});
function jobCard(job,index) {
  const card=element("article",undefined,"card"), head=element("div",undefined,"card-head");
  const title=element("div"); title.append(element("div","Rank "+(job.rank ?? index+1),"rank"),element("h3",job.title));
  const personalized = job.personalized_score != null;
  const score=personalized ? job.personalized_score : job.score;
  head.append(title,element("span",(personalized?"Fit ":"RRF ")+score.toFixed(personalized?3:4),"score"));
  card.append(head);
  const details=[job.company,job.location,job.work_type].filter(Boolean);
  if(job.salary_min!=null && job.salary_max!=null) details.push(money.format(job.salary_min)+"–"+money.format(job.salary_max)+" / yr");
  else if(job.salary_min!=null) details.push("From "+money.format(job.salary_min)+" / yr");
  else if(job.salary_max!=null) details.push("Up to "+money.format(job.salary_max)+" / yr");
  if(details.length) card.append(element("p",details.join("  ·  "),"meta"));
  if(job.skills?.length) {const tags=element("div",undefined,"skills");job.skills.forEach(s=>tags.append(element("span",s)));card.append(tags);}
  if(job.reason) card.append(element("p",job.reason,"reason"));
  for(const q of job.evidence || []) { const quote=element("blockquote","“"+q.quote+"”");quote.append(element("cite","Source · Job "+q.source));card.append(quote); }
  if(key && job.match_event_id) card.append(feedback(job.match_event_id));
  return card;
}
async function search() {
  const personalized=$("mode").value==="personalized";
  const filters={};
  if($("location").value.trim()) filters.location=$("location").value.trim();
  if($("work").value) filters.work_type=$("work").value;
  resetResults("Searching the local index…");
  try {
    const data=await request("/v1/search",{method:"POST",auth:personalized,bucket:personalized?"authenticated":"anonymous",
      body:{query:$("query").value.trim(),limit:10,use_preferences:personalized,record_matches:personalized,filters}});
    if(!data.results.length){resetResults("No postings matched. Try a broader query or fewer filters.");return;}
    $("results").replaceChildren(...data.results.map(jobCard));$("count").textContent=data.results.length+" returned";
  } catch(error) {resetResults("Search could not be completed.");throw error;}
}
$("search-form").onsubmit=e=>{e.preventDefault();action(search);};
$("mode").onchange=()=>resetResults();
$("chat-form").onsubmit=e=>{e.preventDefault();action(async()=>{
  const message=$("message").value.trim();
  const r=await request("/v1/chat",{method:"POST",bucket:"chat",body:{message,conversation_id:conversation}});
  conversation=r.conversation_id;$("messages").append(element("p","You · "+message),element("p","Agent · "+r.reply));
  $("message").value="";
});};
$("fresh-chat").onclick=()=>{conversation=null;$("messages").replaceChildren();$("message").value="";notice();};
function route() {
  const id=Object.hasOwn(views,location.hash.slice(1)) ? location.hash.slice(1) : "search";
  notice();
  for (const view of Object.keys(views)) $(view).hidden=view!==id;
  document.querySelectorAll("nav a").forEach(a=>{if(a.dataset.view===id)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");});
  $("crumb").textContent=views[id];document.title="CareerMatch AI · "+views[id];window.scrollTo(0,0);
  if(id==="memory" && key && !busy) action(async()=>showPreferences(await request("/v1/preferences")));
}
window.addEventListener("hashchange",route); route(); controls();
async function initialize() {
  const data=await request("/demo/evaluation",{auth:false,bucket:"static"});
  const s=data.synthetic,a=data.agent;
  $("eval-cases").textContent=s.corpus.jobs+" fictional postings · "+s.evaluated+" scored ranking cases · "+(s.cases-s.evaluated)+" behavioral cases";
  const names={full_text:"Full text",semantic:"Semantic vector",hybrid_rrf:"Hybrid RRF",personalized:"Personalized hybrid"};
  Object.entries(s.scores).forEach(([method,values])=>{const tr=element("tr");tr.append(element("td",names[method]));for(const k of ["Recall@5","Recall@10","nDCG@5","nDCG@10"])tr.append(element("td",values[k].toFixed(4)));$("eval-table").append(tr);});
  for(const [value,tag] of [[a.completed+"/"+a.turns,"Turn expectations"],[(a.matches-a.invalid_ids)+"/"+a.matches,"Valid candidate IDs"],[(a.quotes-a.bad_quotes)+"/"+a.quotes,"Exact source quotes"],[a.hard_violations,"Hard violations"]]){
    const cell=element("div");cell.append(element("strong",value),document.createTextNode(tag));$("agent-metrics").append(cell);
  }
  const corpus=await request("/demo/corpus",{auth:false,bucket:"static"});
  if(corpus.synthetic){$("corpus").textContent="Synthetic demo corpus";$("source-note").textContent="Demo results use fictional postings. Historical postings are not verified current vacancies.";
    if(!$("search").hidden) await search();}
}
action(initialize);
