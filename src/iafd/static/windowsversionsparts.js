// The parts of the Windows versions sub-tab: the notes, the summary per version and the
// table of the devices with the details of each. Names, users, versions and what the
// devices reported come from Graph: they are only ever set as text.

import { button, h, lockedNote, notes, t, table, when } from "./app.js";

// Badge class and label of each state, worst first (windowsversions.STATES on the server).
export const STATES = {
  out_of_support: ["failed", "winver.state_out_of_support"],
  behind: ["pilot", "winver.state_behind"],
  unknown: ["idle", "winver.state_unknown"],
  up_to_date: ["ok", "winver.state_up_to_date"],
};
const REASONS = {
  not_reported: "winver.reason_not_reported",
  no_revision: "winver.reason_no_revision",
  catalog_unavailable: "winver.reason_catalog_unavailable",
  build_not_in_catalog: "winver.reason_build_not_in_catalog",
  older_than_catalog: "winver.reason_older_than_catalog",
  revision_not_in_catalog: "winver.reason_revision_not_in_catalog",
};
const SEVERITIES = {
  low: "winver.severity_low",
  moderate: "winver.severity_moderate",
  important: "winver.severity_important",
  critical: "winver.severity_critical",
};
const NOT_REPORTED = "not_reported";
let detailCount = 0;

const lang = () => document.documentElement.lang;
const sub = (...children) => h("div", { class: "muted up-sub" }, ...children);

// Days of the catalog and of the reports are UTC days: read in UTC, they stay the same day.
function day(value) {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString(lang(), { dateStyle: "medium", timeZone: "UTC" }) : "—";
}

const isPast = (value) => !!value && new Date(value).getTime() < Date.now();

// "2026-11" is read "Nov 2026" in the language of the page (the table has little room).
function monthName(value) {
  const match = /^(\d{4})-(\d{2})$/.exec(value || "");
  if (!match) return value || "—";
  const first = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, 1));
  return first.toLocaleDateString(lang(), { month: "short", year: "numeric", timeZone: "UTC" });
}

// An address may wrap after its "@", never inside a word.
function address(email) {
  const at = email.lastIndexOf("@");
  return at > 0 ? [email.slice(0, at + 1), h("wbr"), email.slice(at + 1)] : email;
}

export const groupLabel = (key) => (key === NOT_REPORTED ? t("winver.group_not_reported") : key);

function stateBadge(state) {
  const [cls, key] = STATES[state] || STATES.unknown;
  return h("span", { class: `badge ${cls}` }, t(key));
}

// The text key of a value the server sends, or null for a value the tool does not know.
const keyOf = (map, value) => (typeof value === "string" && Object.hasOwn(map, value) ? map[value] : null);

const yesNo = (value) => (value === true ? t("winver.yes") : value === false ? t("winver.no") : "—");

// ---------------------------------------------------------------- notes

// Where hotpatch is set and reported, folded: the tenant default and the policies of the admin
// center, Intune's hotpatch report, the device's Settings, and the Windows Update status script.
export function hotpatchNote() {
  return h(
    "details",
    { class: "ge-more ge-how" },
    h("summary", {}, t("winver.hotpatch_title")),
    notes(
      t("winver.hotpatch_why"),
      t("winver.hotpatch_tenant"),
      t("winver.hotpatch_policies"),
      t("winver.hotpatch_intune_report"),
      t("winver.hotpatch_device"),
      t("winver.hotpatch_report"),
    ),
  );
}

// What the Windows Update status script brings, or why it is missing.
export function scriptsNote(scripts) {
  if (!scripts.allowed) return h("div", { class: "wv-locked" }, notes(t("winver.scripts_locked")), lockedNote("scripts"));
  if (scripts.error) return h("div", { class: "notice error", role: "alert" }, t("winver.scripts_error"));
  if (!scripts.found) return notes(t("winver.scripts_none"));
  return notes(t("winver.scripts_found", { count: scripts.found }));
}

// ---------------------------------------------------------------- summary

function summaryRow(group) {
  const ended = isPast(group.end_of_support);
  return h(
    "tr",
    {},
    h("td", {}, h("strong", {}, groupLabel(group.key))),
    h("td", {}, String(group.devices)),
    h("td", {}, String(group.up_to_date)),
    h("td", {}, String(group.behind)),
    h("td", {}, String(group.unknown)),
    h("td", {}, String(group.out_of_support)),
    h("td", { class: "sc-nowrap" }, day(group.end_of_support), ended ? [" ", h("span", { class: "badge failed" }, t("winver.ended"))] : null),
  );
}

// The whole fleet per version: the filters of the list do not change it.
export function summaryPanel(groups) {
  const headers = [
    t("winver.col_version"),
    t("winver.col_devices"),
    t(STATES.up_to_date[1]),
    t(STATES.behind[1]),
    t(STATES.unknown[1]),
    t(STATES.out_of_support[1]),
    t("winver.col_end_of_support"),
  ];
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("winver.summary_title")),
    groups.length ? table(headers, groups.map(summaryRow)) : h("p", { class: "empty muted" }, t("winver.no_devices")),
    notes(t("winver.eos_editions"), groups.some((group) => group.is_server) ? t("winver.servers_apart") : null),
  );
}

// ---------------------------------------------------------------- one device

function deviceCell(row) {
  const name = row.name || row.id;
  // The server builds the link from a checked GUID; only an https link is followed anyway.
  const link = /^https:\/\//.test(row.portal_url || "")
    ? h("a", { href: row.portal_url, target: "_blank", rel: "noopener noreferrer", title: t("winver.portal_title") }, name)
    : name;
  return h("td", { class: "wv-device" }, link);
}

function userCell(row) {
  const name = row.user_name || row.user;
  if (!name && !row.email) return h("td", {}, "—");
  return h("td", {}, name || address(row.email), row.email && name ? sub(address(row.email)) : null);
}

function buildCell(row) {
  return h(
    "td",
    { class: "sc-nowrap" },
    row.build ? h("code", { class: "mono" }, row.build) : "—",
    row.hotpatch === true ? h("div", { class: "up-sub" }, h("span", { class: "badge info" }, t("winver.hotpatch"))) : null,
  );
}

function patchCell(row) {
  if (!row.patch) return h("td", {}, "—");
  return h("td", { class: "sc-nowrap" }, monthName(row.patch.month), row.patch.kb ? sub(row.patch.kb) : null);
}

// A device older than the catalog misses at least every release the catalog lists.
function behindCell(row) {
  if (!row.patch && !row.behind_at_least) return h("td", {}, "—");
  const count = row.behind_at_least ? t("winver.at_least", { count: row.behind }) : String(row.behind);
  return h("td", {}, count, row.oldest_missing ? sub(t("winver.since", { month: monthName(row.oldest_missing) })) : null);
}

function missingCell(row) {
  // A severity the tool does not know is shown as it came.
  const known = keyOf(SEVERITIES, row.severity);
  const severity = known ? t(known) : row.severity || null;
  if (!row.exploited.length && !severity) return h("td", {}, "—");
  return h("td", {}, row.exploited.length ? h("span", { class: "badge failed" }, t("winver.exploited")) : null, severity ? sub(severity) : null);
}

function syncCell(row) {
  const age = row.sync_days == null ? "—" : t("winver.days_ago", { days: row.sync_days });
  return h(
    "td",
    { class: "sc-nowrap", title: row.last_sync ? when(row.last_sync) : null },
    age,
    row.not_syncing ? h("div", { class: "up-sub" }, h("span", { class: "badge idle" }, t("winver.not_syncing"))) : null,
  );
}

function stateCell(row) {
  const key = keyOf(REASONS, row.reason);
  // A reason explains "cannot tell", and also why a device behind has no patch level.
  // Out of support says it all, unless an "at least" count needs its reason beside it.
  const shown = row.reason && (row.state !== "out_of_support" || row.behind_at_least);
  const reason = shown ? h("span", { class: "muted wv-reason" }, key ? t(key) : row.reason) : null;
  const restart = row.report?.reboot_pending === true ? h("div", { class: "up-sub" }, h("span", { class: "badge info" }, t("winver.restart_pending"))) : null;
  return h("td", {}, h("div", { class: "wv-state" }, stateBadge(row.state), reason), restart);
}

// ---------------------------------------------------------------- details of a device

// A term and its value; a list of them is flattened before h(), which flattens one level.
function fact(label, ...value) {
  return [h("dt", {}, label), h("dd", {}, ...value)];
}

function lastUpdate(report) {
  if (!report.last_kb && !report.last_update) return "—";
  const since = report.days_since == null ? null : ` (${t("winver.days_ago", { days: report.days_since })})`;
  return [report.last_kb || "—", report.last_update ? ` · ${day(report.last_update)}` : null, since];
}

function reportFacts(report) {
  const service = [report.service_start, report.service_status].filter(Boolean).join(", ") || "—";
  return [
    fact(t("winver.restart_pending"), yesNo(report.reboot_pending)),
    fact(t("winver.d_service"), service),
    fact(t("winver.d_last_result"), report.last_result || "—"),
    fact(t("winver.d_last_update"), lastUpdate(report)),
    fact(t("winver.d_report"), when(report.reported_at), report.fresh ? null : [" ", h("span", { class: "badge idle" }, t("winver.old_report"))]),
    fact(t("winver.d_vbs"), yesNo(report.vbs)),
  ];
}

function detailContent(row) {
  const report = row.report;
  return [
    report ? null : h("p", { class: "muted" }, t("winver.no_report")),
    h(
      "dl",
      { class: "sc-dl" },
      report ? reportFacts(report).flat() : null,
      fact(t("winver.d_hotpatch"), yesNo(row.hotpatch)),
      fact(t("winver.d_edition"), row.edition || "—"),
      fact(t("winver.d_os"), row.os_version ? h("code", { class: "mono" }, row.os_version) : "—"),
      fact(t("winver.col_end_of_support"), day(row.end_of_support)),
      fact(t("winver.d_exploited"), row.exploited.join(", ") || "—"),
    ),
  ];
}

// The main line of a device and its folded details, filled when first opened.
function deviceRows(row, columns) {
  const id = `wv-detail-${(detailCount += 1)}`;
  const cell = h("td", { colSpan: columns });
  const detail = h("tr", { class: "sc-detail", id, hidden: true }, cell);
  const toggle = button(t("winver.details"), () => {
    const open = detail.hidden;
    if (open && !cell.hasChildNodes()) cell.append(...detailContent(row).filter(Boolean));
    detail.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
  }, "ghost small");
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", id);
  toggle.setAttribute("aria-label", t("winver.details_of", { name: row.name || row.id }));
  const line = h(
    "tr",
    {},
    deviceCell(row),
    userCell(row),
    h("td", {}, groupLabel(row.group)),
    buildCell(row),
    patchCell(row),
    behindCell(row),
    missingCell(row),
    syncCell(row),
    stateCell(row),
    h("td", { class: "actions" }, toggle),
  );
  return { line, detail };
}

// The devices given, in the order given (worst first, from the server).
export function deviceTable(rows) {
  const headers = [
    t("winver.col_device"),
    t("winver.col_user"),
    t("winver.col_version"),
    t("winver.col_build"),
    t("winver.col_patch"),
    t("winver.col_behind"),
    t("winver.col_missing"),
    t("winver.col_sync"),
    t("winver.col_state"),
    "",
  ];
  const pairs = rows.map((row) => deviceRows(row, headers.length));
  const node = table(headers, pairs.map((pair) => pair.line));
  node.classList.add("wv-list");
  pairs.forEach((pair) => pair.line.after(pair.detail));
  return node;
}
