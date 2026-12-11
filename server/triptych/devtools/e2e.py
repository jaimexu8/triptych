from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path

from triptych.__main__ import main as run_server
from triptych.devtools import fixtures


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Triptych on a throwaway fixture library for browser tests")
    parser.add_argument("--web-dist", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--token", required=True)
    parser.add_argument("--work-dir", type=Path, required=True, help="empty directory owned and removed by the caller")
    parser.add_argument("--serve", action="store_true", help="run in server mode with passphrase sign-in")
    parser.add_argument("--passphrase", help="create the vault with this passphrase at startup")
    parser.add_argument("--setup-code", help="setup code a browser must give to create the vault (server mode)")
    parser.add_argument("--public-origin", help="address browsers use in server mode (default: the local port)")
    args = parser.parse_args()
    work: Path = args.work_dir.resolve()
    library = fixtures.build(work / "library", videos=False)
    os.environ.update(
        {
            "TRIPTYCH_MODE": "dev",
            "TRIPTYCH_TOKEN": args.token,
            "TRIPTYCH_DATA": str(work / "data"),
            "TRIPTYCH_PORT": str(args.port),
            "TRIPTYCH_WEB_DIST": str(args.web_dist.resolve()),
            "TRIPTYCH_FIXTURE_LIBRARY": str(library),
            "TRIPTYCH_FAKE_DRIVE": str(library),
            "TRIPTYCH_MOUNTS": f"{work}={work}",
        }
    )
    passphrase = args.passphrase or (None if args.serve else secrets.token_urlsafe(16))
    if passphrase:
        os.environ["TRIPTYCH_DEV_PASSPHRASE"] = passphrase
    if args.serve:
        os.environ.update(
            {
                "TRIPTYCH_SERVE": "1",
                "TRIPTYCH_PUBLIC_ORIGIN": args.public_origin or f"http://127.0.0.1:{args.port}",
                "TRIPTYCH_SETUP_CODE": args.setup_code or "",
            }
        )
    run_server()


if __name__ == "__main__":
    main()
