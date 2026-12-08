"""
An entire file for you to expand. Add methods here, and the client should be
able to call them with json-rpc without any editing to the pipeline.
"""
#import RPi.GPIO as gpio

from config import conf, sendReq
import energy_daily
import energy_monthly
import utils
import pickle
import http.client
import logging
import time
import tinytuya
import pandas as pd
import json
import threading
from concurrent.futures import ThreadPoolExecutor


log = logging.getLogger('web')

HP_DEVICE_ID = "bf06f140ee20807fdaalyq"


class _HpTuyaProxy:
    """Lazy heat-pump tinytuya client that rebinds when the snapshot
    moves to a new IP. conf.Tuya.devices is reloaded on every read
    (mtime-watched in config.py), so a DHCP shuffle followed by a
    `tuya_rediscover.py --write` is enough to point at the new IP —
    no container restart needed.
    """

    def __init__(self):
        self._ip = None
        self._dev = None

    def _ensure(self):
        entry = conf.Tuya.devices.get(HP_DEVICE_ID)
        if not entry:
            raise RuntimeError("heat pump %s missing from snapshot.json"
                               % HP_DEVICE_ID)
        ip = entry.get("ip")
        if ip == self._ip and self._dev is not None:
            return
        self._dev = tinytuya.OutletDevice(
            dev_id=HP_DEVICE_ID,
            address=ip,
            version=float(entry.get("ver", 3.3)),
        )
        self._ip = ip
        log.info("hp tuya client rebound to %s", ip)

    def __getattr__(self, name):
        self._ensure()
        return getattr(self._dev, name)


hpTuya = _HpTuyaProxy()

# Tuya DPS codes for the heat pump
DPS_POWER             = 1    # on/off
DPS_MODE              = 2    # smart / mute / strong
DPS_WORK_MODE         = 5    # heat / cool
DPS_TEMP_UNIT         = 6    # "c" or "f" — toggling rescales every temperature in pg1..pg7
DPS_CURRENT           = 112  # actual current draw [A]
DPS_PARAMETER_GROUP_1 = 118  # base64-encoded settings blob, cloud-only DP

# parameter_group_1 .. parameter_group_7 are 80-byte base64 blobs containing
# 20 big-endian int32 values each. The DP is only readable through the Tuya
# cloud API (the local tunnel does not expose it in status()), but it IS
# writable through the local tunnel via hpTuya.set_value(118, <base64>).
PARAM_GROUP_INTS  = 20
PARAM_GROUP_BYTES = PARAM_GROUP_INTS * 4

# parameter_group_1 — index meanings, cross-checked against the official
# manufacturer manual. P-codes refer to the System Parameters list and
# F-codes to the Function Parameters list (Power World "EVI DC Inverter
# Heat Pump (with WIFI APP)" operating manual, section 3, pp. 33-34).
PG1_COOLING_RETURN_DIFF  = 0   # P01: return water vs cooling target diff [°C]
PG1_DHW_RETURN_DIFF      = 1   # P02: return water vs DHW target diff [°C]
PG1_DHW_TARGET_TEMP      = 2   # P03: hot water (DHW) setting temp [°C]
PG1_COOLING_TARGET_TEMP  = 3   # P04: cooling setting temp [°C]
PG1_HEATING_TARGET_TEMP  = 4   # P05: heating setting temp [°C]
PG1_WATER_TEMP_COMP      = 5   # P08: water temperature compensation [°C]
PG1_DISINFECT_CYCLE_DAYS = 6   # P17: high-temp disinfection cycle [days] (0 = disabled)
PG1_DISINFECT_START_HOUR = 7   # P18: high-temp disinfection start hour
PG1_DISINFECT_SUSTAIN_MIN = 8  # P19: high-temp disinfection sustain time [minutes]
PG1_DISINFECT_TARGET_TEMP = 9  # P20: high-temp disinfection target temperature [°C]
PG1_DISINFECT_HP_TEMP    = 10  # P21: heat pump's setting temp for disinfection [°C]
PG1_HEATING_AUTO_ADJUST  = 11  # P22: heating target temp auto adjust (0 = off, 1 = on)
PG1_HEATING_COMP_AMB_TEMP = 12 # P23: heating compensation reference ambient [°C]
PG1_TARGET_TEMP_COMP_COEF = 13 # P24: target temp compensation coefficient (1 unit = 0.1)
PG1_FREQ_AFTER_CONST_TEMP = 14 # P25: compressor freq mode after constant temp (0=decrease, 1=non-decrease)
PG1_PIPE_HEATER_AMB_TEMP = 15  # P26: pipeline e-heater enable ambient [°C]
PG1_DHW_HEATER_START_TIME = 16 # P27: water tank e-heater entry time [minutes]
PG1_FUNCTION_MODE        = 17  # F01: heat pump function (1=heat, 2=H+C, 3=H+DHW, 4=H+C+DHW)
PG1_PUMP_AFTER_TARGET    = 18  # F02: pump status after target (0=intermittent, 1=all time, 2=stop at const temp)
PG1_PUMP_CYCLE_MIN       = 19  # F03: pump on/off cycle [minutes]
# parameter_group_1 fully mapped.

# Legacy alias — pg1[0] was originally labelled "heating_return_diff"
# until the manual showed P01 is actually for the cooling target.
PG1_HEATING_RETURN_DIFF = PG1_COOLING_RETURN_DIFF
PG1_FREQ_AFTER_TARGET = PG1_FREQ_AFTER_CONST_TEMP

# parameter_group_2 — write path goes through DPS 119 (verified). P-codes
# refer to the System Parameters list in the manufacturer manual.
PG2_DC_PUMP_MODE         = 0   # F04: DC pump mode (0=no start, 1=auto, 2=manual)
PG2_DC_PUMP_MANUAL_SPEED = 1   # F06: DC water pump manual speed [%]
PG2_DEFROST_FREQ         = 2   # P09: defrosting frequency [Hz]
PG2_DEFROST_PERIOD       = 3   # P10: defrosting period [minutes]
PG2_DEFROST_ENTER_TEMP   = 4   # P11: defrosting enter temp [°C]
PG2_DEFROST_TIME         = 5   # P12: defrosting time (max duration) [minutes]
PG2_DEFROST_EXIT_TEMP    = 6   # P13: defrost exit temp [°C]
PG2_DEFROST_EVAP_DIFF_1  = 7   # P14: env vs evaporator-coil temp diff 1 [°C]
PG2_DEFROST_EVAP_DIFF_2  = 8   # P15: env vs evaporator-coil temp diff 2 [°C]
PG2_DEFROST_AMB_TEMP     = 9   # P16: ambient temp for defrosting [°C]
# Indices 10..19 still unmapped. Best guess: pg2[10] = F08 (minimum DC
# pump speed, manual default 40 — our snapshot has 30, plausibly user
# adjusted). pg2[11..19] would then be unrelated factory parameters not
# documented in the user-accessible System Parameters list.
#
# Type info inferred from a Celsius -> Fahrenheit unit toggle:
#   indices that converted via F = C*9/5+32  ARE temperatures:
#     pg2[4], pg2[6], pg2[7], pg2[8], pg2[9]
#   indices that did NOT change with the unit toggle are NOT temperatures:
#     pg2[2], pg2[3], pg2[5], pg2[10..19]
# So the rising sequence pg2[10..19] = 30,35,40,45,55,60,65,70,75,80 is
# almost certainly something else (pump RPM ladder, frequency, percentage)
# rather than the heating compensation curve we initially guessed.
#
# Type info for the still-unmapped temperature indices in other groups
# (also inferred from the unit toggle):
#   pg3[6]
#   pg4[3], pg4[5..9], pg4[13..16]
#   pg6[1], pg6[10], pg6[16], pg6[17]
#   pg7[1], pg7[5..11], pg7[15]
# pg7[5..11] in particular looks like an e-heater curve (ambient-temp
# breakpoints around the e_heater_mode setting at pg7[14]).

# parameter_group_7 — write path is DPS 124 (extrapolated from pg1=118, pg2=119)
#
# Smart Grid Ready (SG Ready) is a German standard that lets a heat pump
# accept two relay inputs from a smart meter / home energy manager and
# adapt its behaviour to the state of the grid. The full standard defines
# four bit-pair states (00=lock, 01=normal, 10=recommend, 11=force), but
# this firmware only exposes three values 0/1/2 — most likely:
#   0 = SG disabled (heat pump ignores grid relay inputs)
#   1 = SG passive  (state is read but the heat pump does not act on it)
#   2 = SG active   (heat pump shifts heating / DHW behaviour when the
#                    grid signals surplus or shortage)
# Exact semantics of 0/1/2 are not in the manufacturer datasheet we have
# access to, so they should be confirmed empirically before relying on
# them for energy-management automation (e.g. PV surplus boosting).
PG7_SMART_GRID         = 12
PG7_SMART_GRID_OP_TIME = 13   # how long [minutes] the heat pump stays in the SG-triggered mode

# E-heater = the electric backup resistor inside the heat pump. It draws
# 3-9 kW directly from the mains and is only worth running when outdoor
# temps are so low that the heat pump's own COP collapses, when the heat
# pump cannot reach the DHW target on its own, or briefly during a
# defrost cycle. Mode picks which subsystems are allowed to call it:
#   0 = off (never)
#   1 = heating circuit only
#   2 = DHW only
#   3 = heating + DHW (maximum comfort, worst running cost)
PG7_E_HEATER_MODE = 14

HP_E_HEATER_OFF      = 0
HP_E_HEATER_HEATING  = 1
HP_E_HEATER_DHW      = 2
HP_E_HEATER_BOTH     = 3

HP_SMART_GRID_DISABLED = 0
HP_SMART_GRID_PASSIVE  = 1
HP_SMART_GRID_ACTIVE   = 2

HP_DC_PUMP_OFF    = 0
HP_DC_PUMP_AUTO   = 1
HP_DC_PUMP_MANUAL = 2

# PG1_FUNCTION_MODE values (enum, NOT a bitmask), in app order:
#   1 = heating only
#   2 = heating + cooling
#   3 = heating + DHW
#   4 = heating + cooling + DHW
# Cooling-only / DHW-only / cooling+DHW modes are not exposed by the app.
HP_FUNCTION_HEATING_ONLY        = 1
HP_FUNCTION_HEATING_COOLING     = 2
HP_FUNCTION_HEATING_DHW         = 3
HP_FUNCTION_HEATING_COOLING_DHW = 4

# PG1_PUMP_AFTER_TARGET values (F02 in the manual):
#   0 = intermittent (cycle on/off, period set by PG1_PUMP_CYCLE_MIN)
#   1 = all time     (pump runs continuously after target reached)
#   2 = stop at constant temp
HP_PUMP_AFTER_INTERMITTENT = 0
HP_PUMP_AFTER_ALL_TIME     = 1
HP_PUMP_AFTER_STOP         = 2
HP_PUMP_AFTER_NONSTOP      = HP_PUMP_AFTER_ALL_TIME  # legacy alias

# PG1_FREQ_AFTER_TARGET values:
#   0 = reduced (compressor slows down)
#   1 = fixed   (compressor stays at fixed frequency)
HP_FREQ_AFTER_REDUCED = 0
HP_FREQ_AFTER_FIXED   = 1

# Setpoint ranges from the manufacturer manual (P-code in the comment).
# Outside these the change is rejected up-front so a typo cannot drive
# the heat pump into an unsafe / nonsensical state.
RANGE_COOLING_RETURN_DIFF   = (2, 18)     # P01
RANGE_DHW_RETURN_DIFF       = (2, 18)     # P02
RANGE_DHW_TARGET_TEMP       = (28, 60)    # P03
RANGE_COOLING_TARGET_TEMP   = (7, 30)     # P04
RANGE_HEATING_TARGET_TEMP   = (15, 50)    # P05 (manual ceiling). Above 50 °C the heating water
                                          # pressure rises past what the expansion vessel can absorb,
                                          # the heat pump trips on a high-pressure fault and shuts
                                          # down; treat 50 as a hard safety limit.
RANGE_WATER_TEMP_COMP       = (-5, 15)    # P08
RANGE_DISINFECT_CYCLE_DAYS  = (0, 30)     # P17
RANGE_DISINFECT_START_HOUR  = (0, 23)     # P18
RANGE_DISINFECT_SUSTAIN_MIN = (0, 90)     # P19
RANGE_DISINFECT_TARGET_TEMP = (0, 90)     # P20
RANGE_DISINFECT_HP_TEMP     = (40, 60)    # P21
RANGE_HEATING_COMP_AMB_TEMP = (0, 40)     # P23
RANGE_TARGET_TEMP_COMP_COEF = (1, 30)     # P24 (unit = 0.1)
RANGE_PIPE_HEATER_AMB_TEMP  = (-20, 20)   # P26
RANGE_DHW_HEATER_START_TIME = (0, 60)     # P27
RANGE_PUMP_CYCLE_MIN        = (1, 120)    # F03
RANGE_DC_PUMP_MANUAL_SPEED  = (10, 100)   # F06
RANGE_DEFROST_FREQ          = (30, 120)   # P09
RANGE_DEFROST_PERIOD        = (20, 90)    # P10
RANGE_DEFROST_ENTER_TEMP    = (-15, -1)   # P11
RANGE_DEFROST_TIME          = (5, 20)     # P12
RANGE_DEFROST_EXIT_TEMP     = (1, 40)     # P13
RANGE_DEFROST_EVAP_DIFF     = (0, 15)     # P14, P15
RANGE_DEFROST_AMB_TEMP      = (0, 20)     # P16
RANGE_SMART_GRID_OP_TIME    = (0, 720)    # (factory param, range unconfirmed)

# Legacy alias
RANGE_HEATING_RETURN_DIFF = RANGE_COOLING_RETURN_DIFF


def _hpDps():
    """Return Tuya DPS dict for the heat pump (or None on failure)."""
    return hpTuya.status().get("dps", None)


_HP_STATUS_TTL_SEC = 30   # how long a cloud read stays fresh
_hp_status_cache = {"ts": 0.0, "groups": {}}   # {group_idx: [int32 x 20]}


def _hpStatusCacheStore(HP):
    """Decode all parameter_group_* base64 blobs out of the raw cloud
    payload and stash them in the in-process cache."""
    import base64, struct, time
    groups = {}
    for it in HP:
        code = it.get("code", "") if isinstance(it, dict) else ""
        if code.startswith("parameter_group_"):
            try:
                idx = int(code.rsplit("_", 1)[1])
                groups[idx] = list(struct.unpack(
                    ">%di" % PARAM_GROUP_INTS,
                    base64.b64decode(it["value"])))
            except Exception:
                pass
    _hp_status_cache["ts"] = time.time()
    _hp_status_cache["groups"] = groups


def _hpStatusCacheGet(group_idx):
    import time
    if time.time() - _hp_status_cache["ts"] > _HP_STATUS_TTL_SEC:
        return None
    return _hp_status_cache["groups"].get(group_idx)


def _hpStatusCacheUpdate(group_idx, ints):
    """After a successful local write, store the new values in the cache
    so the next read sees them without going back to the cloud."""
    _hp_status_cache["groups"][group_idx] = list(ints)


def _hpStatusCacheClear():
    _hp_status_cache["ts"] = 0.0
    _hp_status_cache["groups"] = {}


def _pgRead(group_idx, force=False):
    """Return parameter_group_<group_idx> as 20 int32 values. group_idx
    is 1..7. Required because the local tunnel does not expose these
    DPs in status() reads. Cached for _HP_STATUS_TTL_SEC seconds —
    pass force=True to bypass the cache."""
    if not force:
        cached = _hpStatusCacheGet(group_idx)
        if cached is not None:
            return list(cached)

    if not heatpump_refreshStatus().get("ok"):
        return None
    cached = _hpStatusCacheGet(group_idx)
    return list(cached) if cached is not None else None


def _pgWrite(group_idx, ints):
    """Encode 20 int32 values and write them to parameter_group_<group_idx>
    via the local Tuya tunnel. The DPS code is 117 + group_idx
    (verified for pg1 and pg2; pg3..7 follow the same convention).
    Updates the in-process cache so the next read sees the new values
    without going back to the cloud."""
    import base64, struct
    if len(ints) != PARAM_GROUP_INTS:
        raise ValueError("parameter_group_%d must be %d ints, got %d" %
                         (group_idx, PARAM_GROUP_INTS, len(ints)))
    b64 = base64.b64encode(struct.pack(">%di" % PARAM_GROUP_INTS, *ints)).decode()
    res = hpTuya.set_value(117 + group_idx, b64)
    _hpStatusCacheUpdate(group_idx, ints)
    return res


# Back-compat aliases for the original pg1-only helpers
def _pg1Read():
    return _pgRead(1)


def _pg1Write(ints):
    return _pgWrite(1, ints)


def _resolveSetpoint(current, kwargs, value_range):
    """Compute the new int value for a setpoint.

    Accepts either kwargs['direction'] in ('up','down') for a +/-1 nudge,
    or kwargs['value'] for an absolute set. Returns the new value clamped
    to value_range, or None if the request is invalid."""
    direction = kwargs.get("direction")
    value = kwargs.get("value")
    if value is not None:
        try:
            new = int(value)
        except (TypeError, ValueError):
            return None
    elif direction == "up":
        new = current + 1
    elif direction == "down":
        new = current - 1
    else:
        return None
    lo, hi = value_range
    if new < lo or new > hi:
        log.warning("setpoint %s out of range %s..%s, rejected" % (new, lo, hi))
        return None
    return new


def _setPgSetpoint(group, index, kwargs, value_range, label):
    """Read parameter_group_<group>, mutate one int32 by index, write back.
    Returns {value: new, ok: bool}."""
    ints = _pgRead(group)
    if ints is None:
        return {"ok": False, "msg": "could not read parameter_group_%d" % group}
    new = _resolveSetpoint(ints[index], kwargs, value_range)
    if new is None:
        return {"ok": False, "msg": "invalid or out-of-range request"}
    if new == ints[index]:
        return {"ok": True, "value": new, "unchanged": True}
    ints[index] = new
    _pgWrite(group, ints)
    log.info("heat pump %s -> %s" % (label, new))
    return {"ok": True, "value": new}


def _setPg1Setpoint(index, kwargs, value_range, label):
    return _setPgSetpoint(1, index, kwargs, value_range, label)


_hp_cloud_client = None


def _hpCloud():
    """Return a (cached) tinytuya.Cloud client. Building the client
    fetches an auth token from the Tuya cloud, which costs ~5 s; we
    keep the instance around so every subsequent call reuses the
    cached token until it expires."""
    global _hp_cloud_client
    if _hp_cloud_client is None:
        auth = conf.Tuya.auth
        _hp_cloud_client = tinytuya.Cloud(
            apiRegion=auth.get("apiRegion", "eu"),
            apiKey=auth["apiKey"],
            apiSecret=auth["apiSecret"],
        )
    return _hp_cloud_client


def heatpump_settingsLoad(**kwargs):
    """Return all parameter_group_* arrays as 20-int lists for the
    settings UI. Uses the in-process cache when fresh — pass force=1
    to force a cloud refresh."""
    import time
    force = bool(kwargs.get("force"))
    fresh = (time.time() - _hp_status_cache["ts"]) <= _HP_STATUS_TTL_SEC
    if force or not fresh:
        if not heatpump_refreshStatus().get("ok"):
            return {"ok": False, "msg": "cloud read failed"}
    result = {"ok": True}
    for idx, ints in _hp_status_cache["groups"].items():
        result["parameter_group_%d" % idx] = list(ints)
    return result


def heatpump_refreshStatus(**kwargs):
    """Pull a fresh parameter_group_* snapshot from the Tuya cloud and cache
    it under the 'heatpump_status' redis key plus the in-process pg cache.
    Returns {ok: bool, msg: str}. Used because the local Tuya tunnel does
    not expose DPS 118."""
    api = _hpCloud()
    res = api.getstatus(HP_DEVICE_ID)
    payload = res.get("result") if isinstance(res, dict) else None
    if not payload or not res.get("success", False):
        msg = res.get("msg", "unknown error") if isinstance(res, dict) else "no response"
        log.error("heatpump_refreshStatus: %s" % msg)
        return {"ok": False, "msg": msg}

    conf.db.conn.set("heatpump_status", pickle.dumps(payload))
    _hpStatusCacheStore(payload)
    codes = sorted([item.get("code") for item in payload if isinstance(item, dict)])
    log.info("heatpump_refreshStatus: cached %d codes" % len(codes))
    return {"ok": True, "codes": codes}


def getPort(id):
    return conf.Lights.ports[conf.Lights.ids.index(id)]


def lights_switch(**kwargs):
    id        = kwargs.get("id", None)
    direction = kwargs.get("direction", None)
    type = kwargs.get("type", None)

    if type == "relay":
        if (conf.Lights.httpConn == 1):
            item = conf.Lights.items[id]
            url = "/?p=%s&v=%s" % (item["port"], 1 if direction == "on" else 0)
            data = sendReq(item["ip"], url)

    data = dict()
    #log.info("id: %s, d: %s, type: %s" % (id, direction, type))
    if type == "tuya":

        device = conf.Tuya.devices[id]
        #print (device)
        if device["name"]:
            d = tinytuya.OutletDevice(dev_id=device["id"], address=device["ip"], local_key=device["key"], version=device["ver"])
            d.set_socketTimeout(2)
            try:
                if direction == "on":
                    d.turn_on()
                else:
                    d.turn_off()
                status = d.status()
                data["status"] = status.get("dps", {}).get("1")
            except Exception as e:
                logging.warning("tuya %s switch failed: %s", device["name"], e)
                data["status"] = None

    # Bump the lights_poller cache so the next /light.html render
    # already sees the new state instead of waiting up to 30 s for
    # the next background tick. We push True/False (not None) only
    # for relays, which we just told the board to do; for Tuya we
    # mirror whatever status() came back with (may be None if the
    # write succeeded but the readback didn't).
    desired = direction == "on"
    cached_value = desired if type == "relay" else data.get("status")
    if cached_value is not None or type == "relay":
        name = (conf.Lights.items.get(id, {}).get("name")
                if type == "relay"
                else conf.Tuya.devices.get(id, {}).get("name", id))
        conf.db.conn.set(
            "light_state_" + id,
            pickle.dumps({"value": cached_value, "ts": int(time.time()), "name": name}),
        )

    data["id"]  = id
    data["direction"] = direction
    data["type"] = type

    return data


def lights_load(**kwargs):
    """Read-only snapshot of every switch (relay + Tuya) from the Redis
    cache populated by lights_poller — cheap, used by the tablet control
    view to refresh switch state without hammering the devices."""
    db = conf.db.conn

    def _val(id_):
        raw = db.get("light_state_" + id_)
        if not raw:
            return None
        try:
            return pickle.loads(raw).get("value")
        except Exception:
            return None

    # Same order and same filter as the page that first drew these buttons
    # (server_fastapi tablet route): Tuya first, relays after, product keys
    # from [Lights].switchProductKeys rather than a copy of the list.
    tuya, relays = [], []
    for _id, d in conf.Tuya.devices.items():
        if not d.get("name") or not d.get("ip"):
            continue
        if d.get("productKey") not in conf.Lights.switchProductKeys:
            continue
        tuya.append({"id": d["id"], "name": d["name"], "type": "tuya", "value": _val(d["id"])})
    for id_, v in conf.Lights.items.items():
        relays.append({"id": id_, "name": v["name"], "type": "relay", "value": _val(id_)})
    return {"switches": tuya + relays}


def battery_packs(**kwargs):
    """Per-pack BMS snapshot for the tablet battery view — same data the
    mobile /battery.html shows, straight from the bms_<pack> InfluxDB
    measurements (latest row each)."""
    from datetime import datetime
    influx = conf.Influx.getClient()
    try:
        res = influx.query("SHOW MEASUREMENTS")
    except Exception as e:
        log.warning("battery_packs measurements failed: %s", e)
        return {"packs": []}

    # LiFePO4 pack first, then the NMC packs alphabetically — different
    # chemistry, and it reads better at the top than buried after battery-1..5.
    names = sorted((r.get("name", "") for r in res.get_points()
                    if r.get("name", "").startswith("bms_")
                    and r.get("name") != "bms_probe"),
                   key=lambda n: (0 if "lfp" in n.lower() else 1, n))
    out = []
    for measurement in names:
        try:
            r = influx.query('SELECT * FROM "%s" ORDER BY time DESC LIMIT 1' % measurement)
            point = next(iter(r.get_points()), None)
        except Exception as e:
            log.warning("battery_packs query %s failed: %s", measurement, e)
            point = None
        if not point:
            continue

        cells, res_mohm = [], []
        for i in range(1, 25):
            v = point.get("cell_%02d_mv" % i)
            if v is None:
                break
            cells.append(int(v))
            rr = point.get("cell_%02d_res_mohm" % i)
            res_mohm.append(float(rr) if rr is not None else None)

        age_s = None
        ts = point.get("time")
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            age_s = int((datetime.now(dt.tzinfo) - dt).total_seconds())
        except Exception:
            pass

        total_v = (point.get("total_mv") or 0) / 1000.0
        current_a = (point.get("current_ma") or 0) / 1000.0

        # min/max/avg/delta are derivable from the per-cell values, and the /bms
        # writer deliberately keeps derivable columns out of Influx — so compute
        # them here instead of reading columns that are never written. Older
        # measurements still carry these fields from the ESP32-firmware era, so
        # fall back to the stored value when a point has no cells at all.
        # (Without this a pack whose history starts on the Pi daemon — e.g. the
        # 16S lfp-1 — shows blank min/max/delta forever.)
        cell_min = min(cells) if cells else point.get("cell_min_mv")
        cell_max = max(cells) if cells else point.get("cell_max_mv")
        cell_avg = (round(sum(cells) / len(cells)) if cells
                    else point.get("cell_avg_mv"))
        cell_delta = (cell_max - cell_min if cells
                      else point.get("cell_delta_mv"))

        out.append({
            "pack_id":       measurement[len("bms_"):],
            "age_s":         age_s,
            "soc":           point.get("soc"),
            "total_v":       total_v,
            "current_a":     current_a,
            "power_w":       total_v * current_a,
            "remain_ah":     (point.get("remain_mah") or 0) / 1000.0,
            "cycle_count":   point.get("cycle_count"),
            "our_cycles":    point.get("our_cycles"),
            "our_dch_ah":    point.get("our_dch_ah"),
            "cell_min_mv":   cell_min,
            "cell_max_mv":   cell_max,
            "cell_avg_mv":   cell_avg,
            "cell_delta_mv": cell_delta,
            "balancing":     point.get("balancing"),
            "balance_current_ma": point.get("balance_current_ma"),
            "charge_mos":    point.get("charge_mos"),
            "discharge_mos": point.get("discharge_mos"),
            "cells":         cells,
            "cells_res_mohm": res_mohm,
            "temp_1_c":      point.get("temp_1_c"),
            "temp_2_c":      point.get("temp_2_c"),
            "temp_3_c":      point.get("temp_3_c"),
            "ble_rssi_dbm":  point.get("ble_rssi_dbm"),
            "source":        point.get("source") or point.get("client_ip"),
        })
    return {"packs": out}


def alerts_status(**kwargs):
    """Return the latest alert snapshot the checkerd daemon evaluated into
    Redis (see alerts.py). Cheap: just reads the pre-computed view."""
    raw = conf.db.conn.get("alerts_view")
    if not raw:
        return {"ts": 0, "summary": {"critical": 0, "warning": 0, "ok": True, "packs": 0},
                "active": [], "rules": []}
    try:
        return json.loads(raw)
    except Exception:
        return {"ts": 0, "summary": {"critical": 0, "warning": 0, "ok": True, "packs": 0},
                "active": [], "rules": []}


def heating_SensorRefresh(**kwargs):
    db = conf.db.conn

    data = dict()
    manifold = utils.toStr(db.get("heating_manifold_state"))#[::-1]
    #mapSensorsToManifold = {10178502:[1,2], 10243897:[7], 10202255:[8], 10200594:[3], 10204017:[4]}
    #log.info("Manifold: %s" % manifold)

    for item in db.keys("temp_sensor_*"):
        sensor = pickle.loads(db.get(item))
        sensorId = sensor.get("sensorId", None)
            

        confData = conf.HeatingSensors.items.get(sensorId, None)
        if confData is not None:
            data[confData] = sensor
        else:
            #log.warn("SensorId: %s is not in config.ini" % sensorId)
            continue

        for p in conf.HeatingSensors.mapSensorsToManifold.get(sensor["sensorId"]):
            #log.info("p >>> %s : %s" % (sensor["sensorId"], manifold[p]))
            if manifold[p] == '1':
                data[conf.HeatingSensors.items[sensor["sensorId"]]]["status"] = 1
                break
            else:
                data[conf.HeatingSensors.items[sensor["sensorId"]]]["status"] = 0

    data["heating_state"] = utils.toInt(db.get("heating_state"))
    data["heating_direction"] = utils.toStr(db.get("heating_direction"))
    data["heating_time"] = utils.toInt(db.get("heating_time"))

    return data

# --- Blinds (Tuya covers) -------------------------------------------------
#
# DPS layout for the cover devices in this house (productKey keyskn3e3rm44jux):
#   1: control enum    "open" | "close" | "stop"
#   2: position        0..100  (0 = fully open, 100 = fully closed — varies)
#   7: bool flag       (motor-locked / paired indicator, ignored)
#   8: enum            "forward" | "back" (motor direction inversion, set once)
# Everything goes over the local Tuya tunnel, the devices on the other
# subnet (terasa, holky_p on 192.168.1.x) included — they answer there
# perfectly well. A Tuya cloud fallback used to sit here; it got the DP
# codes wrong and swallowed commands silently, which is worse than a
# visible failure, so it is gone. The stale comment claiming otherwise
# outlived it by a year.
#
# Where a blind *is* and what key it answers to come from conf.Tuya, not
# from [Blinds] — see _blindResolve.

DPS_BLIND_CMD      = 1
DPS_BLIND_POSITION = 2

_blind_clients = {}        # id -> tinytuya.OutletDevice (cached)
_blind_registry = threading.Lock()   # guards _blind_clients / _blind_locks
_blind_locks = {}          # id -> Lock serialising access to that one socket
_blind_addr = {}           # id -> (ip, key, ver) the cached client was built on


def _blindResolve(cfg):
    """(ip, key, ver) for one blind — snapshot.json first, config second.

    [Blinds] says which device it is, what to call it and which room it is
    in; that is identity and it does not change. Where the device answers
    does change, and the config is the wrong place to keep it: these covers
    have no static-IP option in the app, so DHCP renumbers them and a
    pinned address in config.ini silently stops working until somebody
    hand-edits it. conf.Tuya is the live answer — tuya_rediscover refreshes
    snapshot.json hourly, both the IP from the broadcast and the key from
    the cloud, and conf.Tuya re-reads it on mtime.

    The inline values stay as a fallback for a device the snapshot has not
    got, which is also what lets a blind be configured with no key at all:
    the snapshot is gitignored, so that is where a secret may live, and
    config.ini is committed to a public repo, where it may not.
    """
    snap = conf.Tuya.devices.get(cfg["id"], {})
    return (snap.get("ip") or cfg.get("ip"),
            snap.get("key") or cfg.get("key"),
            snap.get("ver") or cfg.get("ver", "3.3"))


def _blindDevice(blind_id):
    """Return a (cached) tinytuya.OutletDevice for the given blind id.

    Cached per address, not per id: a device rebuilt after the rediscover
    job moved its IP has to replace the cached client, or we would keep
    talking to an address nothing is listening on for as long as the
    container lives — the exact outage the hourly refresh exists to avoid.
    """
    cfg = conf.Blinds.items.get(blind_id)
    if not cfg:
        return None
    addr = _blindResolve(cfg)
    with _blind_registry:
        if blind_id in _blind_clients and _blind_addr.get(blind_id) == addr:
            return _blind_clients[blind_id]
        ip, key, ver = addr
        d = tinytuya.OutletDevice(
            dev_id=cfg["id"], address=ip, local_key=key, version=ver,
        )
        d.set_socketTimeout(2)
        _blind_clients[blind_id] = d
        _blind_addr[blind_id] = addr
        # setdefault, never assign: on a rebuild another thread may be
        # holding the existing lock, and handing out a fresh one would let
        # it race with whoever takes the new one.
        _blind_locks.setdefault(blind_id, threading.Lock())
        return d


def _blindLock(blind_id):
    """One lock per device. Each OutletDevice owns a single socket, so a
    status poll and a command landing on the same blind at the same time
    would otherwise interleave on it — which is reachable now that
    blinds_load fans out and the UI polls while the user taps."""
    with _blind_registry:
        return _blind_locks.setdefault(blind_id, threading.Lock())


def _blindStatus(blind_id):
    """Return {"position": int, "state": str, "online": bool} for one blind.
    Local Tuya only — the cloud fallback was getting confused with codes
    and silently swallowing commands."""
    cfg = conf.Blinds.items.get(blind_id)
    if not cfg:
        return {"online": False, "msg": "unknown blind"}

    d = _blindDevice(blind_id)
    with _blindLock(blind_id):
        res = d.status()
    dps = res.get("dps") if isinstance(res, dict) else None
    if dps:
        return {
            "online": True,
            "state": dps.get(str(DPS_BLIND_CMD)),
            "position": dps.get(str(DPS_BLIND_POSITION)),
            "via": "local",
        }
    return {"online": False, "msg": "local tunnel unreachable"}


def _blindSendCommand(blind_id, code, value):
    """Send a single-DPS command to a blind via the local Tuya tunnel."""
    cfg = conf.Blinds.items.get(blind_id)
    if not cfg:
        return False, "unknown blind"

    d = _blindDevice(blind_id)
    with _blindLock(blind_id):
        res = d.set_value(code, value)
    if isinstance(res, dict) and "dps" in res:
        return True, "local"
    return False, "local set_value failed: %r" % (res,)


def _blindStatusSafe(blind_id):
    """_blindStatus that reports a dead blind instead of raising — one
    flaky device must not take the whole list down with it."""
    try:
        return _blindStatus(blind_id)
    except Exception as e:
        log.warning("blind %s status failed: %s" % (blind_id, e))
        return {"online": False, "msg": str(e)}


def blinds_load(**kwargs):
    """Return all blinds with metadata + current state for the UI.

    Each status is a local Tuya round trip of ~0.2 s and there are seven
    of them, so asking serially cost ~1.7 s. That is not just slow in
    itself: the /websocket dispatcher handles one RPC at a time, so every
    other call queued behind it — with the control tab re-polling blinds
    every 20 s, the whole UI stalled on a regular beat. The devices are
    independent, so fan out and the set costs about as much as the
    slowest single blind.
    """
    ids = list(conf.Blinds.items.keys())
    if not ids:
        return {"blinds": []}
    with ThreadPoolExecutor(max_workers=len(ids)) as pool:
        states = dict(zip(ids, pool.map(_blindStatusSafe, ids)))

    out = []
    for short_id, cfg in conf.Blinds.items.items():
        st = states[short_id]
        out.append({
            "id": short_id,
            "name": cfg["name"],
            "room": cfg.get("room", ""),
            "state": st.get("state"),
            "position": st.get("position"),
            "online": st.get("online", False),
            "via": st.get("via"),
        })
    return {"blinds": out}


def blinds_command(**kwargs):
    """Send open/close/stop or set a position to a blind.
    kwargs:
        id:        short id from conf.Blinds.items
        direction: 'open' | 'close' | 'stop'   (optional)
        position:  0..100                       (optional, percent)
    """
    blind_id = kwargs.get("id")
    direction = kwargs.get("direction")
    position = kwargs.get("position")

    if not blind_id or blind_id not in conf.Blinds.items:
        return {"ok": False, "msg": "unknown blind"}

    if direction in ("open", "close", "stop"):
        ok, via = _blindSendCommand(blind_id, DPS_BLIND_CMD, direction)
    elif position is not None:
        try:
            pos = max(0, min(100, int(position)))
        except (TypeError, ValueError):
            return {"ok": False, "msg": "bad position"}
        ok, via = _blindSendCommand(blind_id, DPS_BLIND_POSITION, pos)
    else:
        return {"ok": False, "msg": "no direction or position"}

    if not ok:
        log.warning("blind %s command failed: %s" % (blind_id, via))
        return {"ok": False, "msg": via}

    log.info("blind %s -> %s (%s)" % (blind_id, direction or position, via))
    # Re-read for a fresh state to send back
    st = _blindStatus(blind_id)
    return {
        "ok": True,
        "id": blind_id,
        "state": st.get("state"),
        "position": st.get("position"),
        "via": via,
    }


# legacy alias used by the old client.js
def blinds(**kwargs):
    direction = kwargs.get("direction")
    if direction in ("up", "down"):
        direction = "open" if direction == "up" else "close"
    return blinds_command(id=kwargs.get("id"), direction=direction)

# --- Tuya plugs (plain on/off outlets) ------------------------------------
#
# A cover needs the machinery above because it has a position and a travel
# time. A plug is one boolean on DP 1, so it needs almost none of it — but
# it does need the same answer to "where is it?": conf.Tuya, re-read on
# mtime from the snapshot that tuya_rediscover refreshes hourly, never a
# literal in the source. That is not theoretical. The grid breaker was
# pinned to 192.168.0.166, DHCP moved it in October 2026, and the code
# spent ten days deciding once a minute to open a breaker it could not
# reach, with the AttributeError going into a log nobody read.

DPS_PLUG_SWITCH = "1"

_plug_clients = {}         # device id -> tinytuya.OutletDevice (cached)
_plug_addr = {}            # device id -> (ip, key, ver) it was built on
_plug_errors = {}          # device id -> why the last read failed


def _plugDevice(dev_id):
    """A (cached) OutletDevice for a plug, rebuilt when its address moves."""
    dev = conf.Tuya.devices.get(dev_id)
    if not dev:
        return None
    addr = (dev.get("ip"), dev.get("key"), dev.get("ver", "3.3"))
    with _blind_registry:
        if dev_id in _plug_clients and _plug_addr.get(dev_id) == addr:
            return _plug_clients[dev_id]
        ip, key, ver = addr
        d = tinytuya.OutletDevice(dev_id=dev_id, address=ip, local_key=key,
                                  version=float(ver))
        d.set_socketTimeout(3)
        _plug_clients[dev_id] = d
        _plug_addr[dev_id] = addr
        return d


def plugState(dev_id):
    """True / False, or **None** when the plug could not be read.

    None means unknown, and a caller must do nothing at all with it. It
    must never be read as "off" and then switched on to match — that
    reading is exactly what kept the grid breaker flapping.
    """
    d = _plugDevice(dev_id)
    if d is None:
        return None
    try:
        data = d.status()
    except Exception as e:
        # Not logged here, on purpose. A scheduled caller retries every
        # tick, so a warning at this level is a line a second; the reason
        # is kept for whoever reports the failure with its context.
        _plug_errors[dev_id] = str(e)
        return None
    dps = (data or {}).get("dps") or {}
    if DPS_PLUG_SWITCH in dps:
        _plug_errors.pop(dev_id, None)
        return bool(dps[DPS_PLUG_SWITCH])
    _plug_errors[dev_id] = "no dps %s in %s" % (DPS_PLUG_SWITCH, data)
    return None


def plugSwitch(dev_id, on):
    """Switch a plug. Returns (ok, msg).

    Reads first and skips a write that would change nothing: these outlets
    are perfectly happy to be told what they already are, but a no-op write
    costs a round trip and buries the real transitions in the log.
    """
    d = _plugDevice(dev_id)
    if d is None:
        return False, "unknown device %s" % dev_id

    state = plugState(dev_id)
    if state is None:
        return False, "state unreadable: %s" % _plug_errors.get(dev_id, "?")
    if state == bool(on):
        return True, "already %s" % ("on" if on else "off")

    try:
        res = d.turn_on() if on else d.turn_off()
    except Exception as e:
        return False, "switch failed: %s" % e
    if isinstance(res, dict) and res.get("Error"):
        return False, "switch refused: %s" % res.get("Error")
    log.info("plug %s -> %s" % (dev_id, "on" if on else "off"))
    return True, "switched"


def heating_switch(**kwargs):

    db = conf.db.conn
    direction = utils.toStr(db.get("heating_direction"))

    if direction == "heating":
        d = "cooling"
        db.set("heating_direction", d)
    else:
        d = "heating"
        db.set("heating_direction", d)

    return {
        "direction" : d}


def heating(**kwargs):

    db = conf.db.conn

    id = kwargs.get("id", "")
    direction = kwargs.get("direction", None)
    roomId = "heating_" + id

    room = db.get(roomId)
    if room is not None:
        room = pickle.loads(room)
        temperature = room.get("temperature")
    else:
        room = dict()
        room["temperature"] = conf.Heating.minimalTemperature
        room["id"] = id

        db.set(roomId, pickle.dumps(room))

        room["temperature"] = "%.1f" % conf.Heating.minimalTemperature
        return room

    #setTempereature(temperature, direction)
    #print (conf.port)
    if direction == "up":
        temperature = temperature + .25

    elif direction == "down":
        temperature = temperature - .25

    if temperature < conf.Heating.minimalTemperature:
        temperature =  conf.Heating.minimalTemperature
    elif temperature > conf.Heating.maximalTemperature:
        temperature = conf.Heating.minimalTemperature

    room["temperature"] = temperature
    db.set(roomId, pickle.dumps(room))

    temperature = "%.1f" % temperature


    return {
        "temperature" : temperature,
        "id" : id}


class Key(dict):

    def __lt__(item0, item1):

        a1, a2 = item0["value"].split(":")
        b1, b2 = item1["value"].split(":")

        mina = a1 * 60 + a2
        minb = b1 * 60 + b2

        return (mina < minb)


def heating_load(**kwargs):

    db = conf.db.conn

    roomId = kwargs.get("roomId", "")

    data = db.get("heating_values_" + roomId)
    if data:
        items = pickle.loads(data)
    else:
        items = list()
    return {
        "items" : items,
        "roomId" : roomId
    }


def heating_add(**kwargs):

    db = conf.db.conn
    item = dict()

    roomId = kwargs.get("roomId", "")
    item["value"] = kwargs.get("value", "")
    item["temperature"] = "%.1f" % 20.0

    items = db.get("heating_values_" + roomId)
    if items:
        items = pickle.loads(items)
    else:
        items = list()

    items.append(item)
    items = sorted(items, key=Key)
    db.set("heating_values_" + roomId, pickle.dumps(items))

    return {
        "items" : items,
        "roomId" : roomId
    }


def heating_setTemp(**kwargs):

    db = conf.db.conn

    roomId = kwargs.get("roomId", "")
    index = kwargs.get("index", "")
    direction = kwargs.get("direction", "")
    log.info("roo:%s i:%s d:%s" % (roomId, index, direction) )
    items = db.get("heating_values_" + roomId)
    if items:
        items = pickle.loads(items)
        item = items.pop(index)

    log.info("items: %s" % (items) )


    if direction == "up":
        item["temperature"] = float(item["temperature"]) + .25

    elif direction == "down":
        item["temperature"] = float(item["temperature"]) - .25

    if item["temperature"] < conf.Heating.minimalTemperature:
        item["temperature"] =  conf.Heating.minimalTemperature
    elif item["temperature"] > conf.Heating.maximalTemperature:
        item["temperature"] = conf.Heating.minimalTemperature

    item["temperature"] = "%.1f" % item["temperature"]
    items.append(item)
    items = sorted(items, key=Key)
    db.set("heating_values_" + roomId, pickle.dumps(items))

    return {
        "items" : items,
        "roomId" : roomId
    }


def heating_delete(**kwargs):

    db = conf.db.conn

    roomId = kwargs.get("roomId", "")
    index = kwargs.get("index", "")

    data = db.get("heating_values_" + roomId)
    if data:
        items = pickle.loads(data)
    else:
        items = list()

    items.pop(index)
    db.set("heating_values_" + roomId, pickle.dumps(items))
    log.info(items)

    return {
        "items" : items,
        "index" : index
    }


def _onGrid(d):
    """Is the mains actually carrying the house, as opposed to merely being
    present at the input terminals?

    The inverter answers it itself — QMOD, mode **L** is bypass and **B** is
    inverting — and nothing else is consulted when it does. Not the input
    voltage: mains at the terminals is not mains in use, and reading it that
    way is what blanked the panel's loss figure for a day. Not the breaker
    either; that is the owner's business and the monitor has no sight of it.

    Only a snapshot too old to carry the mode falls back to the voltages,
    which ask the same question indirectly: in bypass the unit passes the
    mains through untouched, so output volts equal input volts, while
    inverting it holds a flat 230.0 V against a grid that drifts around 240.
    """
    mode = d.get("workingStatus")
    if mode:
        return mode == "L"
    grid = float(d.get("gridVoltage") or 0)
    return grid >= 50 and abs(float(d.get("outputVoltage") or 0) - grid) < 1.0


def invertor_load(**kwargs):

    db = conf.db.conn

    # However many inverters are actually publishing — one, two, or none.
    # This used to assume exactly two and build its answer on invertor_1,
    # so when that unit came off the wall on 2026-10-22 and left a stale
    # snapshot behind, the UI reported the house battery as 42 V while the
    # live unit and all six BMSes said 53.5. Redis now expires a silent
    # unit (see mqtt_bridge.INVERTOR_TTL_S); this side stops assuming a
    # fixed number so the count is data, not a premise.
    units = []
    for key in ("invertor_1", "invertor_2"):
        raw = db.get(key)
        if raw:
            units.append(pickle.loads(raw))

    if units:
        data1 = dict(units[0])
        for extra in units[1:]:
            for field in ("outputPowerActive", "outputPowerApparent",
                          "batteryCurrent", "batteryDischargeCurrent"):
                data1[field] = data1.get(field, 0) + extra.get(field, 0)

        # The second array is reported separately so the chart can draw both
        # strings. With a single inverter there is no second array, and zero
        # is the honest answer rather than a repeat of the first.
        second = units[1] if len(units) > 1 else {}
        data1["solarCurrent2"] = second.get("solarCurrent", 0)
        data1["solarVoltage2"] = second.get("solarVoltage", 0)

        # Total PV power. On the 10 kW unit `solarCurrent x solarVoltage` is
        # only the one MPPT the protocol exposes. Both trackers are measured
        # over Modbus since 2026-10-27 and the publisher ships their sum as
        # solarPowerTotal; sum that over the units reporting it and fall back
        # to the product for any unit (or older snapshot) that does not, so a
        # mixed fleet still adds up instead of reading zero.
        measured = 0.0
        total = 0.0
        second = 0.0
        for u in units:
            product = float(u.get("solarCurrent", 0)) * float(u.get("solarVoltage", 0))
            measured += product
            est = u.get("solarPowerTotal")
            total += product if est is None else float(est)
            if u.get("mppt2Power") is not None:
                second += float(u["mppt2Power"])
        data1["solarPowerMeasured"] = round(measured, 1)
        data1["solarPowerTotal"] = round(total, 1)
        # The tracker PI30 does not report, in the slot the second inverter's
        # array used to occupy. Measured where the unit gives it; the
        # difference otherwise. Those two agree now, but they did not under
        # the old energy-balance reconstruction, which charged the system's
        # own losses to this figure — 300-480 W low all morning, and a flat
        # zero from 07:00 to 07:40 on 2026-10-27 while the string was making
        # 300-480 W. Prefer the measurement.
        data1["solarPowerHidden"] = (round(second, 1) if second
                                     else round(max(0.0, total - measured), 1))

    else:
        data1 = dict()

    # The battery is measured, not asked for. utils.batteryState() prefers the
    # BMS shunts over the inverter's own registers — milliamp resolution
    # instead of an integer that reads 0 below ~5 A, and one shunt per pack
    # instead of the inverter's view of the bus — and falls back to the
    # inverter only when the whole bank is not reporting. The controller reads
    # the very same function, so the panel cannot show one battery while
    # checker.py acts on another.
    #
    # Deliberately outside the `if units` branch: the serial link to the
    # inverter drops, and when it does the battery is still measured. A blank
    # battery card used to be the first symptom of a USB reset.
    bat = utils.batteryState(db, units, conf.Battery)
    if bat:
        data1["batteryVoltage"]        = round(bat["volt"], 2)
        data1["batteryCurrent"]        = round(bat["charge_a"], 1)
        data1["batteryDischargeCurrent"] = round(bat["discharge_a"], 1)
        data1["batteryPower"]          = round(bat["power_w"], 0)
        data1["batterySoc"]            = bat["soc"]
        data1["batterySource"]         = bat["source"]
        data1["batteryPacks"]          = bat["packs"]
        data1["batteryVoltageEmpty"]   = conf.Battery.voltage_empty
        data1["batteryVoltageFull"]    = conf.Battery.voltage_full

        # What is coming off the grid right now. There is no meter on the
        # supply, so close the house balance from the other side: whatever
        # the load takes that neither PV nor the battery provides had to come
        # in from outside. Same expression the daily roll-up uses — see
        # invertor/aggregate.py, which explains why it needs no mode flag.
        if "outputPowerActive" in data1:
            # The grid not carrying the house means no import — a fact, where
            # the balance below is only an inference. Without this gate the
            # tile reported a live draw off a grid whose breaker was open,
            # because the three terms come from different instruments and the
            # positive half of their disagreement survives the max().
            #
            # Mains *present* is not mains *in use*: this tested the voltage
            # alone until 2026-10-29, and from 10-28 16:00 — breaker back in,
            # unit on battery all day — it read the system's own conversion
            # loss as import. Mode L is bypass and mode B is not, and the
            # snapshot carries the mode.
            if not _onGrid(data1):
                data1["gridPower"] = 0.0
            else:
                data1["gridPower"] = round(max(0.0,
                    float(data1.get("outputPowerActive", 0))
                    + bat["power_w"]
                    - float(data1.get("solarPowerTotal", 0))), 0)

    # What the car is drawing right now, for the house-load gauge's second
    # arc. Written by wallbox_poller._redis_state every 10 s while charging
    # and every 30 s idle, so anything older than two minutes means that
    # recorder is down -- and then the honest answer is None, not the last
    # watts it happened to see. The panel draws None and 0 the same way.
    data1["carPower"] = None
    data1["carTodayKwh"] = None
    try:
        raw = db.get("wallbox_state")
        if raw:
            wb = pickle.loads(raw)
            if time.time() - float(wb.get("ts") or 0) < 120:
                data1["carPower"] = wb.get("power_w") if wb.get("charging") else 0.0
                data1["carTodayKwh"] = wb.get("today_kwh")
    except Exception as e:
        log.warning("wallbox_state read failed: %s", e)

    return {
        "data" : data1
    }


def heatpump_setOnOff(**kwargs):
    data = _hpDps()
    new_state = not data.get(str(DPS_POWER), False)
    hpTuya.set_value(DPS_POWER, new_state)
    data[str(DPS_POWER)] = new_state
    log.info("Switch HP: %s" % new_state)
    return {"hpTuyaData": data}


# smart, mute, strong
def heatpump_setMode(**kwargs):
    mode = kwargs.get("mode")
    if mode not in ("smart", "mute", "strong"):
        return {}

    hpTuya.set_value(DPS_MODE, mode)
    data = _hpDps()
    log.info("TT mode : %s" % data)
    return {"hpTuyaData": data}


# heat, cool (wth, wth_heat, wth_cool not supported here yet)
def heatpump_setWorkMode(**kwargs):
    mode = kwargs.get("mode")
    if mode not in ("cool", "heat"):
        return {}

    hpTuya.set_value(DPS_WORK_MODE, mode)
    data = _hpDps()
    conf.db.conn.set("heating_direction", "cooling" if mode == "cool" else "heating")
    log.info("TT mode : %s" % data)
    return {"hpTuyaData": data}


def heatpump_status(**kwargs):
    """Live snapshot the control panel polls every couple of seconds.
    Folds the active work-mode target into the same response so the
    UI doesn't need a second round-trip to keep the setpoint number
    in sync."""
    dps = _hpDps() or {}
    mode = dps.get(str(DPS_WORK_MODE))
    if mode == "cool":
        key = "heatpump_status_cooling_target_water_temp"
    else:
        key = "heatpump_status_heating_target_water_temp"
    raw = conf.db.conn.get(key)
    target = None
    if raw is not None:
        try:
            target = int(raw)
        except Exception:
            pass
    return {
        "hpTuyaData": dps,
        "targetTemp": target,
        "workMode":   mode,
    }


def heatpump_setTemp(**kwargs):
    """Bump the target water temp for whichever mode is active right now —
    cool mode edits PG1 cooling setpoint, anything else edits heating.
    kwargs: direction=up|down or value=N (°C)."""
    try:
        workMode = hpTuya.status().get("dps", {}).get(str(DPS_WORK_MODE))
    except Exception:
        workMode = None

    if workMode == "cool":
        res = _setPg1Setpoint(PG1_COOLING_TARGET_TEMP, kwargs,
                              RANGE_COOLING_TARGET_TEMP, "cooling_target_temp")
        redis_key = "heatpump_status_cooling_target_water_temp"
    else:
        res = _setPg1Setpoint(PG1_HEATING_TARGET_TEMP, kwargs,
                              RANGE_HEATING_TARGET_TEMP, "heating_target_temp")
        redis_key = "heatpump_status_heating_target_water_temp"
    if res.get("ok"):
        conf.db.conn.set(redis_key, res["value"])
    return {"temperature": res.get("value")} if res.get("ok") else {}


def heatpump_setCoolingTemp(**kwargs):
    """Set cooling target water temperature. kwargs: direction=up|down or value=N (°C)."""
    res = _setPg1Setpoint(PG1_COOLING_TARGET_TEMP, kwargs, RANGE_COOLING_TARGET_TEMP, "cooling_target_temp")
    return {"temperature": res.get("value")} if res.get("ok") else {}


def heatpump_setDHWTemp(**kwargs):
    """Set DHW (domestic hot water) target temperature. kwargs: direction=up|down or value=N (°C)."""
    res = _setPg1Setpoint(PG1_DHW_TARGET_TEMP, kwargs, RANGE_DHW_TARGET_TEMP, "dhw_target_temp")
    return {"temperature": res.get("value")} if res.get("ok") else {}


def heatpump_setCoolingReturnDifference(**kwargs):
    """Set the temperature differential between return water and cooling
    target temp (manual code P01). kwargs: direction=up|down or value=N (°C)."""
    res = _setPg1Setpoint(PG1_COOLING_RETURN_DIFF, kwargs, RANGE_COOLING_RETURN_DIFF, "cooling_return_diff")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setReturnDifference(**kwargs):
    """Legacy alias for heatpump_setCoolingReturnDifference. The original
    label "heating return diff" was wrong — manual confirms P01 is for
    the cooling target."""
    return heatpump_setCoolingReturnDifference(**kwargs)


def heatpump_setDHWReturnDifference(**kwargs):
    """Set DHW return-water differential. kwargs: direction=up|down or value=N (°C)."""
    res = _setPg1Setpoint(PG1_DHW_RETURN_DIFF, kwargs, RANGE_DHW_RETURN_DIFF, "dhw_return_diff")
    return {"value": res.get("value")} if res.get("ok") else {}


def _setPgEnum(group, index, kwargs, allowed, label):
    """Generic enum setter for parameter_group_<group> indices that hold
    a discrete code rather than a temperature."""
    val = kwargs.get("value")
    try:
        val = int(val)
    except (TypeError, ValueError):
        return {}
    if val not in allowed:
        log.warning("heat pump %s: rejected value %s (allowed: %s)" % (label, val, sorted(allowed)))
        return {}
    ints = _pgRead(group)
    if ints is None:
        return {}
    if ints[index] == val:
        return {"value": val, "unchanged": True}
    ints[index] = val
    _pgWrite(group, ints)
    log.info("heat pump %s -> %s" % (label, val))
    return {"value": val}


def _setPg1Enum(index, kwargs, allowed, label):
    return _setPgEnum(1, index, kwargs, allowed, label)


def heatpump_setFunction(**kwargs):
    """Set the heat pump function (which subsystems are active). kwargs: value=N
    (1=heating, 2=heating+cooling, 3=heating+DHW, 4=heating+cooling+DHW)."""
    return _setPg1Enum(PG1_FUNCTION_MODE, kwargs,
                       {HP_FUNCTION_HEATING_ONLY, HP_FUNCTION_HEATING_COOLING,
                        HP_FUNCTION_HEATING_DHW, HP_FUNCTION_HEATING_COOLING_DHW},
                       "function_mode")


def heatpump_setPumpAfterTarget(**kwargs):
    """Set water-pump behaviour after target temperature is reached
    (manual code F02). kwargs: value=0 (intermittent), 1 (all time) or
    2 (stop at constant temp)."""
    return _setPg1Enum(PG1_PUMP_AFTER_TARGET, kwargs,
                       {HP_PUMP_AFTER_INTERMITTENT, HP_PUMP_AFTER_ALL_TIME, HP_PUMP_AFTER_STOP},
                       "pump_after_target")


def heatpump_setPumpCycleMin(**kwargs):
    """Set the circulation-pump on/off cycle length (minutes), used when
    pump_after_target is set to intermittent. kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_PUMP_CYCLE_MIN, kwargs, RANGE_PUMP_CYCLE_MIN, "pump_cycle_min")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setPipeHeaterAmbTemp(**kwargs):
    """Set the ambient-temperature threshold below which the pipe heater
    (anti-freeze) starts. kwargs: direction=up|down or value=N (°C)."""
    res = _setPg1Setpoint(PG1_PIPE_HEATER_AMB_TEMP, kwargs, RANGE_PIPE_HEATER_AMB_TEMP, "pipe_heater_amb_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setFreqAfterConstTemp(**kwargs):
    """Set compressor frequency mode after a constant water temperature
    has been reached (manual code P25). kwargs: value=0 (decrease) or
    value=1 (non-decrease)."""
    return _setPg1Enum(PG1_FREQ_AFTER_CONST_TEMP, kwargs,
                       {HP_FREQ_AFTER_REDUCED, HP_FREQ_AFTER_FIXED},
                       "freq_after_const_temp")


def heatpump_setFreqAfterTarget(**kwargs):
    """Legacy alias for heatpump_setFreqAfterConstTemp."""
    return heatpump_setFreqAfterConstTemp(**kwargs)


def heatpump_setWaterTempComp(**kwargs):
    """Set water-temperature compensation offset (°C). Compensates for
    sensor placement so the displayed/target temp matches the actual
    delivered water temp. kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_WATER_TEMP_COMP, kwargs, RANGE_WATER_TEMP_COMP, "water_temp_comp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDisinfectCycleDays(**kwargs):
    """Set the legionella disinfection cycle interval (days). 0 disables
    the high-temperature disinfection program. kwargs: direction=up|down
    or value=N."""
    res = _setPg1Setpoint(PG1_DISINFECT_CYCLE_DAYS, kwargs, RANGE_DISINFECT_CYCLE_DAYS, "disinfect_cycle_days")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDisinfectStartHour(**kwargs):
    """Set the hour of day (0..23) at which the legionella disinfection
    program runs. kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_DISINFECT_START_HOUR, kwargs, RANGE_DISINFECT_START_HOUR, "disinfect_start_hour")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDisinfectSustainMin(**kwargs):
    """Set how long (minutes) the legionella disinfection program holds
    the high temperature. kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_DISINFECT_SUSTAIN_MIN, kwargs, RANGE_DISINFECT_SUSTAIN_MIN, "disinfect_sustain_min")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDisinfectTargetTemp(**kwargs):
    """Set the target temperature (°C) of the legionella disinfection
    program. kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_DISINFECT_TARGET_TEMP, kwargs, RANGE_DISINFECT_TARGET_TEMP, "disinfect_target_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDisinfectHpTemp(**kwargs):
    """Set the heat-pump output setpoint (°C) used during the disinfection
    program (the value the heat pump itself drives toward, separate from
    the tank target). kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_DISINFECT_HP_TEMP, kwargs, RANGE_DISINFECT_HP_TEMP, "disinfect_hp_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setHeatingAutoAdjust(**kwargs):
    """Enable or disable automatic adjustment of the heating target
    temperature (typically based on outdoor temperature / weather).
    kwargs: value=0 (disabled) or value=1 (enabled)."""
    return _setPg1Enum(PG1_HEATING_AUTO_ADJUST, kwargs, {0, 1}, "heating_auto_adjust")


def heatpump_setHeatingCompAmbTemp(**kwargs):
    """Set the reference ambient temperature used by the heating
    compensation curve. kwargs: direction=up|down or value=N (°C)."""
    res = _setPg1Setpoint(PG1_HEATING_COMP_AMB_TEMP, kwargs, RANGE_HEATING_COMP_AMB_TEMP, "heating_comp_amb_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setTargetTempCompCoef(**kwargs):
    """Set the target temperature compensation coefficient (slope of
    the compensation curve). kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_TARGET_TEMP_COMP_COEF, kwargs, RANGE_TARGET_TEMP_COMP_COEF, "target_temp_comp_coef")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDhwHeaterStartTime(**kwargs):
    """Set the delay (minutes) before the DHW backup electric heater
    starts when the heat pump can't reach DHW target on its own.
    kwargs: direction=up|down or value=N."""
    res = _setPg1Setpoint(PG1_DHW_HEATER_START_TIME, kwargs, RANGE_DHW_HEATER_START_TIME, "dhw_heater_start_time")
    return {"value": res.get("value")} if res.get("ok") else {}


# --- parameter_group_2 setters ---

def heatpump_setDcPumpMode(**kwargs):
    """Set the DC circulation pump mode.
    kwargs: value=0 (off), value=1 (automatic) or value=2 (manual)."""
    return _setPgEnum(2, PG2_DC_PUMP_MODE, kwargs,
                      {HP_DC_PUMP_OFF, HP_DC_PUMP_AUTO, HP_DC_PUMP_MANUAL},
                      "dc_pump_mode")


def heatpump_setDcPumpManualSpeed(**kwargs):
    """Set the DC water-pump speed in percent, used when DC pump mode is
    manual. kwargs: direction=up|down or value=N."""
    res = _setPgSetpoint(2, PG2_DC_PUMP_MANUAL_SPEED, kwargs,
                         RANGE_DC_PUMP_MANUAL_SPEED, "dc_pump_manual_speed")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostFreq(**kwargs):
    """Set compressor frequency (Hz) during a defrost cycle. Higher
    frequency clears ice faster but uses more power."""
    res = _setPgSetpoint(2, PG2_DEFROST_FREQ, kwargs, RANGE_DEFROST_FREQ, "defrost_freq")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostPeriod(**kwargs):
    """Set the minimum interval between defrost cycles (minutes). Too
    low wastes energy, too high lets ice build up on the evaporator."""
    res = _setPgSetpoint(2, PG2_DEFROST_PERIOD, kwargs, RANGE_DEFROST_PERIOD, "defrost_period")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostEnterTemp(**kwargs):
    """Set the ambient-temperature threshold (°C) below which defrost
    cycles are allowed. Above this temperature ice does not form on
    the outdoor coil so defrost is suppressed."""
    res = _setPgSetpoint(2, PG2_DEFROST_ENTER_TEMP, kwargs, RANGE_DEFROST_ENTER_TEMP, "defrost_enter_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostTime(**kwargs):
    """Set the maximum duration of a single defrost cycle (minutes).
    Acts as a safety cap if the cycle's normal exit conditions fail."""
    res = _setPgSetpoint(2, PG2_DEFROST_TIME, kwargs, RANGE_DEFROST_TIME, "defrost_time")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostExitTemp(**kwargs):
    """Set the evaporator-coil temperature (°C) at which a defrost cycle
    ends — the cycle stops once the coil warms back up to this value,
    indicating the ice has melted."""
    res = _setPgSetpoint(2, PG2_DEFROST_EXIT_TEMP, kwargs, RANGE_DEFROST_EXIT_TEMP, "defrost_exit_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostEvapDiff1(**kwargs):
    """Set the first ambient-vs-evaporator temperature delta (°C) used
    to detect frost build-up. A coil colder than ambient by this much
    is the early warning threshold."""
    res = _setPgSetpoint(2, PG2_DEFROST_EVAP_DIFF_1, kwargs, RANGE_DEFROST_EVAP_DIFF, "defrost_evap_diff_1")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostEvapDiff2(**kwargs):
    """Set the second ambient-vs-evaporator temperature delta (°C) — the
    firm threshold that actually triggers a defrost cycle."""
    res = _setPgSetpoint(2, PG2_DEFROST_EVAP_DIFF_2, kwargs, RANGE_DEFROST_EVAP_DIFF, "defrost_evap_diff_2")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setDefrostAmbTemp(**kwargs):
    """Set the maximum ambient temperature (°C) above which no defrost
    cycle will be initiated (no ice can form on the outdoor coil)."""
    res = _setPgSetpoint(2, PG2_DEFROST_AMB_TEMP, kwargs, RANGE_DEFROST_AMB_TEMP, "defrost_amb_temp")
    return {"value": res.get("value")} if res.get("ok") else {}


# --- parameter_group_7 setters ---

def heatpump_setSmartGrid(**kwargs):
    """Set the Smart Grid Ready capability mode.
    kwargs: value=0 (disabled), value=1 (passive) or value=2 (active).
    See the comment on PG7_SMART_GRID for what each mode is supposed
    to do."""
    return _setPgEnum(7, PG7_SMART_GRID, kwargs,
                      {HP_SMART_GRID_DISABLED, HP_SMART_GRID_PASSIVE, HP_SMART_GRID_ACTIVE},
                      "smart_grid")


def heatpump_setSmartGridOpTime(**kwargs):
    """Set how long (minutes) the heat pump stays in the SG-triggered
    mode after a grid signal is received. kwargs: direction=up|down or value=N."""
    res = _setPgSetpoint(7, PG7_SMART_GRID_OP_TIME, kwargs,
                         RANGE_SMART_GRID_OP_TIME, "smart_grid_op_time")
    return {"value": res.get("value")} if res.get("ok") else {}


def heatpump_setEHeaterMode(**kwargs):
    """Pick which subsystems are allowed to engage the electric backup
    heater. kwargs: value=0 (off), 1 (heating only), 2 (DHW only) or
    3 (both). See PG7_E_HEATER_MODE for cost / comfort trade-offs."""
    return _setPgEnum(7, PG7_E_HEATER_MODE, kwargs,
                      {HP_E_HEATER_OFF, HP_E_HEATER_HEATING,
                       HP_E_HEATER_DHW, HP_E_HEATER_BOTH},
                      "e_heater_mode")


def _seriesFromHp(df, series_col):
    """Project an InfluxDB result frame into the {x, y} pairs the chart
    JS expects. Returns [] when the query came back empty (e.g. there's
    a gap in the data — happened after the recent 36 h heat-pump outage),
    so the UI just shows an empty chart instead of crashing."""
    if df.empty or series_col not in df.columns or 'time' not in df.columns:
        return []
    out = df[['time', series_col]].rename(columns={'time': 'x', series_col: 'y'})
    return json.loads(out.to_json(orient="records", date_format="iso"))


def heatpump_hourlyCharts():
    client = conf.Influx.getHpClient()

    res = client.query("""
        SELECT
            mean(ambientTemperature) as ambientTemperature

        FROM hp WHERE time > now() - 24h group by time(1h) order by time desc limit 24
    """)
    df = pd.DataFrame(res.get_points())

    return {
        "data1" : _seriesFromHp(df, 'ambientTemperature')
    }


def heatpump_chartLoad(**kwargs):
    client = conf.Influx.getHpClient()

    res = client.query("""
        SELECT
            mean(ambientTemperature) as ambientTemperature

        FROM hp WHERE time > now() - 30d group by time(1d) order by time desc limit 30
    """)
    dfDays = pd.DataFrame(res.get_points())

    res = client.query("""
        SELECT
            mean(power) as power,
            mean(waterInletTemperature) as waterInletTemperature,
            mean(waterOutletTemperature) as waterOutletTemperature

        FROM hp WHERE time > now() - 48h group by time(1h) order by time desc limit 48
    """)
    df = pd.DataFrame(res.get_points())
   
    # Pull the right target temp for the current work mode. The TC keeps
    # heating and cooling setpoints separately on PG1, and the UI button
    # has to track whichever one is live or the +/- pair edits the wrong
    # one. Both values get cached so heatpump_setTemp can do an instant
    # optimistic update without round-tripping to the cloud.
    pg1 = _pg1Read()
    hpTuyaData = hpTuya.status()
    workMode = (hpTuyaData or {}).get("dps", {}).get(str(DPS_WORK_MODE))

    if pg1:
        heatTarget = pg1[PG1_HEATING_TARGET_TEMP]
        coolTarget = pg1[PG1_COOLING_TARGET_TEMP]
        conf.db.conn.set("heatpump_status_heating_target_water_temp", heatTarget)
        conf.db.conn.set("heatpump_status_cooling_target_water_temp", coolTarget)
    else:
        heatTarget = coolTarget = None

    activeTarget = coolTarget if workMode == "cool" else heatTarget

    return {
        "hpTuyaData" : hpTuyaData.get("dps", None),
        "workMode" : workMode,
        # Kept the legacy key name so the existing client.js render code
        # works unchanged; the value now follows the active mode.
        "heatingTargetWaterTemp" : activeTarget,
        "coolingTargetWaterTemp" : coolTarget,
        "data1" : _seriesFromHp(dfDays, 'ambientTemperature'),
        "data2" : _seriesFromHp(df,     'power'),
        "data3" : _seriesFromHp(df,     'waterInletTemperature'),
        "data4" : _seriesFromHp(df,     'waterOutletTemperature'),
    }


def energy_months(**kwargs):
    """Monthly energy for the panel's Spotřeba tab.

    Four series a month: what the house took, what the heat pump took of
    that, what the array made, and what the billing meter charged for. The
    first three are measurements; the fourth is the meter's exact interval
    totals divided up by month. `energy_monthly` explains why that last one
    cannot simply be read out of InfluxDB, and each month carries a
    `grid_src` flag saying whether its figure is a reading or an allocation.
    """
    return energy_monthly.monthlySeries(**kwargs)


def energy_days(**kwargs):
    """Daily energy for the panel's Solár → Dny bars.

    Harvest, grid import, what the house took and what went into the car, per
    calendar day. `energy_daily` explains why the grid figure here is the
    inverter's balance rather than the billing meter (a day has no meter
    reading to anchor it) and why the car is drawn beside the stack instead of
    on top of it.
    """
    return energy_daily.dailySeries(**kwargs)


# Backward-compatible aliases for legacy frontend method names
headpump_hourlyCharts = heatpump_hourlyCharts
chart_heat_pump_load = heatpump_chartLoad


