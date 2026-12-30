"""Opt-in boundaries of the external native worker."""
from argparse import Namespace
from unittest.mock import patch

import pytest

from content_platform import cli, native_layout


def test_unconfigured_layout_never_routes_or_trusts_caller(monkeypatch):
    monkeypatch.setattr(native_layout, "_LAYOUT", {})
    monkeypatch.setenv("HERMES_WORKER_ID", "claimed")
    monkeypatch.setenv("CONTENT_PLATFORM_HOME", ".")
    assert native_layout.controller_overlay() is None
    assert native_layout.location("media").is_absolute()
    with pytest.raises(PermissionError, match="not_registered"):
        native_layout.worker_id()


def test_overlay_requires_trusted_absolute_path(monkeypatch, tmp_path):
    overlay = tmp_path / "legacy_cli_overlay.py"
    overlay.write_text("raise RuntimeError('must not be imported')")
    for path in (str(overlay), overlay.name, str(tmp_path / "unregistered.py")):
        monkeypatch.setattr(native_layout, "_LAYOUT", {"legacy_cli_overlay": path})
        with pytest.raises(PermissionError):
            cli.execute(Namespace(command="health"))


def test_explicit_overlay_retains_block_and_result_schema(tmp_path, monkeypatch):
    overlay = tmp_path / "legacy_cli_overlay.py"
    overlay.write_text('def route_parsed(args): return {"status": "private"}')
    monkeypatch.setattr(native_layout, "_LAYOUT", {"legacy_cli_overlay": str(overlay)})
    with patch.object(native_layout, "_check_file") as check:
        with pytest.raises(PermissionError, match="restricted"):
            cli.execute(Namespace(command="publish", platform="example"))
        assert cli.execute(Namespace(command="health")) == {"status": "private"}
        check.assert_called_with(overlay)
