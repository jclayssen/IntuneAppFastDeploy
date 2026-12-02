// The Windows versions sub-tab of Updates: every Windows device with the monthly security
// update it has reached and how far behind it is, for following up users by hand. It only
// reads: the device name opens the Intune portal, where Sync and Restart are.
// Names, users, versions and what the devices reported come from Graph: only ever set as text.

import { api, busy, button, config, currentScreen, drawNav, errorBox, field, h, select, setRoute, show, showLocked, t, when } from "./app.js";
import { flashBox } from "./scripts.js";
import { subTabs } from "./windowsbuild.js";
import { STATES, deviceTable, groupLabel, hotpatchNote, scriptsNote, summaryPanel } from "./windowsversionsparts.js";

// How many devices the list draws at once; the rest comes with "Show more".
const PAGE = 200;
const EXPORT_URL = "/api/windows-versions/export";

const head = () => h("div", { class: "head" }, h("h1", {}, t("updates.title")), subTabs("versions"));

// ---------------------------------------------------------------- filters

function checkbox(label) {
  const control = h("input", { type: "checkbox" });
  return { control, node: h("label", { class: "check" }, control, h("span", {}, label)) };
}

function filterControls(groups, changed) {
  const version = select([["", t("winver.all_versions")], ...groups.map((group) => [group.key, groupLabel(group.key)])], "");
  const state = select([["", t("winver.all_states")], ...Object.entries(STATES).map(([key, [, label]]) => [key, t(label)])], "");
  const search = h("input", { type: "search", autocomplete: "off" });
  const exploited = checkbox(t("winver.filter_exploited"));
  const restart = checkbox(t("winver.restart_pending"));
  const stale = checkbox(t("winver.not_syncing"));
  for (const control of [version, state, exploited.control, restart.control, stale.control]) control.addEventListener("change", changed);
  search.addEventListener("input", changed);
  const node = h(
    "div",
    { class: "wv-filters" },
    h("div", { class: "wv-fields" }, field(t("winver.col_version"), version), field(t("winver.col_state"), state), field(t("winver.search"), search)),
    h("div", { class: "row wv-flags" }, exploited.node, restart.node, stale.node),
  );
  const value = () => ({
    version: version.value,
    state: state.value,
    exploited: exploited.control.checked,
    restart: restart.control.checked,
    stale: stale.control.checked,
    words: search.value.toLowerCase().split(/\s+/).filter(Boolean),
  });
  return { node, value };
}

function matches(row, chosen) {
  if (chosen.version && row.group !== chosen.version) return false;
  if (chosen.state && row.state !== chosen.state) return false;
  if (chosen.exploited && !row.exploited.length) return false;
  if (chosen.restart && row.report?.reboot_pending !== true) return false;
  if (chosen.stale && !row.not_syncing) return false;
  const text = `${row.name} ${row.user} ${row.user_name} ${row.email}`.toLowerCase();
  return chosen.words.every((word) => text.includes(word));
}

// ---------------------------------------------------------------- follow-up by hand

// The shown devices' addresses, once each whatever their case, in the order of the list.
function emailsOf(rows) {
  const seen = new Map();
  for (const row of rows) {
    const email = (row.email || "").trim();
    if (email && !seen.has(email.toLowerCase())) seen.set(email.toLowerCase(), email);
  }
  return [...seen.values()];
}

async function copyEmails(rows, host) {
  const emails = emailsOf(rows);
  if (!emails.length) {
    host.replaceChildren(h("div", { class: "notice", role: "status" }, t("winver.no_emails")));
    return;
  }
  const text = emails.join("; ");
  try {
    await navigator.clipboard.writeText(text);
    host.replaceChildren(h("div", { class: "notice ok", role: "status" }, t("winver.emails_copied", { count: emails.length })));
  } catch {
    // No clipboard (refused, or a page not served over https): the addresses, ready to copy.
    const box = h("textarea", { class: "wv-emails", readOnly: true, rows: 3, "aria-label": t("winver.emails_box") });
    box.value = text;
    host.replaceChildren(h("div", { class: "notice", role: "status" }, t("winver.copy_failed", { count: emails.length })), box);
    box.focus();
    box.select();
  }
}

// The same error as api() gives for an answer that is not OK.
async function failure(response) {
  let data = {};
  try {
    data = await response.json();
  } catch {
    /* empty body */
  }
  const error = data.error || {};
  return { code: error.code || (response.status === 413 ? "error.too_large" : "error.http"), detail: error.detail || "" };
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = h("a", { href: url, download: name, hidden: true });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// The server writes the CSV of the ids sent, in their order, with the headers of the page's language.
async function exportCsv(rows, host) {
  host.replaceChildren();
  const body = { device_ids: rows.map((row) => row.id), language: document.documentElement.lang };
  let blob;
  try {
    const response = await fetch(EXPORT_URL, { method: "POST", headers: { "X-IAFD": "1", "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) {
      host.replaceChildren(errorBox(await failure(response)));
      return;
    }
    blob = await response.blob();
  } catch {
    host.replaceChildren(errorBox({ code: "error.network" }));
    return;
  }
  download(blob, "windows-versions.csv");
}

// ---------------------------------------------------------------- the list

function devicesPanel(data) {
  const count = h("p", { class: "wv-count", role: "status" });
  const message = h("div");
  const list = h("div");
  let shown = [];
  let limit = PAGE;
  // `from`: the first row added by "Show more", which then takes the focus.
  const draw = (from = null) => {
    shown = data.devices.filter((row) => matches(row, filters.value()));
    count.textContent = t("winver.count", { shown: shown.length, total: data.devices.length });
    if (!shown.length) {
      list.replaceChildren(h("p", { class: "empty muted" }, t(data.devices.length ? "winver.no_match" : "winver.no_devices")));
      return;
    }
    const rest = shown.length - limit;
    const more = rest > 0 ? button(t("winver.show_more", { count: Math.min(rest, PAGE) }), () => { limit += PAGE; draw(limit - PAGE); }, "ghost") : null;
    list.replaceChildren(deviceTable(shown.slice(0, limit)), more ? h("div", { class: "row" }, more) : "");
    if (from !== null) list.querySelectorAll("tbody > tr:not(.sc-detail)")[from]?.querySelector("a, button")?.focus();
  };
  const filters = filterControls(data.groups, () => {
    limit = PAGE;
    message.replaceChildren();
    draw();
  });
  const copy = button(t("winver.copy_emails"), () => copyEmails(shown, message), "ghost");
  const save = button(t("winver.export_csv"), (event) => busy(event.target, () => exportCsv(shown, message)), "ghost");
  draw();
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("winver.devices_title")),
    scriptsNote(data.scripts),
    filters.node,
    h("div", { class: "row wv-actions" }, count, copy, save),
    message,
    list,
  );
}

// ---------------------------------------------------------------- page

export async function showWindowsVersions(flash = null, refresh = false) {
  if (!config.windows_versions) return showLocked("windows_versions", "versions", subTabs("versions"));
  setRoute("#/updates/versions");
  drawNav("updates");
  const mine = currentScreen();
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  show(head(), flashBox(flash), h("p", { class: "hint sc-intro" }, t("winver.intro")), hotpatchNote(), body);
  let data;
  try {
    data = await api("GET", `/api/windows-versions${refresh ? "?refresh=true" : ""}`);
  } catch (error) {
    if (mine === currentScreen()) body.replaceChildren(errorBox(error));
    return;
  }
  // An answer that comes back after the person went elsewhere does not pull them back.
  if (mine !== currentScreen()) return;
  const parts = [
    h("div", { class: "row" }, button(t("inventory.refresh"), (event) => busy(event.target, () => showWindowsVersions(null, true)), "ghost")),
    h("p", { class: "hint" }, t("winver.note", { time: when(data.fetched_at), days: data.lag_days })),
    data.catalog_available ? null : h("div", { class: "notice error", role: "alert" }, t("winver.catalog_unavailable")),
    summaryPanel(data.groups),
    devicesPanel(data),
  ];
  // replaceChildren() would write a null out as the word "null".
  body.replaceChildren(...parts.filter(Boolean));
}
