"""
skills_adapter.py — 桥接项目三 (Hermes Skills + AutoCLI) 到项目一的 CLI。

提供：
  - fetch_hot_data()   → 调用 AutoCLI 采集实时数据
  - generate_content() → 调用 content_gen_fusion.py 生成内容
  - get_status()       → 探测哪些增强能力可用

用法:
    from .skills_adapter import fetch_hot_data, generate_content

集成到项目一 CLI:
    python -m content_platform gen-content --topic "AI" --type article
    python -m content_platform hot-data --source bilibili --limit 5
    python -m content_platform skill-status
"""

import json
import os
import shutil
import subprocess
import sys
from http.client import HTTPConnection
from ipaddress import IPv4Address
from socket import INADDR_LOOPBACK
from datetime import datetime
from pathlib import Path


def _hermes_home():
    return Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))


FUSION_SCRIPT = _hermes_home() / "scripts" / "content_gen_fusion.py"
OUTPUT_DIR = _hermes_home() / "pipeline" / "content_queue"


def autocli_healthy(timeout):
    """Never route the local health probe through an environment proxy or a redirect."""
    conn = HTTPConnection(str(IPv4Address(INADDR_LOOPBACK)), 19925, timeout=timeout)
    try:
        conn.request("GET", "/health")
        return conn.getresponse().status == 200
    finally:
        conn.close()


def _check_autocli():
    """Check if autocli binary + daemon are available."""
    ok = bool(shutil.which("autocli"))
    daemon = False
    if ok:
        try:
            daemon = autocli_healthy(3)
        except Exception:
            pass
    return {"available": ok, "daemon_running": daemon}


def _check_follow_builders():
    path = _hermes_home() / "skills" / "follow-builders"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    return {"available": ok, "builder_count": 26, "kind": "ai_news_digest"}


def _check_aliens_eye():
    path = _hermes_home() / "skills" / "aliens-eye"
    ok = path.is_dir() and (path / "README.md").exists()
    return {"available": ok, "platform_count": 840, "kind": "osint_username_scan"}


def _check_skills():
    """Check which Hermes skill sets are available."""
    skills_base = _hermes_home() / "skills"
    checks = {}
    for name in ["khazix-skills", "kangarooking-skills",
                  "canghe-skills", "huashu-skills"]:
        path = skills_base / name
        count = 0
        if path.is_dir():
            count = len(list(path.rglob("SKILL.md")))
        checks[name.replace("-skills", "")] = {
            "available": count > 0, "skill_count": count
        }
    return checks


def _check_chrome_ext():
    """Check if AutoCLI Chrome extension is active."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(2)
        s.connect((str(IPv4Address(INADDR_LOOPBACK)), 9223))
        s.close()
        return True
    except (socket.timeout, ConnectionRefusedError):
        return False


def _check_guizang_material_illustration():
    """Check if Guizang material illustration skill is available."""
    path = _hermes_home() / "skills" / "creative" / "guizang-material-illustration"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    refs = len(list(path.rglob("*.md"))) if ok else 0
    return {
        "available": ok,
        "ref_count": refs - 3 if ok else 0,
        "capability": "labeled_explanatory_illustrations",
        "kind": "illustration_generation",
    }


def _check_humanizer_zh():
    """Check if Humanizer-zh AI de-writer is available."""
    path = _hermes_home() / "skills" / "humanizer-zh"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    return {
        "available": ok,
        "rule_count": 24,
        "kind": "text_humanization",
    }


def _check_logo_generator():
    """Check if logo-generator skill is available."""
    path = _hermes_home() / "skills" / "creative" / "logo-generator"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    return {
        "available": ok,
        "capability": "svg_logo_generation",
        "kind": "logo_generation",
    }


def _check_gzh_design():
    """Check if gzh-design-skill is available (WeChat article formatting)."""
    path = _hermes_home() / "skills" / "creative" / "gzh-design-skill"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    scripts = list(path.rglob("*.py")) if ok else []
    return {
        "available": ok,
        "theme_count": 6,
        "scripts": len(scripts),
        "capability": "markdown_to_wechat_html",
        "kind": "wechat_formatting",
    }


def _check_magazine_layout():
    """Check if magazine-layout skill is available (article HTML & PDF)."""
    path = _hermes_home() / "skills" / "creative" / "magazine-layout"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    return {
        "available": ok,
        "style_count": 12,
        "has_pdf_export": ok and (path / "scripts" / "html_to_pdf.py").exists(),
        "capability": "markdown_to_magazine_html",
        "kind": "magazine_layout",
    }


def _check_gif_splitter():
    """Check if gif-splitter skill is available (GIF frame splitting)."""
    path = _hermes_home() / "skills" / "utilities" / "gif-splitter"
    ok = path.is_dir() and (path / "SKILL.md").exists()
    return {
        "available": ok,
        "script_available": ok and (path / "scripts" / "split_gif.py").exists(),
        "capability": "gif_frame_splitting",
        "kind": "gif_utility",
    }


def get_status():
    """Return dict of all available enhancements."""
    autocli = _check_autocli()
    skills = _check_skills()
    return {
        "autocli": autocli,
        "chrome_ext": _check_chrome_ext(),
        "fusion_script": FUSION_SCRIPT.exists(),
        "follow_builders": _check_follow_builders(),
        "aliens_eye": _check_aliens_eye(),
        "guizang_material_illustration": _check_guizang_material_illustration(),
        "humanizer_zh": _check_humanizer_zh(),
        "logo_generator": _check_logo_generator(),
        "gzh_design": _check_gzh_design(),
        "magazine_layout": _check_magazine_layout(),
        "gif_splitter": _check_gif_splitter(),
        "skills": skills,
        "total_skills": sum(s["skill_count"] for s in skills.values()),
    }


def fetch_hot_data(source="bilibili", limit=5):
    """
    Fetch real-time hot data via AutoCLI.

    Args:
        source: "bilibili", "douban", "hackernews"
        limit: max items

    Returns:
        list of dicts, or None on failure
    """
    autocli = _check_autocli()
    if not autocli["available"]:
        return {"error": "autocli binary not found"}
    if not autocli["daemon_running"]:
        return {"error": "autocli daemon not running (needed for browser-based sources)"}

    command_map = {
        "bilibili": f"autocli bilibili hot --limit {limit} --format json",
        "douban": f"autocli douban movie-hot --limit {limit} --format json",
        "hackernews": f"autocli hackernews top --limit {limit} --format json",
    }

    cmd = command_map.get(source)
    if not cmd:
        return {"error": f"unknown source: {source}"}

    env = os.environ.copy()
    env["AUTOCLI_API_KEY"] = env.get("AUTOCLI_API_KEY", "")

    try:
        r = subprocess.run(
            cmd.split(),
            capture_output=True, text=True, timeout=30, env=env
        )
        if r.returncode != 0:
            return {"error": f"autocli exit code {r.returncode}: {r.stderr[:200]}"}
        if not r.stdout.strip():
            return {"error": "autocli returned empty"}

        data = json.loads(r.stdout)
        items = data if isinstance(data, list) else data.get("data", [])
        return {
            "source": source,
            "count": len(items),
            "items": items,
            "fetched_at": datetime.now().isoformat(),
        }
    except json.JSONDecodeError:
        return {"error": "autocli returned non-JSON output"}
    except subprocess.TimeoutExpired:
        return {"error": "autocli timed out"}
    except FileNotFoundError:
        return {"error": "autocli command not found"}


def generate_content(topic, content_type="article", save_to_pipeline=False):
    """
    Generate content using Hermes skills bridge (content_gen_fusion.py).

    Args:
        topic: content topic
        content_type: article|video-script|social-post|newsletter|image-series|topic-research
        save_to_pipeline: if True, save task to pipeline queue

    Returns:
        dict with status and generated task info
    """
    if not FUSION_SCRIPT.exists():
        return {"error": f"fusion script not found at {FUSION_SCRIPT}"}

    env = os.environ.copy()
    env["AUTOCLI_API_KEY"] = env.get("AUTOCLI_API_KEY", "")
    env["PYTHONUNBUFFERED"] = "1"

    try:
        r = subprocess.run(
            [sys.executable, str(FUSION_SCRIPT),
             "--topic", topic,
             "--type", content_type],
            capture_output=True, text=True, timeout=120, env=env
        )
        if r.returncode != 0:
            return {"error": f"fusion script failed: {r.stderr[:300]}"}

        return {
            "status": "ok",
            "topic": topic,
            "content_type": content_type,
            "output": r.stdout,
            "generated_at": datetime.now().isoformat(),
        }
    except subprocess.TimeoutExpired:
        return {"error": "fusion script timed out (120s)"}
