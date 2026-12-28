import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, controllerNames, directions, isActive, label, probe, seconds } from "./api";
import type { Decision, Probe, Run, Scenario } from "./api";
import { Replay } from "./replay";
import "./style.css";

const Bars = lazy(() => import("./charts").then((module) => ({ default: module.Bars })));
const probes = [["startup", "Startup"], ["ready", "Readiness"], ["live", "Liveness"]];
const nav = [
  ["overview", "Overview"], ["intersection", "Intersection"], ["lab", "Simulation lab"],
  ["analytics", "Analysis"], ["replay", "Video replay"], ["health", "System health"],
];

function Junction({ run }: { run: Run | undefined }) {
  const snapshot = run?.snapshot;
  const signalNames: Record<string, string> = { g: "Green", y: "Yellow", r: "Red" };
  return <section id="intersection" className="panel junction-panel">
    <div className="panel-heading">
      <div><span className="source-label">SUMO simulation</span><h2>Four-way junction</h2></div>
      <span className="monospace junction-clock">{snapshot ? `T+ ${snapshot.time_seconds} s` : "Waiting for run"}</span>
    </div>
    <div className="junction-map" aria-label="Junction with traffic queues by approach">
      <div className="road horizontal" aria-hidden="true" />
      <div className="road vertical" aria-hidden="true" />
      <div className="junction-square" aria-hidden="true" />
      {directions.map((direction) => {
        const lane = snapshot?.observations.find((observation) => observation.approach === direction);
        const signal = snapshot?.signals?.[direction]?.toLowerCase() ?? "";
        return <div key={direction} className={`approach ${direction}`}>
          <span role="img" className={`signal ${signalNames[signal]?.toLowerCase() ?? ""}`}
            title={signalNames[signal] ?? "Signal unavailable"} aria-label={signalNames[signal] ?? "Signal unavailable"} />
          <span>{label(direction)}</span>
          <strong>{lane ? lane.queued : "—"}</strong>
          <span className="muted">queued</span>
        </div>;
      })}
      <div className="map-caption">4 approaches · schematic</div>
    </div>
    <div className="decision-note">
      <span>Signal decision</span>
      <p>{snapshot?.reason ?? "Start a simulation to see the active signal decision."}</p>
    </div>
  </section>;
}

function Status({ status }: { status: Run["status"] }) {
  return <span className={`status ${status}`}><span className="status-dot" />{label(status)}</span>;
}

function App() {
  const [section, setSection] = useState(() => window.location.hash.slice(1) || "overview");
  const [runs, setRuns] = useState<Run[]>([]);
  const [scenario, setScenario] = useState<Scenario>();
  const [selected, setSelected] = useState("");
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [health, setHealth] = useState<Probe[]>([]);
  const [stream, setStream] = useState("Connecting");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = runs.find((item) => item.id === selected);
  const active = runs.find(isActive);
  const activeId = active?.id;
  const ready = health.find((item) => item.probe === "readiness")?.status === "ok";

  const remember = useCallback((updated: Run) => {
    setRuns((current) => {
      const known = current.some((item) => item.id === updated.id);
      return known ? current.map((item) => item.id === updated.id ? updated : item) : [updated, ...current];
    });
  }, []);

  const refreshHealth = useCallback(async () => {
    setHealth(await Promise.all(probes.map(([path, name]) => probe(path, name.toLowerCase()))));
  }, []);

  const refresh = useCallback(async () => {
    setError("");
    try {
      const [items, scenarios] = await Promise.all([api<Run[]>("/api/runs"), api<Scenario[]>("/api/scenarios")]);
      setRuns(items);
      setScenario(scenarios[0]);
      setSelected((current) => items.some((item) => item.id === current) ? current : items[0]?.id ?? "");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not refresh the simulator.");
    }
    await refreshHealth();
  }, [refreshHealth]);

  useEffect(() => {
    void refresh();
    const poll = window.setInterval(() => void refreshHealth(), 8000);
    return () => window.clearInterval(poll);
  }, [refresh, refreshHealth]);

  useEffect(() => {
    const locate = () => setSection(window.location.hash.slice(1) || "overview");
    window.addEventListener("hashchange", locate);
    return () => window.removeEventListener("hashchange", locate);
  }, []);

  useEffect(() => {
    if (!activeId) return;
    let socket: WebSocket;
    let retry: number | undefined;
    let stopped = false;
    function connect() {
      if (stopped) return;
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(`${protocol}//${window.location.host}/api/runs/${activeId}/stream`);
      socket.onopen = () => { if (!stopped) setStream("Live"); };
      socket.onmessage = (event) => {
        if (stopped) return;
        const update = JSON.parse(event.data as string) as Run;
        if (!isActive(update)) stopped = true;
        remember(update);
      };
      socket.onclose = async () => {
        if (stopped) return;
        setStream("Reconnecting");
        try {
          const update = await api<Run>(`/api/runs/${activeId}`);
          if (stopped) return;
          remember(update);
          if (!isActive(update)) return;
        } catch {
          if (stopped) return;
        }
        retry = window.setTimeout(connect, 1000);
      };
    }
    setStream("Connecting");
    connect();
    return () => { stopped = true; window.clearTimeout(retry); socket?.close(); };
  }, [activeId, remember]);

  const selectedId = run?.id;
  const selectedStatus = run?.status;
  useEffect(() => {
    setDecisions([]);
    if (!selectedId || selectedStatus !== "completed") return;
    const request = new AbortController();
    api<Decision[]>(`/api/runs/${selectedId}/decisions`, { signal: request.signal })
      .then(setDecisions)
      .catch((failure: unknown) => {
        if (!request.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load decisions.");
      });
    return () => request.abort();
  }, [selectedId, selectedStatus]);

  async function launch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const created = await api<Run>("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scenario: scenario?.id,
          controller: form.get("controller"),
          seed: Number(form.get("seed")),
          duration_seconds: Number(form.get("duration")),
          demand_scale: Number(form.get("demand")),
        }),
      });
      setSelected(created.id);
      remember(created);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not start the simulation.");
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!active) return;
    try {
      remember(await api<Run>(`/api/runs/${active.id}/cancel`, { method: "POST" }));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not stop the simulation.");
    }
  }

  const snapshot = run?.snapshot;
  const totalQueue = snapshot?.observations.reduce((sum, item) => sum + item.queued, 0);
  const totalVehicles = snapshot?.observations.reduce((sum, item) => sum + item.vehicles, 0);
  const baseline = run?.result ? run : runs.find((item) => item.result !== null);
  const matched = new Map<string, Run>();
  if (baseline) {
    for (const item of runs) {
      if (item.result?.scenario === baseline.result?.scenario
        && item.result?.completed_mean_wait_seconds != null
        && item.experiment.seed === baseline.experiment.seed
        && item.experiment.duration_seconds === baseline.experiment.duration_seconds
        && (item.experiment.demand_scale ?? 1) === (baseline.experiment.demand_scale ?? 1)
        && !matched.has(item.experiment.controller)) matched.set(item.experiment.controller, item);
    }
  }
  const comparisons = [...matched.values()];
  const failures = runs.filter((item) => item.status === "failed");

  return <div className="shell">
    <aside className="sidebar">
      <a className="brand" href="#overview" aria-label="Axion overview">
        <span className="brand-mark" aria-hidden="true"><i /><i /><i /><i /></span>
        <div><strong>AXION</strong><small>Traffic operations</small></div>
      </a>
      <nav aria-label="Dashboard sections">
        {nav.map(([id, text]) => <a key={id} href={`#${id}`} aria-current={section === id ? "location" : undefined}>{text}</a>)}
      </nav>
      <div className="sidebar-footer"><span className="status-dot" /> Local workspace</div>
    </aside>
    <main id="overview">
      <div className="topbar">
        <span>Workspace <span className="slash">/</span> Junction analysis</span>
        <div><span className={`connection ${ready ? "online" : ""}`}><span className="status-dot" />
          {health.length === 0 ? "Checking API" : ready ? "API ready" : "API unavailable"}</span>
          <button className="secondary" onClick={() => void refresh()}>Refresh data</button></div>
      </div>
      <header className="page-heading">
        <div><h1>Traffic command center</h1><p>Run simulations, inspect signals and replay recorded observations.</p></div>
        <a className="button primary" href="#lab">Simulation lab <span aria-hidden="true">↗</span></a>
      </header>
      {error && <p className="error" role="alert">{error}</p>}
      <section className="metrics" aria-label="Selected simulation results">
        {[
          ["Current queue", totalQueue ?? "—", "Across four approaches"],
          ["In inbound lanes", totalVehicles ?? "—", "At the latest snapshot"],
          ["Completed trips", run?.result?.completed_trips ?? "—", "During the selected run"],
          ["Mean wait", seconds(run?.result?.completed_mean_wait_seconds), "Per completed trip"],
        ].map(([name, value, detail]) => <div key={name} className="metric">
          <span>{name}</span><strong>{value}</strong><small>{detail}</small>
        </div>)}
      </section>
      <div className="operation-grid">
        <Junction run={run} />
        <section id="lab" className="panel lab">
          <div className="panel-heading"><div><span className="source-label">Simulation settings</span><h2>Simulation lab</h2></div></div>
          <form onSubmit={(event) => { void launch(event); }}>
            <label>Controller<select name="controller" defaultValue="adaptive">
              {(scenario?.controllers ?? Object.keys(controllerNames)).map((controller) =>
                <option key={controller} value={controller}>{controllerNames[controller] ?? label(controller)}</option>)}
            </select></label>
            <div className="form-pair">
              <label>Seed<input name="seed" type="number" defaultValue="42" min="0" max="2147483647" required /></label>
              <label>Duration (s)<input name="duration" type="number" defaultValue="120" min="1" max="1800" required /></label>
            </div>
            <label>Demand multiplier<input name="demand" type="number" defaultValue="1" min="0.25" max="3" step="0.05" required /></label>
            <button type="submit" className="primary launch" disabled={!ready || Boolean(active) || busy}>
              {busy ? "Starting…" : "Start simulation"} <span aria-hidden="true">→</span>
            </button>
          </form>
          {active ? <div className="run-progress" aria-live="polite">
            <div><Status status={active.status} /><span>{stream}</span></div>
            <progress aria-label="Simulation progress" max={active.experiment.duration_seconds}
              value={active.snapshot?.time_seconds ?? 0} />
            <button className="secondary" disabled={active.status === "cancelling"} onClick={() => void cancel()}>
              Stop simulation
            </button>
          </div> : <p className="run-progress muted" aria-live="polite">
            {run ? <>Selected run <Status status={run.status} /></> : "The worker is idle."}
          </p>}
        </section>
      </div>
      <section id="analytics" className="analysis-grid" aria-label="Simulation analysis">
        <div className="panel">
          <div className="panel-heading"><div><span className="source-label">Matched inputs</span><h2>Controller wait</h2></div></div>
          {comparisons.length ? <>
            <p className="chart-note">Seed {baseline?.experiment.seed} · {baseline?.experiment.duration_seconds} s · {baseline?.experiment.demand_scale ?? 1}× demand</p>
            <Suspense fallback={<p className="empty">Loading comparison chart…</p>}>
              <Bars name="Mean wait per completed trip" unit="seconds"
                categories={comparisons.map((item) => controllerNames[item.experiment.controller] ?? item.experiment.controller)}
                values={comparisons.map((item) => Number(item.result?.completed_mean_wait_seconds?.toFixed(1)))} />
            </Suspense>
          </> : <p className="empty">Complete a run to see mean wait. Use the same seed, duration and demand to compare controllers.</p>}
        </div>
        <div className="panel">
          <div className="panel-heading"><div><span className="source-label">Selected run</span><h2>Signal decisions</h2></div></div>
          {decisions.length ? <ol className="decision-list">
            {decisions.slice(-5).reverse().map((decision, index) => <li key={`${decision.time_seconds}-${index}`}>
              <span className="monospace">{decision.time_seconds} s</span>
              <div><strong>{label(decision.phase)}</strong><p>{decision.reason}</p></div>
            </li>)}
          </ol> : <p className="empty">Completed runs include the phase sequence and timing reasons.</p>}
        </div>
      </section>
      <section className="panel history">
        <div className="panel-heading"><h2>Run history</h2><span className="muted">{runs.length} recent runs</span></div>
        {runs.length ? <div className="table-wrap"><table>
          <thead><tr><th>Controller</th><th>Status</th><th>Seed</th><th>Demand</th><th>Completed</th><th>Mean wait</th></tr></thead>
          <tbody>{runs.map((item) => <tr key={item.id} className={item.id === selected ? "selected" : ""}>
            <td><button className="table-button" aria-pressed={item.id === selected} onClick={() => setSelected(item.id)}>
              {controllerNames[item.experiment.controller] ?? item.experiment.controller}
              <small>{new Date(item.created_at).toLocaleString()}</small>
            </button></td>
            <td><Status status={item.status} /></td><td>{item.experiment.seed}</td>
            <td>{item.experiment.demand_scale ?? 1}×</td>
            <td>{item.result?.completed_trips ?? "—"}</td>
            <td>{seconds(item.result?.completed_mean_wait_seconds)}</td>
          </tr>)}</tbody>
        </table></div> : <p className="empty">Started simulations appear here.</p>}
      </section>
      <Replay />
      <section id="health" className="analysis-grid" aria-label="System health and incidents">
        <div className="panel">
          <div className="panel-heading"><h2>System health</h2></div>
          <dl className="health">
            {health.map((item) => <div key={item.probe}><dt>{label(item.probe)}</dt>
              <dd className={item.status === "ok" ? "good-text" : ""}>{label(item.status)}</dd>
              {Object.entries(item.checks ?? {}).map(([name, status]) =>
                <span key={name}>{label(name)} · {label(status)}</span>)}</div>)}
          </dl>
        </div>
        <div className="panel">
          <div className="panel-heading"><h2>Run incidents</h2></div>
          {failures.length ? <ul className="incident-list">{failures.map((item) =>
            <li key={item.id}>{label(item.failure_reason ?? "Run failed")} · {item.id.slice(0, 8)}</li>)}</ul>
            : <p className="empty">No failures in the recent runs.</p>}
        </div>
      </section>
    </main>
  </div>;
}

createRoot(document.getElementById("root")!).render(<App />);
