// The tool's own identity on the Automations page: its state, its certificate, Pause and
// Resume, and the choice of who runs an automation that may act with no one signed in.
// Names, dates and variables come from the server: they are only ever set as text.

import { api, busy, button, currentScreen, errorBox, h, select, t, when } from "./app.js";

const STATES = {
  not_configured: ["idle", "apponly.state_not_configured"],
  same_registration: ["failed", "apponly.state_same_registration"],
  disabled: ["failed", "apponly.state_disabled"],
  paused: ["pilot", "apponly.state_paused"],
  ready: ["ok", "apponly.state_ready"],
};

// What the page shows: a pause only matters once the identity could act.
function shownState(app) {
  return app.state === "ready" && app.paused ? "paused" : app.state;
}

function stateLines(app) {
  const shown = shownState(app);
  const lines = [];
  if (shown === "not_configured") {
    lines.push(h("p", { class: "hint" }, t("apponly.not_configured_hint", { names: (app.missing || []).join(", ") })));
  } else if (shown === "same_registration") {
    lines.push(h("p", { class: "notice error", role: "alert" }, t("apponly.same_registration_hint")));
  } else if (shown === "disabled") {
    lines.push(h("p", { class: "hint" }, t("apponly.disabled_hint")));
  } else if (shown === "paused") {
    lines.push(h("p", { class: "hint" }, t("apponly.paused_by", { name: app.by || "—", time: app.at ? when(app.at) : "—" })));
  }
  // Without a role in Intune, the server tells the state only.
  if (app.state !== "not_configured" && !app.limited) {
    lines.push(h("p", { class: "hint" }, t("apponly.registration", { id: app.client_id || "—" })));
    lines.push(h("p", { class: "hint" }, app.not_after ? t("apponly.certificate_until", { time: when(app.not_after) }) : t("apponly.certificate_unreadable")));
  }
  return lines;
}

function pauseButton(app, message, refresh) {
  if (app.state === "not_configured" || app.limited) return null;
  const pausing = !app.paused;
  const node = button(t(pausing ? "apponly.pause" : "apponly.resume"), () => {
    const screen = currentScreen();
    return busy(node, async () => {
      message.replaceChildren();
      try {
        await api("PUT", "/api/automations/app-only", { paused: pausing });
        if (screen === currentScreen()) refresh(t(pausing ? "apponly.paused_now" : "apponly.resumed_now"));
      } catch (error) {
        message.replaceChildren(errorBox(error));
      }
    });
  }, pausing ? "danger" : "");
  return node;
}

export function appOnlyPanel(app, refresh) {
  const message = h("div", { "aria-live": "polite" });
  const pair = STATES[shownState(app)] || STATES.not_configured;
  return h(
    "section",
    { class: "panel", "aria-labelledby": "apponly-title" },
    h("h2", { id: "apponly-title" }, t("apponly.title"), " ", h("span", { class: `badge ${pair[0]}` }, t(pair[1]))),
    h("p", { class: "hint" }, t("apponly.intro")),
    h("ul", { class: "hint" }, h("li", {}, t("apponly.can")), h("li", {}, t("apponly.never"))),
    ...stateLines(app),
    h("div", { class: "row" }, pauseButton(app, message, refresh)),
    message,
  );
}

// The choice on an automation that may act alone; nothing for the others.
export function executionChoice(row, app, live, refresh) {
  if (!row.app_capable) return null;
  const id = `apponly-exec-${row.id}`;
  const choice = select(
    [
      ["delegated", t("apponly.exec_delegated")],
      ["app", t("apponly.exec_app")],
    ],
    row.execution,
    { id, class: "small" },
  );
  // Switching to the tool needs it set up; going back to people never does.
  choice.disabled = row.execution !== "app" && ["not_configured", "same_registration"].includes(app.state);
  choice.onchange = () => {
    const screen = currentScreen();
    const wanted = choice.value;
    return busy(choice, async () => {
      live.replaceChildren();
      try {
        await api("PUT", `/api/automations/${encodeURIComponent(row.id)}`, { execution: wanted });
        if (screen === currentScreen()) refresh(t(wanted === "app" ? "apponly.exec_set_app" : "apponly.exec_set_delegated", { name: t(row.label_key) }));
      } catch (error) {
        choice.value = row.execution;
        live.replaceChildren(errorBox(error));
      }
    });
  };
  return h("div", { class: "auto-exec" }, h("label", { class: "hint", for: id }, t("apponly.exec_label")), choice);
}
