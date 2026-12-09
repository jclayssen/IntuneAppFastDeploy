// Regenerates the README screenshots from the demo server (simulated Intune).
//
//   uv run python -m tests.demo            # in one terminal, restart it for each language
//   node docs/screenshots/make.js en       # in another (needs Node.js and Playwright)
//   node docs/screenshots/make.js fr
//
// The demo starts from the same data every time, so the pictures are reproducible.

const path = require("node:path");
const { chromium } = require("playwright");

const lang = process.argv[2] || "en";
const base = process.argv[3] || "http://localhost:8080";
const out = path.join(__dirname, lang);
const PILOT = { en: "Pilot - IT team", fr: "Pilote - équipe informatique" }[lang];

(async () => {
  const texts = await (await fetch(`${base}/locales/${lang}.json`)).json();
  const t = (key) => texts[key];
  const browser = await chromium.launch();
  const context = await browser.newContext({
    // A short viewport: full-page captures then stop where the content stops.
    viewport: { width: 1100, height: 300 },
    deviceScaleFactor: 2,
    locale: lang,
  });
  await context.addInitScript((code) => localStorage.setItem("iafd_language", code), lang);
  const page = await context.newPage();
  const shot = async (name) => {
    await page.evaluate(() => document.activeElement && document.activeElement.blur());
    await page.screenshot({ path: path.join(out, `${name}.png`), fullPage: true });
  };
  const button = (key) => page.locator(`button:has-text("${t(key)}")`);

  // 1. Sign-in page (the demo is always signed in, so pretend the session is missing).
  await page.route("**/api/me", (route) => route.fulfill({ status: 401, json: { error: {} } }));
  await page.goto(base);
  await page.waitForSelector("a.btn");
  await shot("01-sign-in");
  await page.unroute("**/api/me");

  // 16. A section the Entra app registration does not grant: its tab is there, locked, and says why.
  await page.route("**/api/me", async (route) => {
    const response = await route.fetch();
    const me = await response.json();
    const missing = ["DeviceManagementManagedDevices.Read.All"];
    for (const name of ["device_inventory", "device_groups"]) me.features[name] = { available: false, missing };
    await route.fulfill({ response, json: me });
  });
  await page.goto(`${base}/#/inventory/software`);
  await page.reload();
  await page.waitForSelector("main .locked-list li");
  await shot("16-locked-section");
  await page.unroute("**/api/me");

  // 2. Application list.
  await page.goto(base);
  await page.waitForSelector("table");
  await shot("02-applications");

  // 3. Application page with its pilot and production groups.
  await page.click("text=7-Zip 23.01 (x64 edition)");
  await page.waitForSelector("dl.facts");
  const pilot = page.locator(".stage").nth(0);

  // 14. Choosing a group: the fields open on demand; the search by name is announced there, with how to enable it.
  await pilot.locator(".ge-addbar button[aria-expanded]").click();
  const guide = pilot.locator(".ge-off > summary");
  await guide.click();
  await page.mouse.move(0, 0);
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  await pilot.screenshot({ path: path.join(out, "14-group-search-setup.png") });
  await guide.click();

  await pilot.locator("input.ge-id").fill("3f2a9c1e-5b7d-4e8a-9c0f-1a2b3c4d5e6f");
  await pilot.locator("input.ge-name").fill(PILOT);
  await pilot.locator(`button:has-text("${t("action.add_group")}")`).click();
  await page.locator(".stage").nth(1).locator(`button:has-text("${t("target.all_devices")}")`).click();
  await button("action.save_groups").click();
  // Saving reloads the page: with production groups configured the badge turns green.
  await page.waitForSelector("h1 .badge.ok");
  await page.waitForSelector(`.chip:has-text("${PILOT}")`);
  await shot("03-application");

  // 15. Advanced settings changed on the page of the application (nothing is saved here).
  const onPage = page.locator("details.more");
  await onPage.locator("summary").click();
  await onPage.locator(`button:has-text("${t("advanced.edit")}")`).click();
  await page.mouse.move(0, 0);
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  await onPage.screenshot({ path: path.join(out, "15-advanced-edit.png") });
  await onPage.locator(`button:has-text("${t("action.cancel")}")`).click();
  await onPage.locator("summary").click();

  // 22. Deleting the application: what goes with it, and its name to type (cancelled here).
  await page.locator(".head").locator(`button:has-text("${t("app.delete")}")`).click();
  const deleting = page.locator(".notice.confirm");
  await deleting.locator("input").fill("7-Zip 23.01 (x64 edition)");
  await page.mouse.move(0, 0);
  await page.evaluate(() => {
    if (document.activeElement) document.activeElement.blur();
    window.scrollTo(0, 0);
  });
  // The title and its buttons with the question below them; the sticky menu stays out.
  const top = await page.locator("main .head").boundingBox();
  const box = await deleting.boundingBox();
  await page.screenshot({
    path: path.join(out, "22-delete-app.png"),
    fullPage: true,
    clip: { x: box.x - 12, y: top.y - 12, width: box.width + 24, height: box.y + box.height - top.y + 24 },
  });
  await deleting.locator(`button:has-text("${t("action.cancel")}")`).click();

  // 4. Update: give the link.
  await page.locator(".head").locator(`button:has-text("${t("action.update")}")`).click();
  await page.fill("input[type=url]", "https://www.7-zip.org/a/7z2408-x64.msi");
  await shot("04-link");

  // 5. Review before publishing.
  await button("action.analyze").click();
  await page.waitForSelector(`text=${t("review.title")}`, { timeout: 60000 });
  await shot("05-review");

  // 6. Published.
  await button("action.publish").click();
  await page.waitForSelector(".notice.ok", { timeout: 60000 });
  await shot("06-published");

  // 7. The new version is in its pilot phase.
  await button("done.open").click();
  await page.waitForSelector("dl.facts");
  await shot("07-pilot");

  // 8. New application from an EXE installer.
  await button("action.back").click();
  await page.waitForSelector("table");
  await button("action.new_app").click();
  await page.fill("input[type=url]", "https://www.7-zip.org/a/7z2408-x64.exe");
  await button("action.analyze").click();
  await page.waitForSelector(`text=${t("review.title")}`, { timeout: 60000 });
  const mono = page.locator(".panel").nth(1).locator("input.mono");
  await mono.nth(0).fill('"7z2408-x64.exe" /S');
  await mono.nth(1).fill('"%ProgramFiles%\\7-Zip\\Uninstall.exe" /S');
  const detection = page.locator(".panel").nth(2).locator("input.mono");
  await detection.nth(0).fill("%ProgramFiles%\\7-Zip");
  await detection.nth(1).fill("7zFM.exe");
  await shot("08-new-application");

  // 13. The advanced settings, closed by default at the bottom of the review screen.
  await button("advanced.show").click();
  const advanced = page.locator(".panel", { has: page.locator("#advanced-settings") });
  const numbers = advanced.locator("input[type=text]");
  await numbers.nth(0).fill("500");
  await numbers.nth(1).fill("4096");
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  await advanced.screenshot({ path: path.join(out, "13-advanced-settings.png") });

  // 9. Device inventory: the software Intune found on the devices.
  await page.goto(base);
  await page.waitForSelector("table");
  await page.locator(`#nav button:has-text("${t("nav.inventory")}")`).click();
  await page.waitForSelector("main table");
  await shot("09-inventory");

  // 10. One device and its software.
  await page.locator(`main .tabs button:has-text("${t("inventory.by_device")}")`).click();
  await page.waitForFunction(() => document.querySelectorAll("main tbody tr").length >= 8);
  await page.locator("main tbody button.linkish").nth(2).click();
  await page.waitForSelector("dl.facts");
  await shot("10-device");

  // 11. Removing software found on the devices: the rule form.
  await page.locator(`#nav button:has-text("${t("nav.inventory")}")`).click();
  await page.waitForSelector("main table");
  await page.fill("main input[type=search]", "winrar");
  await page.waitForFunction(() => document.querySelectorAll("main tbody tr").length === 1);
  await page.locator("main tbody tr button.linkish").click();
  await button("removal.start").click();
  await page.waitForSelector(`text=${t("removal.confirm_title")}`);
  await page.locator(`.stage button:has-text("${t("target.all_devices")}")`).click();
  await page.locator(".panel").last().locator("input[type=text]").fill("WinRAR 5.91 (64-bit)");
  await shot("11-removal");

  // 12. The result on each device, once the devices have checked in.
  await button("removal.publish").click();
  await page.waitForSelector(`text=${t("removal.results")}`, { timeout: 60000 });
  await page.request.post(`${base}/demo/sync`);
  await page.locator(`#nav button:has-text("${t("nav.removals")}")`).click();
  await page.waitForSelector("main table");
  await page.locator("main tbody button.linkish").click();
  await page.waitForSelector(".badge.failed");
  await shot("12-removal-results");

  // 17. Detection and remediation scripts: the list, with how the devices answered.
  const openScript = async (name) => {
    await page.locator(`main tbody button.linkish:has-text("${name}")`).click();
    await page.waitForSelector("main .sc-facts");
    await page.waitForSelector("main tbody tr");
  };
  await page.locator(`#nav button:has-text("${t("nav.scripts")}")`).click();
  await page.waitForSelector("main tbody tr");
  await shot("17-scripts");

  // 18. One detection: what each device wrote, in columns, sorted by uptime, one row opened.
  await openScript("Uptime des postes");
  await page.locator("main button.sc-sort", { hasText: "UptimeDays" }).click();
  await page.waitForFunction(() => document.querySelector("main button.sc-sort.active"));
  await page.locator("main button.sc-sort", { hasText: "UptimeDays" }).click();
  await page.waitForFunction(() => document.querySelector('main button.sc-sort[aria-sort="descending"]'));
  await page.locator(`main tbody button:has-text("${t("scripts.show_all")}")`).first().click();
  await shot("18-script-results");

  // 19. One row per program of a list output, found by name across the devices.
  await page.locator(`#nav button:has-text("${t("nav.scripts")}")`).click();
  await page.waitForSelector("main tbody tr");
  await openScript("Applications installées");
  await page.locator(`main button.tab:has-text("${t("scripts.view_items")}")`).click();
  await page.fill("main input[type=search]", "chrome");
  await page.waitForFunction(() => document.querySelectorAll("main tbody tr:not(.sc-detail)").length === 7);
  await shot("19-script-items");

  // 20. A remediation: what the detection found before and after, and the error.
  await page.locator(`#nav button:has-text("${t("nav.scripts")}")`).click();
  await page.locator(`main .head button.tab:has-text("${t("scripts.tab_remediation")}")`).click();
  await page.waitForSelector("main tbody tr");
  await openScript("Nettoyage du dossier Temp");
  await shot("20-remediation-results");

  // 21. A new script from a model.
  await page.locator(`#nav button:has-text("${t("nav.scripts")}")`).click();
  await button("scripts.new").click();
  await page.selectOption("main select >> nth=0", "folder_size");
  await button("template.generate").click();
  await page.waitForFunction(() => document.querySelector("textarea.sc-editor").value.includes("Get-FolderReport"));
  await shot("21-script-new");

  // 23. The pending winget updates, per application, with the health of the collection.
  await page.locator(`#nav button:has-text("${t("nav.updates")}")`).click();
  await page.waitForSelector("main tbody tr");
  await shot("23-updates");

  // 24. One application opened: the devices that report the update, with their installed version.
  await page.locator(`main tbody button:has-text("${t("updates.show_devices")}")`).first().click();
  await page.waitForSelector("main tr.sc-detail:not([hidden]) tbody tr");
  await shot("24-updates-devices");

  // 25. Picking updates: 7-Zip on every device that reported it, Notepad++ on two of its devices; the bar counts them.
  const updateRow = (name) => page.locator("main tbody tr").filter({ has: page.locator("strong", { hasText: name }) });
  await page.locator(`#nav button:has-text("${t("nav.updates")}")`).click();
  await page.waitForSelector("main tbody tr td.up-pick input");
  await updateRow("7-Zip").locator("td.up-pick input").check();
  await updateRow("Notepad++").locator(`button:has-text("${t("updates.show_devices")}")`).click();
  const picks = page.locator("main tr.sc-detail:not([hidden]) tbody td.up-pick input");
  await picks.first().waitFor();
  await picks.nth(0).check();
  await picks.nth(1).check();
  await page.waitForFunction((text) => document.querySelector(".up-bar")?.textContent.includes(text), t("updates.bar").replace("{apps}", "2").replace("{devices}", "5"));
  await page.mouse.move(0, 0);
  await shot("25-updates-picked");

  // 26. Pushed: one line per application with its result, then the list and the rules read again.
  await page.locator(`.up-bar button:has-text("${t("updates.update")}")`).click();
  await page.locator(`.up-bar button:has-text("${t("updates.push")}")`).click();
  await page.waitForFunction(() => document.querySelectorAll("main ul.up-progress li .badge.ok").length === 2, null, { timeout: 60000 });
  await page.waitForFunction(() => [...document.querySelectorAll("main .panel h2")].some((title) => title.nextElementSibling?.querySelectorAll?.("tbody tr").length === 3));
  await page.mouse.move(0, 0);
  await shot("26-updates-pushed");

  // 27. A rule: what Intune reports for each of its devices, the ones still awaited, and how to end it.
  await page.getByRole("button", { name: texts["updates.rule_open_for"].replace("{name}", "Google Chrome") }).first().click();
  await page.waitForSelector("main .badge.failed");
  await shot("27-update-rule");

  // 28. The Windows sub-tab: the minimum build per Windows 11 version, the policy still to create, the settings.
  await page.locator(`#nav button:has-text("${t("nav.updates")}")`).click();
  await page.waitForSelector("main tbody tr");
  await page.locator(`main .tabs button:text-is("${t("winbuild.tab_windows")}")`).click();
  await page.waitForSelector("main .panel h2");
  await page.waitForSelector("main tbody tr");
  await page.mouse.move(0, 0);
  await shot("28-windows-build");

  // 29. The policy created and assigned to a pilot group, a shorter delay and one version left out: the preview of the apply.
  await button("winbuild.create").click();
  await page.locator(`.notice.confirm button:has-text("${t("winbuild.create")}")`).click();
  await page.waitForSelector(`.notice.ok:has-text("${t("winbuild.created")}")`);
  await page.locator(`main .ge-addbar button[aria-expanded]`).click();
  await page.locator("main input.ge-id").fill("3f2a9c1e-5b7d-4e8a-9c0f-1a2b3c4d5e6f");
  await page.locator("main input.ge-name").fill(PILOT);
  await page.locator(`main .ge-fields button:has-text("${t("action.add_group")}")`).click();
  await button("winbuild.assign_save").click();
  await page.waitForSelector('.notice.ok:has-text("(1)")');
  await page.locator("main label.field input").first().fill("3");
  await page.locator('main label.check:has-text("25H2") input').uncheck();
  await button("winbuild.settings_save").click();
  await page.waitForSelector(`.notice.ok:has-text("${t("winbuild.settings_saved")}")`);
  await button("winbuild.apply").click();
  await page.waitForSelector("main .notice.confirm");
  await page.mouse.move(0, 0);
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  await shot("29-windows-build-apply");

  // 30. The Windows versions sub-tab: every Windows device by version, most behind first.
  await page.locator(`main .tabs button:text-is("${t("winver.tab")}")`).click();
  await page.waitForSelector("main .wv-count:not(:empty)");
  await page.waitForSelector("main tbody tr");
  await page.mouse.move(0, 0);
  await shot("30-windows-versions");

  // 31. The Automations tab: the daily time, the three daily checks, one just run with Run now, the history.
  await page.locator(`#nav button:has-text("${t("nav.automations")}")`).click();
  await page.waitForSelector("main tbody tr");
  await page.locator(`main tr:has-text("${t("auto.update_sweep")}") button:has-text("${t("auto.run_now")}")`).click();
  await page.waitForSelector('main section[aria-labelledby="auto-history-title"] tbody tr', { timeout: 60000 });
  await page.mouse.move(0, 0);
  await shot("31-automations");

  // 32. Notifications: SMTP through a relay with its recipient, Graph mail not configured, Teams tested.
  await page.locator(`main a:has-text("${t("alerts.summary_open")}")`).click();
  await page.waitForSelector("main #alert-smtp-title");
  await page.mouse.move(0, 0);
  await shot("32-notifications");

  // 33. A new automated application: the winget catalog searched, Firefox picked, the language from the preferred ones.
  await page.goto(`${base}/#/automations/new`);
  await page.locator("main input[type=search]").fill("firefox");
  await page.locator(`main button:has-text("Mozilla Firefox (en-US)")`).click();
  await page.waitForSelector("main select >> nth=2");
  await page.mouse.move(0, 0);
  await shot("33-automated-new");

  // 34. An automated application waiting for a confirmation: its file now comes from another site.
  await page.goto(`${base}/#/automations/notepad-plus-plus-3f2a9c1d`);
  await page.waitForSelector("main #auto-pending-title");
  await page.mouse.move(0, 0);
  await shot("34-automated-app");

  // 35. The winget catalog: VLC found and picked, before Deploy.
  await page.goto(`${base}/#/updates/catalog`);
  await page.locator("main input[type=search]").fill("vlc");
  await page.locator(`main button:has-text("VLC media player")`).click();
  await page.waitForSelector("main select >> nth=1");
  await page.mouse.move(0, 0);
  await shot("35-winget-catalog");

  // 36. Deployed winget apps: VLC deployed from the catalog.
  await page.locator(`main .actions-bar button:text-is("${t("wapps.deploy")}")`).click();
  await page.waitForSelector(`main button:has-text("${t("done.open")}")`, { timeout: 60000 });
  await page.goto(`${base}/#/updates/apps`);
  await page.waitForSelector("main tbody tr");
  await page.mouse.move(0, 0);
  await shot("36-winget-apps");

  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
