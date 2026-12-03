// `npm test` (node --test): the city's classes follow /api/city and nothing else (2.1, 12.G5, 12.H4).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { City } from "./api.ts";
import { cityClasses, slots } from "./cityClasses.ts";

type Tone = City["clusters"][number]["tone"];
const city = (clusters: [string, Tone][], evi: City["evi"] = { state: "idle", cluster: null }): City =>
  ({ houses: [], clusters: clusters.map(([cluster, tone]) => ({ cluster, tone })), evi });

test("2.1 each live cluster gets a drawn one in the order of its name, the same every time", () => {
  const a = slots(city([["c:b", "suspicious"], ["c:a", "suspicious"], ["c:c", "legit"]]));
  assert.deepEqual([...a], [["c:a", 1], ["c:b", 2], ["c:c", 3]]);
  const b = slots(city([["c:c", "legit"], ["c:a", "suspicious"], ["c:b", "suspicious"]]));
  assert.deepEqual([...b], [...a]);
});

test("12.G5 a cluster not yet a pattern is drawn violet, one at most", () => {
  const s = slots(city([["c:a", "unclassified"], ["c:b", "suspicious"], ["c:c", "unclassified"]]));
  assert.equal(s.get("c:a"), 6);
  assert.equal(s.get("c:b"), 1);
  assert.equal(s.has("c:c"), false);
});

test("2.1 clusters beyond the drawing are not drawn", () => {
  const many = Array.from({ length: 8 }, (_, i): [string, Tone] => [`c:${i}`, "suspicious"]);
  assert.deepEqual([...slots(city(many)).values()], [1, 2, 3, 4, 5]);
});

test("12.G5 12.H4 the tone decides the classes; a case whose kind is hidden is grey, not amber", () => {
  const cls = cityClasses(city([["c:a", "suspicious"], ["c:b", "legit"], ["c:c", null], ["c:d", "unclassified"]]));
  assert.deepEqual(cls, ["lon-1-3", "xong-1", "lon-2-3", "xong-2", "hp-2", "lon-3-3", "an-3", "lon-6-3", "xong-6"]);
});

test("2.1 Evi's state and where she is come from the API", () => {
  const at = (state: City["evi"]["state"], cluster: string | null) =>
    cityClasses(city([["c:a", "suspicious"]], { state, cluster }))
      .filter((c) => !c.startsWith("lon") && !c.startsWith("xong"));
  assert.deepEqual(at("idle", null), []);
  assert.deepEqual(at("thinking", null), ["evi-nghi"]);
  assert.deepEqual(at("tracing", "c:a"), ["evi-lan", "cum-1"]);
  assert.deepEqual(at("focus", "c:a"), ["evi-hoi", "cum-1"]);
  assert.deepEqual(at("filing", "c:a"), ["evi-hoso", "cum-1"]);
  assert.deepEqual(at("model_error", "c:a"), ["k10"]);
  assert.deepEqual(at("tracing", "c:elsewhere"), ["evi-lan"]);
});

test("no city, no classes", () => {
  assert.deepEqual(cityClasses(null), []);
});
