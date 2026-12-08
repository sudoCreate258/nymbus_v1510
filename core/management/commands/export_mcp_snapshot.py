# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the export the MCP server reads (modules/mcp), in one READ ONLY transaction.

    python manage.py export_mcp_snapshot            # scratch DB -> data/mcp/scratch.jsonl (refuses the live twin)
    python manage.py export_mcp_snapshot --main     # live twin  -> data/mcp/main.jsonl (the owner runs this)

Same nymbus-jsonl v1 lines as export_my_data. The database cannot be written during the export: the transaction
is READ ONLY, so any write raises. The file is mode 0600 and, when written as root in a container, owned
like data/mcp (the host user). The file is written next to its target and renamed into place, so the server
never reads half a file.
"""
import os
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core.models import Contributor
from core.services.export import RECORD_MODELS, export_lines
from twin.test_guard import live_names, server_databases

OUT = {"scratch": Path("data/mcp/scratch.jsonl"), "main": Path("data/mcp/main.jsonl")}


def live_reason(db):
    """Why this database is (or sits next to) the live twin, or None."""
    name = db.get("NAME")
    if name in live_names():
        return f"the configured database is {name!r}, the live twin"
    hit = sorted(live_names() & set(server_databases(db) or ()))
    return f"the database server also holds the live database {hit[0]!r}" if hit else None


def has_records(contributor):
    return any(m.objects.filter(contributor=contributor).exists() for m in RECORD_MODELS)


def default_contributor():
    """TWIN_CONTRIBUTOR if it has records, else the only contributor that has any (a scratch DB loaded from
    someone's export), else TWIN_CONTRIBUTOR."""
    preferred = Contributor.objects.filter(handle=settings.TWIN_CONTRIBUTOR).first()
    if preferred is not None and has_records(preferred):
        return preferred.handle
    with_records = [c.handle for c in Contributor.objects.order_by("handle") if has_records(c)]
    if len(with_records) > 1:
        raise CommandError(f"Several contributors have records ({', '.join(with_records)}): pass --contributor.")
    return with_records[0] if with_records else settings.TWIN_CONTRIBUTOR


class Command(BaseCommand):
    help = "Export a contributor's records for the MCP server, read-only (scratch DB by default)."

    def add_arguments(self, parser):
        parser.add_argument("--main", action="store_true",
                            help="read the live twin and write data/mcp/main.jsonl (owner's flag)")
        parser.add_argument("--contributor", default=None, help="default: TWIN_CONTRIBUTOR, or the only contributor with records")
        parser.add_argument("--out", default=None, help="default: data/mcp/scratch.jsonl (main.jsonl with --main)")

    def handle(self, *args, main, contributor, out, **options):
        db = connection.settings_dict
        reason = live_reason(db)
        if reason and not main:
            raise CommandError(f"Refusing: {reason}. This writes the scratch export from a scratch database "
                               "(sh scripts/mcp-export.sh). For the live twin the owner passes --main.")
        target = Path(out) if out else Path(settings.BASE_DIR) / OUT["main" if main else "scratch"]
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".export-", suffix=".jsonl", dir=target.parent)
        n = 0
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh, transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute("SET TRANSACTION READ ONLY")
                handle = contributor or default_contributor()
                who = Contributor.objects.filter(handle=handle).first()
                if who is None:
                    raise CommandError(f"Unknown contributor {handle!r} in database {db.get('NAME')!r} "
                                       "(empty scratch DB? load one: sh scripts/mcp-export.sh load <export.jsonl>)")
                for line in export_lines(who):
                    fh.write(line + "\n")
                    n += 1
            if hasattr(os, "geteuid") and os.geteuid() == 0:  # in a container: owned like data/mcp, not by root
                st = target.parent.stat()
                os.chown(tmp, st.st_uid, st.st_gid)
            os.replace(tmp, target)  # mode 0600: personal data, readable by its owner only
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        if n <= 1:
            self.stderr.write(f"Warning: {handle!r} has no records in this database; the export is empty.")
        self.stderr.write(f"Wrote {n} lines to {target} from database {db.get('NAME')!r} (read-only transaction).")
