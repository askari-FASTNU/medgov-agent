import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MEDGOV_NER", "lexicon")      # tests must not download BioBERT


@pytest.fixture(scope="session")
def ledger(tmp_path_factory):
    """A fresh simulated chain with the real bootstrap: streams, permissions, JS filters, policy v1."""
    from medgov.chain.bootstrap import bootstrap
    from medgov.chain.sim import sim_ledger
    led = sim_ledger(tmp_path_factory.mktemp("chain") / "ledger.json")
    bootstrap(led, log=lambda *a: None)
    return led


@pytest.fixture(scope="session")
def predictor(tmp_path_factory):
    from medgov.config import MODEL_PATH
    from medgov.ml.model import MedicinePredictor, train
    if not MODEL_PATH.exists():
        train(backend="lexicon", evaluate=False)
    return MedicinePredictor()
