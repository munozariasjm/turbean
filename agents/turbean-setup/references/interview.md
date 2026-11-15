# Interview

Ask in this order, one question per message, each with a proposed answer.
Skip a question when the user's code or an earlier answer settles it, and
confirm the finding instead. Defaults and exact key meanings are in
[config.md](config.md); prefer a default unless the user has a reason.

Each entry lists what to ask, what fills it in the config or driver, and
how to propose an answer.

## A. Objective

1. **What should turbean improve, and should it go up or down?**
   Fills `objective.direction`, `objective.unit`.
   Propose from what the code plots or logs. Any unit works; turbean
   rescales internally.

2. **How is one reading taken?** Instrument, library call, units of the
   raw reply.
   Fills `measure()` in the driver.
   Usually found in code. Convert to one consistent unit inside the
   driver (for example amperes, not "nA" one day and "pA" the next).

3. **How long does one reading take, and how many make a trustworthy
   value?**
   Fills `objective.samples`, `objective.sample_interval_s`.
   Match the averaging the user already trusts. Enough samples that the
   standard error is well below the improvements they care about; more
   samples make every evaluation slower.

4. **After a setpoint arrives, does the signal keep drifting for a while
   (amplifier filter, thermal lag, a source that needs to recover)?**
   Fills `objective.aggregate`, `objective.ema_alpha`, `settle.dwell_s`.
   A known settling delay goes in `dwell_s`. A slow exponential approach
   suits `aggregate = "ema"` with `ema_alpha = sample_interval_s / tau_s`.
   Otherwise `mean`.

5. **What is the smallest value that still means the signal is there?**
   Fills `safety.objective_floor` (optional). The run refuses to start
   below it.
   Propose a value just above the instrument's noise floor with nothing
   connected.

6. **Can the signal disappear in the middle of a run (beam lost, source
   off)?**
   Fills `safety.collapse_fraction`, `safety.collapse_samples` (optional,
   for a positive signal).
   Propose a fraction such as 0.2 if a drop to a fifth of the start value
   can only mean the source is gone.

## B. Parameters

7. **Which setpoints should turbean tune?** For each: the identifier the
   control code uses, and a readable name.
   Fills `[[parameters]]` `id`, `name`.
   Propose the knobs the user tunes by hand today. Fewer parameters
   converge faster; start with the ones that matter most. Settings that
   must not change during a run can be listed with `pinned = true`, so
   turbean holds them and notices if anyone touches them.

8. **What are the safe limits of each?**
   Fills `lower`, `upper`.
   These are hard limits turbean may reach. Take them from the user or
   from interlocks in the code, and record the source in a comment.

9. **How fast does each setpoint ramp, in units per second?**
   Fills `rate_per_s`.
   From the supply's ramp setting or the user's experience. turbean waits
   `|change| / rate_per_s` before polling the readback, and prefers cheap
   moves. For a device that jumps instantly, use a fast rate and put the
   real settling time in `settle.dwell_s`.

10. **Start from the values set right now, or from specific values?**
    Fills `start` (optional, written before the first evaluation).
    Propose the current values: turbean searches near its start point, so
    a good hand-tuned starting point helps.

## C. Readback and settling

11. **Does the apparatus report the delivered value of each setpoint?**
    Fills `read_readback()`: real values, or `None` with no readback.
    If the readback lags or is cached, the driver must return `nan` until
    a value newer than the last write arrives (see driver.md).

12. **How close must the readback be to the setpoint to count as
    arrived?**
    Fills `settle.tolerance` (one value for all parameters).
    Propose a few times the readback's noise or resolution.

13. **What is the longest a change may take to arrive before something is
    wrong?**
    Fills `settle.timeout_s`, `settle.poll_s`.
    Propose a few times the slowest full-range ramp, capped by what the
    user would tolerate before suspecting a fault.

## D. Safety and ownership

14. **Who or what else can change the apparatus while turbean runs?**
    Other people, GUIs, scripts, feedback loops.
    Fills `safety.setpoint_tolerance` and the Intervention checks in
    `check()`.
    turbean re-reads every commanded value before each step and stops if
    one moved by more than `setpoint_tolerance`. Propose a value above
    the supply's setpoint rounding.

15. **Which states mean the run must stop?** Trips, interlocks, outputs
    switched off, local or manual mode, vacuum, lost connection, stale
    data.
    Fills `check()` in the driver.
    Sort each state into `Intervention` (someone else took control; leave
    everything alone) or `Fault` (the apparatus is unhealthy). See
    driver.md.

16. **Where should the setpoints be left when the run ends, and also
    after a fault?**
    Fills `safety.restore` (`best`, `initial`, `leave`) and
    `safety.restore_on_fault`.
    Propose `best`. Propose `restore_on_fault = true` only if writing to
    the apparatus after a fault is safe.

## E. Budget

17. **How many evaluations can a run afford?**
    Fills `run.evaluations`, optionally `run.initial_points`.
    Show the estimated duration of one evaluation (samples x
    sample_interval_s + dwell_s + a typical ramp) and of the whole budget.
    A few times the number of free parameters is a reasonable first run;
    a 12-parameter beamline used 30. Lower `initial_points` when
    evaluations are expensive.
