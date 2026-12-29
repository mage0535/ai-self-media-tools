"""Agent-neutral Studio v5.2.0 orchestration layer for ai-self-media-tools."""

from .config import PolicyViolationError, StudioConfig, load_studio_config
from .diagrams import render_excalidraw_diagram
from .garden import export_garden_article
from .gates import (
    AIComplianceGate,
    AntiSlopGate,
    EnterprisePIIGate,
    GateReport,
    PetSafetyGate,
    PlatformComplianceGate,
    run_all_gates,
)
from .jianying import export_jianying_draft
from .ledger import StudioLedger, build_health_digest, sync_external_metrics
from .llm import StudioLLMClient
from .podcast import build_podcast_overview

__version__ = "5.2.0"

__all__ = [
    "AIComplianceGate",
    "AntiSlopGate",
    "EnterprisePIIGate",
    "GateReport",
    "PetSafetyGate",
    "PlatformComplianceGate",
    "PolicyViolationError",
    "StudioConfig",
    "StudioLLMClient",
    "StudioLedger",
    "__version__",
    "build_health_digest",
    "build_podcast_overview",
    "export_garden_article",
    "export_jianying_draft",
    "load_studio_config",
    "render_excalidraw_diagram",
    "run_all_gates",
    "sync_external_metrics",
]
