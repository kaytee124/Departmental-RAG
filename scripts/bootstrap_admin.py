"""One-time bootstrap: global Admin role + first admin user (direct DB)."""

from __future__ import annotations

import argparse
import sys

from app.auth.bootstrap import bootstrap_admin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bootstrap Admin role + first admin user")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reset existing bootstrap admin password/role",
    )
    args = parser.parse_args(argv)
    user = bootstrap_admin(force=args.force)
    print(f"Admin ready id={user.id} email={user.email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
