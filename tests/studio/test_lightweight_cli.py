"""The installed demo and help must stay independent of video-only packages."""
from pathlib import Path
import subprocess
import sys
from unittest import TestCase


class LightweightCLI(TestCase):
    def test_cli_starts_without_video_dependencies(self):
        script = """
import sys
for name in ('cv2', 'numpy', 'onnxruntime', 'rapidocr', 'edge_tts', 'playwright'):
    sys.modules[name] = None
from content_platform.studio.cli import build_studio_parser
args = build_studio_parser().parse_args(['demo', '--no-video'])
assert args.studio_command == 'demo' and args.no_video
"""
        subprocess.run([sys.executable, "-B", "-c", script], check=True,
                   cwd=Path(__file__).resolve().parents[2], timeout=30)
