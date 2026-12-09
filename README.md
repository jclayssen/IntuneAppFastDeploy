# IntuneAppFastDeploy

**English** · [Français](README.fr.md)

Publish and update Windows applications (MSI / EXE) in Microsoft Intune from a download link.

You paste the link of the new installer, the tool downloads it, reads what it can from the file, pre-fills everything from the application that already exists in Intune, and you click **Publish**. Nothing is sent to Intune before you confirm.

## Contents

- [A quick look](#a-quick-look)
- [What it does](#what-it-does)
- [What you need](#what-you-need)
- [Step 1 — Create the app registration in Microsoft Entra ID](#step-1--create-the-app-registration-in-microsoft-entra-id)
- [Step 2 — Install on your PC](#step-2--install-on-your-pc)
- [Step 3 — Use it](#step-3--use-it)
- [Pilot and production groups](#pilot-and-production-groups)
- [Device inventory](#device-inventory)
- [Removing software from the devices](#removing-software-from-the-devices)
- [Replacing an older version](#replacing-an-older-version)
- [Detection and remediation scripts](#detection-and-remediation-scripts)
- [Following Windows updates](#following-windows-updates)
- [Pending winget updates](#pending-winget-updates)
- [The Windows sub-tab](#the-windows-sub-tab)
- [The Windows versions sub-tab](#the-windows-versions-sub-tab)
- [Automations](#automations)
- [Running on a server with HTTPS](#running-on-a-server-with-https)
- [Who can sign in](#who-can-sign-in)
- [Securing your installation](#securing-your-installation)
- [Keeping the tool up to date](#keeping-the-tool-up-to-date)
- [Settings reference](#settings-reference)
- [Privacy and security](#privacy-and-security)
- [Troubleshooting](#troubleshooting)
- [Limits](#limits)
- [Technologies used](#technologies-used)
- [Development](#development)
- [Adding a language](#adding-a-language)

## A quick look

These screens come from the built-in demo, which runs against a simulated Intune with sample applications.

**The list of your Win32 applications**, with their version and status. *Update* starts from here.

<img src="docs/screenshots/en/02-applications.png" alt="List of Win32 applications with version, publisher, status and an Update button" width="780">

**1. Give the link** of the new installer, or choose a file.

<img src="docs/screenshots/en/04-link.png" alt="Update screen with a field for the download link and a file picker" width="780">

**2. Check before publishing.** Name, version, commands and detection rule are pre-filled from the application that is already in Intune; you choose the update method and who gets the new version first.

<img src="docs/screenshots/en/05-review.png" alt="Review screen showing what was detected in the file, the application settings, the detection rule and the update method" width="780">

**3. Published.**

<img src="docs/screenshots/en/06-published.png" alt="Confirmation that the new version was created in Intune and replaces the previous one" width="780">

**Pilot, then production.** The new version is assigned to the pilot groups only; *Go to production* adds the production groups.

<img src="docs/screenshots/en/07-pilot.png" alt="Application page in its pilot phase, with pilot and production groups and a Go to production button" width="780">

**Device inventory** (optional): the software Intune found on the devices, whether or not Intune installed it.

<img src="docs/screenshots/en/09-inventory.png" alt="Inventory of the software found on the devices, with publisher, version and number of installations" width="780">

**Detection and remediation scripts** (optional): what each device wrote, whole, in columns you can sort.

<img src="docs/screenshots/en/18-script-results.png" alt="Results of an uptime detection script: one row per device with its state and the columns UptimeDays, LastBoot and FastStartup, sorted by uptime, one row opened on the whole output" width="780">

<details>
<summary>More screens: sign-in, an application in production, a new application</summary>

**Sign-in** with your own Intune administrator account.

<img src="docs/screenshots/en/01-sign-in.png" alt="Sign-in page with a Sign in with Microsoft button" width="780">

**An application in production**, with its assignments and its pilot and production groups.

<img src="docs/screenshots/en/03-application.png" alt="Application page showing version, commands, previous version, assignments and group settings" width="780">

**A new application** from an EXE installer: you fill in the uninstall command and the detection rule once.

<img src="docs/screenshots/en/08-new-application.png" alt="Review screen for a new application from an EXE installer" width="780">

**Advanced settings**, closed by default at the bottom of the review screen: device requirements, restart, installation time.

<img src="docs/screenshots/en/13-advanced-settings.png" alt="Advanced settings section opened: disk space, memory, processors, processor speed, minimum Windows version, restart behavior, maximum installation time, uninstall from the Company Portal" width="780">

**Removing software**: the rule form, with the number of installations concerned and a typed confirmation.

<img src="docs/screenshots/en/11-removal.png" alt="Form to remove software from the devices: names, versions, kind, command, targets and confirmation" width="780">

**The result on each device.** Here the program has no silent uninstall: the devices report a failure until a command is added to the rule.

<img src="docs/screenshots/en/12-removal-results.png" alt="Removal rule page with the result on each device and the error code reported by Intune" width="780">

**One device** and the software found on it.

<img src="docs/screenshots/en/10-device.png" alt="Page of a device with its user, model, Windows version and the software found on it" width="780">

</details>

## What it does

- **Update an application**: paste the link of the new installer. Install command, uninstall command, detection rule, description, icon and requirements are copied from the current application; only what changes with the version is updated.
- **Two update methods**, chosen at each publication:
  - *New application that replaces the current one* (supersedence, Microsoft's recommended method). At most two versions are kept: when a third one is published, the oldest is deleted from Intune after the new one has been published successfully.
  - *Modify the existing application*: the installer is replaced in place; assignments do not change.
- **Pilot, then production**: a new version goes to the pilot groups first; a **Go to production** button adds the production groups.
- **New application**: same screen, you fill in the fields once. For an MSI everything is read from the file. For an EXE the tool recognizes common installers (Inno Setup, NSIS, WiX Burn, InstallShield, Advanced Installer, Squirrel) and proposes the silent switch.
- **Finds the older version already in Intune**: after the analysis of a new application, the tool looks for an application of the same software and, if it finds one, preselects the publication of the new version as an update that supersedes it. See [When the software is already in Intune](#when-the-software-is-already-in-intune).
- **Creates the `.intunewin` on Linux**, without Microsoft's Windows-only tool.
- **Works with any tenant**: nothing about a tenant is stored in this repository or in the image. Each organization uses its own app registration.
- **Device inventory** (optional, read-only): the software found on your Windows devices, by software or by device, including what was not installed through Intune.
- **Software removal** (optional): remove a program from the devices through Intune, including one Intune did not install, with the result on each device.
- **Delete an application** from Intune, from its page, once its name is typed. The software stays on the devices.
- **Winget updates** (optional): the updates winget says are waiting on the devices, per application, with the health of the collection; push them through Intune to every device that reported them or to devices picked, each application on its own, with the result on each device.
- **Replacing older versions** (optional): publish a new version only for the devices that have an older one, removing the old one first when its installer cannot upgrade over it.
- **English and French interface**, one file per language.

## What you need

- A machine with **Docker** (Docker Desktop on Windows/macOS, Docker Engine with Compose 2.24 or later on Linux) and Internet access.
- In Microsoft Entra ID: the right to create an app registration and to **grant admin consent** (Global Administrator, Privileged Role Administrator or Cloud Application Administrator), once.
- For each person who uses the tool: an Intune role that can manage apps (**Intune Administrator** or **Application Manager**). When a person is signed in, the tool acts with their rights and can never do more than they can do in the Intune portal. The one exception is the optional [tool's own identity](#acting-with-no-one-signed-in), off unless you set it up, which lets two automations publish with an *Application* permission while no one is signed in. Changing what the automations do later needs a [write proof](#who-can-change-the-automations) as well.

## Step 1 — Create the app registration in Microsoft Entra ID

This tells Microsoft that the tool exists in *your* tenant. It takes about five minutes and is done once.

1. Open <https://entra.microsoft.com> and go to **Entra ID → App registrations → New registration**.
2. **Name**: `IntuneAppFastDeploy` (any name works).
3. **Supported account types**: *Accounts in this organizational directory only (single tenant)*.
4. **Redirect URI**: choose the platform **Public client/native (mobile & desktop)** and enter:

   ```
   http://localhost:8080/auth/callback
   ```

5. Click **Register**.
6. On the **Overview** page, copy the two values you will need in step 2:
   - **Application (client) ID** → `CLIENT_ID`
   - **Directory (tenant) ID** → `TENANT_ID`
7. Go to **API permissions → Add a permission → Microsoft Graph → Delegated permissions**. Add `DeviceManagementApps.ReadWrite.All` (required), plus the optional permissions of the table below for the sections you want, then click **Add permissions**.
8. Click **Grant admin consent for \<your organization\>** and confirm. The status column must show a green tick on every line.

No client secret is needed: the registration is a *public client* and each person signs in with their own account.

**Before going further**, read [Securing your installation](#securing-your-installation): a few settings of this registration (assignment required, no public client flows, Conditional Access) are what keeps it from being used outside the tool.

**Optional sections: the app registration decides.** The tool has optional sections. None has a setting on the server: a section opens when its delegated permissions are granted on this app registration, and is shown as **Locked** otherwise, with the missing permissions and how to grant them. Sign-in never asks for a permission by name, so a permission you did not grant cannot make sign-in fail.

**Every permission the tool can use**, all *Delegated* permissions of *Microsoft Graph*. With them, the tool acts as the signed-in person: a permission never lets it do more than that person can do in the Intune or Entra portal. The optional [tool's own identity](#acting-with-no-one-signed-in) is another registration, with an *Application* permission of its own; nothing in this table applies to it.

| Permission | Needed | What it opens | What the tool does with it |
|---|---|---|---|
| `DeviceManagementApps.ReadWrite.All` | **Required** | The tool itself: the list of applications, publishing, updates, pilot and production groups, removals | Reads, creates, updates, assigns and deletes Win32 applications and uploads their content. A removal is also an Intune application. |
| `GroupMember.Read.All` | Optional | Search groups by name, when choosing pilot, production or removal targets | Reads the names of the groups. Read-only. Without it, a group is chosen by pasting its Object ID. |
| `DeviceManagementManagedDevices.Read.All` | Optional | [Device inventory](#device-inventory), [removals](#removing-software-from-the-devices), [replacing an older version](#replacing-an-older-version), [winget updates](#pending-winget-updates) | Reads the managed devices and the software Intune found on them. Read-only. |
| `Group.ReadWrite.All` | Optional, with the inventory | [Devices picked one by one](#picking-devices-one-by-one) for a removal, [pushing winget updates](#pushing-an-update) | Creates one security group per removal or update rule, adds the devices to it, deletes it when the rule ends. It allows changing **any** group of the tenant: grant it only if you need this. Without it, a removal aims at existing groups and updates cannot be pushed. |
| `Device.Read.All` | Optional, with `Group.ReadWrite.All` | Devices picked one by one, pushing winget updates | Finds the Microsoft Entra object of a device, which is what a group holds. Read-only. |
| `DeviceManagementScripts.Read.All` | Optional | [Detection and remediation scripts](#detection-and-remediation-scripts), [winget updates](#pending-winget-updates) | Reads the scripts, what each device wrote and their assignments. Read-only. |
| `DeviceManagementScripts.ReadWrite.All` | Optional | Creating, changing, assigning and deleting [scripts](#creating-a-script), [setting up the update collection](#pending-winget-updates) | Creates, changes, assigns and deletes detection and remediation scripts. It lets the signed-in person run any PowerShell script as SYSTEM on the targeted devices. Covers the Read permission. |
| `DeviceManagementConfiguration.Read.All` | Optional, with the inventory | The [Windows versions sub-tab](#the-windows-versions-sub-tab) of Updates | Reads the Windows quality and feature update catalog (releases, severity, exploited vulnerabilities, end of support). Read-only. Covered by `DeviceManagementConfiguration.ReadWrite.All`. |
| `DeviceManagementRBAC.Read.All` | Optional | [Changing the automations](#who-can-change-the-automations) and the notifications, as a check on top of `AUTOMATION_ADMINS` or in its place | Reads which Intune actions the roles of the signed-in person allow (`getEffectivePermissions`), to check that they may create, update and assign before a change the automations carry out later. Read-only. Used when granted, but **not yet verified on a real tenant**: if it refuses real administrators, set `AUTOMATION_ADMINS`. Covered by `DeviceManagementRBAC.ReadWrite.All`. |
| `DeviceManagementConfiguration.ReadWrite.All` | Optional, with the inventory | The [Windows sub-tab](#the-windows-sub-tab) of Updates | Reads the Windows quality update catalog, and creates, reads, assigns and changes the build ranges of one compliance policy made by the tool. It lets the signed-in person change any device configuration or compliance policy of the tenant: grant it only if you use this sub-tab. Covers the Read permission. |

To open a section: add its permissions as in point 7, click **Grant admin consent** again as in point 8, then sign out of the tool and sign in again. To lock it again, remove the permission from the app registration and sign in again. A permission of the same name ending in `ReadWrite.All` is accepted in place of one ending in `Read.All`.

Two things follow from the app registration deciding. The first admin consent covers every permission listed on the registration at once. And a registration that already grants some of these permissions for another purpose opens the matching sections: give this tool an app registration of its own, with only the permissions you want it to use.

## Step 2 — Install on your PC

One file is enough: `docker-compose.yml`. There is nothing to clone or build.

1. Create an empty folder and download the file into it:

   ```bash
   curl -O https://raw.githubusercontent.com/jclayssen/IntuneAppFastDeploy/main/docker-compose.yml
   ```

   On Windows PowerShell:

   ```powershell
   Invoke-WebRequest -Uri https://raw.githubusercontent.com/jclayssen/IntuneAppFastDeploy/main/docker-compose.yml -OutFile docker-compose.yml
   ```

   You can also open the file in your browser and save it, or copy its content.

2. Open `docker-compose.yml` in a text editor and paste the two values from step 1 between the quotes:

   ```yaml
   TENANT_ID: "00000000-0000-0000-0000-000000000000"
   CLIENT_ID: "11111111-1111-1111-1111-111111111111"
   ```

3. **Linux only**: create the configuration folder yourself, so that it belongs to you and not to root:

   ```bash
   mkdir config
   ```

   If your user is not number 1000 (check with `id -u`), also change the line `user: "1000:1000"` in `docker-compose.yml`.

4. Start the tool:

   ```bash
   docker compose up -d
   ```

5. Open <http://localhost:8080> and click **Sign in with Microsoft**.

The `config` folder next to `docker-compose.yml` holds the pilot/production groups (`config/rollout.json`), the removal rules (`config/removals.json`), the winget update rules and their history (`config/updates.json`), the settings and history of the Windows build policy (`config/windowsbuild.json`), the switches, daily time and run history of the [automations](#automations) (`config/automations.json`) and the light or dark theme each person chose (`config/preferences.json`, by Entra account). It is a plain folder on your disk, not a Docker volume: back it up like any other file. Each of these files is replaced in one step (written to a temporary file of its own in the folder, flushed to the disk, then renamed), so a crash never leaves half of one. The new file belongs to the account the container runs as (`user:` in `docker-compose.yml`): a file the tool creates is readable by that account only, and a file it replaces keeps its permissions where the folder keeps any, so backing up or comparing `./config` from another account may need that one or `sudo`. A file edited by hand that is not in the shape the tool writes is reported as unreadable and left as it is. An entry in it that is not an object (in `windowsbuild.json`, also a setting or a history that cannot be read) is ignored, with a warning in the container log; the file as it was is first copied beside it (`rollout.json.bak`, for example), and the next write leaves that entry out.

Downloads and packages being built go to a Docker volume named `tmp` (the container's `/tmp`), on disk since an installer can weigh several GB. It holds nothing to back up. The rest of the container is read-only.

After changing a setting in `docker-compose.yml`, run `docker compose up -d` again. To stop the tool:

```bash
docker compose down
```

## Step 3 — Use it

The list, an application, the inventory, a device and a removal each have their own address: the Back button of the browser, a reload and a bookmark bring you to the same screen. A form in progress (new application, update, removal) is not kept: going back to it opens the list. The interface follows the light or dark theme of the system and works with the keyboard and on a phone-sized screen.

### Update an application

1. In the list, click **Update** on the application.
2. Paste the download link of the new installer (or choose a file from your computer) and click **Download and analyze**.
3. Check the review screen:
   - **Detected in the file**: file name, size, installer type and SHA-256 fingerprint. Compare the fingerprint with the one published by the vendor when there is one.
   - **Application**: name, version, commands. The setup file name inside the install command is replaced automatically.
   - **Detection rule**: how Intune knows the new version is installed. An MSI product code or a "version greater than or equal to" rule is moved to the new version automatically. Read the yellow notes when there are any.
   - **How to update**: the method, who receives the new version first, the notifications people see, and **Install as** (System or User), taken from the current application.
   - **Advanced settings**: closed by default, filled with the settings of the current application. See [Advanced settings](#advanced-settings).
4. Click **Publish to Intune**. The progress is shown step by step.

The link must return the installer itself. A page where you still have to click a button is refused with the message *"The link does not return an MSI or EXE file"*: copy the link of the final download button instead.

### Add a new application

Click **New application**, give the link, then fill in:

- **Install command**: proposed automatically for MSI files and for recognized EXE installers. Otherwise add the silent switch given by the vendor (often `/S`, `/silent` or `/quiet`).
- **Uninstall command**: automatic for an MSI. For an EXE it cannot be read from the file; the screen shows the usual form for the recognized installer.
- **Detection rule**: for an EXE, the simplest reliable rule is *File*, with the folder and name of the main program and *Version greater than or equal to*.
- **Architecture** and **Install as**: *System* (the usual choice: the installer runs with the rights of the device) or *User* (it runs in the session of the signed-in person, for software that installs per user). A per-user MSI is proposed as *User*, everything else as *System*.
- **Pilot and production groups**, the notifications people see, and who receives the application now.
- **Advanced settings**, if you need them: device requirements, restart, installation time. See [Advanced settings](#advanced-settings).

### When the software is already in Intune

After the analysis of the file (**New application**, or **Replace with a newer version** in the device inventory), the tool looks in Intune for an application of the same software. Two applications are the same software when:

- both have an MSI upgrade code and it is the same: this alone decides, the name is then ignored;
- otherwise, their names are the same once the dotted version numbers are removed (*7-Zip 24.08 (x64 edition)* and *7-Zip 23.01 (x64 edition)* are the same software; an EXE named *7-Zip* is not the same as the MSI named *7-Zip 24.08 (x64 edition)*), and their publishers are the same when both have one;
- in both cases, when the file is for x64, x86 or ARM64 and the application declares its architectures, the file's one must be among them (an x64 file is not the same software as an x86-only application).

Only the newest application of its supersedence chain counts (an application that nothing supersedes yet), and its version must be older than the file's. Then:

- **One application found**: the review screen opens as an update of that application, with the method *New application that replaces the current one* already chosen. A banner says *"<name> <version> is already in Intune: this version will supersede it."* and the button **Publish as a separate app** goes back to a new, independent application. After that choice, the banner offers **Supersede it** to come back.
  Because you did not choose the update yourself, the safer values start selected: the target is the pilot groups when the application has some, otherwise *Nobody for now*, and the cleanup of the oldest version starts unticked. You can pick *Production directly* or tick the cleanup before **Publish**.
- **Several applications found**: a list asks *"Several applications of this software are in Intune. Which one does this version supersede?"*. Pick one and click **Supersede it**, or choose *None: a separate app*.
- **A version that cannot be compared** with the file's, or **another publisher** (an application found by its upgrade code alone, whose publisher differs from the file's): the application is offered but not chosen for you.
- **The same version, or a newer one, is already in Intune**: a warning only (*"Already in Intune at this version or a newer one: …"*). Nothing switches and the file is published as a new application.
- **Intune cannot be read for this search**: the new application is published as before; this search never blocks a publication.

The block **Devices that already have an older version** (see [Replacing an older version](#replacing-an-older-version)) stays as you set it, including when the screen switches. Nothing changes in Intune before **Publish to Intune**.
### The two update methods

| | New application that replaces the current one | Modify the existing application |
|---|---|---|
| What happens in Intune | A new application is created with a supersedence link to the current one | The installer of the same application is replaced |
| Going back | The previous version is still there | Not possible |
| Pilot phase | Yes | No |
| Old versions | Two kept; the oldest is deleted when a third is published | Nothing to clean up |

Deleting the oldest version is announced on the review screen, with a checkbox to keep it. It happens only after the new version has been published successfully, and it cannot be undone. Its links (the applications it depends on) are removed first: Intune deletes no application that is still linked to another. A version another application depends on is kept, and stays superseded by the version it was: the end screen names it. So is the application of a removal or winget update rule, linked to it by hand in the Intune portal: its rule ends it. Only the versions the review screen listed are deleted: one that became an older version after the review stays as it is, superseded by the current one.

The application being updated is read again from Intune when the publication starts, since the review screen may have stayed open for hours: the new version copies it as it is then, and an application that a removal or update rule took in the meantime is left alone (the publication is refused).

Once the new application is in Intune (created, its package validated, the previous version replaced), a step that fails after that (saving the groups, assigning them) does not undo it and cannot publish it a second time: the end screen says which step did not go through, the oldest version is not deleted, and **Apply to Intune** on the application page assigns the saved groups.

### System or user installation

**Install as** is the *install behavior* of the Intune portal (`installExperience.runAsAccount` in Microsoft Graph). The application page shows it, and so does the review screen of an update, filled with the value of the current application:

- Left as it is, nothing changes: the new application is a copy of the current one, and an in-place update does not send this setting at all.
- Changed with *New application that replaces the current one*: the new application is created with the new value; the previous version keeps its own.
- Changed with *Modify the existing application*: the tool asks Intune to change it on the application itself. The Intune portal does not always allow this change on an existing application: if Intune refuses, the error is shown and you can publish again with the first method.

### Advanced settings

At the bottom of the review screen, **Show the advanced settings** opens a section most people never need. It is there when adding an application and for both update methods.

| Setting | In Intune (Microsoft Graph) | Left alone on a new application |
|---|---|---|
| Free disk space needed (MB) | `minimumFreeDiskSpaceInMB` | No requirement |
| Physical memory needed (MB) | `minimumMemoryInMB` | No requirement |
| Minimum number of logical processors | `minimumNumberOfProcessors` | No requirement |
| Minimum processor speed (MHz) | `minimumCpuSpeedInMHz` | No requirement |
| Minimum Windows version | `minimumSupportedWindowsRelease` | Windows 10 1607 |
| Device restart after installation | `installExperience.deviceRestartBehavior` | Restart when the return code asks for it |
| Maximum installation time (minutes) | `installExperience.maxRunTimeInMinutes` | 60 minutes, the Intune default |
| Allow uninstalling from the Company Portal | `allowAvailableUninstall` | No |

- **New application**: an empty field keeps the default above. Whoever does not open the section gets exactly the application the tool created before this section existed.
- **Update**: the section is filled with what the current application has in Intune, whether it was set with this tool or in the portal. What you do not modify is kept: the copy made by *New application that replaces the current one* carries the same values, and *Modify the existing application* does not send these settings at all. Only what you change is sent.
- Emptying a requirement removes it. Emptying the installation time goes back to 60 minutes.
- The Windows versions offered go from Windows 10 1607 to Windows 11 23H2. A more recent one set in the Intune portal is kept as it is, and can only be chosen there.
- The values are checked on the server: whole numbers greater than zero, an installation time of at most 1440 minutes, known choices only.
- The application page lists these settings under **Advanced settings**, and **Edit** changes them there, without a new installer: see below.

**Changing them on an application that exists.** On the page of an application, open **Advanced settings**, click **Edit**, change what you need and click **Save to Intune**. The tool sends Intune only the settings that differ from what the application has; its installer, its detection rule, its assignments and its version are not touched, and no new application is created. Saving without changing anything sends nothing. The change is written to Intune at once.

<img src="docs/screenshots/en/15-advanced-edit.png" alt="Advanced settings of an application page in edit mode: the requirement fields, the restart choice, the installation time, and the Cancel and Save to Intune buttons" width="780">

Left to the Intune portal, because each needs a screen of its own: requirement rules based on a script, a file or the registry (the existing ones are copied at each update), dependencies (kept by an update), return codes, the architecture of an existing application, the restart grace period, the installation deadline and the delivery optimization priority of an assignment, the logo, the category, and the other fields of the application information.

### Delete an application

On the page of an application, **Delete** removes it from Intune. Type its exact name to confirm: the server checks it again. It cannot be undone.

<img src="docs/screenshots/en/22-delete-app.png" alt="Deleting an application: the question, what goes with the application, its name typed to confirm, and the Cancel and Delete buttons" width="780">

- **The devices keep the software.** Deleting an application from Intune uninstalls nothing. To take the software off the devices, use **Remove from devices** on the same page first (see [Removing an application Intune installed](#removing-an-application-intune-installed)), then delete the application once the software is gone.
- Its assignments go with it, and so do its pilot and production groups saved in `config/rollout.json`.
- **Links to other applications**: Intune does not delete an application linked to another by supersedence or dependency, on either side, so the tool removes those links first. An old version is first unlinked from the version that replaces it, which keeps replacing the others. The newest version drops its own links first; the versions it replaced stay in Intune. The same goes for the applications it depends on: the links go, those applications stay. When Intune refuses the deletion, the links are put back.
- **Refused**: an application another one depends on (dropping that dependency would change how the other one installs: remove it in the Intune portal first), the application of a removal rule (its page has no **Delete**: end the rule from **Removals**), and the application of a winget update rule (its page has no **Delete**, **Update**, groups or uninstall actions, only a note with a link to its rule: end the rule from **Updates**). An `Update - …` application that no stored rule holds any more (its rule ended without deleting it, or the `config` folder was lost) keeps the note but can be deleted.
- Each deletion leaves one line in the server log (`docker compose logs`) with the application and the account that deleted it.

## Pilot and production groups

Open an application (click its name) to configure, per application:

- **Pilot**: the groups that receive a new version first, to try it. Used when you publish with *The pilot groups first*.
- **Production**: the groups that receive it next: added when you click **Go to production**, or at once when you publish with *Production directly*. If you leave it empty, the assignments of the previous version are reused.

For each one you choose how Intune installs the application:

- *Required*: Intune installs it by itself on the devices of the targets.
- *Available*: it is offered in the Company Portal and each person installs it if they want.

Then you add targets:

- **All devices** / **All users**: one click. Every device enrolled in Intune, or every user of your organization, with no group to create or keep up to date.
- **A group…**: opens the fields for a group. Paste its **Object ID**. You find it in the Entra admin center under **Entra ID → Groups → All groups → \<the group\> → Overview → Object ID**. The label is only a reminder for you: it is shown instead of the identifier, stays in `config/rollout.json` and is not sent to Intune.
- **Search a group by name**: when the app registration grants `GroupMember.Read.All` (see [step 1](#step-1--create-the-app-registration-in-microsoft-entra-id)), a search box finds the groups of Microsoft Entra ID by the start of their name, 20 at most. Otherwise a line under the Object ID fields says that the search exists, marked **Locked**, and unfolds what to grant in Entra, so nobody has to leave the tool to find out.

<img src="docs/screenshots/en/14-group-search-setup.png" alt="Pilot block of an application page with the fields for a group open: the Object ID and label fields, then the search by name marked as locked with the steps to unlock it unfolded" width="780">

These screens show little text: one line per block, and the choice you made in a list says what it does. The full explanations are one click away, under **How it works** in each panel. **Save groups** only records the settings on the server: nothing changes in Intune until the next publication, **Go to production** or **Apply to Intune**. **Apply to Intune** appears on the application page when Intune differs from the saved groups: it adds what is missing, changes the intent where it differs and removes the install assignments that are no longer saved, including ones made in the Intune portal. Removals (uninstall) and exclusions are kept. While production is not live yet, only the pilot is applied; **Go to production** adds the rest. The confirmation lists every change before anything is sent. An application whose groups were never saved in the tool is never touched. What Intune applies today is on the **Assignments** line of the application page.

The application page and the update screen say who last saved the groups, and when: they may be assigned later by another administrator. **Remove from these targets**, on the application page, asks for the exact name of the application, typed, and refuses a program of the [protected list](#guardrails); the server checks both. The application of a removal rule, like that of a winget update rule, is assigned and ended by its rule: its page changes nothing (no groups, settings, uninstall or new version), and the server refuses those changes too.

When you publish a new version you choose who receives it:

| Choice | Who receives the new version |
|---|---|
| *The pilot groups first* | Only the pilot groups. **Go to production**, on the application page, then adds the production groups. |
| *Production directly* | The production groups, and the pilot groups if there are any, as soon as it is published. With no production group configured, the assignments of the previous version are reused. |
| *Nobody for now* | Nobody: the application is created in Intune with no assignment, until you assign it in the Intune portal. |

During the pilot phase the application page shows the **Pilot** badge and the **Go to production** button.

### Notifications to users

**Notifications to users**, under the groups, is what people see on their device when Intune installs the application. It is the *End user notifications* setting of an assignment in the Intune portal:

| Choice | On the device |
|---|---|
| Show all notifications (default) | The usual Intune messages: download, installation, restart |
| Show only restart notifications | Nothing, except when a restart is needed |
| Hide all notifications | Nothing |

The tool uses it for every assignment it creates: the pilot groups, the production groups, and the ones added by **Go to production**. You can set it on the application page (saved with **Save groups**), when adding an application, and when publishing a new version with the first method.

- Assignments that already exist in Intune are not changed when you save the setting: it applies from the next assignment the tool creates. To change an assignment that is already there, use the Intune portal.
- When no production group is configured, the assignments of the previous version are copied as they are, with the notifications they have in Intune.
- The application page tells it next to an assignment when it is not *Show all notifications*.

These settings follow the application from one version to the next. They are stored in `config/rollout.json` only — nothing is written in the Notes field or anywhere else in Intune.

## Device inventory

This optional section shows the software Intune has found on your Windows devices — everything that appears in *Apps → Monitor → Discovered apps* in the Intune portal, whether or not it was installed through Intune.

- **By software**: each program with its publisher, the versions seen and the number of installations; open one to see which devices have which version.
- **By device**: each Windows device with its user, model and last contact with Intune; open one to see everything found on it.

It is read-only: nothing is changed on the devices or in Intune.

### Opening it

In the Entra app registration (**API permissions → Add a permission → Microsoft Graph → Delegated permissions**), add `DeviceManagementManagedDevices.Read.All`, click **Grant admin consent** again, then sign out of the tool and sign in again. Nothing is to be changed on the server.

Until then the **Device inventory** and **Removals** tabs are there, marked **Locked**: opening one shows the missing permission and these steps.

<img src="docs/screenshots/en/16-locked-section.png" alt="Device inventory tab marked as locked: the page names the missing permission DeviceManagementManagedDevices.Read.All and gives the four steps to grant it in Microsoft Entra ID" width="780">

### What to know

- Intune refreshes this inventory about once a day for Windows software, and only on devices that run the Intune Management Extension. A program installed this morning may not be listed yet.
- Intune fills each device's own list before its tenant-wide list (*Discovered apps* in the portal), which can stay empty for a day or more on a new tenant. Meanwhile **By software** is built from the devices themselves, at most 200 of them, and says so under the search box.
- Intune reports the name, version and publisher only. It does not say how a program was installed.
- Personal devices are not inventoried by Intune.
- The tool keeps what it read for five minutes; **Reload** reads it again. Reloads asked while one is already reading Intune (several clicks, several tabs) wait for it and show what it read: one person reads one list at a time. What a person read and no longer uses is dropped once its five minutes are over, not kept until they sign out.
- The same program can appear under several names when its name contains the version (for example *7-Zip 19.00* and *7-Zip 23.01*).

## Removing software from the devices

From the device inventory you can remove a program from the devices, including one that Intune did not install. It needs the permission of the [device inventory](#device-inventory), and no other.

### How it works

Intune has no "uninstall this program" button for software it did not deploy. The tool uses the mechanism Intune does have: it creates a small Intune application, named *Removal - \<program\>*, whose content is a script and whose only job is to uninstall. It is assigned with the **Uninstall** intent, so Intune runs it only on the devices where the program is detected, then checks that it is gone.

On each device the script looks for the program by its **exact name** and removes it silently:

| Program | What happens |
|---|---|
| Installed from an MSI | Removed with its product code. Reliable. |
| Declares a silent uninstall command | That command is used. |
| Its uninstall command already has a silent switch (`/S`, `/quiet`…) | It is run as the vendor wrote it. |
| Installed with NSIS (recognised by the `NullsoftInst` marker NSIS writes in the uninstaller) | Uninstaller run with `/S`. |
| Installed with Inno Setup (recognised by its registry value or `unins000.exe`) | `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`. |
| Installed with WiX Burn (recognised by `BundleCachePath`) | `/uninstall /quiet /norestart`. |
| Installed with Squirrel (`Update.exe --uninstall`) | `-s` added. |
| None of these | The device reports a failure and nothing is run. You then add the vendor's silent command to the rule. |
| Microsoft Store app | Removed for every user of the device. |

The script runs as SYSTEM. Before it starts an uninstaller, it checks who can change it: if an account other than SYSTEM, TrustedInstaller, the Administrators group or one of its direct members owns it, can modify it, can add a file to its folder (where a planted DLL would be loaded), or can rename or replace its folder or any folder above it, up to the root of the drive (as owner, or with Delete on that folder, Delete subfolders and files on the one that holds it, Change permissions or Take ownership), it is **not run** and the device reports *not run, its uninstaller can be changed by a standard account*, followed by the account and the file or folder concerned. An uninstaller whose rights cannot be read is not run either (*not run, its uninstaller or one of its folders could not be inspected*); the other programs of the rule are still handled. Otherwise a standard user could replace it and have their own program run as SYSTEM. This happens with programs installed for the whole machine in a folder users can write to (`C:\ProgramData\…`, `C:\Tools\…`), or below a folder a standard user created or can rename; programs in *Program Files* are not affected. Rights that only let users create new files or folders, as every user has in `C:\` and `C:\ProgramData`, do not count for the folders above: a new folder cannot take the name of one that exists. Delete on the root of a drive does not count either, as a drive root cannot be renamed, nor do entries for app packages and app capabilities (`S-1-15-2-…`, `S-1-15-3-…`): on their own they give no account any right. Remove such a program by hand, or fix the rights of its folder first.

An uninstall line the program declares goes through `cmd`, so the script judges the program `cmd` would start: up to the first space unless quoted, completed with `.com`, `.exe`, `.bat` or `.cmd` when it has no extension, and a bare name only from `System32` (`cmd` is started there). It does **not run** a line whose program it cannot find as a full local path (*not run, its uninstaller cannot be found as a full path*), nor one with `&`, `|`, `<`, `>` or a line break outside quotes, which would start more than one program (*not run, its uninstall line would start more than one program*). A command you type in the tool may chain programs: only its first one is judged, and what `{UninstallString}` and `{InstallLocation}` put into it is checked the same way.

The uninstallers the script recognised (`msiexec` for an MSI, the programs of NSIS, Inno Setup, WiX Burn and Squirrel) are started directly with the switches above, without `cmd`, and only from a full path to a file that exists: the file that runs is the one whose rights were checked, and a `%`, `^` or `&` in the name of its folder stays a plain character. A command the program declares, an uninstall string that is already silent and the command given in the rule go through `cmd`, as they were written.

You do not have to say how the program was installed: by default (**Automatic**) the script looks in *Programs and features*, then in the Store, and recognises the installer from what it left on the device. Switches only come from the installer it recognised, never from trying at random. Some old programs have no silent uninstall at all: those cannot be removed automatically, by this tool or any other.

### Creating a removal

1. Open **Device inventory**, open the program, click **Remove this software**.
2. Check the form:
   - **Software**: the exact names. Add another name from the inventory when the same program appears under several names (often because the name contains the version).
   - **Versions**: all, the ones you tick (100 at most, each of 100 characters at most), or everything older than a version.
   - **Advanced options** (folded): leave **Kind** on *Automatic* except for a program installed in a user's profile, which is then removed in that user's session, so only while they are signed in. **Command** is only needed when the script did not recognise the installer; `{UninstallString}` stands for the uninstaller found on the device, for example `{UninstallString} /S`.
   - **Targets**: existing groups, all devices or all users. Start with a small group. This needs no extra permission.
   - **Devices picked one by one**: with the permissions of [picking devices](#picking-devices-one-by-one), **Show the devices that have this software** lists them; the ones you tick go into a group created for the rule and deleted when it ends. Without those permissions the section is marked **Locked** and existing groups remain the way to aim at devices.
   - **Duration**: *one-off* (closed automatically once the software is gone from the devices it targets, see [One-off rules end themselves](#one-off-rules-end-themselves)) or *permanent* (it is removed again if it comes back).
3. The form shows how many installations the inventory knows about. Type the name of the first program to confirm, followed, when the rule has several, by `+` and the number of the others (the field shows what to type, for example `Java 8 Update 201 (64-bit) +2`), then **Publish the removal**. Changing the programs of a rule asks the same. While a program of the list is protected, nothing is offered to type and the removal cannot be published.

### Following and ending a removal

The **Removals** section lists the rules. A rule shows the result on each device — removed, waiting for the device, or failed with Intune's error code — and how many installations the inventory still reports. From there you can change the targets (groups excluded in the Intune portal stay excluded), change the rule (for instance to add a command after a failure), or **End the rule**: its Intune application is deleted and no device is targeted any more. A rule with devices picked one by one is ended only by an administrator who has the permissions of [picking devices one by one](#picking-devices-one-by-one), since its group is deleted with it. Software added to the protected list after a rule was made keeps that rule from being aimed at other targets or devices; it can still be ended. A change of the rule is saved only over the rule as it was when the change started: if its targets or devices changed meanwhile, or it ended, the change says so (*changed meanwhile*) instead of overwriting them; reload the page and make it again.

A device only acts when it next checks in with Intune, and the inventory is refreshed about once a day: allow that long before concluding.

#### One-off rules end themselves

A rule created with **Duration: One-off** ("One-off: closed automatically once the software is gone from the devices it targets") ends itself. A permanent rule never does.

- **When**: at the first administrator sign-in once 24 hours have passed since the last completed check (kept in `config/automations.json`, so a restart does not run it again), or from **Run now** on the [Automations](#automations) tab. The check runs in the background with that administrator's delegated rights, and needs the device inventory permission. Nothing happens while nobody signs in. Intune's audit log names that administrator as the one who deleted the application.
- **A rule ends only when all of this is true**:
  - it has not changed for 24 hours: the 24 hours count from its creation, and again from the last change of its targets, of its devices picked one by one or of its settings;
  - Intune lists at least one device for its application, and every listed device is removed or not applicable (none pending, failed or unknown);
  - the inventory shows the software on none of those listed devices;
  - and on none of the devices the tool knows the rule targets, even those Intune does not list yet: a device picked one by one that still has the software keeps the rule (Intune can take up to an hour to take a new member of the group into account), and so does any device that still has it when the rule targets All devices or All users.
- **The risk**: a device of an existing group the rule targets, which never checked in, may not be listed by Intune, so it is not waited for (the tool does not read the members of those groups). If a device matters, end the rule by hand once it has acted.
- **It is not ended** when its status report cannot be read: that rule is kept until the next daily check, and the container log says why. When the inventory cannot be read, or is empty or incomplete (the device-by-device fallback stopped at 200 devices), no rule is ended: that day's check does not count, the next sign-in tries again, and the container log says why. If Intune answers that the status report does not exist, the tool checks whether the application still exists before treating it as gone. Intune also answers *not found* for an application outside the scope tags of the administrator's role: only its answer for a deleted application ("App with id … not found") counts, so a rule is never ended, nor its group deleted, because the administrator who signed in cannot see its application. The same holds when a rule is ended by hand and for update rules. The devices that have the software are read one request per version Intune lists for it; past 100 versions the tool does not read them and keeps the rule; picking devices one by one for that software says so instead of listing them. A check also stops, without counting, when the session of the administrator who started it ends (signed out or expired).
- **If a deletion is refused (403)** before the application is deleted, its assignments are put back as the rule stores them, with the exclusions it had, that day's check does not count and the next sign-in tries again.
- **A rule with a device group** is left for an administrator allowed to delete groups (the permissions of [picking devices one by one](#picking-devices-one-by-one)): when the one who signed in cannot delete its group, the rule is kept and that day's check does not count.

Ending does what **End the rule** does. Once the application is deleted the rule is ended; a device group that Entra ID then refuses to delete is noted in the history ("delete it by hand") and does not stop the check. If Intune refuses to delete the application, by hand or automatically, the rule stays as it was and its application is assigned to its targets again.

#### History of ended rules

**Ended rules**, in the Removals section, lists ended rules, newest first (at most 200): the software, the date (**Ended on**) and **How**: *Automatically: the software is gone from the devices it targeted (check at the sign-in of X)* or *By X*. It adds *its Intune application was already gone* or *its device group Y is left in Entra ID: delete it by hand* when they apply. **End the rule** by hand also writes a line. The container log gets one INFO line per automatic end.

#### Another instance of the tool

The rules are kept in `config/removals.json`. An instance started with an empty `config` folder (a new container, another server, a lost folder) reads back from Intune the rules another instance made: when the **Removals** section opens (then at most every five minutes), and at the daily check. It recognises the tool's removal applications (publisher *IntuneAppFastDeploy*, name *Removal - …*) and reads:

- what to remove and how, from the script of the application;
- the duration, from the first words of its description (*One-off removal by IntuneAppFastDeploy…* or *Permanent removal by IntuneAppFastDeploy…*), which the tool writes there when it publishes or changes a rule;
- the targets, from its Uninstall assignments;
- the group of the devices picked one by one, recognised by its mail nickname (`iafd-removal-…`), its name, its description and its kind (a security group, not mail-enabled, with members added one by one), and its members. When two groups the rule targets both look like it, neither is taken, so neither is deleted when the rule ends.

What it cannot know:

- **who created the rule**: the rule shows *read back from Intune on* and the date instead;
- **the duration of a rule published by an older version** of the tool: it shows **Unknown** and is treated as permanent, so it never ends by itself. End it by hand, or end it and create it again;
- **its groups, without the permissions of [picking devices one by one](#picking-devices-one-by-one)**: the rule is listed, but does not end by itself until an administrator who has them opens Removals or signs in.

A rule read back counts as changed at that moment: a one-off rule waits 24 hours before it may end by itself. A removal application whose script was changed outside the tool is named above the list and not read back; so is one whose commands (install, uninstall, script file) are not the ones the tool sets for its settings, and one that names software of the protected list. Rules ended on this instance are never read back. An application published less than ten minutes ago is left for later: another instance may still be publishing it. Two instances on the same tenant both see every rule. Just before a one-off rule ends by itself, the tool reads it again from Intune: if another instance changed its targets, its devices picked one by one or its settings, the rule is kept, takes what Intune holds and counts as changed. When one instance ends a rule, the other cleans it up at its next check (one-off) or when someone ends it there (permanent).

On a device, the script writes `IAFD-Remove-<program>.log` in the Intune Management Extension log folder (`C:\ProgramData\Microsoft\IntuneManagementExtension\Logs`), which the portal's *Collect diagnostics* action retrieves. When it cannot write there (a device without the Intune agent, or a removal run in a user's session), it writes in the temp folder, but never in a folder where another account can create files, such as `C:\Windows\Temp` for SYSTEM: a standard user could plant a file or a link there under that name and have SYSTEM write where they chose. In that case nothing is logged, and the device still reports its result to Intune. The log names the program each uninstall starts; for the command given in the rule it leaves out the arguments, which may hold an uninstall password.

### Picking devices one by one

A removal by group can also be aimed at devices you tick, when it is created or later. On the page of a rule, **Devices picked one by one** lists the devices that have the software according to the inventory; tick some and click **Remove from the ticked devices**.

Intune only targets groups, so the tool creates one security group per rule in Microsoft Entra ID, named *IntuneAppFastDeploy removal - \<program\>*, adds the ticked devices to it and assigns the removal to it. The group is deleted when the rule ends, once read again: a group renamed, given another description or turned into another kind of group in Entra ID since is no longer the tool's, and is left there and named in the history of ended rules. Such a group stays on its rule meanwhile, and so does a group that another group alike, targeted by the same rule, makes impossible to tell apart: the rule then no longer ends by itself (the container log says why each day); end it by hand. Intune can take up to an hour to take a new member into account.

It is a part of its own because of what it needs: in the Entra app registration, add the delegated permissions `Group.ReadWrite.All` and `Device.Read.All`, grant admin consent again, then sign out of the tool and sign in again. `Group.ReadWrite.All` lets the signed-in administrator change any group of the tenant: do not grant it if targeting existing groups is enough.

### Guardrails

- **Protected software**: the tool refuses to remove what would break device management, security or Windows (the Intune agent, Company Portal, Defender, Edge WebView2, Microsoft 365 Apps, Visual C++ and .NET runtimes, hardware drivers, the parts of Windows shipped as Store packages…). Names are compared exactly, ignoring case only, on the server and on the devices, and a name holding an invisible character is refused. Add your own entries in `config/protected.txt`, one per line: an exact name, or `re:` followed by a regular expression.
- **Exact names only**: no wildcard, so a neighbouring program is never removed by mistake.
- **Typed confirmation**: the first name, and the number of the other names when there are several, so that no name is confirmed unseen; the form shows the number of installations concerned.

These checks are made by the server, not only by the interface.

### Removing an application Intune installed

On the page of an Intune application, **Remove from devices** assigns that application with the Uninstall intent to the targets you choose; Intune then uses the application's own uninstall command. **Stop removing** withdraws it: no device is targeted any more, and the application is not put back where it was removed.

### What to know

- **A removal cannot be undone.** To get the program back it has to be installed again.
- Removal rules are stored in `config/removals.json`, and read back from Intune by an instance that does not have them (see [Another instance of the tool](#another-instance-of-the-tool)). Nothing is written in the Notes of your applications.

## Replacing an older version

When a program is already on some devices — whether or not Intune installed it — you can publish a newer version for those devices only. It needs the permission of the [device inventory](#device-inventory).

1. In **Device inventory**, open the program and click **Replace with a newer version**. (You can also tick the same option on the review screen of any publication.)
2. Give the link of the new installer, as for any application. After the analysis, the tool also looks in Intune for an application of the same software: if it finds an older one, the review screen opens as an update that supersedes it, with **Publish as a separate app** to decline (see [When the software is already in Intune](#when-the-software-is-already-in-intune)). The block below stays as set either way.
3. On the review screen, the block **Devices that already have an older version** is ticked, with the name from the inventory. Check:
   - the **names**: exactly those of the inventory; add the other names of the same program if it has several;
   - **Older than version**: by default the version you are publishing;
   - **how the old version is replaced**:

     | Choice | What happens on the device |
     |---|---|
     | The installer upgrades over it | The usual case. Nothing is added to the package. |
     | Remove the old version first, then install | For programs that do not upgrade over an existing version. The package also carries the removal script: the old version is removed silently, then the installer runs. **If the old version cannot be removed, the new one is not installed.** |

Either way, Intune only offers the application to the devices where an older version is found: you can assign it to *All devices* without installing it everywhere.

With "remove first", the same rules as for a removal apply: MSI and programs declaring a silent uninstall are removed automatically, others need the vendor's command, and protected software is refused.

## Detection and remediation scripts

The **Scripts** tab shows the detection and remediation scripts of Intune (*Devices → Scripts and remediations* in the portal) and, for each one, **everything each device wrote, whole**: the portal cuts that output short and has to be opened row by row.

- **Detections** lists the scripts that only report (no remediation script): uptime, installed programs, space used, BIOS version... **Remediations** lists the scripts that also fix: the detection finds an issue (exit 1), Intune runs the remediation, then the detection again.
- Each script shows how many devices are OK, have an issue, were fixed, failed or have not answered yet, and when it last ran. Microsoft's own scripts are shown, read-only.

<img src="docs/screenshots/en/17-scripts.png" alt="Scripts tab with the Detections and Remediations sub-tabs: each script with its publisher, a bar of the device states and its last run" width="780">

### Reading the results

Open a script, **Results**: one row per device, with its user, its state and the time of its answer. What the script wrote becomes columns when it is:

- **JSON**, an object: one column per key (`{"UptimeDays":12.4,"LastBoot":"2026-11-17T08:02:00"}` gives the columns *UptimeDays* and *LastBoot*; nested keys are joined with a dot);
- **a JSON list of objects**: **One row per item** then shows one row per element with its device, so that "which devices have Zoom 6.2?" is a search away;
- **key=value pairs**, separated by `;`, `|` or new lines (`C:\Users=34.2 GB; C:\Windows\Temp=812 MB`), or several `Key: value` lines;
- anything else stays **text**, shown whole in an *Output* column, never cut.

<img src="docs/screenshots/en/18-script-results.png" alt="Results of an uptime detection script, one row per device, columns you can sort" width="780">

<img src="docs/screenshots/en/19-script-items.png" alt="Installed programs shown one row per program, searched for chrome: the devices that have it with its version" width="780">

Click a column to sort it: numbers, sizes (`812 MB` < `1.4 GB`) and dates sort by value, empty cells last. The search looks in the devices, the users and every value. **Show all** opens what the device wrote, whole (JSON indented), with the errors, and a button to copy it. For a remediation the table shows, side by side, what the detection found **before** and **after** the remediation and the **error of the remediation**.

<img src="docs/screenshots/en/20-remediation-results.png" alt="Results of a remediation script: per device the detection and remediation states, what the detection found before and after, and the error of the remediation" width="780">

**Export CSV** saves what is on screen (search, sort and view included) with one column per field and every output and error. The separator follows the language of the interface (`;` in French, `,` in English); a cell that starts like a formula (`=`, `+`, `-`, `@`, a tab, a carriage return or a line feed, or `=`, `+`, `-`, `@` behind leading spaces) is written as text. An export holds at most 100,000 rows.

The results are read from Intune and kept a few minutes; **Refresh** reads them again. A device answers at its next check-in, following the schedule of the script.

### Creating a script

**New script** (needs `DeviceManagementScripts.ReadWrite.All`):

1. Start from a model, or from an empty script (paste it, or import a `.ps1` file). The models write compact JSON, run on Windows PowerShell 5.1 and always exit 0 (they report, they find no issue):
   - **Uptime of the devices**: days since the last real start, the date of that start, and whether fast startup is on (with it, a shutdown does not reset the count);
   - **Installed programs**: name and version of the 64-bit and 32-bit programs of the machine, optionally only those whose name contains one of the parts you type;
   - **Space used by folders**: the size of each folder you list (environment variables accepted, such as `%SystemRoot%\Temp`), `absent`, or `link` when the folder is itself a junction or a link, which is not followed (nor are the junctions and links inside the folders measured);
   - **Windows Update status**: Windows version and build, the last successful cumulative update (KB and date), days since then, whether a restart is pending, the state of the Windows Update service and the result of the last attempt (read-only).
     - `LastUpdateMonth`: the month the title of that last successful update starts with (`2026-11` for "2026-11 Security Hotpatch Update for Windows 11…"), a prefix that is the same in every display language; empty when the title has none.
     - `HotpatchEnrolled`: whether the device takes hotpatch updates (the `AllowRebootlessUpdates` policy is 1); `null` when Windows does not say.
     - `VbsRunning`: whether virtualization-based security is running; `null` when Windows does not say.
   What you type in a model is embedded as data (base64-encoded JSON), never as code. The script is shown before it is sent and can be changed.
2. Name, description, the detection script and, if wanted, a remediation script; run as *System* or as the signed-in user, 32-bit or 64-bit, signature check.
3. Who runs it (groups, all devices, all users) and when: once, every N hours or every N days at a time. Without a target the script is created but runs nowhere.

<img src="docs/screenshots/en/21-script-new.png" alt="New script form started from the Space used by folders model, with the folders to measure and the generated detection script" width="780">

Intune keeps about **2048 characters** of output per device: write one short line, ideally JSON (`ConvertTo-Json -Compress`).

### Changing, assigning, deleting

On the page of a script: **Edit** (under **Script**) sends only what changed. **Change the assignments** replaces the targets and applies one schedule to all of them; exclusions and assignment filters already set on the script are kept. **Delete** asks for the name of the script, checked again on the server. Scripts published by Microsoft cannot be changed.

### What to know

- Reading needs `DeviceManagementScripts.Read.All`; creating, changing, assigning and deleting need `DeviceManagementScripts.ReadWrite.All`. With the Read permission only, the tab opens and the buttons that change something are not shown.
- The names of the devices come with the results when Graph lets the tool read them (it may ask for `DeviceManagementManagedDevices.Read.All`, the permission of the [device inventory](#device-inventory)); otherwise the identifier of each device is shown.
- Remediations need a Windows Enterprise E3/E5 (or equivalent) licence on the Intune side, as in the portal.
- `DeviceManagementScripts.ReadWrite.All` lets the signed-in person run any PowerShell script as SYSTEM on the targeted devices, like `DeviceManagementApps.ReadWrite.All` already does with an application. Grant it only if you create scripts from the tool.

## Following Windows updates

With WSUS you opened one console and saw which devices were missing which update. With Intune the same picture comes from a few reports, once Microsoft is allowed to collect the data behind them. This is the procedure, from the portal. The menu names move from time to time: if one is not where this page says, search the portal for its title.

1. **Switch on Windows data.** In the Intune admin center, *Tenant administration → Connectors and tokens → Windows data*, turn on **Enable features that require Windows diagnostic data in processor configuration**. Without it, the reports lack the data sent by the devices, and the compatibility reports and the failure alerts do not work.
2. **Send the diagnostic data from the devices.** Create a policy (*Devices → Windows → Configuration profiles → Create profile*), platform *Windows 10 and later*, profile type *Settings catalog*, add the category *System*, and set:
   - **Allow Telemetry** to *Basic* (required diagnostic data) or higher;
   - **Allow device name to be sent in Windows diagnostic data** to *Allowed*, otherwise the reports show devices without a name.
   Assign it to the devices (a pilot group first, as for anything else), then wait: a device shows up in the reports after it has sent its data, which can take a day or more.
3. **Read the reports.** In *Reports → Windows Updates*, Intune shows the **feature updates** policies, the **expedited quality updates** and the **driver updates**, each with the devices by state and by error. If you use Windows Autopatch, its own reports (*Reports → Windows Autopatch*) add the quality and feature update status per ring.
4. **Optional: Windows Update for Business reports in Azure Monitor.** For history over time and the detail of the errors, send the data of the devices to a Log Analytics workspace: in the Azure portal, *Monitor → Workbooks → Windows Update for Business reports → Get started*. It needs an Azure subscription and a Log Analytics workspace; Microsoft states that ingesting these data is not charged. The devices must be Microsoft Entra joined or hybrid joined (Entra registered devices are not supported).
5. **Safety net: a compliance policy on the minimum OS build.** Devices below the build you set are non-compliant, and with a Conditional Access policy that requires compliance they can be blocked. A later version of the tool will manage this policy for you.
6. **The per-device view, from the tool.** For the list of devices with their Windows build, the last cumulative update (KB and date), the days since, a pending restart and the result of the last attempt, in one table you can sort, search and export, use the **Windows Update status** model of the Scripts tab: see [Creating a script](#creating-a-script). It reads the device itself, so it works even before the reports above have data, and its columns are those of any other script (see [Reading the results](#reading-the-results)).

## Pending winget updates

The **Updates** tab lists, per application, the updates that **winget** says are waiting on the devices, and how healthy that collection is. From the same page, an administrator allowed to create device groups pushes the updates picked: each application becomes a required Intune application aimed at a group of the devices that reported it, and its rule ends by itself once they are up to date, or after 30 days. That end is the tool's doing, not Intune's: it is checked when an administrator signs in, from the `config` folder that holds the rule (see [Following and ending an update rule](#following-and-ending-an-update-rule)).

<img src="docs/screenshots/en/23-updates.png" alt="Updates tab: the collection panel with the device and signed-in user scopes, then the applications with a pending update, their winget Id, scope, available version and number of devices" width="780">

### How it works

The tool cannot see winget's view of a device from Intune alone, so the devices report it themselves. Two detection scripts (Intune *Remediations*, without a remediation script) run once a day:

- one **for the device**, run as SYSTEM: the packages installed for all users (machine scope);
- one **for the signed-in user**, run as that user: the packages installed in the user's profile (user scope). If it finds itself running as SYSTEM, it runs nothing and reports so: winget would list SYSTEM's own packages, not the user's.

Each one runs `winget upgrade --source winget --scope <scope>` and writes the result as **one line of JSON**; the tool reads it through Intune (`deviceRunStates`), groups it by application (winget Id and scope) and shows it. The scripts only report: they find no issue, install nothing and log nothing on the device (they print their line, nothing else). Both appear in the **Scripts** tab like any other detection script, where their raw outputs can be read.

If the collection is not set up, the page says so and offers **Set up the collection** (needs `DeviceManagementScripts.ReadWrite.All`): pick the devices to collect from (groups, all devices or all users) and the time of the daily run; the tool creates the missing script(s) and assigns them. A script that already exists is not created twice: one with the collector's name and *IntuneAppFastDeploy* as publisher counts as the collector even when its content was changed; a script of another publisher with that name does not. The devices report after their next run.

### Reading the page

The **Collection** panel shows, for each scope, the detection script(s) found, whether it is assigned and the date of the last report, then the number of devices that reported, those with updates, those still waiting for a first run, those without a recent report (more than 3 days), those Intune lists without any output (*Without an output*, for instance a device where the script is not applicable) and the errors winget gave (not installed, too old, failed, too slow, answer not understood, user scope run as SYSTEM), each followed by the code most devices gave for it when there is one (an exit code of winget or a Windows error, as `0x…`). It also says:

- **Not assigned**: the script exists but runs nowhere; **Assignment unknown** when Intune did not let the tool read its assignments;
- **Misconfigured**: the account the script runs as does not match its settings (a *machine* script run as the user, or the opposite). The tool ignores it, because it cannot trust what scope it reports. Delete it in the **Scripts** tab, then use **Set up the collection** here;
- **Script out of date**: an older version of the script than this tool's; its reports are still read. To get the latest, delete it in the **Scripts** tab, then use **Set up the collection** here;
- devices with a **cut list**, **unreadable reports** and **entries skipped** (see below).

Below, one row per application and scope: the name with its winget Id under it, the scope (*Device* or *User*; the full wording shows when the pointer rests on it), the highest version available (with the versions found installed and how many devices have each), the number of devices. **Devices**, under the name (so it stays in view in a narrow window), opens the devices that reported this update, with their user, installed version and the time of their report. In the user scope, the user is the name the device itself reported (the column says *User (as the device reported)*): it is shown, never relied on; a report older than 3 days is marked *old report*. The search looks in names and Ids; **Reload** reads Intune again (the answers are kept a few minutes).

<img src="docs/screenshots/en/24-updates-devices.png" alt="An application of the Updates tab opened: the devices that report the update, with user, installed version and time of the report" width="780">

### Pushing an update

With the permissions of [picking devices one by one](#picking-devices-one-by-one) (`Group.ReadWrite.All` and `Device.Read.All`), each row of the list has a box. Without them the page reads as above, with a **Locked** note naming what to grant.

- **Tick an application** to update it on **every device that reported it** (*All devices concerned* under its name).
- **Open its devices** (**Devices**) and tick some of them to update it **only on those** (*2 picked device(s)*). Unticking a device of an application ticked whole keeps all the others.
- The box in the header ticks every application the search shows.

A bar under the list counts what is picked (*2 application(s) · 5 device(s)*). **Update…** opens a confirmation in the bar listing each application, its scope, the version it brings and its number of devices, and says when an application *adds devices to the existing rule*. **Push the updates** starts it.

<img src="docs/screenshots/en/25-updates-picked.png" alt="Updates tab: 7-Zip ticked for every device concerned, Notepad++ opened with two of its three devices ticked, and the bar under the list counting 2 applications and 5 devices with the Update button" width="780">

The applications are then handled **one after the other, each on its own**: one Intune application, one group and one result per application, never one command for several. A panel shows each one as *Waiting*, *In progress* (with the current step), *Done* (with **View the rule**), *Failed* (with the reason) or *Not attempted* (when the session expired before it). An application that fails does not stop the next one and leaves nothing behind in Intune: an application or a group created for it is deleted again. When Intune refuses to delete that application, its rule is kept, without devices, and listed under **Active update rules**: a later push of the same application completes it (its group, its devices, its assignment), and **End now** deletes the application. Without a later push it expires 30 days after it was created, which deletes the application. If the push failed before the rule was saved (while uploading), the application targets nobody and the container log names it: delete it in the Intune portal. Devices that have no Microsoft Entra object cannot go in a group: they are named under their application (*1 device(s) could not be added: …*), and when none of the devices can, nothing is created. Once the push is over, the list and the rules are read again.

<img src="docs/screenshots/en/26-updates-pushed.png" alt="Updates tab after a push: the Pushing the updates panel shows 7-Zip and Notepad++ done, each with a View the rule link, and the active update rules now list 7-Zip, Google Chrome and Notepad++" width="780">

**What the server checks.** The browser only says which application (winget Id and scope) and which devices. The server checks each Id, refuses a device that has not reported this update to the collection (reading Intune again when what it holds is more than five minutes old), and takes the version to install and the name from what the devices reported, never from the browser. In the machine scope the version is the highest one the pushed devices report (reports older than 3 days only count when all of them are old). In the user scope, where what a device reports is in its user's hands, it is the version most of the pushed devices reported (the lower one on a tie; `2` and `2.0` are one version), and never one above the highest version at least two devices with a recent report reach: one user reporting an inflated version cannot make the update fail on every device of the rule. An application that already has a rule gets the new devices; in the user scope its version is raised only up to what two devices reach, it is brought down to that when it was above it (a rule started from one device's report), and it stays as it is when no second device reports the application; the confirmation says so. Two devices of the same person can still back a version. At most **20 applications** per push and **2000 devices** per application; the page says so before sending.

**An application that already has an active rule** for the same scope gets its devices added to that rule instead of a second Intune application. When the version reported is higher than the rule's, the rule's target is raised too: its description and its detection and requirement scripts are changed in Intune, without uploading anything again.

### How an update is installed

Each rule is a Win32 application in Intune named *Update - \<winget Id\> (\<scope\>)*, publisher *IntuneAppFastDeploy*, whose content is a small script (`Update-WingetPackage.ps1`, its settings embedded as data):

- **Assigned as Required** to a security group made for the rule in Microsoft Entra ID, *IntuneAppFastDeploy update - \<winget Id\> (\<scope\>)*, with notifications hidden. Members are added in batches of 20. Intune can take up to an hour to take a new member into account, and a device acts at its next check-in.
- **Runs as** SYSTEM for the device scope, as the signed-in user for the user scope.
- **Requirement**: the script asks winget whether the package is installed (`winget list --id <Id> --exact`). Where it is not, the device is *not applicable* and nothing runs. When winget cannot answer, the device stays applicable, so that a passing failure never counts it as done.
- **Install**: `winget upgrade --id <Id> --exact --scope <scope> --source winget --silent`, package and source agreements accepted, no interaction, stopped after 30 minutes. winget's answer becomes the code Intune reads: up to date or not applicable → success, once `winget list` confirms the installed version is the target or later (winget also answers "not applicable" when a newer version exists but none of its installers fits the device, for instance a manifest that only declares the user scope: nothing was installed, so failure, with the reason in the log); restart needed → *soft reboot* (3010); restart started → *hard reboot* (1641); application in use, another installation running, or time-out → *retry* (1618, Intune tries again later); anything else → failure.
- **Detection**: the update is installed when winget lists a version equal to or higher than the target.
- **Uninstall** does nothing (`cmd.exe /c exit 0`): removing an update would not bring the old version back.
- A user-scope script that finds itself running as SYSTEM refuses to act: winget would update SYSTEM's own profile, not the user's.
- As for the collection, winget is only taken from its installation folder, never from the `PATH`, and as SYSTEM it is always started with a `PATH` limited to what it needs (see [What you need](#what-you-need-1)) and a `TEMP` of its own for each run, a new folder only SYSTEM and the administrators can open, removed afterwards: the installers it downloads never sit in `C:\Windows\Temp`.

On a device, the script writes `IAFD-Update-<id>.log` (the winget Id in lower case, other characters than letters and digits as `-`, for example `IAFD-Update-google-chrome.log`) in the Intune Management Extension log folder (`C:\ProgramData\Microsoft\IntuneManagementExtension\Logs`, retrieved by *Collect diagnostics*) when it runs as SYSTEM, and in the user's temp folder in the user scope; never in `C:\Windows\Temp`. As SYSTEM, nothing is logged when an account other than SYSTEM, the administrators or TrustedInstaller owns that folder or can add files to it, or when the log is a link. The log starts afresh past 1 MB.

### Following and ending an update rule

Under the list, **Active update rules** lists the rules (application, winget Id, scope, target version, devices, created when and by whom), and **Ended update rules** the history, newest first (at most 200), with **How** each one ended. The **Rule** column of an application links to its active rule.

The page of a rule shows its winget Id, scope, target version, the devices in the rule, when it was created and when it was last extended (devices added or target raised; the 30 days count from then), its device group and the devices it is **waiting for**, then the **result on each device** as Intune reports it: *Updated*, *Not applicable*, *Failed* (with Intune's error code), *Pending*, *Not reported yet* (a device of the rule Intune lists nothing for yet) or *Unknown*, with the user and the last contact. A link opens the application in the Intune portal.

<img src="docs/screenshots/en/27-update-rule.png" alt="Page of the Google Chrome update rule: winget Id, scope, target version, devices, device group and the devices still awaited, then the result on each device: failed with its error code, pending, updated, not applicable and not reported yet" width="780">

**End now** (after an inline question) deletes the Intune application and the device group: devices that have not installed the update yet will not get it. It needs the group permissions, since the group is deleted.

A rule also ends by itself, checked at the first administrator sign-in once 24 hours have passed since the last completed check (or from **Run now** on the [Automations](#automations) tab), with that administrator's delegated rights (as for [one-off removals](#one-off-rules-end-themselves)):

- **Every device updated**: every device stored in the rule is *Updated* or *Not applicable*;
- **Expired after 30 days**: 30 days after the rule was created or last extended (devices added or target raised), whichever is later; the history says how many devices were still pending. Expiry does not depend on Intune's report being readable, but it does need an administrator to sign in, and the rule to still be in `config/updates.json`: until then the application stays in Intune and keeps targeting its devices;
- **Application deleted in Intune**: Intune answers that the application does not exist, and a second read confirms it.

A rule whose report cannot be read is kept until the next check. A refusal (403) stops that day's check, which is tried again at the next sign-in. A rule with a device group is left for an administrator who can delete groups. A rule extended by a push while it is being judged is kept and judged again next time. If Intune refuses to delete the application, the rule stays and its assignment is put back. A group Entra ID refuses to delete is noted in the history (*delete it by hand*). The container log gets one INFO line per automatic end.

The rules and their history are kept in `config/updates.json`. They are written so that a later version can read them back from Intune (settings in the detection script, a description starting with *Update rule by IntuneAppFastDeploy*, the group found by its mail nickname `iafd-update-…`), but this version does not: an instance with an empty `config` folder does not see the rules another one made, which then end only by hand in the Intune portal.

### What you need

- **Remediations licence.** Detection scripts that run on a schedule need Windows Enterprise or Education E3/E5 (or equivalent) licences, on the Intune side and for the devices, as in the portal.
- **App Installer with winget on the devices**, version **1.4.3132 or later** (the first release with `--disable-interactivity`). Older versions are reported as *winget is too old*. As SYSTEM, winget is only taken from `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*`, never from the `PATH`, and it is started in its own folder with a `PATH` that holds only the VCLibs framework it needs (`Microsoft.VCLibs.140.00.UWPDesktop_*`, taken from the same place), its own folder, `System32` and `Windows`: no DLL can come from a folder a user can write to. The user scope uses the winget of the user's own App Installer.
- **Permissions**: the section needs `DeviceManagementScripts.Read.All` and `DeviceManagementManagedDevices.Read.All` (see [Detection and remediation scripts](#detection-and-remediation-scripts) and [Device inventory](#device-inventory)); setting up the collection needs `DeviceManagementScripts.ReadWrite.All`; pushing updates and ending a rule need `Group.ReadWrite.All` and `Device.Read.All` (see [Picking devices one by one](#picking-devices-one-by-one)). Without the read permissions, the winget sub-tab is **Locked** and says what to grant; the tab still opens, on the [Windows sub-tab](#the-windows-sub-tab), when that one's permissions are granted. With the read permissions only, the winget sub-tab opens without the set-up button and without the boxes to push.

### What to know

- **Latest version only**, from the `winget` source: packages of the Microsoft Store (`msstore`) are not listed, nor are versions other than the latest.
- **One day behind.** The devices report once a day, and a device answers at its next check-in: what you see can be up to a day or two old.
- **About 2000 characters per device.** Intune keeps about 2048 characters of a script's output, so the line is kept to 2000 in ASCII: names are dropped first, then entries from the end of the list (sorted by Id). The page says when a list was cut (*Devices with a cut list*). A run may call winget up to three times (version, list, and an export when an Id is cut by winget's table), each with a limit of 300 seconds.
- **What winget's table lets through.** The table is read whatever the display language of the device. A row whose installed version contains spaces is read by column position, but on rows holding a character beyond basic Latin and the common European letters (from U+1100 on: Chinese, Japanese and Korean, but also curly quotes, dashes or ™) it can only be skipped, and is counted in *Entries skipped*. Packages winget lists only as *needing explicit targeting* can appear when they are the only ones on the device.
- **The user scope reflects the last user who ran the script on that device**, not everyone who has a profile there. It runs in the context of the signed-in user.
- Everything the devices write is shown as text; the server validates every winget Id and version and takes the scope from the account the script runs as, never from its output.
- **Pushing runs community installers as SYSTEM.** What runs is the installer the winget community repository lists for that package, on every device of the rule; the tool checks nothing in it. Push to a few devices first.
- **An update reaches only the devices that reported it**, at their next check-in once they are in the group: allow a day for the devices to report, and a few hours for Intune to act.
- **winget can be slow.** A requirement or detection run starts winget twice (version, then list), each stopped after 120 seconds; an installation is stopped after 30 minutes and tried again later by Intune.

## The Windows sub-tab

The **Updates** tab has three sub-tabs: **Applications (winget)** (above), **Windows** and [**Windows versions**](#the-windows-versions-sub-tab). The **Windows** sub-tab keeps a Windows 11 compliance policy up to date: it holds the **minimum build** each Windows 11 version must run, and the tool raises it after each monthly security update, so that a device left behind on Windows updates shows as **non-compliant** in Intune, much as WSUS used to show it.

<img src="docs/screenshots/en/28-windows-build.png" alt="Windows sub-tab of Updates: the policy still to create, the Windows 11 versions with current and proposed minimum build, release and devices below, then the settings" width="780">

### How the minimum is chosen

For each Windows 11 version you allow (for example 24H2 and 25H2), the tool reads the quality update catalog of Intune and keeps the newest **monthly security** release published at least **N days** ago (14 by default). The build of that release is the proposed minimum: a device on an older build of the version is *below*. Non-security releases and out-of-band releases are ignored. The table shows, per version, the current minimum of the policy, the proposed one (with the release's KB and date), the number of devices on the version and how many are below; **Show devices** lists them (name, user, OS version, last sync). Devices on a Windows 11 version that is not allowed, and devices that do not report their OS version, are counted apart; a device that reports a build without its revision is compared on the build only and counted as *without revision*.

### The settings

- **Mode**: *manual* (you apply the proposal) or *automatic* (see below).
- **Delay (days)**: how long after its release an update becomes the minimum.
- **Grace period (days)**: days before a non-compliant device is marked so; used when the policy is created.
- **Allowed versions**: by default the Windows 11 versions released in the last 90 days that run on your devices; tick or untick them. A version with no release in the catalog keeps its current range. Only a version the catalog lists, a Windows 11 version the tool knows (21H2 to 25H2) or one already allowed can be saved; the catalog is read (when the page has not loaded it) only for a version that is neither of the last two, so saving the other settings never needs it.

Settings changes and every change to the policy are kept in a history shown at the bottom of the page (`config/windowsbuild.json`, 200 entries).

### The policy

**Create the policy** makes the compliance policy *IntuneAppFastDeploy - Windows 11 minimum build* with one build range per allowed version. It is created **without any assignment**: no device is concerned until you assign it, from the same panel, to groups of devices or users. Assign it to a **pilot group** first and look at who becomes non-compliant before widening it. A policy that already carries the tool's marker in its description (`[iafd:windows-build]`) is found again and used, so an instance with an empty `config` folder does not create a second one.

**Check Conditional Access first**: if a Conditional Access policy requires compliant devices, a device that falls out of compliance loses access to company resources. The page repeats this warning next to the policy.

The tool only changes the build ranges of the policy it created. If the marker is removed from its description, the page says so (*Marker missing*) and the tool writes nothing to it until the marker is put back. Since a write replaces every range of the policy, the tool also refuses to change the ranges (by hand or automatically) while one of them cannot be sent back as it is, for instance a version that is not a version number: correct it in the Intune portal.

### Applying the proposal by hand

**Apply the proposal** first shows a **preview**: the range of each version before and after (a **decrease** is marked as such), the ranges that would be removed, and the Windows 11 devices that would be **left without a range** (on a version you unticked or one the catalog does not list) and so become non-compliant. Confirming applies exactly what was previewed: if the policy or the proposal changed in the meantime, the page says so and shows the new preview instead. An apply that would leave the policy with no range at all is refused. One range is written per allowed version; ranges added by hand in the portal are replaced (the history keeps the ranges before).

### Automatic mode

In **automatic** mode the tool raises the ranges of the policy by itself, once a day, with nobody pressing a button.

- **When**: at the first sign-in of an administrator whose token holds the permissions of the sub-tab (`DeviceManagementConfiguration.ReadWrite.All` and the device inventory one), then at the first sign-in once 24 hours have passed since the last completed check. The check runs in the background: the sign-in does not wait for it. Nothing happens while nobody signs in (the daily time of the [Automations](#automations) tab acts on nothing in Intune, and no token is kept). In manual mode nothing is read.
- **What it does**: it reads the catalog, the policy and the device inventory (which decides the default versions), and raises every range the policy already has when the proposed minimum of its version is higher. Two ranges of one build that are raised to the same release become one range (same coverage); no range is otherwise removed. That is one change of the policy. The history gets a line marked *automatic* that names the account whose sign-in started the check, with the ranges before and after, the account that last chose the mode, the delay or the allowed versions (*settings chosen by*), and how many devices of the raised versions are now below the new minimum (also written to the container log). There is no preview and no cap: assign the policy to a pilot group first, and use the delay and the grace period to give devices time.
- **What it never does**: lower a range, add a first range for a version, remove a range, touch a policy that does not carry the marker (`[iafd:windows-build]`), or create the policy. The first range of a version is always written by a manual apply (**Create the policy** writes them). Switching to automatic applies nothing at once: the next check does.
- **What it says about what it leaves**: each allowed version whose range is left as it is (no range yet, proposal lower than the range, no release old enough) gets an INFO line in the container log.
- **If it fails**: a Graph error or an expired session ends the check without counting it; the next sign-in tries again, and the container log says why (HTTP status and Graph code, never a token).

### What you need

- The permission `DeviceManagementConfiguration.ReadWrite.All` (it reads the catalog and writes the policy; the read variant alone does not allow applying) and the one of the [device inventory](#device-inventory), which gives the counts per version. Without them the sub-tab is **Locked** and says what to grant; the **Updates** tab opens as soon as one of its three sub-tabs can be used.
- Devices that report their OS version to Intune. The fleet is assumed to run Windows 11 only; a build of 22000 or more is read as Windows 11. A device that is not on Windows 11 (Windows 10, for example) and that the policy targets is non-compliant: the page counts those devices in a note under the versions.

<img src="docs/screenshots/en/29-windows-build-apply.png" alt="Windows sub-tab after creating the policy, assigning a pilot group, a shorter delay and one version left out: the preview of the apply lists the raise of the minimum build, the range that would be removed and the seven Windows 11 devices that would be left without a range" width="780">

## The Windows versions sub-tab

The **Windows versions** sub-tab of **Updates** answers one question: **which PCs are behind on Windows, and why?** It lists every Windows device Intune manages, with the Windows version it runs, the monthly security update it has reached, how far behind it is, whom to contact, and a link to the device in the Intune portal. It only **reads**: to force an update, open the device from its name and use **Sync** or **Restart** there; the tool sends nothing to a device and no message to a user.

<img src="docs/screenshots/en/30-windows-versions.png" alt="Windows versions sub-tab of Updates: a summary per Windows version with the end of support, then the list of PCs, the most behind first, with user, build, patch level, releases behind, exploited vulnerabilities missing, last sync and state" width="780">

### What the list shows

- **By version**: for each version found in the inventory (Windows 11 25H2, 24H2, 23H2, Windows 10, *Version not reported*, then *Windows Server*), the number of devices, how many are up to date, behind, cannot be told, or out of support, and the **end of support** of the version when Intune's catalog gives one (*Passed* once it is behind us).
- **Devices**, one row each, **most behind first**: the device name (a link to its page in the Intune portal, opened in a new tab), the primary user (name and email address, what you need to contact them), the Windows version and the build (`osVersion`), the **patch level** (the newest monthly security update the device has reached, as its month and KB), **Behind** (how many monthly security updates published at least N days ago it lacks, and the month of the oldest one missing), **Missing fixes**, the last Intune sync as an age in days, and the **state**. **Details** opens, per device, the Windows edition, the version reported to Intune, the exploited vulnerabilities (CVE numbers) it lacks and, when the script below is deployed, what the device reported.
- **Missing fixes** looks at every security update the device lacks, **including out-of-band ones and those published less than N days ago**: it shows **Exploited** when one of them fixes a vulnerability Microsoft marks as exploited, and the highest severity among them (Low, Moderate, Important, Critical), both from the catalog. A PC missing the fix for an exploited vulnerability published three days ago is flagged though it is not yet counted as behind.
- Lists of more than 200 devices show 200 at a time (**Show more**).

### How behind is decided

A device is **behind** when a monthly security update of its Windows version was published at least **N days** ago and its build is below it. N is the **delay of the Windows sub-tab** (setting *Delay (days)*, 14 by default): both sub-tabs use the same delay, but the Windows sub-tab compares the build alone, so they can differ on hotpatched PCs, Windows 10 and servers; the page repeats the value in use. The **patch level** is the newest monthly security release of the catalog that the device's build has reached. A device on a later non-security or out-of-band revision keeps the patch level of the security release below it.

The states, in the order the list sorts them (worst first):

1. **Out of support**: the end of support of its version has passed. Sync or Restart will not fix it, it needs a feature update; it ranks above every other state whatever its patch level.
2. **Behind**: as above; among them, the most updates missing first. A PC older than the oldest release the catalog holds for its build misses every release it lists: it is shown behind by **at least** that many (*at least 3*, with the reason *older than the catalog*), and ranks before a PC missing exactly as many.
3. **Cannot tell**: the tool does not know, and says why: *no version reported*, *build without revision* (`osVersion` carries no revision), *catalog not read*, *build not in the catalog*, *older than the catalog* (older than every release the catalog holds, none of them older than the delay yet), or *revision not in the catalog: probably a hotpatch*. A PC is never called up to date when the tool cannot know.
4. **Up to date**.

Two flags are independent of the state: **Not syncing** (no Intune sync for more than 7 days, or never: a PC that no longer syncs cannot be updated, it is off, lost or off the network) and **Exploited** (above). **Restart pending** comes from the script below.

Windows 10 devices appear in their own group (*Windows 10 22H2*): they are exactly the PCs to find. Their patch level is read the same way when the catalog lists Windows 10 revisions, otherwise they are *Cannot tell*.

### Hotpatch

Intune turns hotpatch on by default for eligible devices (Windows 11 Enterprise 24H2 or later, with virtualization-based security running). In eight months of twelve they install the security update **without a restart**, and the revision they report may not be the one of the month's cumulative update in the catalog. The tool handles both cases:

- a revision the catalog lists is read as above, whether it comes from a hotpatch or from a cumulative update;
- a revision the catalog does not list is **never called behind on its build alone**. When the device's **Windows Update status** report (below) is about that exact build and revision, says the last update installed was that build, gives the month that update's title starts with (`LastUpdateMonth`: `2026-11` for "2026-11 Security Hotpatch Update…"), and does not say hotpatch is off, the report decides: the patch level is the monthly security release of that build published in that month (the earlier one, should the catalog list two), and every security release published after it is missing. The date of the install plays no part: a PC off over Patch Tuesday installs last month's update in this one. Otherwise (no month, a report from an older copy of the script, or no release of that month in the catalog) the device is **Cannot tell**, with the reason *revision not in the catalog: probably a hotpatch*;
- devices known to be on hotpatch carry a **Hotpatch** badge.

The page folds a note, **Where to check hotpatch**, with the places to look, using the names of the Intune admin center: the tenant default (**Tenant administration → Windows Autopatch → Tenant management**, tab **Tenant settings**), the quality update policies, which win over that default (**Devices → Windows updates**, tab **Quality updates**), Intune's own **Hotpatch quality updates report** (**Reports → Windows Autopatch → Windows quality updates**), the device itself (**Settings → Windows Update → Advanced options → Configured update policies**) and the per-device detail from the script.

### End of support

The date is the one of **Intune's update catalog**, one per Windows version (`endOfSupportDate` of the feature updates); the tool carries no table of its own: if the catalog gives no date, none is shown. Microsoft's dates differ by edition: Windows 11 24H2 Home and Pro ended in October 2026, Enterprise and Education end in October 2027. The page says so next to the dates, and each device's details give its **edition** to tell them apart.

### Windows Server

Windows Server 2025 shares build 26100 with Windows 11 24H2, and the catalog's dates are not a server's own. A device whose edition says it is a server (`skuFamily`) is listed in its own group, **Windows Server**, outside the PC counts of the Windows versions, and is **never given a user to contact**, unless its build is one the tool knows for PCs (a Windows 11 version, or a Windows 10 or 11 build of the catalog) and not one Windows Server ships with (14393, 16299, 17134, 17763, 18362, 18363, 19041, 19042, 20348, 20349, 25398, 26100): such a device stays with the PCs. A server on a build the tool does not know (a newer Windows Server), or whose version cannot be read, stays a server.

### The script columns

A pending restart, the state and start type of the Windows Update service, the result of the last cumulative update attempt, the last KB installed, its month and the days since, the date of the report, whether the hotpatch policy is set and whether virtualization-based security is running come from the **Windows Update status** model of the Scripts tab (see [Creating a script](#creating-a-script)). To get them:

1. In **Scripts → New script**, start from the **Windows Update status** model and assign it to your PCs, a pilot group first; a device appears after it has run the script, which can take a day.
2. Nothing else to configure: the sub-tab finds the deployed script **by its content**, whatever it was renamed to. If several copies exist, their reports are merged and the newest report of each device wins. A report older than 3 days is marked *not recent*, with its date.

Reading the scripts needs the Scripts permission (see below); without it, or while no device has reported, the columns are left out and the page says what to grant or deploy. The list itself does not depend on the script.

### Following up

- **Portal link**: the device name opens its page in the Intune portal, where **Sync** and **Restart** are.
- **Filters**: Windows version, state (out of support, behind, cannot tell, up to date), a text search on device and user, and the boxes *Exploited vulnerability missing*, *Restart pending* and *Not syncing*.
- **Copy email addresses** copies the addresses of the devices shown (after the filters), each once, separated by semicolons so they can be pasted into the To field of a message; if the browser refuses the clipboard, the addresses are shown in a box to copy from.
- **Export CSV** saves the rows shown (after the filters), in the language of the page, one column each for: device, user, email, Windows version (as the list names it: *Windows 11 24H2*, *Windows Server*, *Version not reported*), build, version reported to Intune, state, reason, patch month and patch KB, releases behind, oldest missing, exploited CVEs, severity, end of support, last sync, not syncing, hotpatch, virtualization-based security, reboot pending, Windows Update service status and start type, last result, last KB, month of the last update, days since the last update, report date, edition and portal link. States, reasons, severities and Yes/No are written as the page shows them; dates and months stay as `2026-11-20T10:00:00Z` and `2026-11`. The separator follows the language, as in the Scripts export (`;` in French, `,` in English). An export takes at most 100,000 devices: filter the list when it shows more. Cells that start with `=`, `+`, `-`, `@`, a tab or a carriage return are prefixed with `'`, so that a device or user name cannot run as a formula in a spreadsheet.
- The catalog, the inventory and the reports are read from Intune and kept a few minutes (the catalog and the inventory are shared with the **Windows** sub-tab); **Reload** reads them again.

### What you need

- The permission `DeviceManagementConfiguration.Read.All` (the update catalog; the `ReadWrite` variant counts too) and the one of the [device inventory](#device-inventory). Nothing here writes: an administrator with read rights only can open the page. Without them the sub-tab is **Locked** and says what to grant.
- For the script columns: `DeviceManagementScripts.Read.All` (see [Detection and remediation scripts](#detection-and-remediation-scripts)); without it the rest of the page works.
- Devices that report their OS version to Intune. The primary user's name and email address and the Windows edition are read from the managed devices (`userDisplayName`, `emailAddress`, `skuFamily`).

## winget applications

Two sub-tabs of **Updates** deploy packages of the winget community catalog as Intune applications, without an installer to download: winget installs them on each device.

- **winget catalog**: search a name, a publisher or an Id (every word must match), pick the edition and the language (chosen from the [preferred languages](#automated-applications)), say for whom it installs (the whole device, as SYSTEM, or the signed-in user), and choose the pilot and production groups as for any new application. **Deploy** creates a Win32 application named *winget - \<name\> (\<Id\>)*, publisher *IntuneAppFastDeploy*, whose script runs `winget install --id <Id> --exact --source winget --silent` (with `--locale` when a language is set) and checks with `winget list` that the version it must reach is there. Its uninstall runs `winget uninstall`.
- **Deployed winget apps**: the winget applications of the tool in Intune, found by the marker `[iafd:winget-app]` that opens their description (their settings are in their detection script, so another instance finds them too), with the version they require and the latest the catalog has. **Move to the latest version** makes that version the one devices must reach.
- **The automation *Winget applications up to date*** (on the [Automations](#automations) page) does the same for every one of them at the first sign-in of the day, or with **Run now**. No package is sent again: the detection script and the version change, and devices that have an older one run the install again, which upgrades it.
- **Keep up to date**, on each row, leaves an application out of that automation (its Id is kept in `config/automations.json`): it stays at the version it requires until you move it yourself.
- **In the device inventory**, a *winget* badge next to a software means the catalog has a package of the same name (compared without version and architecture, so `7-Zip 24.09 (x64)` is `7-Zip`). It is approximate: Intune does not say how software was installed. The badge opens the winget catalog on that package.
- It uses the device script of the winget update rules (the same hardening: winget from its install folder only, user scope refused as SYSTEM, a log in the Intune log folder), `Install-WingetPackage.ps1`.

<img src="docs/screenshots/en/35-winget-catalog.png" alt="winget catalog: VLC found, its scope and groups chosen before Deploy" width="780">

<img src="docs/screenshots/en/36-winget-apps.png" alt="Deployed winget apps: VLC with the version it requires and the latest in the catalog" width="780">

## Automations

The **Automations** tab lists what the tool does on its own. Today that is the three daily checks: ending the [removals](#following-and-ending-a-removal) that are done, ending the [winget update rules](#following-and-ending-an-update-rule), and raising the [minimum Windows build](#automatic-mode).

- **Each row** shows its state (*Done today*, *Waiting for a sign-in*, *Running*, *Off*), its last run with its result, and when it runs next. A check your account cannot run is marked **Locked**, with the permissions to grant.
- **The switch** turns an automation off or on. One that is off no longer starts at sign-in, and **Run now** refuses it. Switching first checks that Intune gives you a role (a small read of the applications), like the other local settings.
- **Run now** starts the check at once with your account, even if it already ran today, once Intune has shown it gives you a role. Two runs of one check never overlap, and one check can be started this way once every 5 minutes. The page follows the run and shows its result in the history when it ends.
- **The history** lists each run, newest first: what started it (a sign-in, **Run now**, or the daily time when the tool acts on its own), the account (or *The tool*), when, and how it ended. *Done*; *Not finished*, tried again at the next sign-in; *Permissions missing*; or *Error*. The last 200 runs are kept in `config/automations.json`.
- **The daily time** sets the time and time zone of the tool's daily pass. That pass looks at the certificates of the [mail registration](#the-mail-registration) and of the [tool's own identity](#acting-with-no-one-signed-in), to warn before they end, and checks the [automated applications](#automated-applications) for a new version: that check reads public sources only, and never Intune. It acts in Intune only for the automations given to the [tool's own identity](#acting-with-no-one-signed-in); every other check runs with the account of the first administrator who signs in each day, or with yours when you click **Run now**.
- **A check that stops on an error** can send a [notification](#notifications).

### Automated applications

An automated application follows a source (a winget package, the releases of a GitHub repository, or a fixed link of the vendor) and publishes each new version as a new version of its Intune application, to its pilot groups first.

**Creating one.** On the Automations page, **New automated application**, or on the update screen of an application, *find its source*:

1. Pick a source. In the winget catalog, type a name, a publisher or an Id: every word must match. winget lists some editions apart (Firefox, Firefox ESR, Developer Edition) and some languages apart (`Mozilla.Firefox.fr`): pick the edition, and the language is chosen from the **preferred languages** (set on the Automations page, such as `fr-FR, en-US`; an automation can have its own). Or give a GitHub repository and the pattern of its file (`*-x64.msi`), or a fixed link of the vendor.
2. **Prepare**: the tool asks the source itself for its latest version (never a link sent by the page), downloads it, checks its SHA-256 and opens the usual review screen, filled from the installer and from what the source says. A panel shows the source, the version, the download site and the signer, and what is still missing.
3. Publish it with **Follow this source** ticked. The site and the signer of this file are pinned, and what you changed from the proposal is kept for every later version.

**The page of an automated application** shows its source, its application in Intune, the version published, what is pinned, and its latest version with its state: *Up to date*, *Waiting* (too recent), *Ready to publish*, *Needs you*, *Blocked*, *In pilot* or *Error*. **Confirm** accepts another download site, a renewed certificate, or a file the source gives no SHA-256 for. **Open the latest version** opens the review of that version, to complete what is missing. It also sets the preferred languages, the days in pilot, the installs needed, the failures allowed, the age of a version and the versions published a day. **Forget** stops following the source and leaves the application in Intune as it is. On the update screen of an automated application, **Prepare its latest version** needs no link.

<img src="docs/screenshots/en/33-automated-new.png" alt="New automated application: the winget catalog searched for firefox, Firefox picked, its edition and its language chosen from the preferred languages" width="780">

<img src="docs/screenshots/en/34-automated-app.png" alt="An automated application waiting for a confirmation: its new version comes from another download site" width="780">

How it then runs:

- **Each day, at the daily time**, without a token, the tool asks the source for its latest version. A newer one is downloaded, checked and read, and its form is filled: from the installer, from what the source says (silent switches, scope, MSI product code, uninstall entry), and from the settings a person gave once. The file is then deleted.
- **The checks always apply** and no setting turns them off:
  - no older version than the one published;
  - a version is taken only once it is at least 48 hours old (24 at the least), counted from the first day the tool saw it; only a GitHub release's own date counts on its own, since a winget manifest's date is written by whoever submits it;
  - the file must have the SHA-256 the source announced; a source that gives none (a fixed link, a GitHub release without a digest) needs a person to confirm;
  - the signer pinned at the first publication must sign it: another one blocks the version, the same one with a new certificate needs a confirmation. The tool reads who signed the file but does not verify the signature itself: this check goes as far as the SHA-256 and the site go;
  - a file from another site than before needs a confirmation;
  - at most one version a day is published (three at the most).
- **At the next sign-in of an administrator**, or with **Run now** on the *Automated applications* row, a version that passed is published with that account: downloaded again (it must have the same SHA-256), its form built again against the application as it is in Intune, then published like the review screen does, as a new version that supersedes the current one, to the pilot groups. A version that misses a setting waits, and the notification says which.
- **After the pilot** (3 days by default), it goes to production when at least one device installed it and none failed. A pilot that no device reported is never taken for a success.
- Everything is kept in `config/automations.json`, beside the other automations.

The day of the last pass and the last completed check of each automation are kept in `config/automations.json`. Restarting the container therefore does not run again a check done less than 24 hours before.

If two containers are given the same `config` folder, only one runs the daily pass, through a lock file, `config/.scheduler.lock`. The other one says so on the page. Still, give each container a folder of its own: the files of `config` are not locked between two containers, and one could overwrite what the other just wrote.

<img src="docs/screenshots/en/31-automations.png" alt="Automations tab: the daily time, the three daily checks with their state, switch and Run now, and the history with one run started with Run now" width="780">

### Acting with no one signed in

By default nothing acts in Intune without a person: the publication of a new version waits for the next sign-in of an administrator. Two automations can also be run by the tool itself at the daily time: **Automated applications** (publish the new version to the pilot groups, promote it after the pilot) and **Winget applications** (raise the version a winget application keeps up with). This is optional, and off until the tenant owner sets it up.

**Think before turning it on.** The server then holds a certificate that lets it act in Intune alone. Someone who takes the container and that file can publish an application to the devices of your pilot and production groups, and an application runs as SYSTEM. Turn it on only if the server is guarded like an administrator account. An *Application* permission covers the whole tenant: do not count on Intune roles or scope tags to limit it.

What keeps it small:

- **A registration of its own**, signed in with a certificate, never a secret. The tool refuses it if its id is the one of the sign-in (`CLIENT_ID`) or of the [mail registration](#the-mail-registration).
- **Two automations only.** The checks that end removal and update rules delete applications and groups, and the Windows build policy changes the compliance of every device: they always wait for a person, whatever `config/automations.json` says.
- **It never deletes anything.** Every `DELETE` it would send to Microsoft Graph is refused before it leaves the server. The older versions of an application stay in Intune until a person publishes one: that publication then deletes, as usual, the ones its review screen listed. A publication of the tool that fails halfway leaves its unfinished application in Intune, and the server log names it: delete it from the Intune portal.
- **Switched on automation by automation**, on the Automations page, in **Who runs it**: *A signed-in person* (the default) or *Also the tool, alone*. The change needs a role in Intune, like the other switches, and the server log keeps who made it.
- **Two ways to stop it.** **Pause** on the page (any administrator with a role in Intune), and `APP_ONLY_DISABLED: "true"` in `docker-compose.yml`, which wins over the page and stops it before Entra is even asked. Read from a file (`APP_ONLY_DISABLED_FILE`), it takes effect without a restart.
- **The checks of the automated applications still apply**, and the first publication of an automated application is still a person's.
- **Each run shows** in the history as *The tool (…)*, with *Daily time* as its trigger; a publication or a promotion sends its [notification](#notifications), and a run that fails or lacks a permission sends one too. The certificate is announced 30 days before it ends, again 7 days before, and once it has ended.

At the daily time, after reading the sources, the tool runs each automation given to it, unless it is off, or already ran that day (with a person's sign-in, for example). It keeps its token in memory only, and looks at the switch in the environment and at the pause of the page before each request to Microsoft Graph: either stops a run between two requests.

**Setting it up** (the tenant owner):

1. **App registrations → New registration**, for example *IntuneAppFastDeploy automations*, this tenant only, no redirect URI. Its *Application (client) ID* goes in `APP_ONLY_CLIENT_ID`.
2. **A certificate, no secret.** As for the mail registration, create the key on the server and upload only `app-only.cer` under **Certificates & secrets → Certificates**:

   ```bash
   mkdir -p secrets
   openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes -subj "/CN=IntuneAppFastDeploy automations" -keyout app-only.key -out app-only.cer
   cat app-only.key app-only.cer > secrets/app-only.pem && rm app-only.key
   chown 1000:1000 secrets/app-only.pem && chmod 400 secrets/app-only.pem
   ```

   Mount it as a Docker secret (`secrets:` in `docker-compose.yml`) and set `APP_ONLY_CERT_FILE: /run/secrets/app-only.pem`.
3. **One permission:** **API permissions → Add a permission → Microsoft Graph → Application permissions → `DeviceManagementApps.ReadWrite.All`**, then **Grant admin consent**. Nothing else: both automations need only that one, and the tool reads the permissions its token carries, as it does for a person. A permission missing shows in the history as *Permissions missing*.
4. **Recommended:** a Conditional Access policy for workload identities that lets this registration sign in only from the address of the server (it needs the Microsoft Entra Workload ID licence), and a look now and then at its sign-ins in Entra (**Sign-in logs → Service principal sign-ins**).
5. `docker compose up -d`. The Automations page shows the identity as *Ready*, with its registration and the end of its certificate. Then choose *Also the tool, alone* on the rows you want.

### Notifications

The tool sends a message when an automation stops on an error, at most once a day for each automation and channel. It also sends one when the certificate of the [mail registration](#the-mail-registration) or of the [tool's own identity](#acting-with-no-one-signed-in) ends in 30 days or less, again 7 days before, and once it has ended. For the [automated applications](#automated-applications), it says once per version when a new one is ready, needs a person, is blocked, is published to the pilot, or goes to production. Open **Automations → Set up notifications**.

- **Four channels:** e-mail through SMTP, e-mail through Microsoft Graph, Microsoft Teams, and a webhook. Each one is set in the `environment:` of the container. The page shows it as *Configured*, or names the settings still missing. Nothing secret is kept in `config` or shown on the page. Any setting `X` below can be read from a file instead, with `X_FILE` (a Docker secret, mounted read-only).
- **On the page:** for each channel, turn it on, choose its events and, for e-mail, its recipients (20 at most). Then pick the language of the messages, save, and **Send a test**. Opening the page, saving and testing first check that Intune gives you a role, like the other settings. A channel takes one test every 30 seconds and 10 an hour. The settings and the last result of each channel are kept in `config/alerts.json`.
- **A change is never silent.** When someone saves a change to the channels, the channels that were on before get a message naming who did it. To keep the e-mails inside your organisation, list its domains in `NOTIFY_ALLOWED_DOMAINS` (for example `contoso.com,contoso.fr`): any other recipient is refused when saving and left out when sending.
- **A channel that fails** is tried again the next time the same alert comes. It never stops the other channels, nor the automation. Its error shows under it on the page and in `docker compose logs app`.

#### E-mail through SMTP

Settings: `SMTP_HOST`, `SMTP_FROM` (the sender), `SMTP_PORT` (587, or 465 with `SMTP_SECURITY: tls`), `SMTP_SECURITY` (`starttls`, the default, or `tls`), `SMTP_AUTH` (`none`, `password` or `oauth`), `SMTP_USERNAME`, `SMTP_PASSWORD`. The connection is always encrypted: a server without TLS, or whose certificate is not trusted, gets nothing.

- **A relay of your network** that accepts the address of the server: `SMTP_HOST` and `SMTP_FROM` are enough.
- **An account with a password:** add `SMTP_USERNAME` and `SMTP_PASSWORD_FILE`.
- **Office 365 without a password** (`SMTP_HOST: smtp.office365.com`, `SMTP_AUTH: oauth`): the tool gets a token for the [mail registration](#the-mail-registration) and signs in as `SMTP_USERNAME` with XOAUTH2. Microsoft is retiring passwords (Basic authentication) for SMTP in Exchange Online: prefer this.

#### E-mail through Microsoft Graph

Settings: `GRAPH_MAIL_SENDER`, the mailbox the messages leave from, and the [mail registration](#the-mail-registration). Each message is also kept in the *Sent Items* of that mailbox.

#### The mail registration

Mail from Office 365 needs no password: an Entra app registration of its own signs in with a certificate. It is **never the sign-in registration**, and it holds no Intune permission. Someone who steals its certificate can send mail from one mailbox, and nothing else. The tenant owner sets it up:

1. **App registrations → New registration**, for example *IntuneAppFastDeploy mail*, this tenant only, no redirect URI. Its *Application (client) ID* goes in `MAIL_APP_CLIENT_ID`; the tenant is `TENANT_ID`.
2. **A certificate, no secret.** Create a key and a certificate on the server, then upload `mail.cer` under **Certificates & secrets → Certificates**. The private key never leaves the server:

   ```bash
   mkdir -p secrets
   openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes -subj "/CN=IntuneAppFastDeploy mail" -keyout mail.key -out mail.cer
   cat mail.key mail.cer > secrets/mail.pem && rm mail.key
   chown 1000:1000 secrets/mail.pem && chmod 400 secrets/mail.pem
   ```

   Mount it as a Docker secret (`secrets:` in `docker-compose.yml`) and set `MAIL_APP_CERT_FILE: /run/secrets/mail.pem`. The file holds the private key, without a passphrase, and its certificate. Without Swarm, Docker mounts the file as it is on the host, with its owner and mode: give it to the `user:` of `docker-compose.yml`, readable by that user only. The tool warns 30 days before the certificate ends.
3. **The narrowest permission**, for the channel you use:
   - **SMTP:** **API permissions → Add a permission → APIs my organization uses → Office 365 Exchange Online → Application permissions → `SMTP.SendAsApp`**, then **Grant admin consent**. In Exchange Online PowerShell, register the application and give it the one mailbox. SMTP AUTH must also be allowed on that mailbox:

     ```powershell
     New-ServicePrincipal -AppId <client id> -ObjectId <object id of the enterprise application>
     Add-MailboxPermission -Identity intune-tools@contoso.com -User <object id of the enterprise application> -AccessRights FullAccess -AutoMapping $false
     Set-CASMailbox -Identity intune-tools@contoso.com -SmtpClientAuthenticationDisabled $false
     ```

   - **Graph:** do **not** grant Microsoft Graph `Mail.Send` in Entra. As an *Application* permission it sends as every mailbox of the tenant. Grant it in Exchange instead, with [RBAC for Applications](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), limited to one mailbox:

     ```powershell
     New-ServicePrincipal -AppId <client id> -ObjectId <object id of the enterprise application> -DisplayName "IntuneAppFastDeploy mail"
     New-ManagementScope -Name "IntuneAppFastDeploy mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'intune-tools@contoso.com'"
     New-ManagementRoleAssignment -App <client id> -Role "Application Mail.Send" -CustomResourceScope "IntuneAppFastDeploy mailbox"
     Test-ServicePrincipalAuthorization -Identity <client id> -Resource intune-tools@contoso.com
     ```

   Take the *object id* from **Enterprise applications**, not from **App registrations**. Then check:
   - the registration holds no other permission. With `Mail.Read`, IMAP, POP or EWS added, the *FullAccess* above would let it read the whole mailbox;
   - **API permissions** shows no Microsoft Graph `Mail.Send`: a consent left in Entra adds to the Exchange scope and lets it send as every mailbox;
   - `Test-ServicePrincipalAuthorization` against another mailbox answers that the access is refused. A change of the scope can take a while to apply.

   Limiting the sender does not limit who the mails go to: `NOTIFY_ALLOWED_DOMAINS`, or a mail flow rule in Exchange, does that.

#### Microsoft Teams

In Teams, open the **⋯** menu of a channel → **Workflows**, and pick the template *Send webhook alerts to a channel*. Put the URL it gives in a file and set `TEAMS_WORKFLOW_URL_FILE`: its `sig=` part lets anyone post in that channel. Each message is an Adaptive Card, with a button that opens the tool. Office 365 connectors are retired and are not supported.

#### Webhook

`NOTIFY_WEBHOOK_URL`, HTTPS only, receives a `POST` of JSON for each message:

```json
{"id": "3f1c…", "event": "failed", "automation": "removal_sweep", "key": "2026-12-03",
 "subject": "IntuneAppFastDeploy: End finished removals stopped on an error",
 "text": "…", "link": "https://iafd.contoso.com/#/removals",
 "at": "2026-12-03T06:41:00Z", "test": false, "values": {"automation": "…", "time": "…", "who": "…"}}
```

`event` is `failed`, `cert_expiring`, `settings_changed` or `test`. With `NOTIFY_WEBHOOK_SECRET`, the header `X-IAFD-Signature` is `sha256=` followed by the HMAC-SHA256 of `<X-IAFD-Timestamp>.<body>` with that secret. Check it, refuse a timestamp older than 5 minutes, and keep the `id` of the messages already taken to refuse one sent again. Only the body is signed: read the event from it, not from the `X-IAFD-Event` header.

```python
expected = (
    "sha256=" + hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
)
valid = hmac.compare_digest(expected, signature) and abs(time.time() - int(timestamp)) < 300
```

Webhooks and Teams messages never follow a redirect, and reach public addresses only, like downloads. To reach a receiver on your own network, an n8n for example, list its network in `NOTIFY_ALLOWED_NETWORKS` (CIDR, comma-separated).

<img src="docs/screenshots/en/32-notifications.png" alt="Notifications page: SMTP configured through a relay with one recipient, Microsoft Graph not configured with the settings it lacks, Teams and the webhook configured" width="780">

## Running on a server with HTTPS

By default the tool answers in plain HTTP, on `localhost` only, and Caddy is neither downloaded nor started. Away from `localhost`, Microsoft sign-in requires HTTPS in the browser. Two ways to get it, both optional:

- the `https` profile, which starts a small web server (Caddy) in front of the tool: the steps below;
- [a reverse proxy you already have](#behind-a-reverse-proxy-you-already-have), which serves HTTPS to the browsers and reaches the tool in HTTP.

1. In `docker-compose.yml`, set the address in the `app` service and the name and certificate in the `https` service:

   ```yaml
   PUBLIC_URL: "https://intune-deploy.example.com"
   ```

   ```yaml
   SITE_ADDRESS: "intune-deploy.example.com"
   TLS: "internal"
   ```

   `TLS` chooses the certificate:

   | `TLS:` | Certificate | Requirements |
   |---|---|---|
   | `"internal"` | Signed by Caddy's own certificate authority, created and renewed automatically | None. Browsers show a warning until that authority is trusted on the PC (see below). |
   | `"/certs/cert.pem /certs/key.pem"` | Your own certificate | Put the certificate (with its chain) and the private key in a `certs` folder next to `docker-compose.yml`, under these names. |
   | `"you@example.com"` | Let's Encrypt, renewed automatically | `SITE_ADDRESS` must be a public DNS name pointing to the server, and ports 80 and 443 must be reachable from the Internet. |

2. In the Entra app registration (**Authentication → Mobile and desktop applications → Add URI**), add:

   ```
   https://intune-deploy.example.com/auth/callback
   ```

3. Start with the profile:

   ```bash
   docker compose --profile https up -d
   ```

4. Open `https://intune-deploy.example.com`.

**Trusting Caddy's certificate authority.** With `TLS: "internal"` the certificate is not self-signed: at its first start Caddy creates its own certificate authority, signs the site's certificate with it, and renews that certificate on its own. The root certificate of the authority is written to `config/caddy/caddy/pki/authorities/local/root.crt`. Import it as a *Trusted Root Certification Authority* on the PCs of the administrators who use the tool (with Intune: a *Trusted certificate* configuration profile assigned to their group) and the warning disappears.

- Deploy it to those PCs only, not to every device. The private key of the authority, `root.key`, sits next to it on the server, and a PC that trusts the authority accepts a certificate made with that key for any site.
- Keep the `config/caddy` folder and back it up with the rest of `config`. If it is lost, Caddy creates a new authority at its next start, and the new root certificate has to be deployed again.

**Do not expose the tool to the Internet unless you have to.** It lets signed-in administrators push software to every device. Let's Encrypt needs the server to be reachable from the Internet; on an internal network prefer your own certificate or Caddy's authority (`internal`).

No other file is needed: the configuration of the HTTPS front door is inside `docker-compose.yml`.

### Behind a reverse proxy you already have

If your organisation already has a reverse proxy (IIS, nginx, HAProxy, F5…), it can publish the tool instead of Caddy: the `app` service speaks plain HTTP on port 8080, and the `https` profile is not needed.

1. If the proxy runs on another machine, publish the port on the address of the Docker server instead of `127.0.0.1`, and allow it in the firewall **from the proxy's address only**. Otherwise anyone on the network can reach the tool in plain HTTP, around the proxy. Docker opens a published port ahead of `ufw` and `firewalld`: put that rule in the `DOCKER-USER` chain (see [HTTPS and the network](#https-and-the-network)).

   ```yaml
   ports:
     - "10.0.0.12:8080:8080"   # address of the Docker server
   ```

   A proxy on the Docker server itself keeps `127.0.0.1:8080:8080`.

2. Set `PUBLIC_URL` to the address the proxy serves, for example `https://intune-deploy.example.com`, and add `https://intune-deploy.example.com/auth/callback` to the Entra app registration as in step 2 above. The tool builds its redirect URI and makes its session cookie `Secure` from `PUBLIC_URL` alone: it needs nothing else from the proxy.
3. Point the proxy to `http://10.0.0.12:8080`. Let it accept request bodies up to `MAX_DOWNLOAD_MB` (8192 MB by default) for installers sent with **choose a file** (`client_max_body_size` on nginx, `maxAllowedContentLength` on IIS), with timeouts of several minutes for large files.
4. Optional: set `FORWARDED_ALLOW_IPS` to the proxy's address to log the real address of each visitor.

Between the proxy and the Docker server the traffic is plain HTTP, session cookie included. Keep that leg on a network you trust; otherwise keep Caddy with your own certificate behind the proxy, so the traffic stays encrypted up to the server.

## Who can sign in

Only accounts of your tenant can sign in, and Intune enforces each person's own rights. Restrict it to the people who manage Intune, in this order:

1. **In Microsoft Entra ID (required for real protection).** Open **Enterprise applications → IntuneAppFastDeploy → Properties**, set **Assignment required?** to **Yes**, then under **Users and groups** add a group that holds only your Intune administrators. Without this, anyone in the tenant can get a token for this client ID, with the permissions consented on it, using their own script instead of the tool: the tool cannot stop that.
2. **In the tool, as a second list.** Set `ALLOWED_USERS: "first@example.com,second@example.com"` in `docker-compose.yml`. It only guards the interface of the tool, not the app registration.

Without access to the applications of Intune, someone who signs in gets nothing downloaded, analysed or packaged: before an analysis, and before handing back a `.intunewin`, the tool reads one application of Intune with their rights.

Sessions live in the memory of the container: restarting it signs everyone out.

## Who can change the automations

Some changes are only stored by the tool, then carried out later with no one watching: by the next administrator who signs in, or by the [tool's own identity](#acting-with-no-one-signed-in). The read of Intune that proves a role does not show that the role may publish, so these changes need a **write proof**:

- the daily time, languages and switches of the **Automations** page, running an automation as the tool, pausing or resuming the tool;
- changing, confirming or forgetting an [automated application](#automated-applications);
- leaving a winget application out of the daily update, or putting it back;
- the settings of the [Windows sub-tab](#the-windows-sub-tab);
- the pilot and production groups saved for an application;
- the [notification](#notifications) channels, events and recipients.

**The supported way today is `AUTOMATION_ADMINS`**, the list of the people who may make these changes. Write each person as their Entra **object ID** (Entra ID → Users → the person → *Object ID*): it never changes. A sign-in name (UPN) is accepted too, but it can be renamed, and a new account can later be given an old name: prefer the object ID.

The tool checks, in this order:

1. **The person holds an Intune role** (the read of Intune above).
2. **`AUTOMATION_ADMINS` is set:** the person must be in it.
3. **`DeviceManagementRBAC.Read.All` is granted:** the tool also reads the Intune permissions of the person's roles and requires every action of what is changed: `Microsoft.Intune_MobileApps_Read`, `_Create`, `_Update` and `_Assign` for applications, the automations and the notifications, the same four on `Microsoft.Intune_DeviceCompliancePolices` for the Windows sub-tab. An action the role takes away counts as missing. With the list set, both checks apply. This check is used when the permission is granted, but it is **not yet verified on a real tenant**: if it refuses real administrators, remove the permission and set `AUTOMATION_ADMINS`.
4. **Neither the list nor the permission:** the change is refused, and the message says to set one or the other. This is deliberate: without either, the tool cannot tell a read-only role from one that publishes and assigns, and it refuses rather than guesses. Everything else keeps working, reads included.

A write proof is kept two minutes per session, a read proof ten.

**What keeps the read proof only**, because Intune itself judges each request, made with the person's own token:

- preparing the review of an automated application (`win32_start`): it only reads, and the publication that follows is sent with the person's token;
- **Advanced settings** of an application (`save_advanced`): a PATCH Intune accepts or refuses;
- **Run now** on the Automations page: the run uses the caller's own token;
- deploying a winget application, or moving it to the latest version: created or changed in Intune with the person's token;
- creating a removal, changing it or its targets: each one writes the removal application in Intune with the person's token.

Reading the automated applications and the removal and update rules needs an Intune role too. A sign-in starts the daily automations only when the person holds an Intune role, checked in the automation's own thread so that the sign-in never waits. If Intune refuses one item during a run (an application, a rule), that item waits for the next sign-in, the others go on, and the day is not counted as done; an automated application keeps its state.

## Securing your installation

The tool lets whoever signs in run programs as SYSTEM on the devices of your organization: install it like an administration tool, not like a convenience. The points below are in the order you meet them while installing. Those marked **(required)** should not be skipped.

### Microsoft Entra ID

- **Assignment required (required).** See [Who can sign in](#who-can-sign-in).
- **Only the permissions you use (required).** `DeviceManagementApps.ReadWrite.All` already lets the signed-in person run any program as SYSTEM on every device. Add an optional permission only for a section you use. `Group.ReadWrite.All` can change any group of the tenant (Conditional Access exclusions, groups that hold Azure roles): avoid it if existing groups are enough. `DeviceManagementScripts.ReadWrite.All` lets the signed-in person run any PowerShell script as SYSTEM on the devices it targets: grant `DeviceManagementScripts.Read.All` instead if you only read results. `DeviceManagementConfiguration.ReadWrite.All`, needed by the Windows sub-tab, is the broadest optional grant: it lets the signed-in person change any configuration or compliance policy of the tenant. `DeviceManagementManagedDevices.PrivilegedOperations.All`, needed by an older version, is no longer used: remove it. After any change, click **Grant admin consent** again and sign in to the tool again.
- **Delegated permissions only, no secret.** The sign-in registration must show only *Delegated* permissions, never *Application* ones, and **Certificates & secrets** must stay empty. A secret with application permissions would give the whole tenant to whoever reads it, with no sign-in and no MFA.
- **The mail registration, only if you send notifications by mail**, is a registration of its own, with a certificate and only `SMTP.SendAsApp` or `Mail.Send` limited to one mailbox ([how](#the-mail-registration)). Never give it an Intune permission, never use the sign-in registration for it.
- **The tool's own identity, only if the automations must act with no one signed in**, is a third registration, with a certificate and only `DeviceManagementApps.ReadWrite.All` as an *Application* permission ([how, and what it exposes](#acting-with-no-one-signed-in)). Limit where it signs in from with Conditional Access for workload identities, and leave it unset if a sign-in each day is enough.
- **No public client flows.** Under **Authentication → Advanced settings**, keep **Allow public client flows** set to **No**: it blocks the device code flow, often used for phishing, with this client ID.
- **One app registration for this tool alone**, with a redirect URI that is exactly `<PUBLIC_URL>/auth/callback`. Remove the redirect URIs you no longer use.
- **Conditional Access.** Create a policy for your Intune administrators that targets this application (and, while you are at it, the Intune admin center): phishing-resistant MFA (*Require authentication strength*), a compliant device, and a short sign-in frequency (8 to 12 hours, like `SESSION_HOURS`). Turn it on in *Report-only* mode first, check you do not lock yourself out, then turn it on.
- **Optional, recommended.** Make the *Intune Administrator* role eligible rather than permanent with Privileged Identity Management (Entra ID P2). In Intune, **Tenant administration → Multi Admin Approval** can require a second administrator to approve each app or script: one stolen session is then not enough to reach the devices. Publications made from the tool would then wait for that approval too.

### The machine and Docker

- **A machine for this, or one few people share.** Whoever has Docker rights on it can read the memory of the container, where the tokens of the signed-in administrators live. On Linux the `docker` group is as good as root: put only yourself in it.
- Keep the system and Docker up to date, with the firewall on and no other service exposed.
- **On a cloud VM**, also block the container's access to the metadata service `169.254.169.254` in the network rules. The tool already refuses download links to it (see `DOWNLOAD_ALLOWED_NETWORKS`), this is a second barrier.

### The `docker-compose.yml`

- **Keep** what it already sets: `ports: "127.0.0.1:8080:8080"` (reachable from this machine only), `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true` (nothing in the container can be changed while it runs, except `/config` and the `tmp` volume), the limits `mem_limit`, `pids_limit` and `ulimits`, and `user:` set to your own user, never `0:0`.
- **`ALLOWED_USERS`**: fill it in, as a second list after the Entra assignment.
- **`AUTOMATION_ADMINS` (required to change the automations)**: the object IDs of the few people who may change them ([why](#who-can-change-the-automations)). Sign-in names work too, but can be renamed.
- **`SESSION_HOURS`**: 8 to 12, not more.
- **`DOWNLOAD_ALLOWED_NETWORKS`**: leave it empty, unless you have a software share; then list only its own network, not all of `10.0.0.0/8`.
- **`CLIENT_SECRET`**: leave it empty.
- **Notification secrets and the certificate of the tool's own identity** (SMTP password, certificate of the mail registration, Teams Workflows URL, webhook URL and secret, `app-only.pem`): put them in files mounted as Docker secrets (`X_FILE`), readable by the `user:` of the container only, rather than in `docker-compose.yml`. The Teams and webhook URLs are credentials too.
- **`MAX_DOWNLOAD_MB`**: lower it if your installers are small (for example `2048`).
- **The image**: `latest` follows the security fixes, each time the maintainer has tried a new image and promoted it. For an installation that only changes when you decide, pin its digest (`ghcr.io/jclayssen/intuneappfastdeploy@sha256:…`) and move it forward yourself.

### HTTPS and the network

- As soon as anyone else uses the tool, start the [HTTPS front door](#running-on-a-server-with-https) and set `PUBLIC_URL` to `https://…`: this is also what makes the session cookie `Secure`.
- **Certificate**: your own (internal PKI) in `./certs`, or Let's Encrypt if a public DNS name is wanted. With `internal`, install Caddy's root certificate on the administrators' machines; otherwise people learn to click through certificate warnings.
- Open ports 443 and 80 only from the network of the administrators, never the whole network. Never open port 8080, except to a [reverse proxy on another machine](#behind-a-reverse-proxy-you-already-have), from its address only.
- **Docker goes around the firewall of the machine.** A published port is opened by Docker's own rules, which pass before those of `ufw` or `firewalld`: a rule there that closes 80 or 443 does not apply to the `https` service, which listens on every address of the server (`"80:80"`, `"443:443"`). Do one or both:
  - publish the ports on one address only, the one the administrators reach: `"10.0.0.12:443:443"` and `"10.0.0.12:80:80"` in the `https` service;
  - filter by source in the `DOCKER-USER` chain, which Docker keeps for your own rules and goes through first. With Docker's default iptables rules, for example, to let only the administrators' network `10.0.20.0/24` open a connection to the ports published on `eth0`:

    ```bash
    sudo iptables -I DOCKER-USER -i eth0 -p tcp -m conntrack --ctstate NEW -m multiport --dports 80,443 ! -s 10.0.20.0/24 -j DROP
    ```

    Only new connections are matched, so the answers to the tool's own requests (Microsoft Graph, downloads) still come in. Like any iptables rule, it is lost at restart unless saved (`netfilter-persistent save` on Debian and Ubuntu). Docker's [Packet filtering and firewalls](https://docs.docker.com/engine/network/packet-filtering-firewalls/) explains it, and what to do with `ufw`, `firewalld` or nftables.
- Behind Caddy, set `FORWARDED_ALLOW_IPS: "172.16.0.0/12"` (the Docker network) if you want the real address of each visitor in the log. Never `*`.
- **Never on the Internet.** For remote access, use a VPN or Microsoft Entra application proxy, with the Conditional Access policy above.

### The `config` folder

It holds `rollout.json` (the groups each application goes to), `removals.json`, `updates.json`, `windowsbuild.json`, `automations.json`, `alerts.json` (who gets the notifications) and above all `protected.txt`, the software that must never be removed. Whoever can write in it can lift a protection, change the groups that get an application, or switch the Windows build policy to automatic mode with a 0-day delay (`windowsbuild.json`). When the [tool's own identity](#acting-with-no-one-signed-in) is set up, it can also hand it an automated application (`automations.json`), or lift its pause: `APP_ONLY_DISABLED` in the environment is out of its reach. On Linux:

```bash
chown 1000:1000 config config/*.* && chmod 700 config && chmod 600 config/*.*
```

Not `chown -R`: with the HTTPS front door, `config/caddy` must stay with root. Caddy runs as root but without the right to read other people's files, and stops when that folder is given to another user.

Add your critical software to `protected.txt` (antivirus or EDR, VPN client, management agents), and back the folder up: it holds the state of your deployments. Nothing in it is secret, except `config/caddy` with `TLS: "internal"`: it holds the private key of Caddy's certificate authority.

### Using it

- Sign in only from an administration workstation (a dedicated one if you can, a compliant one at least).
- Before publishing, **compare the SHA-256 fingerprint** shown on the review screen with the one the vendor publishes: the tool publishes what it is given, and a tampered installer would run as SYSTEM everywhere.
- Start every new version with the **pilot** groups, not *Production directly*.

### Keeping watch

- Update regularly (see [Keeping the tool up to date](#keeping-the-tool-up-to-date)): each new image carries the security fixes of its base system merged until then.
- Look at `docker compose logs app` now and then, and at the **Intune and Entra audit logs**: new applications, assignments, changes to groups. Every action of the tool appears there under the name of the person who made it, or of the registration of the [tool's own identity](#acting-with-no-one-signed-in) when it acted alone.
- Restarting the container signs everyone out and drops every token. It is meant to: do it if you suspect a problem.

## Keeping the tool up to date

On the machine that runs the tool, one command fetches the latest image and restarts:

```bash
docker compose pull && docker compose up -d
```

You can schedule it (Windows Task Scheduler, cron) if you want it to happen without you.

How new images are produced, for whoever maintains the repository (or a fork):

- Dependencies are declared as minimum versions in `pyproject.toml`. The exact versions that passed the tests are recorded in `uv.lock`, a generated file nobody edits by hand.
- **[Renovate](https://github.com/apps/renovate)** (a free bot, installed on the repository in one click) opens a pull request when a dependency, the base image or a GitHub Action has a new version (once it has been out for 7 days, so a broken or withdrawn release is not proposed), when a base image of the `Dockerfile` (pinned to a digest) is rebuilt with security patches, and a weekly one that refreshes `uv.lock`. A dependency with a known security flaw gets a pull request immediately, labelled `security`. **Renovate never merges**: someone reviews the pull request, sees that the tests are green, and merges it.
- Each merge into `main` publishes a new image under the tag `edge`, not `latest`. Someone tries it (`docker compose -f docker-compose.yml -f docker-compose.edge.yml pull`, then `up -d` with the same two files), then starts the **Promote image to latest** workflow from the Actions tab: it puts `latest` on that very image, without rebuilding it. Until then, `docker compose pull` keeps giving the last image that was promoted. The base images are pinned to a digest, so a rebuilt base image reaches the image through those Renovate pull requests, after the tests. The Debian security updates already published are also applied when the image is built (`apt-get upgrade`), as they come out before the base image is rebuilt with them; the image is rebuilt from scratch every Monday, which picks up the ones published since.
- Each published image carries, in the registry, its build provenance (the commit, each build step, the digest of each base image) and the list of the packages it contains (SBOM). To read them: `docker buildx imagetools inspect ghcr.io/jclayssen/intuneappfastdeploy:latest --format '{{ json .Provenance }}'` (or `.SBOM`). They are not signed.
- **CodeQL** scans the tool's own code on each change.
- The **Security scans** workflow adds free scanners, on each change and every Monday: zizmor (mistakes in the workflow files), Semgrep (risky code patterns), gitleaks (a secret committed at any time in the history), OSV-Scanner (a dependency in `uv.lock` with a known flaw) and Grype (a package of the image with a known flaw that a newer version fixes). Their results go to **Security → Code scanning**, which only the maintainers see; none of them blocks a pull request.
- The HTTPS front door uses the official `caddy:2-alpine` image, which follows Caddy 2.x: each new release reaches the servers with `docker compose pull`, without a pull request. The **HTTPS front door** workflow starts `docker-compose.yml` with the `https` profile on each pull request and every Monday, and goes through Caddy to the tool (certificate from Caddy's authority, HSTS header, redirect from HTTP): a Caddy release that breaks it shows there.

Renovate's security pull requests rely on GitHub's **Dependabot alerts**, which are on for this repository. A fork has to turn them on in **Settings → Code security**.

What still needs a person: merging the pull requests, looking at one whose tests fail, trying the `edge` image and promoting it to `latest`, and running the update command on the server.

## Settings reference

All settings go in the `environment:` section of the `app` service in `docker-compose.yml`. Run `docker compose up -d` after a change.

| Setting | Default | Meaning |
|---|---|---|
| `TENANT_ID` | — | Directory (tenant) ID. Required. |
| `CLIENT_ID` | — | Application (client) ID. Required. |
| `PUBLIC_URL` | `http://localhost:8080` | Address typed in the browser. The redirect URI is `PUBLIC_URL` + `/auth/callback`. |
| `DEFAULT_LANGUAGE` | `en` | Language used when the browser's language is not available. |
| *(optional sections)* | — | No setting: each section follows the permissions granted on the app registration. See [step 1](#step-1--create-the-app-registration-in-microsoft-entra-id). The settings `ENABLE_GROUP_PICKER`, `ENABLE_DEVICE_INVENTORY`, `ENABLE_REMEDIATIONS` and `ENABLE_DEVICE_GROUPS` of earlier versions are ignored: delete them. The removal on one device, on demand, is gone: `DeviceManagementManagedDevices.PrivilegedOperations.All` can be removed from the app registration (`DeviceManagementScripts.*` now opens the [Scripts](#detection-and-remediation-scripts) tab). |
| `ALLOWED_USERS` | empty | Comma-separated sign-in names allowed to use the tool. Empty: anyone in the tenant. |
| `AUTOMATION_ADMINS` | empty | Who may [change the automations](#who-can-change-the-automations), the notifications and what they carry out later, separated by commas: Entra object IDs (recommended: they never change) or sign-in names (they can be renamed). Empty: only `DeviceManagementRBAC.Read.All`, not yet verified on a real tenant, can allow it; without that permission, no one can. |
| `MAX_DOWNLOAD_MB` | `8192` | Largest installer accepted. A file sent from the computer that goes past it is refused while it arrives, before it fills the temporary folder, and only from a signed-in session; any other request body is limited to 1 MB. Whatever this value, each person can have at most 3 downloads or publications at a time (a fourth replaces the oldest one waiting on its review screen), the server runs at most `MAX_BUSY_JOBS` at a time for everyone together, a download is stopped after 4 hours (checked as its bytes arrive, so a server sending a byte now and then is stopped too), at most 2 files sent from a computer are received at a time, each only if the disk has room for its announced size, and each download books four times the size of its installer on the disk (the file, the encrypted package for Intune, and either a second package being built, its zip and its encrypted copy, or the `.intunewin` handed out for a download): it is refused, or stopped, when what is free minus what the other jobs booked would leave less than 1 GB; the space is checked again before each **Download the .intunewin**. A download or publication is kept 6 hours after it last did something or was last looked at, and at most 24 hours once it is no longer running, then its files are deleted. The MSI tables read during the analysis are also capped, and an MSI is read in a process of its own, stopped past 2 minutes (and, on Linux, 1 GB of memory): a crafted package stops that process, not the tool. `docker-compose.yml` also limits the container to 2 GB of memory, 512 processes and 4096 open files (`mem_limit`, `pids_limit`, `ulimits`). |
| `DOWNLOAD_ALLOWED_NETWORKS` | *(empty)* | Private networks a download link may reach, as CIDR separated by commas (for example `10.0.5.0/24`). By default the server only downloads from public addresses: a link, or a redirect, to a private, local or cloud metadata address (`169.254.169.254`) is refused, so the tool cannot be used to reach what only the server can reach. List a network here only for a software share. Proxies set in the environment are not used for downloads. |
| `MAX_BUSY_JOBS` | `8` | Downloads and publications the server runs at once, all people together. A new one beyond it is refused with a message asking to try again in a few minutes. Raise it only if the server has the disk, memory and bandwidth for it. |
| `SESSION_HOURS` | `12` | Hours before a new sign-in is required. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Addresses whose `X-Forwarded-For` and `X-Forwarded-Proto` headers are believed (comma-separated, CIDR allowed). Only the access log uses them. Behind the HTTPS front door, set the address of its network (for example `172.16.0.0/12`) to log the real address of each visitor; never `*` when the port can be reached by others. |
| `CLIENT_SECRET` | empty | Only for a registration of type *Web* with a secret. |
| `AUTHORITY_HOST` / `GRAPH_URL` | Microsoft public cloud | For national clouds. |
| `SMTP_HOST`, `SMTP_FROM`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_AUTH`, `SMTP_USERNAME`, `SMTP_PASSWORD` | empty | [Notifications by e-mail through SMTP](#e-mail-through-smtp). `SMTP_PORT` is 587, or 465 with `SMTP_SECURITY: tls`. |
| `MAIL_APP_CLIENT_ID`, `MAIL_APP_CERT_FILE` | empty | The [mail registration](#the-mail-registration), for mail from Office 365 without a password. |
| `APP_ONLY_CLIENT_ID`, `APP_ONLY_CERT_FILE` | empty | The [tool's own identity](#acting-with-no-one-signed-in), to act with no one signed in. Off when empty. |
| `APP_ONLY_DISABLED` | empty | `true` cuts the tool's own identity at once, whatever the Automations page says. |
| `GRAPH_MAIL_SENDER` | empty | Mailbox of the [notifications by e-mail through Microsoft Graph](#e-mail-through-microsoft-graph). |
| `TEAMS_WORKFLOW_URL` | empty | URL of the [Teams Workflows](#microsoft-teams) flow that posts the notifications. |
| `NOTIFY_WEBHOOK_URL`, `NOTIFY_WEBHOOK_SECRET` | empty | [Webhook](#webhook) of the notifications, HTTPS only, and the key of its signature. |
| `NOTIFY_ALLOWED_NETWORKS` | *(empty)* | Private networks a notification webhook or Teams URL may reach, as CIDR separated by commas. |
| `NOTIFY_ALLOWED_DOMAINS` | *(empty: any)* | Mail domains notifications may go to, separated by commas. |
| `X_FILE` | — | Any setting `X` of the notifications and of the tool's own identity can be read from a file instead (a Docker secret). |

Outside `environment:`, three other lines of `docker-compose.yml` can be adapted: `user:` (owner of the `config` folder on Linux), `ports:` (local port; if you change it, change `PUBLIC_URL` and the redirect URI too), and `SITE_ADDRESS` / `TLS` in the `https` service.

## Privacy and security

- **No telemetry.** The tool contacts only Microsoft (sign-in, Microsoft Graph, the Azure storage Intune designates for the upload), the download links you give it, the notification channels you set, and for [automated applications](#automated-applications) their sources: the winget catalog (`cdn.winget.microsoft.com`), its manifests on `raw.githubusercontent.com`, the GitHub API (`api.github.com`) and the vendors' sites they point to.
- **Nothing about your tenant leaves your machine or is stored in this repository.** Your identifiers live in your own copy of `docker-compose.yml`, and your groups in your `config` folder.
- **No password or secret is stored by the tool.** Sign-in uses the authorization code flow with PKCE; tokens stay in memory. The credentials of the notifications and the certificate of the [tool's own identity](#acting-with-no-one-signed-in), when you set them, are read from the environment or a Docker secret each time they are used: never written to `config`, to the log or to the page, which only says *configured* or *not configured*.
- **The server's log holds no sign-in data.** Each request is logged with its method, path and response status, never with its query string: the authorization code and the account identifiers Microsoft sends back at sign-in are not written to `docker compose logs`.
- **Delegated rights by default.** Every action is done as the signed-in person and appears under their name in the Intune audit logs. The one exception is optional and off until set up: the [tool's own identity](#acting-with-no-one-signed-in), which publishes and promotes automated applications and raises winget applications with no one signed in, under its own name, and never deletes anything.
- **Installers are downloaded by the server**, from public addresses only: a link or a redirect to a private, local or cloud metadata address is refused unless its network is listed in `DOWNLOAD_ALLOWED_NETWORKS`, including an IPv6 address that carries such an IPv4 (mapped, IPv4-compatible, NAT64 `64:ff9b::/96`, 6to4). Keep access limited to administrators all the same.
- The container runs as an unprivileged user with all Linux capabilities dropped.

To report a security problem, see the [security policy](SECURITY.md): use the repository's **Security → Report a vulnerability** page rather than a public issue.

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| *Configuration needed* at startup | `TENANT_ID` or `CLIENT_ID` is empty in `docker-compose.yml`. Fill them in and run `docker compose up -d` again. |
| `AADSTS50011` (redirect URI mismatch) | The address in the browser and `PUBLIC_URL` must match a redirect URI of the registration exactly, including `http`/`https` and the port. |
| `AADSTS7000218` (client secret required) | The redirect URI was added under the *Web* platform. Move it to **Mobile and desktop applications**, or set `CLIENT_SECRET`. |
| `AADSTS65001` (consent required) | Admin consent was not granted (step 1, point 8). |
| *Sign-in refused: the Entra app registration does not grant the permission DeviceManagementApps.ReadWrite.All* | The permission of step 1, point 7 is missing or its consent was not granted. Add it, grant admin consent, sign in again. |
| A tab or a part marked **Locked** | The app registration does not grant the permissions of that section. Open it to see which ones, grant them in Entra, then sign out and sign in again. Nothing is to be changed on the server. |
| *Microsoft sign-in cannot be reached* | Wrong `TENANT_ID`, or the container has no Internet access. |
| *Your account does not have the rights for this action in Intune* | The signed-in person needs the Intune Administrator or Application Manager role. |
| *The link does not return an MSI or EXE file* | The link leads to a web page or needs a sign-in. Download the file yourself and use **choose a file**. |
| *Intune refused the request* | The detail after the dash is Intune's own message. Use **Download the .intunewin** to upload by hand, and please open an issue with that detail. |
| *The config folder cannot be written* (red notice, Linux) | Docker created the folder as root. Give it to the user of the `user:` line: `sudo chown 1000:1000 config` (not `-R`, see the next line). |
| The HTTPS front door restarts in a loop, `docker compose logs https` shows `permission denied` under `/data/caddy` (Linux) | `config/caddy` was given to another user, for example by a `chown -R` on `config`. Give it back to root: `sudo chown -R root:root config/caddy`. |
| `docker compose up` cannot pull the image | Check the Internet access of the machine and that `ghcr.io` is not blocked by a proxy or firewall. |
| The application stays "not ready" in Intune | Intune processes the package for a few minutes after the upload. |

Logs:

```bash
docker compose logs -f app
```

## Limits

- Windows Win32 applications only (not Microsoft Store, macOS or mobile apps).
- Software removal depends on each program having a silent uninstall; see [Removing software from the devices](#removing-software-from-the-devices).
- One setup file per application (the tool adds its own scripts next to it when you choose to remove an older version first). An installer that needs several files next to it must be wrapped into a single EXE or MSI first.
- The uninstall command and the detection rule of an EXE cannot be guessed from the file: you enter them once, then they are copied at each update.
- Detection rules based on a script are copied as they are.
- Requirement rules (script, file, registry), dependencies and return codes are not edited by the tool: an update copies the existing ones. See [Advanced settings](#advanced-settings) for what can be set.
- The oldest version is deleted from Intune when a third one is published (unless you untick the box).

## Technologies used

The tool is a small web application in a Docker container. Each piece was chosen so that it runs on any machine with Docker, needs no Windows server, and depends on as few third-party components as possible.

### The application

| Technology | What it does here | Why this one |
|---|---|---|
| [Python](https://www.python.org/) 3.12 or later (3.15 in the image, and for the tests: `.python-version`) | The whole server | The libraries that read MSI and EXE files and build the `.intunewin` exist in Python and run on Linux: no Windows machine is needed to package an application. |
| [FastAPI](https://fastapi.tiangolo.com/) and [Uvicorn](https://www.uvicorn.org/) | The HTTP API, and serving the files of the interface | A small, widely used web framework where each route declares what it accepts; Uvicorn is the server that runs it. |
| [python-multipart](https://github.com/Kludex/python-multipart) | Receiving an installer sent with **choose a file** | What FastAPI uses to read a file upload. |
| [httpx](https://www.python-httpx.org/) | Every call to Microsoft Graph, the upload to the Azure storage Intune designates, the download of installers, the Teams and webhook notifications | Explicit timeouts, and streamed downloads: a large installer is written to disk as it arrives instead of being held in memory. |
| [MSAL for Python](https://learn.microsoft.com/en-us/entra/msal/python/) | Microsoft sign-in (authorization code flow with PKCE); the tokens of the mail registration and of the tool's own identity, signed with their certificates | Microsoft's own library for Entra ID: sign-in, tokens and their renewal are not written by hand. |
| [olefile](https://github.com/decalage2/olefile) | Reading an MSI | An MSI is an OLE compound file. olefile reads its `Property` table (name, version, product code, upgrade code) without `msiexec`, which only exists on Windows. |
| [pefile](https://github.com/erocarrera/pefile) | Reading an EXE | Reads the version information of a Windows executable and finds the marks left by Inno Setup, NSIS, WiX Burn, InstallShield, Advanced Installer or Squirrel, so the silent switch can be proposed. |
| [cryptography](https://cryptography.io/) | Building the `.intunewin`; reading who signed an installer, and the certificates of the mail registration and of the tool's own identity and when they end | The package is encrypted with AES-256-CBC and signed with HMAC-SHA256, as Intune expects. This replaces Microsoft's *IntuneWinAppUtil*, which only runs on Windows. |
| [PyYAML](https://pyyaml.org/) | Reading the manifests of the winget catalog | The [winget-pkgs](https://github.com/microsoft/winget-pkgs) manifests are YAML files. Only its safe loader is used, with aliases refused and each file capped at 1 MiB. |
| SQLite (in Python) | Searching the winget catalog | The catalog is published as a SQLite database (`source2.msix`); it is opened read only. |
| [tzdata](https://github.com/python/tzdata) | Time zones of the Automations tab | Windows has no time-zone database of its own, and a slim container image may not carry one. |
| [Microsoft Graph](https://learn.microsoft.com/en-us/graph/overview), beta endpoint | Everything the tool reads or changes in Intune and Entra ID | The only API of Intune. The beta endpoint is the one the Intune admin center itself uses, and some resources the tool needs, such as detection and remediation scripts, exist only there. Each call is checked against its reference page (see [Microsoft Graph reference](#microsoft-graph-reference)). |
| HTML, CSS and JavaScript, with no framework | The interface | No build step and no npm package: the browser runs the files of `src/iafd/static/` as they are. Nothing to compile, fewer third-party dependencies, and a strict Content Security Policy (`default-src 'self'`), since nothing is loaded from anywhere else. |
| JSON files | The texts of the interface (`src/iafd/locales/`) and the local state (`config/`) | Readable, and backed up like any other file, with no database to install. A language is one file. |
| Windows PowerShell 5.1 | The scripts Intune runs on the devices (removals, script models) | The version present on every Windows 10 and 11 device: nothing to install on the devices. |

### Packaging and running

| Technology | What it does here | Why this one |
|---|---|---|
| [Docker](https://www.docker.com/) and Docker Compose | Running the tool | One `docker-compose.yml` file is the whole installation, the same on Windows, macOS and Linux. The container runs as an unprivileged user with every Linux capability dropped. |
| `python:3.15-slim` | Base of the image | A small official Debian image: fewer packages, so fewer flaws to patch. |
| [GitHub Container Registry](https://docs.github.com/packages/working-with-a-github-packages-registry/working-with-the-container-registry) (`ghcr.io`) | Hosting the published image | Next to the code, free for a public repository, and `docker compose pull` fetches it without an account. |
| [Caddy](https://caddyserver.com/) (`caddy:2-alpine`), optional | The [HTTPS front door](#running-on-a-server-with-https) | Gets and renews its certificates by itself (its own authority, or Let's Encrypt) from a configuration of a few lines, written inside `docker-compose.yml`. Neither downloaded nor started without the `https` profile. |

### Development and quality

| Technology | What it does here | Why this one |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | Installing the dependencies, locally and in the image | Fast, and it records the exact tested version of every dependency in `uv.lock`: the image installs exactly what passed the tests (`uv sync --frozen`). |
| [Ruff](https://docs.astral.sh/ruff/) | Lint and formatting of the Python code | One fast tool instead of several; it also applies the security rules of Bandit (`S`). |
| [pytest](https://docs.pytest.org/) | Python tests | With an Intune simulated in memory (`tests/fake_intune.py`): the tests and the demo run without a tenant. |
| [Pester](https://pester.dev/) and [PSScriptAnalyzer](https://github.com/PowerShell/PSScriptAnalyzer) | Tests of the device scripts | They run on a real Windows in CI, under Windows PowerShell 5.1, against fake software and real installers: scripts that run as SYSTEM on the devices are tested where they run. |
| [Playwright](https://playwright.dev/) (Node.js) | The screenshots of this README | Taken from the demo, which starts from the same data every time: the pictures can be made again after any change to a screen. |
| [GitHub Actions](https://docs.github.com/actions) | Tests, image build, publication | Each pull request is tested, and its image is built and started; each merge into `main`, and every Monday, publishes the image. |
| [CodeQL](https://codeql.github.com/), [Semgrep](https://semgrep.dev/), [gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [Grype](https://github.com/anchore/grype), [zizmor](https://docs.zizmor.sh/) | Security scans | Free scanners, each for a different risk: the code (CodeQL, Semgrep), secrets committed at any time (gitleaks), dependencies with a known flaw (OSV-Scanner), the packages of the published image (Grype), the workflow files (zizmor). |
| [Renovate](https://docs.renovatebot.com/) | Keeping dependencies up to date | Opens a pull request for each new version of a dependency, of the base image or of an Action, at once for a security fix. It never merges: a person reviews each one. |

## Development

Requirements: [uv](https://docs.astral.sh/uv/). `.python-version` names the Python of the image (3.15): `uv sync` uses it, and downloads it when it is not installed, so the tests run on the version the image ships. Renovate moves that file and the base image of the `Dockerfile` in the same pull request.

```bash
uv sync
```

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run ruff format .
```

Build and run the image from your checkout instead of the published one:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Run the interface against a simulated Intune, without sign-in (development only):

```bash
uv run python -m tests.demo
```

It listens on port 8080. When that port is taken (by the tool itself, for instance), set `PORT` to another one and give the address to the screenshot script: `PORT=8090 uv run python -m tests.demo`, then `node docs/screenshots/make.js en http://localhost:8090`.

The demo stands for an app registration that grants every optional permission but the search of groups by name. `GROUP_PICKER=true uv run python -m tests.demo` grants that one too, with a few simulated groups to find; `LOCKED=true uv run python -m tests.demo` grants none, to see every optional section locked.

Layout:

| Path | Role |
|---|---|
| `src/iafd/download.py`, `msi.py`, `exe.py`, `analyze.py` | Fetch an installer and read its metadata |
| `src/iafd/intunewin.py` | Build (and unpack) `.intunewin` packages |
| `src/iafd/appmodel.py` | Build the Microsoft Graph payloads (pure functions) |
| `src/iafd/graph.py`, `publish.py`, `publishflow.py` | Microsoft Graph calls, the publishing workflows, and the publication of an installer from its analysis, shared by the pages and the automations |
| `src/iafd/inventory.py` | Grouping, search and paging of the device inventory |
| `src/iafd/removal.py`, `protected.py`, `scripts/Remove-Software.ps1` | Removal rules, the protected list and the script that runs on the devices |
| `src/iafd/removalsweep.py`, `removalsync.py` | The daily check that ends finished one-off removal rules; the rules read back from Intune by an instance that does not have them |
| `src/iafd/auth.py`, `web.py`, `jobs.py`, `store.py` | Sign-in, HTTP API, background tasks, local configuration |
| `src/iafd/accesslog.py` | Access log of the server, without query strings |
| `src/iafd/scriptoutput.py`, `healthscripts.py`, `scripttemplates.py`, `scriptsweb.py`, `csvexport.py`, `scripts/detections/*.ps1`, `static/scripts.js` | Scripts tab: reading the outputs, Graph payloads, the models and their routes; the CSV files, shared with the Windows versions sub-tab |
| `src/iafd/winget.py`, `updatesweb.py`, `static/updates.js`, `scripts/winget/Winget-Common.ps1`, `scripts/detections/Get-WingetUpdates.ps1` | Updates tab: winget Ids and versions, the collectors and what they report, the page |
| `src/iafd/updaterule.py`, `updatepush.py`, `updatesweep.py`, `updaterulesweb.py`, `scripts/Update-WingetPackage.ps1`, `static/updaterules.js` | Pushing winget updates: the rule and its Intune application, the push, the daily end and expiry, their routes, the rule pages |
| `src/iafd/wingetapp.py`, `scripts/Install-WingetPackage.ps1`, `scripts/winget/Winget-Package.ps1` | The script that installs, detects and removes one winget package on the devices (the page that uses it comes later), and the functions it shares with the update script |
| `src/iafd/devicegroups.py`, `dailycheck.py` | Device groups of removal and update rules; the once-a-day check at sign-in |
| `src/iafd/automations.py`, `automationstore.py`, `scheduler.py`, `actor.py`, `automationsweb.py`, `static/automations.js` | Automations tab: the registry of automations, `config/automations.json`, the daily timer, the routes, the page |
| `src/iafd/alerts.py`, `alertchannels.py`, `envsecrets.py`, `alertsweb.py`, `static/alerts.js` | Notifications: events, settings in `config/alerts.json` and what was already sent; the SMTP, Graph mail, Teams and webhook channels and the mail registration; secrets read from the environment; the routes, the page |
| `src/iafd/windowsbuild.py`, `windowsbuildflow.py`, `windowsbuildweb.py`, `windowsbuildcheck.py`, `static/windowsbuild.js`, `static/windowsbuildparts.js` | Windows sub-tab: the thresholds from the catalog, the policy, the fleet view, the routes, the daily automatic raise, the page |
| `src/iafd/windowsversions.py`, `windowsversionsweb.py`, `static/windowsversions.js`, `static/windowsversionsparts.js` | Windows versions sub-tab: the catalog and the devices read for every Windows version, patch level, state and flags, the Windows Update status reports, the routes and the CSV export, the page |
| `src/iafd/static/`, `src/iafd/locales/` | Interface and its texts |

Regenerate the README screenshots after an interface change (needs Node.js and Playwright; restart the demo before each language so it starts from the same data):

```bash
node docs/screenshots/make.js en
```

```bash
node docs/screenshots/make.js fr
```

### Microsoft Graph reference

The tool uses the beta endpoint of Microsoft Graph. Pages the code was checked against: [win32LobAppPowerShellScriptRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobapppowershellscriptrule?view=graph-rest-beta), [mobileAppInstallStatus](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappinstallstatus?view=graph-rest-beta), [detectedApp](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-detectedapp?view=graph-rest-beta), [win32LobApp](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobapp?view=graph-rest-beta), [win32LobAppFileSystemRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappfilesystemrule?view=graph-rest-beta), [win32LobAppRegistryRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappregistryrule?view=graph-rest-beta), [win32LobAppProductCodeRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappproductcoderule?view=graph-rest-beta), [mobileAppContentFile](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappcontentfile?view=graph-rest-beta), [commit](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappcontentfile-commit?view=graph-rest-beta), [renewUpload](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappcontentfile-renewupload?view=graph-rest-beta), [assign](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileapp-assign?view=graph-rest-beta), [win32LobAppAssignmentSettings](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappassignmentsettings?view=graph-rest-beta), [mobileAppSupersedence](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappsupersedence?view=graph-rest-beta), [updateRelationships](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileapp-updaterelationships?view=graph-rest-beta), [win32LobAppInstallExperience](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappinstallexperience?view=graph-rest-beta), [runAsAccountType](https://learn.microsoft.com/en-us/graph/api/resources/intune-shared-runasaccounttype?view=graph-rest-beta), [win32LobAppNotification](https://learn.microsoft.com/en-us/graph/api/resources/intune-shared-win32lobappnotification?view=graph-rest-beta), [update win32LobApp](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-update?view=graph-rest-beta), [delete win32LobApp](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-delete?view=graph-rest-beta), [win32LobAppRestartBehavior](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobapprestartbehavior?view=graph-rest-beta), [deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscript?view=graph-rest-beta), [list deviceHealthScripts](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-list?view=graph-rest-beta), [create deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-create?view=graph-rest-beta), [update deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-update?view=graph-rest-beta), [delete deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-delete?view=graph-rest-beta), [assign deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-assign?view=graph-rest-beta), [deviceHealthScriptAssignment](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptassignment?view=graph-rest-beta), [deviceHealthScriptRunOnceSchedule](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptrunonceschedule?view=graph-rest-beta), [deviceHealthScriptHourlySchedule](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscripthourlyschedule?view=graph-rest-beta), [deviceHealthScriptDailySchedule](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptdailyschedule?view=graph-rest-beta), [deviceHealthScriptDeviceState](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptdevicestate?view=graph-rest-beta), [deviceHealthScriptRunSummary](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptrunsummary?view=graph-rest-beta), [list group members](https://learn.microsoft.com/en-us/graph/api/group-list-members?view=graph-rest-beta), [group](https://learn.microsoft.com/en-us/graph/api/resources/group?view=graph-rest-beta), [device](https://learn.microsoft.com/en-us/graph/api/resources/device?view=graph-rest-beta), [managedDevice](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-manageddevice?view=graph-rest-beta) (also `userDisplayName`, `emailAddress` and `skuFamily`), [list win32LobApps](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-list?view=graph-rest-beta), [list mobileApps](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileapp-list?view=graph-rest-beta), [win32LobAppMsiInformation](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappmsiinformation?view=graph-rest-beta), [create win32LobApp](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-create?view=graph-rest-beta), [list mobileAppInstallStatuses](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappinstallstatus-list?view=graph-rest-beta), [create group](https://learn.microsoft.com/en-us/graph/api/group-post-groups?view=graph-rest-beta), [add members](https://learn.microsoft.com/en-us/graph/api/group-post-members?view=graph-rest-beta) (one by one, or up to 20 at once with `members@odata.bind`), [update group](https://learn.microsoft.com/en-us/graph/api/group-update?view=graph-rest-beta), [delete group](https://learn.microsoft.com/en-us/graph/api/group-delete?view=graph-rest-beta), [list windowsQualityUpdateCatalogItems](https://learn.microsoft.com/en-us/graph/api/intune-softwareupdate-windowsqualityupdatecatalogitem-list?view=graph-rest-beta), [list deviceCompliancePolicies](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-devicecompliancepolicy-list?view=graph-rest-beta) (`$top=1` and `$select=id` on this list and on `mobileApps`, see [query parameters](https://learn.microsoft.com/en-us/graph/query-parameters)), [get windows10CompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-windows10compliancepolicy-get?view=graph-rest-beta), [create windows10CompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-windows10compliancepolicy-create?view=graph-rest-beta), [update windows10CompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-windows10compliancepolicy-update?view=graph-rest-beta), [assign deviceCompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-devicecompliancepolicy-assign?view=graph-rest-beta), [list deviceCompliancePolicyAssignments](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-devicecompliancepolicyassignment-list?view=graph-rest-beta), [windowsFeatureUpdateCatalogItem](https://learn.microsoft.com/en-us/graph/api/resources/intune-softwareupdate-windowsfeatureupdatecatalogitem?view=graph-rest-beta) (`version`, `endOfSupportDate`), [windowsQualityUpdateCatalogItem](https://learn.microsoft.com/en-us/graph/api/resources/intune-softwareupdate-windowsqualityupdatecatalogitem?view=graph-rest-beta) (`cveSeverityInformation`), [getEffectivePermissions](https://learn.microsoft.com/en-us/graph/api/intune-rbac-devicemanagement-geteffectivepermissions?view=graph-rest-beta) (write proof, `scope=''`), [user: sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-beta) (notifications, with the mail registration). For mail without a password: [SMTP with OAuth](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth) and [RBAC for Applications](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac).

## Adding a language

1. Copy `src/iafd/locales/en.json` to `src/iafd/locales/<code>.json` (for example `de.json`).
2. Translate the values. Keep the keys and the `{placeholders}` unchanged, and set `_name` to the name of the language as it should appear in the menu.
3. Run `uv run pytest`: a test checks that no text is missing.

The language appears in the menu automatically.

## License

[MIT](LICENSE)
