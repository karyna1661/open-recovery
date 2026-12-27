"""Wraps the real page, unchanged, in the mock. python mock/build.py [page]   -> mock/open-recovery-mock.html"""
import base64, json, sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
page = (root / "variants" / (sys.argv[1] if len(sys.argv) > 1 else "linear-v2.html")).read_text(encoding="utf-8")
font = base64.b64encode((root / "fonts" / "inter-latin-var.woff2").read_bytes()).decode()
out = (root / "mock" / "shell.html").read_text(encoding="utf-8")
out = out.replace("/*SOURCE*/null", json.dumps(page).replace("</", "<\\/")).replace('/*FONT*/""', json.dumps(font))
(root / "mock" / "open-recovery-mock.html").write_text(out, encoding="utf-8")
