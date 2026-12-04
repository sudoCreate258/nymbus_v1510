# SPDX-License-Identifier: AGPL-3.0-or-later
"""Owner page for dtom data (027 Part C): /twin/?day=YYYY-MM-DD. Read-only, server-rendered, no script.
Estimated by dtom from the owner's cameras, not a clinical measurement."""
import datetime
import json

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from core.models import PostureSample, TwinMinute
from twin_metrics.dtom import REGIONS, sparkline, summarize_day

from .today import contributor_for

MAX_ROWS = 600  # newest minutes shown as rows (a full day is 1440); the summary covers all of them
REGION_LABELS = {"neck": "Neck", "back": "Back", "shL": "Left shoulder", "shR": "Right shoulder"}


def _fmt(v, digits=1):
    return "–" if v is None else f"{v:.{digits}f}"

EXTRA_KEYS = ("activity", "lower_body", "relief", "free_stretch", "net", "drive")  # 031 Part B, shown when present


def day_minutes(contributor, day):
    tz = contributor.tzinfo
    start = datetime.datetime.combine(day, datetime.time(0), tzinfo=tz)
    return list(TwinMinute.objects.current().filter(contributor=contributor, t_start__gte=start,
                                                    t_start__lt=start + datetime.timedelta(days=1)).order_by("t_start"))


def day_data(contributor, day):
    """The day as JSON-ready data (031 Part B): values as stored, nulls stay null; the page formats them."""
    minutes = day_minutes(contributor, day)
    docs = [m.data for m in minutes]
    rows = []
    for m in minutes[-MAX_ROWS:]:
        d = m.data
        rows.append({"t_start": m.t_start.isoformat(), "time": m.t_start.astimezone(contributor.tzinfo).strftime("%H:%M"),
                     "posture": d.get("posture"), "load_pct_avg": d.get("load_pct_avg"),
                     "blinks_per_min": (d.get("face") or {}).get("blinks_per_min"),
                     "screen_pct": ((d.get("face") or {}).get("looking_pct") or {}).get("screen"),
                     "events": len(d.get("events") or []),
                     "extras": {k: d[k] for k in EXTRA_KEYS if k in d}})
    latest = {}
    for d in docs:  # the newest value of each extra field that dtom sent today
        latest.update({k: d[k] for k in EXTRA_KEYS if k in d})
    return {"day": day.isoformat(), "summary": summarize_day(docs), "rows": rows,
            "hidden_rows": max(0, len(minutes) - MAX_ROWS),
            "spark": {r: sparkline([(d.get("load_pct_avg") or {}).get(r) for d in docs]) for r in REGIONS},
            "extras": latest}


def day_view(contributor, day):
    tz = contributor.tzinfo
    start = datetime.datetime.combine(day, datetime.time(0), tzinfo=tz)
    end = start + datetime.timedelta(days=1)
    minutes = list(TwinMinute.objects.current().filter(contributor=contributor, t_start__gte=start, t_start__lt=end)
                   .order_by("t_start"))
    docs = [m.data for m in minutes]
    s = summarize_day(docs)
    regions = [{"label": REGION_LABELS[r], "avg": _fmt(s["load_avg"][r]), "max": _fmt(s["load_max"][r]),
                "above": s["minutes_above"][r], "fatigue": _fmt(s["fatigue_max"][r], 2),
                "spark": sparkline([(d.get("load_pct_avg") or {}).get(r) for d in docs])} for r in REGIONS]
    rows = []
    for m in minutes[-MAX_ROWS:]:
        d = m.data
        load = d.get("load_pct_avg") or {}
        face = d.get("face") or {}
        posture = d.get("posture") or {}
        rows.append({"t": m.t_start.astimezone(tz).strftime("%H:%M"),
                     "sitting": _fmt(posture.get("sitting_s"), 0), "standing": _fmt(posture.get("standing_s"), 0),
                     "loads": [_fmt(load.get(r)) for r in REGIONS], "blinks": _fmt(face.get("blinks_per_min"), 0),
                     "screen": _fmt((face.get("looking_pct") or {}).get("screen"), 0),
                     "events": len(d.get("events") or [])})
    samples = list(PostureSample.objects.current().filter(contributor=contributor, at__gte=start, at__lt=end)
                   .order_by("at"))
    latest = {}
    for d in docs:
        latest.update({k: d[k] for k in EXTRA_KEYS if k in d})
    extras = [{"key": k, "value": json.dumps(latest[k], sort_keys=True)} for k in EXTRA_KEYS if k in latest]
    from core.models import WearableDay

    night = WearableDay.objects.current().filter(contributor=contributor, date=day).first()
    sleep = None
    if night is not None and night.sleep_total_min is not None:
        sleep = f"{night.sleep_total_min // 60} h {night.sleep_total_min % 60} min"
    return {"day": day, "summary": s, "extras": extras, "night": night, "night_sleep": sleep,
            "sitting": _fmt(s["sitting_min"], 0),
            "blinks": _fmt(s["blinks_per_min"]),
            "screen": _fmt(s["screen_pct"], 0), "regions": regions, "rows": rows,
            "hidden_rows": max(0, len(minutes) - MAX_ROWS), "samples": samples}


@login_required
@require_POST
def erase_page(request):
    """Owner erasure of dtom records (031 Part A). First POST: dry run and a confirm page; second POST with
    confirm=1: delete. Times come from datetime-local inputs, read in the contributor's time zone."""
    from django.contrib import messages
    from django.shortcuts import redirect

    from core.services.erasure import ErasureError, erase

    from .views import _context

    contributor = contributor_for(request.user)
    raw_from, raw_to = request.POST.get("since", ""), request.POST.get("until", "")
    try:
        since = datetime.datetime.fromisoformat(raw_from).replace(tzinfo=contributor.tzinfo)
        until = datetime.datetime.fromisoformat(raw_to).replace(tzinfo=contributor.tzinfo)
        counts = erase(contributor, since, until, confirm=request.POST.get("confirm") == "1")
    except (ValueError, ErasureError) as exc:
        messages.warning(request, f"Nothing deleted: {exc}" if isinstance(exc, ErasureError)
                         else "Nothing deleted: pick a start and an end.")
        return redirect("ui:twin")
    if request.POST.get("confirm") == "1":
        messages.success(request, "Deleted: " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in counts.items())
                         + ". The deletion is logged without its content.")
        return redirect(reverse("ui:twin") + f"?day={since.date().isoformat()}")
    with timezone.override(contributor.tzinfo):
        return render(request, "ui/twin_erase.html", _context(
            contributor, counts=counts, total=sum(counts.values()), since=since, until=until, raw_from=raw_from,
            raw_to=raw_to))


@require_GET
def twin_data(request):
    """GET /twin/data.json?day=YYYY-MM-DD: the day for the page's 30-second refresh. Same login (403 JSON
    when logged out), the instance's contributor only, no-store."""
    from django.http import JsonResponse

    if not request.user.is_authenticated:
        return JsonResponse({"error": "login required"}, status=403)
    contributor = contributor_for(request.user)
    try:
        day = datetime.date.fromisoformat(request.GET.get("day", ""))
    except ValueError:
        day = timezone.now().astimezone(contributor.tzinfo).date()
    resp = JsonResponse({"contributor": contributor.handle, "label": "estimated by dtom, not a clinical measurement",
                         **day_data(contributor, day)})
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
@require_GET
def twin_page(request):
    from .views import _context

    contributor = contributor_for(request.user)
    today = timezone.now().astimezone(contributor.tzinfo).date()
    try:
        day = datetime.date.fromisoformat(request.GET.get("day", ""))
    except ValueError:
        day = today
    with timezone.override(contributor.tzinfo):
        return render(request, "ui/twin.html", _context(
            contributor, v=day_view(contributor, day), prev=day - datetime.timedelta(days=1),
            next=day + datetime.timedelta(days=1), region_labels=[REGION_LABELS[r] for r in REGIONS]))


@login_required
@require_GET
def insights_page(request):
    """GET /twin/insights/?day=YYYY-MM-DD (028 Part C v0): the day against the owner's own baseline per region and
    activity. Read-only; "hypothesis" wording; nothing compared until the baseline has formed."""
    from twin_metrics.insights import WINDOW_DAYS, insights

    from .views import _context

    contributor = contributor_for(request.user)
    tz = contributor.tzinfo
    today = timezone.now().astimezone(tz).date()
    try:
        day = datetime.date.fromisoformat(request.GET.get("day", ""))
    except ValueError:
        day = today
    start = datetime.datetime.combine(day - datetime.timedelta(days=WINDOW_DAYS), datetime.time(0), tzinfo=tz)
    end = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(0), tzinfo=tz)
    docs = [m.data for m in TwinMinute.objects.current().filter(contributor=contributor, t_start__gte=start,
                                                                 t_start__lt=end).order_by("t_start")]
    with timezone.override(tz):
        return render(request, "ui/twin_insights.html", _context(
            contributor, day=day, r=insights(docs, day, tz), prev=day - datetime.timedelta(days=1),
            next=day + datetime.timedelta(days=1)))
