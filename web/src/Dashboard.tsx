// Section 2.1: the cases waiting for this reviewer, in the order the core gives (nearest deadline first, never by
// a score). Each row shows what the API sent and nothing worked out here (12.G1).

import type { Dashboard as Data, DashboardRow } from "./api";
import { Close } from "./Icons";
import { clockText, count, remaining } from "./format";
import { LABELS, UNCLASSIFIED } from "./text";

function Row({ r, n, onOpen }: { r: DashboardRow; n: number; onOpen: (id: string) => void }) {
  const kind = r.name ?? (r.verdict === "unclassified" ? UNCLASSIFIED : "");
  const labels = r.labels.map((l) => (l === "data_changed" && r.data_changed
    ? `${LABELS[l]}, lần ${count(r.data_changed)}` : LABELS[l]));
  const due = remaining(r.remaining, r.overdue);
  return (
    <div role="listitem" className="dk-dong">
      <span className="dk-stt">{n}</span>
      <span className="dk-giua">
        <span className="dk-dau">
          <span className="dk-ma">{r.case_id}</span>
          {kind && <span className="dk-loai">{kind}</span>}
          {labels.map((t) => <span key={t} className={t === LABELS.new ? "dk-moi" : "dk-nhan-tt"}>{t}</span>)}
        </span>
        <span className="dk-duoi">
          <span>Chữ ký {count(r.signatures.have)} / {count(r.signatures.need)}</span>
          {due && <><span aria-hidden="true">·</span><span className={r.overdue ? "gap" : ""}>{due}</span></>}
        </span>
      </span>
      <button className="dk-mohs" type="button" onClick={() => onOpen(r.case_id)}>Mở hồ sơ</button>
    </div>
  );
}

export function Dashboard({ data, open, onClose, onOpen }:
  { data: Data | null; open: boolean; onClose: () => void; onOpen: (caseId: string) => void }) {
  const at = data ? clockText(data.as_of) : null;
  return (
    <section id="dk-ngan" className={open ? "dk-ngan mo" : "dk-ngan"} role="dialog" aria-label="Dashboard"
      aria-hidden={!open}>
      <header>
        <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#93C5FD"
          strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
          <rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" />
          <rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" />
        </svg>
        <h2>Dashboard</h2>
        {data && (
          <span style={{ fontSize: 14, color: "var(--chu-phu)" }}>
            <span className="so">{count(data.pending)}</span> hồ sơ chờ xử lý
          </span>
        )}
        <span style={{ flex: 1 }} />
        <button className="dk-ngan-x" type="button" aria-label="Đóng" title="Đóng" onClick={onClose}>
          <Close />
        </button>
      </header>
      {at && (
        <span className="dk-tinh-den">Số liệu tính đến <span className="so">{at.hour}</span> {at.day}</span>
      )}
      {data && data.rows.length === 0 && <div className="dk-trong">Không còn hồ sơ chờ xử lý</div>}
      {data && data.rows.length > 0 && (
        <div className="dk-hang" role="list">
          {data.rows.map((r, i) => <Row key={r.case_id} r={r} n={i + 1} onOpen={onOpen} />)}
        </div>
      )}
    </section>
  );
}
