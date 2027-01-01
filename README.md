# Axion

Axion tests traffic signal controllers in closed-loop SUMO simulations. The first
scenario is a four-way junction with north–south and east–west through traffic.
Fixed-time, SUMO actuated, queue-based and adaptive control use the same junction
geometry and demand settings.

## Start the dashboard with Docker Compose

Use Docker with the Compose plugin and Linux x86-64 containers. From a fresh
checkout, set distinct `DB_PASSWORD` and `DB_MIGRATION_PASSWORD` values in your
shell, then run:

```sh
docker compose up -d --build --wait app
```

Open the [dashboard](http://127.0.0.1:8000/), start a simulation, and open its
decisions once it completes. Compose starts PostgreSQL, applies the Liquibase
migration, and checks readiness before returning. `APP_PORT` changes the host
port. Both published ports bind to loopback. Use the same database passwords
when reusing the volumes. `docker compose down` stops the stack and keeps run
history and artifacts in named volumes.

## Run an experiment

Install Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/).
CI uses uv 0.10.4. The lock installs the SUMO 1.29.0 engine and TraCI 1.29.0
with the Python environment. Linux uses the 1.29.0.1 SUMO wheel packaging revision.
The lock covers Windows and Linux x86-64.

```sh
uv sync --locked
uv run --locked python -m axion --controller fixed --seed 42 --output results/fixed-42
uv run --locked python -m axion --controller all --seed 42 --output results/comparison-42
uv run --locked pytest
```

The simulation runs at one-second steps and writes the following to each new output
directory. Choose a different directory for each run.

- `run.json` identifies successful runs. It records the controller, seed, simulated
  duration, software version, collision events and completed, unfinished and
  unable-to-enter trip counts. Travel and wait averages describe completed trips.
- `traffic.csv` records vehicle counts, vehicles at or below 0.1 m/s, cumulative
  waiting time of vehicles currently in each inbound lane, 15-second arrival counts,
  observation source and freshness, and the junction's signal state. Signal characters
  are in SUMO link order, available in `network.net.xml`.
- `decisions.csv` records each phase change, its expected duration and the policy's reason.
  SUMO can extend an actuated green after recording its initial expected duration.
- `tripinfo.xml` records per-vehicle events, including vehicles still on the network
  or waiting to enter at the end.

The `all` option writes one directory per controller and emits `comparison.csv`
after checking that all four runs saw the same vehicle IDs and types. Seed 42
is a development smoke test. Reserve separate seeds for release evaluation.

### Compare four intersections

```sh
uv run --locked python -m axion --scenario grid --controller all --seed 42 --output results/grid-42
```

The grid has four signalized intersections with two-way links and eight through
routes. Cars, trucks and buses traverse two intersections on each route.
The runner saves the seeded vehicle IDs, types, routes and departure times in
`demand.rou.xml`. Controller comparisons verify that file is identical across runs.

Grid profiles are `balanced`, `light`, `morning_peak`, `evening_peak`, `surge`,
`obstruction`, `emergency` and `outage`. The surge raises demand from second 60 through 179. The
obstruction adds a bus that enters the northwest-to-northeast link at second
45 and stops in the lane for 150 seconds. The bus is excluded from regular trip metrics.

Adaptive grid control starts cycles with 0, 9, 9 and 18 second offsets for the
northwest, northeast, southwest and southeast intersections. It reduces green
allocation toward downstream lanes when occupancy exceeds 45%, within the
same minimum-green and clearance limits. Run grid adaptive control with
`--independent` to disable both features while holding departures fixed.
At startup, a junction with an offset records the remaining time of its initial
phase because its cycle begins before the simulation clock.

### Compare simulated ambulance priority

```sh
uv run --locked python -m axion --scenario grid --profile emergency --controller adaptive --seed 42 --seconds 300 --output results/emergency-on
uv run --locked python -m axion --scenario grid --profile emergency --controller adaptive --seed 42 --seconds 300 --no-priority --output results/emergency-off
```

NetworkX routes the ambulance across the north row using SUMO link travel times.
At the start of each cycle, adaptive control considers ambulances estimated to
reach that junction within 30 seconds. It serves the earliest eligible request,
keeps the configured green and clearance limits, and grants at most one cycle
per vehicle at each junction. Scheduled stops and saturated exits are ineligible.
Both runs use the same route and departure schedule. `run.json` separates
ambulance travel and wait from the other traffic metrics. The same comparison
is available in the dashboard under the Emergency profile.

### Compare sensor fallback

```sh
uv run --locked python -m axion --scenario grid --profile outage --fault missing --controller adaptive --seed 42 --seconds 240 --output results/outage-fallback
uv run --locked python -m axion --scenario grid --profile outage --fault missing --controller adaptive --seed 42 --seconds 240 --no-fallback --output results/outage-stale
```

The northwest sensor is disrupted from second 60 through 149. Choose `missing`,
`frozen`, `delayed`, `corrupt`, `low_quality` or `timeout`. The timeout profile
injects a missed controller deadline. The other faults degrade the sensor packet
fed to the custom controllers. SUMO fixed and actuated signals use their native
inputs. Reported traffic queues and trip outcomes use simulator ground truth.

The monitor enters fallback after three invalid samples or a missed deadline.
The next complete cycle uses a balanced split with normal clearances. Recovery
requires five consecutive fresh samples. With `--no-fallback`, the policy uses
the last trusted sample while health monitoring continues. The dashboard shows
sensor state for the affected junction and records the transition times in Run
incidents. The same timeline is in `run.json` under `sensor_events`.

## Custom signal policies

Both policies allocate 70 seconds of green per cycle across the two directions.
Each green lasts 15–55 seconds and is followed by four seconds of yellow and two
seconds of all-red. The maximum interval between greens for either direction is
67 seconds. Queue control allocates green in proportion to the previous cycle's
observed queues. Adaptive control also scores lane wait, arrivals and any priority
demand. It blends its calculated split with 35% of the prior allocation.

## Run the local API

```sh
uv sync --locked --extra server
uv run --locked --extra server python -m axion.api
```

Open the [local API documentation](http://127.0.0.1:8000/docs). The API accepts
one simulation at a time. Its run directory holds status, results and the existing
SUMO output files. Run one API process per directory.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/scenarios` | List supported scenarios and controllers. |
| `POST /api/runs` | Start a run with `scenario`, `controller`, `seed`, `duration_seconds` and `demand_scale`. Grid options include `profile` and `independent`, `no_priority` for emergency, and `fault` and `no_fallback` for outage. |
| `GET /api/runs` | Show the 50 most recent runs. |
| `GET /api/runs/{id}` | Read run status, latest simulator snapshot and completed result. |
| `POST /api/runs/{id}/cancel` | Stop an active run at a simulation step boundary. |
| `GET /api/runs/{id}/decisions` | Read signal changes and timing decisions after completion. |
| `WS /api/runs/{id}/stream` | Subscribe to the latest state and snapshots until the run ends. |

Operational endpoints are `/health/startup`, `/health/ready`, `/health/live`
and `/metrics`. A busy worker returns HTTP 503 to a new run request. Clients
can reconnect to a stream using the same run ID.
Grid snapshots include per-intersection queues, signal states and decision text
in `snapshot.junctions`. Single-junction responses and historical results retain
their original fields.

All server settings below are optional, non-sensitive environment variables.
The service reads them at startup. Restart the process after changing one.

| Setting | Default | Values |
| --- | --- | --- |
| `APP_HOST` | `127.0.0.1` | Use `localhost` or `127.0.0.1` for local runs. Compose binds to `0.0.0.0` inside the container and publishes only to loopback. |
| `APP_PORT` | `8000` | Port from 1 to 65535. |
| `AXION_RUN_DIR` | `results/api` | Writable path to the local run history. |
| `APP_COMMIT` | `local` | Build revision reported in the metrics. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Unset | Full HTTP(S) OTLP trace endpoint, for example `http://127.0.0.1:4318/v1/traces`. |

Set the trace endpoint to export API requests, WebSocket sessions, simulation runs
and PostgreSQL operations. JSON logs within a span carry `traceId` and `spanId`.
Trace export is off by default. Trace attributes omit request payloads and
database connection details.

During shutdown, the API gives the active run a brief window to finish before
requesting cancellation. It times out unresponsive TraCI commands and kills a
SUMO child that does not exit. See `sumo.log` in the run output for simulator
diagnostics.

### Use PostgreSQL for run history

The default API uses local files. To use PostgreSQL, start the Compose database
and run the Liquibase service once before starting the API. Set the runtime and
migration passwords in your shell from your local secret source. Use the same
values when reusing the database volume.

```sh
export DB_HOST=127.0.0.1 DB_PORT=5432 DB_NAME=axion DB_USER=axion_app
docker compose up -d --wait database
docker compose run --rm migrate validate
docker compose run --rm migrate update
uv run --locked --extra server python -m axion.api
```

Compose creates distinct migration and runtime roles on a fresh volume. Liquibase
owns application schema changes. The API stores results, signal decisions and
per-lane observations transactionally. Raw SUMO artifacts stay in `AXION_RUN_DIR`.
Use one API process per database and keep its artifact directory available across restarts.
Existing file-backed history remains accessible by running with the database
variables unset.

| Setting | Source and use |
| --- | --- |
| `DB_HOST` | Required PostgreSQL host for database mode. Use `127.0.0.1` with local Compose. |
| `DB_PORT` | Optional TCP port from 1 to 65535. Defaults to 5432. |
| `DB_NAME` | Required database name for the API. Compose defaults to `axion`. |
| `DB_USER` | Required runtime account for the API. Compose defaults to `axion_app`. |
| `DB_PASSWORD` | Required runtime secret supplied to the API and local database bootstrap. |
| `DB_MIGRATION_USER` | Compose migration account. Defaults to `axion_owner`. |
| `DB_MIGRATION_PASSWORD` | Required migration secret for Compose. The API only uses the runtime secret. |

Configuration is read at startup. All values except the passwords are
non-sensitive. Apply schema corrections with new changesets. The grid migration
adds junction and lane records. Run Liquibase before upgrading the API and retain
the added records if rolling back the application.

## Open the dashboard

Install Node.js 24 and build the React client before starting the API.

```sh
npm --prefix dashboard ci
npm --prefix dashboard run build
uv sync --locked --extra server
uv run --locked --extra server python -m axion.api
```

Open the [Axion dashboard](http://127.0.0.1:8000/). Choose the 2×2 grid in the
Simulation lab to select a traffic profile and see four sets of live queues,
signals and decision reasons. After a run, use the junction filter to review
its signal history. Match scenario, profile, seed, duration and demand when
comparing mean wait. Recorded replay opens an exported `observations.csv` in
the browser and displays it separately.

For development, run `npm --prefix dashboard run dev` with the API running. Vite
proxies requests and WebSockets to the local API port set by `APP_PORT`.

## Inspect recorded video

Install the optional vision dependencies and place the model and video under
`.tools/vision-assets/`. Axion verifies the model's SHA-256 before loading it.
The sample below uses the [official YOLOX-Tiny 0.1.1rc0 ONNX model](https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx)
and the [480p Wikimedia transcode](https://upload.wikimedia.org/wikipedia/commons/transcoded/7/70/Street_traffic.webm/Street_traffic.webm.480p.vp9.webm)
of [Street traffic](https://commons.wikimedia.org/wiki/File:Street_traffic.webm) by Editor
under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).

```sh
uv sync --locked --extra vision
uv run --locked --extra vision python -m axion.vision --video .tools/vision-assets/street-traffic-480p.webm --model .tools/vision-assets/yolox_tiny.onnx --output results/video-smoke
```

The command requires local paths for `--video` and `--model` and a new directory
for `--output`. It processes up to 30 frames by default. Use `--frames` for another
positive limit and `--confidence` for a score threshold above 0 and at most 1.
The default confidence threshold is 0.25.

`detections.csv` contains per-frame vehicle classes, confidence and pixel coordinates.
`vision.json` records the model, OpenCV version and processing rate. Its class counts
sum detections across frames. Source footage and model binaries stay outside Git.

### Track vehicles and count crossings

Add `--track-line X1 Y1 X2 Y2` to enable ByteTrack. Coordinates run from 0 to 1,
with the origin at the top left. This sample counts crossings of a vertical
segment near the center of the licensed street clip.

```sh
uv run --locked --extra vision python -m axion.vision --video .tools/vision-assets/street-traffic-480p.webm --model .tools/vision-assets/yolox_tiny.onnx --output results/video-tracked --frames 300 --track-line 0.5 0.25 0.5 0.94
```

- `tracks.csv` contains confirmed track IDs and bounding boxes. IDs are local to
  one run. The tracker associates low-confidence vehicle detections above 0.10
  to recover existing tracks and starts new IDs at 0.35. `--confidence` still
  filters `detections.csv`. [ByteTrack package](https://pypi.org/project/cjm-byte-track/0.0.6/)
- `crossings.csv` records one event per track ID when its box bottom center crosses
  the finite segment. A two-pixel deadband absorbs jitter. With the downward line
  above, `positive_to_negative` means left to right.
- `tracks.png` draws the count line, boxes and IDs for one frame on a blank
  background. It contains no source pixels.

### Replay queue observations

Pass a completed tracking run and a camera calibration to the replay command.
The included calibration matches the licensed Street traffic sample.

```sh
uv run --locked --extra vision python -m axion.replay --run results/video-tracked --calibration scenarios/video/street_traffic.json --output results/video-replay
```

The calibration defines a junction and one or more lane polygons, with a cardinal
approach, stop line and travel direction for each lane. Polygons and stop lines
use image coordinates from 0 to 1. The travel vector determines which side of the
stop line is upstream. Replay assigns a vehicle using the center of its bottom
box edge, and skips points that belong to more than one polygon.

The command writes `observations.csv` to a new directory with one sample per second
per approach. The rows use the same observation fields as the SUMO controller and
carry the `recorded_video` source. By default, a vehicle must remain within a
normalized radius of 0.01 for 1 second to count as queued. Gaps longer than
0.5 seconds reset that wait estimate. Per-approach quality is the mean detection
confidence of the vehicles in the sample, or zero when no tracks contribute.

### Score the labeled clip

The held-out labels cover a crossing window from 15 seconds up to 18 seconds
and four south-approach queue snapshots. The crossing uses vehicle box bottom
centers along the line from `(0.5, 0.7)` to `(0.5, 1)`. For the queue labels,
the reviewer counted visible vehicles upstream of the stop line that stayed
stopped over the preceding second.

```sh
uv run --locked --extra vision python -m axion.vision --video .tools/vision-assets/street-traffic-480p.webm --model .tools/vision-assets/yolox_tiny.onnx --output results/street-eval-tracks --frames 601 --track-line 0.5 0.7 0.5 1
uv run --locked --extra vision python -m axion.replay --run results/street-eval-tracks --calibration scenarios/video/street_traffic.json --output results/street-eval-replay
uv run --locked python -m axion.vision_eval --run results/street-eval-tracks --observations results/street-eval-replay/observations.csv --labels scenarios/video/street_traffic_labels.json
```

The evaluator checks the clip hash and counting line. It prints the absolute
crossing count error, per-sample queue estimates, queue mean absolute error and
the tracking run's measured processing rate. These labels cover one camera and
one short crossing window.

## Experiment options

All options are local and non-sensitive. Axion reads them once at launch.

| Option | Default | Values |
| --- | --- | --- |
| `--controller` | `fixed` | `fixed`, `actuated`, `queue`, `adaptive` or `all` |
| `--seed` | `42` | Integer from 0 through 2147483647 |
| `--seconds` | `1800` | Integer from 1 through 1800 |
| `--demand-scale` | `1` | Multiplier from 0.25 to 3 for each arrival probability |
| `--output` | Required | Path to a new directory |

See the [implementation plan](AXION_IMPLEMENTATION_PLAN.md) for later milestones and
the release checklist. All results are simulated.
