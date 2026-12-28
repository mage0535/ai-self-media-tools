import React from "react";
import {AbsoluteFill, Composition, registerRoot, useCurrentFrame, useVideoConfig, interpolate} from "remotion";

const Overlay = ({scenes, cues, brand, accent}) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const t = frame / fps;
  const wide = width > height;
  const s = scenes.find(x => t >= x.start_s && t < x.end_s) || scenes.at(-1);
  const cue = cues.find(c => t >= c.start && t < c.end);
  const enter = interpolate(t - s.start_s, [0, 0.35], [0, 1], {extrapolateRight:"clamp"});
  const timeLeft = s.end_s - t;
  const amount = Math.min(enter, timeLeft / 0.25);
  const phase = (t - s.start_s) / (s.end_s - s.start_s);
  const remaining = Math.min(1, Math.max(0, phase));
  const per = cue ? (t - cue.start) / (cue.end - cue.start) : 0;
  const size = Math.min(wide ? 68 : 70, (width * 0.82) / Array.from(s.headline).reduce((n,c)=>n+(c.charCodeAt(0)>255?1:0.64),0));
  return <AbsoluteFill style={{color:"#fff",fontFamily:'"Noto Sans CJK SC", "DejaVu Sans", sans-serif'}}>
    <div style={{position:"absolute",left:"8%",top:wide?"10%":"12%",width:"81%",opacity:amount,
      transform:"translateY(" + (25*(1-enter)) + "px)",textShadow:"0 2px 14px #04060b"}}>
      <div style={{color:accent,fontSize:wide?32:36,fontWeight:800,letterSpacing:3}}>{brand}　/　{String(s.scene).padStart(2,"0")}</div>
      <div style={{marginTop:14,fontWeight:850,fontSize:size,whiteSpace:"nowrap"}}>{s.headline}</div>
      <div style={{marginTop:22,display:"flex",gap:12,width:wide?"45%":"85%"}}>
        {scenes.map(x => <div key={x.scene} style={{flex:1,height:6,background:"#ffffff44"}}>
          <div style={{width:(x.scene<s.scene?100:x.scene===s.scene?remaining*100:0)+"%",height:"100%",background:accent}}/>
        </div>)}
      </div>
      {s.detail && <div style={{display:"inline-block",marginTop:28,fontFamily:"monospace",fontSize:39,
        background:"#071725dc",padding:"14px 20px",borderLeft:"6px solid "+accent}}>{s.detail}</div>}
    </div>
    {cue && <div style={{position:"absolute",top:wide?"89%":"82%",left:"30%",width:"40%",height:6,
      background:"#fff3"}}><div style={{width:100*per+"%",height:"100%",background:accent}}/></div>}
  </AbsoluteFill>;
};

const Studio = () => <Composition id="Studio" component={Overlay} fps={12} width={1080} height={1920}
  durationInFrames={120} calculateMetadata={({props})=>({width:props.width,height:props.height,
    durationInFrames:props.frames})}/>;
registerRoot(Studio);
