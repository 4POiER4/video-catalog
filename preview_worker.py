"""Offline, single-job-at-a-time Office to PDF renderer. No database or secrets mounted."""
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

DOCS = Path(os.getenv("DOCUMENTS_DIR", "/documents"))
CACHE = Path(os.getenv("PREVIEWS_DIR", "/previews"))
ALLOWED = re.compile(r"[a-f0-9]{32}\.(docx?|xlsx?|pptx?|odt|ods|odp)\Z")
MAX_PDF = 100 * 1024**2

def process(job):
    filename = job.name.removesuffix(".request")
    if not ALLOWED.fullmatch(filename):
        job.unlink(missing_ok=True)
        return
    source = DOCS / filename
    pdf = CACHE / (filename + ".pdf")
    failed = CACHE / (filename + ".failed")
    part = CACHE / (filename + ".part")
    if not source.is_file() or pdf.is_file():
        job.unlink(missing_ok=True)
        return
    try:
        # Keep the LibreOffice profile and intermediate files off the persistent disk.
        with tempfile.TemporaryDirectory(prefix="office-preview-") as root:
            work = Path(root)
            profile = work / "profile"
            (profile / "user").mkdir(parents=True)
            (profile / "user" / "registrymodifications.xcu").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
                '</item></oor:items>', encoding="utf-8")
            output = work / (source.stem + ".pdf")
            subprocess.run(["libreoffice", "-env:UserInstallation=" + profile.as_uri(),
                "--headless", "--norestore", "--nodefault", "--nolockcheck",
                "--nofirststartwizard", "--convert-to", "pdf", "--outdir", str(work), str(source)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=100, check=True)
            if not output.is_file() or not 0 < output.stat().st_size <= MAX_PDF:
                raise ValueError("Invalid output")
            with output.open("rb") as f:
                if f.read(5) != b"%PDF-":
                    raise ValueError("Invalid PDF")
            if source.is_file() and job.is_file():
                if shutil.disk_usage(CACHE).free < output.stat().st_size + 64*1024**2:
                    raise ValueError("Low disk space")
                shutil.copyfile(output, part)
                if job.is_file() and source.is_file():
                    part.replace(pdf)
                    failed.unlink(missing_ok=True)
    except (OSError,ValueError,subprocess.SubprocessError):
        if source.is_file() and job.is_file():
            try: failed.touch()
            except OSError: pass
    finally:
        part.unlink(missing_ok=True)
        job.unlink(missing_ok=True)

if __name__ == "__main__":
    while True:
        (CACHE / ".worker-heartbeat").touch()
        jobs = sorted(CACHE.glob("*.request"))
        for job in jobs:
            (CACHE / ".worker-heartbeat").touch()
            process(job)
        time.sleep(2)
