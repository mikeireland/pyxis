# Copied unchanged from pyxis_panel/rules.py (the status panel, not in this repository) on 2026-12-17 (md5 f689564b0a2fc26f0b9476caebbdd2d9), so that the 3-D view and
# the panel judge the tracking with the same rules (plan 7.5). Do not edit here: copy the panel's file again.
"""面板的判断：每台在不在跟星、对准怎么样、光纤相机里有没有星、最上面那句话写什么。

这里只有计算，不联网，所以可以拿以前的日志回放来测（tests/test_rules.py）。
门槛是用 2026-12-09 晚的日志试出来的，只有一个晚上的数据。
"""
import math
import time
from collections import deque

GOOD, WARN, ALARM, INFO, OFF = "good", "warn", "alarm", "info", "off"
ARCSEC = 206265.0


def altaz(ra_deg, dec_deg, t_unix, lat_deg, lon_deg):
    """目标的高度、方位（度）。没做岁差等修正，差约 0.2 度，只用来显示和换算。"""
    d = t_unix / 86400.0 + 2440587.5 - 2451545.0
    gmst = (280.46061837 + 360.98564736629 * d) % 360.0
    ha = math.radians((gmst + lon_deg - ra_deg) % 360.0)
    dec, lat = math.radians(dec_deg), math.radians(lat_deg)
    alt = math.asin(math.sin(dec) * math.sin(lat) + math.cos(dec) * math.cos(lat) * math.cos(ha))
    az = math.atan2(-math.cos(dec) * math.sin(ha), math.sin(dec) * math.cos(lat) - math.cos(dec) * math.sin(lat) * math.cos(ha))
    return math.degrees(alt), math.degrees(az) % 360.0


def az_rate(ra, dec, t, lat, lon):
    """天空转动让目标方位每秒变多少角秒。"""
    a, b = altaz(ra, dec, t, lat, lon)[1], altaz(ra, dec, t + 20, lat, lon)[1]
    return ((b - a + 540) % 360 - 180) * 3600 / 20


def slope(points):
    """最小二乘斜率：points 是 [(秒, 值)]"""
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    return sum((p[0] - mx) * (p[1] - my) for p in points) / sxx if sxx > 0 else 0.0


def dur(s):
    s = int(round(s))
    return "%d s" % s if s < 60 else "%d min %02d s" % (s // 60, s % 60) if s < 3600 else "%d h %d min" % (s // 3600, s % 3600 // 60)


def low(t):
    return t[:1].lower() + t[1:]


def cap(t):
    return t[:1].upper() + t[1:]


class RobotJudge:
    """一台机器人。每来一次新读数调用 update()，返回界面要显示的东西。"""

    DRIFT_WINDOW, DRIFT_HOLD = 20.0, 5.0    # 秒：看多长一段；超过门槛要持续多久
    LEAVE_WAIT = 1.0                        # 秒：离开跟踪后等这么久，看是不是有人主动停的
    GAIN_WAIT = 8.0                         # 秒：进闭环后，增益最多可以晚这么久才设上

    def __init__(self, name, good_arcsec=100.0, stale_s=10.0, lost_stale_s=120.0):
        self.name, self.good, self.stale_s, self.lost_stale = name, good_arcsec, stale_s, lost_stale_s
        self.offs = deque()            # (时间, 方位偏差, 高度偏差)：每次新星图一个点
        self.last_off_key = None
        self.off_seen_at = None        # 最近一次偏差变化的时间
        self.first_seen = None
        self.close_since = None        # 闭环从什么时候开始
        self.was_tracking = False      # 这一段跟踪还没有了结
        self.left_at = None
        self.lost_since = None
        self.lost_why = ""
        self.drift_since = None
        self.zero_gain_since = None
        self.counter = None
        self.counter_at = None
        self.steps = None
        self.moved_at = None
        self.ps_only_since = None

    def sky(self, az, alt, target_alt):
        return math.hypot(az * math.cos(math.radians(target_alt if target_alt is not None else 0.0)), alt)

    def update(self, now, rc, rc_age, ps, target=None, we_stopped=False):
        """rc: RC.status 的 dict；rc_age: 它是几秒前的（None = 从没读到过）；ps: PS.status 的 dict 或 None；
        target: (高度, 方位速率) 或 None；we_stopped: 面板自己刚按过急停"""
        out = self._judge(now, rc, rc_age, ps, target, we_stopped)
        talt = target[0] if target else None
        out["name"] = self.name
        out["history"] = [(now - t, self.sky(a, b, talt)) for t, a, b in self.offs if now - t <= 120]
        out["moving"] = self.moved_at is not None and now - self.moved_at < 1.5
        out["lost_for"] = None if self.lost_since is None else now - self.lost_since
        return out

    def _res(self, label, level, sub="", sky=None, code=""):
        return {"label": label, "level": level, "sub": sub, "sky": sky, "code": code}

    def _judge(self, now, rc, rc_age, ps, target, we_stopped):
        if self.first_seen is None:
            self.first_seen = now
        if rc is None or rc_age is None or rc_age > 2.5:
            if rc_age is None and now - self.first_seen < 2.5:
                return self._res("Connecting", OFF, code="connecting")
            return self._res("No reply", ALARM if self.was_tracking else OFF,
                             "never connected" if rc_age is None else "no new data for %s" % dur(rc_age), code="silent")

        gss, st = rc.get("loop_status"), rc.get("st_status")
        if rc.get("loop_counter") != self.counter:
            self.counter, self.counter_at = rc.get("loop_counter"), now
        steps = rc.get("delta_motors")
        if steps != self.steps:
            if self.steps is not None:
                self.moved_at = now
            self.steps = steps
        loop_ok = self.counter_at is not None and now - self.counter_at < 2.0

        # 新的星敏感器偏差
        off = rc.get("st_offsets") or [0, 0]
        key = (off[0], off[1])
        if key != self.last_off_key:
            if self.last_off_key is not None and key != (0, 0):
                self.offs.append((now, off[0], off[1]))
                self.off_seen_at = now
            self.last_off_key = key
        while self.offs and now - self.offs[0][0] > 300:
            self.offs.popleft()
        age = rc.get("offset_age_s")
        if age is None or age < 0:
            age = now - self.off_seen_at if self.off_seen_at is not None else None
        talt, trate = target if target else (None, None)
        sky = self.sky(off[0], off[1], talt) if age is not None else None
        ps_running = bool(ps) and ps.get("state") == 1

        tracking = gss == 4 and st == 3
        if tracking:
            if self.close_since is None:
                self.close_since = now
            self.was_tracking, self.left_at, self.ps_only_since = True, None, None
        else:
            self.close_since = self.drift_since = self.zero_gain_since = None

        if not loop_ok:
            if gss in (1, 5) and not self.was_tracking:
                return self._res("Control is off", OFF, "control loop not started", code="loop_off")
            return self._res("Control stuck", ALARM, "control loop has stopped", code="loop_dead")

        if tracking:
            why = self._lost_while_tracking(now, rc, age, trate)
            if why:
                return self._lost(now, why, sky)
            self.lost_since = None
            if age is None:
                return self._res("Tracking", WARN, "no new star image yet", sky, "track_new")
            fresh = "solved just now" if age < 1.5 else "solved %s ago" % dur(age)
            if ps is not None and ps.get("state") == 0 and age > 2.0:
                # 2026-12-16 起的控制程序：没有新星图时，机器人照学到的速度再转最多 120 秒
                return self._res("Still turning", WARN, "solver off, robot still on", sky, "track_stale")
            if age > self.stale_s:
                return self._res("Tracking, old image", WARN, fresh, sky, "track_stale")
            if sky <= self.good:
                return self._res("On the star", GOOD, fresh, sky, "track_good")
            return self._res("Tracking, behind", WARN, fresh, sky, "track_behind")

        if gss == 4 and st == 2:
            self.was_tracking, self.lost_since, self.left_at = False, None, None
            return self._res("Slewing", INFO, "blind slew", None, "slew")

        # 到这里：不在跟踪，也不在转过去
        if we_stopped or (ps is not None and not ps_running and self.lost_since is None):
            # 面板按的急停，或者解星图程序也停了：是有人主动停的
            if self.was_tracking and not we_stopped and self.left_at is None:
                self.left_at = now
            if we_stopped or self.left_at is None or now - self.left_at >= self.LEAVE_WAIT:
                self.was_tracking, self.left_at, self.lost_since, self.ps_only_since = False, None, None, None
        if self.lost_since is not None and ps is not None and not ps_running:
            # 掉了以后，有人把解星图也停了：不再报警
            self.lost_since, self.was_tracking, self.left_at = None, False, None
        if self.was_tracking:
            self.left_at = self.left_at or now
            if now - self.left_at >= self.LEAVE_WAIT or self.lost_since is not None:
                return self._lost(now, "stopped tracking", sky, since=self.left_at)
            return self._res("Tracking", WARN, "state just changed", sky, "track_leaving")
        if ps_running and gss != 4:
            self.ps_only_since = self.ps_only_since or now
            if now - self.ps_only_since > 3.0:
                return self._lost(now, "solving, but not tracking", sky, since=self.ps_only_since)
        else:
            self.ps_only_since = None
        self.lost_since = None

        if gss == 4:
            if st == 1:
                return self._res("Ready", INFO, "waiting for a star image", None, "ready")
            if st == 4:
                return self._res("Centroiding", INFO, "", None, "centroid")
            if st == 5:
                return self._res("Error", ALARM, "tracking state is ERROR", None, "st_error")
            return self._res("Levelling", INFO, self._level_text(rc), None, "level")
        if self.moved_at is not None and now - self.moved_at < 1.5:
            return self._res("Moving", INFO, "not tracking a star", None, "moving")
        return self._res("Not tracking", OFF, "standing still", None, "idle")

    @staticmethod
    def _level_text(rc):
        try:
            return "roll %.0f″, pitch %.0f″" % (rc["roll"], rc["pitch"])
        except (KeyError, TypeError):
            return ""

    def _lost(self, now, why, sky, since=None):
        if self.lost_since is None:
            self.lost_since = since if since is not None else now
        self.lost_why = why
        return self._res("Lost", ALARM, why, sky, "lost")

    def _lost_while_tracking(self, now, rc, age, trate):
        """还在闭环状态，但其实没跟住。返回原因或 None。"""
        g = rc.get("gains")
        if g is not None and g[0] == 0:
            self.zero_gain_since = self.zero_gain_since or now
            if now - self.zero_gain_since > self.GAIN_WAIT:
                return "gain is 0, it cannot move"
        else:
            self.zero_gain_since = None
        if age is not None and age > self.lost_stale:
            return "not solved for %s" % dur(age)
        # 方位偏差按天空转动的速度一直变大：机器人其实没在动
        lo, hi = 12.0, 30.0
        if trate is not None:
            if abs(trate) < 8.0:
                return None                 # 星走得太慢，这一条分不出来，靠状态判断
            lo, hi = 0.55 * abs(trate), 1.45 * abs(trate)
        pts = [(t, abs(a)) for t, a, _ in self.offs if now - t <= self.DRIFT_WINDOW and t >= self.close_since]
        # 最近这几秒也还在变大才算：被碰了一下、偏差跳上去又稳住的，不算（21:33:39 有过一次）
        late = [p for p in pts if now - p[0] <= 0.4 * self.DRIFT_WINDOW]
        if len(late) < 3:
            late = pts[-3:]
        if len(pts) >= 5 and pts[-1][0] - pts[0][0] > 0.6 * self.DRIFT_WINDOW and lo < slope(pts) < hi and slope(late) > lo:
            self.drift_since = self.drift_since or now
            if now - self.drift_since >= self.DRIFT_HOLD:
                return "drifting off the star"
        else:
            self.drift_since = None
        return None


class AlignJudge:
    """对准（Start Align）。cm_state 是状态机说的：STOP / RESET / FINDING_LEDS / AQUIRING / TRACKING"""

    STALE = 3.0

    def __init__(self, deputy, good_mm=5.0):
        self.deputy, self.good = deputy, good_mm
        self.sig, self.sig_at = None, None
        self.on = None

    def update(self, now, cm_state, err, both_tracking=False):
        out = {"on": None, "level": OFF, "title": "Alignment ?", "note": "state machine not replying", "lr": None, "ud": None, "d": None}
        if cm_state is None:
            return out
        self.on = out["on"] = cm_state != "STOP"
        if not self.on:
            self.sig = None
            out.update(title="Alignment off", level=WARN if both_tracking else OFF, note="keep it on while tracking" if both_tracking else "")
            return out
        out.update(title="Alignment on", level=GOOD, note="")
        if err:
            try:
                sig = (err["alpha_1"]["x"], err["alpha_1"]["y"], err["alpha_2"]["x"], err["alpha_2"]["y"])
                out["ud"], out["lr"] = float(err["dlt_p"]["x"]), float(err["dlt_p"]["y"])
                d = float(err.get("d_mm", err.get("d_raw_mm", -1)))
                out["d"] = d / 1000.0 if d > 0 else None
            except (KeyError, TypeError, ValueError):
                sig = None
            if sig is not None and sig != self.sig:
                if self.sig is None:
                    self.sig_at = now      # 第一次读到，只当基准
                else:
                    self.sig_at = now
                self.sig = sig
        fresh = self.sig_at is not None and self.sig is not None and now - self.sig_at <= self.STALE
        if not fresh:
            out.update(level=WARN, note="LEDs not updating, not aligning", lr=None, ud=None, d=None)
        elif max(abs(out["lr"]), abs(out["ud"])) > self.good:
            out["level"] = WARN
        return out


SEARCH_TEXT = {"SEARCHING": "Searching", "PAUSED": "Search paused", "VERIFYING": "Checking a spot", "CENTRING": "Centring the star",
               "FOUND": "Star found", "HOLDING": "Holding the star", "NOT_FOUND": "No star found", "FAILED": "Search failed",
               "MOVING": "Moving one step", "STOPPED": "Search stopped"}


def fiber(cam_state, cam_age, search, search_age):
    """光纤相机那一格。cam_state 是 FI.status；search 是螺旋搜索程序的 FS.status（没装就是 None）。
    有没有星只听检测程序的：它在搜索时才算，所以平时这里不下结论。"""
    out = {"title": "", "level": OFF, "note": "", "spot": None}
    if cam_state is None or cam_age is None or cam_age > 6:
        return dict(out, title="No reply")
    if "Not Connected" in cam_state:
        return dict(out, title="Not connected")
    if not cam_state.startswith("Camera Running"):
        return dict(out, title="Not running")
    if search is None or search_age is None or search_age > 6:
        return dict(out, title="No star detection", note="search program not running; faint stars do not show in this picture")
    st = search.get("state", "IDLE")
    if st == "IDLE":
        return dict(out, title="Not searching", note="stars are only detected during a search")
    note = ""
    if st in ("SEARCHING", "PAUSED") and search.get("points"):
        note = "point %s of %s" % (search.get("point", "?"), search["points"])
    if search.get("problem"):
        note = str(search["problem"])
    det = search.get("detection") or {}
    seen = bool(det.get("found")) or st in ("FOUND", "CENTRING")
    hold = search.get("hold") or {}
    if st == "HOLDING" and hold.get("error_px"):
        note = "%.0f px from the target" % math.hypot(*hold["error_px"])
    out.update(title=SEARCH_TEXT.get(st, st.replace("_", " ").capitalize()), note=note,
               level=GOOD if seen else ALARM if st == "FAILED" else WARN if st == "NOT_FOUND" else INFO)
    if det.get("found"):
        out["spot"] = (det.get("x"), det.get("y"))
        if st == "SEARCHING":
            out["title"] = "Star seen"
    return out


def headline(robots, align, sim=False, target_set=True):
    """最上面那一大块：一句话 + 一行小字。robots 是 RobotJudge.update() 的结果，按顺序。"""
    codes = {r["name"]: r["code"] for r in robots}
    lost = [r for r in robots if r["code"] == "lost"]
    if lost:
        r = lost[0]
        if len(lost) == len(robots) > 1:
            t = "Both lost the star" if len(robots) == 2 else "All lost the star"
        else:
            t = "%s lost the star" % r["name"]
        rate = ""
        h = [(-a, s) for a, s in r["history"] if a < 30]
        if len(h) >= 5:
            v = slope(h)
            if v > 2:
                rate = ", error growing %.0f″/s" % v
        return ALARM, t, "%s ago: %s%s" % (dur(r["lost_for"]), r["sub"], rate)
    dead = [r for r in robots if r["level"] == ALARM]
    if dead:
        return ALARM, "%s: %s" % (dead[0]["name"], low(dead[0]["label"])), cap(dead[0]["sub"]) + ". If it is moving, cut the power"
    silent = [r for r in robots if r["code"] in ("silent", "connecting")]
    if silent:
        if len(silent) == len(robots):
            return OFF, "No reply from either robot" if len(robots) == 2 else "No reply from any robot", "Switched off, or this PC is not on the Pyxis network"
        return WARN, "%s: no reply" % silent[0]["name"], cap(silent[0]["sub"])
    if not target_set and any(c in ("ready", "slew") or c.startswith("track") for c in codes.values()):
        return WARN, "No target set", "Choose a star first"
    tr = [r for r in robots if r["code"].startswith("track")]
    if len(tr) == len(robots):
        skies = [r["sky"] for r in tr if r["sky"] is not None]
        al = "Alignment on" if align["on"] else "Alignment off" if align["on"] is False else "Alignment unknown"
        if all(r["code"] == "track_good" for r in tr):
            if align["on"] and align["level"] == GOOD:
                return GOOD, "Both on the star and aligned", "Both within %.0f″ of the star" % max(skies)
            return WARN, "Both on the star", al if align["on"] is not True else "Alignment on, but " + (align["note"] or "still more than 5 mm off")
        worst = max(skies) if skies else None
        stale = [r["name"] for r in tr if r["code"] == "track_stale"]
        if stale:
            return WARN, "Both tracking", "%s: no recent star image. %s" % (", ".join(stale), al)
        return WARN, "Both tracking" + (", up to %d″ behind" % (round(worst / 10) * 10) if worst else ""), \
            al + ". The fibre camera needs less than 100″"
    if tr:
        rest = [r for r in robots if r not in tr][0]
        return WARN, "Only %s is tracking" % tr[0]["name"], "%s: %s" % (rest["name"], low(rest["label"]))
    if any(r["code"] == "slew" for r in robots):
        return INFO, "Slewing: %s" % ", ".join(r["name"] for r in robots if r["code"] == "slew"), "Stand clear and watch the cables"
    if any(r["code"] in ("ready", "level", "moving", "centroid") for r in robots):
        r = [r for r in robots if r["code"] in ("ready", "level", "moving", "centroid")][0]
        return INFO, "%s: %s" % (r["name"], low(r["label"])), cap(r["sub"])
    return OFF, "Not tracking", "Both robots are standing still"
