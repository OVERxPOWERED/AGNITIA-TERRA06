"""Render the Mermaid diagrams in docs/pitch-diagrams.md to slide-ready SVG + PNG in docs/images/pitch/.

Each Mermaid block names its output with a line  `%% file: <name>`  (no extension).

Needs the Mermaid CLI (`mmdc`) and a Chrome/Chromium binary:
    npm install --no-save @mermaid-js/mermaid-cli        # or: npm i -g @mermaid-js/mermaid-cli
    MMDC=/path/to/mmdc CHROME=/usr/bin/google-chrome-stable python scripts/render_pitch_diagrams.py

Usage:  python scripts/render_pitch_diagrams.py [--src docs/pitch-diagrams.md] [--out docs/images/pitch] [--only 01_problem_solution]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCK = re.compile(r"```mermaid\n(.*?)```", re.S)
NAME = re.compile(r"^%%\s*file:\s*(\S+)\s*$", re.M)


def find_mmdc() -> str:
    cand = os.environ.get("MMDC") or shutil.which("mmdc") or str(ROOT / "node_modules/.bin/mmdc")
    if not Path(cand).exists() and not shutil.which(cand):
        sys.exit("mmdc not found. Install @mermaid-js/mermaid-cli or set MMDC=/path/to/mmdc")
    return cand


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "docs/pitch-diagrams.md"))
    ap.add_argument("--out", default=str(ROOT / "docs/images/pitch"))
    ap.add_argument("--only", nargs="*", help="render only these names")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mmdc = find_mmdc()
    chrome = os.environ.get("CHROME") or shutil.which("google-chrome-stable") or shutil.which("chromium")

    blocks = []
    for body in BLOCK.findall(Path(a.src).read_text()):
        m = NAME.search(body)
        if not m:
            sys.exit(f"Mermaid block without a '%% file: <name>' line:\n{body[:200]}")
        blocks.append((m.group(1), body))
    if a.only:
        blocks = [b for b in blocks if b[0] in a.only]

    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "puppeteer.json"
        pcfg = {"args": ["--no-sandbox", "--disable-gpu"]}
        if chrome:
            pcfg["executablePath"] = chrome
        cfg.write_text(json.dumps(pcfg))
        css = Path(tmp) / "font.css"
        css.write_text("* { font-family: 'FreeSans', 'Arial', 'Helvetica', sans-serif !important; }")
        failed = []
        for name, body in blocks:
            src = Path(tmp) / f"{name}.mmd"
            src.write_text(body)
            for ext, extra in (("svg", []), ("png", ["--scale", "3"])):
                cmd = [mmdc, "-i", str(src), "-o", str(out / f"{name}.{ext}"), "-b", "white",
                       "-p", str(cfg), "-C", str(css), "--quiet", *extra]
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode:
                    failed.append(name)
                    print(f"FAIL {name}.{ext}\n{r.stderr[-800:]}")
                    break
            else:
                print(f"ok   {name}")
    if failed:
        sys.exit(f"{len(failed)} diagram(s) failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
