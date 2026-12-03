// The only way the screens reach the core: the JSON API of part 12 section 5. The screens compute nothing
// (12.G1): every number comes from here with its `ref`, and the screens only format it.

export type Unit = "vnd" | "count" | "ratio" | "hours";
export interface Num { value: number; unit: Unit; ref: string }

export interface ApiError { code: string; message_key: string }

export class Refused extends Error {
  constructor(public status: number, public body: ApiError) {
    super(body.message_key);
  }
}

export interface Session { roles: string[]; role: string }

export type Label =
  | "new" | "ai_interrupted" | "data_changed" | "legit_explanation" | "never_seen" | "random_sample_sealed"
  | "needs_tiebreak";

export interface DashboardRow {
  case_id: string;
  verdict: string | null;
  typology: string | null;
  name: string | null;                       // the pack's short name for the kind (2.1)
  labels: Label[];
  data_changed: Num | null;
  signatures: { have: Num; need: Num };
  remaining: Num | null;
  overdue: boolean;
}

export interface Dashboard { pending: Num; as_of: string; rows: DashboardRow[] }

export interface WorldDescription {
  seed: number;
  scenario: string;
  data: string;
  weeks: number;
  background_weeks: number;
  start: number;
  now: number;
  generator_version: number | string;
}

export interface Evi {
  state: "idle" | "thinking" | "focus" | "tracing" | "filing" | "model_error";
  cluster: string | null;
}

/** 2.1: houses and clusters under opaque names; a tone only for the people on the case (12.G5, 12.H4). */
export interface City {
  houses: { house: string; kind: string | null; cluster: string | null }[];
  clusters: { cluster: string; tone: "suspicious" | "unclassified" | "legit" | null }[];
  evi: Evi;
}

export interface ModelLabel {
  name: string;
  fake?: boolean;
  provider?: string;
  recorded_on?: string;
  scenario?: string;
  seed?: number;
  live?: boolean;
  keeps_data?: boolean;
}

export interface ModelChoice extends Partial<ModelLabel> { id: string; kind: "fake" | "recorded" | "live" }

export interface WorldView {
  world: WorldDescription;
  model: string | null;
  clock: { running: boolean; speed: number };
  choices?: { scenarios: string[]; data: string[]; incidents: string[] };
  model_label?: ModelLabel | null;
  models?: ModelChoice[];
  live_runs_left?: number | null;
}

/** Part 9 section 1.2: a value and where it comes from (9.H2); a section with nothing says why. */
export interface Cell<T = string | number> { v: T; ref: string | string[] }
export interface Empty { empty: "no_data" | "not_applicable" | "budget_out" | "blind" | string }
export type Or<T> = T | Empty;
/** 9.H7: what an account holder wrote, in its own labelled frame, as plain text. */
export interface HolderText { frame: "account_holder"; label: string; format: "plain"; text: string; ref: string }
/** 9.H4: one sentence of the agent's prose, or a sentence fenced off for a forbidden term. */
export type Sentence = { text: string; ref: string } | { fenced: string; ref: string };

export interface Front {
  summary: { template: string; slots: Record<string, Cell | string> };
  cluster: Cell;
  decisive: Or<Cell[]>;
  contradictions: Or<Cell[]>;
  amount: { label: string; value: Cell<number> };
  inflow_7d: Cell<number>;
  suspicious_transfers: { rows: Or<{ transfer: Cell; amount: Cell<number> }[]>; count: Cell<number>;
    total: Cell<number> };
  confidence?: Or<Cell>;
  verdicts?: { c1: Cell<string>; agent: Cell<string>; overrides?: Cell<number> };
}

export interface Field { field: string; value: Cell | HolderText }
export interface Customer {
  accounts: Or<{ account: Cell<string>; account_fields?: Field[]; holder_fields?: Field[] }[]>;
  history: Or<Cell[]>;
}

export interface IndicatorRow { typology: Cell<string>; indicator: Cell<string>; state: string; evidence: Cell[] }
export interface Hypotheses {
  tried: Or<{ hypothesis: Cell; kind: string; template: string; statement?: Sentence[] }[]>;
  indicators: Or<IndicatorRow[]>;
  legit_tried: boolean;
  unclassified_tried: boolean;
  overrides: Or<unknown[]>;
  overrides_without_effect?: Or<unknown[]>;
}

export interface ClusterSection {
  cluster?: Cell<string>;
  members: Or<{ member: Cell<string>; c: Cell; tier: string }[]>;
  sensitivity: Or<unknown>;
}

export interface Flows {
  periods: Or<{ period: number; in: Or<Cell<number>>; out: Or<Cell<number>> }[]>;
  counterparties: Or<{ unit: string; amount: Cell<number> }[]>;
}

export interface PackSection {
  packs: Or<{ typology: string; sections: Or<{ name: string; rows: Or<Record<string, Cell | string>[]> }[]> }[]>;
}

export interface ForAgainst {
  supports: Or<Cell<string>[]>;
  contradicts: Or<Cell<string>[]>;
  missing: Or<Cell<string>[]>;
  objections: Or<{ objection: Cell<string>; kind: string }[]>;
  unresolved: Or<Cell<string>[]>;
}

export interface Draft {
  action: Cell<string>;
  kind: string;
  target: string;
  approvals_required: Cell<number>;
  justification: Cell[];
}

export interface Log { steps: Or<{ step: Cell<string>; tool: string; phase: string; status: string }[]> }

export type Section = { n: number } & (
  | ({ key: "front" } & Front) | ({ key: "customer" } & Customer) | ({ key: "hypotheses" } & Hypotheses)
  | ({ key: "cluster" } & ClusterSection) | ({ key: "flows" } & Flows) | ({ key: "pack" } & PackSection)
  | ({ key: "for_against" } & ForAgainst) | ({ key: "actions" } & { drafts: Or<Draft[]> }) | ({ key: "log" } & Log));

export interface Dossier {
  case_id: string;
  dossier_id: string;
  version: number;
  dossier_offset: number;
  template_version: number;
  blind: boolean;
  sections: Section[];
  produced_by?: string;
}

/** Names from the packs the case used (#107); a sealed case gets only the indicators (12.H4). */
export interface Names {
  indicators: Record<string, Record<string, string>>;
  typologies?: Record<string, string>;
  look_alikes?: Record<string, Record<string, string>>;
}

export interface DossierView {
  dossier: Dossier;
  latest_version: number;
  case_head: number;
  conclusions: string[];
  independent: boolean;
  signed: boolean;
  model: ModelLabel | null;
  questions: unknown[];
  reveal_requests: unknown[];
  names: Names;
  texts: Record<string, string>;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({ code: "bad_answer", message_key: "bad_answer" }));
  if (!r.ok) throw new Refused(r.status, data as ApiError);
  return data as T;
}

let opened = 0;
let opening: Promise<Session> | null = null;

/** A call in the viewer's session (12.O1). A viewer keeps one session across reloads; when the server has none
 * (never made, or dropped as idle, 12.O2) it is opened once for every call that found it missing. */
async function inSession<T>(method: string, path: string, body?: unknown): Promise<T> {
  const seen = opened;
  try {
    return await call<T>(method, path, body);
  } catch (e) {
    if (!(e instanceof Refused && e.body.code === "no_session")) throw e;
    if (seen === opened) {
      opened += 1;
      opening = call<Session>("POST", "/api/sessions");
    }
    await opening;
    return call<T>(method, path, body);
  }
}

export const api = {
  dashboard: () => inSession<Dashboard>("GET", "/api/dashboard"),
  world: () => inSession<WorldView>("GET", "/api/world"),
  city: () => inSession<City>("GET", "/api/city"),
  /** 12.G2: every open asks the core, which records the access first; nothing is kept to show on an error. */
  dossier: (caseId: string, version?: number) => inSession<DossierView>("GET",
    `/api/cases/${encodeURIComponent(caseId)}/dossier${version === undefined ? "" : `?version=${version}`}`),
  rebuild: (b: { scenario: string; model: string; data: string; seed: number }) =>
    inSession<WorldView>("POST", "/api/world/rebuild", b),
  clock: (b: { running: boolean; speed: number }) => inSession<WorldView>("POST", "/api/world/clock", b),
  incident: (b: { case: string; target?: string }) => inSession<WorldView>("POST", "/api/world/incidents", b),
};

/** 5.2: the server's Server-Sent Events; each one says only that something changed, the screens then ask. */
export function listen(on: (kind: "dashboard" | "evi" | "dossier") => void): () => void {
  const src = new EventSource("/api/events");
  for (const kind of ["dashboard", "evi", "dossier"] as const) src.addEventListener(kind, () => on(kind));
  return () => src.close();
}
