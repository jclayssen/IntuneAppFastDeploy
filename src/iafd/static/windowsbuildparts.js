// The panels of the Windows sub-tab that are not the versions table: the settings, the
// policy (create, assign) and the history. Device names and versions come from Graph:
// they are only ever set as text.

import { api, busy, button, confirmInline, errorBox, field, h, input, notes, select, stageEditor, t, table, when } from "./app.js";

// The same bounds as the server (store.WINDOWS_BUILD_*_DAYS); the server stays the authority.
const LAG_RANGE = [0, 60];
const GRACE_RANGE = [0, 30];
const SETTLED = ["group", "allDevices", "allUsers", "exclusion"];
const ACTIONS = {
  apply: "winbuild.action_apply",
  create: "winbuild.action_create",
  assign: "winbuild.action_assign",
  settings: "winbuild.action_settings",
};

// "10.0.26100.7171" is read "26100.7171": the prefix is the same everywhere.
export const shortVersion = (version) => (version ? String(version).replace(/^10\.0\./, "") : "—");

// ---------------------------------------------------------------- settings

function versionBoxes(data) {
  const known = new Map();
  for (const item of data.catalog_versions) known.set(item.version, item.build);
  for (const version of data.versions) if (!known.has(version)) known.set(version, null);
  const chosen = new Set(data.versions);
  const boxes = [...known].map(([version, build]) => {
    const control = h("input", { type: "checkbox", checked: chosen.has(version), value: version });
    const label = build ? `${version} (${build})` : version;
    return { control, node: h("label", { class: "check" }, control, h("span", {}, label)) };
  });
  return boxes;
}

function wholeDays(text, [min, max]) {
  const value = String(text).trim();
  return /^\d+$/.test(value) && Number(value) >= min && Number(value) <= max;
}

export function settingsPanel(data, reload) {
  const { settings } = data;
  const mode = select([["manual", t("winbuild.mode_manual")], ["automatic", t("winbuild.mode_automatic")]], settings.mode);
  const days = (value, [min, max]) => input(String(value), { type: "number", min, max, step: 1, inputmode: "numeric", class: "sc-small" });
  const lag = days(settings.lag_days, LAG_RANGE);
  const grace = days(settings.grace_days, GRACE_RANGE);
  const boxes = versionBoxes(data);
  const message = h("div", { role: "alert" });
  const save = button(t("winbuild.settings_save"), async (event) => {
    message.replaceChildren();
    const refusal = [[lag, LAG_RANGE, "winbuild.error_lag"], [grace, GRACE_RANGE, "winbuild.error_grace"]].find(([control, range]) => !wholeDays(control.value, range));
    if (refusal) {
      refusal[0].setAttribute("aria-invalid", "true");
      message.replaceChildren(h("div", { class: "notice error", role: "alert" }, t(refusal[2])));
      refusal[0].focus();
      return;
    }
    for (const control of [lag, grace]) control.removeAttribute("aria-invalid");
    const body = {
      mode: mode.value,
      lag_days: Number(lag.value.trim()),
      grace_days: Number(grace.value.trim()),
      versions: boxes.filter((box) => box.control.checked).map((box) => box.control.value),
    };
    try {
      await busy(event.target, () => api("PUT", "/api/windows-build/settings", body));
      reload(t("winbuild.settings_saved"));
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("winbuild.settings_title")),
    field(t("winbuild.mode"), mode),
    h("p", { class: "hint" }, t("winbuild.mode_hint")),
    h("div", { class: "wb-fields" }, h("div", {}, field(t("winbuild.lag_days"), lag, t("winbuild.lag_hint"))), h("div", {}, field(t("winbuild.grace_days"), grace, t("winbuild.grace_hint")))),
    h("fieldset", { class: "wb-versions" }, h("legend", {}, t("winbuild.versions")), boxes.map((box) => box.node)),
    data.versions_defaulted ? h("p", { class: "hint" }, t("winbuild.versions_defaulted")) : null,
    message,
    h("div", { class: "row end" }, save),
  );
}

// ---------------------------------------------------------------- policy

function targetName(target) {
  if (target.type === "allDevices") return t("target.all_devices");
  if (target.type === "allUsers") return t("target.all_users");
  const word = target.type === "exclusion" ? `${t("winbuild.excluded")} ` : "";
  return `${word}${target.name || target.id || ""}`;
}

function currentAssignments(assignments) {
  if (assignments === null) return h("p", { class: "muted" }, t("winbuild.assignments_unreadable"));
  if (!assignments.length) return h("p", {}, h("span", { class: "badge idle" }, t("winbuild.not_assigned")));
  return h(
    "div",
    { class: "chips" },
    assignments.map((target) => h("span", { class: "chip" }, targetName(target), target.filter_id ? ` (${t("winbuild.filtered")})` : null)),
  );
}

// Saving replaces every assignment: what the editor cannot show is sent back as it is.
function assignEditor(assignments, reload) {
  const editable = assignments.filter((item) => ["group", "allDevices", "allUsers"].includes(item.type) && !item.filter_id);
  const kept = assignments.filter((item) => !editable.includes(item));
  const editor = stageEditor(t("winbuild.assign_title"), t("winbuild.assign_hint"), { targets: editable.map(({ type, id, name }) => ({ type, id, name })) }, { noIntent: true });
  const message = h("div", { role: "alert" });
  const save = button(t("winbuild.assign_save"), async (event) => {
    message.replaceChildren();
    const keep = kept.map(({ type, id, filter_id: filterId, filter_type: filterType }) => ({ type, id, filter_id: filterId, filter_type: filterType }));
    try {
      const done = await busy(event.target, () => api("PUT", "/api/windows-build/policy/assignments", { targets: [...editor.value().targets, ...keep] }));
      reload(t("winbuild.assigned", { count: done.assigned }));
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });
  return [editor.node, kept.length ? h("p", { class: "hint" }, t("winbuild.kept_targets", { count: kept.length })) : null, message, h("div", { class: "row end" }, save)];
}

function createBlock(policy, graceDays, reload) {
  const message = h("div", { role: "alert" });
  const host = h("div");
  const ask = () =>
    confirmInline(host, h("p", {}, t("winbuild.create_confirm", { days: graceDays })), t("winbuild.create"), async (control) => {
      message.replaceChildren();
      try {
        await busy(control, () => api("POST", "/api/windows-build/policy", {}));
        reload(t("winbuild.created"));
      } catch (error) {
        message.replaceChildren(errorBox(error));
      }
    });
  return [
    policy.deleted ? h("div", { class: "notice error", role: "alert" }, t("winbuild.deleted")) : h("p", {}, t("winbuild.no_policy")),
    h("div", { class: "row" }, button(t("winbuild.create"), ask)),
    host,
    message,
  ];
}

export function policyPanel(data, reload) {
  const { policy } = data;
  const absent = !policy.exists;
  const body = [];
  if (absent) body.push(...createBlock(policy, data.settings.grace_days, reload));
  else {
    body.push(
      h("p", {}, h("strong", {}, policy.name), " ", h("span", { class: `badge ${policy.marked ? "ok" : "failed"}` }, t(policy.marked ? "winbuild.marked" : "winbuild.not_marked"))),
      policy.marked ? null : h("div", { class: "notice error", role: "alert" }, t("winbuild.not_marked_text")),
      h("h3", {}, t("winbuild.assigned_to")),
      currentAssignments(policy.assignments),
    );
    const unknown = (policy.assignments || []).some((item) => !SETTLED.includes(item.type));
    if (policy.marked && policy.assignments === null) body.push(h("p", { class: "hint" }, t("winbuild.no_edit_unreadable")));
    else if (policy.marked && unknown) body.push(h("p", { class: "hint" }, t("winbuild.no_edit_unknown")));
    else if (policy.marked) body.push(...assignEditor(policy.assignments, reload));
  }
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("winbuild.policy_title")),
    notes(t("winbuild.warn_conditional_access"), t("winbuild.advice_pilot")),
    body,
  );
}

// ---------------------------------------------------------------- history

const joined = (ranges) => (ranges || []).map((range) => shortVersion(range.lowestVersion)).join(", ") || "—";

const SETTING_LABELS = {
  mode: "winbuild.mode",
  lag_days: "winbuild.lag_days",
  grace_days: "winbuild.grace_days",
  versions: "winbuild.versions",
};
const MODE_NAMES = { manual: "winbuild.manual", automatic: "winbuild.automatic" };

function settingLine(key, value) {
  const shown = key === "mode" ? t(MODE_NAMES[value] || MODE_NAMES.manual) : Array.isArray(value) ? value.join(", ") : value;
  return t("winbuild.pair", { label: SETTING_LABELS[key] ? t(SETTING_LABELS[key]) : key, value: shown });
}

function detailsOf(entry) {
  if (entry.action === "assign") return (entry.targets || []).map((target) => targetName(target)).join(", ") || t("winbuild.not_assigned");
  if (entry.action === "settings") return Object.entries(entry.settings || {}).map(([key, value]) => settingLine(key, value)).join(" · ");
  const kbs = Object.entries(entry.releases || {}).map(([version, kb]) => `${version} ${kb}`).join(", ");
  return [`${joined(entry.ranges_before)} → ${joined(entry.ranges_after)}${kbs ? ` (${kbs})` : ""}`, ...raiseNotes(entry)].join(" · ");
}

// An automatic raise: who chose the settings it follows (the "By" column names whoever
// signed in), and the devices it left below the new minimum.
function raiseNotes(entry) {
  if (!entry.automatic) return [];
  const notes = [];
  if (entry.settings_by) notes.push(t("winbuild.settings_by", { by: entry.settings_by }));
  if (Number.isInteger(entry.below)) notes.push(t("winbuild.below_after", { count: entry.below }));
  return notes;
}

export function historyPanel(history) {
  if (!history.length) return h("div", { class: "panel" }, h("h2", {}, t("winbuild.history_title")), h("p", { class: "empty muted" }, t("winbuild.history_empty")));
  const rows = history.map((entry) =>
    h(
      "tr",
      {},
      h("td", { class: "sc-nowrap" }, when(entry.at)),
      h("td", {}, entry.automatic ? [h("span", { class: "badge info" }, t("winbuild.automatic")), entry.by ? ` ${entry.by}` : null] : entry.by || "—"),
      h("td", {}, t(ACTIONS[entry.action] || ACTIONS.apply)),
      h("td", { class: "wb-details" }, detailsOf(entry)),
    ),
  );
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("winbuild.history_title")),
    table([t("winbuild.col_when"), t("winbuild.col_by"), t("winbuild.col_action"), t("winbuild.col_details")], rows),
  );
}
