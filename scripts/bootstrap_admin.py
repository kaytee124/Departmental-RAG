"""One-time bootstrap: global Superadmin role + first department-less admin user."""

from __future__ import annotations

import argparse
import sys

from app.auth.bootstrap import bootstrap_admin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bootstrap Superadmin role + first admin user (no department)"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reset existing bootstrap admin password/role/department",
    )
    args = parser.parse_args(argv)
    user = bootstrap_admin(force=args.force)
    print(f"Superadmin ready id={user.id} email={user.email} department=None")
    return 0


if __name__ == "__main__":
    sys.exit(main())
