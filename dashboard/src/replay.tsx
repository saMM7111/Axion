import { useState } from "react";
import Papa from "papaparse";
import { directions, label, seconds } from "./api";
import type { Observation } from "./api";

export function Replay() {
  const [frames, setFrames] = useState<Observation[][]>([]);
  const [index, setIndex] = useState(0);
  const [filename, setFilename] = useState("");
  const [error, setError] = useState("");
  const current = frames[index] ?? [];

  async function load(file: File | undefined) {
    if (!file) return;
    try {
      const { data, errors } = Papa.parse<Observation>(await file.text(), {
        header: true, dynamicTyping: true, skipEmptyLines: "greedy",
      });
      if (errors.length || !data.length || data.some((row) =>
        row.source !== "recorded_video" || !directions.includes(row.approach)
        || !Number.isInteger(row.time_seconds) || row.time_seconds < 0
        || !Number.isInteger(row.vehicles) || row.vehicles < 0 || !Number.isInteger(row.queued)
        || row.queued < 0 || row.queued > row.vehicles || !Number.isFinite(row.wait_seconds)
      )) throw new Error("Choose a recorded-video observations.csv exported by Axion.");

      const timeline = new Map<number, Observation[]>();
      for (const row of data) {
        const entries = timeline.get(row.time_seconds) ?? [];
        entries.push(row);
        timeline.set(row.time_seconds, entries);
      }
      setFrames([...timeline.entries()].sort(([a], [b]) => a - b).map(([, rows]) => rows));
      setFilename(file.name);
      setIndex(0);
      setError("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not read the replay.");
    }
  }

  return <section id="replay" className="panel replay-panel">
    <div className="panel-heading">
      <div><span className="source-label recorded">Recorded video</span><h2>Observation replay</h2></div>
      <label className="file-control">
        <span>Open observations CSV</span>
        <input aria-label="Open observations CSV" type="file" accept=".csv,text/csv"
          onChange={(event) => { void load(event.currentTarget.files?.[0]); }} />
      </label>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {current.length ? <>
      <div className="timeline">
        <span>{filename}</span>
        <label htmlFor="replay-time">Video time <strong>{current[0].time_seconds} s</strong></label>
        <input id="replay-time" type="range" min="0" max={frames.length - 1} value={index}
          onChange={(event) => setIndex(event.currentTarget.valueAsNumber)} />
      </div>
      <div className="table-wrap"><table>
        <thead><tr><th>Approach</th><th>Vehicles</th><th>Est. queue</th><th>Est. lane wait</th></tr></thead>
        <tbody>{current.map((row, position) => <tr key={`${row.junction}-${row.approach}-${position}`}>
          <td>{label(row.approach)}</td><td>{row.vehicles}</td><td>{row.queued}</td>
          <td>{seconds(row.wait_seconds)}</td>
        </tr>)}</tbody>
      </table></div>
    </> : <p className="empty">Open an exported observation file to inspect queues frame by frame.</p>}
  </section>;
}
