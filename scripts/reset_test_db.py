# SPDX-License-Identifier: AGPL-3.0-or-later
"""End leftover sessions on the test databases before the local CI gate runs pytest.

A cancelled or killed gate run leaves its container's connections to test_twin open; the next run then
can't drop and recreate the test database and every test errors in setup. Only databases named test_*
are touched; the owner's real database is never connected to by name here. Called by scripts/ci-local.sh,
which also makes sure no other gate run is active (lock), so no live test run is cut off.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root, where twin/ lives

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twin.settings")
django.setup()

from django.conf import settings  # noqa: E402
from django.db import connection  # noqa: E402

from twin.test_guard import check  # noqa: E402

check(settings.DATABASES["default"])  # never on the live db container (it would end the live app's sessions too)

with connection.cursor() as cursor:
    cursor.execute(
        "SELECT count(*) FROM (SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname LIKE 'test%' AND pid <> pg_backend_pid()) AS ended"
    )
    ended = cursor.fetchone()[0]
if ended:
    print(f"reset_test_db: ended {ended} leftover test-database session(s)")
