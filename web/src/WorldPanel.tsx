// Section 4.1, group "Thế giới": scenario, model, data and seed take effect only on "Tạo lại thế giới", and
// only while the clock is paused. A recorded model locks scenario and seed to the ones it was recorded on (12.C5).

import { useEffect, useState } from "react";
import { api, Refused, type WorldView } from "./api";
import { Check, Chevron, Globe, Lock, Minus, Plus, Rebuild, Shuffle } from "./Icons";
import { DATA, errorText, modelName, scenarioName } from "./text";

interface Draft { scenario: string; model: string; data: string; seed: number }

const fromView = (v: WorldView): Draft => ({
  scenario: v.world.scenario, model: v.model ?? v.models?.[0]?.id ?? "", data: v.world.data, seed: v.world.seed,
});

export function WorldPanel({ view, onView }: { view: WorldView; onView: (v: WorldView) => void }) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState<"kb" | "md" | null>(null);
  const [draft, setDraft] = useState<Draft>(() => fromView(view));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const locked = view.clock.running;
  const models = view.models ?? [];
  const chosen = models.find((m) => m.id === draft.model);
  const tape = chosen?.kind === "recorded";
  const scenarios = view.choices?.scenarios ?? [view.world.scenario];
  const data = view.choices?.data ?? [view.world.data];

  useEffect(() => { if (locked) setList(null); }, [locked]);

  const pickModel = (id: string) => {
    const m = models.find((x) => x.id === id);
    setDraft((d) => m?.kind === "recorded" && m.scenario !== undefined && m.seed !== undefined
      ? { ...d, model: id, scenario: m.scenario, seed: m.seed } : { ...d, model: id });
    setList(null);
  };

  const rebuild = async () => {
    setBusy(true);
    setError("");
    try {
      const v = await api.rebuild(draft);
      setDraft(fromView(v));
      onView(v);
      setOpen(false);
    } catch (e) {
      setError(errorText(e instanceof Refused ? e.body.message_key : ""));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button className="dk-nut" type="button" aria-expanded={open} title="Thế giới"
        onClick={() => { setOpen(!open); setList(null); }}>
        <span className="anh" aria-hidden="true" />
        <Globe /><span>Thế giới</span><Chevron open={open} />
      </button>
      {open && (
        <div className="dk-mo dk-the-gioi" role="group" aria-label="Thế giới">
          <span className="anh" aria-hidden="true" />
          <div className={locked ? "dk-luoi khoa" : "dk-luoi"}>
            <span id="dk-nhan-kb" className="dk-nhan">Kịch bản</span>
            <button className="dk-truong" type="button" aria-expanded={list === "kb"} aria-labelledby="dk-nhan-kb"
              disabled={locked || tape} onClick={() => setList(list === "kb" ? null : "kb")}>
              <span className="ten">{scenarioName(draft.scenario)}</span><Chevron open={list === "kb"} />
            </button>
            {list === "kb" && (
              <div className="dk-ds" role="listbox" aria-labelledby="dk-nhan-kb">
                {scenarios.map((k) => (
                  <button key={k} className="dk-chon" type="button" role="option" aria-selected={draft.scenario === k}
                    onClick={() => { setDraft({ ...draft, scenario: k }); setList(null); }}>
                    {k === "random" && <Shuffle />}
                    <span className="ten">{scenarioName(k)}</span>
                    {draft.scenario === k && <Check />}
                  </button>
                ))}
              </div>
            )}

            <span id="dk-nhan-md" className="dk-nhan">Model</span>
            <button className="dk-truong" type="button" aria-expanded={list === "md"} aria-labelledby="dk-nhan-md"
              disabled={locked} onClick={() => setList(list === "md" ? null : "md")}>
              <span className="ten">{modelName(chosen)}</span><Chevron open={list === "md"} />
            </button>
            {list === "md" && (
              <div className="dk-ds" role="listbox" aria-labelledby="dk-nhan-md">
                {models.map((m) => {
                  const spent = m.kind === "live" && view.live_runs_left === 0;
                  return (
                    <button key={m.id} className="dk-chon" type="button" role="option" disabled={spent}
                      aria-selected={draft.model === m.id} onClick={() => pickModel(m.id)}>
                      <span className="ten">
                        {spent ? `${modelName(m)} · ${errorText("live_quota")}` : modelName(m)}
                      </span>
                      {draft.model === m.id && <Check />}
                    </button>
                  );
                })}
              </div>
            )}

            <span id="dk-nhan-dl" className="dk-nhan">Dữ liệu</span>
            <div className="dk-hai" role="group" aria-labelledby="dk-nhan-dl">
              {["clean", "faulty"].map((d) => (
                <button key={d} className="dk-phan" type="button" aria-pressed={draft.data === d}
                  disabled={locked || !data.includes(d)} onClick={() => setDraft({ ...draft, data: d })}>
                  {DATA[d]}
                </button>
              ))}
            </div>

            <label htmlFor="dk-seed" className="dk-nhan">Seed</label>
            <div className="dk-o">
              <input id="dk-seed" className="dk-so" type="number" min={0} value={draft.seed} disabled={locked || tape}
                onChange={(e) => setDraft({ ...draft, seed: Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
              />
              <button className="dk-buoc" type="button" aria-label="Giảm seed" title="Giảm" disabled={locked || tape}
                onClick={() => setDraft({ ...draft, seed: Math.max(0, draft.seed - 1) })}><Minus /></button>
              <button className="dk-buoc" type="button" aria-label="Tăng seed" title="Tăng" disabled={locked || tape}
                onClick={() => setDraft({ ...draft, seed: draft.seed + 1 })}><Plus /></button>
            </div>
          </div>

          <div className="dk-gach" aria-hidden="true" />

          <div className="dk-chan">
            <div className={locked ? "dk-goi-y" : error ? "dk-loi" : "dk-goi-y an"} role="status">
              {locked ? <><Lock /><span>Tạm dừng để thay đổi</span></> : error}
            </div>
            <button className="dk-tao" type="button" disabled={locked || busy} onClick={rebuild}>
              <Rebuild /><span>Tạo lại thế giới</span>
            </button>
          </div>
        </div>
      )}
    </>
  );
}
