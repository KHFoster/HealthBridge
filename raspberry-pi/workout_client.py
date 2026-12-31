#!/usr/bin/env python3
"""Zero-dependency Google Sheets workout plan fetcher and parser for Raspberry Pi 3.

Supports calendar-grid workout spreadsheets (7-day horizontal Monday–Sunday blocks with
optional Cardio, Lift/Details/Volume Complete, Weight, and top-of-sheet Big Three summary)
as well as standard Google Sheets share/publish CSV URLs:
- Pure Python 3 standard library (`csv`, `urllib.request`, `json`, `re`, `datetime`)
- Automatically normalizes Google Sheets `/edit`, `/pubhtml`, or `/pub` links into CSV exports
- Parses ~4,000-row sheets quickly and retains only the active rolling window in RAM
- Persists configuration to gitignored `workout_config.json` without exposing raw secret URLs
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen

DEFAULT_WORKOUT_REFRESH_SEC = 600
MAX_CSV_BYTES = 8 * 1024 * 1024  # 8 MB safety guard for Raspberry Pi 3 RAM

WEEKDAY_NAMES = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
WEEKDAY_LABELS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
WEEKDAY_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_DATE_MDY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")
_DATE_ISO_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_SHEET_EDIT_RE = re.compile(r"^/spreadsheets/d/([A-Za-z0-9_-]+)(?:/.*)?$")
_NUMBER_WEIGHT_RE = re.compile(r"^\d{2,3}(?:\.\d+)?(?:\s*(?:lbs?|kg))?$", re.IGNORECASE)


def _utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string ending in 'Z'."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_google_sheets_csv_url(raw_url: str) -> str:
    """Validate and normalize a Google Sheets link (or direct CSV URL) to a CSV export URL."""
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Spreadsheet URL cannot be empty.")

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Spreadsheet URL must start with http:// or https://.")

    host = parsed.netloc.lower()
    if "docs.google.com" not in host:
        return url

    # Published-to-web URL: /spreadsheets/d/e/<PUB_ID>/pub or /pubhtml
    if "/spreadsheets/d/e/" in parsed.path:
        new_path = re.sub(r"/pubhtml$", "/pub", parsed.path)
        if not new_path.endswith("/pub"):
            new_path = new_path.rstrip("/") + "/pub"
        params = parse_qs(parsed.query, keep_blank_values=False)
        flat: dict[str, str] = {k: v[-1] for k, v in params.items() if v}
        flat["output"] = "csv"
        if "gid" in flat and "single" not in flat:
            flat["single"] = "true"
        return urlunparse(("https", parsed.netloc, new_path, "", urlencode(flat), ""))

    # Standard share/edit URL: /spreadsheets/d/<SHEET_ID>/edit#gid=123
    match = _SHEET_EDIT_RE.match(parsed.path)
    if match:
        sheet_id = match.group(1)
        params = parse_qs(parsed.query, keep_blank_values=False)
        gid: str | None = None
        if "gid" in params and params["gid"]:
            gid = params["gid"][-1]
        elif parsed.fragment:
            frag_match = re.search(r"gid=(\d+)", parsed.fragment)
            if frag_match:
                gid = frag_match.group(1)

        export_params: dict[str, str] = {"format": "csv"}
        if gid is not None:
            export_params["gid"] = gid
        return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?{urlencode(export_params)}"

    return url


def parse_sheet_date(value: str) -> date | None:
    """Parse M/D/YYYY, M/D/YY, or YYYY-MM-DD date strings emitted by Google Sheets CSV exports."""
    text = (value or "").strip()
    if not text:
        return None

    m = _DATE_MDY_RE.match(text)
    if m:
        month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None

    m_iso = _DATE_ISO_RE.match(text)
    if m_iso:
        year, month, day = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return date(year, month, day)
        except ValueError:
            return None

    return None


def _parse_float(value: str) -> float | None:
    """Parse a spreadsheet numeric cell (stripping commas) into `float`, or `None` if blank."""
    text = (value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _cell(row: list[str], idx: int) -> str:
    """Safely read and strip cell `idx` from a CSV row, returning `""` if out of bounds."""
    if idx < 0 or idx >= len(row):
        return ""
    return row[idx].strip()


def _infer_workout_focus(lifts: list[dict[str, Any]], cardio: list[dict[str, Any]]) -> str:
    """Derive a concise focus badge (Push, Pull, Legs, Upper, Full Body, Cardio) from exercises."""
    if not lifts and cardio:
        first_cardio = str(cardio[0].get("exercise") or "").strip()
        return first_cardio if first_cardio else "Cardio"
    if not lifts:
        return "Rest Day"

    names = " ".join(str(item.get("name") or "").lower() for item in lifts)
    has_push = any(
        kw in names
        for kw in ("bench", "fly", "press", "ohp", "dip", "skullcrusher", "tricep", "chest", "push")
    )
    has_pull = any(
        kw in names
        for kw in ("deadlift", "lat pull", "pullup", "pull-up", "row", "curl", "bicep", "chin", "face pull")
    )
    has_legs = any(
        kw in names
        for kw in ("squat", "leg ", "ham", "quad", "calf", "hip thrust", "goodmorning", "good morning", "lunge", "adductor", "abductor")
    )
    has_shoulders = any(kw in names for kw in ("side raise", "front raise", "lateral", "delt", "shoulder"))

    categories = sum([has_push, has_pull, has_legs])
    if categories >= 3:
        return "Full Body"
    if has_legs and not has_push and not has_pull:
        return "Lower / Legs"
    if has_push and not has_pull and not has_legs:
        return "Push / Upper"
    if has_pull and not has_push and not has_legs:
        return "Pull & Arms" if "curl" in names or has_shoulders else "Pull / Back"
    if has_pull and has_legs and not has_push:
        return "Posterior & Legs"
    if has_push and has_pull and not has_legs:
        return "Upper Body"
    if has_shoulders and not (has_push or has_pull or has_legs):
        return "Shoulders & Arms"
    return "Strength"


def _parse_big_three_summary(rows: list[list[str]]) -> dict[str, Any] | None:
    """Extract optional 'The Big Three - Current' and 'The Big Three - Goals' from frozen top rows."""
    scan_rows = rows[:12]
    current_col: int | None = None
    goals_col: int | None = None
    header_row_idx: int | None = None

    for r_idx, row in enumerate(scan_rows):
        for c_idx, raw in enumerate(row):
            low = raw.strip().lower()
            if "big three" in low and "current" in low:
                current_col = c_idx
                header_row_idx = r_idx
            elif "big three" in low and "goal" in low:
                goals_col = c_idx
                if header_row_idx is None:
                    header_row_idx = r_idx

    if current_col is None and goals_col is None:
        return None

    def _read_table(start_col: int | None) -> dict[str, dict[str, Any]]:
        if start_col is None or header_row_idx is None:
            return {}
        # Anchor to the "Lift" column in the sub-header row (handles centered/offset merged banners).
        lift_col = start_col
        sub_row_idx = header_row_idx + 1
        if sub_row_idx < len(scan_rows):
            for offset in (0, -1, 1):
                cand = start_col + offset
                if cand >= 0 and _cell(scan_rows[sub_row_idx], cand).lower() == "lift":
                    lift_col = cand
                    break

        out: dict[str, dict[str, Any]] = {}
        # Expect column sub-header row right below banner: Lift | Weight | BW | Strength Ratio
        for r_idx in range(header_row_idx + 1, min(len(scan_rows), header_row_idx + 8)):
            row = scan_rows[r_idx]
            label = _cell(row, lift_col)
            low = label.lower()
            if low in ("", "lift"):
                continue
            key: str | None = None
            if "bench" in low:
                key = "bench"
            elif "squat" in low:
                key = "squat"
            elif "deadlift" in low:
                key = "deadlift"
            elif "total" in low:
                key = "rawTotal"
            if key is None:
                continue
            out[key] = {
                "weight": _parse_float(_cell(row, lift_col + 1)),
                "bw": _parse_float(_cell(row, lift_col + 2)),
                "ratio": _parse_float(_cell(row, lift_col + 3)),
            }
        return out

    cur_tbl = _read_table(current_col)
    goal_tbl = _read_table(goals_col)
    if not cur_tbl and not goal_tbl:
        return None

    lifts_out: list[dict[str, Any]] = []
    for key, label in (("bench", "Bench"), ("squat", "Squat"), ("deadlift", "Deadlift")):
        c_entry = cur_tbl.get(key) or {}
        g_entry = goal_tbl.get(key) or {}
        if c_entry.get("weight") is None and g_entry.get("weight") is None:
            continue
        lifts_out.append(
            {
                "key": key,
                "label": label,
                "current": c_entry.get("weight"),
                "goal": g_entry.get("weight"),
                "ratio": c_entry.get("ratio"),
                "goalRatio": g_entry.get("ratio"),
            }
        )

    cur_total = (cur_tbl.get("rawTotal") or {}).get("weight")
    goal_total = (goal_tbl.get("rawTotal") or {}).get("weight")
    if cur_total is None and lifts_out:
        vals = [x["current"] for x in lifts_out if x.get("current") is not None]
        if len(vals) == 3:
            cur_total = round(sum(vals), 1)
    if goal_total is None and lifts_out:
        vals = [x["goal"] for x in lifts_out if x.get("goal") is not None]
        if len(vals) == 3:
            goal_total = round(sum(vals), 1)

    if not lifts_out and cur_total is None:
        return None

    return {
        "lifts": lifts_out,
        "currentTotal": cur_total,
        "goalTotal": goal_total,
    }


def _find_week_headers(rows: list[list[str]]) -> list[tuple[int, list[tuple[int, int]]]]:
    """Locate week header rows containing >=2 weekday labels and return `(row_idx, [(col, wd_idx), ...])`."""
    headers: list[tuple[int, list[tuple[int, int]]]] = []
    for r_idx, row in enumerate(rows):
        found: list[tuple[int, int]] = []
        for c_idx, raw in enumerate(row):
            low = raw.strip().lower()
            if low in WEEKDAY_NAMES:
                found.append((c_idx, WEEKDAY_NAMES.index(low)))
        if len(found) >= 2:
            headers.append((r_idx, found))
    return headers


def _parse_day_block(
    rows: list[list[str]],
    header_row_idx: int,
    end_row_idx: int,
    col_start: int,
    col_end: int,
    weekday_idx: int,
) -> dict[str, Any] | None:
    """Parse one vertical 4-column day block (header + Cardio + Lifts + Weight/Notes)."""
    header_row = rows[header_row_idx]
    parsed_date: date | None = None
    location = ""

    for c in range(col_start + 1, col_end):
        val = _cell(header_row, c)
        if not val:
            continue
        dt = parse_sheet_date(val)
        if dt is not None and parsed_date is None:
            parsed_date = dt
        elif not location:
            location = val

    if parsed_date is None:
        return None

    cardio: list[dict[str, Any]] = []
    lifts: list[dict[str, Any]] = []
    notes: list[str] = []
    body_weight: str | None = None
    section: str | None = None

    # Column indices discovered dynamically from sub-headers (handles 4-col and 5-col merged blocks).
    default_c1 = col_start + 1
    default_c2 = col_start + 2
    default_c3 = max(col_start + 3, col_end - 1)
    cardio_cols = (default_c1, default_c2, default_c3)
    lift_cols = (default_c1, default_c2, default_c3)

    def _find_col(row: list[str], keywords: tuple[str, ...], fallback: int) -> int:
        for c in range(col_start + 1, col_end):
            val_low = _cell(row, c).lower().replace("\n", " ")
            if any(kw in val_low for kw in keywords):
                return c
        return fallback

    for r_idx in range(header_row_idx + 1, end_row_idx):
        row = rows[r_idx]
        c0 = _cell(row, col_start)
        c0_low = c0.lower()

        # Check for Cardio sub-header row ("Exercise" / "Time" / "Cals") anywhere inside [col_start+1, col_end)
        ex_hdr = _find_col(row, ("exercise",), -1)
        if ex_hdr != -1 and _cell(row, ex_hdr).lower() == "exercise":
            time_col = _find_col(row, ("time", "duration", "distance"), ex_hdr + 1)
            cals_col = _find_col(row, ("cal",), default_c3)
            cardio_cols = (ex_hdr, time_col, cals_col)
            section = "cardio"
            continue

        # Check for Lift sub-header row ("Lift" / "Details" / "Volume Complete")
        lift_hdr = _find_col(row, ("lift",), -1)
        if lift_hdr != -1 and _cell(row, lift_hdr).lower() == "lift":
            det_col = _find_col(row, ("detail", "set", "rep", "target"), lift_hdr + 1)
            vol_col = _find_col(row, ("volume", "complete", "actual", "logged"), default_c3)
            lift_cols = (lift_hdr, det_col, vol_col)
            section = "lift"
            continue

        active_cols = cardio_cols if (section == "cardio" or c0_low == "cardio") else lift_cols
        c1 = _cell(row, active_cols[0]) if active_cols[0] < col_end else ""
        c2 = _cell(row, active_cols[1]) if active_cols[1] < col_end else ""
        c3 = _cell(row, active_cols[2]) if active_cols[2] < col_end else ""

        if c0_low == "weight":
            # Some sheets place a 7th lift on the same row as the "Weight" label in col_start.
            if c1 and _NUMBER_WEIGHT_RE.match(c1) and not c2 and not c3:
                body_weight = c1
            elif section == "lift" and (c1 or c2 or c3):
                if c1.startswith("*") and not c2 and not c3:
                    cleaned = c1.lstrip("*").strip()
                    if cleaned:
                        notes.append(cleaned)
                else:
                    lifts.append(
                        {
                            "name": c1,
                            "details": c2,
                            "volumeComplete": c3,
                            "completed": bool(c3),
                        }
                    )
            section = "after_weight"
            continue

        if section == "after_weight":
            joined = " ".join(
                _cell(row, c) for c in range(col_start, col_end) if _cell(row, c)
            ).strip()
            if joined:
                notes.append(joined)
            continue

        if not (c0 or c1 or c2 or c3):
            continue

        if section == "cardio" or c0_low == "cardio":
            if c1 or c2 or c3:
                cardio.append(
                    {
                        "exercise": c1 or "Cardio",
                        "time": c2,
                        "cals": c3,
                    }
                )
            continue

        if section == "lift":
            if c1.startswith("*") and not c2 and not c3:
                cleaned = c1.lstrip("*").strip()
                if cleaned:
                    notes.append(cleaned)
            elif c1 or c2 or c3:
                lifts.append(
                    {
                        "name": c1,
                        "details": c2,
                        "volumeComplete": c3,
                        "completed": bool(c3),
                    }
                )

    lift_count = len(lifts)
    completed_lifts = sum(1 for item in lifts if item.get("completed"))
    cardio_count = len(cardio)
    has_workout = bool(lift_count or cardio_count)

    if not has_workout:
        status = "rest"
    elif lift_count > 0 and completed_lifts == lift_count:
        status = "completed"
    elif completed_lifts > 0:
        status = "in_progress"
    else:
        status = "planned"

    return {
        "date": parsed_date.isoformat(),
        "weekday": WEEKDAY_LABELS[parsed_date.weekday()],
        "weekdayShort": WEEKDAY_SHORT[parsed_date.weekday()],
        "location": location,
        "focus": _infer_workout_focus(lifts, cardio),
        "hasWorkout": has_workout,
        "status": status,
        "inSheet": True,
        "cardio": cardio,
        "lifts": lifts,
        "notes": notes,
        "bodyWeight": body_weight,
        "liftCount": lift_count,
        "completedLiftCount": completed_lifts,
        "cardioCount": cardio_count,
    }


def parse_workout_csv(csv_text: str) -> dict[str, Any]:
    """Parse a calendar-grid Google Sheets CSV into indexed daily workout records and Big Three summary."""
    # Strip UTF-8 BOM if present
    cleaned = csv_text.lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(cleaned)))
    big_three = _parse_big_three_summary(rows)
    headers = _find_week_headers(rows)

    days_by_date: dict[date, dict[str, Any]] = {}
    for h_idx, (row_idx, day_cols) in enumerate(headers):
        if h_idx + 1 < len(headers):
            end_row = headers[h_idx + 1][0]
        else:
            end_row = min(len(rows), row_idx + 22)

        for d_idx, (col_start, weekday_idx) in enumerate(day_cols):
            if d_idx + 1 < len(day_cols):
                col_end = day_cols[d_idx + 1][0]
            else:
                # Infer standard block width from previous day spacing (default 4 cols)
                width = (day_cols[d_idx][0] - day_cols[d_idx - 1][0]) if d_idx > 0 else 4
                col_end = col_start + max(3, width)

            parsed_day = _parse_day_block(
                rows=rows,
                header_row_idx=row_idx,
                end_row_idx=end_row,
                col_start=col_start,
                col_end=col_end,
                weekday_idx=weekday_idx,
            )
            if parsed_day is not None:
                dt = date.fromisoformat(parsed_day["date"])
                days_by_date[dt] = parsed_day

    return {
        "days": days_by_date,
        "bigThree": big_three,
        "totalParsedDays": len(days_by_date),
    }


def _empty_day_entry(target_date: date) -> dict[str, Any]:
    """Build a default Rest Day payload when `target_date` has no lifts or cardio in the sheet."""
    return {
        "date": target_date.isoformat(),
        "weekday": WEEKDAY_LABELS[target_date.weekday()],
        "weekdayShort": WEEKDAY_SHORT[target_date.weekday()],
        "location": "",
        "focus": "Rest Day",
        "hasWorkout": False,
        "status": "rest",
        "inSheet": False,
        "cardio": [],
        "lifts": [],
        "notes": [],
        "bodyWeight": None,
        "liftCount": 0,
        "completedLiftCount": 0,
        "cardioCount": 0,
    }


def _relative_days_label(days_away: int) -> str:
    """Format an integer day delta as `'Today'`, `'Tomorrow'`, or `'In N days'`."""
    if days_away <= 0:
        return "Today"
    if days_away == 1:
        return "Tomorrow"
    return f"In {days_away} days"


def select_workout_window(
    parsed: dict[str, Any],
    today: date | None = None,
) -> dict[str, Any]:
    """Select today's plan, the next upcoming scheduled workout, last workout, and Mon–Sun week strip."""
    ref_today = today or datetime.now().date()
    days_by_date: dict[date, dict[str, Any]] = parsed.get("days") or {}

    today_entry = dict(days_by_date.get(ref_today) or _empty_day_entry(ref_today))
    today_entry["isToday"] = True

    future_workout_dates = sorted(
        dt for dt, entry in days_by_date.items() if dt > ref_today and entry.get("hasWorkout")
    )
    next_workout: dict[str, Any] | None = None
    if future_workout_dates:
        next_dt = future_workout_dates[0]
        next_workout = dict(days_by_date[next_dt])
        days_away = (next_dt - ref_today).days
        next_workout["daysAway"] = days_away
        next_workout["relativeLabel"] = _relative_days_label(days_away)

    past_workout_dates = sorted(
        (dt for dt, entry in days_by_date.items() if dt < ref_today and entry.get("hasWorkout")),
        reverse=True,
    )
    last_workout: dict[str, Any] | None = None
    if past_workout_dates:
        last_dt = past_workout_dates[0]
        src = days_by_date[last_dt]
        last_workout = {
            "date": src["date"],
            "weekdayShort": src["weekdayShort"],
            "location": src["location"],
            "focus": src["focus"],
            "liftCount": src["liftCount"],
            "cardioCount": src["cardioCount"],
            "daysAgo": (ref_today - last_dt).days,
        }

    # Build Monday–Sunday week strip around `ref_today`
    monday = ref_today - timedelta(days=ref_today.weekday())
    week_days: list[dict[str, Any]] = []
    for offset in range(7):
        day_dt = monday + timedelta(days=offset)
        entry = days_by_date.get(day_dt)
        has_wo = bool(entry and entry.get("hasWorkout"))
        status = entry["status"] if entry else "rest"
        if has_wo and day_dt < ref_today and status == "planned" and entry and entry.get("cardioCount", 0) > 0 and entry.get("liftCount", 0) == 0:
            status = "completed"
        week_days.append(
            {
                "date": day_dt.isoformat(),
                "dayNum": day_dt.day,
                "weekdayShort": WEEKDAY_SHORT[offset],
                "isToday": day_dt == ref_today,
                "isPast": day_dt < ref_today,
                "isNext": bool(next_workout and next_workout["date"] == day_dt.isoformat()),
                "hasWorkout": has_wo,
                "status": status,
                "focus": entry["focus"] if entry and has_wo else "Rest",
                "location": entry["location"] if entry else "",
                "liftCount": entry["liftCount"] if entry else 0,
                "cardioCount": entry["cardioCount"] if entry else 0,
            }
        )

    return {
        "todayDate": ref_today.isoformat(),
        "today": today_entry,
        "nextWorkout": next_workout,
        "lastWorkout": last_workout,
        "weekDays": week_days,
        "bigThree": parsed.get("bigThree"),
        "totalParsedDays": parsed.get("totalParsedDays", 0),
    }


def build_demo_workout(today: date | None = None) -> dict[str, Any]:
    """Build realistic demo workout data matching the Compound Progression and Cardio sheet layout."""
    ref_today = today or datetime.now().date()
    monday = ref_today - timedelta(days=ref_today.weekday())

    demo_days: dict[date, dict[str, Any]] = {}

    def _make_day(
        dt: date,
        location: str,
        lifts: list[tuple[str, str, str]],
        cardio: list[tuple[str, str, str]] | None = None,
        notes: list[str] | None = None,
    ) -> dict[str, Any]:
        lift_objs = [
            {"name": n, "details": d, "volumeComplete": v, "completed": bool(v)}
            for n, d, v in lifts
        ]
        cardio_objs = [
            {"exercise": ex, "time": tm, "cals": cal}
            for ex, tm, cal in (cardio or [])
        ]
        completed_lifts = sum(1 for x in lift_objs if x["completed"])
        has_wo = bool(lift_objs or cardio_objs)
        if not has_wo:
            status = "rest"
        elif lift_objs and completed_lifts == len(lift_objs):
            status = "completed"
        elif completed_lifts > 0:
            status = "in_progress"
        else:
            status = "planned"
        return {
            "date": dt.isoformat(),
            "weekday": WEEKDAY_LABELS[dt.weekday()],
            "weekdayShort": WEEKDAY_SHORT[dt.weekday()],
            "location": location,
            "focus": _infer_workout_focus(lift_objs, cardio_objs),
            "hasWorkout": has_wo,
            "status": status,
            "inSheet": True,
            "cardio": cardio_objs,
            "lifts": lift_objs,
            "notes": notes or [],
            "bodyWeight": None,
            "liftCount": len(lift_objs),
            "completedLiftCount": completed_lifts,
            "cardioCount": len(cardio_objs),
        }

    # Populate a realistic Mon–Sun schedule anchored to ref_today so today & next always shine.
    today_plan = _make_day(
        ref_today,
        location="Lakewood",
        cardio=[("Swim", "12 Laps", "")],
        lifts=[
            ("Squat", "4*10 @ 225", "185, 205, 225x2"),
            ("Goodmorning", "3*8", "135"),
            ("Hip Thrust", "4*8", "45s"),
            ("Calf Raise", "4*12-15", ""),
            ("Ab/Adductor", "3*12/12", ""),
            ("Back Extension", "4*12", ""),
        ],
    )
    next_dt = ref_today + timedelta(days=2)
    next_plan = _make_day(
        next_dt,
        location="Lakewood",
        cardio=[("Swim", "14 Laps", "")],
        lifts=[
            ("Deadlift", "4*10 @ 225+", ""),
            ("Lat Pull", "3*12", ""),
            ("Preacher Curl", "3*12", ""),
            ("Side Raises", "4*12 @ 25+", ""),
            ("Front Raises", "4*12 @ 15", ""),
            ("Cable Curls", "4-5*12", ""),
            ("Back Extension", "4*12 @ 25+", ""),
        ],
        notes=["Additional @ Castlewood"],
    )

    # Fill earlier week days as completed and remaining days as planned/rest
    for offset in range(7):
        dt = monday + timedelta(days=offset)
        if dt == ref_today:
            demo_days[dt] = today_plan
        elif dt == next_dt:
            demo_days[dt] = next_plan
        elif dt < ref_today and offset in (0, 2):
            demo_days[dt] = _make_day(
                dt,
                location="121 Fitness" if offset == 0 else "Steris Gym",
                lifts=[
                    ("Bench", "4*10", "135, 155, 175, 185"),
                    ("Fly Machine", "3*12", "120, 140"),
                    ("Skullcrushers", "4*12", "30s x 2"),
                    ("Dips", "3*Amrap", "9, 8, 8"),
                    ("Barbell OHP", "3*8", "95"),
                ],
            )
        elif dt > ref_today and offset in (5,):
            demo_days[dt] = _make_day(
                dt,
                location="Lakewood",
                lifts=[
                    ("Bench", "4*8", ""),
                    ("Fly Machine", "3*12", ""),
                    ("Skullcrushers", "4*12", ""),
                    ("Dips", "3*Amrap", ""),
                    ("Barbell OHP", "3*8", ""),
                ],
            )
        else:
            demo_days[dt] = _empty_day_entry(dt)
            demo_days[dt]["inSheet"] = True

    if next_dt not in demo_days:
        demo_days[next_dt] = next_plan

    parsed = {
        "days": demo_days,
        "bigThree": {
            "lifts": [
                {"key": "bench", "label": "Bench", "current": 292.5, "goal": 300.0, "ratio": 1.33, "goalRatio": 1.58},
                {"key": "squat", "label": "Squat", "current": 445.0, "goal": 455.0, "ratio": 2.02, "goalRatio": 2.39},
                {"key": "deadlift", "label": "Deadlift", "current": 525.0, "goal": 545.0, "ratio": 2.39, "goalRatio": 2.87},
            ],
            "currentTotal": 1262.5,
            "goalTotal": 1300.0,
        },
        "totalParsedDays": len(demo_days),
    }
    window = select_workout_window(parsed, today=ref_today)
    return {
        "configured": True,
        "demo": True,
        "sheetName": "Compound Progression and Cardio",
        "updatedAt": _utc_now_iso(),
        "error": None,
        **window,
    }


class WorkoutClient:
    """Thread-safe Google Sheets CSV workout fetcher with RAM caching and local JSON config."""

    def __init__(
        self,
        config_file: Path,
        refresh_seconds: int = DEFAULT_WORKOUT_REFRESH_SEC,
        env_url: str | None = None,
    ) -> None:
        """Initialize the Google Sheets workout client with JSON config path and RAM cache TTL."""
        self.config_file = Path(config_file)
        self.default_refresh_seconds = max(60, int(refresh_seconds))
        self._env_url = (
            env_url
            if env_url is not None
            else os.environ.get("HEALTHBRIDGE_WORKOUT_CSV_URL", "").strip()
        )
        self._lock = threading.Lock()
        self._cache_parsed: dict[str, Any] | None = None
        self._cache_fetched_mono: float = 0.0
        self._cache_updated_at: str | None = None
        self._last_error: str | None = None

    def _load_file_config(self) -> dict[str, Any]:
        """Read `workout_config.json` from disk, returning `{}` if missing or invalid."""
        if not self.config_file.is_file():
            return {}
        try:
            raw = json.loads(self.config_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _effective_config(self) -> tuple[str, str, int, bool]:
        """Return `(csv_url, sheet_name, refresh_seconds, env_managed)`."""
        cfg = self._load_file_config()
        sheet_name = str(cfg.get("sheetName") or "Workout Plan").strip() or "Workout Plan"
        refresh_sec = int(cfg.get("refreshSeconds") or self.default_refresh_seconds)
        refresh_sec = max(60, min(86400, refresh_sec))

        if self._env_url:
            try:
                return normalize_google_sheets_csv_url(self._env_url), sheet_name, refresh_sec, True
            except ValueError:
                return "", sheet_name, refresh_sec, True

        saved_url = str(cfg.get("url") or "").strip()
        return saved_url, sheet_name, refresh_sec, False

    def is_configured(self) -> bool:
        """Return True when a Google Sheets CSV URL is configured via file or environment."""
        url, _, _, _ = self._effective_config()
        return bool(url)

    def get_config_redacted(self) -> dict[str, Any]:
        """Return workout config metadata without exposing the raw Google Sheets link."""
        url, sheet_name, refresh_sec, env_managed = self._effective_config()
        parsed_host = urlparse(url).netloc if url else ""
        return {
            "configured": bool(url),
            "sheetName": sheet_name,
            "urlSet": bool(url),
            "urlHost": parsed_host,
            "refreshSeconds": refresh_sec,
            "envManaged": env_managed,
        }

    def save_config(
        self,
        raw_url: str,
        sheet_name: str | None = None,
        refresh_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Validate, normalize, and persist the Google Sheets CSV URL to `workout_config.json`."""
        normalized_url = normalize_google_sheets_csv_url(raw_url)
        existing = self._load_file_config()
        final_name = (
            str(sheet_name).strip()
            if sheet_name is not None and str(sheet_name).strip()
            else str(existing.get("sheetName") or "Compound Progression & Cardio")
        )
        final_refresh = self.default_refresh_seconds
        if refresh_seconds is not None:
            final_refresh = max(60, min(86400, int(refresh_seconds)))
        elif existing.get("refreshSeconds"):
            final_refresh = max(60, min(86400, int(existing["refreshSeconds"])))

        payload = {
            "url": normalized_url,
            "sheetName": final_name,
            "refreshSeconds": final_refresh,
            "updatedAt": _utc_now_iso(),
        }
        with self._lock:
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            self.config_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            self._cache_parsed = None
            self._cache_fetched_mono = 0.0
            self._last_error = None
        return self.get_config_redacted()

    def clear_config(self) -> dict[str, Any]:
        """Delete `workout_config.json` and clear the in-memory parsed workout cache."""
        with self._lock:
            if self.config_file.is_file():
                self.config_file.unlink()
            self._cache_parsed = None
            self._cache_fetched_mono = 0.0
            self._cache_updated_at = None
            self._last_error = None
        return self.get_config_redacted()

    def _fetch_csv(self, csv_url: str) -> str:
        """Download the published Google Sheets CSV with size limit and HTML sign-in detection."""
        req = Request(
            csv_url,
            headers={"User-Agent": "HealthBridge/0.9.2 (+RaspberryPi)"},
            method="GET",
        )
        with urlopen(req, timeout=15) as resp:
            raw = resp.read(MAX_CSV_BYTES + 1)
            if len(raw) > MAX_CSV_BYTES:
                raise ValueError(f"Workout CSV exceeds {MAX_CSV_BYTES} byte safety limit.")
            text = raw.decode("utf-8", errors="replace")
            head = text[:512].lstrip().lower()
            if head.startswith("<!doctype html") or head.startswith("<html"):
                raise ValueError(
                    "Google Sheets returned an HTML sign-in page instead of CSV. "
                    "Publish the tab to web as CSV or enable 'Anyone with the link can view'."
                )
            return text

    def _trim_parsed_for_ram(self, parsed: dict[str, Any], today: date) -> dict[str, Any]:
        """Keep only a rolling window (last 14d + next 60d) in RAM so 4,000-row sheets stay tiny."""
        days: dict[date, dict[str, Any]] = parsed.get("days") or {}
        min_keep = today - timedelta(days=14)
        max_keep = today + timedelta(days=60)
        trimmed_days: dict[date, dict[str, Any]] = {}
        next_kept = False
        for dt in sorted(days.keys()):
            if min_keep <= dt <= max_keep:
                trimmed_days[dt] = days[dt]
                if dt > today and days[dt].get("hasWorkout"):
                    next_kept = True
            elif dt > max_keep and not next_kept and days[dt].get("hasWorkout"):
                trimmed_days[dt] = days[dt]
                next_kept = True
        return {
            "days": trimmed_days,
            "bigThree": parsed.get("bigThree"),
            "totalParsedDays": parsed.get("totalParsedDays", len(days)),
        }

    def get_workout_data(
        self,
        force_refresh: bool = False,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Return today's workout plan, next workout preview, week strip, and optional Big Three."""
        ref_today = today or datetime.now().date()
        csv_url, sheet_name, refresh_sec, _ = self._effective_config()
        if not csv_url:
            return {
                "configured": False,
                "demo": False,
                "sheetName": sheet_name,
                "updatedAt": None,
                "error": None,
                **select_workout_window({"days": {}, "bigThree": None, "totalParsedDays": 0}, today=ref_today),
            }

        now_mono = time.monotonic()
        with self._lock:
            cached = self._cache_parsed
            cache_age = now_mono - self._cache_fetched_mono
            if cached is not None and not force_refresh and cache_age < refresh_sec:
                window = select_workout_window(cached, today=ref_today)
                return {
                    "configured": True,
                    "demo": False,
                    "sheetName": sheet_name,
                    "updatedAt": self._cache_updated_at,
                    "error": self._last_error,
                    **window,
                }

        fetch_error: str | None = None
        fresh_parsed: dict[str, Any] | None = None
        try:
            csv_text = self._fetch_csv(csv_url)
            parsed_full = parse_workout_csv(csv_text)
            fresh_parsed = self._trim_parsed_for_ram(parsed_full, ref_today)
        except HTTPError as exc:
            fetch_error = f"HTTP {exc.code} fetching workout sheet"
        except URLError as exc:
            fetch_error = f"Network error fetching workout sheet: {exc.reason}"
        except Exception as exc:
            fetch_error = str(exc)

        with self._lock:
            if fresh_parsed is not None:
                self._cache_parsed = fresh_parsed
                self._cache_fetched_mono = time.monotonic()
                self._cache_updated_at = _utc_now_iso()
                self._last_error = None
            else:
                self._last_error = fetch_error

            active_parsed = self._cache_parsed or {"days": {}, "bigThree": None, "totalParsedDays": 0}
            updated_at = self._cache_updated_at
            err = self._last_error

        window = select_workout_window(active_parsed, today=ref_today)
        return {
            "configured": True,
            "demo": False,
            "sheetName": sheet_name,
            "updatedAt": updated_at,
            "error": err,
            **window,
        }
