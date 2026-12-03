// Reading the nine sections of a dossier (part 9 section 1.2) in the four steps of 12 section 2.2. Names come from
// the packs the case used (`names`), fixed sentences from the core (`texts`); nothing here decides a sign, a
// conclusion or an amount (12.G1). Kept apart from the screen so it runs under `node --test` with no bundler.

import type { Cell, Empty, Names, Section } from "./api.ts";

export const STEPS = ["Tóm tắt", "Bằng chứng", "Cân nhắc", "Quyết định"] as const;
export type Step = 0 | 1 | 2 | 3;
/** How wide the panel opens for each step, as on the approved screen. */
export const STEP_WIDTH = [518, 458, 1038, 898] as const;

/** 12.H1: signing needs the first three steps opened. */
export const mustOpen: Step[] = [0, 1, 2];
export const allOpened = (seen: ReadonlySet<Step>) => mustOpen.every((s) => seen.has(s));

const EMPTY: Record<string, string> = {
  no_data: "Không có dữ liệu",
  not_applicable: "Không áp dụng",
  budget_out: "Hết ngân sách điều tra",
  blind: "Ẩn khi chấm mù",
};

export function isEmpty(x: unknown): x is Empty {
  return typeof x === "object" && x !== null && "empty" in x;
}

/** Every section is shown; an empty one says why (12 section 2.2). */
export const emptyText = (e: Empty) => EMPTY[e.empty] ?? EMPTY.no_data;

/** IndicatorRow.state of the catalogue, and the names of 12 section 2.2. */
export const STATE: Record<string, string> = {
  met: "Có",
  failed: "Không",
  not_evaluable: "Chưa đủ dữ liệu",
  explained: "Có giải thích",
  not_met: "Không",
  insufficient: "Chưa đủ dữ liệu",
};

export const CONCLUSIONS: Record<string, string> = {
  suspicious_report: "Đáng ngờ",
  monitor: "Cần theo dõi thêm",
  not_suspicious: "Không đáng ngờ",
};

export const TIERS: Record<string, string> = { core: "Lõi", extended: "Mở rộng", reference: "Tham chiếu" };

export const HYPOTHESES: Record<string, string> = {
  typology: "Mẫu đáng ngờ",
  look_alike: "Giống mẫu hợp pháp",
  novel_legit: "Hợp pháp, kiểu mới",
  unclassified: "Chưa xếp được mẫu",
};

/** Part 3 section 2: the tools an investigation step used, by short name. A pack's own tool keeps its id. */
export const TOOLS: Record<string, string> = {
  get_case: "Đọc vụ",
  get_entity: "Đọc hồ sơ khách hàng",
  resolve_cluster: "Gom cụm",
  cluster_sensitivity: "Thử độ vững của cụm",
  customer_history: "Xem lịch sử khách hàng",
  trace_funds: "Lần theo dòng tiền",
  source_of_funds: "Tìm nguồn tiền",
  counterparty_net_position: "Tính lời lỗ của người nạp",
  find_shared_links: "Tìm liên kết chung",
  counterparty_profile: "Xem nhóm đối tác",
  growth_curve: "Xem đà tăng",
  flow_rhythm: "Xem nhịp tiền",
  baseline_drift: "So với thói quen cũ",
  business_consistency: "So với ngành nghề",
  score_typology: "Chấm theo gói",
  propose_hypothesis: "Nêu giả thuyết",
  propose_override: "Đề nghị sửa kết quả",
  draft_action: "Soạn hành động",
  request_scope_change: "Mở rộng phạm vi",
  submit_dossier: "Nộp hồ sơ",
  model_call: "Hỏi model",
  answer: "Trả lời câu hỏi",
};

export const PHASES: Record<string, string> = {
  investigating: "Điều tra",
  challenging: "Phản biện",
  revising: "Sửa lại",
  sealed_scoring: "Chấm mù",
  under_review: "Chờ duyệt",
};

export const section = (sections: Section[], key: string) => sections.find((s) => s.key === key);

/** The name of what a verdict concluded: the pack's typology or look-alike name, "not yet a pattern", or nothing
 * when the core sent no name for it (a sealed case sends none, 12.H4). Never a raw id on the screen (12.T22). */
export function verdictName(names: Names, id: string | null | undefined): string {
  if (!id) return "";
  const t = names.typologies?.[id];
  if (t) return t;
  for (const tid of Object.keys(names.look_alikes ?? {}).sort()) {
    const n = names.look_alikes?.[tid]?.[id];
    if (n) return n;
  }
  return id === "unclassified" ? HYPOTHESES.unclassified : "";
}

/** An indicator or look-alike by name. The core writes some as `<typology>:<indicator>`; the typology part is a
 * pack id and is never shown (12.T22). */
export function refName(names: Names, ref: string): string {
  const cut = ref.indexOf(":");
  const head = cut < 0 ? undefined : ref.slice(0, cut), id = cut < 0 ? ref : ref.slice(cut + 1);
  if (head !== undefined) {
    const n = names.indicators[head]?.[id] ?? names.look_alikes?.[head]?.[id];
    if (n) return n;
  }
  for (const tid of Object.keys(names.indicators).sort()) {
    const n = names.indicators[tid][id] ?? names.look_alikes?.[tid]?.[id];
    if (n) return n;
  }
  return id in names.indicators ? "" : id;                     // a bare pack id is not shown either
}

export interface Part { text: string; slot?: string }

/** The core's summary sentence with its slots put in, each slot told apart so the screen can link it to its ref. */
export function fillSummary(template: string, slots: Record<string, Cell | string>,
  show: (slot: string, value: Cell | string) => string): Part[] {
  const out: Part[] = [];
  let last = 0;
  for (const m of template.matchAll(/\{(\w+)\}/g)) {
    if (m.index > last) out.push({ text: template.slice(last, m.index) });
    const value = slots[m[1]];
    out.push(value === undefined ? { text: "" } : { text: show(m[1], value), slot: m[1] });
    last = m.index + m[0].length;
  }
  if (last < template.length) out.push({ text: template.slice(last) });
  return out;
}

/** A share the core sent as a decimal or a fraction ("0.95", "19/20"), shown in whole percent. */
export function percent(v: string | number): string {
  const s = String(v);
  const [a, b] = s.includes("/") ? s.split("/").map(Number) : [Number(s), 1];
  if (!Number.isFinite(a) || !Number.isFinite(b) || b === 0) return s;
  return `${Math.round((a / b) * 100)}%`;
}

/** Part 9 section 2: the core's actions by short name. */
export const ACTIONS: Record<string, string> = {
  suspicious_activity_report: "Báo cáo giao dịch đáng ngờ",
  trace_request: "Đề nghị lần theo tiền",
  user_warning: "Cảnh báo người dùng",
};

/** The fields of an account and of its holder (AccountOpened, PartyRegistered) by short name. */
export const FIELDS: Record<string, string> = {
  account_id: "Tài khoản",
  account_type: "Loại tài khoản",
  currency: "Tiền tệ",
  holder_party_id: "Chủ tài khoản",
  onboarding_point_id: "Điểm mở",
  opened_channel: "Kênh mở",
  display_name: "Tên hiển thị",
  party_id: "Mã khách hàng",
  party_kind: "Loại khách hàng",
  phone_token: "Số điện thoại",
};
