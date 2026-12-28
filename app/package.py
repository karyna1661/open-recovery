"""Makes dist/open-recovery-<version>.zip: only what the app needs to run. Build the exe first: app\\build.cmd"""
import re, zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
version = re.search(r'AssemblyVersion\("(\d+\.\d+\.\d+)', (root / "app/launcher.cs").read_text(encoding="utf-8")).group(1)
files = ["Open Recovery.exe", "open-recovery.cmd", "README.md", "LICENSE", "open_recovery.py", "app_window.py", "session_recovery.py", "session_backup.py",
         "usage_totals.py", "insights.py", "variants/linear-v2.html", "variants/insights.html", "fonts/inter-latin-var.woff2", "fonts/Inter-LICENSE.txt",
         "docs/article.md", "docs/execution-record.md", *sorted(p.relative_to(root).as_posix() for p in (root / "docs/images").glob("*.png"))]
out = root / "dist" / f"open-recovery-{version}.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(root / name, f"open-recovery/{name}")
print(out, f"{out.stat().st_size / 1024:.0f} KB, {len(files)} files")
