// The Notifications page (#/automations/alerts): each channel configured or not from the
// environment of the container, which events it gets, its recipients, and a test message.
// What the server sends back (hosts, addresses, accounts) is only ever set as text.

import { api, busy, button, currentScreen, drawNav, errorBox, field, h, select, setRoute, show, t, when } from "./app.js";
import { flashBox } from "./scripts.js";

const CHANNEL_KEYS = {
  smtp: ["alerts.channel_smtp", "alerts.channel_smtp_hint"],
  graph_mail: ["alerts.channel_graph_mail", "alerts.channel_graph_mail_hint"],
  teams: ["alerts.channel_teams", "alerts.channel_teams_hint"],
  webhook: ["alerts.channel_webhook", "alerts.channel_webhook_hint"],
};
const AUTH_KEYS = { none: "alerts.auth_none", password: "alerts.auth_password", oauth: "alerts.auth_oauth" };
const SECURITY_KEYS = { starttls: "alerts.security_starttls", tls: "alerts.security_tls" };
// The same shape the server accepts (alertchannels.valid_address): a bare address, nothing around it.
const ADDRESS = /^[A-Za-z0-9._+'-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$/;
const ADDRESS_LIMIT = 254;
const validAddress = (text) => text.length <= ADDRESS_LIMIT && ADDRESS.test(text);
const MAX_RECIPIENTS = 20;

export const channelName = (id) => t((CHANNEL_KEYS[id] || [id])[0]);

function details(row) {
  const d = row.details || {};
  const facts = [];
  if (row.id === "smtp") {
    facts.push([t("alerts.detail_server"), `${d.host}:${d.port} · ${t(SECURITY_KEYS[d.security] || "alerts.security_starttls")}`]);
    facts.push([t("alerts.detail_signin"), t(AUTH_KEYS[d.auth] || "alerts.auth_none")]);
    facts.push([t("alerts.detail_sender"), d.sender]);
  } else if (row.id === "graph_mail") {
    facts.push([t("alerts.detail_sender"), d.sender]);
  } else {
    facts.push([t("alerts.detail_host"), d.host]);
    if (row.id === "webhook") facts.push([t("alerts.detail_signed"), t(d.signed ? "alerts.signed_yes" : "alerts.signed_no")]);
  }
  return h("dl", { class: "facts" }, facts.flatMap(([label, value]) => [h("dt", {}, label), h("dd", {}, String(value ?? ""))]));
}

function missingNote(row) {
  return h(
    "div",
    { class: "notice" },
    t("alerts.set_these"),
    " ",
    row.missing.flatMap((name, index) => [index ? ", " : "", h("code", {}, name)]),
  );
}

function lastLine(last) {
  if (!last) return h("p", { class: "hint" }, t("alerts.last_none"));
  if (last.ok) return h("p", { class: "hint" }, t("alerts.last_ok", { time: when(last.at) }));
  const reason = last.detail ? `${t(last.code || "error.alert_failed")} — ${last.detail}` : t(last.code || "error.alert_failed");
  return h("p", { class: "hint alert-failed" }, t("alerts.last_failed", { time: when(last.at), reason }));
}

function recipientsOf(text) {
  return text
    .split(/[\s,;]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

// One channel: its state, its settings (kept in `state` until Save), and its test button.
function channelPanel(row, events, state, form) {
  const [nameKey, hintKey] = CHANNEL_KEYS[row.id] || [row.id, row.id];
  const titleId = `alert-${row.id}-title`;
  const live = h("div", { "aria-live": "polite" });
  // Only what was changed is sent: a channel left alone keeps what another person saved.
  const touched = () => {
    state.changed = true;
    form.touched();
  };

  const enabled = h("input", { type: "checkbox", checked: row.enabled, onchange: (event) => { state.enabled = event.target.checked; touched(); } });
  const checks = events.map((event) =>
    h(
      "label",
      { class: "check" },
      h("input", {
        type: "checkbox",
        checked: row.events.includes(event),
        onchange: (changed) => {
          state.events = changed.target.checked ? [...new Set([...state.events, event])] : state.events.filter((item) => item !== event);
          touched();
        },
      }),
      t(`alerts.event_${event}`),
    ),
  );

  let recipients = null;
  let recipientsError = null;
  if (row.needs_recipients) {
    recipientsError = h("p", { class: "field-error", id: `alert-${row.id}-to-error`, "aria-live": "polite" });
    const area = h("textarea", { id: `alert-${row.id}-to`, rows: 3, spellcheck: "false", autocomplete: "off", "aria-describedby": recipientsError.id }, row.to.join("\n"));
    area.oninput = () => {
      state.to = recipientsOf(area.value);
      recipientsError.replaceChildren();
      area.removeAttribute("aria-invalid");
      touched();
    };
    // Checked when the person leaves the field, not at each key: the message stays put while typing.
    area.onblur = () => {
      const wrong = state.to.find((address) => !validAddress(address));
      const text = wrong ? t("alerts.bad_address", { address: wrong }) : state.to.length > MAX_RECIPIENTS ? t("alerts.too_many", { count: MAX_RECIPIENTS }) : "";
      recipientsError.replaceChildren(text);
      if (text) area.setAttribute("aria-invalid", "true");
    };
    state.check = () => {
      area.onblur();
      return !recipientsError.textContent;
    };
    recipients = [...field(t("alerts.recipients"), area, t("alerts.recipients_hint")), recipientsError];
  }

  const showLast = (page) => {
    const fresh = page && page.channels.find((item) => item.id === row.id);
    last.replaceChildren(lastLine(fresh && fresh.last));
  };
  const test = button(t("alerts.test"), () => {
    const screen = currentScreen();
    // busy() enables the button again when it ends: what was typed meanwhile still waits for Save.
    return busy(test, async () => {
      live.replaceChildren();
      try {
        const page = await api("POST", `/api/alerts/${encodeURIComponent(row.id)}/test`);
        if (screen !== currentScreen()) return;
        showLast(page);
        live.replaceChildren(h("p", { class: "notice ok", role: "status" }, t("alerts.test_sent", { channel: t(nameKey) })));
      } catch (error) {
        if (screen !== currentScreen()) return;
        live.replaceChildren(errorBox(error));
        // A failed test is recorded on the server as the channel's last result.
        api("GET", "/api/alerts").then((page) => screen === currentScreen() && showLast(page), () => {});
      }
    }).finally(() => {
      test.disabled = form.dirty || !row.configured;
    });
  }, "small");
  test.disabled = !row.configured;
  form.tests.push({ node: test, configured: row.configured });
  const last = h("div", {}, lastLine(row.last));

  return h(
    "section",
    { class: "panel alert-channel", "aria-labelledby": titleId },
    h(
      "div",
      { class: "alert-head" },
      h("h2", { id: titleId }, t(nameKey)),
      h("span", { class: `badge ${row.configured ? "ok" : "idle"}` }, t(row.configured ? "alerts.configured" : "alerts.not_configured")),
    ),
    h("p", { class: "hint" }, t(hintKey)),
    row.configured ? details(row) : missingNote(row),
    h("label", { class: "check alert-enabled" }, enabled, t("alerts.enabled")),
    h("fieldset", { class: "alert-events" }, h("legend", {}, t("alerts.events")), checks),
    recipients,
    last,
    h("div", { class: "row" }, test),
    live,
  );
}

function languagePanel(page, state, form) {
  const languages = page.languages.map((code) => [code, t(`alerts.language_${code}`)]);
  const choice = select(languages, page.language, {
    id: "alert-language",
    onchange: (event) => {
      state.language = event.target.value;
      state.languageChanged = true;
      form.touched();
    },
  });
  return h(
    "section",
    { class: "panel", "aria-labelledby": "alert-language-title" },
    h("h2", { id: "alert-language-title" }, t("alerts.messages_title")),
    field(t("alerts.language"), choice, t("alerts.language_hint")),
  );
}

function saveBar(page, state, form) {
  const message = h("div", { "aria-live": "polite" });
  const pending = h("p", { class: "hint", hidden: true }, t("alerts.save_first"));
  form.pending = pending;
  const save = button(t("alerts.save"), () => {
    if (!Object.values(state.channels).every((channel) => !channel.check || channel.check())) {
      message.replaceChildren(h("div", { class: "notice error", role: "alert" }, t("alerts.fix_first")));
      return;
    }
    const screen = currentScreen();
    return busy(save, async () => {
      message.replaceChildren();
      const channels = Object.fromEntries(
        Object.entries(state.channels)
          .filter(([, channel]) => channel.changed)
          .map(([id, channel]) => {
            const sent = { enabled: channel.enabled, events: channel.events };
            if (channel.to) sent.to = channel.to;
            return [id, sent];
          }),
      );
      const changes = { channels };
      if (state.languageChanged) changes.language = state.language;
      try {
        await api("PUT", "/api/alerts", changes);
        if (screen === currentScreen()) showAlerts(t("alerts.saved"));
      } catch (error) {
        if (screen === currentScreen()) message.replaceChildren(errorBox(error));
      }
    });
  });
  const by = page.settings_by && page.settings_by.by ? h("p", { class: "hint" }, t("alerts.changed_by", { name: page.settings_by.by, time: when(page.settings_by.at) })) : null;
  return h("section", { class: "panel" }, pending, h("div", { class: "row" }, save), by, message);
}

// ---------------------------------------------------------------- page

export async function showAlerts(flash = null) {
  setRoute("#/automations/alerts");
  drawNav("automations");
  const screen = currentScreen();
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  const back = h("a", { href: "#/automations", class: "btn ghost" }, t("alerts.back"));
  show(h("div", { class: "head" }, h("h1", {}, t("alerts.title")), back), h("p", { class: "hint" }, t("alerts.intro")), body);
  try {
    const page = await api("GET", "/api/alerts");
    if (screen !== currentScreen()) return;
    const state = {
      language: page.language,
      channels: Object.fromEntries(page.channels.map((row) => [row.id, { enabled: row.enabled, events: [...row.events], ...(row.needs_recipients ? { to: [...row.to] } : {}) }])),
    };
    // A test uses what is saved: once something changed, the tests wait for Save.
    const form = {
      tests: [],
      pending: null,
      dirty: false,
      touched() {
        this.dirty = true;
        for (const test of this.tests) test.node.disabled = true;
        if (this.pending) this.pending.hidden = false;
      },
    };
    const panels = page.channels.map((row) => channelPanel(row, page.events, state.channels[row.id], form));
    body.replaceChildren(...[flashBox(flash), languagePanel(page, state, form), ...panels, saveBar(page, state, form)].filter(Boolean));
  } catch (error) {
    if (screen === currentScreen()) body.replaceChildren(errorBox(error));
  }
}

// The short panel of the Automations page: where notifications go, and the way to the page.
// `page` is the answer of /api/alerts, or null when it could not be read.
export function alertsSummary(page) {
  const active = page ? page.channels.filter((row) => row.enabled && row.configured).map((row) => channelName(row.id)) : [];
  let state = active.length ? t("alerts.summary_on", { channels: active.join(", ") }) : t("alerts.summary_none");
  if (!page) state = t("alerts.summary_unreadable");
  return h(
    "section",
    { class: "panel", "aria-labelledby": "alert-summary-title" },
    h("h2", { id: "alert-summary-title" }, t("alerts.summary_title")),
    h("p", { class: page ? "" : "muted" }, state),
    h("div", { class: "row" }, h("a", { href: "#/automations/alerts", class: "btn ghost" }, t("alerts.summary_open"))),
  );
}
