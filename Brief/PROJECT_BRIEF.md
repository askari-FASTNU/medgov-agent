# Final Project Brief: CS5123 Applications of Blockchain

**Instructor:** Dr. Shahbaz Siddiqui
**Posted:** Mon 23 Nov 2026 on GCR: implement the idea discussed in class before the coming week's class. Details were given in class, not in the post.

## The idea (from `Project Idea.png`)
1. User prompts an AI agent.
2. The agent sends a blockchain-based governance request ("Agents Governance Regulatory Compliances").
3. Only if governance passes is the request forwarded to the NLP layer.
4. NLP: BioBERT-based NER symptom extraction, then symptom normalization (fever, cough, chest pain).
5. Patient data: MIMIC-IV / MIMIC-IV-ED, turned into multi-hot vectors.
6. Model: Random Forest, SVM and Gradient Boosting, combined by ensemble learning.
7. Final prediction goes back to the agent, which replies to the user.

## Classmate's notes
- MIMIC v2.2 Demo dataset
- 517 features from BioBERT-based NER symptom extraction (BioBERT v1.1 on Hugging Face)
- Apply guardrails (AI governance)
- Prediction under AI governance, e.g. recommend medicine available in Pakistan

The 517 figure is the classmate's. This build gets 63 features on the demo data (see `medgov-agent/reports/metrics.md`).

## Expected deliverables (same as the midterm project)
- GitHub repo with working code and run instructions
- PDF report with diagrams and screenshots (at most 10% AI-written)
- The paper or source material it is based on

A working application is required, not only a PDF.

## Course material it builds on
- Agentic AI tutorial (GCR, 9 Nov): Ollama + qwen2.5:3b tool loop; no diagnosis, no doses, Rescue 1122 for serious symptoms
- Slides: `Slides/Blockchain Governance in Healthcare (Finanlize Chapter).pptx`: data off-chain with hashes on-chain, consent and access control in smart contracts, hash-chained audit logs, MultiChain streams and permissions

## Sources
- Project Idea.png: https://drive.google.com/file/d/1fkrupoatFbX5ZBsBoURphMxZBtBDK6Yd/view
- agentic_ai_tutorial.pdf: https://drive.google.com/file/d/1F2trn3XD0Bxk_GtDmCOeQR4_5PUgw1Np/view
- MIMIC-IV-ED Demo v2.2: https://physionet.org/content/mimic-iv-ed-demo/2.2/
