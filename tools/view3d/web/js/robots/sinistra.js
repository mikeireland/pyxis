// Sinistra (deputy): blue. Its +x looks at Navis, the LEDs are on that face. Returns body, tube, leds.
import { base, tube, leds } from './shapes.js';

export function make(color = 0x3d8bff) {
  return { body: base(color), tube: tube(color), leds: leds() };
}
