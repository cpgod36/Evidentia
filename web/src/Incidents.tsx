// Section 4.1, group "Gây sự cố": the generator writes the incident into the running world (12.C1). An incident
// the generator cannot write yet is shown but cannot be picked.

import { useState } from "react";
import { api, Refused, type WorldView } from "./api";
import { Bolt } from "./Icons";
import { errorText, INCIDENTS } from "./text";

const TONE = { error: "#F87171", sealed: "#C4B5FD", suspect: "#FBBF24" } as const;

export function Incidents({ view, onView, open, setOpen }: {
  view: WorldView; onView: (v: WorldView) => void; open: boolean; setOpen: (o: boolean) => void;
}) {
  const [fired, setFired] = useState<string[]>([]);
  const [error, setError] = useState("");
  const ready = view.choices?.incidents ?? [];

  const fire = async (code: string) => {
    setError("");
    try {
      onView(await api.incident({ case: code }));
      setFired((f) => (f.includes(code) ? f : [...f, code]));
      setOpen(false);
    } catch (e) {
      setError(errorText(e instanceof Refused ? e.body.message_key : ""));
    }
  };

  return (
    <>
      <button className="dk-nut su-co" type="button" aria-expanded={open} title="Gây sự cố"
        onClick={() => setOpen(!open)}>
        <span className="anh" aria-hidden="true" />
        <Bolt /><span>Gây sự cố</span>
        {fired.length > 0 && <span className="dk-cham" aria-hidden="true" />}
      </button>
      {open && (
        <div className="dk-mo dk-su-co" role="group" aria-label="Gây sự cố">
          <span className="anh" aria-hidden="true" />
          {INCIDENTS.map((f) => (
            <div key={f.code} style={{ display: "contents" }}>
              {f.split && <span className="dk-tach" aria-hidden="true" />}
              <button className="dk-muc" type="button" disabled={!ready.includes(f.code)}
                aria-pressed={fired.includes(f.code)} onClick={() => fire(f.code)}>
                <Bolt color={TONE[f.tone]} size={14} />
                <span className="ten">{f.name}</span>
              </button>
            </div>
          ))}
          {error && <span className="dk-loi" role="status" style={{ padding: "4px 16px" }}>{error}</span>}
        </div>
      )}
    </>
  );
}
