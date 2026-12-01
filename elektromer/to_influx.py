#!/usr/bin/python3
"""Push the hand-written meter readings into InfluxDB.

`data.csv` is the master -- it is what gets edited when a reading is taken and
what the notebook reads. But the web container bind-mounts only `web/`, so the
panel cannot see this directory at all. InfluxDB is the one place both sides
already talk to, so the readings go there as measurement **`elektromer`** in db
`invertor`, two integer fields:

    vt   high-tariff counter state [kWh]
    nt   low-tariff counter state [kWh]

They are **counter states, not consumption** -- same as the CSV. Whoever wants
energy takes the difference of two rows.

Points are keyed by the reading's local midnight, so re-running this is a no-op
for rows that are already there and an overwrite for a row that was corrected.
Safe to run from cron; it is how a reading added by `git pull` reaches the panel
without anyone remembering a second step.

    ./to_influx.py              # sync, print what changed
    ./to_influx.py --dry-run    # say what it would write and exit
"""

import csv
import os
import sys
import configparser
from datetime import datetime, timezone

from influxdb import InfluxDBClient

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(BASE_DIR, "data.csv")
# The repo's one InfluxDB config. Read rather than duplicated, so a host or
# port change does not leave this script pointing at nothing.
CONFIG_PATH = os.path.join(BASE_DIR, os.pardir, "web", "conf", "config.ini")

MEASUREMENT = "elektromer"


def readCsv(path=CSV_PATH):
    """[(date, vt, nt)] oldest first.

    Raises on anything it cannot parse: the file is hand-edited and a typo
    must stop the sync, not become a silent gap in the series.
    """
    rows = []
    with open(path, newline="") as fh:
        for n, rec in enumerate(csv.reader(fh), start=1):
            if n == 1:                                  # header
                continue
            if not rec or not rec[0].strip():
                continue
            try:
                day = datetime.strptime(rec[0].strip(), "%Y-%m-%d").date()
                vt, nt = int(rec[1]), int(rec[2])
            except (IndexError, ValueError) as e:
                raise ValueError("%s line %d: %r (%s)" % (path, n, rec, e))
            rows.append((day, vt, nt))

    rows.sort(key=lambda r: r[0])
    days = [r[0] for r in rows]
    if len(set(days)) != len(days):
        raise ValueError("duplicate reading dates in %s" % path)
    return rows


def checkMonotonic(rows):
    """Counter states can only grow. Returns the offending pairs.

    This does not stop the sync -- the readings are transcribed as they were
    read and are not repaired by guesswork (see README, the January/February
    2026 case) -- but it has to be visible every time, or a transcription
    error turns into a month with negative consumption on the panel.
    """
    bad = []
    for (d0, vt0, nt0), (d1, vt1, nt1) in zip(rows, rows[1:]):
        if vt1 < vt0 or nt1 < nt0:
            bad.append((d0, vt0, nt0, d1, vt1, nt1))
    return bad


def getClient():
    config = configparser.ConfigParser()
    if not config.read(CONFIG_PATH):
        raise SystemExit("cannot read %s" % CONFIG_PATH)
    sec = config["Influx"]
    return InfluxDBClient(host=sec.get("host").strip(),
                          port=int(sec.get("port")),
                          database=sec.get("db").strip())


def existing(client):
    """{date: (vt, nt)} already in InfluxDB."""
    out = {}
    try:
        res = client.query('select "vt", "nt" from "%s"' % MEASUREMENT)
    except Exception as e:                      # measurement not there yet
        print("query failed (%s) -- treating InfluxDB as empty" % e)
        return out
    for p in res.get_points():
        day = datetime.strptime(p["time"][:10], "%Y-%m-%d").date()
        out[day] = (p.get("vt"), p.get("nt"))
    return out


def main():
    dry = "--dry-run" in sys.argv[1:]

    rows = readCsv()
    bad = checkMonotonic(rows)
    for d0, vt0, nt0, d1, vt1, nt1 in bad:
        print("WARNING counter runs backwards: %s VT %d NT %d -> %s VT %d NT %d"
              % (d0, vt0, nt0, d1, vt1, nt1), file=sys.stderr)

    client = getClient()
    have = existing(client)

    points = []
    for day, vt, nt in rows:
        if have.get(day) == (vt, nt):
            continue
        # ⚠ UTC midnight, deliberately. The reading is a DATE -- a label, not
        # a moment -- and this is how `invertor_daily` stamps its day labels
        # too, so the two series line up. Writing local midnight instead puts
        # the point at 23:00 the previous day in CET, and every reader that
        # does the obvious `time[:10]` then has the whole series off by one
        # day: it cost an evening here before the off-by-one showed up as the
        # last reading reading "30. 11." for a meter read on 1 December.
        stamp = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        points.append({
            "measurement": MEASUREMENT,
            "time": stamp.isoformat(),
            "fields": {"vt": int(vt), "nt": int(nt)},
        })

    print("%d readings in %s, %d already in InfluxDB, %d to write"
          % (len(rows), os.path.basename(CSV_PATH), len(have), len(points)))
    for p in points:
        print("  %s  vt=%d nt=%d" % (p["time"][:10], p["fields"]["vt"],
                                     p["fields"]["nt"]))
    if dry or not points:
        return

    client.write_points(points)
    print("written")


if __name__ == "__main__":
    main()
