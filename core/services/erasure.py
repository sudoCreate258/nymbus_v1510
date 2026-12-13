# SPDX-License-Identifier: AGPL-3.0-or-later
"""Owner erasure of dtom records (031 Part A): the single, explicit exception to immutability.

Only the dtom kinds, only one contributor, only a time window [since, until). Without confirm=True it
is a dry run and changes nothing. A real run deletes the rows inside one transaction that sets the
transaction-local flag the dtom tables' triggers accept (every other table refuses any DELETE), and
writes one Erasure event per kind: who, when, kind, window, count; no content and no CIDs.
"""
import json
import os
import tempfile
from pathlib import Path

from django.db import connection, transaction

from ..models import Contributor, Erasure, GroundTruthEvent, PostureSample, TwinCapture, TwinMinute

# kind -> (model, the field the window applies to)
ERASABLE = {"twin_minute": (TwinMinute, "t_start"), "posture_sample": (PostureSample, "at"),
            "twin_capture": (TwinCapture, "exported_at"), "ground_truth_event": (GroundTruthEvent, "at")}


class ErasureError(ValueError):
    pass


def _matches(contributor, kind, since, until):
    model, field = ERASABLE[kind]
    return model.objects.filter(contributor=contributor, **{f"{field}__gte": since, f"{field}__lt": until})


def erase(contributor, since, until, kinds=tuple(ERASABLE), confirm=False, cids_out=None):
    """{kind: count}. confirm=False: counts only. confirm=True: deletes and logs Erasure events.
    cids_out: a list that receives the CIDs of the matching records (dry run: those that would go)."""
    unknown = [k for k in kinds if k not in ERASABLE]
    if unknown:
        raise ErasureError(f"not erasable: {', '.join(unknown)} (only {', '.join(ERASABLE)})")
    if since.tzinfo is None or until.tzinfo is None:
        raise ErasureError("since and until need a time zone")
    if until <= since:
        raise ErasureError("until must be after since")
    with transaction.atomic():
        Contributor.objects.select_for_update().get(pk=contributor.pk)  # no record is added mid-erasure
        counts = {k: _matches(contributor, k, since, until).count() for k in kinds}
        if cids_out is not None:
            for k in kinds:
                cids_out.extend(_matches(contributor, k, since, until).values_list("cid", flat=True))
        if not confirm:
            return counts
        with connection.cursor() as cur:
            cur.execute("SET LOCAL nymbus.erasure = 'on'")
            for kind in kinds:
                model, field = ERASABLE[kind]
                ids = list(_matches(contributor, kind, since, until).values_list("pk", flat=True))
                if ids:
                    cur.execute(f'DELETE FROM "{model._meta.db_table}" WHERE id = ANY(%s)', [ids])
            cur.execute("SET LOCAL nymbus.erasure = 'off'")
        for kind in kinds:
            Erasure.objects.create(contributor=contributor, kind=kind, since=since, until=until, count=counts[kind])
    return counts


def scrub_exports(cids, folder, apply=False):
    """Remove erased records from export copies (nymbus-jsonl files, e.g. data/mcp/*.jsonl, the MCP server's
    snapshots): every record line with one of `cids` and every correction line naming one. Erasure deletes rows
    in the database only; without this, a copy made before keeps the erased records.

    Returns [(file name, lines removed)] for the files that hold any. apply=False only counts. A file is rewritten
    next to itself and renamed into place, keeping its mode and owner."""
    cids, out = set(cids), []
    for path in sorted(Path(folder).glob("*.jsonl")) if Path(folder).is_dir() else []:
        keep, removed = [], 0
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    item = json.loads(line) if line.strip() else None
                except json.JSONDecodeError:
                    item = None
                if isinstance(item, dict) and (item.get("type") == "record" and item.get("cid") in cids or
                                               item.get("type") == "supersession" and
                                               (item.get("old_cid") in cids or item.get("new_cid") in cids)):
                    removed += 1
                    continue
                keep.append(line)
        if not removed:
            continue
        out.append((path.name, removed))
        if apply:
            st = path.stat()
            fd, tmp = tempfile.mkstemp(prefix=".scrub-", suffix=".jsonl", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                    fh.writelines(keep)
                os.chmod(tmp, st.st_mode & 0o777)
                if hasattr(os, "chown") and hasattr(os, "geteuid") and os.geteuid() == 0:
                    os.chown(tmp, st.st_uid, st.st_gid)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
    return out
