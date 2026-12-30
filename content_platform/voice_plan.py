"""Caller-declared content-specific prosody; positional templates cannot prove intent."""
from __future__ import annotations
import re
from typing import Any

def validate_voice_plan(plan:list[dict[str,Any]]|None,segments:list[str]|None=None)->dict:
 failures=[]
 if not isinstance(plan,list) or not plan:return {'passed':False,'failures':['voice_plan_missing']}
 if segments is not None and len(plan)!=len(segments):failures.append('voice_plan_count_mismatch')
 required={'index','text','style','semantic_direction','rate','pitch','pause_after_ms'}
 for index,row in enumerate(plan):
  if not isinstance(row,dict) or not required.issubset(row):failures.append('voice_plan_segment_invalid:'+str(index));continue
  if type(row['index']) is not int or row['index']!=index:failures.append('voice_plan_index_invalid:'+str(index))
  if not isinstance(row['text'],str) or not row['text'].strip():failures.append('voice_plan_text_missing:'+str(index))
  if segments is not None and index<len(segments) and row['text']!=segments[index]:failures.append('voice_plan_text_mismatch:'+str(index))
  if not isinstance(row['style'],str) or not row['style'].strip() or not isinstance(row['semantic_direction'],str) or not row['semantic_direction'].strip():failures.append('voice_plan_content_intent_missing:'+str(index))
  if not re.fullmatch(r'[+-]\d+%',str(row['rate'])):failures.append('voice_plan_rate_invalid:'+str(index))
  if not re.fullmatch(r'[+-]\d+Hz',str(row['pitch'])):failures.append('voice_plan_pitch_invalid:'+str(index))
  if type(row['pause_after_ms']) is not int or not 0<=row['pause_after_ms']<=5000:failures.append('voice_plan_pause_invalid:'+str(index))
 return {'passed':not failures,'failures':failures}

def build_voice_plan(segments:list[str],*,segment_styles:list[dict[str,Any]]|None=None)->list[dict[str,Any]]:
 result=validate_voice_plan(segment_styles,segments)
 if not result['passed']:raise ValueError(';'.join(result['failures']))
 return [dict(row) for row in segment_styles]


def semantic_plan(segments: list[str], *, account: str, rate: str) -> list[dict]:
    """Deterministic controls for approved lines, without rewriting their content."""
    plan = []
    for i, text in enumerate(segments):
        question = bool(re.search(r"[？?]", text))
        opening = i == 0
        closing = i == len(segments) - 1
        warning = re.search(r"误|错|坑|损失|扣费|泄露|风险|千万|失效|\b(?:lose|wrong|risk|cost|miss)\b", text, re.I)
        if account == "douyin_pet":
            style, delta, pitch, pause = "gentle_pet", -1, 1, 120
        elif opening and warning:
            style, delta, pitch, pause = "consequence", 2, 4, 130
        elif re.search(r"[0-9][0-9.,]*\s*(?:[%％元万亿]|dollars?)|[¥￥$][0-9]", text, re.I):
            style, delta, pitch, pause = "quantity", -3, 0, 130
        elif re.search(r"其实|反而|未必|相反|并非|却|然而|\b(?:actually|instead|except|but)\b", text, re.I):
            style, delta, pitch, pause = "contrast", -1, 2, 140
        elif closing:
            style, delta, pitch, pause = "takeaway", -2, -2, 0
        elif re.search(r"首先|第一步|第二步|然后|接着|打开|点击|选中|\b(?:step|click|select|next)\b", text, re.I):
            style, delta, pitch, pause = "steps", 0, 0, 110
        elif opening or question:
            style, delta, pitch, pause = "hook", 2, 3, 90
        else:
            style, delta, pitch, pause = "explain", 0, 0, 90
        speed = min(14, max(-14, int(rate.rstrip("%")) + delta))
        plan.append(dict(index=i, text=text, style=style, semantic_direction=style,
                         rate=f"{speed:+d}%", pitch=f"{pitch:+d}Hz", pause_after_ms=0 if closing else pause))
    return build_voice_plan(segments, segment_styles=plan)
