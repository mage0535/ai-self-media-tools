import React from "react";
import {AbsoluteFill, Composition, registerRoot, useCurrentFrame, useVideoConfig} from "remotion";

const sans = '"Noto Sans CJK SC", "DejaVu Sans", sans-serif';
const latin = '"DejaVu Sans", "Noto Sans CJK SC", sans-serif';
const journal = '"Noto Serif CJK SC", "Noto Sans CJK SC", serif';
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
  const pulse = clamp((t - tokens[Math.max(0,active)].start) * 8 * rates[recipe.pacing]);
  return <Subtitle cue={cue} y={pop?70:72} size={pop?90:84} font={english?latin:sans}
    width={786} style={{...stroke, lineHeight:1.37}}>
    {tokens.map(({word,leading,tail},i) => {
      const on = i === active;
      const numeric = recipe.highlight === "number" && /[0-9一二三四五六七八九十]/u.test(word);
      const lit = on || numeric;
      const lift = on ? Math.sin(Math.PI * pulse) : 0;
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

function KineticPop(props) {
  const {s,age,accent,english} = props;
  const spring = 1 - Math.exp(-8*age) * Math.cos(16*age);
  const [before, digit, after] = s.headline.split(/(\d+[%×x]?)/,3);
  const keyDigit = digit && s.headline === before+digit+after;
  return <>
    <div style={{position:"absolute", left:"50%", top:"17%",
      transform:"translateX(-50%) rotate(-4deg) scale("+(0.7+0.3*spring)+")"}}>
      <div style={{position:"absolute",inset:"-18px -26px",borderRadius:22,background:"#141025",
        transform:"skewX(-9deg)",boxShadow:"9px 10px 0 "+accent}}/>
      <div style={{position:"relative",whiteSpace:"nowrap",fontSize:fitted(s.headline,91,755),
        fontWeight:900,color:accent}}>
        {keyDigit ? <>{before}<span style={{display:"inline-block",color:"white",margin:"0 9px",
          transform:"scale("+(1.25+.27*Math.sin(10*age)*Math.exp(-2*age))+")"}}>{digit}</span>{after}</> : s.headline}
      </div>
      <svg width="100" height="88" viewBox="0 0 100 88" style={{position:"absolute",left:-56,
        top:-74,transform:"scale("+spring+")"}} fill="none" stroke={accent} strokeWidth={12} strokeLinecap="round">
        <path d="M30 45L10 34 M52 29L41 9 M76 26L79 10"/>
      </svg>
    </div>
    <Karaoke {...props} english={english} pop/>
  </>;
}

function WarmJournal({s,cue,enter,t,accent,brand}) {
  const settle=cue?clamp((t-cue.start)*4):0;
  return <>
    <div style={{position:"absolute",inset:"9% 5% 13%",borderRadius:95,
      boxShadow:"0 0 0 260px #fdddb12b, inset 0 0 120px #431f0e38",
      border:"5px solid #fff2d5d6"}}/>
    <div style={{position:"absolute",top:"13%",left:"50%",color:"#482b21",
      transform:"translateX(-50%) rotate("+(1.5-4*enter)+"deg)",background:"#fff3d9",borderRadius:12,
      padding:"18px 37px 25px",boxShadow:"0 8px 29px #482b2144",textAlign:"center"}}>
      <div style={{position:"absolute",width:210,height:40,top:-22,left:"34%",background:accent,
        opacity:.85,transform:"rotate(-5deg)"}}/>
      <div style={{fontSize:30,letterSpacing:4,marginBottom:8,fontWeight:600}}>{brand} · {number(s.scene)}</div>
      <div style={{fontFamily:journal,fontWeight:700,whiteSpace:"nowrap",
        fontSize:fitted(s.headline,67,718,journal,700)}}>{s.headline}</div>
    </div>
    <Subtitle cue={cue} font={journal} y={73} size={74} width={769}
      style={{padding:"15px 33px 25px",borderRadius:42,background:"#311c18d9",textShadow:"0 3px 4px #1e120f",
        marginTop:10*(1-settle),borderBottom:"5px solid "+accent}}/>
  </>;
}

function BoldHeadline({s,cue,enter,scenes,accent,recipe,account}) {
  const first = s.scene === 1;
  const badge = first ? "先看这里" : s.scene === scenes.length ? "划重点" : "第 "+(s.scene-1)+" 步";
  const lines = cue?.text.split("\n") || [];
  const reverse = account === "kuaishou";
  return <>
    <div style={{position:"absolute",left:"8%",right:"10%",top:"12%",display:"flex",alignItems:"center",
      flexDirection:reverse?"row-reverse":"row",background:"#0a1d29e6",borderRadius:42,padding:13,
      gap:23,transform:"translateX("+((reverse?1:-1)*70*(1-enter))+"px)"}}>
      <div style={{background:accent,color:"#0b1820",borderRadius:32,fontWeight:900,
        padding:"22px 23px",fontSize:44,whiteSpace:"nowrap"}}>{badge}</div>
      <div style={{flex:1,textAlign:"center",fontWeight:900,whiteSpace:"nowrap",
        fontSize:fitted(s.headline,65,590)}}>{s.headline}</div>
    </div>
    <Subtitle cue={cue} size={82} width={775} y={72} style={{lineHeight:1.48}}>
      {lines.map((line,i)=><div key={i} style={{width:"fit-content",margin:"0 auto 6px",
        background:"#081823f2",borderRadius:18,padding:"0 23px 9px",color:i?accent:"white",
        boxShadow:recipe.highlight==="phrase"?"-8px 0 "+accent:"none"}}>{line}</div>)}
    </Subtitle>
  </>;
}

function BiliExplainer({scenes,s,cue,enter,accent,phase,recipe}) {
  const index = s.scene - 1;
  const end = index === scenes.length-1;
  return <>
    <div style={{position:"absolute",left:"8%",right:"8%",top:"11%",display:"flex",gap:10}}>
      {scenes.map((chapter,i)=><div key={i} style={{flex:1,background:"#071624df",borderRadius:17,
        fontWeight:800,textAlign:"center",fontSize:33,color:index===i?accent:"white",padding:"9px 0 16px"}}>
        {number(i+1)}　{i===0?"问题":i===scenes.length-1?"回顾":"要点 "+i}
        <div style={{height:5,marginTop:7,borderRadius:5,background:accent,
          width:(i<index?100:i===index?phase*100:0)+"%"}}/>
      </div>)}
    </div>
    <div style={{position:"absolute",left:"8%",top:"31%",width:512,borderRadius:34,
      background:"linear-gradient(125deg,#061524f7,#0a283bdb)",padding:"36px 39px 44px",
      transform:"translateX("+(-65*(1-enter))+"px)",boxShadow:"0 15px 40px #07151e4d"}}>
      <div style={{display:"flex",alignItems:"center",gap:20,color:accent,fontWeight:800,fontSize:38}}>
        <div style={{width:80,height:80,textAlign:"center",lineHeight:"80px",background:accent,
          color:"#091925",borderRadius:"50%",fontFamily:latin,
          transform:"scale("+(0.8+0.2*enter+(recipe.highlight==="number" ? .1*Math.sin(phase*3.14):0))+")"}}>{number(s.scene)}</div>
        {!index?"从这里开始":end?"记住这一点":"一起试一试"}
      </div>
      <div style={{marginTop:17,fontSize:fitted(s.headline,71,837),fontWeight:850,
        lineHeight:1.33,overflowWrap:"anywhere",textWrap:"balance"}}>{s.headline}</div>
    </div>
    <Subtitle cue={cue} y={81} width={1510} size={67}
      style={{background:"#06101be0",borderRadius:21,padding:"13px 37px 18px",textShadow:shade}}/>
  </>;
}

function GlobalShorts(props) {
  const {s,enter,age,accent} = props;
  const opening = s.scene === 1;
  const hook = s.headline.toUpperCase();
  return <>
    <div style={{position:"absolute",left:"9%",top:opening?"16%":"14%",width:820,
      fontFamily:latin,fontWeight:900,transform:"translateY("+(22*(1-enter))+"px)"}}>
      <div style={{width:openWidth(age),height:15,background:accent,marginBottom:17}}/>
      <div style={{fontSize:fitted(hook,opening?105:81,1420,latin),lineHeight:1.05,
        letterSpacing:-2,overflowWrap:"anywhere",textWrap:"balance",...stroke}}>{hook}</div>
    </div>
    <Karaoke {...props}/>
  </>;
}
const openWidth = age => 54+165*clamp(age*2);

const layouts = {
  kinetic_pop:KineticPop, warm_journal:WarmJournal, bold_headline:BoldHeadline,
  bili_explainer:BiliExplainer, global_shorts:GlobalShorts,
};

function Overlay(props) {
  const {scenes,cues,recipe} = props;
  const {fps} = useVideoConfig();
  const t = useCurrentFrame()/fps;
  const s = scenes.find(x=>t>=x.start_s && t<x.end_s) || scenes.at(-1);
  const cue = cues.find(x=>t>=x.start && t<x.end);
  const age = (t-s.start_s)*rates[recipe.pacing];
  const enter = 1-Math.pow(1-clamp(age/.37),3);
  const phase = clamp((t-s.start_s)/s.duration_s);
  const Layout=layouts[recipe.template_id];
  return <AbsoluteFill style={{fontFamily:sans,color:"white"}}>
    <Layout {...props} s={s} cue={cue} t={t} enter={enter} age={age} phase={phase}/>
  </AbsoluteFill>;
}

const Studio = () => <Composition id="Studio" component={Overlay} fps={12} width={1080} height={1920}
  durationInFrames={120} calculateMetadata={({props})=>({width:props.width,height:props.height,
    durationInFrames:props.frames})}/>;
registerRoot(Studio);
