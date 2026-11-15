"use strict";

const $ = (id) => document.getElementById(id);

const PALETTE = [
  "#4db8ff", "#3ddc84", "#ffb020", "#ff6b9a", "#b388ff", "#c6e05a",
  "#4dd0b0", "#ff8a3d", "#e57373", "#f2d16b", "#d48aff", "#a0a8b8",
];
const VISIBLE = [
  ["run", "evaluations", "evaluations"],
  ["run", "initial_points", "initial-points"],
  ["objective", "samples", "samples"],
  ["objective", "aggregate", "aggregate"],
  ["safety", "restore", "restore"],
  ["safety", "restore_on_fault", "restore-on-fault"],
];
const SI_UNITS = new Set(["A", "V", "W", "Hz", "s", "Pa", "T", "m", "g", "C", "F", "J", "N", "K", "S", "Ω"]);
const PREFIXES = { "-15": "f", "-12": "p", "-9": "n", "-6": "µ", "-3": "m", 0: "", 3: "k", 6: "M", 9: "G" };
const TONES = {
  running: "warn", stopping: "warn", finished: "good", stopped: "good",
  collapsed: "warn", fault: "bad", intervention: "bad", error: "bad",
};

let session = null;
let config = null;
let live = null;
let viewing = null;
let loadedRun = null;
let busy = false;
let apparatus = { setpoints: {}, readback: {} };
const unused = new Set();

async function api(path, body) {
  const options = body === undefined
    ? {}
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch("/api/" + path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error);
  return payload;
}

function message(text, error = false) {
  $("message").textContent = text;
  $("message").classList.toggle("error", error);
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function option(value, label) {
  const element = node("option", label);
  element.value = value;
  return element;
}

function row(cells) {
  const tr = node("tr");
  for (const cell of cells) {
    const td = node("td");
    td.append(cell instanceof Node ? cell : String(cell));
    tr.append(td);
  }
  return tr;
}

function emptyRow(span, text) {
  const td = node("td", text, "hint");
  td.colSpan = span;
  const tr = node("tr");
  tr.append(td);
  return tr;
}

function plain(value) {
  return Number.isFinite(value) ? value.toLocaleString(undefined, { maximumFractionDigits: 3 }) : "—";
}

function scaleFor(values, unit) {
  const largest = Math.max(0, ...values.filter(Number.isFinite).map(Math.abs));
  if (!SI_UNITS.has(unit) || largest === 0) return { factor: 1, unit };
  const exponent = Math.min(9, Math.max(-15, 3 * Math.floor(Math.log10(largest) / 3)));
  return { factor: 10 ** -exponent, unit: PREFIXES[exponent] + unit };
}

function format(value, unit) {
  if (!Number.isFinite(value)) return "—";
  const scale = scaleFor([value], unit);
  return `${Number((value * scale.factor).toPrecision(4))} ${scale.unit}`.trim();
}

function duration(seconds) {
  const s = Math.max(0, Math.ceil(seconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function labelled(parameter) {
  const name = node("span", parameter.name);
  if (parameter.name !== parameter.id) name.append(node("small", parameter.id));
  return name;
}

function numberInput(value, onchange) {
  const input = node("input");
  input.type = "number";
  input.step = "any";
  input.value = value ?? "";
  input.oninput = () => onchange(input.value === "" ? undefined : Number(input.value));
  return input;
}

function loadConfig(source) {
  config = structuredClone(source);
  unused.clear();
  for (const [section, key, id] of VISIBLE) {
    const input = $(id);
    const value = config[section]?.[key];
    if (input.type === "checkbox") input.checked = Boolean(value);
    else input.value = value ?? "";
  }
  const advanced = structuredClone(config);
  delete advanced.parameters;
  for (const [section, key] of VISIBLE) delete advanced[section]?.[key];
  $("advanced").value = JSON.stringify(advanced, null, 2);
  renderParameters();
}

function renderParameters() {
  $("parameters").replaceChildren();
  for (const parameter of config.parameters) {
    const use = node("input");
    use.type = "checkbox";
    use.checked = !unused.has(parameter.id);
    const action = node("select");
    action.append(option("optimize", "Optimize"), option("hold", "Hold"));
    action.value = parameter.pinned ? "hold" : "optimize";
    action.onchange = () => (parameter.pinned = action.value === "hold");
    const tr = row([
      use,
      labelled(parameter),
      plain(apparatus.setpoints?.[parameter.id]),
      plain(apparatus.readback?.[parameter.id]),
      numberInput(parameter.lower, (v) => (parameter.lower = v)),
      numberInput(parameter.upper, (v) => (parameter.upper = v)),
      numberInput(parameter.start, (v) => {
        if (v === undefined) delete parameter.start;
        else parameter.start = v;
      }),
      action,
    ]);
    tr.classList.toggle("unused", !use.checked);
    use.onchange = () => {
      if (use.checked) unused.delete(parameter.id);
      else unused.add(parameter.id);
      tr.classList.toggle("unused", !use.checked);
    };
    $("parameters").append(tr);
  }
}

function collect(everyParameter = false) {
  let result;
  try {
    result = JSON.parse($("advanced").value);
  } catch (error) {
    throw new Error(`Advanced settings are not valid JSON: ${error.message}`);
  }
  for (const [section, key, id] of VISIBLE) {
    const input = $(id);
    result[section] ??= {};
    if (input.type === "checkbox") result[section][key] = input.checked;
    else if (input.tagName === "SELECT") result[section][key] = input.value;
    else result[section][key] = Number(input.value);
  }
  result.parameters = config.parameters
    .filter((p) => everyParameter || !unused.has(p.id))
    .map((p) => ({ ...p }));
  if (!result.parameters.length) throw new Error("Use at least one parameter.");
  return result;
}

function pill(text, tone = "") {
  return node("span", text, `pill ${tone}`);
}

function setState(text, tone) {
  $("state").textContent = text;
  $("state").className = `pill ${tone ?? ""}`;
}

function bestRecord(records, sign) {
  return records.reduce((best, r) => (!best || sign * r.value > sign * best.value ? r : best), null);
}

function restoration(outcome) {
  if (!outcome) return pill("Restoration pending");
  if (outcome.restore_error) return pill(`Restore failed: ${outcome.restore_error}`, "bad");
  if (outcome.restored) return pill("Setpoints restored", "good");
  return pill("Setpoints left as they were", outcome.reason === "intervention" ? "warn" : "");
}

function stats(view, records, best, sign, unit) {
  const first = records[0];
  const last = records.at(-1);
  const items = [
    pill(`Evaluations ${records.length}`),
    pill(`First ${first ? format(first.value, unit) : "—"}`),
    pill(`Best ${best ? format(best.value, unit) : "—"}`),
  ];
  if (best && first && first.value !== 0 && Math.sign(best.value) === Math.sign(first.value)) {
    const gain = sign > 0 ? best.value / first.value : first.value / best.value;
    items.push(pill(`Gain ×${gain.toPrecision(3)}`, gain > 1 ? "good" : ""));
  }
  if (last) items.push(pill(`Trust region ${last.trust_region.length.toPrecision(2)}`));
  if (view.intent) items.push(pill(view.intent));
  items.push(restoration(view.outcome));
  $("stats").replaceChildren(...items);
}

function comparison(parameters, initial, best, last) {
  $("comparison").replaceChildren();
  for (const p of parameters) {
    const before = initial[p.id];
    const after = best?.setpoints[p.id];
    const change = after - before;
    $("comparison").append(row([
      labelled(p),
      plain(before),
      plain(after),
      Number.isFinite(change) ? `${change > 0 ? "+" : ""}${plain(change)}` : "—",
      plain(last?.setpoints[p.id]),
      `${plain(p.lower)} – ${plain(p.upper)}${p.pinned ? " · held" : ""}`,
    ]));
  }
  if (!parameters.length) $("comparison").append(emptyRow(6, "Start a run to compare setpoints."));
}

function ticks(low, high) {
  const raw = (high - low) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= raw);
  const values = [];
  for (let v = Math.ceil(low / step) * step; v <= high + step * 1e-9; v += step) {
    values.push(Number(v.toPrecision(12)));
  }
  return values;
}

function draw(canvas, series, range) {
  const width = Math.max(280, canvas.clientWidth);
  const height = canvas.clientHeight || 240;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const context = canvas.getContext("2d");
  context.scale(ratio, ratio);
  const css = getComputedStyle(document.documentElement);
  const muted = css.getPropertyValue("--muted");
  context.font = "11px system-ui, sans-serif";
  const points = series
    .flatMap((s) => s.values.flatMap((v, i) => (s.errors ? [v - s.errors[i], v + s.errors[i]] : [v])))
    .filter(Number.isFinite);
  if (!points.length) {
    context.fillStyle = muted;
    context.fillText("Waiting for evaluations", 20, 30);
    return;
  }
  let [low, high] = range ?? [Math.min(...points), Math.max(...points)];
  if (!range) {
    const pad = (high - low) * 0.1 || Math.abs(high) * 0.05 || 1;
    low -= pad;
    high += pad;
  }
  const n = Math.max(...series.map((s) => s.values.length));
  const [left, right, top, bottom] = [56, 12, 10, 24];
  const x = (i) => left + (n > 1 ? (i * (width - left - right)) / (n - 1) : (width - left - right) / 2);
  const y = (v) => top + ((high - v) * (height - top - bottom)) / (high - low);
  for (const v of ticks(low, high)) {
    context.strokeStyle = css.getPropertyValue("--line");
    context.beginPath();
    context.moveTo(left, y(v));
    context.lineTo(width - right, y(v));
    context.stroke();
    context.fillStyle = muted;
    context.fillText(String(v), 4, y(v) + 4);
  }
  context.fillText("evaluation 1", left, height - 6);
  context.textAlign = "right";
  context.fillText(String(n), width - right, height - 6);
  context.textAlign = "left";
  context.lineWidth = 1.5;
  for (const s of series) {
    context.strokeStyle = s.color;
    context.fillStyle = s.color;
    context.beginPath();
    s.values.forEach((v, i) => (i ? context.lineTo(x(i), y(v)) : context.moveTo(x(i), y(v))));
    context.stroke();
    if (s.dots === false) continue;
    s.values.forEach((v, i) => {
      context.beginPath();
      context.arc(x(i), y(v), 2.5, 0, Math.PI * 2);
      context.fill();
      if (!s.errors) return;
      context.beginPath();
      context.moveTo(x(i), y(v - s.errors[i]));
      context.lineTo(x(i), y(v + s.errors[i]));
      context.stroke();
    });
  }
}

function legend(entries) {
  $("legend").replaceChildren(
    ...entries.map(([label, color]) => {
      const item = node("span", label);
      const swatch = node("span", undefined, "swatch");
      swatch.style.background = color;
      item.prepend(swatch);
      return item;
    }),
  );
}

function plots(parameters, records, sign, unit) {
  const values = records.map((r) => r.value);
  const scale = scaleFor(values, unit);
  $("objective-title").textContent = scale.unit ? `Objective · ${scale.unit}` : "Objective";
  const leaders = [];
  let leader = null;
  for (const r of records) {
    if (leader === null || sign * r.value > sign * leader) leader = r.value;
    leaders.push(leader * scale.factor);
  }
  draw($("objective-plot"), [
    {
      values: values.map((v) => v * scale.factor),
      errors: records.map((r) => r.standard_error * scale.factor),
      color: PALETTE[0],
    },
    { values: leaders, color: PALETTE[1], dots: false },
  ]);
  const tuned = parameters.filter((p) => !p.pinned);
  const colors = tuned.map((_, i) => PALETTE[(i + 2) % PALETTE.length]);
  draw(
    $("parameter-plot"),
    tuned.map((p, i) => ({
      values: records.map((r) => (r.setpoints[p.id] - p.lower) / (p.upper - p.lower)),
      color: colors[i],
    })),
    [0, 1],
  );
  legend([
    ["Objective ± standard error", PALETTE[0]],
    ["Best so far", PALETTE[1]],
    ...tuned.map((p, i) => [p.name, colors[i]]),
  ]);
}

function results(records, unit) {
  const scale = scaleFor(records.map((r) => r.value), unit);
  const value = (v) => `${Number((v * scale.factor).toPrecision(5))} ${scale.unit}`.trim();
  $("results").replaceChildren(
    ...records.map((r) =>
      row([
        r.index,
        r.phase,
        value(r.value),
        value(r.standard_error),
        r.settle_s.toFixed(1),
        (r.model_s ?? 0).toFixed(2),
        r.duration_s.toFixed(1),
        r.trust_region.length.toPrecision(2),
      ]),
    ),
  );
  if (!records.length) $("results").append(emptyRow(8, "No evaluations yet."));
}

function render() {
  const view = viewing ?? live;
  if (!view) return;
  const runConfig = view.config ?? config;
  const unit = runConfig.objective.unit ?? "";
  const sign = runConfig.objective.direction === "minimize" ? -1 : 1;
  const records = view.records.filter((r) => r.phase !== "seed");
  const best = bestRecord(records, sign);
  $("run-label").textContent = view.run_id ? `· ${view.run_id}${viewing ? " · saved" : ""}` : "";
  stats(view, records, best, sign, unit);
  comparison(view.config ? runConfig.parameters : [], view.initial ?? {}, best, records.at(-1));
  plots(runConfig.parameters, records, sign, unit);
  results(records, unit);
}

function progress(status) {
  const budget = status.config?.run.evaluations ?? Number($("evaluations").value);
  const records = status.records;
  $("progress").max = Math.max(1, budget);
  $("progress").value = records.length;
  if (status.state === "idle") {
    $("progress-label").textContent = `Ready · ${budget} evaluations planned`;
    $("eta").textContent = "";
    return;
  }
  $("progress-label").textContent = `${status.state} · ${records.length} of ${budget} evaluations`;
  if (status.state === "stopping") {
    $("eta").textContent = "Stop requested · finishing the current step, then restoring";
  } else if (status.active && records.length) {
    const recent = records.slice(-5);
    const each = recent.reduce((sum, r) => sum + r.duration_s + (r.model_s ?? 0), 0) / recent.length;
    const remaining = (budget - records.length) * each;
    const finish = new Date(Date.now() + remaining * 1000).toLocaleTimeString();
    $("eta").textContent = `~${duration(remaining)} remaining · finish ~${finish}`;
  } else {
    $("eta").textContent = status.active ? "Estimating after the first evaluation" : "";
  }
}

async function history() {
  const { runs } = await api("runs");
  for (const [id, none] of [["history", "Current run"], ["seed-from", "None"]]) {
    const select = $(id);
    const chosen = select.value;
    select.replaceChildren(option("", none), ...runs.map((run) => option(run, run)));
    select.value = runs.includes(chosen) ? chosen : "";
  }
}

async function poll() {
  if (busy) return;
  busy = true;
  try {
    const status = await api("status");
    const wasActive = live?.active;
    live = status;
    document.body.classList.toggle("running", status.active);
    $("start").disabled = status.active;
    $("stop").disabled = !status.active || status.state === "stopping";
    $("intent").disabled = status.active;
    if (status.active && status.run_id !== loadedRun) {
      loadedRun = status.run_id;
      loadConfig(status.config);
      $("intent").value = status.intent;
    }
    if (!viewing) setState(status.state, TONES[status.state]);
    progress(status);
    if (!viewing) render();
    if (wasActive && !status.active) {
      await history();
      message(status.error ? `Run ended: ${status.state} · ${status.error}` : `Run ${status.state}.`, Boolean(status.error));
    }
  } catch (error) {
    message(`Server: ${error.message}`, true);
  } finally {
    busy = false;
  }
}

function guarded(action) {
  return async (event) => {
    try {
      await action(event);
    } catch (error) {
      message(error.message, true);
    }
  };
}

$("start").onclick = guarded(async () => {
  const body = { config: collect(), intent: $("intent").value, seed_from: $("seed-from").value || null };
  viewing = null;
  $("history").value = "";
  $("start").disabled = true;
  message("Starting…");
  live = await api("start", body);
  loadedRun = live.run_id;
  message("Run started. Changing a tuned parameter from outside stops the run without further writes.");
  await poll();
});

$("stop").onclick = guarded(async () => {
  await api("stop", {});
  message("Stop requested; the current step finishes, then the setpoints are restored.");
});

$("read").onclick = guarded(async () => {
  message("Reading the apparatus…");
  apparatus = await api("read", { config: collect(true) });
  renderParameters();
  message("Read the current setpoints and readback.");
});

$("import").onchange = guarded(async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const { config: imported } = await api("import", { toml: await file.text() });
  loadConfig(imported);
  event.target.value = "";
  message(`Imported ${file.name}.`);
});

$("export").onclick = guarded(async () => {
  const { toml } = await api("export", { config: collect() });
  const link = node("a");
  link.href = URL.createObjectURL(new Blob([toml], { type: "application/toml" }));
  link.download = "turbean.toml";
  link.click();
  URL.revokeObjectURL(link.href);
});

$("reset").onclick = () => {
  loadConfig(session.config);
  message("Setup reset to the config file.");
};

$("view").onclick = guarded(async () => {
  const id = $("history").value;
  if (!id) {
    viewing = null;
    await poll();
    return;
  }
  const saved = await api("runs/" + encodeURIComponent(id));
  viewing = {
    run_id: id,
    config: saved.run.config,
    initial: saved.run.initial,
    intent: saved.run.intent,
    records: saved.records,
    outcome: saved.outcome,
  };
  const reason = saved.outcome?.reason ?? "incomplete";
  setState(`saved · ${reason}`, TONES[reason]);
  render();
});

new ResizeObserver(() => render()).observe(document.querySelector("main"));

guarded(async () => {
  session = await api("session");
  $("config-path").textContent = session.config_path;
  loadConfig(session.config);
  await history();
  await poll();
  setInterval(poll, 1000);
})();
