"""An operator mounts a release directory containing signed, platform-specific archives."""
import os
from pathlib import Path
from gateway.remote import VERSION


def available(health):
    if not (health.ota and health.integrated and health.version and health.system in ("Windows","Linux","Darwin")):
        return None
    if tuple(map(int,health.version.split(".")))>=tuple(map(int,VERSION.split("."))):
        return None
    path=release(health.system)
    if path.is_file() and path.with_suffix(".sig").is_file():
        return VERSION


def release(system):
    return Path(os.environ.get("AGENT_RELEASE_DIR","/app/releases"))/f"{system}-{VERSION}.zip"
