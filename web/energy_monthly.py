"""Monthly energy series for the panel: where the electricity went, and what
the meter billed for it.

Four series, and they are **not** the same kind of number:

| series   | source                          | what it is |
|----------|---------------------------------|------------|
| `house`  | `invertor_monthly.outputPowerActive` | measured at the inverter output |
| `hp`     | `hp.hp_hourly.power`            | measured by the heat pump's own Tuya meter |
| `pv`     | `invertor_monthly.solarPowerIn` | measured (reconstructed for the hidden MPPT) |
| `grid`   | the billing meter + allocation  | **measured over intervals**, split inside them |

The first three come straight out of InfluxDB and need nothing explained. The
fourth is the interesting one, and the reason this module exists.

## Why grid import needs a construction at all

There is no meter on the supply that anything here can read. `gridPowerIn` in
`invertor_daily` is the house energy balance closed from the other side
(`load + into_battery - PV`, see `invertor/aggregate.py`) -- an inference, and a
biased one: measured against the billing meter it comes out **14-26 % low**,
because the three terms are large, come from different instruments, and the
losses live in the residual.

The hand-written readings in `elektromer/data.csv` are the opposite: exact, and
legally so, but **irregular**. From 2022-12 to 2025-03 they happen to land on
month ends, and those months are exact with nothing added. Elsewhere one
reading covers three months.

So: **the meter sets the totals, InfluxDB sets the shape inside them.** For each
pair of consecutive readings the measured kWh is distributed over the days
between them in proportion to that day's reconstructed import, and the days are
then summed per month. The interval total is exact by construction whatever the
weights do -- the weights only decide how a known amount is divided, so the
reconstruction's 14 % bias cancels out and only its day-to-day *shape* is used.

`DAILY_FLOOR_KWH` is why the shape alone will not do. The reconstruction clips
to zero on a sunny day, but the meter still turns: 38 kWh came off the grid over
the 86 days to 1 August 2026, a time when every single day reconstructs as 0.
With pure proportional weights all 38 kWh would land on whichever day had a
cloud. The floor is a flat per-day share that says "some import happens even on
a day the balance cannot see", and it is what makes a summer month come out as a
small number instead of zero.

Months are flagged with where their number came from, because a panel that
shows an allocation next to a measurement without saying which is which is
worse than one that shows neither:

    mer   every reading boundary that bounds this month is a real reading
    roz   split out of a longer interval, weighted by InfluxDB
    lin   split out of a longer interval with no InfluxDB to weight it
          (before 2023-11-26 -- for 2020 that means 8-month intervals, so a
           single month there is barely a number at all)
    susp  inside a span that had a mistyped reading dropped out of it (see
          `_spans`), so the span total is exact but its internal boundary is
          gone and the whole span was split by InfluxDB

The flag is the month's worst case, which on its own overstates things: a
month can be 96 % exact and still read `roz` because one day at its edge hangs
off the previous interval. So `grid_meas` goes with it -- the kWh of that
month's import that rest on readings alone. The panel draws that part solid
and hatches only the remainder, instead of condemning the whole bar.
"""

import calendar
import logging
from datetime import date, datetime, timedelta

from config import conf

log = logging.getLogger('web')

# The first day `invertor_daily` has rows for. Before this the reconstruction
# does not exist and an interval can only be split by day count.
INFLUX_FROM = date(2023, 11, 26)

# Flat per-day weight added to every day's reconstructed import, in kWh. See
# the module docstring: without it a month whose balance never goes positive
# gets none of its interval's measured energy. 0.4 kWh/day is what the meter
# actually recorded over the summer of 2026 (38 kWh / 86 days), i.e. the
# standing import the balance is blind to.
DAILY_FLOOR_KWH = 0.4


def _monthKey(d):
    return "%04d-%02d" % (d.year, d.month)


def _monthDays(key):
    y, m = int(key[:4]), int(key[5:7])
    return calendar.monthrange(y, m)[1]


def _readMeter(client):
    """[(date, vt, nt)] oldest first, from measurement `elektromer`.

    Written by `elektromer/to_influx.py` -- the master is the CSV in that
    directory, which the web container cannot see.
    """
    rows = []
    try:
        res = client.query('select "vt", "nt" from "elektromer"')
    except Exception as e:
        log.warning("elektromer query failed: %s", e)
        return rows
    for p in res.get_points():
        try:
            d = datetime.strptime(p["time"][:10], "%Y-%m-%d").date()
            rows.append((d, float(p["vt"]), float(p["nt"])))
        except (TypeError, ValueError):
            continue
    rows.sort(key=lambda r: r[0])
    return rows


def _readDailyGrid(client):
    """{date: kWh} reconstructed grid import per day.

    ⚠ Summed over `devNumber`. A query without the GROUP BY returns one
    inverter and halves every figure for the years the pair was running.
    """
    out = {}
    try:
        res = client.query('select "gridPowerIn", "devNumber" from "invertor_daily"')
    except Exception as e:
        log.warning("invertor_daily query failed: %s", e)
        return out
    # A row is already one (local day, inverter) roll-up, stamped at the day
    # label. So no GROUP BY is needed -- but the two units' rows do have to be
    # added, which is the trap this measurement is famous for.
    for p in res.get_points():
        g = p.get("gridPowerIn")
        if g is None:
            continue
        d = datetime.strptime(p["time"][:10], "%Y-%m-%d").date()
        out[d] = out.get(d, 0.0) + g / 1000.0
    return out


def _spans(meter):
    """[(d0, d1, vt_kWh, nt_kWh, merged)] -- the intervals worth allocating.

    Normally one span per pair of consecutive readings. The interesting case
    is a **descending counter**: a meter cannot run backwards, so a reading
    lower than the one before it is mistyped, and the CSV is never repaired by
    guesswork (see `elektromer/README.md`).

    It does not have to be repaired to be usable. Dropping the offending
    reading and spanning from the one before it to the one after leaves a
    total that is **exact**, because the bad number appears once as an end and
    once as a start and cancels. February 2026 is the live case:

        2026-01-31  VT 5931  NT 20443
        2026-02-28  VT 6000  NT 20400   <- NT 43 lower, mistyped
        2026-03-31  VT 6077  NT 21077

    The span 2026-01-31 -> 2026-03-31 is VT +146, NT +634 = 780 kWh however
    wrong the middle row is, and 780 kWh over February and March is a sane
    number; splitting it by InfluxDB shape gives roughly 690 and 90.

    ⚠ This assumes the **later** row of the step is the mistyped one, which is
    what "the counter cannot have gone down" means on its face -- and here it
    is also decidable. Had the January row been the wrong one, March would
    keep its 754 kWh, and 754 kWh bought from the grid in a month that
    harvested 1103 kWh from the roof and used 980 in the house is not
    possible. Only a wrong February row explains both months. So the previous
    behaviour -- drop the interval, flag both neighbours -- threw away a number
    we actually have.
    """
    spans = []
    i = 0
    while i < len(meter) - 1:
        d0, vt0, nt0 = meter[i]
        j, merged = i + 1, False
        while j < len(meter):
            d1, vt1, nt1 = meter[j]
            if vt1 >= vt0 and nt1 >= nt0:
                break
            log.warning("elektromer: counter runs backwards %s -> %s "
                        "(VT %.0f->%.0f NT %.0f->%.0f), reading dropped and "
                        "the span merged", meter[j - 1][0], d1,
                        meter[j - 1][1], vt1, meter[j - 1][2], nt1)
            merged, j = True, j + 1
        else:
            # Ran off the end: every reading left is below d0, so there is
            # nothing to close this span with. Better a missing tail than a
            # span closed on a number known to be wrong.
            break
        d1, vt1, nt1 = meter[j]
        spans.append((d0, d1, vt1 - vt0, nt1 - nt0, merged))
        i = j
    return spans


def _allocate(meter, daily):
    """Distribute each meter interval over its days.

    Returns ({date: (vt_kWh, nt_kWh)}, {date: (vt_kWh, nt_kWh)},
    {month: provenance}) -- every day, then the subset of each day that came
    out of an interval lying wholly inside one month, then the worst case
    among the intervals touching that month.

    The second dict exists because the worst case alone is too blunt a verdict
    on a month. December 2026 is the case that forced it: a reading on the
    22nd makes 2-22 December exact to the kWh, but 1 December still hangs off
    the November interval, so the month is "roz" on the strength of 41 kWh out
    of 1154. Flagging the whole bar as an allocation there says something
    false about the other 96 %. The panel hatches the allocated part only, and
    this is the number that says how much of the bar that is.
    """
    perDay = {}
    exactDay = {}
    quality = {}

    for d0, d1, gvt, gnt, merged in _spans(meter):
        # A reading dated d is the state at the END of d -- it is taken in the
        # evening and the whole series is written as month-end readings. So the
        # interval is (d0, d1], not [d0, d1): the energy between a reading on
        # 31 January and one on 29 February is February, exactly. With the
        # other convention every such pair straddles a month boundary and the
        # 27 months of 2023-2025 that are already exact get marked as
        # allocations for the sake of one day.
        days = [d0 + timedelta(days=i) for i in range(1, (d1 - d0).days + 1)]
        if not days:
            continue

        haveInflux = days[0] >= INFLUX_FROM
        if haveInflux:
            weights = [daily.get(d, 0.0) + DAILY_FLOOR_KWH for d in days]
        else:
            weights = [1.0] * len(days)
        total = sum(weights)
        if total <= 0:
            weights = [1.0] * len(days)
            total = float(len(days))

        # One interval may be entirely inside a month (then that month is
        # exact) or straddle a boundary (then every month it touches is an
        # allocation).
        straddles = len({_monthKey(d) for d in days}) > 1
        mark = "mer" if not straddles else ("roz" if haveInflux else "lin")
        if merged:
            mark = "susp"

        for d, w in zip(days, weights):
            share = w / total
            vt, nt = perDay.get(d, (0.0, 0.0))
            perDay[d] = (vt + gvt * share, nt + gnt * share)
            if not straddles and not merged:
                a, b = exactDay.get(d, (0.0, 0.0))
                exactDay[d] = (a + gvt * share, b + gnt * share)
            # Worst case wins: one straddling interval makes the whole month
            # an allocation, however exact its other days are.
            order = {"mer": 0, "roz": 1, "lin": 2, "susp": 3}
            key = _monthKey(d)
            if order[mark] >= order.get(quality.get(key), -1):
                quality[key] = mark

    return perDay, exactDay, quality


def _readMonthly(client):
    """{month: {house, pv, grid_est}} from `invertor_monthly`, in kWh.

    ⚠ `invertor_monthly` can hold two rows for one calendar month. The
    roll-up stamps its label at the 1st, 00:00 UTC, but an older version
    stamped local midnight, which lands at 23:00 on the last day of the
    previous month -- `2025-09-30T23:00:00Z` is such an orphan, and
    `dropMonthlyRows` cannot reach it because it only clears the label day.
    So the row on the 1st wins, always. Picking by magnitude instead looks
    reasonable and is wrong: for September 2025 the orphan is the *larger*
    of the two (986.6 against the correct 936.1, which is what the daily
    rows sum to).
    """
    out = {}
    try:
        res = client.query('select "outputPowerActive", "solarPowerIn", '
                           '"gridPowerIn" from "invertor_monthly"')
    except Exception as e:
        log.warning("invertor_monthly query failed: %s", e)
        return out
    for p in res.get_points():
        key = p["time"][:7]
        rec = {"house": p.get("outputPowerActive") or 0.0,
               "pv": p.get("solarPowerIn") or 0.0,
               "grid_est": p.get("gridPowerIn") or 0.0,
               "canon": p["time"][8:] == "01T00:00:00Z"}
        prev = out.get(key)
        if prev is None or (rec["canon"] and not prev["canon"]):
            out[key] = rec
    return out


def _readHp(hpClient):
    """{month: (kWh, coverage)} from `hp_hourly`.

    One row per hour holding that hour's mean power, so the sum is already
    kWh. Coverage is hours present over hours in the month: January 2026 has
    689 of 744, and a number quoted without that is a 7 % understatement.
    Reported energy is scaled up to the whole month -- a gap in the recorder
    is not a month when the pump stood still.
    """
    out = {}
    # Rolled up to days in InfluxDB (26 000 hourly rows is a lot to ship for
    # 36 numbers) and to months here, because `group by time(30d)` does not
    # line up with calendar months and would smear every boundary. Days do
    # line up -- in local time, hence the tz(), or a month would lose its
    # first hour to the previous one.
    try:
        res = hpClient.query('select sum("power") as e, count("power") as n '
                             'from "hp_hourly" group by time(1d) '
                             "tz('Europe/Prague')")
    except Exception as e:
        log.warning("hp_hourly query failed: %s", e)
        return out
    acc = {}
    for p in res.get_points():
        key = p["time"][:7]
        v, n0 = p.get("e"), p.get("n")
        if not n0:
            continue
        e, n = acc.get(key, (0.0, 0))
        acc[key] = (e + (v or 0.0) / 1000.0, n + int(n0))
    today = date.today()
    for key, (e, n) in acc.items():
        hours = _monthDays(key) * 24
        if key == _monthKey(today):
            hours = (today.day - 1) * 24 + datetime.now().hour + 1
        cov = min(1.0, n / float(hours)) if hours else 0.0
        # Scaled up to the whole month: a gap in the recorder is not a month
        # the pump stood still for. Below half coverage there is nothing to
        # scale from and the month gets no figure -- better a hole than a
        # number built out of a quarter of a month. Zero with good coverage
        # IS a figure: in the summer of 2024 the pump simply did not run.
        out[key] = (e / cov, cov) if cov > 0.5 else (None, cov)
    return out


def monthlySeries(firstMonth="2023-12"):
    """The series the panel draws. `firstMonth` trims the long tail of
    meter-only months -- before InfluxDB there is a grid column and nothing
    to put beside it."""
    client = conf.Influx.getClient()
    hpClient = conf.Influx.getHpClient()

    meter = _readMeter(client)
    daily = _readDailyGrid(client)
    perDay, exactDay, quality = _allocate(meter, daily)
    monthly = _readMonthly(client)
    hp = _readHp(hpClient)

    gridByMonth = {}
    for d, (vt, nt) in perDay.items():
        key = _monthKey(d)
        a, b = gridByMonth.get(key, (0.0, 0.0))
        gridByMonth[key] = (a + vt, b + nt)

    # The part of each month that rests on readings alone, for the panel to
    # draw solid while it hatches the rest. See `_allocate`.
    measByMonth = {}
    for d, (vt, nt) in exactDay.items():
        key = _monthKey(d)
        measByMonth[key] = measByMonth.get(key, 0.0) + vt + nt

    keys = sorted(set(gridByMonth) | set(monthly) | set(hp))
    keys = [k for k in keys if k >= firstMonth]

    months = []
    for k in keys:
        vt, nt = gridByMonth.get(k, (None, None))
        inv = monthly.get(k, {})
        e, cov = hp.get(k, (None, None))
        months.append({
            "m": k,
            "grid": None if vt is None else round(vt + nt, 1),
            "grid_vt": None if vt is None else round(vt, 1),
            "grid_nt": None if nt is None else round(nt, 1),
            "grid_src": quality.get(k),
            "grid_meas": round(measByMonth.get(k, 0.0), 1) or None,
            "grid_est": round(inv.get("grid_est", 0.0), 1) or None,
            "house": round(inv["house"], 1) if inv.get("house") else None,
            "pv": round(inv["pv"], 1) if inv.get("pv") else None,
            "hp": None if e is None else round(e, 1),
            "hp_cov": round(cov, 2) if cov is not None else None,
        })

    years = {}
    for rec in months:
        y = rec["m"][:4]
        acc = years.setdefault(y, {"y": y, "grid": 0.0, "house": 0.0,
                                   "pv": 0.0, "hp": 0.0, "months": 0})
        for f in ("grid", "house", "pv", "hp"):
            acc[f] += rec[f] or 0.0
        acc["months"] += 1
    for acc in years.values():
        for f in ("grid", "house", "pv", "hp"):
            acc[f] = round(acc[f])

    return {"months": months,
            "years": [years[y] for y in sorted(years)],
            "meter_last": meter[-1][0].isoformat() if meter else None}
