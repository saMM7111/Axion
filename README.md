# Axion

Axion tests traffic signal controllers in closed-loop SUMO simulations. The first
scenario is a four-way junction with north–south and east–west through traffic.
Fixed-time and SUMO actuated control use the same junction geometry and demand settings.

## Run an experiment

Install Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/).
CI uses uv 0.10.4. The dependency lock pins SUMO and TraCI to 1.29.0 and installs
the SUMO binaries with the Python environment. The bundled simulator supports
Windows x86-64 and Linux x86-64 among other platforms.

```sh
uv sync --locked
uv run --locked python -m axion --controller fixed --seed 42 --output results/fixed-42
uv run --locked python -m axion --controller actuated --seed 42 --output results/actuated-42
uv run --locked pytest
```

The simulation runs at one-second steps and writes the following to each new output
directory. Choose a different directory for each run.

- `run.json` identifies successful runs. It records the controller, seed, simulated
  duration, software version, collision events and completed, unfinished and
  unable-to-enter trip counts. Travel and wait averages describe completed trips.
- `traffic.csv` records vehicle counts, vehicles at or below 0.1 m/s, cumulative
  waiting time of vehicles currently in each inbound lane and the junction's signal
  state. Signal characters are in SUMO link order, available in `network.net.xml`.
- `tripinfo.xml` records per-vehicle events, including vehicles still on the network
  or waiting to enter at the end.

## Experiment options

All options are local and non-sensitive. Axion reads them once at launch.

| Option | Default | Values |
| --- | --- | --- |
| `--controller` | `fixed` | `fixed` or `actuated` |
| `--seed` | `42` | Integer from 0 through 2147483647 |
| `--seconds` | `1800` | Integer from 1 through 1800 |
| `--output` | Required | Path to a new directory |

See the [implementation plan](AXION_IMPLEMENTATION_PLAN.md) for later milestones and
the release checklist. All results are simulated.
