# Axion implementation plan

**December 22, 2026 through January 5, 2027 (IST)**

Start with Phase 1 and advance as its exit checks pass.

Estimated effort is 145 hours across 15 steps. Each step can span multiple work sessions. Aim for the MVP in Phase 4, freeze features in Phase 5 and verify the release in Phase 6. Measure simulation runtime early to plan overnight batches.

## Delivery checkpoints

| Target | Checkpoint |
|---|---|
| Dec 22–24 | Lock dependencies, verify the two SUMO baselines and test the queue-based and adaptive policies. |
| Dec 25–27 | Run all four controllers, then smoke-test a licensed clip and add labeled video replay. |
| Dec 28–31 | Integrate the API, PostgreSQL and dashboard. Verify the MVP from a clean checkout. |
| Jan 1–3 | Add four-junction coordination, simulated emergency priority and sensor fallback. Freeze evaluation inputs. |
| Jan 4–5 | Run the benchmark, verify Compose and package the evidence and demo. Record incomplete release gates. |

Resume at 10 p.m. IST in the local workspace. Commit and push verified units of work as they become ready. If implementation or experiment time slips, preserve P0 and P1 priority and report how much of the benchmark actually ran.

### December 23 · Four-controller pilot

The 30-minute, single-junction run used development seed 42 and SUMO 1.29.0.
All four controllers received the same 925 requested departures at matching times.
Every custom phase transition followed the configured order and timing bounds.
SUMO recorded zero collision vehicle events in all four runs.

| Controller | Completed | Unfinished | Mean wait per completed trip |
|---|---:|---:|---:|
| Fixed | 887 | 38 | 14.83 s |
| SUMO actuated | 899 | 26 | 9.23 s |
| Queue | 891 | 34 | 16.91 s |
| Adaptive | 886 | 39 | 14.45 s |

The four runs took about 11 seconds on the development machine. Actuated control
had the lowest mean wait in this pilot. The release benchmark still needs separate
evaluation seeds, scenarios and the four-junction network.

The CPU video smoke test decoded 30 frames of the licensed Street traffic sample
and produced 253 per-frame detections at a 0.25 threshold. On the development
machine (AMD Ryzen 9 5900HX), processing ran at about 44.5 FPS with OpenCV 5.1.0
and YOLOX-Tiny 0.1.1rc0. The fixture and reproducible command are in the
[README](README.md#inspect-recorded-video).

### December 24 · Tracked video pilot

ByteTrack linked vehicle detections across 300 frames of the licensed Street
traffic fixture. It produced 17 confirmed IDs and one bus-class line crossing
at about 43 processing FPS on the development machine. The tracking export
includes a sample diagram with no source pixels. Automated checks cover
low-confidence association, repeat crossings and the finite line boundary.

### December 25 · Camera observation replay

The Street traffic calibration replays the first 300 tracked frames as 20 observations
across two approaches. The largest estimated queue was one vehicle per approach.
Replay uses the shared observation schema and records source, freshness and detection
confidence.

The held-out review used one crossing window and four south-approach queue
snapshots. The tracker found the one labeled crossing. Queue estimates were
0, 0, 1 and 0 vehicles against two visible stopped vehicles in each snapshot.
Mean absolute queue error was 1.75 vehicles. The 601-frame run processed about
32.7 FPS on the development machine. The sample is too small to support a
general accuracy claim. FastAPI run controls and persistence are next.

### December 26 · Local simulation API

FastAPI now starts and cancels SUMO runs, streams snapshots over WebSockets,
and exposes decisions, results and restart-safe local history. The API includes
readiness, startup and liveness probes, JSON request logs and Prometheus metrics.
Step 7 still needs PostgreSQL with Liquibase, exported traces and verification
of shutdown under simulator or dependency stalls.

### December 27 · PostgreSQL run persistence

Liquibase validated and applied the initial seven-table schema with a separate
migration account. A repeat update applied no changes. The API persisted a
120-second SUMO run with 480 lane observations and recovered its result and
decisions in a fresh API process. File-backed runs still work without database
configuration. Exported traces, stalled shutdown verification and the dashboard
remain open.

### December 28 · Traffic dashboard

The React dashboard runs simulations through FastAPI and displays the latest
WebSocket queues, signal states and decisions. The lab supports demand changes,
and the analysis chart compares runs with matched inputs. Recorded-video
observations can be opened and scrubbed independently in the browser. System
probes, failed runs and completed results are visible. Browser verification
covered a demand-scaled run, result recovery after reload and mobile replay.
The 18-second recording is in `results/dashboard-demo-20261228/axion-dashboard.webm`
on the development machine. The public release walkthrough remains open.

### December 29 · Traces and simulator shutdown

The API can export OTLP spans for requests, WebSocket sessions, simulations and
PostgreSQL operations. A loopback collector verified trace propagation from a
submitted request into the SUMO worker. A stalled TraCI test verified that the
unresponsive child exits, and an API restart test verified that cancellation
survives shutdown. The local Docker Compose release and four-junction scenarios
remain open.

### December 30 · Reproduce the MVP with Docker Compose

Compose now builds and starts the dashboard, API, PostgreSQL and Liquibase from
a clean source tree. The API runs as a non-root user and publishes only to
loopback. Both browser smoke tests passed against the running stack. Replacing
the app container preserved the completed run, signal decisions and SUMO
artifacts. Next, extend the simulation to four intersections.

### December 30 · Four-junction pilot

The headless runner now compares all four controllers on a 2×2 grid with cars,
trucks and buses. In a 30-minute run at development seed 42, each controller
received 1,647 vehicle IDs and SUMO reported zero collision vehicle events.
Actuated control had the lowest mean wait per completed trip at 19.53 seconds.
Queue control averaged 51.68 seconds and left six vehicles unable to enter.
Junctions ran independently. Add downstream coordination and matched-demand
stress scenarios next, then surface the grid in the API and dashboard.

### December 31 run · Grid coordination and stress profiles

The grid supports six profiles and writes one explicit departure schedule per
run. Comparisons verified identical schedules for all four controllers under
both surge and obstruction. At development seed 42, the 360-second obstruction
test reduced the northwest east–west green target by six seconds when downstream
occupancy reached 54%. Coordinated adaptive control completed 341 regular trips
with 38.21 seconds of mean wait. Independent adaptive control completed 340 with
38.45 seconds. Coordinated control left 14 trips unable to enter versus 11 with
independent control. Both runs recorded zero collision vehicle events. This
single-seed test verifies the policy reacts to congestion.

The API and dashboard now run the grid and show its four intersections. A grid
run stored in PostgreSQL recovered its snapshot and decisions after an API
restart. Liquibase upgraded the single-junction schema and a second update
applied no changes. The Compose browser test exercised the grid, its junction
filter and reload. Simulated emergency priority and sensor fallback are next.

### January 1 · Simulated ambulance priority

Adaptive control granted one bounded priority cycle at each of the two junctions
on the simulated ambulance route, then resumed its normal policy. In a
300-second check at development seed 42, priority reduced ambulance travel from
90 to 57 seconds. Regular traffic mean wait rose from 23.12 to 25.92 seconds,
and completed regular trips fell from 202 to 196. SUMO actuated control recorded
46 seconds of ambulance travel under the same demand. The runs used identical
departure schedules and SUMO recorded zero collision vehicle events. This is a
single-seed check. The release benchmark and sensor fallback remain open.

### January 1 run · Sensor outage and recovery

The simulated northwest camera now reports degraded, fallback and recovering
states before returning to normal. Missing, frozen, delayed, corrupt and
low-confidence data and a simulated controller timeout are covered by tests.
The dashboard shows state changes and retains the incident timeline after reload.

In a matched 240-second run at development seed 42, Axion detected the missing
reading on the first faulty tick. The fallback plan started at second 82, the
next full cycle, and valid readings restored normal mode at second 154. Mean
wait was 20.33 seconds with fallback and 21.25 seconds using the last trusted
sample. Completed trips were 148 and 145, respectively. This pair is a smoke
test. All four controllers ran all eight profiles at this seed, with zero
collision vehicle events across the 32 runs.

### January 1 run · Full-length pilot

At development seed 42 and the default demand multiplier, all 32
controller/profile pairs completed 1,800 simulated seconds in about 83 seconds
on the development machine. Each comparison used identical departures. The
audit checked the phase order and timing of the custom policies, matched 921,600
lane observations against the recorded signal decisions, and found zero
conflicting green states or collision vehicle events. Pilot outputs are saved
locally under `results/20270101-full-pilot/`.

The release matrix uses seeds 1001 through 1010 at the default demand multiplier.
Score the whole 1,800-second run so the scheduled emergency and outage events
are included. Use the missing sensor variant for the matrix and exercise the
other fault variants in focused checks. The next step is a resumable benchmark
runner and paired reporting. The pilot took about 1.4 minutes, which projects
roughly 14 minutes of simulator runtime for the matrix on this machine.

## Scope and finish line

Keep the original architecture, priorities and stack. Build one modular Python application and a React/TypeScript client. Use SUMO and TraCI for closed-loop experiments. Use recorded video to evaluate perception separately. Never present a replay as proof that changing signals affected real traffic.

| Priority | Scope | Acceptance criteria |
|---|---|---|
| P0 | Fixed, actuated, queue-based and custom adaptive control, video detection and tracking, simulation, backend and dashboard | Run a complete experiment, replay video observations and inspect controller comparisons from a clean checkout |
| P1 | Four coordinated intersections, emergency green corridor, camera failure recovery, explainable decisions | Demonstrate all four in the simulation with automated tests and recorded evidence |
| P2 | Violation detection, emissions estimates, congestion forecasting | Retain as optional extensions after P0 and P1 pass, as in the original roadmap |
| Stretch | Reinforcement learning | Keep as a later experiment using the same benchmark suite |

The release is a locally runnable, containerized portfolio project. Production Kubernetes rollout and live signal integration are outside this release. Preserve the production requirements in STANDARD.md as release gates before any production deployment.

## Phase 1 · Foundations and baseline · 20 hours

| Step | Implementation | Exit check |
|---|---|---|
| 1 | Set up Git working tree, Python, uv, pytest, SUMO, TraCI and CI. Record tool versions. Create a four-way junction with routes and a fixed signal program. Smoke-test a licensed video clip and pretrained model on available hardware. | Run 30 simulated minutes from a script. Save a seed, run configuration and CSV. Confirm the video can be decoded and inference runs. |
| 2 | Implement fixed-time and SUMO actuated baselines. Define common traffic observations and controller decisions. Collect lane queues, wait, travel time, stops, completed trips and unmet demand. | Repeat a fixed-seed run and compare results. Time a headless pilot and estimate the overnight batch duration. |

Use a single observation contract with simulation time, junction, approach, queue, count, wait, source, freshness and quality. Record controller mode, selected phase, timing and reason for each decision. Keep simulator ground truth separate from the observations available to the controller.

## Phase 2 · Optimization engine · 20 hours

| Step | Implementation | Exit check |
|---|---|---|
| 3 | Implement proportional queue allocation and the weighted adaptive policy using normalized queues, waiting time, arrival demand and priority. Validate timing budgets. Enforce minimum and maximum green, yellow, all-red, maximum red and valid phase order. | Test empty, balanced, overloaded and low-volume approaches, zero demand, infeasible budgets and illegal transitions. |
| 4 | Add smoothing, redistribution of unused green time and human-readable decision reasons. Build the experiment runner and comparison report. Separate tuning seeds from evaluation seeds. | Run all four controllers on identical demand. Inspect traces for starvation, oscillation and conflicting phases. Save the first comparison table. |

**Gate A.** Fix invalid transitions before expanding to multiple junctions. Record regressions even if the custom controller loses to the baseline.

## Phase 3 · Computer vision · 20 hours

| Step | Implementation | Exit check |
|---|---|---|
| 5 | Connect OpenCV, a pretrained YOLO detector and ByteTrack. Track supported classes, draw IDs and count unique crossings. Record model version, hardware, video provenance and usage permissions. | Export an annotated sample and per-class counts. Verify repeated frames do not double-count vehicles. |
| 6 | Configure lane polygons, stop lines, direction and stationary-track rules. Estimate queues and waiting time. Add timestamps and quality checks. Label a small held-out sample manually. | Compare crossing counts and queues against labels. Report sample size, count error, queue mean absolute error and FPS. Replay observations through the same interface used by SUMO. |

Avoid storing identifiable plates or faces. Use footage cleared for sharing or anonymize the public demo. For closed-loop outage tests, degrade the simulated observations while keeping independent ground truth for scoring.

## Phase 4 · Backend and command center · 20 hours

| Step | Implementation | Exit check |
|---|---|---|
| 7 | Build FastAPI run controls, scenario configuration, history, decisions, results and WebSocket snapshots. Add PostgreSQL with Liquibase changesets for junctions, lanes, runs, observations, decisions, incidents and results. Wire health probes, structured logs, traces and metrics. | Migrate a fresh database, start and stop a run, reconnect a client, retrieve persisted results and test invalid input. |
| 8 | Build React/TypeScript views for overview, intersection detail, simulation lab, analytics, incidents and health. Use ECharts for comparisons and MapLibre for the network where geographic data is available. Connect live state and video replay. | Start a simulation from the UI, see live queues and signal reasons, change demand, inspect a completed run and reconnect after interruption. |

**Gate B · MVP.** Save a working version and a short screen recording. The dashboard must label simulated data and recorded footage separately. Display measured results only.

## Phase 5 · Differentiating features · 30 hours

| Step | Implementation | Exit check |
|---|---|---|
| 9 | Expand to a 2×2 network. Add mixed vehicle types, downstream queue pressure, spillback prevention and green-wave offsets. Support lane closures and demand surges. | Compare independent and coordinated operation under the same demand. Show a congested downstream link changing a decision. |
| 10 | Add simulated emergency IDs, NetworkX shortest-time routing, arrival estimates, priority windows, expiry and return to normal control. | Replay the same ambulance trip with priority off and on. Test competing requests, blocked routes and stopped vehicles. Report impact on other traffic. |
| 11 | Implement normal, degraded, fallback and recovering modes. Inject frozen, missing, delayed, corrupt and low-quality observations plus controller timeouts. Show incidents and recovery in the UI. | Disable and restore a sensor in the demo. Verify bounded fallback, stable recovery and valid phase transitions. Smoke-test every scenario and freeze features. |

**Gate C.** Freeze the controller version, network, scenario definitions, timing limits and evaluation seeds. Only correctness fixes after this gate. Rerun affected comparisons if behavior changes.

## Phase 6 · Evidence and delivery · 35 hours

| Step | Implementation | Exit check |
|---|---|---|
| 12 | Run a one-seed pilot across all 32 controller/scenario pairs. Validate results, then launch the full headless matrix. Save individual results so interrupted batches can resume. Build Docker images and Compose startup while experiments run. | Confirm each run records version, seed, controller, scenario, metrics, errors and completion status. Estimate the remaining batch runtime from the pilot. |
| 13 | Complete the 320-run matrix. Investigate missing runs and anomalies. Generate paired comparisons, variability, confidence intervals and plots. Finish failure, latency, restart and shutdown tests. | Verify 320 distinct valid results, no duplicate retries and no silent exclusions. Document exceptions, regressions and hardware limits. |
| 14 | Freeze the release candidate. Test a fresh checkout, container startup, schema migration, model setup and demo. Finish README, architecture, algorithms, benchmark report and troubleshooting. Record a 90-second walkthrough and draft three resume bullets. | A second local directory can reproduce setup and a sample run using only the documentation. Save a working demo recording and the benchmark data. |
| 15 | Reserve 2 hours for blocking fixes, 2 hours for final verification and 1 hour for packaging. Run the checklist below. Prepare the versioned local release and evidence bundle. | Mark complete only after the required checks pass. Document any open gaps and remove unsupported resume claims. |

### Benchmark protocol

- Run fixed-time, SUMO actuated, queue-based and coordinated adaptive controllers against light, balanced, morning peak, evening peak, surge, emergency, obstruction and outage scenarios. Use ten matched seeds per combination. The pilot is separate from the 320 final runs.
- Hold routes, demand, warm-up, scoring window and end conditions constant for each matched comparison. Define sensor access and fault exposure for each controller. Report which baselines are unaffected by the injected fault.
- Include unfinished trips, vehicles unable to enter, throughput, travel time, stops, mean and p95 wait, worst approach and maximum queue. Record emergency travel time, delay to other vehicles and recovery time separately.
- Compute paired differences by seed and scenario. Report uncertainty and raw values alongside percentages. Avoid percentage comparisons when the baseline is zero.
- Add focused on/off comparisons for coordination, emergency priority and fallback outside the 320 runs. Keep perception accuracy separate from simulated controller performance.
- Retain the original targets as hypotheses. Aim for 15–25% lower wait and 5–15% higher throughput versus fixed-time, 20% lower emergency travel time, 90% counting accuracy under a documented definition, p95 decision latency below 100 ms and outage detection below 5 seconds. Require zero invalid simulated signal transitions. Report actual results even when targets are missed.

### Engineering checks throughout the sprint

- Commit pyproject.toml and uv.lock together. Lock frontend dependencies, simulator and model versions. Run pytest, frontend checks, dependency drift and vulnerability checks in CI.
- Load typed immutable configuration once, document settings, validate critical values and inject secrets externally. Test missing and invalid settings.
- Use correlated JSON logs without sensitive payloads. Document and test Prometheus process, HTTP, WebSocket, dependency and controller metrics with bounded labels at /metrics. Verify startup, readiness and liveness at /health/startup, /health/ready and /health/live.
- Use Liquibase exclusively for schema changes. Validate checksums, fresh installs, supported upgrades, startup and recovery. Test draining, rejected new work, clean WebSocket closure and bounded cleanup.
- Use versioned non-root container images. For future production rollout, verify resource limits, probe configuration, termination grace periods, Helm lint and rendering, immutable CI publication and GitOps promotion. Record any standards gap with risk, owner, expiry and remediation.

### Working through the plan

End each session with a checkpoint and record the next step. Keep time for tests, documentation and unexpected issues. Prioritize P0 and P1 before optional extensions and retain the full benchmark.

### Release checklist

- [x] Clean checkout starts through documented Docker Compose instructions.
- [x] Four controllers, four junctions, eight scenarios and video replay work.
- [ ] Emergency priority, sensor failure, recovery and decision explanations are demonstrated.
- [ ] Automated tests, migrations, health checks and clean shutdown pass.
- [ ] Reproducible benchmark data, scripts, plots and limitations are included.
- [ ] README, architecture diagram, algorithm notes and 90-second demo are complete.
- [ ] Three resume bullets cite verified results and distinguish simulation from real-world observations.
- [ ] Versioned local release is ready. No credentials or private footage are included.
