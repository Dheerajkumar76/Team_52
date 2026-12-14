"""Configuration read from environment variables (see .env.example)."""

import os

from dotenv import load_dotenv

load_dotenv()

# Bump when policy/policy.md changes, so every stored decision can be traced to its policy.
POLICY_VERSION = os.getenv("POLICY_VERSION", "2026.12-v1")
MODEL_VERSION = os.getenv("MODEL_VERSION", "dev")
GIT_SHA = os.getenv("GIT_SHA", "unknown")


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    return url
