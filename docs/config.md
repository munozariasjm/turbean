# Configuration

A turbean run is described by one TOML file. Everything a facility needs to
change lives here; the core is never edited. Keys marked *required* have no
default. Every other key can be left out.

## How one evaluation works

1. Check the apparatus: `driver.check()`, and every commanded setpoint
   still equal to what turbean last wrote.
2. Write the setpoints that changed.
3. Wait for the predicted ramp time, `max(|Δsetpoint| / rate_per_s)`.
4. Every `settle.poll_s`, repeat the check of step 1 and read the readback,
   until every parameter is within `settle.tolerance` of its setpoint, or
   fail after `settle.timeout_s`. A driver without readback skips the
   readback.
5. Wait `settle.dwell_s`.
6. Take `objective.samples` raw samples, repeat the check of step 1, and
   reduce the samples to one value with `objective.aggregate`.

The predicted duration of steps 3 to 6 is the cost the optimizer weighs
against expected improvement.

## `[run]`

| Key | Default | Meaning |
|---|---|---|
| `evaluations` | 30 | Evaluation budget, initial design included. |
| `initial_points` | 6 | Start point plus Sobol points inside the initial trust region. Forced to 1 when seeding from a previous run. |
| `seed` | 0 | Random seed for the design, candidates and Thompson samples. |
| `output_dir` | `"runs"` | Where run directories are written, relative to the config file. |

## `[driver]`

| Key | Default | Meaning |
|---|---|---|
| `target` | *required* | `file.py:Class` relative to the config file, or `package.module:Class`. |
| `options` | `{}` | Table passed to the driver's constructor as keyword arguments. Its contents belong to the driver. |

The driver is the only code a facility writes. It implements:

| Method | Contract |
|---|---|
| `connect()` / `disconnect()` | Acquire and release the apparatus. |
| `read_setpoints(ids)` | Commanded value per parameter id. |
| `write_setpoints(setpoints)` | Command new values. Returns immediately. |
| `read_readback(ids)` | Delivered value per parameter id, or `None` if the apparatus has no readback. A value that is not fresh yet is reported as `nan`. |
| `measure(n)` | `n` raw objective samples, paced by the driver. |
| `check(ids)` | Raise `turbean.Intervention` if someone else changed the apparatus, `turbean.Fault` if it is unhealthy. |
| `now()` / `sleep(seconds)` | The clock. Defaults to wall time; a simulation can replace it. |

Reads and `check` are retried (see `[safety]`); writes never are. Any
other exception a driver raises counts as a fault.

## `[objective]`

| Key | Default | Meaning |
|---|---|---|
| `direction` | `"maximize"` | `"maximize"` or `"minimize"`. |
| `unit` | `""` | Label for records and plots. The core rescales internally, so any unit works. |
| `samples` | *required* | Raw samples per evaluation. |
| `sample_interval_s` | *required* | Time per sample, used for the cost model. |
| `aggregate` | `"mean"` | `"mean"` or `"ema"`. |
| `ema_alpha` | 0.25 | EMA weight per sample. For a time constant `tau_s`, use `sample_interval_s / tau_s`. |

## `[settle]`

| Key | Default | Meaning |
|---|---|---|
| `tolerance` | *required* | Largest accepted gap between readback and setpoint. |
| `timeout_s` | 30 | Readback polling limit before the evaluation fails. |
| `poll_s` | 0.5 | Readback polling period. |
| `dwell_s` | 0 | Extra wait after the readback confirms. |

## `[optimizer]`

| Key | Default | Meaning |
|---|---|---|
| `cost_alpha` | 0.5 | Exponent on predicted evaluation time in the acquisition. 0 ignores cost. |
| `length_init` | 0.25 | Initial trust-region side, as a fraction of each parameter's range. |
| `length_min` | 0.0078125 | Below this the trust region restarts at `length_init`. |
| `length_max` | 1.6 | Upper limit on the side. |
| `success_tolerance` | 3 | Consecutive improvements that double the side. |
| `failure_tolerance` | `max(4, d)` | Consecutive misses that halve the side. |

## `[safety]`

| Key | Default | Meaning |
|---|---|---|
| `restore` | `"best"` | Setpoints left at the end: `"best"`, `"initial"` or `"leave"`. |
| `restore_on_fault` | false | Also restore after a fault. Never applies after an intervention. |
| `retries` | 2 | Retries for a failed read before it counts as a fault. Writes are never retried. |
| `retry_backoff_s` | 0.5 | Wait before retry *k* is `k * retry_backoff_s`. |
| `setpoint_tolerance` | *required* | A commanded value that drifts further than this from what turbean wrote is an intervention. |
| `preflight` | true | Before the first write: `check()`, readback within `settle.tolerance`, objective above `objective_floor`. |
| `objective_floor` | none | Smallest aggregated objective that counts as a live signal. Without it the preflight skips that check. |
| `collapse_fraction` | none | Stop when the last `collapse_samples` raw samples all fall below this fraction of the first evaluation's value. Meant for a positive signal that can vanish, such as a beam current. |
| `collapse_samples` | 20 | See `collapse_fraction`. |

## `[[parameters]]`

One table per parameter. The optimizer touches only the parameters listed.

| Key | Default | Meaning |
|---|---|---|
| `id` | *required* | Identifier the driver understands. |
| `name` | `id` | Display name. |
| `lower`, `upper` | *required* | Search bounds. |
| `rate_per_s` | *required* | Ramp rate, used for settle time and cost. |
| `start` | read from apparatus | Value written before the run starts. |
| `pinned` | false | Held at `start` for the whole run and excluded from the search. |

## Command line

```
turbean run path/to/turbean.toml --intent "why this run"
turbean run path/to/turbean.toml --seed-from runs/<run_id>
turbean gui path/to/turbean.toml [--port 8650] [--no-browser]
turbean check path/to/turbean.toml
turbean setup [directory] [--agent claude|codex] [--no-launch]
```

`check` connects, calls `check()`, reads setpoints and readback, takes one
measurement and reports each problem. It never writes to the apparatus.

`setup` installs the `turbean-setup` agent skill into
`directory/.claude/skills/` and `directory/.agents/skills/`, then starts
the chosen coding agent there to write the driver and config with you.

## How a run ends

| Reason | Cause | Setpoints afterwards |
|---|---|---|
| `finished` | Budget used up. | Restored per `safety.restore`. |
| `stopped` | Stop signal or Ctrl+C. | Restored per `safety.restore`. |
| `collapsed` | `collapse_fraction` triggered. | Restored per `safety.restore`. |
| `fault` | Driver error, settle timeout, failed preflight. | Restored only if `restore_on_fault`. |
| `intervention` | Someone else changed the apparatus. | Never touched. |

Each run writes `run.json` (configuration and start state),
`evaluations.jsonl` (one record per evaluation), `best.json` and
`outcome.json` under `run.output_dir`. Seeding with `--seed-from` copies the
earlier records into the new `evaluations.jsonl` with phase `seed`.
