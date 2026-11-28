"""Redis cache helpers for /predict.

The cache is an optimisation only: every helper here swallows Redis errors so
that a cache outage degrades to uncached predictions instead of a 500.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Optional

CACHE_PREFIX = "pred"
CACHE_TTL_SECONDS = 600


def model_fingerprint(path: Path) -> str:
    """Short SHA-256 of the model file, so a retrained model gets new keys."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def prediction_cache_key(features: Mapping[str, Any], fingerprint: str) -> str:
    """Deterministic key for one input under one model.

    Uses a SHA-256 of the canonical JSON of the input rather than ``hash()``,
    which Python randomises per process.
    """
    canonical = json.dumps(dict(features), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{CACHE_PREFIX}:{fingerprint}:{digest}"


def cache_get(client, key: str) -> Optional[dict]:
    """Return the cached prediction, or None on a miss or any Redis error."""
    try:
        raw = client.get(key)
    except Exception as e:  # redis.RedisError, connection refused, timeouts
        print(f"[WARN] Redis read failed, serving uncached: {e}")
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def cache_set(client, key: str, value: dict, ttl: int = CACHE_TTL_SECONDS) -> bool:
    """Store a prediction; returns False instead of raising if Redis fails."""
    try:
        client.setex(key, ttl, json.dumps(value))
        return True
    except Exception as e:
        print(f"[WARN] Redis write failed, prediction not cached: {e}")
        return False
