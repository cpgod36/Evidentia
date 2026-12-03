// Formatting only (12.G1): thousands dots, "triệu" and "tỷ", dates and hours. Nothing here decides a sign, a
// conclusion, a score, a deadline or an amount; each of those comes from the API as a Num.

import type { Num } from "./api";

export const HOUR_US = 3_600_000_000;
export const DAY_US = 24 * HOUR_US;
export const WEEK_US = 7 * DAY_US;

const DAYS = ["Chủ nhật", "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy"];

export function count(n: Num | number): string {
  const v = typeof n === "number" ? n : n.value;
  return v.toLocaleString("vi-VN");
}

/** Money is whole đồng (section 5.1); the screens show it in "triệu" or "tỷ". */
export function money(n: Num | number): string {
  const v = typeof n === "number" ? n : n.value;
  if (Math.abs(v) >= 1_000_000_000) {
    return `${(v / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} tỷ`;
  }
  if (Math.abs(v) >= 1_000_000) return `${(v / 1_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 0 })} tr`;
  return `${v.toLocaleString("vi-VN")} đ`;
}

/** 2.1: the review deadline as the core counted it, in whole hours on the ledger's clock. */
export function remaining(hours: Num | null, overdue: boolean): string {
  if (overdue) return "Quá hạn";
  if (hours === null) return "";
  const d = Math.floor(hours.value / 24), h = hours.value % 24;
  if (d === 0) return `Còn ${h} giờ`;
  return h === 0 ? `Còn ${d} ngày` : `Còn ${d} ngày ${h} giờ`;
}

/** A ledger time (canon.fmt_time, UTC) as the screens show it: "08:00" and "Thứ Ba, 14/01". */
export function clockText(iso: string): { hour: string; day: string } {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return { hour: "", day: "" };
  const hh = String(d.getUTCHours()).padStart(2, "0"), mm = String(d.getUTCMinutes()).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0"), mo = String(d.getUTCMonth() + 1).padStart(2, "0");
  return { hour: `${hh}:${mm}`, day: `${DAYS[d.getUTCDay()]}, ${dd}/${mo}` };
}

/** Where the world's clock stands, for the timeline: simulated microseconds since the Unix epoch. */
export function worldTime(now: number, start: number) {
  const d = new Date(now / 1000);
  const week = Math.floor((now - start) / WEEK_US) + 1;
  const hour = String(d.getUTCHours()).padStart(2, "0") + ":00";
  return { week, day: DAYS[d.getUTCDay()], hour };
}

/** A ledger time as one short line: "08:00 Thứ Ba, 14/01". */
export function atText(iso: string): string {
  const t = clockText(iso);
  return t.hour ? `${t.hour} ${t.day}` : "";
}
