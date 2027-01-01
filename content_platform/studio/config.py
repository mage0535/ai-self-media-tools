"""Configuration and hard safety boundaries for Studio v3."""

from __future__ import annotations

from ipaddress import IPv4Address
from socket import INADDR_LOOPBACK
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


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
    "manufacturing_ai": "普通人的 AI 生活实测与科普",
    "enterprise_admin_ai": "职场提效与日常办公（先脱敏再示范）",
    "opensource_automation": "零基础 AI 工具实操与避坑",
    "douyin_pet": "暖心萌宠观察与科学养宠",
}


def _env_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = str(env.get(key, "") or "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "no", "off"}


def load_env_key_values(path: Path | str | None) -> dict[str, str]:
    """Read KEY=VALUE secrets file strictly into an in-memory dict (never logs or exports to Git)."""
    if not path:
        return {}
    p = Path(path).expanduser()
    if not p.is_file():
        return {}
    out: dict[str, str] = {}
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        key = k.strip().removeprefix("export ").strip()
        val = v.strip().strip("'\"")
        if key:
            out[key] = val
    return out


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
    wechat_env_file: Path | None
    wechat_proxy: str
    legacy_config_path: Path | None
    cookie_health_cmd: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    wechat_mp_qr_file: Path | None = None
    shipinhao_qr_file: Path | None = None
    cookie_status_file: Path | None = None
    llm_enabled: bool = True
    llm_fallbacks_json: str = ""
    dailyhot_base_url: str = ""
    wechat_rss_urls: tuple[str, ...] = ()
    pexels_env_file: Path | None = None
    pixabay_env_file: Path | None = None
    dashscope_env_file: Path | None = None
    perf_snapshot_path: Path | None = None
    gpu_mode: str = "off"
    gpu_lease_dir: Path | None = None
    gpu_activity_file: Path | None = None
    gpu_control: Path | None = None
    gpu_avatar_url: str = ""
    studio_comfy_url: str = ""
    gpu_poster_model: str = "z_image"
    gpu_budget_seconds: int = 2700
    gpu_max_batch_seconds: int = 2700
    gpu_retry_rejected_start: bool = True
    gpu_admission_lock: Path | None = None
    gpu_billing_path: Path | None = None
    require_wan_motion: bool = False
    tts_engine: str = "auto"
    http_host: str = str(IPv4Address(INADDR_LOOPBACK))
    http_port: int = 18862
    extra_bind_host: str = ""
    auth_token_file: Path | None = None
    max_concurrent: int = 4
    draft_only: bool = True
    xiaohongshu_publish_mode: str = XIAOHONGSHU_PUBLISH_MODE
    extra_env: dict[str, str] = field(default_factory=dict)
    exclude_draft_jobs: tuple[str, ...] = ()
    wechat_mp_target_sha256: str = field(default="", repr=False)
    shipinhao_qr_sha256: str = field(default="", repr=False)
    shipinhao_qr_kind: str = field(default="solar", repr=False)
    shipinhao_qr_account: str = field(default="", repr=False)
    shipinhao_qr_version: str = field(default="", repr=False)
    shipinhao_qr_box: str = field(default="", repr=False)
    shipinhao_qr_confirmation: str = field(default="", repr=False)
    # A non-empty pilot id turns on the spending gate in budget.py.
    pilot_id: str = ""
    pilot_prices_file: Path | None = None
    pilot_item: str = ""
    # The confirmed plan this work belongs to. Empty means the workflow itself is the batch.
    confirmed_plan: str = ""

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
    def garden_dir(self) -> Path:
        return self.workspace_dir / "05-数字花园与模板库"

    @property
    def style_dir(self) -> Path:
        return self.workspace_dir / "00-人设与风格"

    @property
    def voice_samples_dir(self) -> Path:
        return self.style_dir / "范文库"

    @property
    def pet_sheets_dir(self) -> Path:
        return self.style_dir / "宠物IP设定"

    def ensure_workspace(self) -> None:
        """Create local Studio workspace directories without ever touching KMM notes."""
        for directory in (
            self.workspace_dir,
            self.style_dir,
            self.voice_samples_dir,
            self.pet_sheets_dir,
            self.topics_dir,
            self.drafts_dir,
            self.xhs_handoff_dir,
            self.video_dir,
            self.garden_dir,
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
    if (not cleaned or ":" in cleaned or any(p.casefold() in {"", ".", "..", "obsidian"} for p in cleaned.split("/"))):
        raise PolicyViolationError(f"invalid Studio OneDrive subpath: {subpath!r}")
    if "学习笔记" in cleaned or "Study Notes" in cleaned:
        raise PolicyViolationError("write rejected: remote subpath may not target read-only KMM notes")
    return cleaned


def delivery_remote(value: str) -> str:
    """An empty setting opts out. A bare rclone remote uses the Studio root."""
    if not value.strip():
        return ""
    remote, colon, path = value.strip().partition(":")
    if not colon or not remote or remote.startswith("-") or any(c in remote for c in "/\\{}@"):
        raise PolicyViolationError("invalid rclone remote")
    path = path.strip("/")
    if path.casefold() in ("", "obsidian/自媒体工坊"):
        path = "自媒体工坊"
    return remote + ":" + assert_safe_rclone_subpath(path)


def _opt_path(raw: str) -> Path | None:
    cleaned = raw.strip()
    return Path(cleaned).expanduser() if cleaned else None


def _gpu_budget(raw: str) -> int:
    value = str(raw).strip()
    if not value.isascii() or not value.isdigit() or len(value) > 5:
        return 0
    return min(14400, int(value))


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

    raw_legacy = str(src.get("STUDIO_LEGACY_CONFIG", "") or src.get("CONTENT_PLATFORM_CONFIG", "")).strip()
    raw_rclone_cfg = str(src.get("STUDIO_RCLONE_CONFIG", "") or src.get("RCLONE_CONFIG", "")).strip()
    raw_rss = str(src.get("STUDIO_WECHAT_RSS_URLS", "")).strip()
    rss_urls = tuple(u.strip() for u in raw_rss.split(",") if u.strip())
    raw_jobs = src.get("STUDIO_EXCLUDE_DRAFT_JOBS", "")
    excluded = tuple(item.strip() for item in raw_jobs.split(",")) if raw_jobs else ()
    if (len(excluded) != len(set(excluded)) or any(not re.fullmatch(r"[0-9a-f]{12}", job) for job in excluded)):
        raise ValueError("invalid_draft_exclusions")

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
        pii_blocklist_file=_opt_path(str(src.get("STUDIO_PII_BLOCKLIST_FILE", ""))),
        pet_profiles_file=_opt_path(str(src.get("STUDIO_PET_PROFILES_FILE", ""))),
        rclone_remote=delivery_remote(str(src.get("STUDIO_RCLONE_REMOTE", ""))),
        rclone_config=_opt_path(raw_rclone_cfg),
        wechat_relay_url=str(src.get("STUDIO_WECHAT_RELAY_URL", "")).strip().rstrip("/"),
        wechat_mp_qr_file=_opt_path(str(src.get("STUDIO_WECHAT_MP_QR_FILE", ""))),
        shipinhao_qr_file=_opt_path(str(src.get("STUDIO_SHIPINHAO_QR_FILE", ""))),
        wechat_env_file=_opt_path(str(src.get("STUDIO_WECHAT_ENV_FILE", ""))),
        wechat_proxy=str(src.get("STUDIO_WECHAT_PROXY", "")).strip(),
        legacy_config_path=_opt_path(raw_legacy),
        cookie_health_cmd=str(src.get("STUDIO_COOKIE_HEALTH_CMD", "")).strip(),
        cookie_status_file=_opt_path(str(src.get("STUDIO_COOKIE_STATUS_FILE", ""))),
        llm_base_url=str(src.get("STUDIO_LLM_BASE_URL", "")).strip().rstrip("/"),
        llm_api_key=str(src.get("STUDIO_LLM_API_KEY", "")).strip(),
        llm_model=str(src.get("STUDIO_LLM_MODEL", "")).strip(),
        llm_enabled=_env_bool(src, "STUDIO_LLM_ENABLED", True),
        llm_fallbacks_json=str(src.get("STUDIO_LLM_FALLBACKS", "")).strip(),
        dailyhot_base_url=str(src.get("STUDIO_DAILYHOT_BASE_URL", "")).strip().rstrip("/"),
        wechat_rss_urls=rss_urls,
        pexels_env_file=_opt_path(str(src.get("STUDIO_PEXELS_ENV_FILE", ""))),
        pixabay_env_file=_opt_path(str(src.get("STUDIO_PIXABAY_ENV_FILE", ""))),
        dashscope_env_file=_opt_path(str(src.get("STUDIO_DASHSCOPE_ENV_FILE", ""))),
        perf_snapshot_path=_opt_path(str(src.get("STUDIO_PERF_SNAPSHOT_PATH", ""))),
        gpu_mode="auto" if src.get("STUDIO_GPU_MODE") == "auto" else "off",
        gpu_lease_dir=_opt_path(src.get("STUDIO_GPU_LEASE_DIR") or src.get("DIGITAL_24G_LEASES_DIR", "")),
        gpu_activity_file=_opt_path(src.get("STUDIO_GPU_ACTIVITY_FILE") or src.get("DIGITAL_24G_ACTIVITY_FILE", "")),
        gpu_control=_opt_path(src.get("STUDIO_GPU_CONTROL", "")),
        gpu_avatar_url=str(src.get("STUDIO_GPU_AVATAR_URL", "")).strip().rstrip("/"),
        studio_comfy_url=str(src.get("STUDIO_COMFY_URL", "")).strip().rstrip("/"),
        gpu_poster_model="qwen_image" if src.get("STUDIO_GPU_POSTER") == "qwen_image" else "z_image",
        gpu_budget_seconds=_gpu_budget(src.get("STUDIO_GPU_BUDGET_SECONDS", "2700")),
        gpu_max_batch_seconds=min(2700, _gpu_budget(src.get("STUDIO_GPU_MAX_BATCH_SECONDS", "2700"))),
        gpu_admission_lock=_opt_path(src.get("STUDIO_GPU_ADMISSION_LOCK", "")),
        gpu_billing_path=_opt_path(src.get("STUDIO_GPU_BILLING_PATH", "")),
        require_wan_motion=_env_bool(src, "STUDIO_REQUIRE_WAN_MOTION", False),
        exclude_draft_jobs=excluded,
        wechat_mp_target_sha256=str(src.get("STUDIO_WECHAT_MP_TARGET_SHA256", "")).strip(),
        shipinhao_qr_sha256=str(src.get("STUDIO_SHIPINHAO_QR_SHA256", "")).strip(),
        shipinhao_qr_kind=str(src.get("STUDIO_SHIPINHAO_QR_KIND", "solar")).strip(),
        shipinhao_qr_account=str(src.get("STUDIO_SHIPINHAO_QR_ACCOUNT", "")).strip(),
        shipinhao_qr_version=str(src.get("STUDIO_SHIPINHAO_QR_VERSION", "")).strip(),
        shipinhao_qr_box=str(src.get("STUDIO_SHIPINHAO_QR_BOX", "")).strip(),
        shipinhao_qr_confirmation=str(src.get("STUDIO_SHIPINHAO_QR_CONFIRMATION", "")).strip(),
        tts_engine=str(src.get("STUDIO_TTS_ENGINE", "auto")).strip().casefold() or "auto",
        http_host=str(src.get("STUDIO_HTTP_HOST", str(IPv4Address(INADDR_LOOPBACK)))).strip() or str(IPv4Address(INADDR_LOOPBACK)),
        http_port=port,
        extra_bind_host=str(src.get("STUDIO_EXTRA_BIND_HOST", "") or "").strip(),
        auth_token_file=_opt_path(str(src.get("STUDIO_AUTH_TOKEN_FILE", ""))),
        max_concurrent=max_conc,
        pilot_id=str(src.get("STUDIO_PILOT_ID", "")).strip(),
        pilot_prices_file=_opt_path(str(src.get("STUDIO_PILOT_PRICES_FILE", ""))),
        draft_only=_env_bool(src, "STUDIO_DRAFT_ONLY", True),
        xiaohongshu_publish_mode=XIAOHONGSHU_PUBLISH_MODE,
    )
