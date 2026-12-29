import React from "react";
import {AbsoluteFill, Composition, registerRoot, useCurrentFrame, useVideoConfig} from "remotion";

const sans = '"Noto Sans CJK SC", "DejaVu Sans", sans-serif';
const latin = '"DejaVu Sans", "Noto Sans CJK SC", sans-serif';
const journal = '"Noto Sans CJK SC", sans-serif';
const clamp = x => Math.max(0, Math.min(1, x));
const number = n => String(n).padStart(2, "0");
const shade = "0 5px 4px #10101499, 0 2px 16px #10101499";
const stroke = {WebkitTextStroke:"9px #131320", paintOrder:"stroke fill", textShadow:shade};
const rates = {fast:1.25, steady:1, gentle:0.78};

function fitted(text, max, width, font=sans, weight=900) {
  const context = document.createElement("canvas").getContext("2d");
  context.font = weight + " 100px " + font;
  const extent = Math.max(1, ...text.split("\n").map(line => context.measureText(line).width));
  return Math.min(max, Math.floor(100 * width / extent));
}

function Subtitle({cue, y=72, size=78, font=sans, width=814, style, children}) {
  if (!cue) return null;
  return <div style={{position:"absolute", top:y+"%", left:"50%", transform:"translate(-50%, -50%)",
    textAlign:"center", whiteSpace:"pre", fontFamily:font, fontWeight:900, lineHeight:1.28,
    fontSize:fitted(cue.text,size,width,font), ...style}}>{children || cue.text}</div>;
}

// Prefer measured word starts. Unsupported punctuation and spaces stay on the original line.
function Karaoke({cue,t,recipe,accent,english,pop}) {
  if (!cue) return null;
  const tokens = cue.tokens;
  const active = tokens.findLastIndex(token => token.start <= t);
  const pulse = clamp((t - tokens[Math.max(0,active)].start) * 5 * rates[recipe.pacing]);
  return <Subtitle cue={cue} y={pop?70:72} size={pop?90:84} font={english?latin:sans}
    width={800} style={{...(pop?stroke:{textShadow:shade}), lineHeight:1.37}}>
    {tokens.map(({word,leading,tail},i) => {
      const on = i === active;
      const numeric = recipe.highlight === "number" && /[0-9一二三四五六七八九十]/u.test(word);
      const lit = on || numeric;
      const lift = on && pop ? Math.sin(Math.PI * clamp(pulse+.18)) : 0;
      return <React.Fragment key={i}>{leading}
        <span style={{display:"inline-block", position:"relative", color:lit?accent:"white",
          transform:"translateY("+(-11*lift)+"px) scale("+(1+(pop?0.15:0.07)*lift)+")"}}>
          {word}
          {on && !pop && <span style={{position:"absolute",height:6,left:0,bottom:1,
            width:(40+60*pulse)+"%",borderRadius:5,background:accent}}/>}
        </span>{tail}</React.Fragment>;
    })}
  </Subtitle>;
}

function ChatDemo({s,cue,enter,age,accent}) {
  const answer=1-Math.pow(1-clamp((age-.45)/.33),3);
  const bubble=(text,human,t)=> <div style={{position:"absolute",left:human?245:82,right:human?116:240,
    top:human?314:480, opacity:t, transform:"translateY("+((1-t)*28)+"px)",
    fontSize:fitted(text,51,626),fontWeight:800,borderRadius:human?"45px 45px 8px 45px":"45px 45px 45px 8px",
    padding:"25px 35px 31px",background:human?"#212E44":accent,color:human?"white":"#091923",
    boxShadow:human?"0 8px 40px #0006":"0 0 54px #6FFFE04D", whiteSpace:"nowrap"}}>{text}</div>;
  return <>
    <AbsoluteFill style={{background:"linear-gradient(#070C1A 0%, #070C1ADC 26%, transparent 45%, transparent 60%, #070C1AEF 80%)"}}/>
    <div style={{position:"absolute",left:90,top:188,fontSize:40,fontFamily:latin,color:accent,fontWeight:800}}>
      AI　/　{number(s.scene)}
    </div>
    <div style={{position:"absolute",right:115,top:172,fontWeight:900,fontSize:fitted(s.headline,57,638),
      transform:"translateX("+((1-enter)*80)+"px)"}}>{s.headline}</div>
    {bubble(s.mistake || s.headline,true,enter)}
    {answer>0 ? bubble(s.correction || s.headline,false,answer) :
      <div style={{position:"absolute",left:120,top:455,fontSize:68,color:accent}}>•••</div>}
    <Subtitle cue={cue} y={73} width={800} size={83} style={{...stroke, lineHeight:1.39}}/>
  </>;
}

function WarmJournal({s,cue,enter,t,accent,brand}) {
  const settle=cue?clamp((t-cue.start)*4):0;
  return <>
    <div style={{position:"absolute",left:84,top:302,width:912,height:863,borderRadius:54,
      boxShadow:"0 0 0 38px #FFFDF7, 0 26px 42px 42px #81542C1A, 0 0 0 1600px #FAE9D0"}}/>
    <div style={{position:"absolute",width:240,height:66,top:235,left:408,background:accent,
      borderRadius:12,opacity:.84,transform:"rotate(-5deg)"}}/>
    <div style={{position:"absolute",top:170,left:110,fontSize:41,letterSpacing:6,color:"#805934",fontWeight:700}}>
      {brand}　{number(s.scene)}
    </div>
    <svg width="120" height="110" viewBox="0 0 100 100" fill="#C97B51"
      style={{position:"absolute",top:143,right:138,transform:"rotate("+(10+9*enter)+"deg)"}}>
      <ellipse cx="50" cy="65" rx="25" ry="19"/><ellipse cx="20" cy="45" rx="8" ry="12"/>
      <ellipse cx="38" cy="28" rx="9" ry="13"/><ellipse cx="62" cy="28" rx="9" ry="13"/>
      <ellipse cx="80" cy="45" rx="8" ry="12"/>
    </svg>
    <div style={{position:"absolute",left:"50%",top:1226,color:"#593224",whiteSpace:"nowrap",
      fontSize:fitted(s.headline,76,784,journal,700),fontFamily:journal,fontWeight:700,
      transform:"translateX(-50%) rotate("+(-1.8*enter)+"deg)"}}>{s.headline}</div>
    <Subtitle cue={cue} y={77} size={76} width={775}
      style={{padding:"14px 38px 25px",borderRadius:64,background:"#4B3327",marginTop:11*(1-settle),
        fontFamily:'"Noto Sans CJK SC", sans-serif',WebkitTextStroke:"2px white"}}/>
  </>;
}

function LightMagazine({s,cue,accent,enter,scenes}) {
  return <>
    <div style={{position:"absolute",left:90,top:171,color:accent,fontWeight:900,fontSize:52}}>
      职场手账　<span style={{fontFamily:latin,fontSize:32}}>WORK NOTES</span>
    </div>
    <div style={{position:"absolute",right:110,top:188,color:accent,fontFamily:latin,fontSize:32}}>
      {number(s.scene)} / {number(scenes.length)}
    </div>
    <div style={{position:"absolute",left:0,top:280,height:438,width:"100%",
      background:"linear-gradient(#051C2144,transparent)"}}/>
    <div style={{position:"absolute",left:84,top:349,padding:"15px 27px 24px",fontWeight:900,
      background:"#FFFDF4",color:"#143C36",fontSize:fitted(s.headline,65,780),boxShadow:"0 8px 24px #1234"}}>
      {s.headline}
    </div>
    <div style={{position:"absolute",top:908,left:81,right:99,borderRadius:25,background:"white",
      boxShadow:"0 12px 34px #17392A19",overflow:"hidden",transform:"translateY("+((1-enter)*40)+"px)"}}>
      {[[s.mistake,"常见踩坑"],[s.correction,"AI 正确做法"]].map(([copy,label],i)=>
        <div key={i} style={{display:"flex",alignItems:"center",gap:22,padding:"33px 29px 38px",
          background:i?"#DEEFE8":"#FFFDF9",color:i?accent:"#87422E"}}>
          <div style={{fontSize:35,width:210,fontWeight:700,whiteSpace:"nowrap"}}>{label}</div>
          <div style={{fontSize:fitted(copy||s.headline,52,595),color:"#16332D",fontWeight:900,whiteSpace:"nowrap"}}>
            {copy||s.headline}</div>
        </div>)}
    </div>
    <Subtitle cue={cue} y={72} size={79} width={785}
      style={{background:"#123E36",borderRadius:22,padding:"15px 35px 26px",lineHeight:1.4}}/>
  </>;
}

function MagazineOutro({outro}) {
  const [guide,benefit] = outro.text.split("｜");
  return <AbsoluteFill style={{background:"radial-gradient(ellipse at top left,#FFFDF4,#F2EDDF)",color:"#173C35",
    alignItems:"center",justifyContent:"center",fontWeight:800}}>
    <div style={{fontSize:34,color:"#357867",fontFamily:latin,letterSpacing:8}}>WORK NOTES</div>
    <div style={{marginTop:32,fontSize:fitted(guide,64,870),marginBottom:64,whiteSpace:"nowrap"}}>{guide}</div>
    {outro.side>0 && <div style={{width:outro.side+92,height:outro.side+92,position:"absolute",
      top:"50%",left:"50%",transform:"translate(-50%,-50%)",boxShadow:"0 30px 68px #36634C26",
      borderRadius:38,background:"white"}}/>}
    {outro.side>0 && <div style={{height:outro.side+88}}/>}
    <div style={{fontSize:56,marginTop:72,color:"#185A4D"}}>{benefit}</div>
  </AbsoluteFill>;
}

function StreetSticker({s,cue,age,scenes,accent}) {
  const spring=1-Math.exp(-6*age)*Math.cos(17*age);
  const badge=s.scene===1?"先看这里":s.scene===scenes.length?"别忘了":"第 "+(s.scene-1)+" 步";
  return <>
    <div style={{position:"absolute",left:102,top:233,transform:"rotate(-5deg) scale("+(0.68+.32*spring)+")",
      transformOrigin:"left center",fontWeight:900}}>
      <div style={{background:"#EF3825",padding:"12px 38px 18px",width:"fit-content",fontSize:48,
        borderRadius:"34px 34px 0 0",boxShadow:"8px 0 #19170B"}}>{badge}</div>
      <div style={{fontSize:fitted(s.headline,89,735),padding:"12px 40px 30px",background:accent,
        color:"#141310",borderRadius:"0 26px 26px 26px",boxShadow:"10px 12px 0 #19170B",whiteSpace:"nowrap"}}>
        {s.headline}</div>
    </div>
    <Subtitle cue={cue} size={82} width={785} y={72} style={{lineHeight:1.47}}>
      {cue?.text.split("\n").map((line,i)=><div key={i} style={{width:"fit-content",margin:"0 auto 9px",
        background:"#131315",borderRadius:17,padding:"0 25px 10px",boxShadow:"-10px 0 "+(i?accent:"#F53925")}}>{line}</div>)}
    </Subtitle>
  </>;
}

function BiliExplainer({scenes,s,cue,enter,accent,phase}) {
  const index=s.scene-1;
  return <>
    <div style={{position:"absolute",left:146,top:115,fontWeight:800,color:accent,fontSize:42}}>生活实验桌</div>
    <div style={{position:"absolute",left:631,right:122,top:86,display:"flex",gap:10}}>
      {scenes.map((chapter,i)=><div key={i} style={{flex:1,fontWeight:800,fontSize:30,
        textAlign:"center",color:i===index?accent:"#D3DFE9"}}>
        {number(i+1)}　{i===0?"问题":i===scenes.length-1?"回顾":"要点 "+i}
        <div style={{height:7,marginTop:9,borderRadius:6,background:"#274259",overflow:"hidden"}}>
          <div style={{height:"100%",background:accent,width:(i<index?100:i===index?phase*100:0)+"%"}}/>
        </div>
      </div>)}
    </div>
    <div style={{position:"absolute",left:147,width:450,top:228,height:564,display:"flex",
      flexDirection:"column",justifyContent:"space-between"}}>
      <div style={{position:"absolute",left:30,top:33,bottom:33,width:4,background:"#34546F"}}/>
      {scenes.map((chapter,i)=><div key={i} style={{display:"flex",position:"relative",alignItems:"center",gap:20,
        color:i===index?"white":"#B5CBDC",transform:"translateX("+(i===index?-24*(1-enter):0)+"px)"}}>
        <div style={{fontSize:25,flexShrink:0,fontWeight:800,fontFamily:latin,width:62,height:62,lineHeight:"62px",
          borderRadius:"50%",background:i===index?accent:"#1C3B54",color:i===index?"#052235":"white",textAlign:"center"}}>
          {number(i+1)}</div>
        <div style={{fontSize:fitted(chapter.headline,i===index?45:39,358),fontWeight:i===index?900:600,
          whiteSpace:"nowrap"}}>{chapter.headline}</div>
      </div>)}
    </div>
    <Subtitle cue={cue} y={85} width={1510} size={67} style={{padding:"13px 37px 18px",textShadow:shade}}/>
  </>;
}

function CleanTech(props) {
  const {s,enter,accent,phase,scenes}=props;
  return <>
    <AbsoluteFill style={{background:"linear-gradient(transparent 53%, #071E29E0 72%, #071E29E0 78%, transparent 93%)"}}/>
    <div style={{position:"absolute",left:0,top:0,width:"100%",height:484,background:"#F4FAF8"}}/>
    <div style={{position:"absolute",left:96,top:202,width:838,color:"#092D31",fontFamily:latin,
      transform:"translateY("+(28*(1-enter))+"px)"}}>
      <div style={{fontSize:34,letterSpacing:5,color:"#13665A",fontWeight:700}}>FIELD TEST　{number(s.scene)}</div>
      <div style={{fontSize:fitted(s.headline,86,1380,latin),lineHeight:1.08,fontWeight:900,
        letterSpacing:-2,marginTop:23,textWrap:"balance",overflowWrap:"anywhere"}}>{s.headline}</div>
    </div>
    <div style={{position:"absolute",left:92,right:115,top:472,height:7,background:"#AACFC8"}}>
      <div style={{height:"100%",width:(100*(s.scene-1+phase)/scenes.length)+"%",background:"#086F61"}}/>
    </div>
    <Karaoke {...props}/>
  </>;
}

function KineticPop(props) {
  const {s,age,accent}=props;
  const spring=1-Math.exp(-7*age)*Math.cos(15*age);
  const title=s.headline.toUpperCase();
  return <>
    <div style={{position:"absolute",left:100,top:282,transformOrigin:"left center",
      transform:"rotate(-6deg) scale("+(0.7+0.3*spring)+")"}}>
      <div style={{position:"absolute",inset:"-25px -35px",background:"#15112B",borderRadius:65,
        boxShadow:"12px 14px 0 "+accent}}/>
      <div style={{position:"absolute",left:63,bottom:-76,width:0,height:0,borderTop:"62px solid #15112B",
        borderRight:"57px solid transparent"}}/>
      <div style={{position:"relative",fontSize:fitted(title,87,755,latin),fontFamily:latin,
        whiteSpace:"nowrap",fontWeight:900,color:"#8CFFF2"}}>{title}</div>
      <svg width="100" height="88" viewBox="0 0 100 88" style={{position:"absolute",left:-56,
        top:-97,transform:"scale("+spring+")"}} fill="none" stroke={accent} strokeWidth={12} strokeLinecap="round">
        <path d="M30 45L10 34 M52 29L41 9 M76 26L79 10"/>
      </svg>
    </div>
    <Karaoke {...props} pop/>
  </>;
}

const layouts = {
  ai_chat_demo:ChatDemo, warm_journal:WarmJournal, light_magazine_split:LightMagazine,
  street_bold_sticker:StreetSticker, bili_explainer:BiliExplainer,
  yt_clean_tech:CleanTech, tiktok_kinetic_pop:KineticPop,
};

// The demonstration is a vector layer. Labels travel with their own values,
// including during a sort. No frame produced by a diffusion model supplies data.
function Demonstration({s,scenes,account,phase,enter,accent}) {
  const {width,height} = useVideoConfig();
  if (s.i2v || !scenes.some(scene => scene.i2v)) return null;
  const wide = width > height;
  const en = ["youtube_shorts","youtube","tiktok"].includes(account);
  const context = scenes.map(x => x.narration || "").join(" ");
  const hasChart = /柱状|柱形|条形图|柱子|排序|降序|升序|bar (?:chart|graph)|sort by/i.test(context);
  const direction = text => {
    const asc = /升序|从小到大|ascending/i.test(text);
    const desc = /降序|从大到小|descending/i.test(text);
    return asc && desc ? "both" : asc ? "ascending" : desc ? "descending" : "";
  };
  const order = direction(s.narration) || direction(context);
  const chart = hasChart && order !== "both";
  const ascend = order === "ascending";
  const sample = [{id:"A",value:40},{id:"B",value:80},{id:"C",value:20},{id:"D",value:60}];
  const sorted = [...sample].sort((a,b)=>(ascend?1:-1)*(a.value-b.value));
  const step = scenes.indexOf(s);
  const mix = step === 1 ? 0 : step > 2 ? 1 : clamp((phase-.15)*1.55);
  const eased = mix*mix*(3-2*mix);
  const heading = chart ? (en ? "Example" : "示例") + "   /   " +
    (step === 1 ? (en?"Input":"原始顺序") : (ascend?(en?"Ascending":"升序"):(en?"Descending":"降序"))) :
    (en ? "Step " : "步骤 ") + number(step) + "   /   " + s.headline;
  const rows = (s.mistake && s.correction ? [s.mistake,s.correction] :
    [s.headline,s.anchor || s.headline]).filter((x,i,a)=>x && a.indexOf(x)===i);
  const panelWidth = wide ? 832 : 812;
  const a = accent || "#65E3D0";
  return <svg width={panelWidth} height={panelWidth*0.52} viewBox="0 0 800 416"
    style={{position:"absolute", left:wide?808:120, top:wide?255:735,
      fontFamily:en?latin:sans, opacity:enter,transform:"translateY("+((1-enter)*25)+"px)"}}>
    <rect width="800" height="416" rx="34" fill="#102235" fillOpacity=".96"/>
    <text x="42" y="66" fill="white" fontWeight="700" fontSize={fitted(heading,37,702)}>{heading}</text>
    <rect x="42" y="94" height="4" width={716*phase} rx="2" fill={a}/>
    {chart ? sample.map((r,i)=>{
      const rank=sorted.indexOf(r);
      const x=71+178*(i+(rank-i)*eased);
      const h=r.value*2.15*(step===1?clamp(phase*3):1);
      return <g key={r.id} transform={"translate("+x+" 0)"}>
        <rect y={339-h} width="119" height={h} fill={r.value===80?a:"#7B9DBE"} rx="8"/>
        <text x="59" y={325-h} textAnchor="middle" fontSize="32" fill="white">{r.value}</text>
        <text x="59" y="385" textAnchor="middle" fontSize="30" fill="#DCE9FD">{r.id}</text>
      </g>;
    }) : rows.map((word,i)=>{
      const active=clamp((phase*rows.length-i)*2.3);
      const y=135+119*i+(rows.length===1?53:0);
      const bad=s.mistake && i===0;
      const tint=bad?"#FFA391":a;
      return <g key={i} transform={"translate(40 "+y+")"}>
        <rect width="720" height="94" rx="16" fill="#1C354D" stroke={active>.5?tint:"#34536A"} strokeWidth="3"/>
        <circle cx="51" cy="47" r={23*active} fill={tint}/>
        <path d={bad?"M42 38L60 56 M42 56L60 38":"M38 47L48 56L64 38"} stroke="#0C2335"
              opacity={active} strokeWidth="6" fill="none" strokeLinecap="round"/>
        <text x="101" y="61" fontSize={fitted(word,41,578)} fill="white" fontWeight="700">{word}</text>
      </g>;
    })}
  </svg>;
}

// The same approved board drives the editable base sheet and the timed foreground.
const themes = {
  douyin_ai:["#132d36","#007565","#c9f55b","#ecf7ef","AI  /  实操"],
  shipinhao:["#302634","#993b27","#ffd57f","#fff2dc","生活手记"],
  kuaishou:["#2b2345","#a63912","#ffcb63","#fff2e1","跟着做"],
  bilibili:["#122653","#214ab4","#56ede3","#eaf3ff","拆解实验室"],
  tiktok:["#221b42","#631aa4","#f3ed46","#f5efff","TRY THIS"],
  youtube_shorts:["#192b40","#be3014","#ffdf52","#fff6ed","FIELD NOTES"],
};
function Line({text,width,size=60,style={}}) {
  return <div style={{fontWeight:900,lineHeight:1.25,fontSize:fitted(text,size,width),whiteSpace:"nowrap",...style}}>{text}</div>;
}
function Illustration({kind,ink,accent,lime,phase}) {
  const lens = kind==="evidence" || kind==="compare";
  const angle = Math.sin(phase*Math.PI)*12;
  return <svg viewBox="0 0 280 232" width="100%" height="100%" fill="none" stroke={ink} strokeWidth="8" strokeLinejoin="round" strokeLinecap="round">
    <g transform={"rotate("+(-10+angle)+" 132 115)"}>
      <rect x="52" y="28" width="156" height="174" rx="18" fill={accent}/>
      <rect x="37" y="15" width="156" height="174" rx="18" fill="white"/>
      <path d="M61 47h70" stroke={accent} strokeWidth="14"/>
      {[0,1,2].map(i=><g key={i} transform={"translate(60 "+(82+33*i)+")"}>
        <rect width="16" height="16" fill={lime} strokeWidth="4" rx="5"/>
        <path d={"M34 7h"+(i===2?36:70)} strokeWidth="7"/>
      </g>)}
    </g>
    {lens?<g transform={"translate("+(-22+phase*38)+" "+(12-angle)+")"}>
      <path d="M200 157l49 44" strokeWidth="26"/>
      <circle cx="168" cy="125" r="52" fill={lime} strokeWidth="11"/>
      {kind==="compare"?<path d="M150 114q5-25 28-15q20 11-8 28v6m0 15v1"/>:<path d="M145 125l16 16 31-36"/>}
    </g>:kind==="command"?<path d="M128 94l108 55-43 9 26 47-27 12-24-47-28 30z" fill={lime}/>:
    <g transform={"rotate("+(8-angle)+" 188 145)"}><circle cx="188" cy="145" r="57" fill={lime}/><path d="M160 143l19 20 36-43" strokeWidth="13"/></g>}
  </svg>;
}
function Plate({s,account,width,height}) {
  const [ink,accent,lime,paper] = themes[account];
  const wide=width>height;
  const n=s.scene;
  const tilt=n%2===0?-9:8;
  return <AbsoluteFill style={{fontFamily:sans,background:paper,color:ink,overflow:"hidden"}}>
    <svg width={width} height={height}>
      <defs><pattern id="dots" width="36" height="36" patternUnits="userSpaceOnUse">
        <circle cx="12" cy="12" r="2.2" fill={accent} opacity=".18"/></pattern></defs>
      <rect width="100%" height="100%" fill="url(#dots)"/>
      <path d={wide?"M0 850 L1920 620 V1080 H0Z":"M0 1150 L1080 965 V1920 H0Z"} fill={ink}/>
      <circle r={wide?570:430} cx={wide?1380:735} cy={wide?272:440} fill={accent} opacity=".1"/>
      <path d={"M-80 "+(height*.93)+"q"+width*.39+" -210 "+width*1.25+" -12"} stroke={lime} strokeWidth={24+n*2} fill="none" opacity=".8"/>
    </svg>
    <div style={{position:"absolute",top:"55%",left:"-3%",color:accent,fontWeight:900,lineHeight:1,
      fontSize:wide?480:550,opacity:.24,transform:"rotate("+tilt+"deg)"}}>{number(n)}</div>
    <div style={{position:"absolute",bottom:"5%",left:"10%",color:paper,display:"flex",gap:12}}>
      {Array.from({length:n},(_,i)=><div key={i} style={{background:lime,width:52,height:6}}/>)}
    </div>
  </AbsoluteFill>;
}
function Panel({s,scenes,account,phase,t,enter,english,presenter}) {
  const {width,height}=useVideoConfig();
  const wide=width>height;
  const [ink,accent,lime,,brand]=themes[account];
  const board=s.board;
  const kind=board.kind;
  const beats=s.beats;
  const idx=Math.max(0,beats.findLastIndex(b=>b.at<=t));
  const next=beats[idx+1]?.at || s.speech_end;
  const p=clamp((t-beats[idx].at)/Math.max(.08,next-beats[idx].at));
  const host=presenter?.some(x=>t>=x.start && t<x.end);
  const x=wide?668:80, y=wide?241:650;
  const w=wide?1020:860;
  const pair=board.lines.length===2?board.lines:[board.anchor,beats[idx].text];
  const active=phase>=.44?1:0;
  const rowHeight=wide?142:174;
  const command = board.speech.split(/[：:]/).at(-1).trim();
  const copy=kind==="command" && command.length<=49 && !english
    ? (command.match(/.{1,14}(?:[，。？！、]|$)|.{1,14}/gu)||[]) : [];
  const rows=(kind==="checklist"||kind==="recap") && board.excerpts.length>=2;
  const excerpt=Math.min(board.excerpts.length-1,Math.floor(phase*board.excerpts.length));
  const offset=Math.max(0,Math.min(excerpt-1,board.excerpts.length-3));
  const base=rows?board.excerpts.slice(offset,offset+3):pair;
  const evidence=kind==="evidence" && board.lines.length===2;
  const searchAt=beats.find(b=>/官网/.test(b.text) && /搜|检索|查询/.test(b.text));
  const note=kind==="recap" && !english && /原句.*页码/.test(board.speech);
  const example=scenes.slice(0,s.scene-1).reverse().find(x=>x.correction && x.narration.includes(x.correction))?.correction;
  const remove=note && /转载/.test(board.speech) && /删掉.*数字/.test(board.speech) && example;
  const removeAt=beats.find(b=>/删掉/.test(b.text));
  const sourceMap=kind==="checklist" && !english && /出处|来源/.test(board.headline) &&
    /指向同一|同一篇/.test(board.speech) && /三篇/.test(scenes[0].narration);
  const accentLine={borderRadius:12,background:lime,color:ink,padding:"10px 20px"};
  return <>
    <div style={{position:"absolute",left:width*.085,top:height*.104,display:"flex",gap:28,alignItems:"center",color:ink}}>
      <Line text={brand} width={400} size={39} style={accentLine}/>
      <Line text={number(s.scene)+"    /    "+number(scenes.length)} width={310} size={36} style={{letterSpacing:3}}/>
      <div style={{width:wide?710:230,height:10,borderRadius:8,background:ink+"22"}}>
        <div style={{width:100*phase+"%",height:10,background:accent,borderRadius:8}}/>
      </div>
    </div>
    <div style={{position:"absolute",left:width*.085,top:height*.179,color:ink,transform:"translateX("+(-32*(1-enter))+"px)"}}>
      <Line text={board.headline} width={wide?450:560} size={account==="shipinhao"?104:96}/>
    </div>
    <div style={{position:"absolute",top:wide?334:473,left:width*.085,width:wide?420:596,display:"flex",alignItems:"center"}}>
      <Line text={board.anchor} width={wide?426:555} size={60} style={{color:accent,borderBottom:"8px solid "+accent}}/>
    </div>
    <div style={{position:"absolute",left:wide?200:676,top:wide?427:395,width:wide?300:246,height:wide?251:213}}>
      <Illustration {...{ink,lime,accent,phase,kind}}/>
    </div>
    <div style={{position:"absolute",left:x,top:y,width:w,color:ink,transformOrigin:"top left",
        transform:"translateY("+(20*(1-enter))+"px) scale("+(host?(wide?.69:.64):1)+")"}}>
      {searchAt && t<searchAt.end ? <div style={{background:"white",border:"5px solid "+ink,borderRadius:30,
          padding:38,boxShadow:"12px 16px 0 "+ink}}>
        <Line text={searchAt.text.replace(/[，。]?([搜查]|检索).*/,"").replace(/^去/,"")||"官网"} width={w-144} size={57} style={{color:accent}}/>
        <div style={{display:"flex",gap:30,border:"5px solid "+accent,borderRadius:18,marginTop:25,
          background:"#f6faf6",alignItems:"center",padding:24}}>
          <svg width="69" height="69" viewBox="0 0 80 80" fill="none" stroke={ink} strokeWidth="9">
            <circle cx="33" cy="33" r="24"/><path d="M52 52L73 73"/>
          </svg>
          <Line text={searchAt.text.includes("全名")?"输入完整名称":board.anchor} width={w-300} size={55}/>
          <div style={{width:6,height:64,background:accent,opacity:.55+.45*Math.sin(phase*64)}}/>
        </div>
        <Line text={board.headline} width={w-110} size={43} style={{marginTop:20}}/>
      </div> : remove && removeAt && t<removeAt.end ? <div style={{background:"white",border:"5px solid "+ink,
          borderRadius:32,padding:36,boxShadow:"12px 15px 0 "+ink}}>
        <div style={{display:"flex",alignItems:"center",gap:16}}>
          <Line text="只有转载" width={280} size={46} style={accentLine}/>
          <Line text="原文待核实" width={357} size={46} style={{color:"#a42b27"}}/>
        </div>
        <div style={{position:"relative",display:"inline-block",margin:"24px auto"}}>
          <Line text={"「"+example+"」"} width={w-104} size={69}/>
          <div style={{position:"absolute",top:"52%",height:12,borderRadius:10,background:"#d9303a",
            width:clamp((t-removeAt.at+.18)*2.4)*100+"%"}}/>
        </div>
        <Line text={removeAt.text} width={w-102} size={49} style={{color:accent}}/>
      </div> : note ? <div style={{background:"white",border:"5px solid "+ink,borderRadius:32,padding:"26px 38px",
        boxShadow:"12px 15px 0 "+ink}}>
        <div style={{display:"flex",alignItems:"center",justifyContent:"space-between"}}>
          <Line text="备注示例" width={276} size={46} style={accentLine}/>
          <Line text={remove?"找到原文后":board.anchor} width={438} size={40} style={{color:accent}}/>
        </div>
        {[["原句",example?"「"+example+"」":"摘录原文"],["页码","填入原句所在页"]].map(([label,text],i)=>
          <div key={label} style={{marginTop:18,display:"flex",alignItems:"center",gap:32,padding:18,borderRadius:16,
            background:(i===Number(phase>.53))?"#ddf6e8":"#eef2f2"}}>
            <Line text={label} width={135} size={48} style={{color:accent}}/>
            <Line text={text} width={w-331} size={54}/>
          </div>)}
        <div style={{height:9,marginTop:14,width:p*100+"%",background:accent}}/>
      </div> : sourceMap ? <div style={{background:"white",border:"5px solid "+ink,borderRadius:28,padding:24,boxShadow:"9px 14px 0 "+ink}}>
        <svg width="100%" viewBox="0 0 800 340" style={{display:"block"}}>
          {[0,1,2].map(i=><g key={i}>
            <rect x={i*266+14} y="12" width="232" height="82" rx="16" fill={ink}/>
            <text x={i*266+130} y="70" textAnchor="middle" fontSize="48" fill="white" fontWeight="900">文章 {"ABC"[i]}</text>
            <path d={"M"+(130+i*266)+" 94 Q"+(130+i*266)+" 164 396 182"} fill="none" stroke={accent} strokeWidth="9"
              pathLength="1" strokeDasharray="1" strokeDashoffset={1-clamp(phase*2.8-i*.22)}/>
          </g>)}
          <rect x="176" y="172" width="442" height="92" rx="18" fill={lime}/>
          <text x="397" y="236" textAnchor="middle" fontSize="58" fill={ink} fontWeight="900">同一篇转载</text>
          <text x="396" y="326" fontSize="46" fill={accent} fontWeight="900" textAnchor="middle">{board.lines[1]||board.anchor}</text>
        </svg>
      </div> : kind==="command" || (kind==="evidence"&&!evidence) ? <div style={{background:"white",borderRadius:32,padding:42,border:"5px solid "+ink,
        minHeight:wide?262:337,boxShadow:"12px 16px 0 "+accent}}>
        <div style={{display:"flex",alignItems:"center",gap:20}}>
          <Line text={kind==="command"?(english?"Try this":"照着做"):(english?"Check":"核对要点")} width={340} size={42} style={accentLine}/>
          <div style={{display:"flex",gap:9}}>{beats.map((b,i)=><div key={i} style={{width:28,height:11,
            background:i<=idx?accent:ink+"22",borderRadius:8}}/>)}</div>
        </div>
        {copy.length ? copy.map((line,j)=><Line key={j} text={line} width={w-111} size={53} style={{
          color:Math.min(copy.length-1,Math.floor(phase*copy.length))===j?accent:ink,marginTop:16}}/>) :
          <><Line text={board.lines[1]||board.anchor} width={w-111} size={64} style={{marginTop:32}}/>
          <Line text={beats[idx].text} width={w-122} size={50} style={{color:accent,marginTop:24}}/></>}
        <div style={{height:10,width:Math.round(p*100)+"%",background:lime,marginTop:12}}/>
      </div>:base.map((text,i)=>{
        const k=rows?offset+i:i;
        const current=rows?k===excerpt:i===active;
        const bg=current?lime:"#ffffff";
        const h=rows?rowHeight*.75:rowHeight;
        return <div key={k} style={{position:"relative",display:"flex",gap:22,padding:"0 30px",alignItems:"center",height:h,
          background:bg,border:"5px solid "+ink,borderRadius:26,boxShadow:"8px 10px 0 "+ink,marginBottom:24,
          transform:"translateX("+(current?(10+Math.sin(Math.PI*p)*12):0)+"px)"}}>
          <div style={{flexShrink:0,display:"grid",placeItems:"center",width:78,height:78,background:rows||i?accent:ink,
            color:"white",borderRadius:rows?18:44,fontSize:40,fontWeight:900}}>{rows?(k<excerpt?"✓":number(k+1)):evidence?(i?"✓":"×"):i?"B":"A"}</div>
          <Line text={text} width={w-192} size={rows?56:66} style={{color:current?ink:accent}}/>
          {current&&<div style={{position:"absolute",height:9,left:124,bottom:10,width:(w-188)*p,background:accent,borderRadius:9}}/>}
        </div>;
      })}
    </div>
  </>;
}


function Overlay(props) {
  const {scenes,cues,recipe} = props;
  const {fps} = useVideoConfig();
  const frame = useCurrentFrame();
  if (props.plates) return <Plate {...props} s={scenes[frame]}/>;
  const t = frame/fps;
  if(props.account==="shipinhao" && props.outro && t>=props.outro.start) {
    return <AbsoluteFill style={{fontFamily:sans}}><MagazineOutro outro={props.outro}/></AbsoluteFill>;
  }
  const s = scenes.find(x=>t>=x.start_s && t<x.end_s) || scenes.at(-1);
  const cue = cues.find(x=>t>=x.start && t<x.end);
  const age = (t-s.start_s)*rates[recipe.pacing];
  const enter = 1-Math.pow(1-clamp(age/.37),3);
  const phase = clamp((t-s.start_s)/s.duration_s);
  if (s.board?.route==="remotion_demo") {
    const wide=props.width>props.height;
    return <AbsoluteFill style={{fontFamily:sans,color:"white"}}>
      <Panel {...props} s={s} t={t} enter={enter} phase={phase}/>
      <div style={{position:"absolute",left:0,top:wide?"7%":"2%",width:"100%",height:"100%"}}>
        <Karaoke {...props} cue={cue} t={t} accent={themes[props.account][2]} pop={props.account==="tiktok"}/>
      </div>
    </AbsoluteFill>;
  }
  const Layout=layouts[recipe.template_id];
  return <AbsoluteFill style={{fontFamily:sans,color:"white"}}>
    <Layout {...props} s={s} cue={cue} t={t} enter={enter} age={age} phase={phase}/>
    <Demonstration {...props} s={s} phase={phase} enter={enter}/>
  </AbsoluteFill>;
}

const Studio = () => <Composition id="Studio" component={Overlay} fps={12} width={1080} height={1920}
  durationInFrames={120} calculateMetadata={({props})=>({width:props.width,height:props.height,
    durationInFrames:props.frames})}/>;
registerRoot(Studio);
