"""Agent-neutral Studio v2 orchestration layer for ai-self-media-tools."""

from .config import PolicyViolationError, StudioConfig, load_studio_config
from .gates import (
    AIComplianceGate,
    AntiSlopGate,
    EnterprisePIIGate,
    GateReport,
    PetSafetyGate,
    run_all_gates,
)
from .ledger import StudioLedger, build_health_digest

__version__ = "2.0.0"

__all__ = [
    "AIComplianceGate",
    "AntiSlopGate",
    "EnterprisePIIGate",
    "GateReport",
    "PetSafetyGate",
    "PolicyViolationError",
    "StudioConfig",
    "StudioLedger",
    "__version__",
    "build_health_digest",
    "load_studio_config",
    "run_all_gates",
]
