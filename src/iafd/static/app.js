// IntuneAppFastDeploy - single page interface, no build step, no dependency.
// All texts come from /locales/<language>.json: adding a language = adding a file.
// The Scripts section lives in scripts.js and uses the helpers exported here.

import { showAlerts } from "./alerts.js";
import { showAutomations } from "./automations.js";
import { showScript, showScripts } from "./scripts.js";
import { showUpdateRule } from "./updaterules.js";
import { showUpdates } from "./updates.js";
import { showWindowsBuild } from "./windowsbuild.js";
import { showWindowsVersions } from "./windowsversions.js";
import { showWingetApps, showWingetCatalog } from "./wingetapps.js";
import { automationNotice, fieldNames, showAutomated, showNewAutomated, sourceText } from "./win32.js";

const main = document.getElementById("main");
export let config = {};
let section = "apps";
let strings = {};
let fallback = {};

// ---------------------------------------------------------------- helpers

// A text of the language files, by its own key only: "constructor" or "__proto__" coming
// from a server answer must not reach what every object inherits.
const own = (table, key) => (Object.hasOwn(table, key) ? table[key] : undefined);

export function hasText(key) {
  return own(strings, key) !== undefined || own(fallback, key) !== undefined;
}

export function t(key, vars = {}) {
  let text = own(strings, key) ?? own(fallback, key) ?? key;
  // A function as replacement: "$&" or "$1" in a device or app name stays as typed.
  for (const [name, value] of Object.entries(vars)) text = text.replaceAll(`{${name}}`, () => String(value));
  return text;
}

export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value == null) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

const APP_NAME = "IntuneAppFastDeploy";
// The title of the screen last shown: the focus only moves when the screen changes,
// not when the same screen is drawn again (a progress screen is redrawn every second).
let shownTitle = null;

export function show(...nodes) {
  main.replaceChildren(...nodes.flat().filter(Boolean));
  window.scrollTo(0, 0);
  const heading = main.querySelector("h1");
  const title = heading?.firstChild?.textContent.trim() || "";
  document.title = title ? `${title} — ${APP_NAME}` : APP_NAME;
  if (title === shownTitle && heading) return;
  shownTitle = title;
  // Keyboard and screen reader users land on the new screen instead of the top of the page.
  if (heading) heading.tabIndex = -1;
  (main.querySelector("[data-autofocus]") || heading || main).focus({ preventScroll: true });
}

// ---------------------------------------------------------------- navigation

// Each screen that can be found again has an address ("#/apps/<id>"), so that the Back
// button of the browser, a reload and a bookmark all work. Forms in progress share
// "#/work": they cannot be rebuilt from an address, going back to one opens the list.
export const WORK = "#/work";
// Same shape as the server accepts (inventory.safe_id), minus "." and ".." which a URL would resolve.
const SAFE_ID = /^(?!\.+$)[A-Za-z0-9_.-]{1,128}$/;
let replaceRoute = false;
// Counts the screens opened. A background loop remembers the number it started under and
// stops once it has changed, instead of drawing over the screen the person moved to.
let screenNumber = 0;
// Whether someone is signed in: the sections a person may open come with their profile.
let signedIn = false;

export const currentScreen = () => screenNumber;

export function setRoute(hash) {
  screenNumber += 1;
  if (location.hash === hash) return;
  // A form that is left cannot be reopened: its entry is replaced, so that Back skips it.
  if (replaceRoute || location.hash === WORK) history.replaceState(null, "", hash);
  else history.pushState(null, "", hash);
}

function decodePart(part) {
  try {
    return decodeURIComponent(part || "");
  } catch {
    return "";
  }
}

// Draws the screen the address names. The address comes from outside: only known shapes are followed.
function openRoute() {
  // Missing parts are empty strings: a regular expression would read undefined as the word "undefined".
  const [, area = "", first = "", second = ""] = location.hash.split("/").map(decodePart);
  replaceRoute = true;
  try {
    if (area === "apps" && SAFE_ID.test(first)) return showApp(first);
    if (area === "inventory") {
      if (first === "devices" && SAFE_ID.test(second)) return showDevice(second);
      return showInventory(first === "devices" ? "devices" : "software");
    }
    if (area === "removals") return SAFE_ID.test(first) ? showRemoval(first) : showRemovals();
    if (area === "scripts") {
      if (first === "detections" || first === "remediations" || !first) return showScripts(first || "detections");
      if (SAFE_ID.test(first)) return showScript(first);
      return showScripts("detections");
    }
    if (area === "updates") {
      if (first === "windows") return showWindowsBuild();
      if (first === "versions") return showWindowsVersions();
      if (first === "catalog") return showWingetCatalog();
      if (first === "apps") return showWingetApps();
      return first === "rules" && SAFE_ID.test(second) ? showUpdateRule(second) : showUpdates();
    }
    if (area === "automations") {
      if (first === "alerts") return showAlerts();
      if (first === "new") return showNewAutomated(SAFE_ID.test(second) ? second : "");
      return SAFE_ID.test(first) ? showAutomated(first) : showAutomations();
    }
    return showApps();
  } finally {
    replaceRoute = false;
  }
}

class ApiError extends Error {
  constructor(code, detail) {
    super(code);
    this.code = code;
    this.detail = detail || "";
  }
}

function errorText(error) {
  const code = error.code || "error.unexpected";
  const detail = error.detail || (error.code ? "" : error.message);
  return detail ? `${t(code)} — ${detail}` : t(code);
}

export function errorBox(error) {
  return h("div", { class: "notice error", role: "alert" }, errorText(error));
}

export async function api(method, url, body) {
  const options = { method, headers: { "X-IAFD": "1" } };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new ApiError("error.network");
  }
  if (!response.ok) throw await responseError(response);
  return readJson(response);
}

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return {}; /* empty body */
  }
}

// The error an answer that is not OK stands for, as api() throws it; a 401 opens the sign-in.
// Also for a call that cannot go through api(), such as a file download.
export async function responseError(response) {
  const error = (await readJson(response))?.error || {};
  if (response.status === 401) {
    showLogin(error.code === "error.session_expired" ? error.code : null);
  }
  const fallback = response.status === 413 ? "error.too_large" : "error.http";
  return new ApiError(error.code || fallback, error.detail);
}

function bytes(value) {
  if (value == null) return "";
  const units = ["B", "KB", "MB", "GB"];
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(index ? 1 : 0)} ${units[index]}`;
}

export function field(label, control, hint) {
  return [
    h("label", { class: "field" }, h("span", {}, label), control),
    hint ? h("p", { class: "hint" }, hint) : null,
  ];
}

export function input(value, attrs = {}) {
  return h("input", { type: "text", value: value ?? "", spellcheck: false, ...attrs });
}

export function select(options, value, attrs = {}) {
  const node = h(
    "select",
    attrs,
    options.map(([key, label]) => h("option", { value: key }, label)),
  );
  node.value = value;
  return node;
}

export function button(label, onclick, cls = "") {
  return h("button", { type: "button", class: cls, onclick }, label);
}

export async function busy(node, action) {
  if (node) {
    node.disabled = true;
    node.setAttribute("aria-busy", "true");
  }
  try {
    return await action();
  } finally {
    if (node) {
      node.disabled = false;
      node.removeAttribute("aria-busy");
    }
  }
}

// Where the person is in the three stages of a publication: 1 installer, 2 review, 3 publication.
function stepper(current) {
  const labels = [t("wizard.step_file"), t("wizard.step_review"), t("wizard.step_publish")];
  return h(
    "ol",
    { class: "stepper" },
    labels.map((label, index) =>
      h("li", { class: index + 1 === current ? "current" : index + 1 < current ? "done" : "", "aria-current": index + 1 === current ? "step" : null }, label),
    ),
  );
}

// ---------------------------------------------------------------- language

async function loadLanguage(code) {
  try {
    const response = await fetch(`/locales/${code}.json`);
    return response.ok ? await response.json() : {};
  } catch {
    return {}; // the keys show instead of the texts, the page still works
  }
}

async function setLanguage(code) {
  if (!config.languages[code]) code = config.languages[config.default_language] ? config.default_language : "en";
  strings = await loadLanguage(code);
  document.documentElement.lang = code;
  try {
    localStorage.setItem("iafd_language", code);
  } catch {
    /* storage unavailable */
  }
  document.getElementById("language").value = code;
  document.getElementById("skip").textContent = t("nav.skip");
  document.getElementById("logout").textContent = t("action.sign_out");
  drawThemeButton();
  document.getElementById("footer").textContent = t("footer.privacy", { version: config.version });
}

// ---------------------------------------------------------------- theme

function currentTheme() {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

// The button names what it switches to, and says whether the dark theme is on.
function drawThemeButton() {
  const button = document.getElementById("theme");
  const dark = currentTheme() === "dark";
  button.textContent = t(dark ? "theme.to_light" : "theme.to_dark");
  button.setAttribute("aria-pressed", String(dark));
}

// Kept in this browser, and on the account when someone is signed in.
function applyTheme(theme, { remember = true } = {}) {
  if (theme !== "light" && theme !== "dark") return;
  document.documentElement.dataset.theme = theme;
  if (remember) {
    try {
      localStorage.setItem("iafd_theme", theme);
    } catch {
      /* storage unavailable: the choice lasts until the page is closed */
    }
  }
  drawThemeButton();
}

async function toggleTheme() {
  const theme = currentTheme() === "dark" ? "light" : "dark";
  applyTheme(theme);
  if (!signedIn) return;
  try {
    await api("PUT", "/api/me/preferences", { theme });
  } catch {
    /* kept in this browser anyway; the account keeps its previous choice */
  }
}

function preferredLanguage() {
  try {
    const saved = localStorage.getItem("iafd_language");
    if (saved) return saved;
  } catch {
    /* storage unavailable */
  }
  const browser = (navigator.language || "").slice(0, 2).toLowerCase();
  return config.languages[browser] ? browser : config.default_language;
}

// ---------------------------------------------------------------- sign-in

function showLogin(reason) {
  screenNumber += 1;
  signedIn = false;
  config.features = {};
  for (const name of ["group_picker", "device_inventory", "device_groups"]) config[name] = false;
  document.getElementById("nav").replaceChildren();
  document.getElementById("logout").hidden = true;
  document.getElementById("user").textContent = "";
  if (!config.configured) {
    show(
      h(
        "div",
        { class: "panel" },
        h("h1", {}, t("setup.title")),
        h("p", {}, t("setup.text")),
        h("p", { class: "mono" }, `${t("setup.redirect")} ${config.redirect_uri}`),
      ),
    );
    return;
  }
  show(
    h(
      "div",
      { class: "panel" },
      h("h1", {}, t("login.title")),
      h("p", { class: "muted" }, t("login.text")),
      // The reason comes from the address: only a known error key is shown, never the
      // text someone put in a link.
      reason ? h("div", { class: "notice error", role: "alert" }, t(/^error\.[a-z_]+$/.test(reason) && hasText(reason) ? reason : "error.login_failed")) : null,
      h("a", { class: "btn", href: "/auth/login" }, t("action.sign_in")),
    ),
  );
}

// ---------------------------------------------------------------- app list

// A small tile with the first letter of a name, colored from its publisher: rows of
// software are told apart at a glance. Decoration only, hidden from screen readers.
const TILE_HUES = 8;
function tile(name, publisher) {
  const key = (publisher || name || "").trim().toLowerCase();
  let hash = 0;
  for (const char of key) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
  const letter = (name || "").match(/[\p{L}\p{N}]/u)?.[0] || "?";
  return h("span", { class: `tile hue-${hash % TILE_HUES}`, "aria-hidden": "true" }, letter.toUpperCase());
}

// The name cell of a software row: the tile, then the name that opens it.
function namedCell(name, publisher, open) {
  return h("td", {}, h("span", { class: "named" }, tile(name, publisher), button(name, open, "linkish")));
}

// The sections of the tool. One whose permissions the Entra app registration does not
// grant stays in place, marked as locked: opening it says why.
export function drawNav(current) {
  if (current) section = current;
  // Each section has its own accent color (style.css).
  document.documentElement.dataset.section = section;
  const locked = !config.device_inventory;
  const tab = (key, label, open, isLocked = false) =>
    h(
      "button",
      { type: "button", class: `tab ${section === key ? "current" : ""} ${isLocked ? "locked" : ""}`, "aria-current": section === key ? "page" : null, onclick: open },
      label,
      isLocked ? [" ", h("span", { class: "badge" }, t("nav.locked"))] : null,
    );
  document.getElementById("nav").replaceChildren(
    tab("apps", t("nav.apps"), showApps),
    tab("inventory", t("nav.inventory"), () => showInventory("software"), locked),
    tab("removals", t("nav.removals"), showRemovals, locked),
    tab("scripts", t("nav.scripts"), () => showScripts("detections"), !config.scripts),
    tab("updates", t("nav.updates"), () => showUpdates(), !config.updates && !config.windows_build && !config.windows_versions),
    tab("automations", t("nav.automations"), () => showAutomations()),
  );
  // On a narrow screen the sections scroll sideways: the current one is kept in view,
  // by scrolling the strip alone (never the page).
  const strip = document.getElementById("nav");
  const shown = strip.querySelector("[aria-current=page]");
  if (shown && strip.scrollWidth > strip.clientWidth) {
    const left = shown.offsetLeft - strip.offsetLeft;
    if (left < strip.scrollLeft || left + shown.offsetWidth > strip.scrollLeft + strip.clientWidth) {
      strip.scrollLeft = left - (strip.clientWidth - shown.offsetWidth) / 2;
    }
  }
}

// ---------------------------------------------------------------- locked sections

const LOCKED_STEPS = ["locked.step1", "locked.step2", "locked.step3", "locked.step4"];
const LOCKED_ABOUT = {
  group_picker: "groups.search_teaser",
  device_inventory: "locked.about_device_inventory",
  device_groups: "locked.about_device_groups",
  scripts: "locked.about_scripts",
  scripts_write: "locked.about_scripts_write",
  updates: "locked.about_updates",
  windows_build: "locked.about_windows_build",
  windows_versions: "locked.about_windows_versions",
};
const LOCKED_TITLES = {
  group_picker: "groups.setup_show",
  scripts: "locked.title_scripts",
  device_groups: "locked.title_device_groups",
  scripts_write: "locked.title_scripts_write",
};

// Why a section cannot be used and what to grant in Entra: the app registration decides,
// nothing is to be changed on the server.
function lockedGuide(feature) {
  const missing = config.features?.[feature]?.missing || [];
  return h(
    "div",
    { class: "ge-guide" },
    h("p", {}, rich(t(LOCKED_ABOUT[feature]))),
    h("p", {}, t("locked.missing")),
    h("ul", { class: "locked-list" }, missing.map((name) => h("li", {}, h("code", { class: "ge-code" }, name)))),
    h("ol", {}, LOCKED_STEPS.map((key) => h("li", {}, rich(t(key))))),
    feature === "group_picker" ? h("p", { class: "ge-help" }, rich(t("groups.setup_scope"))) : null,
  );
}

// The same, folded under one line, where a locked part sits inside a screen that works.
// Reads the settings of the page even where a local name hides ``config``.
function hasFeature(feature) {
  return !!config[feature];
}

export function lockedNote(feature) {
  return h("details", { class: "ge-more ge-off" }, h("summary", {}, t(LOCKED_TITLES[feature]), " ", h("span", { class: "badge" }, t("nav.locked"))), lockedGuide(feature));
}

// A whole section that is locked: its tab opens this instead.
const LOCKED_TABS = {
  inventory: ["#/inventory/software", "nav.inventory"],
  removals: ["#/removals", "nav.removals"],
  scripts: ["#/scripts/detections", "nav.scripts"],
  updates: ["#/updates", "nav.updates"],
  windows: ["#/updates/windows", "nav.updates"],
  versions: ["#/updates/versions", "nav.updates"],
};

// `extra` is drawn next to the title (the sub-tabs of Updates).
export function showLocked(feature, tab, extra = null) {
  const [route, title] = LOCKED_TABS[tab] || LOCKED_TABS.inventory;
  setRoute(route);
  drawNav(tab === "windows" || tab === "versions" ? "updates" : tab);
  show(
    h("div", { class: "head" }, h("h1", {}, t(title), " ", h("span", { class: "badge" }, t("nav.locked"))), extra),
    h("div", { class: "panel" }, lockedGuide(feature)),
  );
}

// `flash` is a text to show above the list; a click event passed in by a button is not one.
async function showApps(flash = null) {
  setRoute("#/apps");
  drawNav("apps");
  const list = h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading")));
  const search = h("input", { type: "search", placeholder: t("apps.search"), "aria-label": t("apps.search"), class: "grow" });
  show(
    h(
      "div",
      { class: "head" },
      h("h1", {}, t("apps.title")),
      search,
      button(t("action.new_app"), () => showWizard(null)),
    ),
    config.config_writable ? null : h("div", { class: "notice error", role: "alert" }, t("error.config_not_writable")),
    typeof flash === "string" ? h("div", { class: "notice ok", role: "status" }, flash) : null,
    list,
  );
  let apps;
  try {
    apps = (await api("GET", "/api/apps")).apps;
  } catch (error) {
    list.replaceChildren(errorBox(error));
    return;
  }
  const draw = () => {
    const query = search.value.trim().toLowerCase();
    const rows = apps.filter((app) => `${app.name} ${app.publisher}`.toLowerCase().includes(query));
    if (!rows.length) {
      list.replaceChildren(h("p", { class: "empty muted" }, t(apps.length ? "apps.no_match" : "apps.empty")));
      return;
    }
    list.replaceChildren(
      table(
        [t("apps.name"), t("apps.version"), t("apps.publisher"), t("apps.status"), ""],
        rows.map((app) =>
          h(
            "tr",
            {},
            namedCell(app.name, app.publisher, () => showApp(app.id)),
            h("td", {}, app.version || "—"),
            h("td", {}, app.publisher),
            h(
              "td",
              {},
              h("span", { class: `badge ${app.assigned ? "ok" : "idle"}` }, t(app.assigned ? "apps.assigned" : "apps.unassigned")),
              app.superseded ? [" ", h("span", { class: "badge superseded" }, t("apps.superseded"))] : null,
            ),
            h("td", { class: "actions" }, button(t("action.update"), () => showWizard(app.id), "small ghost")),
          ),
        ),
      ),
    );
  };
  search.addEventListener("input", draw);
  draw();
}

// ---------------------------------------------------------------- group editor

function targetLabel(target) {
  if (target.type === "allDevices") return t("target.all_devices");
  if (target.type === "allUsers") return t("target.all_users");
  return target.name ? `${target.name} (${target.id})` : target.id;
}

// The guides carry a little markup: `code`, **a label of the interface** and https links.
// Built as nodes, never as HTML.
function rich(text) {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*|https:\/\/[^\s)]+)/).map((part) => {
    if (/^`.+`$/.test(part)) return h("code", { class: "ge-code" }, part.slice(1, -1));
    if (/^\*\*.+\*\*$/.test(part)) return h("strong", {}, part.slice(2, -2));
    if (part.startsWith("https://")) return h("a", { href: part, target: "_blank", rel: "noopener noreferrer" }, part.slice(8));
    return part;
  });
}

// A text of the language files with its markup (see rich), and values put in as plain
// text: a name read from Intune or a device may hold `, ** or an https link, never taken
// as markup or turned into a link. A placeholder must stand outside any markup of the
// text (not inside **…** or `…`): the text is cut at the placeholders first.
export function richT(key, vars = {}) {
  const template = own(strings, key) ?? own(fallback, key) ?? key;
  return template.split(/(\{[a-z_]+\})/).flatMap((part) => {
    const name = /^\{([a-z_]+)\}$/.exec(part)?.[1];
    if (name && Object.hasOwn(vars, name)) return [String(vars[name])];
    return rich(part);
  });
}

// Short explanations, one per line; what is absent is skipped. A string is a text of the
// language files (with its markup); a list of nodes or strings is used as it is (richT).
export function notes(...texts) {
  return h("ul", { class: "ge-notes" }, texts.filter(Boolean).map((text) => h("li", {}, typeof text === "string" ? rich(text) : text)));
}

// The long explanations of a panel, folded: what is always on screen stays short.
// An item is a text, or [what it is about, text].
function howItWorks(...items) {
  return h(
    "details",
    { class: "ge-more ge-how" },
    h("summary", {}, t("groups.how")),
    h(
      "ul",
      { class: "ge-guide ge-list" },
      items.filter(Boolean).map((item) => h("li", {}, rich(Array.isArray(item) ? t("groups.term", { term: item[0], text: item[1] }) : item))),
    ),
  );
}

// What the parts of a group editor mean, for the folded explanations.
function targetHelp(withIntent) {
  return [
    withIntent ? t("groups.intent_required_hint") : null,
    withIntent ? t("groups.intent_available_hint") : null,
    t("groups.all_devices_hint"),
    t("groups.all_users_hint"),
    config.group_picker ? [t("rollout.search_group"), t("groups.search_hint")] : null,
  ];
}

// The explanation of the choice a select shows, kept in step with it.
function explained(control, textFor, id) {
  const hint = h("p", { class: "hint ge-hint", id });
  const sync = () => hint.replaceChildren(...rich(textFor(control.value)));
  control.setAttribute("aria-describedby", id);
  control.addEventListener("change", sync);
  sync();
  return hint;
}

const GROUP_ID_SHAPE = "00000000-0000-0000-0000-000000000000";
const INTENT_HINTS = { required: "groups.intent_required_short", available: "groups.intent_available_short" };
let groupEditors = 0;

// Shown under the Object ID fields when the search of groups is locked: one line saying
// that it exists, and how to unlock it behind that line.
function groupSearchOff() {
  return lockedNote("group_picker");
}

// ``isChosen(id)`` tells a group already in the list: it is left out of the results,
// and comes back as soon as it is removed from the list (``refresh``).
function groupSearch(uid, add, isChosen) {
  const results = h("div", { class: "results ge-results", "aria-live": "polite" });
  const query = h("input", { type: "search", id: `${uid}-search`, placeholder: t("groups.search_placeholder"), autocomplete: "off" });
  let timer;
  let request = 0;
  let found = null; // the last answer, kept to redraw it when the list changes
  const refresh = () => {
    if (!found) return;
    const shown = found.filter((group) => !isChosen(group.id));
    results.replaceChildren(
      ...(shown.length
        ? shown.map((group) =>
            h(
              "button",
              {
                type: "button",
                class: "linkish ge-result",
                onclick: () => {
                  add({ type: "group", id: group.id, name: group.name });
                  // The button just went away with the group: keep the focus in the search.
                  query.focus();
                },
              },
              h("span", {}, group.name),
              h("span", { class: "mono muted" }, group.id),
            ),
          )
        : [h("span", { class: "muted" }, t("rollout.no_result"))]),
    );
  };
  query.addEventListener("input", () => {
    clearTimeout(timer);
    // What is typed now makes every answer still on its way out of date.
    const mine = ++request;
    timer = setTimeout(async () => {
      found = null;
      results.replaceChildren(h("span", { class: "muted" }, t("groups.searching")));
      try {
        const groups = (await api("GET", `/api/groups?q=${encodeURIComponent(query.value)}`)).groups;
        if (mine !== request) return;
        found = groups;
        refresh();
      } catch (error) {
        if (mine === request) results.replaceChildren(errorBox(error));
      }
    }, 300);
  });
  const node = h(
    "div",
    { class: "ge-part" },
    h("label", { class: "ge-label", for: `${uid}-search` }, t("rollout.search_group")),
    query,
    results,
  );
  return { node, refresh };
}

export function stageEditor(title, hint, stage, options = {}) {
  const uid = `ge-${++groupEditors}`;
  const state = { intent: stage?.intent || "required", targets: [...(stage?.targets || [])] };
  const chips = h("div", { class: "chips", role: "group", tabIndex: -1, "aria-labelledby": `${uid}-chosen` });
  const message = h("div", { role: "alert", id: `${uid}-error` });
  const status = h("p", { class: "ge-status", role: "status" });
  // Emptied first, filled a frame later: a screen reader then reads the same sentence twice in a row.
  const say = (text) => {
    status.textContent = "";
    requestAnimationFrame(() => { status.textContent = text; });
  };
  const isChosen = (id) => state.targets.some((item) => item.type === "group" && item.id.toLowerCase() === id.toLowerCase());
  let search = null; // the search by name, when the app registration allows it
  const draw = () => {
    search?.refresh();
    chips.replaceChildren(
      ...(state.targets.length
        ? state.targets.map((target, index) =>
            h(
              "span",
              { class: "chip" },
              targetLabel(target),
              h("button", { type: "button", "aria-label": `${t("action.remove")} — ${targetLabel(target)}`, onclick: () => remove(index) }, "×"),
            ),
          )
        : [h("span", { class: "muted" }, t("rollout.no_group"))]),
    );
  };
  // The removed chip had the focus: hand it to its neighbour, or to the list when it is empty.
  const remove = (index) => {
    const [removed] = state.targets.splice(index, 1);
    say(t("groups.removed", { name: removed.name || targetLabel(removed) }));
    draw();
    const buttons = chips.querySelectorAll("button");
    (buttons[Math.min(index, buttons.length - 1)] || chips).focus();
  };
  // Returns false when the target is refused, so that what was typed is kept.
  const add = (target) => {
    message.replaceChildren();
    const key = target.type === "group" ? target.id.toLowerCase() : target.type;
    if (target.type === "group" && !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(target.id)) {
      message.replaceChildren(h("div", { class: "notice error" }, t("error.bad_group_id")));
      status.textContent = "";
      return false;
    }
    const known = state.targets.some((item) => (item.type === "group" ? item.id.toLowerCase() : item.type) === key);
    if (!known) state.targets.push(target);
    draw();
    say(t(known ? "groups.already" : "groups.added", { name: target.name || targetLabel(target) }));
    return true;
  };
  const intent = select([["required", t("intent.required")], ["available", t("intent.available")]], state.intent, {
    id: `${uid}-intent`,
    onchange: (event) => { state.intent = event.target.value; },
  });
  // The refusal is about what was typed: it goes away as soon as that changes.
  const clearRefusal = (event) => {
    event.target.removeAttribute("aria-invalid");
    message.replaceChildren();
  };
  const groupId = input("", { id: `${uid}-id`, placeholder: GROUP_ID_SHAPE, class: "mono ge-id", autocomplete: "off", "aria-describedby": `${uid}-error`, oninput: clearRefusal });
  const groupName = input("", { id: `${uid}-name`, placeholder: t("groups.label_placeholder"), class: "ge-name", autocomplete: "off" });
  const addManual = () => {
    const added = add({ type: "group", id: groupId.value.trim(), name: groupName.value.trim() });
    if (!added) groupId.setAttribute("aria-invalid", "true");
    if (added) {
      groupId.value = "";
      groupName.value = "";
    }
    groupId.focus();
  };
  for (const control of [groupId, groupName]) {
    control.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.isComposing) return;
      event.preventDefault();
      addManual();
    });
  }
  const manual = h(
    "div",
    { class: "ge-part" },
    h(
      "div",
      { class: "ge-fields" },
      h("div", { class: "ge-field" }, h("label", { class: "ge-label", for: `${uid}-id` }, t("rollout.group_id")), groupId),
      h("div", { class: "ge-field" }, h("label", { class: "ge-label", for: `${uid}-name` }, t("rollout.group_name")), groupName),
      button(t("action.add_group"), addManual, "ghost"),
    ),
    message,
    h(
      "details",
      { class: "ge-more" },
      h("summary", {}, t("groups.find_id_show")),
      h("div", { class: "ge-guide" }, h("p", {}, rich(t("groups.find_id_text"))), h("p", {}, t("groups.label_hint"))),
    ),
  );
  search = config.group_picker ? groupSearch(uid, add, isChosen) : null;
  // Choosing a group takes fields and explanations: they only show when asked for.
  const groupForm = h(
    "div",
    { class: "ge-group", id: `${uid}-group`, hidden: true },
    search ? search.node : manual,
    // With the search, typing an identifier is the exception: it stays folded.
    config.group_picker ? h("details", { class: "ge-more" }, h("summary", {}, t("rollout.manual")), manual) : groupSearchOff(),
  );
  const openGroup = button(t("groups.add_group"), () => {
    groupForm.hidden = !groupForm.hidden;
    openGroup.setAttribute("aria-expanded", String(!groupForm.hidden));
    if (!groupForm.hidden) groupForm.querySelector("input").focus();
  }, "ghost small");
  openGroup.setAttribute("aria-expanded", "false");
  openGroup.setAttribute("aria-controls", `${uid}-group`);
  draw();
  const node = h(
    "div",
    { class: `stage ge ${options.ring ? `ring-${options.ring}` : ""}` },
    h("div", { class: "ge-top" }, h("h3", {}, title), hint ? h("p", { class: "hint" }, hint) : null),
    options.noIntent
      ? null
      : h(
          "div",
          { class: "ge-intent" },
          h("label", { class: "ge-label", for: `${uid}-intent` }, t("rollout.intent")),
          intent,
          explained(intent, (value) => t(INTENT_HINTS[value]), `${uid}-intent-help`),
        ),
    h("span", { class: "ge-label", id: `${uid}-chosen` }, t("groups.selected")),
    chips,
    status,
    h(
      "div",
      { class: "ge-addbar", role: "group", "aria-labelledby": `${uid}-add` },
      h("span", { class: "ge-label", id: `${uid}-add` }, t("groups.add_title")),
      openGroup,
      button(t("target.all_devices"), () => add({ type: "allDevices" }), "ghost small"),
      button(t("target.all_users"), () => add({ type: "allUsers" }), "ghost small"),
    ),
    groupForm,
  );
  return { node, value: () => ({ intent: state.intent, targets: state.targets }) };
}

// What people see on their device when Intune installs an application
// (win32LobAppNotification), with the key of each label.
const NOTIFY_KEYS = { showAll: "notify.show_all", showReboot: "notify.show_reboot", hideAll: "notify.hide_all" };

function notifySelect(value) {
  return select(Object.entries(NOTIFY_KEYS).map(([key, label]) => [key, t(label)]), value in NOTIFY_KEYS ? value : "showAll");
}

const NOTIFY_HINTS = { showAll: "notify.show_all_hint", showReboot: "notify.show_reboot_hint", hideAll: "notify.hide_all_hint" };

// The setting and what the chosen option shows on the device. When it is used is said
// behind "Learn more", unless the panel explains it with the rest (more = false).
function notifyField(control, more = true) {
  const id = `notify-${++groupEditors}`;
  return [
    ...field(t("notify.label"), control),
    explained(control, (value) => t(NOTIFY_HINTS[value]), id),
    more ? h("details", { class: "ge-more ge-after" }, h("summary", {}, t("groups.more")), h("p", { class: "ge-guide" }, t("notify.hint"))) : null,
  ];
}

const WHERE_HINTS = { pilot: "rollout.to_pilot_hint", prod: "rollout.to_prod_hint", none: "rollout.to_none_hint" };

// "Assign ... to": each choice says who receives the application when it is published.
function whereField(control, isUpdate, hasPilot) {
  const id = `where-${++groupEditors}`;
  const textFor = (value) => {
    const parts = [t(WHERE_HINTS[value])];
    // Only an update has a previous version to copy the assignments from.
    if (isUpdate && value === "prod") parts.push(t("rollout.to_prod_previous"));
    if (isUpdate && !hasPilot) parts.push(t("rollout.no_pilot_hint"));
    return parts.join(" ");
  };
  return [...field(t(isUpdate ? "rollout.where" : "rollout.where_new"), control), explained(control, textFor, id)];
}

// ---------------------------------------------------------------- advanced settings

const RESTART_KEYS = {
  basedOnReturnCode: "advanced.restart_return_code",
  allow: "advanced.restart_allow",
  suppress: "advanced.restart_suppress",
  force: "advanced.restart_force",
};
// The numeric fields: key in the form and label (which gives the unit).
const ADVANCED_NUMBERS = [
  ["disk_space_mb", "advanced.disk_space"],
  ["memory_mb", "advanced.memory"],
  ["processors", "advanced.processors"],
  ["cpu_speed_mhz", "advanced.cpu_speed"],
  ["max_run_time", "advanced.max_run_time"],
];

// "1607" -> "Windows 10 1607", "Windows11_23H2" -> "Windows 11 23H2". Intune writes 20H2 as "2H20".
function windowsLabel(value) {
  if (value === "2H20") return "Windows 10 20H2";
  const named = /^Windows(\d+)_(.+)$/.exec(value);
  if (named) return `Windows ${named[1]} ${named[2]}`;
  return /^\d{4}$|^\d\dH\d$/.test(value) ? `Windows 10 ${value}` : value;
}

// The fields of the advanced settings and what they hold. Filled with the defaults of the
// tool for a new application, with what Intune holds for one that exists: what is left
// alone is not sent.
function advancedFields(advanced) {
  const numbers = {};
  for (const [key] of ADVANCED_NUMBERS) {
    numbers[key] = input(advanced[key] ?? "", { inputMode: "numeric", autocomplete: "off", placeholder: key === "max_run_time" ? "60" : "" });
  }
  const releases = (config.windows_releases || []).map((value) => [value, windowsLabel(value)]);
  if (advanced.windows_release && !releases.some(([value]) => value === advanced.windows_release)) {
    releases.push([advanced.windows_release, windowsLabel(advanced.windows_release)]);
  }
  if (!advanced.windows_release) releases.unshift(["", t("advanced.windows_unset")]);
  const windows = select(releases, advanced.windows_release || "");
  const restart = select(Object.entries(RESTART_KEYS).map(([key, label]) => [key, t(label)]), advanced.restart_behavior);
  const allowUninstall = h("input", { type: "checkbox", checked: !!advanced.allow_uninstall });
  return {
    nodes: [
      h("h3", { class: "sub" }, t("advanced.requirements")),
      h("p", { class: "hint" }, t("advanced.requirements_hint")),
      h("div", { class: "two" }, h("div", {}, field(t("advanced.disk_space"), numbers.disk_space_mb)), h("div", {}, field(t("advanced.memory"), numbers.memory_mb))),
      h("div", { class: "two" }, h("div", {}, field(t("advanced.processors"), numbers.processors)), h("div", {}, field(t("advanced.cpu_speed"), numbers.cpu_speed_mhz))),
      field(t("advanced.windows"), windows),
      h("h3", { class: "sub" }, t("advanced.install")),
      field(t("advanced.restart"), restart, t("advanced.restart_hint")),
      field(t("advanced.max_run_time"), numbers.max_run_time, t("advanced.max_run_time_hint")),
      h("label", { class: "check" }, allowUninstall, h("span", {}, t("advanced.allow_uninstall"))),
    ].flat(),
    // The label of the first numeric field that is not a whole number above zero, if any.
    invalid: () => {
      const bad = ADVANCED_NUMBERS.find(([key]) => !/^(\d{0,9}[1-9]\d{0,9})?$/.test(numbers[key].value.trim()) || numbers[key].value.trim().length > 10);
      return bad ? t(bad[1]) : null;
    },
    value: () => ({
      ...Object.fromEntries(ADVANCED_NUMBERS.map(([key]) => [key, numbers[key].value.trim()])),
      windows_release: windows.value,
      restart_behavior: restart.value,
      allow_uninstall: allowUninstall.checked,
    }),
  };
}

// Collapsed block of the review screen.
function advancedEditor(advanced, isUpdate) {
  const fields = advancedFields(advanced);
  const body = h("div", { id: "advanced-settings", hidden: true }, fields.nodes);
  const toggle = h("button", { type: "button", class: "ghost", "aria-expanded": "false", "aria-controls": "advanced-settings" }, t("advanced.show"));
  toggle.addEventListener("click", () => {
    body.hidden = !body.hidden;
    toggle.setAttribute("aria-expanded", String(!body.hidden));
    toggle.textContent = t(body.hidden ? "advanced.show" : "advanced.hide");
  });
  return {
    node: h("div", { class: "panel" }, h("h2", {}, t("advanced.title")), h("p", { class: "muted" }, t(isUpdate ? "advanced.intro_update" : "advanced.intro_new")), toggle, body),
    // A field that is refused has to be on screen.
    invalid: () => {
      const bad = fields.invalid();
      if (bad && body.hidden) toggle.click();
      return bad;
    },
    value: fields.value,
  };
}

// The same settings on the application page: as Intune holds them, and a way to change
// them there and then. Only what changed is sent; the installer is not touched.
function advancedFacts(advanced) {
  const rows = ADVANCED_NUMBERS.map(([key, label]) => [t(label), advanced[key] ? String(advanced[key]) : "—"]);
  rows.splice(4, 0, [t("advanced.windows"), advanced.windows_release ? windowsLabel(advanced.windows_release) : "—"], [t("advanced.restart"), t(RESTART_KEYS[advanced.restart_behavior] || "advanced.restart_return_code")]);
  rows.push([t("advanced.allow_uninstall"), t(advanced.allow_uninstall ? "advanced.yes" : "advanced.no")]);
  return h("dl", { class: "facts" }, rows.flatMap(([label, value]) => [h("dt", {}, label), h("dd", {}, value)]));
}

function advancedSection(appId, advanced) {
  const content = h("div", {});
  const message = h("div", { "aria-live": "polite" });
  const read = (current) => {
    const edit = button(t("advanced.edit"), () => change(current), "ghost small");
    content.replaceChildren(advancedFacts(current), h("div", { class: "row adv-actions" }, edit));
    return edit;
  };
  const change = (current) => {
    message.replaceChildren();
    const fields = advancedFields(current);
    const save = button(t("advanced.save"), async (event) => {
      const bad = fields.invalid();
      if (bad) {
        message.replaceChildren(h("div", { class: "notice error", role: "alert" }, `${t("error.advanced_number")} — ${bad}`));
        return;
      }
      // Leaving the form while the request is on its way would hide what it did.
      cancel.disabled = true;
      try {
        const detail = await busy(event.target, () => api("PUT", `/api/apps/${appId}/advanced`, { advanced: fields.value() }));
        read(detail.app.advanced).focus();
        message.replaceChildren(h("div", { class: "notice ok" }, t("advanced.saved")));
      } catch (error) {
        cancel.disabled = false;
        message.replaceChildren(errorBox(error));
      }
    });
    const cancel = button(t("action.cancel"), () => {
      message.replaceChildren();
      read(current).focus();
    }, "ghost");
    content.replaceChildren(h("div", { class: "adv-edit" }, fields.nodes, h("div", { class: "row end adv-actions" }, h("span", { class: "muted ge-aside" }, t("advanced.save_hint")), cancel, save)));
    content.querySelector("input").focus();
  };
  read(advanced);
  return h("details", { class: "more" }, h("summary", { class: "muted" }, t("advanced.title")), content, message);
}

// ---------------------------------------------------------------- app detail

// A question asked inside the page, in the language of the interface, in place of the
// browser's own dialog (whose buttons follow the browser's language, not ours).
export function confirmInline(host, content, confirmLabel, run) {
  const cancel = button(t("action.cancel"), () => host.replaceChildren(), "ghost");
  const ok = button(confirmLabel, async (event) => {
    host.replaceChildren();
    await run(event.target);
  });
  host.replaceChildren(
    h("div", { class: "notice confirm", role: "alert" }, typeof content === "string" ? h("p", {}, content) : content, h("div", { class: "row end" }, cancel, ok)),
  );
  cancel.focus();
}

// Sends an assignment request to the server, then draws the page again with the result.
async function assignInIntune(appId, path, flashKey, message, control) {
  try {
    const detail = await busy(control, () => api("POST", `/api/apps/${appId}/${path}`));
    showApp(appId, t(flashKey, { count: detail.assignments.length }));
  } catch (error) {
    message.replaceChildren(errorBox(error));
  }
}

async function showApp(appId, flash = null) {
  setRoute(`#/apps/${encodeURIComponent(appId)}`);
  drawNav("apps");
  const mine = screenNumber;
  show(h("p", { class: "muted" }, t("apps.loading")));
  let detail;
  try {
    detail = await api("GET", `/api/apps/${appId}`);
  } catch (error) {
    // Another screen was opened meanwhile (the sign-in screen included): leave it alone.
    if (mine === screenNumber) show(errorBox(error), button(t("action.back"), showApps, "ghost"));
    return;
  }
  if (mine !== screenNumber) return;
  const { app, update_rule: updateRule } = detail;
  // The application of a removal or update rule is assigned and ended by its rule: its
  // page changes nothing (the server refuses it too).
  const ruleApp = !!updateRule || detail.removal_rule;
  const stageClass = { production: "ok", pilot: "pilot", assigned: "info" }[detail.stage] || "idle";
  const message = h("div", {});
  const deleteHost = h("div", {});
  const pilot = stageEditor(t("rollout.pilot"), t("rollout.pilot_short"), detail.rollout.pilot, { ring: "pilot" });
  const prod = stageEditor(t("rollout.prod"), t("rollout.prod_short"), detail.rollout.prod, { ring: "prod" });
  const notifications = notifySelect(detail.rollout.notifications);
  const assignmentText = (item) => {
    const label = { allDevices: t("target.all_devices"), allUsers: t("target.all_users"), exclusion: t("target.exclusion") }[item.type];
    const who = item.id ? `${label ? `${label}: ` : ""}${item.name ? `${item.name} (${item.id})` : item.id}` : label || t("target.other");
    // Said only when it differs from what Intune does by default.
    const quiet = item.notifications in NOTIFY_KEYS && item.notifications !== "showAll" ? ` — ${t(NOTIFY_KEYS[item.notifications])}` : "";
    return `${t(`intent.${item.intent}`)} — ${who}${quiet}`;
  };
  // What Apply to Intune will do, line by line, for the confirmation.
  const syncSummary = () => [
    h("p", {}, t("rollout.confirm_apply", { name: app.name })),
    h(
      "ul",
      {},
      ["added", "changed", "removed"].flatMap((kind) =>
        detail.sync[kind].map((item) => h("li", {}, `${t(`sync.${kind}`)} — ${assignmentText(item)}`)),
      ),
    ),
    // Whose groups these are: another administrator may have saved them.
    savedBy(detail.rollout),
  ];
  show(
    h(
      "div",
      { class: "head" },
      h("span", { class: "head-tile" }, tile(app.name, app.publisher)),
      h("h1", {}, app.name, " ", h("span", { class: `badge ${stageClass}` }, t(`stage.${detail.stage}`))),
      button(t("action.back"), showApps, "ghost"),
      ruleApp ? null : button(t("action.update"), () => showWizard(appId)),
      // The application of a removal rule goes when its rule ends, from Removals.
      detail.removal_rule || updateRule?.id ? null : button(t("app.delete"), (event) => askDeleteApp(detail, appId, deleteHost, event.target), "danger"),
    ),
    flash ? h("div", { class: "notice ok", role: "status" }, flash) : null,
    // An update rule assigns its application and ends it from Updates: nothing to change here.
    updateRule ? h("div", { class: "notice" }, t(updateRule.id ? "app.update_rule" : "app.update_rule_orphan"), " ", button(t("app.update_rule_open"), () => (updateRule.id ? showUpdateRule(updateRule.id) : showUpdates()), "linkish")) : null,
    detail.removal_rule ? h("div", { class: "notice" }, t("app.removal_rule"), " ", button(t("app.removal_rule_open"), () => showRemovals(), "linkish")) : null,
    deleteHost,
    detail.newer.length
      ? h("div", { class: "notice" }, t("app.superseded_by", { name: detail.newer.map((item) => `${item.name} ${item.version}`).join(", ") }))
      : null,
    h(
      "div",
      { class: "panel" },
      h(
        "dl",
        { class: "facts" },
        h("dt", {}, t("apps.version")), h("dd", {}, app.version || "—"),
        h("dt", {}, t("apps.publisher")), h("dd", {}, app.publisher),
        h("dt", {}, t("app.file")), h("dd", { class: "mono" }, app.file),
        h("dt", {}, t("form.install")), h("dd", { class: "mono" }, app.install_command),
        h("dt", {}, t("form.uninstall")), h("dd", { class: "mono" }, app.uninstall_command),
        h("dt", {}, t("form.run_as")), h("dd", {}, t(app.run_as === "user" ? "run_as.user" : "run_as.system")),
        h("dt", {}, t("app.previous")),
        h("dd", {}, detail.older.length ? detail.older.map((item) => `${item.name} ${item.version}`).join(", ") : t("app.none")),
        h("dt", {}, t("app.assignments")),
        h("dd", {}, detail.assignments.length ? h("ul", {}, detail.assignments.map((item) => h("li", {}, assignmentText(item)))) : t("app.none")),
      ),
      ruleApp ? null : advancedSection(appId, app.advanced),
    ),
    ruleApp ? null : h(
      "div",
      { class: "panel" },
      h("h2", {}, t("rollout.title")),
      h("p", { class: "muted" }, t("rollout.intro")),
      howItWorks(
        t("rollout.text"),
        [t("rollout.pilot"), t("rollout.pilot_hint")],
        [t("rollout.prod"), t("rollout.prod_hint")],
        ...targetHelp(true),
        [t("notify.label"), t("notify.hint")],
        t("rollout.save_hint"),
        detail.can_apply ? t("rollout.apply_hint") : null,
        detail.can_promote ? t("rollout.promote_hint") : null,
      ),
      pilot.node,
      prod.node,
      notifyField(notifications, false),
      savedBy(detail.rollout),
      message,
      h(
        "div",
        { class: "row end" },
        h("span", { class: "muted ge-aside" }, t(!detail.can_apply && !detail.can_promote && detail.stage === "production" ? "rollout.up_to_date" : "rollout.save_short")),
        button(t("action.save_groups"), async (event) => {
          try {
            await busy(event.target, () => api("PUT", `/api/apps/${appId}/rollout`, { name: app.name, pilot: pilot.value(), prod: prod.value(), notifications: notifications.value }));
            showApp(appId);
          } catch (error) {
            message.replaceChildren(errorBox(error));
          }
        }, "ghost"),
        detail.can_apply
          ? button(t("action.apply"), () =>
              confirmInline(message, syncSummary(), t("action.apply"), (control) =>
                assignInIntune(appId, "apply", "rollout.applied", message, control)))
          : null,
        detail.can_promote
          ? button(t("action.promote"), () =>
              confirmInline(message, h("div", {}, h("p", {}, t("rollout.confirm_promote", { name: app.name })), savedBy(detail.rollout)), t("action.promote"), (control) =>
                assignInIntune(appId, "promote", "rollout.promoted", message, control)))
          : null,
      ),
    ),
    ruleApp ? null : uninstallPanel(detail, appId),
  );
}

// Deleting the application from Intune, once its exact name is typed (the server checks
// it too). What goes with it is said first: the software itself stays on the devices.
function askDeleteApp(detail, appId, host, trigger) {
  const { app } = detail;
  const versions = (items) => items.map((item) => `${item.name} ${item.version}`.trim()).join(", ");
  const typed = input("", { "aria-label": t("app.delete_type"), autocomplete: "off" });
  const content = h(
    "div",
    {},
    h("p", {}, t("app.delete_confirm", { name: app.name })),
    notes(
      t("app.delete_keeps_software"),
      detail.assignments.length ? t("app.delete_assignments", { count: detail.assignments.length }) : null,
      // Names read from Intune: plain text, never a link (richT).
      detail.newer.length ? richT("app.delete_newer", { names: versions(detail.newer) }) : null,
      detail.older.length ? richT("app.delete_older", { names: versions(detail.older) }) : null,
      detail.depends_on.length ? richT("app.delete_depends", { names: versions(detail.depends_on) }) : null,
    ),
    field(t("app.delete_type"), typed),
  );
  confirmInline(host, content, t("app.delete"), async () => {
    host.replaceChildren(h("p", { class: "muted", role: "status" }, t("app.deleting")));
    try {
      // The button stays off while Intune works: a second click would ask again.
      await busy(trigger, () => api("POST", `/api/apps/${encodeURIComponent(appId)}/delete`, { confirm: typed.value }));
      showApps(t("app.deleted", { name: app.name }));
    } catch (error) {
      host.replaceChildren(errorBox(error));
    }
  });
  typed.focus();
}

// Who last saved the groups from the application page, and when: they may be assigned
// later by another administrator. Nothing for groups never saved there.
function savedBy(rollout) {
  if (!rollout || !rollout.saved_by) return null;
  return h("p", { class: "hint" }, t("rollout.saved_by", { login: rollout.saved_by, date: when(rollout.saved_at) }));
}

// Removing an Intune-managed application from some devices: Intune itself does it,
// through an "uninstall" assignment of the application.
function uninstallPanel(detail, appId) {
  const targets = stageEditor(t("removal.app_targets"), null, { targets: [] }, { noIntent: true });
  const message = h("div", {});
  const active = detail.assignments.some((item) => item.intent === "uninstall");
  const send = async (list, control, confirm = "") => {
    try {
      await busy(control, () => api("POST", `/api/apps/${appId}/uninstall`, { targets: list, confirm }));
      showApp(appId);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  };
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("removal.app_title")),
    h("div", { class: "notice" }, t("removal.warning")),
    howItWorks(t("removal.app_text"), t("removal.app_targets_hint"), ...targetHelp(false), active ? t("removal.app_stop_hint") : null),
    targets.node,
    message,
    h(
      "div",
      { class: "row end" },
      active ? button(t("removal.app_stop"), (event) => send([], event.target), "ghost") : null,
      button(t("removal.app_start"), (event) => {
        const list = targets.value().targets;
        if (!list.length) {
          message.replaceChildren(h("div", { class: "notice error" }, t("error.removal_no_target")));
          return;
        }
        // The exact name typed, as for a deletion: the server checks it too.
        const typed = input("", { "aria-label": t("app.delete_type"), autocomplete: "off" });
        const content = h("div", {}, h("p", {}, t("removal.app_confirm", { name: detail.app.name })), field(t("app.delete_type"), typed));
        const trigger = event.target;
        confirmInline(message, content, t("removal.app_start"), () => send(list, trigger, typed.value));
        typed.focus();
      }, "danger"),
    ),
  );
}

// ---------------------------------------------------------------- wizard

function showWizard(appId) {
  setRoute(WORK);
  // Not the autofocus attribute: the browser keeps such a field in mind and focuses it again later.
  const url = h("input", { type: "url", placeholder: "https://…", "data-autofocus": "" });
  const file = h("input", { type: "file", accept: ".msi,.exe" });
  const message = h("div", {});
  const start = async (event) => {
    message.replaceChildren();
    const mine = screenNumber;
    try {
      const job = await busy(event.target, () => {
        if (file.files.length) {
          const data = new FormData();
          data.append("file", file.files[0]);
          data.append("app_id", appId || "");
          return api("POST", "/api/analyze/upload", data);
        }
        return api("POST", "/api/analyze", { url: url.value, app_id: appId });
      });
      if (mine === screenNumber) followJob(job.id, appId);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  };
  const automated = h("div", {});
  automationNotice(appId, message).then((node) => {
    if (node) automated.replaceChildren(node);
  });
  show(
    h("div", { class: "head" }, h("h1", {}, t(appId ? "wizard.update_title" : "wizard.new_title")), button(t("action.cancel"), appId ? () => showApp(appId) : showApps, "ghost")),
    stepper(1),
    automated,
    h(
      "div",
      { class: "panel" },
      field(t("wizard.link"), url, t("wizard.link_hint")),
      field(t("wizard.file"), file, t("wizard.file_hint", { size: bytes(config.max_download_mb * 1024 * 1024) })),
      message,
      h("div", { class: "row end" }, button(t("action.analyze"), start)),
    ),
  );
}

function progressPanel(job) {
  const ratio = job.total_bytes ? job.done_bytes / job.total_bytes : null;
  return h(
    "div",
    { class: "panel", "aria-live": "polite" },
    h("ol", { class: "steps" }, job.steps.map((step, index) => h("li", { class: index === job.steps.length - 1 ? "current" : "" }, t(step)))),
    ratio == null ? h("progress", {}) : h("progress", { value: ratio, max: 1 }),
    h("p", { class: "muted" }, job.total_bytes ? `${bytes(job.done_bytes)} / ${bytes(job.total_bytes)}` : job.done_bytes ? bytes(job.done_bytes) : t("wizard.working")),
  );
}

export async function followJob(jobId, appId, step = 1) {
  const title = h("div", { class: "head" }, h("h1", {}, t("wizard.progress_title")));
  const mine = screenNumber;
  for (;;) {
    let job;
    try {
      job = await api("GET", `/api/jobs/${jobId}`);
    } catch (error) {
      if (mine === screenNumber && error.code !== "error.sign_in_required") show(errorBox(error), button(t("action.back"), showApps, "ghost"));
      return;
    }
    // The person went to another screen: stop here instead of pulling them back.
    if (mine !== screenNumber) return;
    if (job.state === "ready") return showReview(job, appId);
    if (job.state === "done") return showDone(job);
    if (job.state === "error") {
      show(title, errorBox(job.error), button(t("action.back"), () => showWizard(appId), "ghost"));
      return;
    }
    show(title, stepper(step), progressPanel(job));
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

function detectionEditor(detection, analysis, isUpdate) {
  const state = { ...detection };
  const body = h("div", {});
  const types = [];
  if (analysis.kind === "msi") types.push(["msi", t("detection.msi")]);
  types.push(["file", t("detection.file")], ["registry", t("detection.registry")]);
  if (isUpdate) types.push(["keep", t("detection.keep")]);
  const controls = {};
  const draw = () => {
    const text = (key, label, attrs = {}) => {
      controls[key] = input(state[key], { class: "mono", ...attrs, oninput: (event) => { state[key] = event.target.value; } });
      return field(label, controls[key]);
    };
    const operator = (choices) =>
      field(
        t("detection.operator"),
        select(choices.map((key) => [key, t(`detection.${key}`)]), choices.includes(state.operator) ? state.operator : choices[0], {
          onchange: (event) => { state.operator = event.target.value; draw(); },
        }),
      );
    const check32 = h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!state.check32, onchange: (event) => { state.check32 = event.target.checked; } }), t("detection.check32"));
    let nodes = [];
    if (state.type === "msi") {
      state.product_code ??= analysis.msi?.product_code || "";
      nodes = [text("product_code", t("detection.product_code"))];
    } else if (state.type === "file") {
      if (!["exists", "version_ge"].includes(state.operator)) state.operator = "version_ge";
      nodes = [
        h("div", { class: "two" }, h("div", {}, text("path", t("detection.path"), { placeholder: "C:\\Program Files\\App" })), h("div", {}, text("name", t("detection.file_name"), { placeholder: "app.exe" }))),
        h("div", { class: "two" }, h("div", {}, operator(["version_ge", "exists"])), h("div", {}, state.operator === "exists" ? null : text("value", t("detection.value")))),
        check32,
      ];
    } else if (state.type === "registry") {
      if (!["exists", "version_ge", "string_eq"].includes(state.operator)) state.operator = "version_ge";
      nodes = [
        text("key", t("detection.key"), { placeholder: "HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\…" }),
        h("div", { class: "two" }, h("div", {}, text("value_name", t("detection.value_name"), { placeholder: "DisplayVersion" })), h("div", {}, operator(["version_ge", "string_eq", "exists"]))),
        state.operator === "exists" ? null : text("value", t("detection.value")),
        check32,
      ];
    } else {
      nodes = [h("p", { class: "hint" }, t("detection.keep_hint"))];
    }
    body.replaceChildren(...nodes.flat().filter(Boolean));
  };
  const type = select(types, state.type, {
    onchange: (event) => {
      state.type = event.target.value;
      if (state.value == null) state.value = analysis.version;
      draw();
    },
  });
  draw();
  return { node: h("div", {}, field(t("detection.type"), type), body), value: () => ({ ...state }) };
}

// Set by "Replace with a newer version" in the inventory, read once by the review screen.
let pendingReplace = null;

// Optional block of the review screen: only install where an older version is found,
// and if needed remove that older version first.
function replaceEditor(seed, version) {
  const state = { names: [...(seed?.names || [])] };
  const enabled = h("input", { type: "checkbox", checked: !!seed });
  const chips = h("div", { class: "chips" });
  const found = h("div", { class: "results" });
  const search = h("input", { type: "search", placeholder: t("removal.add_name"), "aria-label": t("removal.add_name") });
  const below = input(seed?.below || version || "", { placeholder: "24.0" });
  const mode = select([["upgrade", t("replace.upgrade")], ["reinstall", t("replace.reinstall")]], seed?.mode || "upgrade");
  const modeHint = h("p", { class: "hint" });
  const command = input(seed?.command || "", { class: "mono", placeholder: "{UninstallString} /S" });
  const commandBlock = h("div", {}, field(t("removal.command"), command, t("replace.command_hint")));
  const body = h("div", {});
  const drawNames = () => {
    chips.replaceChildren(
      ...(state.names.length
        ? state.names.map((name, index) => h("span", { class: "chip" }, name, h("button", { type: "button", "aria-label": t("action.remove"), onclick: () => { state.names.splice(index, 1); drawNames(); } }, "×")))
        : [h("span", { class: "muted" }, t("replace.no_name"))]),
    );
  };
  const draw = () => {
    body.hidden = !enabled.checked;
    modeHint.textContent = t(`replace.${mode.value}_hint`);
    commandBlock.hidden = mode.value !== "reinstall";
  };
  let timer;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (!search.value.trim()) {
        found.replaceChildren();
        return;
      }
      try {
        const result = await api("GET", `/api/inventory/apps?q=${encodeURIComponent(search.value)}`);
        const items = result.items.filter((item) => !state.names.some((name) => name.toLowerCase() === item.name.toLowerCase())).slice(0, 8);
        const add = (item) => {
          state.names.push(item.name);
          search.value = "";
          found.replaceChildren();
          drawNames();
        };
        found.replaceChildren(...(items.length ? items.map((item) => button(item.name, () => add(item), "linkish")) : [h("span", { class: "muted" }, t("apps.no_match"))]));
      } catch (error) {
        found.replaceChildren(errorBox(error));
      }
    }, 300);
  });
  enabled.addEventListener("change", draw);
  mode.addEventListener("change", draw);
  body.append(h("p", { class: "muted" }, t("replace.hint")), chips, search, found, ...field(t("replace.below"), below).filter(Boolean), ...field(t("replace.mode"), mode).filter(Boolean), modeHint, commandBlock);
  drawNames();
  draw();
  return {
    node: h("div", { class: "panel" }, h("h2", {}, t("replace.title")), h("label", { class: "check" }, enabled, h("span", {}, t("replace.enable"))), body),
    value: () => ({ enabled: enabled.checked, names: state.names, below: below.value.trim(), mode: mode.value, command: command.value }),
  };
}

// Banner of the review screen: the app of the same software this version supersedes, and the way to change it.
function matchNotice(job, onChange) {
  const match = job.result.match;
  if (!match || (!match.chosen && !match.candidates?.length && !match.already?.length)) return null;
  const message = h("div", {});
  const change = (control, appIdToUse) => async () => {
    try {
      const mine = screenNumber;
      const updated = await busy(control, () => api("POST", `/api/jobs/${job.id}/existing`, { app_id: appIdToUse() }));
      if (mine === screenNumber) onChange(updated);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  };
  const { existing } = job.result;
  let choice = null;
  if (match.chosen && existing) {
    const separate = button(t("match.separate"), () => change(separate, () => null)(), "ghost");
    choice = h("div", { class: "row" }, h("span", {}, t("match.found", { name: existing.name, version: existing.version || "?" })), separate);
  } else if (match.candidates?.length === 1) {
    const [only] = match.candidates;
    const use = button(t("match.use"), () => change(use, () => only.id)());
    choice = h("div", { class: "row" }, h("span", {}, t("match.one", { name: only.name, version: only.version || "?" })), use);
  } else if (match.candidates?.length) {
    const pick = select([["", t("match.none")], ...match.candidates.map((item) => [item.id, `${item.name} ${item.version || "?"}`])], "", { "aria-label": t("match.several") });
    const use = button(t("match.use"), () => change(use, () => pick.value || null)());
    choice = h("div", {}, h("p", {}, t("match.several")), h("div", { class: "row" }, pick, use));
  }
  const already = match.already?.length ? h("p", {}, t("match.already", { names: match.already.map((item) => `${item.name} ${item.version || "?"}`).join(", ") })) : null;
  return h("div", { class: "notice", role: "status" }, choice, already, message);
}

function showReview(job, appId) {
  const { analysis, form, existing, older, rollout } = job.result;
  const isUpdate = !!existing;
  const replace = config.device_inventory ? replaceEditor(pendingReplace, form.version) : null;
  pendingReplace = null;
  const controls = {
    display_name: input(form.display_name),
    version: input(form.version),
    publisher: input(form.publisher),
    description: h("textarea", { value: form.description || "" }),
    install_command: input(form.install_command, { class: "mono" }),
    uninstall_command: input(form.uninstall_command, { class: "mono" }),
  };
  const detection = detectionEditor(form.detection, analysis, isUpdate);
  const advanced = advancedEditor(form.advanced, isUpdate);
  const message = h("div", {});
  const automation = job.result.automation || null;
  const automate = h("input", { type: "checkbox", checked: true });
  const hasPilot = rollout.pilot.targets.length > 0;
  // The tool switched to this update screen by itself: start on the safe side.
  const bySearch = !appId && !!existing;
  let extra = {};
  let options;

  if (isUpdate) {
    const mode = select([["supersede", t("mode.supersede")], ["inplace", t("mode.inplace")]], "supersede");
    const supersedence = select([["update", t("mode.type_update")], ["replace", t("mode.type_replace")]], "update");
    const target = select(
      [["pilot", t("rollout.to_pilot")], ["prod", t("rollout.to_prod")], ["none", t("rollout.to_none")]],
      hasPilot ? "pilot" : bySearch ? "none" : "prod",
    );
    if (!hasPilot) target.querySelector('option[value="pilot"]').disabled = true;
    const cleanup = h("input", { type: "checkbox", checked: !bySearch });
    const notifications = notifySelect(rollout.notifications);
    const runAs = select([["system", t("run_as.system")], ["user", t("run_as.user")]], form.run_as);
    const superseding = h(
      "div",
      {},
      field(t("mode.type"), supersedence, t("mode.type_hint")),
      whereField(target, true, hasPilot),
      savedBy(rollout),
      notifyField(notifications),
      older.length
        ? h("label", { class: "check" }, cleanup, h("span", {}, t("mode.cleanup", { names: older.map((item) => `${item.name} ${item.version}`).join(", ") })))
        : null,
    );
    const inplace = h("p", { class: "hint", hidden: true }, t("mode.inplace_hint"));
    mode.addEventListener("change", () => {
      superseding.hidden = mode.value !== "supersede";
      inplace.hidden = mode.value !== "inplace";
    });
    options = h("div", { class: "panel" }, h("h2", {}, t("mode.title")), field(t("mode.label"), mode), superseding, inplace, field(t("form.run_as"), runAs, t("form.run_as_update_hint")));
    extra = () => ({ mode: mode.value, supersedence_type: supersedence.value, rollout: target.value, cleanup_old: cleanup.checked, run_as: runAs.value, notifications: notifications.value });
  } else {
    const architecture = select([["any", t("arch.any")], ["x64", "x64"], ["x86", "x86"], ["arm64", "ARM64"]], form.architecture);
    const runAs = select([["system", t("run_as.system")], ["user", t("run_as.user")]], form.run_as);
    const pilot = stageEditor(t("rollout.pilot"), t("rollout.pilot_short"), rollout.pilot, { ring: "pilot" });
    const prod = stageEditor(t("rollout.prod"), t("rollout.prod_short"), rollout.prod, { ring: "prod" });
    const target = select([["none", t("rollout.to_none")], ["pilot", t("rollout.to_pilot")], ["prod", t("rollout.to_prod")]], "none");
    const notifications = notifySelect(rollout.notifications);
    options = h(
      "div",
      { class: "panel" },
      h("h2", {}, t("rollout.title")),
      h("p", { class: "muted" }, t("rollout.intro")),
      howItWorks(t("rollout.text_new"), [t("rollout.pilot"), t("rollout.pilot_hint")], [t("rollout.prod"), t("rollout.prod_hint_new")], ...targetHelp(true)),
      h("div", { class: "two" }, h("div", {}, field(t("form.architecture"), architecture)), h("div", {}, field(t("form.run_as"), runAs))),
      pilot.node,
      prod.node,
      notifyField(notifications),
      whereField(target, false, true),
    );
    extra = () => ({ mode: "new", architecture: architecture.value, run_as: runAs.value, pilot: pilot.value(), prod: prod.value(), rollout: target.value, notifications: notifications.value });
  }

  const publish = async (event) => {
    message.replaceChildren();
    const body = { ...extra(), detection: detection.value(), advanced: advanced.value() };
    if (automation) body.automate = automate.checked;
    for (const [key, control] of Object.entries(controls)) body[key] = control.value;
    if (replace) body.replace = replace.value();
    const badNumber = advanced.invalid();
    if (badNumber) {
      message.replaceChildren(h("div", { class: "notice error", role: "alert" }, `${t("error.advanced_number")} — ${badNumber}`));
      return;
    }
    if (body.rollout === "pilot" && !isUpdate && !body.pilot.targets.length) {
      message.replaceChildren(h("div", { class: "notice error" }, t("error.no_pilot_groups")));
      return;
    }
    const mine = screenNumber;
    try {
      await busy(event.target, () => api("POST", `/api/jobs/${job.id}/publish`, body));
      if (mine === screenNumber) followJob(job.id, appId, 3);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  };
  const cancel = async () => {
    try {
      await api("DELETE", `/api/jobs/${job.id}`);
    } catch {
      /* already gone */
    }
    if (appId) showApp(appId);
    else showApps();
  };

  show(
    h("div", { class: "head" }, h("h1", {}, t("review.title")), button(t("action.cancel"), cancel, "ghost")),
    stepper(2),
    job.error ? errorBox(job.error) : null,
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("review.detected")),
      h(
        "dl",
        { class: "facts" },
        h("dt", {}, t("app.file")), h("dd", { class: "mono" }, `${analysis.file_name} (${bytes(analysis.size)})`),
        h("dt", {}, t("review.type")), h("dd", {}, analysis.installer_label || t("review.unknown_type")),
        h("dt", {}, "SHA-256"), h("dd", { class: "mono" }, analysis.sha256),
        isUpdate ? [h("dt", {}, t("review.current")), h("dd", {}, `${existing.name} — ${existing.version || "?"}`)] : null,
      ),
    ),
    matchNotice(job, (updated) => {
      const current = replace?.value();
      if (current?.enabled) pendingReplace = current;
      showReview(updated, appId);
    }),
    form.warnings.length
      ? h("div", { class: "notice" }, t("review.check"), h("ul", {}, form.warnings.map((key) => h("li", {}, t(key)))))
      : null,
    automation
      ? h(
          "div",
          { class: "panel" },
          h("h2", {}, t("auto.review_title")),
          h(
            "dl",
            { class: "facts" },
            h("dt", {}, t("auto.source")), h("dd", { class: "mono" }, sourceText(automation.source)),
            h("dt", {}, t("auto.version")), h("dd", {}, automation.version || "?"),
            h("dt", {}, t("auto.pinned_host")), h("dd", { class: "mono" }, automation.host),
            h("dt", {}, t("auto.pinned_signer")), h("dd", {}, automation.signer || t("auto.unsigned")),
          ),
          automation.hash_known ? null : h("p", { class: "notice" }, t("auto.hash_unknown_note")),
          automation.missing.length ? h("p", { class: "notice" }, t("auto.missing", { fields: fieldNames(automation.missing) })) : null,
          h("label", { class: "check" }, automate, h("span", {}, t(automation.id ? "auto.keep_following" : "auto.follow"))),
          h("p", { class: "hint" }, t("auto.follow_hint")),
        )
      : null,
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("review.settings")),
      h("div", { class: "two" }, h("div", {}, field(t("apps.name"), controls.display_name)), h("div", {}, field(t("apps.version"), controls.version))),
      field(t("apps.publisher"), controls.publisher),
      field(t("form.description"), controls.description),
      field(t("form.install"), controls.install_command, analysis.kind === "exe" && !analysis.installer_type ? t("form.install_unknown") : null),
      field(t("form.uninstall"), controls.uninstall_command, analysis.uninstall_hint ? t("form.uninstall_hint", { example: analysis.uninstall_hint }) : null),
    ),
    h("div", { class: "panel" }, h("h2", {}, t("detection.title")), h("p", { class: "muted" }, t("detection.text")), detection.node),
    options,
    replace ? replace.node : null,
    advanced.node,
    // Stays at the bottom of the window: the form is long, and an error shows next to the button.
    h(
      "div",
      { class: "actions-bar" },
      message,
      h(
        "div",
        { class: "row end" },
        h("a", { class: "btn ghost", href: `/api/jobs/${job.id}/intunewin`, download: "" }, t("action.download_package")),
        button(t("action.publish"), publish),
      ),
    ),
  );
}

function showDone(job) {
  const { outcome } = job.result;
  // A translation key from the server, or a message from Graph as it came.
  const reason = (value) => (String(value || "").startsWith("error.") ? t(value) : value);
  // What the reason is about (the applications that need an old version, Graph's message).
  const detailOf = (item) => (item && item.detail ? h("span", { class: "muted" }, ` (${item.detail})`) : null);
  show(
    h("div", { class: "head" }, h("h1", {}, t("done.title"))),
    stepper(4),
    h("div", { class: "notice ok", role: "status" }, t(`done.${outcome.mode}`, { name: outcome.name })),
    // The application is in Intune but a step after it failed: said, not sent again.
    outcome.unfinished
      ? h("div", { class: "notice error", role: "alert" }, t("done.unfinished", { name: outcome.name, step: t(outcome.unfinished.step) }), " ", reason(outcome.unfinished.code), detailOf(outcome.unfinished))
      : null,
    outcome.removed?.length ? h("div", { class: "notice" }, t("done.removed", { names: outcome.removed.map((item) => `${item.name} ${item.version}`).join(", ") })) : null,
    outcome.cleanup_failed?.length
      ? h("div", { class: "notice error" }, t("done.cleanup_failed", { names: outcome.cleanup_failed.map((item) => `${item.name} ${item.version}`).join(", ") }), " ", reason(outcome.cleanup_failed[0].error), detailOf(outcome.cleanup_failed[0]))
      : null,
    job.result.automation_id
      ? h("div", { class: "notice ok" }, t("auto.done_following"), " ", h("a", { href: `#/automations/${encodeURIComponent(job.result.automation_id)}` }, t("auto.open")))
      : null,
    job.result.automation_lost ? h("div", { class: "notice error", role: "alert" }, t("auto.done_lost")) : null,
    h("p", { class: "muted" }, t("done.delay")),
    h("div", { class: "row" }, button(t("done.open"), () => showApp(outcome.app_id)), button(t("action.back_to_list"), showApps, "ghost")),
  );
}

// ---------------------------------------------------------------- device inventory

export function when(value) {
  if (!value) return "—";
  const date = typeof value === "number" ? new Date(value * 1000) : new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString(document.documentElement.lang, { dateStyle: "short", timeStyle: "short" });
}

export function table(headers, rows) {
  // On a narrow screen each row is shown as a card: every cell then carries the name of its column.
  // The roles are spelled out because that layout removes what a screen reader knows of a table.
  for (const row of rows) {
    row.setAttribute("role", "row");
    [...row.children].forEach((cell, index) => {
      cell.setAttribute("role", "cell");
      if (headers[index]) cell.dataset.label = headers[index];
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

export function pager(result, go) {
  if (result.pages <= 1) return null;
  return h(
    "div",
    { class: "row end pager" },
    button(t("inventory.previous"), () => go(result.page - 1), "ghost small"),
    h("span", { class: "muted" }, t("inventory.page", { page: result.page, pages: result.pages })),
    button(t("inventory.next"), () => go(result.page + 1), "ghost small"),
  );
}

function deviceRows(devices) {
  return devices.map((device) =>
    h(
      "tr",
      {},
      h("td", {}, button(device.name || device.id, () => showDevice(device.id), "linkish")),
      h("td", {}, device.user || "—"),
      h("td", {}, device.model || "—"),
      h("td", {}, device.os_version || "—"),
      h("td", {}, when(device.last_sync)),
    ),
  );
}

function deviceHeaders() {
  return [t("inventory.device"), t("inventory.user"), t("inventory.model"), t("inventory.os"), t("inventory.last_sync")];
}

// Software found on the devices (tab "software") or the devices themselves (tab "devices").
function showInventory(tab = "software", query = "") {
  if (!config.device_inventory) return showLocked("device_inventory", "inventory");
  setRoute(`#/inventory/${tab === "devices" ? "devices" : "software"}`);
  drawNav("inventory");
  const bySoftware = tab === "software";
  const searchLabel = t(bySoftware ? "inventory.search_software" : "inventory.search_device");
  const search = h("input", { type: "search", class: "grow", value: query, placeholder: searchLabel, "aria-label": searchLabel });
  const body = h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading")));
  const note = h("p", { class: "hint" });
  const switcher = (key, label) =>
    h("button", { type: "button", class: `tab ${tab === key ? "current" : ""}`, "aria-current": tab === key ? "page" : null, onclick: () => showInventory(key) }, label);
  let request = 0;

  const load = async (page = 1, refresh = false) => {
    const mine = ++request;
    const params = new URLSearchParams({ q: search.value, page });
    if (refresh) params.set("refresh", "true");
    let result;
    try {
      result = await api("GET", `/api/inventory/${bySoftware ? "apps" : "devices"}?${params}`);
    } catch (error) {
      if (mine === request) body.replaceChildren(errorBox(error));
      return;
    }
    if (mine !== request) return; // a newer search answered first
    note.textContent = t("inventory.note", { time: when(result.fetched_at) });
    if (bySoftware && result.source === "devices") note.textContent += ` ${t("inventory.from_devices")}`;
    if (!result.total) {
      body.replaceChildren(h("p", { class: "empty muted" }, t(search.value ? "apps.no_match" : bySoftware ? "inventory.no_software" : "inventory.no_device")));
      return;
    }
    const rows = bySoftware
      ? result.items.map((item) =>
          h(
            "tr",
            {},
            h(
              "td",
              {},
              h("span", { class: "named" }, tile(item.name, item.publisher), button(item.name, () => showSoftware(item, search.value), "linkish")),
              // Matched by name only: Intune does not say how software was installed.
              item.winget
                ? (() => {
                    const badge = button(t("wapps.badge"), () => showWingetCatalog(item.winget.id), "badge-button");
                    badge.setAttribute("aria-label", t("wapps.badge_label", { id: item.winget.id }));
                    badge.title = t("wapps.badge_label", { id: item.winget.id });
                    return badge;
                  })()
                : null,
            ),
            h("td", {}, item.publisher || "—"),
            h("td", {}, item.versions.length === 1 ? item.versions[0].version || "—" : t("inventory.several", { count: item.versions.length })),
            h("td", {}, String(item.installs)),
          ),
        )
      : deviceRows(result.items);
    const headers = bySoftware ? [t("apps.name"), t("apps.publisher"), t("apps.version"), t("inventory.installs")] : deviceHeaders();
    body.replaceChildren(table(headers, rows), pager(result, (next) => load(next)) || "");
  };

  let timer;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => load(1), 250);
  });
  show(
    h("div", { class: "head" }, h("h1", {}, t("inventory.title")), h("div", { class: "tabs" }, switcher("software", t("inventory.by_software")), switcher("devices", t("inventory.by_device")))),
    h("div", { class: "row" }, search, button(t("inventory.refresh"), (event) => busy(event.target, () => load(1, true)), "ghost")),
    note,
    body,
  );
  return load(1);
}

// One piece of software: its versions, and on request the devices that have each version.
function showSoftware(item, query) {
  setRoute(WORK);
  drawNav("inventory");
  const devices = h("div", {});
  const open = async (entry, control) => {
    devices.replaceChildren(h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading"))));
    try {
      const result = await busy(control, () => api("GET", `/api/inventory/apps/${encodeURIComponent(entry.id)}/devices`));
      devices.replaceChildren(
        h(
          "div",
          { class: "panel" },
          h("h2", {}, t("inventory.devices_with", { version: entry.version || "—" })),
          result.devices.length ? table(deviceHeaders(), deviceRows(result.devices)) : h("p", { class: "muted" }, t("inventory.no_device")),
        ),
      );
    } catch (error) {
      devices.replaceChildren(errorBox(error));
    }
  };
  show(
    h(
      "div",
      { class: "head" },
      h("h1", {}, item.name),
      button(t("action.back"), () => showInventory("software", query), "ghost"),
      button(t("replace.start"), () => {
        pendingReplace = { names: [item.name] };
        showWizard(null);
      }, "ghost"),
      item.protected ? null : button(t("removal.start"), () => showRemovalForm({ names: [item.name], known: item.versions.map((entry) => entry.version) }), "danger"),
    ),
    item.protected ? h("div", { class: "notice" }, t("removal.protected_notice")) : null,
    h(
      "div",
      { class: "panel" },
      h("dl", { class: "facts" }, h("dt", {}, t("apps.publisher")), h("dd", {}, item.publisher || "—"), h("dt", {}, t("inventory.installs")), h("dd", {}, String(item.installs))),
    ),
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("inventory.versions")),
      table(
        [t("apps.version"), t("inventory.devices"), ""],
        item.versions.map((entry) =>
          h("tr", {}, h("td", {}, entry.version || "—"), h("td", {}, String(entry.devices)), h("td", { class: "actions" }, button(t("inventory.show_devices"), (event) => open(entry, event.target), "small"))),
        ),
      ),
    ),
    devices,
  );
  if (item.versions.length === 1) open(item.versions[0], null);
}

// One device and everything Intune found on it.
async function showDevice(deviceId) {
  if (!config.device_inventory) return showLocked("device_inventory", "inventory");
  setRoute(`#/inventory/devices/${encodeURIComponent(deviceId)}`);
  drawNav("inventory");
  const mine = screenNumber;
  show(h("p", { class: "muted" }, t("apps.loading")));
  let detail;
  try {
    detail = await api("GET", `/api/inventory/devices/${encodeURIComponent(deviceId)}`);
  } catch (error) {
    if (mine === screenNumber) show(errorBox(error), button(t("action.back"), () => showInventory("devices"), "ghost"));
    return;
  }
  if (mine !== screenNumber) return;
  const { device, apps } = detail;
  show(
    h("div", { class: "head" }, h("h1", {}, device.name), button(t("action.back"), () => showInventory("devices"), "ghost")),
    h(
      "div",
      { class: "panel" },
      h(
        "dl",
        { class: "facts" },
        h("dt", {}, t("inventory.user")), h("dd", {}, device.user || "—"),
        h("dt", {}, t("inventory.model")), h("dd", {}, device.model || "—"),
        h("dt", {}, t("inventory.os")), h("dd", {}, device.os_version || "—"),
        h("dt", {}, t("inventory.last_sync")), h("dd", {}, when(device.last_sync)),
      ),
    ),
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("inventory.software_on", { count: apps.length })),
      apps.length
        ? table(
            [t("apps.name"), t("apps.version"), t("apps.publisher")],
            apps.map((app) =>
              h(
                "tr",
                {},
                h("td", {}, button(app.name, () => showInventory("software", app.name), "linkish")),
                h("td", {}, app.version || "—"),
                h("td", {}, app.publisher || "—"),
              ),
            ),
          )
        : h("p", { class: "muted" }, t("inventory.no_software")),
    ),
  );
}

// ---------------------------------------------------------------- removals

const COMMAND_PRESETS = [
  ["", ""],
  ["{UninstallString} /S", "NSIS"],
  ["{UninstallString} /VERYSILENT /SUPPRESSMSGBOXES /NORESTART", "Inno Setup"],
  ["{UninstallString} /quiet /norestart", "/quiet"],
];

// Runs a background task to its end, showing its steps.
async function followTask(jobId, title, onDone, onBack) {
  const head = h("div", { class: "head" }, h("h1", {}, title));
  const mine = screenNumber;
  for (;;) {
    let job;
    try {
      job = await api("GET", `/api/jobs/${jobId}`);
    } catch (error) {
      if (mine === screenNumber && error.code !== "error.sign_in_required") show(errorBox(error), button(t("action.back"), onBack, "ghost"));
      return;
    }
    // The person went to another screen: stop here instead of pulling them back.
    if (mine !== screenNumber) return;
    if (job.state === "done") return onDone(job);
    if (job.state === "error") {
      show(head, errorBox(job.error), button(t("action.back"), onBack, "ghost"));
      return;
    }
    show(head, progressPanel(job));
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

// How long a rule lasts. Unknown: read back from Intune, published before the tool wrote it there.
function durationLabel(rule, long) {
  const key = rule.permanent === true ? "permanent" : rule.permanent === false ? "once" : "unknown";
  return t(`removal.${key}${long ? "_long" : ""}`);
}

// When and by whom; a rule read back from Intune only knows when its application was created.
function createdLabel(rule) {
  const by = rule.created_by || (rule.recovered_at ? t("removal.recovered", { date: when(rule.recovered_at) }) : "");
  return by ? `${when(rule.created_at)} — ${by}` : when(rule.created_at);
}

function describeVersions(rule) {
  if (rule.mode === "list") return t("removal.versions_list_value", { versions: rule.values.join(", ") });
  if (rule.mode === "below") return t("removal.versions_below_value", { version: rule.value });
  return t("removal.versions_any");
}

// The history of the rules that ended, or null when there is none.
function endedPanel(ended) {
  if (!ended.length) return null;
  const how = (entry) => {
    const parts = [t(entry.automatic ? "removal.ended_auto" : "removal.ended_manual", { account: entry.ended_by })];
    if (entry.app_already_gone) parts.push(t("removal.ended_app_gone"));
    if (entry.group_left) parts.push(t("removal.ended_group_left", { name: entry.group_left }));
    return parts.join(" · ");
  };
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("removal.ended_title")),
    table(
      [t("removal.software"), t("removal.ended_on"), t("removal.ended_how")],
      ended.map((entry) => h("tr", {}, h("td", {}, entry.names.join(", ")), h("td", {}, when(entry.ended_at)), h("td", {}, how(entry)))),
    ),
  );
}

async function showRemovals() {
  if (!config.device_inventory) return showLocked("device_inventory", "removals");
  setRoute("#/removals");
  drawNav("removals");
  const body = h("div", { class: "panel" }, h("p", { class: "muted" }, t("apps.loading")));
  show(h("div", { class: "head" }, h("h1", {}, t("removal.title"))), h("p", { class: "muted" }, t("removal.intro")), body);
  let listed;
  try {
    // A POST: it may store rules another instance made, read back from Intune.
    listed = await api("POST", "/api/removals/recover");
  } catch (error) {
    body.replaceChildren(errorBox(error));
    return;
  }
  const { rules, ended, unreadable, recovery_error: recoveryError } = listed;
  // What Intune holds but this instance could not read back.
  if (recoveryError) body.before(h("div", { class: "notice error" }, t("removal.recovery_error")));
  if (unreadable && unreadable.length) body.before(h("div", { class: "notice" }, t("removal.unreadable"), " ", unreadable.join(", ")));
  const history = endedPanel(ended || []);
  if (!rules.length) {
    body.replaceChildren(h("p", { class: "empty muted" }, t("removal.none")), h("div", { class: "row end" }, button(t("removal.open_inventory"), () => showInventory("software"))));
    if (history) body.after(history);
    return;
  }
  if (history) body.after(history);
  body.replaceChildren(
    table(
      [t("removal.software"), t("removal.kind"), t("removal.duration"), t("removal.targets"), t("removal.created")],
      rules.map((rule) =>
        h(
          "tr",
          {},
          h("td", {}, button(rule.config.names.join(", "), () => showRemoval(rule.id), "linkish")),
          h("td", {}, t(`removal.kind_${rule.config.kind}`)),
          h("td", {}, durationLabel(rule, false)),
          h("td", {}, rule.targets.length ? rule.targets.map(targetLabel).join(", ") : t("removal.no_target")),
          h("td", {}, when(rule.created_at)),
        ),
      ),
    ),
  );
}

// The form used to create a removal rule, or to change what an existing one removes.
function showRemovalForm(seed, rule = null) {
  setRoute(WORK);
  drawNav("removals");
  const editing = !!rule;
  const initial = rule ? rule.config : { names: seed.names, kind: "auto", versions: { mode: "any" }, command: "" };
  const state = { names: [...initial.names], known: [...(seed.known || [])], versions: JSON.parse(JSON.stringify(initial.versions)) };
  const back = () => (editing ? showRemoval(rule.id) : showInventory("software", state.names[0]));

  const chips = h("div", { class: "chips" });
  const found = h("div", { class: "results" });
  const search = h("input", { type: "search", placeholder: t("removal.add_name"), "aria-label": t("removal.add_name") });
  const kind = select([["auto", t("removal.kind_auto")], ["machine", t("removal.kind_machine")], ["user", t("removal.kind_user")], ["store", t("removal.kind_store")]], initial.kind);
  const kindHint = h("p", { class: "hint" });
  const versionMode = select([["any", t("removal.versions_any")], ["list", t("removal.versions_list")], ["below", t("removal.versions_below")]], state.versions.mode);
  const versionBody = h("div", {});
  const command = input(initial.command || "", { class: "mono", placeholder: "{UninstallString} /S" });
  const preset = select(COMMAND_PRESETS.map(([value, label]) => [value, label ? `${label} — ${value}` : t("removal.preset")]), "");
  const commandBlock = h("div", {}, field(t("removal.command"), command, t("removal.command_hint")), field(t("removal.preset_label"), preset));
  const targets = stageEditor(t("removal.targets"), t("removal.targets_hint"), { targets: [] }, { noIntent: true });
  const picked = new Set();
  const pickBody = h("div", {});
  const loadDevices = async (event) => {
    try {
      const result = await busy(event.target, () => api("POST", "/api/removals/devices", { config: config() }));
      pickBody.replaceChildren(
        ...(result.devices.length
          ? result.devices.map((device) =>
              h(
                "label",
                { class: "check" },
                h("input", {
                  type: "checkbox",
                  checked: picked.has(device.id),
                  onchange: (change) => (change.target.checked ? picked.add(device.id) : picked.delete(device.id)),
                }),
                `${device.name} — ${device.user || "—"} — ${device.version || "—"}`,
              ),
            )
          : [h("p", { class: "muted" }, t("removal.pick_none"))]),
      );
    } catch (error) {
      pickBody.replaceChildren(errorBox(error));
    }
  };
  // Without the group permissions, existing groups (above) remain the way to aim a removal.
  const pickBlock = hasFeature("device_groups")
    ? h(
        "div",
        { class: "stage ge" },
        h("div", { class: "ge-top" }, h("h3", {}, t("removal.pick_title")), h("p", { class: "hint" }, t("removal.pick_hint"))),
        button(t("removal.pick_load"), loadDevices, "ghost small"),
        pickBody,
      )
    : lockedNote("device_groups");
  const duration = select([["once", t("removal.once_long")], ["permanent", t("removal.permanent_long")]], "once");
  const summary = h("div", {});
  const confirm = input("", { autocomplete: "off" });
  const message = h("div", {});
  const publish = button(t(editing ? "removal.save" : "removal.publish"), null, "danger");

  const config = () => {
    const versions = { mode: versionMode.value };
    if (versions.mode === "list") versions.values = state.versions.values || [];
    if (versions.mode === "below") versions.value = state.versions.value || "";
    return { names: state.names, kind: kind.value, versions, command: command.value };
  };

  let request = 0;
  const preview = async () => {
    const mine = ++request;
    let result;
    try {
      result = await api("POST", "/api/removals/preview", { config: config() });
    } catch (error) {
      if (mine === request) summary.replaceChildren(errorBox(error));
      return;
    }
    if (mine !== request) return;
    confirm.placeholder = result.confirm;
    publish.disabled = result.protected.length > 0;
    summary.replaceChildren(
      ...[
        result.protected.length ? h("div", { class: "notice error" }, t("error.removal_protected"), " ", result.protected.join(", ")) : null,
        h("div", { class: "notice" }, t("removal.preview", { count: result.installs })),
        result.matches.length
          ? table([t("removal.software"), t("apps.version"), t("inventory.devices")], result.matches.map((row) => h("tr", {}, h("td", {}, row.name), h("td", {}, row.version || "—"), h("td", {}, String(row.devices)))))
          : null,
      ].filter(Boolean),
    );
  };
  let timer;
  const changed = () => {
    clearTimeout(timer);
    timer = setTimeout(preview, 300);
  };

  const drawNames = () => {
    chips.replaceChildren(
      ...state.names.map((name, index) =>
        h(
          "span",
          { class: "chip" },
          name,
          state.names.length > 1
            ? h("button", { type: "button", "aria-label": t("action.remove"), onclick: () => { state.names.splice(index, 1); drawNames(); changed(); } }, "×")
            : null,
        ),
      ),
    );
  };
  const drawKind = () => {
    kindHint.textContent = t(`removal.kind_${kind.value}_hint`);
    commandBlock.hidden = kind.value === "store";
  };
  const drawVersions = () => {
    const mode = versionMode.value;
    if (mode === "list") {
      const chosen = new Set(state.versions.values || []);
      const text = input([...chosen].join(", "), {
        placeholder: "1.2.3, 1.2.4",
        oninput: (event) => {
          state.versions.values = event.target.value.split(",").map((value) => value.trim()).filter(Boolean);
          changed();
        },
      });
      const boxes = state.known.filter(Boolean).map((version) =>
        h(
          "label",
          { class: "check" },
          h("input", {
            type: "checkbox",
            checked: chosen.has(version),
            onchange: (event) => {
              if (event.target.checked) chosen.add(version);
              else chosen.delete(version);
              state.versions.values = [...chosen];
              text.value = [...chosen].join(", ");
              changed();
            },
          }),
          version,
        ),
      );
      versionBody.replaceChildren(...boxes, ...field(t("removal.versions_list_label"), text).filter(Boolean));
    } else if (mode === "below") {
      const limit = input(state.versions.value || "", {
        placeholder: "24.0",
        oninput: (event) => {
          state.versions.value = event.target.value.trim();
          changed();
        },
      });
      versionBody.replaceChildren(...field(t("removal.versions_below_label"), limit).filter(Boolean));
    } else {
      versionBody.replaceChildren();
    }
  };

  let searchTimer;
  search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      if (!search.value.trim()) {
        found.replaceChildren();
        return;
      }
      try {
        const result = await api("GET", `/api/inventory/apps?q=${encodeURIComponent(search.value)}`);
        const items = result.items.filter((item) => !item.protected && !state.names.some((name) => name.toLowerCase() === item.name.toLowerCase())).slice(0, 8);
        const add = (item) => {
          state.names.push(item.name);
          for (const entry of item.versions) if (!state.known.includes(entry.version)) state.known.push(entry.version);
          search.value = "";
          found.replaceChildren();
          drawNames();
          drawVersions();
          changed();
        };
        found.replaceChildren(...(items.length ? items.map((item) => button(item.name, () => add(item), "linkish")) : [h("span", { class: "muted" }, t("apps.no_match"))]));
      } catch (error) {
        found.replaceChildren(errorBox(error));
      }
    }, 300);
  });
  kind.addEventListener("change", () => {
    drawKind();
    changed();
  });
  versionMode.addEventListener("change", () => {
    drawVersions();
    changed();
  });
  command.addEventListener("input", changed);
  preset.addEventListener("change", () => {
    if (preset.value) command.value = preset.value;
    changed();
  });

  publish.addEventListener("click", async () => {
    message.replaceChildren();
    const body = { config: config(), confirm: confirm.value };
    if (!editing) {
      body.targets = targets.value().targets;
      body.device_ids = [...picked];
      body.permanent = duration.value === "permanent";
    }
    const mine = screenNumber;
    try {
      const job = await busy(publish, () => api(editing ? "PUT" : "POST", editing ? `/api/removals/${rule.id}` : "/api/removals", body));
      if (mine !== screenNumber) return;
      followTask(
        job.id,
        t("removal.progress"),
        (done) => showRemoval(done.result.removal.id),
        () => showRemovalForm({ names: state.names, known: state.known }, rule),
      );
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });

  drawNames();
  drawKind();
  drawVersions();
  show(
    h("div", { class: "head" }, h("h1", {}, t(editing ? "removal.edit_title" : "removal.new_title")), button(t("action.cancel"), back, "ghost")),
    h("div", { class: "notice" }, t("removal.warning")),
    h("div", { class: "panel" }, h("h2", {}, t("removal.software")), h("p", { class: "muted" }, t("removal.exact_hint")), chips, search, found),
    h("div", { class: "panel" }, h("h2", {}, t("removal.versions")), field(t("removal.versions_label"), versionMode), versionBody),
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("removal.how")),
      h("p", { class: "muted" }, t("removal.kind_auto_hint")),
      h(
        "details",
        { class: "ge-more", open: initial.kind !== "auto" || !!initial.command },
        h("summary", {}, t("removal.advanced")),
        field(t("removal.kind"), kind),
        kindHint,
        commandBlock,
      ),
    ),
    editing ? null : h("div", { class: "panel" }, h("h2", {}, t("removal.where")), howItWorks(...targetHelp(false)), targets.node, pickBlock, field(t("removal.duration"), duration)),
    h("div", { class: "panel" }, h("h2", {}, t("removal.confirm_title")), summary, field(t("removal.confirm_label"), confirm), message, h("div", { class: "row end" }, publish)),
  );
  preview();
}

// Intune only targets groups: devices picked here go into an Entra group kept for the rule.
function devicePicker(rule) {
  const body = h("div", {});
  const message = h("div", {});
  const load = async (control) => {
    let devices;
    try {
      devices = (await busy(control, () => api("GET", `/api/removals/${rule.id}/devices`))).devices;
    } catch (error) {
      message.replaceChildren(errorBox(error));
      return;
    }
    if (!devices.length) {
      body.replaceChildren(h("p", { class: "muted" }, t("removal.devices_none")));
      return;
    }
    const boxes = new Map();
    const rows = devices.map((device) => {
      const box = h("input", { type: "checkbox", checked: device.chosen, disabled: device.chosen, "aria-label": device.name });
      boxes.set(device.id, box);
      return h("tr", {}, h("td", {}, box), h("td", {}, device.name), h("td", {}, device.user || "—"), h("td", {}, device.version || "—"), h("td", {}, when(device.last_sync)));
    });
    const pick = async (event) => {
      message.replaceChildren();
      const ids = devices.filter((device) => !device.chosen && boxes.get(device.id).checked).map((device) => device.id);
      try {
        const result = await busy(event.target, () => api("POST", `/api/removals/${rule.id}/devices`, { device_ids: ids }));
        if (result.missing.length) {
          message.replaceChildren(h("div", { class: "notice" }, t("removal.devices_missing", { names: result.missing.join(", ") })));
          load(null);
        } else {
          showRemoval(rule.id);
        }
      } catch (error) {
        message.replaceChildren(errorBox(error));
      }
    };
    body.replaceChildren(
      table(["", t("inventory.device"), t("inventory.user"), t("apps.version"), t("inventory.last_sync")], rows),
      h("div", { class: "row end" }, button(t("removal.devices_pick"), pick, "danger")),
    );
  };
  const chosen = rule.device_group ? rule.device_group.devices.map((device) => device.name).join(", ") : "";
  body.append(h("div", { class: "row end" }, button(t("removal.devices_load"), (event) => load(event.target), "ghost")));
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("removal.devices_title")),
    h("p", { class: "muted" }, t("removal.devices_text")),
    chosen ? h("p", {}, t("removal.devices_chosen", { names: chosen })) : null,
    message,
    body,
  );
}

async function showRemoval(ruleId) {
  if (!config.device_inventory) return showLocked("device_inventory", "removals");
  setRoute(`#/removals/${encodeURIComponent(ruleId)}`);
  drawNav("removals");
  const mine = screenNumber;
  show(h("p", { class: "muted" }, t("apps.loading")));
  let detail;
  try {
    detail = await api("GET", `/api/removals/${encodeURIComponent(ruleId)}`);
  } catch (error) {
    if (mine === screenNumber) show(errorBox(error), button(t("action.back"), showRemovals, "ghost"));
    return;
  }
  if (mine !== screenNumber) return;
  const { rule, results } = detail;
  const message = h("div", {});
  const targets = stageEditor(t("removal.targets"), t("removal.targets_hint"), { targets: rule.targets }, { noIntent: true });
  const STATE_CLASS = { removed: "ok", failed: "failed", pending: "pilot", absent: "idle", not_applicable: "idle" };
  const badge = (state) => h("span", { class: `badge ${own(STATE_CLASS, state) || "idle"}` }, t(`removal.state_${state}`));
  const counts = results.available
    ? Object.entries(results.counts)
        .map(([state, count]) => `${t(`removal.state_${state}`)} : ${count}`)
        .join(" · ")
    : "";
  const finish = async (event) => {
    if (!window.confirm(t("removal.finish_confirm", { name: rule.label }))) return;
    try {
      await busy(event.target, () => api("POST", `/api/removals/${rule.id}/finish`));
      showRemovals();
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  };
  const saveTargets = async (event) => {
    try {
      await busy(event.target, () => api("PUT", `/api/removals/${rule.id}/targets`, { targets: targets.value().targets }));
      showRemoval(rule.id);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  };
  const resultsBody = results.available
    ? [
        h("p", { class: "muted" }, counts || t("removal.no_result")),
        results.rows.length
          ? table(
              [t("inventory.device"), t("inventory.user"), t("apps.status"), t("removal.error"), t("inventory.last_sync")],
              results.rows.map((row) =>
                h("tr", {}, h("td", {}, row.device), h("td", {}, row.user || "—"), h("td", {}, badge(row.state)), h("td", { class: "mono" }, row.error || "—"), h("td", {}, when(row.last_sync))),
              ),
            )
          : null,
        results.counts.failed ? h("p", { class: "hint" }, t("removal.failed_hint")) : null,
      ]
    : [h("div", { class: "notice" }, t("removal.results_unavailable"), " ", results.detail)];
  show(
    h(
      "div",
      { class: "head" },
      h("h1", {}, rule.config.names.join(", ")),
      button(t("action.back"), showRemovals, "ghost"),
      button(t("removal.edit"), () => showRemovalForm({ names: rule.config.names, known: [] }, rule), "ghost"),
      button(t("removal.finish"), finish, "danger"),
    ),
    rule.incomplete ? h("div", { class: "notice" }, t("removal.incomplete")) : null,
    message,
    h(
      "div",
      { class: "panel" },
      h(
        "dl",
        { class: "facts" },
        h("dt", {}, t("removal.versions")), h("dd", {}, describeVersions(rule.config.versions)),
        h("dt", {}, t("removal.kind")), h("dd", {}, t(`removal.kind_${rule.config.kind}`)),
        h("dt", {}, t("removal.command_short")), h("dd", { class: rule.config.command ? "mono" : "" }, rule.config.command || t("removal.command_auto")),
        h("dt", {}, t("removal.duration")), h("dd", {}, durationLabel(rule, true)),
        h("dt", {}, t("removal.created")), h("dd", {}, createdLabel(rule)),
        h("dt", {}, t("removal.remaining")), h("dd", {}, t("removal.remaining_value", { count: detail.remaining })),
      ),
    ),
    h(
      "div",
      { class: "panel" },
      h("h2", {}, t("removal.results")),
      resultsBody,
      detail.portal_url ? h("p", {}, h("a", { href: detail.portal_url, target: "_blank", rel: "noopener noreferrer" }, t("removal.open_portal"))) : null,
    ),
    h("div", { class: "panel" }, h("h2", {}, t("removal.where")), howItWorks(...targetHelp(false)), targets.node, h("div", { class: "row end" }, button(t("removal.save_targets"), saveTargets, "ghost")), notes(t("removal.save_targets_hint"))),
    config.device_groups ? devicePicker(rule) : h("div", { class: "panel" }, lockedNote("device_groups")),
  );
}

// ---------------------------------------------------------------- start

// Before the language files are read, nothing can be translated: both languages.
function showUnreachable() {
  const title = h("h1", { tabIndex: -1 }, "IntuneAppFastDeploy");
  main.replaceChildren(
    h(
      "div",
      { class: "panel" },
      title,
      h("p", { role: "alert" }, "The server cannot be reached. / Le serveur ne répond pas."),
      h("button", { type: "button", class: "btn", onclick: () => location.reload() }, "Try again / Réessayer"),
    ),
  );
  title.focus();
}

async function start() {
  try {
    const response = await fetch("/api/config");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    config = await response.json();
    // A proxy may answer 200 with something else: without the languages nothing can start.
    if (!config || typeof config.languages !== "object" || config.languages === null) throw new Error("not the tool's settings");
  } catch {
    // A blank page told nothing: say the server does not answer, and offer to try again.
    showUnreachable();
    return;
  }
  fallback = await loadLanguage("en");
  const language = document.getElementById("language");
  language.replaceChildren(...Object.entries(config.languages).map(([code, name]) => h("option", { value: code }, name)));
  language.addEventListener("change", async () => {
    await setLanguage(language.value);
    // A form or a publication in progress is kept as it is (it takes the new language at the
    // next screen): drawing the list instead would lose what was typed, or the result.
    if (location.hash !== WORK) boot();
  });
  document.getElementById("theme").addEventListener("click", toggleTheme);
  document.getElementById("logout").addEventListener("click", async () => {
    try {
      await api("POST", "/auth/logout");
    } finally {
      showLogin(null);
    }
  });
  document.getElementById("brand").addEventListener("click", (event) => {
    event.preventDefault();
    setRoute("#/apps");
    boot();
  });
  // Not a real address: following it would look like a navigation to an unknown screen.
  document.getElementById("skip").addEventListener("click", (event) => {
    event.preventDefault();
    main.focus();
  });
  // Before sign-in there is nothing to open: a section would show itself as locked.
  window.addEventListener("popstate", () => (signedIn ? openRoute() : boot()));
  await setLanguage(preferredLanguage());
  boot();
}

// The server answered with an error, or not at all: the person is perhaps still signed
// in, so the sign-in page would mislead. Says so and offers to try again.
function showServerError(status) {
  screenNumber += 1;
  show(
    h(
      "div",
      { class: "panel" },
      h("h1", { role: "alert" }, t(status ? "error.http" : "error.network")),
      status ? h("p", { class: "muted mono" }, `HTTP ${status}`) : null,
      // Off while it waits: a second click would start a second check.
      button(t("action.retry"), (event) => {
        event.target.disabled = true;
        boot();
      }),
    ),
  );
}

async function boot() {
  const loginError = new URLSearchParams(location.search).get("login_error");
  if (loginError) {
    history.replaceState(null, "", "/");
    showLogin(loginError);
    return;
  }
  let me;
  try {
    const response = await fetch("/api/me");
    // Only 401 means signed out; any other failure is the server's, not a sign-out.
    if (response.status === 401) return showLogin(null);
    if (!response.ok) return showServerError(response.status);
    me = await response.json();
  } catch {
    return showServerError(0);
  }
  // The optional sections this person can use: the Entra app registration decides.
  signedIn = true;
  config.features = me.features || {};
  for (const [name, state] of Object.entries(config.features)) config[name] = !!state.available;
  document.getElementById("user").textContent = me.name;
  document.getElementById("logout").title = `${me.name} (${me.login})`;
  document.getElementById("logout").hidden = false;
  // The account's choice follows the person from one browser to another.
  if (me.preferences?.theme) applyTheme(me.preferences.theme);
  openRoute();
}

start();
