"""Positions on the sky, with the plate solver's own formulas (servers/plate_solver/sim_sky.py and conversion.py),
because the control programs turn the robots by these; the view must agree with them, not with an almanac
(they differ by about 0.2 deg: no precession, nutation or refraction). Site from the config ([site]).
"""
import math

J2000_UNIX = 946728000.0          # 2000-01-01 12:00:00 UTC


class Site:
    def __init__(self, lat_deg=-35.321453, lon_deg=149.006198):
        self.lat, self.lon = float(lat_deg), float(lon_deg)
        self.sin_lat, self.cos_lat = math.sin(math.radians(self.lat)), math.cos(math.radians(self.lat))

    @classmethod
    def from_config(cls, cfg):
        s = cfg.get("site", {})
        return cls(s.get("latitude_deg", -35.321453), s.get("longitude_deg", 149.006198))

    def lst_deg(self, t):
        """Local sidereal time (deg), as sim_sky.lst_deg()."""
        d = (t - J2000_UNIX) / 86400.0
        h = (t % 86400.0) / 3600.0
        return (100.46061836999999 + 0.9856473662862001 * d + 15 * h + self.lon) % 360.0

    def altaz(self, ra, dec, t):
        """(alt, az) in degrees, azimuth from north through east; sim_sky.altaz()."""
        ha = math.radians((self.lst_deg(t) - ra) % 360.0)
        d = math.radians(dec)
        sin_alt = math.sin(d) * self.sin_lat + math.cos(d) * self.cos_lat * math.cos(ha)
        alt = math.asin(max(-1.0, min(1.0, sin_alt)))
        ca = math.cos(alt) * self.cos_lat
        cos_a = (math.sin(d) - sin_alt * self.sin_lat) / ca if abs(ca) > 1e-12 else 1.0
        a = math.acos(max(-1.0, min(1.0, cos_a)))
        az = a if math.sin(ha) < 0 else 2 * math.pi - a
        return math.degrees(alt), math.degrees(az) % 360.0

    def radec(self, alt, az, t):
        """(ra, dec) of altitude/azimuth (deg) at time t; sim_sky.radec()."""
        a, z = math.radians(alt), math.radians(az)
        sin_dec = math.sin(a) * self.sin_lat + math.cos(a) * self.cos_lat * math.cos(z)
        dec = math.asin(max(-1.0, min(1.0, sin_dec)))
        cd = math.cos(dec) * self.cos_lat
        cos_ha = (math.sin(a) - sin_dec * self.sin_lat) / cd if abs(cd) > 1e-12 else 1.0
        sin_ha = -math.sin(z) * math.cos(a) / max(1e-12, math.cos(dec))
        ha = math.degrees(math.atan2(sin_ha, max(-1.0, min(1.0, cos_ha))))
        return (self.lst_deg(t) - ha) % 360.0, math.degrees(dec)

    def zenith_angle_deg(self, alt, az, t):
        """Position angle of the zenith (parallactic angle, deg) at a point of the sky. With this definition the
        star image orientation (wcsinfo) minus it was constant on 9 December: Sinistra 89.29, Navis -5.86 deg."""
        ra, dec = self.radec(alt, az, t)
        h = math.radians((self.lst_deg(t) - ra) % 360.0)
        d = math.radians(dec)
        tan_lat = self.sin_lat / self.cos_lat
        return math.degrees(math.atan2(math.sin(h), tan_lat * math.cos(d) - math.sin(d) * math.cos(h)))

    def az_rate(self, ra, dec, t):
        """How fast the azimuth of (ra, dec) changes, arcsec per second."""
        a, b = self.altaz(ra, dec, t)[1], self.altaz(ra, dec, t + 20)[1]
        return wrap180(b - a) * 3600.0 / 20.0

    def minutes_above(self, ra, dec, t, limit_deg, horizon_min=24 * 60):
        """Whole minutes from t until (ra, dec) is lower than limit_deg (0 if it is already lower; horizon_min if never
        within that). One minute steps, as the plan says (6.3)."""
        if self.altaz(ra, dec, t)[0] < limit_deg:
            return 0
        for m in range(1, horizon_min + 1):
            if self.altaz(ra, dec, t + 60.0 * m)[0] < limit_deg:
                return m - 1
        return horizon_min

    def sun_altaz(self, t):
        """Approximate sun position (about 1 deg), only to say "Daylight" and brighten the sky."""
        n = (t - J2000_UNIX) / 86400.0
        L = math.radians((280.460 + 0.9856474 * n) % 360.0)
        g = math.radians((357.528 + 0.9856003 * n) % 360.0)
        lam = L + math.radians(1.915) * math.sin(g) + math.radians(0.020) * math.sin(2 * g)
        eps = math.radians(23.439 - 0.0000004 * n)
        ra = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) % 360.0
        dec = math.degrees(math.asin(math.sin(eps) * math.sin(lam)))
        return self.altaz(ra, dec, t)


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


def direction(az_deg, alt_deg):
    """Unit vector (east, north, up) of azimuth/altitude: (sin A cos h, cos A cos h, sin h)."""
    a, h = math.radians(az_deg), math.radians(alt_deg)
    return (math.sin(a) * math.cos(h), math.cos(a) * math.cos(h), math.sin(h))


def separation_deg(alt1, az1, alt2, az2):
    a, b = direction(az1, alt1), direction(az2, alt2)
    c = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]))
    return math.degrees(math.acos(c))
