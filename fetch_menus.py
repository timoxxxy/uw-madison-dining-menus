#!/usr/bin/env python3
"""Fetch UW–Madison Housing Dining dinner menus from Nutrislice's public API."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

API = "https://wisc-housingdining.api.nutrislice.com"
SITE = "https://wisc-housingdining.nutrislice.com/menu"
try:
    TZ = ZoneInfo("America/Chicago")
except ZoneInfoNotFoundError:
    # Windows Python installations may not ship an IANA tz database. GitHub
    # Actions runners do; locally use the machine's configured Central timezone.
    TZ = dt.datetime.now().astimezone().tzinfo
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data"
HISTORY = OUT / "history"
FAVORITES_FILE = ROOT / "favorites.json"
USER_AGENT = "uw-madison-dining-menu-feed/1.0 (public menu reader)"


def get_json(url: str, attempts: int = 4):
    last = None
    for n in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}: {url}")
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            last = exc
            if n + 1 < attempts:
                time.sleep(2 ** n)
    raise RuntimeError(f"Request failed after {attempts} attempts: {url}: {last}")


def number(obj, *path):
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def clean_food(item):
    food = item.get("food") or {}
    nutrition = food.get("rounded_nutrition_info") or {}
    serving = food.get("serving_size_info") or {}
    icons = (food.get("icons") or {}).get("food_icons") or []
    # Nutrislice exposes diet/highlight icons, but this account's food records do
    # not include a dedicated allergen field. Never infer allergens from icons.
    return {
        "name": food.get("name") or item.get("text") or None,
        "calories_kcal": nutrition.get("calories"),
        "protein_g": nutrition.get("g_protein"),
        "carbohydrates_g": nutrition.get("g_carbs"),
        "fat_g": nutrition.get("g_fat"),
        "serving_size": {
            "amount": serving.get("serving_size_amount", item.get("serving_size_amount")),
            "unit": serving.get("serving_size_unit", item.get("serving_size_unit")),
        },
        "allergens": None,
        "dietary_icons": [icon.get("name") for icon in icons if icon.get("enabled") and icon.get("name")],
        "ingredients": food.get("ingredients") or food.get("synced_ingredients") or None,
        "category": item.get("category") or food.get("food_category"),
        "featured": bool(item.get("featured", False)),
    }


def day_entry(day, place, menu_type, requested):
    date_string = requested.isoformat()
    if day is None:
        return {
            "location": place["name"], "location_slug": place["slug"], "location_id": place["id"],
            "date": date_string, "meal": menu_type["name"], "service_time": None,
            "status": "no_menu", "reason": "API week response did not include this date",
            "stations": [], "items": [], "source_last_updated": None,
        }
    if day.get("date") != date_string:
        raise ValueError(f"Date mismatch for {place['name']}: requested {date_string}, received {day.get('date')}")

    weekday = requested.strftime("%a").lower()
    schedules = place.get("operating_days_by_menu_type") or []
    schedule = next((s for s in schedules if s.get("menu_type_id") == menu_type["id"]), None)
    enabled = schedule.get(f"{weekday}_enabled") if schedule else None
    menu_items = day.get("menu_items") or []
    section_names = {}
    for menu_id, section in (day.get("menu_info") or {}).items():
        label = (section.get("section_options") or {}).get("display_name")
        if label:
            section_names[str(menu_id)] = label
    stations = list(dict.fromkeys(section_names.values()))
    items = []
    current_station = None
    for item in menu_items:
        if item.get("is_station_header") or item.get("is_section_title"):
            title = (item.get("text") or "").strip() or None
            if title:
                current_station = title
            continue
        food = item.get("food")
        if not food and not item.get("text"):
            continue
        items.append({"section": section_names.get(str(item.get("menu_id"))),
                      "station": current_station, **clean_food(item)})

    if enabled is False:
        status = "closed"
        reason = f"Nutrislice {menu_type['name']} schedule marks location closed on this weekday"
    elif day.get("has_unpublished_menus"):
        status = "unpublished"
        reason = "Nutrislice marks one or more menus for this date as unpublished"
    elif not menu_items:
        status = "no_menu"
        reason = "Nutrislice returned the requested date but no menu items"
    else:
        status = "available"
        reason = None
    start = schedule.get(f"{weekday}_start") if schedule else None
    end = schedule.get(f"{weekday}_end") if schedule else None
    return {
        "location": place["name"], "location_slug": place["slug"], "location_id": place["id"],
        "date": date_string, "meal": menu_type["name"],
        "service_time": {"start": start, "end": end, "timezone": "America/Chicago"} if start and end else None,
        "status": status, "reason": reason, "stations": stations, "items": items,
        "source_last_updated": None,
    }


def fetch(start: dt.date):
    places = get_json(f"{API}/menu/api/schools/")
    if not isinstance(places, list):
        raise RuntimeError("Location endpoint did not return a list")
    dates = [start + dt.timedelta(days=i) for i in range(8)]
    all_entries = []
    failures = []
    active_count = 0
    expected_records = 0
    for place in places:
        menu_types = place.get("active_menu_types", [])
        dinner = next((m for m in menu_types
                       if m.get("name", "").casefold() == "dinner" or m.get("slug", "").casefold() == "dinner"), None)
        lunch = next((m for m in menu_types
                      if m.get("name", "").casefold() == "lunch" or m.get("slug", "").casefold() == "lunch"), None)
        selected_types = [m for m in (dinner, lunch) if m]
        if not selected_types:
            continue
        active_count += 1
        for menu_type in selected_types:
            # Keep Dinner every day; add Lunch on Friday, Saturday and Sunday.
            requested_dates = [date for date in dates
                               if menu_type is dinner or date.weekday() in (4, 5, 6)]
            expected_records += len(requested_dates)
            by_week = {}
            for date in requested_dates:
                # Query one representative date per returned week to minimize calls.
                # Nutrislice weeks start on Sunday (rather than ISO Monday).
                key = date - dt.timedelta(days=(date.weekday() + 1) % 7)
                if key not in by_week:
                    url = f"{API}/menu/api/weeks/school/{place['id']}/menu-type/{menu_type['id']}/{date:%Y/%m/%d}/"
                    try:
                        by_week[key] = get_json(url)
                    except Exception as exc:
                        by_week[key] = exc
            for date in requested_dates:
                key = date - dt.timedelta(days=(date.weekday() + 1) % 7)
                response = by_week[key]
                meal = menu_type["name"]
                if isinstance(response, Exception):
                    error = str(response)
                    failures.append({"location": place.get("name"), "date": date.isoformat(),
                                     "meal": meal, "error": error})
                    all_entries.append({"location": place["name"], "location_slug": place["slug"],
                                        "location_id": place["id"], "date": date.isoformat(), "meal": meal,
                                        "service_time": None, "status": "fetch_error", "reason": error,
                                        "stations": [], "items": [], "source_last_updated": None})
                    continue
                if date.isoformat() not in {d.get("date") for d in response.get("days", [])}:
                    error = "Requested date absent from API week response"
                    failures.append({"location": place.get("name"), "date": date.isoformat(),
                                     "meal": meal, "error": error})
                    all_entries.append({"location": place["name"], "location_slug": place["slug"],
                                        "location_id": place["id"], "date": date.isoformat(), "meal": meal,
                                        "service_time": None, "status": "fetch_error", "reason": error,
                                        "stations": [], "items": [],
                                        "source_last_updated": response.get("last_updated")})
                    continue
                day = next(d for d in response["days"] if d.get("date") == date.isoformat())
                entry = day_entry(day, place, menu_type, date)
                entry["source_last_updated"] = response.get("last_updated")
                all_entries.append(entry)
    if active_count == 0:
        raise RuntimeError("No Lunch or Dinner locations discovered from the public location API")
    if failures and len(failures) == expected_records:
        raise RuntimeError("Every menu record failed; refusing to publish an empty/stale snapshot")
    now = dt.datetime.now(TZ)
    return {"schema_version": 1, "organization": "UW–Madison Housing Dining", "source": SITE,
            "api_base": API, "timezone": "America/Chicago", "requested_start_date": start.isoformat(),
            "date_range": {"start": start.isoformat(), "end": dates[-1].isoformat()},
            "generated_at": now.isoformat(), "last_successful_update": now.isoformat(),
            "location_count": active_count, "fetch_failures": failures, "menus": all_entries}


def markdown(data):
    lines = [f"# UW–Madison Lunch & Dinner Menus: {data['date_range']['start']} to {data['date_range']['end']}",
             f"Updated: {data['generated_at']} ({data['timezone']})", "", "Source: official UW–Madison Nutrislice menu API.", ""]
    for date in sorted({m["date"] for m in data["menus"]}):
        lines.extend([f"## {date}", ""])
        for menu in (m for m in data["menus"] if m["date"] == date):
            hours = menu.get("service_time")
            hrs = f" · {hours['start'][:5]}–{hours['end'][:5]}" if hours else ""
            lines.append(f"### {menu['location']} · {menu['meal']}{hrs} · {menu['status']}")
            if menu.get("reason"):
                lines.append(f"\n_{menu['reason']}_")
            for item in menu.get("items", []):
                labels = [x for x in [item.get("section"), item.get("station")] if x]
                title = f"**{' / '.join(labels)}:** " if labels else ""
                nutrition = item.get("calories_kcal")
                macros = f" ({nutrition:g} kcal; P {item['protein_g']}g, C {item['carbohydrates_g']}g, F {item['fat_g']}g)" if nutrition is not None else ""
                lines.append(f"- {title}{item.get('name')}{macros}")
            lines.append("")
    matches = data.get("favorite_matches") or []
    lines.extend(["## Favorite dish alerts", ""])
    if matches:
        for match in matches:
            lines.append(f"- **{match['favorite']}** — {match['date']}, {match['location']}" +
                         (f" ({match['section']})" if match.get("section") else "") +
                         f": {match['dish']}")
    else:
        lines.append("No configured favorite dishes found in this date range.")
    lines.append("")
    if data.get("fetch_failures"):
        lines.extend(["## Fetch errors", ""])
        lines.extend(f"- {f['location']} {f['date']}: {f['error']}" for f in data["fetch_failures"])
    return "\n".join(lines).rstrip() + "\n"


def find_favorites(menus):
    if not FAVORITES_FILE.exists():
        return []
    config = json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
    favorites = config.get("favorites", []) if isinstance(config, dict) else []
    normalized = [(str(name).strip(), re.sub(r"\s+", " ", str(name)).strip().casefold())
                  for name in favorites if str(name).strip()]
    matches = []
    seen = set()
    for menu in menus:
        if menu.get("status") != "available":
            continue
        for item in menu.get("items", []):
            dish = item.get("name") or ""
            cleaned = re.sub(r"\s+", " ", dish).strip().casefold()
            for favorite, wanted in normalized:
                # Conservative matching: case/whitespace-insensitive exact dish names.
                if cleaned == wanted:
                    key = (menu["date"], menu["location_slug"], cleaned, wanted)
                    if key not in seen:
                        matches.append({"favorite": favorite, "dish": dish, "date": menu["date"],
                                        "location": menu["location"], "location_slug": menu["location_slug"],
                                        "section": item.get("section"), "service_time": menu.get("service_time")})
                        seen.add(key)
    return matches


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start-date", help="Local date YYYY-MM-DD; defaults to today in America/Chicago")
    args = p.parse_args()
    start = dt.date.fromisoformat(args.start_date) if args.start_date else dt.datetime.now(TZ).date()
    data = fetch(start)
    data["favorites_configured"] = FAVORITES_FILE.exists()
    data["favorite_matches"] = find_favorites(data["menus"])
    OUT.mkdir(exist_ok=True)
    HISTORY.mkdir(parents=True, exist_ok=True)
    daily_archive = {**data, "menus": [m for m in data["menus"] if m["date"] == start.isoformat()]}
    outputs = [(OUT / "latest.json", data), (HISTORY / f"{start.isoformat()}.json", daily_archive)]
    for path, obj in outputs:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    (OUT / "latest.md").write_text(markdown(data), encoding="utf-8")
    print(f"Updated {len(data['menus'])} location-date-meal records; {len(data['fetch_failures'])} request failures")
    if data["fetch_failures"]:
        print(json.dumps(data["fetch_failures"], ensure_ascii=False, indent=2), file=sys.stderr)


if __name__ == "__main__":
    main()

