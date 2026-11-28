"""MIMIC-IV-ED Demo v2.2: download, checksum and load.

The demo is openly available on PhysioNet (100 patients, 222 ED stays, ODbL licence) and needs no
credentialing. Patient data stays on this machine; only hashes of it ever go on the blockchain.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import re
from pathlib import Path

import numpy as np
import pandas as pd

from .config import DATA_DIR
from .ml.labels import med_class

BASE_URL = "https://physionet.org/files/mimic-iv-ed-demo/2.2/"
TABLES = ["edstays", "triage", "vitalsign", "pyxis", "medrecon", "diagnosis"]
VITALS = ["temperature", "heartrate", "resprate", "o2sat", "sbp", "dbp", "pain", "acuity"]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(dest: Path = DATA_DIR, force: bool = False) -> None:
    """Fetch the demo from PhysioNet and verify every file against its SHA256SUMS.txt."""
    import requests

    dest.mkdir(parents=True, exist_ok=True)
    sums_txt = requests.get(BASE_URL + "SHA256SUMS.txt", timeout=60).text
    (dest / "SHA256SUMS.txt").write_text(sums_txt)
    sums = {line.split()[1]: line.split()[0] for line in sums_txt.splitlines() if len(line.split()) == 2}
    for rel, digest in sums.items():
        target = dest / rel
        if target.exists() and not force and _sha256(target) == digest:
            print(f"  ok      {rel}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(BASE_URL + rel, timeout=120)
        r.raise_for_status()
        target.write_bytes(r.content)
        status = "ok" if _sha256(target) == digest else "BAD CHECKSUM"
        print(f"  {status:7} {rel}")
        if status != "ok":
            raise RuntimeError(f"checksum mismatch for {rel}")


def verify(dest: Path = DATA_DIR) -> dict[str, str]:
    """Check the local files against SHA256SUMS.txt. Plain .csv copies can't be checked."""
    out = {}
    sums_file = dest / "SHA256SUMS.txt"
    if not sums_file.exists():
        return {"SHA256SUMS.txt": "missing"}
    for line in sums_file.read_text().splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        digest, rel = parts
        p = dest / rel
        if p.exists():
            out[rel] = "ok" if _sha256(p) == digest else "MISMATCH"
        elif p.with_suffix("").exists():
            out[rel] = "unverified (.csv copy, not the PhysioNet .csv.gz)"
        else:
            out[rel] = "missing"
    return out


def read_table(name: str, dest: Path = DATA_DIR) -> pd.DataFrame:
    gz = dest / "ed" / f"{name}.csv.gz"
    plain = dest / "ed" / f"{name}.csv"
    if gz.exists():
        with gzip.open(gz, "rb") as f:
            return pd.read_csv(io.BytesIO(f.read()))
    if plain.exists():
        return pd.read_csv(plain)
    raise FileNotFoundError(f"{name} not found in {dest}/ed. Run: python -m medgov data download")


def _pain_to_number(v) -> float:
    m = re.match(r"^\s*(\d+(\.\d+)?)", str(v)) if pd.notna(v) else None
    if not m:
        return np.nan
    x = float(m.group(1))
    return x if 0 <= x <= 10 else np.nan


def load_stays(dest: Path = DATA_DIR) -> pd.DataFrame:
    """One row per ED stay: chief complaint, triage vitals, and the medicine classes given."""
    stays = read_table("edstays", dest)
    triage = read_table("triage", dest)
    pyxis = read_table("pyxis", dest)

    df = stays.merge(triage, on=["subject_id", "stay_id"], how="left")
    df["chiefcomplaint"] = df["chiefcomplaint"].fillna("").astype(str)
    df["pain"] = df["pain"].map(_pain_to_number)
    for c in VITALS:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    pyxis = pyxis.copy()
    pyxis["med_class"] = pyxis["name"].map(med_class)
    meds = pyxis.groupby("stay_id")["name"].apply(lambda s: sorted(set(s))).rename("meds_given")
    classes = (pyxis.dropna(subset=["med_class"]).groupby("stay_id")["med_class"]
               .apply(lambda s: sorted(set(s))).rename("med_classes"))
    df = df.merge(meds, on="stay_id", how="left").merge(classes, on="stay_id", how="left")
    df["meds_given"] = df["meds_given"].apply(lambda v: v if isinstance(v, list) else [])
    df["med_classes"] = df["med_classes"].apply(lambda v: v if isinstance(v, list) else [])
    return df.sort_values("stay_id").reset_index(drop=True)


def stay_record(stay_id: int, dest: Path = DATA_DIR) -> dict | None:
    """Off-chain lookup used when a clinician asks about a specific MIMIC stay."""
    df = load_stays(dest)
    row = df[df["stay_id"] == int(stay_id)]
    if row.empty:
        return None
    r = row.iloc[0]
    vitals = {c: (None if pd.isna(r[c]) else float(r[c])) for c in VITALS}
    return {"subject_id": int(r["subject_id"]), "stay_id": int(r["stay_id"]),
            "chiefcomplaint": r["chiefcomplaint"], "vitals": vitals,
            "disposition": r.get("disposition"), "med_classes": list(r["med_classes"])}
