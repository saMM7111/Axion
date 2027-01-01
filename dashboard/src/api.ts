export const directions = ["north", "east", "south", "west"] as const;
export type Direction = typeof directions[number];

export const controllerNames: Record<string, string> = {
  fixed: "Fixed time", actuated: "SUMO actuated", queue: "Queue-based", adaptive: "Adaptive",
};

export interface Observation {
  time_seconds: number;
  junction: string;
  approach: Direction;
  vehicles: number;
  queued: number;
  wait_seconds: number;
  source: string;
  quality: number;
}

export interface JunctionSnapshot {
  junction: string;
  signal_state: string;
  reason: string;
  observations: Observation[];
  signals?: Partial<Record<Direction, string>>;
  sensor?: SensorEvent | null;
}

export interface SensorEvent {
  time_seconds: number;
  junction: string;
  mode: "normal" | "degraded" | "fallback" | "recovering";
  reason: string;
}

interface Snapshot extends JunctionSnapshot {
  time_seconds: number;
  junctions?: JunctionSnapshot[];
}

export interface Experiment {
  controller: string;
  seed: number;
  duration_seconds: number;
  demand_scale?: number;
  scenario?: string;
  profile?: string;
  independent?: boolean;
  no_priority?: boolean;
  fault?: string;
  no_fallback?: boolean;
}

export interface Run {
  id: string;
  experiment: Experiment;
  status: "running" | "cancelling" | "completed" | "cancelled" | "failed";
  created_at: string;
  failure_reason: string | null;
  snapshot: Snapshot | null;
  result: {
    scenario: string;
    completed_trips: number;
    unfinished_trips: number;
    unable_to_enter: number;
    completed_mean_wait_seconds: number | null;
    completed_mean_travel_seconds: number | null;
    collision_vehicle_events: number;
    emergency_status?: string;
    emergency_travel_seconds?: number | null;
    emergency_priority?: boolean;
    sensor_events?: SensorEvent[];
  } | null;
}

export interface Decision {
  time_seconds: string;
  junction: string;
  phase: string;
  signal_state: string;
  expected_duration_seconds: string;
  reason: string;
}

export interface Scenario {
  id: string;
  junctions: string[];
  controllers: string[];
  profiles: string[];
  sensor_faults?: string[];
}

export interface Probe {
  status: "ok" | "starting" | "not_ready" | "unreachable";
  probe: string;
  checks?: Record<string, string>;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

export async function probe(path: string, name: string): Promise<Probe> {
  try {
    const response = await fetch(`/health/${path}`, { signal: AbortSignal.timeout(5000) });
    return await response.json() as Probe;
  } catch {
    return { probe: name, status: "unreachable" };
  }
}

export function isActive(run: Run): boolean {
  return run.status === "running" || run.status === "cancelling";
}

export function seconds(value: number | null | undefined): string {
  return value == null ? "—" : `${value.toFixed(1)} s`;
}

export function label(value: string): string {
  return value.replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase());
}
