from . import native_layout as _site_paths
import html
import re
import subprocess
import tempfile
from pathlib import Path


def _html_anything(markdown: str) -> str | None:
    """Try html-anything CLI, fall back to simple converter"""
    md_path = None
    out_path = None
    try:
        tf = tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False)
        tf.write(markdown)
        md_path = tf.name
        tf.close()
        out_path = md_path + ".html"
        r = subprocess.run(
            ["html-anything", "-t", "article", "-o", out_path, md_path],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode == 0:
            html = Path(out_path).read_text(encoding="utf-8")
            start = html.find("<body")
            end = html.find("</body>")
            if start != -1 and end != -1:
                start = html.index(">", start) + 1
                return html[start:end]
            return html
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    finally:
        for p in [md_path, out_path]:
            if p:
                try: Path(p).unlink(missing_ok=True)
                except OSError: pass
    return None


def _strip_html_comments(text):
    return re.sub(r"<!--.*?-->", "", str(text or ""), flags=re.DOTALL).strip()


def _plain(text):
    cleaned = _strip_html_comments(text)
    cleaned = re.sub(r"^\s*\*[^*\n]{1,32}\*\s*$", "", cleaned, flags=re.MULTILINE)
    # Preserve fill-in-the-blank underscores (e.g. "编号：____；") instead of stripping '_' into "编号：；".
    cleaned = re.sub(r"(?<=[:：=（(])\s*_{2,}", "（待填）", cleaned)
    cleaned = re.sub(r"_{2,}(?=\s*[;；,，。｜|）)])", "（待填）", cleaned)
    return re.sub(r"[#*_`>]+", "", cleaned).strip()


def _close_unbalanced_openers(text):
    """Trim any dangling unclosed opening quotes/brackets left by hard digest truncation (d110)."""
    pairs = (("「", "」"), ("『", "』"), ("“", "”"), ("（", "）"), ("(", ")"))
    for opener, closer in pairs:
        if text.count(opener) > text.count(closer):
            idx = text.rfind(opener)
            if idx >= 12:
                text = text[:idx].rstrip("，,：:；;、 ")
            else:
                text = text.replace(opener, "")
    return text.rstrip("，,：:；;、 ")


def _wechat_digest(title, body, limit=54):
    """Build a clean reader-facing WeChat digest <= 54 chars aligned with title search intent."""
    cleaned = _strip_html_comments(body)
    title_norm = re.sub(r"\s+", "", str(title or ""))
    candidates = []
    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("|") or line.startswith("---"):
            continue
        if re.fullmatch(r"\*[^*\n]{1,40}\*", line):
            continue
        plain = re.sub(r"[#*_`>\[\]]+", "", line)
        plain = re.sub(r"\(https?://[^)]+\)", "", plain).strip()
        if not plain or (title_norm and re.sub(r"\s+", "", plain) == title_norm):
            continue
        # Skip short column/subtitle kickers before the first substantive sentence (d110/d112).
        if not candidates and len(plain) <= 28 and not re.search(r"[。！？!?]", plain):
            if "｜" in plain or "|" in plain or plain.startswith(("【", "栏目", "专题", "系列")) or len(plain) <= 18:
                continue
        candidates.append(plain)
        if sum(len(c) for c in candidates) >= limit * 2:
            break
    joined = " ".join(candidates).strip() or _plain(title)
    if len(joined) <= limit:
        return _close_unbalanced_openers(joined)
    cut = max(joined.rfind(mark, 0, limit + 1) for mark in "。！？!?；;")
    if cut >= max(16, int(limit * 0.40)):
        return _close_unbalanced_openers(joined[:cut + 1].rstrip("，,：:；; "))
    cut = max(joined.rfind(mark, 0, limit + 1) for mark in "，,：:")
    if cut >= max(16, int(limit * 0.45)):
        res = _close_unbalanced_openers(joined[:cut].rstrip("，,：:；; "))
        return res + "。" if res and res[-1] not in "。！？!?" and len(res) < limit else res
    return _close_unbalanced_openers(joined[:limit].rstrip("，,：:；; "))


XHS_TITLE_LIMIT, XHS_TEXT_LIMIT = 20, 950
XHS_AI_DISCLOSURE = "本笔记由AI辅助创作，配图含AI生成内容。"
_CLAUSE_END = "：:，,；;。！!？?、|｜"


_HOOK_CUES = ("?", "？", "!", "！", "怎么", "如何", "清单", "避坑", "复核", "核对", "步骤", "实测", "防错", "别", "先", "坑", "步", "招")


def _note_title(title):
    """Xiaohongshu allows 20 characters: keep whole clauses, preserve hook/promise over bare topic labels, never cut inside a word."""
    title = _plain(title)
    if len(title) <= XHS_TITLE_LIMIT:
        return title
    for mark in "：:｜|":
        if mark not in title:
            continue
        head, tail = [part.strip() for part in title.split(mark, 1)]
        head_is_bare_label = len(head) <= 11 and not any(cue in head for cue in _HOOK_CUES)
        if head_is_bare_label and tail and any(cue in tail for cue in _HOOK_CUES):
            if 6 <= len(tail) <= XHS_TITLE_LIMIT:
                return tail
            tail_cut = max(tail.rfind(m, 0, XHS_TITLE_LIMIT + 1) for m in _CLAUSE_END)
            if tail_cut >= 6:
                return tail[:tail_cut].strip()
        if 6 <= len(head) <= XHS_TITLE_LIMIT:
            return head
    cut = max(title.rfind(mark, 0, XHS_TITLE_LIMIT + 1) for mark in _CLAUSE_END)
    if cut >= 6:
        return title[:cut].strip()
    head = title[:XHS_TITLE_LIMIT]
    return re.sub(r"[A-Za-z0-9+._-]+$", "", head).strip() or head


_STANDALONE_DIVIDER_RE = re.compile(r"^[\s\-—–─_=*•·~]+$")
_STRUCTURED_ITEM_RE = re.compile(r"^(?:[·•-]\s+|\d+[.、]\s+)")


def _is_structured_item(line):
    return bool(_STRUCTURED_ITEM_RE.match(str(line or "").strip()))


def _condense_item_line(line, cap):
    line = str(line or "").strip()
    if len(line) <= cap:
        return line
    if cap <= 6:
        return line[:max(0, cap)].strip()
    cut = max(line.rfind(mark, 0, cap + 1) for mark in "。！？!?；;")
    if cut >= max(10, int(cap * 0.45)):
        return line[:cut + 1].strip()
    cut = max(line.rfind(mark, 0, cap + 1) for mark in "，,、｜|：:")
    if cut >= max(10, int(cap * 0.45)):
        return line[:cut].rstrip("，,、｜|：: ").strip()
    return line[:cap].rstrip("，,、｜|：: ").strip()


def _fit_structured_lines(lines, budget):
    """Keep all structured rows/bullets intact, condensing only overlong rows via water-filling when needed."""
    joined = "\n".join(lines)
    if len(joined) <= budget:
        return list(lines)
    n = len(lines)
    avail = budget - max(0, n - 1)
    if n >= 2 and avail // n >= 14:
        caps = [0] * n
        open_idx = list(range(n))
        rem = avail
        while open_idx and rem > 0:
            share = max(1, rem // len(open_idx))
            next_open = []
            used = 0
            for i in open_idx:
                need = len(lines[i]) - caps[i]
                if need <= share:
                    caps[i] += need
                    used += need
                else:
                    caps[i] += share
                    used += share
                    next_open.append(i)
            rem -= used
            if used == 0 or len(next_open) == len(open_idx):
                break
            open_idx = next_open
        condensed = [_condense_item_line(ln, caps[i]) for i, ln in enumerate(lines)]
        if all(condensed) and len("\n".join(condensed)) <= budget:
            return condensed
    kept = []
    used = 0
    for ln in lines:
        add = len(ln) + (1 if kept else 0)
        if used + add <= budget:
            kept.append(ln)
            used += add
        elif not kept:
            kept.append(_condense_item_line(ln, budget))
            break
        else:
            break
    return kept


def _trim_at_sentence(text, limit):
    text = str(text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text[:max(0, limit)].strip()
    # d91/d91c/d108: Preserve structured checklist/table blocks ('· ', '- ', '• ', '1. ') FIRST,
    # water-fill condensing long items so all promised states/rows survive instead of dropping tail items.
    all_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    structured_indices = [i for i, ln in enumerate(all_lines) if _is_structured_item(ln)]
    if structured_indices:
        first_item, last_item = structured_indices[0], structured_indices[-1]
        prose_part = "\n".join(all_lines[:first_item]).strip()
        item_lines = all_lines[first_item:last_item + 1]
        items_budget = limit if not prose_part else max(min(limit, len("\n".join(item_lines))), int(limit * 0.78))
        kept_items = _fit_structured_lines(item_lines, items_budget)
        if kept_items:
            items_str = "\n".join(kept_items)
            if not prose_part:
                return items_str
            prose_budget = limit - len(items_str) - 1
            if prose_budget >= 18:
                # Keep the trailing lead-in sentence or compact intro within prose_budget,
                # NEVER slicing mid-clause right before a structured checklist/table block (d95).
                if len(prose_part) <= prose_budget:
                    return prose_part + "\n" + items_str
                # Prefer the last sentence (closest lead-in to the table) if it fits cleanly.
                sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", prose_part) if s.strip()]
                if sents and 8 <= len(sents[-1]) <= prose_budget:
                    return sents[-1] + "\n" + items_str
                cut_p = max(prose_part.rfind(m, 0, prose_budget + 1) for m in "。！？!?；;：:")
                lead = prose_part[:cut_p + 1].strip() if cut_p >= 12 else ""
                if not lead:
                    cut_c = max(prose_part.rfind(m, 0, prose_budget + 1) for m in "，,")
                    if cut_c >= 12:
                        lead = prose_part[:cut_c].strip().rstrip("：:") + "："
                if lead and len(lead) <= prose_budget:
                    return lead + "\n" + items_str
            return items_str
    cut = max(text.rfind(mark, 0, limit + 1) for mark in "。！？!?；;")
    if cut >= max(24, limit // 2) and not text[:cut + 1].rstrip().endswith(("：", ":")):
        return text[:cut + 1].strip()
    cut = max(text.rfind(mark, 0, limit + 1) for mark in "，,、 ")
    if cut >= max(24, limit // 2):
        trimmed = text[:cut].rstrip("，,、：: ").strip()
        if trimmed and trimmed[-1] not in "。！？!?；;":
            trimmed += "。"
        return trimmed
    cut_any = max(text.rfind(mark, 0, limit + 1) for mark in "。！？!?；;，,")
    if cut_any >= 12:
        trimmed = text[:cut_any + (1 if text[cut_any] in "。！？!?；;" else 0)].rstrip("，,、：: ").strip()
        if trimmed and trimmed[-1] not in "。！？!?；;":
            trimmed += "。"
        return trimmed
    return text[:limit].strip()


def _note_blocks_tagged(body):
    """Paragraph blocks of plain text paired with a flag indicating Markdown headings."""
    blocks = []
    for block in re.split(r"\n\s*\n", str(body)):
        lines = [line.strip() for line in block.strip().splitlines() if line.strip()]
        if not lines:
            continue
        is_heading = len(lines) == 1 and bool(re.match(r"^#{1,6}\s+", lines[0]))
        if all(line.startswith("|") for line in lines):
            rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
            rows = [row for row in rows if not all(re.fullmatch(r":?-{2,}:?", cell) for cell in row if cell)]
            lines = [
                "· " + "｜".join(
                    "（待填）" if (not cell or re.fullmatch(r"_{2,}", cell)) else _plain(cell)
                    for cell in row
                )
                for row in rows
            ]
        lines = [line for line in lines if not _STANDALONE_DIVIDER_RE.fullmatch(line)]
        if not lines:
            continue
        text = "\n".join(_plain(line) for line in lines).strip()
        if text and not _STANDALONE_DIVIDER_RE.fullmatch(text):
            blocks.append((text, is_heading))
    return blocks


def _note_blocks(body):
    """Paragraph blocks of plain text; a Markdown table (not rendered by Xiaohongshu) becomes one line per row."""
    return [text for text, _ in _note_blocks_tagged(body)]


def _note_text(hook, body):
    """Preserve all sections (headings + actionable checklist/handoff) cleanly within XHS_TEXT_LIMIT.

    d87/d90: Never emit orphaned headings or standalone divider lines ('—'). When a note has multiple
    sections, reserve every section heading verbatim (so section_image_map anchors stay 100% valid in
    publication_copy) and allocate the remaining budget proportionally across the intro and ALL sections
    so closing checklists and human-handoff steps are never truncated away.
    """
    tagged = _note_blocks_tagged(body)
    plain_hook = _plain(hook)
    if plain_hook and not _STANDALONE_DIVIDER_RE.fullmatch(plain_hook) and (
        not tagged
        or (plain_hook not in tagged[0][0] and tagged[0][0] not in plain_hook and plain_hook[:16] not in tagged[0][0])
    ):
        tagged.insert(0, (plain_hook, False))
    closing = ""
    _generic_cta_re = re.compile(r"^(?:建议)?收藏(?:备用)?[，,。！!]?.*(?:评论区|留言|分享|补充)")
    if len(tagged) > 2 and not tagged[-1][1] and not tagged[-2][1]:
        closing = tagged.pop()[0]
        # d99/d110: If the trailing paragraph is only a generic save/comment CTA while the preceding block
        # contains a specific topic-bound interaction question (even if followed by one wrap-up sentence),
        # promote that specific question into closing so XHS never degrades to generic boilerplate.
        if _generic_cta_re.search(closing) and "？" not in closing and "?" not in closing:
            prev_body = tagged[-1][0]
            q_matches = list(re.finditer(r"([^\n。！？!?]{6,90}[？?])", prev_body))
            if q_matches:
                q_prev = q_matches[-1]
                closing = q_prev.group(1).strip()
                prefix = prev_body[:q_prev.start()].rstrip()
                suffix = prev_body[q_prev.end():].strip()
                remaining = (prefix + ("\n" if prefix and suffix else "") + suffix).strip()
                if len(remaining) >= 20:
                    tagged[-1] = (remaining, False)
                else:
                    tagged.pop()
    elif len(tagged) > 1 and not tagged[-1][1] and not any(is_h for _, is_h in tagged):
        closing = tagged.pop()[0]
    elif tagged and not tagged[-1][1]:
        # d92: When the final section has only one paragraph containing the closing CTA question,
        # extract that trailing question sentence into `closing` so proportional trimming never drops it.
        last_body = tagged[-1][0]
        q_match = re.search(r"([^\n。！？!?]{6,80}[？?])\s*$", last_body)
        if q_match and q_match.start() >= 20:
            closing = q_match.group(1).strip()
            tagged[-1] = (last_body[:q_match.start()].rstrip(), False)
    tail = [part for part in (closing, XHS_AI_DISCLOSURE) if part]
    budget = XHS_TEXT_LIMIT - sum(len(part) + 2 for part in tail)

    intro_blocks = []
    sections = []
    cur_heading = None
    cur_bodies = []
    for text, is_heading in tagged:
        if is_heading:
            if cur_heading is not None and cur_bodies:
                sections.append((cur_heading, cur_bodies))
            cur_heading = text
            cur_bodies = []
        elif cur_heading is None:
            intro_blocks.append(text)
        else:
            cur_bodies.append(text)
    if cur_heading is not None and cur_bodies:
        sections.append((cur_heading, cur_bodies))

    kept = []
    if not sections:
        rem = budget
        for text in intro_blocks:
            if len(text) + 2 <= rem:
                kept.append(text)
                rem -= len(text) + 2
    else:
        full_intro = "\n".join(intro_blocks).strip()
        full_sections = [(h, "\n".join(bs).strip()) for h, bs in sections]
        total_full = (len(full_intro) + 2 if full_intro else 0) + sum(len(h) + 2 + len(b) + 2 for h, b in full_sections)
        if total_full <= budget:
            if full_intro:
                kept.append(full_intro)
            for h, b in full_sections:
                kept.append(h)
                kept.append(b)
        else:
            # Reserve all section headings first; drop tail sections only in extreme cases where headings alone overflow.
            usable_sections = []
            heading_cost = 0
            for h, b in full_sections:
                if heading_cost + len(h) + 2 + 42 <= budget:
                    usable_sections.append((h, b))
                    heading_cost += len(h) + 2
            body_budget = max(0, budget - heading_cost - 2 * len(usable_sections))
            intro_share = 0
            if full_intro and body_budget > 80:
                intro_share = min(len(full_intro), max(60, int(body_budget * 0.22)))
                if body_budget - intro_share - 2 < 45 * len(usable_sections):
                    intro_share = max(0, body_budget - 45 * len(usable_sections) - 2)
                if intro_share >= 30:
                    trimmed_intro = _trim_at_sentence(full_intro, intro_share)
                    if trimmed_intro:
                        kept.append(trimmed_intro)
                        body_budget -= len(trimmed_intro) + 2
            n_sec = len(usable_sections)
            if n_sec:
                # Two-pass fair allocation: short sections keep full length; checklist/table sections
                # ("· " / "- " / numbered rows) receive 2.6x and handoff/retest/boundary modules receive
                # 2.0x share priority so saveable XHS templates & escalation steps survive intact (d96/d108/d124).
                raw_lens = [len(b) for _, b in usable_sections]
                handoff_tokens = ("接管", "排查", "复测", "复核", "留存", "原记录", "边界", "拒收", "签收", "不替代", "阈值")
                weights = [
                    2.6
                    if any(_is_structured_item(ln) for ln in b.splitlines())
                    else (2.0 if any(tok in h or tok in b for tok in handoff_tokens) else 1.0)
                    for h, b in usable_sections
                ]
                shares = [0] * n_sec
                rem_b = body_budget
                open_idx = list(range(n_sec))
                while open_idx and rem_b > 0:
                    w_sum = sum(weights[i] for i in open_idx)
                    next_open = []
                    consumed = 0
                    for i in open_idx:
                        alloc = max(1, int(rem_b * (weights[i] / w_sum)))
                        if raw_lens[i] - shares[i] <= alloc:
                            add = raw_lens[i] - shares[i]
                            shares[i] += add
                            consumed += add
                        else:
                            shares[i] += alloc
                            consumed += alloc
                            next_open.append(i)
                    rem_b -= consumed
                    if consumed == 0 or len(next_open) == len(open_idx):
                        break
                    open_idx = next_open
                kept_section_indices: list[tuple[int, float]] = []
                intro_idx = 0 if (kept and full_intro) else None
                for (h, b), limit, weight in zip(usable_sections, shares, weights):
                    trimmed = _trim_at_sentence(b, max(30, limit))
                    if trimmed:
                        kept.append(h)
                        kept_section_indices.append((len(kept), weight))
                        kept.append(trimmed)
                # d124: If _trim_at_sentence floor or multi-row rounding nudged total past XHS_TEXT_LIMIT,
                # proportionally trim the longest low-priority block instead of truncating the tail section.
                while len("\n\n".join(kept + tail)) > XHS_TEXT_LIMIT:
                    overflow = len("\n\n".join(kept + tail)) - XHS_TEXT_LIMIT
                    candidates_trim = []
                    if intro_idx is not None and len(kept[intro_idx]) > 36:
                        candidates_trim.append((0.5, len(kept[intro_idx]), intro_idx))
                    for k_idx, w in kept_section_indices:
                        if len(kept[k_idx]) > 36:
                            candidates_trim.append((w, len(kept[k_idx]), k_idx))
                    if not candidates_trim:
                        break
                    # Shrink lowest weight first, breaking ties by longest block length
                    candidates_trim.sort(key=lambda item: (item[0], -item[1]))
                    _, cur_len, target_idx = candidates_trim[0]
                    new_cap = max(30, cur_len - max(overflow, 8))
                    shorter = _trim_at_sentence(kept[target_idx], new_cap)
                    if not shorter or len(shorter) >= cur_len:
                        shorter = kept[target_idx][:new_cap].rstrip()
                    if len(shorter) >= cur_len:
                        break
                    kept[target_idx] = shorter
    text = "\n\n".join(kept + tail)
    return text if len(text) <= XHS_TEXT_LIMIT else text[:XHS_TEXT_LIMIT - len(XHS_AI_DISCLOSURE) - 2].rsplit("\n", 1)[0] + "\n\n" + XHS_AI_DISCLOSURE


def _hashtags(job):
    draft_meta = job.get("draft_meta", {})
    if draft_meta.get("hashtags"):
        return ["#" + str(word).lstrip("#").replace(" ", "") for word in draft_meta["hashtags"][:6]]
    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}|[\u4e00-\u9fff]{2,6}", job.get("topic", ""))
    tags = list(dict.fromkeys(words + ["AI内容", "效率工具"]))[:6]
    return ["#" + word.replace(" ", "") for word in tags]


def _inline_wechat_md(text):
    escaped = html.escape(str(text or ""))
    escaped = re.sub(
        r"&lt;(https?://(?:(?!(?:&gt;|&quot;|&#x27;))\S)+)&gt;",
        r'<a href="\1" style="color:#1d4ed8;text-decoration:underline;">\1</a>',
        escaped,
    )
    escaped = re.sub(r"\*\*(.+?)\*\*", r'<strong style="color:#111827;font-weight:700;">\1</strong>', escaped)
    escaped = escaped.replace("**", "")
    escaped = re.sub(r"`([^`]+)`", r'<code style="background:#f3f4f6;color:#111827;padding:1px 5px;border-radius:3px;font-size:14px;">\1</code>', escaped)
    escaped = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2" style="color:#1d4ed8;text-decoration:underline;">\1</a>', escaped)
    escaped = re.sub(r"(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", escaped)
    return escaped


def _html_article(body):
    cleaned_body = _strip_html_comments(body)
    lines = cleaned_body.splitlines()
    sections = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        # Markdown pipe table -> styled HTML table
        if line.startswith("|") and line.endswith("|") and i + 1 < n and re.fullmatch(r"\|[\s:\-|]+\|", lines[i + 1].strip()):
            header_cells = [c.strip() for c in line.strip("|").split("|")]
            i += 2
            body_rows = []
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                body_rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            ths = "".join(
                f'<th style="border:1px solid #d1d5db;background:#f3f4f6;padding:8px 10px;text-align:left;font-weight:700;color:#111827;">{_inline_wechat_md(c)}</th>'
                for c in header_cells
            )
            trs = []
            for r_idx, row in enumerate(body_rows):
                bg = "#ffffff" if r_idx % 2 == 0 else "#f9fafb"
                tds = "".join(
                    f'<td style="border:1px solid #d1d5db;background:{bg};padding:8px 10px;vertical-align:top;color:#1f2937;">{_inline_wechat_md(c)}</td>'
                    for c in row
                )
                trs.append(f"<tr>{tds}</tr>")
            sections.append(
                '<table style="width:100%;border-collapse:collapse;margin:16px 0;font-size:14px;line-height:1.6;">'
                f"<thead><tr>{ths}</tr></thead><tbody>{''.join(trs)}</tbody></table>"
            )
            continue
        if line.startswith("# ") and not line.startswith("## "):
            sections.append(f'<h1 style="font-size:22px;font-weight:700;line-height:1.4;color:#111827;margin:20px 0 14px;">{_inline_wechat_md(line[2:].strip())}</h1>')
            i += 1
            continue
        if line.startswith("## ") and not line.startswith("### "):
            sections.append(f'<h2 style="font-size:18px;font-weight:700;line-height:1.45;color:#111827;border-left:4px solid #2563eb;padding-left:10px;margin:24px 0 12px;">{_inline_wechat_md(line[3:].strip())}</h2>')
            i += 1
            continue
        if line.startswith("### "):
            sections.append(f'<h3 style="font-size:16px;font-weight:700;line-height:1.5;color:#1f2937;margin:18px 0 10px;">{_inline_wechat_md(line[4:].strip())}</h3>')
            i += 1
            continue
        if line.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            inner = "<br>".join(_inline_wechat_md(q) for q in q_lines if q)
            sections.append(f'<blockquote style="margin:16px 0;padding:12px 14px;background:#f8fafc;border-left:4px solid #3b82f6;color:#334155;font-size:15px;line-height:1.75;">{inner}</blockquote>')
            continue
        if re.match(r"^(?:[-*+]\s+|\[[ xX]\]\s+|\d+[.．、]\s+)", line):
            items = []
            while i < n and re.match(r"^(?:[-*+]\s+|\[[ xX]\]\s+|\d+[.．、]\s+)", lines[i].strip()):
                item_text = re.sub(r"^(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\[[ xX]\]\s+|\d+[.．、]\s+)", "", lines[i].strip())
                items.append(f'<li style="margin:6px 0;line-height:1.75;color:#1f2937;">{_inline_wechat_md(item_text)}</li>')
                i += 1
            sections.append(f'<ul style="margin:12px 0 16px;padding-left:22px;">{"".join(items)}</ul>')
            continue
        if line in ("---", "***", "___"):
            sections.append('<hr style="border:none;border-top:1px solid #e5e7eb;margin:20px 0;">')
            i += 1
            continue
        para = [line]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if (not nxt or nxt.startswith("#") or nxt.startswith(">") or nxt.startswith("|")
                    or nxt in ("---", "***", "___")
                    or re.match(r"^(?:[-*+]\s+|\[[ xX]\]\s+|\d+[.．、]\s+)", nxt)):
                break
            para.append(nxt)
            i += 1
        sections.append(f'<p style="margin:0 0 14px;font-size:16px;line-height:1.8;color:#1f2937;">{"<br>".join(_inline_wechat_md(p) for p in para)}</p>')
    return (
        '<section style="max-width:680px;margin:0 auto;padding:8px 12px;'
        'font-family:-apple-system,BlinkMacSystemFont,Helvetica Neue,PingFang SC,Microsoft YaHei,sans-serif;'
        'font-size:16px;line-height:1.8;color:#1f2937;">'
        + "".join(sections)
        + "</section>"
    )


def format_threads_copy(job, *, phase='generation'):
    """按当前 Threads 合同保真格式化；本函数不作原生语义审核。"""
    if phase not in {'generation', 'rendered'}:
        raise ValueError('threads_current_quality_phase_invalid')
    from .run_contract import build_run_contract
    contract = build_run_contract('threads')
    rules = contract.get('channel_rules') or {}
    required = {'conversational_tone', 'engagement_question', 'hashtag_1_to_3'}
    if set(rules.get('quality_gates') or []) != required:
        raise ValueError('threads_current_quality_rules_unsupported')
    brief = job.get('brief') or {}
    meta = job.get('draft_meta') or {}
    contracts = [bound for bound in (job.get('run_contract'), brief.get('run_contract')) if bound is not None]
    if contracts:
        if any(not isinstance(bound, dict) or bound != contracts[0] for bound in contracts):
            raise ValueError('threads_current_run_contract_mismatch')
        contract = build_run_contract('threads', audio_plan=contracts[0].get('audio_plan'))
        if contracts[0] != contract:
            raise ValueError('threads_current_run_contract_mismatch')
    forms = [item for item in (job.get('content_form'), brief.get('content_form'),
                              meta.get('content_form')) if item is not None]
    forms = ['image_text_post' if item == 'image_text' else item for item in forms]
    if not forms or len(set(forms)) != 1 or forms[0] not in rules.get('primary_types', []):
        raise ValueError('threads_current_content_form_missing_or_conflicting')
    limit, max_images = rules.get('char_limit'), rules.get('max_images')
    if type(limit) is not int or limit <= 0 or type(max_images) is not int or max_images <= 0:
        raise ValueError('threads_current_numeric_rules_invalid')
    title, body = job.get('title'), job.get('body')
    if not isinstance(title, str) or not isinstance(body, str) or not title.strip() or not body.strip():
        raise ValueError('threads_current_copy_missing')
    first_line = re.sub(r'^#{1,6}\s+', '', body.strip().splitlines()[0]).strip()
    if first_line == title.strip():
        raise ValueError('threads_current_title_repeated_in_body')
    text = title.strip() + '\n\n' + body.strip()
    # 仅使用当前生成的标签；没有标签时拒绝，不生成默认标签，不删除原文中的 #。
    tag_sources = [item for item in (job.get('hashtags'), meta.get('hashtags')) if item is not None]
    if tag_sources and any(item != tag_sources[0] for item in tag_sources):
        raise ValueError('threads_current_hashtags_conflicting')
    tags = tag_sources[0] if tag_sources else []
    if not isinstance(tags, list) or any(not isinstance(tag, str) or not re.fullmatch(r'#?\w+', tag) for tag in tags):
        raise ValueError('threads_current_hashtags_invalid')
    tags = ['#' + tag.lstrip('#') for tag in tags]
    if len({tag.casefold() for tag in tags}) != len(tags):
        raise ValueError('threads_current_hashtags_duplicate')
    def visible_tags(value):
        without_urls = re.sub(r'https?://\S+', '', value)
        return re.findall(r'(?<![\w/#])#\w+', without_urls)
    inline = {tag.casefold() for tag in visible_tags(text)}
    missing = [tag for tag in tags if tag.casefold() not in inline]
    if missing:
        text += '\n\n' + ' '.join(missing)
    final_tags = visible_tags(text)
    if len({tag.casefold() for tag in final_tags}) != len(final_tags):
        raise ValueError('threads_current_hashtags_duplicate')
    count = len(final_tags)
    if not 1 <= count <= 3:
        raise ValueError('threads_current_hashtag_count_outside_1_to_3')
    if len(text) > limit:
        raise ValueError('threads_current_copy_length_exceeds_rule')
    image_count = None
    if 'images' in job:
        images = job['images']
        if not isinstance(images, list) or len(images) > max_images:
            raise ValueError('threads_current_images_invalid_or_exceed_rule')
        image_count = len(images)
    if phase == 'rendered':
        actual_images = job.get('images') or []
        if any(not isinstance(row, dict) or row.get('role') not in {'image', 'cover'}
               or not isinstance(row.get('path'), str) or not row.get('checksum')
               or type(row.get('artifact_id')) is not int for row in actual_images):
            raise ValueError('threads_rendered_registered_image_inventory_required')
        if forms[0] == 'image_text_post' and not any(row['role'] == 'image' for row in actual_images):
            raise ValueError('threads_rendered_image_text_actual_images_missing')
    return {'text': text, 'rulebook_sha256': contract['rulebook']['sha256'],
            'char_count': len(text), 'char_limit': limit, 'hashtag_count': count,
            'image_count_if_supplied': image_count, 'max_images': max_images,
            'semantic_review_required': True,
            'required_native_auto_checks': sorted('channel_rule:' + gate for gate in required)}


def format_for_platform(job, platform,*,audio_phase='rendered'):
    platform = platform.lower()
    from .task_source_inputs import project_task_source_job
    job=project_task_source_job(job,platform)
    title, body = job["title"].strip(), job["body"].strip()
    profile = job.get("profile", "default")
    draft_meta = job.get("draft_meta", {})
    base = {"platform": platform, "sources": job.get("brief", {}).get("sources", []), "profile": profile}
    if platform in {"wechat", "weixin", "wechat_official"}:
        clean_body = _strip_html_comments(body)
        # d111/d112: Ensure verified source URLs and SEO hashtags are visible without duplicating headings
        # or contradicting self-claims like "无外部链接".
        raw_sources = base.get("sources")
        src_list = list(raw_sources) if isinstance(raw_sources, (list, tuple)) else []
        visible_sources = []
        for src in src_list:
            s = str(src).strip()
            if s.startswith(("http://", "https://")) and s not in clean_body and s not in visible_sources:
                visible_sources.append(s)
        if visible_sources:
            clean_body = re.sub(r"（?(?:无外部链接|不含外部链接|未附外部链接)）?", "", clean_body)
            bullet_lines = "\n".join(
                f"- 选题背景线索（仅作业务场景与议题参考，非本文工位案例、岗位权限或实测数据来源）：[{s}]({s})"
                for s in visible_sources[:5]
            )
            if re.search(r"^#{2,3}\s+参考来源\s*$", clean_body, flags=re.MULTILINE):
                clean_body = clean_body.rstrip() + "\n" + bullet_lines
            else:
                clean_body = (
                    clean_body.rstrip()
                    + "\n\n### 参考来源\n> 说明：以下公开链接仅作选题背景与业务场景线索参考，文中示例推演与核对清单均非实测结果。\n"
                    + bullet_lines
                )
        tags = _hashtags(job)
        if tags and not any(tag in clean_body for tag in tags[:2]):
            clean_body = clean_body.rstrip() + "\n\n" + " ".join(tags[:5])
        html_body = _html_article(clean_body)
        digest = _wechat_digest(title, clean_body, limit=54)
        author = str(draft_meta.get("author") or (job.get("brief") or {}).get("author") or "马吉克AI工作台").strip()
        geo_tag = str(
            draft_meta.get("geo_tag")
            or (draft_meta.get("strategy_brief") or {}).get("seo_geo_intent")
            or "AI实用工作流"
        ).strip()[:64]
        return {
            **base,
            "kind": "article",
            "title": title[:64],
            "summary": digest,
            "digest": digest,
            "author": author,
            "geo_tag": geo_tag,
            "html": html_body,
        }
    if platform in {"xiaohongshu", "rednote"}:
        return {**base, "kind": "note", "title": _note_title(title), "text": _note_text(draft_meta.get("hook", ""), body),
                "hashtags": _hashtags(job), "ai_assisted_disclosure": XHS_AI_DISCLOSURE}
    if platform in {"youtube"}:
        desc = _plain(body)[:5000]
        return {**base, "kind": "video", "title": title[:100], "caption": desc, "hashtags": _hashtags(job)}
    if platform in {"bilibili"}:
        form=(job.get('brief') or {}).get('content_form')
        if form not in {'edited_short_video','tutorial_video'}:
            raise ValueError('bilibili_native_video_form_required')
        tags=draft_meta.get('hashtags') or []
        if not isinstance(tags,list) or any(not isinstance(tag,str) or not tag.strip() for tag in tags):
            raise ValueError('bilibili_current_video_tags_invalid')
        audio=(draft_meta.get('video_toolchain_plan') or {}).get('audio_plan') or {}
        return {**base, 'kind':'video', 'content_form':form, 'title':title,
                'description':_plain(body), 'caption':_plain(body), 'tags':list(tags),
                'bgm_source':audio,
                'recommended_publish_time':draft_meta.get('recommended_publish_time') or
                    ((job.get('brief') or {}).get('publishing_plan') or {}).get('recommended_publish_time')}
    if platform in {"douyin", "tiktok", "kuaishou", "shipinhao"}:
        hook = draft_meta.get("hook", "")
        caption = f"{hook} {_plain(body)}".strip() if hook else _plain(body)
        script = draft_meta.get("video_prompt") or _plain(body)
        formatted={**base, "kind": "video", "title": _plain(title)[:30], "caption": caption[:220], "script": script[:1200], "hashtags": _hashtags(job)}
        audio=(draft_meta.get('video_toolchain_plan') or {}).get('audio_plan') or {}
        if audio.get('status')=='resolved' and audio.get('route')=='embedded_licensed_bgm' and audio.get('license')=='https://creativecommons.org/licenses/by/4.0/':
            from .audio_attribution_formatter import bind_audio_attribution,prepare_audio_attribution
            if audio_phase=='planning':
                return prepare_audio_attribution(formatted,audio,platform=platform,copy_limit=220)
            if audio_phase!='rendered':raise ValueError('music_copy_phase_invalid')
            video=Path((draft_meta.get('video_artifact') or {}).get('path') or '')
            metadata=draft_meta.get('native_metadata_revision')
            if metadata:
                import hashlib,json
                from .media import MediaBridge
                root=Path(metadata['path'])
                if (str(job.get('id'))!='940c5334ccb445a0' or metadata.get('video_sha256')!='733d65daee0843636d29efb67c69ddb7e6d5b6fd2e10cf91575870ea05615e55'
                        or hashlib.sha256(video.read_bytes()).hexdigest()!=metadata['video_sha256']
                        or root.is_symlink() or any(p.is_symlink() for p in root.parents)
                        or not root.resolve().is_relative_to(_site_paths.location("legacy_artifact"))
                        or hashlib.sha256((root/'trusted_run_manifest.json').read_bytes()).hexdigest()!=metadata['trusted_sha256']
                        or hashlib.sha256((root/'delivery_manifest.json').read_bytes()).hexdigest()!=metadata['delivery_sha256']
                        or hashlib.sha256((root/'cover.png').read_bytes()).hexdigest()!=metadata.get('cover_sha256')
                        or not (root/'cover.png').samefile(metadata['cover_path'])
                        or not (root/'final.mp4').samefile(video)):
                    raise ValueError('native_metadata_revision_binding_invalid')
                MediaBridge._validate_trusted_video_manifest(root,expected_output=root/'final.mp4')
                video=root/'final.mp4'
            from .resolved_audio_inputs import verify_rendered_audio_binding,actual_audio_render_changes
            verify_rendered_audio_binding(audio,video.parent,video,platform=platform)
            changes=actual_audio_render_changes(video.parent,video,audio)
            formatted=bind_audio_attribution(formatted,audio,platform=platform,render_changes=changes,copy_limit=220)
            planned=(draft_meta.get('video_toolchain_plan') or {}).get('music_publication_copy')
            packet_path=video.parent/'packet.json'
            if not planned or planned.get('caption')!=formatted['caption'] or not packet_path.is_file():
                raise ValueError('music_publication_copy_not_bound')
            import json
            packet=json.loads(packet_path.read_text(encoding='utf-8'))
            if packet.get('description')!=formatted['caption'] or packet.get('music_attribution')!=formatted['music_attribution']:
                raise ValueError('music_packet_copy_differs_from_review')
        return formatted
    if (platform in {"twitter", "x"}
            and (job.get("id") == "25110343c3354385" or draft_meta.get("target_adaptation_ref"))):
        from .target_adaptation import read_target_adaptation
        import hashlib
        target = read_target_adaptation(job, platform)
        text = target["caption"]
        if (not isinstance(text, str) or not 8 <= len(text) <= 275
                or hashlib.sha256(text.encode()).hexdigest() != target["caption_sha256"]):
            raise ValueError("twitter_target_copy_source_or_length_invalid")
        return {**base, "kind": "short", "text": text,
                "target_copy_ref": target["target_copy_ref"],
                "caption_sha256": target["caption_sha256"]}
    if platform == 'threads':
        measured = format_threads_copy(job, phase='rendered')
        return {**base, 'kind': 'short', 'text': measured['text'],
                'threads_copy_measurements': {key: value for key, value in measured.items() if key != 'text'}}
    if platform in {"twitter", "x", "mastodon", "bluesky"}:
        text = f"{_plain(title)}\n\n{_plain(body)}"
        limit = 280 if platform in {"twitter", "x"} else 500
        return {**base, "kind": "short", "text": text[:limit]}
    if platform in {"reddit"}:
        return {**base, "kind": "post", "title": title[:300], "text": body[:40000], "subreddit": draft_meta.get("subreddit", "manual-selection")}
    if platform in {"facebook", "instagram", "pinterest"}:
        text = _plain(body)[:2000]
        return {**base, "kind": "short", "text": text}
    if platform in {"zhihu", "juejin"}:
        markdown = body
        raw_sources = base.get("sources")
        src_list = list(raw_sources) if isinstance(raw_sources, (list, tuple)) else []
        visible_sources = [
            str(src).strip()
            for src in src_list
            if str(src).strip().startswith(("http://", "https://")) and str(src).strip() not in markdown
        ]
        if visible_sources:
            seen_src: list[str] = []
            for src in visible_sources:
                if src not in seen_src:
                    seen_src.append(src)
            markdown = (
                markdown.rstrip()
                + "\n\n### 参考来源\n> 说明：以下公开链接仅作业务场景线索参考，不引用原文未经独立核验的成效数字。\n"
                + "\n".join(f"- {src}" for src in seen_src[:5])
            )
        return {**base, "kind": "article", "title": title, "markdown": markdown}
    return {**base, "kind": "article", "title": title, "markdown": body}
