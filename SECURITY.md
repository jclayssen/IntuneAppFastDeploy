# Security Policy

**English** · [Français](#politique-de-sécurité)

IntuneAppFastDeploy lets signed-in administrators publish software to the devices of an organization. A flaw in it can have real consequences, so reports are welcome and taken seriously.

## Supported versions

The project has a single supported line: the latest image, `ghcr.io/jclayssen/intuneappfastdeploy:latest`, built from the `main` branch. Fixes are published there only; there are no maintenance branches.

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
- the build and publication workflows of this repository.

Out of scope:

- Microsoft Intune, Microsoft Graph and Microsoft Entra ID themselves — report those to [Microsoft](https://msrc.microsoft.com/);
- an installer you chose to publish being malicious: the tool publishes what it is given;
- what a signed-in Intune administrator can do with rights they already have in the Intune portal;
- deployments that ignore the recommendations below.

## How the project is kept secure

- **Dependencies**: exact versions are recorded in a lock file. [Renovate](https://github.com/apps/renovate) opens a pull request for every update, immediately for a known vulnerability. A person reviews and merges each one; nothing is merged automatically.
- **Code scanning**: CodeQL analyses the Python code, the interface and the workflows on every change and every week.
- **Secrets**: GitHub secret scanning and push protection are enabled on the repository.
- **Image**: rebuilt on every change and every Monday, so the base system receives its security patches. It runs as an unprivileged user with all Linux capabilities dropped.
- **No stored secret**: sign-in uses the authorization code flow with PKCE; tokens stay in memory, and every action is made with the rights of the signed-in person.
- **What the devices report is not trusted** (pending winget updates): the output of the user-scope detection script is written by the signed-in user, who controls it. The server validates every winget Id and version, takes the scope from the account the script runs as (never from its output), and the page shows everything as text. Run as SYSTEM, the machine-scope script takes winget only from `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*`, never from the `PATH` or a folder a user can write to. Started by its path, winget has no package identity and Windows looks for its DLLs (`VCRUNTIME140.dll` and the other Visual C++ libraries) in the current folder and in every folder of the `PATH`; the script therefore starts it in its own folder, with a `PATH` limited to the VCLibs framework (`Microsoft.VCLibs.140.00.UWPDesktop_*`, found the same way as winget), winget's folder, `System32` and `Windows`, and never with the `PATH` it inherited. This version only reads and shows updates; pushing them is not part of it. A later version will install community packages as SYSTEM on the devices, and will need its own review.

## Recommendations for your deployment

- Keep the tool on `localhost` or an internal network. Do not expose it to the Internet unless you have to.
- Away from `localhost`, use the HTTPS front door.
- If the tool can be reached by people who should not use it, limit the request rate in your reverse proxy, at least on `/auth/login`: that page is public. The tool itself forgets the oldest sign-ins started and not finished beyond 500, so a flood of requests cannot fill its memory, but it can still push out the sign-in of a real administrator, who then only has to start again.
- Limit who can sign in with **Assignment required** on the enterprise application in Entra ID, assigned to a group of Intune administrators. `ALLOWED_USERS` only guards the interface: anyone in the tenant can otherwise get a token for this client ID with the permissions consented on it, without going through the tool.
- Grant only the permissions you use. The base permission already lets the signed-in person run any program as SYSTEM on every device. `Group.ReadWrite.All` can change any group of the tenant (Conditional Access exclusions, groups holding Azure roles): do not grant it if existing groups are enough.
- Keep *Allow public client flows* set to **No** on the app registration, never add *Application* permissions or a secret to it, and give the tool an app registration of its own.
- Protect the sign-in with Conditional Access aimed at this application: phishing-resistant MFA, a compliant device, a short sign-in frequency.
- Prefer just-in-time roles (Privileged Identity Management) for the Intune administrators, and turn on Intune *Multi Admin Approval* for apps and scripts, so that one stolen session is not enough to push a program to the devices.
- Update regularly: `docker compose pull && docker compose up -d`.
- Compare the SHA-256 fingerprint shown on the review screen with the one published by the vendor before publishing an installer.

---

# Politique de sécurité

[English](#security-policy) · **Français**

IntuneAppFastDeploy permet à des administrateurs connectés de publier des logiciels sur les postes d'une organisation. Une faille peut avoir des conséquences réelles : les signalements sont les bienvenus et pris au sérieux.

## Versions prises en charge

Le projet n'a qu'une seule ligne prise en charge : la dernière image, `ghcr.io/jclayssen/intuneappfastdeploy:latest`, construite à partir de la branche `main`. Les correctifs n'y sont publiés que là ; il n'y a pas de branche de maintenance.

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
- les workflows de construction et de publication de ce dépôt.

Hors périmètre :

- Microsoft Intune, Microsoft Graph et Microsoft Entra ID eux-mêmes — à signaler à [Microsoft](https://msrc.microsoft.com/) ;
- un installeur malveillant que vous avez choisi de publier : l'outil publie ce qu'on lui donne ;
- ce qu'un administrateur Intune connecté peut faire avec des droits qu'il a déjà dans le portail Intune ;
- les déploiements qui ignorent les recommandations ci-dessous.

## Comment le projet est maintenu en sécurité

- **Dépendances** : les versions exactes sont notées dans un fichier de verrouillage. [Renovate](https://github.com/apps/renovate) ouvre une demande de fusion pour chaque mise à jour, immédiatement en cas de vulnérabilité connue. Une personne relit et fusionne chacune ; rien n'est fusionné automatiquement.
- **Analyse du code** : CodeQL analyse le code Python, l'interface et les workflows à chaque modification et chaque semaine.
- **Secrets** : la détection de secrets de GitHub et la protection à l'envoi sont activées sur le dépôt.
- **Image** : reconstruite à chaque modification et chaque lundi, pour que le système de base reçoive ses correctifs de sécurité. Elle tourne avec un utilisateur non privilégié, toutes les capacités Linux retirées.
- **Aucun secret stocké** : la connexion utilise le flux par code d'autorisation avec PKCE ; les jetons restent en mémoire, et chaque action est faite avec les droits de la personne connectée.
- **Ce que rapportent les postes n'est pas cru sur parole** (mises à jour winget en attente) : la sortie du script de détection de portée utilisateur est écrite par l'utilisateur connecté, qui la contrôle. Le serveur valide chaque Id winget et chaque version, prend la portée dans le compte sous lequel le script s'exécute (jamais dans sa sortie), et la page affiche tout comme du texte. Exécuté en SYSTEM, le script de portée appareil ne prend winget que dans `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*`, jamais dans le `PATH` ni dans un dossier où un utilisateur peut écrire. Lancé par son chemin, winget n'a pas d'identité de paquet et Windows cherche ses DLL (`VCRUNTIME140.dll` et les autres bibliothèques Visual C++) dans le dossier courant et dans chaque dossier du `PATH` ; le script le lance donc dans son propre dossier, avec un `PATH` limité au framework VCLibs (`Microsoft.VCLibs.140.00.UWPDesktop_*`, trouvé de la même manière que winget), au dossier de winget, à `System32` et à `Windows`, et jamais avec le `PATH` dont il a hérité. Cette version ne fait que lire et afficher les mises à jour ; les pousser n'en fait pas partie. Une version ultérieure installera des paquets communautaires en SYSTEM sur les postes, et demandera sa propre revue.

## Recommandations pour votre déploiement

- Gardez l'outil sur `localhost` ou sur un réseau interne. Ne l'exposez pas sur Internet sans nécessité.
- En dehors de `localhost`, utilisez le frontal HTTPS.
- Si l'outil est joignable par des personnes qui ne doivent pas l'utiliser, limitez le débit des requêtes dans votre proxy inverse, au moins sur `/auth/login` : cette page est publique. L'outil oublie lui-même les plus anciennes connexions commencées et non terminées au-delà de 500, pour qu'un afflux de requêtes ne remplisse pas sa mémoire, mais cet afflux peut encore évincer la connexion d'un vrai administrateur, qui n'a alors qu'à recommencer.
- Limitez qui peut se connecter avec **Affectation requise** sur l'application d'entreprise dans Entra ID, affectée à un groupe d'administrateurs Intune. `ALLOWED_USERS` ne protège que l'interface : sans cela, n'importe qui dans le tenant peut obtenir un jeton pour cet ID client avec les autorisations consenties, sans passer par l'outil.
- N'accordez que les autorisations utilisées. L'autorisation de base permet déjà à la personne connectée d'exécuter n'importe quel programme en SYSTEM sur tous les postes. `Group.ReadWrite.All` peut modifier n'importe quel groupe du tenant (exclusions d'accès conditionnel, groupes portant des rôles Azure) : ne l'accordez pas si des groupes existants suffisent.
- Laissez *Autoriser les flux clients publics* sur **Non** dans l'inscription d'application, n'y ajoutez jamais d'autorisation *Application* ni de secret, et donnez à l'outil une inscription d'application à lui.
- Protégez la connexion par un accès conditionnel ciblant cette application : MFA résistante au phishing, appareil conforme, fréquence de connexion courte.
- Préférez des rôles à la demande (Privileged Identity Management) pour les administrateurs Intune, et activez l'*approbation multi-administrateurs* d'Intune pour les applications et les scripts : une session volée ne suffit alors plus à pousser un programme sur les postes.
- Mettez à jour régulièrement : `docker compose pull && docker compose up -d`.
- Avant de publier un installeur, comparez l'empreinte SHA-256 affichée sur l'écran de vérification à celle publiée par l'éditeur.
