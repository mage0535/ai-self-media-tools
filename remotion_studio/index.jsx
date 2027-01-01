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

let context;
const ORPHAN_LEADING_PUNCT = /^[，。、！？；：）》」』.,!?;:)\]]/u;

function fitted(text, max, width, font=sans, weight=900, options={}) {
  context ??= document.createElement("canvas").getContext("2d");
  context.font = weight + " 100px " + font;
  const {highlightScale=1, letterSpacing=0, paddingX=0} = options || {};
  const scale = Number.isFinite(highlightScale) && highlightScale > 1 ? highlightScale : 1;
  const tracking = Number.isFinite(letterSpacing) && letterSpacing > 0 ? letterSpacing : 0;
  const usableWidth = Math.max(1, width - Math.max(0, paddingX) * 2);
  let bestSize = max;
  for (const line of String(text || "").split("\n")) {
    const rawExtent = Math.max(1, context.measureText(line).width);
    const glyphCount = Array.from(line).length;
    const trackingPx = Math.max(0, glyphCount - 1) * tracking;
    const avail = Math.max(1, usableWidth - trackingPx);
    const candidate = Math.floor((100 * avail) / (rawExtent * scale));
    if (candidate < bestSize) bestSize = candidate;
  }
  return Math.max(1, Math.min(max, bestSize));
}

function wrapCjkCaption(text, minChars=12, maxChars=16) {
  const raw = String(text || "").trim();
  if (!raw) return "";
  const cap = Math.max(minChars, maxChars);
  const charUnits = ch => /[\u0000-\u00ff]/.test(ch) ? 0.5 : 1.0;
  const outLines = [];
  for (const para of raw.split("\n")) {
    const chars = Array.from(para.trim());
    if (!chars.length) continue;
    let cur = "", units = 0;
    for (let i = 0; i < chars.length; i++) {
      const ch = chars[i];
      const u = charUnits(ch);
      const isOrphan = ORPHAN_LEADING_PUNCT.test(ch);
      const midLatinNum = cur.length > 0 && /[A-Za-z0-9%.]/.test(cur.at(-1)) && /[A-Za-z0-9%.]/.test(ch);
      if (units + u > cap && units >= minChars * 0.7 && !isOrphan && !midLatinNum) {
        outLines.push(cur.trimEnd());
        cur = ch === " " ? "" : ch;
        units = ch === " " ? 0 : u;
      } else {
        cur += ch;
        units += u;
      }
    }
    if (cur.trim()) outLines.push(cur.trim());
  }
  // Final guard: pull any accidental orphan leading punctuation back onto the previous line.
  for (let i = 1; i < outLines.length; i++) {
    while (outLines[i].length > 1 && ORPHAN_LEADING_PUNCT.test(outLines[i][0])) {
      outLines[i - 1] += outLines[i][0];
      outLines[i] = outLines[i].slice(1);
    }
  }
  return outLines.filter(Boolean).join("\n");
}

function resolveActiveCue(cues, t, scene, fps=12) {
  if (!Array.isArray(cues) || !cues.length) return undefined;
  const sStart = Number.isFinite(scene?.start_s) ? scene.start_s : -Infinity;
  const sEnd = Number.isFinite(scene?.end_s) ? scene.end_s : Infinity;
  // Prevent cross-cut drift: a cue belonging strictly outside the current scene window never bleeds in.
  const inScene = cue => cue && Number.isFinite(cue.start) && Number.isFinite(cue.end) && cue.end > sStart + 1e-4 && cue.start < sEnd - 1e-4;
  const exact = cues.find(x => inScene(x) && t >= x.start && t < x.end);
  if (exact) return exact;
  // Hold a phrase across a gap of up to one frame before the next one, so it does not flicker.
  // Never show a phrase before its voice starts.
  const frame = 1 / Math.max(1, fps);
  return cues.find(x => inScene(x) && t >= x.end
    && cues.some(next => inScene(next) && next.start > t && next.start - x.end <= frame + 1e-4));
}

function Subtitle({cue, y=72, size=78, font=sans, width=814, style, fitOptions, children}) {
  if (!cue) return null;
  const letterSpacing = typeof style?.letterSpacing === "number" ? style.letterSpacing : 0;
  const opts = {letterSpacing, ...(fitOptions || {})};
  return <div style={{position:"absolute", top:y+"%", left:"50%", transform:"translate(-50%, -50%)",
    textAlign:"center", whiteSpace:"pre", fontFamily:font, fontWeight:900, lineHeight:1.28,
    fontSize:fitted(cue.text,size,width,font,900,opts), ...style}}>{children || cue.text}</div>;
}

// Prefer measured word starts. Unsupported punctuation and spaces stay on the original line.
function Karaoke({cue,t,recipe,accent,english,pop,band=false,wide=false,caption_theme:captionTheme}) {
  if (!cue) return null;
  const tokens = cue.tokens;
  const active = tokens.findLastIndex(token => token.start <= t);
  const pulse = clamp((t - tokens[Math.max(0,active)].start) * 5 * rates[recipe.pacing]);
  const themeKey = captionTheme || recipe?.caption_theme || "";
  const isPop = pop || themeKey === "pop_bounce" || themeKey === "high_contrast_beast";
  const isWarm = themeKey === "warm_paper";
  const isBeast = themeKey === "high_contrast_beast";
  const activeColor = isWarm ? "#FFE082" : isBeast ? "#FACC15" : themeKey === "code_terminal" ? "#67E8F9" : accent;
  const boxStyle = themeKey === "frosted_glass"
    ? {background:"rgba(15,23,42,0.78)", backdropFilter:"blur(10px)", padding:"12px 26px", borderRadius:20, border:"1px solid rgba(255,255,255,0.26)"}
    : themeKey === "clean_news"
    ? {background:"rgba(15,23,42,0.90)", padding:"10px 24px", borderRadius:10, borderLeft:`8px solid ${activeColor}`}
    : themeKey === "code_terminal"
    ? {background:"rgba(2,6,23,0.92)", padding:"10px 24px", borderRadius:12, border:`2px solid ${activeColor}`, fontFamily:english?'"DejaVu Sans Mono", monospace':sans}
    : themeKey === "warm_paper"
    ? {background:"rgba(62,39,35,0.92)", padding:"12px 28px", borderRadius:32, border:"2px solid #FDE68A"}
    : themeKey === "high_contrast_beast"
    ? {background:"rgba(9,9,11,0.92)", padding:"10px 24px", borderRadius:14, border:"3px solid #FACC15"}
    : themeKey === "pop_bounce"
    ? {padding:"6px 18px"}
    : {};
  const padX = boxStyle.padding ? 28 : 0;
  const maxWidth = wide ? 1440 : 756;
  return <Subtitle cue={cue} y={band?50:isPop?69:71} size={wide?68:isBeast?90:isPop?86:80} font={english?latin:sans}
    width={maxWidth} fitOptions={{highlightScale:isPop?1.15:1.07, paddingX:padX}} style={{...stroke, lineHeight:1.34, ...boxStyle}}>
    {tokens.map(({word,leading,tail},i) => {
      const on = i === active;
      const numeric = recipe.highlight === "number" && /[0-9一二三四五六七八九十]/u.test(word);
      const lit = on || numeric;
      const lift = on && isPop ? Math.sin(Math.PI * clamp(pulse+.18)) : 0;
      return <React.Fragment key={i}>{leading}
        <span style={{display:"inline-block", position:"relative", color:lit?activeColor:"white",
          transform:"translateY("+(-11*lift)+"px) scale("+(1+(isPop?0.15:0.07)*lift)+")"}}>
          {word}
          {on && !isPop && <span style={{position:"absolute",height:6,left:0,bottom:1,
            width:(40+60*pulse)+"%",borderRadius:5,background:activeColor}}/>}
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

// The same approved board drives the editable base sheet and the timed foreground.
const themes = {
  douyin_pet:["#56341d","#8c3918","#ffd390","#fff7df","陪伴笔记"],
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
// 6 structural visual skins for <Plate> and <Panel>. All foreground/background pairs preserve >= 4.5:1 WCAG contrast.
const VISUAL_SKIN_PALETTES = {
  editorial_magazine: {
    ink:"#18181B", accent:"#9A3412", lime:"#FDE68A", paper:"#FAF7F0",
    cardBg:"#FFFFFF", cardInk:"#18181B", cardBorder:"2px solid #18181B", cardLeft:"12px solid #9A3412",
    cardShadow:"0 10px 24px #18181B14", radius:8, badgeRadius:4, dark:false,
    exShell:"#FAF7F0", exTitle:"#18181B", exCell:"#EDE6D8", exDone:"#FBBF24", exLit:"#FDBA74", exInk:"#18181B",
  },
  dark_terminal: {
    ink:"#E2E8F0", accent:"#22D3EE", lime:"#4ADE80", paper:"#0B1120",
    cardBg:"#111827", cardInk:"#F8FAFC", cardBorder:"2px solid #334155", cardLeft:"6px solid #22D3EE",
    cardShadow:"0 14px 32px #020617AA", radius:14, badgeRadius:10, dark:true,
    exShell:"#020617", exTitle:"#E2E8F0", exCell:"#1E293B", exDone:"#047857", exLit:"#0E7490", exInk:"#F8FAFC",
  },
  minimal_glass: {
    ink:"#0F172A", accent:"#0369A1", lime:"#BAE6FD", paper:"#F1F5F9",
    cardBg:"#FFFFFF", cardInk:"#0F172A", cardBorder:"1.5px solid #CBD5E1", cardLeft:null,
    cardShadow:"0 16px 36px #0F172A14", radius:28, badgeRadius:18, dark:false,
    exShell:"#FFFFFF", exTitle:"#0F172A", exCell:"#EEF3F8", exDone:"#0EA5E9", exLit:"#38BDF8", exInk:"#0F172A",
  },
  blueprint_grid: {
    ink:"#F8FAFC", accent:"#38BDF8", lime:"#67E8F9", paper:"#0A1E3C",
    cardBg:"#0F294D", cardInk:"#F8FAFC", cardBorder:"2px solid #38BDF8", cardLeft:null,
    cardShadow:"0 12px 26px #040D1F99", radius:12, badgeRadius:999, dark:true,
    exShell:"#07162C", exTitle:"#F8FAFC", exCell:"#102C54", exDone:"#0369A1", exLit:"#1D4ED8", exInk:"#F8FAFC",
  },
  pop_sticker: {
    ink:"#111111", accent:"#C2410C", lime:"#FACC15", paper:"#FFFBEB",
    cardBg:"#FFFFFF", cardInk:"#111111", cardBorder:"6px solid #111111", cardLeft:null,
    cardShadow:"12px 12px 0 #111111", radius:24, badgeRadius:24, dark:false,
    exShell:"#111111", exTitle:"#FFFFFF", exCell:"#FEF9C3", exDone:"#FACC15", exLit:"#FDE047", exInk:"#111111",
  },
  warm_journal: {
    ink:"#432818", accent:"#9C4221", lime:"#FBD38D", paper:"#FCF5E8",
    cardBg:"#FFFDF9", cardInk:"#432818", cardBorder:"2px solid #D6BC9B", cardLeft:"8px solid #C05621",
    cardShadow:"0 12px 24px #7B341E17", radius:20, badgeRadius:14, dark:false,
    exShell:"#F1DBB8", exTitle:"#432818", exCell:"#FFFBF3", exDone:"#F6AD55", exLit:"#FBC57A", exInk:"#432818",
  },
};

function resolveVisualSkin(recipe, explicitSkin) {
  const key = explicitSkin || recipe?.visual_skin || "";
  return VISUAL_SKIN_PALETTES[key] ? key : "";
}

// Light and lens for a drawn stage. Both stay behind the board and never touch its text.
const STAGE_LIGHT={
  crisp_workbench:"linear-gradient(100deg,#FFFFFF1F 0%,#FFFFFF00 38%)",
  cyan_rim_studio:"radial-gradient(ellipse at 50% 108%,#22D3EE4D 0%,#22D3EE00 46%)",
  warm_morning_window:"repeating-linear-gradient(112deg,#FFFFFF00 0 210px,#FFFFFF80 210px 330px)",
  ivory_editorial_daylight:"linear-gradient(200deg,#FFFFFFB3 0%,#FFFFFF00 42%)",
  golden_afternoon:"radial-gradient(circle at 96% 2%,#FDE047A6 0%,#FDE04700 44%)",
  airy_mint_daylight:"linear-gradient(180deg,#ECFEFFB3 0%,#ECFEFF00 40%)",
};
const STAGE_LENS={dynamic_wide_candid:1,steady_eye_level:1.03,clean_desk_demo:1.06,crisp_50mm_focus:1.1,gentle_intimate_35mm:1.14};
function Plate(props) {
  const {recipe}=props, light=STAGE_LIGHT[recipe?.lighting_mood], lens=STAGE_LENS[recipe?.camera_style]||1;
  if(!resolveVisualSkin(recipe,props.visual_skin)) return <StageArt {...props}/>;
  const {width,height,s}=props;
  return <AbsoluteFill style={{overflow:"hidden"}}>
    <AbsoluteFill style={{transform:`scale(${lens})`,transformOrigin:"50% 62%"}}><StageArt {...props}/></AbsoluteFill>
    {/* One soft spot per scene keeps backgrounds distinct. Plates cross-fade, so the scene number stays in the header. */}
    <div style={{position:"absolute",width:420,height:420,borderRadius:"50%",left:width*(.1+.37*s.scene%.8)-210,top:height*.9-210,
      background:VISUAL_SKIN_PALETTES[resolveVisualSkin(recipe,props.visual_skin)].lime,opacity:.16}}/>
    {light&&<AbsoluteFill style={{background:light}}/>}
  </AbsoluteFill>;
}
function StageArt({s,account,width,height,recipe,visual_skin:explicitSkin}) {
  const skinKey = resolveVisualSkin(recipe, explicitSkin);
  const wide=width>height;
  const n=s.scene;
  const tilt=n%2===0?-9:8;
  if (!skinKey) {
    const [ink,accent,lime,paper] = themes[account];
    return <AbsoluteFill style={{fontFamily:sans,background:paper,color:ink,overflow:"hidden"}}>
      <svg width={width} height={height}>
        <defs><pattern id="dots" width="36" height="36" patternUnits="userSpaceOnUse">
          <circle cx="12" cy="12" r="2.2" fill={accent} opacity=".18"/></pattern></defs>
        <rect width="100%" height="100%" fill="url(#dots)"/>
        <path d={wide?"M0 854 L1920 684 V1080 H0Z":"M0 1350 L1080 1266 V1920 H0Z"} fill={ink}/>
        <circle r={wide?570:430} cx={wide?1380:735} cy={wide?272:440} fill={accent} opacity=".1"/>
        <path d={"M-80 "+(height*.93)+"q"+width*.39+" -210 "+width*1.25+" -12"} stroke={lime} strokeWidth={24+n*2} fill="none" opacity=".8"/>
      </svg>
    </AbsoluteFill>;
  }
  const sk = VISUAL_SKIN_PALETTES[skinKey];
  if (skinKey === "editorial_magazine") {
    return <AbsoluteFill data-visual-skin={skinKey} style={{fontFamily:sans,background:sk.paper,color:sk.ink,overflow:"hidden"}}>
      <svg width={width} height={height}>
        <defs><pattern id="mag-columns" width="120" height="120" patternUnits="userSpaceOnUse">
          <line x1="0" y1="0" x2="0" y2="120" stroke="#18181B" strokeOpacity=".06" strokeWidth="1"/></pattern></defs>
        <rect width="100%" height="100%" fill="url(#mag-columns)"/>
        <rect x="0" y="0" width={wide?92:72} height={height} fill="#9A3412"/>
        <rect x={wide?1330:560} y={wide?760:1500} width={width} height={height} fill="#FBBF24"/>
      </svg>
    </AbsoluteFill>;
  }
  if (skinKey === "dark_terminal") {
    return <AbsoluteFill data-visual-skin={skinKey} style={{fontFamily:sans,background:"linear-gradient(180deg,#0F172A 0%,#0B1120 72%,#020617 100%)",color:sk.ink,overflow:"hidden"}}>
      <svg width={width} height={height}>
        <defs>
          <pattern id="term-dots" width="32" height="32" patternUnits="userSpaceOnUse">
            <circle cx="4" cy="4" r="1.8" fill="#38BDF8" opacity=".28"/></pattern>
          <radialGradient id="term-glow" cx="78%" cy="18%" r="48%">
            <stop offset="0%" stopColor="#22D3EE" stopOpacity=".32"/>
            <stop offset="100%" stopColor="#0B1120" stopOpacity="0"/>
          </radialGradient>
        </defs>
        <rect width="100%" height="100%" fill="url(#term-dots)"/>
        <rect width="100%" height="100%" fill="url(#term-glow)"/>
        <rect x="44" y="32" width={width-88} height={height-64} rx="22" fill="#0B1428" fillOpacity=".82" stroke="#38BDF8" strokeOpacity=".55" strokeWidth="3"/>
        {Array.from({length:wide?44:24},(_,i)=>{ const h=40+((i*67+n*41)%(wide?120:230));
          return <rect key={i} x={84+i*(wide?40:39)} y={height-70-h} width="24" height={h} fill={i%5===n%5?"#4ADE80":"#22D3EE"} opacity={i%5===n%5?.8:.34}/>;})}
      </svg>
    </AbsoluteFill>;
  }
  if (skinKey === "minimal_glass") {
    return <AbsoluteFill data-visual-skin={skinKey} style={{fontFamily:sans,background:"linear-gradient(145deg,#F8FAFC 0%,#E2E8F0 65%,#CBD5E1 100%)",color:sk.ink,overflow:"hidden"}}>
      <svg width={width} height={height}>
        <circle cx={width*0.82} cy={height*0.18} r={wide?340:300} fill="#38BDF8" opacity=".14"/>
        <circle cx={width*0.16} cy={height*0.56} r={wide?290:260} fill="#0284C7" opacity=".10"/>
        <circle cx={width*(n%2?.86:.2)} cy={height*(wide?1.04:.95)} r={wide?330:400} fill="#38BDF8" opacity=".62"/>
        <circle cx={width*(n%2?.34:.72)} cy={height*(wide?1.08:1.01)} r={wide?250:300} fill="#0369A1" opacity=".5"/>
      </svg>
    </AbsoluteFill>;
  }
  if (skinKey === "blueprint_grid") {
    return <AbsoluteFill data-visual-skin={skinKey} style={{fontFamily:sans,background:sk.paper,color:sk.ink,overflow:"hidden"}}>
      <svg width={width} height={height}>
        <defs>
          <pattern id="bp-minor" width="30" height="30" patternUnits="userSpaceOnUse">
            <path d="M 30 0 L 0 0 0 30" fill="none" stroke="#38BDF8" strokeOpacity=".16" strokeWidth="1"/>
          </pattern>
          <pattern id="bp-major" width="150" height="150" patternUnits="userSpaceOnUse">
            <rect width="150" height="150" fill="url(#bp-minor)"/>
            <path d="M 150 0 L 0 0 0 150" fill="none" stroke="#38BDF8" strokeOpacity=".34" strokeWidth="2"/>
          </pattern>
          <radialGradient id="bp-glow" cx="22%" cy="20%" r="50%">
            <stop offset="0%" stopColor="#38BDF8" stopOpacity=".28"/>
            <stop offset="100%" stopColor="#0A1E3C" stopOpacity="0"/>
          </radialGradient>
        </defs>
        <rect width="100%" height="100%" fill="url(#bp-major)"/>
        <rect width="100%" height="100%" fill="url(#bp-glow)"/>
        <rect x="44" y="36" width={width-88} height={height-72} fill="none" stroke="#67E8F9" strokeOpacity=".6" strokeWidth="2.5"/>
        {Array.from({length:12},(_,i)=><line key={i} x1={80+i*140} y1="36" x2={80+i*140} y2="54" stroke="#67E8F9" strokeWidth="2.5"/>)}
        {[90,160,230].map(r=><circle key={r} cx={wide?330:290} cy={height-(wide?150:290)} r={wide?r*.62:r} fill="none" stroke="#67E8F9" strokeWidth="3" strokeDasharray={r===160?"18 12":null} opacity=".6"/>)}
        <path d={`M ${wide?160:30} ${height-(wide?150:290)} H ${wide?500:550} M ${wide?330:290} ${height-(wide?310:550)} V ${height-40}`} stroke="#67E8F9" strokeWidth="2" opacity=".6"/>
        <path d={`M ${width-(wide?620:560)} ${height-(wide?90:150)} V ${height-(wide?200:330)} H ${width-(wide?150:110)} V ${height-(wide?90:150)} Z`} fill="none" stroke="#67E8F9" strokeWidth="3" opacity=".75"/>
      </svg>
    </AbsoluteFill>;
  }
  if (skinKey === "pop_sticker") {
    return <AbsoluteFill data-visual-skin={skinKey} style={{fontFamily:sans,background:sk.paper,color:sk.ink,overflow:"hidden"}}>
      <svg width={width} height={height}>
        <defs><pattern id="pop-halftone" width="28" height="28" patternUnits="userSpaceOnUse">
          <circle cx="14" cy="14" r="3.2" fill="#F59E0B" opacity=".25"/></pattern></defs>
        <rect width="100%" height="100%" fill="url(#pop-halftone)"/>
        <polygon points={wide?"0,830 1920,710 1920,1080 0,1080":"0,1340 1080,1250 1080,1920 0,1920"} fill="#111111"/>
        <rect x={wide?1540:760} y={wide?740:1290} width="260" height="58" rx="16" fill="#FACC15" stroke="#111111" strokeWidth="5" opacity=".88" transform={`rotate(${tilt} ${wide?1670:890} ${wide?769:1319})`}/>
      </svg>
    </AbsoluteFill>;
  }
  // warm_journal
  return <AbsoluteFill data-visual-skin={skinKey} style={{fontFamily:sans,background:sk.paper,color:sk.ink,overflow:"hidden"}}>
    <svg width={width} height={height}>
      <defs><pattern id="journal-ruled" width="100" height="46" patternUnits="userSpaceOnUse">
        <line x1="0" y1="45" x2="100" y2="45" stroke="#C05621" strokeOpacity=".16" strokeWidth="1.5"/></pattern></defs>
      <rect width="100%" height="100%" fill="url(#journal-ruled)"/>
      <line x1={wide?104:78} y1="0" x2={wide?104:78} y2={height} stroke="#E53E3E" strokeOpacity=".22" strokeWidth="2"/>
      <rect x={width/2-130} y={wide?22:48} width="260" height="44" rx="8" fill="#FBD38D" opacity=".85" transform={`rotate(-3 ${width/2} 60)`}/>
      <path d={"M0 "+(height-(wide?130:250))+Array.from({length:19},(_,i)=>" L"+Math.round((i+1)*width/19)+" "+(height-(wide?130:250)+(i%2?0:26))).join("")+" V"+height+" H0Z"} fill="#9C5B34"/>
      {Array.from({length:wide?9:15},(_,i)=><circle key={i} cx={wide?50:38} cy={90+i*118} r="17" fill="#9C5B34"/>)}
    </svg>
  </AbsoluteFill>;
}
// Break only at natural word boundaries. Never hide a qualifier or silently elide a number.
function Copy({text,width,size,english,style,cell=false}) {
  const font=english?latin:sans;
  let lines=text;
  if (fitted(text,size,width,font) < size*.79) {
    const parts=english?text.split(/\s+/u):Array.from(text);
    const sep=english?" ":"";
    let best=0;
    for(let i=1;i<parts.length;i++) {
      if (!english && (/^[，。、！？；：）]/u.test(parts[i]) ||
          /[A-Za-z0-9]/.test(parts[i-1]) && /[A-Za-z0-9%]/.test(parts[i]))) continue;
      const split=parts.slice(0,i).join(sep)+"\n"+parts.slice(i).join(sep);
      const value=fitted(split,1000,width,font);
      if(value>best){ best=value; lines=split; }
    }
  }
  // Only a matrix cell with an unbroken long identifier needs a hard wrap.
  if(cell && !lines.includes("\n") && fitted(text,size,width,font)<24) {
    const chars=Array.from(text), mid=Math.ceil(chars.length/2);
    lines=chars.slice(0,mid).join("")+"\n"+chars.slice(mid).join("");
  }
  return <div style={{fontFamily:font,whiteSpace:"pre",fontSize:fitted(lines,size,width,font),
    lineHeight:1.18,fontWeight:900,...style}}>{lines}</div>;
}

const labels={
  compare:[["对照 A","对照 B"],["A","B"]],
  io:[["输入","输出"],["Input","Output"]],
  branch:[["条件","结果"],["If","Then"]],
  observation:[["观察","回应"],["Notice","Respond"]],
};

// "If" and "Then" carry the direction. A detached arrowhead reads as a glyph in small mobile layouts.
const branchConnector=english=>english?"M400 0V66":"M400 0V48M377 28L400 53L423 28";

// The spoken item and the read-through inside the current phrase, shared by every composition.
function boardFocus(s,t) {
  const {kind,items}=s.board, times=s.item_times;
  if (!Array.isArray(items)||!Array.isArray(times)||times.length!==items.length ||
      !["source","steps","metric",...Object.keys(labels)].includes(kind))
    throw new Error("unverified_board");
  const named=spokenRow(items.map(x=>[x]),s,t,true);
  const active=named>=0 && t>=times[named]?named:-1;
  const beat=s.beats[Math.max(0,s.beats.findLastIndex(b=>b.at<=t))];
  return {kind,items,active,beat,progress:clamp((t-beat.at)/Math.max(.05,beat.end-beat.at))};
}

// Fixed relation words only. Steps and sources keep their order.
function boardTags(kind,count,english) {
  if(labels[kind]) return labels[kind][Number(english)];
  if(kind==="metric") return english?["Key","Note"]:["重点","说明"];
  return Array.from({length:count},(_,i)=>kind==="source"&&i===count-1?(english?"Result":"结果"):String(i+1).padStart(2,"0"));
}

// Only reviewed values enter the graphics. The display clock is shared with speech.
function Diagram({s,t,english,account,w,theme,skinKey=""}) {
  const sk=skinKey?VISUAL_SKIN_PALETTES[skinKey]:null;
  const [ink,accent,lime]=sk?[sk.ink,sk.accent,sk.lime]:theme;
  const times=s.item_times;
  const {kind,items,active:k,beat,progress:p}=boardFocus(s,t);
  const tween=1-Math.pow(1-clamp((t-beat.at)/.25),3);
  // Move the highlighter through the current takeaway in step with its spoken explanation.
  const fill=100*p;
  const cardBg=sk?sk.cardBg:"#fff";
  const cardInk=sk?sk.cardInk:ink;
  const focus=sk?.dark
    ? `linear-gradient(90deg, ${sk.exDone} ${fill}%, ${sk.cardBg} ${fill+8}%)`
    : "linear-gradient(90deg,"+lime+" "+fill+"%, "+lime+"44 "+(fill+6)+"%) "+cardBg;
  const radius=sk?sk.radius:(account==="shipinhao"?7:account==="tiktok"?44:26);
  const thick=!sk && ["kuaishou","tiktok"].includes(account);
  const shell=sk
    ? {boxSizing:"border-box",borderRadius:radius,background:cardBg,color:cardInk,
       border:sk.cardBorder,...(sk.cardLeft?{borderLeft:sk.cardLeft}:{}),boxShadow:sk.cardShadow}
    : {boxSizing:"border-box",borderRadius:radius,background:"#fff",
       border:(thick?6:4)+"px solid "+ink,boxShadow:thick?"12px 12px 0 "+ink:"0 14px 0 "+ink+"24"};
  const badgeBg = active => sk?.dark ? (active ? lime : accent) : (active ? ink : accent);
  const badgeFg = active => sk?.dark ? "#08101D" : "white";
  const badgeRadius = rounded => sk ? (skinKey==="blueprint_grid" ? 999 : sk.badgeRadius) : (rounded ? 60 : 14);
  const marker=<div style={{position:"absolute",left:(6+p*66)+"%",bottom:10,width:"22%",
    height:9,borderRadius:6,background:sk?.dark?lime:accent,opacity:.94}}/>;
  const row=(i,h,idx,rounded=false)=><div key={i} style={{...shell,position:"relative",display:"flex",gap:24,
    padding:"0 29px",alignItems:"center",height:h,background:i===k?focus:cardBg,
    transform:"translateX("+(i===k?12*tween:0)+"px)",marginBottom:16}}>
    <div style={{flexShrink:0,display:"grid",placeItems:"center",minWidth:84,padding:"0 9px",height:h<145?70:84,
      borderRadius:badgeRadius(rounded),background:badgeBg(i===k),color:badgeFg(i===k),whiteSpace:"nowrap",fontSize:english?32:38,fontWeight:900}}>
      {idx}</div>
    <Copy text={items[i]} width={w-(english?305:245)} size={Math.min(61,(h-34)/2.4)} english={english} style={{color:cardInk}}/>
    {i===k&&marker}
  </div>;
  if(kind==="steps") {
    const h=Math.min(192,Math.floor(474/items.length));
    return items.map((_,i)=>row(i,h,number(i+1)));
  }
  if(kind==="source") {
    const n=items.length-1, h=450/n;
    return <div style={{...shell,position:"relative",height:472}}>
      <svg viewBox="0 0 100 100" width="100%" height="100%" preserveAspectRatio="none" fill="none">
        {items.slice(0,n).map((_,i)=><path key={i} d={"M42 "+(100*(i+.5)/n)+" Q51 "+(100*(i+.5)/n)+" 55 50"}
          stroke={accent} strokeWidth=".9" pathLength="1" strokeDasharray="1"
          strokeDashoffset={1-clamp((t-times[i])*2.4)}/>)}
        <path d="M54 47L57 50L54 53Z" fill={accent}/>
      </svg>
      {items.map((text,i)=>{
        const dest=i===n;
        const nodeBg = i===k ? focus : dest ? (sk?.dark ? accent : ink) : (sk?.dark ? sk.exCell : "#edf3f3");
        const nodeFg = sk?.dark ? (dest && i!==k ? "#061220" : cardInk) : (dest && i!==k ? "white" : ink);
        return <div key={i} style={{position:"absolute",left:dest?"57%":"3%",width:"40%",
          top:dest?"25%":(100*(i+.5)/n)+"%",transform:dest?"":"translateY(-50%)",height:dest?"50%":Math.min(176,h-16),
          display:"grid",placeItems:"center",textAlign:"center",borderRadius:radius,
          background:nodeBg,color:nodeFg}}>
          <Copy text={text} width={w*.37} size={dest?54:46} english={english}/>
        </div>;
      })}
      {marker}
    </div>;
  }
  if(kind==="metric") return <div style={{...shell,position:"relative",height:452,padding:"24px 32px"}}>
    <div style={{height:207,display:"flex",alignItems:"center",gap:32,background:k===0?focus:cardBg,borderRadius:radius}}>
      <div style={{width:24,height:140,borderRadius:16,background:k?accent:lime}}/>
      <Copy text={items[0]} width={w-148} size={78} english={english} style={{color:sk?.dark?lime:accent}}/>
    </div>
    <div style={{display:"flex",alignItems:"center",padding:"0 20px",height:161,borderRadius:radius,background:k===1?focus:(sk?.dark?sk.exCell:"#eef3ef")}}>
      <Copy text={items[1]} width={w-130} size={54} english={english} style={{color:cardInk}}/>
    </div>{marker}
  </div>;
  const tags=labels[kind][Number(english)];
  if(kind==="compare") return items.map((_,i)=>row(i,208,tags[i],true));
  if(kind==="observation") return <div style={{borderLeft:"10px solid "+accent,paddingLeft:14}}>
    {items.map((_,i)=>row(i,194,tags[i],true))}
  </div>;
  if(kind==="branch") return <>
    {row(0,182,tags[0])}
    <svg width={w} height="66" viewBox="0 0 800 66" style={{display:"block"}} fill="none" stroke={accent} strokeWidth="10">
      <path d={branchConnector(english)}/></svg>
    {row(1,182,tags[1])}
  </>;
  return items.map((text,i)=><div key={i} style={{...shell,position:"relative",height:224,padding:"18px 32px",
    background:i===k?focus:cardBg,marginBottom:18,borderTopLeftRadius:i?5:radius,borderTopRightRadius:i?radius:5}}>
    <Line text={tags[i]} width={w-92} size={34} style={{color:sk?.dark?lime:accent,marginBottom:6}}/>
    <Copy text={text} width={w-92} size={50} english={english} style={{color:cardInk}}/>{i===k&&marker}
  </div>);
}

// Design units are shared between the scrolling portrait lesson and the wide workbench.
// Keep the *whole* demonstration visible, including when a presenter enters mid-scene.
function exampleLayout(wide,host,english) {
  if(wide) return host
    ? {diagram:[112,230,960,.71],example:[832,224,.69]}
    : {diagram:[114,213,958,.85],example:[967,211,.96]};
  return {diagram:[91,english?390:360,1210,.68],
    example:host?[386,794,.65]:[91,english?780:759,1]};
}

function cueTerms(text) {
  const parts=text.normalize("NFKC").toLowerCase().replace(/(\d)\s+(?=元|%)/gu,"$1")
    .match(/(?:[$€£¥]|第)?\d+(?:[.]\d+)?(?:元|%|行)?|[a-z]+|[\u4e00-\u9fff]+/gu)||[];
  const terms=[];
  for(const word of parts) {
    if(/\d/.test(word)) {
      if(/^[€$¥£]|[元%行]$/.test(word)) terms.push(word);
    } else if(/^[a-z]/.test(word)) {
      if(word.length>3 && !/^(this|that|with|from|your|then|will|have|when|only|into|same)$/.test(word)) terms.push(word);
    } else {
      for(const {segment} of segmenter.segment(word))
        if(segment.length>=2 && !/^(这个|一个|自己|我们|然后|如果|可以|需要|没有|就是|还是|已经|一下|不要|两个|现在|这里|先看|打开)$/.test(segment))
          terms.push(segment);
    }
  }
  return terms;
}

// Only a row accounting for every matched term is unique. A shared value alone
// is ambiguous, but the spoken key plus that value may identify a single row.
function spokenRow(rows,s,t,diagram=false) {
  const i=s.beats?.findIndex(b=>b.at<=t && t<b.end);
  const cue=s.beats?.[i];
  if(!cue?.text) return -1;
  const keys=rows.map(row=>new Set(row.flatMap(cueTerms)));
  const match=text=>{
    const terms=cueTerms(text).filter(w=>keys.some(k=>k.has(w)));
    if(!terms.length) return null;
    const hits=keys.flatMap((k,j)=>terms.every(w=>k.has(w))?[j]:[]);
    return hits.length===1?hits[0]:-1;
  };
  const named=match(cue.text);
  const times=s.item_times||[], active=times.findLastIndex(at=>at<=t);
  const previous=s.beats[i-1], next=s.beats[i+1];
  const continues=b=>/[,，:：]\s*$/u.test(b?.text||"");
  if(active>=0 && times.filter(at=>at===times[active]).length===1){
    // A noun repeated in a subordinate clause must not rewind an ordered procedure.
    if(diagram && s.board.kind==="steps" && named!==null && named>=0 && named<active &&
       continues(previous) && times[active]<cue.at && match(previous.text)===active) return active;
    // A paraphrased lead-in can use a row only when BOTH the active label and
    // its linked clause identify it, with no other step between the two.
    if(!diagram && named===null && continues(cue) && next?.text && s.board.items?.[active] &&
       times[active]>=cue.at-.01 && next.at<(times[active+1]??Infinity)){
      const key=match(s.board.items[active]);
      if(key!==null && key>=0 && key===match(next.text)) return key;
    }
  }
  return named??-1;
}

function sharedLabels(rows,s,t) {
  const phrase=s.beats?.find(b=>b.at<=t && t<b.end)?.text;
  if(!phrase) return false;
  const words=new Set(cueTerms(phrase));
  const keys=rows.map(([key])=>cueTerms(key));
  return keys.every((terms,i)=>terms.some(w=>words.has(w)&&keys.every((k,j)=>j===i||!k.includes(w))));
}

const segmenter=new Intl.Segmenter("zh",{granularity:"word"});

function exampleState(s,t) {
  const {kind,rows,focus,empty_rows=[]}=s.board.example||{};
  if(!["grid","list","flow","timeline","diff","device","contrast"].includes(kind) ||
      !Array.isArray(rows)||rows.length<2||rows.length>3||!Number.isInteger(focus)||!rows[focus]||
      !Array.isArray(empty_rows)||empty_rows.some(i=>!Number.isInteger(i)||!rows[i]||
        !/^(空白|留空|空白格|空单元格|blank|empty cell|left blank)$/i.test(rows[i][1]))||
      rows.some(pair=>!Array.isArray(pair)||pair.length!==2||pair.some(v=>typeof v!=="string"||!v.trim())))
    throw new Error("invalid_demonstration");
  const start=s.speech_start??s.start_s;
  if(kind==="contrast" && (rows.length!==3 || empty_rows.length ||
      new Set(rows.map(([k])=>k.toLowerCase())).size!==3 ||
      new Set(rows.slice(1).map(([,v])=>v.normalize("NFKC").toLowerCase().replace(/\s+/gu," "))).size!==2))
    throw new Error("invalid_contrast");
  // Walk from input to result on each narrated comparison; never mark a different row.
  // The first literal label can occur several seconds into the explanation.
  // Read the example with the spoken phrases, including the unlabeled lead-in.
  const cues=s.beats?.length?s.beats.map(b=>b.at):s.item_times;
  const times=[start,...cues.filter(at=>at>start+.03 && at<s.speech_end)];
  const i=Math.max(0,times.findLastIndex(at=>at<=t));
  const read=clamp((t-times[i])/Math.max(.05,(times[i+1]??s.speech_end)-times[i]));
  // Keep a continuous read-through beneath phrase cues. Phrase progress alone
  // restarts on every boundary and can leave a long demonstration visually static.
  const progress=clamp((t-start)/Math.max(.05,s.speech_end-start));
  const quoted=[...(s.board.speech||"").matchAll(/「([^「」]+)」|“([^“”]+)”|"([^"]+)"/gu)];
  const command=(s.board.speech||"").match(/(?:^|[。！？.!?]\s*)(?:输入|提示词|键入|Enter|Type|Prompt)[：:]\s*([^。！？.!?]+)[。！？.!?]/iu);
  const quote=quoted.length===1?quoted[0][0]:!quoted.length && command?command[1]:"";
  return {kind,progress,quote,rows:rows.map(([a,b],n)=>[a,empty_rows.includes(n)?"":b]),
    focus:spokenRow(rows,s,t),read,h:354/rows.length};
}

// The approved matrix is the sole visual source. Citation keys never determine layout.
function displayMatrix(matrix) {
  const {columns,rows}=matrix||{};
  if(!Array.isArray(columns)||columns.length!==3||!Array.isArray(rows)||![2,3].includes(rows.length)
     ||rows.some(r=>!Array.isArray(r?.values)||r.values.length!==2)) throw new Error("invalid_matrix");
  const cells=[columns,...rows.map(({field,values})=>[field,...values])];
  if(cells.flat().some(v=>typeof v!=="string"||!v.trim())) throw new Error("invalid_matrix");
  return cells;
}

// Use real phrase and word boundaries. Split a single long pause only when there
// is no boundary. Quantize conservatively for the 12 fps overlay (26 frames).
function tableBeats(s,cues) {
  const start=s.start_s??s.speech_start,end=(s.end_s??s.speech_end)-(s.outro_duration_s||0);
  if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start) throw new Error("invalid_table_clock");
  const phrases=[s.speech_start,s.speech_end,...(s.beats||[]).map(b=>b.at),...cues.map(c=>c.start)];
  const words=cues.flatMap(c=>(c.tokens||[]).map(w=>w.start));
  const cuts=[start];
  while(end-cuts.at(-1)>26/12) {
    const at=cuts.at(-1), target=at+(end-at)/Math.ceil((end-at)/(26/12));
    const pick=times=>times.filter(t=>t>=at+.65 && t<=at+26/12 && t<end-.35)
      .sort((a,b)=>Math.abs(a-target)-Math.abs(b-target))[0];
    cuts.push(pick(phrases)??pick(words)??target);
  }
  return [...cuts,end];
}

// Follow the spoken clock once. Keep every operand in view, then carry the
// evidence forward to the conclusion. Never certify an example as a real fact.
function readingPhase(s,t,cues) {
  const cuts=tableBeats(s,cues);
  const i=Math.max(0,cuts.slice(0,-1).findLastIndex(at=>at<=t));
  const through=clamp((t-cuts[i])/(cuts[i+1]-cuts[i]));
  const mid=(cuts[0]+cuts.at(-1))/2;
  const pivot=cuts.filter(v=>Math.abs(v-mid)<(cuts.at(-1)-cuts[0])*.14)
    .sort((a,b)=>Math.abs(a-mid)-Math.abs(b-mid))[0]??mid;
  return {result:t>=pivot, progress:(i+through)/(cuts.length-1)};
}

// A page is a spoken clause. Resolve its first operand at the page boundary,
// then follow subsequent mentions, even when the speaker revisits an earlier row.
function evidenceCell(matrix,s,t,cues,fallback) {
  const norm=x=>x.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu,"");
  const words=cues.flatMap((c,page)=>(c.tokens||[]).filter(w=>w.start>=s.speech_start-.001 &&
    w.start<s.speech_end && typeof w.word==="string").map(w=>({page,start:w.start,key:norm(w.word)})));
  // Timeline cells display numerals while the voice may pronounce the same hour.
  const clock=v=>v.replace(/(?<!\d)([01]?\d|2[0-4])(?=点|时|小时)/gu,(_,digits)=>{
    const n=Number(digits),z="零一二三四五六七八九";
    return n<10?z[n]:(n>=20?"二":"")+"十"+(n%10?z[n%10]:"");
  });
  const cells=matrix.slice(1).flatMap((row,r)=>row.flatMap((v,c)=>{
    // Include a labelled value ("Added: Friday") without losing the full phrase.
    const names=[v,...v.split(/[:：·]/u)];
    if(s.board?.example?.kind==="diff"){
      // A correction cell contains both the mistaken value and its replacement.
      // Only the replacement is a cue for this cell. Preserve normal row references.
      const correction=v.match(/^(?:误|错)(?:为)?[^→]+→(?:正|改为|应为)\s*(.+)$/u);
      if(correction)names.push(correction[1],clock(correction[1]));
    }
    if(s.board?.example?.kind==="timeline"){
      const time=v.match(/^\d{1,2}(?:点|时)/u);
      if(time)names.push(time[0]);
      names.push(...names.map(clock));
    }
    return [...new Set(names.map(norm))].filter(k=>k.length>=2 &&
      !/^(a|an|the|of|in|on|to|for|and|from|with|at|or|is|it|not)$/u.test(k))
      .map(k=>({r,c,k}));
  }));
  let page=-1,hit=null,until=0;
  const stream=words.map(w=>w.key).join("");
  let end=0,offset=0;
  const ends=new Set(words.map(w=>end+=w.key.length));
  for(const w of words){
    if(w.start<=t)page=w.page;
    else if(page!==w.page || hit?.page===page)break;
    for(let j=0;j<w.key.length;j++){
      const pos=offset+j;
      if(pos<until)continue;
      const matches=cells.filter(({k})=>stream.startsWith(k,pos) &&
        (/\p{Script=Han}/u.test(k) || (!j && ends.has(pos+k.length))));
      if(!matches.length)continue;
      const best=matches.sort((a,b)=>b.k.length-a.k.length)[0];
      const tied=matches.filter(x=>x.k===best.k);
      if(tied.every(x=>x.r===best.r)){
        hit={row:best.r,column:tied.length===1?best.c:-1,page:w.page};
        until=pos+best.k.length;
      }
    }
    offset+=w.key.length;
  }
  return hit??{row:fallback,column:-1};
}

function evidenceFocus(matrix,s,t,cues,fallback) {
  return evidenceCell(matrix,s,t,cues,fallback).row;
}

function evidenceSummary(s,english) {
  const {kind,matrix}=s.board.example;
  const board=s.board;
  if(kind==="contrast"){
    if(board.kind==="branch") return board.items.at(-1);
    const [subject,change]=matrix.rows;
    return subject.values[0]+" · "+change.field+"  "+change.values.join(" / ");
  }
  if(kind==="diff" && matrix.rows.length===2){
    const [a,b]=matrix.rows;
    if(a.values[0]===b.values[0]) return a.values[0]+"  "+a.values[1]+" → "+b.values[1];
  }
  if(kind==="flow" && board.kind==="steps"){
    // The final spoken condition can be absent from the shorter step captions.
    const lines=board.speech.split(/[。！？!?]|\.\s+/u).map(line=>line.trim()).filter(Boolean);
    const clause=lines.at(-1);
    if(clause && clause.length<=(english?48:22)) return clause;
  }
  return board.items.at(-1);
}

// One reading of the approved example: which row is spoken, and whether the result stage has begun.
function evidenceModel(s,t,cues,english) {
  const {kind,rows}=exampleState(s,t);
  const paired=!["contrast","grid","diff"].includes(kind);
  const matrix=paired?[english?["Record","Value"]:["核验记录","数值或状态"],...rows]:displayMatrix(s.board.example.matrix);
  const {result,progress}=readingPhase(s,t,cues);
  const target=["contrast","flow","timeline"].includes(kind)?matrix.length-2:s.board.example.focus;
  const {row,column}=evidenceCell(matrix,s,t,cues,result?target:0);
  const title=result&&kind==="timeline"&&row>=0?matrix[row+1].join(" · "):result?evidenceSummary(s,english):s.board.anchor;
  const badge=english?(result?"Example · Result":"Example · Check"):(result?"示例 · 核对结果":"示例 · 核验依据");
  return {kind,paired,matrix,result,progress,row,column,title,badge};
}

function Example({s,t,theme,english,cues=[],skinKey=""}) {
  const sk=skinKey?VISUAL_SKIN_PALETTES[skinKey]:null;
  const [ink,accent,lime]=sk?[sk.ink,sk.accent,sk.lime]:theme;
  const shellBg=sk?sk.exShell:ink;
  const cellInk=sk?sk.exInk:ink, onShell=sk?sk.exTitle:"#ffffff";
  const {kind,rows,focus,h,read,progress,quote}=exampleState(s,t);
  const showQuote=quote && fitted(quote,32,598)>=25;
  if(["contrast","grid","diff","flow","timeline"].includes(kind)) {
    const {paired,matrix,result,progress:step,row:active,column,title,badge}=evidenceModel(s,t,cues,english);
    const last=matrix.length-2;
    const widths=paired?[408,418]:kind==="contrast"?[210,305,305]:[256,260,304];
    const height=304/(last+1);
    return <div data-evidence={kind} data-active-row={active} data-active-column={column} data-stage={result?"result":"basis"}
      style={{width:864,height:454,boxSizing:"border-box",padding:"0 16px",borderRadius:sk?sk.radius:24,
        background:shellBg,border:sk?.dark?sk.cardBorder:skinKey==="pop_sticker"?"6px solid #111111":sk?"3px solid "+sk.accent:null,
        boxShadow:skinKey==="pop_sticker"?"10px 10px 0 #111111":null,fontVariantNumeric:"tabular-nums"}}>
      <div style={{height:78,display:"flex",gap:16,alignItems:"center",color:onShell}}>
        <div style={{background:result?lime:onShell+"1F",color:result?"#0B1120":onShell,padding:"9px 13px",borderRadius:12}}>
          <Line text={badge} width={218} size={29}/></div>
        <Line text={title} size={35} width={564}/>
      </div>
      {matrix.map((row,r)=><div key={r} style={{display:"flex",gap:6,height:r?height:62}}>
        {row.map((text,c)=>{
          const heading=!r, lit=r===active+1;
          const fill=step*100;
          const emphasis=result&&lit;
          const base = sk
            ? (emphasis ? sk.exLit : lit ? sk.exCell : sk.exCell)
            : (emphasis ? "#c2fff0" : lit ? "#d0e7ff" : "#edf2fa");
          const done = sk
            ? (emphasis ? sk.exDone : lit ? sk.exLit : sk.exDone)
            : (emphasis ? lime : lit ? "#84c6ff" : "#b0d5f5");
          const bg="linear-gradient(90deg,"+done+" "+fill+"%,"+base+" "+(fill+2)+"%)";
          return <div key={c} data-cell={r+"-"+c} style={{width:widths[c],height:r?height-6:56,borderRadius:10,
            display:"flex",alignItems:"center",justifyContent:"center",textAlign:"center",
            color:heading?onShell:cellInk,background:heading?onShell+(result?"2E":"18"):bg,
            boxShadow:lit?(column===c?"inset 0 0 0 6px ":"inset 0 -7px ")+(sk?.dark?lime:accent):"none"}}>
            <Copy cell text={text} width={widths[c]-18} size={heading?29:matrix.length===3?42:36} english={english}/>
          </div>;
        })}
      </div>)}
    </div>;
  }
  const list=kind==="list", device=kind==="device";
  const pairedTags=list && sharedLabels(rows,s,t);
  const marker=sk?.dark?"#94A3B844":ink+"31";
  const face=(text,w,fg)=><Copy text={text} width={w-28} size={rows.length===2?48:english?34:39}
    english={english} style={{textAlign:"left",...(fg?{color:fg}:{})}}/>;
  // Sweep across the whole relation on each phrase, even if no single cell was named.
  const sweep=sk?.dark
    ? `linear-gradient(90deg,${sk.exDone} ${read*100}%,${sk.exCell} ${read*100+6}%)`
    : "linear-gradient(90deg,"+lime+" "+(read*100)+"%,"+lime+"32 "+(read*100+5)+"%)";
  const wash="linear-gradient(90deg,"+accent+"38 "+(progress*100)+"%,transparent "+(progress*100+3)+"%)";
  const innerBg=sk?.dark?sk.cardBg:"white";
  return <div style={{background:shellBg,width:864,height:454,boxSizing:"border-box",padding:"0 12px 12px",
    borderRadius:device?54:(sk?sk.radius:28),boxShadow:skinKey==="pop_sticker"?"10px 10px 0 #111111":"0 13px 0 "+shellBg+"36",fontVariantNumeric:"tabular-nums"}}>
    <div style={{height:76,display:"flex",alignItems:"center",padding:"0 24px",gap:21}}>
      <div style={{color:sk?onShell:lime,fontSize:37,fontWeight:900}}>{english?"Example":"演示示例"}</div>
      {showQuote?<Line text={quote} width={598} size={32} style={{color:onShell}}/>:
        device?<><div style={{marginLeft:"auto",height:18,width:105,borderRadius:30,background:onShell}}/>
        <div style={{height:20,width:20,borderRadius:30,background:lime}}/></>:
        <div style={{background:onShell+"42",height:6,flexGrow:1}}>
          <div style={{width:"20%",marginLeft:read*80+"%",height:"100%",background:lime}}/>
        </div>}
    </div>
    <div style={{background:innerBg,borderRadius:device?42:18,overflow:"hidden"}}>
      {rows.map(([a,b],i)=>{
        const chosen=i===focus;
        const tint=chosen?accent:marker;
        const left=392;
        return <div key={i} style={{height:h,position:"relative",display:"flex",alignItems:"center",
          background:chosen?sweep:wash+(sk?.dark?` ${sk.exCell}`:(i%2?" "+ink+"0a":" white")),
          boxShadow:chosen?"inset 0 0 0 6px "+(sk?.dark?lime:accent):"inset 0 -3px "+marker}}>
          {list&&<svg width="87" height="66" viewBox="0 0 87 66">
            <circle cx="46" cy="33" r={chosen?14:9} fill={chosen?accent:cellInk}/></svg>}
          {device&&<div style={{width:44}}/>}
          <div style={{width:left,textAlign:"center",display:"grid",justifyContent:"start",paddingLeft:list?14:0}}>
            {list?<div style={{padding:"6px 10px",borderRadius:13,
              border:"3px solid "+(pairedTags?accent:marker),background:pairedTags?(sk?.dark?sk.exDone:lime):innerBg,
              transform:"translateX("+(pairedTags?8*read:0)+"px)"}}>{face(a,left-26,cellInk)}</div>:face(a,left,cellInk)}
          </div>
          <div style={{display:"grid",justifyContent:"center",flex:1,
            background:chosen?(sk?.dark?accent:ink):(sk?.dark?"#1E293B":ink+"10"),
            color:chosen?(sk?.dark?"#061220":"white"):cellInk,
            padding:"11px 0",marginRight:24,borderRadius:52}}>
            {b?face(b,list?310:366,chosen?(sk?.dark?"#061220":"white"):cellInk):<div style={{width:274,height:58,
              border:"3px dashed "+tint,background:innerBg,borderRadius:5}}/>}
          </div>
          {chosen&&<div style={{position:"absolute",bottom:0,left:0,background:sk?.dark?lime:accent,
            width:100*read+"%",height:12}}/>}
        </div>;
      })}
    </div>
  </div>;
}

function PanelHeader({skinKey,brand,s,scenes,phase,wide,english,headline,anchor,theme}) {
  const sk = VISUAL_SKIN_PALETTES[skinKey];
  const [, , , , fallbackBrand] = theme;
  const label = brand || fallbackBrand;
  const stepTag = number(s.scene) + " / " + number(scenes.length);
  if (skinKey === "editorial_magazine") {
    return <>
      <div style={{position:"absolute",left:wide?110:91,right:wide?110:91,top:wide?52:96,paddingBottom:12,
        borderBottom:"3px solid #18181B",display:"flex",alignItems:"center",gap:24}}>
        <div style={{background:"#18181B",color:"#FAF7F0",padding:"5px 18px",fontWeight:900,fontSize:29,letterSpacing:2}}>{label}</div>
        <div style={{fontFamily:latin,fontWeight:800,fontSize:27,color:"#9A3412"}}>ISSUE · {stepTag}</div>
      </div>
      <div style={{position:"absolute",left:wide?110:91,top:wide?118:182,display:wide?"flex":"block",alignItems:"center",gap:44,
        borderLeft:"10px solid #9A3412",paddingLeft:18}}>
        {english?<Copy text={headline} width={760} size={54} english style={{color:sk.ink}}/>:
          <Line text={headline} width={wide?800:796} size={wide?57:78} style={{color:sk.ink}}/>}
        <Line text={anchor} width={wide?650:780} size={english?36:40} style={{color:sk.accent,marginTop:8}}/>
      </div>
    </>;
  }
  if (skinKey === "dark_terminal") {
    return <>
      <div style={{position:"absolute",left:wide?110:91,right:wide?110:91,top:wide?54:98,height:48,padding:"0 20px",
        borderRadius:12,background:"#1E293B",border:"1.5px solid #334155",display:"flex",alignItems:"center",gap:14}}>
        <span style={{width:13,height:13,borderRadius:99,background:"#EF4444"}}/>
        <span style={{width:13,height:13,borderRadius:99,background:"#F59E0B"}}/>
        <span style={{width:13,height:13,borderRadius:99,background:"#22C55E"}}/>
        <Line text={label + "  //  STEP_" + number(s.scene)} width={420} size={27} style={{color:"#67E8F9",marginLeft:10,fontFamily:latin}}/>
      </div>
      <div style={{position:"absolute",left:wide?110:91,top:wide?120:184,display:wide?"flex":"block",alignItems:"center",gap:44}}>
        {english?<Copy text={headline} width={770} size={54} english style={{color:"#F8FAFC"}}/>:
          <Line text={headline} width={wide?810:804} size={wide?56:76} style={{color:"#F8FAFC"}}/>}
        <Line text={"> " + anchor} width={wide?650:784} size={english?36:39} style={{color:"#4ADE80",marginTop:8}}/>
      </div>
    </>;
  }
  if (skinKey === "minimal_glass") {
    return <>
      <div style={{position:"absolute",left:wide?110:91,right:wide?110:91,top:wide?52:96,padding:"8px 22px",
        borderRadius:999,background:"#FFFFFFD9",border:"1.5px solid #CBD5E1",boxShadow:"0 8px 20px #0F172A0F",
        display:"flex",alignItems:"center",gap:22}}>
        <Line text={label} width={290} size={29} style={{color:"#0369A1"}}/>
        <Line text={stepTag} width={130} size={26} style={{color:"#334155"}}/>
      </div>
      <div style={{position:"absolute",left:wide?110:91,top:wide?122:186,display:wide?"flex":"block",alignItems:"center",gap:46}}>
        {english?<Copy text={headline} width={774} size={55} english style={{color:"#0F172A"}}/>:
          <Line text={headline} width={wide?814:810} size={wide?57:78} style={{color:"#0F172A"}}/>}
        <Line text={anchor} width={wide?660:790} size={english?37:40} style={{color:"#0369A1",marginTop:8}}/>
      </div>
    </>;
  }
  if (skinKey === "blueprint_grid") {
    return <>
      <div style={{position:"absolute",left:wide?110:91,right:wide?110:91,top:wide?52:98,display:"flex",alignItems:"center",gap:20}}>
        <div style={{width:52,height:52,borderRadius:"50%",border:"3px solid #67E8F9",background:"#0F294D",
          display:"grid",placeItems:"center",fontFamily:latin,fontWeight:900,fontSize:25,color:"#67E8F9"}}>{number(s.scene)}</div>
        <Line text={label + " · SPEC " + stepTag} width={440} size={30} style={{color:"#67E8F9"}}/>
      </div>
      <div style={{position:"absolute",left:wide?110:91,top:wide?120:184,display:wide?"flex":"block",alignItems:"center",gap:44,
        borderLeft:"6px solid #67E8F9",paddingLeft:16}}>
        {english?<Copy text={headline} width={766} size={54} english style={{color:"#F8FAFC"}}/>:
          <Line text={headline} width={wide?806:800} size={wide?56:76} style={{color:"#F8FAFC"}}/>}
        <Line text={anchor} width={wide?654:786} size={english?36:40} style={{color:"#67E8F9",marginTop:8}}/>
      </div>
    </>;
  }
  if (skinKey === "pop_sticker") {
    return <>
      <div style={{position:"absolute",left:wide?110:91,top:wide?52:96,display:"flex",alignItems:"center",gap:22}}>
        <div style={{padding:"6px 22px",borderRadius:18,background:"#FACC15",border:"5px solid #111111",
          boxShadow:"6px 6px 0 #111111",transform:"rotate(-2.5deg)"}}>
          <Line text={label} width={290} size={31} style={{color:"#111111"}}/>
        </div>
        <div style={{padding:"4px 16px",borderRadius:99,background:"#111111",color:"#FACC15",fontWeight:900,fontSize:27}}>{stepTag}</div>
      </div>
      <div style={{position:"absolute",left:wide?110:91,top:wide?122:186,display:wide?"flex":"block",alignItems:"center",gap:42}}>
        {english?<Copy text={headline} width={760} size={54} english style={{background:"#111111",color:"#FACC15",borderRadius:18,padding:"4px 18px"}}/>:
          <Line text={headline} width={wide?804:798} size={wide?56:76} style={{background:"#FACC15",color:"#111111",padding:"2px 16px",border:"4px solid #111111",boxShadow:"6px 6px 0 #111111",width:"fit-content"}}/>}
        <Line text={anchor} width={wide?650:786} size={english?37:41} style={{color:"#9A3412",marginTop:10}}/>
      </div>
    </>;
  }
  // warm_journal
  return <>
    <div style={{position:"absolute",left:wide?110:91,right:wide?110:91,top:wide?54:100,display:"flex",alignItems:"center",gap:22}}>
      <div style={{padding:"6px 22px",borderRadius:12,background:"#FBD38D",border:"2px solid #C05621",transform:"rotate(-1.5deg)"}}>
        <Line text={label} width={300} size={31} style={{color:"#432818"}}/>
      </div>
      <Line text={"手记 " + stepTag} width={170} size={28} style={{color:"#9C4221"}}/>
    </div>
    <div style={{position:"absolute",left:wide?110:91,top:wide?120:186,display:wide?"flex":"block",alignItems:"center",gap:44}}>
      {english?<Copy text={headline} width={774} size={55} english style={{color:"#432818"}}/>:
        <Line text={headline} width={wide?814:810} size={wide?57:78} style={{color:"#432818"}}/>}
      <Line text={anchor} width={wide?660:792} size={english?37:41} style={{color:"#9C4221",marginTop:9}}/>
    </div>
  </>;
}

// --- Spatial compositions -------------------------------------------------------------------
// Five arrangements of the same reviewed board. They share one evidence model, one spoken clock and
// one skin palette, and add only the fixed relation tags below. No composition may invent copy.
const SPATIAL_LAYOUTS=["editorial_sheet","chat_thread","evidence_hero","split_compare","vertical_timeline","telemetry_ab","spotlight_hud","workbench_flow","swiss_grid"];
const resolveSpatialLayout=(recipe,scene=1)=>{
  const wanted=scene%2===0&&recipe?.partner_layout||recipe?.spatial_layout;
  return SPATIAL_LAYOUTS.includes(wanted)?wanted:"editorial_sheet";
};
// Continuous spoken-clock progress helpers (20260917 stability rule: reading containers stay
// locked with transform:none / 0px drift; high-contrast spoken read-through fills advance
// continuously with phase/m.progress/d.progress across rows & items so visual_beat_gap <= 3.5s
// and prescreen frozen_ratio < 0.45).
const _KNOWN_UNITS=new Set(["秒","分钟","小时","天","元","块","%","倍","ms","s","min","hr","kg","g","ml","gb","mb","fps","hz","次","张","条","px","盒","人","口","斤","件","份"]);
const parseNumWithUnit=(row)=>{
  const txt=Array.isArray(row)?row.slice(1).join(" "):String(row||"");
  const m=txt.match(/(?<![A-Za-z0-9/,第])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(秒|分钟|小时|天|元|块|%|倍|ms|s|min|hr|kg|g|ml|GB|MB|fps|Hz|次|张|条|px|盒|人|口|斤|件|份)(?![A-Za-z\u4e00-\u9fff/])/i);
  if(!m||!m[2]) return null;
  const unit=m[2].toLowerCase();
  if(!_KNOWN_UNITS.has(unit)) return null;
  const val=parseFloat(m[1].replace(/,/g,""));
  return Number.isFinite(val)?{val,unit}:null;
};
// Dynamic in-video lighting & accent atmosphere driven by recipe.lighting_mood.
// Every lightAccent is verified >= 5.0:1 even over LIGHT_SCRIM(0.95) on pure white,
// and every dark primary is >= 5.0:1 even over DARK_SCRIM(0.90) on pure black.
const LIGHTING_ATMOSPHERE={
  cyan_rim_studio:{darkBg:"radial-gradient(circle at 22% 18%,#172554 0%,#060A14 55%,#02040A 100%)",lightBg:"#F8FAFC",primary:"#22D3EE",secondary:"#F59E0B",lightAccent:"#0B5D75",grid:"#38BDF8"},
  crisp_workbench:{darkBg:"radial-gradient(circle at 78% 16%,#1E1B4B 0%,#0F172A 54%,#090D16 100%)",lightBg:"#F9FAFB",primary:"#2DD4BF",secondary:"#FBBF24",lightAccent:"#0B5E58",grid:"#2DD4BF"},
  ivory_editorial_daylight:{darkBg:"linear-gradient(160deg,#18181B 0%,#27272A 55%,#09090B 100%)",lightBg:"#FAF7F0",primary:"#FCA5A5",secondary:"#93C5FD",lightAccent:"#991B1B",grid:"#CBD5E1"},
  warm_morning_window:{darkBg:"linear-gradient(160deg,#1C1917 0%,#292524 52%,#0C0A09 100%)",lightBg:"#FFFBEB",primary:"#FBBF24",secondary:"#2DD4BF",lightAccent:"#7C2D12",grid:"#F59E0B"},
  golden_afternoon:{darkBg:"radial-gradient(circle at 20% 20%,#451A03 0%,#1C1917 52%,#0C0A09 100%)",lightBg:"#FEFCE8",primary:"#FDBA74",secondary:"#FDE047",lightAccent:"#92400E",grid:"#FB923C"},
  airy_mint_daylight:{darkBg:"linear-gradient(160deg,#0F172A 0%,#1E293B 48%,#0B1120 100%)",lightBg:"#F0FDFA",primary:"#38BDF8",secondary:"#34D399",lightAccent:"#075985",grid:"#38BDF8"},
};
const resolveAtmosphere=(lightingMood)=>LIGHTING_ATMOSPHERE[lightingMood]||LIGHTING_ATMOSPHERE.cyan_rim_studio;
const isScrimBackdrop=(backdropMode)=>backdropMode==="photo_scrim"||backdropMode==="motion_broll"||backdropMode==="gpu_wan22_hero";
const DARK_SCRIM="linear-gradient(180deg,rgba(4,8,16,0.90) 0%,rgba(4,8,16,0.78) 45%,rgba(4,8,16,0.92) 100%)";
const LIGHT_SCRIM="linear-gradient(180deg,rgba(255,255,255,0.95) 0%,rgba(255,255,255,0.90) 45%,rgba(255,255,255,0.96) 100%)";
// How far a board travels as it arrives. Energetic tones land harder, calm ones barely move.
const TONE_TRAVEL={punchy_direct:36,sharp_pitfall:28,peer_pragmatic:16,calm_analyst:8,warm_companion:6};

// What makes a skin a different object and not a recoloured one: ruled print, terminal pane, floating glass,
// drawing sheet, sticker, notebook. Text sizes and safe areas stay with the layout.
const SURFACE={
  editorial_magazine:{shell:{borderRadius:0,borderTop:"10px solid #18181B",borderBottom:"3px solid #18181B",boxShadow:"none"},
    title:{background:"#18181B",color:"#FAF7F0",padding:"0 20px"}, card:{border:"none",borderLeft:"12px solid #9A3412",borderRadius:0,boxShadow:"none"}},
  dark_terminal:{shell:{borderTop:"30px solid #334155"}, title:{color:"#4ADE80",borderLeft:"16px solid #4ADE80",paddingLeft:20},
    card:{border:"none",borderBottom:"4px solid #22D3EE",borderRadius:4}},
  minimal_glass:{shell:{border:"2px solid #CBD5E1"}, title:{}, card:{borderRadius:999}},
  blueprint_grid:{shell:{border:"3px dashed #67E8F9",borderRadius:0}, title:{border:"3px solid #67E8F9",padding:"0 18px"},
    card:{border:"2px dashed #38BDF8",borderRadius:0}},
  pop_sticker:{shell:{border:"6px solid #111111"}, title:{background:"#FACC15",border:"5px solid #111111",padding:"0 18px",transform:"rotate(-1.2deg)"}, card:{}},
  warm_journal:{shell:{border:"3px dashed #C05621"}, title:{background:"linear-gradient(transparent 60%,#FBD38D 60%,#FBD38D 95%,transparent 95%)",padding:"0 10px"},
    card:{borderRadius:4,borderTop:"none",borderBottom:"5px solid #D6BC9B"}},
};
function shellStyle(sk,skinKey) {
  return {boxSizing:"border-box",borderRadius:sk.radius,background:sk.exShell,overflow:"hidden",boxShadow:sk.cardShadow,...SURFACE[skinKey].shell};
}

// One line when it fits legibly, otherwise two balanced lines inside the same height.
function BoxText({text,width,height,max=60,english,style}) {
  const single=Math.min(max,height/1.35), double=Math.min(max,(height-8)/2.36);
  return fitted(text,single,width,english?latin:sans)>=Math.min(double,single)
    ? <div style={{fontFamily:english?latin:sans,fontWeight:900,lineHeight:1.2,whiteSpace:"pre",
        fontSize:fitted(text,single,width,english?latin:sans),...style}}>{text}</div>
    : <Copy cell text={text} width={width} size={double} english={english} style={style}/>;
}

function EvidenceBox({m,sk,r,c,w,h,max=58,english,heading=false,style}) {
  const text=m.matrix[r][c], lit=!heading && r===m.row+1, strong=m.result&&lit, fill=m.progress*100;
  const base=strong?sk.exLit:sk.exCell, done=strong?sk.exDone:lit?sk.exLit:sk.exDone;
  return <div data-cell={r+"-"+c} style={{boxSizing:"border-box",width:w,height:h,flexShrink:0,display:"flex",
    alignItems:"center",justifyContent:"center",textAlign:"center",borderRadius:Math.min(sk.radius,18),
    color:heading?sk.exTitle:sk.exInk,
    background:heading?sk.exShell:"linear-gradient(90deg,"+done+" "+fill+"%,"+base+" "+(fill+2)+"%)",
    boxShadow:lit?(m.column===c?"inset 0 0 0 7px ":"inset 0 -8px ")+(sk.dark?sk.lime:sk.accent):"none",...style}}>
    {text?<BoxText text={text} width={w-26} height={h-(heading?2:18)} max={max} english={english}/>:
      <div style={{width:"62%",height:"44%",border:"4px dashed "+sk.exInk,borderRadius:8,opacity:.7}}/>}
  </div>;
}

// The permanent Example label. Every composition shows it, so sample data never reads as a real record.
function EvidenceTitle({m,sk,w,h=74,english}) {
  return <div style={{height:h,display:"flex",alignItems:"center",gap:18,color:sk.exTitle}}>
    <div style={{background:m.result?sk.lime:"transparent",color:m.result?"#0B1120":sk.exTitle,flexShrink:0,
      border:"2px solid "+(m.result?sk.lime:sk.exTitle),padding:"6px 14px",borderRadius:Math.min(sk.radius,14)}}>
      <Line text={m.badge} width={Math.min(250,w*.32)} size={29}/></div>
    <BoxText text={m.title} max={38} height={h-4} width={w-Math.min(250,w*.32)-54} english={english}/>
  </div>;
}

// Records as rows. Used inside a message bubble and as the hero exhibit.
function EvidenceTable({m,sk,skinKey,w,h,english,max}) {
  const inner=w-40, gap=8, head=m.paired?0:58, top=78;
  const widths=m.paired?[.47,.53]:m.kind==="contrast"?[.25,.375,.375]:[.3,.32,.38];
  const span=inner-gap*(widths.length-1), rows=m.matrix.length-1;
  const rowH=(h-top-head-22-gap*rows)/rows;
  return <div data-evidence={m.kind} data-active-row={m.row} data-active-column={m.column}
    data-stage={m.result?"result":"basis"} style={{...shellStyle(sk,skinKey),width:w,height:h,padding:"0 20px"}}>
    <EvidenceTitle {...{m,sk,english}} w={inner} h={top}/>
    {m.matrix.map((row,r)=>(!r&&m.paired)?null:<div key={r} style={{display:"flex",gap,marginBottom:gap}}>
      {row.map((_,c)=><EvidenceBox key={c} {...{m,sk,r,c,english,max}} heading={!r} w={span*widths[c]} h={r?rowH:head-gap}/>)}
    </div>)}
  </div>;
}

function BoardItem({d,sk,skinKey,i,w,h,english,style,badge=true,stacked=false}) {
  const tagWidth=english?118:96, tagHeight=stacked?46:Math.min(58,h-22);
  const on=i===d.active, fill=100*d.progress;
  const bg=!on?sk.cardBg:sk.dark?`linear-gradient(90deg,${sk.exDone} ${fill}%,${sk.cardBg} ${fill+8}%)`
    :`linear-gradient(90deg,${sk.exDone} ${fill}%,${sk.cardBg} ${fill+8}%)`;
  return <div data-item={i} style={{boxSizing:"border-box",width:w,height:h,display:"flex",alignItems:"center",gap:stacked?6:18,
    flexDirection:stacked?"column":"row",justifyContent:stacked?"center":"flex-start",textAlign:stacked?"center":"left",
    padding:"0 20px",borderRadius:sk.radius,background:bg,color:sk.cardInk,border:sk.cardBorder,
    boxShadow:skinKey==="pop_sticker"?"7px 7px 0 #111111":sk.cardShadow,...SURFACE[skinKey].card,...style}}>
    {badge&&<div style={{width:tagWidth,flexShrink:0,height:tagHeight,display:"grid",placeItems:"center",
      borderRadius:sk.badgeRadius,background:sk.dark?(on?sk.lime:sk.accent):(on?sk.ink:sk.accent),
      color:sk.dark?"#08101D":"white"}}><Line text={d.tags[i]} width={tagWidth-18} size={34}/></div>}
    <BoxText text={d.items[i]} width={w-44-(badge&&!stacked?tagWidth+18:0)-(skinKey==="pop_sticker"?10:0)} height={h-12-(badge&&stacked?tagHeight+6:0)} max={54} english={english}/>
  </div>;
}

function ChapterBar({sk,skinKey,brand,s,scenes,phase,x,y,w}) {
  const step=number(s.scene)+" / "+number(scenes.length);
  const chip={editorial_magazine:{background:"#18181B",color:"#FAF7F0",borderRadius:0},
    dark_terminal:{background:"transparent",color:"#67E8F9",padding:0},
    minimal_glass:{background:"transparent",color:"#0369A1",padding:0},
    blueprint_grid:{background:"transparent",color:"#67E8F9",border:"2px solid #67E8F9",borderRadius:0},
    pop_sticker:{background:sk.lime,color:"#111111",border:"4px solid #111111",transform:"rotate(-2deg)"},
    warm_journal:{background:sk.lime,color:"#432818",borderRadius:2,transform:"rotate(-2deg)"}}[skinKey];
  const pill=skinKey==="minimal_glass", term=skinKey==="dark_terminal";
  return <div style={{position:"absolute",boxSizing:"border-box",left:x,top:y,width:w,height:50,display:"flex",alignItems:"center",gap:20,
    ...(pill||term?{padding:"0 24px",borderRadius:pill?99:10,background:pill?"#FFFFFF":"#1E293B",border:"2px solid "+(pill?"#CBD5E1":"#334155")}:{})}}>
    {term&&["#EF4444","#F59E0B","#22C55E"].map(c=><span key={c} style={{width:15,height:15,borderRadius:99,background:c,marginRight:-8,flexShrink:0}}/>)}
    <div style={{padding:"5px 18px",borderRadius:sk.badgeRadius,flexShrink:0,...chip}}><Line text={brand} width={250} size={30}/></div>
    <Line text={step} width={130} size={28} style={{color:sk.accent}}/>
  </div>;
}

function Heading({text,anchor,sk,skinKey,x,y,w,size,h,english,row=false,align="left"}) {
  const inner=(row?w*.56:w)-54;
  return <div style={{position:"absolute",left:x,top:y,width:w,height:h,color:sk.ink,textAlign:align,display:"flex",
    flexDirection:row?"row":"column",justifyContent:row?"space-between":"flex-start",alignItems:row?"center":align==="center"?"center":"flex-start",gap:row?36:10}}>
    <div style={{boxSizing:"border-box",width:"fit-content",...SURFACE[skinKey].title}}>
      <BoxText text={text} width={inner} height={h-(row?12:english?64:70)} max={size} english={english}/></div>
    <Line text={anchor} width={row?w*.4:w} size={38} style={{color:sk.accent}}/>
  </div>;
}

const stack=(count,total,gap,most)=>Math.min(most,(total-gap*(count-1))/count);

function ChatThread({m,d,sk,skinKey,wide,english,s,scenes,phase,brand,headline,slide}) {
  const n=d.items.length, x=wide?110:91, w=wide?800:864, y0=wide?52:96;
  const itemsTop=y0+(wide?186:212), itemsEnd=wide?712:n===2?680:n===3?732:772;
  const h=stack(n,itemsEnd-itemsTop,16,wide?170:150), bubble=w*.84, r=Math.max(sk.radius,26);
  const ex=wide?946:91, ey=wide?52:itemsEnd+20, eh=(wide?712:1250)-ey;
  return <>
    <ChapterBar {...{sk,skinKey,brand,s,scenes,phase,x,y:y0,w}}/>
    <div style={{position:"absolute",left:x,top:y0+68,display:"flex",gap:16,alignItems:"flex-end"}}>
      <div style={{width:64,height:64,borderRadius:99,background:sk.accent,color:sk.dark?"#08101D":"white",display:"grid",
        placeItems:"center",fontSize:42,fontWeight:900,flexShrink:0}}>?</div>
      <div style={{boxSizing:"border-box",width:w-80,height:wide?100:126,padding:"0 26px",display:"flex",alignItems:"center",
        background:sk.exShell,color:sk.exTitle,border:"3px solid "+sk.accent,borderRadius:`${r}px ${r}px ${r}px 6px`}}>
        <BoxText text={headline} width={w-140} height={wide?88:108} max={66} english={english}/></div>
    </div>
    {d.items.map((_,i)=>{ const right=i%2===0;
      return <div key={i} style={{position:"absolute",left:x+(right?w-bubble:0),top:itemsTop+i*(h+16)+slide}}>
        <BoardItem {...{d,sk,skinKey,i,h,english}} w={bubble}
          style={{borderRadius:right?`${r}px ${r}px 6px ${r}px`:`${r}px ${r}px ${r}px 6px`}}/></div>;})}
    <div style={{position:"absolute",left:ex,top:ey+slide}}>
      <EvidenceTable {...{m,sk,skinKey,english}} w={864} h={eh}/></div>
  </>;
}

function EvidenceHero({m,d,sk,skinKey,wide,english,s,scenes,headline,anchor,slide,phase}) {
  const n=d.items.length, x=wide?110:91, w=wide?1700:864, y0=wide?52:96;
  const ey=wide?200:english?342:322, ew=wide?1190:864, eh=(wide?712:944)-ey, columns=!wide&&n===4?2:1;
  const left=wide?1326:91, top=wide?200:968, total=(wide?712:1250)-top, iw=wide?484:columns===2?424:864;
  const h=stack(Math.ceil(n/columns),total,14,wide?250:134);
  return <>
    <div style={{position:"absolute",left:x,top:y0,width:w,display:"flex",gap:12}}>
      {scenes.map((_,i)=><div key={i} style={{flex:1,height:46,borderRadius:99,overflow:"hidden",position:"relative",
        border:"3px solid "+sk.accent,boxSizing:"border-box",background:i<s.scene-1?sk.accent:sk.cardBg}}>
        <div style={{position:"relative",textAlign:"center",fontWeight:900,fontSize:27,lineHeight:"39px",
          color:i<s.scene-1?(sk.dark?"#08101D":"white"):sk.cardInk}}>{number(i+1)}</div>
      </div>)}
    </div>
    <Heading {...{text:headline,anchor,sk,skinKey,x,w,english}} y={y0+64} h={wide?76:ey-y0-80} size={wide?60:78} row={wide}/>
    <div style={{position:"absolute",left:x,top:ey+slide}}>
      <EvidenceTable {...{m,sk,skinKey,english}} w={ew} h={eh} max={84}/></div>
    {d.items.map((_,i)=><div key={i} style={{position:"absolute",left:left+(i%columns)*(iw+16),
      top:top+Math.floor(i/columns)*(h+14)+slide}}><BoardItem {...{d,sk,skinKey,i,h,english}} w={iw}/></div>)}
  </>;
}

// Records stand next to each other, so a difference is read across, never down a table.
function SplitCompare({m,d,sk,skinKey,wide,english,s,scenes,phase,brand,headline,anchor,slide}) {
  const n=d.items.length, x=wide?110:91, w=wide?1700:864, y0=wide?52:96, gap=18;
  const top=wide?196:english?342:322, bottom=wide?532:900;
  const rows=m.matrix.slice(1).map((_,i)=>i+1);
  const sides=m.kind==="contrast"
    ? [1,2].map(c=>({head:[0,c],cells:rows.map(r=>[r,c])}))
    : rows.map(r=>({head:[r,0],cells:(m.paired?[1]:[1,2]).map(c=>[r,c])}));
  const cw=(w-gap*(sides.length-1))/sides.length, H=bottom-top, strip=wide?62:74, headH=wide?70:92;
  const caption=m.kind==="contrast"?40:0;
  const count=sides[0].cells.length, side=wide&&count===2;
  const cellH=side?H-strip-headH-caption-34:(H-strip-headH-24-(caption+10)*count)/count;
  const it=wide?552:924, ih=(wide?712:1250)-it, cols=wide?n:n===3?1:2;
  const iw=(w-gap*(cols-1))/cols, rowsN=Math.ceil(n/cols), h=stack(rowsN,ih,14,190);
  return <>
    <ChapterBar {...{sk,skinKey,brand,s,scenes,phase,x,y:y0,w}}/>
    <Heading {...{text:headline,anchor,sk,skinKey,x,w,english}} y={y0+64} h={wide?74:top-y0-80} size={wide?58:78} row={wide} align={wide?"left":"center"}/>
    <div data-evidence={m.kind} data-active-row={m.row} data-active-column={m.column} data-stage={m.result?"result":"basis"}
      style={{position:"absolute",left:x,top:top+slide,width:w}}>
      <div style={{background:sk.exShell,borderRadius:Math.min(sk.radius,18),padding:"0 18px",height:strip-10,marginBottom:10}}>
        <EvidenceTitle {...{m,sk,english}} w={w-36} h={strip-10}/></div>
      <div style={{display:"flex",gap}}>
        {sides.map(({head:[hr,hc],cells},i)=><div key={i} style={{...shellStyle(sk,skinKey),width:cw,height:H-strip,padding:"0 12px"}}>
          <EvidenceBox {...{m,sk,english}} heading r={hr} c={hc} w={cw-24-(skinKey==="pop_sticker"?12:0)} h={headH} max={50}/>
          <div style={{display:side?"flex":"block",gap:10}}>
          {cells.map(([r,c])=>{ const bw=cw-24-(skinKey==="pop_sticker"?12:0), ww=side?(bw-10)/2:bw;
            return <div key={r+"-"+c} style={{marginBottom:10}}>
              {caption>0&&<Line text={m.matrix[r][0]} width={ww} size={28} style={{color:sk.exTitle,height:caption,textAlign:"center"}}/>}
              <EvidenceBox {...{m,sk,r,c,english}} w={ww} h={cellH} max={82}/></div>;})}
          </div>
        </div>)}
      </div>
    </div>
    {d.items.map((_,i)=><div key={i} style={{position:"absolute",left:x+(i%cols)*(iw+gap),top:it+Math.floor(i/cols)*(h+14)+slide}}>
      <BoardItem {...{d,sk,skinKey,i,h,english}} w={iw} stacked={cols>1}/></div>)}
  </>;
}

function VerticalTimeline({m,d,sk,skinKey,wide,english,s,scenes,phase,brand,headline,anchor,slide}) {
  const n=d.items.length, x=wide?110:91, w=wide?1700:864, y0=wide?52:96;
  const top=wide?200:english?342:322, end=wide?712:1250, gap=14, label=wide?220:206, rail=54;
  const rows=m.matrix.length-1, head=m.paired?0:50;
  const lane=wide?832:864, ex=wide?978:x, card=lane-label-rail;
  // Evidence stops are taller. On a phone the two groups share one continuous rail.
  const unit=(end-top-(wide?0:gap*(n+rows-1))-(wide?0:head+74))/(n+rows*1.35);
  const itemH=wide?stack(n,end-top,gap,180):unit, rowH=wide?(end-top-head-74-gap*(rows-1))/rows:unit*1.35;
  const et=wide?top:top+n*(itemH+gap);
  const node=(on,h)=><div style={{width:rail,height:h,flexShrink:0,display:"grid",placeItems:"center"}}>
    <div style={{boxSizing:"border-box",width:on?38:26,height:on?38:26,borderRadius:99,background:on?sk.lime:sk.paper,
      border:"6px solid "+sk.accent}}/></div>;
  const line=(lx,ly,lh,part)=><div style={{position:"absolute",left:lx+label+rail/2-4,top:ly,width:8,height:lh,borderRadius:8,background:sk.accent+"55"}}>
    <div style={{width:"100%",height:100*clamp(part)+"%",borderRadius:8,background:sk.accent}}/></div>;
  const cellW=m.paired?card:(card-10)/2;
  return <>
    <ChapterBar {...{sk,skinKey,brand,s,scenes,phase,x,y:y0,w}}/>
    <Heading {...{text:headline,anchor,sk,skinKey,x,w,english}} y={y0+64} h={wide?76:top-y0-80} size={wide?60:78} row={wide}/>
    {wide?<>{line(x,top,end-top,phase*2)}{line(ex,top,end-top,phase*2-1)}</>:line(x,top,end-top,phase)}
    {d.items.map((_,i)=><div key={i} style={{position:"absolute",left:x,top:top+i*(itemH+gap)+slide,display:"flex",alignItems:"center"}}>
      <Line text={d.tags[i]} width={label-14} size={46} style={{width:label,textAlign:"right",color:i===d.active?sk.ink:sk.accent}}/>
      {node(i===d.active,itemH)}
      <BoardItem {...{d,sk,skinKey,i,english}} w={card} h={itemH} badge={false}/></div>)}
    <div data-evidence={m.kind} data-active-row={m.row} data-active-column={m.column} data-stage={m.result?"result":"basis"}
      style={{position:"absolute",left:ex,top:et+slide,width:lane}}>
      <div style={{background:sk.exShell,borderRadius:Math.min(sk.radius,18),padding:"0 18px",height:64,marginBottom:10}}>
        <EvidenceTitle {...{m,sk,english}} w={lane-36} h={64}/></div>
      {!m.paired&&<div style={{display:"flex",gap:10,marginLeft:label+rail,height:head-8,marginBottom:8}}>
        {[1,2].map(c=><EvidenceBox key={c} {...{m,sk,c,english}} r={0} heading w={cellW} h={head-8} max={30}/>)}</div>}
      {m.matrix.slice(1).map((row,i)=><div key={i} style={{display:"flex",alignItems:"center",marginBottom:gap}}>
        <div style={{width:label,display:"flex",justifyContent:"flex-end"}}>
          <BoxText text={row[0]} width={label-14} height={rowH-10} max={44} english={english}
            style={{textAlign:"right",color:i===m.row?sk.ink:sk.accent}}/></div>
        {node(i===m.row,rowH)}
        <div style={{display:"flex",gap:10}}>{row.slice(1).map((_,c)=>
          <EvidenceBox key={c} {...{m,sk,english}} r={i+1} c={c+1} w={cellW} h={rowH} max={64}/>)}</div>
      </div>)}
    </div>
  </>;
}

// A/M Full-Canvas Telemetry Monitor (locked containers; same-unit bars only; high-contrast spoken sweep)
function TelemetryAB({m,d,sk,skinKey,wide,english,s,scenes,phase,enter,brand,headline,anchor,motionStyle,lightingMood,backdropMode}) {
  const x=wide?120:72, w=wide?1680:936, y0=wide?68:96, gap=18;
  const rows=m.matrix.slice(1);
  const singleCol=rows.length<2;
  const leftRows=singleCol?rows:rows.slice(0,Math.ceil(rows.length/2));
  const rightRows=singleCol?[]:rows.slice(Math.ceil(rows.length/2));
  const parsed=rows.map(parseNumWithUnit);
  const posParsed=parsed.filter(p=>p&&p.val>0);
  const units=new Set(posParsed.map(p=>p.unit));
  const comparable=posParsed.length>=2&&units.size===1;
  const maxNum=comparable?Math.max(...posParsed.map(p=>p.val)):0;
  const atm=resolveAtmosphere(lightingMood), scrim=isScrimBackdrop(backdropMode);
  const amber=atm.secondary, cyan=atm.primary, panel="rgba(15,23,42,0.94)", border="#334155";
  const top=wide?210:334, cardH=wide?332:520, cardW=singleCol?w:(w-gap)/2;
  const readPct=Math.round(clamp(phase)*100);
  const activeIdx=d.active>=0?d.active:Math.min(Math.max(0,d.items.length-1),Math.floor(clamp(phase)*Math.max(1,d.items.length)));
  const itemFill=d.active>=0?Math.round(clamp(d.progress)*100):Math.round(((clamp(phase)*Math.max(1,d.items.length))%1)*100);
  const itTop=top+cardH+16, itH=(wide?716:1240)-itTop, cols=wide?Math.max(1,d.items.length):Math.min(2,Math.max(1,d.items.length));
  const iw=(w-gap*(cols-1))/cols, ih=stack(Math.ceil(d.items.length/cols),itH,12,148);
  const maxColRows=Math.max(leftRows.length,rightRows.length,1);
  const innerCardH=cardH-68-56;
  const rowH=Math.max(64,Math.floor((innerCardH-8*(maxColRows-1))/maxColRows)-2);
  const channels=singleCol
    ? [{label:english?"DATA RECORD":"实测核验",accent:amber,items:leftRows,baseIdx:0}]
    : [{label:english?"GROUP A":"对照组 A",accent:amber,items:leftRows,baseIdx:0},
       {label:english?"GROUP B":"对照组 B",accent:cyan,items:rightRows,baseIdx:leftRows.length}];
  return <>
    <AbsoluteFill style={{background:scrim?DARK_SCRIM:atm.darkBg}}/>
    <svg width={wide?1920:1080} height={wide?1080:1920} style={{position:"absolute",inset:0,opacity:0.12,pointerEvents:"none"}}>
      {Array.from({length:16}).map((_,i)=><line key={"h"+i} x1="0" y1={i*120} x2={wide?1920:1080} y2={i*120} stroke={atm.grid} strokeWidth="1"/>)}
      {Array.from({length:12}).map((_,i)=><line key={"v"+i} x1={i*120} y1="0" x2={i*120} y2={wide?1080:1920} stroke={atm.grid} strokeWidth="1"/>)}
    </svg>
    <div style={{position:"absolute",left:x,top:y0,width:w,height:46,display:"flex",justifyContent:"space-between",alignItems:"center",
      borderBottom:"2px solid rgba(56,189,248,0.45)",overflow:"hidden"}}>
      <div style={{display:"flex",gap:14,alignItems:"center"}}>
        <span style={{background:amber,color:"#020617",fontWeight:900,fontSize:22,padding:"4px 14px",borderRadius:6}}>
          {brand}</span>
        <Line text={anchor} width={w*0.46} size={22} style={{color:"#E2E8F0",fontWeight:700}}/>
      </div>
      <div style={{color:cyan,fontWeight:900,fontSize:24,fontFamily:"monospace"}}>
        {number(s.scene)+" / "+number(scenes.length)+" · "+readPct+"%"}</div>
    </div>
    <div style={{position:"absolute",left:x,top:y0+54,width:w,height:wide?84:174,overflow:"hidden"}}>
      <BoxText text={headline} width={w} height={wide?62:142} max={wide?52:70} english={english} style={{color:"#FFFFFF",fontWeight:900}}/>
      <div style={{marginTop:8,width:w,height:12,background:"#1E293B",borderRadius:6,overflow:"hidden"}}>
        <div style={{width:readPct+"%",height:"100%",background:`linear-gradient(90deg,${amber},${cyan})`,borderRadius:6}}/>
      </div>
    </div>
    <div data-evidence={m.kind} data-active-row={m.row} data-stage={m.result?"result":"basis"}
      style={{position:"absolute",left:x,top:top,width:w,height:cardH,overflow:"hidden",transform:"none"}}>
      <div style={{background:"rgba(22,32,50,0.96)",borderLeft:"8px solid "+amber,borderRadius:10,padding:"0 18px",height:52,marginBottom:12,display:"flex",alignItems:"center"}}>
        <EvidenceTitle {...{m,english}} sk={{...sk,exTitle:"#F9FAFB",exShell:"#162032"}} w={w-48} h={46}/>
      </div>
      <div style={{display:"flex",gap}}>
        {channels.map((ch,ci)=>
          <div key={ci} style={{width:cardW,height:cardH-64,background:panel,border:"2px solid "+border,overflow:"hidden",
            borderTop:"6px solid "+ch.accent,borderRadius:16,padding:wide?"10px 14px":"14px 16px",boxSizing:"border-box",transform:"none"}}>
            <div style={{color:ch.accent,fontWeight:900,fontSize:wide?20:24,marginBottom:8}}>{ch.label}</div>
            {ch.items.map((row,ri)=>{
              const rIdx=ch.baseIdx+ri, hot=rIdx===m.row, p=parsed[rIdx];
              const pct=hot?Math.round(clamp(m.progress)*100):readPct;
              const barPct=comparable&&p&&p.val>0?Math.max(8,Math.round((p.val/maxNum)*100*clamp(phase*1.25+0.2))):0;
              return <div key={ri} style={{height:rowH,marginBottom:8,borderRadius:10,padding:wide?"6px 12px":"10px 14px",boxSizing:"border-box",
                overflow:"hidden",display:"flex",flexDirection:"column",justifyContent:"center",
                border:"2px solid "+(hot?ch.accent:"#334155"),
                background:hot
                  ?`linear-gradient(90deg,#2563EB ${pct}%,#020617 ${pct+3}%)`
                  :`linear-gradient(90deg,#1D4ED8 ${pct}%,#020617 ${pct+3}%)`}}>
                <div style={{color:"#E2E8F0",fontSize:wide?18:22,fontWeight:700,lineHeight:1.15,whiteSpace:"nowrap",overflow:"hidden",textOverflow:"ellipsis"}}>{row[0]}</div>
                <BoxText text={row.slice(1).join(" · ")} width={cardW-56} height={wide?30:44} max={wide?26:36} english={english} style={{color:"#FFFFFF",fontWeight:900}}/>
                {comparable&&barPct>0&&<div style={{height:8,background:"#1E293B",borderRadius:4,marginTop:4,overflow:"hidden"}}>
                  <div style={{height:"100%",width:barPct+"%",background:ch.accent,borderRadius:4}}/>
                </div>}
              </div>;
            })}
          </div>
        )}
      </div>
    </div>
    {d.items.map((item,i)=>{
      const on=i===activeIdx;
      const done=i<activeIdx;
      const fillBg=on
        ?`linear-gradient(90deg,#2563EB ${itemFill}%,#020617 ${itemFill+4}%)`
        :done?"#1E40AF":`linear-gradient(90deg,#1D4ED8 ${readPct}%,#020617 ${readPct+4}%)`;
      return <div key={i} style={{position:"absolute",left:x+(i%cols)*(iw+gap),top:itTop+Math.floor(i/cols)*(ih+12),
        width:iw,height:ih,border:"2px solid "+(on?amber:border),overflow:"hidden",
        background:fillBg,
        borderRadius:14,padding:"10px 14px",boxSizing:"border-box",display:"flex",alignItems:"center",gap:12,transform:"none"}}>
        <span style={{width:34,height:34,borderRadius:8,background:on?amber:"#334155",color:on?"#020617":"#F8FAFC",
          fontWeight:900,fontSize:20,display:"grid",placeItems:"center",flexShrink:0}}>{number(i+1)}</span>
        <BoxText text={item} width={iw-76} height={ih-16} max={wide?28:34} english={english} style={{color:"#FFFFFF",fontWeight:800}}/>
      </div>;
    })}
  </>;
}

// H/D Full-Canvas Modern App Spotlight (locked window; >=6.5% margin; 3 rows + 4 items landscape safe; high-contrast sweep)
function SpotlightHUD({m,d,sk,skinKey,wide,english,s,scenes,phase,enter,brand,headline,anchor,motionStyle,lightingMood,backdropMode}) {
  const x=wide?120:72, w=wide?1680:936, y0=wide?68:94;
  const atm=resolveAtmosphere(lightingMood), scrim=isScrimBackdrop(backdropMode);
  const headH=wide?108:188, stageTop=y0+headH+10, stageH=wide?416:752;
  const waveTop=stageTop+stageH+14, waveH=wide?76:96;
  const bars=28, activeRow=Math.min(m.matrix.length-2,Math.max(0,m.row));
  const accent=atm.primary, hi=atm.secondary;
  const readPct=Math.round(clamp(phase)*100);
  const rowFill=Math.round(clamp(m.progress)*100);
  const activeIdx=d.active>=0?d.active:Math.min(Math.max(0,d.items.length-1),Math.floor(clamp(phase)*Math.max(1,d.items.length)));
  const itemFill=d.active>=0?Math.round(clamp(d.progress)*100):Math.round(((clamp(phase)*Math.max(1,d.items.length))%1)*100);
  const dataRows=m.matrix.slice(1);
  const itemCols=wide?Math.min(4,Math.max(1,d.items.length)):(d.items.length>2?2:Math.max(1,d.items.length));
  const itemRows=Math.ceil(d.items.length/itemCols);
  const itemH=wide?52:70;
  const itemsBlockH=itemRows*itemH+(itemRows-1)*8;
  const rowsAvailH=stageH-52-(wide?24:36)-itemsBlockH-12;
  const rowGap=wide?8:10;
  const rowH=Math.max(wide?46:64,Math.floor((rowsAvailH-rowGap*(dataRows.length-1))/Math.max(1,dataRows.length)));
  return <>
    <AbsoluteFill style={{background:scrim?DARK_SCRIM:atm.darkBg}}/>
    <div style={{position:"absolute",left:x,top:y0,width:w,height:headH,display:"flex",flexDirection:"column",justifyContent:"center",overflow:"hidden"}}>
      <div style={{display:"flex",justifyContent:"space-between",alignItems:"center",marginBottom:6}}>
        <span style={{background:hi,color:"#0F172A",fontWeight:900,fontSize:22,padding:"4px 16px",borderRadius:99}}>
          {brand+" · "+number(s.scene)+"/"+number(scenes.length)}</span>
        <Line text={anchor} width={w*0.46} size={22} style={{color:"#E2E8F0",fontWeight:700,textAlign:"right"}}/>
      </div>
      <BoxText text={headline} width={w-16} height={headH-48} max={wide?50:66} english={english} style={{color:"#FFFFFF",fontWeight:900}}/>
    </div>
    <div data-evidence={m.kind} data-active-row={m.row} data-stage={m.result?"result":"basis"}
      style={{position:"absolute",left:x,top:stageTop,width:w,height:stageH,borderRadius:24,transform:"none",
        background:"#0F172A",border:"2px solid #334155",boxShadow:"0 28px 70px rgba(0,0,0,0.55)",overflow:"hidden",boxSizing:"border-box"}}>
      <div style={{height:52,background:"#1E293B",borderBottom:"2px solid #334155",padding:"0 22px",display:"flex",alignItems:"center",justifyContent:"space-between"}}>
        <div style={{display:"flex",gap:10}}>
          {["#EF4444","#F59E0B","#22C55E"].map((c,i)=><span key={i} style={{width:14,height:14,borderRadius:99,background:c}}/>)}
        </div>
        <EvidenceTitle {...{m,english}} sk={{...sk,exTitle:"#F8FAFC",exShell:"#1E293B"}} w={w-180} h={44}/>
      </div>
      <div style={{padding:wide?"10px 22px":"16px 22px"}}>
        {dataRows.map((row,ri)=>{
          const hot=ri===activeRow;
          const fill=hot?rowFill:readPct;
          return <div key={ri} style={{height:rowH,marginBottom:rowGap,padding:wide?"6px 16px":"8px 16px",borderRadius:14,boxSizing:"border-box",
            overflow:"hidden",
            background:hot
              ?`linear-gradient(90deg,#2563EB ${fill}%,#020617 ${fill+3}%)`
              :`linear-gradient(90deg,#1E3A8A ${fill}%,#020617 ${fill+3}%)`,
            border:"3px solid "+(hot?accent:"#334155"),transform:"none",position:"relative",
            display:"flex",flexDirection:"column",justifyContent:"center"}}>
            <div style={{display:"flex",justifyContent:"space-between",alignItems:"center",gap:12}}>
              <BoxText text={row[0]} width={w*0.30} height={rowH-16} max={wide?26:34} english={english} style={{color:hot?"#FDE68A":"#E2E8F0",fontWeight:900}}/>
              <BoxText text={row.slice(1).join("  ")} width={w*0.56} height={rowH-16} max={wide?28:36} english={english} style={{color:"#FFFFFF",fontWeight:hot?900:700,textAlign:"right"}}/>
            </div>
            {hot&&<div style={{height:5,background:"#1E293B",borderRadius:3,marginTop:4,overflow:"hidden"}}>
              <div style={{height:"100%",width:rowFill+"%",background:accent,borderRadius:3}}/>
            </div>}
          </div>;
        })}
        <div style={{display:"grid",gridTemplateColumns:`repeat(${itemCols}, 1fr)`,gap:8,marginTop:8}}>
          {d.items.map((item,i)=>{
            const on=i===activeIdx;
            return <div key={i} style={{height:itemH,padding:"6px 12px",borderRadius:12,boxSizing:"border-box",display:"flex",alignItems:"center",overflow:"hidden",
              background:on
                ?`linear-gradient(90deg,#2563EB ${itemFill}%,#020617 ${itemFill+4}%)`
                :`linear-gradient(90deg,#1D4ED8 ${readPct}%,#020617 ${readPct+4}%)`,
              border:"2px solid "+(on?hi:"#334155")}}>
              <BoxText text={item} width={(w-64)/itemCols-24} height={itemH-12} max={wide?22:28} english={english}
                style={{color:"#FFFFFF",fontWeight:800}}/>
            </div>;
          })}
        </div>
      </div>
    </div>
    <div style={{position:"absolute",left:x,top:waveTop,width:w,height:waveH,borderRadius:18,background:"rgba(15,23,42,0.96)",
      border:"2px solid rgba(56,189,248,0.45)",padding:"10px 22px",boxSizing:"border-box",display:"flex",flexDirection:"column",justifyContent:"space-between"}}>
      <div style={{display:"flex",alignItems:"center",justifyContent:"space-between",height:36,gap:6}}>
        {Array.from({length:bars}).map((_,i)=>{
          const activeBar=i/bars<=phase;
          const h=12+((i*7+s.scene*5)%20)+(activeBar?8:0);
          return <div key={i} style={{flex:1,height:h,borderRadius:4,background:activeBar?accent:"#334155"}}/>;
        })}
      </div>
      <div style={{display:"flex",gap:8,height:8}}>
        {scenes.map((_,i)=><div key={i} style={{flex:1,borderRadius:4,background:i<s.scene-1?accent:i===s.scene-1?hi:"#334155"}}/>)}
      </div>
    </div>
  </>;
}

// B/L Full-Canvas Atmospheric Explainer Workbench (locked nodes; >=8.5:1 active step text; 3-row landscape safe)
function WorkbenchFlow({m,d,sk,skinKey,wide,english,s,scenes,phase,enter,brand,headline,anchor,motionStyle,lightingMood,backdropMode}) {
  const x=wide?120:72, w=wide?1680:936, y0=wide?68:92;
  const atm=resolveAtmosphere(lightingMood), scrim=isScrimBackdrop(backdropMode);
  const barH=12, headTop=y0+barH+14, benchTop=wide?210:320, benchH=wide?324:592;
  const flowTop=benchTop+benchH+18, flowH=(wide?716:1244)-flowTop;
  const dashOff=Math.round(-phase*260);
  const rows=m.matrix.slice(1);
  const gold=atm.secondary, teal=atm.primary;
  const readPct=Math.round(clamp(phase)*100);
  const rowFill=Math.round(clamp(m.progress)*100);
  const activeIdx=d.active>=0?d.active:Math.min(Math.max(0,d.items.length-1),Math.floor(clamp(phase)*Math.max(1,d.items.length)));
  const itemFill=d.active>=0?Math.round(clamp(d.progress)*100):Math.round(((clamp(phase)*Math.max(1,d.items.length))%1)*100);
  const rowGap=wide?8:12;
  const rowH=Math.max(wide?46:62,Math.floor((benchH-88-rowGap*(rows.length-1))/Math.max(1,rows.length))-2);
  return <>
    <AbsoluteFill style={{background:scrim?DARK_SCRIM:atm.darkBg}}/>
    <div style={{position:"absolute",left:x,top:y0,width:w,display:"flex",gap:10,alignItems:"center"}}>
      {scenes.map((_,i)=><div key={i} style={{flex:1,height:barH,borderRadius:99,overflow:"hidden",background:"rgba(148,163,184,0.32)"}}>
        <div style={{height:"100%",width:(i<s.scene-1?100:i===s.scene-1?readPct:0)+"%",background:i<s.scene-1?teal:gold}}/>
      </div>)}
      <span style={{marginLeft:10,fontWeight:900,fontSize:24,color:gold,fontFamily:"monospace"}}>{number(s.scene)+"/"+number(scenes.length)}</span>
    </div>
    <div style={{position:"absolute",left:x,top:headTop,width:w,height:benchTop-headTop-8,overflow:"hidden"}}>
      <BoxText text={headline} width={w} height={wide?68:132} max={wide?50:70} english={english} style={{color:"#FFFFFF",fontWeight:900}}/>
      <Line text={anchor} width={w} size={wide?28:36} style={{color:teal,fontWeight:700,marginTop:4}}/>
    </div>
    <div data-evidence={m.kind} data-active-row={m.row} data-stage={m.result?"result":"basis"}
      style={{position:"absolute",left:x,top:benchTop,width:w,height:benchH,borderRadius:22,transform:"none",overflow:"hidden",
        background:"rgba(15,23,42,0.92)",border:"2px solid rgba(45,212,191,0.50)",padding:wide?"14px 22px":"18px 22px",boxSizing:"border-box"}}>
      <div style={{display:"flex",justifyContent:"space-between",alignItems:"center",
        borderBottom:"2px solid rgba(148,163,184,0.30)",paddingBottom:8,marginBottom:10}}>
        <EvidenceTitle {...{m,english}} sk={{...sk,exTitle:"#FFFFFF",exShell:"transparent"}} w={w-220} h={42}/>
        <span style={{color:gold,fontWeight:800,fontSize:22}}>{brand}</span>
      </div>
      {rows.map((row,ri)=>{
        const hot=ri===m.row;
        const fill=hot?rowFill:readPct;
        return <div key={ri} style={{height:rowH,display:"flex",alignItems:"center",justifyContent:"space-between",
          padding:wide?"6px 18px":"10px 18px",marginBottom:rowGap,borderRadius:14,boxSizing:"border-box",overflow:"hidden",
          background:hot
            ?`linear-gradient(90deg,#2563EB ${fill}%,#020617 ${fill+4}%)`
            :`linear-gradient(90deg,#1D4ED8 ${fill}%,#020617 ${fill+4}%)`,
          borderLeft:"10px solid "+(hot?gold:"#64748B")}}>
          <BoxText text={row[0]} width={w*0.30} height={rowH-12} max={wide?26:34} english={english} style={{color:"#FFFFFF",fontWeight:900}}/>
          <BoxText text={row.slice(1).join("  ·  ")} width={w*0.56} height={rowH-12} max={wide?28:38} english={english}
            style={{color:"#FFFFFF",fontWeight:hot?900:700,textAlign:"right"}}/>
        </div>;
      })}
    </div>
    <div style={{position:"absolute",left:x,top:flowTop,width:w,height:flowH,display:"flex",alignItems:"center",justifyContent:"space-between"}}>
      <svg width={w} height={flowH} style={{position:"absolute",inset:0,pointerEvents:"none"}}>
        <path d={`M 80 ${flowH/2} L ${w-80} ${flowH/2}`} stroke={teal} strokeWidth="6"
          strokeDasharray="20 12" strokeDashoffset={dashOff} fill="none"/>
      </svg>
      {d.items.map((item,i)=>{
        const on=i===activeIdx;
        const bw=Math.floor((w-18*(d.items.length-1))/Math.max(1,d.items.length));
        const bh=Math.min(flowH-8,wide?144:224);
        // Always white text (#FFFFFF) over dark/deep-blue fill (#1D4ED8 -> #0F172A) => >= 8.5:1 contrast at every frame!
        return <div key={i} style={{position:"relative",width:bw,height:bh,borderRadius:18,overflow:"hidden",
          background:on
            ?`linear-gradient(90deg,#2563EB ${itemFill}%,#020617 ${itemFill+4}%)`
            :`linear-gradient(90deg,#1D4ED8 ${readPct}%,#020617 ${readPct+4}%)`,
          border:"3px solid "+(on?gold:teal),padding:"12px 14px",boxSizing:"border-box",display:"flex",flexDirection:"column",justifyContent:"center",transform:"none"}}>
          <div style={{fontSize:20,fontWeight:900,color:on?"#FFFFFF":"#E2E8F0",marginBottom:4}}>
            {(english?"STEP ":"步骤 ")+number(i+1)}</div>
          <BoxText text={item} width={bw-28} height={Math.max(44,bh-56)} max={wide?26:32} english={english}
            style={{color:"#FFFFFF",fontWeight:800}}/>
        </div>;
      })}
    </div>
  </>;
}

// I/G Full-Canvas Pure Swiss Editorial Poster (ALL rows + items; >=5.0:1 contrast; high-contrast sweep; no fake 25% bar)
function SwissGrid({m,d,sk,skinKey,wide,english,s,scenes,phase,enter,brand,headline,anchor,motionStyle,lightingMood,backdropMode}) {
  const x=wide?120:72, w=wide?1680:936, y0=wide?68:92, gap=14;
  const atm=resolveAtmosphere(lightingMood), scrim=isScrimBackdrop(backdropMode);
  const readPct=Math.round(clamp(phase)*100);
  const activeIdx=d.active>=0?d.active:Math.min(Math.max(0,d.items.length-1),Math.floor(clamp(phase)*Math.max(1,d.items.length)));
  const itemFill=d.active>=0?Math.round(clamp(d.progress)*100):Math.round(((clamp(phase)*Math.max(1,d.items.length))%1)*100);
  const tiles=[
    ...m.matrix.slice(1).map((r,i)=>({tag:"0"+(i+1),title:r[0],body:r.slice(1).join(" · "),hot:i===m.row,fill:Math.round(clamp(m.progress)*100)})),
    ...d.items.map((it,i)=>({tag:"0"+(m.matrix.length+i),title:english?"KEY POINT":"要点",body:it,hot:i===activeIdx,fill:itemFill})),
  ];
  const cols=wide?(tiles.length>6?4:3):2;
  const rowsN=Math.max(1,Math.ceil(tiles.length/cols));
  const gridTop=wide?252:360, gridH=(wide?716:1244)-gridTop;
  const tw=(w-gap*(cols-1))/cols, th=(gridH-gap*(rowsN-1))/rowsN;
  const accent=atm.lightAccent;
  return <>
    <AbsoluteFill style={{background:scrim?LIGHT_SCRIM:atm.lightBg}}/>
    <div style={{position:"absolute",left:x,top:y0,width:w,display:"flex",justifyContent:"space-between",alignItems:"center",
      borderBottom:"6px solid #111111",paddingBottom:8,overflow:"hidden"}}>
      <span style={{fontSize:24,fontWeight:900,color:"#111111"}}>{brand+" · "+number(s.scene)+" / "+number(scenes.length)}</span>
      <div style={{width:w*0.44}}><EvidenceTitle {...{m,english}} sk={{...sk,exTitle:"#111111",exShell:atm.lightBg}} w={w*0.44} h={36}/></div>
    </div>
    <div style={{position:"absolute",left:x,top:y0+54,width:w,height:gridTop-y0-62,overflow:"hidden"}}>
      <BoxText text={headline} width={w} height={wide?72:132} max={wide?52:70} english={english} style={{color:"#111111",fontWeight:900}}/>
      <Line text={anchor} width={w} size={wide?28:34} style={{color:accent,fontWeight:800,marginTop:4}}/>
      <div style={{marginTop:8,width:w,height:10,background:"#CBD5E1",borderRadius:5,overflow:"hidden"}}>
        <div style={{width:readPct+"%",height:"100%",background:accent}}/>
      </div>
    </div>
    <div data-evidence={m.kind} data-active-row={m.row} data-stage={m.result?"result":"basis"}
      style={{position:"absolute",left:x,top:gridTop,width:w,display:"grid",gridTemplateColumns:`repeat(${cols}, 1fr)`,gap}}>
      {tiles.map((tile,i)=>
        <div key={i} style={{height:th,boxSizing:"border-box",overflow:"hidden",
          background:tile.hot
            ?`linear-gradient(90deg,#2563EB ${tile.fill}%,#020617 ${tile.fill+4}%)`
            :`linear-gradient(90deg,#93C5FD ${readPct}%,#FFFFFF ${readPct+4}%)`,
          border:"3px solid #111111",borderTop:"10px solid "+(tile.hot?accent:"#111111"),
          borderRadius:4,padding:rowsN>=3?"10px 14px":"14px 18px",display:"flex",flexDirection:"column",
          justifyContent:"space-between",transform:"none"}}>
          <div style={{display:"flex",justifyContent:"space-between",alignItems:"center"}}>
            <span style={{fontSize:rowsN>=3?30:40,fontWeight:900,color:tile.hot?"#FDE68A":"#111111",fontFamily:"monospace",lineHeight:1}}>{tile.tag}</span>
            <span style={{width:14,height:14,borderRadius:99,background:tile.hot?"#FDE68A":accent}}/>
          </div>
          <BoxText text={tile.title} width={tw-32} height={rowsN>=3?36:44} max={wide?26:34} english={english} style={{color:tile.hot?"#FFFFFF":"#111111",fontWeight:900}}/>
          <BoxText text={tile.body} width={tw-32} height={Math.max(44,th-(rowsN>=3?104:138))} max={rowsN>=3?26:32} english={english}
            style={{color:tile.hot?"#F8FAFC":"#0F172A",fontWeight:700}}/>
          <div style={{height:6,background:tile.hot?"#334155":"#E2E8F0",borderRadius:3,overflow:"hidden"}}>
            <div style={{height:"100%",width:(tile.hot?tile.fill:0)+"%",background:tile.hot?"#FDE68A":accent}}/>
          </div>
        </div>
      )}
    </div>
  </>;
}

const SPATIAL_COMPONENTS={chat_thread:ChatThread, evidence_hero:EvidenceHero, split_compare:SplitCompare, vertical_timeline:VerticalTimeline,
  telemetry_ab:TelemetryAB, spotlight_hud:SpotlightHUD, workbench_flow:WorkbenchFlow, swiss_grid:SwissGrid};

const PICTURE_LABEL={screen_capture:["实拍录屏","Screen recording"],real_video:["连续实拍","Uncut footage"],
  real_photo:["实景照片","Photograph"],generated_image:["AI 插图","AI illustration"],
  generated_video:["AI 生成画面","AI generated video"],wan_clip:["AI 生成画面","AI generated video"]};
// White on this backing keeps at least 4.5:1 over any footage, including pure white.
const BACKING="rgba(11,17,32,0.80)";
const framingOf=s=>s?.board?.media?.source_sha256?s.board.media.framing||"framed_editorial":"";
const overPicture=s=>["full_bleed","split_focus"].includes(framingOf(s));
function PictureTags({s,brand,scenes,label,wide,lime}) {
  const pill={background:BACKING,color:"#FFFFFF",padding:"7px 20px",borderRadius:14};
  return <div style={{position:"absolute",left:wide?110:91,top:wide?52:92,display:"flex",gap:14,alignItems:"center"}}>
    <div style={{...pill,borderLeft:"8px solid "+lime}}><Line text={brand} width={290} size={30}/></div>
    <div style={pill}><Line text={number(s.scene)+" / "+number(scenes.length)} width={140} size={28}/></div>
    <div data-source-label style={pill}><Line text={label} width={250} size={26}/></div>
  </div>;
}
// The footage is the stage. Two tight labels name the point and leave the rest of the picture free.
function FullBleed({s,sk,skinKey,brand,scenes,label,wide,lime,english,slide}) {
  const w=wide?1300:800;
  return <>
    <AbsoluteFill style={{background:"linear-gradient(180deg,#0B112066 0%,#0B112000 24%,#0B112000 66%,#0B112059 100%)"}}/>
    <PictureTags {...{s,brand,scenes,label,wide,lime}}/>
    <div style={{position:"absolute",left:wide?110:91,top:(wide?122:172)+slide,display:"flex",flexDirection:"column",gap:12}}>
      {/* The headline is the skin's own card: print slip, terminal line, glass pill, drawing tag, sticker or note. */}
      <div style={{boxSizing:"border-box",width:"fit-content",padding:wide?"10px 34px":"14px 36px",background:sk.cardBg,color:sk.cardInk,
        border:sk.cardBorder,borderRadius:sk.radius,boxShadow:skinKey==="pop_sticker"?"9px 9px 0 #111111":sk.cardShadow,...SURFACE[skinKey].card,
        ...(skinKey==="pop_sticker"?{background:sk.lime,transform:"rotate(-1.2deg)"}:{})}}>
        <BoxText text={s.board.headline} width={w} height={wide?92:english?170:116} max={wide?66:86} english={english}/></div>
      <div style={{background:BACKING,color:"#FFFFFF",width:"fit-content",borderRadius:Math.min(sk.radius,22),padding:"8px 24px"}}><Line text={s.board.anchor} width={w-40} size={wide?36:42}/></div>
    </div>
  </>;
}
// Footage against the top (or left) edge, and the reviewed takeaway on its own sheet beside it.
function SplitFocus({s,t,sk,skinKey,brand,scenes,label,wide,lime,english,slide,window:[,,pw,ph]}) {
  const d={...boardFocus(s,t),tags:boardTags(s.board.kind,s.board.items.length,english)};
  const box=wide?{left:pw+40,top:86,width:1920-pw-150,height:ph-100}:{left:60,top:ph-28,width:960,height:366};
  const inner=box.width-56, head=wide?190:128, rows=d.items.length, gap=12, edge=skinKey==="dark_terminal"?34:12;
  const h=Math.min(wide?170:100,(box.height-head-30-edge-gap*(rows-1))/rows);
  return <>
    <PictureTags {...{s,brand,scenes,label,wide,lime}}/>
    <div data-takeaway style={{...shellStyle(sk,skinKey),position:"absolute",...box,top:box.top+slide,padding:"14px 28px",color:sk.exTitle}}>
      <div style={{height:head-14,display:"flex",flexDirection:"column",justifyContent:"center",gap:6}}>
        <BoxText text={s.board.headline} width={inner-12} height={wide?120:74} max={wide?56:54} english={english}/>
        <Line text={s.board.anchor} width={inner-12} size={30}/></div>
      <div style={{display:"flex",flexDirection:"column",gap}}>
        {d.items.map((_,i)=><BoardItem key={i} {...{d,sk,skinKey,i,h,english}} w={inner-6}/>)}</div>
    </div>
  </>;
}
// The picture itself is composited underneath. This only draws what the framing puts around it.
function PictureFrame({s,t,sk,skinKey,theme,brand,scenes,wide,english,width,enter,tone}) {
  const [x,y,w,h]=s.picture_window, framing=framingOf(s);
  if(framing!=="framed_editorial") {
    const Composed=framing==="full_bleed"?FullBleed:SplitFocus, face=skinKey||"editorial_magazine";
    return <div data-panel-skin={skinKey||"legacy_default"} data-framing={framing} data-evidence={s.board.media.evidence_kind} style={{position:"absolute",inset:0}}>
      <Composed {...{s,t,brand,scenes,wide,english}} skinKey={face} sk={VISUAL_SKIN_PALETTES[face]} window={s.picture_window}
        lime={sk?sk.lime:theme[2]} slide={(TONE_TRAVEL[tone]??10)*(1-enter)}
        label={PICTURE_LABEL[s.board.media.asset_kind][english?1:0]}/>
    </div>;
  }
  const ink=sk?sk.ink:theme[0], accent=sk?sk.accent:theme[1], lime=sk?sk.lime:theme[2];
  const label=PICTURE_LABEL[s.board.media.asset_kind][english?1:0], left=wide?110:x, slide=(TONE_TRAVEL[tone]??10)*(1-enter);
  const round=skinKey==="minimal_glass"||skinKey==="pop_sticker"?26:skinKey==="warm_journal"?8:0;
  return <div data-panel-skin={skinKey||"legacy_default"} data-framing={framing} data-evidence={s.board.media.evidence_kind} style={{position:"absolute",inset:0,color:ink}}>
    <div style={{position:"absolute",left,top:wide?58:96,display:"flex",gap:22,alignItems:"center"}}>
      <Line text={brand} width={300} size={30} style={{color:accent}}/>
      <Line text={number(s.scene)+" / "+number(scenes.length)} width={140} size={28}/>
    </div>
    {skinKey?<Heading {...{sk,skinKey,english}} text={s.board.headline} anchor={s.board.anchor} x={left} y={(wide?100:160)+slide}
        w={wide?width-220:w} size={wide?46:76} h={wide?62:206} row={wide}/>
      :<div style={{position:"absolute",left,top:(wide?102:176)+slide,borderLeft:"12px solid "+accent,paddingLeft:18}}>
        <Line text={s.board.headline} width={wide?1500:w-40} size={wide?52:74}/>
        {!wide&&<Line text={s.board.anchor} width={w-40} size={40} style={{color:accent,marginTop:10}}/>}</div>}
    <div style={{position:"absolute",boxSizing:"border-box",left:x-9,top:y-9,width:w+18,height:h+18,border:"9px solid "+accent,borderRadius:round}}/>
    <div style={{position:"absolute",left:x-9,top:y+h+20,background:lime,color:sk?(sk.onLime||"#111111"):theme[0],padding:"8px 20px",borderRadius:round/2}}>
      <Line text={label} width={260} size={28}/></div>
  </div>;
}

// Everything that changes exactly at the scene boundary. The background below it is still cross-fading.
function Panel(props) {
  const {s,scenes,t,account,width,height,recipe,fade_s:fade=.5}=props;
  const skinKey=resolveVisualSkin(recipe,props.visual_skin), theme=themes[account];
  const before=scenes[scenes.findIndex(x=>x.scene===s.scene)-1], p=clamp((t-s.start_s)/fade);
  // The last picture may still be fading under this scene's heading or board. Cover it with the paper colour.
  const now=framingOf(s), veil=p<1&&(now?overPicture(before)&&!overPicture(s):framingOf(before));
  const paper=skinKey?VISUAL_SKIN_PALETTES[skinKey].paper:theme[3];
  return <>
    {veil&&<div style={{position:"absolute",left:0,top:0,width,height:now?s.picture_window[1]-9:height,opacity:1-p*p,
      background:now?`linear-gradient(180deg,${paper} 86%,${paper}00 100%)`:paper}}/>}
    <PanelBoard {...props}/>
  </>;
}
function PanelBoard({s,scenes,cues,account,phase,t,enter,english,presenter,width,height,recipe,visual_skin:explicitSkin,brand:propBrand}) {
  const theme=themes[account], [ink,accent,lime,,themeBrand]=theme;
  const skinKey=resolveVisualSkin(recipe, explicitSkin);
  const sk=skinKey?VISUAL_SKIN_PALETTES[skinKey]:null;
  const brand=propBrand||themeBrand;
  const wide=width>height;
  // Each 12 fps graphic spans two output frames. Reserve the safe area on both.
  const host=presenter?.some(x=>t+1/12>x.start && t<x.end);
  if(s.board.media?.source_sha256) return <PictureFrame {...{s,t,sk,skinKey,theme,brand,scenes,wide,english,width,enter,tone:recipe?.tone_style}}/>;
  if(!s.board.example) throw new Error("missing_demonstration");
  // A digital host needs the reserved corner of the sheet. Keep one composition for the whole film.
  const composition=sk && !presenter?.length?resolveSpatialLayout(recipe,s.scene):"editorial_sheet";
  const Composed=SPATIAL_COMPONENTS[composition];
  const sceneBackdrop=s.backdrop_mode||recipe?.backdrop_mode||"solid_atmosphere";
  const aiAssetKind=s?.board?.media?.asset_kind;
  const aiVideoTag=(aiAssetKind==="wan_clip"||aiAssetKind==="generated_video")&&PICTURE_LABEL[aiAssetKind]
    ?PICTURE_LABEL[aiAssetKind][english?1:0]:"";
  if(Composed) return <div data-panel-skin={skinKey} data-spatial-layout={composition} data-motion-style={recipe?.motion_style||"modular_assembly"} data-lighting-mood={recipe?.lighting_mood||"cyan_rim_studio"} data-backdrop-mode={sceneBackdrop} style={{position:"absolute",inset:0,color:sk.ink}}>
    <Composed {...{sk,skinKey,wide,english,s,scenes,phase,enter,brand}} headline={s.board.headline} anchor={s.board.anchor}
      motionStyle={recipe?.motion_style||"modular_assembly"} lightingMood={recipe?.lighting_mood||"cyan_rim_studio"}
      backdropMode={sceneBackdrop}
      slide={(TONE_TRAVEL[recipe?.tone_style]??10)*(1-enter)} m={evidenceModel(s,t,cues,english)}
      d={{...boardFocus(s,t),tags:boardTags(s.board.kind,s.board.items.length,english)}}/>
    {aiVideoTag&&<div data-source-label style={{position:"absolute",right:wide?120:72,top:wide?20:42,background:BACKING,color:"#FFFFFF",
      fontSize:24,fontWeight:800,padding:"6px 16px",borderRadius:10,border:"1px solid rgba(255,255,255,0.28)",zIndex:10}}>{aiVideoTag}</div>}
  </div>;
  const {diagram:[dx,dy,w,scale],example:[ex,ey,zoom]}=exampleLayout(wide,host,english);
  const pop=account==="tiktok", memo=account==="shipinhao", sticker=account==="kuaishou";
  const {headline,anchor}=s.board;
  const slide=10*(1-enter);
  return <div data-panel-skin={skinKey||"legacy_default"} data-spatial-layout="editorial_sheet" style={{position:"absolute",inset:0,color:sk?sk.ink:ink}}>
    {aiVideoTag&&<div data-source-label style={{position:"absolute",right:wide?120:72,top:wide?20:42,background:BACKING,color:"#FFFFFF",
      fontSize:24,fontWeight:800,padding:"6px 16px",borderRadius:10,border:"1px solid rgba(255,255,255,0.28)",zIndex:10}}>{aiVideoTag}</div>}
    {skinKey ? (
      <PanelHeader {...{skinKey,brand,s,scenes,phase,wide,english,headline,anchor,theme}}/>
    ) : (
      <>
        <div style={{position:"absolute",left:wide?110:91,top:wide?59:103,
          display:"flex",gap:28,alignItems:"center"}}>
          <Line text={themeBrand} width={317} size={33} style={{padding:"6px 23px",borderRadius:memo?0:pop?40:10,
            background:pop||memo?ink:lime,color:pop?lime:memo?"white":ink}}/>
          <Line text={number(s.scene)+" / "+number(scenes.length)} width={148} size={29}/>
        </div>
        <div style={{position:"absolute",left:wide?110:91,top:wide?119:186,display:wide?"flex":"block",
          alignItems:"center",gap:52,borderLeft:english?"12px solid "+accent:null,paddingLeft:english?17:0}}>
          {english?<Copy text={headline} width={774} size={55} english style={{background:pop?ink:null,
            color:pop?lime:ink,borderRadius:19,padding:pop?"4px 17px":0}}/>:
            <Line text={headline} width={wide?816:814} size={wide?57:memo?84:78}
              style={{background:sticker?lime:null,width:"fit-content"}}/>}
          <Line text={anchor} width={wide?666:799} size={english?37:41} style={{color:accent,marginTop:9}}/>
        </div>
      </>
    )}
    <div style={{position:"absolute",left:dx,top:dy+slide,width:w,
      transformOrigin:"top left",transform:"scale("+scale+")"}}>
      <Diagram {...{s,t,english,account,w,theme,skinKey}}/>
    </div>
    <div style={{position:"absolute",left:ex,top:ey+slide,transformOrigin:"top left",transform:"scale("+zoom+")"}}>
      <Example {...{s,t,theme,english,cues,skinKey}}/>
    </div>
  </div>;
}

// --- Adaptive Restraint-First Modular Blocks (Stage 2) ---
const COMMERCIAL_FONT_STACK = '"Noto Sans CJK SC","Source Han Sans SC","Smiley Sans","Alibaba PuHuiTi 3.0","ZCOOL QingKe HuangYou",sans-serif';
// Overlay props are external input. Anything that is not text renders as nothing instead of aborting the film.
const plainText = v => typeof v === "string" || typeof v === "number" ? v : null;
const objectRows = v => (Array.isArray(v) ? v : []).filter(it => it && typeof it === "object");
// Two-line captions and the live caption strip start at about 65% of the frame height.
const CTA_BOTTOM = 0.37;
const safeBox = (safe, extra) => ({ position: "absolute", left: "6%", right: `${Math.round((safe.right_ui_pct + 0.02) * 100)}%`, fontFamily: COMMERCIAL_FONT_STACK, ...extra });
function ThreeTierPosterFrame({ title, subtitle, accent = "#1D4ED8", safe }) {
  return <div style={safeBox(safe, { top: `${Math.round((safe.top_pct + 0.02) * 100)}%`, padding: "16px 22px", borderRadius: 14, background: "#0F172AE6", borderLeft: `8px solid ${accent}` })}>
    <div style={{ fontSize: 40, fontWeight: 800, color: "#FFFFFF", lineHeight: 1.2 }}>{plainText(title)}</div>
    {plainText(subtitle) && <div style={{ fontSize: 24, color: "#CBD5E1", marginTop: 6 }}>{plainText(subtitle)}</div>}
  </div>;
}
function BubbleBarrage({ items, t, safe }) {
  const visible = objectRows(items).filter(it => plainText(it.text) !== null && t >= (it.at || 0) && t <= (it.end ?? 999)).slice(0, 2);
  return <div style={safeBox(safe, { top: "30%", display: "flex", flexDirection: "column", gap: 12 })}>
    {visible.map((it, idx) => <div key={idx} style={{ alignSelf: it.kind === "skeptic" ? "flex-start" : "flex-end", maxWidth: "82%", padding: "12px 18px", borderRadius: 18, background: it.kind === "skeptic" ? "#1E293BE8" : "#065F46E8", color: "#FFFFFF", fontSize: 26, fontWeight: 600 }}>{plainText(it.text)}</div>)}
  </div>;
}
function NumberedPipCompare({ items, t, accent = "#0EA5E9", safe }) {
  const list = objectRows(items);
  const active = list.find(it => t >= (it.at || 0) && t < (it.end ?? 999)) || list[0];
  if (!active) return null;
  return <div style={safeBox(safe, { top: "46%", padding: "16px 20px", borderRadius: 16, background: "#FFFFFFF2", color: "#0F172A", borderTop: `6px solid ${accent}` })}>
    <div style={{ fontSize: 22, fontWeight: 800, color: accent }}>{plainText(active.badge) || "01"} · {plainText(active.title)}</div>
    <div style={{ fontSize: 26, fontWeight: 600, marginTop: 6 }}>{plainText(active.detail)}</div>
  </div>;
}
function SplitViewCard({ leftTitle, leftText, rightTitle, rightText, safe }) {
  return <div style={safeBox(safe, { top: "44%", display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 })}>
    {[["#FEF2F2F2", "#991B1B", "❌", leftTitle, leftText], ["#ECFDF5F2", "#065F46", "✔️", rightTitle, rightText]].map(([bg, fg, icon, h, body], i) =>
      <div key={i} style={{ padding: 16, borderRadius: 14, background: bg, color: fg }}><div style={{ fontSize: 22, fontWeight: 800 }}>{icon} {plainText(h)}</div><div style={{ fontSize: 24, marginTop: 6, color: "#1F2937" }}>{plainText(body)}</div></div>
    )}
  </div>;
}
function LandmarkBadge({ text, safe }) {
  return <div style={{ position: "absolute", left: "6%", top: `${Math.round((safe.top_pct + 0.14) * 100)}%`, padding: "8px 16px", borderRadius: 999, background: "#0F172AD9", color: "#F8FAFC", fontSize: 24, fontWeight: 700, fontFamily: COMMERCIAL_FONT_STACK }}>{text}</div>;
}
function CommentCtaBar({ text, safe }) {
  return <div style={safeBox(safe, { bottom: `${Math.round(Math.max(safe.bottom_copy_pct + 0.03, CTA_BOTTOM) * 100)}%`, padding: "12px 18px", borderRadius: 12, background: "#111827E6", color: "#FDE68A", fontSize: 24, fontWeight: 700, textAlign: "center" })}>{text}</div>;
}
function ProgressStepBar({ steps, t, accent = "#0EA5E9", safe }) {
  const list = objectRows(steps);
  if (!list.length) return null;
  const activeIdx = Math.max(0, list.findLastIndex(it => t >= (it.at || 0)));
  return <div style={safeBox(safe, { top: `${Math.round((safe.top_pct + 0.10) * 100)}%`, display: "flex", gap: 8 })}>
    {list.slice(0, 5).map((it, idx) => <div key={idx} style={{ flex: 1, padding: "8px 10px", borderRadius: 10, background: idx <= activeIdx ? accent : "#1E293BD9", color: "#FFFFFF", fontSize: 20, fontWeight: 700, textAlign: "center", opacity: idx <= activeIdx ? 1 : 0.72 }}>{plainText(it.label) || `0${idx + 1}`}</div>)}
  </div>;
}
function LowerThirdCallout({ title, detail, accent = "#10B981", safe }) {
  return <div style={safeBox(safe, { bottom: `${Math.round(Math.max(safe.bottom_copy_pct + 0.10, CTA_BOTTOM + 0.07) * 100)}%`, padding: "14px 20px", borderRadius: 14, background: "#0F172AE8", borderLeft: `8px solid ${accent}` })}>
    <div style={{ fontSize: 26, fontWeight: 800, color: "#FFFFFF" }}>{plainText(title)}</div>
    {plainText(detail) && <div style={{ fontSize: 22, color: "#CBD5E1", marginTop: 4 }}>{plainText(detail)}</div>}
  </div>;
}
function TerminalCodeCard({ header = "terminal", lines, accent = "#38BDF8", safe }) {
  const rows = (Array.isArray(lines) ? lines : []).map(plainText).filter(v => v !== null).slice(0, 4);
  if (!rows.length) return null;
  return <div style={safeBox(safe, { top: "38%", padding: "16px 20px", borderRadius: 16, background: "#020617F2", border: `2px solid ${accent}`, fontFamily: "monospace" })}>
    <div style={{ fontSize: 18, fontWeight: 700, color: accent, marginBottom: 8 }}>{plainText(header)}</div>
    {rows.map((ln, idx) => <div key={idx} style={{ fontSize: 22, color: "#E2E8F0", lineHeight: 1.45 }}>{ln}</div>)}
  </div>;
}
function MetricCounterStrip({ items, accent = "#F59E0B", safe }) {
  const list = objectRows(items).slice(0, 3);
  if (!list.length) return null;
  return <div style={safeBox(safe, { top: "24%", display: "grid", gridTemplateColumns: `repeat(${list.length}, 1fr)`, gap: 10 })}>
    {list.map((it, idx) => <div key={idx} style={{ padding: "12px 14px", borderRadius: 12, background: "#0F172AE8", textAlign: "center", borderTop: `4px solid ${accent}` }}>
      <div style={{ fontSize: 30, fontWeight: 900, color: accent }}>{plainText(it.value)}</div>
      <div style={{ fontSize: 19, color: "#E2E8F0", marginTop: 4 }}>{plainText(it.label)}</div>
    </div>)}
  </div>;
}
function AdaptiveBlocksLayer({ blocks, t, safe }) {
  if (!blocks || typeof blocks !== "object" || !safe) return null;
  return <>
    {plainText(blocks.poster?.title) && <ThreeTierPosterFrame {...blocks.poster} safe={safe} />}
    {plainText(blocks.landmark) && <LandmarkBadge text={blocks.landmark} safe={safe} />}
    {blocks.progress && <ProgressStepBar steps={blocks.progress} t={t} safe={safe} />}
    {blocks.metrics && <MetricCounterStrip items={blocks.metrics} safe={safe} />}
    {blocks.bubbles && <BubbleBarrage items={blocks.bubbles} t={t} safe={safe} />}
    {blocks.terminal && <TerminalCodeCard {...blocks.terminal} safe={safe} />}
    {blocks.pip && <NumberedPipCompare items={blocks.pip} t={t} safe={safe} />}
    {blocks.split && <SplitViewCard {...blocks.split} safe={safe} />}
    {plainText(blocks.lower_third?.title) && <LowerThirdCallout {...blocks.lower_third} safe={safe} />}
    {plainText(blocks.cta?.text) && t >= (blocks.cta.at || 0) && <CommentCtaBar text={blocks.cta.text} safe={safe} />}
  </>;
}

function Overlay(props) {
  const {scenes,cues,recipe,width,height,caption_band:band=0,account}=props;
  const {fps}=useVideoConfig();
  const frame=useCurrentFrame();
  if (props.plates) return <Plate {...props} s={scenes[frame]}/>;
  const t=frame/fps;
  const s=scenes.find(x=>t>=x.start_s && t<x.end_s) || scenes.at(-1);
  const cue=resolveActiveCue(cues, t, s, fps);
  const age=(t-s.start_s)*rates[recipe.pacing];
  const enter=1-Math.pow(1-clamp(age/.37),3);
  const phase=clamp((t-s.start_s)/s.duration_s);
  const demo=s.board?.route==="remotion_demo";
  const outro=account==="shipinhao" && props.outro && t>=props.outro.start;
  const Layout=layouts[recipe.template_id];
  const theme=themes[account];
  const storyItem=s.item_times?.findLastIndex(at=>at<=t) ?? -1;
  return <AbsoluteFill style={{fontFamily:sans,color:"white"}}>
    <div style={{position:"absolute",left:0,top:0,width,height,overflow:"hidden"}}>
      {outro?<MagazineOutro outro={props.outro}/>:demo
        ?<Panel {...props} {...{s,t,enter,phase}}/>
        :<>
          <Layout {...props} s={s} cue={band?null:cue} t={t} enter={enter} age={age} phase={phase}/>
          {s.board?.items && storyItem>=0 && !s.i2v &&
            <div style={{position:"absolute",left:93,top:940,padding:"14px 28px",
              borderRadius:21,background:theme[0],borderLeft:"14px solid "+theme[2]}}>
              <Line text={s.board.items[storyItem]} width={744} size={54}/>
            </div>}
          {props.adaptive_blocks && <AdaptiveBlocksLayer blocks={props.adaptive_blocks} t={t} safe={props.safe_zone}/>}
        </>}
    </div>
    {band>0 && !outro && <div style={{position:"absolute",left:0,top:height,width,height:band,overflow:"hidden"}}>
      <Karaoke {...props} cue={cue} t={t} accent={theme[2]} pop={account==="tiktok"} wide={width>height} band/>
    </div>}
  </AbsoluteFill>;
}

const Studio = () => <Composition id="Studio" component={Overlay} fps={12} width={1080} height={1920}
  durationInFrames={120} calculateMetadata={({props})=>({width:props.width,height:props.height+(props.caption_band||0),
    durationInFrames:props.frames})}/>;
registerRoot(Studio);
