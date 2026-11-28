#!/usr/bin/env bash
# One-time setup on macOS. Safe to run again.
#   1. Python 3.12 virtual environment with uv (torch has no wheels for very new Python yet)
#   2. MIMIC-IV-ED Demo v2.2 from PhysioNet, checked against its SHA256SUMS.txt
#   3. Train the model (first run downloads the BioBERT NER model, about 400 MB)
#   4. Run the tests on the offline simulator
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
  echo "== installing uv with Homebrew"
  brew install uv
fi
[ -d .venv ] || uv venv -p 3.12 .venv
echo "== installing Python packages"
uv pip install -p .venv -r requirements.txt

echo "== downloading MIMIC-IV-ED Demo v2.2"
.venv/bin/python -m medgov data download

echo "== training (BioBERT NER + RF/SVM/GB ensemble, patient-grouped cross-validation)"
.venv/bin/python -m medgov train

echo "== tests (offline simulator, no Docker needed)"
.venv/bin/python -m pytest -q tests

echo
echo "Setup done. Next:"
echo "  1. Start Rancher Desktop, then:   ./chain/chain.sh up"
echo "  2. Start Ollama:                  ollama serve   (and once: ollama pull qwen2.5:3b)"
echo "  3. Web app:                       .venv/bin/streamlit run app/streamlit_app.py"
echo "     or the scripted demo:          .venv/bin/python -m medgov demo"
