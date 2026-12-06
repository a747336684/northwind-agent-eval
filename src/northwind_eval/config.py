"""Configuration, model pacing, and controlled intervention version registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROMPTS_DIR = PROJECT_ROOT / "prompts"
RUBRICS_DIR = PROJECT_ROOT / "rubrics"
DATA_DIR = PROJECT_ROOT / "data"
RESULTS_DIR = PROJECT_ROOT / "results"
EXPORTS_DIR = PROJECT_ROOT / "dataframe_exports"
PHOENIX_DATA_DIR = PROJECT_ROOT / "phoenix_data"


class AppSettings(BaseSettings):
    """Runtime settings loaded from .env without ever hardcoding or printing secrets."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_api_key_2: str = Field(default="", alias="GEMINI_API_KEY_2")
    gemini_api_key_3: str = Field(default="", alias="GEMINI_API_KEY_3")
    gemini_api_key_4: str = Field(default="", alias="GEMINI_API_KEY_4")
    gemini_api_key_5: str = Field(default="", alias="GEMINI_API_KEY_5")
    gemini_api_key_6: str = Field(default="", alias="GEMINI_API_KEY_6")
    gemini_primary_model: str = Field(default="gemini-3.1-flash-lite", alias="GEMINI_PRIMARY_MODEL")
    gemini_strong_model: str = Field(default="gemini-4-hydrogen", alias="GEMINI_STRONG_MODEL")
    gemini_strong_agent: str = Field(default="antigravity-preview-latest", alias="GEMINI_STRONG_AGENT")
    use_antigravity_for_strong: bool = Field(default=True, alias="USE_ANTIGRAVITY_FOR_STRONG")
    gemini_decision_model: str = Field(default="gemini-decision-1", alias="GEMINI_DECISION_MODEL")
    gemini_min_call_interval_sec: float = Field(default=4.5, alias="GEMINI_MIN_CALL_INTERVAL_SEC")

    phoenix_host: str = Field(default="127.0.0.1", alias="PHOENIX_HOST")
    phoenix_port: int = Field(default=6006, alias="PHOENIX_PORT")
    phoenix_project_name: str = Field(default="northwind-v1-baseline", alias="PHOENIX_PROJECT_NAME")

    def available_api_keys(self) -> list[tuple[int, str]]:
        """Return configured (slot, key) pairs ignoring empty or placeholder values."""
        slots = [
            (1, self.gemini_api_key),
            (2, self.gemini_api_key_2),
            (3, self.gemini_api_key_3),
            (4, self.gemini_api_key_4),
            (5, self.gemini_api_key_5),
            (6, self.gemini_api_key_6),
        ]
        valid: list[tuple[int, str]] = []
        for slot, raw in slots:
            key = (raw or "").strip()
            if key and "your_google_ai_studio_key" not in key:
                valid.append((slot, key))
        return valid

    def get_api_key(self, slot: int = 1) -> str:
        mapping = dict(self.available_api_keys())
        if slot not in mapping:
            raise ValueError(f"GEMINI_API_KEY slot {slot} is not configured in .env.")
        return mapping[slot]

    @property
    def phoenix_endpoint(self) -> str:
        return f"http://{self.phoenix_host}:{self.phoenix_port}"


def recommended_call_interval(model_name: str, default_interval: float = 4.5) -> float:
    """Enforce safe RPM pacing per key slot (5 RPM strong vs 15 RPM lite vs fast decision)."""
    low = (model_name or "").lower()
    if "decision" in low:
        return max(min(float(default_interval), 2.5), 2.5)
    strong_5_rpm_markers = ("4-hydrogen", "antigravity", "4-neon", "4-argon", "4-carbon", "3.8-flash", "3.6-flash", "pro")
    if any(m in low for m in strong_5_rpm_markers):
        return max(float(default_interval), 12.0)
    return max(float(default_interval), 4.5)


@dataclass(frozen=True)
class VersionSpec:
    """Single-variable agent configuration for Stage 1-4 baseline and Stage 5 ablations."""

    version: str
    description: str
    prompt_file: str
    care_patched: bool
    upgraded_tools: bool
    intervention_layer: str


VERSION_REGISTRY: dict[str, VersionSpec] = {
    "v1": VersionSpec(
        version="v1",
        description="Frozen Baseline: original 12 tools, sparse care catalog (1/50), prompts/v1.md",
        prompt_file="v1.md",
        care_patched=False,
        upgraded_tools=False,
        intervention_layer="baseline",
    ),
    "v2-data": VersionSpec(
        version="v2-data",
        description="Data Fix Only: complete care instructions for all 50 SKUs; v1 prompt & 12 tools unchanged",
        prompt_file="v1.md",
        care_patched=True,
        upgraded_tools=False,
        intervention_layer="data",
    ),
    "v3a-prompt-broad": VersionSpec(
        version="v3a-prompt-broad",
        description="Prompt Fix (Broad): sparse care reverted, 12 tools unchanged, broad grounding rule appended",
        prompt_file="v3a_broad.md",
        care_patched=False,
        upgraded_tools=False,
        intervention_layer="prompt_broad",
    ),
    "v3b-prompt-narrow": VersionSpec(
        version="v3b-prompt-narrow",
        description="Prompt Fix (Narrow + One-Lookup): sparse care reverted, 12 tools unchanged, narrow grounding + single-lookup rule",
        prompt_file="v3b_narrow.md",
        care_patched=False,
        upgraded_tools=False,
        intervention_layer="prompt_narrow",
    ),
    "v4-tool-arch": VersionSpec(
        version="v4-tool-arch",
        description="Tool/Architecture Fix: v3b prompt + structured SQL search_catalog filters + refund guardrail (sparse care)",
        prompt_file="v4_tool_arch.md",
        care_patched=False,
        upgraded_tools=True,
        intervention_layer="tool_arch",
    ),
    "v4-full": VersionSpec(
        version="v4-full",
        description="Ship Candidate: v4-tool-arch + complete care catalog (data + prompt + tool layers combined)",
        prompt_file="v4_tool_arch.md",
        care_patched=True,
        upgraded_tools=True,
        intervention_layer="combined",
    ),
    "v5": VersionSpec(
        version="v5",
        description="Low-tier V5 Refinement: v4-full tools/data/model/decoding unchanged + consolidated prompts/v5.md",
        prompt_file="v5.md",
        care_patched=True,
        upgraded_tools=True,
        intervention_layer="prompt_refinement_v5",
    ),
    "v5.1": VersionSpec(
        version="v5.1",
        description="Low-tier V5.1 Refinement: v4-full tools/data/model/decoding unchanged + generalized prompts/v5.1.md",
        prompt_file="v5.1.md",
        care_patched=True,
        upgraded_tools=True,
        intervention_layer="prompt_refinement_v5_1",
    ),
}


def get_version_spec(version: str) -> VersionSpec:
    if version not in VERSION_REGISTRY:
        raise ValueError(f"Unknown version '{version}'. Valid: {list(VERSION_REGISTRY)}")
    return VERSION_REGISTRY[version]


def load_prompt_text(version: str) -> str:
    spec = get_version_spec(version)
    return (PROMPTS_DIR / spec.prompt_file).read_text(encoding="utf-8").strip()
