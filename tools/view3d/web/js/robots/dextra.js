// Dextra (deputy): orange, the mirror image of Sinistra. Returns body, tube, leds.
import { base, tube, leds } from './shapes.js';

export function make(color = 0xff8a1f) {
  return { body: base(color), tube: tube(color), leds: leds() };
}
