"""Guard: never run tests against the live twin (database "twin" or the live db container). See twin/test_guard.py."""
import pytest


def pytest_sessionstart(session):
    try:
        from django.conf import settings
        db = settings.DATABASES["default"]
    except Exception:  # no Django here (e.g. the Playwright page-test container): no database to protect
        return
    from twin.test_guard import refusal, server_databases

    why = refusal(db.get("NAME"), server_databases(db))
    if why:
        pytest.exit(f"Refusing to run tests: {why}", returncode=4)
