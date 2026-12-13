# SPDX-License-Identifier: AGPL-3.0-or-later
"""Foundation v1: "Delete my data" (dtom erasure) end to end on synthetic data.

Seed the synthetic export, make export copies (data/mcp-style), dry run, erase, then prove what is gone: database
rows of the erased kinds, the records in the export copies and in a new export. Records of other kinds stay. One
known miss is pinned below as a strict xfail until the owner decides the fix (it needs a trigger change)."""
import json
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from core.models import (ChessGame, Contributor, DailySnapshot, Erasure, GroundTruthEvent, PostureSample, Supersession,
                         TwinCapture, TwinMinute)
from core.services.groundtruth import store_event
from ledger.verify import verify

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "twin_export.SYNTHETIC.jsonl"
WINDOW = ["--since", "2000-01-01T00:00Z", "--until", "2100-01-01T00:00Z"]
DTOM = {"twin_minute", "posture_sample", "twin_capture", "ground_truth_event"}
# bug 12 (#88): synthetic sit/stand taps, erasable like the other dtom kinds
TAPS = [("sit", "2026-01-05T09:00:00+00:00"), ("stand", "2026-01-05T09:30:00+00:00"), ("off", "2026-01-05T10:00:00+00:00")]
pytestmark = pytest.mark.django_db


def lines_of(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


@pytest.fixture
def seeded(settings, tmp_path):
    settings.TWIN_CONTRIBUTOR = "synthetic"
    call_command("import_my_data", str(FIXTURE), stdout=StringIO())
    who = Contributor.objects.get(handle="synthetic")
    for label, at in TAPS:
        assert store_event({"schema": "nymbus.ground_truth.v1", "source": "dtom", "label": label, "at": at}, who)[0] == "created"
    copies = tmp_path / "mcp"
    copies.mkdir()
    call_command("export_mcp_snapshot", "--out", str(copies / "scratch.jsonl"), stderr=StringIO())
    (copies / "main.jsonl").write_text((copies / "scratch.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    (copies / "notes.txt").write_text("not an export", encoding="utf-8")
    erased = {i["cid"] for i in lines_of(copies / "scratch.jsonl") if i.get("type") == "record" and i["kind"] in DTOM}
    assert sum(1 for i in lines_of(copies / "scratch.jsonl") if i.get("kind") == "ground_truth_event") == len(TAPS)
    return {"copies": copies, "erased": erased, "who": who}


def erase(copies, *extra):
    out = StringIO()
    call_command("erase_dtom", *WINDOW, "--exports-dir", str(copies), *extra, stdout=out)
    return out.getvalue()


def test_dry_run_lists_the_copies_and_changes_nothing(seeded):
    before = (seeded["copies"] / "scratch.jsonl").read_text(encoding="utf-8")
    text = erase(seeded["copies"])
    assert "DRY RUN" in text and "main.jsonl (60 lines)" in text and "scratch.jsonl (60 lines)" in text
    assert TwinMinute.objects.count() == 52 and (seeded["copies"] / "scratch.jsonl").read_text(encoding="utf-8") == before


def test_erasure_leaves_nothing_of_the_erased_kinds(seeded):
    who, copies, erased = seeded["who"], seeded["copies"], seeded["erased"]
    (copies / "main.jsonl").chmod(0o600)
    text = erase(copies, "--yes")
    assert "52 twin_minute, 0 posture_sample, 4 twin_capture, 3 ground_truth_event" in text and "Not touched: encrypted backup sets" in text
    # database rows
    assert not TwinMinute.objects.exists() and not PostureSample.objects.exists() and not TwinCapture.objects.exists()
    assert not GroundTruthEvent.objects.exists()
    assert dict(Erasure.objects.filter(contributor=who).values_list("kind", "count")) == {
        "twin_minute": 52, "posture_sample": 0, "twin_capture": 4, "ground_truth_event": 3}
    # other kinds untouched, the ledger still verifies
    assert ChessGame.objects.filter(contributor=who).count() == 13 and DailySnapshot.objects.count() == 7
    assert verify(who)[0] == []
    # export copies: no erased record, no correction naming one; other lines kept; mode kept; other files untouched
    for name in ("scratch.jsonl", "main.jsonl"):
        items = lines_of(copies / name)
        assert not any(i.get("cid") in erased or i.get("old_cid") in erased or i.get("new_cid") in erased for i in items)
        assert sum(1 for i in items if i.get("kind") == "chess_game") == 13 and items[0]["type"] == "export"
    assert oct((copies / "main.jsonl").stat().st_mode & 0o777) == "0o600"
    assert (copies / "notes.txt").read_text(encoding="utf-8") == "not an export"
    assert not list(copies.glob(".scrub-*"))
    # a new export holds no erased record
    call_command("export_mcp_snapshot", "--out", str(copies / "after.jsonl"), stderr=StringIO())
    assert not any(i.get("type") == "record" and i["kind"] in DTOM for i in lines_of(copies / "after.jsonl"))


@pytest.mark.xfail(strict=True, reason="Known miss (8 Dec 2026): erasure keeps corrections (core_supersession rows) "
                   "that name erased records, so the next export carries them and import_my_data refuses it. Fix "
                   "needs the erasure trigger exception extended to core_supersession: owner decision pending.")
def test_no_correction_names_an_erased_record(seeded):
    erase(seeded["copies"], "--yes")
    live = set()
    for model in (TwinMinute, PostureSample, TwinCapture, GroundTruthEvent):
        live |= set(model.objects.values_list("cid", flat=True))
    assert not any(s.old_cid in seeded["erased"] or s.new_cid in seeded["erased"] for s in Supersession.objects.all())
