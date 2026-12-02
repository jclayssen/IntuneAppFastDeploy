// The Updates section: the winget updates waiting on the devices, per application.
// Two detection scripts (device scope, user scope) collect them; the server reads what the
// devices wrote. Everything shown here comes from devices: it is only ever set as text.

import {
  api,
  busy,
  button,
  config,
  confirmInline,
  currentScreen,
  drawNav,
  errorBox,
  field,
  h,
  lockedNote,
  setRoute,
  show,
  showLocked,
  stageEditor,
  t,
  table,
  when,
} from "./app.js";
import { flashBox } from "./scripts.js";
import { rulesTables, showUpdateRule } from "./updaterules.js";
import { showWindowsBuild, subTabs } from "./windowsbuild.js";
import { showWindowsVersions } from "./windowsversions.js";

// Badge class, full label, short label (tables: the full one is its tooltip).
const SCOPES = {
  machine: ["info", "updates.scope_machine", "updates.scope_machine_short"],
  user: ["pilot", "updates.scope_user", "updates.scope_user_short"],
};
const ERROR_KEYS = {
  no_winget: "updates.error_no_winget",
  winget_too_old: "updates.error_winget_too_old",
  winget_failed: "updates.error_winget_failed",
  timeout: "updates.error_timeout",
  parse_failed: "updates.error_parse_failed",
  run_as_system: "updates.error_run_as_system",
  script_error: "updates.error_script_error",
};
const OTHER_ERROR = "updates.error_other";
// The most packages one push takes (updaterulesweb.MAX_PACKAGES).
const MAX_PACKAGES = 20;
const DEFAULT_TIME = "09:00";

function scopeLabel(scope) {
  return SCOPES[scope] ? t(SCOPES[scope][1]) : scope;
}

// ``short`` for the columns of a table, where the full label would widen the whole table.
export function scopeBadge(scope, short = false) {
  const known = SCOPES[scope];
  const cls = known ? known[0] : "idle";
  if (!short || !known) return h("span", { class: `badge ${cls}` }, scopeLabel(scope));
  return h("span", { class: `badge ${cls}`, title: scopeLabel(scope) }, t(known[2]));
}

// ---------------------------------------------------------------- collection

// The counts of a scope that are not zero, in words.
function counts(health) {
  const parts = [
    ["updates.reporting", health.reporting],
    ["updates.with_updates", health.with_updates],
    ["updates.pending", health.pending],
    ["updates.stale", health.stale],
    ["updates.truncated", health.truncated],
    ["updates.unreadable", health.unreadable],
    ["updates.no_output", health.no_output],
    ["updates.skipped", health.skipped],
  ];
  return parts.filter(([, count]) => count).map(([key, count]) => h("li", {}, t(key, { count })));
}

// One line per error, with the code most devices gave for it (as text: devices wrote it).
function errorCounts(errors, details) {
  return Object.entries(errors || {})
    .filter(([, count]) => count)
    .map(([code, count]) => {
      const detail = (details || {})[code];
      return h(
        "li",
        {},
        t(ERROR_KEYS[code] || OTHER_ERROR, { count }),
        detail ? h("span", { class: "muted" }, " (", t("updates.error_code", { code: detail }), ")") : null,
      );
    });
}

// Assigned, not assigned, or unknown when Intune did not let the assignments be read.
function assignmentBadge(assigned) {
  if (assigned === true) return null;
  if (assigned === false) return h("span", { class: "badge idle" }, t("updates.not_assigned"));
  return h("span", { class: "badge idle" }, t("updates.assignment_unknown"));
}

function collectorLine(collector) {
  return h(
    "div",
    { class: "up-collector" },
    h("strong", {}, collector.name),
    " ",
    collector.misconfigured ? h("span", { class: "badge failed" }, t("updates.misconfigured")) : null,
    collector.outdated ? h("span", { class: "badge pilot" }, t("updates.outdated")) : null,
    assignmentBadge(collector.assigned),
    h("div", { class: "muted up-sub" }, t("updates.last_run", { time: when(collector.last_run) })),
  );
}

function scopePanel(scope, health, missing, unreadable) {
  const notSetUp = missing.includes(scope);
  const errors = errorCounts(health.errors, health.error_details);
  return h(
    "div",
    { class: "up-scope" },
    h("h3", {}, scopeLabel(scope), " ", notSetUp ? h("span", { class: "badge idle" }, t("updates.not_set_up")) : null),
    (health.collectors || []).map(collectorLine),
    unreadable.includes(scope) ? h("p", { class: "muted up-sub" }, t("updates.collector_unreadable")) : null,
    h("ul", { class: "up-counts" }, counts(health)),
    errors.length ? [h("p", { class: "muted up-sub" }, t("updates.errors")), h("ul", { class: "up-counts" }, errors)] : null,
  );
}

// The form that creates the collectors still missing, with the targets and the hour.
function setUpForm(onDone) {
  const editor = stageEditor(t("updates.targets"), t("scripts.targets_hint"), null, { noIntent: true });
  const time = h("input", { type: "time", value: DEFAULT_TIME, class: "sc-small" });
  const message = h("div", { role: "alert" });
  const save = button(t("updates.set_up"), async (event) => {
    message.replaceChildren();
    try {
      const result = await busy(event.target, () => api("POST", "/api/updates/collectors", { targets: editor.value().targets, time: time.value }));
      onDone(result);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });
  return h(
    "div",
    { class: "up-setup" },
    editor.node,
    field(t("updates.set_up_time"), time, t("updates.set_up_hint")),
    message,
    h("div", { class: "row end" }, save),
  );
}

function hasCollector(health) {
  return Object.keys(SCOPES).some((scope) => (health[scope]?.collectors || []).length);
}

function collectionPanel(data, onDone) {
  const { health } = data;
  const missing = health.missing || [];
  // Scopes whose collector exists but could not be read: not offered for setup.
  const unreadable = health.unreadable || [];
  const noCollector = !hasCollector(health) && !unreadable.length;
  let action = null;
  if (missing.length) action = data.can_setup ? setUpForm(onDone) : config.scripts_write ? null : lockedNote("scripts_write");
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("updates.collection")),
    noCollector ? h("p", { class: "hint" }, t("updates.setup_intro")) : null,
    h("div", { class: "up-scopes" }, Object.keys(SCOPES).map((scope) => scopePanel(scope, health[scope] || {}, missing, unreadable))),
    action,
  );
}


// ---------------------------------------------------------------- selection

// What is picked, by package key: "all" (every device that reported it) or a Set of device ids.
// It lives as long as the page: a new filter keeps it, reading the list again clears it.
function makeSelection(onChange) {
  const picks = new Map();
  const put = (key, value) => (value ? picks.set(key, value) : picks.delete(key));
  return {
    picks,
    get: (key) => picks.get(key) || null,
    // A package ticked keeps the devices already picked for it, else means all of them.
    setPackages(keys, on) {
      keys.forEach((key) => put(key, on ? picks.get(key) || "all" : null));
      onChange();
    },
    // Picking devices switches the package to those devices; none left unticks it.
    // From "all", unpicking a device keeps every other device of the package (``allIds``).
    setDevices(key, ids, on, allIds) {
      const current = picks.get(key);
      const next = new Set(current instanceof Set ? current : current === "all" ? allIds : []);
      ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
      put(key, next.size ? next : null);
      onChange();
    },
    clear() {
      picks.clear();
      onChange();
    },
  };
}

function deviceCount(pkg, picked) {
  if (picked instanceof Set) return picked.size;
  return picked ? pkg.devices : 0;
}

// A select-all box: ticked when every item is picked, half-ticked when some are.
function syncAll(box, total, picked) {
  box.checked = total > 0 && picked === total;
  box.indeterminate = picked > 0 && picked < total;
}

// ---------------------------------------------------------------- packages

function installedLine(installed) {
  const versions = Object.entries(installed || {}).sort((a, b) => b[1] - a[1]);
  return versions.map(([version, count]) => `${version} (${count})`).join(", ");
}

// The devices of a package, read once and kept in ``memory`` (by package).
async function devicesOf(pkg, memory) {
  const state = memory.get(pkg.key);
  if (state?.devices) return state.devices;
  const query = new URLSearchParams({ scope: pkg.scope, id: pkg.id });
  const { devices } = await api("GET", `/api/updates/devices?${query}`);
  if (state) state.devices = devices;
  return devices;
}

// In the user scope, the user is the name the device itself wrote: it says so.
function deviceTable(devices, pkg, ctx) {
  if (!devices.length) return h("p", { class: "muted" }, t("updates.no_devices"));
  const user = t(pkg.scope === "user" ? "updates.col_user_reported" : "updates.col_user");
  const headers = [t("updates.col_device"), user, t("updates.col_installed"), t("updates.col_reported")];
  const allIds = devices.map((device) => device.device_id);
  const boxes = ctx.canPush
    ? devices.map((device) => {
        const box = h("input", { type: "checkbox", "aria-label": t("updates.select_device", { name: device.device || device.device_id }) });
        box.addEventListener("change", () => ctx.selection.setDevices(pkg.key, [device.device_id], box.checked, allIds));
        return box;
      })
    : [];
  const rows = devices.map((device, index) =>
    h(
      "tr",
      {},
      ctx.canPush ? h("td", { class: "up-pick" }, boxes[index]) : null,
      h("td", {}, device.device || h("span", { class: "mono muted" }, device.device_id)),
      h("td", {}, device.user || "—"),
      h("td", { class: "sc-nowrap" }, `${device.installed} → ${device.available || pkg.available}`),
      h("td", {}, when(device.reported_at), device.stale ? [" ", h("span", { class: "badge idle" }, t("updates.stale_badge"))] : null),
    ),
  );
  if (!ctx.canPush) return table(headers, rows);
  const node = table(["", ...headers], rows);
  const all = h("input", { type: "checkbox", "aria-label": t("updates.select_all_devices", { name: pkg.name }) });
  all.addEventListener("change", () => ctx.selection.setDevices(pkg.key, allIds, all.checked, allIds));
  node.querySelector("thead th").append(all);
  const sync = () => {
    const picked = ctx.selection.get(pkg.key);
    // "All devices concerned" shows every box ticked: what is shown is what will be sent.
    const chosen = picked instanceof Set ? picked : new Set(picked === "all" ? allIds : []);
    devices.forEach((device, index) => {
      boxes[index].checked = chosen.has(device.device_id);
    });
    syncAll(all, devices.length, devices.filter((device) => chosen.has(device.device_id)).length);
  };
  sync();
  ctx.syncers.push(sync);
  return node;
}

let detailIds = 0;

function ruleCell(pkg) {
  if (!pkg.rule) return h("td", {}, "—");
  const link = button(t("updates.rule_open"), () => showUpdateRule(pkg.rule), "linkish");
  link.setAttribute("aria-label", t("updates.rule_open_for", { name: pkg.name }));
  return h("td", {}, link);
}

// The box that picks a package, and the words under its name saying for which devices.
function packagePick(pkg, ctx) {
  const box = h("input", { type: "checkbox", "aria-label": t("updates.select_app", { name: pkg.name, scope: scopeLabel(pkg.scope) }) });
  box.addEventListener("change", () => ctx.selection.setPackages([pkg.key], box.checked));
  const label = h("div", { class: "up-sub" });
  const sync = () => {
    const picked = ctx.selection.get(pkg.key);
    box.checked = !!picked;
    if (!picked) label.replaceChildren();
    else label.replaceChildren(h("span", { class: "badge info" }, picked instanceof Set ? t("updates.pick_some", { count: picked.size }) : t("updates.pick_all")));
  };
  sync();
  ctx.syncers.push(sync);
  return { box, label };
}

// One package: its row, and a hidden row under it that loads its devices the first time.
// What was opened and loaded is kept in ``memory`` (by package), so a new filter does not lose it.
function packageRows(pkg, columns, ctx) {
  const { memory } = ctx;
  const state = memory.get(pkg.key) || { open: false, devices: null };
  memory.set(pkg.key, state);
  const body = h("td", { colSpan: columns });
  const detail = h("tr", { class: "sc-detail", id: `up-detail-${++detailIds}`, hidden: !state.open }, body);
  const showBody = (content) => body.replaceChildren(content);
  const load = async () => {
    showBody(h("p", { class: "muted" }, t("apps.loading")));
    try {
      showBody(deviceTable(await devicesOf(pkg, memory), pkg, ctx));
    } catch (error) {
      showBody(errorBox(error));
    }
  };
  const toggle = button("", async () => {
    state.open = !state.open;
    sync();
    if (state.open && !state.devices) await load();
  }, "ghost small");
  const sync = () => {
    detail.hidden = !state.open;
    toggle.setAttribute("aria-expanded", String(state.open));
    toggle.setAttribute("aria-controls", detail.id);
    toggle.setAttribute("aria-label", t(state.open ? "updates.hide_devices_for" : "updates.show_devices_for", { name: pkg.name }));
    toggle.textContent = t(state.open ? "updates.hide_devices" : "updates.show_devices");
  };
  sync();
  if (state.devices) showBody(deviceTable(state.devices, pkg, ctx));
  else if (state.open) load();
  const pick = ctx.canPush ? packagePick(pkg, ctx) : null;
  // The winget Id and the devices button sit under the name: in the first column they stay
  // in view however narrow the window, where a last column would go off to the right.
  const row = h(
    "tr",
    {},
    pick ? h("td", { class: "up-pick" }, pick.box) : null,
    h(
      "td",
      { class: "up-app" },
      h("strong", {}, pkg.name),
      h("div", { class: "up-sub" }, h("code", { class: "mono" }, pkg.id)),
      pick ? pick.label : null,
      h("div", { class: "up-toggle" }, toggle),
    ),
    h("td", {}, scopeBadge(pkg.scope, true)),
    h("td", {}, pkg.available || "—", h("div", { class: "muted up-sub" }, "← ", installedLine(pkg.installed))),
    h("td", {}, String(pkg.devices), pkg.stale ? h("div", { class: "muted up-sub" }, t("updates.stale_note", { count: pkg.stale })) : null),
    ruleCell(pkg),
  );
  return { row, detail };
}

function packageTable(packages, ctx) {
  const headers = [t("updates.col_app"), t("updates.col_scope"), t("updates.col_available"), t("updates.col_devices"), t("updates.col_rule")];
  if (ctx.canPush) headers.unshift("");
  const pairs = packages.map((pkg) => packageRows(pkg, headers.length, ctx));
  const node = table(headers, pairs.map((pair) => pair.row));
  // The hidden rows are not cells of the card layout: they join the table after its roles are set.
  pairs.forEach((pair) => pair.row.after(pair.detail));
  if (ctx.canPush) {
    // Select-all acts on the rows the filter shows, not on the hidden ones.
    const keys = packages.map((pkg) => pkg.key);
    const all = h("input", { type: "checkbox", "aria-label": t("updates.select_all") });
    all.addEventListener("change", () => ctx.selection.setPackages(keys, all.checked));
    node.querySelector("thead th").append(all);
    const sync = () => syncAll(all, keys.length, keys.filter((key) => ctx.selection.get(key)).length);
    sync();
    ctx.syncers.push(sync);
  }
  return node;
}

// ---------------------------------------------------------------- push

const PROGRESS = {
  waiting: ["idle", "updates.progress_waiting"],
  running: ["info", "updates.progress_running"],
  done: ["ok", "updates.progress_done"],
  failed: ["failed", "updates.progress_failed"],
  not_attempted: ["idle", "updates.progress_not_attempted"],
};

function errorLine(error) {
  const text = t(error?.code || "error.unexpected");
  return error?.detail ? `${text} — ${error.detail}` : text;
}

function resultOf(job, pkg) {
  const id = pkg.id.toLowerCase();
  return (job.result?.packages || []).find((result) => result.scope === pkg.scope && String(result.id).toLowerCase() === id);
}

// One line per package: the first one without a result is the one being pushed.
function progressLines(job, chosen) {
  const ended = job.state === "done" || job.state === "error";
  let seenRunning = false;
  return chosen.map((pkg) => {
    const result = resultOf(job, pkg);
    let state = result ? result.state : "not_attempted";
    if (!result && !ended) {
      state = seenRunning ? "waiting" : "running";
      seenRunning = true;
    }
    const [cls, key] = PROGRESS[state] || PROGRESS.failed;
    const missing = result?.missing || [];
    return h(
      "li",
      {},
      h("strong", {}, pkg.name),
      " ",
      scopeBadge(pkg.scope),
      " ",
      h("span", { class: `badge ${cls}` }, t(key)),
      state === "running" && job.step ? h("span", { class: "muted" }, " — ", t(job.step)) : null,
      state === "done" && result.rule_id ? [" ", button(t("updates.rule_open"), () => showUpdateRule(result.rule_id), "linkish")] : null,
      missing.length ? h("div", { class: "muted up-sub" }, t("updates.missing", { count: missing.length, names: missing.join(", ") })) : null,
      state === "failed" || result?.error ? h("div", { class: "up-sub up-failed" }, errorLine(result?.error)) : null,
    );
  });
}

// Follows the push job in ``host`` until it ends or the person leaves the page.
async function followPush(host, jobId, chosen) {
  const mine = currentScreen();
  const lines = h("ul", { class: "up-progress" });
  const trailer = h("div", { role: "alert" });
  host.replaceChildren(h("div", { class: "panel", "aria-live": "polite" }, h("h2", {}, t("updates.progress_title")), lines, trailer));
  let shown = "";
  for (;;) {
    let job;
    try {
      job = await api("GET", `/api/jobs/${encodeURIComponent(jobId)}`);
    } catch (error) {
      if (mine === currentScreen()) trailer.replaceChildren(errorBox(error));
      return;
    }
    if (mine !== currentScreen()) return;
    // Drawn again only when something changed, so a screen reader does not repeat it every second.
    const seen = JSON.stringify([job.state, job.step, job.result]);
    if (seen !== shown) {
      shown = seen;
      lines.replaceChildren(...progressLines(job, chosen));
    }
    if (job.state === "error") trailer.replaceChildren(errorBox(job.error));
    if (job.state === "done" || job.state === "error") return;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

// Versions compared as winget.compare_versions does: -1, 0 or 1.
function compareVersions(a, b) {
  const parse = (text) => {
    let rest = String(text).trim();
    const digit = rest.search(/[0-9]/);
    const dot = rest.indexOf(".");
    if (digit >= 0 && (dot < 0 || digit < dot)) rest = rest.slice(digit);
    const parts = rest ? rest.split(".").map((piece) => {
      const [, digits, tail] = piece.trim().match(/^([0-9]*)([\s\S]*)$/);
      const number = BigInt(digits || "0");
      return number >= 2n ** 64n ? [0n, piece.trim().toLowerCase()] : [number, tail.toLowerCase()];
    }) : [];
    while (parts.length && parts.at(-1)[0] === 0n && !parts.at(-1)[1]) parts.pop();
    return parts;
  };
  const [pa, pb] = [parse(a), parse(b)];
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const [x, y] = [pa[i] || [0n, ""], pb[i] || [0n, ""]];
    if (x[0] !== y[0]) return x[0] < y[0] ? -1 : 1;
    if (x[1] !== y[1]) return !x[1] ? 1 : !y[1] ? -1 : x[1] < y[1] ? -1 : 1;
  }
  return 0;
}

// The version the server pushes, as updaterulesweb._target picks it, and whether a
// second device backs it; `pushed` and `all` are device rows ({ available, stale }).
// Machine scope: the highest version the pushed devices report, recent reports first.
// User scope: the version most pushed devices name ("2" and "2.0" are one; the lower on a
// tie), never above the highest version two devices with a recent report reach; with no
// such second device, the target does not raise an existing rule.
function pushTarget(pkg, pushed, all) {
  const available = (device) => String(device.available || "");
  if (!pushed.length) return { version: pkg.available, corroborated: true };
  if (pkg.scope !== "user") {
    const recent = pushed.filter((device) => !device.stale);
    const versions = (recent.length ? recent : pushed).map(available);
    return { version: versions.reduce((high, found) => (compareVersions(found, high) > 0 ? found : high)), corroborated: true };
  }
  const counts = []; // [version, count]; versions equal by comparison share one entry
  pushed.map(available).forEach((version) => {
    const same = counts.find(([known]) => compareVersions(known, version) === 0);
    if (same) same[1] += 1;
    else counts.push([version, 1]);
  });
  const most = Math.max(...counts.map(([, count]) => count));
  let version = counts.filter(([, count]) => count === most).map(([found]) => found).reduce((low, found) => (compareVersions(found, low) < 0 ? found : low));
  const ceiling = all.filter((device) => !device.stale).map(available).sort(compareVersions).at(-2);
  if (ceiling === undefined) return { version, corroborated: false };
  if (compareVersions(version, ceiling) > 0) version = ceiling;
  return { version, corroborated: true };
}

function confirmContent(chosen, selection, targets) {
  const items = chosen.map((pkg) =>
    h(
      "li",
      {},
      t("updates.confirm_line", { name: pkg.name, scope: scopeLabel(pkg.scope), version: targets.get(pkg.key)?.version || "—", count: deviceCount(pkg, selection.get(pkg.key)) }),
      pkg.rule ? ` — ${t(targets.get(pkg.key)?.corroborated === false ? "updates.confirm_extend_kept" : "updates.confirm_extend")}` : "",
    ),
  );
  return h("div", {}, h("p", {}, t("updates.confirm_intro")), h("ul", {}, items), h("p", {}, t("updates.confirm_hint")));
}

// The bar at the bottom of the list: what is picked, and the button that pushes it.
function pushBar(ctx, getPackages, onPushed) {
  const count = h("span", { class: "grow", "aria-live": "polite" });
  const host = h("div", {});
  let pushing = false;
  const deviceIds = async (pkg) => {
    const picked = ctx.selection.get(pkg.key);
    if (picked instanceof Set) return [...picked];
    return (await devicesOf(pkg, ctx.memory)).map((device) => device.device_id);
  };
  const push = async (chosen) => {
    pushing = true;
    let job = null;
    await busy(update, async () => {
      try {
        const packages = await Promise.all(chosen.map(async (pkg) => ({ id: pkg.id, scope: pkg.scope, device_ids: await deviceIds(pkg) })));
        job = await api("POST", "/api/updates/push", { packages });
      } catch (error) {
        host.replaceChildren(errorBox(error));
      }
    });
    pushing = false;
    sync();
    if (job) onPushed(job, chosen);
  };
  // The version each package goes to, from what its devices reported.
  const targetOf = async (pkg) => {
    const picked = new Set((await deviceIds(pkg)).map((id) => String(id).toLowerCase()));
    const devices = await devicesOf(pkg, ctx.memory);
    return pushTarget(pkg, devices.filter((device) => picked.has(String(device.device_id).toLowerCase())), devices);
  };
  const ask = async () => {
    const chosen = getPackages().filter((pkg) => ctx.selection.get(pkg.key));
    if (!chosen.length || chosen.length > MAX_PACKAGES) return;
    let targets;
    try {
      targets = new Map(await Promise.all(chosen.map(async (pkg) => [pkg.key, await targetOf(pkg)])));
    } catch (error) {
      host.replaceChildren(errorBox(error));
      return;
    }
    confirmInline(host, confirmContent(chosen, ctx.selection, targets), t("updates.push"), () => push(chosen));
  };
  const update = button(t("updates.update"), ask);
  const sync = () => {
    const chosen = getPackages().filter((pkg) => ctx.selection.get(pkg.key));
    const devices = chosen.reduce((sum, pkg) => sum + deviceCount(pkg, ctx.selection.get(pkg.key)), 0);
    count.textContent = t("updates.bar", { apps: chosen.length, devices });
    const tooMany = chosen.length > MAX_PACKAGES;
    limit.textContent = tooMany ? t("error.updates_too_many") : "";
    limit.hidden = !tooMany;
    update.disabled = pushing || !chosen.length || tooMany;
  };
  const limit = h("p", { class: "up-sub up-failed", hidden: true });
  const node = h("div", { class: "actions-bar up-bar", role: "region", "aria-label": t("updates.bar_label") }, host, limit, h("div", { class: "row" }, count, update));
  return { node, sync, setBusy: (value) => ((pushing = value), sync()) };
}

// ---------------------------------------------------------------- page

// `stay`: the person chose this sub-tab, so a locked one says so instead of moving on.
export async function showUpdates(flash = null, refresh = false, stay = false) {
  if (!config.updates) {
    if (config.windows_build && !stay) return showWindowsBuild();
    if (config.windows_versions && !stay) return showWindowsVersions();
    return showLocked("updates", "updates", subTabs("winget"));
  }
  setRoute("#/updates");
  drawNav("updates");
  const search = h("input", { type: "search", class: "grow", placeholder: t("updates.filter"), "aria-label": t("updates.filter") });
  const collection = h("div");
  const list = h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading")));
  const note = h("p", { class: "hint" });
  const pickNote = h("div");
  const progress = h("div");
  const barHost = h("div");
  const rulesHost = h("div");
  const listing = h("div", {}, h("div", { class: "row" }, search, button(t("inventory.refresh"), (event) => busy(event.target, () => load(true)), "ghost")), note, pickNote, progress, list, barHost);
  const ctx = { memory: new Map(), canPush: false, syncers: [], selection: null };
  const mine = currentScreen();
  let data = null;
  let bar = null;
  ctx.selection = makeSelection(() => {
    ctx.syncers.forEach((sync) => sync());
    bar?.sync();
  });

  const draw = () => {
    if (!data) return;
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = data.packages.filter((pkg) => {
      const text = `${pkg.name} ${pkg.id}`.toLowerCase();
      return words.every((word) => text.includes(word));
    });
    ctx.syncers = [];
    if (!rows.length) {
      list.replaceChildren(h("p", { class: "empty muted" }, t(words.length ? "apps.no_match" : "updates.empty")));
      return;
    }
    list.replaceChildren(packageTable(rows, ctx));
  };
  const done = (result) => {
    if (mine !== currentScreen()) return; // the person left the page meanwhile
    const scopes = result.created.map(scopeLabel).join(", ");
    const doneText = result.created.length ? t("updates.created", { scopes }) : t("updates.already");
    const message = result.assigned === false ? { error: true, text: t("updates.created_not_assigned") } : doneText;
    showUpdates(message, true);
  };
  const loadRules = async () => {
    try {
      const { rules, ended } = await api("GET", "/api/updates/rules");
      if (mine === currentScreen()) rulesHost.replaceChildren(...rulesTables(rules, ended));
    } catch (error) {
      if (mine === currentScreen()) rulesHost.replaceChildren(errorBox(error));
    }
  };
  const pushed = async (job, chosen) => {
    ctx.selection.clear();
    bar.setBusy(true);
    await followPush(progress, job.id, chosen);
    if (mine !== currentScreen()) return;
    bar.setBusy(false);
    // What the devices report and the rules changed: both are read again.
    await Promise.all([load(true), loadRules()]);
  };
  const load = async (reload = false) => {
    try {
      data = await api("GET", `/api/updates${reload ? "?refresh=true" : ""}`);
    } catch (error) {
      list.replaceChildren(errorBox(error));
      return;
    }
    if (mine !== currentScreen()) return;
    // Devices read before are old now: open rows read them again. What was picked goes too.
    if (reload) {
      ctx.memory.forEach((state) => { state.devices = null; });
      ctx.selection.picks.clear();
    }
    ctx.canPush = !!data.can_push;
    if (ctx.canPush && !bar) {
      bar = pushBar(ctx, () => data.packages, pushed);
      // A child of the listing itself: sticky only moves within its parent.
      barHost.replaceWith(bar.node);
    }
    pickNote.replaceChildren(ctx.canPush ? h("p", { class: "hint" }, t("updates.pick_hint")) : h("div", { class: "panel" }, lockedNote("device_groups")));
    note.textContent = t("updates.note", { time: when(data.fetched_at) });
    collection.replaceChildren(collectionPanel(data, done));
    // With no collector at all, the intro and the set-up are all there is to show.
    listing.hidden = !hasCollector(data.health);
    draw();
    bar?.sync();
  };

  search.addEventListener("input", draw);
  show(
    h("div", { class: "head" }, h("h1", {}, t("updates.title")), subTabs("winget")),
    flashBox(flash),
    h("p", { class: "hint sc-intro" }, t("updates.intro")),
    collection,
    listing,
    rulesHost,
  );
  return Promise.all([load(refresh), loadRules()]);
}
