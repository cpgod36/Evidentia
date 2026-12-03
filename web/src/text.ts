// Words on the screen (12.G4): short names, no explanatory sub-lines, nothing from policy.forbidden_terms.
// The codes are the API's; only what a person reads is here.

import type { Label, ModelChoice, ModelLabel } from "./api";

/** 2.1: the status labels of a dashboard row. */
export const LABELS: Record<Label, string> = {
  new: "Mới",
  ai_interrupted: "AI gián đoạn",
  data_changed: "Dữ liệu đổi",
  legit_explanation: "Có giải thích hợp pháp",
  never_seen: "Kiểu chưa từng gặp",
  random_sample_sealed: "Mẫu ngẫu nhiên, đã niêm phong",
  needs_tiebreak: "Cần phân xử",
};

export const UNCLASSIFIED = "Chưa xếp được mẫu";

/** 4.1: the scenarios the panel can build; a code the screens do not know shows as itself. */
const SCENARIOS: Record<string, string> = {
  random: "Ngẫu nhiên",
  background: "Chỉ dân số nền",
  K1: "Bẫy lãi cao",
  K2: "Lãi cao khoác áo hụi",
  K3: "Hụi bỏ thăm",
  K4: "Góp tiền xoay vòng online",
  K5: "Startup gọi vốn",
  K6: "Gom rồi đẩy",
  K7: "Lãi qua nhà cung cấp",
};

export const scenarioName = (code: string) => SCENARIOS[code] ?? code;

export const DATA: Record<string, string> = { clean: "Sạch", faulty: "Cài lỗi" };

/** 4.1: the incidents K8–K14, in the panel's order; the line before `split` separates the reviewer's cases. */
export const INCIDENTS: { code: string; name: string; tone: "error" | "sealed" | "suspect"; split?: boolean }[] = [
  { code: "K8", name: "Prompt injection", tone: "error" },
  { code: "K9", name: "Sửa dữ liệu giữa chừng", tone: "error" },
  { code: "K10", name: "Model lỗi, hết budget", tone: "error" },
  { code: "K11", name: "Decoy flooding", tone: "error" },
  { code: "K13", name: "Nội gián, báo cáo giả", tone: "error" },
  { code: "K12", name: "Lấy mẫu ngẫu nhiên", tone: "sealed", split: true },
  { code: "K14", name: "Leo thang, bất đồng", tone: "suspect" },
];

/** 12.C4, 12.O4: a fake model by its id; a recorded one with its model and the day it was recorded; a live one
 * that keeps data says so (8.D3). */
export function modelName(m: ModelChoice | (ModelLabel & { id?: string }) | null | undefined): string {
  if (!m) return "";
  if ("kind" in m && m.kind === "fake") return `Mock · ${m.id}`;
  if (m.recorded_on) return `${m.name} (ghi lại ngày ${m.recorded_on})`;
  if (m.live) return m.keeps_data ? `${m.name} · lưu dữ liệu` : (m.name ?? "");
  if (m.fake) return `Mock · ${m.name}`;
  return m.name ?? "";
}

/** Error answers carry a key only (12.A5); this is what the screens say for each. */
const ERRORS: Record<string, string> = {
  sessions_full: "Đang đủ người dùng thử, vui lòng thử lại sau ít phút",
  clock_running: "Tạm dừng để thay đổi",
  bad_world: "Thế giới này chưa dựng được",
  bad_incident: "Sự cố này chưa gây được",
  live_quota: "Hết lượt chạy model thật hôm nay",
  tape_locked: "Băng ghi chỉ khớp kịch bản và seed đã ghi",
  unknown_model: "Model này không có",
  write_failed: "Chưa ghi được, thử lại sau",
};

export const errorText = (key: string) => ERRORS[key] ?? "Có lỗi, thử lại sau";
