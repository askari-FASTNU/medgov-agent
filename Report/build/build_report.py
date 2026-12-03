"""Build the project report PDF from report.md.

Every number in the report comes from files the project itself produces:
  medgov-agent/reports/metrics.json      cross-validation results (python -m medgov train)
  medgov-agent/evidence/demo_run.txt     scenarios, attacks and audit replay on MultiChain (python -m medgov demo)
  medgov-agent/data/raw/...              MIMIC-IV-ED Demo, for the dataset statistics

Run from this folder:  python build_report.py
Needs: markdown, playwright, pandas and Google Chrome (or Chromium).
"""
from __future__ import annotations

import asyncio
import glob
import json
import re
import shutil
import sys
from pathlib import Path

import markdown

HERE = Path(__file__).resolve().parent
REPORT_DIR = HERE.parent
PROJECT = REPORT_DIR.parent
APP = PROJECT / "medgov-agent"
OUT_PDF = REPORT_DIR / "MedGov_Final_Report.pdf"
OUT_HTML = HERE / "report.html"

READABLE = {
    "analgesic_antipyretic": "Pain and fever relief, non-opioid", "anti_infective": "Antibiotic or antiviral",
    "anticonvulsant": "Anti-seizure", "antiemetic": "Anti-nausea / anti-vomiting", "antipsychotic": "Antipsychotic",
    "antithrombotic": "Blood thinner / antiplatelet", "cardiovascular": "Heart rate or blood pressure",
    "diuretic": "Diuretic", "electrolyte": "Electrolyte replacement",
    "gi_acid_suppressant": "Acid suppressant / antacid", "insulin_glucose": "Insulin or glucose",
    "opioid_analgesic": "Opioid pain relief", "sedative": "Sedative",
}
MODELS = [("prevalence_baseline", "Baseline: class prevalence"), ("rf", "Random Forest"), ("svm", "SVM (RBF, Platt)"),
          ("gb", "Gradient Boosting"), ("ensemble", "Soft-voting ensemble")]
METRICS = [("macro_auc", "Macro ROC-AUC"), ("micro_ap", "Micro AP"), ("micro_f1@0.5", "Micro F1 @0.5"),
           ("top1_hit", "Top-1 hit"), ("top3_hit", "Top-3 hit")]


def f3(x):
    return f"{x:.3f}"


def cv_table(m):
    head = "| Model | " + " | ".join(n for _, n in METRICS) + " |\n|---|" + "---|" * len(METRICS) + "\n"
    rows = []
    cv = m["cv"]
    for key, name in MODELS:
        if key not in cv:
            continue
        cells = [f"{f3(cv[key][k]['mean'])} &plusmn; {f3(cv[key][k]['std'])}" for k, _ in METRICS]
        if key == "ensemble":
            name, cells = f"**{name}**", [f"**{c}**" for c in cells]
        rows.append(f"| {name} | " + " | ".join(cells) + " |")
    alt = m.get("cv_alternative")
    if alt:
        cells = [f"{f3(alt['ensemble'][k]['mean'])} &plusmn; {f3(alt['ensemble'][k]['std'])}" for k, _ in METRICS]
        rows.append(f"| Ensemble, symptoms + triage vitals | " + " | ".join(cells) + " |")
    return head + "\n".join(rows)


def perclass_table(m):
    rows = sorted(m["per_class_auc"].items(), key=lambda kv: -kv[1])
    out = "| Medicine class | Stays | Out-of-fold AUC | Shown to users |\n|---|---|---|---|\n"
    for cls, auc in rows:
        out += (f"| {READABLE.get(cls, cls)} (`{cls}`) | {m['class_counts'][cls]} | {f3(auc)} | "
                f"{'yes' if auc >= 0.55 else 'no (G2b)'} |\n")
    return out


def data_stats():
    import pandas as pd
    base = glob.glob(str(APP / "data/raw/**/triage.csv*"), recursive=True)
    if not base:
        return {}
    d = Path(base[0]).parent
    tri = pd.read_csv(glob.glob(str(d / "triage.csv*"))[0])
    pyx = pd.read_csv(glob.glob(str(d / "pyxis.csv*"))[0])
    words = tri.chiefcomplaint.fillna("").str.split().str.len()
    return {"cc_mean": f"{words.mean():.1f}", "cc_median": f"{words.median():.0f}",
            "pyxis_rows": f"{len(pyx):,}", "pyxis_stays": str(pyx.stay_id.nunique())}


def short(t, n=14):
    return t[:n] + "..."


def parse_demo(path: Path):
    text = path.read_text()
    lines = text.splitlines()
    head = re.search(r"MedGov demo\s+(\S+ \S+)\s+chain=(\S+)", text)
    demo = {"demo_date": head.group(1) if head else "?", "chain": head.group(2) if head else "?"}
    rows = []
    starts = [k for k, l in enumerate(lines) if re.match(r"^S\d+ ", l) and k + 1 < len(lines)
              and lines[k + 1].startswith("====")]
    end_all = next((k for k, l in enumerate(lines) if l.startswith("ATTACKS")), len(lines))
    for n, k in enumerate(starts):
        block = lines[k + 2: starts[n + 1] if n + 1 < len(starts) else end_all]
        m = re.match(r"^(S\d+) (.+?)(?: -> (.+))?$", lines[k])
        sid, title = m.group(1), m.group(2)
        decs = [i for i, l in enumerate(block) if "Smart contract decision" in l]
        if not decs:
            err = next((l for l in block if "ERROR" in l), "no decision on chain")
            rows.append({"id": sid, "title": title, "decision": "none", "passed": "-", "policy": "-",
                         "txid": "", "outcome": re.sub(r"^\s*\d+\.\s+", "", err).strip()})
            continue
        for j, d in enumerate(decs):
            seg = block[d: decs[j + 1] if j + 1 < len(decs) else len(block)]
            dm = re.search(r"(APPROVED|BLOCKED|ESCALATE): (.*?) \(policy v(\d+), (\d+)/9 rules passed\)"
                           r"\s+\[txid ([0-9a-f]+)", block[d])
            guard = next((l for l in seg if "Guardrails" in l), "")
            audit = next((l for l in seg if "Audit record on chain" in l), "")
            at = re.search(r"\[txid ([0-9a-f]+)", audit)
            if dm.group(1) != "APPROVED":
                outcome = dm.group(2)
                if dm.group(1) == "ESCALATE":
                    outcome += "; ML layer not called"
            elif "REFUSED" in guard:
                b = re.search(r"best class (\w+) at ([\d.]+)", guard)
                pol = re.search(r"min_confidence=([\d.]+)", "\n".join(block[:d]))
                outcome = ("Refused by guardrail G2: best class " + (f"{b.group(1)} at {b.group(2)}" if b else "")
                           + (f", below the on-chain minimum {pol.group(1)}" if pol else ""))
            else:
                ens = next((l for l in seg if "ensemble" in l and "top classes" in l), "")
                tc = re.search(r"top classes: (.*)$", ens)
                top = ", ".join(tc.group(1).split(", ")[:2]) if tc else ""
                outcome = f"Answered after the gate (top raw scores before guardrails: {top})"
            if at:
                outcome += f"; audit `{short(at.group(1))}`"
            rows.append({"id": sid + ("abcdef"[j] if len(decs) > 1 else ""), "title": title,
                         "decision": dm.group(1), "passed": dm.group(4), "policy": dm.group(3),
                         "txid": dm.group(5), "outcome": outcome})
    attacks = []
    for k, l in enumerate(lines):
        am = re.match(r"^\s+(STOPPED|ALLOWED|FAILED)\s+(A\d+) (.+)$", l)
        if am:
            resp = lines[k + 1].strip().lstrip("->").strip() if k + 1 < len(lines) else ""
            attacks.append({"status": am.group(1), "id": am.group(2), "what": am.group(3), "resp": resp})
    am = re.search(r"decisions checked: (\d+), audit records: (\d+)", text)
    ok = re.search(r"^\s+OK: (.+)$", text, re.M)
    return demo, rows, attacks, (am.group(1), am.group(2)) if am else ("?", "?"), ok.group(1) if ok else None


def esc(s):
    return s.replace("|", "&#124;").replace("<", "&lt;").replace(">", "&gt;")


def scenario_table(rows):
    out = "| # | Scenario | Contract decision | Policy | Decision txid | Outcome |\n|---|---|---|---|---|---|\n"
    for r in rows:
        dec = f"{r['decision']} ({r['passed']}/9 rules passed)" if r["passed"] != "-" else r["decision"]
        txid = f"`{short(r['txid'])}`" if r["txid"] else "-"
        out += f"| {r['id']} | {esc(r['title'])} | {dec} | v{r['policy']} | {txid} | {esc(r['outcome'])} |\n"
    return out


def attack_table(attacks):
    out = "| # | Attack | Result | Response |\n|---|---|---|---|\n"
    for a in attacks:
        out += f"| {a['id']} | {esc(a['what'])} | **{a['status']}** | {esc(a['resp'][:140])} |\n"
    return out


CSS = """
@page { size: A4; margin: 20mm 18mm 20mm 18mm; }
html { font-family: 'Bitstream Charter', 'Charter', 'Georgia', serif; font-size: 10.8pt; line-height: 1.42; color:#111; }
body { margin: 0; }
h1, h2, h3, .course, .table-caption, figcaption, th { font-family: 'Inter', 'Helvetica Neue', Arial, sans-serif; }
h2 { font-size: 14pt; margin: 18pt 0 6pt; color:#1f3a5f; break-after: avoid; }
h3 { font-size: 11.5pt; margin: 12pt 0 4pt; color:#1f3a5f; break-after: avoid; }
p { margin: 0 0 7pt; text-align: justify; hyphens: auto; }
ul, ol { margin: 0 0 7pt 0; padding-left: 18pt; } li { margin-bottom: 3pt; }
a { color:#1f4e79; text-decoration: none; }
code { font-family: 'DejaVu Sans Mono', Menlo, monospace; font-size: 8.6pt; background:#f3f5f8; padding: 0 2px; border-radius: 2px; }
pre { background:#f3f5f8; padding: 7pt 9pt; font-size: 8.4pt; line-height: 1.35; border-radius: 4px; white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 4pt 0 11pt; font-size: 8.8pt; line-height: 1.3; break-inside: auto; }
tr { break-inside: avoid; }
th { background:#1f3a5f; color:#fff; font-weight: 600; text-align: left; padding: 4pt 5pt; font-size: 8.6pt; }
td { border-bottom: 1px solid #d6dce4; padding: 3.5pt 5pt; vertical-align: top; }
tr:nth-child(even) td { background:#f7f9fb; }
td code { font-size: 7.8pt; }
.table-caption { font-size: 9pt; font-weight: 600; color:#333; margin-top: 8pt; break-after: avoid; }
figure { margin: 8pt 0 12pt; text-align: center; break-inside: avoid; }
figure img { max-width: 100%; max-height: 205mm; border: 1px solid #d6dce4; }
figure.half img { max-width: 78%; }
figure.shot img { max-height: 100mm; max-width: 100%; }
figcaption { font-size: 8.8pt; color:#333; margin-top: 4pt; text-align: left; }
.title-page { min-height: 245mm; display: flex; flex-direction: column; justify-content: flex-start; break-after: page; }
.course { font-size: 10pt; letter-spacing: .04em; color:#1f4e79; text-transform: uppercase; margin-top: 30mm; }
h1.title { font-size: 22pt; line-height: 1.2; margin: 8pt 0 16pt; color:#111; }
.author { font-size: 13pt; font-weight: bold; margin-bottom: 3pt; }
.affil { font-size: 10.5pt; color:#333; }
.repo { font-size: 10pt; margin-top: 8pt; }
.abstract { margin-top: 18mm; border-top: 2px solid #1f3a5f; padding-top: 6pt; }
.abstract h2 { margin-top: 4pt; }
.refs p { text-align: left; padding-left: 22pt; text-indent: -22pt; font-size: 9.6pt; margin-bottom: 4pt; }
"""


def build():
    m = json.loads((APP / "reports/metrics.json").read_text())
    demo, scen, attacks, (n_dec, n_aud), ok = parse_demo(APP / "evidence/demo_run.txt")
    if demo["chain"] != "multichain":
        print("WARNING: demo_run.txt was not produced on MultiChain:", demo["chain"])
    cv = m["cv"]
    vocab = m["symptom_vocab"]
    n_vocab = len(vocab) if isinstance(vocab, list) else int(vocab)
    tok = {
        "n_features": m["n_features"], "n_stays": m["n_stays"], "n_patients": m["n_patients"],
        "n_symptom_flags": n_vocab, "n_extra": len(m["ner_extra_features"]),
        "extra_terms": ", ".join(f"&ldquo;{t}&rdquo;" for t in m["ner_extra_features"]) or "none",
        "no_target": m["stays_without_target_meds"], "no_symptom": m["stays_with_no_symptom_found"],
        "dropped_classes": ", ".join(f"{k} ({v} stays)" for k, v in m["dropped_rare_classes"].items()),
        "ens_auc": f3(cv["ensemble"]["macro_auc"]["mean"]), "rf_auc": f3(cv["rf"]["macro_auc"]["mean"]),
        "ens_top1": f3(cv["ensemble"]["top1_hit"]["mean"]), "base_top1": f3(cv["prevalence_baseline"]["top1_hit"]["mean"]),
        "ens_top3": f3(cv["ensemble"]["top3_hit"]["mean"]), "base_top3": f3(cv["prevalence_baseline"]["top3_hit"]["mean"]),
        "vitals_auc": f3(m["cv_alternative"]["ensemble"]["macro_auc"]["mean"]) if m.get("cv_alternative") else "n/a",
        "analgesic_auc": f3(m["per_class_auc"]["analgesic_antipyretic"]),
        "n_shown": sum(1 for v in m["per_class_auc"].values() if v >= 0.55),
        "cv_table": cv_table(m), "perclass_table": perclass_table(m), "model_sha": m["model_sha256"],
        "scenario_table": scenario_table(scen), "attack_table": attack_table(attacks),
        "n_attacks": len(attacks), "n_decisions": n_dec, "demo_date": demo["demo_date"].split()[0],
        "audit_summary": (f"After the demonstration the auditor node re-executed all {n_dec} decisions on the chain "
                          f"(including those from earlier runs) with `contract.py` and the policy and consent "
                          f"records each decision cites, and checked all {n_aud} audit records. Result: "
                          f"{ok or 'see evidence/demo_run.txt'}"),
        **data_stats(),
    }
    stopped = sum(1 for a in attacks if a["status"] == "STOPPED")
    if stopped != len(attacks):
        print(f"WARNING: only {stopped}/{len(attacks)} attacks stopped")
    src = (HERE / "report.md").read_text()
    missing = set(re.findall(r"\{\{(\w+)\}\}", src)) - set(tok)
    if missing:
        sys.exit(f"missing values: {missing}")
    for k, v in tok.items():
        src = src.replace("{{" + k + "}}", str(v))
    # figures produced by the project
    for png in ("model_comparison.png", "per_class_auc.png"):
        shutil.copy(APP / "reports" / png, HERE / png)
    body = markdown.markdown(src, extensions=["tables", "fenced_code", "md_in_html"])

    def keep(fig):
        src_ = re.search(r'<img[^>]*src="([^"]+)"', fig.group(0))
        if src_ and not (HERE / src_.group(1)).exists():
            print("missing image, figure left out:", src_.group(1))
            return ""
        return fig.group(0)
    body = re.sub(r"<figure.*?</figure>", keep, body, flags=re.S)
    html = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>MedGov final report</title>"
            f"<style>{CSS}</style></head><body>{body}</body></html>")
    OUT_HTML.write_text(html)
    asyncio.run(to_pdf())
    print("wrote", OUT_PDF)


async def to_pdf():
    from playwright.async_api import async_playwright
    chrome = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                               "/usr/bin/google-chrome", "/usr/bin/chromium") if Path(p).exists()), None)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = await b.new_page()
        await pg.goto(OUT_HTML.as_uri(), wait_until="networkidle")
        await pg.pdf(path=str(OUT_PDF), format="A4", print_background=True, prefer_css_page_size=True,
                     display_header_footer=True, header_template="<span></span>",
                     footer_template="<div style='font-size:8pt;width:100%;text-align:center;color:#666;"
                                     "font-family:Helvetica'><span class='pageNumber'></span></div>",
                     margin={"top": "20mm", "bottom": "20mm", "left": "18mm", "right": "18mm"})
        await b.close()


if __name__ == "__main__":
    build()
