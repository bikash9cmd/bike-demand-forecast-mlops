import json
import os
import subprocess
import sys
from pathlib import Path

from cache import (
    CACHE_TTL_SECONDS,
    cache_get,
    cache_set,
    model_fingerprint,
    prediction_cache_key,
)

API_DIR = Path(__file__).resolve().parents[1] / "api"

FEATURES = {
    "age": 34,
    "work_hours_per_week": 48.5,
    "years_experience": 9.0,
    "job_satisfaction": 4,
    "sleep_hours": 6.0,
    "physical_activity_days": 2,
    "social_interactions_per_week": 5,
    "has_mental_health_support": False,
    "remote_work": True,
}


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.ttls = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.store[key] = value
        self.ttls[key] = ttl


class DownRedis:
    def get(self, key):
        raise ConnectionError("Error 111 connecting to redis:6379. Connection refused.")

    def setex(self, key, ttl, value):
        raise ConnectionError("Error 111 connecting to redis:6379. Connection refused.")


def test_key_ignores_field_order():
    reordered = dict(reversed(list(FEATURES.items())))
    assert prediction_cache_key(FEATURES, "m1") == prediction_cache_key(reordered, "m1")


def test_key_changes_with_input():
    other = {**FEATURES, "sleep_hours": 7.0}
    assert prediction_cache_key(FEATURES, "m1") != prediction_cache_key(other, "m1")


def test_key_changes_with_model():
    assert prediction_cache_key(FEATURES, "m1") != prediction_cache_key(FEATURES, "m2")


def test_key_is_stable_across_processes():
    # hash() of a str differs between interpreters; the cache key must not.
    code = (
        "import json, sys; from cache import prediction_cache_key; "
        "print(prediction_cache_key(json.loads(sys.argv[1]), 'm1'))"
    )
    keys = set()
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run(
            [sys.executable, "-c", code, json.dumps(FEATURES)],
            cwd=API_DIR, env=env, capture_output=True, text=True, check=True,
        )
        keys.add(out.stdout.strip())
    assert keys == {prediction_cache_key(FEATURES, "m1")}


def test_model_fingerprint_tracks_file_contents(tmp_path):
    path = tmp_path / "depression_model.pkl"
    path.write_bytes(b"model v1")
    first = model_fingerprint(path)
    assert first == model_fingerprint(path)
    path.write_bytes(b"model v2")
    assert model_fingerprint(path) != first


def test_round_trip_uses_ttl():
    client = FakeRedis()
    value = {"prediction": "Not Depressed", "probability": 0.12, "risk_level": "LOW"}
    assert cache_set(client, "k", value) is True
    assert client.ttls["k"] == CACHE_TTL_SECONDS
    assert cache_get(client, "k") == value


def test_miss_returns_none():
    assert cache_get(FakeRedis(), "missing") is None


def test_corrupt_entry_is_treated_as_miss():
    client = FakeRedis()
    client.store["k"] = "{not json"
    assert cache_get(client, "k") is None


def test_redis_outage_does_not_raise(capsys):
    client = DownRedis()
    assert cache_get(client, "k") is None
    assert cache_set(client, "k", {"prediction": "Depressed"}) is False
    assert "Redis read failed" in capsys.readouterr().out


def test_main_no_longer_uses_process_random_hash():
    source = (API_DIR / "main.py").read_text(encoding="utf-8")
    assert "hash(str(" not in source
    assert "prediction_cache_key(" in source
    assert "redis_client.setex" not in source
