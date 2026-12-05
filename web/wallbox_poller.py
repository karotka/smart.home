"""Wallbox session recorder — Feyree EV charger -> InfluxDB.

Watches the wallbox continuously but writes **only while the car is
actually drawing current**. Idle minutes cost one local Tuya poll and one
Redis key; they produce no InfluxDB points at all. That is deliberate:
the charger sits unplugged most of the day and a flat series of zeroes
would bury the few hours that carry information.

Two cadences, one loop:

    idle      poll every IDLE_INTERVAL_S, write nothing to InfluxDB
    charging  poll every CHARGE_INTERVAL_S, write every sample

A session closes after IDLE_SAMPLES_TO_CLOSE consecutive idle samples, so
a momentary zero mid-charge (the car pausing to balance, a pilot
renegotiation) does not split one session into two.

## Why every DPS is recorded raw

The vendor's private DPS range 101-125 is not in the Tuya cloud schema and
the community mappings disagree about the divisors — most sources read the
per-phase currents as tenths, one teardown as hundredths.

And the device does not volunteer its full set: a plain `status()` returned
21 DPS with no 112, 116 or 117 in them. Naming 112 in `updatedps()` brought
back 24, the other two included. So the DPS list is not a fixed property of
the firmware to be written down once — it is whatever was last asked for.

So this does not poll a fixed list and does not trust a mapping. What it
*stores* is a deliberate subset, SAMPLE_DPS below: the raw `dp_<n>` of every
DPS that carries information on this unit, plus the three derived fields
worth querying directly (`power_w`, `current_total_a`, `charging`).

Raw is kept and the derived duplicates are not. `voltage_l1_v` is exactly
`dp_102 * 0.1` and storing both doubles the cost of the same number, so a
chart multiplies by 0.1 instead. The raw side is the one kept because it is
the record of truth: a wrong divisor is then a one-line fix on stored data
rather than a re-test.

Left out on purpose, after a first real session showed them constant:
`dp_113` (`Max16A`, a capability), `dp_115`/`116`/`117` (`Set32A`/`40A`/
`50A`, inert while `dp_113` is `Max16A`), `dp_121`/`dp_122` (read-only
display mirrors of `dp_118`/`dp_119`), `dp_123` (RFID), `dp_125`. If one of
them ever matters, add it here — a field added later simply starts being
recorded, and the old points stay as they are.

The divisors are settled, not guessed: the charger's own display read
15 °C / 08 A / 227.8 V / 7.3 A against dp_110=157, dp_114=8, dp_102=2278,
dp_105=73 — tenths throughout. The one teardown reading them as hundredths
does not describe this unit.

## What the session summary is and is not

`wallbox_session` holds **one number per session per calendar day**: the
energy in **whole watt-hours**. Nothing else — the day is the point's own
timestamp:

    SELECT sum(energy_wh) FROM wallbox_session WHERE time > now() - 30d
    SELECT sum(energy_wh) / 1000 FROM wallbox_session
      WHERE time > now() - 30d GROUP BY time(1d) tz('Europe/Prague')

Duration, peak, average, sample count and the DPS counters are computed and
go to the **journal** when a session closes, because that is where they are
read — when something looks wrong. They are not stored, because every one of
them is recoverable from the `wallbox` series, which is the authority anyway.

A charge that runs over midnight is therefore **two points**, not one, so
that a per-day display does not have to decide how to apportion a session
that belongs to both days. The split is exact: power is interpolated to the
boundary and integrated up to it, so the segments sum to the whole session
and no watt-hour is counted twice or lost.

The segment point is timestamped one second before midnight, i.e. inside the
day it describes, so `GROUP BY time(1d)` puts it on the right day. The final
point carries the time the session closed. Which of the two a point is, and
which session it belonged to, is in the journal and not in the series — a
per-day total does not need it.

It is not the authority. The per-sample `wallbox` series is, and the same
answer comes out of it with `integral(power_w)` if the summary is ever in
doubt. A restart mid-charge loses the accumulator and therefore that one
summary point; it does not lose the session, because every sample was
already written as it happened.

## Resuming a stuck charge

**If the connector is in the car, the car should be charging.** Scheduling is
not this program's business — it is set in the car's own app — so any state
where the cable is plugged in and no current flows is treated as something to
fix, and the poller writes to the charger to fix it.

It does that because the charger latches. Measured 2026-12-05: with
`dp_119` (`SetDefineTime`) at 1 hour, the charge stopped at exactly
`01:00:00`, went to `finish`, and then **would not restart** — a plain
`dp_124` = `OpenCharging` changed nothing. Only clearing the duration
started it, within 3 s. So the recovery is, in this order:

    dp_124 = OpenCharging     (if it is not already)
    dp_119 = 0                (no duration limit)

⚠ **This erases a duration limit set on the charger itself.** That is the
point — the limit is what strands the charge — but if a timer is ever wanted
it has to live in the car's app, not in `dp_119`, or this will wipe it.

### Why it is bounded, and tries rather than insists

`finish` means "not charging". It does **not** distinguish "the car is full"
from "the charger latched off", and nothing else in the DPS does either. So
this cannot be a loop that keeps trying: it waits RESUME_AFTER_IDLE_S to be
sure the state is settled, then makes at most RESUME_MAX_TRIES attempts
RESUME_COOLDOWN_S apart, and then stops and leaves the charger alone until
the connector is pulled.

### How a car that is simply full is told apart

There is **no DPS for "the car reported done"**. `finish` is the vendor's
"charged" state, but this unit also uses it for a charge the timer cut off,
so the state alone decides nothing. The only discriminator available is
**whether the charger is already set to charge**: if `dp_124` is
`OpenCharging` and `dp_119` is 0 and no current flows, the one refusing is
the car.

That check is made before anything is spent on it — before the cooldown and
without using up a try — so the conclusion is reached on the next poll
rather than five minutes later.

A full car therefore costs **at most one write**: the charger puts `dp_124`
back to `WaitOperation` when a charge ends (measured 2026-12-05: `finish`
together with `WaitOperation`), so there is one thing left to try, the write
lands, the car still does not draw, and that answers the question. Not zero,
but one per plug-in rather than one every 30 s.

The counter resets when charging has held for RESUME_SETTLED_S — so a later
interruption gets fresh attempts — and everything resets on `no_connet`,
which is the one unambiguous signal that a human was at the car.

Every attempt is logged with the state and the alarm word that provoked it.
Only one failure mode has been seen so far (the latched duration) and one
that this cannot fix (alarm 512, which needed the connector pulled), so the
journal is where the rest of them will be learned from.

## Why a fresh connection per poll, and not a persistent socket

Measured on this charger, 2026-12-05. On a newly opened connection
`status()` returns all 24 DPS. On a **persistent** socket every poll after
the first returns exactly one — whichever DPS the device happened to push
next:

    poll 0: 24 dps
    poll 1:  1 dps -> ['105']
    poll 2:  1 dps -> ['107']

That is fine for an event listener and wrong for a sampler: a sample would
carry whatever subset arrived, the rest would have to come from a cache,
and a flat power reading would be indistinguishable from a stale one. With
the socket closed between polls the device answers in full every time, in
0.2 to 2.2 s. Six connects a minute while charging is a price worth paying
for samples that are complete by construction.

It also makes the IP refresh free: the snapshot is re-read on every poll,
so `tuya_rediscover.py` moving the charger to a new address is picked up
within one cycle instead of needing a restart.

Self-contained on purpose, same as lights_poller.py: no `config.py` import,
because that pulls pandas / influxdb / pythonjsonlogger and those live in
the docker image, not on the host. Runs on the **host** — the container is
bridge-networked and the device list comes from the gitignored snapshot.
"""
import argparse
import configparser
import json
import logging
import os
import pickle
import time
import urllib.parse
import urllib.request

import redis
import tinytuya


DEVICE_ID = "bf1c0e7339ecc87ceb6grd"      # cloud name "Wall box", category qccdz

IDLE_INTERVAL_S        = 30
CHARGE_INTERVAL_S      = 10
IDLE_SAMPLES_TO_CLOSE  = 6                # ~1 min of zeroes ends a session
TUYA_SOCK_TIMEOUT      = 5
TUYA_RETRY             = 2

MEASUREMENT         = "wallbox"
SESSION_MEASUREMENT = "wallbox_session"
REDIS_KEY           = "wallbox_state"

# Auto-resume. See the docstring for why it is bounded rather than insistent.
AUTO_RESUME         = True
RESUME_AFTER_IDLE_S = 120     # plugged in and not charging for this long
RESUME_COOLDOWN_S   = 300     # between attempts
RESUME_MAX_TRIES    = 3       # per stuck episode
RESUME_SETTLED_S    = 120     # charging this long clears the attempt count

# dp_101 when nothing is plugged in. The one state that means a human was at
# the car, so it is what resets the attempt count.
STATE_UNPLUGGED = "no_connet"

# A sample counts as charging above these. Both are well clear of sensor
# noise on an idle charger, which reads exact zeros.
CHARGING_MIN_W = 50.0
CHARGING_MIN_A = 0.2

# DPS we ask the device to refresh before reading. Tuya returns the last
# value it pushed, which on a quiet charger can be minutes stale.
REFRESH_DPS = [101, 102, 103, 104, 105, 106, 107, 109, 110, 112, 114,
               10, 118, 119, 120, 124]

# The DPS actually stored, raw as dp_<n>. Everything else the device returns
# is read (it is free, it comes in the same answer) and dropped. See the
# docstring for what is left out and why.
SAMPLE_DPS = ("10", "101", "102", "103", "104", "105", "106", "107", "109",
              "110", "112", "114", "118", "119", "120", "124")

# The derived fields worth storing next to the raw DPS. The rest of DERIVED
# is a unit conversion of a single raw DPS and would store the same number
# twice.
SAMPLE_DERIVED = ("power_w", "current_total_a")

# dp -> (field name, multiplier). Multiplier, not divisor, so the mapping
# reads the way the unit conversion does: dp_109 * 100 = watts.
# Confirmed against the charger's display — see the module docstring.
DERIVED = {
    "102": ("voltage_l1_v",      0.1),
    "103": ("voltage_l2_v",      0.1),
    "104": ("voltage_l3_v",      0.1),
    "105": ("current_l1_a",      0.1),
    "106": ("current_l2_a",      0.1),
    "107": ("current_l3_a",      0.1),
    "110": ("temperature_c",     0.1),
    "112": ("energy_dp_kwh",     0.1),
    "114": ("set_current_a",     1.0),
}

HERE          = os.path.dirname(os.path.abspath(__file__))
CONFIG_INI    = os.path.join(HERE, "conf", "config.ini")
SNAPSHOT_JSON = os.path.join(HERE, "conf", "snapshot.json")

log = logging.getLogger("wallbox_poller")


# ---------------------------------------------------------------- config

def _loadIni():
    cp = configparser.ConfigParser()
    cp.read(CONFIG_INI)
    return cp


def _loadDevice():
    """The wallbox row from snapshot.json.

    Re-read on every connect so tuya_rediscover.py's IP and key refresh
    propagates without restarting this service — the charger has no
    static-IP option in the app either.
    """
    with open(SNAPSHOT_JSON) as f:
        snap = json.load(f)
    for d in snap.get("devices", []):
        if d.get("id") == DEVICE_ID:
            return d
    raise RuntimeError(
        "wallbox %s missing from snapshot.json — add it with ver 3.5 "
        "(3.3 and 3.4 answer Err 914)" % DEVICE_ID)


_bound = None


def _device():
    """A fresh, non-persistent client. See the docstring for why it is not
    held open. Logged only when the address or protocol actually moves, so
    a cycle every 10 s does not fill the journal."""
    global _bound
    dev = _loadDevice()
    d = tinytuya.Device(
        dev_id=dev["id"], address=dev["ip"], local_key=dev["key"])
    d.set_version(float(dev.get("ver", 3.5)))
    d.set_socketTimeout(TUYA_SOCK_TIMEOUT)
    d.set_socketRetryLimit(TUYA_RETRY)
    binding = (dev["ip"], dev.get("ver"))
    if binding != _bound:
        log.info("bound to %s at %s, protocol %s",
                 dev.get("name", DEVICE_ID), dev["ip"], dev.get("ver"))
        _bound = binding
    return d


# ---------------------------------------------------------------- reading

# A complete answer carries these. Without them `derive` would fall back to
# a computed zero and the loop would read an active charge as idle, so a
# short answer is dropped rather than half-trusted.
REQUIRED_DPS = {"105", "109"}


def _close(d):
    try:
        d.close()
    except Exception:
        pass


def poll(d):
    """{dps str -> value} for one complete reading, or None."""
    try:
        d.updatedps(index=REFRESH_DPS)
    except Exception as e:
        log.debug("updatedps failed, reading what the device offers: %s", e)
    st = d.status()
    if not isinstance(st, dict) or "dps" not in st:
        log.warning("no dps in status: %r", st)
        return None
    dps = {str(k): v for k, v in st["dps"].items()}
    missing = REQUIRED_DPS - set(dps)
    if missing:
        log.warning("partial answer (%d dps, missing %s) — sample dropped",
                    len(dps), ",".join(sorted(missing)))
        return None
    return dps


def derive(dps):
    """Derived fields plus the two numbers the loop decides on."""
    out = {}
    for dp, (name, mult) in DERIVED.items():
        v = dps.get(dp)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[name] = float(v) * mult

    currents = [out[k] for k in ("current_l1_a", "current_l2_a", "current_l3_a")
                if k in out]
    out["current_total_a"] = sum(currents) if currents else 0.0

    # Power is summed per phase from U*I rather than taken from dp_109.
    #
    # ⚠ dp_109 is not an independent measurement of real power. Measured over
    # the first real session (361 samples, 2026-12-05): dp_109 equals
    # floor(U*I / 100) on 96.1 % of samples and round(U*I / 100) on 23.1 %,
    # i.e. it is the same figure truncated down to 0.1 kW. Truncation only
    # ever loses, so an integral built on it runs systematically low.
    #
    # The charger's own counter settles which is right. At all 16 increments
    # of dp_112 the U*I integral sat within 0.25 % of the expected multiple
    # of 0.1 kWh, while the dp_109 integral drifted linearly to -4.1 %
    # (1.534 vs 1.596 kWh at the 1.60 kWh mark). So U*I is what the charger
    # itself counts, and an earlier reading of the 4 % gap as a 0.96 power
    # factor was wrong — it is quantisation, not reactive power.
    #
    # dp_109 is still written raw as dp_109; this only decides what the
    # derived power, and therefore the energy integral, is built from.
    p = 0.0
    for ph in ("l1", "l2", "l3"):
        u, i = out.get("voltage_%s_v" % ph), out.get("current_%s_a" % ph)
        if u and i:
            p += u * i
    if p == 0.0 and isinstance(dps.get("109"), (int, float)):
        # Only if the per-phase values are missing entirely.
        p = float(dps["109"]) * 100.0
        out["power_from_dp109"] = 1.0
    # Same reason as session_point: U*I summed over three phases produces a
    # float tail (1679.4900000000002) that no sensor here justifies. 0.1 W
    # and 0.01 A are finer than the device resolves.
    out["power_w"] = round(p, 1)
    out["current_total_a"] = round(out["current_total_a"], 2)

    return out


def counter(dps):
    """The charger's own energy counter (dp_112, 0.1 kWh steps), or None.

    It resets when the connector is pulled and not when a charge restarts,
    so it is only ever useful as a difference.
    """
    v = dps.get("112")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def isCharging(derived):
    return (derived.get("power_w", 0.0) >= CHARGING_MIN_W
            or derived.get("current_total_a", 0.0) >= CHARGING_MIN_A)


def dayBoundary(t0, t1):
    """Local midnight strictly after t0 and at or before t1, else None.

    Compared on the calendar date and rebuilt with mktime, so the DST
    changeover is the platform's problem and not a 86400 s grid that drifts
    an hour twice a year. If a stall somehow spanned more than one midnight
    only the last one is returned — the caller integrates nothing across a
    gap that long anyway (see Session.add's 600 s guard).
    """
    a, b = time.localtime(t0), time.localtime(t1)
    if (a.tm_year, a.tm_mon, a.tm_mday) == (b.tm_year, b.tm_mon, b.tm_mday):
        return None
    mid = time.mktime((b.tm_year, b.tm_mon, b.tm_mday, 0, 0, 0, 0, 0, -1))
    return mid if t0 < mid <= t1 else None


# ---------------------------------------------------------------- writing

def _field(k, v):
    if isinstance(v, str):
        return '%s="%s"' % (k, v.replace("\\", "\\\\").replace('"', '\\"'))
    if isinstance(v, bool):
        return "%s=%s" % (k, float(v))
    return "%s=%s" % (k, float(v))


def line_protocol(measurement, fields, ts=None):
    """One point. Every numeric field is a float, including booleans.

    InfluxDB pins a field's type on first write and rejects a later point
    that disagrees. The charger's DPS are undocumented, so committing to
    int for any of them risks a silently dropped series the day the
    firmware sends 0.5 — float costs nothing and cannot conflict.

    `ts` (unix seconds) overrides the server clock. Only the midnight
    segment point needs it, and it needs it badly: a point describing
    yesterday has to carry yesterday's time or every per-day query puts it
    on the wrong day.
    """
    line = measurement + " " + ",".join(
        _field(k, v) for k, v in sorted(fields.items()) if v is not None)
    if ts is not None:
        line += " %d" % int(ts * 1e9)
    return line


def write(influx, line):
    host, port, db_name = influx
    url = "http://%s:%s/write?%s" % (
        host, port, urllib.parse.urlencode({"db": db_name}))
    req = urllib.request.Request(url, data=line.encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        if r.status not in (200, 204):
            raise RuntimeError("influx returned %s" % r.status)


def sample_fields(dps, derived, charging):
    """One sample as InfluxDB fields: SAMPLE_DPS raw, SAMPLE_DERIVED, and
    the flag that says which side of the threshold this sample fell on.

    `charging` is a parameter and not a constant because samples inside the
    grace window are written with it clear — a pause mid-session is data,
    and a flag the caller has to remember to patch is a flag that will
    eventually be wrong.
    """
    fields = {}
    for name in SAMPLE_DERIVED:
        if name in derived:
            fields[name] = derived[name]
    for dp in SAMPLE_DPS:
        v = dps.get(dp)
        if isinstance(v, (str, int, float, bool)):
            fields["dp_" + dp] = v
    fields["charging"] = 1.0 if charging else 0.0
    return fields


# ---------------------------------------------------------------- session

class Session:
    """Accumulator for one charging session, split by calendar day.

    Integrates power over real elapsed time rather than assuming the poll
    interval held — a missed poll or a retry makes the nominal interval a
    lie, and this figure is the cross-check the DPS energy counter is
    measured against.

    The accumulators are **per segment**, where a segment is one calendar
    day of one session; `session_start` and `segment` are what tie the
    segments of an over-midnight charge back together. Everything outside
    this class deals in segments, which is why `summary()` describes one.
    """

    def __init__(self, now, derived, dps):
        self.session_start = now
        self.segment = 0
        self.total_energy_wh = 0.0
        self._openSegment(now, derived.get("power_w", 0.0), counter(dps))

    def _openSegment(self, now, power_w, dp112):
        self.start = now
        self.prev_t = now
        self.prev_p = power_w
        self.last_charge_t = now
        self.energy_wh = 0.0
        self.charge_s = 0.0
        self.power_max = power_w
        self.power_sum = power_w
        self.samples = 1
        # Only the charger's own energy counter is tracked, and only to put
        # it in the journal next to our integral. The rest of the DPS used
        # to be carried here for a summary that no longer stores them.
        self.dp112_first = dp112
        self.dp112_last = dp112

    def add(self, now, derived, dps, charging):
        p = derived.get("power_w", 0.0)
        dt = now - self.prev_t
        if 0 < dt < 600:                       # ignore a clock jump or a long stall
            self.energy_wh += (self.prev_p + p) / 2.0 * dt / 3600.0
            if charging:
                self.charge_s += dt
        self.prev_t, self.prev_p = now, p
        if charging:
            self.last_charge_t = now
        self.power_max = max(self.power_max, p)
        self.power_sum += p
        self.samples += 1
        c = counter(dps)
        if c is not None:
            self.dp112_last = c

    def splitAt(self, mid, p_mid, charging):
        """Close this segment at `mid` and open the next one there.

        Returns the finished segment's summary. The straddling poll interval
        is integrated in two halves — up to `mid` with the interpolated
        power, from `mid` with the same value — so the two days sum to the
        session exactly. Dropping it instead would quietly lose one interval
        of energy per midnight; attributing it to one day would move ~5 Wh
        across the boundary, which is small but wrong on purpose, and the
        interpolation costs one line.

        The boundary counts as a sample in both segments. That is a
        deliberate double-count of one reading: `samples` exists to judge
        how well a segment was covered, and both segments genuinely have an
        endpoint there.
        """
        dt = mid - self.prev_t
        if 0 < dt < 600:
            self.energy_wh += (self.prev_p + p_mid) / 2.0 * dt / 3600.0
            if charging:
                self.charge_s += dt
                self.last_charge_t = mid
        self.prev_t, self.prev_p = mid, p_mid
        if charging:
            self.last_charge_t = mid
        s = self.summary(mid, partial=True)
        self.total_energy_wh += self.energy_wh
        self.segment += 1
        self._openSegment(mid, p_mid, self.dp112_last)
        return s

    def summary(self, now, partial=False):
        # Ends at the last sample that was actually drawing, not at the
        # sample that closed the session — the grace window is how the
        # session is detected as over, not part of the charge.
        #
        # pause_s is derived from duration rather than accumulated, so the
        # two cannot disagree: time spent not drawing *inside* the session
        # is what is wanted, and the closing grace window sits outside it.
        # Accumulating it directly reported 2400 s of pause inside a 3000 s
        # session, 1800 s of which was the grace window.
        duration = max(1.0, self.last_charge_t - self.start)
        return {
            "duration_s":     duration,
            "pause_s":        max(0.0, duration - self.charge_s),
            "energy_int_kwh": self.energy_wh / 1000.0,
            "power_max_w":    self.power_max,
            "power_avg_w":    self.power_sum / self.samples,
            "samples":        self.samples,
            "segment":        self.segment,
            "partial":        partial,
            "dp_112_first":   self.dp112_first,
            "dp_112_last":    self.dp112_last,
        }

def session_point(summary):
    """What is stored from a closed segment: the energy, and nothing else.

    The day it belongs to is the point's own timestamp. Everything else in
    the summary is recoverable from the `wallbox` series, so storing it a
    second time only costs disk — it goes to the journal instead.

    Derived from the summary rather than read off the accumulator, because
    the accumulator is reset the moment a segment closes and reading it a
    line too late would silently store an energy one interval short.
    """
    # Whole watt-hours, not kWh. The charger's own counter steps in 0.1 kWh
    # and the integral agrees with it to a few tenths of a percent, so
    # 1.6836994358404385 was noise dressed as precision. In Wh the same
    # number is the integer 1684: nothing to round in a query, nothing to
    # mis-read in a table, and no float tail to store or compress.
    #
    # Divide by 1000 for kWh:
    #   SELECT sum(energy_wh) / 1000 FROM wallbox_session
    #     WHERE time > now() - 30d GROUP BY time(1d) tz('Europe/Prague')
    return {"energy_wh": float(round(summary["energy_int_kwh"] * 1000.0))}


class Resumer:
    """Puts a stuck charge back on, within the bounds in the docstring.

    All the state is in memory and all of it is per plug-in. A restart
    therefore forgets how many attempts have been made, which is the safe
    direction to forget in: it re-arms rather than giving up.
    """

    def __init__(self):
        self.tries = 0
        self.stuck_since = None
        self.charging_since = None
        # None and not 0.0: with a timestamp the cooldown compares against,
        # the first attempt would only escape the cooldown because epoch
        # seconds happen to be a big number. A test with a clock starting at
        # zero caught it.
        self.last_try = None
        self.gave_up = False

    def reset(self, why):
        if self.tries or self.stuck_since is not None or self.gave_up:
            log.info("resume state cleared (%s)", why)
        self.tries = 0
        self.stuck_since = None
        self.last_try = None
        self.gave_up = False

    def consider(self, d, now, dps, charging, dry_run):
        state = dps.get("101")

        if state == STATE_UNPLUGGED:
            self.charging_since = None
            self.reset("connector out")
            return

        if charging:
            self.stuck_since = None
            if self.charging_since is None:
                self.charging_since = now
            elif now - self.charging_since >= RESUME_SETTLED_S:
                self.reset("charging settled")
            return

        # Plugged in, not charging. Wait for the state to settle before
        # believing it — the gap between two sessions, a pilot
        # renegotiation and a car balancing its pack all look like this for
        # a few seconds.
        self.charging_since = None
        if self.stuck_since is None:
            self.stuck_since = now
            return
        if now - self.stuck_since < RESUME_AFTER_IDLE_S or self.gave_up:
            return

        # What is there to do, before anything is spent finding out. This
        # order is the one that worked on 2026-12-05: the start command
        # first, then the duration, because the duration is what releases it.
        todo = []
        if dps.get("124") != "OpenCharging":
            todo.append(("124", "OpenCharging"))
        if dps.get("119") != 0:
            todo.append(("119", 0))

        # Nothing to do means the charger is already set to charge and the
        # car still is not drawing. **That is the closest thing to the car
        # reporting "done" that these DPS offer** — there is no dedicated
        # flag for it, and `finish` is the state for both a full car and a
        # charge the timer cut off. So this is where it stops, immediately
        # rather than after the cooldown, and without spending a try: the
        # question has already been answered by the charger's own settings.
        if not todo:
            log.info("plugged in, not charging, and the charger is already "
                     "set to charge (state %r, alarm %s) — reading that as "
                     "the car being done, or a fault we have no recipe for. "
                     "Leaving it alone until the connector is pulled.",
                     state, dps.get("10"))
            self.gave_up = True
            return

        if self.tries >= RESUME_MAX_TRIES:
            log.warning("plugged in and not charging after %d attempts "
                        "(state %r, alarm %s) — leaving the charger alone "
                        "until the connector is pulled",
                        self.tries, state, dps.get("10"))
            self.gave_up = True
            return
        if self.last_try is not None and now - self.last_try < RESUME_COOLDOWN_S:
            return

        self.tries += 1
        self.last_try = now
        log.info("resume attempt %d/%d: state %r, alarm %s, dp_119=%r, "
                 "dp_124=%r", self.tries, RESUME_MAX_TRIES, state,
                 dps.get("10"), dps.get("119"), dps.get("124"))

        if dry_run:
            log.info("  dry run, would write %s", todo)
            return
        for dp, value in todo:
            try:
                d.set_value(dp, value)
                log.info("  wrote dp_%s = %r", dp, value)
            except Exception as e:
                log.warning("  write dp_%s = %r failed: %s", dp, value, e)


# ---------------------------------------------------------------- loop

def _redis_state(db, charging, derived, dps, session, resumer=None):
    """Live state for a future UI. Written idle too, so a page can say
    'not charging' without opening a socket to the charger."""
    payload = {
        "ts":        int(time.time()),
        "charging":  bool(charging),
        "power_w":   derived.get("power_w"),
        "current_a": derived.get("current_total_a"),
        "set_a":     derived.get("set_current_a"),
        "status":    dps.get("101"),
        "max_a":     dps.get("113"),
        # Whole charge and the part of it that falls on today, because a
        # display that shows a per-day figure needs the day's number and a
        # display that shows "this charge" needs the other one.
        "session_kwh": ((session.total_energy_wh + session.energy_wh) / 1000.0
                        if session else None),
        "today_kwh":   (session.energy_wh / 1000.0) if session else None,
        "session_start": int(session.session_start) if session else None,
        "resume_tries":  resumer.tries if resumer else 0,
        "resume_gave_up": bool(resumer.gave_up) if resumer else False,
    }
    try:
        db.set(REDIS_KEY, pickle.dumps(payload))
    except Exception as e:
        log.warning("redis write failed: %s", e)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true",
                    help="one poll, print it, write nothing, exit")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the loop but never write to InfluxDB or the charger")
    ap.add_argument("--no-resume", action="store_true",
                    help="never write to the charger, only record")
    args = ap.parse_args()

    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s",
                        level=logging.INFO)

    cp = _loadIni()
    influx = (cp["Influx"].get("host"), cp["Influx"].get("port"),
              cp["Influx"].get("db"))

    if args.once:
        d = _device()
        dps = poll(d)
        if dps is None:
            raise SystemExit("no answer from the charger")
        derived = derive(dps)
        print("\n-- raw dps --")
        for k in sorted(dps, key=lambda x: int(x)):
            print("  %-5s %r" % (k, dps[k]))
        print("\n-- derived --")
        for k in sorted(derived):
            print("  %-18s %s" % (k, derived[k]))
        print("\ncharging: %s" % isCharging(derived))
        print("\n-- line it would write --\n%s"
              % line_protocol(MEASUREMENT,
                              sample_fields(dps, derived, isCharging(derived))))
        return

    db = redis.Redis(cp["Db"]["host"], int(cp["Db"]["port"]))
    log.info("wallbox_poller started: idle %ds, charging %ds, db %s",
             IDLE_INTERVAL_S, CHARGE_INTERVAL_S, influx[2])

    session = None
    idle_run = 0
    resumer = Resumer() if AUTO_RESUME and not args.no_resume else None
    log.info("auto-resume: %s", "on" if resumer else "off")

    while True:
        t0 = time.time()
        interval = CHARGE_INTERVAL_S if session else IDLE_INTERVAL_S
        try:
            d = _device()
            dps = poll(d)
            if dps is None:
                # Already logged. A gap in the series is honest; a sample
                # assembled from a partial answer would not be.
                _close(d)
                time.sleep(max(1.0, interval - (time.time() - t0)))
                continue

            derived = derive(dps)
            charging = isCharging(derived)
            now = time.time()

            # Before the connection is dropped, because a resume writes on
            # it. Decided on this sample, so it never acts on a stale read.
            if resumer is not None:
                resumer.consider(d, now, dps, charging, args.dry_run)
            _close(d)

            # The day boundary is handled before the sample is accumulated:
            # once add() has moved prev_t past midnight the interval can no
            # longer be split, so this has to come first.
            if session is not None:
                mid = dayBoundary(session.prev_t, now)
                if mid is not None:
                    p = derived.get("power_w", 0.0)
                    span = now - session.prev_t
                    p_mid = (session.prev_p + (p - session.prev_p)
                             * (mid - session.prev_t) / span) if span > 0 else p
                    seg = session.splitAt(mid, p_mid, charging)
                    log.info("midnight: segment %d closed at %.3f kWh over "
                             "%.0f min, charge continues (%s)",
                             seg["segment"], seg["energy_int_kwh"],
                             seg["duration_s"] / 60.0, seg)
                    if not args.dry_run:
                        write(influx, line_protocol(
                            SESSION_MEASUREMENT, session_point(seg),
                            ts=mid - 1.0))

            if charging:
                idle_run = 0
                if session is None:
                    session = Session(now, derived, dps)
                    log.info("session started: %.0f W, %s A set, status %r",
                             derived.get("power_w", 0), derived.get("set_current_a"),
                             dps.get("101"))
                else:
                    session.add(now, derived, dps, True)
                if not args.dry_run:
                    write(influx, line_protocol(
                        MEASUREMENT, sample_fields(dps, derived, True)))
            elif session is not None:
                idle_run += 1
                # Keep recording through the grace window: a pause inside a
                # session is data, and dropping it would leave a hole that
                # looks like a missed poll.
                if not args.dry_run:
                    write(influx, line_protocol(
                        MEASUREMENT, sample_fields(dps, derived, False)))
                session.add(now, derived, dps, False)
                if idle_run >= IDLE_SAMPLES_TO_CLOSE:
                    s = session.summary(now)
                    total = (session.total_energy_wh + session.energy_wh) / 1000.0
                    # The detail goes here and not into InfluxDB: this is
                    # where it is read, which is when something looks wrong.
                    log.info("session ended: %.2f kWh over %.0f min, peak "
                             "%.0f W, whole charge %.2f kWh (%s)",
                             s["energy_int_kwh"], s["duration_s"] / 60.0,
                             s["power_max_w"], total, s)
                    if not args.dry_run:
                        write(influx, line_protocol(
                            SESSION_MEASUREMENT, session_point(s)))
                    session = None
                    idle_run = 0

            _redis_state(db, charging, derived, dps, session, resumer)

        except Exception as e:
            # A charger switched off at the breaker, or moved by DHCP, must
            # not kill the recorder — the next cycle rebuilds the client from
            # the snapshot anyway. Never die here.
            log.warning("cycle failed (%s), retrying next cycle", e)

        time.sleep(max(1.0, interval - (time.time() - t0)))


if __name__ == "__main__":
    main()
