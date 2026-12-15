"""Forecast files that carry their own series IDs, days and provenance.

A file loaded with the wrong IDs or days is refused, so stale or reordered arrays cannot be
scored silently. Files without metadata (the older format) are refused here.
"""

import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np

FORMAT_VERSION = 1
RAW_FILES = ("sales_train_validation.csv", "calendar.csv", "sell_prices.csv")
META_KEY, IDS_KEY, DAYS_KEY = "__meta__", "__ids__", "__days__"
RESERVED = {META_KEY, IDS_KEY, DAYS_KEY}


def save_forecast_set(path, forecasts, ids, days, info, provenance) -> None:
    """Save forecasts (series x days) with IDs, days, run info and provenance."""
    ids = np.asarray(ids).astype(str)
    days = np.asarray(days).astype(str)
    if RESERVED & forecasts.keys():
        raise ValueError("Forecast names clash with reserved keys")
    expected = (len(ids), len(days))
    for name, values in forecasts.items():
        if np.shape(values) != expected:
            raise ValueError(f"Forecast {name} has shape {np.shape(values)}, expected {expected}")
    meta = {"format": FORMAT_VERSION} | dict(info) | dict(provenance)
    extra = {META_KEY: np.array(json.dumps(meta, sort_keys=True)), IDS_KEY: ids, DAYS_KEY: days}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **forecasts, **extra)


def load_forecast_set(path, ids, days) -> tuple[dict[str, np.ndarray], dict]:
    """Load forecasts and metadata. Raises if the IDs, days or shapes do not match."""
    ids = np.asarray(ids).astype(str).tolist()
    days = np.asarray(days).astype(str).tolist()
    name = Path(path).name
    with np.load(path) as stored:
        if META_KEY not in stored.files:
            raise ValueError(f"{name} has no metadata (older format)")
        if stored[IDS_KEY].tolist() != ids:
            raise ValueError(f"{name}: series IDs differ from the expected series")
        if stored[DAYS_KEY].tolist() != days:
            raise ValueError(f"{name}: days differ from the expected validation days")
        meta = json.loads(stored[META_KEY].item())
        if meta.get("format") != FORMAT_VERSION:
            raise ValueError(f"{name}: unsupported format {meta.get('format')}")
        arrays = {key: stored[key] for key in stored.files if key not in RESERVED}
    expected = (len(ids), len(days))
    for key, values in arrays.items():
        if values.shape != expected:
            raise ValueError(
                f"{name}: forecast {key} has shape {values.shape}, expected {expected}"
            )
    return arrays, meta


def dataset_fingerprint(raw_dir) -> str:
    """SHA-256 over the names and bytes of the three raw M5 files used by the experiments."""
    digest = hashlib.sha256()
    for filename in RAW_FILES:
        digest.update(filename.encode())
        with open(Path(raw_dir) / filename, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    return digest.hexdigest()


def git_state(repo) -> tuple[str, bool]:
    """Current commit SHA, and whether the working tree is clean (untracked files count)."""

    def run(*args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=repo, check=True, capture_output=True, text=True
        )
        return result.stdout.strip()

    return run("rev-parse", "HEAD"), run("status", "--porcelain") == ""
