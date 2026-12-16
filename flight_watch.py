"""
Flight Watch - checks premium economy, business and first class round-trip
fares from your home airport and sends phone alerts through the free ntfy app.

Rules it enforces:
  * Only AIRLINE-DIRECT prices trigger alerts (resellers are ignored).
  * Only real round trips on ONE ticket at ONE total price (no split tickets).
  * Max 2 stops each way. 1 stop: layover <= 6 h. 2 stops: each layover <= 4 h.
    A longer single layover is allowed only if the price is crazy low
    (under "long_layover_ok_if_price_under", default $800).

You should not need to edit this file. Change settings.json instead.

Needs two secrets (set in GitHub, never typed into this file):
  SERPAPI_KEY  - your free SerpApi key
  NTFY_TOPIC   - your private ntfy topic name
"""

import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "settings.json")
STATE_FILE = os.path.join(HERE, "state.json")
STATUS_FILE = os.path.join(HERE, "docs", "status.json")

SERPAPI_URL = "https://serpapi.com/search.json"
_repo = os.environ.get("GITHUB_REPOSITORY", "")
APP_URL = (f"https://{_repo.split('/')[0]}.github.io/{_repo.split('/')[1]}/" if "/" in _repo else "")
CABINS = {"premium_economy": "2", "business": "3", "first": "4"}
CABIN_NAMES = {"premium_economy": "Premium Economy", "business": "Business", "first": "First Class"}


# ---------- helpers ----------

def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)


def serpapi(params, api_key):
    params = dict(params, api_key=api_key, hl="en", gl="us", currency="USD")
    url = SERPAPI_URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=90) as r:
        data = json.load(r)
    if data.get("error") and "returned any results" in data["error"]:
        return {}  # no fares listed yet - not a failure
    if data.get("error"):
        raise RuntimeError(data["error"])
    return data


def notify(topic, title, message, priority=3, tags="", click=""):
    if not topic:
        print(f"[no NTFY_TOPIC set] {title}\n{message}")
        return
    req = urllib.request.Request(
        "https://ntfy.sh/" + urllib.parse.quote(topic),
        data=message.encode("utf-8"),
        method="POST",
        headers={"Title": title, "Priority": str(priority), "Tags": tags},
    )
    if click:
        req.add_header("Click", click)
    urllib.request.urlopen(req, timeout=30).read()


def window_dates(win, today):
    if win["type"] == "rolling":
        start = today + dt.timedelta(days=1)
        end = today + dt.timedelta(days=int(win["days_ahead"]))
    else:
        start = dt.date.fromisoformat(win["start"])
        end = dt.date.fromisoformat(win["end"])
        if end < today:  # window is in the past - skip it
            return None
        start = max(start, today + dt.timedelta(days=1))
    return start, end


def tier_for(price, alerts):
    if price < alerts["super_high"]:
        return 3, "SUPER HIGH ALERT", 5, "rotating_light"
    if price < alerts["normal"]:
        return 2, "Alert", 4, "bell"
    if price < alerts["heads_up"]:
        return 1, "Heads up", 3, "eyes"
    return 0, None, None, None


def layovers_ok(option, rules, price=None):
    """True if this one-direction itinerary meets Roque's stop/layover rules."""
    lays = option.get("layovers") or []
    stops = len(lays)
    if stops > rules["max_stops"]:
        return False
    if stops == 0:
        return True
    longest = max(l.get("duration", 0) for l in lays)  # minutes
    if stops == 1:
        if longest <= rules["one_stop_max_layover_hours"] * 60:
            return True
        # long single layover only for a crazy-low price
        return price is not None and price < rules["long_layover_ok_if_price_under"]
    # 2 stops: every layover must be short
    return longest <= rules["two_stops_max_layover_hours_each"] * 60


def cheapest_ok_option(result, rules):
    options = (result.get("best_flights") or []) + (result.get("other_flights") or [])
    options = [o for o in options if o.get("price") and layovers_ok(o, rules, o["price"])]
    return min(options, key=lambda o: o["price"]) if options else None


def describe(option):
    legs = option.get("flights", [])
    airlines = []
    for leg in legs:
        name = leg.get("airline")
        if name and name not in airlines:
            airlines.append(name)
    lays = option.get("layovers") or []
    if not lays:
        route = "nonstop"
    else:
        route = ", ".join(f"{l.get('id', '?')} {l.get('duration', 0) // 60}h{l.get('duration', 0) % 60:02d}m"
                          for l in lays)
        route = f"{len(lays)} stop{'s' if len(lays) > 1 else ''} ({route})"
    return ", ".join(airlines) or "Unknown airline", route


def airline_direct_price(booking):
    """Cheapest offer sold by the airline itself on ONE ticket, or None."""
    best = None
    for opt in booking.get("booking_options", []):
        if opt.get("separate_tickets"):
            continue
        t = opt.get("together") or {}
        if t.get("airline") is True and t.get("price"):
            if best is None or t["price"] < best[0]:
                best = (t["price"], t.get("book_with", "the airline"), t.get("booking_request") or {})
    return best


def verify_direct(home, code, cabin_code, out_d, ret_d, rules, api_key):
    """3 searches: outbound list -> return list -> who sells it.
    Picks the cheapest itineraries that pass the layover rules."""
    base = {"engine": "google_flights", "departure_id": home, "arrival_id": code,
            "type": "1", "travel_class": cabin_code, "stops": "3",
            "outbound_date": out_d, "return_date": ret_d}
    outbound = cheapest_ok_option(serpapi(base, api_key), rules)
    if not outbound or not outbound.get("departure_token"):
        return None, "no itinerary met your layover rules"
    ret = cheapest_ok_option(
        serpapi(dict(base, departure_token=outbound["departure_token"]), api_key), rules)
    if not ret or not ret.get("booking_token"):
        return None, "no return flight met your layover rules"
    booking = serpapi(dict(base, booking_token=ret["booking_token"]), api_key)
    direct = airline_direct_price(booking)
    if not direct:
        return None, "only sold by resellers or as split tickets"
    price = direct[0]
    # Re-check: a long single layover is only OK if the FINAL price is crazy low
    if not (layovers_ok(outbound, rules, price) and layovers_ok(ret, rules, price)):
        return None, "long layover not worth it at this price"
    out_air, out_route = describe(outbound)
    ret_air, ret_route = describe(ret)
    airlines = out_air if out_air == ret_air else f"{out_air} / {ret_air}"
    return {
        "price": price,
        "seller": direct[1],
        "airlines": airlines,
        "out_route": out_route,
        "ret_route": ret_route,
        "book_url": (booking.get("search_metadata") or {}).get("google_flights_url", ""),
        "book_req": direct[2] if direct[2].get("url") else None,
        "is_eva": "EVA" in airlines.upper(),
    }, None


# ---------- main ----------

def main():
    settings = load_json(SETTINGS_FILE, None)
    if not settings:
        sys.exit("settings.json is missing or broken.")
    api_key = os.environ.get("SERPAPI_KEY", "").strip()
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not api_key:
        sys.exit("SERPAPI_KEY secret is not set.")

    state = load_json(STATE_FILE, {"alerted": {}, "last_summary": "", "best": {}})
    state.setdefault("best", {})
    state.setdefault("board", {})
    state.setdefault("history", [])
    now_txt = dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes")
    today = dt.date.today()
    home = settings["home_airport"]
    trip_days = int(settings.get("trip_length_days", 14))
    alerts = settings["alerts"]
    rules = settings["layover_rules"]

    # Which cabin this run checks (rotates so we stay inside the free plan).
    rotation = settings.get("cabin_rotation", ["premium_economy"])
    cabin = os.environ.get("FORCE_CABIN") or rotation[(today.toordinal() // 2) % len(rotation)]
    cabin_code, cabin_name = CABINS[cabin], CABIN_NAMES[cabin]
    print(f"This run checks: {cabin_name}")

    # 1) Screen: one calendar search per destination per window (2 stops max).
    finds, errors = [], []
    for code, city in settings["destinations"].items():
        for win_name, win in settings["windows"].items():
            dates = window_dates(win, today)
            if not dates:
                continue
            start, end = dates
            try:
                data = serpapi({
                    "engine": "google_flights_calendar",
                    "departure_id": home, "arrival_id": code,
                    "type": "1", "travel_class": cabin_code, "stops": "3",
                    "round_trip_days": str(trip_days),
                    "date_range_start": start.isoformat(),
                    "date_range_end": end.isoformat(),
                }, api_key)
            except Exception as e:
                errors.append(f"{city} / {win_name}: {e}")
                continue
            prices = [p for p in data.get("prices", []) if p.get("price")]
            if not prices:
                print(f"{city} / {win_name}: no {cabin_name} fares listed yet")
                state["board"][f"{code}|{win_name}|{cabin}"] = {
                    "city": city, "code": code, "window": win_name, "cabin": cabin_name,
                    "status": "none", "note": "No fares listed yet", "checked": now_txt}
                continue
            best = min(prices, key=lambda p: p["price"])
            print(f"{city} / {win_name}: screen ${best['price']} leaving {best['outbound_date']}")
            finds.append((best["price"], code, city, win_name,
                          best["outbound_date"], best.get("return_date", "")))
            state["board"][f"{code}|{win_name}|{cabin}"] = {
                "city": city, "code": code, "window": win_name, "cabin": cabin_name,
                "status": "screen", "price": best["price"],
                "out": best["outbound_date"], "ret": best.get("return_date", ""),
                "note": ("Google price, not yet confirmed airline-direct"
                         if best["price"] < alerts["heads_up"] else "Above $%d" % alerts["heads_up"]),
                "checked": now_txt}

    # 2) Verify the cheapest ones: airline-direct price + layover rules.
    # Cheapest first, but give every city a turn before any city gets a second check.
    finds.sort()
    seen, first, rest = set(), [], []
    for f in finds:
        (rest if f[1] in seen else first).append(f)
        seen.add(f[1])
    finds = first + rest
    checks_left = int(settings.get("max_direct_checks_per_run", 2))
    sent = 0
    for screen_price, code, city, win_name, out_d, ret_d in finds:
        if screen_price >= alerts["heads_up"] or checks_left <= 0:
            continue
        checks_left -= 1
        try:
            info, why_not = verify_direct(home, code, cabin_code, out_d, ret_d, rules, api_key)
        except Exception as e:
            errors.append(f"direct check {city}: {e}")
            continue
        bkey = f"{code}|{win_name}|{cabin}"
        if not info:
            print(f"{city} / {win_name} {cabin_name}: ${screen_price} skipped - {why_not}")
            state["board"][bkey].update(status="skipped", note=f"Skipped: {why_not}")
            continue
        state["board"][bkey].update(
            status="direct", price=info["price"], seller=info["seller"],
            airlines=info["airlines"], out_route=info["out_route"], ret_route=info["ret_route"],
            book=info.get("book_url") or "", book_req=info.get("book_req"),
            id=f"b-{code}-{win_name}-{cabin}".replace(" ", "").lower(),
            eva=info["is_eva"], note=f"Sold directly by {info['seller']}")

        price = info["price"]
        state["best"][f"{code}|{win_name}|{cabin}"] = {"price": price, "date": today.isoformat()}
        tier, label, prio, tag = tier_for(price, alerts)
        if tier == 0:
            continue
        key = f"{code}|{win_name}|{cabin}"
        prev = state["alerted"].get(key)
        should = (
            prev is None
            or tier > prev["tier"]
            or price <= prev["price"] - 25
            or (today - dt.date.fromisoformat(prev["date"])).days >= 7
        )
        if not should:
            continue

        title = f"{label}: ${price} {cabin_name} DFW-{city}" + (" - EVA" if info["is_eva"] else "")
        note = ("\nTaipei only - book Cebu/Shanghai separately from TPE." if code == "TPE" else "")
        link = "https://www.google.com/travel/flights?q=" + urllib.parse.quote(
            f"{cabin_name} flights from {home} to {code} on {out_d} returning {ret_d}")
        link = info.get("book_url") or link
        bid = f"b-{code}-{win_name}-{cabin}".replace(" ", "").lower()
        tap = (APP_URL + "#" + bid) if (APP_URL and info.get("book_req")) else link
        msg = (f"{win_name}: ${price} round trip, {cabin_name}, one ticket\n"
               f"Sold directly by {info['seller']} (no reseller)\n"
               f"{info['airlines']}\n"
               f"Going ({out_d}): {info['out_route']}\n"
               f"Return ({ret_d}): {info['ret_route']}"
               f"{note}\n"
               f"Tap to book directly with {info['seller']}.")
        notify(topic, title, msg, prio, tag + (",star" if info["is_eva"] else ""), click=tap)
        state["alerted"][key] = {"price": price, "tier": tier, "date": today.isoformat()}
        state["history"].insert(0, {"when": now_txt, "title": title, "level": tier,
                                    "price": price, "city": city, "window": win_name,
                                    "cabin": cabin_name, "out": out_d, "ret": ret_d,
                                    "airlines": info["airlines"], "link": link, "id": bid,
                                    "seller": info["seller"], "book_req": info.get("book_req")})
        state["history"] = state["history"][:40]
        sent += 1

    # 3) Weekly "still working" summary on Sundays: best verified prices seen.
    if today.weekday() == 6 and state.get("last_summary") != today.isoformat():
        lines = []
        for key, v in sorted(state["best"].items(), key=lambda kv: kv[1]["price"]):
            code, win, cab = key.split("|")
            lines.append(f"{settings['destinations'].get(code, code)} / {win} / "
                         f"{CABIN_NAMES.get(cab, cab)}: ${v['price']} (seen {v['date']})")
        lines = lines[:10] or ["No airline-direct fares under $2,500 that fit your rules yet."]
        if errors:
            lines.append(f"{len(errors)} search(es) failed - check GitHub.")
        notify(topic, "Weekly flight check", "\n".join(lines), 2, "airplane")
        state["last_summary"] = today.isoformat()

    save_json(STATE_FILE, state)
    os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
    save_json(STATUS_FILE, {
        "last_run": now_txt,
        "cabin_checked": cabin_name,
        "home": home,
        "alerts": alerts,
        "rules": rules,
        "errors": errors,
        "board": sorted(state["board"].values(),
                        key=lambda r: (r.get("price") is None, r.get("price") or 0)),
        "history": state["history"],
    })
    for e in errors:
        print("ERROR:", e)
    print(f"Done. {sent} alert(s) sent.")
    if errors and not finds:
        sys.exit(1)  # every search failed - GitHub will email you


if __name__ == "__main__":
    main()
