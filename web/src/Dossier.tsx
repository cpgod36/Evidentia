// Section 2.2: a dossier opens as a four-step panel beside the city. The steps are a way of reading the nine
// sections of part 9; every section is there, and an empty one says why. Opening asks the core every time, and
// the core records the access before it answers (12.G2); on an error nothing old is shown.

import "./dossier.css";
import { useEffect, useState, type ReactNode } from "react";
import {
  api, Refused, type Cell, type ClusterSection, type Customer, type DashboardRow, type DossierView, type Field,
  type Flows, type ForAgainst, type Front, type Hypotheses, type Log, type Names, type Or, type PackSection,
  type Section, type Draft,
} from "./api";
import {
  ACTIONS, allOpened, CONCLUSIONS, emptyText, FIELDS, fillSummary, HYPOTHESES, isEmpty, PHASES, percent, refName,
  section, STATE, STEP_WIDTH, STEPS, TIERS, TOOLS, verdictName, type Step,
} from "./dossierText";
import { atText, count, money, remaining } from "./format";
import { errorText, LABELS, modelName } from "./text";

const take = <K extends Section["key"]>(sections: Section[], key: K) =>
  section(sections, key) as Extract<Section, { key: K }> | undefined;

/** A list section: its rows, or why it has none. */
function List<T>({ of, children }: { of: Or<T[]> | undefined; children: (rows: T[]) => ReactNode }) {
  if (of === undefined) return null;
  if (isEmpty(of)) return <p className="hs-rong">{emptyText(of)}</p>;
  return <>{children(of)}</>;
}

const num = (c: Cell) => Number(c.v);

function Header({ view, row, onClose }: { view: DossierView | null; row?: DashboardRow; onClose: () => void }) {
  const front = view ? take(view.dossier.sections, "front") : undefined;
  const kind = view && front?.verdicts ? verdictName(view.names, String(front.verdicts.agent.v)) : row?.name ?? "";
  const due = row ? remaining(row.remaining, row.overdue) : "";
  const labels = row?.labels ?? [];
  return (
    <header className="hs-dau">
      <button type="button" className="hs-kinh" onClick={onClose}
        style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M15 5l-7 7 7 7" /></svg>
        Dashboard
      </button>
      <h1><span className="hs-mono" style={{ fontWeight: 500 }}>{view?.dossier.case_id ?? row?.case_id}</span>
        {kind && <span>{kind}</span>}</h1>
      {front && <span className="hs-phu">{front.amount.label} {money(num(front.amount.value))}</span>}
      {due && <span className="hs-phu">{due}</span>}
      {labels.includes("ai_interrupted") && <span className="hs-loi">{LABELS.ai_interrupted}</span>}
      {labels.includes("data_changed") && row?.data_changed && (
        <span className="hs-dam">Dữ liệu đổi sau khi dựng, đây là lần {count(row.data_changed)}</span>
      )}
      {labels.includes("needs_tiebreak") && <span className="hs-dam">{LABELS.needs_tiebreak}</span>}
      {view?.independent && <span className="hs-dam">Kết luận lần đầu được ẩn tới khi bạn ký</span>}
      {view?.model && <span className="hs-phu">{modelName(view.model)}</span>}
      <span style={{ flex: 1 }} />
    </header>
  );
}

function Steps({ step, seen, go }: { step: Step; seen: ReadonlySet<Step>; go: (s: Step) => void }) {
  return (
    <nav aria-label="Các bước" style={{ position: "absolute", right: 36, top: 30, display: "flex", gap: 26 }}>
      {STEPS.map((t, i) => {
        const s = i as Step;
        return (
          <button key={t} type="button" aria-current={s === step ? "step" : undefined} onClick={() => go(s)}
            className={["hs-buoc", s === step ? "on" : "", seen.has(s) ? "qua" : ""].join(" ")}>{t}</button>
        );
      })}
    </nav>
  );
}

// ---------- Tóm tắt: sections 1 and 2 ----------

function Summary({ view, front, customer, next }:
  { view: DossierView; front?: Front; customer?: Customer; next: () => void }) {
  const names = view.names;
  const show = (slot: string, v: Cell | string): string => {
    if (typeof v === "string") return v;
    if (slot === "amount") return money(num(v));
    if (slot === "as_of") return atText(String(v.v));
    if (slot === "members") return count(num(v));
    return String(v.v);
  };
  const parts = front ? fillSummary(view.texts.summary ?? "", front.summary.slots, show) : [];
  const agent = front?.verdicts ? verdictName(names, String(front.verdicts.agent.v)) : "";
  const c1 = front?.verdicts ? verdictName(names, String(front.verdicts.c1.v)) : "";
  const asOf = front?.summary.slots.as_of;
  return (
    <>
      <h2>Tóm tắt</h2>
      {front && (
        <div className="hs-ba">
          <Big value={money(num(front.amount.value))} label={front.amount.label} />
          <Big value={money(num(front.inflow_7d))} label="Tiền vào 7 ngày" />
          <Big value={count(num(front.suspicious_transfers.count))} label="Giao dịch đáng ngờ" />
        </div>
      )}
      <p>{parts.map((p, i) => (p.slot ? <span key={i} className="hs-ket">{p.text}</span> : p.text))}</p>
      <div className="hs-nhom">
        <h3>Ba dấu hiệu mạnh nhất</h3>
        <List of={front?.decisive}>
          {(rows) => <ol>{rows.map((c) => <li key={String(c.ref)}>{refName(names, String(c.ref))}</li>)}</ol>}
        </List>
      </div>
      <div className="hs-nhom">
        <h3>Điều ngược lại</h3>
        <List of={front?.contradictions}>
          {(rows) => <ol>{rows.map((c) => <li key={String(c.v)}>{refName(names, String(c.v))}</li>)}</ol>}
        </List>
      </div>
      <table><tbody>
        {agent && <tr><th scope="row">Evi nhận định</th><td>{agent}</td></tr>}
        {c1 && c1 !== agent && <tr><th scope="row">Bộ quy tắc nhận định</th><td>{c1}</td></tr>}
        {front && (
          <tr><th scope="row">Đối tượng</th><td><span className="hs-mono">{String(front.cluster.v)}</span></td></tr>
        )}
        {asOf && typeof asOf !== "string" && (
          <tr><th scope="row">Số liệu tính đến</th><td>{atText(String(asOf.v))}</td></tr>
        )}
        <tr><th scope="row">Phiên bản</th><td>Bản {view.dossier.version}</td></tr>
      </tbody></table>
      <Customers customer={customer} />
      <span style={{ flex: 1 }} />
      <button type="button" className="hs-kinh" onClick={next} style={{ flex: "none", height: 48 }}>
        Xem bằng chứng
      </button>
    </>
  );
}

function Big({ value, label }: { value: string; label: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      <span className="hs-so">{value}</span><span className="hs-nho">{label}</span>
    </div>
  );
}

function FieldRow({ f }: { f: Field }) {
  const v = f.value;
  return (
    <tr>
      <th scope="row">{FIELDS[f.field] ?? f.field}</th>
      <td>{"frame" in v
        ? <span className="hs-khung-ngoai"><span>{v.label}</span><span>{v.text}</span></span>
        : <span className="hs-mono">{String(v.v)}</span>}</td>
    </tr>
  );
}

function Customers({ customer }: { customer?: Customer }) {
  return (
    <div className="hs-nhom">
      <h3>Khách hàng</h3>
      <List of={customer?.accounts}>
        {(rows) => rows.map((a) => (
          <table key={a.account.v}><tbody>
            {[...(a.account_fields ?? []), ...(a.holder_fields ?? [])].map((f, i) => <FieldRow key={i} f={f} />)}
          </tbody></table>
        ))}
      </List>
      <h3>Lịch sử</h3>
      <List of={customer?.history}>{(rows) => <p>{count(rows.length)} lần xem lịch sử</p>}</List>
    </div>
  );
}

// ---------- Bằng chứng: sections 3, 4, 5, 6 and 9 ----------

function Evidence({ names, hyp, cluster, flows, pack, log, next }: {
  names: Names; hyp?: Hypotheses; cluster?: ClusterSection; flows?: Flows; pack?: PackSection; log?: Log;
  next: () => void;
}) {
  return (
    <>
      <h2>Dấu hiệu</h2>
      <List of={hyp?.indicators}>
        {(rows) => (
          <div>{rows.map((r) => (
            <div key={`${r.typology.v}:${r.indicator.v}`} className="hs-dong">
              <span>{names.indicators[r.typology.v]?.[r.indicator.v] ?? r.indicator.v}</span>
              <span className={r.state === "met" ? "hs-ket" : "hs-chua"} style={{ whiteSpace: "nowrap", fontSize: 14 }}>
                {STATE[r.state] ?? r.state}
              </span>
            </div>
          ))}</div>
        )}
      </List>
      <div className="hs-nhom">
        <h3>Cụm</h3>
        <List of={cluster?.members}>
          {(rows) => <table><tbody>{rows.map((m) => (
            <tr key={m.member.v}>
              <td className="hs-mono">{m.member.v}</td><td>{TIERS[m.tier] ?? m.tier}</td>
              <td className="hs-mono" style={{ textAlign: "right" }}>{percent(m.c.v)}</td>
            </tr>
          ))}</tbody></table>}
        </List>
      </div>
      <div className="hs-nhom">
        <h3>Dòng tiền theo kỳ</h3>
        <List of={flows?.periods}>
          {(rows) => <table><tbody>
            <tr><th>Kỳ</th><th style={{ textAlign: "right" }}>Vào</th><th style={{ textAlign: "right" }}>Ra</th></tr>
            {rows.map((p, i) => (
              <tr key={p.period}>
                <td>{i + 1}</td>
                <td className="hs-mono" style={{ textAlign: "right" }}>{isEmpty(p.in) ? "0" : money(num(p.in))}</td>
                <td className="hs-mono" style={{ textAlign: "right" }}>{isEmpty(p.out) ? "0" : money(num(p.out))}</td>
              </tr>
            ))}
          </tbody></table>}
        </List>
        <h3>Đối tác lớn</h3>
        <List of={flows?.counterparties}>
          {(rows) => <table><tbody>{rows.map((c) => (
            <tr key={c.unit}><td className="hs-mono">{c.unit}</td>
              <td className="hs-mono" style={{ textAlign: "right" }}>{money(num(c.amount))}</td></tr>
          ))}</tbody></table>}
        </List>
      </div>
      <PackParts pack={pack} />
      <div className="hs-nhom">
        <h2>Các bước Evi đã làm</h2>
        <List of={log?.steps}>
          {(rows) => <ol>{rows.map((s) => (
            <li key={s.step.v}>
              {TOOLS[s.tool] ?? s.tool}
              <span className="hs-nho"> · {PHASES[s.phase] ?? s.phase}</span>
              {s.status !== "ok" && <span className="hs-loi"> · Lỗi</span>}
            </li>
          ))}</ol>}
        </List>
      </div>
      <span style={{ flex: 1 }} />
      <button type="button" className="hs-kinh" onClick={next} style={{ flex: "none", height: 48 }}>Cân nhắc</button>
    </>
  );
}

function PackParts({ pack }: { pack?: PackSection }) {
  return (
    <div className="hs-nhom">
      <h3>Phần riêng của gói</h3>
      <List of={pack?.packs}>
        {(packs) => packs.map((p, i) => (
          <List key={i} of={p.sections}>
            {(parts) => parts.map((s) => (
              <div key={s.name} className="hs-nhom">
                <h3>{s.name}</h3>
                <List of={s.rows}>
                  {(rows) => <table><tbody>{rows.map((r, j) => (
                    <tr key={j}>{Object.entries(r).map(([k, v]) => (
                      <td key={k} className="hs-mono">{typeof v === "string" ? v : String(v.v)}</td>
                    ))}</tr>
                  ))}</tbody></table>}
                </List>
              </div>
            ))}
          </List>
        ))}
      </List>
    </div>
  );
}

// ---------- Cân nhắc: sections 3 and 7 ----------

function Weigh({ names, front, hyp, fa, next }:
  { names: Names; front?: Front; hyp?: Hypotheses; fa?: ForAgainst; next: () => void }) {
  const agent = front?.verdicts ? verdictName(names, String(front.verdicts.agent.v)) : "";
  const c1 = front?.verdicts ? verdictName(names, String(front.verdicts.c1.v)) : "";
  const legit = hyp && !isEmpty(hyp.tried) ? hyp.tried.filter((t) => t.kind !== "typology") : [];
  const byRef = (c: Cell) => refName(names, String(c.ref));
  return (
    <>
      <div className="hs-hai">
        <div className="hs-nhom"><h2>Vì sao đáng ngờ</h2>
          <List of={fa?.supports}>{(rows) => <ol>{rows.map((c, i) => <li key={i}>{byRef(c)}</li>)}</ol>}</List>
        </div>
        <div className="hs-nhom"><h2>Vì sao có thể không phải</h2>
          <List of={fa?.contradicts}>{(rows) => <ol>{rows.map((c, i) => <li key={i}>{byRef(c)}</li>)}</ol>}</List>
        </div>
      </div>
      {front?.verdicts && (
        <div className="hs-hai">
          <p>Evi nhận định <strong className="hs-ket">{agent || "chưa nhận định"}</strong></p>
          <p>Bộ quy tắc nhận định <strong className="hs-ket">{c1 || "chưa nhận định"}</strong></p>
        </div>
      )}
      <div className="hs-hai">
        <div className="hs-nhom"><h3>Khả năng hợp pháp đã xem xét</h3>
          {legit.length === 0 ? <p className="hs-rong">Chưa xem xét</p> : (
            <table><tbody>{legit.map((t) => (
              <tr key={String(t.hypothesis.v)}><th scope="row">{HYPOTHESES[t.kind] ?? t.kind}</th>
                <td>{(t.statement ?? []).map((s, i) => ("text" in s ? <span key={i}>{s.text} </span>
                  : <span key={i} className="hs-chua">Câu bị ẩn vì dùng từ không được phép. </span>))}
                </td></tr>
            ))}</tbody></table>
          )}
        </div>
        <div className="hs-nhom"><h3>Những điều chưa rõ</h3>
          <List of={fa?.missing}>
            {(rows) => <table><tbody>{rows.map((c, i) => <tr key={i}><td>{refName(names, String(c.v))}</td></tr>)}
            </tbody></table>}
          </List>
          <h3>Phản biện</h3>
          <List of={fa?.objections}>{(rows) => <p>{count(rows.length)} ý phản biện</p>}</List>
          {fa && !isEmpty(fa.unresolved) && <p>{count(fa.unresolved.length)} đề nghị sửa chưa ngã ngũ</p>}
        </div>
      </div>
      <span style={{ flex: 1 }} />
      <button type="button" className="hs-kinh" onClick={next}
        style={{ flex: "none", alignSelf: "flex-end", height: 48, width: 220 }}>Tới quyết định</button>
    </>
  );
}

// ---------- Quyết định: section 8 ----------

function Decide({ view, drafts, opened }: { view: DossierView; drafts?: Or<Draft[]>; opened: boolean }) {
  return (
    <>
      <h2>Hành động đề xuất</h2>
      <List of={drafts}>
        {(rows) => <div>{rows.map((d) => (
          <div key={d.action.v} className="hs-dong" style={{ padding: "16px 0" }}>
            <span style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              <span className="hs-ket" style={{ fontSize: 17, fontWeight: 600 }}>{ACTIONS[d.kind] ?? d.kind}</span>
              <span className="hs-mono hs-nho">{d.target}</span>
            </span>
            <span className="hs-nho">Cần {count(num(d.approvals_required))} người duyệt</span>
          </div>
        ))}</div>}
      </List>
      <h2 style={{ paddingTop: 10 }}>Kết luận</h2>
      <div style={{ display: "flex", gap: 10 }}>
        {view.conclusions.map((c) => (
          <button key={c} type="button" className="hs-chon" disabled>{CONCLUSIONS[c] ?? c}</button>
        ))}
      </div>
      <span style={{ flex: 1 }} />
      <div style={{ flex: "none", display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 20 }}>
        <span aria-live="polite" className="hs-phu">
          {view.signed ? "Bạn đã ký" : opened ? "" : "Cần mở đủ ba bước"}
        </span>
        <button type="button" className="hs-chinh" disabled style={{ width: 160 }}>Ký</button>
      </div>
    </>
  );
}

export function Dossier({ caseId, row, tick, onClose }:
  { caseId: string; row?: DashboardRow; tick: number; onClose: () => void }) {
  const [view, setView] = useState<DossierView | null>(null);
  const [error, setError] = useState("");
  const [step, setStep] = useState<Step>(0);
  const [seen, setSeen] = useState<ReadonlySet<Step>>(new Set<Step>([0]));

  // 12.G2: each open and each new version asks the core again; an error clears what was shown
  useEffect(() => {
    let live = true;
    api.dossier(caseId)
      .then((v) => { if (live) { setView(v); setError(""); } })
      .catch((e) => {
        if (!live) return;
        setView(null);
        setError(errorText(e instanceof Refused ? e.body.message_key : ""));
      });
    return () => { live = false; };
  }, [caseId, tick]);

  const go = (s: Step) => { setStep(s); setSeen((p) => new Set(p).add(s)); };
  const all = view?.dossier.sections ?? [];
  const front = take(all, "front");
  const hyp = take(all, "hypotheses");

  return (
    <div className="hs" role="dialog" aria-label="Hồ sơ">
      <Header view={view} row={row} onClose={onClose} />
      <Steps step={step} seen={seen} go={go} />
      {error && <p className="hs-trong" role="alert">{error}</p>}
      {view && (
        <section className="hs-pan" aria-label={STEPS[step]} style={{ width: STEP_WIDTH[step] }}>
          <div key={step} className="hs-buocnd hs-vao hs-cuon">
            {step === 0 && <Summary view={view} front={front} customer={take(all, "customer")} next={() => go(1)} />}
            {step === 1 && <Evidence names={view.names} hyp={hyp} cluster={take(all, "cluster")}
              flows={take(all, "flows")} pack={take(all, "pack")} log={take(all, "log")} next={() => go(2)} />}
            {step === 2 && <Weigh names={view.names} front={front} hyp={hyp} fa={take(all, "for_against")}
              next={() => go(3)} />}
            {step === 3 && <Decide view={view} drafts={take(all, "actions")?.drafts} opened={allOpened(seen)} />}
          </div>
        </section>
      )}
    </div>
  );
}
