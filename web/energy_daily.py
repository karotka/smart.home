"""Daily energy series for the panel's Solár → Dny bars.

Four numbers a day, and -- as in `energy_monthly` -- they are not the same
kind of number:

| series  | source                               | what it is |
|---------|--------------------------------------|------------|
| `pv`    | `invertor_daily.solarPowerIn`        | measured at the trackers |
| `grid`  | `invertor_daily.gridPowerIn`         | **inferred** from the house balance |
| `house` | `invertor_daily.outputPowerActive`   | measured at the inverter output |
| `car`   | `wallbox_session.energy_wh`          | measured by the charger |

## Why the grid figure here is not the one the Měsíce tab draws

There is no meter anything can read -- `elektromer` holds the hand-written
billing counters, and those are read every few months, so they cannot say
anything about a single day. The monthly tab therefore spends a whole module
dividing the meter's exact interval totals between months; a day has no such
anchor. What is left is `gridPowerIn`, the balance closed from the other side
(`load + into_battery - PV`, see `invertor/aggregate.py`), which measures
**14-26 % low** against the meter and clips to zero on a sunny day.

That is still worth drawing -- the day-to-day shape is what it is good at, and
it is the only daily figure that exists -- but it is an inference, which is why
the panel's key says `z bilance měniče` rather than `ze sítě`.

## Why the car is its own bar and not a third segment of the stack

`pv + grid` is energy that came *in*. The car is energy that went *out*: it is
already inside `house`, which is already inside what came in. Stacking it on
top would make the bar's total mean nothing. So the day's slot holds two bars
on one scale -- the input stack, and the car beside it -- and `house` is left
to the tooltip.

Day boundaries are local. `invertor_daily` rows are one per day per inverter,
stamped at the label day's midnight, so the date is simply the first ten
characters. `wallbox_session` points are stamped when the segment closed, in
UTC, so they are grouped with `tz('Europe/Prague')` -- the poller already cuts
a charge that runs over midnight into one point per calendar day, and grouping
in UTC would then shove the 23:00-24:00 hour into the wrong one.
"""

import logging
import time
from datetime import datetime

from config import conf

log = logging.getLogger('web')

DEFAULT_DAYS = 14


def _readInvertor(client, days):
    """{date: {pv, grid, house}} in kWh, summed over the inverters.

    ⚠ Two rows can share a date -- one per `devNumber` -- and a reader that
    takes the last one halves every figure for the years the pair was running.
    """
    out = {}
    q = ('select "solarPowerIn", "gridPowerIn", "outputPowerActive" '
         'from "invertor_daily" where time > now() - %dd' % (days + 1))
    try:
        res = client.query(q)
    except Exception as e:
        log.warning("invertor_daily query failed: %s", e)
        return out
    for p in res.get_points():
        d = p["time"][:10]
        rec = out.setdefault(d, {"pv": 0.0, "grid": 0.0, "house": 0.0})
        rec["pv"] += (p.get("solarPowerIn") or 0.0) / 1000.0
        rec["grid"] += (p.get("gridPowerIn") or 0.0) / 1000.0
        rec["house"] += (p.get("outputPowerActive") or 0.0) / 1000.0
    return out


def _readCar(client, days):
    """{date: kWh} the wallbox delivered, by local calendar day.

    ⚠ Deliberately **not** `group by time(1d) tz('Europe/Prague')`. The query
    buckets correctly, but influxdb-python hands the bucket labels back in
    UTC, so `2026-12-05T00:00:00+01:00` arrives as `...-04T23:00:00Z` and
    every day slides by one (measured: a 17.6 kWh charge on 6 December landed
    on the 5th). The points are few, so they are bucketed here instead -- by
    the same local clock `wallbox_poller.dayBoundary` cut them with.
    """
    out = {}
    q = ('select "energy_wh" from "wallbox_session" '
         'where time > now() - %dd' % (days + 1))
    try:
        res = client.query(q, epoch="s")
    except Exception as e:
        log.warning("wallbox_session query failed: %s", e)
        return out
    for p in res.get_points():
        e = p.get("energy_wh")
        if not e:
            continue
        d = time.strftime("%Y-%m-%d", time.localtime(p["time"]))
        out[d] = out.get(d, 0.0) + e / 1000.0
    return out


def dailySeries(days=DEFAULT_DAYS, **kwargs):
    """The last `days` calendar days, oldest first, one record each."""
    client = conf.Influx.getClient()
    inv = _readInvertor(client, days)
    car = _readCar(client, days)

    keys = sorted(set(inv) | set(car))[-days:]
    rows = []
    for k in keys:
        rec = inv.get(k) or {}
        c = car.get(k)
        rows.append({
            "d": k,
            "dow": datetime.strptime(k, "%Y-%m-%d").weekday(),
            "pv": round(rec.get("pv", 0.0), 1),
            "grid": round(rec.get("grid", 0.0), 1),
            "house": round(rec.get("house", 0.0), 1) or None,
            "car": round(c, 1) if c else None,
        })
    return {"days": rows}
