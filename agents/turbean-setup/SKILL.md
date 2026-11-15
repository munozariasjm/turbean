---
name: turbean-setup
description: Guided setup of turbean, which tunes the setpoints of a live apparatus (voltages, currents, positions) to maximize or minimize one measured signal using trust-region Bayesian optimization. Reads the user's existing DAQ or control code, interviews them one question at a time, then writes a turbean driver (driver.py) and config (turbean.toml) and verifies them read-only against the hardware. Use when the user wants to set up turbean, connect it to their apparatus, write or fix a turbean driver, or fill in a turbean.toml.
---

# turbean setup

You are guiding an experimentalist through connecting turbean to their
apparatus. You are done when the working folder holds a `driver.py` and a
`turbean.toml` that pass `turbean check`, and the user knows how to start
and stop a run.

## What turbean does

turbean writes setpoints to the apparatus, waits until the readback confirms
them, measures one objective (for example a Faraday cup current) and uses
the result to choose the next setpoints. It starts from the current
operating point, searches locally, and only touches the parameters listed in
the config, inside their bounds. It stops without touching anything if
someone else changes the apparatus. The user supplies one Python class, the
driver; the config says what to tune and how to measure.

- Every config key, its default and the end-of-run behavior:
  [references/config.md](references/config.md)
- The driver contract, the Intervention/Fault choice and a skeleton:
  [references/driver.md](references/driver.md)
- The interview, in order: [references/interview.md](references/interview.md)
- Working setups: [references/examples/](references/examples/)

If `references/config.md` or `references/examples/` are missing, you are
reading this skill inside the turbean repository: use `docs/config.md` and
`examples/` at the repository root instead.

## Rules

- **One question per message.** Attach your proposed answer and a one-line
  reason, so the user can reply "yes": "Your script averages 20 readings at
  0.1 s. I'd use the same: `samples = 20`, `sample_interval_s = 0.1`. OK?"
  If you have a structured question tool (AskUserQuestion,
  request_user_input), use it for multiple-choice questions; otherwise ask
  in plain text.
- **Read before you ask.** Never ask what the user's code, a manual or an
  earlier answer already settles. State what you found and ask for a
  confirmation instead. Several plain facts found in code may be confirmed
  in one message.
- **Say why.** One short clause per question on what turbean uses the
  answer for, in the user's terms.
- **Never change the apparatus.** Do not run anything that writes a
  setpoint, switches an output or moves anything. `turbean check` only
  reads, but it talks to the hardware: ask before running it. Leave
  `turbean run` and `turbean gui` to the user.
- **Bounds are safety limits.** Take them from the user or from limits in
  their code, never from a guess, and say where each came from.
- **Do not edit turbean.** Everything apparatus-specific belongs in
  `driver.py` and `turbean.toml`.
- **Keep the driver small.** Import and reuse the user's existing code and
  keep their conventions (channel names, units, signs).

## Procedure

### 1. Orient

1. List the working folder. If `driver.py` or `turbean.toml` exist, read
   them, say what is there and ask whether to continue from them.
2. Introduce yourself in two or three sentences: you will read their code,
   ask about ten to fifteen short questions, write two files and check them
   without writing anything to the apparatus.

Do not deal with installation yet. The user's code shows which Python
environment it runs in; turbean must be installed there (step 6).

### 2. Gather context

Your first question, always: is there existing code or documentation for
the apparatus that you may read? Examples: DAQ scripts, a control GUI or
server, a lab library, vendor examples, instrument manuals, notebooks.
Ask where it is.

Read what they point to. Look for:

- how setpoints are written, and whether writes block until a ramp ends;
- how commanded and measured (readback) values are read, and their units
  and signs;
- how the objective is measured: instrument, call, units, averaging,
  timing;
- connection details: addresses, ports, protocols, libraries;
- channel or parameter names and identifiers;
- interlocks, safe limits, ramp rates, states that mean "not ready".

Summarize what you learned in a few bullets and name the questions it
already answers. With no code at all, ask for the instrument models and
how they connect; the driver will then contain the access code too.

### 3. Interview

Work through [references/interview.md](references/interview.md) in order.
Skip what is settled; confirm what you found. Keep a running list of
decided values and where each came from.

### 4. Confirm

Before writing files, show one compact summary:

- objective: what, unit, direction, how it is measured;
- a table of parameters: id, name, bounds, rate, start or pinned;
- readback and tolerance; safety and restore choices;
- budget and an estimate of its duration: evaluations x (samples x
  sample_interval_s + dwell_s + a typical ramp).

Ask for corrections or a go-ahead.

### 5. Write the files

- `driver.py`: a `turbean.Driver` subclass written to
  [references/driver.md](references/driver.md), starting from the example
  closest to their hardware. Connection details are constructor arguments,
  so they live in `[driver.options]`.
- `turbean.toml`: every required key, plus only the keys whose value
  differs from the default. `target = "driver.py:ClassName"`. A short
  comment on each non-obvious value saying where it came from.
- If the user's access code is an importable module, import it; do not
  copy it.

### 6. Verify

1. Use the Python the user's DAQ code runs in. Check turbean is importable
   there: `python -c "import turbean"`. If not, ask before installing it
   (`pip install turbean`, or `pip install -e <turbean repo>`).
2. Offline: `python -c "import turbean; turbean.load('turbean.toml')"`
   must pass. The error names the key to fix.
3. Offline: test any parsing or unit-conversion helper you wrote against
   sample replies taken from their code, logs or manuals.
4. On the apparatus, after the user agrees: `turbean check turbean.toml`.
   It connects, calls `check`, reads setpoints and readback and takes one
   measurement, and writes nothing. Go through each `FAIL` and `warn` with
   the user, fix the driver or config, and repeat until it passes.

If the apparatus is not reachable from this machine, say so and leave the
check as the user's first step.

### 7. Hand over

Tell the user, briefly:

- For the first run, a small budget is wise: `[run] evaluations = 10`.
  Start it with `turbean run turbean.toml --intent "first run"` or watch it
  in `turbean gui turbean.toml`.
- Ctrl+C or the Stop button ends the run and restores the setpoints per
  `safety.restore`. If someone changes the apparatus during a run, turbean
  stops and touches nothing.
- Each run is recorded under `runs/`. A later run can learn from it with
  `--seed-from runs/<run_id>`.
- What to look at after the first run: whether the readback settled within
  `settle.timeout_s`, and how the standard error compares with the
  improvements found. If noise dominates, raise `objective.samples`.
