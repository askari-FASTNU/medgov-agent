"""Paths and settings shared by every module."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MEDGOV_DATA", ROOT / "data" / "raw" / "mimic-iv-ed-demo-2.2"))
REFERENCE_DIR = ROOT / "data" / "reference"
MODEL_DIR = ROOT / "models"
MODEL_PATH = MODEL_DIR / "ensemble.joblib"
REPORTS_DIR = ROOT / "reports"
CONFIG_DIR = ROOT / "config"
CHAIN_CONFIG = CONFIG_DIR / "chain.json"
POLICY_V1 = CONFIG_DIR / "policy_v1.json"
SECRET_FILE = CONFIG_DIR / "secret.key"
SIM_LEDGER = ROOT / "data" / "sim_ledger.json"
CONTRACT_FILE = ROOT / "medgov" / "governance" / "contract.py"
FILTER_DIR = ROOT / "chain" / "filters"

OLLAMA_MODEL = os.environ.get("MEDGOV_LLM", "qwen2.5:3b")
CHAIN_MODE = os.environ.get("MEDGOV_CHAIN", "multichain")


def secret_salt() -> bytes:
    """Per-installation salt. Patient ids are only ever put on chain as HMAC(salt, id)."""
    if not SECRET_FILE.exists():
        SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        SECRET_FILE.write_text(secrets.token_hex(32))
    return bytes.fromhex(SECRET_FILE.read_text().strip())


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text())
