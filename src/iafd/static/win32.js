// Automated applications: the list on the Automations page, the page that creates one from
// a source (the winget catalog, a GitHub repository, a fixed link), and the page of one.
// The first version, and any version that misses a setting, goes through the review
// screen of the tool: the server resolves the source and downloads the file itself.
// Names, versions and sources come from the server or the sources: only ever set as text.

import { api, busy, button, confirmInline, currentScreen, drawNav, errorBox, field, followJob, h, input, select, setRoute, show, t, table, when } from "./app.js";
import { flashBox } from "./scripts.js";

const STATUS = {
  ok: ["ok", "auto.w_status_ok"],
  waiting_age: ["idle", "auto.w_status_waiting_age"],
  ready: ["info", "auto.w_status_ready"],
  needs_info: ["pilot", "auto.w_status_needs_info"],
  blocked: ["failed", "auto.w_status_blocked"],
  pilot: ["pilot", "auto.w_status_pilot"],
  error: ["failed", "auto.w_status_error"],
};
const CONFIRMABLE = ["host_changed", "signer_renewed", "hash_unknown"];
// The labels the review screen gives the fields a check found missing.
const FIELDS = {
  display_name: "apps.name",
  description: "form.description",
  publisher: "apps.publisher",
  install_command: "form.install",
  uninstall_command: "form.uninstall",
  architecture: "form.architecture",
  detection: "detection.title",
  run_as: "form.run_as",
  advanced: "advanced.title",
  replace: "replace.title",
};

export const fieldNames = (fields) => fields.map((name) => (FIELDS[name] ? t(FIELDS[name]) : name)).join(", ");
const SEARCH_PAUSE = 250;

const badge = (status) => {
  const [cls, key] = STATUS[status] || STATUS.error;
  return h("span", { class: `badge ${cls}` }, t(key));
};

export function sourceText(source) {
  if (!source) return "";
  if (source.type === "winget") return `winget · ${source.package_id}`;
  if (source.type === "github") return `GitHub · ${source.repo} · ${source.pattern}`;
  return source.url || "";
}

function reasonText(record) {
  const pending = record.state.pending;
  if (!pending || !pending.reason) return "";
  return t(`alerts.reason_${pending.reason}`, { known: record.known.version || "?", installed: "?", failed: "?" });
}

// Starts the review of an automation's latest version, or of a new one from a source.
async function startReview(body, appId, trigger, message) {
  const screen = currentScreen();
  message.replaceChildren();
  try {
    const job = await busy(trigger, () => api("POST", "/api/automations/win32/start", body));
    if (screen === currentScreen()) followJob(job.id, appId || "");
  } catch (error) {
    message.replaceChildren(errorBox(error));
  }
}

// ---------------------------------------------------------------- Automations page panel

export function automatedPanel(page, settings) {
  const live = h("div", { "aria-live": "polite" });
  const rows = page.items.map((item) =>
    h(
      "tr",
      {},
      h("td", {}, h("a", { href: `#/automations/${encodeURIComponent(item.id)}` }, item.name || item.id), h("p", { class: "hint mono" }, sourceText(item.source))),
      h("td", {}, item.known.version || "—"),
      h("td", {}, badge(item.state.status), item.state.pending?.version ? [" ", item.state.pending.version] : null, item.enabled ? null : [" ", h("span", { class: "badge idle" }, t("auto.off"))]),
    ),
  );
  const languages = input((settings.languages || []).join(", "), { id: "auto-languages", placeholder: "fr-FR, en-US", autocomplete: "off", spellcheck: "false" });
  const save = button(t("auto.save"), () => {
    const screen = currentScreen();
    return busy(save, async () => {
      live.replaceChildren();
      try {
        await api("PUT", "/api/automations/settings", { languages: languages.value });
        if (screen === currentScreen()) live.replaceChildren(h("p", { class: "notice ok", role: "status" }, t("auto.languages_saved")));
      } catch (error) {
        live.replaceChildren(errorBox(error));
      }
    });
  }, "small");
  return h(
    "section",
    { class: "panel", "aria-labelledby": "auto-apps-title" },
    h("div", { class: "head" }, h("h2", { id: "auto-apps-title" }, t("auto.apps_title")), button(t("auto.new"), () => showNewAutomated())),
    h("p", { class: "hint" }, t("auto.apps_hint")),
    rows.length ? table([t("auto.col_app"), t("auto.col_version"), t("auto.col_state")], rows) : h("p", { class: "muted" }, t("auto.apps_empty")),
    h("div", { class: "row auto-timer" }, field(t("auto.languages"), languages, t("auto.languages_hint")), save),
    live,
  );
}

// ---------------------------------------------------------------- new automated application

export function wingetPicker(onPick, initial = "") {
  const query = input(initial, { type: "search", placeholder: t("auto.search_placeholder"), "aria-label": t("auto.search"), autocomplete: "off", "data-autofocus": "" });
  const results = h("div", { class: "auto-results", "aria-live": "polite" });
  const editions = h("div", {});
  let timer = null;
  let asked = 0;
  let chosen = 0;
  const choose = async (item) => {
    const mine = ++chosen;
    editions.replaceChildren(h("p", { class: "muted" }, t("apps.loading")));
    try {
      const found = await api("GET", `/api/sources/winget/editions?id=${encodeURIComponent(item.id)}`);
      // A later click wins over an answer that comes back late.
      if (mine !== chosen) return;
      const channel = select(found.channels.map((entry) => [entry.id, `${entry.name} — ${entry.version}`]), found.channel);
      const language = found.languages.length ? select(found.languages.map((entry) => [entry.id, `${entry.code} — ${entry.version}`]), found.chosen) : null;
      const pick = () => onPick({ type: "winget", package_id: language ? language.value : channel.value });
      channel.addEventListener("change", async () => {
        await choose({ id: channel.value });
      });
      if (language) language.addEventListener("change", pick);
      // field() gives a label and its hint: replaceChildren takes nodes, not lists.
      editions.replaceChildren(
        ...[
          field(t("auto.channel"), channel, t("auto.channel_hint")),
          language ? field(t("auto.language"), language, t("auto.language_hint")) : [],
          found.truncated ? h("p", { class: "hint" }, t("auto.editions_truncated")) : [],
        ].flat(),
      );
      pick();
    } catch (error) {
      if (mine === chosen) editions.replaceChildren(errorBox(error));
    }
  };
  const search = async () => {
    const mine = ++asked;
    const text = query.value.trim();
    if (text.length < 2) {
      results.replaceChildren();
      return;
    }
    try {
      const found = await api("GET", `/api/sources/winget?q=${encodeURIComponent(text)}`);
      if (mine !== asked) return;
      results.replaceChildren(
        found.items.length
          ? h(
              "ul",
              { class: "auto-list" },
              found.items.map((item) =>
                h("li", {}, button(`${item.name} — ${item.version}`, () => choose(item), "linkish"), h("span", { class: "hint mono" }, ` ${item.id}`)),
              ),
            )
          : h("p", { class: "muted" }, t("auto.no_results")),
      );
    } catch (error) {
      if (mine === asked) results.replaceChildren(errorBox(error));
    }
  };
  query.addEventListener("input", () => {
    // A package picked for another search is no longer the one shown.
    chosen += 1;
    editions.replaceChildren();
    onPick(null);
    clearTimeout(timer);
    timer = setTimeout(search, SEARCH_PAUSE);
  });
  // Opened from the inventory with a name: its search runs at once.
  if (initial) setTimeout(search, 0);
  return h("div", {}, field(t("auto.search"), query, t("auto.search_hint")), results, editions);
}

export function showNewAutomated(appId = "") {
  setRoute(appId ? `#/automations/new/${encodeURIComponent(appId)}` : "#/automations/new");
  drawNav("automations");
  let source = null;
  const message = h("div", {});
  const kind = select([["winget", t("auto.kind_winget")], ["github", t("auto.kind_github")], ["url", t("auto.kind_url")]], "winget", { id: "auto-kind" });
  const repo = input("", { placeholder: "owner/name", autocomplete: "off", spellcheck: "false" });
  const pattern = input("", { placeholder: "*-x64.msi", autocomplete: "off", spellcheck: "false" });
  const url = input("", { type: "url", placeholder: "https://…" });
  const winget = wingetPicker((picked) => {
    source = picked;
  });
  const github = h("div", { hidden: true }, field(t("auto.repo"), repo), field(t("auto.pattern"), pattern, t("auto.pattern_hint")));
  const link = h("div", { hidden: true }, field(t("auto.link"), url, t("auto.link_hint")));
  kind.addEventListener("change", () => {
    winget.hidden = kind.value !== "winget";
    github.hidden = kind.value !== "github";
    link.hidden = kind.value !== "url";
  });
  const prepare = button(t("auto.prepare"), () => {
    let chosen = source;
    if (kind.value === "github") chosen = { type: "github", repo: repo.value.trim(), pattern: pattern.value.trim() };
    if (kind.value === "url") chosen = { type: "url", url: url.value.trim() };
    if (!chosen || (kind.value === "winget" && chosen.type !== "winget")) {
      message.replaceChildren(h("div", { class: "notice error", role: "alert" }, t("auto.pick_first")));
      return null;
    }
    return startReview({ source: chosen, app_id: appId || null }, appId, prepare, message);
  });
  show(
    h("div", { class: "head" }, h("h1", {}, t("auto.new_title")), button(t("action.cancel"), () => (location.hash = "#/automations"), "ghost")),
    h("p", { class: "hint" }, t(appId ? "auto.new_intro_update" : "auto.new_intro")),
    h("div", { class: "panel" }, field(t("auto.kind"), kind), winget, github, link, message, h("div", { class: "row end" }, prepare)),
  );
}

// ---------------------------------------------------------------- one automated application

function settingsPanel(record, refresh) {
  const message = h("div", { "aria-live": "polite" });
  const number = (value, min, max) => input(String(value), { type: "number", min, max, step: 1 });
  const languages = input(record.languages ? record.languages.join(", ") : "", { placeholder: t("auto.languages_default"), autocomplete: "off", spellcheck: "false" });
  const days = number(record.rollout.promote_after_days, 1, 60);
  const installed = number(record.rollout.min_installed, 1, 100000);
  const failed = number(record.rollout.max_failed, 0, 100000);
  const age = number(record.guards.min_release_age_hours, 24, 720);
  const perDay = number(record.guards.max_publish_per_day, 1, 3);
  const save = button(t("auto.save"), () => {
    const screen = currentScreen();
    return busy(save, async () => {
      message.replaceChildren();
      try {
        await api("PUT", `/api/automations/win32/${encodeURIComponent(record.id)}`, {
          languages: languages.value.trim() ? languages.value : null,
          rollout: { promote_after_days: Number(days.value), min_installed: Number(installed.value), max_failed: Number(failed.value) },
          guards: { min_release_age_hours: Number(age.value), max_publish_per_day: Number(perDay.value) },
        });
        if (screen === currentScreen()) refresh(t("auto.saved_settings"));
      } catch (error) {
        message.replaceChildren(errorBox(error));
      }
    });
  });
  return h(
    "section",
    { class: "panel", "aria-labelledby": "auto-settings-title" },
    h("h2", { id: "auto-settings-title" }, t("auto.settings_title")),
    field(t("auto.languages"), languages, t("auto.languages_own_hint")),
    h("div", { class: "two" }, h("div", {}, field(t("auto.promote_days"), days)), h("div", {}, field(t("auto.min_installed"), installed))),
    h("div", { class: "two" }, h("div", {}, field(t("auto.max_failed"), failed)), h("div", {}, field(t("auto.min_age"), age, t("auto.min_age_hint")))),
    field(t("auto.per_day"), perDay, t("auto.per_day_hint")),
    message,
    h("div", { class: "row" }, save),
  );
}

function pendingPanel(record, refresh) {
  const { state } = record;
  const pending = state.pending;
  const message = h("div", { "aria-live": "polite" });
  const confirmable = state.status === "needs_info" && pending && CONFIRMABLE.includes(pending.reason) && !pending.missing.length;
  const completable = ["needs_info", "blocked", "error", "ok", "waiting_age"].includes(state.status) && !confirmable;
  const confirm = button(t("auto.confirm"), () => {
    const screen = currentScreen();
    return busy(confirm, async () => {
      try {
        // The version this page shows: the server refuses another one the timer prepared since.
        await api("POST", `/api/automations/win32/${encodeURIComponent(record.id)}/confirm`, { version: pending.version, sha256: pending.sha256 });
        if (screen === currentScreen()) refresh(t("auto.confirmed"));
      } catch (error) {
        message.replaceChildren(errorBox(error));
      }
    });
  });
  const complete = button(t("auto.complete"), () => startReview({ automation_id: record.id }, record.app_id, complete, message), "ghost");
  return h(
    "section",
    { class: "panel", "aria-labelledby": "auto-pending-title" },
    h("h2", { id: "auto-pending-title" }, t("auto.pending_title")),
    h("p", {}, badge(state.status), pending?.version ? [" ", pending.version] : null),
    reasonText(record) ? h("p", {}, reasonText(record)) : null,
    pending?.missing?.length ? h("p", {}, t("auto.missing", { fields: fieldNames(pending.missing) })) : null,
    state.last_error ? h("p", { class: "notice error" }, t(state.last_error)) : null,
    state.pilot_since ? h("p", { class: "hint" }, t("auto.pilot_since", { time: when(state.pilot_since) })) : null,
    h("p", { class: "hint" }, t(`auto.w_hint_${state.status}`)),
    message,
    h("div", { class: "row" }, confirmable ? confirm : null, completable ? complete : null),
  );
}

export async function showAutomated(automationId, flash = null) {
  setRoute(`#/automations/${encodeURIComponent(automationId)}`);
  drawNav("automations");
  const screen = currentScreen();
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  show(h("div", { class: "head" }, h("h1", {}, t("auto.app_title")), button(t("action.back"), () => (location.hash = "#/automations"), "ghost")), body);
  let record;
  try {
    record = await api("GET", `/api/automations/win32/${encodeURIComponent(automationId)}`);
  } catch (error) {
    if (screen === currentScreen()) body.replaceChildren(errorBox(error));
    return;
  }
  if (screen !== currentScreen()) return;
  const refresh = (text) => showAutomated(automationId, text);
  const forgetHost = h("div", {});
  const forget = button(t("auto.forget"), (event) => {
    confirmInline(forgetHost, h("p", {}, t("auto.forget_confirm", { name: record.name })), t("auto.forget"), async () => {
      try {
        await api("DELETE", `/api/automations/win32/${encodeURIComponent(record.id)}`);
        location.hash = "#/automations";
      } catch (error) {
        forgetHost.replaceChildren(errorBox(error));
      }
    });
    event.target.blur();
  }, "danger");
  const signer = record.pinned.signer ? record.pinned.signer.subject : t("auto.unsigned");
  body.replaceChildren(
    ...[
      flashBox(flash),
      h(
        "section",
        { class: "panel" },
        h("h2", {}, record.name || record.id),
        h(
          "dl",
          { class: "facts" },
          h("dt", {}, t("auto.source")), h("dd", { class: "mono" }, sourceText(record.source)),
          h("dt", {}, t("auto.app")), h("dd", {}, record.app_id ? h("a", { href: `#/apps/${encodeURIComponent(record.app_id)}` }, record.app_id) : "—"),
          h("dt", {}, t("auto.version")), h("dd", {}, record.known.version || "—"),
          h("dt", {}, t("auto.pinned_signer")), h("dd", {}, signer),
          h("dt", {}, t("auto.pinned_host")), h("dd", { class: "mono" }, record.pinned.host || "—"),
          h("dt", {}, t("auto.set_by_person")), h("dd", {}, record.overrides.length ? fieldNames(record.overrides) : "—"),
        ),
        h("p", { class: "hint auto-note" }, t("auto.signer_note")),
        record.enabled ? null : h("p", { class: "notice" }, t("auto.paused_note")),
      ),
      pendingPanel(record, refresh),
      settingsPanel(record, refresh),
      h("section", { class: "panel" }, h("h2", {}, t("auto.forget_title")), h("p", { class: "hint" }, t("auto.forget_hint")), forgetHost, h("div", { class: "row" }, forget)),
    ].filter(Boolean),
  );
}

// ---------------------------------------------------------------- the wizard of an application

// On the "update" screen of an application: its automation, or a way to find its source.
export async function automationNotice(appId, message) {
  if (!appId) return null;
  const box = h("div", {});
  try {
    const page = await api("GET", "/api/automations/win32");
    const found = page.items.find((item) => item.app_id === appId);
    if (found) {
      const go = button(t("auto.update_latest"), () => startReview({ automation_id: found.id }, appId, go, message));
      box.replaceChildren(h("div", { class: "notice" }, t("auto.update_follows", { source: sourceText(found.source) }), " ", go));
    } else {
      box.replaceChildren(h("p", { class: "hint" }, t("auto.find_source_hint"), " ", h("a", { href: `#/automations/new/${encodeURIComponent(appId)}` }, t("auto.find_source"))));
    }
  } catch {
    return null;
  }
  return box;
}
