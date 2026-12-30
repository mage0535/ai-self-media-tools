"""Dedicated image bridge to the existing Hermes Codex OAuth provider."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import ipaddress
from urllib.parse import urlsplit


def _sanitize_error_detail(message: str) -> str:
    return re.sub(r'(?i)(bearer\s+\S+|sk-[A-Za-z0-9_-]+)', '[REDACTED]', str(message or ''))[:200]


SHAPE_HINTS = {
    'square': 'Square 1:1 image, centered square composition. ',
    'landscape': 'Wide 3:2 landscape image, horizontal composition. ',
    'portrait': 'Tall vertical 9:16 portrait image, vertical composition. ',
}


def aspect_for(size):
    """Hermes accepts only square/landscape/portrait and coerces anything else to landscape (MED89, 11-13:
    "1:1" requests came back 1536x1024)."""
    width, height = map(int, size.split('x'))
    return 'square' if width == height else 'landscape' if width > height else 'portrait'


def shaped_prompt(prompt, size):
    """The Codex image backend ignores the size field and picks the shape from the prompt (MED89: 1024x1024 and
    1080x1920 both came back 1536x1024; with the hint they came back 1254x1254 and 941x1672)."""
    # MED90: image_provider.generate_image now adds the same hint for every provider; never add it twice.
    if prompt.startswith(tuple(SHAPE_HINTS.values())):
        return prompt
    return SHAPE_HINTS[aspect_for(size)] + prompt


def _image_egress(home):
    """Use the host-local Hermes egress in this dedicated image process only."""
    proxy = os.environ.get("US_PROXY")
    if not proxy:
        file = Path(home) / ".env"
        lines = file.read_text(encoding="utf-8").splitlines() if file.is_file() else []
        candidate = next((line.partition("=")[2].strip().strip("'\\\"")
                          for line in lines if line.strip().startswith("HTTPS_PROXY=")), "")
        parsed = urlsplit(candidate)
        try:
            loopback = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname or "").is_loopback
        except ValueError:
            loopback = False
        if (parsed.scheme in ("http", "https", "socks5", "socks5h") and loopback
                and parsed.port and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment):
            proxy = candidate
    if proxy:
        for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            os.environ[key] = proxy
    # SSH shells can inherit CIDRs or bracketed IPv6 entries that httpx treats as invalid ports.
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "localhost,::1"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--prompt', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--model', default='')
    parser.add_argument('--quality', default='low')
    parser.add_argument('--size', default='1024x1024')
    parser.add_argument('--input-image', default='')
    args = parser.parse_args()
    home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    code = Path(os.environ.get("HERMES_AGENT_DIR") or home / "hermes-agent").expanduser()
    if not home.is_absolute() or not code.is_absolute():
        raise ValueError("Agent directories must be absolute")
    os.environ["HERMES_HOME"] = str(home)
    sys.path.insert(0, str(code))
    plugin = code / 'plugins/image_gen/openai-codex/__init__.py'
    try:
        _image_egress(os.environ["HERMES_HOME"])
        spec = importlib.util.spec_from_file_location('dedicated_codex_image', plugin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tier = args.quality if args.quality in {'low', 'medium', 'high'} else 'medium'
        model = args.model or 'gpt-image-2-' + tier
        if model == 'gpt-image-2':
            model += '-' + tier
        aspect = aspect_for(args.size)
        result = module.OpenAICodexImageGenProvider().generate(
            shaped_prompt(args.prompt, args.size), aspect_ratio=aspect, model=model,
            image_url=args.input_image or None)
        source = Path(result['image']) if result.get('success') else None
        if not source or not source.is_file():
            error = str(result.get('error', ''))
            print(json.dumps({'ok': False, 'error_code': result.get('error_code') or 'codex_image_failed',
                              'http_status': next((v for v in ['401','403','404','429','500','502','503','504'] if v in error), None),
                              'detail': 'provider_request_failed'}))
            return 2
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        print(json.dumps({'ok': True, 'provider': 'openai-codex', 'model': result.get('model'),
                          'reported_size': result.get('reported_size'), 'pixel_size': result.get('pixel_size'),
                          'reported_quality': result.get('reported_quality')}))
        return 0
    except Exception as exc:
        print(json.dumps({'ok': False, 'error_code': type(exc).__name__,
                          'detail': 'bridge_failed'}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
