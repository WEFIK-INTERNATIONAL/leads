"""Load config.yaml (+ .env secrets). Secrets are read from the environment only, never from YAML."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SECRET_NAMES = [
    "HF_TOKEN", "BRAVE_SEARCH_API_KEY", "GOOGLE_PLACES_API_KEY",
    "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY",
]

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class Config:
    raw: dict[str, Any]
    path: Path | None = None
    secrets: dict[str, str] = field(default_factory=dict)

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def secret(self, name: str) -> str:
        return self.secrets.get(name, "")

    @property
    def data_dir(self) -> Path:
        p = Path(self.get("data_dir", "data"))
        return p if p.is_absolute() else ROOT / p

    @property
    def dry_run(self) -> bool:
        return bool(self.get("dry_run", False))

    @property
    def user_agent(self) -> str:
        ua = self.get("user_agent", "WEFIKLeadBot/2.0")
        contact = self.get("bot_contact_url", "")
        return ua.replace("{contact}", contact or "no-contact-set")

    def city_names(self) -> list[str]:
        return list((self.get("cities") or {}).keys())


def load_config(path: str | Path | None = None, env_file: str | Path | None = None) -> Config:
    p = Path(path) if path else ROOT / "config.yaml"
    if not p.exists():
        p = ROOT / "config.yaml.example"
    raw = yaml.safe_load(p.read_text()) or {}
    _load_dotenv(Path(env_file) if env_file else ROOT / ".env")
    secrets = {n: os.environ.get(n, "") for n in SECRET_NAMES}
    return Config(raw=raw, path=p, secrets=secrets)


def config_from_dict(d: dict[str, Any]) -> Config:
    """For tests."""
    return Config(raw=d, path=None, secrets={})
