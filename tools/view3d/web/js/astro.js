// The plate solver's sky formulas (sky.py), for drawing only: the stars move every second in the page.
// Judgements (which star is reachable, the checks) come from the state program.
import { T } from './i18n.js';

export const site = { lat: -35.321453, lon: 149.006198 };
const D2R = Math.PI / 180, R2D = 180 / Math.PI;

export function wrap180(x) { return ((x + 180) % 360 + 360) % 360 - 180; }

export function lst(t) {
  const d = (t - 946728000.0) / 86400.0, h = (((t % 86400) + 86400) % 86400) / 3600.0;
  return ((100.46061836999999 + 0.9856473662862001 * d + 15 * h + site.lon) % 360 + 360) % 360;
}

export function altaz(ra, dec, t) {
  const sl = Math.sin(site.lat * D2R), cl = Math.cos(site.lat * D2R);
  const ha = ((lst(t) - ra) % 360 + 360) % 360 * D2R, d = dec * D2R;
  const sa = Math.sin(d) * sl + Math.cos(d) * cl * Math.cos(ha);
  const alt = Math.asin(Math.max(-1, Math.min(1, sa)));
  const ca = Math.cos(alt) * cl;
  const cosA = Math.abs(ca) > 1e-12 ? (Math.sin(d) - sa * sl) / ca : 1;
  const a = Math.acos(Math.max(-1, Math.min(1, cosA)));
  const az = Math.sin(ha) < 0 ? a : 2 * Math.PI - a;
  return [alt * R2D, ((az * R2D) % 360 + 360) % 360];
}

export function minutesLeft(ra, dec, t, limit) {
  // geometry.minutes_left(): from the hour angle where the star sinks below the limit
  const sl = Math.sin(site.lat * D2R), cl = Math.cos(site.lat * D2R);
  if (altaz(ra, dec, t)[0] < limit) return 0;
  const d = dec * D2R;
  const c = (Math.sin(limit * D2R) - sl * Math.sin(d)) / (cl * Math.cos(d));
  if (c <= -1) return null;
  const hl = Math.acos(Math.max(-1, Math.min(1, c))) * R2D;
  const hn = wrap180(lst(t) - ra);
  return Math.max(0, (hl - hn) / (15 + 0.9856473662862001 / 24) * 60);
}

export function squareSpiral(rings) {
  // search_core.square_spiral()
  const pts = [[0, 0]]; let x = 0, y = 0, dx = 1, dy = 0, run = 1;
  const total = (2 * rings + 1) ** 2;
  while (pts.length < total) {
    for (let k = 0; k < 2; k++) {
      for (let i = 0; i < run; i++) { x += dx; y += dy; pts.push([x, y]); if (pts.length === total) return pts; }
      [dx, dy] = [-dy, dx];
    }
    run++;
  }
  return pts;
}

// world (east, north, up) -> three.js (x, y, z) = (east, up, -north)
export function w3(e, n, u = 0) { return [e, u, -n]; }

// unit vector of azimuth / altitude in three.js axes
export function dir3(az, alt) {
  const a = az * D2R, h = alt * D2R;
  return [Math.sin(a) * Math.cos(h), Math.sin(h), -Math.cos(a) * Math.cos(h)];
}

export function idealPlaces(starAz, dM, names, behind = 0.055) {
  const out = {};
  for (const n of names) {
    const b = n === 'Sinistra' ? starAz - 90 : starAz + 90, h = n === 'Sinistra' ? starAz + 90 : starAz - 90;
    const r = dM + behind;
    out[n] = { east_m: r * Math.sin(b * D2R), north_m: r * Math.cos(b * D2R), heading_deg: ((h % 360) + 360) % 360 };
  }
  return out;
}

export function fmtTime(t) {
  const d = new Date(t * 1000);
  return d.toLocaleTimeString('en-AU', { hour12: false });
}

export function fmtMin(m) {
  if (m === null || m === undefined) return T('all night', '整晚');
  if (m >= 120) return Math.floor(m / 60) + T(' h ', ' 小时 ') + Math.round(m % 60) + T(' min', ' 分钟');
  return Math.round(m) + T(' min', ' 分钟');
}
