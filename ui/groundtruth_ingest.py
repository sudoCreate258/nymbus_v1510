# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sit/stand ground truth (bug 12): POST /api/twin/groundtruth — one nymbus.ground_truth.v1 tap from the dtom page.

Same rules as the minute ingest (ui/twin_ingest.py): browser requests only from dtom itself (127.0.0.1:8765 or
localhost:8765, CORS for exactly those), X-Nymbus-Token = DTOM_INGEST_TOKEN (constant-time compare; unset = 503),
at most 4 KB of application/json, no cookies. 201 created, 200 duplicate (resend), 409 a different label is stored
for the same time, 400 invalid. Stored as GroundTruthEvent records of TWIN_CONTRIBUTOR; minutes are never touched.
"""
import hmac
import json
import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt

from core.models import Contributor
from core.services.groundtruth import store_event
from twin_metrics.groundtruth import GroundTruthError

from .twin_ingest import ALLOWED_ORIGINS, _cors, _reply

log = logging.getLogger("dtom")
MAX_BYTES = 4 * 1024


@csrf_exempt
def groundtruth(request):
    origin = request.headers.get("Origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        return _reply(403, None, error="origin not allowed")
    if request.method == "OPTIONS":
        resp = _cors(HttpResponse(status=204), origin)
        resp["Access-Control-Allow-Methods"] = "POST"
        resp["Access-Control-Allow-Headers"] = "Content-Type, X-Nymbus-Token"
        resp["Access-Control-Max-Age"] = "600"
        return resp
    if request.method != "POST":
        return _reply(405, origin, error="POST only")
    expected = getattr(settings, "DTOM_INGEST_TOKEN", "")
    if not expected:
        return _reply(503, origin, error="ingest is off (DTOM_INGEST_TOKEN is not set)")
    if not hmac.compare_digest(request.headers.get("X-Nymbus-Token", "").encode(), expected.encode()):
        log.warning("ground truth ingest: bad token from %s", origin or "no origin")
        return _reply(401, origin, error="bad token")
    try:
        declared = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        declared = 0
    body = request.read(MAX_BYTES + 1) if declared <= MAX_BYTES else b""
    if declared > MAX_BYTES or len(body) > MAX_BYTES:
        return _reply(413, origin, error=f"at most {MAX_BYTES} bytes")
    if request.content_type != "application/json":
        return _reply(415, origin, error="Content-Type must be application/json")
    try:
        doc = json.loads(body)
    except ValueError:
        return _reply(400, origin, error="not JSON")
    try:
        who = Contributor.objects.get(handle=settings.TWIN_CONTRIBUTOR)
    except Contributor.DoesNotExist:
        return _reply(503, origin, error="the contributor of this instance does not exist")
    try:
        outcome, cid = store_event(doc, who)
    except GroundTruthError as exc:
        return _reply(400, origin, error=str(exc))
    except ValidationError as exc:
        return _reply(400, origin, error=" ".join(exc.messages))
    if outcome == "conflict":
        return _reply(409, origin, error="a different label is already stored for this time", cid=cid)
    return _reply(201 if outcome == "created" else 200, origin, outcome=outcome, cid=cid)
