"""Clear the personal fields of decided account requests past their retention window.

Declined and approved requests keep a stub (ref, status, decision) after the purge. Pending requests are never touched.
The windows are ACCOUNT_REQUEST_DECLINED_RETENTION_DAYS and ACCOUNT_REQUEST_APPROVED_RETENTION_DAYS. Safe to run from
cron; the queue reads and the request form run the same purge.

Usage::

    python scripts/purge_account_requests.py [--dry-run]

Prints the number of requests purged (or, with --dry-run, that would be). Nothing personal is printed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# Ensure repo root is on sys.path so `app` is importable without requiring PYTHONPATH.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# E402: the `app` imports must follow the sys.path bootstrap above.
from app.api.config import settings  # noqa: E402
from app.services.account_requests import purge_expired  # noqa: E402


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Count the requests that would be purged; change nothing.")
    args = parser.parse_args(argv)

    engine = create_engine(settings.database_url)
    try:
        with Session(engine) as session:
            with session.begin():
                count = purge_expired(session, dry_run=args.dry_run)
    finally:
        engine.dispose()
    print(f"{'would purge' if args.dry_run else 'purged'}: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
