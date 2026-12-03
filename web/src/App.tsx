// The reviewer's screen and the demo panel (part 12 sections 2.1 and 4.1). The panel exists only when the server
// has one: on a `real` ledger /api/world answers 404 and nothing of it is drawn (12.C6).

import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { api, listen, Refused, type City as CityData, type Dashboard as Data, type WorldView } from "./api";
import { City, cityClasses } from "./City";
import { Clock } from "./Clock";
import { Dashboard } from "./Dashboard";
import { Dossier } from "./Dossier";
import { Board } from "./Icons";
import { Incidents } from "./Incidents";
import { WEEK_US } from "./format";
import { errorText } from "./text";
import { WorldPanel } from "./WorldPanel";

function useFit(): number {
  const [scale, setScale] = useState(1);
  useLayoutEffect(() => {
    const fit = () => setScale(Math.min(window.innerWidth / 1920, window.innerHeight / 1080));
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  return scale;
}

/** The drawing's style follows the clock: paused, its speed, and the dashboard pushing the city aside. */
function clockClasses(view: WorldView | null, dashOpen: boolean): string[] {
  const out: string[] = [];
  if (view) {
    const w = view.world, atZero = w.now === w.start + w.background_weeks * WEEK_US;
    if (!view.clock.running) out.push(atZero ? "chua-chay" : "tamdung");
    if (view.clock.speed >= 1440) out.push("toc100");
    else if (view.clock.speed >= 720) out.push("toc10");
  }
  if (dashOpen) out.push("dash-mo", "dash-phai");
  return out;
}

export function App() {
  const scale = useFit();
  const [ready, setReady] = useState(false);
  const [fatal, setFatal] = useState("");
  const [view, setView] = useState<WorldView | null>(null);
  const [board, setBoard] = useState<Data | null>(null);
  const [city, setCity] = useState<CityData | null>(null);
  const [dashOpen, setDashOpen] = useState(false);
  const [faultOpen, setFaultOpen] = useState(false);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [dossierTick, setDossierTick] = useState(0);

  const loadBoard = useCallback(() => {
    api.dashboard().then(setBoard).catch(() => setBoard(null));
  }, []);
  const loadCity = useCallback(() => {
    api.city().then(setCity).catch(() => setCity(null));          // no city on a real ledger (2.1)
  }, []);
  const loadWorld = useCallback(() => {
    api.world().then(setView).catch((e) => { if (e instanceof Refused && e.status === 404) setView(null); });
  }, []);

  // the viewer's session is kept across reloads; a new one is opened only when the server has none (12.O1, 12.O2)
  useEffect(() => {
    api.dashboard()
      .then((b) => { setBoard(b); setReady(true); loadWorld(); loadCity(); })
      .catch((e) => setFatal(errorText(e instanceof Refused ? e.body.message_key : "")));
  }, [loadWorld, loadCity]);

  useEffect(() => {
    if (!ready) return;
    return listen((kind) => {
      if (kind === "dashboard") loadBoard();
      if (kind === "dossier") setDossierTick((n) => n + 1);      // a new version: the open dossier asks again
      loadCity();
    });
  }, [ready, loadBoard, loadCity]);

  // a running world moves on the server; the panel reads its clock again while it runs
  useEffect(() => {
    if (!view?.clock.running) return;
    const id = window.setInterval(() => { loadWorld(); loadCity(); }, 2000);
    return () => window.clearInterval(id);
  }, [view?.clock.running, loadWorld, loadCity]);

  const onView = (v: WorldView) => { setView(v); loadBoard(); loadCity(); };
  const pending = board?.pending.value ?? 0;
  const openCase = (id: string) => { setCaseId(id); setDashOpen(false); setFaultOpen(false); };

  return (
    <div className="san">
      <div className={["khung", "dk-goc", ...clockClasses(view, dashOpen), ...cityClasses(city)].join(" ")}
        style={{ transform: `scale(${scale})` }}>
        {city && <City />}
        <div className="mo-day" />
        {fatal && <div className="dk-trong" style={{ position: "absolute", inset: 0 }} role="alert">{fatal}</div>}

        {caseId && <Dossier caseId={caseId} row={board?.rows.find((r) => r.case_id === caseId)} tick={dossierTick}
          onClose={() => { setCaseId(null); setDashOpen(true); }} />}

        {view && !caseId && (
          <div style={{ position: "absolute", left: 36, top: 30, display: "flex", flexDirection: "column", gap: 14,
            alignItems: "flex-start" }}>
            <WorldPanel view={view} onView={onView} />
          </div>
        )}

        <Dashboard data={board} open={dashOpen} onClose={() => setDashOpen(false)} onOpen={openCase} />

        {!caseId && <div style={{ position: "absolute", right: 36, top: 30, display: "flex", flexDirection: "column",
          gap: 14, alignItems: "flex-end" }}>
          <div style={{ display: "flex", gap: 14, alignItems: "center" }}>
            <button className="dk-nut" type="button" aria-expanded={dashOpen} aria-controls="dk-ngan" title="Dashboard"
              aria-label={pending > 0 ? `Dashboard, ${pending} hồ sơ chờ xử lý` : "Dashboard"}
              onClick={() => { setDashOpen(!dashOpen); setFaultOpen(false); }}>
              <span className="anh" aria-hidden="true" />
              <Board /><span>Dashboard</span>
              {pending > 0 && <span className="dk-sl" aria-hidden="true">{pending}</span>}
            </button>
            {view && <Incidents view={view} onView={onView} open={faultOpen}
              setOpen={(o) => { setFaultOpen(o); if (o) setDashOpen(false); }} />}
          </div>
        </div>}

        {view && !caseId && <Clock view={view} onView={onView} />}
      </div>
    </div>
  );
}
