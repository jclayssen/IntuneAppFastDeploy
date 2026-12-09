# Security Policy

**English** · [Français](#politique-de-sécurité)

IntuneAppFastDeploy lets signed-in administrators publish software to the devices of an organization. A flaw in it can have real consequences, so reports are welcome and taken seriously.

## Supported versions

The project has a single supported line: the latest image, `ghcr.io/jclayssen/intuneappfastdeploy:latest`, built from the `main` branch and given that tag once the maintainer has tried it. Fixes are published there only; there are no maintenance branches.

| Version | Supported |
| --- | --- |
| `latest` (branch `main`) | Yes |
| Any older image or commit | No — update first: `docker compose pull && docker compose up -d` |

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Report it privately through GitHub: **[Report a vulnerability](https://github.com/jclayssen/IntuneAppFastDeploy/security/advisories/new)** (repository **Security** tab → **Report a vulnerability**). Only the maintainer sees the report.

Please include:

- what an attacker can do and under which conditions (signed in or not, network position);
- the steps to reproduce, with the version shown at the bottom of the interface or the image digest;
- relevant parts of your `docker-compose.yml` — **remove your tenant ID, client ID and any secret**;
- logs if useful (`docker compose logs app`), with tenant-specific values removed.

Never include real credentials, tokens or data from your tenant in a report.

## What to expect

This project is maintained by one person, on a volunteer basis, who can be away for a few weeks at a time. There is no guaranteed response time. The aim is to:

- acknowledge a report within **30 days**;
- tell you whether it is accepted, and what is planned, within **60 days**;
- publish a fix in `latest` as soon as it is ready, then a GitHub security advisory crediting you, unless you prefer to stay anonymous.

If the report is declined (not reproducible, out of scope, or expected behaviour), you get the reason. Please keep the details private until a fix is published or 120 days have passed, whichever comes first. A silence of a few weeks means the maintainer is away, not that the report is ignored.

## Scope

In scope:

- the code of this repository and the published Docker image;
- sign-in and session handling, the HTTP API, the handling of downloaded installers;
- the removal script the tool deploys to the devices, and the list of protected software;
- the winget update collection: the detection script the tool puts on the devices and the way the server reads what the devices report;
- pushing winget updates: the update script the tool deploys to the devices, and the server-side checks of what is pushed and to which devices;
- the Windows versions list: what the server reads from Intune (catalog, devices, Windows Update status reports) and the CSV export built from it;
- the optional identity of the tool's own (app-only): what it may do with no one signed in, and how it is switched on, paused and cut;
- the build and publication workflows of this repository.

Out of scope:

- Microsoft Intune, Microsoft Graph and Microsoft Entra ID themselves — report those to [Microsoft](https://msrc.microsoft.com/);
- an installer you chose to publish being malicious: the tool publishes what it is given;
- what a signed-in Intune administrator can do with rights they already have in the Intune portal;
- deployments that ignore the recommendations below.

## How the project is kept secure

- **Dependencies**: exact versions are recorded in a lock file. [Renovate](https://github.com/apps/renovate) opens a pull request for every update, immediately for a known vulnerability. A person reviews and merges each one; nothing is merged automatically.
- **Code scanning**: CodeQL analyses the Python code, the interface and the workflows on every change and every week. zizmor, Semgrep, gitleaks, OSV-Scanner and Grype also check the workflows, the code, the whole Git history, the locked dependencies and the image; their results are visible to the maintainers only.
- **Secrets**: GitHub secret scanning and push protection are enabled on the repository.
- **Image**: built from base images pinned to a digest, with the Debian security updates already published applied at build time; Renovate opens a pull request when the base images are rebuilt, and each merge publishes a new image under the tag `edge`, with its build provenance and SBOM attached in the registry; `latest` is put on that same image, by hand, once it has been tried. It runs as an unprivileged user with all Linux capabilities dropped and, with the repository's `docker-compose.yml`, a read-only root filesystem.
- **No stored secret**: sign-in uses the authorization code flow with PKCE; tokens stay in memory, and every action is made with the rights of the signed-in person, except, when it is set up, what the tool's own identity does below.
- **The tool's own identity** (optional, off by default): it lets the daily timer publish the next version of an automated application to its pilot groups, promote it, and raise the version of a winget application, with no one signed in. It is a registration of its own, signed in with a certificate read from the environment or a Docker secret (never a client secret), refused when its id is the sign-in or mail registration's. Only those two automations may ever run as it, whatever `config/automations.json` says; each is switched to it on the Automations page by an administrator who passed the write proof below, and the change is logged. Every `DELETE` it would send to Graph is refused on the server before it leaves; older versions stay until a person publishes. `APP_ONLY_DISABLED` in the environment cuts it before Entra is asked, and the page has a pause that a damaged file reads as paused. Its token stays in memory; its permissions are read from the token's `roles`, as a person's are; its sessions exist only in the timer, never in the table a cookie can name. The guards of automated applications (age, SHA-256, signer, site, version, daily cap, first publication by a person) still apply. Holding its certificate means being able to publish to the pilot and production groups of the automated applications: see the recommendations below.
- **Notifications** (optional): their credentials (SMTP password, certificate of the mail registration, Teams Workflows and webhook URLs, webhook signing key) come only from the environment or a Docker secret, are read when used, and are never written to `config`, logged or returned by the API, which says *configured* or *not configured*. Mail from Office 365 uses a registration of its own with a certificate and no Intune permission, limited to one mailbox. Webhooks and Teams URLs must be HTTPS, are never followed through a redirect, and reach public addresses only unless `NOTIFY_ALLOWED_NETWORKS` lists a network. Text in a message is escaped for its format (no line break in an e-mail header, escaped HTML, a Teams card that never reads Markdown). Reading or changing the notification settings and sending a test need a proven Intune role; a change to the channels is announced on the channels that were on before it; `NOTIFY_ALLOWED_DOMAINS` keeps the recipients inside the organisation; tests are capped per channel (one every 30 seconds, ten an hour).
- **An Intune role is checked before local work**: the permissions consented on the app registration are the same for every user of the tenant, so the sections that write local settings or start downloads (the settings of the Windows build policy, the analysis of an installer from a link or a file, and its package) first check, with the person's own token, that they hold an Intune role, by a small read of Intune kept ten minutes per session.
- **A write role is proven before a change the automations carry out later.** Some settings are only stored, then applied by the next administrator who signs in or by the tool's own identity: the settings and switches of the automations and the pause of the tool's identity, the automated Win32 applications (change, confirm, forget), the winget exclusions, the Windows build settings, the groups saved for an application. Reading Intune does not show that a role may publish, so these changes need more: when `AUTOMATION_ADMINS` is set, the person's sign-in name must be in it (and they still need an Intune role); otherwise, with the optional delegated permission `DeviceManagementRBAC.Read.All`, Intune's effective permissions for the person (`getEffectivePermissions`) must allow the create, update and assign actions of what is changed. **With neither, the change is refused**: the tool will not guess whether a role may write. Reading the automated applications and the removal and update rules needs an Intune role. A sign-in starts the daily automations only for a person who holds an Intune role, and a refusal from Intune during a run stops it without writing anything and without counting the day as done.
- **What the devices report is not trusted** (pending winget updates): the output of the user-scope detection script is written by the signed-in user, who controls it. The server validates every winget Id and version, takes the scope from the account the script runs as (never from its output), and the page shows everything as text. Run as SYSTEM, the machine-scope script takes winget only from `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*`, never from the `PATH` or a folder a user can write to. Started by its path, winget has no package identity and Windows looks for its DLLs (`VCRUNTIME140.dll` and the other Visual C++ libraries) in the current folder and in every folder of the `PATH`; the script therefore starts it in its own folder, with a `PATH` limited to the VCLibs framework (`Microsoft.VCLibs.140.00.UWPDesktop_*`, found the same way as winget), winget's folder, `System32` and `Windows`, and never with the `PATH` it inherited. The user-scope script runs nothing when it finds itself running as SYSTEM, and reports so.
- **Pushing winget updates runs community installers as SYSTEM.** An update rule is a Required Win32 app whose script (`Update-WingetPackage.ps1`) runs `winget upgrade` for one package: as SYSTEM for the machine scope, so the installer the winget community repository lists for that package runs with the highest rights on every device of the rule. The tool does not check that installer; winget checks its hash against the manifest. What limits the risk:
  - winget is never taken from the `PATH` or from a folder a user can write to: as SYSTEM only from `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*` (reparse points refused), as the user only from the user's own App Installer. It is started by its full path, its arguments passed one by one, never through `cmd`; the settings are embedded as base64 JSON, so nothing typed or reported is assembled into code.
  - Whenever the script runs as SYSTEM, whatever the scope in its settings, winget gets the restricted `PATH` described above (VCLibs, winget's folder, `System32`, `Windows`), never the inherited one. It also gets a `TEMP` of its own for each run, a new folder only SYSTEM and the administrators can open, removed afterwards: SYSTEM's own is `C:\Windows\Temp`, where a standard account could reach the installers winget downloads before it starts them. A winget that does not end in time is stopped with its child processes (`taskkill /T`, then `Process.Kill` if that fails).
  - A user-scope rule refuses to run as SYSTEM: winget would act on SYSTEM's own profile.
  - The server only pushes to devices that reported the update: the browser sends the winget Id, the scope and the device ids; the server validates the Id, checks that every device id is a GUID among the devices that reported this update to the collection (read again from Intune when older than five minutes), and takes the version and the name from that report, never from the browser. In the user scope, whose report the signed-in user controls, the version is the one most of the pushed devices reported (the lower on a tie), not the highest, and never above the highest version two devices with a recent report reach, so one user cannot set the target of every device of the rule; the target of an existing rule moves only to a version two such devices reach. Two devices of the same person can still back a version. In the machine scope (a collector run as SYSTEM) the version is the highest the pushed devices report. At most 20 packages per push and 2000 devices per package. The update is assigned to a group holding only those devices.
  - Logs on the device: as SYSTEM only in `%ProgramData%\Microsoft\IntuneManagementExtension\Logs` (writable by administrators only), as the user only in the user's own `%TEMP%`; never in `C:\Windows\Temp`, where a standard account could plant a link SYSTEM would follow. The Intune log folder is checked first: if an account other than SYSTEM, the administrators or TrustedInstaller owns it or can add files to it, or the log is a link, nothing is logged. Without such a folder nothing is logged. The log starts afresh past 1 MB.
  - Pushing needs `Group.ReadWrite.All`; see the recommendations below.
- **The Windows versions list only reads.** It needs `DeviceManagementConfiguration.Read.All` (the update catalog) and the device inventory permission; the Windows Update status columns also need the Scripts read permission, and are left out without it. Nothing is written to Intune from it. What the devices and the reports contain is shown as text, never as markup. The CSV export is built by the server from the device ids the browser names, each looked up among the devices of the list (an unknown id is dropped, at most 5000 are taken), and a cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading `'`, so that a device or user name cannot run as a formula when the file is opened in a spreadsheet.

## Recommendations for your deployment

- Keep the tool on `localhost` or an internal network. Do not expose it to the Internet unless you have to.
- Away from `localhost`, use the HTTPS front door. Docker opens the ports it publishes ahead of the machine's firewall (`ufw`, `firewalld`): publish them on one address, or filter them in the `DOCKER-USER` chain (README, *HTTPS and the network*).
- If the tool can be reached by people who should not use it, limit the request rate in your reverse proxy, at least on `/auth/login`: that page is public. The tool itself keeps at most 20 sign-ins started and not finished per public address (an IPv6 /64 counting as one) and 500 in all, forgetting the oldest first: a flood from one address pushes out its own, not the sign-in of an administrator elsewhere. Behind a reverse proxy every request comes from the proxy's private address, and only the total applies. A flood from many addresses can still push one out; that administrator only has to start again.
- Limit who can sign in with **Assignment required** on the enterprise application in Entra ID, assigned to a group of Intune administrators. `ALLOWED_USERS` only guards the interface: anyone in the tenant can otherwise get a token for this client ID with the permissions consented on it, without going through the tool.
- Set `AUTOMATION_ADMINS` to the few people who may change the automations, or grant `DeviceManagementRBAC.Read.All` so that their Intune roles decide. With neither, those changes stay refused.
- Grant only the permissions you use. The base permission already lets the signed-in person run any program as SYSTEM on every device. `Group.ReadWrite.All` can change any group of the tenant (Conditional Access exclusions, groups holding Azure roles): do not grant it if existing groups are enough and you do not push winget updates. `DeviceManagementConfiguration.ReadWrite.All` (Windows sub-tab) lets the signed-in person change any configuration or compliance policy of the tenant.
- Keep *Allow public client flows* set to **No** on the sign-in app registration, never add *Application* permissions or a secret to it, and give the tool an app registration of its own.
- Set up the tool's own identity only if the automations must act with no one signed in: a registration of its own, a certificate only, `DeviceManagementApps.ReadWrite.All` as its one *Application* permission, a Conditional Access policy for workload identities that allows it from the server's address only, and its certificate in a Docker secret readable by the container's user only. An *Application* permission is not limited by Intune roles or scope tags.
- For mail notifications, use a second registration with a certificate only, `SMTP.SendAsApp` or `Mail.Send` granted through Exchange *RBAC for Applications* on one mailbox, never Graph `Mail.Send` granted in Entra (it sends as every mailbox), and never an Intune permission. Keep its certificate and the Teams and webhook URLs in Docker secrets readable by the container's user only.
- Protect the sign-in with Conditional Access aimed at this application: phishing-resistant MFA, a compliant device, a short sign-in frequency.
- Prefer just-in-time roles (Privileged Identity Management) for the Intune administrators, and turn on Intune *Multi Admin Approval* for apps and scripts, so that one stolen session is not enough to push a program to the devices.
- Update regularly: `docker compose pull && docker compose up -d`.
- Compare the SHA-256 fingerprint shown on the review screen with the one published by the vendor before publishing an installer.

---

# Politique de sécurité

[English](#security-policy) · **Français**

IntuneAppFastDeploy permet à des administrateurs connectés de publier des logiciels sur les postes d'une organisation. Une faille peut avoir des conséquences réelles : les signalements sont les bienvenus et pris au sérieux.

## Versions prises en charge

Le projet n'a qu'une seule ligne prise en charge : la dernière image, `ghcr.io/jclayssen/intuneappfastdeploy:latest`, construite à partir de la branche `main` et étiquetée ainsi une fois essayée par le mainteneur. Les correctifs n'y sont publiés que là ; il n'y a pas de branche de maintenance.

| Version | Prise en charge |
| --- | --- |
| `latest` (branche `main`) | Oui |
| Toute image ou tout commit plus ancien | Non — mettez d'abord à jour : `docker compose pull && docker compose up -d` |

## Signaler une vulnérabilité

**N'ouvrez pas de ticket public pour un problème de sécurité.**

Signalez-le en privé via GitHub : **[Report a vulnerability](https://github.com/jclayssen/IntuneAppFastDeploy/security/advisories/new)** (onglet **Security** du dépôt → **Report a vulnerability**). Seul le mainteneur voit le signalement.

Indiquez :

- ce qu'un attaquant peut faire et dans quelles conditions (connecté ou non, position sur le réseau) ;
- les étapes pour reproduire, avec la version affichée en bas de l'interface ou l'empreinte de l'image ;
- les parties utiles de votre `docker-compose.yml` — **retirez l'ID de tenant, l'ID client et tout secret** ;
- les journaux si nécessaire (`docker compose logs app`), sans les valeurs propres à votre tenant.

N'incluez jamais d'identifiants réels, de jetons ou de données de votre tenant dans un signalement.

## À quoi vous attendre

Ce projet est maintenu par une seule personne, bénévolement, qui peut être absente plusieurs semaines d'affilée. Aucun délai de réponse n'est garanti. L'objectif est de :

- accuser réception d'un signalement sous **30 jours** ;
- vous dire s'il est retenu, et ce qui est prévu, sous **60 jours** ;
- publier un correctif dans `latest` dès qu'il est prêt, puis un avis de sécurité GitHub qui vous crédite, sauf si vous préférez rester anonyme.

Si le signalement n'est pas retenu (non reproductible, hors périmètre ou comportement attendu), la raison vous est donnée. Merci de garder les détails privés jusqu'à la publication d'un correctif ou pendant 120 jours, selon la première échéance. Un silence de quelques semaines signifie que le mainteneur est absent, pas que le signalement est ignoré.

## Périmètre

Dans le périmètre :

- le code de ce dépôt et l'image Docker publiée ;
- la connexion et la gestion des sessions, l'API HTTP, le traitement des installeurs téléchargés ;
- le script de désinstallation que l'outil déploie sur les postes, et la liste des logiciels protégés ;
- la collecte des mises à jour winget : le script de détection que l'outil place sur les postes et la manière dont le serveur lit ce que les postes rapportent ;
- le déploiement des mises à jour winget : le script de mise à jour que l'outil déploie sur les postes, et les vérifications par le serveur de ce qui est déployé et vers quels postes ;
- la liste des versions de Windows : ce que le serveur lit dans Intune (catalogue, appareils, rapports d'état de Windows Update) et l'export CSV qui en est tiré ;
- l'identité propre de l'outil, facultative (app-only) : ce qu'elle peut faire sans personne connecté, et comment elle est activée, mise en pause et coupée ;
- les workflows de construction et de publication de ce dépôt.

Hors périmètre :

- Microsoft Intune, Microsoft Graph et Microsoft Entra ID eux-mêmes — à signaler à [Microsoft](https://msrc.microsoft.com/) ;
- un installeur malveillant que vous avez choisi de publier : l'outil publie ce qu'on lui donne ;
- ce qu'un administrateur Intune connecté peut faire avec des droits qu'il a déjà dans le portail Intune ;
- les déploiements qui ignorent les recommandations ci-dessous.

## Comment le projet est maintenu en sécurité

- **Dépendances** : les versions exactes sont notées dans un fichier de verrouillage. [Renovate](https://github.com/apps/renovate) ouvre une demande de fusion pour chaque mise à jour, immédiatement en cas de vulnérabilité connue. Une personne relit et fusionne chacune ; rien n'est fusionné automatiquement.
- **Analyse du code** : CodeQL analyse le code Python, l'interface et les workflows à chaque modification et chaque semaine. zizmor, Semgrep, gitleaks, OSV-Scanner et Grype vérifient aussi les workflows, le code, tout l'historique Git, les dépendances verrouillées et l'image ; leurs résultats ne sont visibles que des mainteneurs.
- **Secrets** : la détection de secrets de GitHub et la protection à l'envoi sont activées sur le dépôt.
- **Image** : construite sur des images de base épinglées par leur empreinte, avec les mises à jour de sécurité Debian déjà publiées appliquées à la construction ; Renovate ouvre une demande de fusion quand les images de base sont reconstruites, et chaque fusion publie une nouvelle image sous l'étiquette `edge`, avec sa provenance de construction et son SBOM joints dans le registre ; `latest` est posée sur cette même image, à la main, une fois essayée. Elle tourne avec un utilisateur non privilégié, toutes les capacités Linux retirées et, avec le `docker-compose.yml` du dépôt, un système de fichiers racine en lecture seule.
- **Aucun secret stocké** : la connexion utilise le flux par code d'autorisation avec PKCE ; les jetons restent en mémoire, et chaque action est faite avec les droits de la personne connectée, sauf, quand elle est configurée, ce que fait l'identité propre de l'outil ci-dessous.
- **L'identité propre de l'outil** (facultative, désactivée par défaut) : elle permet au minuteur quotidien de publier la version suivante d'une application automatisée sur ses groupes pilotes, de la promouvoir, et de relever la version d'une application winget, sans personne connecté. C'est une inscription à elle, connectée avec un certificat lu dans l'environnement ou un secret Docker (jamais un secret client), refusée si son id est celui de l'inscription de connexion ou de l'inscription mail. Seules ces deux automatisations peuvent s'exécuter avec elle, quoi que dise `config/automations.json` ; chacune lui est confiée sur la page Automatisations par un administrateur qui a passé la preuve d'écriture ci-dessous, et le changement est journalisé. Toute requête `DELETE` qu'elle enverrait à Graph est refusée sur le serveur avant de partir ; les anciennes versions restent jusqu'à ce qu'une personne publie. `APP_ONLY_DISABLED` dans l'environnement la coupe avant de demander quoi que ce soit à Entra, et la page a une pause qu'un fichier abîmé lit comme active. Son jeton reste en mémoire ; ses autorisations sont lues dans les `roles` du jeton, comme pour une personne ; ses sessions n'existent que dans le minuteur, jamais dans la table qu'un cookie peut désigner. Les contrôles des applications automatisées (âge, SHA-256, signataire, site, version, plafond quotidien, première publication par une personne) s'appliquent toujours. Détenir son certificat permet de publier sur les groupes pilotes et de production des applications automatisées : voir les recommandations ci-dessous.
- **Notifications** (facultatives) : leurs identifiants (mot de passe SMTP, certificat de l'inscription mail, URL Teams Workflows et webhook, clé de signature du webhook) ne viennent que de l'environnement ou d'un secret Docker, sont lus à l'usage, et ne sont jamais écrits dans `config`, journalisés ni renvoyés par l'API, qui dit *configuré* ou *non configuré*. L'e-mail par Office 365 passe par une inscription à part, avec un certificat et aucune autorisation Intune, limitée à une boîte aux lettres. Les URL webhook et Teams doivent être en HTTPS, ne suivent jamais de redirection, et ne vont que vers des adresses publiques sauf réseau listé dans `NOTIFY_ALLOWED_NETWORKS`. Le texte d'un message est échappé selon son format (aucun saut de ligne dans un en-tête d'e-mail, HTML échappé, carte Teams qui ne lit jamais de Markdown). Lire ou changer les réglages des notifications et envoyer un test demandent un rôle Intune prouvé ; un changement des canaux est annoncé sur les canaux actifs avant lui ; `NOTIFY_ALLOWED_DOMAINS` garde les destinataires dans l'organisation ; les tests sont limités par canal (un toutes les 30 secondes, dix par heure).
- **Un rôle Intune est vérifié avant tout travail local** : les autorisations consenties sur l'inscription d'application sont les mêmes pour tous les utilisateurs du tenant, si bien que les sections qui écrivent des réglages locaux ou lancent des téléchargements (les réglages de la stratégie de version de Windows, l'analyse d'un installeur depuis un lien ou un fichier, et son paquet) vérifient d'abord, avec le jeton de la personne, qu'elle détient un rôle Intune, par une petite lecture d'Intune gardée dix minutes par session.
- **Un rôle d'écriture est prouvé avant un changement que les automatisations appliquent plus tard.** Certains réglages sont seulement enregistrés, puis appliqués par le prochain administrateur qui se connecte ou par l'identité propre de l'outil : les réglages et interrupteurs des automatisations et la pause de l'identité de l'outil, les applications Win32 automatisées (modifier, confirmer, oublier), les exclusions winget, les réglages de version de Windows, les groupes enregistrés pour une application. Lire Intune ne montre pas qu'un rôle peut publier ; ces changements demandent donc plus : quand `AUTOMATION_ADMINS` est renseigné, l'identifiant de la personne doit y figurer (et il lui faut toujours un rôle Intune) ; sinon, avec l'autorisation déléguée facultative `DeviceManagementRBAC.Read.All`, les autorisations effectives de la personne dans Intune (`getEffectivePermissions`) doivent permettre les actions de création, de modification et d'affectation de ce qui est modifié. **Sans l'un ni l'autre, le changement est refusé** : l'outil ne devine pas si un rôle peut écrire. Lire les applications automatisées et les règles de désinstallation et de mise à jour demande un rôle Intune. Une connexion ne lance les automatisations quotidiennes que pour une personne qui détient un rôle Intune, et un refus d'Intune pendant une exécution l'arrête sans rien écrire et sans compter la journée comme faite.
- **Ce que rapportent les postes n'est pas cru sur parole** (mises à jour winget en attente) : la sortie du script de détection de portée utilisateur est écrite par l'utilisateur connecté, qui la contrôle. Le serveur valide chaque Id winget et chaque version, prend la portée dans le compte sous lequel le script s'exécute (jamais dans sa sortie), et la page affiche tout comme du texte. Exécuté en SYSTEM, le script de portée appareil ne prend winget que dans `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*`, jamais dans le `PATH` ni dans un dossier où un utilisateur peut écrire. Lancé par son chemin, winget n'a pas d'identité de paquet et Windows cherche ses DLL (`VCRUNTIME140.dll` et les autres bibliothèques Visual C++) dans le dossier courant et dans chaque dossier du `PATH` ; le script le lance donc dans son propre dossier, avec un `PATH` limité au framework VCLibs (`Microsoft.VCLibs.140.00.UWPDesktop_*`, trouvé de la même manière que winget), au dossier de winget, à `System32` et à `Windows`, et jamais avec le `PATH` dont il a hérité. Le script de portée utilisateur ne lance rien quand il se trouve exécuté en SYSTEM, et le signale.
- **Déployer des mises à jour winget exécute des installeurs communautaires en SYSTEM.** Une règle de mise à jour est une application Win32 obligatoire dont le script (`Update-WingetPackage.ps1`) lance `winget upgrade` pour un paquet : en SYSTEM pour la portée appareil, si bien que l'installeur que le dépôt communautaire de winget indique pour ce paquet s'exécute avec les droits les plus élevés sur chaque poste de la règle. L'outil ne vérifie pas cet installeur ; winget compare son empreinte à celle du manifeste. Ce qui limite le risque :
  - winget n'est jamais pris dans le `PATH` ni dans un dossier où un utilisateur peut écrire : en SYSTEM uniquement dans `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*` (points d'analyse refusés), sous l'utilisateur uniquement dans son propre Programme d'installation d'application. Il est lancé par son chemin complet, ses arguments passés un par un, jamais par `cmd` ; les réglages sont intégrés en JSON base64, si bien que rien de ce qui est saisi ou rapporté n'est assemblé en code.
  - Chaque fois que le script s'exécute en SYSTEM, quelle que soit la portée de ses réglages, winget reçoit le `PATH` restreint décrit plus haut (VCLibs, dossier de winget, `System32`, `Windows`), jamais celui dont il hérite. Il reçoit aussi, à chaque lancement, un `TEMP` à lui, un nouveau dossier que seuls SYSTEM et les administrateurs peuvent ouvrir, supprimé ensuite : celui de SYSTEM est `C:\Windows\Temp`, où un compte standard pourrait atteindre les installeurs que winget y télécharge avant qu'il ne les lance. Un winget qui ne finit pas à temps est arrêté avec ses processus enfants (`taskkill /T`, puis `Process.Kill` en cas d'échec).
  - Une règle de portée utilisateur refuse de s'exécuter en SYSTEM : winget agirait sur le profil de SYSTEM.
  - Le serveur ne déploie que vers les postes qui ont signalé la mise à jour : le navigateur envoie l'Id winget, la portée et les identifiants des postes ; le serveur valide l'Id, vérifie que chaque identifiant de poste est un GUID parmi les postes qui ont signalé cette mise à jour à la collecte (relus dans Intune quand ils datent de plus de cinq minutes), et prend la version et le nom dans ce rapport, jamais dans le navigateur. Dans la portée utilisateur, dont le rapport est entre les mains de l'utilisateur connecté, la version est celle que la plupart des postes déployés ont rapportée (la plus basse en cas d'égalité), pas la plus haute, et jamais au-dessus de la plus haute qu'atteignent deux postes au rapport récent, si bien qu'un utilisateur ne peut pas fixer la cible de tous les postes de la règle ; la cible d'une règle existante ne passe qu'à une version qu'atteignent deux tels postes. Deux postes d'une même personne peuvent encore appuyer une version. Dans la portée machine (collecteur exécuté en SYSTEM), la version est la plus haute que rapportent les postes déployés. Au plus 20 paquets par déploiement et 2000 postes par paquet. La mise à jour est affectée à un groupe qui ne contient que ces postes.
  - Journaux sur le poste : en SYSTEM uniquement dans `%ProgramData%\Microsoft\IntuneManagementExtension\Logs` (accessible en écriture aux seuls administrateurs), sous l'utilisateur uniquement dans son propre `%TEMP%` ; jamais dans `C:\Windows\Temp`, où un compte standard pourrait placer un lien que SYSTEM suivrait. Le dossier des journaux d'Intune est d'abord vérifié : si un autre compte que SYSTEM, les administrateurs ou TrustedInstaller en est propriétaire ou peut y ajouter des fichiers, ou si le journal est un lien, rien n'est journalisé. Sans un tel dossier, rien n'est journalisé. Le journal repart de zéro au-delà de 1 Mo.
  - Déployer demande `Group.ReadWrite.All` ; voir les recommandations ci-dessous.
- **La liste des versions de Windows ne fait que lire.** Elle demande `DeviceManagementConfiguration.Read.All` (le catalogue des mises à jour) et l'autorisation de l'inventaire des postes ; les colonnes de l'état de Windows Update demandent aussi l'autorisation de lecture des scripts, et sont omises sans elle. Rien n'est écrit dans Intune depuis cette liste. Ce que contiennent les appareils et les rapports est affiché comme du texte, jamais comme du balisage. L'export CSV est construit par le serveur à partir des identifiants d'appareils que nomme le navigateur, chacun cherché parmi les appareils de la liste (un identifiant inconnu est écarté, 5000 au plus sont pris), et une cellule qui commence par `=`, `+`, `-`, `@`, une tabulation ou un retour chariot reçoit une apostrophe devant, pour qu'un nom d'appareil ou d'utilisateur ne s'exécute pas comme une formule à l'ouverture du fichier dans un tableur.

## Recommandations pour votre déploiement

- Gardez l'outil sur `localhost` ou sur un réseau interne. Ne l'exposez pas sur Internet sans nécessité.
- En dehors de `localhost`, utilisez le frontal HTTPS. Docker ouvre les ports qu'il publie avant le pare-feu de la machine (`ufw`, `firewalld`) : publiez-les sur une seule adresse, ou filtrez-les dans la chaîne `DOCKER-USER` (README, *HTTPS et réseau*).
- Si l'outil est joignable par des personnes qui ne doivent pas l'utiliser, limitez le débit des requêtes dans votre proxy inverse, au moins sur `/auth/login` : cette page est publique. L'outil garde lui-même au plus 20 connexions commencées et non terminées par adresse publique (un /64 IPv6 comptant pour une) et 500 en tout, en oubliant d'abord les plus anciennes : un afflux venu d'une adresse évince les siennes, pas la connexion d'un administrateur ailleurs. Derrière un proxy inverse, chaque requête vient de l'adresse privée du proxy, et seul le total s'applique. Un afflux venu de nombreuses adresses peut encore en évincer une ; cet administrateur n'a alors qu'à recommencer.
- Limitez qui peut se connecter avec **Affectation requise** sur l'application d'entreprise dans Entra ID, affectée à un groupe d'administrateurs Intune. `ALLOWED_USERS` ne protège que l'interface : sans cela, n'importe qui dans le tenant peut obtenir un jeton pour cet ID client avec les autorisations consenties, sans passer par l'outil.
- Renseignez `AUTOMATION_ADMINS` avec les quelques personnes qui peuvent modifier les automatisations, ou accordez `DeviceManagementRBAC.Read.All` pour que leurs rôles Intune décident. Sans l'un ni l'autre, ces changements restent refusés.
- N'accordez que les autorisations utilisées. L'autorisation de base permet déjà à la personne connectée d'exécuter n'importe quel programme en SYSTEM sur tous les postes. `Group.ReadWrite.All` peut modifier n'importe quel groupe du tenant (exclusions d'accès conditionnel, groupes portant des rôles Azure) : ne l'accordez pas si des groupes existants suffisent et que vous ne déployez pas de mises à jour winget. `DeviceManagementConfiguration.ReadWrite.All` (sous-onglet Windows) permet à la personne connectée de modifier n'importe quelle stratégie de configuration ou de conformité du tenant.
- Laissez *Autoriser les flux clients publics* sur **Non** dans l'inscription d'application de connexion, n'y ajoutez jamais d'autorisation *Application* ni de secret, et donnez à l'outil une inscription d'application à lui.
- Ne configurez l'identité propre de l'outil que si les automatisations doivent agir sans personne connecté : une inscription à elle, un certificat seulement, `DeviceManagementApps.ReadWrite.All` comme seule autorisation *Application*, une stratégie d'accès conditionnel pour les identités de charge de travail qui ne l'autorise que depuis l'adresse du serveur, et son certificat dans un secret Docker lisible seulement par l'utilisateur du conteneur. Une autorisation *Application* n'est limitée ni par les rôles ni par les balises d'étendue Intune.
- Pour les notifications par e-mail, utilisez une seconde inscription avec un certificat seulement, `SMTP.SendAsApp` ou `Mail.Send` accordée par le *RBAC pour les applications* d'Exchange sur une seule boîte aux lettres, jamais `Mail.Send` de Graph accordée dans Entra (elle envoie au nom de toutes les boîtes), et jamais d'autorisation Intune. Gardez son certificat et les URL Teams et webhook dans des secrets Docker lisibles seulement par l'utilisateur du conteneur.
- Protégez la connexion par un accès conditionnel ciblant cette application : MFA résistante au phishing, appareil conforme, fréquence de connexion courte.
- Préférez des rôles à la demande (Privileged Identity Management) pour les administrateurs Intune, et activez l'*approbation multi-administrateurs* d'Intune pour les applications et les scripts : une session volée ne suffit alors plus à pousser un programme sur les postes.
- Mettez à jour régulièrement : `docker compose pull && docker compose up -d`.
- Avant de publier un installeur, comparez l'empreinte SHA-256 affichée sur l'écran de vérification à celle publiée par l'éditeur.
