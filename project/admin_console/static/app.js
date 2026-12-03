import { ViewState, canCancel } from './state.mjs';
const $ = selector => document.querySelector(selector);
const state = new ViewState();
let csrf = '', selectedJob = '', logOffset = 0, cursor = null, graph = null, buildId = null, jobsCursor = null;
let polling = false;
const message = text => { $('#message').textContent = text; };
const pretty = value => JSON.stringify(value, null, 2);
function node(tag, text, className) { const element = document.createElement(tag); if (text !== undefined) element.textContent = text; if (className) element.className = className; return element; }
async function api(path, body) {
  const response = await fetch('/api/v1/' + path, { method: body === undefined ? 'GET' : 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: body === undefined ? undefined : JSON.stringify(body), credentials: 'same-origin' });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || `请求失败 ${response.status}`);
  return value;
}
const guarded = action => async event => { event?.preventDefault(); try { await action(event); } catch (error) { message(error.message); } };
function projectQuery() { if (!state.project) throw new Error('请先登记并选择项目'); return 'project_id=' + encodeURIComponent(state.project); }
function tab(name) { for (const panel of document.querySelectorAll('.tab')) panel.hidden = panel.id !== name; for (const button of document.querySelectorAll('[data-tab]')) { button.removeAttribute('aria-current'); if (button.dataset.tab === name) { button.setAttribute('aria-current', 'page'); $('#page-title').textContent = button.textContent; } } }
for (const button of document.querySelectorAll('[data-tab]')) button.onclick = () => tab(button.dataset.tab);
async function projects() { const data = await api('projects'); $('#project').replaceChildren(node('option', '选择项目')); for (const project of data.items) { const option = node('option', project.name); option.value = project.id; $('#project').append(option); } if (state.project) $('#project').value = state.project; else if (data.items.length) { $('#project').value = data.items[0].id; selectProject(); } }
function selectProject() { state.select($('#project').value); $('#enqueue').disabled = true; $('#checks').replaceChildren(node('p', '运行环境检查后才能构建。')); $('#symbols').replaceChildren(); $('#canvas').replaceChildren(); $('#evidence').textContent = ''; $('#build').textContent = '尚未读取'; $('#log').textContent = ''; selectedJob = ''; logOffset = 0; cursor = null; graph = null; buildId = null; jobsCursor = null; $('#download').disabled = true; $('#more-symbols').hidden = true; $('#jobs').replaceChildren(); }
$('#project').onchange = selectProject;
$('#register').onsubmit = guarded(async () => { const form = new FormData($('#register')); const inputs = String(form.get('sources')).split('\n').map(s=>s.trim()).filter(Boolean).map(path=>({kind:'source_root',path})); for (const [field, kind] of [['vendor','vendor_artifacts'],['codeql','codeql_database']]) { const path=String(form.get(field)).trim(); if(path) inputs.push({kind,path}); } const project=await api('projects',{name:form.get('name'),install_root:form.get('install_root'),inputs}); state.select(project.id); await projects(); selectProject(); message('项目已登记。先检查环境，再启动构建。'); });
$('#preflight').onclick = guarded(async () => { projectQuery(); const ticket=state.ticket(); const result=await api('preflight',{project_id:state.project}); if(!state.accept(ticket)) return; $('#checks').replaceChildren(); for(const check of result.checks) { const row=node('div',undefined,'check'); row.append(node('span',check.name+' · '+check.detail),node('span',check.status,'status')); $('#checks').append(row); } $('#enqueue').disabled=result.blocking; message(result.blocking?'环境检查未通过，请先处理缺失项。':result.degraded?'可以构建，但有能力降级；请检查详情。':'环境检查通过。'); });
$('#enqueue').onclick = guarded(async () => { projectQuery(); const job=await api('jobs',{project_id:state.project}); message('任务已排队：'+job.id); tab('tasks'); await jobs(); });
async function jobs(append=false) {
  if (!state.project) return;
  const ticket=state.ticket(), wasEmpty=state.jobs.size===0;
  const result=await api('jobs?limit=100&'+projectQuery()+(append&&jobsCursor?'&cursor='+jobsCursor:''));
  if(!state.accept(ticket)) return;
  const all=state.mergeJobs(result.items);
  $('#jobs').replaceChildren();
  for(const job of all) {
    const row=node('div',undefined,'job'), summary=node('span',job.id);
    const phase=job.stage?` · ${job.stage.phase}: ${job.stage.state}`:'';
    summary.append(node('small',`${job.status}${phase} · ${job.elapsed_seconds}s`));
    if(job.details.log_truncated) summary.append(node('small','日志已达到持久化上限，后续内容未保存。'));
    const controls=node('div',undefined,'actions'), logs=node('button','查看日志');
    logs.onclick=guarded(async()=>{selectedJob=job.id;logOffset=0;$('#log').textContent='';$('#log-caption').textContent=job.id;await logsRead();});
    const details=node('button','任务详情'); details.onclick=()=>{$('#log-caption').textContent=job.id+' · 状态与验收';selectedJob='';$('#log').textContent=pretty(job);};
    controls.append(logs,details);
    if(canCancel(job.status)){const cancel=node('button','取消任务');cancel.onclick=guarded(async()=>{await api('jobs/'+job.id+'/cancel',{});await jobs();});controls.append(cancel);}
    row.append(summary,controls);$('#jobs').append(row);
  }
  if(append||wasEmpty) jobsCursor=result.next_cursor;
  $('#more-jobs').hidden=!jobsCursor;
}
$('#more-jobs').onclick=guarded(()=>jobs(true));
async function logsRead(){ if(!selectedJob)return; const identity=selectedJob,ticket=state.ticket(); const result=await api('jobs/'+identity+'/logs?offset='+logOffset); if(!state.accept(ticket)||identity!==selectedJob)return; logOffset=result.next_offset; $('#log').textContent=($('#log').textContent+result.text).slice(-200000); }
$('#refresh-build').onclick=guarded(async()=>{const ticket=state.ticket();const result=await api('builds?'+projectQuery());if(state.accept(ticket))$('#build').textContent=pretty(result);});
async function search(append=false){const query=new FormData($('#search')).get('query');const ticket=state.ticket();const result=await api('graph/search?'+projectQuery()+'&q='+encodeURIComponent(query)+(append&&cursor?'&cursor='+encodeURIComponent(cursor):''));if(!state.accept(ticket))return;if(!append)$('#symbols').replaceChildren();if(buildId&&append&&buildId!==result.build_id)throw new Error('构建版本已变化，请重新搜索');buildId=result.build_id;cursor=result.next_cursor;for(const symbol of result.items){const row=node('div',undefined,'symbol');row.append(node('span',symbol.qualified_name||symbol.node_id));const open=node('button','展开关系');open.onclick=guarded(()=>openGraph(symbol.node_id));row.append(open);$('#symbols').append(row);}$('#more-symbols').hidden=!cursor;message(result.items.length?'已读取发布构建 '+buildId:'没有匹配的已解析符号。');}
$('#search').onsubmit=guarded(()=>{state.generation++;cursor=null;buildId=null;return search();});$('#more-symbols').onclick=guarded(()=>search(true));
async function openGraph(root){const ticket=state.ticket();const result=await api('graph/subgraph?'+projectQuery()+'&root='+encodeURIComponent(root)+'&build_id='+encodeURIComponent(buildId));if(!state.accept(ticket))return;graph=result;draw(result);$('#download').disabled=false;}
function draw(data){const svg=$('#canvas');svg.replaceChildren();const nodes=data.nodes.slice(0,80),ids=new Set(nodes.map(n=>n.node_id)),edges=data.edges.filter(e=>ids.has(e.from_node_id)&&ids.has(e.to_node_id)).slice(0,400);const positions=new Map(nodes.map((n,i)=>[n.node_id,{x:500+370*Math.cos(i*2*Math.PI/nodes.length),y:310+240*Math.sin(i*2*Math.PI/nodes.length)}]));const element=(tag,attrs)=>{const el=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs))el.setAttribute(k,v);return el;};for(const edge of edges){const a=positions.get(edge.from_node_id),b=positions.get(edge.to_node_id);const line=element('line',{x1:a.x,y1:a.y,x2:b.x,y2:b.y});const title=element('title',{});title.textContent=edge.edge_type;line.append(title);line.onclick=()=>{$('#evidence').textContent=pretty(edge);};svg.append(line);}for(const item of nodes){const p=positions.get(item.node_id),group=element('g',{class:'node',tabindex:0,role:'button','aria-label':item.qualified_name||item.node_id});group.append(element('circle',{cx:p.x,cy:p.y,r:8}));const label=element('text',{x:p.x+11,y:p.y+4});label.textContent=(item.display_name||item.node_id).slice(0,28);group.append(label);const select=()=>{$('#evidence').textContent=pretty(item);};group.onclick=select;group.onkeydown=event=>{if(event.key==='Enter'||event.key===' ')select();};svg.append(group);}$('#graph-caption').textContent=`构建 ${data.metadata.build_id} · 显示 ${nodes.length}/${data.nodes.length} 节点、${edges.length}/${data.edges.length} 关系${data.metadata.truncated?' · 查询已截断，未加载不代表无关系':''}`;}
$('#download').onclick=()=>{if(!graph)return;const url=URL.createObjectURL(new Blob([pretty(graph)],{type:'application/json'}));const a=node('a');a.href=url;a.download='graph.local.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
async function poll(){if(polling)return;polling=true;try{await jobs();await logsRead();}catch(error){message(error.message);}finally{polling=false;setTimeout(poll,2500);}}
guarded(async()=>{const params=new URLSearchParams(location.hash.slice(1)),token=params.get('token');history.replaceState(null,'',location.pathname);const session=token?await api('session',{token}):await api('session');csrf=session.csrf;await projects();message('已连接本地服务，数据不会上传外部站点。');poll();})();
