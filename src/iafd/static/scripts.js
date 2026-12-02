// The Scripts section: detection and remediation scripts of Intune (deviceHealthScripts).
// Lists them, shows everything each device wrote (whole, in columns), creates, changes,
// assigns and deletes them. Shares the helpers of app.js.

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
  input,
  lockedNote,
  notes,
  pager,
  select,
  setRoute,
  show,
  showLocked,
  stageEditor,
  t,
  when,
  WORK,
} from "./app.js";

const TABS = { detections: "detection", remediations: "remediation" };
const DETECTION_STATES = {
  success: ["ok", "scripts.state_success"],
  fail: ["pilot", "scripts.state_fail"],
  scriptError: ["failed", "scripts.state_script_error"],
  pending: ["idle", "scripts.state_pending"],
  notApplicable: ["idle", "scripts.state_not_applicable"],
  unknown: ["idle", "scripts.state_unknown"],
};
const REMEDIATION_STATES = {
  success: ["ok", "scripts.fix_success"],
  remediationFailed: ["failed", "scripts.fix_failed"],
  scriptError: ["failed", "scripts.fix_script_error"],
  skipped: ["idle", "scripts.fix_skipped"],
  unknown: ["idle", "scripts.state_unknown"],
  unknownFutureValue: ["idle", "scripts.state_unknown"],
};
const SCHEDULE_TYPES = [
  ["daily", "scripts.schedule_daily"],
  ["hourly", "scripts.schedule_hourly"],
  ["once", "scripts.schedule_once"],
];
const TEMPLATE_TITLES = {
  blank: "template.blank",
  uptime: "template.uptime",
  installed_apps: "template.installed_apps",
  folder_size: "template.folder_size",
  windows_update: "template.windows_update",
};
const TEMPLATE_HINTS = {
  blank: "template.blank_hint",
  uptime: "template.uptime_hint",
  installed_apps: "template.installed_apps_hint",
  folder_size: "template.folder_size_hint",
  windows_update: "template.windows_update_hint",
};

function stateBadge(map, value) {
  const [cls, key] = map[value] || map.unknown;
  return h("span", { class: `badge ${cls}` }, t(key));
}

// A message at the top of a screen: a string (done), or { text, error } (to look at).
export function flashBox(flash) {
  if (!flash) return null;
  if (typeof flash === "string") return h("div", { class: "notice ok", role: "status" }, flash);
  return h("div", { class: `notice ${flash.error ? "error" : "ok"}`, role: flash.error ? "alert" : "status" }, flash.text);
}

// The separator a CSV export asks the server for: ";" for a French spreadsheet, else ",".
export const csvSeparator = () => (document.documentElement.lang === "fr" ? ";" : ",");

// ---------------------------------------------------------------- list

// How many devices are in each state, as a bar and as words.
function summaryBar(summary, kind) {
  if (summary.known === false) return h("span", { class: "muted" }, t("scripts.summary_unknown"));
  const parts = [
    ["ok", summary.ok, "scripts.count_ok"],
    kind === "remediation" ? ["fixed", summary.fixed, "scripts.count_fixed"] : null,
    // A remediation counts a fixed device among the issues too: only what is left is shown.
    kind === "remediation"
      ? ["issue", summary.unresolved, "scripts.count_issue_fix"]
      : ["issue", summary.issue, "scripts.count_issue"],
    ["error", summary.error, "scripts.count_error"],
    ["pending", summary.pending, "scripts.count_pending"],
  ].filter((part) => part && part[1]);
  const total = parts.reduce((sum, part) => sum + part[1], 0);
  if (!total) return h("span", { class: "muted" }, t("scripts.no_result_yet"));
  return h(
    "div",
    { class: "sc-summary" },
    h(
      "div",
      { class: "sc-bar", "aria-hidden": "true" },
      parts.map(([cls, count]) => h("span", { class: `sc-seg sc-${cls}`, style: `flex-grow:${count}` })),
    ),
    h(
      "span",
      { class: "sc-counts" },
      parts.map(([cls, count, key]) => h("span", { class: `sc-count sc-${cls}` }, t(key, { count }))),
    ),
  );
}

export async function showScripts(tab = "detections", flash = null) {
  if (!config.scripts) return showLocked("scripts", "scripts");
  if (!TABS[tab]) tab = "detections";
  setRoute(`#/scripts/${tab}`);
  drawNav("scripts");
  const search = h("input", { type: "search", class: "grow", placeholder: t("scripts.search"), "aria-label": t("scripts.search") });
  const body = h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading")));
  const note = h("p", { class: "hint" });
  const tabs = h("div", { class: "tabs" });
  const newButton = config.scripts_write ? button(t("scripts.new"), () => showScriptForm(null, TABS[tab])) : null;
  let scripts = [];

  const drawTabs = () => {
    const count = (kind) => scripts.filter((item) => item.kind === kind).length;
    tabs.replaceChildren(
      ...Object.entries(TABS).map(([key, kind]) =>
        h(
          "button",
          { type: "button", class: `tab ${tab === key ? "current" : ""}`, "aria-current": tab === key ? "page" : null, onclick: () => showScripts(key) },
          t(`scripts.tab_${kind}`),
          scripts.length ? h("span", { class: "sc-tab-count" }, String(count(kind))) : null,
        ),
      ),
    );
  };
  const draw = () => {
    const query = search.value.trim().toLowerCase();
    const rows = scripts.filter(
      (item) => item.kind === TABS[tab] && `${item.name} ${item.description} ${item.publisher}`.toLowerCase().includes(query),
    );
    if (!rows.length) {
      body.replaceChildren(h("p", { class: "empty muted" }, t(query ? "apps.no_match" : `scripts.empty_${TABS[tab]}`)));
      return;
    }
    body.replaceChildren(scriptTable(rows));
  };
  const load = async (refresh = false) => {
    try {
      const result = await api("GET", `/api/scripts${refresh ? "?refresh=true" : ""}`);
      scripts = result.scripts;
      note.textContent = t("scripts.note", { time: when(result.fetched_at) });
    } catch (error) {
      body.replaceChildren(errorBox(error));
      return;
    }
    drawTabs();
    draw();
  };

  search.addEventListener("input", draw);
  drawTabs();
  show(
    h("div", { class: "head" }, h("h1", {}, t("scripts.title")), tabs, newButton),
    flashBox(flash),
    h("p", { class: "hint sc-intro" }, t(`scripts.intro_${TABS[tab]}`)),
    h("div", { class: "row" }, search, button(t("inventory.refresh"), (event) => busy(event.target, () => load(true)), "ghost")),
    note,
    body,
    config.scripts_write ? null : h("div", { class: "panel" }, lockedNote("scripts_write")),
  );
  return load();
}

function scriptTable(rows) {
  const headers = [t("apps.name"), t("apps.publisher"), t("scripts.devices"), t("scripts.last_run")];
  return plainTable(
    headers,
    rows.map((item) =>
      h(
        "tr",
        {},
        h(
          "td",
          {},
          button(item.name, () => showScript(item.id), "linkish"),
          item.read_only ? [" ", h("span", { class: "badge info" }, t("scripts.read_only"))] : null,
          item.description ? h("div", { class: "muted sc-desc" }, item.description) : null,
        ),
        h("td", {}, item.publisher || "—"),
        h("td", { class: "sc-summary-cell" }, summaryBar(item.summary, item.kind)),
        h("td", {}, when(item.summary.last_run)),
      ),
    ),
  );
}

// Same layout as the table of app.js; headers may be controls (sortable columns).
function plainTable(headers, rows, labels = headers) {
  for (const row of rows) {
    if (row.classList.contains("sc-detail")) continue;
    row.setAttribute("role", "row");
    [...row.children].forEach((cell, index) => {
      cell.setAttribute("role", "cell");
      if (typeof labels[index] === "string" && labels[index]) cell.dataset.label = labels[index];
    });
  }
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { role: "table" },
      h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, headers.map((label) => h("th", { role: "columnheader" }, label)))),
      h("tbody", { role: "rowgroup" }, rows),
    ),
  );
}

// ---------------------------------------------------------------- one script

export async function showScript(scriptId, flash = null, part = "results") {
  if (!config.scripts) return showLocked("scripts", "scripts");
  setRoute(`#/scripts/${encodeURIComponent(scriptId)}`);
  // An answer that comes after the person moved on must not bring this screen back.
  const mine = currentScreen();
  drawNav("scripts");
  show(h("div", { class: "head" }, h("h1", {}, t("scripts.title"))), h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading"))));
  let detail;
  try {
    detail = await api("GET", `/api/scripts/${encodeURIComponent(scriptId)}`);
  } catch (error) {
    if (mine !== currentScreen()) return;
    show(h("div", { class: "head" }, h("h1", {}, t("scripts.title"))), errorBox(error), button(t("action.back_to_list"), () => showScripts(), "ghost"));
    return;
  }
  if (mine !== currentScreen()) return;
  const script = detail.script;
  const canWrite = config.scripts_write && !script.read_only;
  const host = h("div");
  const confirmHost = h("div");
  const parts = {
    results: () => resultsPanel(script),
    script: () => sourcePanel(script, canWrite),
    assignments: () => assignmentsPanel(script, detail.assignments, canWrite),
  };
  const switcher = h("div", { class: "tabs" });
  const open = (key) => {
    switcher.replaceChildren(
      ...Object.keys(parts).map((name) =>
        h("button", { type: "button", class: `tab ${name === key ? "current" : ""}`, "aria-current": name === key ? "page" : null, onclick: () => open(name) }, t(`scripts.part_${name}`)),
      ),
    );
    host.replaceChildren(parts[key]());
  };
  const tabKey = script.kind === "remediation" ? "remediations" : "detections";
  show(
    h(
      "div",
      { class: "head" },
      h("h1", {}, script.name, " ", h("span", { class: `badge ${script.kind === "remediation" ? "pilot" : "info"}` }, t(`scripts.kind_${script.kind}`))),
      button(t("action.back_to_list"), () => showScripts(tabKey), "ghost"),
      canWrite ? button(t("scripts.delete"), () => askDelete(script, confirmHost), "danger") : null,
    ),
    flashBox(flash),
    confirmHost,
    h(
      "div",
      { class: "panel sc-facts" },
      script.description ? h("p", {}, script.description) : null,
      h(
        "dl",
        { class: "sc-dl" },
        h("dt", {}, t("apps.publisher")), h("dd", {}, script.publisher || "—"),
        h("dt", {}, t("scripts.run_as")), h("dd", {}, t(script.run_as === "user" ? "scripts.run_as_user" : "scripts.run_as_system")),
        h("dt", {}, t("scripts.last_run")), h("dd", {}, when(script.summary.last_run)),
        h("dt", {}, t("scripts.devices")), h("dd", {}, summaryBar(script.summary, script.kind)),
      ),
      script.read_only ? h("p", { class: "hint" }, t("scripts.read_only_hint")) : null,
    ),
    h("div", { class: "row sc-parts" }, switcher),
    host,
  );
  open(parts[part] ? part : "results");
}

function askDelete(script, host) {
  const typed = input("", { "aria-label": t("scripts.delete_type"), autocomplete: "off" });
  const message = h("div");
  const content = h(
    "div",
    {},
    h("p", {}, t("scripts.delete_confirm", { name: script.name })),
    field(t("scripts.delete_type"), typed),
    message,
  );
  confirmInline(host, content, t("scripts.delete"), async (control) => {
    try {
      await busy(control, () => api("POST", `/api/scripts/${encodeURIComponent(script.id)}/delete`, { confirm: typed.value }));
      showScripts(script.kind === "remediation" ? "remediations" : "detections", t("scripts.deleted", { name: script.name }));
    } catch (error) {
      host.replaceChildren(errorBox(error));
    }
  });
  typed.focus();
}

// ---------------------------------------------------------------- results

function resultsPanel(script) {
  const remediation = script.kind === "remediation";
  const state = { view: "devices", sort: "", desc: false, page: 1 };
  const search = h("input", { type: "search", class: "grow", placeholder: t("scripts.search_results"), "aria-label": t("scripts.search_results") });
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  const note = h("p", { class: "hint" });
  const viewHost = h("div", { class: "tabs" });
  const exportLink = h("a", { class: "btn ghost", download: "" }, t("scripts.export_csv"));
  let request = 0;

  const params = (extra = {}) => {
    const values = new URLSearchParams({ q: search.value, view: state.view, sort: state.sort, desc: String(state.desc), ...extra });
    return values;
  };
  const syncExport = () => {
    exportLink.href = `/api/scripts/${encodeURIComponent(script.id)}/results.csv?${params({ sep: csvSeparator() })}`;
  };
  const sortBy = (key) => {
    state.desc = state.sort === key ? !state.desc : false;
    state.sort = key;
    load(1);
  };
  const load = async (page = state.page, refresh = false) => {
    state.page = page;
    syncExport();
    const mine = ++request;
    const query = params({ page });
    if (refresh) query.set("refresh", "true");
    let result;
    try {
      result = await api("GET", `/api/scripts/${encodeURIComponent(script.id)}/results?${query}`);
    } catch (error) {
      if (mine === request) body.replaceChildren(errorBox(error));
      return;
    }
    if (mine !== request) return; // a newer search answered first
    note.textContent = `${t("scripts.results_note", { total: result.total })} ${t("scripts.note", { time: when(result.fetched_at) })}`;
    drawViews(result.has_items);
    if (!result.total) {
      body.replaceChildren(h("p", { class: "empty muted" }, t(search.value ? "apps.no_match" : "scripts.no_result_yet")));
      return;
    }
    body.replaceChildren(resultsTable(result, state, sortBy, remediation), pager(result, (next) => load(next)) || "");
  };
  const drawViews = (hasItems) => {
    if (!hasItems) {
      viewHost.replaceChildren();
      return;
    }
    const view = (key, label) =>
      h("button", { type: "button", class: `tab ${state.view === key ? "current" : ""}`, "aria-pressed": String(state.view === key), onclick: () => { state.view = key; state.sort = ""; load(1); } }, label);
    viewHost.replaceChildren(view("devices", t("scripts.view_devices")), view("items", t("scripts.view_items")));
  };

  let timer;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => load(1), 250);
  });
  load(1);
  return h(
    "div",
    { class: "panel" },
    h("div", { class: "row" }, search, viewHost, button(t("inventory.refresh"), (event) => busy(event.target, () => load(1, true)), "ghost"), exportLink),
    note,
    body,
  );
}

function sortHeader(label, key, state, sortBy) {
  const active = state.sort === key;
  const arrow = active ? (state.desc ? " ↓" : " ↑") : "";
  return h(
    "button",
    { type: "button", class: `linkish sc-sort ${active ? "active" : ""}`, "aria-sort": active ? (state.desc ? "descending" : "ascending") : null, onclick: () => sortBy(key) },
    label,
    arrow,
  );
}

// The columns of the results: the device and its states, then what the script wrote.
// A detection shows one column per field of its output; a remediation shows what the
// detection found before and after, and the error of the remediation, side by side.
function resultColumns(result, remediation) {
  // A short value stays on one line; a long one wraps and is still shown whole.
  const value = (text, extra = "") => {
    // Free text and the before / after columns may wrap: they share the width.
    const short = !extra.includes("sc-text") && (text || "").length <= 40 && !(text || "").includes("\n");
    return h("td", { class: `sc-value ${short ? "sc-nowrap" : ""} ${extra}` }, text || "");
  };
  // The device with its user under it, the state with its time under it: the room
  // goes to what the script wrote.
  const columns = [
    {
      label: t("inventory.device"),
      sort: "device",
      cell: (row) =>
        h(
          "td",
          { class: "sc-nowrap" },
          row.device || h("span", { class: "mono muted" }, row.device_id),
          row.user ? h("div", { class: "muted sc-sub" }, row.user) : null,
        ),
    },
    {
      // A remediation shows its own state under the one of the detection.
      label: t(remediation ? "scripts.states" : "scripts.detection_state"),
      sort: "detection",
      cell: (row) =>
        h(
          "td",
          { class: "sc-nowrap" },
          h("div", { class: "sc-badges" }, stateBadge(DETECTION_STATES, row.detection), remediation ? stateBadge(REMEDIATION_STATES, row.remediation) : null),
          h("div", { class: "muted sc-sub" }, when(row.updated)),
        ),
    },
  ];
  if (remediation) {
    columns.push(
      { label: t("scripts.before"), cell: (row) => value(row.pre_output || row.detection_error, "sc-text") },
      { label: t("scripts.after"), cell: (row) => value(row.post_output || row.post_error, "sc-text") },
      { label: t("scripts.error_remediation"), cell: (row) => value(row.remediation_error, "sc-text sc-error") },
    );
    return columns;
  }
  for (const name of result.columns) {
    columns.push({ label: name, sort: `f:${name}`, cell: (row) => value(row.fields[name]) });
  }
  if (!result.columns.length || result.items.some((row) => row.format === "text")) {
    columns.push({
      label: t("scripts.output"),
      cell: (row) => value(row.format === "text" ? row.output : row.detection_error, "sc-text"),
    });
  }
  return columns;
}

function resultsTable(result, state, sortBy, remediation) {
  const columns = resultColumns(result, remediation);
  const labels = [...columns.map((column) => column.label), ""];
  const headers = [...columns.map((column) => (column.sort ? sortHeader(column.label, column.sort, state, sortBy) : column.label)), ""];
  const rows = [];
  for (const row of result.items) {
    const detail = h("tr", { class: "sc-detail", hidden: true }, h("td", { colSpan: labels.length }, outputs(row, remediation)));
    const toggle = button(t("scripts.show_all"), () => {
      detail.hidden = !detail.hidden;
      toggle.setAttribute("aria-expanded", String(!detail.hidden));
      toggle.textContent = t(detail.hidden ? "scripts.show_all" : "scripts.hide_all");
    }, "ghost small");
    toggle.setAttribute("aria-expanded", "false");
    rows.push(h("tr", {}, ...columns.map((column) => column.cell(row)), h("td", { class: "actions" }, toggle)), detail);
  }
  return plainTable(headers, rows, labels);
}

// Everything the scripts wrote on one device, whole, with a button to copy each part.
function outputs(row, remediation) {
  const blocks = remediation
    ? [
        ["scripts.output_before", row.pre_output],
        ["scripts.error_detection", row.detection_error],
        ["scripts.error_remediation", row.remediation_error],
        ["scripts.output_after", row.post_output],
        ["scripts.error_after", row.post_error],
      ]
    : [
        ["scripts.output", row.pre_output || row.output],
        ["scripts.error_detection", row.detection_error],
      ];
  const shown = blocks.filter(([, text]) => text);
  if (!shown.length) return h("p", { class: "muted" }, t("scripts.nothing_written"));
  return h(
    "div",
    { class: "sc-outputs" },
    shown.map(([key, text]) =>
      h(
        "div",
        { class: "sc-output" },
        h("div", { class: "row" }, h("strong", {}, t(key)), h("span", { class: "spacer" }), copyButton(text)),
        h("pre", { class: "sc-pre" }, prettyJson(text)),
      ),
    ),
    row.synced ? h("p", { class: "hint" }, t("scripts.synced", { time: when(row.synced) })) : null,
  );
}

function prettyJson(text) {
  const trimmed = text.trim();
  if (!/^[[{]/.test(trimmed)) return text;
  try {
    return JSON.stringify(JSON.parse(trimmed), null, 2);
  } catch {
    return text;
  }
}

function copyButton(text) {
  const node = button(t("scripts.copy"), async () => {
    try {
      await navigator.clipboard.writeText(text);
      node.textContent = t("scripts.copied");
    } catch {
      node.textContent = t("scripts.copy_failed");
    }
    setTimeout(() => { node.textContent = t("scripts.copy"); }, 2000);
  }, "ghost small");
  return node;
}

// ---------------------------------------------------------------- script and assignments

function sourcePanel(script, canWrite) {
  return h(
    "div",
    { class: "panel" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, t("scripts.detection_script")), copyButton(script.detection_script), canWrite ? button(t("scripts.edit"), () => showScriptForm(script)) : null),
    h("pre", { class: "sc-pre sc-code" }, script.detection_script || "—"),
    script.kind === "remediation"
      ? [
          h("div", { class: "row" }, h("h2", { class: "grow" }, t("scripts.remediation_script")), copyButton(script.remediation_script)),
          h("pre", { class: "sc-pre sc-code" }, script.remediation_script),
        ]
      : null,
    h("p", { class: "hint" }, t(script.run_32bit ? "scripts.runs_32bit" : "scripts.runs_64bit"), " ", t(script.signature_check ? "scripts.signature_on" : "scripts.signature_off")),
  );
}

function scheduleText(schedule) {
  if (!schedule) return "—";
  if (schedule.type === "hourly") return t("scripts.every_hours", { count: schedule.interval });
  const time = `${schedule.time}${schedule.utc ? " UTC" : ""}`;
  if (schedule.type === "once") return t("scripts.once_at", { date: schedule.date, time });
  if (schedule.type === "daily") return t("scripts.every_days", { count: schedule.interval, time });
  return t("scripts.schedule_other");
}

function assignmentLabel(item) {
  if (item.type === "allDevices") return t("target.all_devices");
  if (item.type === "allUsers") return t("target.all_users");
  const name = item.name ? `${item.name} (${item.id})` : item.id;
  return item.type === "exclusion" ? t("scripts.excluded", { name }) : name;
}

function assignmentsPanel(script, assignments, canWrite) {
  const rows = assignments.map((item) =>
    h(
      "tr",
      {},
      h("td", {}, assignmentLabel(item), item.filter_id ? h("div", { class: "muted mono" }, t("scripts.filter", { id: item.filter_id, mode: item.filter_type })) : null),
      h("td", {}, item.type === "exclusion" ? "—" : scheduleText(item.schedule)),
      script.kind === "remediation" ? h("td", {}, item.remediate ? t("scripts.yes") : t("scripts.no")) : null,
    ),
  );
  const headers = [t("scripts.target"), t("scripts.schedule"), script.kind === "remediation" ? t("scripts.runs_remediation") : null].filter(Boolean);
  return h(
    "div",
    { class: "panel" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, t("scripts.part_assignments")), canWrite ? button(t("scripts.edit_assignments"), () => showAssignForm(script, assignments)) : null),
    assignments.length ? plainTable(headers, rows) : h("p", { class: "empty muted" }, t("scripts.not_assigned")),
  );
}

// ---------------------------------------------------------------- forms

let editors = 0;

function checkbox(label, checked) {
  const control = h("input", { type: "checkbox", checked: !!checked });
  return { node: h("label", { class: "check" }, control, h("span", {}, label)), get: () => control.checked };
}

// A text area for a script, with a button to read a .ps1 file into it.
function scriptArea(label, value, hint) {
  const uid = `sc-${++editors}`;
  const area = h("textarea", { id: uid, class: "mono sc-editor", spellcheck: false, value: value || "", rows: 14 });
  const file = h("input", { type: "file", accept: ".ps1,.txt", hidden: true });
  const pick = button(t("scripts.import_file"), () => file.click(), "ghost small");
  file.addEventListener("change", async () => {
    const chosen = file.files?.[0];
    if (chosen) area.value = (await chosen.text()).replace(/^\uFEFF/, "");
    file.value = "";
  });
  return {
    area,
    node: h(
      "div",
      { class: "sc-area" },
      h("div", { class: "row" }, h("label", { class: "ge-label grow", for: uid }, label), pick, file),
      area,
      hint ? h("p", { class: "hint" }, hint) : null,
    ),
  };
}

function scheduleEditor(schedule) {
  const value = schedule || { type: "daily", interval: 1, time: "08:00", date: "", utc: false };
  const type = select(SCHEDULE_TYPES.map(([key, label]) => [key, t(label)]), value.type === "other" ? "daily" : value.type);
  const interval = h("input", { type: "number", min: 1, max: 23, value: value.interval || 1, class: "sc-small" });
  const time = h("input", { type: "time", value: value.time || "08:00", class: "sc-small" });
  const date = h("input", { type: "date", value: value.date || new Date().toISOString().slice(0, 10), class: "sc-small" });
  const utc = checkbox(t("scripts.utc"), value.utc);
  const intervalField = h("label", { class: "field" }, h("span", {}, t("scripts.interval")), interval);
  const timeField = h("label", { class: "field" }, h("span", {}, t("scripts.time")), time);
  const dateField = h("label", { class: "field" }, h("span", {}, t("scripts.date")), date);
  const sync = () => {
    intervalField.hidden = type.value === "once";
    timeField.hidden = type.value === "hourly";
    utc.node.hidden = type.value === "hourly";
    dateField.hidden = type.value !== "once";
  };
  type.addEventListener("change", sync);
  sync();
  return {
    node: h("div", { class: "sc-schedule" }, h("label", { class: "field" }, h("span", {}, t("scripts.schedule")), type), intervalField, timeField, dateField, utc.node),
    value: () => ({ type: type.value, interval: Number(interval.value) || 1, time: time.value, date: date.value, utc: utc.get() }),
  };
}

// The targets chosen in a group editor, each with the one schedule of the form.
// Exclusions and assignment filters already on the script are kept as they are.
function targetsFor(editor, schedule, kept = []) {
  const filters = new Map(kept.filter((item) => item.filter_id).map((item) => [(item.id || item.type).toLowerCase(), item]));
  const chosen = editor.value().targets.map((target) => {
    const old = filters.get((target.id || target.type).toLowerCase());
    return { type: target.type, id: target.id, schedule: schedule.value(), filter_id: old?.filter_id, filter_type: old?.filter_type };
  });
  const exclusions = kept.filter((item) => item.type === "exclusion").map((item) => ({ type: "exclusion", id: item.id }));
  return [...chosen, ...exclusions];
}

function templatePicker(onRendered) {
  const uid = `sc-${++editors}`;
  const message = h("div");
  const paramsHost = h("div");
  const hint = h("p", { class: "hint" });
  const choice = select(Object.entries(TEMPLATE_TITLES).map(([key, label]) => [key, t(label)]), "blank", { id: uid });
  const names = h("textarea", { rows: 3, placeholder: "Chrome\nZoom" });
  const paths = h("textarea", { rows: 3, value: "C:\\Users\n%SystemRoot%\\Temp" });
  const generate = button(t("template.generate"), async (event) => {
    message.replaceChildren();
    const settings = choice.value === "installed_apps" ? { names: names.value } : choice.value === "folder_size" ? { paths: paths.value } : {};
    try {
      const result = await busy(event.target, () => api("POST", `/api/scripts/templates/${choice.value}`, settings));
      onRendered(choice.value, result.script);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  }, "ghost");
  const sync = () => {
    hint.replaceChildren(t(TEMPLATE_HINTS[choice.value]));
    generate.hidden = choice.value === "blank";
    paramsHost.replaceChildren(
      choice.value === "installed_apps" ? field(t("template.names"), names, t("template.names_hint")) : "",
      choice.value === "folder_size" ? field(t("template.paths"), paths, t("template.paths_hint")) : "",
    );
  };
  choice.addEventListener("change", sync);
  sync();
  return h("div", { class: "panel" }, h("h2", {}, t("template.title")), h("label", { class: "field" }, h("span", {}, t("template.choose")), choice), hint, paramsHost, h("div", { class: "row" }, generate), message);
}

// A new script (``existing`` null) or the change of one.
export function showScriptForm(existing, kind = "detection") {
  setRoute(WORK);
  drawNav("scripts");
  const isNew = !existing;
  const name = input(existing?.name || "", { required: true, maxLength: 200 });
  const description = h("textarea", { value: existing?.description || "", maxLength: 1500, rows: 2 });
  const publisher = input(existing?.publisher || "", { maxLength: 200 });
  const detection = scriptArea(t("scripts.detection_script"), existing?.detection_script, t("scripts.detection_hint"));
  const remediation = scriptArea(t("scripts.remediation_script"), existing?.remediation_script, t("scripts.remediation_hint"));
  const withRemediation = checkbox(t("scripts.with_remediation"), isNew ? kind === "remediation" : existing.kind === "remediation");
  const runAs = select([["system", t("scripts.run_as_system")], ["user", t("scripts.run_as_user")]], existing?.run_as || "system");
  const run32 = checkbox(t("scripts.run_32bit"), existing?.run_32bit);
  const signature = checkbox(t("scripts.signature_check"), existing?.signature_check);
  const message = h("div", { role: "alert" });
  const syncRemediation = () => { remediation.node.hidden = !withRemediation.get(); };
  withRemediation.node.querySelector("input").addEventListener("change", syncRemediation);
  syncRemediation();

  const editor = isNew ? stageEditor(t("scripts.targets"), t("scripts.targets_hint"), null, { noIntent: true }) : null;
  const schedule = isNew ? scheduleEditor(null) : null;
  const picker = isNew
    ? templatePicker((id, script) => {
        detection.area.value = script;
        if (!name.value.trim()) name.value = t(TEMPLATE_TITLES[id]);
      })
    : null;

  const save = button(t(isNew ? "scripts.create" : "scripts.save"), async (event) => {
    message.replaceChildren();
    const form = {
      name: name.value,
      description: description.value,
      publisher: publisher.value,
      detection: detection.area.value,
      remediation: withRemediation.get() ? remediation.area.value : "",
      run_as: runAs.value,
      run_32bit: run32.get(),
      signature_check: signature.get(),
    };
    try {
      if (isNew) {
        const created = await busy(event.target, () => api("POST", "/api/scripts", { script: form, targets: targetsFor(editor, schedule) }));
        // The script exists even when its assignment was refused: open it, never create it twice.
        const refused = created.assigned === false;
        showScript(
          created.id,
          refused ? { error: true, text: t("scripts.created_not_assigned", { name: form.name }) } : t("scripts.created", { name: form.name }),
          refused ? "assignments" : "results",
        );
      } else {
        const changed = await busy(event.target, () => api("PATCH", `/api/scripts/${encodeURIComponent(existing.id)}`, form));
        const saved = t(changed.changed.length ? "scripts.saved" : "scripts.unchanged");
        const realigned = changed.realigned ? ` ${t("scripts.realigned", { count: changed.realigned })}` : "";
        showScript(existing.id, saved + realigned, "script");
      }
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });
  const cancel = button(t("action.cancel"), () => (isNew ? showScripts(kind === "remediation" ? "remediations" : "detections") : showScript(existing.id, null, "script")), "ghost");
  show(
    h("div", { class: "head" }, h("h1", {}, t(isNew ? "scripts.new_title" : "scripts.edit_title", { name: existing?.name || "" }))),
    picker,
    h(
      "div",
      { class: "panel" },
      field(t("scripts.name"), name),
      field(t("scripts.description"), description),
      field(t("apps.publisher"), publisher, t("scripts.publisher_hint")),
      detection.node,
      withRemediation.node,
      remediation.node,
      field(t("scripts.run_as"), runAs),
      run32.node,
      signature.node,
      notes(t("scripts.output_limit"), t("scripts.output_json")),
    ),
    isNew ? h("div", { class: "panel" }, h("h2", {}, t("scripts.part_assignments")), editor.node, schedule.node, notes(t("scripts.assign_later"))) : null,
    message,
    h("div", { class: "row end" }, cancel, save),
  );
  name.focus();
}

function showAssignForm(script, assignments) {
  setRoute(WORK);
  drawNav("scripts");
  const included = assignments.filter((item) => ["group", "allDevices", "allUsers"].includes(item.type));
  const editor = stageEditor(t("scripts.targets"), t("scripts.targets_hint"), { targets: included.map((item) => ({ type: item.type, id: item.id, name: item.name })) }, { noIntent: true });
  const schedule = scheduleEditor(included.find((item) => item.schedule)?.schedule || null);
  const kept = assignments.filter((item) => item.type === "exclusion" || item.filter_id);
  // Saving replaces every assignment: one this form cannot show would be lost.
  const unknown = assignments.filter((item) => !["group", "allDevices", "allUsers", "exclusion"].includes(item.type));
  if (unknown.length) {
    show(
      h("div", { class: "head" }, h("h1", {}, t("scripts.assign_title", { name: script.name }))),
      h("div", { class: "notice error", role: "alert" }, t("scripts.unknown_targets")),
      h("div", { class: "row" }, button(t("action.back"), () => showScript(script.id, null, "assignments"), "ghost")),
    );
    return;
  }
  const schedules = new Set(included.map((item) => JSON.stringify(item.schedule)));
  const message = h("div", { role: "alert" });
  const save = button(t("scripts.save_assignments"), async (event) => {
    message.replaceChildren();
    try {
      const done = await busy(event.target, () => api("PUT", `/api/scripts/${encodeURIComponent(script.id)}/assignments`, { targets: targetsFor(editor, schedule, kept) }));
      showScript(script.id, t("scripts.assigned", { count: done.assigned }), "assignments");
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });
  show(
    h("div", { class: "head" }, h("h1", {}, t("scripts.assign_title", { name: script.name }))),
    h(
      "div",
      { class: "panel" },
      editor.node,
      schedule.node,
      schedules.size > 1 ? h("div", { class: "notice error", role: "alert" }, t("scripts.mixed_schedules")) : null,
      notes(
        t("scripts.schedule_for_all"),
        kept.length ? t("scripts.kept_exclusions") : null,
        script.kind === "remediation" ? t("scripts.remediation_runs") : null,
      ),
    ),
    message,
    h("div", { class: "row end" }, button(t("action.cancel"), () => showScript(script.id, null, "assignments"), "ghost"), save),
  );
}
