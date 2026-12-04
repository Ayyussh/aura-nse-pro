"""AURA-NSE Pro Core Configuration Module.

Loads environment variables, YAML strategy/cost/tax configurations,
computes configuration hashes for immutable auditing, and provides
encryption helpers for API key vault.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"

# Ensure environment variables are populated from .env across all processes
load_dotenv(PROJECT_ROOT / ".env", override=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_ENV: str = "development"
    APP_SECRET_KEY: str = "aura_default_secret_key_change_me_in_prod"
    FERNET_ENCRYPTION_KEY: str = ""
    DATABASE_URL: str = f"sqlite:///{PROJECT_ROOT / 'backend' / 'aura_nse.db'}"
    TIMEZONE: str = "Asia/Kolkata"
    PORT: int = 8000
    HOST: str = "127.0.0.1"

    ADMIN_USERNAME: str = "investor"
    ADMIN_PASSWORD: str = "aura_nse_secure_pass_2026"

    # LLM keys and tiered model routing
    GEMINI_API_KEY_1: str | None = None
    GEMINI_API_KEY_2: str | None = None
    GEMINI_API_KEY_3: str | None = None

    GROQ_API_KEY: str | None = None
    OPENROUTER_API_KEY: str | None = None
    OPENAI_API_KEY: str | None = None
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    # Model Tiers (Quick-Think for screening/analysts vs Deep-Think for arbitration/managers)
    QUICK_THINK_MODEL: str = "gemini-2.5-flash"
    DEEP_THINK_MODEL: str = "gemini-2.5-pro"

    # Alerts
    TELEGRAM_BOT_TOKEN: str | None = None
    TELEGRAM_CHAT_ID: str | None = None

    # Upstox API
    UPSTOX_ANALYTICS_TOKEN: str | None = None
    UPSTOX_ACCESS_TOKEN: str | None = None

    # Capital & Execution defaults
    INITIAL_CAPITAL: float = 100000.0
    MAX_RISK_PER_TRADE_PCT: float = 1.5
    TRADING_MODE: str = "ALERT_ONLY"  # ALERT_ONLY, PAPER, or LIVE
    DAILY_MAX_LOSS_PCT: float = 2.0
    WEEKLY_MAX_LOSS_PCT: float = 5.0


settings = Settings()

# Fernet cipher initialization
if not settings.FERNET_ENCRYPTION_KEY:
    # Generate fallback key for development if not provided
    generated = Fernet.generate_key().decode()
    fernet_cipher = Fernet(generated.encode())
else:
    fernet_cipher = Fernet(settings.FERNET_ENCRYPTION_KEY.encode())


def encrypt_secret(plain_text: str) -> str:
    """Encrypt a secret string using Fernet."""
    if not plain_text:
        return ""
    return fernet_cipher.encrypt(plain_text.encode()).decode()


def decrypt_secret(cipher_text: str) -> str:
    """Decrypt a secret string using Fernet."""
    if not cipher_text:
        return ""
    try:
        return fernet_cipher.decrypt(cipher_text.encode()).decode()
    except Exception:
        return ""


def mask_secret(secret: str | None) -> str:
    """Mask a secret key for UI display (e.g., sk-...4a9f)."""
    if not secret or len(secret) < 8:
        return "********" if secret else ""
    return f"{secret[:4]}...{secret[-4:]}"


def load_yaml_config(file_name: str) -> dict[str, Any]:
    """Load a YAML configuration file from config/ directory."""
    file_path = CONFIG_DIR / file_name
    if not file_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {file_path}")
    with open(file_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def get_strategy_config() -> dict[str, Any]:
    return load_yaml_config("strategy.yaml")


def get_charges_config() -> dict[str, Any]:
    return load_yaml_config("charges.yaml")


def get_tax_config() -> dict[str, Any]:
    return load_yaml_config("tax.yaml")


def get_groups_config() -> dict[str, Any]:
    file_path = CONFIG_DIR / "groups.yaml"
    if not file_path.exists():
        return {}
    with open(file_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def compute_config_hash() -> str:
    """Compute deterministic SHA-256 hash of all configuration files."""
    combined = {
        "strategy": get_strategy_config(),
        "charges": get_charges_config(),
        "tax": get_tax_config(),
        "groups": get_groups_config(),
    }
    encoded = json.dumps(combined, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]
