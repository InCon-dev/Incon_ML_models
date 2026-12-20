"""Prepare private coordinator credentials for a future HTTPS deployment."""

import argparse
import hashlib
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True, help="future HTTPS origin, for example https://collect.example.org")
    parser.add_argument("--output", type=Path, required=True, help="new private directory outside the source checkout")
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password or
            url.path not in ("", "/") or url.query or url.fragment):
        parser.error("--origin must be an HTTPS origin without a path or credentials.")
    if args.output.exists():
        parser.error("Choose a new private directory to avoid replacing existing access settings.")
    if url.port not in (None, 443):
        parser.error("Use a domain served on the standard HTTPS port.")
    args.output.mkdir(mode=0o700, parents=True)
    token = secrets.token_urlsafe(32)
    origin = args.origin.rstrip("/")
    files = {
        "collector.env": "NSL_DOMAIN=" + url.hostname + "\nNSL_ADMIN_TOKEN_SHA256=" + hashlib.sha256(token.encode()).hexdigest() + "\n",
        "coordinator-link.txt": origin + "/collect#invite=" + token + "\n",
    }
    for name, value in files.items():
        fd = os.open(args.output / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(value)
    print(f"Private environment and coordinator link written to {args.output}. No service was deployed.")


if __name__ == "__main__":
    main()
