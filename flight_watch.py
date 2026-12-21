"""
Flight Watch - turns prices read straight off airline websites into phone
alerts and the Flight Watch app.

Where the prices come from:
  A scheduled Claude task on Roque's Mac opens each airline's own website
  (EVA Air, United, Cathay Pacific, Korean Air, Starlux, ...), searches his
  routes, and saves what it finds to docs/airline_prices.json. No Google.

What this script does (runs on GitHub every time that file changes):
  * Applies Roque's rules:
      - Premium Economy or higher, one ticket, round trip, one total price.
        A result must say "price_is_round_trip_total": true (the total shown
        after BOTH the outbound and the return flight were picked), or it is
        ignored. One-way / per-leg prices never reach the app or alerts.
      - Max 2 stops each way. 1 stop: layover <= 6 h. 2 stops: each <= 4 h.
        A longer single layover only if the price is under $800.
  * Sends phone alerts (ntfy): under $2,000 / $2,300 / $2,500.
  * Writes docs/status.json for the app.

You should not need to edit this file. Change settings.json instead.
Needs one secret in GitHub: NTFY_TOPIC (your private ntfy topic name).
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
PRICES_FILE = os.path.join(HERE, "docs", "airline_prices.json")
STATUS_FILE = os.path.join(HERE, "docs", "status.json")
CABIN_ORDER = ["Premium Economy", "Business", "First Class"]


def cabin_class(name):
    """Map an airline's own cabin name to Premium Economy / Business / First Class."""
    n = (name or "").lower()
    if "first" in n:
        return "First Class"
    if any(w in n for w in ("business", "prestige", "polaris", "royal laurel", "premium laurel")):
        return "Business"
    if "premium economy" in n or "premium plus" in n:
        return "Premium Economy"
    return None  # Economy or unknown: not wanted


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)


def notify(topic, title, message, priority=3, tags="", click=""):
    if not topic:
        print(f"[no NTFY_TOPIC set] {title}\n{message}")
        return
    headers = {"Title": title, "Priority": str(priority), "Tags": tags}
    if click:
        headers["Click"] = click
    req = urllib.request.Request("https://ntfy.sh/" + urllib.parse.quote(topic),
                                 data=message.encode("utf-8"), method="POST", headers=headers)
    urllib.request.urlopen(req, timeout=30).read()


def tier_for(price, alerts):
    if price < alerts["super_high"]:
        return 3, "SUPER HIGH ALERT", 5, "rotating_light"
    if price < alerts["normal"]:
        return 2, "Alert", 4, "bell"
    if price < alerts["heads_up"]:
        return 1, "Heads up", 3, "eyes"
    return 0, None, None, None


def leg_ok(layover_hours, rules, price):
    """layover_hours: list of layover lengths in hours for one direction.
    None means the airline site didn't show it yet: can't judge, so allow it."""
    if layover_hours is None:
        return True
    lays = [float(h) for h in (layover_hours or [])]
    if len(lays) > rules["max_stops"]:
        return False
    if not lays:
        return True
    if len(lays) == 1:
        return lays[0] <= rules["one_stop_max_layover_hours"] or price < rules["long_layover_ok_if_price_under"]
    return max(lays) <= rules["two_stops_max_layover_hours_each"]


def stops_text(lays, airports=None):
    if lays is None:
        return "not checked yet"
    if not lays:
        return "nonstop"
    parts = []
    for i, h in enumerate(lays):
        where = (airports or [])[i] if airports and i < len(airports) else ""
        hrs = int(float(h)); mins = int(round((float(h) - hrs) * 60))
        parts.append(f"{where} {hrs}h{mins:02d}m".strip())
    return f"{len(lays)} stop{'s' if len(lays) > 1 else ''} ({', '.join(parts)})"


def window_for(out_date, windows, today):
    d = dt.date.fromisoformat(out_date)
    for name, w in windows.items():
        if w["type"] == "rolling":
            if today < d <= today + dt.timedelta(days=int(w["days_ahead"])):
                return name
        elif dt.date.fromisoformat(w["start"]) <= d <= dt.date.fromisoformat(w["end"]):
            return name
    return None


def slug(*parts):
    return "b-" + "-".join(str(p) for p in parts).replace(" ", "").lower()


def main():
    settings = load_json(SETTINGS_FILE, None)
    if not settings:
        sys.exit("settings.json is missing or broken.")
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    prices = load_json(PRICES_FILE, {"results": [], "skipped": []})
    state = load_json(STATE_FILE, {})
    for k, v in (("alerted", {}), ("history", []), ("board", {}), ("last_summary", "")):
        state.setdefault(k, v)
    # Only airline-site prices that are the full round-trip total are kept.
    # (Anything older without that mark, like one-way leg prices, is removed.)
    state["board"] = {k: v for k, v in state["board"].items()
                      if v.get("source") == "airline" and v.get("total") is True and v.get("cabin_class")}
    state["history"] = [h for h in state["history"]
                        if h.get("source") == "airline" and h.get("total") is True]

    today = dt.date.today()
    alerts, rules = settings["alerts"], settings["layover_rules"]
    cities = settings["destinations"]
    checked_at = prices.get("checked_at", "")
    sent = 0

    # Cabins an airline doesn't sell on a route (e.g. EVA has no First Class).
    state.setdefault("not_offered", {})
    for n in prices.get("not_offered", []):
        cc = n.get("cabin_class") or cabin_class(n.get("cabin", ""))
        if cc in CABIN_ORDER:
            state["not_offered"][f"{n.get('airline')}|{cc}"] = n.get("reason", "Not offered on these routes")

    for r in prices.get("results", []):
        try:
            price = float(r["price"])
            cabin = r.get("cabin", "")
            cclass = r.get("cabin_class") or cabin_class(cabin)
            if cclass not in CABIN_ORDER:
                continue  # below Premium Economy
            if r.get("currency", "USD") != "USD" or r.get("separate_tickets"):
                continue
            if r.get("price_is_round_trip_total") is not True:
                print("Skipped (not marked as the full round-trip total):", r.get("airline"), r.get("to"), r.get("price"))
                continue
            win = window_for(r["out"], settings["windows"], today)
            if not win:
                continue
            ok = leg_ok(r.get("layovers_out_hours"), rules, price) and leg_ok(r.get("layovers_ret_hours"), rules, price)
            code = r["to"]
            city = cities.get(code, code)
            key = f"{r['airline']}|{code}|{win}|{cclass}"
            row = {
                "source": "airline", "total": True, "id": slug(r["airline"], code, win, cclass),
                "airline": r["airline"], "seller": r["airline"], "airlines": r["airline"],
                "city": city, "code": code, "window": win, "cabin": cabin, "cabin_class": cclass,
                "price": round(price), "out": r["out"], "ret": r.get("ret", ""),
                "out_route": stops_text(r.get("layovers_out_hours"), r.get("layover_airports_out")),
                "ret_route": stops_text(r.get("layovers_ret_hours"), r.get("layover_airports_ret")),
                "flights": r.get("flights", ""), "note": r.get("note", ""),
                "book": r.get("book_url", ""), "checked": r.get("checked_at") or checked_at,
                "eva": "eva" in r["airline"].lower(),
                "status": "direct" if ok else "skipped",
            }
            # keep the cheapest per airline/city/window/cabin from this run
            prev_row = state["board"].get(key)
            if prev_row and prev_row.get("checked") == row["checked"] and prev_row["price"] <= row["price"]:
                continue
            state["board"][key] = row
            if not ok:
                continue
        except (KeyError, ValueError) as e:
            print("Skipping a result with missing data:", e, r)
            continue

        tier, label, prio, tag = tier_for(price, alerts)
        if tier == 0:
            continue
        prev = state["alerted"].get(key)
        should = (prev is None or tier > prev["tier"] or price <= prev["price"] - 25
                  or (today - dt.date.fromisoformat(prev["date"])).days >= 7)
        if not should:
            continue
        title = f"{label}: ${round(price):,} {cclass} DFW-{city} ({r['airline']})"
        note = "\nTaipei only - book Cebu/Shanghai separately from TPE." if code == "TPE" else ""
        msg = (f"{win}: ${round(price):,} round-trip TOTAL, {cclass} ({cabin}), on {r['airline']}'s own website\n"
               f"Leave {r['out']}, return {r.get('ret', '')}\n"
               f"Going: {row['out_route']} | Return: {row['ret_route']}\n"
               f"{r.get('flights', '')}{note}\n"
               f"Tap to open {r['airline']}'s website.")
        notify(topic, title, msg, prio, tag + (",star" if row["eva"] else ""), click=row["book"])
        state["alerted"][key] = {"price": price, "tier": tier, "date": today.isoformat()}
        state["history"].insert(0, dict(row, when=checked_at or today.isoformat(), level=tier, title=title))
        state["history"] = state["history"][:40]
        sent += 1

    # Weekly "still working" summary on Sundays.
    if today.weekday() == 6 and state.get("last_summary") != today.isoformat():
        best = sorted((v for v in state["board"].values() if v["status"] == "direct"), key=lambda v: v["price"])[:10]
        lines = [f"{v['airline']} {v['city']} / {v['window']} / {v.get('cabin_class', v['cabin'])}: ${v['price']:,}" for v in best]
        lines = lines or ["No airline prices that fit your rules yet."]
        skipped = prices.get("skipped", [])
        if skipped:
            lines.append("Couldn't check: " + ", ".join(s.get("airline", "?") for s in skipped))
        notify(topic, "Weekly flight check", "\n".join(lines), 2, "airplane")
        state["last_summary"] = today.isoformat()

    save_json(STATE_FILE, state)
    save_json(STATUS_FILE, {
        "last_run": checked_at,
        "cabin_checked": "airline websites",
        "home": settings["home_airport"],
        "alerts": alerts, "rules": rules,
        "errors": [f"{s.get('airline', '?')}: {s.get('reason', '')}" for s in prices.get("skipped", [])],
        "board": sorted(state["board"].values(), key=lambda r: r["price"]),
        "airlines": settings.get("airlines", []),
        "cabins": CABIN_ORDER,
        "not_offered": state.get("not_offered", {}),
        "history": state["history"],
    })
    print(f"Done. {len(prices.get('results', []))} airline prices read, {sent} alert(s) sent.")


if __name__ == "__main__":
    main()
