from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path

from triptych.__main__ import main as run_server
from triptych.devtools import fixtures, post_site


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
    with post_site.running() as fake:
        site, gallery = fake.site, fake.gallery
        os.environ.update(
            {
                "TRIPTYCH_IMPORT_SITE": site.origin,
                "TRIPTYCH_IMPORT_POST_PATH": site.post_path,
                "TRIPTYCH_IMPORT_POST_ID_PREFIX": site.post_id_prefix,
                "TRIPTYCH_IMPORT_TITLE_CLASS": site.title_class,
                "TRIPTYCH_IMPORT_GROUP_CLASS": site.group_class,
                "TRIPTYCH_IMPORT_PHOTO_CLASS": site.photo_class,
                "TRIPTYCH_IMPORT_GALLERY_SITE": gallery.origin,
                "TRIPTYCH_IMPORT_GALLERY_PLAYER_CLASS": gallery.player_class,
                "TRIPTYCH_IMPORT_GALLERY_PROFILE_CLASS": gallery.profile_class,
                "TRIPTYCH_IMPORT_GALLERY_LISTING": gallery.listing,
                "TRIPTYCH_IMPORT_GALLERY_LIST_KEY": gallery.list_key,
                "TRIPTYCH_IMPORT_GALLERY_FILE_KEY": gallery.file_key,
                "TRIPTYCH_IMPORT_GALLERY_TOKEN_KEY": gallery.token_key,
                "TRIPTYCH_IMPORT_GALLERY_TOKEN_HEADER": gallery.token_header,
                "TRIPTYCH_IMPORT_GALLERY_DELAY": str(gallery.delay_s),
                "TRIPTYCH_IMPORT_GALLERY_FILE_DELAY": str(gallery.file_delay_s),
            }
        )
        run_server()


if __name__ == "__main__":
    main()
