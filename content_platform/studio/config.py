"""Configuration and hard safety boundaries for Studio v2."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


class PolicyViolationError(PermissionError):
    """Raised when an operation violates hard editorial, sync, or compliance boundaries."""


XIAOHONGSHU_PUBLISH_MODE = "manual-handoff"
SUPPORTED_PILLARS = (
    "manufacturing_ai",
    "enterprise_admin_ai",
    "opensource_automation",
    "douyin_pet",
)
PILLAR_LABELS = {
    "manufacturing_ai": "制造业与企业级 AI 落地工程实践",
    "enterprise_admin_ai": "AI 辅助企业行政办公（含脱敏模板）",
    "opensource_automation": "开源效率工具与自动化实操避坑",
    "douyin_pet": "萌宠科普知识短视频",
}


def _env_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = str(env.get(key, "") or "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class StudioConfig:
    """Portable configuration for Studio v2 CLI, HTTP service, and MCP tools."""

    workspace_dir: Path
    kmm_notes_dir: Path | None
    voice_guide_path: Path | None
    db_path: Path
    pii_blocklist_file: Path | None
    pet_profiles_file: Path | None
    rclone_remote: str
    rclone_config: Path | None
    wechat_relay_url: str
    legacy_config_path: Path | None
    cookie_health_cmd: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    http_host: str = "127.0.0.1"
    http_port: int = 18862
    auth_token_file: Path | None = None
    max_concurrent: int = 4
    draft_only: bool = True
    xiaohongshu_publish_mode: str = XIAOHONGSHU_PUBLISH_MODE
    extra_env: dict[str, str] = field(default_factory=dict)

    @property
    def topics_dir(self) -> Path:
        return self.workspace_dir / "01-候选选题"

    @property
    def drafts_dir(self) -> Path:
        return self.workspace_dir / "02-草稿与复盘"

    @property
    def xhs_handoff_dir(self) -> Path:
        return self.workspace_dir / "03-小红书手工包"

    @property
    def video_dir(self) -> Path:
        return self.workspace_dir / "04-视频工坊"

    @property
    def style_dir(self) -> Path:
        return self.workspace_dir / "00-人设与风格"

    def ensure_workspace(self) -> None:
        """Create local Studio workspace directories without ever touching KMM notes."""
        for directory in (
            self.workspace_dir,
            self.style_dir,
            self.topics_dir,
            self.drafts_dir,
            self.xhs_handoff_dir,
            self.video_dir,
            self.db_path.parent,
        ):
            assert_not_in_kmm_dir(directory, self)
            directory.mkdir(parents=True, exist_ok=True)


def assert_not_in_kmm_dir(target: Path | str, config: StudioConfig) -> Path:
    """Guarantee Studio never writes into the read-only KMM study notes directory."""
    resolved = Path(target).expanduser().resolve()
    if config.kmm_notes_dir is not None:
        kmm_resolved = config.kmm_notes_dir.expanduser().resolve()
        if resolved == kmm_resolved or resolved.is_relative_to(kmm_resolved):
            raise PolicyViolationError(
                f"write rejected: {resolved} targets read-only KMM knowledge directory {kmm_resolved}"
            )
    return resolved


def assert_safe_rclone_subpath(subpath: str) -> str:
    """Validate that rclone sync stays within safe relative Studio subdirectories."""
    cleaned = subpath.strip().strip("/").replace("\\", "/")
    if not cleaned or cleaned.startswith(".") or "/../" in f"/{cleaned}/":
        raise PolicyViolationError(f"invalid Studio OneDrive subpath: {subpath!r}")
    if "学习笔记" in cleaned or "Study Notes" in cleaned:
        raise PolicyViolationError("write rejected: remote subpath may not target read-only KMM notes")
    return cleaned


def load_studio_config(
    *,
    workspace_dir: str | Path | None = None,
    kmm_notes_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> StudioConfig:
    """Build StudioConfig from explicit overrides and environment variables."""
    src = env if env is not None else os.environ
    default_ws = Path(src.get("STUDIO_WORKSPACE") or (Path.home() / ".local" / "share" / "ai-self-media-studio"))
    ws = Path(workspace_dir).expanduser() if workspace_dir else default_ws.expanduser()

    raw_kmm = str(kmm_notes_dir if kmm_notes_dir is not None else src.get("STUDIO_KMM_NOTES_DIR", "")).strip()
    kmm = Path(raw_kmm).expanduser() if raw_kmm else None

    raw_voice = str(src.get("STUDIO_VOICE_GUIDE", "")).strip()
    voice_path = Path(raw_voice).expanduser() if raw_voice else (ws / "00-人设与风格" / "Voice-Style-Guide.md")

    raw_db = str(db_path if db_path is not None else src.get("STUDIO_DB_PATH", "")).strip()
    resolved_db = Path(raw_db).expanduser() if raw_db else (ws / "studio_ledger.db")

    raw_blocklist = str(src.get("STUDIO_PII_BLOCKLIST_FILE", "")).strip()
    blocklist_path = Path(raw_blocklist).expanduser() if raw_blocklist else None

    raw_pet = str(src.get("STUDIO_PET_PROFILES_FILE", "")).strip()
    pet_path = Path(raw_pet).expanduser() if raw_pet else None

    raw_rclone_cfg = str(src.get("STUDIO_RCLONE_CONFIG", "") or src.get("RCLONE_CONFIG", "")).strip()
    rclone_cfg = Path(raw_rclone_cfg).expanduser() if raw_rclone_cfg else None

    raw_legacy = str(src.get("STUDIO_LEGACY_CONFIG", "") or src.get("CONTENT_PLATFORM_CONFIG", "")).strip()
    legacy_cfg = Path(raw_legacy).expanduser() if raw_legacy else None

    raw_token_file = str(src.get("STUDIO_AUTH_TOKEN_FILE", "")).strip()
    token_file = Path(raw_token_file).expanduser() if raw_token_file else None

    try:
        port = int(str(src.get("STUDIO_HTTP_PORT", "18862") or "18862"))
    except ValueError:
        port = 18862

    try:
        max_conc = max(1, min(16, int(str(src.get("STUDIO_MAX_CONCURRENT", "4") or "4"))))
    except ValueError:
        max_conc = 4

    return StudioConfig(
        workspace_dir=ws,
        kmm_notes_dir=kmm,
        voice_guide_path=voice_path,
        db_path=resolved_db,
        pii_blocklist_file=blocklist_path,
        pet_profiles_file=pet_path,
        rclone_remote=str(src.get("STUDIO_RCLONE_REMOTE", "")).strip().rstrip("/"),
        rclone_config=rclone_cfg,
        wechat_relay_url=str(src.get("STUDIO_WECHAT_RELAY_URL", "")).strip().rstrip("/"),
        legacy_config_path=legacy_cfg,
        cookie_health_cmd=str(src.get("STUDIO_COOKIE_HEALTH_CMD", "")).strip(),
        llm_base_url=str(src.get("STUDIO_LLM_BASE_URL", "")).strip().rstrip("/"),
        llm_api_key=str(src.get("STUDIO_LLM_API_KEY", "")).strip(),
        llm_model=str(src.get("STUDIO_LLM_MODEL", "")).strip(),
        http_host=str(src.get("STUDIO_HTTP_HOST", "127.0.0.1")).strip() or "127.0.0.1",
        http_port=port,
        auth_token_file=token_file,
        max_concurrent=max_conc,
        draft_only=_env_bool(src, "STUDIO_DRAFT_ONLY", True),
        xiaohongshu_publish_mode=XIAOHONGSHU_PUBLISH_MODE,
    )
