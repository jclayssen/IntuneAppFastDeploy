// Updates → winget catalog and winget apps: deploy a package of the winget catalog as a
// winget application (a Win32 app whose script runs winget on the device), and the list
// of those applications with the latest version the catalog has.
// Names, Ids and versions come from the server or the catalog: only ever set as text.

import { api, busy, button, config, currentScreen, drawNav, errorBox, field, followJob, h, select, setRoute, show, showLocked, stageEditor, t, table } from "./app.js";
import { wingetPicker } from "./win32.js";
import { subTabs } from "./windowsbuild.js";

const head = (current) => h("div", { class: "head" }, h("h1", {}, t("updates.title")), subTabs(current));
const EMPTY_STAGE = { intent: "required", targets: [] };

export function showWingetCatalog(query = "") {
  setRoute("#/updates/catalog");
  drawNav("updates");
  if (!config.automated_apps) return showLocked("automated_apps", "updates", subTabs("catalog"));
  let picked = null;
  const message = h("div", {});
  const picker = wingetPicker((source) => {
    picked = source;
  }, query);
  const scope = select([["machine", t("wapps.scope_machine")], ["user", t("wapps.scope_user")]], "machine");
  const pilot = stageEditor(t("rollout.pilot"), t("rollout.pilot_short"), EMPTY_STAGE, { ring: "pilot" });
  const prod = stageEditor(t("rollout.prod"), t("rollout.prod_short"), EMPTY_STAGE, { ring: "prod" });
  const target = select([["none", t("rollout.to_none")], ["pilot", t("rollout.to_pilot")], ["prod", t("rollout.to_prod")]], "none");
  const deploy = button(t("wapps.deploy"), async () => {
    message.replaceChildren();
    if (!picked) {
      message.replaceChildren(h("div", { class: "notice error", role: "alert" }, t("auto.pick_first")));
      return;
    }
    const screen = currentScreen();
    try {
      const job = await busy(deploy, () =>
        api("POST", "/api/winget/apps", {
          package_id: picked.package_id,
          scope: scope.value,
          pilot: pilot.value(),
          prod: prod.value(),
          rollout: target.value,
        }),
      );
      if (screen === currentScreen()) followJob(job.id, "", 3);
    } catch (error) {
      message.replaceChildren(errorBox(error));
    }
  });
  show(
    head("catalog"),
    h("p", { class: "hint" }, t("wapps.catalog_intro")),
    h("div", { class: "panel" }, picker, field(t("wapps.scope"), scope, t("wapps.scope_hint"))),
    h("div", { class: "panel" }, h("h2", {}, t("rollout.title")), pilot.node, prod.node, field(t("rollout.where"), target)),
    h("div", { class: "actions-bar" }, message, h("div", { class: "row end" }, deploy)),
  );
}

export async function showWingetApps(flash = null) {
  setRoute("#/updates/apps");
  drawNav("updates");
  if (!config.automated_apps) return showLocked("automated_apps", "updates", subTabs("apps"));
  const screen = currentScreen();
  const body = h("div", {}, h("p", { class: "muted" }, t("apps.loading")));
  show(head("apps"), h("p", { class: "hint" }, t("wapps.apps_intro")), body);
  let page;
  try {
    page = await api("GET", "/api/winget/apps");
  } catch (error) {
    if (screen === currentScreen()) body.replaceChildren(errorBox(error));
    return;
  }
  if (screen !== currentScreen()) return;
  const live = h("div", { "aria-live": "polite" }, flash ? h("p", { class: "notice ok", role: "status" }, flash) : null);
  const rows = page.items.map((item) => {
    const move = button(t("wapps.move"), () => {
      const mine = currentScreen();
      return busy(move, async () => {
        live.replaceChildren();
        try {
          const answer = await api("POST", `/api/winget/apps/${encodeURIComponent(item.id)}/latest`);
          if (mine === currentScreen()) showWingetApps(t(answer.changed ? "wapps.moved" : "wapps.already", { name: item.name, version: answer.target }));
        } catch (error) {
          live.replaceChildren(errorBox(error));
        }
      });
    }, "small");
    move.disabled = !item.behind || !item.auto;
    const auto = h("input", { type: "checkbox", checked: item.auto, "aria-label": t("wapps.auto_for", { name: item.name }) });
    auto.addEventListener("change", () => {
      const mine = currentScreen();
      auto.disabled = true;
      const others = page.excluded.filter((id) => id.toLowerCase() !== item.package_id.toLowerCase());
      const excluded = auto.checked ? others : [...others, item.package_id];
      api("PUT", "/api/automations/settings", { winget_excluded: excluded })
        .then(() => {
          if (mine === currentScreen()) showWingetApps(t(auto.checked ? "wapps.auto_on" : "wapps.auto_off", { name: item.name }));
        })
        .catch((error) => {
          auto.checked = !auto.checked;
          auto.disabled = false;
          live.replaceChildren(errorBox(error));
        });
    });
    return h(
      "tr",
      {},
      h("td", {}, h("a", { href: `#/apps/${encodeURIComponent(item.id)}` }, item.name), h("p", { class: "hint mono" }, item.package_id)),
      h("td", {}, t(item.scope === "user" ? "wapps.scope_user" : "wapps.scope_machine"), item.locale ? [" · ", item.locale] : null),
      h("td", {}, item.target || t("wapps.any_version")),
      h("td", {}, item.latest || "—", item.behind ? [" ", h("span", { class: "badge pilot" }, t("wapps.newer"))] : null),
      h("td", {}, h("label", { class: "check" }, auto, h("span", {}, t("wapps.auto"))), move),
    );
  });
  body.replaceChildren(
    live,
    rows.length
      ? table([t("wapps.col_app"), t("wapps.col_scope"), t("wapps.col_target"), t("wapps.col_latest"), t("auto.col_actions")], rows)
      : h("div", { class: "panel" }, h("p", { class: "muted" }, t("wapps.empty")), button(t("wapps.open_catalog"), showWingetCatalog)),
  );
}
