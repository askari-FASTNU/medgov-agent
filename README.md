# MedGov: blockchain-governed agentic AI for medicine recommendation

Final project, CS5123 Applications of Blockchain (Dr. Shahbaz Siddiqui), MSCS FAST-NUCES Karachi. Hasan Askari.

| Folder / file | What it is |
|---|---|
| `medgov-agent/` | The application. Start with its `README.md`. The MIMIC-IV-ED demo data and the trained model are not in git: `scripts/setup.sh` downloads the data from PhysioNet and trains the model. |
| `Brief/` | The instructor's diagram (`Project Idea.png`) and the project brief |
| `Report/` | The PDF report. Figures are in `medgov-agent/reports/` and run evidence in `medgov-agent/evidence/` |
| `Screenshots/` | Screenshots of the running app. Files named SIMULATED come from the offline test chain, not MultiChain |

## Run it
```
cd medgov-agent
./scripts/setup.sh                 # Python 3.12 venv, packages, data download, BioBERT, training
./chain/chain.sh up                # 3-node MultiChain (gov, hospital, auditor) + bootstrap
ollama serve                       # in another terminal, if not running
.venv/bin/streamlit run app/streamlit_app.py
.venv/bin/python -m medgov demo    # scripted run of every scenario and attack, saved to evidence/
```
Offline test without Docker or MultiChain: `MEDGOV_CHAIN=sim .venv/bin/python -m medgov demo --no-llm`
