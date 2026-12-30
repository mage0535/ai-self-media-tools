"""Grounded primary-source full-text enrichment (STORM / Crawl4AI pattern, stdlib-only).

Fetches verifiable primary-source text (GitHub README/metadata or full technical
article text) for selected overnight topics and converts it into anchored
evidence cards so article writers work from real technical details rather than
one-paragraph summaries. Never probes private/internal networks and fails open
cleanly so enrichment outages never block a batch.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any

MAX_FETCH_BYTES = 400_000
FETCH_TIMEOUT_SECONDS = 12
MAX_EXCERPT_CHARS = 3200
MAX_EVIDENCE_CARDS = 5
USER_AGENT = "ai-self-media-tools/source-enrichment/1.0 (+https://github.com/mage0535/ai-self-media-tools)"

_VIDEO_HOSTS = (
    "bilibili.com",
    "b23.tv",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "douyin.com",
    "kuaishou.com",
)
_GITHUB_REPO_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "iframe", "form", "button"}
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "pre", "code", "blockquote", "tr", "section", "article", "div"}


def _is_safe_public_https_url(url: str) -> bool:
    """Allow only public https:// URLs; reject localhost, internal domains, and private/reserved IPs."""
    text = str(url or "").strip()
    if not text:
        return False
    try:
        parsed = urllib.parse.urlparse(text)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower().rstrip(".")
    if (
        not host
        or host in {"localhost", "localhost.localdomain", "example.com", "example.org", "example.net"}
        or host.rsplit(".", 1)[-1] in {"local", "internal", "lan", "test", "invalid", "example"}
    ):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for _family, _socktype, _proto, _canon, sockaddr in infos[:6]:
        try:
            ip = ipaddress.ip_address(sockaddr[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
                return False
        except ValueError:
            return False
    return bool(infos)


def _host_matches(url: str, suffixes: tuple[str, ...]) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    return any(host == s or host.endswith("." + s) for s in suffixes)


def source_richness_tier(candidate: dict[str, Any]) -> int:
    """Rank source depth potential: 2=GitHub repo, 1=full-text web/tech article, 0=video blurb/empty."""
    url = str((candidate or {}).get("url") or "").strip()
    if not url.startswith("https://"):
        return 0
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return 0
    host = (parsed.hostname or "").lower()
    if host in {"github.com", "www.github.com"} and _GITHUB_REPO_RE.match(parsed.path or ""):
        return 2
    if _host_matches(url, _VIDEO_HOSTS):
        return 0
    return 1


class _ReadableHTMLParser(HTMLParser):
    """Lightweight stdlib HTML-to-text extractor focusing on <article>/<main> when present."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_main = 0
        self._main_chunks: list[str] = []
        self._all_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t in {"article", "main"}:
            self._in_main += 1
        if t in _BLOCK_TAGS:
            self._append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t in {"article", "main"} and self._in_main > 0:
            self._in_main -= 1
        if t in _BLOCK_TAGS:
            self._append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        cleaned = re.sub(r"[ \t\r\f\v]+", " ", data)
        if cleaned.strip():
            self._append(cleaned)

    def _append(self, chunk: str) -> None:
        self._all_chunks.append(chunk)
        if self._in_main > 0:
            self._main_chunks.append(chunk)

    def text(self) -> str:
        raw = "".join(self._main_chunks if len("".join(self._main_chunks).strip()) >= 350 else self._all_chunks)
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
        lines = [ln for ln in lines if len(ln) >= 6]
        return "\n".join(lines)


class _SafeHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every redirect hop against the public-HTTPS SSRF guard before following."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_safe_public_https_url(newurl):
            raise ValueError("unsafe_redirect_target")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get_text(url: str, *, headers: dict[str, str] | None = None, timeout: int = FETCH_TIMEOUT_SECONDS) -> str:
    if not _is_safe_public_https_url(url):
        raise ValueError("unsafe_or_non_public_url")
    req_headers = {"User-Agent": USER_AGENT, "Accept": "text/markdown,text/plain,text/html,application/json;q=0.9,*/*;q=0.5"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    opener = urllib.request.build_opener(_SafeHTTPSRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url and final_url != url and not _is_safe_public_https_url(final_url):
            raise ValueError("unsafe_redirect_target")
        raw = resp.read(MAX_FETCH_BYTES)
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def _clean_markdown_readme(text: str) -> str:
    cleaned = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", cleaned)
    cleaned = re.sub(r"<img\b[^>]*>", "", cleaned, flags=re.I)
    cleaned = re.sub(r"</?(?:p|div|span|a|br|center|picture|source|details|summary|table|tr|td|th)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_markdown_cards(text: str, source_url: str, *, max_cards: int = MAX_EVIDENCE_CARDS) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    sections = re.split(r"(?m)^(#{1,3}\s+.+)$", text)
    if len(sections) <= 1:
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if len(p.strip()) >= 40]
        for idx, para in enumerate(paragraphs[:max_cards], start=1):
            cards.append({
                "card_id": f"ev-{idx:02d}",
                "heading": f"Primary excerpt {idx}",
                "excerpt": para[:600],
                "source_url": source_url,
            })
        return cards
    lead = sections[0].strip()
    if len(lead) >= 40:
        cards.append({
            "card_id": "ev-01",
            "heading": "Overview",
            "excerpt": lead[:600],
            "source_url": source_url,
        })
    for i in range(1, len(sections) - 1, 2):
        if len(cards) >= max_cards:
            break
        heading = sections[i].lstrip("#").strip()[:80]
        body = sections[i + 1].strip()
        if len(body) < 35:
            continue
        cards.append({
            "card_id": f"ev-{len(cards) + 1:02d}",
            "heading": heading,
            "excerpt": body[:650],
            "source_url": source_url,
        })
    return cards


def _enrich_github_repo(url: str, owner: str, repo: str, *, fetcher=_http_get_text) -> dict[str, Any]:
    api_url = f"https://api.github.com/repos/{owner}/{repo}"
    gh_headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    gh_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if gh_token.strip():
        gh_headers["Authorization"] = f"Bearer {gh_token.strip()}"
    meta: dict[str, Any] = {}
    default_branch = "HEAD"
    try:
        meta_raw = json.loads(fetcher(api_url, headers=gh_headers, timeout=FETCH_TIMEOUT_SECONDS))
        if isinstance(meta_raw, dict):
            default_branch = str(meta_raw.get("default_branch") or "HEAD")
            meta = {
                "full_name": str(meta_raw.get("full_name") or f"{owner}/{repo}"),
                "description": str(meta_raw.get("description") or "").strip(),
                "language": str(meta_raw.get("language") or "").strip(),
                "stars": int(meta_raw.get("stargazers_count") or 0),
                "license": str(((meta_raw.get("license") or {}).get("spdx_id") or "")).strip(),
                "topics": list(meta_raw.get("topics") or [])[:8],
                "pushed_at": str(meta_raw.get("pushed_at") or "").strip(),
            }
    except Exception:
        pass

    readme_text = ""
    readme_url = ""
    for branch in dict.fromkeys([default_branch, "main", "master"]):
        for fname in ("README.md", "readme.md", "README.rst"):
            cand_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{fname}"
            try:
                raw = fetcher(cand_url, headers=None, timeout=FETCH_TIMEOUT_SECONDS)
                if raw and len(raw.strip()) >= 80:
                    readme_text = _clean_markdown_readme(raw)
                    readme_url = cand_url
                    break
            except Exception:
                continue
        if readme_text:
            break

    cards = _extract_markdown_cards(readme_text, url) if readme_text else []
    code_blocks = list(dict.fromkeys(
        m.group(0)[:500]
        for m in re.finditer(r"```[a-zA-Z0-9_-]*\n[\s\S]{20,600}?```", readme_text)
    ))[:2]
    richness = "rich_primary_text" if len(readme_text) >= 400 else ("partial_text" if readme_text or meta else "thin_summary")
    return {
        "status": "enriched" if (readme_text or meta) else "unavailable",
        "evidence_type": "github_repository_readme",
        "source_richness": richness,
        "source_url": url,
        "readme_url": readme_url,
        "repo_metadata": meta,
        "evidence_cards": cards,
        "code_snippets": code_blocks,
        "excerpt": readme_text[:MAX_EXCERPT_CHARS],
        "excerpt_chars": len(readme_text),
    }


def enrich_primary_source(
    url: str,
    *,
    fallback_summary: str = "",
    fetcher=_http_get_text,
) -> dict[str, Any]:
    """Fetch full-text primary evidence for a selected topic URL (fail-open, stdlib-only)."""
    clean_url = str(url or "").strip()
    summary_text = str(fallback_summary or "").strip()
    if not clean_url or not clean_url.startswith("https://"):
        return {
            "status": "skipped",
            "evidence_type": "topic_background_clue",
            "source_richness": "thin_summary",
            "source_url": clean_url,
            "evidence_cards": [],
            "excerpt": summary_text[:1000],
            "excerpt_chars": len(summary_text),
        }
    if _host_matches(clean_url, _VIDEO_HOSTS):
        return {
            "status": "video_summary_only",
            "evidence_type": "video_description_summary",
            "source_richness": "thin_video_summary",
            "source_url": clean_url,
            "evidence_cards": (
                [{"card_id": "ev-01", "heading": "Video source summary", "excerpt": summary_text[:650], "source_url": clean_url}]
                if summary_text else []
            ),
            "excerpt": summary_text[:1200],
            "excerpt_chars": len(summary_text),
        }
    parsed = urllib.parse.urlparse(clean_url)
    host = (parsed.hostname or "").lower()
    if host in {"github.com", "www.github.com"}:
        match = _GITHUB_REPO_RE.match(parsed.path or "")
        if match:
            return _enrich_github_repo(clean_url, match.group(1), match.group(2), fetcher=fetcher)
    try:
        html_or_text = fetcher(clean_url, headers=None, timeout=FETCH_TIMEOUT_SECONDS)
    except Exception as exc:
        return {
            "status": "fetch_failed",
            "reason": f"{type(exc).__name__}: {str(exc)[:120]}",
            "evidence_type": "topic_background_clue",
            "source_richness": "thin_summary",
            "source_url": clean_url,
            "evidence_cards": (
                [{"card_id": "ev-01", "heading": "Fallback summary", "excerpt": summary_text[:650], "source_url": clean_url}]
                if summary_text else []
            ),
            "excerpt": summary_text[:1200],
            "excerpt_chars": len(summary_text),
        }
    if "<html" in html_or_text[:1000].lower() or "<body" in html_or_text[:4000].lower() or "</p>" in html_or_text[:4000].lower():
        parser = _ReadableHTMLParser()
        parser.feed(html_or_text)
        extracted = parser.text()
    else:
        extracted = _clean_markdown_readme(html_or_text)
    cards = _extract_markdown_cards(extracted, clean_url)
    richness = "rich_primary_text" if len(extracted) >= 450 else ("partial_text" if len(extracted) >= 150 else "thin_summary")
    return {
        "status": "enriched" if extracted else "empty",
        "evidence_type": "primary_article_full_text",
        "source_richness": richness,
        "source_url": clean_url,
        "evidence_cards": cards,
        "excerpt": extracted[:MAX_EXCERPT_CHARS],
        "excerpt_chars": len(extracted),
    }


def format_primary_source_evidence(enrichment: dict[str, Any] | None, *, max_chars: int = 2600) -> str:
    """Format fetched primary-source evidence cards into a concise grounded block for writers."""
    if not isinstance(enrichment, dict):
        return ""
    richness = str(enrichment.get("source_richness") or "")
    cards = enrichment.get("evidence_cards") if isinstance(enrichment.get("evidence_cards"), list) else []
    meta = enrichment.get("repo_metadata") if isinstance(enrichment.get("repo_metadata"), dict) else {}
    snippets = enrichment.get("code_snippets") if isinstance(enrichment.get("code_snippets"), list) else []
    if not cards and not meta and not snippets:
        return ""
    lines = [
        f"Verified primary source ({enrichment.get('evidence_type', 'source')}, richness={richness}, url={enrichment.get('source_url', '')}):"
    ]
    if meta:
        parts = [f"{k}={v}" for k, v in meta.items() if v not in ("", None, [], 0)]
        if parts:
            lines.append("Repository metadata: " + "; ".join(parts))
    for card in cards[:MAX_EVIDENCE_CARDS]:
        if isinstance(card, dict) and card.get("excerpt"):
            lines.append(f"- [{card.get('card_id', 'ev')}] {card.get('heading', '')}: {str(card['excerpt'])[:450]}")
    for snip in snippets[:1]:
        if snip:
            lines.append("Verified source code/config snippet:\n" + str(snip)[:450])
    if richness in {"thin_video_summary", "thin_summary"}:
        lines.append(
            "Boundary: this source is a brief overview only (no site-level measurement logs). "
            "Explicitly separate source background from any proposed walkthrough/checklist."
        )
    else:
        lines.append(
            "Grounding rule: anchor concrete steps, commands, and verifiable details directly to the primary source facts above; "
            "do not invent figures or claims absent from this verified text."
        )
    return "\n".join(lines)[:max_chars]
