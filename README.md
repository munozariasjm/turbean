# turbean Optimizer
## Turbo Beam Optimizer

This is the generalized implementation of the Turbo Beam Optimizer for tuning experiments.
Originally, it was designed to tune electrode voltages against a Faraday cup current in
our Spectroscopy experimental setup at [EMA Lab](https://www.garciaruizlab.com/) MIT: https://arxiv.org/abs/2610.30522.

Because of how robustly it handles noisy readouts and slow drifts, we share it for general experimental optimization.

Turbean tunes the setpoints of a live experimental apparatus to maximize or
minimize one measured quantity.

Each evaluation costs real time on the apparatus, so turbean:

- starts from the current operating point and searches locally inside a
  trust region (TuRBO) that grows and shrinks with success;
- models the objective with a Gaussian process and picks the next point by
  Thompson sampling, weighted against the time it takes to ramp there;
- waits for the readback to confirm each score and re-evaluates for handling source drift.

## Install

```
pip install -e .            # core
pip install -e ".[visa]"    # plus pyvisa, for GPIB/VISA instruments
```

## Agentic setup

A coding agent (Claude Code or Codex) can set turbean up for you. In the
folder where your setup should live, run:

```
turbean setup
```

This installs the `turbean-setup` skill into `.claude/skills/` and
`.agents/skills/` and starts whichever agent is on your PATH (choose one
with `--agent claude` or `--agent codex`). The agent asks whether there is
existing DAQ or control code it can read, then asks one question at a time
about the objective, the parameters and their limits, the readback and the
safety behavior. It writes `driver.py` and `turbean.toml` and verifies them
with `turbean check`, which reads from the apparatus but never writes to it.
Starting a run is left to you.

With `--no-launch`, `turbean setup` only installs the skill, for use with
any agent that reads Agent Skills. The skill itself is in
`agents/turbean-setup/`.

## Run

To verify the installation and run a basic optimization of mock data, use:

```
turbean run examples/simulation/turbean.toml --intent "first try"
```

To use from a browser instead:

```
turbean gui examples/simulation/turbean.toml
```

## Adapting it to an apparatus

1. Write a driver: a subclass of `turbean.Driver` that reads and writes
   setpoints, reads back delivered values, and takes objective samples.
2. Write a `turbean.toml` that names the driver, the parameters and their
   bounds, and how to measure.
3. Run `turbean check turbean.toml`. It connects, reads the setpoints, the
   readback and one measurement, and reports problems without writing
   anything.

`turbean setup` (above) does these steps with you.

`docs/config.md` describes every key and the driver contract. The
`examples/` directory holds working configurations:

| Example | Apparatus |
|---|---|
| `simulation` | Simulated Gaussian peak, no hardware. |
| `ema_buffercell` | WIENER MPOD crate over SNMP, picoammeter over GPIB. |
| `crema_sugui` | CAEN channels and picoammeter through the SUGUI control server. |

## Output

Every run writes a directory under `runs/` with the configuration, one
record per evaluation, the best point, and how the run ended. A later run
can learn from it with `--seed-from runs/<run_id>`.

## Tests

```
pip install -e ".[dev]"
pytest
```

## Contributing

We welcome contributions! Please follow these steps:

1. Fork the repository.
2. Create a new branch for your feature or bugfix.
3. Make your changes and add tests if applicable.
4. Submit a pull request describing your changes.

## Authors

EMA Lab, MIT
