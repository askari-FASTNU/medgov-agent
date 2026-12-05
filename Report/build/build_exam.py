"""Build Report/Exam_UseCases_Design.pdf from exam_design.md (figures inlined). Needs markdown, playwright, Chrome."""
import asyncio, base64, sys
from pathlib import Path
import markdown
from playwright.async_api import async_playwright

HERE = Path(__file__).parent
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent / "Screenshots"
OUT = HERE.parent / "Exam_UseCases_Design.pdf"


def svg(name):
    return f'<figure>{(HERE / "figures" / name).read_text()}</figure>'


def png(path, caption):
    b = base64.b64encode(Path(path).read_bytes()).decode()
    return f'<figure><img src="data:image/png;base64,{b}" style="width:100%"><figcaption>{caption}</figcaption></figure>'


src = (HERE / "exam_design.md").read_text()
body = markdown.markdown(src, extensions=["tables", "fenced_code"])
body = body.replace("<p>{{FIG_REFERRAL}}</p>", svg("referral_architecture.svg"))
body = body.replace("<p>{{FIG_DRAP}}</p>", svg("drap_flow.svg"))
body = body.replace("<p>{{FIG_R2}}</p>", png(SHOTS / "12_referral_R2_clinical_fields_redacted.png",
    "Figure A2. App tab \"Referral governance (exam)\" on MultiChain: the Specialist's over-sharing message, the "
    "gateway's rules (M7 fails) and what Scheduling receives."))
body = body.replace("<h2>B4.", png(SHOTS / "15_drap_brufen_suspended_removed.png",
    "Figure B2. App tab \"DRAP drug verification\" after DRAP suspended Brufen: the 8 steps with their txids and "
    "the drug lookup result.") + "<h2>B4.")
css = """
@page { size: A4; margin: 16mm 15mm; }
body { font-family: Helvetica, Arial, sans-serif; font-size: 10.5pt; line-height: 1.42; color: #1a1a1a; }
h1 { font-size: 17pt; color: #1f4e79; border-bottom: 2px solid #1f4e79; padding-bottom: 4px; margin-top: 22px; }
h1:first-of-type { margin-top: 0; }
h2 { font-size: 13pt; color: #1f4e79; margin-top: 18px; }
h3 { font-size: 11pt; margin-top: 14px; }
table { border-collapse: collapse; width: 100%; font-size: 9pt; margin: 8px 0; page-break-inside: avoid; }
th, td { border: 1px solid #c8d3df; padding: 4px 6px; vertical-align: top; text-align: left; }
th { background: #e8f0f8; }
code { font-family: Menlo, Consolas, monospace; font-size: 8.6pt; background: #f3f5f7; padding: 0 2px; }
pre { background: #f6f8fa; border: 1px solid #dde3ea; padding: 8px 10px; font-size: 8.4pt; line-height: 1.35;
      page-break-inside: avoid; white-space: pre-wrap; }
pre code { background: none; padding: 0; }
figure { margin: 10px 0; page-break-inside: avoid; } figure svg { width: 100%; height: auto; }
figcaption, em { color: #444; font-size: 9pt; }
"""
html = f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{body}</body></html>"
(HERE / "exam_design.html").write_text(html)


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = await b.new_page()
        await pg.goto((HERE / "exam_design.html").resolve().as_uri(), wait_until="load")
        await pg.pdf(path=str(OUT), format="A4", print_background=True, prefer_css_page_size=True)
        await b.close()
asyncio.run(main())
print("wrote", OUT)
