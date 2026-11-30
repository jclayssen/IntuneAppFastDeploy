// The Updates section: the winget updates waiting on the devices, per application.
// Two detection scripts (device scope, user scope) collect them; the server reads what the
// devices wrote. Everything shown here comes from devices: it is only ever set as text.

import {
  api,
  busy,
  button,
  config,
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

const SCOPES = {
  machine: ["info", "updates.scope_machine"],
  user: ["pilot", "updates.scope_user"],
};
const ERROR_KEYS = {
  no_winget: "updates.error_no_winget",
  winget_too_old: "updates.error_winget_too_old",
  winget_failed: "updates.error_winget_failed",
  timeout: "updates.error_timeout",
  parse_failed: "updates.error_parse_failed",
  script_error: "updates.error_script_error",
};
const OTHER_ERROR = "updates.error_other";
const DEFAULT_TIME = "09:00";

function scopeLabel(scope) {
  return SCOPES[scope] ? t(SCOPES[scope][1]) : scope;
}

function scopeBadge(scope) {
  const cls = SCOPES[scope] ? SCOPES[scope][0] : "idle";
  return h("span", { class: `badge ${cls}` }, scopeLabel(scope));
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

// ---------------------------------------------------------------- packages

function installedLine(installed) {
  const versions = Object.entries(installed || {}).sort((a, b) => b[1] - a[1]);
  return versions.map(([version, count]) => `${version} (${count})`).join(", ");
}

// In the user scope, the user is the name the device itself wrote: it says so.
function deviceTable(devices, available, scope) {
  if (!devices.length) return h("p", { class: "muted" }, t("updates.no_devices"));
  const user = t(scope === "user" ? "updates.col_user_reported" : "updates.col_user");
  const headers = [t("updates.col_device"), user, t("updates.col_installed"), t("updates.col_reported")];
  const rows = devices.map((device) =>
    h(
      "tr",
      {},
      h("td", {}, device.device || h("span", { class: "mono muted" }, device.device_id)),
      h("td", {}, device.user || "—"),
      h("td", { class: "sc-nowrap" }, `${device.installed} → ${device.available || available}`),
      h("td", {}, when(device.reported_at), device.stale ? [" ", h("span", { class: "badge idle" }, t("updates.stale_badge"))] : null),
    ),
  );
  return table(headers, rows);
}

let detailIds = 0;

// One package: its row, and a hidden row under it that loads its devices the first time.
// What was opened and loaded is kept in ``memory`` (by package), so a new filter does not lose it.
function packageRows(pkg, columns, memory) {
  const state = memory.get(pkg.key) || { open: false, devices: null };
  memory.set(pkg.key, state);
  const body = h("td", { colSpan: columns });
  const detail = h("tr", { class: "sc-detail", id: `up-detail-${++detailIds}`, hidden: !state.open }, body);
  const showBody = (content) => body.replaceChildren(content);
  const load = async () => {
    showBody(h("p", { class: "muted" }, t("apps.loading")));
    try {
      const query = new URLSearchParams({ scope: pkg.scope, id: pkg.id });
      const result = await api("GET", `/api/updates/devices?${query}`);
      state.devices = result.devices;
      showBody(deviceTable(state.devices, pkg.available, pkg.scope));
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
  if (state.devices) showBody(deviceTable(state.devices, pkg.available, pkg.scope));
  else if (state.open) load();
  const row = h(
    "tr",
    {},
    h("td", {}, h("strong", {}, pkg.name)),
    h("td", {}, h("code", { class: "mono" }, pkg.id)),
    h("td", {}, scopeBadge(pkg.scope)),
    h("td", {}, pkg.available || "—", h("div", { class: "muted up-sub" }, "← ", installedLine(pkg.installed))),
    h("td", {}, String(pkg.devices), pkg.stale ? h("div", { class: "muted up-sub" }, t("updates.stale_note", { count: pkg.stale })) : null),
    h("td", { class: "actions" }, toggle),
  );
  return { row, detail };
}

function packageTable(packages, memory) {
  const headers = [t("updates.col_app"), t("updates.col_id"), t("updates.col_scope"), t("updates.col_available"), t("updates.col_devices"), ""];
  const pairs = packages.map((pkg) => packageRows(pkg, headers.length, memory));
  const node = table(headers, pairs.map((pair) => pair.row));
  // The hidden rows are not cells of the card layout: they join the table after its roles are set.
  pairs.forEach((pair) => pair.row.after(pair.detail));
  return node;
}

// ---------------------------------------------------------------- page

export async function showUpdates(flash = null, refresh = false) {
  if (!config.updates) return showLocked("updates", "updates");
  setRoute("#/updates");
  drawNav("updates");
  const search = h("input", { type: "search", class: "grow", placeholder: t("updates.filter"), "aria-label": t("updates.filter") });
  const collection = h("div");
  const list = h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading")));
  const note = h("p", { class: "hint" });
  const listing = h("div", {}, h("div", { class: "row" }, search, button(t("inventory.refresh"), (event) => busy(event.target, () => load(true)), "ghost")), note, list);
  const memory = new Map();
  const mine = currentScreen();
  let data = null;

  const draw = () => {
    if (!data) return;
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = data.packages.filter((pkg) => {
      const text = `${pkg.name} ${pkg.id}`.toLowerCase();
      return words.every((word) => text.includes(word));
    });
    if (!rows.length) {
      list.replaceChildren(h("p", { class: "empty muted" }, t(words.length ? "apps.no_match" : "updates.empty")));
      return;
    }
    list.replaceChildren(packageTable(rows, memory));
  };
  const done = (result) => {
    if (mine !== currentScreen()) return; // the person left the page meanwhile
    const scopes = result.created.map(scopeLabel).join(", ");
    const doneText = result.created.length ? t("updates.created", { scopes }) : t("updates.already");
    const message = result.assigned === false ? { error: true, text: t("updates.created_not_assigned") } : doneText;
    showUpdates(message, true);
  };
  const load = async (reload = false) => {
    try {
      data = await api("GET", `/api/updates${reload ? "?refresh=true" : ""}`);
    } catch (error) {
      list.replaceChildren(errorBox(error));
      return;
    }
    // Devices read before are old now: open rows read them again.
    if (reload) memory.forEach((state) => { state.devices = null; });
    note.textContent = t("updates.note", { time: when(data.fetched_at) });
    collection.replaceChildren(collectionPanel(data, done));
    // With no collector at all, the intro and the set-up are all there is to show.
    listing.hidden = !hasCollector(data.health);
    draw();
  };

  search.addEventListener("input", draw);
  show(
    h("div", { class: "head" }, h("h1", {}, t("updates.title"))),
    flashBox(flash),
    h("p", { class: "hint sc-intro" }, t("updates.intro")),
    collection,
    listing,
  );
  return load(refresh);
}
