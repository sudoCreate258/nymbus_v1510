"""M6-T1: the database refuses UPDATE and DELETE on every record table, Supersession and the ledger (R1)."""
import json

import pytest
from django.db import DatabaseError, connection, transaction

from core.models import Contributor, Supersession
from core.services.export import EXPORT_MODELS
from tests.test_export import seed
from tests.test_ledger_export import seed_ledger
from tests.test_twin_import import seed_dtom
from io import StringIO
from pathlib import Path
from django.core.management import call_command

SAMSUNG = Path(__file__).resolve().parent / "fixtures" / "samsung_health.SYNTHETIC"

TABLES = [m._meta.db_table for m in EXPORT_MODELS] + [Supersession._meta.db_table]


@pytest.fixture
def mike(db):
    m = Contributor.objects.get(handle="mike")
    seed(m)
    seed_ledger(m)
    seed_dtom(m)  # 027: the dtom tables need rows too, or the row triggers have nothing to fire on
    call_command("import_samsung_health", str(SAMSUNG), stdout=StringIO())  # 031: wearable_day rows
    call_command("import_chess_games", file=str(Path(__file__).resolve().parent / "fixtures" / "chess_games.SYNTHETIC.json"),
                 stdout=StringIO(), stderr=StringIO())  # 040: chess_game rows
    from core.services.insole import store_batch  # K3: insole_batch + insole_calibration rows
    store_batch(json.loads((Path(__file__).resolve().parent / "fixtures" / "insole_batch.SYNTHETIC.json").read_text()), m)
    call_command("add_insole_calibration", "--device", "esp32-a1b2c3", "--foot", "L", "--sensor", "heel", "--fw",
                 "0.1.0", "--point", "none:0:300", "--point", "bottle_1l:9.8:3400", stdout=StringIO())
    from core.services.groundtruth import store_event  # bug 12: ground_truth_event rows
    store_event({"schema": "nymbus.ground_truth.v1", "source": "dtom", "label": "sit", "at": "2026-11-20T15:00:00+00:00"}, m)
    return m


def test_every_protected_table_has_rows_in_the_fixture(mike):
    with connection.cursor() as cur:
        for table in TABLES:
            cur.execute(f'SELECT count(*) FROM "{table}"')
            assert cur.fetchone()[0] > 0, table


@pytest.mark.parametrize("table", TABLES)
def test_raw_sql_update_and_delete_fail(mike, table):
    for sql in (f'UPDATE "{table}" SET created_at = created_at', f'DELETE FROM "{table}"'):
        with pytest.raises(DatabaseError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(sql)
    with connection.cursor() as cur:
        cur.execute(f'SELECT count(*) FROM "{table}"')
        assert cur.fetchone()[0] > 0


def test_every_record_table_has_the_trigger(db):
    """A record kind added later without a trigger fails here."""
    with connection.cursor() as cur:
        cur.execute("SELECT event_object_table FROM information_schema.triggers "
                    "WHERE trigger_name LIKE %s AND event_manipulation IN ('UPDATE', 'DELETE')", ["%_append_only"])
        protected = {row[0] for row in cur.fetchall()}
    assert set(TABLES) <= protected


def test_inserts_and_contributor_settings_still_work(mike):
    mike.timezone = "Europe/Paris"  # the contributor row is configuration, not a record
    mike.save()
    assert Contributor.objects.get(pk=mike.pk).timezone == "Europe/Paris"
