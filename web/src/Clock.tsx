// Section 4.1, group "Đồng hồ": run or pause the simulated clock (10.S7) and pick its speed. The timeline shows
// where the world's own clock stands; a ledger only moves forward, so it shows and does not seek.

import { useState } from "react";
import { api, Refused, type WorldView } from "./api";
import { Pause, Play } from "./Icons";
import { WEEK_US, worldTime } from "./format";
import { errorText } from "./text";

/** Simulated seconds per second of the server; the highest is one simulated day a minute (ClockBody). */
const SPEEDS = [360, 720, 1440];
const speedText = (s: number) => `${Math.max(1, Math.round(s / SPEEDS[0]))}×`;

export function Clock({ view, onView }: { view: WorldView; onView: (v: WorldView) => void }) {
  const [error, setError] = useState("");
  const { running, speed } = view.clock;
  const w = view.world;
  const total = w.weeks * WEEK_US;
  const pct = (x: number) => `${(Math.min(Math.max(x / total, 0), 1) * 100).toFixed(3)}%`;
  const at = pct(w.now - w.start);
  const t = worldTime(w.now, w.start);

  const set = async (b: { running: boolean; speed: number }) => {
    setError("");
    try {
      onView(await api.clock(b));
    } catch (e) {
      setError(errorText(e instanceof Refused ? e.body.message_key : ""));
    }
  };
  const next = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length] ?? SPEEDS[0];
  const label = running ? "Tạm dừng" : "Chạy";

  return (
    <div className="dk-day">
      <button className="dk-phat" type="button" aria-label={label} title={label}
        onClick={() => set({ running: !running, speed: SPEEDS.includes(speed) ? speed : SPEEDS[0] })}>
        {running ? <Pause /> : <Play />}
      </button>
      <button className="dk-toc" type="button" title="Tốc độ" aria-label={`Tốc độ ${speedText(speed)}`}
        onClick={() => set({ running, speed: next })}>
        {speedText(speed)}
      </button>
      <div className="dk-truc">
        <div className="dk-the" aria-hidden="true" style={{ left: at, transform: `translateX(-${at})` }}>
          <span className="tuan">Tuần {t.week}</span>
          <span className="gio">{t.day} {t.hour}</span>
          {t.week <= w.background_weeks && <span className="nen">Baseline</span>}
        </div>
        <div className="dk-ray" aria-hidden="true">
          <div className="soc" style={{ width: pct(w.background_weeks * WEEK_US) }} />
          <div className="day" style={{ width: at }} />
        </div>
        <div className="dk-vach" aria-hidden="true" style={{
          background: `repeating-linear-gradient(90deg, rgba(226,232,240,.2) 0px, rgba(226,232,240,.2) 1px,
            rgba(226,232,240,0) 1px, rgba(226,232,240,0) ${(100 / w.weeks).toFixed(4)}%)`,
        }} />
        <div className="dk-moc" aria-hidden="true" style={{ left: pct(w.background_weeks * WEEK_US) }} />
        <div className="dk-nut-tron" style={{ left: at }} role="img"
          aria-label={`Tuần ${t.week}, ${t.day}, ${t.hour}`} />
        {error && <span className="dk-loi" role="status" style={{ position: "absolute", top: 42 }}>{error}</span>}
      </div>
    </div>
  );
}
