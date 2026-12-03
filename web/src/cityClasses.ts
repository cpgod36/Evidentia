// Which drawn cluster stands for which live one, and the classes the drawing's style reads (2.1, 12.G5, 12.H4).
// Kept apart from the drawing so it runs under `node --test` with no bundler.

import type { City, Evi } from "./api.ts";

/** The drawn clusters: five for a pattern, and the sixth drawn violet for "not yet a pattern". */
const SLOTS = 5;
const VIOLET = 6;

/** Each live cluster gets a drawn one, in the order of its opaque name, so the same city draws the same way. A
 * cluster the core has not named a pattern for goes to the violet one; clusters beyond the drawing are not drawn. */
export function slots(city: City | null): Map<string, number> {
  const out = new Map<string, number>();
  if (!city) return out;
  let next = 1;
  for (const c of [...city.clusters].sort((a, b) => a.cluster.localeCompare(b.cluster))) {
    if (c.tone === "unclassified") {
      if (![...out.values()].includes(VIOLET)) out.set(c.cluster, VIOLET);
    } else if (next <= SLOTS) {
      out.set(c.cluster, next++);
    }
  }
  return out;
}

const PHASE: Record<Evi["state"], string | null> = {
  idle: null, thinking: "evi-nghi", focus: "evi-hoi", tracing: "evi-lan", filing: "evi-hoso", model_error: null,
};

/** The root classes the drawing's style reads. */
export function cityClasses(city: City | null): string[] {
  if (!city) return [];
  const at = slots(city);
  const out: string[] = [];
  for (const c of city.clusters) {
    const k = at.get(c.cluster);
    if (k === undefined) continue;
    out.push(`lon-${k}-3`);                                   // the cluster is there in full
    if (c.tone === null) out.push(`an-${k}`);                 // a case, but not what it is (12.H4)
    else out.push(`xong-${k}`);
    if (c.tone === "legit") out.push(`hp-${k}`);
  }
  const phase = PHASE[city.evi.state];
  if (phase) out.push(phase);
  if (city.evi.state === "model_error") out.push("k10");
  const k = city.evi.cluster ? at.get(city.evi.cluster) : undefined;
  if (phase && k !== undefined) out.push(`cum-${k}`);
  return out;
}
