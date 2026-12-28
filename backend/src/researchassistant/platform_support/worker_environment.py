"""Preserve the runtime environment without provider API keys for local workers."""

import os


def worker_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.upper().endswith("_API_KEY")}
