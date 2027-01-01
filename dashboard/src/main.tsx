import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, controllerNames, directions, isActive, label, probe, seconds } from "./api";
import type { Decision, JunctionSnapshot, Probe, Run, Scenario } from "./api";
import { Replay } from "./replay";
import "./style.css";

const Bars = lazy(() => import("./charts").then((module) => ({ default: module.Bars })));
const probes = [["startup", "Startup"], ["ready", "Readiness"], ["live", "Liveness"]];
const nav = [
  ["overview", "Overview"], ["intersection", "Intersection"], ["lab", "Simulation lab"],
  ["analytics", "Analysis"], ["replay", "Video replay"], ["health", "System health"],
];

const junctionNames: Record<string, string> = { nw: "Northwest", ne: "Northeast", sw: "Southwest", se: "Southeast" };

function policyName(run: Run): string {
  const controller = controllerNames[run.experiment.controller] ?? label(run.experiment.controller);
  if (run.experiment.profile === "outage" && ["adaptive", "queue"].includes(run.experiment.controller)) {
    const policy = run.experiment.no_fallback ? "last trusted sample" : "fallback";
    return `${controller} (${run.experiment.independent && run.experiment.controller === "adaptive" ? `independent, ${policy}` : policy})`;
  }
  if (run.experiment.controller === "adaptive" && run.experiment.scenario === "grid") {
    if (run.experiment.profile === "emergency") {
      const priority = run.experiment.no_priority ? "priority off" : "priority on";
      return `${controller} (${run.experiment.independent ? `independent, ${priority}` : priority})`;
    }
    return `${controller} (${run.experiment.independent ? "independent" : "coordinated"})`;
  }
  return controller;
}

function Junction({ snapshot, name }: { snapshot?: JunctionSnapshot; name?: string }) {
  const signalNames: Record<string, string> = { g: "Green", y: "Yellow", r: "Red" };
  return <article aria-label={name}>
    {name && <h3>{name}</h3>}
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
      <p>{snapshot?.reason ?? "Waiting for signal data."}</p>
      {snapshot?.sensor && <p>Sensor · {label(snapshot.sensor.mode)} · {snapshot.sensor.reason}</p>}
    </div>
  </article>;
}

function Status({ status }: { status: Run["status"] }) {
  return <span className={`status ${status}`}><span className="status-dot" />{label(status)}</span>;
}

function App() {
  const [section, setSection] = useState(() => window.location.hash.slice(1) || "overview");
  const [runs, setRuns] = useState<Run[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [scenarioId, setScenarioId] = useState("four_way");
  const [controllerId, setControllerId] = useState("adaptive");
  const [profileId, setProfileId] = useState("balanced");
  const [selected, setSelected] = useState("");
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [decisionJunction, setDecisionJunction] = useState("");
  const [health, setHealth] = useState<Probe[]>([]);
  const [stream, setStream] = useState("Connecting");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = runs.find((item) => item.id === selected);
  const active = runs.find(isActive);
  const activeId = active?.id;
  const ready = health.find((item) => item.probe === "readiness")?.status === "ok";
  const scenario = scenarios.find((item) => item.id === scenarioId);
  const gridRun = run?.experiment.scenario === "grid";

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
      setScenarios(scenarios);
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
    setDecisionJunction("");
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
          scenario: scenarioId,
          controller: form.get("controller"),
          profile: form.get("profile") ?? "balanced",
          independent: form.has("independent"),
          no_priority: form.has("no_priority"),
          fault: form.get("fault") ?? "missing",
          no_fallback: form.has("no_fallback"),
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
  const observations = gridRun ? snapshot?.junctions?.flatMap((junction) => junction.observations) : snapshot?.observations;
  const totalQueue = observations?.reduce((sum, item) => sum + item.queued, 0);
  const totalVehicles = observations?.reduce((sum, item) => sum + item.vehicles, 0);
  const baseline = run?.result ? run : runs.find((item) => item.result !== null);
  const matched = new Map<string, Run>();
  if (baseline) {
    for (const item of runs) {
      if (item.result?.scenario === baseline.result?.scenario
        && item.result?.completed_mean_wait_seconds != null
        && item.experiment.seed === baseline.experiment.seed
        && item.experiment.duration_seconds === baseline.experiment.duration_seconds
        && (item.experiment.demand_scale ?? 1) === (baseline.experiment.demand_scale ?? 1)
        && (item.experiment.profile ?? "balanced") === (baseline.experiment.profile ?? "balanced")
        && (item.experiment.fault ?? "missing") === (baseline.experiment.fault ?? "missing")
        && !matched.has(policyName(item))) matched.set(policyName(item), item);
    }
  }
  const comparisons = [...matched.values()];
  const visibleDecisions = decisions.filter((decision) => !decisionJunction || decision.junction === decisionJunction).reverse();
  const failures = runs.filter((item) => item.status === "failed");
  const sensorEvents = run?.result?.sensor_events ?? [];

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
          ["Current queue", totalQueue ?? "—", gridRun ? "Across four intersections" : "Across four approaches"],
          ["In inbound lanes", totalVehicles ?? "—", "At the latest snapshot"],
          ["Completed trips", run?.result?.completed_trips ?? "—", "During the selected run"],
          ["Mean wait", seconds(run?.result?.completed_mean_wait_seconds), "Per completed trip"],
        ].map(([name, value, detail]) => <div key={name} className="metric">
          <span>{name}</span><strong>{value}</strong><small>{detail}</small>
        </div>)}
      </section>
      <div className="operation-grid">
        <section id="intersection" className="panel junction-panel">
          <div className="panel-heading">
            <div><span className="source-label">SUMO simulation</span><h2>{gridRun ? "2×2 grid" : "Four-way junction"}</h2></div>
            <span className="monospace junction-clock">{snapshot ? `T+ ${snapshot.time_seconds} s` : "Waiting for run"}</span>
          </div>
          {gridRun ? <div className="junction-cards">
            {Object.entries(junctionNames).map(([id, name]) =>
              <Junction key={id} name={name} snapshot={snapshot?.junctions?.find((junction) => junction.junction === id)} />)}
          </div> : <Junction snapshot={snapshot ?? undefined} />}
        </section>
        <section id="lab" className="panel lab">
          <div className="panel-heading"><div><span className="source-label">Simulation settings</span><h2>Simulation lab</h2></div></div>
          <form onSubmit={(event) => { void launch(event); }}>
            <label>Network<select name="scenario" value={scenarioId} onChange={(event) => setScenarioId(event.target.value)}>
              <option value="four_way">Four-way junction</option>
              {scenarios.some((item) => item.id === "grid") && <option value="grid">2×2 grid</option>}
            </select></label>
            <label>Controller<select name="controller" value={controllerId} onChange={(event) => setControllerId(event.target.value)}>
              {(scenario?.controllers ?? Object.keys(controllerNames)).map((controller) =>
                <option key={controller} value={controller}>{controllerNames[controller] ?? label(controller)}</option>)}
            </select></label>
            {scenarioId === "grid" && <label>Traffic profile<select name="profile" value={profileId} onChange={(event) => setProfileId(event.target.value)}>
              {scenario?.profiles.map((profile) => <option key={profile} value={profile}>{label(profile)}</option>)}
            </select></label>}
            {scenarioId === "grid" && controllerId === "adaptive" && <label className="checkbox">
              <input type="checkbox" name="independent" /> Use independent signals
            </label>}
            {scenarioId === "grid" && controllerId === "adaptive" && profileId === "emergency" && <label className="checkbox">
              <input type="checkbox" name="no_priority" /> Disable ambulance priority
            </label>}
            {scenarioId === "grid" && profileId === "outage" && <>
              <label>Sensor fault<select name="fault" defaultValue="missing">
                {scenario?.sensor_faults?.map((fault) => <option key={fault} value={fault}>{label(fault)}</option>)}
              </select></label>
              {["adaptive", "queue"].includes(controllerId) && <label className="checkbox">
                <input type="checkbox" name="no_fallback" /> Disable sensor fallback
              </label>}
            </>}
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
          {run?.result?.emergency_status && <p className="run-progress">
            Ambulance travel · {run.result.emergency_status === "completed"
              ? seconds(run.result.emergency_travel_seconds) : label(run.result.emergency_status)}
          </p>}
        </section>
      </div>
      <section id="analytics" className="analysis-grid" aria-label="Simulation analysis">
        <div className="panel">
          <div className="panel-heading"><div><span className="source-label">Matched inputs</span><h2>Controller wait</h2></div></div>
          {comparisons.length ? <>
            <p className="chart-note">{baseline?.experiment.scenario === "grid" && `${label(baseline.experiment.profile ?? "balanced")} · `}Seed {baseline?.experiment.seed} · {baseline?.experiment.duration_seconds} s · {baseline?.experiment.demand_scale ?? 1}× demand</p>
            <Suspense fallback={<p className="empty">Loading comparison chart…</p>}>
              <Bars name="Mean wait per completed trip" unit="seconds"
                categories={comparisons.map(policyName)}
                values={comparisons.map((item) => Number(item.result?.completed_mean_wait_seconds?.toFixed(1)))} />
            </Suspense>
          </> : <p className="empty">Complete a run to see mean wait. Match the network, profile, seed, duration and demand to compare controllers.</p>}
        </div>
        <div className="panel">
          <div className="panel-heading"><div><span className="source-label">Selected run</span><h2>Signal decisions</h2></div></div>
          {gridRun && decisions.length > 0 && <label className="decision-filter">Decision junction
            <select value={decisionJunction} onChange={(event) => setDecisionJunction(event.target.value)}>
              <option value="">All intersections</option>
              {Object.entries(junctionNames).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
          </label>}
          {decisions.length ? <ol className="decision-list">
            {visibleDecisions.map((decision, index) => <li key={`${decision.time_seconds}-${index}`}>
              <span className="monospace">{decision.time_seconds} s</span>
              <div><strong>{gridRun ? `${junctionNames[decision.junction]} · ` : ""}{label(decision.phase)}</strong><p>{decision.reason}</p></div>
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
              {policyName(item)}
              {item.experiment.scenario === "grid" && <small>Grid · {label(item.experiment.profile ?? "balanced")}</small>}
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
          {sensorEvents.length > 0 && <ul className="incident-list" aria-label="Sensor timeline">
            {sensorEvents.map((event) => <li key={`${event.junction}-${event.time_seconds}`}>
              T+{event.time_seconds} s · {junctionNames[event.junction]} · {label(event.mode)} · {event.reason}
            </li>)}
          </ul>}
          {failures.length ? <ul className="incident-list">{failures.map((item) =>
            <li key={item.id}>{label(item.failure_reason ?? "Run failed")} · {item.id.slice(0, 8)}</li>)}</ul>
            : sensorEvents.length === 0 && <p className="empty">No incidents to display.</p>}
        </div>
      </section>
    </main>
  </div>;
}

createRoot(document.getElementById("root")!).render(<App />);
