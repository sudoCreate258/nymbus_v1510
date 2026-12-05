# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests never run against the live twin. Used by tests/conftest.py (before any test) and scripts/reset_test_db.py.

Refuses when
- the configured database is a live one (NYMBUS_LIVE_DBS, default "twin"): e.g. pytest inside the live web
  container, or a test run without the test stack's POSTGRES_DB=nymbus_test;
- the database server it reaches holds a live database: the live db container, whatever name was configured.
The test stack (scripts/ci-local.sh: Compose project nymbus-test-<branch>, its own volume, database nymbus_test)
and GitHub CI (database nymbus_test) pass. Plain Python + psycopg, no Django imports.
"""
import os


def live_names():
    return {n.strip() for n in os.environ.get("NYMBUS_LIVE_DBS", "twin").split(",") if n.strip()}


def refusal(configured_name, server_databases):
    """Why tests must not run here, or None. server_databases: names on the server (None = could not ask)."""
    live = live_names()
    if configured_name in live:
        return (f"the configured database is {configured_name!r}, the live twin. Run the tests with "
                "`sh scripts/ci-local.sh` (own Compose project nymbus-test-<branch>, database nymbus_test).")
    hit = sorted(live & set(server_databases or ()))
    if hit:
        return (f"the database server also holds the live database {hit[0]!r}: this is the live db container. "
                "Run the tests with `sh scripts/ci-local.sh`, which starts its own.")
    return None


def server_databases(db):
    """Database names on the server in Django's DATABASES['default'] dict, or None if it cannot be reached."""
    try:
        import psycopg
    except ImportError:
        return None
    try:
        with psycopg.connect(dbname="postgres", user=db.get("USER"), password=db.get("PASSWORD"),
                             host=db.get("HOST"), port=db.get("PORT") or None, connect_timeout=5) as conn:
            return [r[0] for r in conn.execute("SELECT datname FROM pg_database")]
    except psycopg.Error:
        return None


def check(db):
    """Raise SystemExit with the reason if the tests must not run against `db`."""
    why = refusal(db.get("NAME"), server_databases(db))
    if why:
        raise SystemExit(f"Refusing to run tests: {why}")
