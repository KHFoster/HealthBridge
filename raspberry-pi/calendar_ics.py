#!/usr/bin/env python3
"""Zero-dependency Google Calendar (iCal / .ics) fetcher and parser for Raspberry Pi 3.

Reads one or more private Google Calendar iCal URLs (from `HEALTHBRIDGE_CALENDAR_ICS`
or a local gitignored `calendar_urls.txt` file), expands common recurring rules over
a 7-day window starting today, caches results in memory, and returns clean JSON for
the HealthBridge Calendar view (Button 4).
"""

from __future__ import annotations

import calendar as py_calendar
import hashlib
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - Python <3.9 fallback
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]


WEEKDAY_MAP = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}

# Common Windows -> IANA aliases emitted by Outlook / Microsoft 365 calendar feeds.
WINDOWS_TZ_ALIASES = {
    "Eastern Standard Time": "America/New_York",
    "US Eastern Standard Time": "America/Indiana/Indianapolis",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Pacific Standard Time": "America/Los_Angeles",
    "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Atlantic Standard Time": "America/Halifax",
    "Newfoundland Standard Time": "America/St_Johns",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "E. Europe Standard Time": "Europe/Chisinau",
    "India Standard Time": "Asia/Kolkata",
    "China Standard Time": "Asia/Shanghai",
    "Tokyo Standard Time": "Asia/Tokyo",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "UTC": "UTC",
}

DURATION_RE = re.compile(
    r"^(?P<sign>[+-])?P(?:(?P<weeks>\d+)W)?(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def local_tz() -> tzinfo:
    """Return the host machine's current local timezone info."""
    return datetime.now().astimezone().tzinfo or timezone.utc


def resolve_tz(tzid: str | None) -> tzinfo:
    """Resolve an iCal TZID to a Python tzinfo, falling back cleanly to local time."""
    if not tzid:
        return local_tz()
    cleaned = tzid.strip().strip('"')
    cleaned = WINDOWS_TZ_ALIASES.get(cleaned, cleaned)
    if cleaned.upper() in ("UTC", "GMT", "Z"):
        return timezone.utc
    if ZoneInfo is not None:
        try:
            return ZoneInfo(cleaned)
        except ZoneInfoNotFoundError:
            pass
    return local_tz()


def unescape_ics_text(value: str) -> str:
    """Unescape RFC 5545 text escapes (\\n, \\,, \\;, \\\\)."""
    out: list[str] = []
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            nxt = value[i + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in (",", ";", "\\"):
                out.append(nxt)
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out).strip()


def unfold_ics_lines(raw_text: str) -> list[str]:
    """Unfold RFC 5545 folded lines (CRLF/LF followed by a single space or tab)."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    unfolded: list[str] = []
    for line in normalized.split("\n"):
        if not line:
            continue
        if line[0] in (" ", "\t") and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def parse_ics_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """Split an unfolded iCal property line into (NAME, params, value)."""
    # Split on the first colon that is outside double-quoted parameter values.
    in_quotes = False
    colon_idx = -1
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon_idx = idx
            break
    if colon_idx <= 0:
        return None

    head = line[:colon_idx]
    value = line[colon_idx + 1 :]

    parts = head.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for part in parts[1:]:
        if "=" in part:
            k, v = part.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return name, params, value


def parse_ics_datetime(
    raw_value: str,
    params: dict[str, str],
    target_tz: tzinfo,
) -> tuple[datetime, bool]:
    """Parse an iCal DATE or DATE-TIME value into a timezone-aware local datetime and all_day flag."""
    val = raw_value.strip()
    is_date_only = params.get("VALUE", "").upper() == "DATE" or (
        len(val) == 8 and val.isdigit()
    )
    if is_date_only:
        d = datetime.strptime(val[:8], "%Y%m%d").date()
        return datetime.combine(d, dt_time.min, tzinfo=target_tz), True

    if val.endswith("Z"):
        dt = datetime.strptime(val[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        return dt.astimezone(target_tz), False

    # Floating local time or explicit TZID.
    src_tz = resolve_tz(params.get("TZID")) if "TZID" in params else target_tz
    fmt = "%Y%m%dT%H%M%S" if len(val) >= 15 else "%Y%m%dT%H%M"
    dt = datetime.strptime(val[: 15 if len(val) >= 15 else 13], fmt).replace(tzinfo=src_tz)
    return dt.astimezone(target_tz), False


def parse_ics_duration(raw_value: str) -> timedelta | None:
    """Parse an RFC 5545 DURATION string (e.g., 'PT1H30M', 'P1D')."""
    match = DURATION_RE.match(raw_value.strip())
    if not match:
        return None
    delta = timedelta(
        weeks=int(match.group("weeks") or 0),
        days=int(match.group("days") or 0),
        hours=int(match.group("hours") or 0),
        minutes=int(match.group("minutes") or 0),
        seconds=int(match.group("seconds") or 0),
    )
    return -delta if match.group("sign") == "-" else delta


def parse_rrule(raw_value: str) -> dict[str, str]:
    """Parse an RRULE value ('FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,WE') into uppercase key/value pairs."""
    rule: dict[str, str] = {}
    for token in raw_value.strip().split(";"):
        if "=" in token:
            k, v = token.split("=", 1)
            rule[k.strip().upper()] = v.strip().upper()
    return rule


def _add_months(base: datetime, months: int, target_day: int | None = None) -> datetime:
    """Advance a datetime by `months` calendar months, clamping day-of-month to month length."""
    total_months = (base.year * 12 + (base.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    max_day = py_calendar.monthrange(year, month)[1]
    day = min(target_day or base.day, max_day)
    return base.replace(year=year, month=month, day=day)


def _recurrence_key(dt: datetime, all_day: bool) -> str:
    """Build a stable lookup key for matching EXDATE and RECURRENCE-ID instances."""
    if all_day:
        return dt.date().isoformat()
    return str(int(dt.astimezone(timezone.utc).timestamp()))


@dataclass
class RawEvent:
    """Intermediate representation of a parsed VEVENT before RRULE expansion."""

    uid: str
    summary: str
    location: str
    status: str
    calendar_label: str
    start: datetime
    end: datetime
    all_day: bool
    rrule: dict[str, str] | None
    exdates: set[str]
    recurrence_id_key: str | None


def _parse_vevents(
    ics_text: str,
    calendar_label: str,
    target_tz: tzinfo,
) -> list[RawEvent]:
    """Extract all VEVENT blocks from an .ics document into RawEvent objects."""
    events: list[RawEvent] = []
    in_event = False
    in_subcomponent = False
    props: dict[str, list[tuple[dict[str, str], str]]] = {}

    for line in unfold_ics_lines(ics_text):
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            in_event = True
            in_subcomponent = False
            props = {}
            continue
        if upper == "END:VEVENT":
            if in_event:
                evt = _build_raw_event(props, calendar_label, target_tz)
                if evt is not None:
                    events.append(evt)
            in_event = False
            continue
        if not in_event:
            continue
        # Ignore nested VALARM blocks inside VEVENT so alarm properties don't overwrite event fields.
        if upper.startswith("BEGIN:"):
            in_subcomponent = True
            continue
        if upper.startswith("END:"):
            in_subcomponent = False
            continue
        if in_subcomponent:
            continue

        parsed = parse_ics_line(line)
        if parsed is None:
            continue
        name, params, val = parsed
        props.setdefault(name, []).append((params, val))

    return events


def _build_raw_event(
    props: dict[str, list[tuple[dict[str, str], str]]],
    calendar_label: str,
    target_tz: tzinfo,
) -> RawEvent | None:
    """Convert raw VEVENT property lists into a structured RawEvent."""
    if "DTSTART" not in props:
        return None
    start_params, start_val = props["DTSTART"][0]
    try:
        start_dt, all_day = parse_ics_datetime(start_val, start_params, target_tz)
    except ValueError:
        return None

    end_dt: datetime | None = None
    if "DTEND" in props:
        end_params, end_val = props["DTEND"][0]
        try:
            end_dt, _ = parse_ics_datetime(end_val, end_params, target_tz)
        except ValueError:
            end_dt = None
    elif "DURATION" in props:
        dur = parse_ics_duration(props["DURATION"][0][1])
        if dur is not None:
            end_dt = start_dt + dur

    if end_dt is None or end_dt <= start_dt:
        end_dt = start_dt + (timedelta(days=1) if all_day else timedelta(hours=1))

    # Outlook sometimes marks all-day events with X-MICROSOFT-CDO-ALLDAYEVENT:TRUE
    # alongside midnight-to-midnight DATE-TIME values instead of VALUE=DATE.
    if (
        not all_day
        and "X-MICROSOFT-CDO-ALLDAYEVENT" in props
        and props["X-MICROSOFT-CDO-ALLDAYEVENT"][0][1].strip().upper() == "TRUE"
    ):
        all_day = True

    uid = props["UID"][0][1].strip() if "UID" in props else f"anon-{start_dt.timestamp()}"
    summary = (
        unescape_ics_text(props["SUMMARY"][0][1])
        if "SUMMARY" in props
        else "(No title)"
    )
    location = unescape_ics_text(props["LOCATION"][0][1]) if "LOCATION" in props else ""
    status = props["STATUS"][0][1].strip().upper() if "STATUS" in props else "CONFIRMED"
    rrule = parse_rrule(props["RRULE"][0][1]) if "RRULE" in props else None

    exdates: set[str] = set()
    for ex_params, ex_val in props.get("EXDATE", []):
        for item in ex_val.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                ex_dt, ex_all_day = parse_ics_datetime(item, ex_params, target_tz)
                exdates.add(_recurrence_key(ex_dt, ex_all_day or all_day))
                exdates.add(ex_dt.date().isoformat())
            except ValueError:
                continue

    rec_id_key: str | None = None
    if "RECURRENCE-ID" in props:
        rec_params, rec_val = props["RECURRENCE-ID"][0]
        try:
            rec_dt, rec_all_day = parse_ics_datetime(rec_val, rec_params, target_tz)
            rec_id_key = _recurrence_key(rec_dt, rec_all_day or all_day)
        except ValueError:
            rec_id_key = None

    return RawEvent(
        uid=uid,
        summary=summary or "(No title)",
        location=location,
        status=status,
        calendar_label=calendar_label,
        start=start_dt,
        end=end_dt,
        all_day=all_day,
        rrule=rrule,
        exdates=exdates,
        recurrence_id_key=rec_id_key,
    )


def _expand_event(
    event: RawEvent,
    window_start: datetime,
    window_end: datetime,
    overridden_keys: set[tuple[str, str]],
    target_tz: tzinfo,
) -> list[dict[str, Any]]:
    """Expand a single RawEvent (non-recurring or RRULE) into instances overlapping [window_start, window_end)."""
    if event.status == "CANCELLED":
        return []

    duration = event.end - event.start
    instances: list[datetime] = []

    if not event.rrule:
        if event.end > window_start and event.start < window_end:
            instances.append(event.start)
    else:
        freq = event.rrule.get("FREQ", "")
        try:
            interval = max(1, int(event.rrule.get("INTERVAL", "1")))
        except ValueError:
            interval = 1

        max_count: int | None = None
        if "COUNT" in event.rrule:
            try:
                max_count = max(1, int(event.rrule["COUNT"]))
            except ValueError:
                max_count = None

        until_dt: datetime | None = None
        if "UNTIL" in event.rrule:
            try:
                until_dt, until_all_day = parse_ics_datetime(
                    event.rrule["UNTIL"], {}, target_tz
                )
                if until_all_day:
                    until_dt = until_dt + timedelta(days=1) - timedelta(seconds=1)
            except ValueError:
                until_dt = None

        # Effective upper bound for occurrence start times.
        stop_at = window_end if until_dt is None else min(window_end, until_dt + timedelta(seconds=1))
        earliest_relevant = window_start - duration

        if freq == "DAILY":
            cur = event.start
            produced = 0
            if max_count is None and cur < earliest_relevant:
                days_behind = (earliest_relevant - cur).days
                steps = max(0, days_behind // interval)
                cur = cur + timedelta(days=steps * interval)
            guard = 0
            while cur < stop_at and guard < 5000:
                guard += 1
                produced += 1
                if cur + duration > window_start and cur < window_end:
                    instances.append(cur)
                if max_count is not None and produced >= max_count:
                    break
                cur = cur + timedelta(days=interval)

        elif freq == "WEEKLY":
            byday_raw = event.rrule.get("BYDAY", "")
            weekdays = sorted(
                {
                    WEEKDAY_MAP[tok[-2:]]
                    for tok in byday_raw.split(",")
                    if len(tok) >= 2 and tok[-2:] in WEEKDAY_MAP
                }
            )
            if not weekdays:
                weekdays = [event.start.weekday()]

            # Anchor to Monday of the event's start week.
            week_monday = event.start - timedelta(days=event.start.weekday())
            if max_count is None and week_monday < earliest_relevant - timedelta(days=7):
                weeks_behind = (earliest_relevant - week_monday).days // 7
                week_steps = max(0, (weeks_behind // interval) - 1)
                week_monday = week_monday + timedelta(weeks=week_steps * interval)

            produced = 0
            guard = 0
            while week_monday < stop_at and guard < 2000:
                guard += 1
                for wd in weekdays:
                    cand = week_monday + timedelta(days=wd)
                    if cand < event.start:
                        continue
                    if cand >= stop_at:
                        break
                    produced += 1
                    if cand + duration > window_start and cand < window_end:
                        instances.append(cand)
                    if max_count is not None and produced >= max_count:
                        break
                if max_count is not None and produced >= max_count:
                    break
                week_monday = week_monday + timedelta(weeks=interval)

        elif freq == "MONTHLY":
            target_day: int | None = None
            if "BYMONTHDAY" in event.rrule:
                try:
                    d_val = int(event.rrule["BYMONTHDAY"].split(",")[0])
                    if d_val > 0:
                        target_day = d_val
                except ValueError:
                    target_day = None

            # Support ordinal BYDAY rules common in Outlook/Google (e.g. "2TU", "-1FR").
            monthly_byday: tuple[int, int] | None = None
            if "BYDAY" in event.rrule and target_day is None:
                tok = event.rrule["BYDAY"].split(",")[0].strip()
                m_byday = re.match(r"^([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)$", tok)
                if m_byday:
                    ordinal = int(m_byday.group(1)) if m_byday.group(1) else 1
                    monthly_byday = (ordinal, WEEKDAY_MAP[m_byday.group(2)])

            def _monthly_candidate(month_base: datetime) -> datetime | None:
                if monthly_byday is None:
                    return month_base
                ordinal, wd = monthly_byday
                max_day = py_calendar.monthrange(month_base.year, month_base.month)[1]
                matching_days = [
                    d
                    for d in range(1, max_day + 1)
                    if date(month_base.year, month_base.month, d).weekday() == wd
                ]
                if not matching_days:
                    return None
                idx = ordinal - 1 if ordinal > 0 else len(matching_days) + ordinal
                if idx < 0 or idx >= len(matching_days):
                    return None
                return month_base.replace(day=matching_days[idx])

            cur = event.start
            produced = 0
            if max_count is None and cur < earliest_relevant:
                months_behind = (earliest_relevant.year - cur.year) * 12 + (
                    earliest_relevant.month - cur.month
                )
                steps = max(0, (months_behind // interval) - 1)
                cur = _add_months(cur, steps * interval, target_day)

            guard = 0
            while cur < stop_at and guard < 1200:
                guard += 1
                cand = _monthly_candidate(cur)
                if cand is not None and cand >= event.start and cand < stop_at:
                    produced += 1
                    if cand + duration > window_start and cand < window_end:
                        instances.append(cand)
                    if max_count is not None and produced >= max_count:
                        break
                cur = _add_months(cur, interval, target_day)

        elif freq == "YEARLY":
            cur = event.start
            produced = 0
            if max_count is None and cur < earliest_relevant:
                years_behind = earliest_relevant.year - cur.year
                steps = max(0, (years_behind // interval) - 1)
                cur = _add_months(cur, steps * interval * 12)

            guard = 0
            while cur < stop_at and guard < 200:
                guard += 1
                produced += 1
                if cur + duration > window_start and cur < window_end:
                    instances.append(cur)
                if max_count is not None and produced >= max_count:
                    break
                cur = _add_months(cur, interval * 12)

    results: list[dict[str, Any]] = []
    for inst_start in instances:
        key = _recurrence_key(inst_start, event.all_day)
        if key in event.exdates or inst_start.date().isoformat() in event.exdates:
            continue
        if event.rrule and (event.uid, key) in overridden_keys:
            continue
        inst_end = inst_start + duration
        results.append(
            {
                "id": f"{event.uid}:{key}",
                "title": event.summary,
                "location": event.location,
                "calendar": event.calendar_label,
                "allDay": event.all_day,
                "start": inst_start.isoformat(),
                "end": inst_end.isoformat(),
                "_start_dt": inst_start,
                "_end_dt": inst_end,
            }
        )
    return results


def parse_ics_to_window(
    ics_sources: list[tuple[str, str]],
    now: datetime | None = None,
    days: int = 7,
) -> dict[str, Any]:
    """Parse one or more `(label, ics_text)` feeds and bucket events into today + 7-day week."""
    current = now if now is not None else datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.replace(tzinfo=local_tz())
    tz = current.tzinfo or local_tz()

    today_date = current.date()
    window_start = datetime.combine(today_date, dt_time.min, tzinfo=tz)
    window_end = window_start + timedelta(days=max(1, days))

    all_instances: list[dict[str, Any]] = []
    for label, ics_text in ics_sources:
        raw_events = _parse_vevents(ics_text, label, tz)
        overridden_keys = {
            (ev.uid, ev.recurrence_id_key)
            for ev in raw_events
            if ev.recurrence_id_key is not None
        }
        for ev in raw_events:
            all_instances.extend(
                _expand_event(ev, window_start, window_end, overridden_keys, tz)
            )

    return _bucket_instances(all_instances, today_date, days, tz)


def _bucket_instances(
    instances: list[dict[str, Any]],
    today_date: date,
    days: int,
    tz: tzinfo,
) -> dict[str, Any]:
    """Organize expanded event instances into `today` and `week` day buckets."""
    week_days: list[dict[str, Any]] = []

    for offset in range(days):
        day = today_date + timedelta(days=offset)
        day_start = datetime.combine(day, dt_time.min, tzinfo=tz)
        day_end = day_start + timedelta(days=1)

        day_events: list[dict[str, Any]] = []
        for inst in instances:
            st: datetime = inst["_start_dt"]
            en: datetime = inst["_end_dt"]
            if inst["allDay"]:
                if st.date() <= day < en.date():
                    day_events.append(_public_event(inst))
            else:
                if en > day_start and st < day_end:
                    day_events.append(_public_event(inst))

        # Sort all-day events first, then chronologically by start time and title.
        day_events.sort(key=lambda e: (0 if e["allDay"] else 1, e["start"], e["title"].lower()))
        week_days.append(
            {
                "date": day.isoformat(),
                "weekday": day.strftime("%a"),
                "weekdayLong": day.strftime("%A"),
                "monthShort": day.strftime("%b"),
                "dayNum": day.day,
                "isToday": offset == 0,
                "events": day_events,
            }
        )

    return {
        "todayDate": today_date.isoformat(),
        "today": week_days[0]["events"] if week_days else [],
        "week": week_days,
    }


def _public_event(inst: dict[str, Any]) -> dict[str, Any]:
    """Strip private datetime sorting fields before JSON serialization."""
    return {
        "id": inst["id"],
        "title": inst["title"],
        "location": inst["location"],
        "calendar": inst["calendar"],
        "allDay": inst["allDay"],
        "start": inst["start"],
        "end": inst["end"],
    }


def build_demo_calendar(now: datetime | None = None, days: int = 7) -> dict[str, Any]:
    """Generate realistic local preview events when testing the Calendar UI without a live feed."""
    current = now if now is not None else datetime.now().astimezone()
    tz = current.tzinfo or local_tz()
    today = current.date()

    def _ev(
        day_offset: int,
        title: str,
        start_hm: tuple[int, int] | None = None,
        duration_min: int = 60,
        location: str = "",
        cal: str = "Personal",
    ) -> dict[str, Any]:
        d = today + timedelta(days=day_offset)
        if start_hm is None:
            st = datetime.combine(d, dt_time.min, tzinfo=tz)
            en = st + timedelta(days=1)
            all_day = True
        else:
            st = datetime.combine(d, dt_time(start_hm[0], start_hm[1]), tzinfo=tz)
            en = st + timedelta(minutes=duration_min)
            all_day = False
        return {
            "id": f"demo-{day_offset}-{title}",
            "title": title,
            "location": location,
            "calendar": cal,
            "allDay": all_day,
            "start": st.isoformat(),
            "end": en.isoformat(),
            "_start_dt": st,
            "_end_dt": en,
        }

    # Include an event around the current hour so the live "NOW" highlight can be seen in demo mode,
    # and enough timed items on day 0 to demonstrate Today's Schedule overflow auto-scroll.
    cur_hour = max(8, min(20, current.hour))
    sample = [
        _ev(0, "HealthBridge Enclosure Print", None, cal="Projects"),
        _ev(0, "Morning Run — 5K", (7, 30), 45, "Neighborhood Trail"),
        _ev(0, "Standup & Sprint Sync", (10, 0), 30, "Meet", "Work"),
        _ev(0, "Desk Build & Switch Wiring", (cur_hour, 0), 90, "Workshop"),
        _ev(0, "Hardware Parts Check", (15, 30), 30, "Workbench"),
        _ev(0, "Grocery Pickup", (17, 30), 30, "Market Street"),
        _ev(0, "Dinner with Family", (19, 0), 90, "Home"),
        _ev(0, "Evening Stretch & Mobility", (21, 0), 30, "Living Room"),
        _ev(1, "Design Review", (9, 30), 60, "Conference Room B", "Work"),
        _ev(1, "Gym — Push Day", (17, 30), 60, "Fitness Center"),
        _ev(2, "Dentist Cleaning", (10, 0), 60, "Downtown Dental"),
        _ev(2, "Team Standup", (13, 30), 30, "Meet", "Work"),
        _ev(2, "Evening Walk", (18, 15), 45, "Park Loop"),
        _ev(3, "3D Print Keycaps Check", (11, 0), 30, "Workshop"),
        _ev(4, "New Year's Day", None, cal="Holidays"),
        _ev(4, "Brunch with Friends", (11, 0), 90, "Roastery Cafe"),
        _ev(5, "Weekly Planning & Meal Prep", (10, 0), 60, "Home"),
        _ev(5, "Long Trail Hike", (14, 0), 120, "Ridge Trail"),
        _ev(6, "Coffee & Reading", (9, 0), 60, "Home"),
    ]
    bucketed = _bucket_instances(sample, today, days, tz)
    return {
        "configured": True,
        "demo": True,
        "calendarCount": 2,
        "lastFetchedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "error": None,
        **bucketed,
    }


def normalize_ics_url(raw_url: str) -> str | None:
    """Validate and normalize an iCal URL (converting `webcal://` to `https://`)."""
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    if cleaned.lower().startswith("webcal://"):
        cleaned = "https://" + cleaned[9:]
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return cleaned


def calendar_source_id(url: str) -> str:
    """Return a deterministic short hash ID for a calendar URL without exposing secret tokens."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def detect_calendar_provider(url: str) -> str:
    """Infer a friendly provider name from an iCal URL's hostname."""
    host = (urlparse(url).hostname or "").lower()
    if "google.com" in host or "googleusercontent.com" in host:
        return "Google Calendar"
    if "outlook." in host or "office365.com" in host or "office.com" in host or "live.com" in host:
        return "Outlook / Microsoft 365"
    if "icloud.com" in host or "apple.com" in host:
        return "Apple iCloud"
    return "iCal Feed"


def mask_calendar_url(url: str) -> str:
    """Return a redacted URL preview (scheme + host + final filename) safe to display in UI."""
    parsed = urlparse(url)
    host = parsed.netloc or "calendar"
    parts = [p for p in parsed.path.split("/") if p]
    tail = parts[-1] if parts else "feed.ics"
    if len(tail) > 28:
        tail = tail[:12] + "…" + tail[-10:]
    return f"{parsed.scheme}://{host}/…/{tail}"


def _parse_source_entries(raw_entries: list[str], removable: bool) -> list[dict[str, Any]]:
    """Parse `Label=URL` or bare `URL` lines into structured source metadata dicts."""
    parsed: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_entries, start=1):
        if "=" in entry and not entry.lower().startswith(("http://", "https://", "webcal://")):
            label, raw_url = entry.split("=", 1)
            label = label.strip()
        else:
            label = ""
            raw_url = entry
        url = normalize_ics_url(raw_url)
        if not url:
            continue
        provider = detect_calendar_provider(url)
        final_label = label or (provider if len(raw_entries) == 1 else f"{provider} {idx}")
        parsed.append(
            {
                "id": calendar_source_id(url),
                "label": final_label,
                "url": url,
                "provider": provider,
                "urlPreview": mask_calendar_url(url),
                "removable": removable,
            }
        )
    return parsed


def load_calendar_source_records(
    env_value: str | None = None,
    config_file: Path | None = None,
) -> list[dict[str, Any]]:
    """Load merged calendar source records from `HEALTHBRIDGE_CALENDAR_ICS` and `calendar_urls.txt`."""
    env_entries: list[str] = []
    env_str = (
        env_value
        if env_value is not None
        else os.environ.get("HEALTHBRIDGE_CALENDAR_ICS", "")
    ).strip()
    if env_str:
        for chunk in re.split(r"[\n,]+", env_str):
            chunk = chunk.strip()
            if chunk:
                env_entries.append(chunk)

    file_entries: list[str] = []
    if config_file is not None and config_file.is_file():
        try:
            for line in config_file.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    file_entries.append(stripped)
        except OSError:
            pass

    seen_ids: set[str] = set()
    merged: list[dict[str, Any]] = []
    for rec in _parse_source_entries(env_entries, removable=False) + _parse_source_entries(
        file_entries, removable=True
    ):
        if rec["id"] in seen_ids:
            continue
        seen_ids.add(rec["id"])
        merged.append(rec)
    return merged


def load_calendar_sources(
    env_value: str | None = None,
    config_file: Path | None = None,
) -> list[tuple[str, str]]:
    """Load `(label, url)` pairs from `HEALTHBRIDGE_CALENDAR_ICS` and `calendar_urls.txt`."""
    return [
        (rec["label"], rec["url"])
        for rec in load_calendar_source_records(env_value=env_value, config_file=config_file)
    ]


class CalendarClient:
    """Thread-safe caching iCal (.ics) client supporting Google, Outlook, and Apple feeds."""

    def __init__(
        self,
        config_file: Path | None = None,
        env_value: str | None = None,
        refresh_seconds: int = 300,
        timeout_seconds: int = 10,
    ) -> None:
        """Initialize the caching iCal client with feed file path, refresh TTL, and HTTP timeout."""
        self.config_file = config_file
        self.env_value = env_value
        self.refresh_seconds = max(30, refresh_seconds)
        self.timeout_seconds = max(3, timeout_seconds)
        self._lock = threading.Lock()
        self._cached_payload: dict[str, Any] | None = None
        self._cached_at_monotonic: float = 0.0
        self._cached_day: date | None = None

    def is_configured(self) -> bool:
        """Return True if at least one iCal URL is configured via env var or config file."""
        return len(load_calendar_sources(self.env_value, self.config_file)) > 0

    def invalidate_cache(self) -> None:
        """Clear cached events so the next dashboard poll fetches fresh .ics data immediately."""
        with self._lock:
            self._cached_payload = None
            self._cached_at_monotonic = 0.0
            self._cached_day = None

    def list_sources(self) -> list[dict[str, Any]]:
        """Return sanitized calendar source metadata safe to display in the Android app."""
        with self._lock:
            records = load_calendar_source_records(self.env_value, self.config_file)
        return [
            {
                "id": rec["id"],
                "label": rec["label"],
                "provider": rec["provider"],
                "urlPreview": rec["urlPreview"],
                "removable": rec["removable"],
            }
            for rec in records
        ]

    def _read_file_records_locked(self) -> list[dict[str, Any]]:
        """Read only file-backed calendar entries (caller must hold self._lock)."""
        if self.config_file is None or not self.config_file.is_file():
            return []
        try:
            lines = [
                line.strip()
                for line in self.config_file.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
        except OSError:
            return []
        return _parse_source_entries(lines, removable=True)

    def _write_file_records_locked(self, records: list[dict[str, Any]]) -> None:
        """Persist file-backed calendar entries to `calendar_urls.txt` (caller holds self._lock)."""
        if self.config_file is None:
            raise ValueError("Calendar config file is not configured on this server.")
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# HealthBridge calendar feeds (managed via Android app or edited manually; gitignored)",
            "# Format: Label=https://.../calendar.ics",
        ]
        for rec in records:
            safe_label = rec["label"].replace("\n", " ").replace("\r", " ").replace("=", "-").strip()
            lines.append(f"{safe_label}={rec['url']}" if safe_label else rec["url"])
        self.config_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def add_source(self, label: str, raw_url: str) -> list[dict[str, Any]]:
        """Validate and add (or relabel) a calendar `.ics` URL in `calendar_urls.txt`."""
        url = normalize_ics_url(raw_url)
        if not url:
            raise ValueError("Enter a valid http://, https://, or webcal:// calendar URL.")
        clean_label = (
            label.replace("\n", " ").replace("\r", " ").replace("=", "-").strip()
            or detect_calendar_provider(url)
        )
        new_id = calendar_source_id(url)

        with self._lock:
            existing = self._read_file_records_locked()
            updated = [rec for rec in existing if rec["id"] != new_id]
            updated.append(
                {
                    "id": new_id,
                    "label": clean_label,
                    "url": url,
                    "provider": detect_calendar_provider(url),
                    "urlPreview": mask_calendar_url(url),
                    "removable": True,
                }
            )
            self._write_file_records_locked(updated)
            self._cached_payload = None
            self._cached_at_monotonic = 0.0
            self._cached_day = None
        return self.list_sources()

    def remove_source(self, source_id: str) -> tuple[bool, list[dict[str, Any]]]:
        """Remove a file-backed calendar feed by its short hash ID."""
        target = source_id.strip().lower()
        with self._lock:
            existing = self._read_file_records_locked()
            remaining = [rec for rec in existing if rec["id"] != target]
            removed = len(remaining) != len(existing)
            if removed:
                self._write_file_records_locked(remaining)
                self._cached_payload = None
                self._cached_at_monotonic = 0.0
                self._cached_day = None
        return removed, self.list_sources()

    def get_calendar_data(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return today + 7-day calendar events, refreshing the upstream .ics feed when stale."""
        sources = load_calendar_sources(self.env_value, self.config_file)
        today = datetime.now().astimezone().date()

        if not sources:
            return {
                "configured": False,
                "demo": False,
                "calendarCount": 0,
                "lastFetchedAt": None,
                "error": None,
                "todayDate": today.isoformat(),
                "today": [],
                "week": [],
            }

        with self._lock:
            now_mono = time.monotonic()
            cache_valid = (
                not force_refresh
                and self._cached_payload is not None
                and self._cached_day == today
                and (now_mono - self._cached_at_monotonic) < self.refresh_seconds
            )
            if cache_valid and self._cached_payload is not None:
                return self._cached_payload

        fetched: list[tuple[str, str]] = []
        errors: list[str] = []
        for label, url in sources:
            try:
                req = Request(url, headers={"User-Agent": "HealthBridge-Pi/1.0"})
                with urlopen(req, timeout=self.timeout_seconds) as resp:
                    raw_bytes = resp.read(5 * 1024 * 1024)
                fetched.append((label, raw_bytes.decode("utf-8", errors="replace")))
            except (URLError, OSError, TimeoutError) as exc:
                # Never include the secret iCal URL in error messages or logs.
                errors.append(f"{label}: {type(exc).__name__}")

        if not fetched:
            with self._lock:
                if self._cached_payload is not None:
                    # Serve stale cached events with a non-fatal warning if the network blipped.
                    stale = dict(self._cached_payload)
                    stale["error"] = f"Refresh failed ({'; '.join(errors)})"
                    return stale
            return {
                "configured": True,
                "demo": False,
                "calendarCount": len(sources),
                "lastFetchedAt": None,
                "error": f"Could not fetch calendar ({'; '.join(errors)})",
                "todayDate": today.isoformat(),
                "today": [],
                "week": [],
            }

        bucketed = parse_ics_to_window(fetched, now=datetime.now().astimezone(), days=7)
        result = {
            "configured": True,
            "demo": False,
            "calendarCount": len(fetched),
            "lastFetchedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "error": f"Partial fetch error ({'; '.join(errors)})" if errors else None,
            **bucketed,
        }
        with self._lock:
            self._cached_payload = result
            self._cached_at_monotonic = time.monotonic()
            self._cached_day = today
        return result
