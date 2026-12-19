"""Add-on options (written by Home Assistant to /data/options.json)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "2026.12.24"

OPTIONS_FILE = Path(os.environ.get("OPTIONS_FILE", "/data/options.json"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
KAB_DIR = DATA_DIR / "kab"            # workspace of kleinanzeigen-bot
DRAFTS_DIR = DATA_DIR / "drafts"      # drafts of this bot (survive restarts)
APP_DIR = Path(__file__).resolve().parent
CATEGORIES_FILE = Path(os.environ.get("CATEGORIES_FILE", APP_DIR / "categories.yaml"))
KAB_BINARY = os.environ.get("KAB_BINARY", "/opt/kleinanzeigen-bot")


@dataclass
class Settings:
    telegram_bot_token: str = ""
    allowed_user_ids: list[int] = field(default_factory=list)
    anthropic_api_key: str = ""
    claude_model: str = "claude-sonnet-5-5"
    kleinanzeigen_username: str = ""
    kleinanzeigen_password: str = ""
    contact_name: str = ""
    contact_zipcode: str = ""
    contact_street: str = ""
    contact_phone: str = ""
    default_shipping: str = "AUTO"   # AUTO | PICKUP | SHIPPING
    default_price_type: str = "VB"   # VB | FEST
    background: str = "white"        # white | lightgrey | off
    price_research: bool = True
    log_level: str = "info"

    @property
    def can_publish(self) -> bool:
        return bool(self.kleinanzeigen_username and self.kleinanzeigen_password)


def load() -> Settings:
    raw: dict = {}
    if OPTIONS_FILE.exists():
        raw = json.loads(OPTIONS_FILE.read_text(encoding="utf-8"))
    s = Settings()
    for key in s.__dataclass_fields__:
        if key in raw and raw[key] is not None:
            setattr(s, key, raw[key])
    s.allowed_user_ids = [int(x) for x in (s.allowed_user_ids or [])]
    return s
