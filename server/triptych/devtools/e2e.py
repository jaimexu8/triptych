from __future__ import annotations

import argparse
import os
import secrets
import shutil
import tempfile
from pathlib import Path

from triptych.__main__ import main as run_server
from triptych.devtools import fixtures


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Triptych on a throwaway fixture library for browser tests")
    parser.add_argument("--web-dist", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--token", required=True)
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="triptych-e2e-")).resolve()
    try:
        library = fixtures.build(work / "library", videos=False)
        os.environ.update(
            {
                "TRIPTYCH_MODE": "dev",
                "TRIPTYCH_TOKEN": args.token,
                "TRIPTYCH_DATA": str(work / "data"),
                "TRIPTYCH_PORT": str(args.port),
                "TRIPTYCH_WEB_DIST": str(args.web_dist.resolve()),
                "TRIPTYCH_DEV_PASSPHRASE": secrets.token_urlsafe(16),
                "TRIPTYCH_FIXTURE_LIBRARY": str(library),
                "TRIPTYCH_FAKE_DRIVE": str(library),
                "TRIPTYCH_MOUNTS": f"{work}={work}",
            }
        )
        run_server()
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
