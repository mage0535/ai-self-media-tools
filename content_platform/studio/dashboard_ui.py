"""Studio's dependency-free, same-origin web console. Dynamic values are text nodes."""
from __future__ import annotations

from .. import __version__ as release_version
from . import __version__

_STYLE = """
:root{--ink:#183632;--sub:#576d68;--line:#dbe5df;--green:#006653;--mint:#c6f3d9;--paper:#f5f7f4;
font:15px/1.65 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink);background:var(--paper)}
*{box-sizing:border-box}body,h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,3.5vw,34px);letter-spacing:-.04em;line-height:1.35}
h2{font-size:17px;margin-bottom:14px}h3{font-size:15px}small,.dim{color:var(--sub);font-size:13px}
button,input,select,textarea{font:inherit;color:inherit;border:1px solid #c6d6ce;background:white;border-radius:9px;padding:9px 14px}
textarea{display:block;width:100%;resize:vertical;margin:8px 0 12px}input,select{max-width:100%;min-width:0}
button{cursor:pointer;font-size:14px;font-weight:600;transition:background .15s}button:hover{background:#e4f3ea}
button:disabled{opacity:.5;cursor:wait}.primary{background:var(--green);color:white;border-color:transparent}.primary:hover{background:#124c42}
:focus-visible{outline:3px solid #45af8a;outline-offset:3px}a{color:var(--green);text-underline-offset:3px}
header,.row,.spread,.brand,.cell{display:flex;align-items:center;gap:12px;flex-wrap:wrap}header,.spread{justify-content:space-between}
header{padding:20px clamp(18px,5vw,64px);background:#0e3530;color:white}.brand{font-weight:700;font-size:20px;letter-spacing:.02em}
.brand b{font-size:11px;font-weight:500;letter-spacing:.12em;text-transform:uppercase;color:#a5d9c8}
.mark{width:32px;height:32px;display:grid;grid-template-columns:1fr 1fr;gap:3px;transform:rotate(-9deg)}
.mark i{background:#b1f2c9;border-radius:9px 9px 2px 9px}.mark i:nth-child(2),.mark i:nth-child(3){background:#62bc9e;transform:rotate(90deg)}
header button{background:transparent;color:#e0f4e8;border-color:#577670;padding:6px 13px}
header button:hover,header button[aria-current=true]{background:var(--mint);color:var(--ink);border-color:transparent}
nav{display:flex;gap:5px;flex-wrap:wrap}nav button{border-color:transparent}
main{width:min(1230px,92%);margin:35px auto 70px}main>.spread{margin-bottom:24px}
.eyebrow{font-weight:700;letter-spacing:.14em;font-size:11px;color:var(--green);margin-bottom:6px}
section,.box,dialog,.login{background:white;border:1px solid var(--line);border-radius:17px;padding:22px;min-width:0;
box-shadow:0 4px 16px #113a3004}section,.grid,.stats,.notice{margin:16px 0}
section>:last-child,.box>:last-child{margin-bottom:0}.grid,.stats,.shelf,.form{display:grid;gap:16px}
.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.stats{grid-template-columns:repeat(4,minmax(0,1fr))}
.shelf{grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr))}.form{grid-template-columns:repeat(auto-fit,minmax(min(145px,100%),1fr))}
.form label{display:grid;gap:5px}.stat strong{display:block;font-weight:600;font-size:clamp(22px,2.5vw,32px);letter-spacing:-.03em;overflow-wrap:anywhere}
.stat:first-child{background:#16493e;color:#f3fff7;border:0}.stat:first-child small{color:#bcdbd1}
.cell{padding:10px 0;justify-content:space-between;border-bottom:1px solid var(--line)}.cell:last-child{border:0}
.tag{display:inline-block;padding:3px 10px;border-radius:20px;font-size:12px;font-weight:600;background:#edf2f0;color:#4c625d}
.good{background:#e0f5e7;color:#00644e}.warn{background:#fff0d7;color:#8a4c00}.bad{background:#feeee9;color:#9c311e}
.notice{padding:14px;border-radius:10px}.empty{padding:24px;text-align:center;color:var(--sub);background:#f5f8f5;border-radius:10px}
.scroll{overflow:auto;max-height:510px}table{border-collapse:collapse;width:100%;text-align:left;font-size:14px}
th,td{padding:12px;border-bottom:1px solid var(--line);vertical-align:middle;white-space:nowrap;font-variant-numeric:tabular-nums}
th{position:sticky;top:0;font-size:12px;color:var(--sub);background:#f4f8f5;z-index:1}td:first-child{white-space:normal;min-width:86px;overflow-wrap:anywhere}
figure{margin:0}svg{display:block;width:100%;min-height:82px;max-height:165px}figcaption{font-size:12px;color:var(--sub)}
details{margin:12px 0;border-top:1px solid var(--line);padding-top:12px}summary{cursor:pointer;font-weight:600}
#workflow-jobs .scroll{max-height:330px;margin-top:8px}
#workflow-jobs .dim{overflow-wrap:anywhere}
#workflow-jobs td:last-child{white-space:normal;min-width:180px}
#workflow-jobs summary{margin-bottom:10px}
.cover{width:82px;max-height:110px;border-radius:8px;object-fit:cover;border:1px solid var(--line)}.work{align-items:start;flex-wrap:nowrap}.work div{min-width:0}
pre,.path,.work h3{overflow-wrap:anywhere;white-space:pre-wrap}pre{font:inherit;font-size:14px;background:var(--paper);padding:13px;border-radius:9px;max-height:320px;overflow:auto}
#gpu-overview h2{margin:0}.gpu-stats{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;
margin:16px 0 8px;background:var(--paper);padding:14px;border-radius:12px}
.gpu-stats dt{color:var(--sub);font-size:13px}.gpu-stats dd{margin:0;font-weight:650;font-size:19px;
overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
#gpu-month .gpu-stats{grid-template-columns:2fr 1fr 1fr}
#delivery-list .gpu-stats{grid-template-columns:repeat(2,minmax(0,1fr));margin:10px 0}
#delivery-list .gpu-stats dd{font-size:16px}.gpu-stats div:last-child dd{color:var(--green)}
@media(max-width:740px){.gpu-stats,#gpu-month .gpu-stats{grid-template-columns:repeat(2,minmax(0,1fr))}
#gpu-month .gpu-stats div:first-child{grid-column:1/-1}}
.delivery-filters h2,.summary-strip h2{margin:0}
.delivery-filters .dates{padding-bottom:16px;margin:12px 0 16px;border-bottom:1px solid var(--line)}
.dates label,.history-switch{display:flex;gap:7px;align-items:center;color:var(--sub);font-size:14px}
.dates input,.dates button{padding:6px 11px}.dates input{color:var(--ink);font-variant-numeric:tabular-nums}
.history-switch{cursor:pointer;color:var(--ink);font-weight:600}
.history-switch input{width:19px;height:19px;accent-color:var(--green);margin:0}
.delivery-filters button{transition:none}
.delivery-filters [aria-pressed=true]{background:var(--green);border-color:var(--green);color:white}
.platforms{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:8px;margin-top:14px}
.platforms button{border-radius:24px;padding:8px 4px;font-size:13px;overflow-wrap:anywhere}
.summary-strip{background:#e9f6ef;border-color:#c6e5d4}
.summary-strip dl{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:12px;margin:15px 0 0}
.summary-strip dt{font-size:13px;color:#3c675c}.summary-strip dd{margin:0;font-size:21px;font-weight:650;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
#delivery-list{margin-top:14px}#delivery-list .empty{grid-column:1/-1}
#delivery-list .box{display:flex;flex-direction:column;gap:12px}
#delivery-list .row{gap:8px}#delivery-list details{margin:0}#delivery-list .options{margin-top:auto}
#delivery-list .cover{flex:none}.cover-placeholder{display:grid;place-items:center;min-height:82px;text-align:center;
font-size:13px;line-height:1.35;font-weight:700;background:#eff3f4;color:#466066;padding:6px;overflow-wrap:anywhere}
.cover-placeholder[data-account=juejin]{background:#e3efff;color:#1857b8}
.cover-placeholder[data-account=zhihu]{background:#def2fe;color:#11609a}
.cover-placeholder[data-account=wechat]{background:#dbf5e6;color:#136543}
.cover-placeholder[data-account=xiaohongshu]{background:#ffe8eb;color:#ae2748}
.cover-placeholder[data-account=douyin_ai]{background:#252e3e;color:#88f2df}
.cover-placeholder[data-account=douyin_pet]{background:#fff1d9;color:#7c4911}
.cover-placeholder[data-account=shipinhao]{background:#ffe7d7;color:#9d420d}
.cover-placeholder[data-account=kuaishou]{background:#ffdfca;color:#963013}
.cover-placeholder[data-account=bilibili]{background:#ffe6f2;color:#a43169}
.cover-placeholder[data-account=youtube_shorts]{background:#fbe4e4;color:#b12626}
.cover-placeholder[data-account=tiktok]{background:#27213b;color:#ffb5e6}
#delivery-list img.cover{opacity:0}#delivery-list img.cover.loaded{opacity:1}
@media(max-width:1100px){.platforms{grid-template-columns:repeat(4,minmax(0,1fr))}
.summary-strip dl{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:740px){.platforms{grid-template-columns:repeat(3,minmax(0,1fr))}
.dates .row{gap:6px}.dates input{padding:6px;font-size:13px}}
@media(max-width:560px){.platforms,.summary-strip dl{grid-template-columns:repeat(2,minmax(0,1fr))}
.dates .row{display:grid;grid-template-columns:1fr 1fr;width:100%}.dates label{display:grid;gap:3px;min-width:0}.dates input{width:100%}}
@media(min-width:360px) and (max-width:560px){.dates .row:first-child{grid-template-columns:repeat(4,1fr)}
.dates button{padding:8px 3px}}
dialog{width:min(580px,94vw);max-height:88vh;overflow:auto;color:var(--ink)}dialog::backdrop{background:#11382e64}
#toast{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);background:#103d32;color:white;border-radius:12px;padding:11px 18px;
max-width:92vw;z-index:2}#toast:empty{display:none}.login{width:min(420px,92%);padding:32px;margin:12vh auto}.login input,.login button{display:block;width:100%;margin:12px 0}
@media(max-width:880px){nav{order:3;width:100%;overflow:auto;flex-wrap:nowrap}nav button{flex-shrink:0}header{gap:14px;padding:16px}
.grid{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}main{margin-top:24px}}
@media(max-width:500px){section,.box{padding:16px}.grid,.stats,.shelf,.form{gap:10px}header .brand b{display:none}
main>.spread{margin-bottom:15px}.form{grid-template-columns:1fr}button{padding:9px 12px}.cell{gap:6px}}
"""
_BRAND = f"""<div class="brand"><span class="mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
自媒体工坊 <b>AI Self-Media Tools v{release_version} · Studio / {__version__}</b></div>"""
_LOGIN = """
<form class="login" id="access">
<div class="eyebrow">STUDIO · 工作空间</div>
<h1>登录管理台</h1><p class="dim">使用工作室访问凭据建立临时会话。</p>
<label>访问凭据<input type="password" id="accessKey" required autocomplete="off" autofocus></label>
<button class="primary">进入管理台</button><p role="alert" class="dim" id="message"></p></form>"""
_LOGIN_SCRIPT = """
document.querySelector('#access').onsubmit=async event=>{
 event.preventDefault();
 const field=document.querySelector('#accessKey'), button=event.target.querySelector('button');
 button.disabled=true;
 try{
   const response=await fetch('/api/dashboard/login',{method:'POST',headers:{Authorization:'Bearer '+field.value.trim()}});
   field.value='';
   if(!response.ok) throw Error();
   location.replace('/dashboard');
 }catch{document.querySelector('#message').textContent='登录失败，请检查凭据和服务状态。';field.focus()}
 finally{button.disabled=false}
};
"""
_SHELL = """<nav aria-label="工作区"></nav><button id="logout">退出</button></header>
<main><div class="spread"><div><div id="date" class="eyebrow"></div><h1></h1></div>
<div class="row"><button id="refresh">刷新</button><button class="primary" id="today">今日按策略执行</button></div></div>
<div id="content" aria-live="polite"></div></main>
<dialog aria-labelledby="dialogTitle"><h2 id="dialogTitle"></h2><div id="dialogContent"></div></dialog>
<div id="toast" role="status"></div>"""
_SCRIPT = r"""
'use strict';
const $=s=>document.querySelector(s), root=$('#content'), modal=$('dialog');
const panels={overview:'总览与健康',deliveries:'作品交付',metrics:'数据飞轮',strategy:'每周策略',audit:'任务与审计'};
const clients={hermes:'Hermes · 主端','relay-hermes':'Hermes · 转发端',openmausbot:'OpenMausBot'};
const actions={today:'今日按策略执行',all:'全平台执行',review:'立即周复盘',sync_metrics:'刷新指标'};
const platforms={juejin:'掘金',zhihu:'知乎',wechat:'公众号',xiaohongshu:'小红书',douyin_ai:'抖音 · AI',
 douyin_pet:'抖音 · 萌宠',shipinhao:'视频号',kuaishou:'快手',bilibili:'哔哩哔哩',youtube_shorts:'YouTube Shorts',tiktok:'TikTok'};
const statuses={cancelling:'取消中',cancelled:'已取消',partial:'部分交付',reconcile_required:'待对账',queued:'排队中',running:'进行中',succeeded:'已完成',failed:'失败',interrupted:'中断待核对',
 retired:'已移出',superseded:'已替换',draft_saved:'已存草稿',manual_pack_ready:'手工包就绪',verified:'已核验',unverified:'未核验',not_ready:'未就绪',local:'仅本地',pending:'待同步',blocked:'已拦截',published:'已标记发布',draft_packet_ready:'本地待传',ready:'就绪'};
const pillars={enterprise_admin_ai:'职场提效',manufacturing_ai:'生活实测',opensource_automation:'AI 工具',douyin_pet:'萌宠观察'};
const gateNames={enterprise_pii:'隐私保护',anti_slop:'内容质量',platform_compliance:'平台合规',ai_compliance:'AI 标识',pet_safety:'宠物安全'};
let current='overview', generation=0, poll, toastTimer;
function el(tag,cls,...children){const node=document.createElement(tag);if(cls)node.className=cls;node.append(...children);return node}
const text=v=>String(v??'—'), lab=v=>platforms[v]||pillars[v]||statuses[v]||text(v);
const dim=v=>el('small','dim',text(v)), num=v=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:6});
const tag=(v,t='')=>el('span','tag '+t,text(v)), row=(...v)=>el('div','row',...v), box=(...v)=>el('div','box',...v);
const grid=(...v)=>el('div','grid',...v), section=(title,...v)=>el('section','',el('h2','',title),...v);
const cell=(k,v)=>el('div','cell',k,v), empty=(msg='暂无记录')=>el('p','empty',msg);
const stat=(k,v,h)=>el('div','box stat',dim(k),el('strong','',v),dim(h));
const details=(name,...v)=>el('details','',el('summary','',name),...v);
const time=v=>v?new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'尚未连接';
function toast(message){$('#toast').textContent=message;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').textContent='',4800)}
function button(label,fn,primary=false){
 const b=el('button',primary?'primary':'',label);
 b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){if(modal.open)$('#dialogContent').append(el('p','notice bad',e.message));else toast(e.message)}
 finally{b.disabled=false}};return b
}
function table(heads,rows){
 if(!rows.length)return empty();
 const tr=(vals,tag)=>el('tr','',...vals.map(v=>el(tag,'',v instanceof Node?v:text(v))));
 return el('div','scroll',el('table','',el('thead','',tr(heads,'th')),el('tbody','',...rows.map(r=>tr(r,'td')))))
}
async function api(path,body){
 const opt=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Studio-Request':'dashboard'},body:JSON.stringify(body)};
 const resp=await fetch('/api/dashboard/'+path,opt);
 if(resp.status===401){location.replace('/dashboard');throw Error('会话已过期')}
 if(!resp.ok)throw Error(({409:'策略已更新，请刷新后再编辑',400:'请检查输入内容和格式',403:'操作受策略限制',503:'服务繁忙，请稍后重试'})[resp.status]||'请求失败，请刷新后核对状态');
 return resp.json()
}
function chart(rows,key,caption){
 const points=rows.filter(r=>r[key]!=null&&Number.isFinite(Number(r[key])));if(!points.length)return empty('数据积累后显示趋势');
 const max=Math.max(...points.map(p=>+p[key]));
 const svg=(tag,props)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(props))n.setAttribute(k,v);return n};
 const g=svg('svg',{viewBox:'0 0 480 128',role:'img','aria-label':caption});
 for(const y of [12,46,80,114])g.append(svg('line',{x1:8,x2:472,y1:y,y2:y,stroke:'#dbe5df'}));
 const xy=points.map((p,i)=>[points.length>1?8+i*464/(points.length-1):240,114-p[key]*100/(max||1)]);
 g.append(svg('polyline',{points:xy.join(' '),fill:'none',stroke:'#007760','stroke-width':3}));
 xy.forEach(([cx,cy],i)=>{const c=svg('circle',{cx,cy,r:4,fill:'#007760'}),t=svg('title',{});t.textContent=points[i].date+' · '+num(points[i][key]);c.append(t);g.append(c)});
 return el('figure','',g,el('figcaption','spread',points[0].date+' — '+points.at(-1).date,caption+'峰值 '+num(max)))
}
function dialog(name,...items){$('#dialogTitle').textContent=name;$('#dialogContent').replaceChildren(...items);modal.showModal()}
function controls(label,fn){return row(button('取消',()=>modal.close()),button(label,fn,true))}
function trigger(action){
 const delivery=['today','all'].includes(action);
 dialog(actions[action],el('p','notice warn',delivery?'将实际生成作品、写入草稿箱并同步手工包。不会公开发布。':
 action==='review'?'将生成并立即应用新一版周策略。':'将拉取或导入可用指标，保留已有记录。',),
 controls('确认执行',async()=>{await api('jobs',{action});modal.close();await load('audit')}))
}

const gpuBackends={remotion_demo:'内容演示',digital_24g_wan22:'Wan 2.2 动态',digital_24g_t2i:'GPU 生图',v42_fallback:'4.2 备用渲染'};
const gpuReason={off:'算力卡已停用',budget:'未分配算力预算',not_configured:'算力卡尚未配置',
 unknown_gpu_owner:'无法确认显卡占用方',comfy_render_failed:'推理任务执行失败',
 unsupported_comfy_version:'推理服务版本不兼容',comfy_prompt_rejected:'推理请求被拒绝',
 comfy_history_transport:'原任务进度查询中断',comfy_history_timeout:'原任务进度查询超时',
 comfy_view_transport:'原文件下载中断',comfy_view_timeout:'原文件下载超时',
 comfy_history_mismatch:'查询结果与原任务编号不符',comfy_transport_failed:'推理服务连接中断',
 avatar_busy_or_unknown:'数字人正在使用或状态未知',lock_busy:'算力卡正忙',foreign_lease:'其他任务持有租约',
 startup_timeout:'算力卡启动超时',gpu_budget_or_lease:'预算用尽或租约中止',heartbeat_interrupted:'租约续期中断',
 control_preflight:'共享算力预检未通过',motion_review_failed:'动态镜头未通过审片',
 motion_rejected:'动态镜头未通过审片',motion_unavailable:'动态镜头生成未完成',
 gpu_batch_timeout_capped:'达到单批算力时长上限',disk_low:'算力卡可用空间不足 5 GiB',
 admission_busy:'数字人或其他批次正在使用显卡',admission_lost:'已失去显卡独占权限',
 gpu_cleanup_failed:'算力卡临时文件清理失败',control_release:'算力卡释放状态待确认',
 gpu_budget_exhausted:'剩余时间不足，已保留清理时间',keyframe_pose_rejected:'起始姿态未通过',
 t2i_unavailable:'GPU 生图不可用',comfy_cancel_unconfirmed:'尚未确认推理任务已取消'};
const gpuNote='按分摊工作时长估算，每小时 ¥2.37，不含空闲关机等待。实际费用以云账单为准。';
function gpuStats(data){
 const amounts=el('dl','gpu-stats');
 for(const [key,label,unit] of [['gpu_images_count','GPU 生图',' 张'],['i2v_shots_count','动态镜头',' 个'],
     ['vlm_motion_score','三帧审片最低分',' / 10'],['gpu_elapsed_s','分摊工作时长',' 秒'],['gpu_cost_cny','算力费用估算','']]){
  const v=data[key],value=!Number.isFinite(v)?'—':key==='gpu_cost_cny'?'¥'+num(v):num(v)+unit;
  const number=el('dd','',value);number.dataset.gpu=key;
  amounts.append(el('div','',el('dt','',label),number))
 }
 return amounts
}
function gpuMonth(data){
 const panel=section('本月 GPU 算力');
 panel.id='gpu-month';
 if(!data){panel.append(dim('暂无开关机记录。'));return panel}
 const hints={pending:'有开机记录尚未确认关机，暂未计入。',invalid:'开关机记录异常，费用待核对。',unavailable:'暂无可用的开关机记录。'};
 const seconds=Math.round(data.uptime_s);
 const clock=Number.isFinite(data.uptime_s)?
  [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(v=>String(v).padStart(2,'0')).join(':'):'—';
 const cost=Number.isFinite(data.gpu_cost_cny)?'¥'+num(data.gpu_cost_cny):'—';
 const shots=Number.isFinite(data.i2v_shots_count)?num(data.i2v_shots_count)+' 个':'待核对';
 const amounts=el('dl','gpu-stats');
 for(const [key,label,value] of [['uptime_s','累计开机时长（时分秒）',clock],
  ['i2v_shots_count','动态镜头总数',shots],['gpu_cost_cny','算力费用估算',cost]]){
  const number=el('dd','',value);number.dataset.gpu=key;
  amounts.append(el('div','',el('dt','',label),number))
 }
 if(hints[data.billing_status])panel.append(tag(hints[data.billing_status],'warn'));
 panel.append(amounts,dim(data.month+' · 北京时间。按已确认的开关机记录估算，含空闲等待，每小时 ¥2.37。实际费用以云账单为准。镜头按本月核验交付统计，含已移出的作品。'));
 return panel
}

function gpuOverview(data){
 const title=el('h2','','渲染与算力 · 近 24 小时'),panel=el('section');
 panel.id='gpu-overview';
 if(!data){panel.append(title,dim('暂无带算力记录的已核验交付。'));return panel}
 const counts=Object.entries(gpuBackends).map(([key,name])=>tag(name+' · '+num(data.backend_counts[key]),
     key==='v42_fallback'&&data.backend_counts[key]?'warn':''));
 panel.append(el('div','spread',title,row(...counts)),gpuStats(data),dim('仅统计带算力记录的已核验交付。'+gpuNote));
 return panel
}

function overview(data){
 const w=data.wechat, cookie=data.cookie_check;
 const chips=data.clients.map(c=>cell(clients[c.client],tag(time(c.last_seen),c.last_seen?'good':'')));
 const auths=cookie.items.map(i=>cell(lab(i.platform),tag(num(i.days_left)+' 天',i.days_left<7?'warn':'good')));
 return [
  el('div','stats',stat('近期任务通过率',data.success_rate==null?'—':data.success_rate+'%', '近 7 天 · '+data.completed_7d+' / '+data.total_7d),
   stat('已存草稿',num(data.drafts_24h),'近 24 小时 · 仅草稿箱'),stat('模型用量',num(data.tokens_24h),'近 24 小时 · Token'),
   stat('模型费用',data.cost_usd_24h==null?'未计价':'$'+num(data.cost_usd_24h),'近 24 小时 · 美元')),
  gpuMonth(data.gpu_month),
  gpuOverview(data.gpu_24h),
  grid(box(el('h2','','三端最近访问'),...chips,dim('仅显示最近通过认证的请求时间，不代表持续在线。')),
       box(el('h2','','授权与到期提醒'),cell('公众号',tag(!w.checked?'未检查':w.ok?'正常 · '+w.expires_in+' 秒':
        w.errcode===40164?'待配置白名单':'异常 · '+(w.errcode||'请求失败'),!w.checked?'':w.ok?'good':'warn')),
        ...(auths.length?auths:[dim(cookie.checked?'暂无可计算的到期日':'未配置登录状态快照')]))),
  grid(box(el('h2','','模型调用 · 近 30 天'),chart(data.finops,'calls','调用次数')),
       box(el('h2','','费用趋势 · 美元'),chart(data.finops,'cost_usd','费用'),dim('仅统计有完整计价记录的日期。'))),
  section('每日用量与费用',table(['日期','模型调用','Token','美元'],[...data.finops].reverse().map(x=>[x.date,x.calls,num(x.tokens),x.cost_usd==null?'未计价':num(x.cost_usd)])))
 ]
}
function metricsForm(item){
 const fields=[['views','曝光'],['likes','点赞'],['saves','收藏'],['completion_rate','完播率（%）']];
 const form=el('div','form'),values={};
 for(const [key,title] of fields){
  const f=el('input');f.type='number';f.min='0';f.placeholder='可留空';if(key==='completion_rate'){f.max='100';f.step='.01'}
  form.append(el('label','',title,f));values[key]=f
 }
 const published=item.published||item.status==='published';
 dialog(published?'更新指标':'确认已在平台发布',el('p','notice warn','仅记录 '+lab(item.platform)+' 的发布状态和指标，不向平台发送内容。'),
  el('h3','',item.title),form,el('br'),controls(published?'保存指标':'标记已发布',async()=>{
   const metrics={};
   for(const [key,f] of Object.entries(values)){if(!f.reportValidity())return;if(f.value!=='')metrics[key]=Number(f.value)}
   const data={job_id:item.job_id,platform:item.platform};
   if(Object.keys(metrics).length) data.metrics=metrics;
   if(published&&!data.metrics)throw Error('请填写指标');
   const r=await api('published',data);
   if(r.ok===false)throw Error('未能记录，请核对作品状态');
   modal.close();await load('deliveries');toast('已记录')
  }))
}
const deliveryState={range:'all',start:'',end:'',history:false,platform:'all'};
// A burst of full-grid requests can starve the shared dashboard and MCP server.
const covers=new WeakMap(),pendingCovers=new Set();
let loadingCovers=0;
function pumpCovers(){
 for(const img of pendingCovers){
  if(loadingCovers>=2)return;
  pendingCovers.delete(img);
  if(!img.isConnected||img.hasAttribute('src'))continue;
  coverObserver.unobserve(img);loadingCovers++;
  img.src=img.dataset.preview
 }
}
const coverObserver=new IntersectionObserver(entries=>{
 for(const {target,isIntersecting} of entries){
  if(isIntersecting)pendingCovers.add(target);else pendingCovers.delete(target)
 }
 pumpCovers()
},{rootMargin:'400px'});
function resetCovers(){coverObserver.disconnect();pendingCovers.clear()}
function coverImage(item,placeholder){
 if(!covers.has(item)){
  const img=el('img','cover');img.alt='作品封面';
  img.dataset.preview='/api/dashboard/thumbnail/'+encodeURIComponent(item.job_id)+'/'+encodeURIComponent(item.platform);
  img.onload=img.onerror=event=>{
   if(event.type==='load')img.classList.add('loaded');
   else{item.has_cover=false;img.replaceWith(placeholder)}
   loadingCovers--;pumpCovers()
  };
  covers.set(item,img)
 }
 const img=covers.get(item);
 if(!img.hasAttribute('src'))coverObserver.observe(img);
 return img
}
const looks={ai_chat_demo:'AI 对话演示',warm_journal:'暖光手账',light_magazine_split:'职场杂志分屏',
 street_bold_sticker:'生活大字贴纸',bili_explainer:'横屏知识讲解',yt_clean_tech:'极简科技',tiktok_kinetic_pop:'逐词弹跳'};
function deliveryCard(item){
 const card=box();card.dataset.jobId=item.job_id;
 const title=el('div','',dim(lab(item.platform)+' · '+(item.created_day||'日期未知')),el('h3','',item.title||'未命名作品'));
 const heading=row(title);heading.classList.add('work');
 const placeholder=el('span','cover cover-placeholder',lab(item.platform));
 placeholder.dataset.account=item.platform;placeholder.setAttribute('aria-hidden','true');
 heading.prepend(item.has_cover&&item.job_id&&item.platform?coverImage(item,placeholder):placeholder);
 const tags=row(tag(item.published?'已标记发布':lab(item.status)),tag('归档 · '+lab(item.archive_status),['verified','synced','archived'].includes(item.archive_status)?'good':''));
 if(!item.is_current)tags.append(tag(item.history_reason||'历史记录','warn'));
 if(item.jianying_ready)tags.append(tag('剪映就绪','good'));
 const options=el('div','row options');
 if(item.draft_url){
  const link=el('a','',item.platform==='wechat'?'公众号后台 ↗':'打开草稿 ↗');
  link.href=item.draft_url;link.target='_blank';link.rel='noopener noreferrer';options.append(link)
 }
 if(item.paste_card)options.append(button('复制粘贴卡',async()=>{try{await navigator.clipboard.writeText(item.paste_card);toast('已复制')}
   catch{dialog('发布粘贴卡',el('pre','',item.paste_card),button('关闭',()=>modal.close()))}}));
 if(item.is_current&&item.job_id&&item.archive_status==='verified'&&['draft_saved','manual_pack_ready'].includes(item.status))
  options.append(button(item.published?'录入指标':'标记已发布',()=>metricsForm(item)));
 const checks=(item.gates||[]).map(g=>[gateNames[g.name]||g.name,g.score,g.passed?'通过':'拦截',(g.findings||[]).join(' · ')||'—']);
 if(item.outro_qr_embedded)tags.append(tag('公众号尾帧','good'));
 if(item.cross_promo_qr_embedded)tags.append(tag('视频号卡片已回读','good'));
 card.append(heading,tags);
 if(item.archive_status==='blocked'&&item.render_backend===null){
  card.append(el('p','notice warn','动态视频已拦截 · '+(gpuReason[item.gpu_fallback_reason]||'未通过动态镜头验收')),
              details('渲染与算力',gpuStats(item),dim(gpuNote)))
 }else if(Object.hasOwn(gpuBackends,item.render_backend)){
  const backend=tag(gpuBackends[item.render_backend],item.render_backend==='v42_fallback'?'warn':'good');
  backend.dataset.backend=item.render_backend;tags.append(backend);
  const block=details('渲染与算力',gpuStats(item));
  if(item.gpu_fallback_reason)block.append(el('p','dim','回退原因 · '+(gpuReason[item.gpu_fallback_reason]||'共享算力不可用')));
  block.append(dim(gpuNote));card.append(block)
 }
 if(item.bgm?.id){
  const media=[el('p','',item.bgm.id)];
  if(item.template_id)media.push(dim(looks[item.template_id]||item.template_id));
  if(item.bgm.semantic_pool)media.push(el('p','dim','曲目类别 · '+item.bgm.semantic_pool));
  if(item.bgm_match_reason)media.push(el('p','',item.bgm_match_reason));
  card.append(details('画面与选曲理由',...media))
 }
 if(checks.length)card.append(details('本次门禁',table(['门禁','分数','结果','原因'],checks)));
 card.append(el('p','path dim',item.archive_path||'暂无归档路径'));
 if(options.childElementCount)card.append(options);
 return card
}
function deliverySummary(platform,items){
 const amounts=el('dl');
 function add(key,label,value){
  const number=el('dd','',value);number.dataset.metric=key;
  amounts.append(el('div','',el('dt','',label),number))
 }
 add('total','交付总数',num(items.length));
 add('verified','已核验',num(items.filter(x=>x.archive_status==='verified').length));
 add('published','已标记发布',num(items.filter(x=>x.published).length));
 for(const [key,name] of Object.entries({views:'累计曝光',likes:'累计点赞',saves:'累计收藏',completion_rate:'平均完播率',score:'飞轮均分'})){
  const values=items.map(x=>x.metrics?.[key]).filter(Number.isFinite);
  if(!values.length){add(key,name,'—');continue}
  const sum=values.reduce((a,b)=>a+b,0), mean=key==='completion_rate'||key==='score';
  add(key,name,num(mean?Math.round(sum*100/values.length)/100:sum)+(key==='completion_rate'?'%':''))
 }
 return [el('div','spread',el('h2','',lab(platform)+' · 交付表现'),dim('仅统计当前筛选中有数据的作品，未采集显示 —')),amounts]
}
function deliveries(data){
 const state=deliveryState, ranges={today:'今天','7':'近 7 天','30':'近 30 天',all:'全部'};
 const presets=row(),dates=row(),chips=el('div','platforms'),history=el('input');
 const hint=dim(''),error=el('p','notice bad');
 const summary=el('section','summary-strip'),list=el('div','shelf'),count=el('strong');
 error.id='delivery-error';error.setAttribute('role','alert');summary.id='delivery-summary';list.id='delivery-list';
 history.type='checkbox';history.id='delivery-history';history.checked=state.history;
 history.onchange=()=>{state.history=history.checked;draw()};
 for(const key of ['today','7','30','all']){
  const b=el('button','',ranges[key]);b.dataset.range=key;
  b.onclick=()=>{state.range=key;applyRange();draw()};presets.append(b)
 }
 function dateField(key,label){
  const f=el('input');f.type='date';f.id='delivery-'+key;f.setAttribute('aria-describedby',error.id);
  f.oninput=()=>{state[key]=f.value;state.range=state.start||state.end||f.validity.badInput?'custom':'all';draw()};
  dates.append(el('label','',label,f));return f
 }
 const start=dateField('start','起始日期'),end=dateField('end','结束日期');
 function applyRange(){
  if(state.range==='all')state.start=state.end='';
  else if(state.range!=='custom'){
   // Shift calendar days anchored to the server's Beijing date, never the browser's local zone.
   const d=new Date(data.today+'T00:00:00Z');
   d.setUTCDate(d.getUTCDate()-(state.range==='today'?0:Number(state.range)-1));
   state.start=d.toISOString().slice(0,10);state.end=data.today
  }
  start.value=state.start;end.value=state.end
 }
 for(const platform of ['all',...Object.keys(platforms)]){
  const b=el('button');b.dataset.platform=platform;
  b.onclick=()=>{state.platform=state.platform===platform?'all':platform;draw()};chips.append(b)
 }
 function draw(){
  const bad=start.validity.badInput||end.validity.badInput;
  const invalid=bad||Boolean(state.start&&state.end&&state.start>state.end);
  error.hidden=!invalid;error.textContent=!invalid?'':bad?'请填写完整日期。':'起始日期不能晚于结束日期。';
  for(const field of [start,end])field.setAttribute('aria-invalid',String(invalid));
  for(const b of presets.children)b.setAttribute('aria-pressed',String(b.dataset.range===state.range));
  hint.textContent=state.history?'当前及历史记录':'仅看当前有效交付';
  const rows=invalid?[]:data.items.filter(x=>(state.history||x.is_current)&&
   ((!state.start&&!state.end)||(x.created_day&&(!state.start||x.created_day>=state.start)&&(!state.end||x.created_day<=state.end))));
  const counts=new Map();
  for(const item of rows)counts.set(item.platform,(counts.get(item.platform)||0)+1);
  for(const b of chips.children){
   const p=b.dataset.platform;
   b.textContent=p==='all'?'全部 · '+rows.length:lab(p)+' · '+(counts.get(p)||0);
   b.setAttribute('aria-pressed',String(state.platform===p))
  }
  const all=state.platform==='all',visible=all?rows:rows.filter(x=>x.platform===state.platform);
  summary.hidden=all||invalid;summary.replaceChildren(...(summary.hidden?[]:deliverySummary(state.platform,visible)));
  count.textContent=invalid?'':'共 '+visible.length+' 份作品';
  resetCovers();list.replaceChildren(...visible.map(deliveryCard));
  if(!invalid&&!visible.length)list.append(empty('当前筛选没有作品，试试其他日期、平台或包含历史记录。'))
 }
 applyRange();draw();
 return [el('section','delivery-filters',
  el('div','spread',el('h2','','交付日期 · 北京时间'),el('label','history-switch',history,'包含历史记录')),
  el('div','spread dates',presets,dates),error,
  el('div','spread',el('h2','','平台与账号'),hint),chips),summary,
  el('div','spread',count,dim('草稿仅保存到平台。卡片与视频请在网盘下载后手动发布。')),list]
}
function importMetrics(){
 const editor=el('textarea');editor.rows=9;editor.placeholder='粘贴 JSON 数组，每条记录包含 platform 和 title 或 job_id';editor.setAttribute('aria-label','指标记录');
 dialog('批量录入指标',el('p','dim','最多 500 条。支持 views、likes、saves、comments、shares 和 completion_rate（0–100）。'),
  editor,controls('导入',async()=>{
   let records;try{records=JSON.parse(editor.value)}catch{throw Error('请检查 JSON 格式')}
   const r=await api('metrics',{records});
   modal.close();await load('metrics');toast('写入 '+r.inserted+' 条 · 跳过 '+r.skipped+' 条 · 拒绝 '+r.rejected+' 条')
  }))
}
function selector(values,label){
 const select=el('select');select.setAttribute('aria-label',label);
 for(const [key,title]of values){const option=el('option','',title);option.value=key;select.append(option)}
 return select
}
function metrics(data){
 const dims=['platform','pillar','content_style','title_pattern'];
 const filters=dims.map((k,i)=>{const label=['平台','支柱','风格','标题套路'][i];
  return selector([['','全部'+label],...[...new Set(data.groups.map(x=>x[k]).filter(Boolean))].map(v=>[v,lab(v)])],label)});
 const result=el('div'),trend=el('div');
 function draw(){
  const match=x=>dims.every((k,i)=>!filters[i].value||x[k]===filters[i].value);
  const rows=data.groups.filter(match),days=new Map();
  for(const x of data.trend.filter(match))if(x.views!=null)days.set(x.date,(days.get(x.date)||0)+Number(x.views));
  trend.replaceChildren(chart([...days].sort().map(([date,views])=>({date,views})),'views','曝光'));
  result.replaceChildren(table(['平台','支柱','风格','标题套路','作品','曝光','点赞','收藏','完播率','得分'],
   rows.map(x=>[...dims.map(k=>lab(x[k])),x.posts,num(x.views),num(x.likes),num(x.saves),num(x.completion_rate),num(x.score)])))
 }
 filters.forEach(f=>f.onchange=draw);draw();
 const rank=(title,items)=>box(el('h2','',title),table(['作品','平台','得分'],items.map(x=>[x.title,lab(x.platform),num(x.score)])));
 const pillarsList=[...new Set([...Object.keys(data.pillar_weights),...data.weights.flatMap(x=>Object.keys(x.pillar_weights))])];
 const weights=selector(pillarsList.map(k=>[k,lab(k)]),'支柱权重'),history=el('div');
 weights.onchange=()=>history.replaceChildren(chart(data.weights.filter(x=>x.pillar_weights[weights.value]!=null)
  .map(x=>({date:x.date,weight:x.pillar_weights[weights.value]})),'weight','权重'));
 weights.onchange();
 return [row(button('批量录入',importMetrics),button('刷新指标',()=>trigger('sync_metrics'))),
  section('内容维度',row(...filters),el('br'),result),grid(box(el('h2','','曝光趋势 · 当前筛选'),trend),
   box(el('h2','','近 30 天权重变化'),weights,history)),grid(rank('表现领先',data.top),rank('优先复盘',data.bottom))]
}
function analysisPanel(report){
 if(!report)return empty('这个历史版本还没有前置分析报告。');
 const labels={zhihu:'知乎',bilibili:'哔哩哔哩',douyin:'抖音',weibo:'微博',toutiao:'今日头条',ithome:'IT之家',
  ok:'成功',degraded:'受限',unavailable:'不可用',empty:'无样本',no_caption:'无字幕',native_ready:'已核验',
  no_match:'无匹配',below_threshold:'播放不足',source_rejected:'访问受限（412）',rate_limited:'请求限频',
  http_401:'需登录（401）',http_403:'限制访问（403）',http_412:'请求被拒（412）',http_429:'限频（429）',
  public_ranking:'公开排行',search_metadata:'搜索摘要',yt_dlp:'公开视频',auth_required:'需登录',
  tag_extractor_unavailable:'标签解析受限',TimeoutExpired:'请求超时',TimeoutError:'请求超时',
  fast:'短平快',steady:'分步讲解',gentle:'舒缓观察',unknown:'未测时长',youtube:'YouTube',
  question:'提问',contrast:'反差',steps:'步骤',demo:'演示',warm_journal:'温暖日记',bold_headline:'大字分步',
  kinetic_pop:'动感弹字',bili_explainer:'横屏讲解',global_shorts:'英文快剪',office_lofi:'职场轻拍',
  pet_warm:'温暖原声',tech_pulse:'电子脉冲',global_upbeat:'流行鼓点',...looks};
 const show=x=>x?(labels[x]||lab(x)):'—';
 const feeds=report.sources||[], patterns=Object.entries(report.patterns||{}), accounts=Object.entries(report.accounts||{});
 const success=feeds.filter(x=>x.status==='ok').length;
 const figures=Object.entries(report.performance||{}).map(([p,x])=>[lab(p),x.posts,num(x.views),
  num(x.likes),num(x.saves),x.completion_rate==null?'—':num(x.completion_rate)+'%']);
 const samples=patterns.map(([name,x])=>{
  const [source,lane]=name.split('/');
  const reason=x.fallback_reason||x.reason;
  return [show(source),lab(lane),show(x.status),show(x.origin),show(reason),num(x.views),show(x.formula),show(x.opening),
   x.duration?num(x.duration)+' 秒 · '+show(x.pacing):'—',x.pain_point,x.emotion,show(x.template_tag)]
 });
 const picks=accounts.map(([p,x])=>[lab(p),x.topic,x.keywords.join(' · '),x.hook,x.topic_reason]);
 const recipes=accounts.filter(([,x])=>x.visual_recipe).map(([p,x])=>{
  const r=x.visual_recipe;
  return [lab(p),show(r.template_id),show(r.pacing),show(r.bgm_mood),r.reason,
   details('动作清单',dim(r.template_id),dim(r.transitions.join(' · ')),dim(r.camera_moves.join(' · ')))]
 });
 return section('前置数据分析与视觉选型报告',
  row(tag(time(report.observed_at)),tag('热榜成功 '+success+' / '+feeds.length,success?'good':'warn'),
   tag('同赛道样本 '+patterns.filter(([,x])=>x.views||x.status==='native_ready').length),
   tag(report.cache_hit?'近十分钟缓存':'本次复盘')),
  dim('热点关键词 · '+((report.keywords||[]).join(' / ')||'暂无匹配，使用编辑建议')),
  feeds.length?table(['热点源','渠道','状态','采集数','相关数','受限说明'],
   feeds.map(x=>[show(x.source),show(x.provider),show(x.status),x.count,x.matched,show(x.error)])):empty('本次未联网采集'),
  details('同赛道样本与开场钩子',dim('播放至少一万次的公开视频按时长划分，90 秒内归为短视频。痛点、情绪与适配模板为编辑推断。'),
   table(['平台','方向','状态','依据','限制或回退原因','播放','标题','开场','时长与节奏','痛点','情绪','适配模板'],samples)),
  details('各账号表现 · 近 30 天',dim('每篇取最新一次观测。曝光、点赞、收藏为已测总数，完播率为已测作品均值，横线表示未测。'),
   table(['账号','作品数','曝光','点赞','收藏','完播率'],figures)),
  details('本周选题与开场',table(['账号','选题','关键词','开场钩子','推荐理由'],picks)),
  table(['视频账号','视觉模板','节奏','配乐','选型依据','转场与运镜'],recipes))
}
function trendPanel(t){
 if(!t)return empty('这个历史版本尚未记录趋势采集。');
 const wording={new:'新出现',rising:'升温',cooling:'降温',steady:'平稳',question:'设问',contrast:'对照',
 steps:'步骤',demo:'演示',ok:'已采集',degraded:'异常',empty:'无样本',unavailable:'不可用',no_caption:'缺少字幕',
 below_threshold:'未达到样本门槛',no_match:'无同赛道样本',offline:'未采集',missing:'暂无快照',invalid:'快照无效',
 insufficient:'证据不足',ready:'已核验',douyin:'抖音',youtube:'YouTube',chinese_tech:'中文技术榜'};
 const show=v=>wording[v]||lab(v)||'—';
 const videos=Object.entries(t.videos||{}),samples=videos.filter(([,i])=>i.views>0);
 const accounts=Object.entries(t.accounts||{}).map(([platform,x])=>[lab(platform),x.topic,
     x.hook,x.keywords.join(' · '),x.tags.join(' '),x.cta,x.score,x.source?show(x.source):'无视频样本']);
 const sources=(t.sources||[]).map(x=>[show(x.source),show(x.status),x.count]);
 const heat=(t.heat||[]).slice(0,12).map(x=>[lab(x.lane),x.terms.join(' · '),x.score,show(x.stage),x.source_count]);
 const works=videos.map(([k,x])=>{const [site,lane]=k.split('/');return [show(site),lab(lane),show(x.status),
    x.views==null?'—':num(x.views),x.formula?show(x.formula):'—',x.opening?show(x.opening):'—',(x.tags||[]).join(' · ')]});
 return section('选题依据与账号建议',
   row(tag('热榜线索 '+(t.heat||[]).length),tag('公开视频样本 '+samples.length),
       tag('抖音与小红书 · '+show(t.snapshot_status),t.snapshot_status==='ready'?'good':'warn')),
   dim('选题分由本账号历史权重、同赛道作品结构和热榜匹配度共同计算。未采集的账号使用编辑建议。'),
   table(['账号','候选主题','开场三秒','长尾关键词','标签','互动提问','选题分','结构参考'],accounts),
   details('公开热度与来源',table(['来源','状态','条数'],sources),
       table(['支柱','命中词','热度','与上次相比','来源数'],heat)),
   details('公开视频与字幕分析',table(['平台','支柱','采集结果','播放量','标题结构','开场结构','标签'],works)))
}
function strategy(data){
 const s=data.current;
 if(!s?.calendar)return [empty('尚无生效策略'),button('立即周复盘',()=>trigger('review'))];
 const versions=[s,...data.history.filter(i=>i.version!==s.version)];
 const pick=selector(versions.map((v,i)=>[i,(i===0?'生效中 · ':'')+v.week_start+' · v'+v.version]),'历史周报');
 const body=el('div');
 function edit(){
  const editor=el('textarea');editor.rows=17;editor.spellcheck=false;editor.setAttribute('aria-label','策略内容');
  const fields=['calendar','pillar_mix','topic_pool','styles','experiments'];
  editor.value=JSON.stringify(Object.fromEntries(fields.map(k=>[k,s[k]])),null,2);
  dialog('微调本周策略',dim('修改结构化策略并保存新版本。支柱占比合计需为 100。'),editor,controls('保存并生效',async()=>{
   let strategy;try{strategy=JSON.parse(editor.value)}catch{throw Error('请检查 JSON 格式')}
   const saved=await api('strategy',{version:s.version,strategy});
   if(saved.ok===false)throw Error('未保存，请检查策略格式');
   modal.close();await load('strategy');toast('周策略已生效')
  }))
 }
 pick.onchange=()=>{
  const v=versions[+pick.value];
  const days=['monday','tuesday','wednesday','thursday','friday','saturday','sunday'];
  const schedule=days.flatMap((k,i)=>(v.calendar[k]||[]).map(x=>['周'+'一二三四五六日'[i],x.time,lab(x.platform),lab(x.pillar),x.topic,x.angle]));
  body.replaceChildren(section('错峰排期 · 北京时间',table(['星期','时间','账号','支柱','选题','角度'],schedule)),
   grid(box(el('h2','','支柱占比'),...Object.entries(v.pillar_mix).map(([k,n])=>cell(lab(k),tag(n+'%','good')))),
    box(el('h2','','风格与标题'),...Object.entries(v.styles).map(([k,x])=>cell(lab(k),dim(x.content_style+' · '+x.title_pattern))))),
   analysisPanel(v.pre_analysis_report),
   trendPanel(v.trend_intelligence),
   section('选题与切入角度',table(['支柱','选题','角度'],v.topic_pool.map(x=>[lab(x.pillar),x.topic,x.angle]))),
   section('A/B 实验',table(['假设','方案 A','方案 B','指标'],v.experiments.map(x=>[x.hypothesis,x.a,x.b,x.metric]))))
 };
 pick.onchange();
 return [row(pick,button('微调当前策略',edit),button('立即周复盘',()=>trigger('review'))),body]
}

const eventReason={...gpuReason,duplicate_delivery:'该主题已交付',duplicate_draft:'已有相似草稿',
 zhihu_evidence_required:'知乎缺少可信来源',content_gate_failed:'内容审核未通过',storyboard_rejected:'分镜未通过'};
const phaseName={comfy:'推理服务',preflight:'预检',prepare:'内容准备',topic_fallback:'选题替换',checkpoint:'检查点',
 article:'图文',storyboard:'分镜',draft_save:'草稿保存',draft_readback:'草稿回读',gpu:'GPU',
 keyframe:'首帧',motion:'动态镜头',gpu_cleanup:'GPU 清理',gpu_power:'GPU 电源',tts:'配音',
 compose:'成片合成',video_review:'视频审核',cinema_final:'成片终审',local_review:'本地审核',
 onedrive:'云盘',delivery:'交付',cancel_requested:'申请取消',cancelled:'取消',reconcile_required:'对账'};
const eventName={...statuses,planned:'已安排换题',read_retry:'重读原结果',started:'开始',retry:'重试',passed:'通过',rejected:'未通过',unconfirmed:'待核验',
 requested:'已申请',opening_hook:'开场',saved:'已保存',revalidating:'复验中',revalidated:'已复验',
 reference_saved:'编号已保存',readback_only:'只读回查',reconciled_read_only:'只读对账完成',reused_verified:'原稿已核验',
 manifest_verified:'文件清单已核验',local_passed:'本地通过',rendered:'已渲染',preview:'预览',review_retry:'重试审核',
 wake_requested:'已请求唤醒',already_running:'已在运行',released:'已释放',awaiting_watchdog:'等待关机',
 cleanup_unconfirmed:'清理待核验',shared_reused:'其他业务接管',stopped:'已关机',not_started:'未开卡',
 narration:'旁白',motion:'动作',keyframe_prompt:'首帧提示'};
function timeline(events){
 const counts=new Map(),rows=[];
 for(const e of events){
  const parts=[],motion=e.stage==='motion',keyframe=e.stage==='keyframe';
  if(e.shot)parts.push('第 '+e.shot+' 镜');
  if(e.scene)parts.push('场景 '+e.scene);
  if(e.attempt)parts.push('第 '+e.attempt+' 次');
  if((motion||keyframe)&&e.total>0&&e.completed!=null&&e.completed<=e.total){
   const ratio=e.completed+'/'+e.total;
   counts.set(e.stage,phaseName[e.stage]+'通过 '+ratio);parts.push('通过 '+ratio)
  }
  if(motion&&e.redraws_used!=null)parts.push('动态池已用 '+e.redraws_used);
  if(keyframe&&e.keyframe_redraws_used!=null)parts.push('本镜重绘 '+e.keyframe_redraws_used);
  if(keyframe&&e.relevance!=null)parts.push('相关度 '+num(e.relevance));
  if([e.anatomy,e.action,e.continuity].every(Number.isFinite))
   parts.push('体态/动作/连续性 '+[e.anatomy,e.action,e.continuity].join('/'));
  if(e.gpu_inference_s!=null)parts.push('推理 '+num(e.gpu_inference_s)+' 秒');
  if(e.error)parts.push(eventReason[e.error]||e.error);
  const style=['blocked','failed','rejected','unconfirmed'].includes(e.state)?'bad':
    ['ready','passed','verified','manifest_verified'].includes(e.state)?'good':'';
  rows.push(['#'+e.seq,e.at?time(e.at):'—',platforms[e.platform]||'—',phaseName[e.stage]||'其他',
    tag(eventName[e.state]||'已记录',style),parts.join(' · ')||'—'])
 }
 return [row(...[...counts.values()].map(v=>tag(v,'good')),dim('北京时间 · 最新事件在前')),
  table(['序号','时间','账号','阶段','状态','进度与检查结果'],rows.reverse())]
}
function audit(data){
 const log=el('div'),notice=dim('正在读取任务…'),id=generation;
 log.id='workflow-jobs';
 const active=j=>['queued','running','cancelling'].includes(j.status);
 function renderJobs(list){
  const old=new Map(Array.from(log.children,n=>[n.dataset.workflowId,n]));
  const rows=list.sort((a,b)=>Number(active(b))-Number(active(a))).map(j=>{
   const events=j.progress?.events||[],live=active(j),key=j.workflow_id||j.job_id;
   const node=old.get(key)||el('details');
   if(!node.dataset.workflowId){node.dataset.workflowId=key;node.open=live}
   const stamp=[j.status,j.updated_at,events.at(-1)?.seq,j.error].join('/');
   if(node.dataset.stamp===stamp)return node;
   node.dataset.stamp=stamp;
   const prior=node.querySelector('.scroll');
   const top=prior?.scrollTop,left=prior?.scrollLeft;
   const summary=row(tag(lab(j.status),j.status==='succeeded'?'good':j.status==='failed'?'bad':'warn'),
     actions[j.action]||j.action,dim(time(j.created_at)),dim(key));
   node.replaceChildren(el('summary','',summary));
   function show(){
    if(!node.open||node.childElementCount>1)return;
    if(events.length)node.append(...timeline(events));
    else if(live)node.append(empty('尚无已记录的进度事件'));
    if(j.result?.failures?.length)node.append(table(['账号','原因','场景','下一步'],j.result.failures.map(f=>[
      platforms[f.platform]||'—',f.what+' ('+f.code+')',(f.scenes||[]).map(s=>s.scene+':'+s.reason).join(' · ')||'—',f.next])));
    if(j.error||j.result)node.append(el('pre','',j.error||'',j.result?'\n'+JSON.stringify(j.result,null,2):''));
    const next=node.querySelector('.scroll');
    if(prior&&next){next.scrollTop=top;next.scrollLeft=left}
   }
   node.ontoggle=show;show();
   return node
  });
  if(!rows.length)log.replaceChildren(empty('暂无操作记录'));
  else rows.forEach((node,i)=>{if(log.children[i]!==node)log.insertBefore(node,log.children[i]||null)});
  while(log.children.length>Math.max(1,rows.length))log.lastElementChild.remove()
 }
 async function refresh(){
  if(id!==generation)return;
  try{
   const j=await api('jobs');if(id!==generation)return;
   renderJobs(j.items);
   notice.textContent='每 5 秒更新 · 最近读取 '+time(Date.now())
  }catch(e){if(id===generation)notice.textContent='暂未更新，5 秒后重试。'+e.message}
  finally{if(id===generation)poll=setTimeout(refresh,5000)}
 }
 refresh();
 const audits=data.items.map(x=>details(row(tag(x.gate_passed?'通过':'拦截',x.gate_passed?'good':'bad'),
  x.topic,dim(num(x.gate_score)+' 分 · '+time(x.created_at))),
  dim(x.blocker||''),x.gates.length?table(['适配','门禁','分数','结果','详情'],x.gates.map(g=>
  [lab(g.channel),gateNames[g.name]||g.name,g.score,g.passed?'通过':'拦截',[...g.issues,...g.hints].join(' · ')||'—'])):empty('无匹配版本的门禁明细')));
 return [section('执行任务',row(...Object.entries(actions).map(([k,v])=>button(v,()=>trigger(k))))),
   section('异步队列 · 活跃任务与最近 30 项',notice,log),section('质量审计 · 最近 50 项',
    dim('隐私保护、内容质量、平台合规、AI 标识和宠物安全。仅显示本次实际执行的门禁。'),
    ...(audits.length?audits:[empty()]))]
}
const views={overview,deliveries,metrics,strategy,audit},nav={};
async function load(name){
 resetCovers();clearTimeout(poll);const id=++generation;current=name;
 for(const [k,b] of Object.entries(nav))b.setAttribute('aria-current',String(k===name));
 $('h1').textContent=panels[name];root.replaceChildren(empty('正在读取工作台…'));
 try{const data=await api(name);if(id===generation)root.replaceChildren(...views[name](data))}
 catch(e){if(id===generation)root.replaceChildren(el('p','notice bad','暂时无法载入，请刷新重试。'))}
}
for(const [name,title] of Object.entries(panels)){
 const b=button(title,()=>load(name));$('nav').append(b);nav[name]=b
}
$('#today').onclick=()=>trigger('today');
$('#refresh').onclick=()=>load(current);
$('#logout').onclick=async()=>{try{await api('logout',{});location.replace('/dashboard')}catch{toast('退出失败，请重试')}};
$('#date').textContent=new Date().toLocaleDateString('zh-CN',{dateStyle:'full',timeZone:'Asia/Shanghai'})+' · 北京时间';
load(current);
"""


def page(authorized: bool, nonce: str) -> str:
    content, script = (_SHELL, _SCRIPT) if authorized else ("</header>" + _LOGIN, _LOGIN_SCRIPT)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>自媒体工坊 · Studio</title><style nonce="{nonce}">{_STYLE}</style></head>
<body><header>{_BRAND}{content}<script nonce="{nonce}">{script}</script></body></html>"""
