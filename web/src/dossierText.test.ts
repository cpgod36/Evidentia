// `npm test` (node --test): reading a dossier's sections by name (12 section 2.2, 12.G1, 12.H1, 12.T22).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Names } from "./api.ts";
import { allOpened, emptyText, fillSummary, isEmpty, percent, refName, verdictName, type Step } from "./dossierText.ts";

const names: Names = {
  indicators: {
    t1: { I1: "Trả người cũ bằng tiền người mới", I2: "Tập người nạp mở" },
    t2: { I1: "Khác gói" },
  },
  typologies: { t1: "Huy động vốn đáng ngờ" },
  look_alikes: { t1: { hui: "Hụi, họ" } },
};

test("2.2 a verdict shows the pack's name, the look-alike's, or 'not yet a pattern'; never a raw id (12.T22)", () => {
  assert.equal(verdictName(names, "t1"), "Huy động vốn đáng ngờ");
  assert.equal(verdictName(names, "hui"), "Hụi, họ");
  assert.equal(verdictName(names, "unclassified"), "Chưa xếp được mẫu");
  assert.equal(verdictName(names, "goi_la"), "");
  assert.equal(verdictName({ indicators: {} }, "t1"), "");               // a sealed case sends no names (12.H4)
  assert.equal(verdictName(names, null), "");
});

test("2.2 an indicator written <typology>:<indicator> takes that pack's name and never shows the pack id", () => {
  assert.equal(refName(names, "t2:I1"), "Khác gói");
  assert.equal(refName(names, "t1:I1"), "Trả người cũ bằng tiền người mới");
  assert.equal(refName(names, "I2"), "Tập người nạp mở");
  assert.equal(refName(names, "t1:hui"), "Hụi, họ");
  assert.equal(refName(names, "goi_la:I9"), "I9");
  assert.equal(refName(names, "t1"), "");
});

test("2.2 every section is shown and an empty one says why", () => {
  assert.ok(isEmpty({ empty: "no_data" }));
  assert.ok(!isEmpty([]) && !isEmpty({ v: 1, ref: "x" }) && !isEmpty(null));
  assert.equal(emptyText({ empty: "blind" }), "Ẩn khi chấm mù");
  assert.equal(emptyText({ empty: "budget_out" }), "Hết ngân sách điều tra");
  assert.equal(emptyText({ empty: "something_new" }), "Không có dữ liệu");
});

test("12.G1 the summary is the core's sentence with its slots put in, nothing else", () => {
  const parts = fillSummary("Cụm {cluster} có {members} thành viên. {amount_label}: {amount}.",
    { cluster: { v: "c:1", ref: "r" }, members: { v: 3, ref: "r" }, amount_label: "Tiền bị đe dọa",
      amount: { v: 5_000_000, ref: "r" } },
    (slot, v) => (typeof v === "string" ? v : slot === "amount" ? "5 tr" : String(v.v)));
  assert.equal(parts.map((p) => p.text).join(""), "Cụm c:1 có 3 thành viên. Tiền bị đe dọa: 5 tr.");
  assert.deepEqual(parts.filter((p) => p.slot).map((p) => p.slot), ["cluster", "members", "amount_label", "amount"]);
  assert.equal(fillSummary("A {missing} B", {}, () => "x").map((p) => p.text).join(""), "A  B");
});

test("12.H1 signing waits for Tóm tắt, Bằng chứng and Cân nhắc to be opened", () => {
  assert.ok(!allOpened(new Set<Step>([0, 1, 3])));
  assert.ok(!allOpened(new Set<Step>([0])));
  assert.ok(allOpened(new Set<Step>([0, 1, 2])));
});

test("a share is formatted in whole percent, from a decimal or a fraction", () => {
  assert.equal(percent("0.95"), "95%");
  assert.equal(percent("19/20"), "95%");
  assert.equal(percent("x"), "x");
});
