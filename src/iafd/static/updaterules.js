// The winget update rules: the tables of the Updates page and the page of one rule.
// Names come from the devices (what winget reported) and from Intune: only ever set as text.

import { api, busy, button, config, confirmInline, currentScreen, drawNav, errorBox, h, lockedNote, setRoute, show, showLocked, t, table, when } from "./app.js";
import { scopeBadge, showUpdates } from "./updates.js";

const STATES = {
  updated: ["ok", "updates.state_updated"],
  not_applicable: ["idle", "updates.state_not_applicable"],
  failed: ["failed", "updates.state_failed"],
  pending: ["pilot", "updates.state_pending"],
  waiting: ["idle", "updates.state_waiting"],
  unknown: ["idle", "updates.state_unknown"],
};
const REASONS = {
  manual: (entry) => t("updates.reason_manual", { account: entry.ended_by || "—" }),
  done: () => t("updates.reason_done"),
  expired: (entry) => t("updates.reason_expired", { pending: entry.pending ?? 0 }),
  app_gone: () => t("updates.reason_app_gone"),
};

function stateBadge(state) {
  const [cls, key] = STATES[state] || STATES.unknown;
  return h("span", { class: `badge ${cls}` }, t(key));
}

// When and by whom.
function createdLabel(rule) {
  return rule.created_by ? `${when(rule.created_at)} — ${rule.created_by}` : when(rule.created_at);
}

function ruleLink(rule) {
  const link = button(rule.name || rule.package_id, () => showUpdateRule(rule.id), "linkish");
  link.setAttribute("aria-label", t("updates.rule_open_for", { name: rule.name || rule.package_id }));
  return link;
}

function endedHow(entry) {
  const parts = [(REASONS[entry.reason] || REASONS.manual)(entry)];
  if (entry.group_left) parts.push(t("removal.ended_group_left", { name: entry.group_left }));
  return parts.join(" · ");
}

function activePanel(rules) {
  const sorted = [...rules].sort((a, b) => (a.name || "").localeCompare(b.name || ""));
  const headers = [t("updates.col_app"), t("updates.col_id"), t("updates.col_scope"), t("updates.col_target"), t("updates.col_devices"), t("updates.col_created")];
  const rows = sorted.map((rule) =>
    h(
      "tr",
      {},
      h("td", {}, ruleLink(rule)),
      h("td", {}, h("code", { class: "mono" }, rule.package_id)),
      h("td", {}, scopeBadge(rule.scope, true)),
      h("td", {}, rule.target || "—"),
      h("td", {}, String((rule.devices || []).length)),
      h("td", {}, createdLabel(rule)),
    ),
  );
  return h("div", { class: "panel" }, h("h2", {}, t("updates.rules_title")), rows.length ? table(headers, rows) : h("p", { class: "empty muted" }, t("updates.rules_none")));
}

function historyPanel(ended) {
  const headers = [t("updates.col_app"), t("updates.col_id"), t("updates.col_scope"), t("updates.col_target"), t("updates.col_devices"), t("updates.col_ended"), t("updates.col_reason")];
  const rows = ended.map((entry) =>
    h(
      "tr",
      {},
      h("td", {}, entry.name || entry.package_id),
      h("td", {}, h("code", { class: "mono" }, entry.package_id)),
      h("td", {}, scopeBadge(entry.scope, true)),
      h("td", {}, entry.target || "—"),
      h("td", {}, String(entry.devices ?? 0)),
      h("td", {}, when(entry.ended_at)),
      h("td", {}, endedHow(entry)),
    ),
  );
  return h("div", { class: "panel" }, h("h2", {}, t("updates.history_title")), table(headers, rows));
}

// The active rules and the history; nothing at all while there has never been a rule.
export function rulesTables(rules, ended) {
  if (!rules.length && !ended.length) return [];
  return [activePanel(rules), ended.length ? historyPanel(ended) : null].filter(Boolean);
}

// ---------------------------------------------------------------- one rule

function resultsBody(results) {
  if (!results.available) return [h("div", { class: "notice" }, t("updates.results_unavailable"), results.detail ? ` ${results.detail}` : "")];
  const counts = Object.entries(results.counts || {})
    .map(([state, count]) => t("updates.count_line", { state: t((STATES[state] || STATES.unknown)[1]), count }))
    .join(" · ");
  const headers = [t("inventory.device"), t("inventory.user"), t("apps.status"), t("removal.error"), t("inventory.last_sync")];
  const rows = results.rows.map((row) =>
    h("tr", {}, h("td", {}, row.device || "—"), h("td", {}, row.user || "—"), h("td", {}, stateBadge(row.state)), h("td", { class: "mono" }, row.error || "—"), h("td", {}, when(row.last_sync))),
  );
  return [h("p", { class: "muted" }, counts || t("updates.no_result")), rows.length ? table(headers, rows) : null];
}

function facts(rule, waitingFor) {
  const pairs = [
    ["updates.col_id", h("code", { class: "mono" }, rule.package_id)],
    ["updates.col_scope", scopeBadge(rule.scope)],
    ["updates.col_target", rule.target || "—"],
    ["updates.rule_devices", String((rule.devices || []).length)],
    ["updates.col_created", createdLabel(rule)],
    rule.extended_at ? ["updates.extended", when(rule.extended_at)] : null,
    rule.device_group ? ["updates.group", rule.device_group.name || rule.device_group.id] : null,
    ["updates.waiting_for", waitingFor.length ? waitingFor.join(", ") : t("updates.waiting_none")],
  ].filter(Boolean);
  return h("dl", { class: "facts" }, pairs.flatMap(([key, value]) => [h("dt", {}, t(key)), h("dd", {}, value)]));
}

// Ends the rule after an inline question; back to the list with a message once done.
function finishControl(rule, host, message) {
  const name = rule.name || rule.package_id;
  const end = button(
    t("updates.finish"),
    () =>
      confirmInline(host, t("updates.finish_confirm", { name }), t("updates.finish"), async () => {
        message.replaceChildren();
        try {
          await busy(end, () => api("POST", `/api/updates/rules/${encodeURIComponent(rule.id)}/finish`));
          showUpdates(t("updates.finished", { name }), true);
        } catch (error) {
          message.replaceChildren(errorBox(error));
        }
      }),
    "danger",
  );
  return end;
}

export async function showUpdateRule(ruleId) {
  if (!config.updates) return showLocked("updates", "updates");
  setRoute(`#/updates/rules/${encodeURIComponent(ruleId)}`);
  drawNav("updates");
  const mine = currentScreen();
  const back = () => showUpdates();
  show(h("p", { class: "muted" }, t("apps.loading")));
  let detail;
  try {
    detail = await api("GET", `/api/updates/rules/${encodeURIComponent(ruleId)}`);
  } catch (error) {
    if (mine === currentScreen()) show(errorBox(error), button(t("action.back"), back, "ghost"));
    return;
  }
  if (mine !== currentScreen()) return;
  const { rule, results } = detail;
  const confirmHost = h("div", {});
  const message = h("div", {});
  // Ending a rule deletes its device group, when it has one: that needs the groups permission.
  const canEnd = !!config.device_groups || !rule.device_group;
  show(
    h(
      "div",
      { class: "head" },
      h("h1", {}, rule.name || rule.package_id),
      button(t("action.back"), back, "ghost"),
      canEnd ? finishControl(rule, confirmHost, message) : null,
    ),
    confirmHost,
    message,
    canEnd ? null : h("div", { class: "panel" }, lockedNote("device_groups")),
    h("div", { class: "panel" }, facts(rule, detail.waiting_for || [])),
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("removal.results")),
      resultsBody(results),
      detail.portal_url ? h("p", {}, h("a", { href: detail.portal_url, target: "_blank", rel: "noopener noreferrer" }, t("removal.open_portal"))) : null,
    ),
  );
}
