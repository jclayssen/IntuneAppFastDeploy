// The Windows sub-tab of Updates: the minimum Windows 11 build of the compliance policy,
// per version, what the fleet runs, and the apply (preview, then confirmation).
// Names, users and versions come from Graph: they are only ever set as text.

import { showWingetApps, showWingetCatalog } from "./wingetapps.js";
import { api, busy, button, config, confirmInline, currentScreen, drawNav, errorBox, h, setRoute, show, showLocked, t, table, when } from "./app.js";
import { flashBox } from "./scripts.js";
import { showUpdates } from "./updates.js";
import { historyPanel, policyPanel, settingsPanel, shortVersion } from "./windowsbuildparts.js";
import { showWindowsVersions } from "./windowsversions.js";

const CHANGES = {
  same: ["ok", "winbuild.change_same"],
  raise: ["pilot", "winbuild.change_raise"],
  lower: ["failed", "winbuild.change_lower"],
  first: ["info", "winbuild.change_first"],
  missing: ["idle", "winbuild.change_missing"],
};
// How many devices a confirmation names before saying "and N more".
const LISTED = 15;

// The sub-tabs of Updates; each is locked on its own.
export function subTabs(current) {
  const tab = (key, label, open, isLocked) =>
    h(
      "button",
      { type: "button", class: `tab ${current === key ? "current" : ""} ${isLocked ? "locked" : ""}`, "aria-current": current === key ? "page" : null, onclick: open },
      label,
      isLocked ? [" ", h("span", { class: "badge" }, t("nav.locked"))] : null,
    );
  return h(
    "div",
    { class: "tabs" },
    tab("winget", t("winbuild.tab_winget"), () => showUpdates(null, false, true), !config.updates),
    tab("windows", t("winbuild.tab_windows"), () => showWindowsBuild(), !config.windows_build),
    tab("versions", t("winver.tab"), () => showWindowsVersions(), !config.windows_versions),
    tab("catalog", t("wapps.tab_catalog"), () => showWingetCatalog(), !config.automated_apps),
    tab("apps", t("wapps.tab_apps"), () => showWingetApps(), !config.automated_apps),
  );
}

const head = () => h("div", { class: "head" }, h("h1", {}, t("updates.title")), subTabs("windows"));
const day = (value) => (value ? new Date(value).toLocaleDateString(document.documentElement.lang, { dateStyle: "medium" }) : "—");

// ---------------------------------------------------------------- versions

function changeBadge(change) {
  const [cls, key] = CHANGES[change] || CHANGES.same;
  return h("span", { class: `badge ${cls}` }, t(key));
}

function deviceList(devices) {
  const rows = devices.map((device) =>
    h("tr", {}, h("td", {}, device.name || device.id), h("td", {}, device.user || "—"), h("td", {}, h("code", { class: "mono" }, device.os_version || "—")), h("td", {}, when(device.last_sync))),
  );
  return table([t("winbuild.col_device"), t("winbuild.col_user"), t("winbuild.col_os"), t("winbuild.col_sync")], rows);
}

async function showDevices(body, version) {
  body.replaceChildren(h("p", { class: "muted" }, t("apps.loading")));
  try {
    const found = await api("GET", `/api/windows-build/devices?version=${encodeURIComponent(version)}`);
    body.replaceChildren(
      ...[
        h("p", { class: "hint" }, t("winbuild.devices_threshold", { threshold: shortVersion(found.threshold) })),
        found.devices.length ? deviceList(found.devices) : h("p", { class: "muted" }, t("winbuild.no_devices_below")),
        found.revision_unknown.length ? [h("h3", {}, t("winbuild.revision_unknown")), deviceList(found.revision_unknown)] : null,
      ].flat().filter(Boolean),
    );
  } catch (error) {
    body.replaceChildren(errorBox(error));
  }
}

function versionRows(row, columns) {
  const body = h("td", { colSpan: columns });
  const detail = h("tr", { class: "sc-detail", hidden: true }, body);
  const count = row.below + row.revision_unknown;
  let loaded = false;
  const toggle = button(t("winbuild.show_devices"), async () => {
    detail.hidden = !detail.hidden;
    toggle.textContent = t(detail.hidden ? "winbuild.show_devices" : "winbuild.hide_devices");
    toggle.setAttribute("aria-expanded", String(!detail.hidden));
    if (!detail.hidden && !loaded) {
      loaded = true;
      await showDevices(body, row.version);
    }
  }, "ghost small");
  toggle.setAttribute("aria-expanded", "false");
  const release = row.release ? `${row.release.kb} · ${day(row.release.released)}` : "—";
  const line = h(
    "tr",
    {},
    h("td", {}, h("strong", {}, row.version)),
    h("td", {}, row.build == null ? "—" : String(row.build)),
    h("td", {}, h("code", { class: "mono" }, shortVersion(row.current))),
    h("td", {}, h("code", { class: "mono" }, shortVersion(row.proposed)), " ", changeBadge(row.change)),
    h("td", {}, release),
    h("td", {}, String(row.devices)),
    h("td", {}, String(row.below), row.revision_unknown ? h("div", { class: "muted up-sub" }, t("winbuild.revision_unknown_count", { count: row.revision_unknown })) : null),
    h("td", { class: "actions" }, count ? toggle : null),
  );
  return { line, detail };
}

function versionsTable(rows) {
  if (!rows.length) return h("p", { class: "empty muted" }, t("winbuild.no_versions"));
  const headers = [t("winbuild.col_version"), t("winbuild.col_build"), t("winbuild.col_current"), t("winbuild.col_proposed"), t("winbuild.col_release"), t("winbuild.col_devices"), t("winbuild.col_below"), ""];
  const pairs = rows.map((row) => versionRows(row, headers.length));
  const node = table(headers, pairs.map((pair) => pair.line));
  pairs.forEach((pair) => pair.line.after(pair.detail));
  return node;
}

function fleetNotes(data) {
  const lines = data.other_windows_11.map((item) => t("winbuild.other_version", { count: item.devices, version: item.version || item.build }));
  if (data.not_reported) lines.push(t("winbuild.not_reported", { count: data.not_reported }));
  if (data.not_windows_11) lines.push(t("winbuild.not_windows_11", { count: data.not_windows_11 }));
  const missing = data.rows.filter((row) => !row.in_catalog).map((row) => row.version);
  if (missing.length) lines.push(t("winbuild.not_in_catalog", { versions: missing.join(", ") }));
  return lines.length ? h("ul", { class: "wb-notes muted" }, lines.map((line) => h("li", {}, line))) : null;
}

// ---------------------------------------------------------------- apply

function nameList(devices) {
  const names = devices.slice(0, LISTED).map((device) => h("li", {}, device.name || device.id));
  if (devices.length > LISTED) names.push(h("li", {}, t("winbuild.and_more", { count: devices.length - LISTED })));
  return h("ul", {}, names);
}

function previewContent(preview, lead) {
  const lines = preview.changes.map((item) =>
    h("li", {}, `${t("winbuild.preview_line", { version: item.version, from: shortVersion(item.current), to: shortVersion(item.proposed) })} `, changeBadge(item.change)),
  );
  return h(
    "div",
    {},
    lead,
    h("p", {}, h("strong", {}, t("winbuild.preview_title", { count: preview.ranges }))),
    h("ul", {}, lines),
    preview.removed.length ? [h("p", {}, t("winbuild.preview_removed")), h("ul", {}, preview.removed.map((range) => h("li", {}, `${range.description || ""} ${shortVersion(range.lowestVersion)}`.trim())))] : null,
    preview.left_without_range.length
      ? [h("p", {}, h("strong", {}, t("winbuild.preview_left", { count: preview.left_without_range.length }))), nameList(preview.left_without_range)]
      : null,
    preview.versions_defaulted ? h("p", { class: "hint" }, t("winbuild.preview_defaulted")) : null,
  );
}

// Asks for the preview, shows it, and only confirms what was shown (its digest goes back).
async function startApply(host, control, reload, lead = null) {
  let preview;
  try {
    ({ preview } = await busy(control, () => api("POST", "/api/windows-build/apply", {})));
  } catch (error) {
    host.replaceChildren(errorBox(error));
    return;
  }
  const idle = preview.changes.every((item) => item.change === "same" || item.change === "missing") && !preview.removed.length;
  if (idle) {
    host.replaceChildren(h("div", { class: "notice ok", role: "status" }, lead, t("winbuild.nothing")));
    return;
  }
  confirmInline(host, previewContent(preview, lead), t("winbuild.apply_confirm"), async (confirmControl) => {
    try {
      const done = await busy(confirmControl, () => api("POST", "/api/windows-build/apply", { confirm: true, digest: preview.digest }));
      reload(t(done.entry ? "winbuild.applied" : "winbuild.nothing"), true);
    } catch (error) {
      if (error.code === "error.windows_build_changed") await startApply(host, null, reload, h("p", { class: "notice error", role: "alert" }, t("error.windows_build_changed")));
      else host.replaceChildren(errorBox(error));
    }
  });
}

function versionsPanel(data, reload) {
  const { policy } = data;
  const host = h("div");
  const ready = policy.exists && policy.marked;
  const apply = button(t("winbuild.apply"), (event) => startApply(host, event.target, reload), "");
  apply.disabled = !ready;
  return h(
    "div",
    { class: "panel" },
    h("h2", {}, t("winbuild.versions_title")),
    h("p", { class: "hint" }, t("winbuild.versions_hint", { days: data.settings.lag_days })),
    versionsTable(data.rows),
    fleetNotes(data),
    h("div", { class: "row end" }, ready ? null : h("span", { class: "muted" }, t("winbuild.apply_needs_policy")), apply),
    host,
  );
}

// ---------------------------------------------------------------- page

export async function showWindowsBuild(flash = null, refresh = false) {
  if (!config.windows_build) return showLocked("windows_build", "windows", subTabs("windows"));
  setRoute("#/updates/windows");
  drawNav("updates");
  const mine = currentScreen();
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  show(head(), flashBox(flash), h("p", { class: "hint sc-intro" }, t("winbuild.intro")), body);
  let data;
  try {
    data = await api("GET", `/api/windows-build${refresh ? "?refresh=true" : ""}`);
  } catch (error) {
    if (mine === currentScreen()) body.replaceChildren(errorBox(error));
    return;
  }
  if (mine !== currentScreen()) return;
  // An answer that comes back after the person went elsewhere does not pull them back.
  const reload = (message, fresh = false) => (mine === currentScreen() ? showWindowsBuild(message, fresh) : null);
  body.replaceChildren(
    h("div", { class: "row" }, button(t("inventory.refresh"), (event) => busy(event.target, () => showWindowsBuild(null, true)), "ghost")),
    h("p", { class: "hint" }, t("winbuild.note", { time: when(data.fetched_at) })),
    policyPanel(data, reload),
    versionsPanel(data, reload),
    settingsPanel(data, reload),
    historyPanel(data.history),
  );
}
