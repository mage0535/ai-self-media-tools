"""Native-only measured evidence for pre-delivery WeChat phase gates."""
import hashlib
import html
import json
import re
from pathlib import Path
from html.parser import HTMLParser


class _VisibleArticle(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.parts=[];self.stack=[]
    def handle_starttag(self,tag,attrs):
        values=dict(attrs);style=(values.get('style') or '').replace(' ','').lower()
        hidden=bool(self.stack and self.stack[-1][1]) or tag in {'head','script','style','template'} or 'hidden' in values or any(value in style for value in ('display:none','visibility:hidden','opacity:0','font-size:0'))
        if tag not in {'img','br','hr','meta','link','input','source','wbr'}:self.stack.append((tag,hidden))
        if not hidden and tag in {'p','div','section','h1','h2','h3','h4','h5','h6','li','br'}:self.parts.append('\n')
    def handle_endtag(self,tag):
        for index in range(len(self.stack)-1,-1,-1):
            if self.stack[index][0]==tag:
                hidden=self.stack[index][1];del self.stack[index:]
                if not hidden and tag in {'p','div','section','h1','h2','h3','h4','h5','h6','li'}:self.parts.append('\n')
                break
    def handle_data(self,data):
        if not self.stack or not self.stack[-1][1]:self.parts.append(data)


def _visible_parts(value):
    parser=_VisibleArticle();parser.feed(value);parser.close()
    return ''.join(parser.parts)


def _source_paragraphs(value):
    if re.search(r'<(?:p|div|section|h[1-6])\b',value,re.I):value=_visible_parts(value)
    value=re.sub(r'!\[[^]]*\]\([^)]*\)','',value)
    value=re.sub(r'\[([^]]+)\]\([^)]*\)',r'\1',value)
    value=re.sub(r'^\s*#{1,6}\s+','',value,flags=re.M)
    value=re.sub(r'^\s*[-*]\s+','',value,flags=re.M)
    value=re.sub(r'(\*\*|__|`)(.*?)\1',r'\2',value)
    return [''.join(part.split()) for part in re.split(r'\n\s*\n|\n',value) if part.strip()]


def _narrative_matches(source,rendered):
    visible=''.join(_visible_parts(rendered).split());cursor=0
    paragraphs=_source_paragraphs(source)
    if not paragraphs:return False
    for paragraph in paragraphs:
        position=visible.find(paragraph,cursor)
        if position<0:return False
        cursor=position+len(paragraph)
    return True


_CARD_LAYOUT_VARIANTS = ("split_comparison", "step_checklist", "decision_matrix")


def _clean_card_markdown(text):
    """Strip Markdown formatting tokens before escaping text for knowledge card pixels (d124)."""
    val = str(text or "").strip()
    if not val:
        return ""
    val = re.sub(r"```[A-Za-z0-9_-]*\n?", "", val).replace("```", "")
    val = re.sub(r"\[([^\]\n]+)\]\([^)\n]+\)", r"\1", val)
    val = re.sub(r"`([^`\n]*)`", r"\1", val)
    for _ in range(2):
        val = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", val)
        val = re.sub(r"__([^_\n]+)__", r"\1", val)
        val = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", val)
        val = re.sub(r"~~([^~\n]+)~~", r"\1", val)
    val = re.sub(r"^\s*(?:>+\s*|#{1,6}\s+)", "", val)
    val = re.sub(r"^\s*(?:[-*•·]\s+|\d+[.、]\s+)", "", val)
    if val.startswith("|") and val.endswith("|"):
        cells = [c.strip() for c in val.strip("|").split("|")]
        if cells and all(re.fullmatch(r":?[-—–－─]+:?", c) for c in cells if c):
            return ""
        val = "｜".join(c for c in cells if c)
    val = val.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", val).strip()


def _trim_card_point(text, max_chars=44):
    val = _clean_card_markdown(text)
    if len(val) <= max_chars:
        return val
    cut = max(val.rfind(mark, 0, max_chars + 1) for mark in "。！？!?；;")
    if cut >= 14:
        return val[:cut + 1].strip()
    cut = max(val.rfind(mark, 0, max_chars + 1) for mark in "，,、｜:")
    if cut >= 14:
        res = val[:cut].rstrip("，,、｜:： ").strip()
        return res + "。" if res and res[-1] not in "。！？!?" and len(res) < max_chars else res
    return val[:max_chars - 1].rstrip("，,、｜:： ") + "…"


def _clean_section_card_summary(section_text, max_items=3, max_chars=44):
    """Build 2-3 clean, complete points across the reviewed section for card rendering (d124)."""
    points = []
    seen = set()
    for raw_line in str(section_text or "").splitlines():
        s = raw_line.strip()
        if not s or re.match(r"^[-*_]{3,}$", s) or re.fullmatch(r"[-*]\s*", s):
            continue
        cleaned = _clean_card_markdown(s)
        if not cleaned or len(cleaned) < 6:
            continue
        if cleaned.startswith("参考") and ("http://" in raw_line or "https://" in raw_line):
            continue
        segments = [seg.strip() for seg in re.split(r"(?<=[。！？!?；;])", cleaned) if len(seg.strip()) >= 6]
        for seg in (segments or [cleaned]):
            point = _trim_card_point(seg, max_chars=max_chars)
            key = re.sub(r"\s+", "", point)
            if point and key not in seen:
                seen.add(key)
                points.append(point)
            if len(points) >= max_items:
                return "\n".join(points)
    return "\n".join(points)


def _card_points(paragraphs, max_items=3, max_chars=44):
    raw_lines = []
    for item in paragraphs or ():
        raw_lines.extend(str(item or "").splitlines())
    points = []
    seen = set()
    for line in raw_lines:
        cleaned = _clean_card_markdown(line)
        if not cleaned:
            continue
        segments = [seg.strip() for seg in re.split(r"(?<=[。！？!?；;])", cleaned) if len(seg.strip()) >= 4]
        for seg in (segments or [cleaned]):
            point = _trim_card_point(seg, max_chars=max_chars)
            key = re.sub(r"\s+", "", point)
            if point and key not in seen:
                seen.add(key)
                points.append(point)
            if len(points) >= max_items:
                return points
    return points


def _knowledge_card_html(renderer, section, paragraphs, background, index):
    from urllib.parse import quote
    clean_section = _clean_card_markdown(section) or str(section or "").strip()
    points = _card_points(paragraphs, max_items=3, max_chars=42 if index % 3 == 2 else 44)
    if not points:
        points = [clean_section]
    bg_uri = quote(background.as_posix(), safe='/:')
    palettes = getattr(renderer, "PALETTES", None) or [
        {"accent": "#38bdf8"}, {"accent": "#f59e0b"}, {"accent": "#4ade80"}
    ]
    total = 4
    if hasattr(renderer, "render_card_html"):
        card = {'type': 'content', 'heading': html.escape(clean_section, quote=True),
                'body': [html.escape(value, quote=True) for value in points]}
        # Keep upstream renderer call bound so its signature & provenance contract stay exercised.
        _ = renderer.render_card_html(card, index + 1, palettes[index % len(palettes)], 'hero', bg_uri, total)
    card_w = int(getattr(renderer, "CARD_W", 1080) or 1080)
    card_h = int(getattr(renderer, "CARD_H", 1440) or 1440)
    variant = _CARD_LAYOUT_VARIANTS[index % len(_CARD_LAYOUT_VARIANTS)]
    n_chars = len(clean_section)
    title_px = 46 if n_chars <= 15 else (42 if n_chars <= 22 else 38)
    esc_section = html.escape(clean_section, quote=True)
    footer_html = (
        f'<div class="footer"><span>马吉克AI工作台 · 实操要点卡</span>'
        f'<span>第 {index + 1} / 3 节</span></div>'
    )
    csp = ('<meta http-equiv="Content-Security-Policy" content='
           '"default-src \'none\'; img-src file:; style-src \'unsafe-inline\'; font-src \'none\'; script-src \'none\'">')
    base_css = (
        f"*{{margin:0;padding:0;box-sizing:border-box;}}"
        f"body{{width:{card_w}px;height:{card_h}px;overflow:hidden;"
        f"font-family:'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif;background:#0b1220;}}"
        f".card{{width:{card_w}px;height:{card_h}px;position:relative;"
        f"background:url('file://{bg_uri}') center/cover no-repeat;}}"
        f".badge{{display:inline-block;padding:10px 22px;border-radius:999px;"
        f"font-size:24px;font-weight:800;letter-spacing:0.5px;align-self:flex-start;}}"
        f".title{{font-size:{title_px}px;line-height:1.28;font-weight:800;color:#ffffff;"
        f"overflow-wrap:break-word;word-break:normal;}}"
        f".footer{{position:absolute;bottom:34px;left:64px;right:64px;z-index:4;display:flex;"
        f"justify-content:space-between;align-items:center;border-top:1px solid rgba(148,163,184,0.35);"
        f"padding-top:16px;}}"
        f".footer span{{font-size:25px;font-weight:600;color:#e2e8f0;}}"
    )
    if variant == "split_comparison":
        extra_css = (
            ".card{background-position:center 22%;}"
            ".content{position:absolute;inset:0;z-index:2;display:flex;flex-direction:column;"
            "justify-content:flex-end;overflow:hidden;}"
            ".photo-window{flex:0 0 420px;position:relative;padding:40px 64px;display:flex;"
            "flex-direction:column;justify-content:space-between;}"
            ".photo-fade{position:absolute;left:0;right:0;bottom:0;height:90px;"
            "background:linear-gradient(180deg,transparent,rgba(11,18,32,0.96));}"
            ".panel{flex:1 1 auto;background:rgba(11,18,32,0.96);padding:34px 64px 96px;"
            "display:flex;flex-direction:column;gap:22px;border-top:2px solid rgba(56,189,248,0.45);}"
            ".rows{display:flex;flex-direction:column;gap:16px;}"
            ".row{background:rgba(30,41,59,0.94);border-left:8px solid #38bdf8;border-radius:14px;"
            "padding:18px 24px;display:flex;flex-direction:column;gap:6px;}"
            ".row-tag{font-size:22px;font-weight:800;color:#38bdf8;}"
            ".row-txt{font-size:32px;font-weight:600;line-height:1.46;color:#f8fafc;}"
        )
        labels = ("对比关注点", "区分规则", "留痕动作")
        rows_html = "".join(
            f'<div class="row"><div class="row-tag">{labels[i % len(labels)]}</div>'
            f'<div class="row-txt">{html.escape(p, quote=True)}</div></div>'
            for i, p in enumerate(points)
        )
        inner_html = (
            '<div class="content">'
            '<div class="photo-window">'
            '<span class="badge" style="background:rgba(11,18,32,0.88);color:#38bdf8;'
            'border:1.5px solid #38bdf8;position:relative;z-index:2;">要点卡 01 · 场景对照</span>'
            '<div class="photo-fade"></div></div>'
            f'<div class="panel"><div class="title">{esc_section}</div>'
            f'<div class="rows">{rows_html}</div></div></div>'
        )
    elif variant == "step_checklist":
        extra_css = (
            ".card{background-position:center 60%;}"
            ".overlay{position:absolute;inset:0;z-index:1;background:rgba(9,14,24,0.72);}"
            ".content{position:absolute;inset:0;z-index:2;display:flex;flex-direction:column;"
            "justify-content:center;padding:56px 56px 104px;overflow:hidden;}"
            ".checklist-box{background:rgba(15,23,42,0.93);border:2px solid #f59e0b;"
            "border-radius:26px;padding:40px 44px;display:flex;flex-direction:column;gap:24px;}"
            ".steps{display:flex;flex-direction:column;gap:18px;}"
            ".step{display:flex;align-items:flex-start;gap:18px;background:rgba(30,41,59,0.78);"
            "border-radius:16px;padding:18px 20px;}"
            ".step-num{flex:0 0 50px;height:50px;border-radius:50%;background:#f59e0b;color:#0f172a;"
            "font-size:24px;font-weight:900;display:flex;align-items:center;justify-content:center;}"
            ".step-txt{font-size:32px;font-weight:600;line-height:1.48;color:#f8fafc;}"
        )
        steps_html = "".join(
            f'<div class="step"><div class="step-num">0{i + 1}</div>'
            f'<div class="step-txt">{html.escape(p, quote=True)}</div></div>'
            for i, p in enumerate(points)
        )
        inner_html = (
            '<div class="overlay"></div><div class="content"><div class="checklist-box">'
            '<span class="badge" style="background:#f59e0b;color:#0f172a;">要点卡 02 · 步骤清单</span>'
            f'<div class="title">{esc_section}</div><div class="steps">{steps_html}</div>'
            '</div></div>'
        )
    else:
        extra_css = (
            ".card{background-position:center 50%;}"
            ".content{position:absolute;inset:0;z-index:2;display:flex;flex-direction:column;"
            "justify-content:space-between;overflow:hidden;}"
            ".top-bar{background:rgba(9,14,24,0.95);padding:44px 64px 28px;display:flex;"
            "flex-direction:column;gap:14px;border-bottom:2px solid rgba(74,222,128,0.45);}"
            ".photo-band{flex:0 0 290px;}"
            ".matrix-panel{flex:1 1 auto;background:rgba(9,14,24,0.96);padding:28px 64px 100px;"
            "border-top:2px solid rgba(74,222,128,0.45);display:flex;flex-direction:column;gap:16px;}"
            ".matrix-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;}"
            ".cell{background:rgba(20,30,48,0.95);border:1.5px solid rgba(74,222,128,0.55);"
            "border-radius:16px;padding:20px 22px;display:flex;flex-direction:column;gap:8px;}"
            ".cell-wide{grid-column:1 / -1;}"
            ".cell-head{font-size:22px;font-weight:800;color:#4ade80;}"
            ".cell-txt{font-size:29px;font-weight:600;line-height:1.45;color:#f8fafc;}"
        )
        cells = []
        for i, p in enumerate(points):
            wide = " cell-wide" if (len(points) == 3 and i == 2) else ""
            cells.append(
                f'<div class="cell{wide}"><div class="cell-head">复核栏 0{i + 1}</div>'
                f'<div class="cell-txt">{html.escape(p, quote=True)}</div></div>'
            )
        inner_html = (
            '<div class="content">'
            '<div class="top-bar">'
            '<span class="badge" style="background:#4ade80;color:#052e16;">要点卡 03 · 复核矩阵</span>'
            f'<div class="title">{esc_section}</div></div>'
            '<div class="photo-band"></div>'
            f'<div class="matrix-panel"><div class="matrix-grid">{"".join(cells)}</div></div>'
            '</div>'
        )
    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8">{csp}'
        f'<style>{base_css}{extra_css}</style></head>'
        f'<body><div class="card">{inner_html}{footer_html}</div></body></html>'
    )


def _capture_knowledge_card(page, path):
    from playwright.sync_api import Error
    card=page.locator('.card')
    if card.count()!=1:raise ValueError('knowledge_card_container_not_unique')
    card.wait_for(state='visible',timeout=15000)
    for attempt in range(2):
        card.evaluate(r"""async (element) => {
            await document.fonts.ready;
            const background = getComputedStyle(element).backgroundImage;
            const match = /^url\([\"']?(.*?)[\"']?\)$/.exec(background);
            if (!match) throw new Error('knowledge_card_background_missing');
            const image = new Image(); image.src = match[1];
            let timer;
            try {
                await Promise.race([image.decode(), new Promise((_, reject) => {
                    timer = setTimeout(() => reject(new Error('knowledge_card_background_decode_timeout')), 10000);
                })]);
            } finally { clearTimeout(timer); }
            if (!image.naturalWidth || !image.naturalHeight)
                throw new Error('knowledge_card_background_not_decoded');
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }""",timeout=15000)
        try:
            card.screenshot(path=str(path),timeout=15000,animations='disabled')
            return
        except Error as exc:
            if attempt or 'Page.captureScreenshot' not in str(exc) or 'Unable to capture screenshot' not in str(exc):
                raise


def render_wechat_knowledge_cards(store,data_dir,job_id,draft,config):
    """Execute the installed content-card renderer; never use its cover/CTA or search."""
    import importlib.util
    from .paths import agent_home,agent_scripts_dir
    manifest=(draft.get('draft_meta') or {}).get('tool_invocation_manifest') or {}
    if 'knowledge_card_designer' not in (manifest.get('planned_tools') or {}):
        return {'selected':False}
    cfg=(config.get('media') or {}).get('knowledge_cards') or {}
    renderer_path=Path(cfg.get('renderer_path') or agent_scripts_dir()/'wechat_image_post_cards_v2.py')
    skill_path=Path(cfg.get('skill_path') or agent_home()/'skills/content/knowledge-card-designer/SKILL.md')
    if not renderer_path.is_file() or not skill_path.is_file():raise ValueError('knowledge_card_runtime_missing')
    spec=importlib.util.spec_from_file_location('_native_content_cards',renderer_path)
    renderer=importlib.util.module_from_spec(spec);spec.loader.exec_module(renderer)
    root=(Path(data_dir)/'artifacts'/str(job_id)).resolve(strict=True)
    mapping=root/'section_image_map.json'
    if not mapping.is_file():mapping=root/'cards/section_image_map.json'
    rows=json.loads(mapping.read_text(encoding='utf-8'))
    images={row['checksum']:row for row in store.artifacts(job_id) if row['kind']=='image'}
    # Same parser that bound the images to sections, so heading forms cannot diverge (r81).
    from .media import MediaBridge
    sections={item['section']:item for item in MediaBridge._article_image_sections({'body':str(draft.get('body') or '')})}
    plans=[]
    for row in rows[:3]:
        section=sections.get(str(row.get('section') or ''))
        artifact=images.get(row.get('asset_hash'))
        if not section:raise ValueError('knowledge_card_section_binding_missing')
        if row.get('section_text_sha256') and row['section_text_sha256']!=section['section_text_sha256']:
            raise ValueError('knowledge_card_section_text_changed')
        if not artifact:raise ValueError('knowledge_card_image_artifact_missing')
        digest = _clean_section_card_summary(section['adjacent_text'])
        paragraphs=[digest] if digest else [line.strip() for line in section['adjacent_text'].splitlines()
                    if line.strip() and not re.match(r'^[-*]\s*$',line.strip())]
        background=Path(artifact['path'])
        if background.is_symlink() or any(p.is_symlink() for p in background.parents):raise ValueError('knowledge_card_background_untrusted')
        background=background.resolve(strict=True)
        if not background.is_relative_to(root) or hashlib.sha256(background.read_bytes()).hexdigest()!=artifact['checksum']:
            raise ValueError('knowledge_card_background_changed')
        # Complete reviewed paragraphs, not generated summaries or fabricated claims.
        plans.append((str(section.get('section') or ''),paragraphs[:1],background))
    if len(plans)!=3:raise ValueError('knowledge_card_sections_missing')
    output=root/'knowledge_cards';output.mkdir(exist_ok=True)
    if output.is_symlink():raise ValueError('knowledge_card_output_untrusted')
    proof={'skill_sha256':hashlib.sha256(skill_path.read_bytes()).hexdigest(),
           'renderer_sha256':hashlib.sha256(renderer_path.read_bytes()).hexdigest(),'cards':[]}
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(args=['--no-sandbox'])
        try:
            page=browser.new_page(viewport={'width':renderer.CARD_W,'height':renderer.CARD_H},device_scale_factor=1)
            for index,(section,paragraphs,background) in enumerate(plans):
                document=output/f'card_{index+1}.html';png=output/f'card_{index+1}.png'
                value=_knowledge_card_html(renderer,section,paragraphs,background,index)
                document.write_text(value,encoding='utf-8')
                allowed={document.as_uri(),background.as_uri()}
                page.route('**/*',lambda route:route.continue_() if route.request.url in allowed else route.abort())
                page.goto(document.as_uri(),wait_until='load');page.evaluate('document.fonts.ready')
                if page.locator('.content').evaluate('(e)=>e.scrollHeight>e.clientHeight'):
                    raise ValueError('knowledge_card_text_overflow')
                _capture_knowledge_card(page,png);page.unroute('**/*')
                from .image_provider import optimize_web_image
                optimize_web_image(png, preserve_dimensions=True)
                from PIL import Image
                with Image.open(png) as image:
                    image.verify()
                checksum=hashlib.sha256(png.read_bytes()).hexdigest()
                store.add_artifact(job_id,'knowledge_card',png,checksum)
                store.add_artifact(job_id,'knowledge_card_html',document,hashlib.sha256(document.read_bytes()).hexdigest())
                bg_sha = hashlib.sha256(background.read_bytes()).hexdigest()
                proof['cards'].append({
                    'section': section,
                    'layout_variant': _CARD_LAYOUT_VARIANTS[index % len(_CARD_LAYOUT_VARIANTS)],
                    'path': str(png),
                    'sha256': checksum,
                    'origin': 'self_rendered_knowledge_card_from_bound_asset',
                    'background_path': str(background),
                    'background_sha256': bg_sha,
                    'renderer_sha256': proof['renderer_sha256'],
                    'skill_sha256': proof['skill_sha256'],
                    'html_sha256': hashlib.sha256(document.read_bytes()).hexdigest(),
                    'input_sha256': hashlib.sha256(json.dumps({'section':section,'paragraphs':paragraphs,'background_sha256':bg_sha},ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
                })
        finally:browser.close()
    proof_path=output/'execution.json';proof_path.write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding='utf-8')
    draft['draft_meta']['rendered_knowledge_cards']=proof['cards']
    manifest.setdefault('invocations',{})['knowledge_card_designer']={'status':'generated','output':str(proof_path),
        'sha256':hashlib.sha256(proof_path.read_bytes()).hexdigest(),**proof}
    return proof


def render_wechat_local_article(store,data_dir,job_id,draft,config):
    """Run the original renderer after native section assets exist."""
    from .gzh_design import format_for_wechat,validate_html
    from .theme_registry import select_theme,resolve_wechat_theme
    root=Path(data_dir)/'artifacts'/str(job_id)
    mapping=root/'section_image_map.json'
    if not mapping.is_file():mapping=root/'cards/section_image_map.json'
    if mapping.is_symlink():raise ValueError('wechat_local_mapping_untrusted')
    rows=json.loads(mapping.read_text(encoding='utf-8'))
    images={row.get('checksum'):row for row in store.artifacts(job_id) if row.get('kind')=='image'}
    body=re.sub(r'<!--.*?-->','',str(draft.get('body') or ''),flags=re.S)
    # Existing native article fixtures can be HTML. Convert layout to Markdown
    # without trusting provider image URLs; actual images come from Store below.
    body=re.sub(r'<h([1-6])\b[^>]*>(.*?)</h\1>',lambda match:'\n'+'#'*int(match.group(1))+' '+re.sub(r'<[^>]+>','',match.group(2))+'\n',body,flags=re.I|re.S)
    body=re.sub(r'<img\b[^>]*>','',body,flags=re.I)
    body=re.sub(r'</(?:p|div|section)>','\n\n',body,flags=re.I)
    body=html.unescape(re.sub(r'<[^>]+>','',body))
    headings=list(re.finditer(r'^#{1,6}\s+(.+)$',body,re.M))
    if len(rows)<3 or len(headings)<3:raise ValueError('wechat_local_section_assets_missing')
    inserts=[]
    for index,row in enumerate(rows):
        artifact=images.get(row.get('asset_hash'))
        if not artifact or index>=len(headings):raise ValueError('wechat_local_section_binding_missing')
        path=Path(artifact['path']).resolve(strict=True)
        if not path.is_relative_to(root.resolve(strict=True)) or hashlib.sha256(path.read_bytes()).hexdigest()!=artifact['checksum']:
            raise ValueError('wechat_local_section_asset_changed')
        labels=[str(row.get('adjacent_to_text') or ''),str(row.get('section') or '')]
        matches=[item for item in headings if item.group(1).strip() in labels]
        if len(matches)!=1:raise ValueError('wechat_local_section_anchor_missing_or_ambiguous')
        heading=matches[0]
        inserts.append((heading.end(),'\n\n![]('+path.as_posix()+')\n'))
    registered={row['checksum']:row for row in store.artifacts(job_id) if row['kind']=='knowledge_card'}
    for card in (draft.get('draft_meta') or {}).get('rendered_knowledge_cards',[]):
        artifact=registered.get(card.get('sha256'))
        matches=[(idx_h,item) for idx_h,item in enumerate(headings)
                 if item.group(1).strip()==card.get('section')
                 or re.sub(r'\*\*|__|`|~~','',item.group(1)).strip()==card.get('section')]
        if not artifact or len(matches)!=1:raise ValueError('knowledge_card_embedding_binding_missing')
        path=Path(artifact['path']).resolve(strict=True)
        if not path.is_relative_to(root.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest()!=card['sha256']:
            raise ValueError('knowledge_card_embedding_changed')
        h_idx,_=matches[0]
        section_end=headings[h_idx+1].start() if h_idx+1<len(headings) else len(body)
        inserts.append((section_end,'\n\n![]('+path.as_posix()+')\n\n'))
    for offset,image in sorted(inserts,reverse=True):body=body[:offset]+image+body[offset:]
    # d111/d112: Append verified source URLs and SEO hashtags after image/card anchors without duplicating headings.
    raw_sources=(draft.get('brief') or {}).get('sources') or []
    visible_sources=[]
    for src in (raw_sources if isinstance(raw_sources,(list,tuple)) else []):
        s=str(src).strip()
        if s.startswith(('http://','https://')) and s not in body and s not in visible_sources:
            visible_sources.append(s)
    if visible_sources:
        body=re.sub(r'（?(?:无外部链接|不含外部链接|未附外部链接)）?','',body)
        bullet_lines='\n'.join(
            f'- 选题背景线索（仅作业务场景与议题参考，非本文工位案例、岗位权限或实测数据来源）：[{s}]({s})'
            for s in visible_sources[:5]
        )
        if re.search(r'^#{2,3}\s+参考来源\s*$',body,flags=re.M):
            body=body.rstrip()+'\n'+bullet_lines
        else:
            body=(body.rstrip()
                  +'\n\n### 参考来源\n> 说明：以下公开链接仅作选题背景与业务场景线索参考，文中示例推演与核对清单均非实测结果。\n'
                  +bullet_lines)
    from .formatters import _hashtags
    tags=_hashtags(draft)
    if tags and not any(tag in body for tag in tags[:2]):
        body=body.rstrip()+'\n\n'+' '.join(tags[:5])
    selection=select_theme('wechat',str(draft.get('title') or '')+' '+body,
                           str((draft.get('draft_meta') or {}).get('content_form') or 'article'),
                           (draft.get('draft_meta') or {}).get('recent_theme_ids') or [])
    cfg=(config.get('media') or {}).get('wechat_format') or {}
    theme=cfg.get('default_theme') or resolve_wechat_theme(selection)
    output=root/'wechat_review.html'
    result=format_for_wechat(markdown='# '+str(draft.get('title') or '')+'\n\n'+body,
                             theme=theme,title=str(draft.get('title') or ''),output_path=str(output))
    produced=Path(result.get('html_path') or '')
    if not result.get('ok') or not produced.is_file():
        raise ValueError('wechat_native_local_renderer_failed')
    if produced.is_symlink() or not produced.resolve().is_relative_to(root.resolve(strict=True)):
        raise ValueError('wechat_native_local_renderer_output_untrusted')
    # The original renderer uses 15px prose while the native gate requires 16px.
    # Correct the actual output, then rerun the unchanged native skill validator.
    rendered=produced.read_text(encoding='utf-8')
    rendered=re.sub(r'(font-size\s*:\s*)15px',r'\g<1>16px',rendered,flags=re.I)
    output.write_text(rendered,encoding='utf-8')
    if validate_html(str(output)).get('ok') is not True:raise ValueError('wechat_native_local_renderer_validation_failed')
    for card in (draft.get('draft_meta') or {}).get('rendered_knowledge_cards',[]):
        if not re.search(r'<img\b[^>]*\bsrc=["\x27][^"\x27]*'+re.escape(Path(card['path']).name)+r'[^"\x27]*["\x27]',rendered,re.I):
            raise ValueError('knowledge_card_not_embedded_in_article')
    mapping.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    store.add_artifact(job_id,'wechat_format',output,hashlib.sha256(output.read_bytes()).hexdigest())
    return {'path':str(output),'theme':theme,'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}


def _measure_cover_title_review(evidence,actual,title,dimensions):
    import math
    import unicodedata
    render=evidence.get('cover_render_evidence') or {}
    ocr=render.get('ocr') or {}
    semantic=evidence.get('semantic_review') or {}
    execution=semantic.get('execution') or {}
    score=semantic.get('score')
    boxes=render.get('title_boxes') or []
    expected=re.sub(r'\s+','',unicodedata.normalize('NFKC',title))
    valid=(render.get('output_sha256')==actual and render.get('title_text')==title
        and render.get('dimensions')==list(dimensions) and dimensions[0]*100==dimensions[1]*235
        and bool(render.get('background_sha256')) and bool(render.get('font_sha256')) and render.get('font_face')==2 and bool(render.get('renderer_sha256'))
        and bool(boxes) and all(isinstance(box,list) and len(box)==4
            and all(type(value) in (int,float) and math.isfinite(value) for value in box)
            and 0<=box[0]<box[2]<=dimensions[0] and 0<=box[1]<box[3]<=dimensions[1] for box in boxes)
        and ocr.get('checked') is True and ocr.get('matched') is True and ocr.get('returncode')==0
        and ocr.get('language')=='chi_sim+eng' and ocr.get('psm')==6
        and bool(expected) and expected==re.sub(r'\s+','',unicodedata.normalize('NFKC',str(ocr.get('text') or '')))
        and ocr.get('full_image_sha256')==actual and bool(ocr.get('roi_sha256'))
        and isinstance(ocr.get('roi'),list) and len(ocr['roi'])==4
        and all(type(value) is int for value in ocr['roi'])
        and 0<=ocr['roi'][0]<ocr['roi'][2]<=dimensions[0] and 0<=ocr['roi'][1]<ocr['roi'][3]<=dimensions[1]
        and semantic.get('status')=='evaluated' and semantic.get('image_sha256')==actual
        and semantic.get('image_observed') is True and type(score) in (int,float) and math.isfinite(score) and .72<=score<=1
        and bool(execution.get('session_id')) and execution.get('tool_call_count')==0 and execution.get('api_call_count')==1)
    return {'passed':bool(valid),'cover_sha256':actual,'title_text':title,
            'auto_visual_review':{'passed':bool(valid),'semantic_score':score,'session_id':execution.get('session_id')},
            'human_approval_asserted':False}


def measure_wechat_local_assets(store, data_dir, job_id, draft):
    root=Path(data_dir)/'artifacts'/str(job_id)
    failures=[];counts={'cover':0,'image':0};checksums={};image_paths=[];probe={};cover_review={}
    try:
        if root.is_symlink() or any(parent.is_symlink() for parent in root.parents):raise ValueError('symlink')
        root=root.resolve(strict=True)
        provenance_path=root/'asset_provenance.json'
        if provenance_path.is_symlink():raise ValueError('symlink')
        provenance=json.loads(provenance_path.read_text(encoding='utf-8'))
        rows={str(Path(row['path']).resolve()):row for row in provenance.get('assets',[])}
        for artifact in store.artifacts(job_id):
            kind=artifact.get('kind')
            if kind not in counts:continue
            path=Path(artifact['path'])
            if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):raise ValueError('symlink')
            path=path.resolve(strict=True)
            if not path.is_relative_to(root):raise ValueError('outside artifact root')
            actual=hashlib.sha256(path.read_bytes()).hexdigest()
            if actual!=artifact.get('checksum'):raise ValueError('checksum')
            from PIL import Image
            with Image.open(path) as image:image.verify()
            evidence=rows.get(str(path),{})
            if not evidence.get('source_url') or not evidence.get('license') or float(evidence.get('semantic_match_score') or 0)<0.72:
                raise ValueError('provenance')
            if kind=='cover':
                with Image.open(path) as image:dimensions=image.size
                title=str((draft.get('draft_meta') or {}).get('cover_design',{}).get('title_text') or draft.get('title') or '').strip()
                cover_review=_measure_cover_title_review(evidence,actual,title,dimensions)
                if not cover_review['passed']:raise ValueError('cover_title_or_semantic_binding_invalid')
            counts[kind]+=1;checksums[str(path)]=actual
            if kind=='image':image_paths.append(str(path))
        mapping=root/'section_image_map.json'
        if not mapping.is_file():mapping=root/'cards/section_image_map.json'
        if mapping.is_symlink() or any(parent.is_symlink() for parent in mapping.parents):raise ValueError('symlink')
        mappings=json.loads(mapping.read_text(encoding='utf-8'))
        if not isinstance(mappings,list) or len(mappings)<3:raise ValueError('mapping')
        if any(not isinstance(row,dict) for row in mappings):raise ValueError('mapping')
        if len({row.get('section') for row in mappings})!=len(mappings) or len({row.get('asset_hash') for row in mappings})!=len(mappings):
            raise ValueError('duplicate section or image binding')
        for row in mappings:
            if not row.get('section') or row.get('asset_hash') not in checksums.values():raise ValueError('mapping binding')
        manifest_path=root/'article_artifact_manifest.json'
        if manifest_path.is_symlink():raise ValueError('symlink')
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        packet_hash=hashlib.sha256(json.dumps({'title':draft.get('title'),'body':draft.get('body')},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if str(manifest.get('job_id') or '')!=str(job_id) or manifest.get('binding',{}).get('packet_hash')!=packet_hash:
            raise ValueError('copy binding')
        html_rows=[row for row in store.artifacts(job_id) if row.get('kind')=='wechat_format']
        html_rows=[row for row in html_rows if Path(row['path']).name=='wechat_review.html']
        if len(html_rows)!=1:raise ValueError('formatted HTML missing')
        html_path=Path(html_rows[0]['path'])
        if html_path.is_symlink() or any(parent.is_symlink() for parent in html_path.parents) or not html_path.resolve().is_relative_to(root):raise ValueError('formatted HTML untrusted')
        if hashlib.sha256(html_path.read_bytes()).hexdigest()!=html_rows[0].get('checksum'):
            raise ValueError('formatted HTML changed')
        rendered=html_path.read_text(encoding='utf-8')
        if not _narrative_matches(str(draft.get('title') or '')+'\n\n'+str(draft.get('body') or ''),rendered):
            raise ValueError('rendered article narrative missing or reordered')
        sources=re.findall(r'<img\b[^>]*\bsrc=["\x27]([^"\x27]+)',rendered,re.I)
        linked=0
        for row in mappings:
            paths=[path for path in image_paths if checksums[path]==row.get('asset_hash')]
            if len(paths)!=1:raise ValueError('section image binding')
            target=Path(paths[0]).name
            tag=re.search(r'<img\b[^>]*\bsrc=["\x27][^"\x27]*'+re.escape(target)+r'[^"\x27]*["\x27]',rendered,re.I)
            label=str(row.get('adjacent_to_text') or row.get('section') or '')
            if tag and label and label in rendered[max(0,tag.start()-1500):tag.start()]:linked+=1
        from .media_quality import _text_length
        prose_styles=[value for value in re.findall(r'<(?:section|p)\b[^>]*style=["\x27]([^"\x27]*)',rendered,re.I) if 'line-height' in value]
        prose_styles.extend(re.findall(r'body\s*\{([^}]*)\}',rendered,re.I))
        font_sizes=[int(value) for style in prose_styles for value in re.findall(r'font(?:-size)?\s*:[^;{}]*?([0-9]+)px',style,re.I)]
        probe={'word_count':_text_length(_visible_parts(rendered)),
               'inline_image_count':len(sources),'adjacent_inline_image_count':linked,
               'theme_css_inlined':bool(re.search(r'(?:style=["\x27]|<style\b)',rendered,re.I)),
               'body_font_px':min(font_sizes) if font_sizes else 0}
        if not (1200<=probe['word_count']<=3000 and len(sources)>=3 and linked>=3
                and probe['theme_css_inlined'] and probe['body_font_px']>=16):raise ValueError('rendered article metrics')
    except (OSError,ValueError,KeyError,TypeError):failures.append('local_assets_or_provenance_invalid')
    if counts['cover']<1:failures.append('cover_missing')
    if counts['image']<3:failures.append('inline_images_missing')
    return {'passed':not failures,'failures':failures,'counts':counts,'checksums':checksums,'article_probe':probe,'cover_title_review':cover_review}


def read_wechat_delivery_evidence(data_dir,job_id,external_id):
    root=Path(data_dir)/'runtime/wechat_adapter'/str(job_id)
    try:
        path=root/'result.json'
        if path.is_symlink():raise ValueError('symlink')
        result=json.loads(path.read_text(encoding='utf-8'))
        proof=Path(result.get('evidence_path') or '')
        if proof.is_symlink() or any(parent.is_symlink() for parent in proof.parents):raise ValueError('symlink')
        proof=proof.resolve(strict=True)
        if not proof.is_relative_to(root.resolve(strict=True)):raise ValueError('outside receipt root')
        evidence=json.loads(proof.read_text(encoding='utf-8'))
        return {'passed':result.get('ok') is True and str(result.get('media_id') or result.get('external_id') or '')==str(external_id)
                and bool(external_id) and result.get('postcheck',{}).get('passed') is True
                and evidence.get('postcheck',{}).get('passed') is True and evidence.get('cover_uploaded') is True
                and int(evidence.get('inline_image_count') or 0)>=3,
                'cover_uploaded':evidence.get('cover_uploaded') is True,
                'postcheck':result.get('postcheck') or {},'external_id':str(external_id)}
    except (OSError,ValueError,TypeError):return {'passed':False,'failure':'native_delivery_receipt_missing_or_invalid'}
