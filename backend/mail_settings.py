"""Encrypted installation-level mail server settings."""

import os
from sqlalchemy.orm import Session
from . import config
from .models import AppSetting, SessionLocal
from .security import decrypt, encrypt

SETTING_KEY = "stalwart_management"


def load(db: Session | None = None):
    """Return (JMAP URL, API token, source); credentials are never returned by APIs."""
    env_url = os.getenv("STALWART_API_URL", "").strip()
    env_token = os.getenv("STALWART_API_TOKEN", "").strip()
    if not env_token:
        try:
            env_token = config.secret_value("STALWART_API_TOKEN")
        except OSError:
            env_token = ""
    if env_url and env_token:
        return env_url, env_token, "environment"

    if db is not None:
        row = db.get(AppSetting, SETTING_KEY)
        if row:
            values = decrypt(row.value)
            return values.get("url", ""), values.get("token", ""), "dashboard"
        return env_url, env_token, "none"

    with SessionLocal() as session:
        row = session.get(AppSetting, SETTING_KEY)
        if row:
            values = decrypt(row.value)
            return values.get("url", ""), values.get("token", ""), "dashboard"
    return env_url, env_token, "none"


def save(db: Session, url: str, token: str):
    row = db.get(AppSetting, SETTING_KEY)
    encrypted = encrypt({"url": url, "token": token})
    if row:
        row.value = encrypted
    else:
        db.add(AppSetting(key=SETTING_KEY, value=encrypted))
