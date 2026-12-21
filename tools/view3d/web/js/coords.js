// RA and Dec typed into the star name box (2026-12-21), for a star that is in neither the local list nor SIMBAD, or
// when this PC has no internet. Gives {ra, dec, name} in degrees (J2000, as the local list and SIMBAD), or null.
//
//   101.2872 -16.7161          two plain numbers: both in degrees
//   06:45:08.9 -16:42:58       with colons, or three numbers each: RA in hours, Dec in degrees
//   06 45 08.9 -16 42 58       (two numbers each: hours and minutes, degrees and arcminutes)
//   6h45m08.9s -16d42m58s      h m s, d (or °) ' "
//   6.7525h -16.7161           a decimal RA in hours, marked by its h
//   RA 101.2872, Dec -16.7161  "RA", "Dec", commas and the signs − and + are allowed
//
// The card shows the coordinates both ways, so that a slip (hours taken for degrees) is seen before Track.

const num = s => (/^[+-]?(\d+(\.\d*)?|\.\d+)$/.test(s) ? parseFloat(s) : NaN);

function sexa(parts, maxFirst) {
  // [a, b?, c?] as strings -> a + b/60 + c/3600 with its sign, or NaN; b and c below 60, a whole number if b is given
  const neg = /^-/.test(parts[0]);
  const v = parts.map(p => num(p.replace(/^[+-]/, '')));
  if (v.some(x => !Number.isFinite(x) || x < 0)) return NaN;
  if (v.length > 1 && (v[0] !== Math.floor(v[0]) || v.slice(1).some(x => x >= 60))) return NaN;
  if (v.length > 2 && v[1] !== Math.floor(v[1])) return NaN;
  const a = v[0] + (v[1] || 0) / 60 + (v[2] || 0) / 3600;
  if (a > maxFirst) return NaN;
  return neg ? -a : a;
}

export function parseCoords(text) {
  let t = String(text || '').trim().replace(/[\u2212\u2012\u2013\u2014]/g, '-').replace(/\uff0c/g, ',');
  if (!t || !/\d/.test(t)) return null;
  t = t.replace(/\bdec(l(ination)?)?\b\s*[:=]?/ig, ' ').replace(/^\s*(ra|r\.a\.)\s*[:=]?/i, ' ').replace(/,/g, ' ').trim();
  if (!t || /[^0-9.+\-\s:hmsd°'"′″º]/i.test(t)) return null;          // a name, not coordinates
  let raStr, decStr, raHours;
  const marks = t.match(/^([+]?[\d.]+)\s*h\s*(?:([\d.]+)\s*m\s*(?:([\d.]+)\s*s?)?)?\s*([+-]?[\d.]+)\s*[d°º]?\s*(?:([\d.]+)\s*['′m]\s*(?:([\d.]+)\s*(?:["″s]|'')?)?)?$/i);
  if (marks) {
    raStr = [marks[1], marks[2], marks[3]].filter(x => x !== undefined);
    decStr = [marks[4], marks[5], marks[6]].filter(x => x !== undefined);
    raHours = true;
  } else if (t.includes(':')) {
    const g = t.split(/\s+/);
    if (g.length !== 2) return null;
    raStr = g[0].split(':'); decStr = g[1].split(':');
    if (raStr.length > 3 || decStr.length > 3 || raStr.includes('') || decStr.includes('')) return null;
    raHours = true;
  } else {
    const g = t.replace(/[°º]/g, ' ').trim().split(/\s+/);
    if (g.some(x => /[^0-9.+-]/.test(x))) return null;
    if (g.length === 2) { raStr = [g[0]]; decStr = [g[1]]; raHours = false; }
    else if (g.length === 4 || g.length === 6) {
      const k = g.length / 2;
      raStr = g.slice(0, k); decStr = g.slice(k); raHours = true;
    } else return null;
  }
  if (raStr.slice(1).concat(decStr.slice(1)).some(x => /^[+-]/.test(x))) return null;
  if (/^-/.test(raStr[0])) return null;
  const ra = sexa(raStr, raHours ? 24 : 360), dec = sexa(decStr, 90);
  if (!Number.isFinite(ra) || !Number.isFinite(dec)) return null;
  const raDeg = raHours ? ra * 15 : ra;
  if (raDeg >= 360 || Math.abs(dec) > 90) return null;
  return { ra: raDeg, dec, name: 'RA ' + raDeg.toFixed(4) + ' Dec ' + dec.toFixed(4) };
}

export function hms(raDeg) {
  // 06h45m08.9s
  let s = Math.round(((raDeg % 360) + 360) % 360 / 15 * 36000) / 10;
  if (s >= 86400) s -= 86400;
  const h = Math.floor(s / 3600), m = Math.floor((s - h * 3600) / 60), x = s - h * 3600 - m * 60;
  return String(h).padStart(2, '0') + 'h' + String(m).padStart(2, '0') + 'm' + x.toFixed(1).padStart(4, '0') + 's';
}

export function dms(dec) {
  // −16°42′58″
  const sg = dec < 0 ? '−' : '+';
  let s = Math.round(Math.abs(dec) * 3600);
  const d = Math.floor(s / 3600), m = Math.floor((s - d * 3600) / 60);
  s -= d * 3600 + m * 60;
  return sg + String(d).padStart(2, '0') + '°' + String(m).padStart(2, '0') + '′' + String(s).padStart(2, '0') + '″';
}
