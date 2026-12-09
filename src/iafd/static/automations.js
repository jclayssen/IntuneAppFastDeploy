// The Automations tab: every automation the tool runs, its state and switch, Run now, the
// daily time of the timer, and the history of the runs.
// Accounts and dates come from the server: they are only ever set as text.

import { api, busy, button, currentScreen, drawNav, errorBox, field, h, input, select, setRoute, show, t, table, when } from "./app.js";
import { alertsSummary } from "./alerts.js";
import { appOnlyPanel, executionChoice } from "./apponly.js";
import { flashBox } from "./scripts.js";
import { automatedPanel } from "./win32.js";

const STATUS = {
  ok: ["ok", "auto.status_ok"],
  waiting: ["pilot", "auto.status_waiting"],
  running: ["info", "auto.status_running"],
  disabled: ["idle", "auto.status_disabled"],
};
const RESULTS = {
  done: ["ok", "auto.result_done"],
  incomplete: ["pilot", "auto.result_incomplete"],
  error: ["failed", "auto.result_error"],
  locked: ["failed", "auto.result_locked"],
};
const TRIGGERS = { sign_in: "auto.trigger_sign_in", run_now: "auto.trigger_run_now", timer: "auto.trigger_timer" };
// How long the page follows a run started with Run now: every 2 s, for 2 minutes at most.
const FOLLOW_EVERY = 2000;
const FOLLOW_TRIES = 60;

const badge = (pair) => h("span", { class: `badge ${pair[0]}` }, t(pair[1]));

function actorText(actor) {
  const [kind, ...rest] = String(actor || "").split(":");
  const name = rest.join(":");
  if (kind === "delegated") return name;
  if (kind === "app") return t("auto.actor_app", { name });
  return t("auto.actor_timer");
}

function nextText(row) {
  if (row.status === "disabled") return "—";
  if (row.status === "running") return t("auto.status_running");
  if (row.status === "waiting" || !row.due_at) return t("auto.next_sign_in");
  return t("auto.next_after", { time: when(row.due_at) });
}

// The zones the server accepts (a browser may know names its database does not).
function timeZones(zones, current) {
  const all = zones.includes(current) ? zones : [current, ...zones];
  return all.map((zone) => [zone, zone]);
}

// ---------------------------------------------------------------- panels

function timerPanel(page) {
  const time = input(page.settings.daily_at, { type: "time", required: true, id: "auto-daily-at" });
  const zone = select(timeZones(page.time_zones || [], page.settings.tz), page.settings.tz, { id: "auto-tz" });
  const message = h("div", { "aria-live": "polite" });
  const save = button(t("auto.save"), () => {
    const screen = currentScreen();
    return busy(save, async () => {
      message.replaceChildren();
      try {
        await api("PUT", "/api/automations/settings", { daily_at: time.value, tz: zone.value });
        if (screen === currentScreen()) showAutomations(t("auto.saved"));
      } catch (error) {
        message.replaceChildren(errorBox(error));
      }
    });
  });
  const state = page.scheduler.active
    ? t("auto.timer_next", { time: when(page.scheduler.next_pass) })
    : t("auto.timer_passive");
  return h(
    "section",
    { class: "panel", "aria-labelledby": "auto-timer-title" },
    h("h2", { id: "auto-timer-title" }, t("auto.timer_title")),
    h("p", {}, state),
    h("p", { class: "hint" }, t("auto.timer_note")),
    h("div", { class: "row auto-timer" }, field(t("auto.daily_at"), time), field(t("auto.tz"), zone)),
    h("div", { class: "row" }, save),
    message,
  );
}

function switchButton(row, live, refresh) {
  const node = h(
    "button",
    {
      type: "button",
      role: "switch",
      class: "switch",
      "aria-checked": String(row.enabled),
      // A switch is named after what it controls; its state is aria-checked.
      "aria-label": t(row.label_key),
    },
    h("span", { class: "switch-track", "aria-hidden": "true" }),
    // Shown for the eyes; a screen reader already says on or off from aria-checked.
    h("span", { "aria-hidden": "true" }, t(row.enabled ? "auto.on" : "auto.off")),
  );
  node.onclick = () => {
    const screen = currentScreen();
    return busy(node, async () => {
      live.replaceChildren();
      try {
        await api("PUT", `/api/automations/${encodeURIComponent(row.id)}`, { enabled: !row.enabled });
        if (screen === currentScreen()) refresh(t(row.enabled ? "auto.turned_off" : "auto.turned_on", { name: t(row.label_key) }));
      } catch (error) {
        live.replaceChildren(errorBox(error));
      }
    });
  };
  return node;
}

async function follow(row, screen) {
  let over = false;
  for (let tries = 0; tries < FOLLOW_TRIES && !over; tries += 1) {
    await new Promise((resolve) => setTimeout(resolve, FOLLOW_EVERY));
    if (screen !== currentScreen()) return;
    try {
      const page = await api("GET", "/api/automations");
      const found = page.automations.find((item) => item.id === row.id);
      over = !found || found.status !== "running";
    } catch {
      over = true;
    }
  }
  if (screen !== currentScreen()) return;
  showAutomations(t(over ? "auto.run_over" : "auto.run_still", { name: t(row.label_key) }));
}

function runButton(row, live) {
  const node = button(
    t("auto.run_now"),
    () => {
      const screen = currentScreen();
      return busy(node, async () => {
        live.replaceChildren();
        try {
          await api("POST", `/api/automations/${encodeURIComponent(row.id)}/run`);
          if (screen !== currentScreen()) return;
          live.replaceChildren(h("p", { class: "notice ok", role: "status" }, t("auto.run_started", { name: t(row.label_key) })));
          follow(row, screen);
        } catch (error) {
          live.replaceChildren(errorBox(error));
        }
      });
    },
    "small",
  );
  node.disabled = !row.enabled || row.status === "running";
  return node;
}

function automationRow(row, app, live, refresh) {
  const name = h(
    "td",
    { class: "auto-name" },
    h("strong", {}, t(row.label_key)),
    h("p", { class: "hint" }, t(row.hint_key)),
    row.note_key ? h("p", { class: "hint" }, t(row.note_key)) : null,
    !row.enabled && row.updated_by ? h("p", { class: "hint" }, t("auto.off_by", { name: row.updated_by, time: when(row.updated_at) })) : null,
    row.locked ? h("p", { class: "hint" }, h("span", { class: "badge" }, t("nav.locked")), " ", t("auto.locked_missing", { permissions: row.missing.join(", ") })) : null,
  );
  const last = row.last_run
    ? h("td", {}, when(row.last_run.ended), " ", badge(RESULTS[row.last_run.result] || RESULTS.error))
    : h("td", {}, t("auto.never"));
  const actions = h(
    "td",
    {},
    h(
      "div",
      { class: "row" },
      switchButton(row, live, refresh),
      row.locked ? null : runButton(row, live),
      row.settings_route && row.settings_route.startsWith("#/") ? h("a", { href: row.settings_route, class: "small" }, t("auto.settings")) : null,
    ),
    row.locked ? null : executionChoice(row, app, live, refresh),
  );
  return h("tr", {}, name, h("td", {}, badge(STATUS[row.status] || STATUS.waiting)), last, h("td", {}, nextText(row)), actions);
}

function listPanel(rows, app) {
  const live = h("div", { "aria-live": "polite" });
  const headers = [t("auto.col_automation"), t("auto.col_state"), t("auto.col_last"), t("auto.col_next"), t("auto.col_actions")];
  return h(
    "section",
    { class: "panel", "aria-labelledby": "auto-list-title" },
    h("h2", { id: "auto-list-title" }, t("auto.maintenance_title")),
    h("p", { class: "hint" }, t("auto.maintenance_hint")),
    live,
    table(headers, rows.map((row) => automationRow(row, app, live, (text) => showAutomations(text)))),
  );
}

function historyPanel(runs, rows) {
  const labels = Object.fromEntries(rows.map((row) => [row.id, t(row.label_key)]));
  const headers = [t("auto.col_automation"), t("auto.col_trigger"), t("auto.col_who"), t("auto.col_started"), t("auto.col_result")];
  const lines = runs.map((run) =>
    h(
      "tr",
      {},
      h("td", {}, labels[run.automation] || String(run.automation || "")),
      h("td", {}, t(TRIGGERS[run.trigger] || "auto.trigger_sign_in")),
      h("td", {}, actorText(run.actor)),
      h("td", {}, when(run.started)),
      h("td", {}, badge(RESULTS[run.result] || RESULTS.error), run.count ? [" ", t("auto.count", { count: run.count })] : null),
    ),
  );
  return h(
    "section",
    { class: "panel", "aria-labelledby": "auto-history-title" },
    h("h2", { id: "auto-history-title" }, t("auto.history_title")),
    lines.length ? table(headers, lines) : h("p", { class: "muted" }, t("auto.history_empty")),
  );
}

// ---------------------------------------------------------------- page

export async function showAutomations(flash = null) {
  setRoute("#/automations");
  drawNav("automations");
  const screen = currentScreen();
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  show(h("div", { class: "head" }, h("h1", {}, t("auto.title"))), h("p", { class: "hint" }, t("auto.intro")), body);
  try {
    // The notifications are a side panel: the page still opens if they cannot be read.
    const [page, history, alerts, apps] = await Promise.all([
      api("GET", "/api/automations"),
      api("GET", "/api/automations/runs?limit=50"),
      api("GET", "/api/alerts").catch(() => null),
      api("GET", "/api/automations/win32").catch(() => ({ items: [] })),
    ]);
    if (screen !== currentScreen()) return;
    body.replaceChildren(
      ...[
        flashBox(flash),
        timerPanel(page),
        automatedPanel(apps, page.settings),
        listPanel(page.automations, page.app_only),
        appOnlyPanel(page.app_only, (text) => showAutomations(text)),
        alertsSummary(alerts),
        historyPanel(history.runs, page.automations),
      ].filter(Boolean),
    );
  } catch (error) {
    if (screen === currentScreen()) body.replaceChildren(errorBox(error));
  }
}
