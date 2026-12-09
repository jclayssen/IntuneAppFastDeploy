# IntuneAppFastDeploy

[English](README.md) · **Français**

Publier et mettre à jour des applications Windows (MSI / EXE) dans Microsoft Intune à partir d'un lien de téléchargement.

Vous collez le lien du nouvel installeur, l'outil le télécharge, lit ce qu'il peut dans le fichier, pré-remplit tout à partir de l'application déjà présente dans Intune, et vous cliquez sur **Publier**. Rien n'est envoyé dans Intune avant votre validation.

## Sommaire

- [Aperçu](#aperçu)
- [Ce que fait l'outil](#ce-que-fait-loutil)
- [Ce qu'il vous faut](#ce-quil-vous-faut)
- [Étape 1 — Créer l'inscription d'application dans Microsoft Entra ID](#étape-1--créer-linscription-dapplication-dans-microsoft-entra-id)
- [Étape 2 — Installer sur votre PC](#étape-2--installer-sur-votre-pc)
- [Étape 3 — Utiliser](#étape-3--utiliser)
- [Groupes pilote et production](#groupes-pilote-et-production)
- [Inventaire des postes](#inventaire-des-postes)
- [Désinstaller des logiciels des postes](#désinstaller-des-logiciels-des-postes)
- [Remplacer une version antérieure](#remplacer-une-version-antérieure)
- [Scripts de détection et de remédiation](#scripts-de-détection-et-de-remédiation)
- [Suivre les mises à jour Windows](#suivre-les-mises-à-jour-windows)
- [Mises à jour winget en attente](#mises-à-jour-winget-en-attente)
- [Le sous-onglet Windows](#le-sous-onglet-windows)
- [Le sous-onglet Versions de Windows](#le-sous-onglet-versions-de-windows)
- [Automatisations](#automatisations)
- [Sur un serveur, en HTTPS](#sur-un-serveur-en-https)
- [Qui peut se connecter](#qui-peut-se-connecter)
- [Sécuriser l'installation](#sécuriser-linstallation)
- [Garder l'outil à jour](#garder-loutil-à-jour)
- [Référence des réglages](#référence-des-réglages)
- [Confidentialité et sécurité](#confidentialité-et-sécurité)
- [Dépannage](#dépannage)
- [Limites](#limites)
- [Technologies utilisées](#technologies-utilisées)
- [Développement](#développement)
- [Ajouter une langue](#ajouter-une-langue)

## Aperçu

Ces écrans viennent de la démonstration intégrée, qui tourne face à un Intune simulé avec des applications d'exemple.

**La liste de vos applications Win32**, avec leur version et leur état. *Mettre à jour* part d'ici.

<img src="docs/screenshots/fr/02-applications.png" alt="Liste des applications Win32 avec version, éditeur, état et bouton Mettre à jour" width="780">

**1. Donnez le lien** du nouvel installeur, ou choisissez un fichier.

<img src="docs/screenshots/fr/04-link.png" alt="Écran de mise à jour avec un champ pour le lien de téléchargement et un sélecteur de fichier" width="780">

**2. Vérifiez avant de publier.** Le nom, la version, les commandes et la règle de détection sont pré-remplis à partir de l'application déjà présente dans Intune ; vous choisissez la méthode de mise à jour et qui reçoit la nouvelle version en premier.

<img src="docs/screenshots/fr/05-review.png" alt="Écran de vérification montrant ce qui a été détecté dans le fichier, les réglages de l'application, la règle de détection et la méthode de mise à jour" width="780">

**3. Publié.**

<img src="docs/screenshots/fr/06-published.png" alt="Confirmation que la nouvelle version a été créée dans Intune et remplace la précédente" width="780">

**Pilote, puis production.** La nouvelle version n'est affectée qu'aux groupes pilotes ; *Passer en production* ajoute les groupes de production.

<img src="docs/screenshots/fr/07-pilot.png" alt="Page d'une application en phase pilote, avec les groupes pilote et production et le bouton Passer en production" width="780">

**Inventaire des postes** (facultatif) : les logiciels qu'Intune a trouvés sur les postes, qu'ils aient été installés par Intune ou non.

<img src="docs/screenshots/fr/09-inventory.png" alt="Inventaire des logiciels trouvés sur les postes, avec éditeur, version et nombre d'installations" width="780">

**Scripts de détection et de remédiation** (facultatif) : ce que chaque poste a écrit, en entier, en colonnes triables.

<img src="docs/screenshots/fr/18-script-results.png" alt="Résultats d'un script de détection de l'uptime, une ligne par poste, colonnes triables" width="780">

<details>
<summary>Autres écrans : connexion, une application en production, une nouvelle application</summary>

**Connexion** avec votre propre compte administrateur Intune.

<img src="docs/screenshots/fr/01-sign-in.png" alt="Page de connexion avec un bouton Se connecter avec Microsoft" width="780">

**Une application en production**, avec ses affectations et ses groupes pilote et production.

<img src="docs/screenshots/fr/03-application.png" alt="Page d'une application montrant la version, les commandes, la version précédente, les affectations et les groupes" width="780">

**Une nouvelle application** à partir d'un installeur EXE : vous renseignez une fois la commande de désinstallation et la règle de détection.

<img src="docs/screenshots/fr/08-new-application.png" alt="Écran de vérification pour une nouvelle application à partir d'un installeur EXE" width="780">

**Paramètres avancés**, fermés par défaut en bas de l'écran de vérification : prérequis du poste, redémarrage, durée d'installation.

<img src="docs/screenshots/fr/13-advanced-settings.png" alt="Section Paramètres avancés ouverte : espace disque, mémoire, processeurs, vitesse du processeur, version minimale de Windows, comportement de redémarrage, durée maximale d'installation, désinstallation depuis le Portail d'entreprise" width="780">

**Désinstaller un logiciel** : le formulaire de la règle, avec le nombre d'installations concernées et une confirmation par saisie.

<img src="docs/screenshots/fr/11-removal.png" alt="Formulaire de désinstallation d'un logiciel des postes : noms, versions, type, commande, cibles et confirmation" width="780">

**Le résultat sur chaque poste.** Ici le logiciel n'a pas de désinstallation silencieuse : les postes remontent un échec tant qu'une commande n'est pas ajoutée à la règle.

<img src="docs/screenshots/fr/12-removal-results.png" alt="Page d'une règle de désinstallation avec le résultat par poste et le code d'erreur remonté par Intune" width="780">

**Un poste** et les logiciels qui y ont été trouvés.

<img src="docs/screenshots/fr/10-device.png" alt="Page d'un poste avec son utilisateur, son modèle, sa version de Windows et les logiciels trouvés" width="780">

</details>

## Ce que fait l'outil

- **Mettre à jour une application** : collez le lien du nouvel installeur. La commande d'installation, la commande de désinstallation, la règle de détection, la description, l'icône et les prérequis sont repris de l'application actuelle ; seul ce qui change avec la version est modifié.
- **Deux méthodes de mise à jour**, au choix à chaque publication :
  - *Nouvelle application qui remplace l'actuelle* (supersédance, la méthode recommandée par Microsoft). Deux versions au plus sont conservées : quand une troisième est publiée, la plus ancienne est supprimée d'Intune, une fois la nouvelle publiée avec succès.
  - *Modifier l'application existante* : l'installeur est remplacé sur place ; les affectations ne changent pas.
- **Pilote, puis production** : une nouvelle version va d'abord aux groupes pilotes ; un bouton **Passer en production** ajoute les groupes de production.
- **Nouvelle application** : même écran, vous renseignez les champs une fois. Pour un MSI, tout est lu dans le fichier. Pour un EXE, l'outil reconnaît les installeurs courants (Inno Setup, NSIS, WiX Burn, InstallShield, Advanced Installer, Squirrel) et propose l'option silencieuse.
- **Retrouve l'ancienne version déjà dans Intune** : après l'analyse d'une nouvelle application, l'outil cherche une application du même logiciel et, s'il en trouve une, présélectionne la publication de la nouvelle version comme une mise à jour qui la remplace. Voir [Quand le logiciel est déjà dans Intune](#quand-le-logiciel-est-déjà-dans-intune).
- **Crée le `.intunewin` sous Linux**, sans l'outil Microsoft réservé à Windows.
- **Fonctionne avec n'importe quel tenant** : rien de propre à un tenant n'est stocké dans ce dépôt ni dans l'image. Chaque organisation utilise sa propre inscription d'application.
- **Inventaire des postes** (facultatif, en lecture seule) : les logiciels trouvés sur vos postes Windows, par logiciel ou par poste, y compris ceux qui n'ont pas été installés par Intune.
- **Supprimer une application** d'Intune, depuis sa page, une fois son nom tapé. Le logiciel reste sur les postes.
- **Désinstallation de logiciels** (facultatif) : retirer un logiciel des postes en passant par Intune, y compris un logiciel qu'Intune n'a pas installé, avec le résultat par poste.
- **Mises à jour winget** (facultatif) : les mises à jour que winget dit en attente sur les postes, par application, avec l'état de santé de la collecte ; les déployer par Intune sur tous les postes qui les ont signalées ou sur des postes choisis, chaque application séparément, avec le résultat sur chaque poste.
- **Remplacement d'anciennes versions** (facultatif) : publier une nouvelle version uniquement pour les postes qui en ont une plus ancienne, en retirant d'abord l'ancienne quand son installeur ne sait pas mettre à jour par-dessus.
- **Interface en français et en anglais**, un fichier par langue.

## Ce qu'il vous faut

- Une machine avec **Docker** (Docker Desktop sous Windows/macOS, Docker Engine avec Compose 2.24 ou plus récent sous Linux) et un accès Internet.
- Dans Microsoft Entra ID : le droit de créer une inscription d'application et d'**accorder le consentement administrateur** (Administrateur général, Administrateur de rôle privilégié ou Administrateur d'application cloud), une seule fois.
- Pour chaque personne qui utilise l'outil : un rôle Intune permettant de gérer les applications (**Administrateur Intune** ou **Gestionnaire d'applications**). Quand une personne est connectée, l'outil agit avec ses droits et ne peut jamais faire plus qu'elle dans le portail Intune. La seule exception est l'[identité propre de l'outil](#agir-sans-personne-connecté), facultative et désactivée tant que vous ne la configurez pas, qui permet à deux automatisations de publier avec une autorisation *Application* sans personne connecté. Modifier ce que les automatisations font plus tard demande en plus une [preuve d'écriture](#qui-peut-modifier-les-automatisations).

## Étape 1 — Créer l'inscription d'application dans Microsoft Entra ID

Cela déclare à Microsoft que l'outil existe dans *votre* tenant. Comptez cinq minutes, une seule fois.

1. Ouvrez <https://entra.microsoft.com> puis **Entra ID → Inscriptions d'applications → Nouvelle inscription**.
2. **Nom** : `IntuneAppFastDeploy` (le nom est libre).
3. **Types de comptes pris en charge** : *Comptes dans cet annuaire d'organisation uniquement (locataire unique)*.
4. **URI de redirection** : choisissez la plateforme **Client public/natif (mobile et bureau)** et saisissez :

   ```
   http://localhost:8080/auth/callback
   ```

5. Cliquez sur **Inscrire**.
6. Sur la page **Vue d'ensemble**, copiez les deux valeurs nécessaires à l'étape 2 :
   - **ID d'application (client)** → `CLIENT_ID`
   - **ID de l'annuaire (locataire)** → `TENANT_ID`
7. Allez dans **API autorisées → Ajouter une autorisation → Microsoft Graph → Autorisations déléguées**. Ajoutez `DeviceManagementApps.ReadWrite.All` (obligatoire), plus les autorisations facultatives du tableau ci-dessous pour les sections que vous voulez, puis cliquez sur **Ajouter des autorisations**.
8. Cliquez sur **Accorder un consentement d'administrateur pour \<votre organisation\>** et confirmez. La colonne d'état doit afficher une coche verte sur chaque ligne.

Aucun secret client n'est nécessaire : l'inscription est un *client public* et chacun se connecte avec son propre compte.

**Avant d'aller plus loin**, lisez [Sécuriser l'installation](#sécuriser-linstallation) : quelques réglages de cette inscription (affectation requise, pas de flux clients publics, accès conditionnel) sont ce qui empêche de s'en servir en dehors de l'outil.

**Sections facultatives : c'est l'inscription d'application qui décide.** L'outil a des sections facultatives. Aucune n'a de réglage sur le serveur : une section s'ouvre quand ses autorisations déléguées sont accordées sur cette inscription d'application, et s'affiche **Verrouillé** sinon, avec les autorisations manquantes et la façon de les accorder. La connexion ne demande jamais une autorisation par son nom : une autorisation que vous n'avez pas accordée ne peut donc pas faire échouer la connexion.

**Toutes les autorisations que l'outil peut utiliser**, toutes des autorisations *déléguées* de *Microsoft Graph*. Avec elles, l'outil agit en tant que la personne connectée : une autorisation ne lui permet jamais de faire plus que ce que cette personne peut faire dans le portail Intune ou Entra. L'[identité propre de l'outil](#agir-sans-personne-connecté), facultative, est une autre inscription, avec une autorisation *Application* à elle ; rien dans ce tableau ne s'y applique.

| Autorisation | Besoin | Ce qu'elle ouvre | Ce que l'outil en fait |
|---|---|---|---|
| `DeviceManagementApps.ReadWrite.All` | **Obligatoire** | L'outil lui-même : liste des applications, publication, mises à jour, groupes pilotes et de production, désinstallations | Lit, crée, modifie, affecte et supprime les applications Win32 et envoie leur contenu. Une désinstallation est aussi une application Intune. |
| `GroupMember.Read.All` | Facultative | Chercher les groupes par leur nom, pour choisir les cibles pilotes, de production ou d'une désinstallation | Lit le nom des groupes. Lecture seule. Sans elle, un groupe se choisit en collant son ID d'objet. |
| `DeviceManagementManagedDevices.Read.All` | Facultative | [Inventaire des postes](#inventaire-des-postes), [désinstallations](#désinstaller-des-logiciels-des-postes), [remplacement d'une version antérieure](#remplacer-une-version-antérieure), [mises à jour winget](#mises-à-jour-winget-en-attente) | Lit les appareils gérés et les logiciels qu'Intune y a trouvés. Lecture seule. |
| `Group.ReadWrite.All` | Facultative, avec l'inventaire | [Postes choisis un par un](#choisir-les-postes-un-par-un) pour une désinstallation, [déploiement des mises à jour winget](#déployer-une-mise-à-jour) | Crée un groupe de sécurité par règle de désinstallation ou de mise à jour, y ajoute les postes, le supprime à la fin de la règle. Elle permet de modifier **n'importe quel** groupe du tenant : ne l'accordez que si vous en avez besoin. Sans elle, une désinstallation vise des groupes existants et les mises à jour ne peuvent pas être déployées. |
| `Device.Read.All` | Facultative, avec `Group.ReadWrite.All` | Postes choisis un par un, déploiement des mises à jour winget | Trouve l'objet Microsoft Entra d'un poste, qui est ce qu'un groupe contient. Lecture seule. |
| `DeviceManagementScripts.Read.All` | Facultative | [Scripts de détection et de remédiation](#scripts-de-détection-et-de-remédiation), [mises à jour winget](#mises-à-jour-winget-en-attente) | Lit les scripts, ce que chaque poste a écrit et leurs affectations. Lecture seule. |
| `DeviceManagementScripts.ReadWrite.All` | Facultative | Créer, modifier, affecter et supprimer des [scripts](#créer-un-script), [mettre la collecte des mises à jour en place](#mises-à-jour-winget-en-attente) | Crée, modifie, affecte et supprime des scripts de détection et de remédiation. Elle permet à la personne connectée d'exécuter n'importe quel script PowerShell en SYSTEM sur les postes visés. Couvre l'autorisation de lecture. |
| `DeviceManagementConfiguration.Read.All` | Facultative, avec l'inventaire | Le [sous-onglet Versions de Windows](#le-sous-onglet-versions-de-windows) des Mises à jour | Lit le catalogue des mises à jour Windows de qualité et de fonctionnalités (publications, gravité, vulnérabilités exploitées, fin de support). Lecture seule. Couverte par `DeviceManagementConfiguration.ReadWrite.All`. |
| `DeviceManagementRBAC.Read.All` | Facultative | [Modifier les automatisations](#qui-peut-modifier-les-automatisations) et les notifications, en contrôle en plus d'`AUTOMATION_ADMINS` ou à sa place | Lit les actions Intune que les rôles de la personne connectée permettent (`getEffectivePermissions`), pour vérifier qu'elle peut créer, modifier et affecter avant un changement que les automatisations appliquent plus tard. Lecture seule. Utilisée quand elle est accordée, mais **pas encore vérifiée sur un vrai tenant** : si elle refuse de vrais administrateurs, renseignez `AUTOMATION_ADMINS`. Couverte par `DeviceManagementRBAC.ReadWrite.All`. |
| `DeviceManagementConfiguration.ReadWrite.All` | Facultative, avec l'inventaire | Le [sous-onglet Windows](#le-sous-onglet-windows) des Mises à jour | Lit le catalogue des mises à jour de qualité Windows, et crée, lit, affecte et modifie les plages de builds d'une stratégie de conformité faite par l'outil. Elle permet à la personne connectée de modifier n'importe quelle stratégie de configuration ou de conformité des appareils du tenant : ne l'accordez que si vous utilisez ce sous-onglet. Couvre la permission de lecture. |

Pour ouvrir une section : ajoutez ses autorisations comme au point 7, cliquez de nouveau sur **Accorder un consentement d'administrateur** comme au point 8, puis déconnectez-vous de l'outil et reconnectez-vous. Pour la verrouiller de nouveau, retirez l'autorisation de l'inscription d'application et reconnectez-vous. Une autorisation du même nom finissant par `ReadWrite.All` est acceptée à la place d'une autorisation finissant par `Read.All`.

Deux conséquences du fait que l'inscription d'application décide. Le premier consentement d'administrateur couvre d'un coup toutes les autorisations listées sur l'inscription. Et une inscription qui accorde déjà certaines de ces autorisations pour un autre usage ouvre les sections correspondantes : donnez à cet outil une inscription d'application à lui, avec seulement les autorisations que vous voulez qu'il utilise.

## Étape 2 — Installer sur votre PC

Un seul fichier suffit : `docker-compose.yml`. Il n'y a rien à cloner ni à construire.

1. Créez un dossier vide et téléchargez-y le fichier :

   ```bash
   curl -O https://raw.githubusercontent.com/jclayssen/IntuneAppFastDeploy/main/docker-compose.yml
   ```

   Sous Windows PowerShell :

   ```powershell
   Invoke-WebRequest -Uri https://raw.githubusercontent.com/jclayssen/IntuneAppFastDeploy/main/docker-compose.yml -OutFile docker-compose.yml
   ```

   Vous pouvez aussi ouvrir le fichier dans votre navigateur et l'enregistrer, ou copier son contenu.

2. Ouvrez `docker-compose.yml` dans un éditeur de texte et collez les deux valeurs de l'étape 1 entre les guillemets :

   ```yaml
   TENANT_ID: "00000000-0000-0000-0000-000000000000"
   CLIENT_ID: "11111111-1111-1111-1111-111111111111"
   ```

   Pour une interface en français par défaut, mettez aussi `DEFAULT_LANGUAGE: "fr"`.

3. **Sous Linux uniquement** : créez vous-même le dossier de configuration, pour qu'il vous appartienne et non à root :

   ```bash
   mkdir config
   ```

   Si votre utilisateur n'est pas le numéro 1000 (vérifiez avec `id -u`), changez aussi la ligne `user: "1000:1000"` dans `docker-compose.yml`.

4. Démarrez l'outil :

   ```bash
   docker compose up -d
   ```

5. Ouvrez <http://localhost:8080> et cliquez sur **Se connecter avec Microsoft**.

Le dossier `config` à côté de `docker-compose.yml` contient les groupes pilote/production (`config/rollout.json`), les règles de désinstallation (`config/removals.json`), les règles de mise à jour winget et leur historique (`config/updates.json`), les réglages et l'historique de la stratégie de version de Windows (`config/windowsbuild.json`), les interrupteurs, l'heure quotidienne et l'historique des [automatisations](#automatisations) (`config/automations.json`) et le thème clair ou sombre choisi par chacun (`config/preferences.json`, par compte Entra). C'est un simple dossier sur votre disque, pas un volume Docker : sauvegardez-le comme n'importe quel fichier. Chacun de ces fichiers est remplacé d'un seul coup (écrit dans un fichier temporaire à lui dans le dossier, vidé sur le disque, puis renommé) : un arrêt brutal n'en laisse jamais une moitié. Le nouveau fichier appartient au compte sous lequel tourne le conteneur (`user:` dans `docker-compose.yml`) : un fichier que l'outil crée n'est lisible que par ce compte, et un fichier qu'il remplace garde ses droits si le dossier en conserve ; sauvegarder ou comparer `./config` depuis un autre compte peut donc demander celui-là ou `sudo`. Un fichier modifié à la main qui n'a pas la forme que l'outil écrit est signalé comme illisible et laissé tel quel. Une entrée qui n'y est pas un objet (dans `windowsbuild.json`, aussi un réglage ou un historique illisible) est ignorée, avec un avertissement dans le journal du conteneur ; le fichier tel qu'il était est d'abord copié à côté (`rollout.json.bak`, par exemple), et la prochaine écriture laisse cette entrée de côté.

Les téléchargements et les paquets en cours de construction vont dans un volume Docker nommé `tmp` (le `/tmp` du conteneur), sur le disque puisqu'un installeur peut peser plusieurs Go. Il ne contient rien à sauvegarder. Le reste du conteneur est en lecture seule.

Après avoir changé un réglage dans `docker-compose.yml`, relancez `docker compose up -d`. Pour arrêter l'outil :

```bash
docker compose down
```

## Étape 3 — Utiliser

La liste, une application, l'inventaire, un poste et une désinstallation ont chacun leur adresse : le bouton Précédent du navigateur, un rechargement et un favori ramènent au même écran. Un formulaire en cours (nouvelle application, mise à jour, désinstallation) n'est pas conservé : y revenir ouvre la liste. L'interface suit le thème clair ou sombre du système et s'utilise au clavier comme sur un écran de téléphone.

### Mettre à jour une application

1. Dans la liste, cliquez sur **Mettre à jour** sur la ligne de l'application.
2. Collez le lien de téléchargement du nouvel installeur (ou choisissez un fichier sur votre ordinateur) et cliquez sur **Télécharger et analyser**.
3. Relisez l'écran de vérification :
   - **Détecté dans le fichier** : nom du fichier, taille, type d'installeur et empreinte SHA-256. Comparez l'empreinte à celle publiée par l'éditeur quand il y en a une.
   - **Application** : nom, version, commandes. Le nom du fichier dans la commande d'installation est remplacé automatiquement.
   - **Règle de détection** : comment Intune sait que la nouvelle version est installée. Un code produit MSI ou une règle « version supérieure ou égale à » passe automatiquement à la nouvelle version. Lisez les notes en jaune quand il y en a.
   - **Comment mettre à jour** : la méthode, qui reçoit la nouvelle version en premier, les notifications que voient les personnes, et **Installer en tant que** (Système ou Utilisateur), repris de l'application actuelle.
   - **Paramètres avancés** : fermés par défaut, préremplis avec les réglages de l'application actuelle. Voir [Paramètres avancés](#paramètres-avancés).
4. Cliquez sur **Publier dans Intune**. L'avancement s'affiche étape par étape.

Le lien doit renvoyer l'installeur lui-même. Une page où il faut encore cliquer sur un bouton est refusée avec le message *« Le lien ne renvoie pas un fichier MSI ou EXE »* : copiez plutôt le lien du bouton de téléchargement final.

### Ajouter une nouvelle application

Cliquez sur **Nouvelle application**, donnez le lien, puis renseignez :

- **Commande d'installation** : proposée automatiquement pour les MSI et pour les installeurs EXE reconnus. Sinon, ajoutez l'option silencieuse indiquée par l'éditeur (souvent `/S`, `/silent` ou `/quiet`).
- **Commande de désinstallation** : automatique pour un MSI. Pour un EXE, elle ne peut pas être lue dans le fichier ; l'écran affiche la forme habituelle pour l'installeur reconnu.
- **Règle de détection** : pour un EXE, la règle fiable la plus simple est *Fichier*, avec le dossier et le nom du programme principal, et *Version supérieure ou égale à*.
- **Architecture** et **Installer en tant que** : *Système* (le choix habituel : l'installeur s'exécute avec les droits du poste) ou *Utilisateur* (il s'exécute dans la session de la personne connectée, pour les logiciels qui s'installent par utilisateur). Un MSI « par utilisateur » est proposé en *Utilisateur*, tout le reste en *Système*.
- **Groupes pilote et production**, les notifications que voient les personnes, et qui reçoit l'application maintenant.
- **Paramètres avancés**, si vous en avez besoin : prérequis du poste, redémarrage, durée d'installation. Voir [Paramètres avancés](#paramètres-avancés).

### Quand le logiciel est déjà dans Intune

Après l'analyse du fichier (**Nouvelle application**, ou **Remplacer par une version plus récente** dans l'inventaire des postes), l'outil cherche dans Intune une application du même logiciel. Deux applications sont le même logiciel quand :

- toutes deux ont un code de mise à niveau MSI et c'est le même : cela suffit à décider, le nom est alors ignoré ;
- sinon, leurs noms sont identiques une fois les numéros de version à points retirés (*7-Zip 24.08 (x64 edition)* et *7-Zip 23.01 (x64 edition)* sont le même logiciel ; un EXE nommé *7-Zip* n'est pas le même que le MSI nommé *7-Zip 24.08 (x64 edition)*), et leurs éditeurs sont identiques quand les deux en ont un ;
- dans les deux cas, quand le fichier est pour x64, x86 ou ARM64 et que l'application déclare ses architectures, celle du fichier doit en faire partie (un fichier x64 n'est pas le même logiciel qu'une application x86 seule).

Seule compte l'application la plus récente de sa chaîne de supersédance (une application que rien ne remplace encore), et sa version doit être plus ancienne que celle du fichier. Ensuite :

- **Une application trouvée** : l'écran de vérification s'ouvre comme une mise à jour de cette application, avec la méthode *Nouvelle application qui remplace l'actuelle* déjà choisie. Un bandeau indique « <nom> <version> est déjà dans Intune : cette version va la remplacer. » et le bouton **Publier comme application séparée** revient à une nouvelle application indépendante. Après ce choix, le bandeau propose **La remplacer** pour revenir en arrière.
  Comme vous n'avez pas choisi la mise à jour vous-même, les valeurs les plus prudentes sont présélectionnées : la cible est les groupes pilotes quand l'application en a, sinon *Personne pour l'instant*, et le nettoyage de la plus ancienne version démarre décoché. Vous pouvez choisir *La production directement* ou cocher le nettoyage avant **Publier**.
- **Plusieurs applications trouvées** : une liste demande « Plusieurs applications de ce logiciel sont dans Intune. Laquelle cette version remplace-t-elle ? ». Choisissez-en une et cliquez sur **La remplacer**, ou choisissez *Aucune : application séparée*.
- **Une version qui ne peut pas être comparée** à celle du fichier, ou **un autre éditeur** (une application trouvée par son seul code de mise à niveau, dont l'éditeur diffère de celui du fichier) : l'application est proposée mais pas choisie à votre place.
- **La même version, ou une plus récente, est déjà dans Intune** : un simple avertissement (« Déjà dans Intune dans cette version ou une plus récente : … »). Rien ne bascule et le fichier est publié comme une nouvelle application.
- **Intune ne peut pas être lu pour cette recherche** : la nouvelle application est publiée comme avant ; cette recherche ne bloque jamais une publication.

Le bloc **Postes ayant déjà une version antérieure** (voir [Remplacer une version antérieure](#remplacer-une-version-antérieure)) reste tel que vous l'avez réglé, y compris quand l'écran bascule. Rien ne change dans Intune avant **Publier dans Intune**.
### Les deux méthodes de mise à jour

| | Nouvelle application qui remplace l'actuelle | Modifier l'application existante |
|---|---|---|
| Ce qui se passe dans Intune | Une nouvelle application est créée, avec une supersédance vers l'actuelle | L'installeur de la même application est remplacé |
| Retour arrière | La version précédente est toujours là | Impossible |
| Phase pilote | Oui | Non |
| Anciennes versions | Deux conservées ; la plus ancienne est supprimée à la troisième | Rien à nettoyer |

La suppression de la version la plus ancienne est annoncée sur l'écran de vérification, avec une case à décocher pour la conserver. Elle n'a lieu qu'après la publication réussie de la nouvelle version, et elle est irréversible. Ses liens (les applications dont elle dépend) sont retirés d'abord : Intune ne supprime aucune application encore liée à une autre. Une version dont une autre application dépend est gardée, et reste remplacée par la version qui la remplaçait : l'écran de fin la nomme. De même pour l'application d'une règle de désinstallation ou de mise à jour winget, liée à elle à la main dans le portail Intune : sa règle la termine. Seules les versions listées par l'écran de vérification sont supprimées : une version devenue ancienne après la vérification reste telle quelle, remplacée par la version actuelle.

L'application mise à jour est relue dans Intune au début de la publication, car l'écran de vérification a pu rester ouvert des heures : la nouvelle version la reprend telle qu'elle est alors, et une application qu'une règle de désinstallation ou de mise à jour a prise entre-temps est laissée tranquille (la publication est refusée).

Une fois la nouvelle application dans Intune (créée, son paquet validé, la version précédente remplacée), une étape qui échoue ensuite (enregistrer les groupes, les affecter) ne la défait pas et ne peut pas la publier une seconde fois : l'écran de fin dit quelle étape n'a pas abouti, la version la plus ancienne n'est pas supprimée, et **Appliquer dans Intune** sur la page de l'application affecte les groupes enregistrés.

### Installation système ou utilisateur

**Installer en tant que** est le *comportement d'installation* du portail Intune (`installExperience.runAsAccount` dans Microsoft Graph). La page de l'application l'affiche, et l'écran de vérification d'une mise à jour aussi, prérempli avec la valeur de l'application actuelle :

- Laissé tel quel, rien ne change : la nouvelle application est une copie de l'actuelle, et une mise à jour sur place n'envoie pas du tout ce réglage.
- Modifié avec *Nouvelle application qui remplace l'actuelle* : la nouvelle application est créée avec la nouvelle valeur ; la version précédente garde la sienne.
- Modifié avec *Modifier l'application existante* : l'outil demande à Intune de le changer sur l'application elle-même. Le portail Intune ne permet pas toujours ce changement sur une application existante : si Intune refuse, l'erreur est affichée et vous pouvez publier à nouveau avec la première méthode.

### Paramètres avancés

En bas de l'écran de vérification, **Afficher les paramètres avancés** ouvre une section dont la plupart des gens n'ont jamais besoin. Elle est présente à l'ajout d'une application et pour les deux méthodes de mise à jour.

| Réglage | Dans Intune (Microsoft Graph) | Sans y toucher, sur une nouvelle application |
|---|---|---|
| Espace disque libre nécessaire (Mo) | `minimumFreeDiskSpaceInMB` | Aucune exigence |
| Mémoire physique nécessaire (Mo) | `minimumMemoryInMB` | Aucune exigence |
| Nombre minimal de processeurs logiques | `minimumNumberOfProcessors` | Aucune exigence |
| Vitesse minimale du processeur (MHz) | `minimumCpuSpeedInMHz` | Aucune exigence |
| Version minimale de Windows | `minimumSupportedWindowsRelease` | Windows 10 1607 |
| Redémarrage du poste après l'installation | `installExperience.deviceRestartBehavior` | Redémarrer quand le code de retour le demande |
| Durée maximale d'installation (minutes) | `installExperience.maxRunTimeInMinutes` | 60 minutes, la valeur par défaut d'Intune |
| Autoriser la désinstallation depuis le Portail d'entreprise | `allowAvailableUninstall` | Non |

- **Nouvelle application** : un champ vide garde la valeur par défaut ci-dessus. Qui n'ouvre pas la section obtient exactement l'application que l'outil créait avant que cette section existe.
- **Mise à jour** : la section est préremplie avec ce que l'application actuelle a dans Intune, que ce soit réglé avec cet outil ou dans le portail. Ce que vous ne modifiez pas est conservé : la copie faite par *Nouvelle application qui remplace l'actuelle* porte les mêmes valeurs, et *Modifier l'application existante* n'envoie pas du tout ces réglages. Seul ce que vous changez est envoyé.
- Vider un prérequis le supprime. Vider la durée d'installation revient à 60 minutes.
- Les versions de Windows proposées vont de Windows 10 1607 à Windows 11 23H2. Une version plus récente réglée dans le portail Intune est conservée telle quelle, et ne peut être choisie que là-bas.
- Les valeurs sont vérifiées côté serveur : nombres entiers supérieurs à zéro, durée d'installation de 1440 minutes au plus, choix connus uniquement.
- La page de l'application liste ces réglages sous **Paramètres avancés**, et **Modifier** les change sur place, sans nouvel installeur : voir ci-dessous.

**Les changer sur une application qui existe.** Sur la page d'une application, ouvrez **Paramètres avancés**, cliquez sur **Modifier**, changez ce qu'il faut et cliquez sur **Enregistrer dans Intune**. L'outil n'envoie à Intune que les réglages qui diffèrent de ce que l'application a déjà ; son installeur, sa règle de détection, ses affectations et sa version ne sont pas touchés, et aucune nouvelle application n'est créée. Enregistrer sans rien changer n'envoie rien. Le changement est écrit dans Intune tout de suite.

<img src="docs/screenshots/fr/15-advanced-edit.png" alt="Paramètres avancés de la page d'une application en cours de modification : les champs de prérequis, le choix du redémarrage, la durée d'installation, et les boutons Annuler et Enregistrer dans Intune" width="780">

Laissés au portail Intune, parce que chacun demande un écran à lui seul : les règles de prérequis par script, fichier ou registre (celles qui existent sont recopiées à chaque mise à jour), les dépendances (conservées par une mise à jour), les codes de retour, l'architecture d'une application existante, le délai de grâce avant redémarrage, l'échéance d'installation et la priorité d'optimisation de la distribution d'une affectation, le logo, la catégorie et les autres champs d'information de l'application.

### Supprimer une application

Sur la page d'une application, **Supprimer** la retire d'Intune. Tapez son nom exact pour confirmer : le serveur le vérifie à nouveau. C'est définitif.

<img src="docs/screenshots/fr/22-delete-app.png" alt="Suppression d'une application : la question, ce qui part avec l'application, son nom tapé pour confirmer, et les boutons Annuler et Supprimer" width="780">

- **Les postes gardent le logiciel.** Supprimer une application d'Intune ne désinstalle rien. Pour retirer le logiciel des postes, utilisez d'abord **Désinstaller des postes** sur la même page (voir [Désinstaller une application installée par Intune](#désinstaller-une-application-installée-par-intune)), puis supprimez l'application une fois le logiciel parti.
- Ses affectations partent avec elle, ainsi que ses groupes pilote et production enregistrés dans `config/rollout.json`.
- **Liens avec d'autres applications** : Intune ne supprime pas une application liée à une autre par supersédance ou par dépendance, d'un côté comme de l'autre ; l'outil retire donc d'abord ces liens. Une ancienne version est d'abord détachée de la version qui la remplace, qui continue de remplacer les autres. La version la plus récente retire d'abord ses propres liens ; les versions qu'elle remplaçait restent dans Intune. De même pour les applications dont elle dépend : les liens partent, ces applications restent. Si Intune refuse la suppression, les liens sont remis.
- **Refusé** : une application dont une autre dépend (retirer cette dépendance changerait l'installation de l'autre : retirez-la d'abord dans le portail Intune), l'application d'une règle de désinstallation (sa page n'a pas de **Supprimer** : terminez la règle depuis **Désinstallations**), et l'application d'une règle de mise à jour winget (sa page n'a ni **Supprimer**, ni **Mettre à jour**, ni groupes, ni désinstallation, seulement une note avec un lien vers sa règle : terminez la règle depuis **Mises à jour**). Une application `Update - …` qu'aucune règle enregistrée ne tient plus (sa règle s'est terminée sans la supprimer, ou le dossier `config` a été perdu) garde la note mais peut être supprimée.
- Chaque suppression laisse une ligne dans le journal du serveur (`docker compose logs`) avec l'application et le compte qui l'a supprimée.

## Groupes pilote et production

Ouvrez une application (cliquez sur son nom) pour configurer, application par application :

- **Pilote** : les groupes qui reçoivent une nouvelle version en premier, pour l'essayer. Utilisés quand vous publiez avec *Les groupes pilotes d'abord*.
- **Production** : les groupes qui la reçoivent ensuite : ajoutés quand vous cliquez sur **Passer en production**, ou tout de suite si vous publiez avec *La production directement*. Si vous laissez vide, les affectations de la version précédente sont reprises.

Pour chacun, vous choisissez comment Intune installe l'application :

- *Obligatoire* : Intune l'installe de lui-même sur les postes des cibles.
- *Disponible* : elle est proposée dans le Portail d'entreprise et chacun l'installe s'il le souhaite.

Puis vous ajoutez des cibles :

- **Tous les appareils** / **Tous les utilisateurs** : un clic. Chaque appareil inscrit dans Intune, ou chaque utilisateur de votre organisation, sans groupe à créer ni à tenir à jour.
- **Un groupe…** : ouvre les champs d'un groupe. Collez son **Object ID**. Vous le trouvez dans le centre d'administration Entra, sous **Entra ID → Groupes → Tous les groupes → \<le groupe\> → Vue d'ensemble → ID d'objet**. Le libellé n'est qu'un aide-mémoire pour vous : il s'affiche à la place de l'identifiant, reste dans `config/rollout.json` et n'est pas envoyé à Intune.
- **Rechercher un groupe par son nom** : quand l'inscription d'application accorde `GroupMember.Read.All` (voir [étape 1](#étape-1--créer-linscription-dapplication-dans-microsoft-entra-id)), une zone de recherche trouve les groupes de Microsoft Entra ID par le début de leur nom, 20 au plus. Sinon, une ligne sous les champs de l'Object ID indique que la recherche existe, marquée **Verrouillé**, et déplie ce qu'il faut accorder dans Entra : personne n'a besoin de quitter l'outil pour le découvrir.

<img src="docs/screenshots/fr/14-group-search-setup.png" alt="Bloc Pilote de la page d'une application, les champs d'un groupe ouverts : l'Object ID et le libellé, puis la recherche par nom indiquée comme verrouillée avec les étapes pour l'ouvrir dépliées" width="780">

Ces écrans affichent peu de texte : une ligne par bloc, et le choix fait dans une liste dit ce qu'il fait. Les explications complètes sont à un clic, sous **Comment ça marche** dans chaque panneau. **Enregistrer les groupes** ne fait que garder les réglages sur le serveur : rien ne change dans Intune avant la prochaine publication, **Passer en production** ou **Appliquer dans Intune**. **Appliquer dans Intune** apparaît sur la page de l'application quand Intune diffère des groupes enregistrés : il ajoute ce qui manque, change le type d'affectation quand il diffère et retire les affectations d'installation qui ne sont plus enregistrées, y compris celles faites dans le portail Intune. Les désinstallations et les exclusions sont conservées. Tant que la production n'est pas en place, seul le pilote est appliqué ; **Passer en production** ajoute le reste. La confirmation liste chaque changement avant tout envoi. Une application dont les groupes n'ont jamais été enregistrés dans l'outil n'est jamais modifiée. Ce qu'Intune applique aujourd'hui est à la ligne **Affectations** de la page de l'application.

La page de l'application et l'écran de mise à jour disent qui a enregistré les groupes en dernier, et quand : un autre administrateur peut les affecter plus tard. **Désinstaller de ces cibles**, sur la page de l'application, demande le nom exact de l'application, tapé, et refuse un logiciel de la [liste protégée](#garde-fous) ; le serveur vérifie les deux. L'application d'une règle de désinstallation, comme celle d'une règle de mise à jour winget, est affectée et terminée par sa règle : sa page ne change rien (ni groupes, ni réglages, ni désinstallation, ni nouvelle version), et le serveur refuse aussi ces changements.

Au moment de publier une nouvelle version, vous choisissez qui la reçoit :

| Choix | Qui reçoit la nouvelle version |
|---|---|
| *Les groupes pilotes d'abord* | Seulement les groupes pilotes. **Passer en production**, sur la page de l'application, ajoute ensuite les groupes de production. |
| *La production directement* | Les groupes de production, et les groupes pilotes s'il y en a, dès la publication. Sans groupe de production configuré, les affectations de la version précédente sont reprises. |
| *Personne pour l'instant* | Personne : l'application est créée dans Intune sans affectation, jusqu'à ce que vous l'affectiez dans le portail Intune. |

Pendant la phase pilote, la page de l'application affiche le badge **Pilote** et le bouton **Passer en production**.

### Notifications aux utilisateurs

**Notifications aux utilisateurs**, sous les groupes, est ce que les personnes voient sur leur poste quand Intune installe l'application. C'est le réglage *Notifications à l'utilisateur final* d'une affectation dans le portail Intune :

| Choix | Sur le poste |
|---|---|
| Afficher toutes les notifications (par défaut) | Les messages habituels d'Intune : téléchargement, installation, redémarrage |
| Afficher seulement les notifications de redémarrage | Rien, sauf quand un redémarrage est nécessaire |
| Masquer toutes les notifications | Rien |

L'outil l'utilise pour chaque affectation qu'il crée : les groupes pilotes, les groupes de production, et ceux ajoutés par **Passer en production**. Vous pouvez le régler sur la page de l'application (enregistré avec **Enregistrer les groupes**), à l'ajout d'une application, et à la publication d'une nouvelle version avec la première méthode.

- Les affectations déjà présentes dans Intune ne sont pas modifiées quand vous enregistrez le réglage : il s'applique à partir de la prochaine affectation créée par l'outil. Pour changer une affectation déjà en place, passez par le portail Intune.
- Quand aucun groupe de production n'est configuré, les affectations de la version précédente sont copiées telles quelles, avec les notifications qu'elles ont dans Intune.
- La page de l'application l'indique à côté d'une affectation quand ce n'est pas *Afficher toutes les notifications*.

Ces réglages suivent l'application d'une version à la suivante. Ils sont stockés uniquement dans `config/rollout.json` — rien n'est écrit dans le champ Notes ni ailleurs dans Intune.

## Inventaire des postes

Cette section facultative montre les logiciels qu'Intune a trouvés sur vos postes Windows — tout ce qui apparaît dans *Applications → Surveiller → Applications découvertes* du portail Intune, qu'ils aient été installés par Intune ou non.

- **Par logiciel** : chaque programme avec son éditeur, les versions rencontrées et le nombre d'installations ; ouvrez-en un pour voir quels postes ont quelle version.
- **Par poste** : chaque poste Windows avec son utilisateur, son modèle et son dernier contact avec Intune ; ouvrez-en un pour voir tout ce qui y a été trouvé.

Elle est en lecture seule : rien n'est modifié sur les postes ni dans Intune.

### L'ouvrir

Dans l'inscription d'application Entra (**API autorisées → Ajouter une autorisation → Microsoft Graph → Autorisations déléguées**), ajoutez `DeviceManagementManagedDevices.Read.All`, cliquez de nouveau sur **Accorder un consentement d'administrateur**, puis déconnectez-vous de l'outil et reconnectez-vous. Rien n'est à changer sur le serveur.

D'ici là, les onglets **Inventaire des postes** et **Désinstallations** sont présents, marqués **Verrouillé** : en ouvrir un affiche l'autorisation manquante et ces étapes.

<img src="docs/screenshots/fr/16-locked-section.png" alt="Onglet Inventaire des postes marqué comme verrouillé : la page nomme l'autorisation manquante DeviceManagementManagedDevices.Read.All et donne les quatre étapes pour l'accorder dans Microsoft Entra ID" width="780">

### À savoir

- Intune actualise cet inventaire environ une fois par jour pour les logiciels Windows, et seulement sur les postes où tourne l'extension de gestion Intune. Un programme installé ce matin peut ne pas encore y figurer.
- Intune remplit la liste de chaque poste avant sa liste globale (*Applications découvertes* dans le portail), qui peut rester vide un jour ou plus sur un nouveau tenant. En attendant, **Par logiciel** est construit à partir des postes eux-mêmes, 200 au plus, et le signale sous le champ de recherche.
- Intune ne remonte que le nom, la version et l'éditeur. Il ne dit pas comment un programme a été installé.
- Les appareils personnels ne sont pas inventoriés par Intune.
- L'outil garde ce qu'il a lu pendant cinq minutes ; **Recharger** le relit. Les rechargements demandés pendant qu'un autre lit déjà Intune (plusieurs clics, plusieurs onglets) l'attendent et affichent ce qu'il a lu : une personne lit une liste à la fois. Ce qu'une personne a lu et n'utilise plus est supprimé une fois ses cinq minutes passées, au lieu d'être gardé jusqu'à sa déconnexion.
- Un même programme peut apparaître sous plusieurs noms quand son nom contient la version (par exemple *7-Zip 19.00* et *7-Zip 23.01*).

## Désinstaller des logiciels des postes

Depuis l'inventaire des postes, vous pouvez retirer un logiciel des postes, y compris un logiciel qu'Intune n'a pas installé. Il faut l'autorisation de l'[inventaire des postes](#inventaire-des-postes), et aucune autre.

### Comment ça marche

Intune n'a pas de bouton « désinstaller ce logiciel » pour ce qu'il n'a pas déployé. L'outil utilise le mécanisme qu'Intune possède : il crée une petite application Intune, nommée *Removal - \<logiciel\>*, dont le contenu est un script et dont le seul rôle est de désinstaller. Elle est affectée avec l'intention **Désinstaller** : Intune ne la lance donc que sur les postes où le logiciel est détecté, puis vérifie qu'il a disparu.

Sur chaque poste, le script cherche le logiciel par son **nom exact** et le retire silencieusement :

| Logiciel | Ce qui se passe |
|---|---|
| Installé par un MSI | Retiré avec son code produit. Fiable. |
| Déclare une commande de désinstallation silencieuse | Cette commande est utilisée. |
| Sa commande de désinstallation contient déjà une option silencieuse (`/S`, `/quiet`…) | Elle est lancée telle que l'éditeur l'a écrite. |
| Installé par NSIS (reconnu à la marque `NullsoftInst` que NSIS écrit dans le désinstalleur) | Désinstalleur lancé avec `/S`. |
| Installé par Inno Setup (reconnu à sa valeur dans le registre ou à `unins000.exe`) | `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`. |
| Installé par WiX Burn (reconnu à `BundleCachePath`) | `/uninstall /quiet /norestart`. |
| Installé par Squirrel (`Update.exe --uninstall`) | Ajout de `-s`. |
| Rien de tout cela | Le poste remonte un échec et rien n'est lancé. Vous ajoutez alors à la règle la commande silencieuse de l'éditeur. |
| Application du Microsoft Store | Retirée pour tous les utilisateurs du poste. |

Le script tourne en SYSTEM. Avant de lancer un désinstalleur, il vérifie qui peut le modifier : si un compte autre que SYSTEM, TrustedInstaller, le groupe Administrateurs ou l'un de ses membres directs en est propriétaire, peut le modifier, peut ajouter un fichier dans son dossier (où une DLL déposée serait chargée), ou peut renommer ou remplacer son dossier ou l'un des dossiers au-dessus, jusqu'à la racine du lecteur (en tant que propriétaire, ou avec le droit Supprimer sur ce dossier, Supprimer les sous-dossiers et les fichiers sur celui qui le contient, Modifier les autorisations ou Appropriation), il n'est **pas lancé** et le poste remonte *not run, its uninstaller can be changed by a standard account*, suivi du compte et du fichier ou dossier en cause. Un désinstalleur dont les droits ne peuvent pas être lus n'est pas lancé non plus (*not run, its uninstaller or one of its folders could not be inspected*) ; les autres programmes de la règle sont quand même traités. Sinon, un utilisateur standard pourrait le remplacer et faire exécuter son propre programme en SYSTEM. Cela concerne les logiciels installés pour toute la machine dans un dossier où les utilisateurs peuvent écrire (`C:\ProgramData\…`, `C:\Tools\…`), ou sous un dossier qu'un utilisateur standard a créé ou peut renommer ; ceux de *Program Files* ne sont pas concernés. Les droits qui permettent seulement de créer de nouveaux fichiers ou dossiers, comme tout utilisateur en a dans `C:\` et `C:\ProgramData`, ne comptent pas pour les dossiers au-dessus : un nouveau dossier ne peut pas prendre le nom d'un dossier existant. Le droit Supprimer sur la racine d'un lecteur ne compte pas non plus, une racine de lecteur ne pouvant pas être renommée, ni les entrées des paquets et des capacités d'applications (`S-1-15-2-…`, `S-1-15-3-…`) : à elles seules, elles ne donnent aucun droit à aucun compte. Retirez un tel logiciel à la main, ou corrigez d'abord les droits de son dossier.

Une ligne de désinstallation déclarée par le logiciel passe par `cmd` : le script juge donc le programme que `cmd` lancerait, jusqu'au premier espace hors guillemets, complété par `.com`, `.exe`, `.bat` ou `.cmd` s'il n'a pas d'extension, et un nom nu seulement depuis `System32` (où `cmd` est lancé). Il ne lance **pas** une ligne dont il ne trouve pas le programme sous un chemin local complet (*not run, its uninstaller cannot be found as a full path*), ni une ligne avec `&`, `|`, `<`, `>` ou un saut de ligne hors guillemets, qui lancerait plusieurs programmes (*not run, its uninstall line would start more than one program*). Une commande saisie dans l'outil peut enchaîner des programmes : seul le premier est jugé, et ce que `{UninstallString}` et `{InstallLocation}` y insèrent est vérifié de la même façon.

Les désinstalleurs que le script a reconnus (`msiexec` pour un MSI, les programmes de NSIS, Inno Setup, WiX Burn et Squirrel) sont lancés directement avec les options ci-dessus, sans `cmd`, et seulement depuis un chemin complet vers un fichier qui existe : le fichier lancé est celui dont les droits ont été vérifiés, et un `%`, un `^` ou un `&` dans le nom de son dossier reste un caractère ordinaire. La commande que le logiciel déclare, une commande de désinstallation déjà silencieuse et la commande donnée dans la règle passent par `cmd`, telles qu'elles ont été écrites.

Vous n'avez pas à dire comment le logiciel a été installé : par défaut (**Automatique**), le script le cherche dans *Programmes et fonctionnalités* puis dans le Store, et reconnaît l'installeur à ce qu'il a laissé sur le poste. Les options ne viennent que de l'installeur reconnu, jamais d'un essai au hasard. Certains vieux logiciels n'ont aucune désinstallation silencieuse : ceux-là ne peuvent pas être retirés automatiquement, ni par cet outil ni par un autre.

### Créer une désinstallation

1. Ouvrez **Inventaire des postes**, ouvrez le logiciel, cliquez sur **Désinstaller ce logiciel**.
2. Relisez le formulaire :
   - **Logiciel** : les noms exacts. Ajoutez un autre nom depuis l'inventaire quand le même logiciel apparaît sous plusieurs noms (souvent parce que le nom contient la version).
   - **Versions** : toutes, celles que vous cochez (100 au plus, de 100 caractères au plus chacune), ou tout ce qui est antérieur à une version.
   - **Options avancées** (repliées) : le **Type** reste sur *Automatique* sauf pour un logiciel installé dans le profil d'un utilisateur, retiré alors dans la session de cet utilisateur, donc seulement quand il est connecté. La **Commande** sert seulement si le script n'a pas reconnu l'installeur ; `{UninstallString}` y désigne le désinstalleur trouvé sur le poste, par exemple `{UninstallString} /S`.
   - **Cibles** : des groupes existants, tous les appareils ou tous les utilisateurs. Commencez par un petit groupe. Cela ne demande aucune autorisation de plus.
   - **Postes choisis un par un** : avec les autorisations de [choix des postes](#choisir-les-postes-un-par-un), **Afficher les postes qui ont ce logiciel** liste les postes concernés ; ceux que vous cochez sont mis dans un groupe créé pour la règle et supprimé quand elle se termine. Sans ces autorisations, la section est marquée **Verrouillé** et les groupes existants restent le moyen de viser des postes.
   - **Durée** : *ponctuelle* (clôturée automatiquement quand le logiciel a disparu des postes visés, voir [Les règles ponctuelles se terminent seules](#les-règles-ponctuelles-se-terminent-seules)) ou *permanente* (il est retiré de nouveau s'il revient).
3. Le formulaire indique combien d'installations l'inventaire connaît. Retapez le nom du premier logiciel pour confirmer, suivi, quand la règle en a plusieurs, de `+` et du nombre des autres (le champ indique quoi taper, par exemple `Java 8 Update 201 (64-bit) +2`), puis **Publier la désinstallation**. Modifier les logiciels d'une règle demande la même chose. Tant qu'un logiciel de la liste est protégé, rien n'est proposé à retaper et la désinstallation ne peut pas être publiée.

### Suivre et terminer une désinstallation

La section **Désinstallations** liste les règles. Une règle affiche le résultat sur chaque poste — retiré, en attente du poste, ou en échec avec le code d'erreur d'Intune — et le nombre d'installations que l'inventaire signale encore. De là, vous pouvez changer les cibles (les groupes exclus dans le portail Intune restent exclus), modifier la règle (par exemple pour ajouter une commande après un échec), ou **Terminer la règle** : son application Intune est supprimée et plus aucun poste n'est ciblé. Une règle avec des postes choisis un par un n'est terminée que par un administrateur qui a les autorisations du [choix des postes un par un](#choisir-les-postes-un-par-un), puisque son groupe est supprimé avec elle. Un logiciel ajouté à la liste protégée après la création d'une règle empêche de viser d'autres cibles ou d'autres postes avec elle ; elle peut toujours être terminée. Une modification de la règle n'est enregistrée que sur la règle telle qu'elle était au début de la modification : si ses cibles ou ses postes ont changé entre-temps, ou si elle a pris fin, la modification le dit (*modifiée entre-temps*) au lieu de les écraser ; rechargez la page et refaites-la.

Un poste n'agit qu'à son prochain contact avec Intune, et l'inventaire est actualisé environ une fois par jour : laissez ce délai avant de conclure.

#### Les règles ponctuelles se terminent seules

Une règle créée avec **Durée : Ponctuelle** (« Ponctuelle : clôturée automatiquement quand le logiciel a disparu des postes visés ») se termine seule. Une règle permanente ne se termine jamais seule.

- **Quand** : à la première connexion d'un administrateur une fois 24 heures écoulées depuis la dernière vérification terminée (gardée dans `config/automations.json` : un redémarrage ne la relance pas), ou par **Exécuter maintenant** dans l'onglet [Automatisations](#automatisations). La vérification s'exécute en arrière-plan avec les droits délégués de cet administrateur, et demande l'autorisation de l'inventaire des postes. Rien ne se passe tant que personne ne se connecte. Le journal d'audit d'Intune désigne cet administrateur comme celui qui a supprimé l'application.
- **Une règle ne se termine que si tout ceci est vrai** :
  - elle n'a pas changé depuis 24 heures : les 24 heures comptent depuis sa création, et de nouveau depuis le dernier changement de ses cibles, de ses postes choisis un par un ou de ses réglages ;
  - Intune liste au moins un poste pour son application, et chaque poste listé est retiré ou sans objet (aucun en attente, en échec ou inconnu) ;
  - l'inventaire ne montre le logiciel sur aucun de ces postes listés ;
  - ni sur aucun des postes que l'outil sait visés par la règle, même ceux qu'Intune ne liste pas encore : un poste choisi un par un qui a encore le logiciel garde la règle (Intune peut mettre jusqu'à une heure à prendre en compte un nouveau membre du groupe), de même que tout poste qui l'a encore quand la règle vise tous les appareils ou tous les utilisateurs.
- **Le risque** : un poste d'un groupe existant visé par la règle, qui ne s'est jamais connecté, peut ne pas être listé par Intune, et n'est donc pas attendu (l'outil ne lit pas les membres de ces groupes). Si un poste compte, terminez la règle à la main une fois qu'il a agi.
- **Elle n'est pas terminée** quand son rapport d'état ne peut pas être lu : cette règle est gardée jusqu'à la vérification du lendemain, et le journal du conteneur dit pourquoi. Quand l'inventaire ne peut pas être lu, ou qu'il est vide ou incomplet (la lecture poste par poste s'est arrêtée à 200 postes), aucune règle n'est terminée : la vérification du jour ne compte pas, la connexion suivante réessaie, et le journal du conteneur dit pourquoi. Si Intune répond que le rapport d'état n'existe pas, l'outil vérifie si l'application existe encore avant de la tenir pour disparue. Intune répond aussi *introuvable* pour une application hors des balises d'étendue du rôle de l'administrateur : seule sa réponse pour une application supprimée (« App with id … not found ») compte, si bien qu'une règle n'est jamais terminée, ni son groupe supprimé, parce que l'administrateur connecté ne voit pas son application. Il en va de même quand une règle est terminée à la main et pour les règles de mise à jour. Les postes qui ont le logiciel sont lus à raison d'une requête par version qu'Intune liste pour lui ; au-delà de 100 versions, l'outil ne les lit pas et garde la règle ; le choix des postes un par un pour ce logiciel le dit au lieu de les lister. Une vérification s'arrête aussi, sans compter, quand la session de l'administrateur qui l'a lancée se termine (déconnexion ou expiration).
- **Si une suppression est refusée (403)** avant que l'application soit supprimée, ses affectations sont remises telles que la règle les enregistre, avec les exclusions qu'elle avait, la vérification du jour ne compte pas et la connexion suivante réessaie.
- **Une règle avec un groupe de postes** est laissée à un administrateur autorisé à supprimer des groupes (les autorisations du [choix des postes un par un](#choisir-les-postes-un-par-un)) : quand celui qui s'est connecté ne peut pas supprimer son groupe, la règle est gardée et la vérification du jour ne compte pas.

La fin fait ce que fait **Terminer la règle**. Une fois l'application supprimée, la règle est terminée ; un groupe de postes qu'Entra ID refuse ensuite de supprimer est noté dans l'historique (« supprimez-le à la main ») et n'arrête pas la vérification. Si Intune refuse de supprimer l'application, à la main ou automatiquement, la règle reste telle quelle et son application est de nouveau affectée à ses cibles.

#### Historique des règles terminées

**Règles terminées**, dans la section Désinstallations, liste les règles terminées, la plus récente d'abord (200 au plus) : le logiciel, la date (**Terminée le**) et **Comment** : *Automatiquement : le logiciel a disparu des postes visés (vérification à la connexion de X)* ou *Par X*. Elle ajoute *son application Intune avait déjà disparu* ou *son groupe de postes Y reste dans Entra ID : supprimez-le à la main* quand cela s'applique. **Terminer la règle** à la main écrit aussi une ligne. Le journal du conteneur reçoit une ligne INFO par fin automatique.

#### Une autre instance de l'outil

Les règles sont conservées dans `config/removals.json`. Une instance démarrée avec un dossier `config` vide (un nouveau conteneur, un autre serveur, un dossier perdu) relit dans Intune les règles créées par une autre instance : à l'ouverture de la section **Désinstallations** (puis au plus toutes les cinq minutes), et à la vérification quotidienne. Elle reconnaît les applications de désinstallation de l'outil (éditeur *IntuneAppFastDeploy*, nom *Removal - …*) et y lit :

- quoi retirer et comment, dans le script de l'application ;
- la durée, dans les premiers mots de sa description (*One-off removal by IntuneAppFastDeploy…* ou *Permanent removal by IntuneAppFastDeploy…*), que l'outil y écrit quand il publie ou modifie une règle ;
- les cibles, dans ses attributions Désinstaller ;
- le groupe des postes choisis un par un, reconnu à son alias de messagerie (`iafd-removal-…`), à son nom, à sa description et à son type (un groupe de sécurité, sans messagerie, aux membres ajoutés un par un), et ses membres. Quand deux groupes visés par la règle lui ressemblent tous les deux, aucun n'est retenu, si bien qu'aucun n'est supprimé à la fin de la règle.

Ce qu'elle ne peut pas savoir :

- **qui a créé la règle** : la règle affiche à la place *relue dans Intune le* et la date ;
- **la durée d'une règle publiée par une version plus ancienne** de l'outil : elle affiche **Inconnue** et est traitée comme permanente, elle ne se termine donc jamais seule. Terminez-la à la main, ou terminez-la et créez-la de nouveau ;
- **ses groupes, sans les autorisations du [choix des postes un par un](#choisir-les-postes-un-par-un)** : la règle est listée, mais ne se termine pas seule tant qu'un administrateur qui les a n'a pas ouvert les Désinstallations ou ne s'est pas connecté.

Une règle relue compte comme modifiée à ce moment-là : une règle ponctuelle attend 24 heures avant de pouvoir se terminer seule. Une application de désinstallation dont le script a été modifié en dehors de l'outil est nommée au-dessus de la liste et n'est pas relue ; de même pour une application dont les commandes (installation, désinstallation, fichier du script) ne sont pas celles que l'outil met pour ses réglages, et pour une application qui nomme un logiciel de la liste protégée. Les règles terminées sur cette instance ne sont jamais relues. Une application publiée il y a moins de dix minutes est laissée pour plus tard : une autre instance est peut-être encore en train de la publier. Deux instances sur le même tenant voient toutes les deux chaque règle. Juste avant qu'une règle ponctuelle se termine seule, l'outil la relit dans Intune : si une autre instance a changé ses cibles, ses postes choisis un par un ou ses réglages, la règle est gardée, prend ce qu'Intune contient et compte comme modifiée. Quand une instance termine une règle, l'autre la nettoie à sa vérification suivante (ponctuelle) ou quand quelqu'un l'y termine (permanente).

Sur un poste, le script écrit `IAFD-Remove-<logiciel>.log` dans le dossier des journaux de l'extension de gestion Intune (`C:\ProgramData\Microsoft\IntuneManagementExtension\Logs`), que l'action *Collecter les diagnostics* du portail récupère. Quand il ne peut pas y écrire (un poste sans l'agent Intune, ou une désinstallation lancée dans la session d'un utilisateur), il écrit dans le dossier temporaire, mais jamais dans un dossier où un autre compte peut créer des fichiers, comme `C:\Windows\Temp` pour SYSTEM : un utilisateur standard pourrait y déposer un fichier ou un lien sous ce nom et faire écrire SYSTEM où il l'a choisi. Dans ce cas rien n'est journalisé, et le poste remonte quand même son résultat à Intune. Le journal nomme le programme que lance chaque désinstallation ; pour la commande donnée dans la règle, il omet les arguments, qui peuvent contenir un mot de passe de désinstallation.

### Choisir les postes un par un

Une désinstallation par groupe peut aussi viser des postes que vous cochez, dès sa création ou ensuite. Sur la page d'une règle, **Postes choisis un par un** liste les postes qui ont le logiciel d'après l'inventaire ; cochez-en et cliquez sur **Désinstaller des postes cochés**.

Intune ne sait cibler que des groupes : l'outil crée donc un groupe de sécurité par règle dans Microsoft Entra ID, nommé *IntuneAppFastDeploy removal - \<logiciel\>*, y ajoute les postes cochés et lui affecte la désinstallation. Le groupe est supprimé quand la règle est terminée, après avoir été relu : un groupe renommé, dont la description a changé ou devenu un autre type de groupe dans Entra ID n'est plus celui de l'outil, et il est laissé en place et nommé dans l'historique des règles terminées. Un tel groupe reste en attendant sur sa règle, de même qu'un groupe qu'un autre groupe semblable, visé par la même règle, empêche de distinguer : la règle ne se termine alors plus seule (le journal du conteneur dit pourquoi chaque jour) ; terminez-la à la main. Intune peut mettre jusqu'à une heure à prendre en compte un nouveau membre.

C'est une partie à part en raison de ce qu'elle demande : dans l'inscription d'application Entra, ajoutez les autorisations déléguées `Group.ReadWrite.All` et `Device.Read.All`, accordez de nouveau le consentement d'administrateur, puis déconnectez-vous de l'outil et reconnectez-vous. `Group.ReadWrite.All` permet à l'administrateur connecté de modifier n'importe quel groupe du tenant : ne l'accordez pas si cibler des groupes existants vous suffit.

### Garde-fous

- **Logiciels protégés** : l'outil refuse de retirer ce qui casserait la gestion des postes, la sécurité ou Windows (l'agent Intune, le Portail d'entreprise, Defender, Edge WebView2, Microsoft 365 Apps, les environnements Visual C++ et .NET, les pilotes matériels, les parties de Windows livrées en paquets Store…). Les noms sont comparés exactement, à la casse près, sur le serveur comme sur les postes, et un nom contenant un caractère invisible est refusé. Ajoutez vos propres entrées dans `config/protected.txt`, une par ligne : un nom exact, ou `re:` suivi d'une expression régulière.
- **Noms exacts uniquement** : pas de joker, pour ne jamais retirer par erreur un logiciel voisin.
- **Confirmation par saisie** : le premier nom, et le nombre des autres noms quand il y en a plusieurs, pour qu'aucun nom ne soit confirmé sans avoir été vu ; le formulaire indique le nombre d'installations concernées.

Ces contrôles sont faits par le serveur, pas seulement par l'interface.

### Désinstaller une application installée par Intune

Sur la page d'une application Intune, **Désinstaller des postes** affecte cette application avec l'intention Désinstaller aux cibles choisies ; Intune utilise alors la commande de désinstallation de l'application elle-même. **Arrêter la désinstallation** la retire : plus aucun poste n'est visé, et l'application n'est pas remise là où elle a été retirée.

### À savoir

- **Une désinstallation ne s'annule pas.** Pour retrouver le logiciel, il faut le réinstaller.
- Les règles de désinstallation sont conservées dans `config/removals.json`, et relues dans Intune par une instance qui ne les a pas (voir [Une autre instance de l'outil](#une-autre-instance-de-loutil)). Rien n'est écrit dans les Notes de vos applications.

## Remplacer une version antérieure

Quand un logiciel est déjà présent sur certains postes — qu'Intune l'ait installé ou non — vous pouvez publier une version plus récente pour ces postes uniquement. Il faut l'autorisation de l'[inventaire des postes](#inventaire-des-postes).

1. Dans **Inventaire des postes**, ouvrez le logiciel et cliquez sur **Remplacer par une version plus récente**. (Vous pouvez aussi cocher la même option sur l'écran de vérification de n'importe quelle publication.)
2. Donnez le lien du nouvel installeur, comme pour toute application. Après l'analyse, l'outil cherche aussi dans Intune une application du même logiciel : s'il en trouve une plus ancienne, l'écran de vérification s'ouvre comme une mise à jour qui la remplace, avec **Publier comme application séparée** pour refuser (voir [Quand le logiciel est déjà dans Intune](#quand-le-logiciel-est-déjà-dans-intune)). Le bloc ci-dessous reste tel que réglé dans les deux cas.
3. Sur l'écran de vérification, le bloc **Postes ayant déjà une version antérieure** est coché, avec le nom venu de l'inventaire. Vérifiez :
   - les **noms** : exactement ceux de l'inventaire ; ajoutez les autres noms du même logiciel s'il en a plusieurs ;
   - **Antérieure à la version** : par défaut, la version que vous publiez ;
   - **comment l'ancienne version est remplacée** :

     | Choix | Ce qui se passe sur le poste |
     |---|---|
     | L'installeur met à jour par-dessus | Le cas habituel. Rien n'est ajouté au paquet. |
     | Désinstaller d'abord l'ancienne version, puis installer | Pour les logiciels qui ne se mettent pas à jour par-dessus. Le paquet embarque aussi le script de désinstallation : l'ancienne version est retirée silencieusement, puis l'installeur est lancé. **Si l'ancienne version ne peut pas être retirée, la nouvelle n'est pas installée.** |

Dans les deux cas, Intune ne propose l'application qu'aux postes où une version antérieure est trouvée : vous pouvez l'affecter à *Tous les appareils* sans l'installer partout.

Avec « désinstaller d'abord », les mêmes règles que pour une désinstallation s'appliquent : les MSI et les logiciels déclarant une désinstallation silencieuse sont retirés automatiquement, les autres ont besoin de la commande de l'éditeur, et les logiciels protégés sont refusés.

## Scripts de détection et de remédiation

L'onglet **Scripts** montre les scripts de détection et de remédiation d'Intune (*Appareils → Scripts et remédiations* dans le portail) et, pour chacun, **tout ce que chaque poste a écrit, en entier** : le portail coupe cette sortie et oblige à ouvrir les lignes une par une.

- **Détections** liste les scripts qui ne font que rapporter (sans script de remédiation) : uptime, programmes installés, espace utilisé, version du BIOS... **Remédiations** liste les scripts qui corrigent aussi : la détection trouve un problème (exit 1), Intune lance la remédiation, puis la détection à nouveau.
- Chaque script indique combien de postes sont OK, ont un problème, ont été corrigés, sont en erreur ou n'ont pas encore répondu, et quand il est passé pour la dernière fois. Les scripts de Microsoft sont affichés, en lecture seule.

<img src="docs/screenshots/fr/17-scripts.png" alt="Onglet Scripts avec les sous-onglets Détections et Remédiations : chaque script avec son éditeur, une barre des états des postes et son dernier passage" width="780">

### Lire les résultats

Ouvrez un script, **Résultats** : une ligne par poste, avec son utilisateur, son état et l'heure de sa réponse. Ce que le script a écrit devient des colonnes quand c'est :

- du **JSON**, un objet : une colonne par clé (`{"UptimeDays":12.4,"LastBoot":"2026-11-17T08:02:00"}` donne les colonnes *UptimeDays* et *LastBoot* ; les clés imbriquées sont jointes par un point) ;
- **une liste JSON d'objets** : **Une ligne par élément** affiche alors une ligne par élément avec son poste, pour que « quels postes ont Zoom 6.2 ? » soit une simple recherche ;
- des paires **clé=valeur**, séparées par `;`, `|` ou des retours à la ligne (`C:\Users=34.2 GB; C:\Windows\Temp=812 MB`), ou plusieurs lignes `Clé: valeur` ;
- tout le reste reste du **texte**, affiché en entier dans une colonne *Sortie*, jamais coupé.

<img src="docs/screenshots/fr/18-script-results.png" alt="Résultats d'un script de détection de l'uptime : une ligne par poste avec son état et les colonnes UptimeDays, LastBoot et FastStartup, triées par uptime, une ligne ouverte sur toute la sortie" width="780">

<img src="docs/screenshots/fr/19-script-items.png" alt="Programmes installés affichés à raison d'une ligne par programme, recherche chrome : les postes qui l'ont avec sa version" width="780">

Cliquez sur une colonne pour la trier : nombres, tailles (`812 MB` < `1.4 GB`) et dates se trient par valeur, les cellules vides en dernier. La recherche porte sur les postes, les utilisateurs et toutes les valeurs. **Tout voir** ouvre ce que le poste a écrit, en entier (JSON indenté), avec les erreurs, et un bouton pour le copier. Pour une remédiation, le tableau montre côte à côte ce que la détection a trouvé **avant** et **après** la remédiation, et l'**erreur de la remédiation**.

<img src="docs/screenshots/fr/20-remediation-results.png" alt="Résultats d'un script de remédiation : par poste les états de la détection et de la remédiation, ce que la détection a trouvé avant et après, et l'erreur de la remédiation" width="780">

**Exporter en CSV** enregistre ce qui est à l'écran (recherche, tri et vue compris) avec une colonne par champ et toutes les sorties et erreurs. Le séparateur suit la langue de l'interface (`;` en français, `,` en anglais) ; une cellule qui commence comme une formule (`=`, `+`, `-`, `@`, une tabulation, un retour chariot ou un saut de ligne, ou `=`, `+`, `-`, `@` derrière des espaces en tête) est écrite comme du texte. Un export contient au plus 100 000 lignes.

Les résultats sont lus dans Intune et gardés quelques minutes ; **Rafraîchir** les relit. Un poste répond à sa prochaine synchronisation, selon la planification du script.

### Créer un script

**Nouveau script** (demande `DeviceManagementScripts.ReadWrite.All`) :

1. Partez d'un modèle, ou d'un script vide (collez-le, ou importez un fichier `.ps1`). Les modèles écrivent du JSON compact, tournent sous Windows PowerShell 5.1 et sortent toujours avec 0 (ils rapportent, ils ne trouvent pas de problème) :
   - **Uptime des postes** : jours depuis le dernier vrai démarrage, la date de ce démarrage, et si le démarrage rapide est actif (avec lui, un arrêt ne remet pas le compteur à zéro) ;
   - **Programmes installés** : nom et version des programmes 64 et 32 bits de la machine, éventuellement seulement ceux dont le nom contient une des parties saisies ;
   - **Espace utilisé par des dossiers** : la taille de chaque dossier listé (variables d'environnement acceptées, comme `%SystemRoot%\Temp`), `absent`, ou `link` quand le dossier est lui-même une jonction ou un lien, qui n'est pas suivi (pas plus que les jonctions et les liens à l'intérieur des dossiers mesurés) ;
   - **État de Windows Update** : version et build de Windows, dernière mise à jour cumulative réussie (KB et date), jours écoulés depuis, redémarrage en attente, état du service Windows Update et résultat de la dernière tentative (lecture seule).
     - `LastUpdateMonth` : le mois par lequel commence le titre de cette dernière mise à jour réussie (`2026-11` pour « 2026-11 Security Hotpatch Update for Windows 11… »), un préfixe identique dans toutes les langues d'affichage ; vide quand le titre n'en a pas.
     - `HotpatchEnrolled` : l'appareil reçoit-il les mises à jour à chaud (la stratégie `AllowRebootlessUpdates` vaut 1) ; `null` quand Windows ne le dit pas.
     - `VbsRunning` : la sécurité basée sur la virtualisation est-elle active ; `null` quand Windows ne le dit pas.
   Ce que vous saisissez dans un modèle est intégré comme donnée (JSON encodé en base64), jamais comme du code. Le script est affiché avant l'envoi et reste modifiable.
2. Nom, description, le script de détection et, si besoin, un script de remédiation ; exécution en *Système* ou en tant qu'utilisateur connecté, 32 ou 64 bits, vérification de signature.
3. Qui l'exécute (groupes, tous les appareils, tous les utilisateurs) et quand : une fois, toutes les N heures ou tous les N jours à une heure donnée. Sans cible, le script est créé mais ne tourne nulle part.

<img src="docs/screenshots/fr/21-script-new.png" alt="Formulaire de nouveau script parti du modèle Espace utilisé par des dossiers, avec les dossiers à mesurer et le script de détection écrit" width="780">

Intune garde environ **2048 caractères** de sortie par poste : écrivez une ligne courte, idéalement en JSON (`ConvertTo-Json -Compress`).

### Modifier, affecter, supprimer

Sur la page d'un script : **Modifier** (sous **Script**) n'envoie que ce qui a changé. **Modifier les affectations** remplace les cibles et applique une même planification à toutes ; les exclusions et filtres d'affectation déjà posés sur le script sont conservés. **Supprimer** demande le nom du script, vérifié de nouveau sur le serveur. Les scripts publiés par Microsoft ne se modifient pas.

### À savoir

- La lecture demande `DeviceManagementScripts.Read.All` ; créer, modifier, affecter et supprimer demandent `DeviceManagementScripts.ReadWrite.All`. Avec la seule autorisation de lecture, l'onglet s'ouvre et les boutons qui modifient quelque chose ne s'affichent pas.
- Le nom des postes arrive avec les résultats quand Graph laisse l'outil les lire (cela peut demander `DeviceManagementManagedDevices.Read.All`, l'autorisation de l'[inventaire des postes](#inventaire-des-postes)) ; sinon l'identifiant de chaque poste est affiché.
- Les remédiations demandent une licence Windows Entreprise E3/E5 (ou équivalente) côté Intune, comme dans le portail.
- `DeviceManagementScripts.ReadWrite.All` permet à la personne connectée d'exécuter n'importe quel script PowerShell en SYSTEM sur les postes visés, comme `DeviceManagementApps.ReadWrite.All` le permet déjà avec une application. Ne l'accordez que si vous créez des scripts depuis l'outil.

## Suivre les mises à jour Windows

Avec WSUS, on ouvrait une console et on voyait quel appareil manquait de quelle mise à jour. Avec Intune, la même image vient de quelques rapports, une fois que Microsoft est autorisé à collecter les données qui les alimentent. Voici la marche à suivre, depuis le portail. Les noms de menus changent de temps en temps : si l'un n'est pas là où cette page le dit, cherchez son titre dans le portail.

1. **Activer les données Windows.** Dans le centre d'administration Intune, *Administration du locataire → Connecteurs et jetons → Données Windows*, activez **Activer les fonctionnalités qui nécessitent des données de diagnostic Windows dans la configuration du processeur**. Sans cela, les rapports n'ont pas les données envoyées par les appareils, et les rapports de compatibilité et les alertes d'échec ne fonctionnent pas.
2. **Envoyer les données de diagnostic depuis les appareils.** Créez une stratégie (*Appareils → Windows → Profils de configuration → Créer un profil*), plateforme *Windows 10 et ultérieur*, type de profil *Catalogue de paramètres*, ajoutez la catégorie *Système*, et réglez :
   - **Autoriser la télémétrie** (*Allow Telemetry*) sur *De base* (*Basic*, données de diagnostic requises) ou plus ;
   - **Autoriser l'envoi du nom de l'appareil dans les données de diagnostic Windows** sur *Autorisé*, sinon les rapports montrent des appareils sans nom.
   Affectez-la aux appareils (d'abord un groupe pilote, comme pour le reste), puis patientez : un appareil apparaît dans les rapports après avoir envoyé ses données, ce qui peut prendre un jour ou plus.
3. **Lire les rapports.** Dans *Rapports → Mises à jour Windows*, Intune montre les stratégies de **mises à jour des fonctionnalités**, les **mises à jour qualité accélérées** et les **mises à jour de pilotes**, chacune avec les appareils par état et par erreur. Si vous utilisez Windows Autopatch, ses propres rapports (*Rapports → Windows Autopatch*) ajoutent l'état des mises à jour qualité et fonctionnalités par anneau.
4. **Facultatif : les rapports Windows Update for Business dans Azure Monitor.** Pour l'historique dans le temps et le détail des erreurs, envoyez les données des appareils vers un espace de travail Log Analytics : dans le portail Azure, *Surveiller → Classeurs → Windows Update for Business reports → Prise en main* (*Get started*). Il faut un abonnement Azure et un espace de travail Log Analytics ; Microsoft indique que l'ingestion de ces données n'est pas facturée. Les appareils doivent être joints à Microsoft Entra ou en jointure hybride (les appareils inscrits à Entra ne sont pas pris en charge).
5. **Filet de sécurité : une stratégie de conformité sur la build minimale.** Les appareils sous la build indiquée sont non conformes, et avec une stratégie d'accès conditionnel qui exige la conformité ils peuvent être bloqués. Une prochaine version de l'outil gérera cette stratégie pour vous.
6. **La vue appareil par appareil, depuis l'outil.** Pour la liste des appareils avec leur build Windows, la dernière mise à jour cumulative (KB et date), les jours écoulés, un redémarrage en attente et le résultat de la dernière tentative, dans un seul tableau que l'on trie, recherche et exporte, utilisez le modèle **État de Windows Update** de l'onglet Scripts : voir [Créer un script](#créer-un-script). Il interroge l'appareil lui-même, donc il fonctionne avant même que les rapports ci-dessus aient des données, et ses colonnes sont celles de n'importe quel autre script (voir [Lire les résultats](#lire-les-résultats)).

## Mises à jour winget en attente

L'onglet **Mises à jour** liste, par application, les mises à jour que **winget** dit en attente sur les postes, et l'état de santé de cette collecte. Depuis la même page, un administrateur autorisé à créer des groupes d'appareils déploie les mises à jour choisies : chaque application devient une application Intune obligatoire visant un groupe des postes qui l'ont signalée, et sa règle se termine seule une fois ces postes à jour, ou au bout de 30 jours. Cette fin est le fait de l'outil, pas d'Intune : elle est vérifiée quand un administrateur se connecte, depuis le dossier `config` qui contient la règle (voir [Suivre et terminer une règle de mise à jour](#suivre-et-terminer-une-règle-de-mise-à-jour)).

<img src="docs/screenshots/fr/23-updates.png" alt="Onglet Mises à jour : le panneau de collecte avec les portées appareil et utilisateur connecté, puis les applications ayant une mise à jour en attente, avec leur Id winget, leur portée, la version disponible et le nombre d'appareils" width="780">

### Comment ça marche

Intune seul ne montre pas ce que winget voit sur un poste : ce sont donc les postes qui le rapportent. Deux scripts de détection (les *Remédiations* d'Intune, sans script de remédiation) s'exécutent une fois par jour :

- un **pour l'appareil**, exécuté en SYSTEM : les paquets installés pour tous les utilisateurs (portée appareil) ;
- un **pour l'utilisateur connecté**, exécuté sous son compte : les paquets installés dans le profil de l'utilisateur (portée utilisateur). S'il se trouve exécuté en SYSTEM, il ne lance rien et le signale : winget listerait les paquets de SYSTEM, pas ceux de l'utilisateur.

Chacun lance `winget upgrade --source winget --scope <portée>` et écrit le résultat en **une seule ligne de JSON** ; l'outil la lit dans Intune (`deviceRunStates`), la regroupe par application (Id winget et portée) et l'affiche. Les scripts ne font que rapporter : ils ne trouvent aucun problème, n'installent rien et n'écrivent rien dans un journal du poste (ils impriment leur ligne, rien d'autre). Les deux apparaissent dans l'onglet **Scripts** comme n'importe quel script de détection, où l'on peut lire leurs sorties brutes.

Si la collecte n'est pas en place, la page le dit et propose **Mettre la collecte en place** (demande `DeviceManagementScripts.ReadWrite.All`) : choisissez les appareils à interroger (groupes, tous les appareils ou tous les utilisateurs) et l'heure de l'exécution quotidienne ; l'outil crée le ou les scripts manquants et les affecte. Un script déjà présent n'est pas créé deux fois : un script au nom du collecteur et dont l'éditeur est *IntuneAppFastDeploy* compte comme le collecteur même si son contenu a été modifié ; un script d'un autre éditeur portant ce nom ne compte pas. Les postes rapportent après leur prochaine exécution.

### Lire la page

Le panneau **Collecte** montre, pour chaque portée, le ou les scripts de détection trouvés, s'ils sont affectés et la date du dernier rapport, puis le nombre d'appareils ayant répondu, ceux qui ont des mises à jour, ceux qui attendent une première exécution, ceux sans rapport récent (de plus de 3 jours), ceux qu'Intune liste sans aucune sortie (*Sans sortie*, par exemple un poste où le script ne s'applique pas) et les erreurs données par winget (absent, trop ancien, en échec, trop lent, réponse incomprise, portée utilisateur lancée en SYSTEM), chacune suivie du code que la plupart des appareils ont donné quand il y en a un (un code de sortie de winget ou une erreur Windows, en `0x…`). Il signale aussi :

- **Non affecté** : le script existe mais ne s'exécute nulle part ; **Affectation inconnue** quand Intune n'a pas laissé l'outil lire ses affectations ;
- **Mal configuré** : le compte sous lequel le script s'exécute ne correspond pas à ses réglages (un script *appareil* exécuté en utilisateur, ou l'inverse). L'outil l'ignore, car il ne peut pas se fier à la portée qu'il rapporte. Supprimez-le dans l'onglet **Scripts**, puis utilisez **Mettre la collecte en place** ici ;
- **Script périmé** : une version du script plus ancienne que celle de l'outil ; ses rapports sont toujours lus. Pour avoir la dernière, supprimez-le dans l'onglet **Scripts**, puis utilisez **Mettre la collecte en place** ici ;
- les appareils à **liste tronquée**, les **rapports illisibles** et les **entrées ignorées** (voir plus bas).

En dessous, une ligne par application et par portée : le nom avec son Id winget en dessous, la portée (*Appareil* ou *Utilisateur* ; le libellé complet s'affiche au survol), la version la plus haute disponible (avec les versions installées et le nombre d'appareils pour chacune), le nombre d'appareils. **Appareils**, sous le nom (il reste visible dans une fenêtre étroite), ouvre les appareils qui rapportent cette mise à jour, avec leur utilisateur, la version installée et l'heure de leur rapport. Dans la portée utilisateur, l'utilisateur est le nom que le poste a lui-même rapporté (la colonne indique *Utilisateur (selon le poste)*) : il est affiché, jamais pris pour acquis ; un rapport de plus de 3 jours est marqué *rapport ancien*. La recherche porte sur les noms et les Id ; **Recharger** relit Intune (les réponses sont gardées quelques minutes).

<img src="docs/screenshots/fr/24-updates-devices.png" alt="Une application de l'onglet Mises à jour ouverte : les appareils qui rapportent la mise à jour, avec utilisateur, version installée et heure du rapport" width="780">

### Déployer une mise à jour

Avec les autorisations des [postes choisis un par un](#choisir-les-postes-un-par-un) (`Group.ReadWrite.All` et `Device.Read.All`), chaque ligne de la liste a une case. Sans elles, la page se lit comme ci-dessus, avec une note **Verrouillé** indiquant ce qu'il faut accorder.

- **Cochez une application** pour la mettre à jour sur **tous les postes qui l'ont signalée** (*Tous les appareils concernés* sous son nom).
- **Ouvrez ses appareils** (**Appareils**) et cochez-en certains pour la mettre à jour **sur ceux-là seulement** (*2 appareil(s) choisi(s)*). Décocher un appareil d'une application cochée en entier garde tous les autres.
- La case de l'en-tête coche toutes les applications que la recherche affiche.

Une barre sous la liste compte ce qui est choisi (*2 application(s) · 5 appareil(s)*). **Mettre à jour…** ouvre dans la barre une confirmation qui liste chaque application, sa portée, la version qu'elle apporte et son nombre d'appareils, et signale quand une application *ajoute des appareils à la règle existante*. **Déployer les mises à jour** lance l'opération.

<img src="docs/screenshots/fr/25-updates-picked.png" alt="Onglet Mises à jour : 7-Zip coché pour tous les appareils concernés, Notepad++ ouvert avec deux de ses trois appareils cochés, et la barre sous la liste qui compte 2 applications et 5 appareils avec le bouton Mettre à jour" width="780">

Les applications sont alors traitées **l'une après l'autre, chacune séparément** : une application Intune, un groupe et un résultat par application, jamais une seule commande pour plusieurs. Un panneau montre chacune *En attente*, *En cours* (avec l'étape en cours), *Terminé* (avec **Voir la règle**), *Échec* (avec la raison) ou *Non tenté* (quand la session a expiré avant). Une application en échec n'arrête pas la suivante et ne laisse rien derrière elle dans Intune : une application ou un groupe créé pour elle est supprimé de nouveau. Quand Intune refuse de supprimer cette application, sa règle est gardée, sans appareils, et listée sous **Règles de mise à jour actives** : un déploiement ultérieur de la même application la complète (son groupe, ses appareils, son affectation), et **Terminer maintenant** supprime l'application. Sans déploiement ultérieur, elle expire 30 jours après sa création, ce qui supprime l'application. Si le déploiement a échoué avant que la règle soit enregistrée (pendant l'envoi), l'application ne cible personne et le journal du conteneur la nomme : supprimez-la dans le portail Intune. Les postes sans objet Microsoft Entra ne peuvent pas entrer dans un groupe : ils sont nommés sous leur application (*1 appareil(s) n'ont pas pu être ajoutés : …*), et quand aucun ne le peut, rien n'est créé. Une fois le déploiement fini, la liste et les règles sont relues.

<img src="docs/screenshots/fr/26-updates-pushed.png" alt="Onglet Mises à jour après un déploiement : le panneau Déploiement des mises à jour montre 7-Zip et Notepad++ terminés, chacun avec un lien Voir la règle, et les règles de mise à jour actives listent maintenant 7-Zip, Google Chrome et Notepad++" width="780">

**Ce que le serveur vérifie.** Le navigateur ne dit que quelle application (Id winget et portée) et quels postes. Le serveur vérifie chaque Id, refuse un poste qui n'a pas signalé cette mise à jour à la collecte (en relisant Intune quand ce qu'il a date de plus de cinq minutes), et prend la version à installer et le nom dans ce que les postes ont rapporté, jamais dans le navigateur. Dans la portée machine, la version est la plus haute que rapportent les postes déployés (les rapports de plus de 3 jours ne comptent que si tous le sont). Dans la portée utilisateur, où ce que rapporte un poste est entre les mains de son utilisateur, c'est la version que la plupart des postes déployés ont rapportée (la plus basse en cas d'égalité ; `2` et `2.0` sont une même version), et jamais une version au-dessus de la plus haute qu'atteignent au moins deux postes au rapport récent : un utilisateur qui rapporte une version gonflée ne peut pas faire échouer la mise à jour sur tous les postes de la règle. Une application qui a déjà une règle reçoit les nouveaux postes ; dans la portée utilisateur, sa version n'est relevée que jusqu'à ce qu'atteignent deux postes, elle y est ramenée si elle était au-dessus (une règle partie du rapport d'un seul poste), et elle reste telle quelle quand aucun deuxième poste ne rapporte l'application ; la confirmation le dit. Deux postes d'une même personne peuvent encore appuyer une version. Au plus **20 applications** par déploiement et **2000 appareils** par application ; la page le signale avant l'envoi.

**Une application qui a déjà une règle active** pour la même portée voit ses postes ajoutés à cette règle au lieu d'une deuxième application Intune. Quand la version signalée est plus haute que celle de la règle, la cible de la règle est relevée aussi : sa description et ses scripts de détection et de condition sont modifiés dans Intune, sans rien renvoyer.

### Comment une mise à jour s'installe

Chaque règle est une application Win32 dans Intune nommée *Update - \<Id winget\> (\<portée\>)*, éditeur *IntuneAppFastDeploy*, dont le contenu est un petit script (`Update-WingetPackage.ps1`, ses réglages intégrés comme données) :

- **Affectée en Obligatoire** à un groupe de sécurité créé pour la règle dans Microsoft Entra ID, *IntuneAppFastDeploy update - \<Id winget\> (\<portée\>)*, notifications masquées. Les membres sont ajoutés par lots de 20. Intune peut mettre jusqu'à une heure à prendre en compte un nouveau membre, et un poste agit à sa prochaine synchronisation.
- **S'exécute** en SYSTEM pour la portée appareil, sous l'utilisateur connecté pour la portée utilisateur.
- **Condition** (règle de configuration requise) : le script demande à winget si le paquet est installé (`winget list --id <Id> --exact`). Là où il ne l'est pas, le poste est *non applicable* et rien ne s'exécute. Quand winget ne peut pas répondre, le poste reste applicable, pour qu'un échec passager ne le compte jamais comme terminé.
- **Installation** : `winget upgrade --id <Id> --exact --scope <portée> --source winget --silent`, conditions du paquet et de la source acceptées, sans interaction, arrêtée au bout de 30 minutes. La réponse de winget devient le code que lit Intune : à jour ou non applicable → réussite, une fois que `winget list` confirme que la version installée est la version visée ou plus récente (winget répond aussi « non applicable » quand une version plus récente existe mais qu'aucun de ses installeurs ne convient à l'appareil, par exemple un manifeste qui ne déclare que la portée utilisateur : rien n'a été installé, donc échec, avec la raison dans le journal) ; redémarrage nécessaire → *redémarrage logiciel* (3010) ; redémarrage lancé → *redémarrage matériel* (1641) ; application en cours d'utilisation, autre installation en cours ou délai dépassé → *nouvelle tentative* (1618, Intune réessaie plus tard) ; tout le reste → échec.
- **Détection** : la mise à jour est installée quand winget liste une version égale ou supérieure à la cible.
- **La désinstallation** ne fait rien (`cmd.exe /c exit 0`) : retirer une mise à jour ne ramènerait pas l'ancienne version.
- Un script de portée utilisateur qui se trouve exécuté en SYSTEM refuse d'agir : winget mettrait à jour le profil de SYSTEM, pas celui de l'utilisateur.
- Comme pour la collecte, winget n'est pris que dans son dossier d'installation, jamais dans le `PATH`, et en SYSTEM il est toujours lancé avec un `PATH` limité à ce dont il a besoin (voir [Ce qu'il vous faut](#ce-quil-vous-faut-1)) et un `TEMP` à lui pour chaque lancement, un nouveau dossier que seuls SYSTEM et les administrateurs peuvent ouvrir, supprimé ensuite : les installeurs qu'il télécharge ne passent jamais par `C:\Windows\Temp`.

Sur un poste, le script écrit `IAFD-Update-<id>.log` (l'Id winget en minuscules, les caractères autres que lettres et chiffres remplacés par `-`, par exemple `IAFD-Update-google-chrome.log`) dans le dossier des journaux de l'Intune Management Extension (`C:\ProgramData\Microsoft\IntuneManagementExtension\Logs`, récupéré par *Collecter les diagnostics*) quand il s'exécute en SYSTEM, et dans le dossier temporaire de l'utilisateur pour la portée utilisateur ; jamais dans `C:\Windows\Temp`. En SYSTEM, rien n'est journalisé si un autre compte que SYSTEM, les administrateurs ou TrustedInstaller est propriétaire de ce dossier ou peut y ajouter des fichiers, ou si le journal est un lien. Le journal repart de zéro au-delà de 1 Mo.

### Suivre et terminer une règle de mise à jour

Sous la liste, **Règles de mise à jour actives** liste les règles (application, Id winget, portée, version visée, appareils, création et auteur), et **Règles de mise à jour terminées** l'historique, la plus récente en premier (200 au plus), avec **Comment** chacune s'est terminée. La colonne **Règle** d'une application mène à sa règle active.

La page d'une règle montre son Id winget, sa portée, la version visée, les appareils de la règle, sa date de création et celle de sa dernière extension (appareils ajoutés ou cible relevée ; les 30 jours comptent à partir de là), son groupe d'appareils et les postes **en attente**, puis le **résultat par poste** tel qu'Intune le rapporte : *À jour*, *Non applicable*, *Échec* (avec le code d'erreur d'Intune), *En attente*, *Pas encore signalé* (un poste de la règle pour lequel Intune ne liste encore rien) ou *Inconnu*, avec l'utilisateur et le dernier contact. Un lien ouvre l'application dans le portail Intune.

<img src="docs/screenshots/fr/27-update-rule.png" alt="Page de la règle de mise à jour de Google Chrome : Id winget, portée, version visée, appareils, groupe d'appareils et postes encore attendus, puis le résultat par poste : échec avec son code d'erreur, en attente, à jour, non applicable et pas encore signalé" width="780">

**Terminer maintenant** (après une question dans la page) supprime l'application Intune et le groupe d'appareils : les postes qui n'ont pas encore installé la mise à jour ne la recevront pas. Il faut les autorisations des groupes, puisque le groupe est supprimé.

Une règle se termine aussi seule, vérifiée à la première connexion d'un administrateur une fois 24 heures passées depuis la dernière vérification complète (ou par **Exécuter maintenant** dans l'onglet [Automatisations](#automatisations)), avec les droits délégués de cet administrateur (comme pour les [désinstallations ponctuelles](#les-règles-ponctuelles-se-terminent-seules)) :

- **Tous les appareils sont à jour** : chaque poste enregistré dans la règle est *À jour* ou *Non applicable* ;
- **Expirée au bout de 30 jours** : 30 jours après la création de la règle ou sa dernière extension (postes ajoutés ou cible relevée), la plus tardive des deux ; l'historique dit combien de postes étaient encore en attente. L'expiration ne dépend pas de la lisibilité du rapport d'Intune, mais il faut qu'un administrateur se connecte, et que la règle soit encore dans `config/updates.json` : d'ici là, l'application reste dans Intune et continue de viser ses postes ;
- **Application supprimée dans Intune** : Intune répond que l'application n'existe pas, et une seconde lecture le confirme.

Une règle dont le rapport ne peut pas être lu est gardée jusqu'à la vérification suivante. Un refus (403) arrête la vérification du jour, retentée à la connexion suivante. Une règle avec un groupe d'appareils est laissée à un administrateur qui peut supprimer des groupes. Une règle étendue par un déploiement pendant qu'elle est jugée est gardée et jugée de nouveau la fois suivante. Si Intune refuse de supprimer l'application, la règle reste et son affectation est remise. Un groupe qu'Entra ID refuse de supprimer est noté dans l'historique (*à supprimer à la main*). Le journal du conteneur reçoit une ligne INFO par fin automatique.

Les règles et leur historique sont conservés dans `config/updates.json`. Ils sont écrits pour qu'une version ultérieure puisse les relire dans Intune (réglages dans le script de détection, description commençant par *Update rule by IntuneAppFastDeploy*, groupe retrouvé par son alias de messagerie `iafd-update-…`), mais cette version ne le fait pas : une instance au dossier `config` vide ne voit pas les règles créées par une autre, qui ne se terminent alors qu'à la main dans le portail Intune.

### Ce qu'il vous faut

- **Licence pour les remédiations.** Les scripts de détection planifiés demandent des licences Windows Enterprise ou Éducation E3/E5 (ou équivalent), côté Intune et pour les appareils, comme dans le portail.
- **Le Programme d'installation d'application avec winget sur les postes**, en version **1.4.3132 ou plus récente** (la première avec `--disable-interactivity`). Les versions plus anciennes sont signalées par *winget est trop ancien*. En SYSTEM, winget n'est pris que dans `Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*`, jamais dans le `PATH`, et il est lancé dans son propre dossier avec un `PATH` qui ne contient que le framework VCLibs dont il a besoin (`Microsoft.VCLibs.140.00.UWPDesktop_*`, pris au même endroit), son propre dossier, `System32` et `Windows` : aucune DLL ne peut venir d'un dossier où un utilisateur peut écrire. La portée utilisateur emploie le winget du Programme d'installation d'application de l'utilisateur.
- **Autorisations** : la section demande `DeviceManagementScripts.Read.All` et `DeviceManagementManagedDevices.Read.All` (voir [Scripts de détection et de remédiation](#scripts-de-détection-et-de-remédiation) et [Inventaire des postes](#inventaire-des-postes)) ; mettre la collecte en place demande `DeviceManagementScripts.ReadWrite.All` ; déployer des mises à jour et terminer une règle demandent `Group.ReadWrite.All` et `Device.Read.All` (voir [Choisir les postes un par un](#choisir-les-postes-un-par-un)). Sans les autorisations de lecture, le sous-onglet winget est **Verrouillé** et indique ce qu'il faut accorder ; l'onglet s'ouvre quand même, sur le [sous-onglet Windows](#le-sous-onglet-windows), si ses autorisations à lui sont accordées. Avec les seules autorisations de lecture, le sous-onglet winget s'ouvre sans le bouton de mise en place et sans les cases pour déployer.

### À savoir

- **Dernière version seulement**, depuis la source `winget` : les paquets du Microsoft Store (`msstore`) ne sont pas listés, ni les versions autres que la dernière.
- **Un jour de retard.** Les postes rapportent une fois par jour, et un poste répond à sa prochaine synchronisation : ce que vous voyez peut dater d'un à deux jours.
- **Environ 2000 caractères par appareil.** Intune garde environ 2048 caractères de la sortie d'un script : la ligne est donc limitée à 2000, en ASCII. Les noms sont retirés d'abord, puis des entrées à partir de la fin de la liste (triée par Id). La page signale une liste coupée (*Appareils à liste tronquée*). Une exécution peut appeler winget jusqu'à trois fois (la version, la liste, et un export quand une Id est coupée par le tableau de winget), chacune limitée à 300 secondes.
- **Ce que le tableau de winget laisse passer.** Le tableau est lu quelle que soit la langue d'affichage du poste. Une ligne dont la version installée contient des espaces est lue par position de colonne, mais sur les lignes contenant un caractère au-delà du latin de base et des lettres européennes courantes (à partir de U+1100 : chinois, japonais et coréen, mais aussi apostrophes typographiques, tirets ou ™) elle ne peut qu'être ignorée, et elle est comptée dans *Entrées ignorées*. Des paquets que winget ne liste que comme *demandant un ciblage explicite* peuvent apparaître quand ce sont les seuls sur le poste.
- **La portée utilisateur reflète le dernier utilisateur qui a exécuté le script sur ce poste**, pas tous ceux qui y ont un profil. Il s'exécute dans le contexte de l'utilisateur connecté.
- Tout ce que les postes écrivent est affiché comme du texte ; le serveur valide chaque Id winget et chaque version, et prend la portée dans le compte sous lequel le script s'exécute, jamais dans sa sortie.
- **Déployer exécute des installeurs communautaires en SYSTEM.** Ce qui s'exécute est l'installeur que le dépôt communautaire de winget indique pour ce paquet, sur chaque poste de la règle ; l'outil n'y vérifie rien. Déployez d'abord sur quelques postes.
- **Une mise à jour n'atteint que les postes qui l'ont signalée**, à leur prochaine synchronisation une fois dans le groupe : comptez un jour pour que les postes la signalent, et quelques heures pour qu'Intune agisse.
- **winget peut être lent.** Une condition ou une détection lance winget deux fois (version, puis liste), chaque fois arrêté au bout de 120 secondes ; une installation est arrêtée au bout de 30 minutes et retentée plus tard par Intune.

## Le sous-onglet Windows

L'onglet **Mises à jour** a trois sous-onglets : **Applications (winget)** (ci-dessus), **Windows** et [**Versions de Windows**](#le-sous-onglet-versions-de-windows). Le sous-onglet **Windows** tient à jour une stratégie de conformité Windows 11 : elle contient la **build minimale** que doit avoir chaque version de Windows 11, et l'outil la relève après chaque mise à jour de sécurité mensuelle, de sorte qu'un poste resté en retard sur les mises à jour Windows apparaisse **non conforme** dans Intune, à peu près comme WSUS le montrait.

<img src="docs/screenshots/fr/28-windows-build.png" alt="Sous-onglet Windows des Mises à jour : la stratégie encore à créer, les versions de Windows 11 avec la build minimale actuelle et proposée, la publication et les appareils en dessous, puis les réglages" width="780">

### Comment le minimum est choisi

Pour chaque version de Windows 11 autorisée (par exemple 24H2 et 25H2), l'outil lit le catalogue des mises à jour de qualité d'Intune et retient la **mise à jour de sécurité mensuelle** la plus récente publiée depuis au moins **N jours** (14 par défaut). La build de cette publication est le minimum proposé : un poste sur une build plus ancienne de la version est *en dessous*. Les publications hors sécurité et hors cycle sont ignorées. Le tableau montre, par version, le minimum actuel de la stratégie, le minimum proposé (avec le KB et la date de la publication), le nombre de postes sur la version et combien sont en dessous ; **Voir les appareils** les liste (nom, utilisateur, version de l'OS, dernière synchro). Les postes sous une version de Windows 11 non autorisée, et ceux qui ne remontent pas leur version d'OS, sont comptés à part ; un poste qui remonte une build sans révision est comparé sur la build seule et compté *sans révision*.

### Les réglages

- **Mode** : *manuel* (vous appliquez la proposition) ou *automatique* (voir plus bas).
- **Délai (jours)** : le temps qui sépare la publication d'une mise à jour du moment où elle devient le minimum.
- **Délai de grâce (jours)** : jours avant qu'un poste non conforme soit marqué comme tel ; utilisé à la création de la stratégie.
- **Versions autorisées** : par défaut, les versions de Windows 11 publiées dans les 90 derniers jours et présentes sur vos postes ; cochez ou décochez. Une version sans publication dans le catalogue garde sa plage actuelle. Seule une version que le catalogue liste, une version de Windows 11 que l'outil connaît (21H2 à 25H2) ou une version déjà autorisée peut être enregistrée ; le catalogue n'est lu (quand la page ne l'a pas déjà chargé) que pour une version qui n'est ni l'une ni l'autre de ces deux dernières, si bien qu'enregistrer les autres réglages n'en a jamais besoin.

Les changements de réglages et chaque modification de la stratégie sont conservés dans un historique, en bas de la page (`config/windowsbuild.json`, 200 entrées).

### La stratégie

**Créer la stratégie** crée la stratégie de conformité *IntuneAppFastDeploy - Windows 11 minimum build* avec une plage de builds par version autorisée. Elle est créée **sans aucune affectation** : aucun poste n'est concerné tant que vous ne l'affectez pas, depuis le même panneau, à des groupes d'appareils ou d'utilisateurs. Affectez-la d'abord à un **groupe pilote** et regardez qui devient non conforme avant d'élargir. Une stratégie qui porte déjà le marqueur de l'outil dans sa description (`[iafd:windows-build]`) est retrouvée et réutilisée : une instance au dossier `config` vide n'en crée donc pas une seconde.

**Vérifiez d'abord l'accès conditionnel** : si une stratégie d'accès conditionnel exige des appareils conformes, un poste qui sort de la conformité perd l'accès aux ressources de l'entreprise. La page répète cet avertissement à côté de la stratégie.

L'outil ne modifie que les plages de builds de la stratégie qu'il a créée. Si le marqueur est retiré de sa description, la page le dit (*Marqueur absent*) et l'outil n'y écrit plus rien tant que le marqueur n'est pas remis. Comme une écriture remplace toutes les plages de la stratégie, l'outil refuse aussi de modifier les plages (à la main ou automatiquement) tant que l'une d'elles ne peut pas être renvoyée telle quelle, par exemple une version qui n'est pas un numéro de version : corrigez-la dans le portail Intune.

### Appliquer la proposition à la main

**Appliquer la proposition** montre d'abord un **aperçu** : la plage de chaque version avant et après (une **baisse** est signalée comme telle), les plages qui seraient supprimées, et les postes Windows 11 qui resteraient **sans plage** (sur une version que vous avez décochée ou que le catalogue ne liste pas) et deviendraient donc non conformes. La confirmation applique exactement ce qui a été montré : si la stratégie ou la proposition a changé entre-temps, la page le dit et montre le nouvel aperçu à la place. Une application qui laisserait la stratégie sans aucune plage est refusée. Une plage est écrite par version autorisée ; les plages ajoutées à la main dans le portail sont remplacées (l'historique garde les plages d'avant).

### Mode automatique

En mode **automatique**, l'outil relève de lui-même les plages de la stratégie, une fois par jour, sans que personne n'appuie sur un bouton.

- **Quand** : à la première connexion d'un administrateur dont le jeton porte les autorisations du sous-onglet (`DeviceManagementConfiguration.ReadWrite.All` et celle de l'inventaire des postes), puis à la première connexion une fois 24 heures écoulées depuis la dernière vérification terminée. La vérification tourne en arrière-plan : la connexion ne l'attend pas. Rien ne se passe tant que personne ne se connecte (l'heure quotidienne de l'onglet [Automatisations](#automatisations) n'agit sur rien dans Intune, et aucun jeton n'est conservé). En mode manuel, rien n'est lu.
- **Ce qu'il fait** : il lit le catalogue, la stratégie et l'inventaire des postes (qui décide des versions par défaut), et relève chaque plage que la stratégie a déjà quand le minimum proposé pour sa version est plus haut. Deux plages d'une même build relevées à la même publication n'en font plus qu'une (même couverture) ; aucune plage n'est autrement supprimée. C'est une seule modification de la stratégie. L'historique reçoit une ligne marquée *automatique* qui nomme le compte dont la connexion a lancé la vérification, avec les plages avant et après, le compte qui a choisi en dernier le mode, le délai ou les versions autorisées (*réglages choisis par*), et le nombre d'appareils des versions relevées désormais sous le nouveau minimum (écrit aussi dans le journal du conteneur). Il n'y a ni aperçu ni plafond : affectez d'abord la stratégie à un groupe pilote, et donnez du temps aux postes avec le délai et le délai de grâce.
- **Ce qu'il ne fait jamais** : baisser une plage, ajouter une première plage pour une version, supprimer une plage, toucher une stratégie qui ne porte pas le marqueur (`[iafd:windows-build]`), ni créer la stratégie. La première plage d'une version s'écrit toujours par une application manuelle (**Créer la stratégie** les écrit). Passer en automatique n'applique rien tout de suite : c'est la vérification suivante qui le fait.
- **Ce qu'il dit de ce qu'il laisse** : chaque version autorisée dont la plage reste telle quelle (pas encore de plage, proposition plus basse que la plage, aucune publication assez ancienne) a une ligne INFO dans le journal du conteneur.
- **En cas d'échec** : une erreur Graph ou une session expirée termine la vérification sans la compter ; la connexion suivante réessaie, et le journal du conteneur dit pourquoi (statut HTTP et code Graph, jamais un jeton).

### Ce qu'il faut

- L'autorisation `DeviceManagementConfiguration.ReadWrite.All` (elle lit le catalogue et écrit la stratégie ; la variante en lecture seule ne permet pas d'appliquer) et celle de l'[inventaire des postes](#inventaire-des-postes), qui donne les comptes par version. Sans elles, le sous-onglet est **Verrouillé** et dit quoi accorder ; l'onglet **Mises à jour** s'ouvre dès qu'un de ses trois sous-onglets est utilisable.
- Des postes qui remontent leur version d'OS à Intune. Le parc est supposé tourner sous Windows 11 uniquement ; une build de 22000 ou plus est lue comme Windows 11. Un poste qui n'est pas sous Windows 11 (Windows 10, par exemple) et que la stratégie vise est non conforme : la page compte ces postes dans une note sous les versions.

<img src="docs/screenshots/fr/29-windows-build-apply.png" alt="Sous-onglet Windows après création de la stratégie, affectation d'un groupe pilote, un délai plus court et une version laissée de côté : l'aperçu de l'application liste le relèvement de la build minimale, la plage qui serait supprimée et les sept postes Windows 11 qui resteraient sans plage" width="780">

## Le sous-onglet Versions de Windows

Le sous-onglet **Versions de Windows** de **Mises à jour** répond à une question : **quels PC sont en retard sur Windows, et pourquoi ?** Il liste chaque appareil Windows géré par Intune, avec la version de Windows qu'il exécute, la mise à jour de sécurité mensuelle qu'il a atteinte, son retard, la personne à contacter et un lien vers l'appareil dans le portail Intune. Il ne fait que **lire** : pour forcer une mise à jour, ouvrez l'appareil depuis son nom et utilisez **Synchroniser** ou **Redémarrer** ; l'outil n'envoie rien à un appareil ni aucun message à un utilisateur.

<img src="docs/screenshots/fr/30-windows-versions.png" alt="Sous-onglet Versions de Windows de Mises à jour : un résumé par version de Windows avec la fin de support, puis la liste des PC, les plus en retard d'abord, avec utilisateur, build, niveau de correctif, retard, vulnérabilités exploitées non corrigées, dernière synchro et état" width="780">

### Ce que montre la liste

- **Par version** : pour chaque version trouvée dans l'inventaire (Windows 11 25H2, 24H2, 23H2, Windows 10, *Version non remontée*, puis *Windows Server*), le nombre d'appareils, combien sont à jour, en retard, indéterminés ou hors support, et la **fin de support** de la version quand le catalogue d'Intune en donne une (*Dépassée* une fois passée).
- **Appareils**, une ligne chacun, **les plus en retard d'abord** : le nom de l'appareil (un lien vers sa page du portail Intune, ouverte dans un nouvel onglet), l'utilisateur principal (nom et adresse e-mail, de quoi le contacter), la version de Windows et la build (`osVersion`), le **niveau de correctif** (la mise à jour de sécurité mensuelle la plus récente que l'appareil a atteinte, avec son mois et son KB), **Retard** (combien de mises à jour de sécurité mensuelles publiées depuis au moins N jours lui manquent, et le mois de la plus ancienne), **Correctifs manquants**, la dernière synchronisation avec Intune en nombre de jours, et l'**état**. **Détail** ouvre, par appareil, l'édition de Windows, la version remontée à Intune, les vulnérabilités exploitées (numéros CVE) non corrigées et, quand le script ci-dessous est déployé, ce que l'appareil a rapporté.
- **Correctifs manquants** regarde toutes les mises à jour de sécurité qui manquent à l'appareil, **y compris celles hors cycle et celles publiées il y a moins de N jours** : il affiche **Exploitée** quand l'une d'elles corrige une vulnérabilité que Microsoft indique comme exploitée, et la gravité la plus haute parmi elles (Faible, Modérée, Importante, Critique), toutes deux tirées du catalogue. Un PC qui n'a pas le correctif d'une vulnérabilité exploitée publié il y a trois jours est signalé alors qu'il n'est pas encore compté en retard.
- Au-delà de 200 appareils, la liste en montre 200 à la fois (**Afficher … de plus**).

### Comment le retard est décidé

Un appareil est **en retard** quand une mise à jour de sécurité mensuelle de sa version de Windows a été publiée il y a au moins **N jours** et que sa build est en dessous. N est le **délai du sous-onglet Windows** (réglage *Délai (jours)*, 14 par défaut) : les deux sous-onglets utilisent le même délai, mais le sous-onglet Windows compare la build seule, si bien qu'ils peuvent différer sur les PC en hotpatch, Windows 10 et les serveurs ; la page rappelle la valeur utilisée. Le **niveau de correctif** est la mise à jour de sécurité mensuelle la plus récente du catalogue que la build de l'appareil a atteinte. Un appareil sur une révision ultérieure hors sécurité ou hors cycle garde le niveau de correctif de la mise à jour de sécurité qui la précède.

Les états, dans l'ordre où la liste les trie (du pire au meilleur) :

1. **Hors support** : la fin de support de sa version est passée. Synchroniser ou redémarrer n'y changera rien, il faut une mise à jour de fonctionnalités ; cet état passe avant tous les autres quel que soit le niveau de correctif.
2. **En retard** : comme ci-dessus ; parmi eux, ceux à qui il manque le plus de mises à jour d'abord. Un PC plus ancien que la plus vieille version que le catalogue contient pour sa build n'a aucune de celles qu'il liste : il est montré en retard d'**au moins** autant (*au moins 3*, avec la raison *plus ancienne que le catalogue*), et passe avant un PC à qui il en manque exactement autant.
3. **Indéterminé** : l'outil ne sait pas, et dit pourquoi : *aucune version remontée*, *build sans révision* (l'`osVersion` ne porte pas de révision), *catalogue non lu*, *build absente du catalogue*, *plus ancienne que le catalogue* (plus ancienne que toutes les versions que contient le catalogue, dont aucune n'est encore plus ancienne que le délai), ou *révision absente du catalogue : sans doute un hotpatch*. Un PC n'est jamais dit à jour quand l'outil ne peut pas le savoir.
4. **À jour**.

Deux indicateurs sont indépendants de l'état : **Synchro arrêtée** (aucune synchronisation avec Intune depuis plus de 7 jours, ou jamais : un PC qui ne se synchronise plus ne peut pas être mis à jour, il est éteint, perdu ou hors réseau) et **Exploitée** (ci-dessus). **Redémarrage requis** vient du script ci-dessous.

Les appareils sous Windows 10 ont leur propre groupe (*Windows 10 22H2*) : ce sont exactement les PC à repérer. Leur niveau de correctif est lu de la même façon si le catalogue liste des révisions de Windows 10, sinon ils sont *Indéterminés*.

### Hotpatch

Intune active le hotpatch par défaut sur les appareils éligibles (Windows 11 Entreprise 24H2 ou plus récent, avec la sécurité basée sur la virtualisation en marche). Huit mois sur douze, ils installent la mise à jour de sécurité **sans redémarrer**, et la révision qu'ils rapportent peut ne pas être celle de la mise à jour cumulative du mois dans le catalogue. L'outil traite les deux cas :

- une révision que le catalogue liste est lue comme ci-dessus, qu'elle vienne d'un hotpatch ou d'une mise à jour cumulative ;
- une révision que le catalogue ne liste pas n'est **jamais jugée en retard d'après sa build seule**. Quand le rapport **État de Windows Update** de l'appareil (ci-dessous) porte sur cette build et cette révision exactes, indique que la dernière mise à jour installée est cette build, donne le mois par lequel commence le titre de cette mise à jour (`LastUpdateMonth` : `2026-11` pour « 2026-11 Security Hotpatch Update… »), et ne dit pas que le hotpatch est désactivé, c'est le rapport qui tranche : le niveau de correctif est la mise à jour de sécurité mensuelle de cette build publiée ce mois-là (la plus ancienne, si le catalogue en listait deux), et chaque mise à jour de sécurité publiée après elle manque. La date d'installation n'entre pas en compte : un PC éteint le jour du Patch Tuesday installe la mise à jour du mois précédent pendant celui-ci. Sinon (pas de mois, un rapport d'une ancienne copie du script, ou aucune mise à jour de ce mois dans le catalogue) l'appareil est **Indéterminé**, avec la raison *révision absente du catalogue : sans doute un hotpatch* ;
- les appareils connus pour être en hotpatch portent un badge **Hotpatch**.

La page replie une note, **Où vérifier le hotpatch**, qui indique où regarder, avec les noms du centre d'administration Microsoft Intune : la valeur par défaut du locataire (**Administration du locataire → Windows Autopatch → Gestion du locataire**, onglet **Paramètres du locataire**), les stratégies de mise à jour qualité, qui l'emportent sur cette valeur (**Appareils → Mises à jour Windows**, onglet **Mises à jour qualité**), le **Rapport de mises à jour qualité Hotpatch** d'Intune (**Rapports → Windows Autopatch → Mises à jour de qualité Windows**), l'appareil lui-même (**Paramètres → Windows Update → Options avancées → Stratégies de mise à jour configurées**) et le détail par appareil issu du script.

### Fin de support

La date est celle du **catalogue des mises à jour d'Intune**, une par version de Windows (`endOfSupportDate` des mises à jour de fonctionnalités) ; l'outil n'a pas de table à lui : si le catalogue ne donne pas de date, aucune n'est affichée. Les dates de Microsoft diffèrent selon l'édition : Windows 11 24H2 Famille et Professionnel ont pris fin en octobre 2026, Entreprise et Éducation prennent fin en octobre 2027. La page le dit à côté des dates, et le détail de chaque appareil donne son **édition** pour les distinguer.

### Windows Server

Windows Server 2025 partage la build 26100 avec Windows 11 24H2, et les dates du catalogue ne sont pas celles d'un serveur. Un appareil dont l'édition indique un serveur (`skuFamily`) est listé dans son propre groupe, **Windows Server**, en dehors des comptes de PC des versions de Windows, et **n'a jamais d'utilisateur à contacter**, sauf si sa build est l'une de celles que l'outil connaît pour les PC (une version de Windows 11, ou une build de Windows 10 ou 11 du catalogue) sans être l'une de celles de Windows Server (14393, 16299, 17134, 17763, 18362, 18363, 19041, 19042, 20348, 20349, 25398, 26100) : un tel appareil reste avec les PC. Un serveur sur une build que l'outil ne connaît pas (un Windows Server plus récent), ou dont la version ne peut pas être lue, reste un serveur.

### Les colonnes issues du script

Un redémarrage en attente, l'état et le type de démarrage du service Windows Update, le résultat de la dernière tentative de mise à jour cumulative, le dernier KB installé, son mois et les jours écoulés, la date du rapport, si la stratégie de hotpatch est appliquée et si la sécurité basée sur la virtualisation fonctionne viennent du modèle **État de Windows Update** de l'onglet Scripts (voir [Créer un script](#créer-un-script)). Pour les avoir :

1. Dans **Scripts → Nouveau script**, partez du modèle **État de Windows Update** et affectez-le à vos PC, d'abord un groupe pilote ; un appareil apparaît après avoir exécuté le script, ce qui peut prendre un jour.
2. Rien d'autre à régler : le sous-onglet retrouve le script déployé **par son contenu**, quel que soit le nom qu'on lui a donné. S'il existe plusieurs copies, leurs rapports sont fusionnés et le rapport le plus récent de chaque appareil l'emporte. Un rapport de plus de 3 jours est marqué *pas récent*, avec sa date.

Lire les scripts demande l'autorisation Scripts (voir plus bas) ; sans elle, ou tant qu'aucun appareil n'a rapporté, les colonnes sont omises et la page dit quoi accorder ou déployer. La liste elle-même ne dépend pas du script.

### Le suivi

- **Lien du portail** : le nom de l'appareil ouvre sa page dans le portail Intune, où se trouvent **Synchroniser** et **Redémarrer**.
- **Filtres** : version de Windows, état (hors support, en retard, indéterminé, à jour), recherche de texte sur l'appareil et l'utilisateur, et les cases *Vulnérabilité exploitée non corrigée*, *Redémarrage requis* et *Synchro arrêtée*.
- **Copier les adresses e-mail** copie les adresses des appareils affichés (après les filtres), chacune une fois, séparées par des points-virgules pour être collées dans le champ À d'un message ; si le navigateur refuse le presse-papiers, les adresses sont montrées dans une zone où les copier.
- **Exporter en CSV** enregistre les lignes affichées (après les filtres), dans la langue de la page, une colonne pour chacun de : appareil, utilisateur, e-mail, version de Windows (comme la liste la nomme : *Windows 11 24H2*, *Windows Server*, *Version non remontée*), build, version remontée à Intune, état, raison, mois et KB du correctif, versions de retard, plus ancien manquant, CVE exploitées, gravité, fin de support, dernière synchro, synchro arrêtée, hotpatch, sécurité basée sur la virtualisation, redémarrage en attente, état et type de démarrage du service Windows Update, dernier résultat, dernier KB, mois de la dernière mise à jour, jours depuis la dernière mise à jour, date du rapport, édition et lien du portail. États, raisons, gravités et Oui/Non sont écrits comme la page les affiche ; dates et mois restent sous la forme `2026-11-20T10:00:00Z` et `2026-11`. Le séparateur suit la langue, comme dans l'export des Scripts (`;` en français, `,` en anglais). Un export prend au plus 100 000 appareils : filtrez la liste quand elle en montre davantage. Les cellules qui commencent par `=`, `+`, `-`, `@`, une tabulation ou un retour chariot sont précédées d'une apostrophe, pour qu'un nom d'appareil ou d'utilisateur ne s'exécute pas comme une formule dans un tableur.
- Le catalogue, l'inventaire et les rapports sont lus dans Intune et gardés quelques minutes (le catalogue et l'inventaire sont partagés avec le sous-onglet **Windows**) ; **Recharger** les relit.

### Ce qu'il faut

- L'autorisation `DeviceManagementConfiguration.Read.All` (le catalogue des mises à jour ; la variante `ReadWrite` convient aussi) et celle de l'[inventaire des postes](#inventaire-des-postes). Rien n'écrit ici : un administrateur qui n'a que des droits de lecture peut ouvrir la page. Sans elles, le sous-onglet est **Verrouillé** et dit quoi accorder.
- Pour les colonnes issues du script : `DeviceManagementScripts.Read.All` (voir [Scripts de détection et de remédiation](#scripts-de-détection-et-de-remédiation)) ; sans elle, le reste de la page fonctionne.
- Des appareils qui remontent leur version d'OS à Intune. Le nom et l'adresse e-mail de l'utilisateur principal et l'édition de Windows sont lus dans les appareils gérés (`userDisplayName`, `emailAddress`, `skuFamily`).

## Applications winget

Deux sous-onglets de **Mises à jour** déploient des paquets du catalogue communautaire winget comme applications Intune, sans installeur à télécharger : winget les installe sur chaque poste.

- **Catalogue winget** : cherchez un nom, un éditeur ou un Id (chaque mot doit correspondre), choisissez l'édition et la langue (prise d'après les [langues préférées](#applications-automatisées)), dites pour qui il s'installe (tout le poste, en SYSTEM, ou l'utilisateur connecté), et choisissez les groupes pilotes et de production comme pour toute nouvelle application. **Déployer** crée une application Win32 nommée *winget - \<nom\> (\<Id\>)*, éditeur *IntuneAppFastDeploy*, dont le script lance `winget install --id <Id> --exact --source winget --silent` (avec `--locale` quand une langue est choisie) et vérifie avec `winget list` que la version exigée est bien là. Sa désinstallation lance `winget uninstall`.
- **Apps winget déployées** : les applications winget de l'outil dans Intune, retrouvées par le marqueur `[iafd:winget-app]` qui ouvre leur description (leurs réglages sont dans leur script de détection : une autre instance les retrouve aussi), avec la version qu'elles exigent et la dernière du catalogue. **Passer à la dernière version** fait de cette version celle que les postes doivent atteindre.
- **L'automatisation *Applications winget à jour*** (page [Automatisations](#automatisations)) fait de même pour chacune à la première connexion de la journée, ou avec **Exécuter maintenant**. Aucun paquet n'est renvoyé : le script de détection et la version changent, et les postes qui ont une version plus ancienne relancent l'installation, qui la met à jour.
- **Garder à jour**, sur chaque ligne, retire une application de cette automatisation (son Id est gardé dans `config/automations.json`) : elle reste à la version qu'elle exige tant que vous ne la changez pas vous-même.
- **Dans l'inventaire des postes**, un badge *winget* à côté d'un logiciel signifie que le catalogue a un paquet du même nom (comparé sans version ni architecture : `7-Zip 24.09 (x64)` devient `7-Zip`). C'est approximatif : Intune ne dit pas comment un logiciel a été installé. Le badge ouvre le catalogue winget sur ce paquet.
- Le script des postes reprend celui des règles de mise à jour winget (même durcissement : winget pris dans son dossier d'installation seulement, portée utilisateur refusée en SYSTEM, journal dans le dossier des journaux d'Intune) : `Install-WingetPackage.ps1`.

<img src="docs/screenshots/fr/35-winget-catalog.png" alt="Catalogue winget : VLC trouvé, sa portée et ses groupes choisis avant Déployer" width="780">

<img src="docs/screenshots/fr/36-winget-apps.png" alt="Apps winget déployées : VLC avec la version qu'elle exige et la dernière du catalogue" width="780">

## Automatisations

L'onglet **Automatisations** liste ce que l'outil fait tout seul. Aujourd'hui, ce sont les trois vérifications quotidiennes : terminer les [désinstallations](#suivre-et-terminer-une-désinstallation) finies, terminer les [règles de mise à jour winget](#suivre-et-terminer-une-règle-de-mise-à-jour) et relever le [build minimal de Windows](#mode-automatique).

- **Chaque ligne** indique son état (*Faite aujourd'hui*, *En attente d'une connexion*, *En cours*, *Désactivée*), sa dernière exécution avec son résultat, et quand elle s'exécutera ensuite. Une vérification que votre compte ne peut pas exécuter est marquée **Verrouillé**, avec les permissions à accorder.
- **L'interrupteur** active ou désactive une automatisation. Désactivée, elle ne démarre plus à la connexion, et **Exécuter maintenant** la refuse. Changer l'interrupteur vérifie d'abord qu'Intune vous donne un rôle (une petite lecture des applications), comme les autres réglages locaux.
- **Exécuter maintenant** lance la vérification tout de suite avec votre compte, même si elle a déjà tourné aujourd'hui, une fois qu'Intune a montré qu'il vous donne un rôle. Deux exécutions d'une même vérification ne se chevauchent jamais, et une vérification ne peut être lancée ainsi qu'une fois toutes les 5 minutes. La page suit l'exécution et affiche son résultat dans l'historique quand elle se termine.
- **L'historique** liste chaque exécution, de la plus récente à la plus ancienne : ce qui l'a démarrée (une connexion, **Exécuter maintenant**, ou l'heure quotidienne quand l'outil agit seul), le compte (ou *L'outil*), quand, et comment elle s'est terminée. *Terminée* ; *Pas terminée*, reprise à la prochaine connexion ; *Permissions manquantes* ; ou *Erreur*. Les 200 dernières exécutions sont gardées dans `config/automations.json`.
- **L'heure quotidienne** fixe l'heure et le fuseau horaire du passage quotidien de l'outil. Ce passage regarde les certificats de l'[inscription mail](#linscription-mail) et de l'[identité propre de l'outil](#agir-sans-personne-connecté), pour prévenir avant leur expiration, et cherche une nouvelle version des [applications automatisées](#applications-automatisées) : cette vérification ne lit que des sources publiques, jamais Intune. Il n'agit dans Intune que pour les automatisations confiées à l'[identité propre de l'outil](#agir-sans-personne-connecté) ; toute autre vérification s'exécute avec le compte du premier administrateur qui se connecte chaque jour, ou avec le vôtre quand vous cliquez sur **Exécuter maintenant**.
- **Une vérification qui s'arrête sur une erreur** peut envoyer une [notification](#notifications).

### Applications automatisées

Une application automatisée suit une source (un paquet winget, les publications d'un dépôt GitHub, ou un lien fixe de l'éditeur) et publie chaque nouvelle version comme une nouvelle version de son application Intune, d'abord sur ses groupes pilotes.

**En créer une.** Sur la page Automatisations, **Nouvelle application automatisée**, ou sur l'écran de mise à jour d'une application, *la trouver dans winget, sur GitHub ou par un lien* :

1. Choisissez une source. Dans le catalogue winget, tapez un nom, un éditeur ou un Id : chaque mot doit correspondre. winget liste à part certaines éditions (Firefox, Firefox ESR, Developer Edition) et certaines langues (`Mozilla.Firefox.fr`) : choisissez l'édition, la langue est choisie d'après les **langues préférées** (réglées sur la page Automatisations, par exemple `fr-FR, en-US` ; une automatisation peut avoir les siennes). Ou donnez un dépôt GitHub et le motif de son fichier (`*-x64.msi`), ou un lien fixe de l'éditeur.
2. **Préparer** : l'outil demande lui-même à la source sa dernière version (jamais un lien envoyé par la page), la télécharge, contrôle son SHA-256 et ouvre l'écran de revue habituel, rempli d'après l'installeur et ce que dit la source. Un encadré montre la source, la version, le site de téléchargement et le signataire, et ce qui manque encore.
3. Publiez-la avec **Suivre cette source** cochée. Le site et le signataire de ce fichier sont épinglés, et ce que vous avez changé par rapport à la proposition est gardé pour toutes les versions suivantes.

**La page d'une application automatisée** montre sa source, son application dans Intune, la version publiée, ce qui est épinglé, et sa dernière version avec son état : *À jour*, *En attente* (trop récente), *Prête à publier*, *A besoin de vous*, *Bloquée*, *En pilote* ou *Erreur*. **Confirmer** accepte un autre site de téléchargement, un certificat renouvelé, ou un fichier pour lequel la source ne donne pas de SHA-256. **Ouvrir la dernière version** ouvre la revue de cette version, pour compléter ce qui manque. On y règle aussi les langues préférées, les jours en pilote, les installations nécessaires, les échecs tolérés, l'âge d'une version et le nombre de versions publiées par jour. **Oublier** arrête de suivre la source et laisse l'application dans Intune telle qu'elle est. Sur l'écran de mise à jour d'une application automatisée, **Préparer sa dernière version** ne demande pas de lien.

<img src="docs/screenshots/fr/33-automated-new.png" alt="Nouvelle application automatisée : le catalogue winget cherché pour firefox, Firefox choisi, son édition et sa langue choisie d'après les langues préférées" width="780">

<img src="docs/screenshots/fr/34-automated-app.png" alt="Une application automatisée qui attend une confirmation : sa nouvelle version vient d'un autre site de téléchargement" width="780">

Comment elle tourne ensuite :

- **Chaque jour, à l'heure quotidienne**, sans jeton, l'outil demande à la source sa dernière version. Une version plus récente est téléchargée, contrôlée et lue, et son formulaire est rempli : depuis l'installeur, depuis ce que dit la source (commutateurs silencieux, portée, code produit MSI, entrée de désinstallation), et depuis les réglages donnés une fois par une personne. Le fichier est ensuite supprimé.
- **Les contrôles s'appliquent toujours**, aucun réglage ne les désactive :
  - jamais de version plus ancienne que celle publiée ;
  - une version n'est prise qu'une fois âgée d'au moins 48 heures (24 au minimum), comptées à partir du premier jour où l'outil l'a vue ; seule la date d'une publication GitHub compte d'elle-même, la date d'un manifeste winget étant écrite par qui le soumet ;
  - le fichier doit avoir le SHA-256 annoncé par la source ; une source qui n'en donne pas (un lien fixe, une publication GitHub sans empreinte) demande la confirmation d'une personne ;
  - le signataire épinglé à la première publication doit le signer : un autre bloque la version, le même avec un nouveau certificat demande une confirmation. L'outil lit qui a signé le fichier mais ne vérifie pas la signature elle-même : ce contrôle ne va pas plus loin que le SHA-256 et le site ;
  - un fichier venu d'un autre site qu'avant demande une confirmation ;
  - au plus une version par jour est publiée (trois au maximum).
- **À la prochaine connexion d'un administrateur**, ou avec **Exécuter maintenant** sur la ligne *Applications automatisées*, une version qui a passé les contrôles est publiée avec ce compte : téléchargée de nouveau (elle doit avoir le même SHA-256), son formulaire reconstruit d'après l'application telle qu'elle est dans Intune, puis publiée comme le fait l'écran de revue, en nouvelle version qui remplace l'actuelle, sur les groupes pilotes. Une version à laquelle il manque un réglage attend, et la notification dit lequel.
- **Après le pilote** (3 jours par défaut), elle passe en production quand au moins un poste l'a installée et qu'aucun n'a échoué. Un pilote sur lequel aucun poste n'a rien remonté n'est jamais pris pour un succès.
- Tout est gardé dans `config/automations.json`, à côté des autres automatisations.

Le jour du dernier passage et la dernière vérification terminée de chaque automatisation sont gardés dans `config/automations.json`. Redémarrer le conteneur ne relance donc pas une vérification faite il y a moins de 24 heures.

Si deux conteneurs reçoivent le même dossier `config`, un seul fait le passage quotidien, grâce à un fichier de verrou, `config/.scheduler.lock`. L'autre l'indique sur la page. Donnez tout de même un dossier à chaque conteneur : les fichiers de `config` ne sont pas verrouillés entre deux conteneurs, et l'un pourrait écraser ce que l'autre vient d'écrire.

<img src="docs/screenshots/fr/31-automations.png" alt="Onglet Automatisations : l'heure quotidienne, les trois vérifications quotidiennes avec leur état, leur interrupteur et Exécuter maintenant, et l'historique avec une exécution lancée par Exécuter maintenant" width="780">

### Agir sans personne connecté

Par défaut, rien n'agit dans Intune sans une personne : la publication d'une nouvelle version attend la prochaine connexion d'un administrateur. Deux automatisations peuvent aussi être exécutées par l'outil lui-même à l'heure quotidienne : **Applications automatisées** (publier la nouvelle version sur les groupes pilotes, la promouvoir après le pilote) et **Applications winget** (relever la version que suit une application winget). C'est facultatif, et désactivé tant que le propriétaire du tenant ne l'a pas configuré.

**Réfléchissez avant de l'activer.** Le serveur détient alors un certificat qui lui permet d'agir seul dans Intune. Quelqu'un qui prend le conteneur et ce fichier peut publier une application sur les postes de vos groupes pilotes et de production, et une application s'exécute en SYSTEM. Ne l'activez que si le serveur est protégé comme un compte administrateur. Une autorisation *Application* couvre tout le tenant : ne comptez pas sur les rôles ni les balises d'étendue Intune pour la limiter.

Ce qui la garde petite :

- **Une inscription à elle**, connectée avec un certificat, jamais un secret. L'outil la refuse si son id est celui de la connexion (`CLIENT_ID`) ou de l'[inscription mail](#linscription-mail).
- **Deux automatisations seulement.** Les vérifications qui terminent les règles de suppression et de mise à jour suppriment des applications et des groupes, et la stratégie de build Windows change la conformité de tous les postes : elles attendent toujours une personne, quoi que dise `config/automations.json`.
- **Elle ne supprime jamais rien.** Toute requête `DELETE` qu'elle enverrait à Microsoft Graph est refusée avant de quitter le serveur. Les anciennes versions d'une application restent dans Intune jusqu'à ce qu'une personne en publie une : cette publication supprime alors, comme d'habitude, celles que son écran de vérification listait. Une publication de l'outil qui échoue en cours de route laisse son application inachevée dans Intune, et le journal du serveur la nomme : supprimez-la depuis le portail Intune.
- **Activée automatisation par automatisation**, sur la page Automatisations, dans **Qui l'exécute** : *Une personne connectée* (par défaut) ou *Aussi l'outil, seul*. Le changement demande un rôle dans Intune, comme les autres interrupteurs, et le journal du serveur garde qui l'a fait.
- **Deux façons de l'arrêter.** **Mettre en pause** sur la page (tout administrateur ayant un rôle dans Intune), et `APP_ONLY_DISABLED: "true"` dans `docker-compose.yml`, qui l'emporte sur la page et l'arrête avant même de demander quoi que ce soit à Entra. Lu dans un fichier (`APP_ONLY_DISABLED_FILE`), il prend effet sans redémarrage.
- **Les contrôles des applications automatisées s'appliquent toujours**, et la première publication d'une application automatisée reste celle d'une personne.
- **Chaque exécution apparaît** dans l'historique comme *L'outil (…)*, déclenchée par *Heure quotidienne* ; une publication ou une promotion envoie sa [notification](#notifications), et une exécution qui échoue ou à qui il manque une permission en envoie une aussi. Le certificat est annoncé 30 jours avant son expiration, de nouveau 7 jours avant, et une fois expiré.

À l'heure quotidienne, après la lecture des sources, l'outil exécute chaque automatisation qui lui est confiée, sauf si elle est désactivée ou a déjà tourné ce jour-là (à la connexion d'une personne, par exemple). Il ne garde son jeton qu'en mémoire, et regarde l'interrupteur de l'environnement et la pause de la page avant chaque requête à Microsoft Graph : l'un comme l'autre arrête une exécution entre deux requêtes.

**La configurer** (le propriétaire du tenant) :

1. **Inscriptions d'applications → Nouvelle inscription**, par exemple *IntuneAppFastDeploy automatisations*, ce tenant uniquement, sans URI de redirection. Son *ID d'application (client)* va dans `APP_ONLY_CLIENT_ID`.
2. **Un certificat, pas de secret.** Comme pour l'inscription mail, créez la clé sur le serveur et ne téléversez que `app-only.cer` dans **Certificats et secrets → Certificats** :

   ```bash
   mkdir -p secrets
   openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes -subj "/CN=IntuneAppFastDeploy automations" -keyout app-only.key -out app-only.cer
   cat app-only.key app-only.cer > secrets/app-only.pem && rm app-only.key
   chown 1000:1000 secrets/app-only.pem && chmod 400 secrets/app-only.pem
   ```

   Montez-le comme secret Docker (`secrets:` dans `docker-compose.yml`) et indiquez `APP_ONLY_CERT_FILE: /run/secrets/app-only.pem`.
3. **Une seule autorisation :** **Autorisations d'API → Ajouter une autorisation → Microsoft Graph → Autorisations d'application → `DeviceManagementApps.ReadWrite.All`**, puis **Accorder un consentement d'administrateur**. Rien d'autre : les deux automatisations n'ont besoin que de celle-là, et l'outil lit les autorisations que porte son jeton, comme pour une personne. Une autorisation manquante apparaît dans l'historique comme *Permissions manquantes*.
4. **Recommandé :** une stratégie d'accès conditionnel pour les identités de charge de travail qui ne laisse cette inscription se connecter que depuis l'adresse du serveur (il faut la licence Microsoft Entra Workload ID), et un coup d'œil de temps en temps à ses connexions dans Entra (**Journaux de connexion → Connexions de principal de service**).
5. `docker compose up -d`. La page Automatisations montre l'identité comme *Prête*, avec son inscription et la fin de son certificat. Choisissez ensuite *Aussi l'outil, seul* sur les lignes voulues.

### Notifications

L'outil envoie un message quand une automatisation s'arrête sur une erreur, au plus une fois par jour pour chaque automatisation et chaque canal. Il en envoie aussi un quand le certificat de l'[inscription mail](#linscription-mail) ou de l'[identité propre de l'outil](#agir-sans-personne-connecté) expire dans 30 jours ou moins, de nouveau 7 jours avant, et une fois expiré. Pour les [applications automatisées](#applications-automatisées), il prévient une fois par version quand une nouvelle version est prête, a besoin d'une personne, est bloquée, est publiée sur le pilote ou passe en production. Ouvrez **Automatisations → Régler les notifications**.

- **Quatre canaux :** e-mail par SMTP, e-mail par Microsoft Graph, Microsoft Teams, et un webhook. Chacun se règle dans l'`environment:` du conteneur. La page l'indique comme *Configuré*, ou nomme les réglages qui manquent. Rien de secret n'est gardé dans `config` ni affiché sur la page. Tout réglage `X` ci-dessous peut aussi être lu dans un fichier, avec `X_FILE` (un secret Docker, monté en lecture seule).
- **Sur la page :** pour chaque canal, activez-le, choisissez ses événements et, pour l'e-mail, ses destinataires (20 au plus). Choisissez ensuite la langue des messages, enregistrez, et cliquez sur **Envoyer un test**. Ouvrir la page, enregistrer et tester vérifient d'abord qu'Intune vous donne un rôle, comme les autres réglages. Un canal accepte un test toutes les 30 secondes et 10 par heure. Les réglages et le dernier résultat de chaque canal sont gardés dans `config/alerts.json`.
- **Un changement n'est jamais silencieux.** Quand quelqu'un enregistre un changement des canaux, les canaux actifs avant reçoivent un message qui dit qui l'a fait. Pour garder les e-mails dans votre organisation, listez ses domaines dans `NOTIFY_ALLOWED_DOMAINS` (par exemple `contoso.com,contoso.fr`) : tout autre destinataire est refusé à l'enregistrement et écarté à l'envoi.
- **Un canal en échec** est réessayé la prochaine fois que la même alerte se présente. Il n'arrête jamais les autres canaux, ni l'automatisation. Son erreur s'affiche sous lui sur la page et dans `docker compose logs app`.

#### E-mail par SMTP

Réglages : `SMTP_HOST`, `SMTP_FROM` (l'expéditeur), `SMTP_PORT` (587, ou 465 avec `SMTP_SECURITY: tls`), `SMTP_SECURITY` (`starttls`, par défaut, ou `tls`), `SMTP_AUTH` (`none`, `password` ou `oauth`), `SMTP_USERNAME`, `SMTP_PASSWORD`. La connexion est toujours chiffrée : un serveur sans TLS, ou dont le certificat n'est pas reconnu, ne reçoit rien.

- **Un relais de votre réseau** qui accepte l'adresse du serveur : `SMTP_HOST` et `SMTP_FROM` suffisent.
- **Un compte avec mot de passe :** ajoutez `SMTP_USERNAME` et `SMTP_PASSWORD_FILE`.
- **Office 365 sans mot de passe** (`SMTP_HOST: smtp.office365.com`, `SMTP_AUTH: oauth`) : l'outil obtient un jeton pour l'[inscription mail](#linscription-mail) et se connecte en tant que `SMTP_USERNAME` avec XOAUTH2. Microsoft retire les mots de passe (authentification de base) du SMTP d'Exchange Online : préférez cette voie.

#### E-mail par Microsoft Graph

Réglages : `GRAPH_MAIL_SENDER`, la boîte aux lettres d'où partent les messages, et l'[inscription mail](#linscription-mail). Chaque message est aussi gardé dans les *Éléments envoyés* de cette boîte.

#### L'inscription mail

Les e-mails par Office 365 ne demandent aucun mot de passe : une inscription d'application Entra à part se connecte avec un certificat. Ce n'est **jamais l'inscription de connexion**, et elle n'a aucune autorisation Intune. Qui vole son certificat peut envoyer des e-mails depuis une boîte aux lettres, et rien d'autre. Le propriétaire du tenant la crée :

1. **Inscriptions d'applications → Nouvelle inscription**, par exemple *IntuneAppFastDeploy mail*, ce tenant seulement, sans URI de redirection. Son *ID d'application (client)* va dans `MAIL_APP_CLIENT_ID` ; le tenant est `TENANT_ID`.
2. **Un certificat, pas de secret.** Créez une clé et un certificat sur le serveur, puis chargez `mail.cer` dans **Certificats et secrets → Certificats**. La clé privée ne quitte jamais le serveur :

   ```bash
   mkdir -p secrets
   openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes -subj "/CN=IntuneAppFastDeploy mail" -keyout mail.key -out mail.cer
   cat mail.key mail.cer > secrets/mail.pem && rm mail.key
   chown 1000:1000 secrets/mail.pem && chmod 400 secrets/mail.pem
   ```

   Montez-le comme secret Docker (`secrets:` dans `docker-compose.yml`) et indiquez `MAIL_APP_CERT_FILE: /run/secrets/mail.pem`. Le fichier contient la clé privée, sans phrase secrète, et son certificat. Sans Swarm, Docker monte le fichier tel qu'il est sur l'hôte, avec son propriétaire et ses droits : donnez-le à l'utilisateur `user:` de `docker-compose.yml`, lisible par lui seul. L'outil prévient 30 jours avant l'expiration du certificat.
3. **L'autorisation la plus étroite**, pour le canal utilisé :
   - **SMTP :** **Autorisations des API → Ajouter une autorisation → API utilisées par mon organisation → Office 365 Exchange Online → Autorisations d'application → `SMTP.SendAsApp`**, puis **Accorder un consentement d'administrateur**. Dans Exchange Online PowerShell, enregistrez l'application et donnez-lui une seule boîte aux lettres. SMTP AUTH doit aussi être autorisé sur cette boîte :

     ```powershell
     New-ServicePrincipal -AppId <client id> -ObjectId <object id de l'application d'entreprise>
     Add-MailboxPermission -Identity intune-tools@contoso.com -User <object id de l'application d'entreprise> -AccessRights FullAccess -AutoMapping $false
     Set-CASMailbox -Identity intune-tools@contoso.com -SmtpClientAuthenticationDisabled $false
     ```

   - **Graph :** n'accordez **pas** `Mail.Send` de Microsoft Graph dans Entra. En autorisation *Application*, elle envoie au nom de toutes les boîtes du tenant. Accordez-la plutôt dans Exchange, avec le [RBAC pour les applications](https://learn.microsoft.com/fr-fr/exchange/permissions-exo/application-rbac), limité à une seule boîte :

     ```powershell
     New-ServicePrincipal -AppId <client id> -ObjectId <object id de l'application d'entreprise> -DisplayName "IntuneAppFastDeploy mail"
     New-ManagementScope -Name "IntuneAppFastDeploy mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'intune-tools@contoso.com'"
     New-ManagementRoleAssignment -App <client id> -Role "Application Mail.Send" -CustomResourceScope "IntuneAppFastDeploy mailbox"
     Test-ServicePrincipalAuthorization -Identity <client id> -Resource intune-tools@contoso.com
     ```

   Prenez l'*object id* dans **Applications d'entreprise**, pas dans **Inscriptions d'applications**. Vérifiez ensuite :
   - l'inscription n'a aucune autre autorisation. Avec `Mail.Read`, IMAP, POP ou EWS en plus, le *FullAccess* ci-dessus lui permettrait de lire toute la boîte ;
   - **Autorisations des API** ne montre pas `Mail.Send` de Microsoft Graph : un consentement resté dans Entra s'ajoute à l'étendue Exchange et permet d'envoyer au nom de toutes les boîtes ;
   - `Test-ServicePrincipalAuthorization` sur une autre boîte répond que l'accès est refusé. Un changement d'étendue peut mettre un moment à s'appliquer.

   Limiter l'expéditeur ne limite pas les destinataires : `NOTIFY_ALLOWED_DOMAINS`, ou une règle de flux de messagerie dans Exchange, s'en charge.

#### Microsoft Teams

Dans Teams, ouvrez le menu **⋯** d'un canal → **Workflows**, et choisissez le modèle *Envoyer des alertes webhook à un canal* (*Send webhook alerts to a channel*). Mettez l'URL qu'il donne dans un fichier et indiquez `TEAMS_WORKFLOW_URL_FILE` : sa partie `sig=` permet à quiconque de publier dans ce canal. Chaque message est une carte adaptative, avec un bouton qui ouvre l'outil. Les connecteurs Office 365 sont retirés et ne sont pas pris en charge.

#### Webhook

`NOTIFY_WEBHOOK_URL`, en HTTPS seulement, reçoit un `POST` de JSON pour chaque message :

```json
{"id": "3f1c…", "event": "failed", "automation": "removal_sweep", "key": "2026-12-03",
 "subject": "IntuneAppFastDeploy : Terminer les désinstallations finies s'est arrêtée sur une erreur",
 "text": "…", "link": "https://iafd.contoso.com/#/removals",
 "at": "2026-12-03T06:41:00Z", "test": false, "values": {"automation": "…", "time": "…", "who": "…"}}
```

`event` vaut `failed`, `cert_expiring`, `settings_changed` ou `test`. Avec `NOTIFY_WEBHOOK_SECRET`, l'en-tête `X-IAFD-Signature` vaut `sha256=` suivi du HMAC-SHA256 de `<X-IAFD-Timestamp>.<corps>` avec ce secret. Vérifiez-le, refusez un horodatage de plus de 5 minutes, et gardez l'`id` des messages déjà reçus pour refuser un message renvoyé. Seul le corps est signé : lisez l'événement dans le corps, pas dans l'en-tête `X-IAFD-Event`.

```python
expected = (
    "sha256=" + hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
)
valid = hmac.compare_digest(expected, signature) and abs(time.time() - int(timestamp)) < 300
```

Les webhooks et les messages Teams ne suivent jamais de redirection, et ne vont que vers des adresses publiques, comme les téléchargements. Pour joindre un destinataire de votre réseau, un n8n par exemple, indiquez son réseau dans `NOTIFY_ALLOWED_NETWORKS` (CIDR, séparés par des virgules).

<img src="docs/screenshots/fr/32-notifications.png" alt="Page Notifications : SMTP configuré par un relais avec un destinataire, Microsoft Graph non configuré avec les réglages qui lui manquent, Teams et le webhook configurés" width="780">

## Sur un serveur, en HTTPS

Par défaut, l'outil répond en HTTP, sur `localhost` seulement, et Caddy n'est ni téléchargé ni démarré. En dehors de `localhost`, la connexion Microsoft exige HTTPS dans le navigateur. Deux façons de l'obtenir, toutes deux facultatives :

- le profil `https`, qui démarre un petit serveur web (Caddy) devant l'outil : les étapes ci-dessous ;
- [votre propre proxy inverse](#derrière-votre-propre-proxy-inverse), qui sert HTTPS aux navigateurs et joint l'outil en HTTP.

1. Dans `docker-compose.yml`, renseignez l'adresse dans le service `app`, puis le nom et le certificat dans le service `https` :

   ```yaml
   PUBLIC_URL: "https://intune-deploy.exemple.fr"
   ```

   ```yaml
   SITE_ADDRESS: "intune-deploy.exemple.fr"
   TLS: "internal"
   ```

   `TLS` choisit le certificat :

   | `TLS:` | Certificat | Conditions |
   |---|---|---|
   | `"internal"` | Signé par l'autorité de certification de Caddy, créé et renouvelé automatiquement | Aucune. Les navigateurs affichent un avertissement tant que cette autorité n'est pas approuvée sur le PC (voir plus bas). |
   | `"/certs/cert.pem /certs/key.pem"` | Votre propre certificat | Placez le certificat (avec sa chaîne) et la clé privée dans un dossier `certs` à côté de `docker-compose.yml`, sous ces noms. |
   | `"vous@exemple.fr"` | Let's Encrypt, renouvelé automatiquement | `SITE_ADDRESS` doit être un nom DNS public pointant vers le serveur, et les ports 80 et 443 doivent être joignables depuis Internet. |

2. Dans l'inscription d'application Entra (**Authentification → Applications mobiles et de bureau → Ajouter un URI**), ajoutez :

   ```
   https://intune-deploy.exemple.fr/auth/callback
   ```

3. Démarrez avec le profil :

   ```bash
   docker compose --profile https up -d
   ```

4. Ouvrez `https://intune-deploy.exemple.fr`.

**Approuver l'autorité de certification de Caddy.** Avec `TLS: "internal"`, le certificat n'est pas autosigné : à son premier démarrage, Caddy crée sa propre autorité de certification, signe avec elle le certificat du site et renouvelle ce certificat tout seul. Le certificat racine de l'autorité est écrit dans `config/caddy/caddy/pki/authorities/local/root.crt`. Importez-le comme *Autorité de certification racine de confiance* sur les PC des administrateurs qui utilisent l'outil (avec Intune : un profil de configuration *Certificat approuvé* affecté à leur groupe) et l'avertissement disparaît.

- Déployez-le sur ces PC seulement, pas sur tous les postes. La clé privée de l'autorité, `root.key`, est à côté sur le serveur, et un PC qui approuve l'autorité accepte un certificat fait avec cette clé pour n'importe quel site.
- Gardez le dossier `config/caddy` et sauvegardez-le avec le reste de `config`. S'il est perdu, Caddy crée une nouvelle autorité au démarrage suivant, et il faut redéployer le nouveau certificat racine.

**N'exposez pas l'outil sur Internet sans nécessité.** Il permet aux administrateurs connectés de pousser un logiciel sur tous les postes. Let's Encrypt impose que le serveur soit joignable depuis Internet ; sur un réseau interne, préférez votre propre certificat ou l'autorité de Caddy (`internal`).

Aucun autre fichier n'est nécessaire : la configuration du frontal HTTPS est contenue dans `docker-compose.yml`.

### Derrière votre propre proxy inverse

Si votre organisation a déjà un proxy inverse (*reverse proxy* : IIS, nginx, HAProxy, F5…), il peut publier l'outil à la place de Caddy : le service `app` parle HTTP sur le port 8080, et le profil `https` n'est pas nécessaire.

1. Si le proxy tourne sur une autre machine, publiez le port sur l'adresse du serveur Docker au lieu de `127.0.0.1`, et autorisez-le dans le pare-feu **depuis l'adresse du proxy seulement**. Sinon n'importe qui sur le réseau peut joindre l'outil en HTTP, en passant à côté du proxy. Docker ouvre un port publié avant `ufw` et `firewalld` : mettez cette règle dans la chaîne `DOCKER-USER` (voir [HTTPS et réseau](#https-et-réseau)).

   ```yaml
   ports:
     - "10.0.0.12:8080:8080"   # adresse du serveur Docker
   ```

   Un proxy installé sur le serveur Docker lui-même garde `127.0.0.1:8080:8080`.

2. Mettez dans `PUBLIC_URL` l'adresse servie par le proxy, par exemple `https://intune-deploy.exemple.fr`, et ajoutez `https://intune-deploy.exemple.fr/auth/callback` à l'inscription d'application Entra comme à l'étape 2 plus haut. L'outil construit son URI de redirection et rend son cookie de session `Secure` à partir de `PUBLIC_URL` seul : il n'attend rien d'autre du proxy.
3. Faites pointer le proxy vers `http://10.0.0.12:8080`. Laissez-le accepter des requêtes jusqu'à `MAX_DOWNLOAD_MB` (8192 Mo par défaut) pour les installeurs envoyés avec **choisir un fichier** (`client_max_body_size` sur nginx, `maxAllowedContentLength` sur IIS), avec des délais de plusieurs minutes pour les gros fichiers.
4. Facultatif : mettez l'adresse du proxy dans `FORWARDED_ALLOW_IPS` pour journaliser l'adresse réelle de chaque visiteur.

Entre le proxy et le serveur Docker, le trafic passe en HTTP, cookie de session compris. Gardez ce tronçon sur un réseau de confiance ; sinon gardez Caddy avec votre propre certificat derrière le proxy, pour que le trafic reste chiffré jusqu'au serveur.

## Qui peut se connecter

Seuls les comptes de votre tenant peuvent se connecter, et Intune applique les droits de chacun. Limitez l'accès aux personnes qui gèrent Intune, dans cet ordre :

1. **Dans Microsoft Entra ID (indispensable pour une vraie protection).** Ouvrez **Applications d'entreprise → IntuneAppFastDeploy → Propriétés**, passez **Affectation requise ?** à **Oui**, puis dans **Utilisateurs et groupes** ajoutez un groupe qui ne contient que vos administrateurs Intune. Sans cela, n'importe qui dans le tenant peut obtenir un jeton pour cet ID client, avec les autorisations consenties, à l'aide de son propre script plutôt que de l'outil : l'outil ne peut pas l'empêcher.
2. **Dans l'outil, en seconde liste.** Renseignez `ALLOWED_USERS: "premier@exemple.fr,second@exemple.fr"` dans `docker-compose.yml`. Cela ne protège que l'interface de l'outil, pas l'inscription d'application.

Sans accès aux applications d'Intune, une personne qui se connecte ne fait rien télécharger, analyser ni empaqueter : avant une analyse, et avant de rendre un `.intunewin`, l'outil lit une application d'Intune avec ses droits.

Les sessions vivent dans la mémoire du conteneur : le redémarrer déconnecte tout le monde.

## Qui peut modifier les automatisations

Certains changements sont seulement enregistrés par l'outil, puis appliqués plus tard sans personne pour les regarder : par le prochain administrateur qui se connecte, ou par l'[identité propre de l'outil](#agir-sans-personne-connecté). La lecture d'Intune qui prouve un rôle ne montre pas que ce rôle peut publier : ces changements demandent donc une **preuve d'écriture** :

- l'heure quotidienne, les langues et les interrupteurs de la page **Automatisations**, confier une automatisation à l'outil, mettre l'outil en pause ou le relancer ;
- modifier, confirmer ou oublier une [application automatisée](#applications-automatisées) ;
- exclure une application winget de la mise à jour quotidienne, ou l'y remettre ;
- les réglages du [sous-onglet Windows](#le-sous-onglet-windows) ;
- les groupes pilotes et de production enregistrés pour une application ;
- les canaux, événements et destinataires des [notifications](#notifications).

**La voie prise en charge aujourd'hui est `AUTOMATION_ADMINS`**, la liste des personnes qui peuvent faire ces changements. Indiquez chacune par son **ID d'objet** Entra (Entra ID → Utilisateurs → la personne → *ID d'objet*) : il ne change jamais. Un identifiant de connexion (UPN) est accepté aussi, mais il peut être renommé, et un nouveau compte peut recevoir plus tard un ancien nom : préférez l'ID d'objet.

L'outil vérifie, dans cet ordre :

1. **La personne détient un rôle Intune** (la lecture d'Intune ci-dessus).
2. **`AUTOMATION_ADMINS` est renseigné :** la personne doit y figurer.
3. **`DeviceManagementRBAC.Read.All` est accordée :** l'outil lit aussi les autorisations Intune des rôles de la personne et exige chaque action de ce qui est modifié : `Microsoft.Intune_MobileApps_Read`, `_Create`, `_Update` et `_Assign` pour les applications, les automatisations et les notifications, les quatre mêmes sur `Microsoft.Intune_DeviceCompliancePolices` pour le sous-onglet Windows. Une action que le rôle retire compte comme manquante. Avec la liste renseignée, les deux contrôles s'appliquent. Ce contrôle est utilisé quand l'autorisation est accordée, mais il n'est **pas encore vérifié sur un vrai tenant** : s'il refuse de vrais administrateurs, retirez l'autorisation et renseignez `AUTOMATION_ADMINS`.
4. **Ni la liste ni l'autorisation :** le changement est refusé, et le message dit de régler l'une ou l'autre. C'est voulu : sans elles, l'outil ne peut pas distinguer un rôle en lecture seule d'un rôle qui publie et affecte, et il refuse plutôt que de deviner. Tout le reste continue de fonctionner, les lectures comprises.

Une preuve d'écriture est gardée deux minutes par session, une preuve de lecture dix.

**Ce qui garde la seule preuve de lecture**, parce qu'Intune juge lui-même chaque requête, faite avec le jeton de la personne :

- préparer la revue d'une application automatisée (`win32_start`) : elle ne fait que lire, et la publication qui suit part avec le jeton de la personne ;
- les **Paramètres avancés** d'une application (`save_advanced`) : un PATCH qu'Intune accepte ou refuse ;
- **Exécuter maintenant** sur la page Automatisations : l'exécution utilise le jeton de la personne ;
- déployer une application winget, ou la passer à la dernière version : créée ou modifiée dans Intune avec le jeton de la personne ;
- créer une désinstallation, la modifier ou changer ses cibles : chacune écrit l'application de désinstallation dans Intune avec le jeton de la personne.

Lire les applications automatisées et les règles de désinstallation et de mise à jour demande aussi un rôle Intune. Une connexion ne lance les automatisations quotidiennes que si la personne détient un rôle Intune, vérifié dans le fil d'exécution de l'automatisation pour que la connexion n'attende jamais. Si Intune refuse un élément pendant une exécution (une application, une règle), cet élément attend la connexion suivante, les autres continuent, et la journée n'est pas comptée comme faite ; une application automatisée garde son état.

## Sécuriser l'installation

L'outil permet à la personne connectée de faire exécuter des programmes en SYSTEM sur les postes de votre organisation : installez-le comme un outil d'administration, pas comme un utilitaire. Les points ci-dessous suivent l'ordre de l'installation. Ceux marqués **(indispensable)** ne doivent pas être sautés.

### Microsoft Entra ID

- **Affectation requise (indispensable).** Voir [Qui peut se connecter](#qui-peut-se-connecter).
- **Uniquement les autorisations utilisées (indispensable).** `DeviceManagementApps.ReadWrite.All` permet déjà à la personne connectée d'exécuter n'importe quel programme en SYSTEM sur tous les postes. N'ajoutez une autorisation facultative que pour une section dont vous vous servez. `Group.ReadWrite.All` peut modifier n'importe quel groupe du tenant (exclusions d'accès conditionnel, groupes portant des rôles Azure) : évitez-la si des groupes existants suffisent. `DeviceManagementScripts.ReadWrite.All` permet à la personne connectée d'exécuter n'importe quel script PowerShell en SYSTEM sur les postes visés : accordez plutôt `DeviceManagementScripts.Read.All` si vous ne faites que lire les résultats. `DeviceManagementConfiguration.ReadWrite.All`, demandée par le sous-onglet Windows, est l'autorisation facultative la plus large : elle permet à la personne connectée de modifier n'importe quelle stratégie de configuration ou de conformité du tenant. `DeviceManagementManagedDevices.PrivilegedOperations.All`, demandée par une ancienne version, ne sert plus : retirez-la. Après chaque changement, cliquez de nouveau sur **Accorder un consentement d'administrateur** et reconnectez-vous à l'outil.
- **Autorisations déléguées uniquement, aucun secret.** L'inscription de connexion ne doit montrer que des autorisations *Déléguées*, jamais *Application*, et **Certificats et secrets** doit rester vide. Un secret avec des autorisations d'application donnerait tout le tenant à qui le lit, sans connexion ni MFA.
- **L'inscription mail, seulement si vous envoyez des notifications par e-mail**, est une inscription à part, avec un certificat et seulement `SMTP.SendAsApp` ou `Mail.Send` limitée à une boîte aux lettres ([comment](#linscription-mail)). Ne lui donnez jamais d'autorisation Intune, n'utilisez jamais l'inscription de connexion pour cela.
- **L'identité propre de l'outil, seulement si les automatisations doivent agir sans personne connecté**, est une troisième inscription, avec un certificat et seulement `DeviceManagementApps.ReadWrite.All` comme autorisation *Application* ([comment, et ce qu'elle expose](#agir-sans-personne-connecté)). Limitez d'où elle se connecte avec l'accès conditionnel pour les identités de charge de travail, et ne la configurez pas si une connexion par jour suffit.
- **Pas de flux clients publics.** Dans **Authentification → Paramètres avancés**, laissez **Autoriser les flux clients publics** sur **Non** : cela bloque, pour cet ID client, le flux « code d'appareil », souvent utilisé pour l'hameçonnage.
- **Une inscription d'application pour cet outil seul**, avec un URI de redirection qui est exactement `<PUBLIC_URL>/auth/callback`. Supprimez les URI de redirection qui ne servent plus.
- **Accès conditionnel.** Créez une stratégie pour vos administrateurs Intune qui cible cette application (et, tant qu'à faire, le centre d'administration Intune) : MFA résistante à l'hameçonnage (*Exiger la force d'authentification*), appareil conforme, et fréquence de connexion courte (8 à 12 heures, comme `SESSION_HOURS`). Activez-la d'abord en mode *Rapport seul*, vérifiez que vous ne vous bloquez pas, puis activez-la.
- **Facultatif, recommandé.** Rendez le rôle *Administrateur Intune* éligible plutôt que permanent avec Privileged Identity Management (Entra ID P2). Dans Intune, **Administration du locataire → Approbation multi-administrateurs** peut exiger qu'un second administrateur approuve chaque application ou script : une session volée ne suffit alors plus à atteindre les postes. Les publications faites depuis l'outil attendraient aussi cette approbation.

### La machine et Docker

- **Une machine dédiée, ou que peu de personnes partagent.** Quiconque y a les droits Docker peut lire la mémoire du conteneur, où vivent les jetons des administrateurs connectés. Sous Linux, le groupe `docker` vaut root : n'y mettez que vous.
- Gardez le système et Docker à jour, le pare-feu actif, sans autre service exposé.
- **Sur une VM cloud**, bloquez aussi dans les règles réseau l'accès du conteneur au service de métadonnées `169.254.169.254`. L'outil refuse déjà les liens de téléchargement qui y mènent (voir `DOWNLOAD_ALLOWED_NETWORKS`) ; c'est une seconde barrière.

### Le `docker-compose.yml`

- **Gardez** ce qu'il règle déjà : `ports: "127.0.0.1:8080:8080"` (joignable depuis cette machine seulement), `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true` (rien dans le conteneur ne peut être modifié pendant qu'il tourne, sauf `/config` et le volume `tmp`), les limites `mem_limit`, `pids_limit` et `ulimits`, et `user:` réglé sur votre propre utilisateur, jamais `0:0`.
- **`ALLOWED_USERS`** : renseignez-le, en seconde liste après l'affectation Entra.
- **`AUTOMATION_ADMINS` (indispensable pour modifier les automatisations)** : les ID d'objet des quelques personnes qui peuvent les modifier ([pourquoi](#qui-peut-modifier-les-automatisations)). Les identifiants de connexion marchent aussi, mais peuvent être renommés.
- **`SESSION_HOURS`** : 8 à 12, pas plus.
- **`DOWNLOAD_ALLOWED_NETWORKS`** : laissez-le vide, sauf si vous avez un partage de logiciels ; n'indiquez alors que son réseau, pas tout `10.0.0.0/8`.
- **`CLIENT_SECRET`** : laissez-le vide.
- **Les secrets des notifications et le certificat de l'identité propre de l'outil** (mot de passe SMTP, certificat de l'inscription mail, URL Teams Workflows, URL et secret du webhook, `app-only.pem`) : mettez-les dans des fichiers montés comme secrets Docker (`X_FILE`), lisibles seulement par l'utilisateur `user:` du conteneur, plutôt que dans `docker-compose.yml`. Les URL Teams et webhook sont aussi des secrets.
- **`MAX_DOWNLOAD_MB`** : baissez-le si vos installeurs sont petits (par exemple `2048`).
- **L'image** : `latest` suit les correctifs de sécurité, chaque fois que le mainteneur a essayé une nouvelle image et l'a promue. Pour une installation qui ne change que quand vous le décidez, épinglez son empreinte (`ghcr.io/jclayssen/intuneappfastdeploy@sha256:…`) et faites-la avancer vous-même.

### HTTPS et réseau

- Dès que quelqu'un d'autre utilise l'outil, démarrez le [frontal HTTPS](#sur-un-serveur-en-https) et mettez `PUBLIC_URL` en `https://…` : c'est aussi ce qui rend le cookie de session `Secure`.
- **Certificat** : le vôtre (PKI interne) dans `./certs`, ou Let's Encrypt si un nom DNS public est voulu. Avec `internal`, installez le certificat racine de Caddy sur les postes des administrateurs ; sinon on prend l'habitude d'ignorer les alertes de certificat.
- N'ouvrez les ports 443 et 80 que depuis le réseau des administrateurs, jamais depuis tout le réseau. N'ouvrez jamais le port 8080, sauf à un [proxy inverse sur une autre machine](#derrière-votre-propre-proxy-inverse), depuis son adresse seulement.
- **Docker passe à côté du pare-feu de la machine.** Un port publié est ouvert par les propres règles de Docker, qui passent avant celles de `ufw` ou de `firewalld` : une règle qui y ferme 80 ou 443 ne s'applique pas au service `https`, qui écoute sur toutes les adresses du serveur (`"80:80"`, `"443:443"`). Faites l'un, ou les deux :
  - publiez les ports sur une seule adresse, celle que joignent les administrateurs : `"10.0.0.12:443:443"` et `"10.0.0.12:80:80"` dans le service `https` ;
  - filtrez par source dans la chaîne `DOCKER-USER`, que Docker réserve à vos propres règles et parcourt en premier. Avec les règles iptables par défaut de Docker, par exemple, pour que seul le réseau des administrateurs `10.0.20.0/24` puisse ouvrir une connexion vers les ports publiés sur `eth0` :

    ```bash
    sudo iptables -I DOCKER-USER -i eth0 -p tcp -m conntrack --ctstate NEW -m multiport --dports 80,443 ! -s 10.0.20.0/24 -j DROP
    ```

    Seules les nouvelles connexions sont visées : les réponses aux requêtes de l'outil lui-même (Microsoft Graph, téléchargements) arrivent toujours. Comme toute règle iptables, elle est perdue au redémarrage si elle n'est pas enregistrée (`netfilter-persistent save` sur Debian et Ubuntu). La page de Docker [Packet filtering and firewalls](https://docs.docker.com/engine/network/packet-filtering-firewalls/) l'explique, avec ce qu'il faut faire pour `ufw`, `firewalld` ou nftables.
- Derrière Caddy, mettez `FORWARDED_ALLOW_IPS: "172.16.0.0/12"` (le réseau Docker) si vous voulez l'adresse réelle de chaque visiteur dans le journal. Jamais `*`.
- **Jamais sur Internet.** Pour un accès à distance, passez par un VPN ou le proxy d'application Microsoft Entra, avec la stratégie d'accès conditionnel ci-dessus.

### Le dossier `config`

Il contient `rollout.json` (les groupes qui reçoivent chaque application), `removals.json`, `updates.json`, `windowsbuild.json`, `automations.json`, `alerts.json` (qui reçoit les notifications) et surtout `protected.txt`, les logiciels qui ne doivent jamais être désinstallés. Quiconque peut y écrire peut lever une protection, changer les groupes qui reçoivent une application, ou passer la stratégie de version de Windows en mode automatique avec un délai de 0 jour (`windowsbuild.json`). Quand l'[identité propre de l'outil](#agir-sans-personne-connecté) est configurée, il peut aussi lui confier une application automatisée (`automations.json`), ou lever sa pause : `APP_ONLY_DISABLED`, dans l'environnement, est hors de sa portée. Sous Linux :

```bash
chown 1000:1000 config config/*.* && chmod 700 config && chmod 600 config/*.*
```

Pas de `chown -R` : avec le frontal HTTPS, `config/caddy` doit rester à root. Caddy tourne en root mais sans le droit de lire les fichiers des autres, et s'arrête quand ce dossier est donné à un autre utilisateur.

Ajoutez vos logiciels critiques à `protected.txt` (antivirus ou EDR, client VPN, agents de gestion), et sauvegardez le dossier : il contient l'état de vos déploiements. Rien n'y est secret, sauf `config/caddy` avec `TLS: "internal"` : il contient la clé privée de l'autorité de certification de Caddy.

### À l'usage

- Ne vous connectez que depuis un poste d'administration (dédié si possible, au moins conforme).
- Avant de publier, **comparez l'empreinte SHA-256** affichée sur l'écran de vérification à celle publiée par l'éditeur : l'outil publie ce qu'on lui donne, et un installeur modifié s'exécuterait en SYSTEM partout.
- Commencez chaque nouvelle version par les groupes **pilote**, pas par *Production directement*.

### Surveiller

- Mettez à jour régulièrement (voir [Garder l'outil à jour](#garder-loutil-à-jour)) : chaque nouvelle image apporte les correctifs de sécurité de son système de base fusionnés jusque-là.
- Regardez de temps en temps `docker compose logs app`, et les **journaux d'audit Intune et Entra** : nouvelles applications, affectations, modifications de groupes. Chaque action de l'outil y apparaît au nom de la personne qui l'a faite, ou de l'inscription de l'[identité propre de l'outil](#agir-sans-personne-connecté) quand elle a agi seule.
- Redémarrer le conteneur déconnecte tout le monde et efface tous les jetons. C'est voulu : faites-le si vous soupçonnez un problème.

## Garder l'outil à jour

Sur la machine qui fait tourner l'outil, une seule commande récupère la dernière image et redémarre :

```bash
docker compose pull && docker compose up -d
```

Vous pouvez la planifier (Planificateur de tâches Windows, cron) si vous voulez qu'elle se fasse sans vous.

Comment les nouvelles images sont produites, pour la personne qui maintient le dépôt (ou un fork) :

- Les dépendances sont déclarées en versions minimales dans `pyproject.toml`. Les versions exactes qui ont passé les tests sont notées dans `uv.lock`, un fichier généré que personne n'édite à la main.
- **[Renovate](https://github.com/apps/renovate)** (un robot gratuit, installé sur le dépôt en un clic) ouvre une demande de fusion quand une dépendance, l'image de base ou une GitHub Action a une nouvelle version (une fois publiée depuis 7 jours, pour qu'une version défectueuse ou retirée ne soit pas proposée), quand une image de base du `Dockerfile` (épinglée par son empreinte) est reconstruite avec des correctifs de sécurité, et une autre chaque semaine pour rafraîchir `uv.lock`. Une dépendance touchée par une faille connue reçoit une demande immédiatement, étiquetée `security`. **Renovate ne fusionne jamais** : quelqu'un relit la demande, constate que les tests sont verts, et la fusionne.
- Chaque fusion dans `main` publie une nouvelle image sous l'étiquette `edge`, pas `latest`. Quelqu'un l'essaie (`docker compose -f docker-compose.yml -f docker-compose.edge.yml pull`, puis `up -d` avec les deux mêmes fichiers), puis lance le workflow **Promote image to latest** depuis l'onglet Actions : il pose `latest` sur cette image même, sans la reconstruire. D'ici là, `docker compose pull` continue de donner la dernière image promue. Les images de base sont épinglées par leur empreinte : une image de base reconstruite arrive dans l'image par ces demandes de fusion de Renovate, après les tests. Les mises à jour de sécurité Debian déjà publiées sont aussi appliquées à la construction de l'image (`apt-get upgrade`), car elles sortent avant que l'image de base soit reconstruite avec elles ; l'image est reconstruite de zéro chaque lundi, ce qui prend celles publiées entre-temps.
- Chaque image publiée porte, dans le registre, sa provenance de construction (le commit, chaque étape, l'empreinte de chaque image de base) et la liste des paquets qu'elle contient (SBOM). Pour les lire : `docker buildx imagetools inspect ghcr.io/jclayssen/intuneappfastdeploy:latest --format '{{ json .Provenance }}'` (ou `.SBOM`). Elles ne sont pas signées.
- **CodeQL** analyse le code de l'outil lui-même à chaque modification.
- Le workflow **Security scans** ajoute des analyseurs gratuits, à chaque modification et chaque lundi : zizmor (erreurs dans les fichiers de workflow), Semgrep (motifs de code risqués), gitleaks (un secret enregistré à un moment quelconque de l'historique), OSV-Scanner (une dépendance de `uv.lock` touchée par une faille connue) et Grype (un paquet de l'image touché par une faille connue qu'une version plus récente corrige). Leurs résultats vont dans **Security → Code scanning**, que seuls les mainteneurs voient ; aucun ne bloque une demande de fusion.
- Le frontal HTTPS utilise l'image officielle `caddy:2-alpine`, qui suit Caddy 2.x : chaque nouvelle version arrive sur les serveurs avec `docker compose pull`, sans demande de fusion. Le workflow **HTTPS front door** démarre `docker-compose.yml` avec le profil `https` à chaque demande de fusion et chaque lundi, et passe par Caddy jusqu'à l'outil (certificat de l'autorité de Caddy, en-tête HSTS, redirection depuis HTTP) : une version de Caddy qui le casse s'y voit.

Les demandes de sécurité de Renovate s'appuient sur les **alertes Dependabot** de GitHub, actives sur ce dépôt. Un fork doit les activer dans **Settings → Code security**.

Ce qui demande encore une personne : fusionner les demandes, regarder celle dont les tests échouent, essayer l'image `edge` et la promouvoir en `latest`, et lancer la commande de mise à jour sur le serveur.

## Référence des réglages

Tous les réglages vont dans la section `environment:` du service `app` de `docker-compose.yml`. Relancez `docker compose up -d` après un changement.

| Réglage | Défaut | Signification |
|---|---|---|
| `TENANT_ID` | — | ID de l'annuaire (locataire). Obligatoire. |
| `CLIENT_ID` | — | ID d'application (client). Obligatoire. |
| `PUBLIC_URL` | `http://localhost:8080` | Adresse saisie dans le navigateur. L'URI de redirection est `PUBLIC_URL` + `/auth/callback`. |
| `DEFAULT_LANGUAGE` | `en` | Langue utilisée quand celle du navigateur n'est pas disponible. Mettez `fr` pour le français. |
| *(sections facultatives)* | — | Aucun réglage : chaque section suit les autorisations accordées sur l'inscription d'application. Voir l'[étape 1](#étape-1--créer-linscription-dapplication-dans-microsoft-entra-id). Les réglages `ENABLE_GROUP_PICKER`, `ENABLE_DEVICE_INVENTORY`, `ENABLE_REMEDIATIONS` et `ENABLE_DEVICE_GROUPS` des versions précédentes sont ignorés : supprimez-les. La désinstallation sur un seul poste, à la demande, n'existe plus : `DeviceManagementManagedDevices.PrivilegedOperations.All` peut être retirée de l'inscription d'application (`DeviceManagementScripts.*` ouvre désormais l'onglet [Scripts](#scripts-de-détection-et-de-remédiation)). |
| `ALLOWED_USERS` | vide | Identifiants de connexion autorisés, séparés par des virgules. Vide : tout le tenant. |
| `AUTOMATION_ADMINS` | vide | Qui peut [modifier les automatisations](#qui-peut-modifier-les-automatisations), les notifications et ce qu'elles appliquent plus tard, séparés par des virgules : ID d'objet Entra (recommandé : ils ne changent jamais) ou identifiants de connexion (ils peuvent être renommés). Vide : seule `DeviceManagementRBAC.Read.All`, pas encore vérifiée sur un vrai tenant, peut le permettre ; sans cette autorisation, personne ne peut. |
| `MAX_DOWNLOAD_MB` | `8192` | Taille maximale d'un installeur. Un fichier envoyé depuis l'ordinateur qui la dépasse est refusé pendant sa réception, avant de remplir le dossier temporaire, et seulement depuis une session ouverte ; tout autre corps de requête est limité à 1 Mo. Quelle que soit cette valeur, chaque personne a au plus 3 téléchargements ou publications à la fois (un quatrième remplace le plus ancien qui attend sur son écran de vérification), le serveur en exécute au plus `MAX_BUSY_JOBS` à la fois pour tout le monde, un téléchargement est arrêté au bout de 4 heures (vérifié à l'arrivée de ses octets, donc aussi pour un serveur qui envoie un octet de temps en temps), au plus 2 fichiers envoyés depuis un ordinateur sont reçus à la fois, chacun seulement si le disque a la place pour sa taille annoncée, et chaque téléchargement réserve sur le disque quatre fois la taille de son installeur (le fichier, le paquet chiffré pour Intune, et soit un second paquet en cours de construction, son zip et sa copie chiffrée, soit le `.intunewin` remis pour un téléchargement) : il est refusé, ou arrêté, quand l'espace libre moins ce que les autres tâches ont réservé laisserait moins de 1 Go ; l'espace est vérifié de nouveau avant chaque **Télécharger le .intunewin**. Un téléchargement ou une publication est gardé 6 heures après sa dernière action ou sa dernière consultation, et au plus 24 heures une fois qu'il ne tourne plus, puis ses fichiers sont supprimés. Les tables MSI lues pendant l'analyse sont aussi plafonnées, et un MSI est lu dans un processus à part, arrêté au-delà de 2 minutes (et, sous Linux, de 1 Go de mémoire) : un paquet forgé arrête ce processus, pas l'outil. `docker-compose.yml` limite aussi le conteneur à 2 Go de mémoire, 512 processus et 4096 fichiers ouverts (`mem_limit`, `pids_limit`, `ulimits`). |
| `DOWNLOAD_ALLOWED_NETWORKS` | *(vide)* | Réseaux privés qu'un lien de téléchargement peut atteindre, en notation CIDR séparée par des virgules (par exemple `10.0.5.0/24`). Par défaut, le serveur ne télécharge que depuis des adresses publiques : un lien, ou une redirection, vers une adresse privée, locale ou le service de métadonnées cloud (`169.254.169.254`) est refusé, pour que l'outil ne permette pas d'atteindre ce que seul le serveur peut atteindre. N'indiquez un réseau ici que pour un partage de logiciels. Les proxys définis dans l'environnement ne sont pas utilisés pour les téléchargements. |
| `MAX_BUSY_JOBS` | `8` | Téléchargements et publications que le serveur exécute à la fois, pour toutes les personnes ensemble. Au-delà, un nouveau est refusé avec un message invitant à réessayer dans quelques minutes. Ne l'augmentez que si le serveur a le disque, la mémoire et la bande passante nécessaires. |
| `SESSION_HOURS` | `12` | Heures avant de devoir se reconnecter. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Adresses dont les en-têtes `X-Forwarded-For` et `X-Forwarded-Proto` sont crus (séparées par des virgules, CIDR accepté). Seul le journal d'accès s'en sert. Derrière le frontal HTTPS, indiquez l'adresse de son réseau (par exemple `172.16.0.0/12`) pour journaliser l'adresse réelle de chaque visiteur ; jamais `*` si d'autres peuvent atteindre le port. |
| `CLIENT_SECRET` | vide | Uniquement pour une inscription de type *Web* avec secret. |
| `AUTHORITY_HOST` / `GRAPH_URL` | cloud public Microsoft | Pour les clouds nationaux. |
| `SMTP_HOST`, `SMTP_FROM`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_AUTH`, `SMTP_USERNAME`, `SMTP_PASSWORD` | vide | [Notifications par e-mail par SMTP](#e-mail-par-smtp). `SMTP_PORT` vaut 587, ou 465 avec `SMTP_SECURITY: tls`. |
| `MAIL_APP_CLIENT_ID`, `MAIL_APP_CERT_FILE` | vide | L'[inscription mail](#linscription-mail), pour l'e-mail par Office 365 sans mot de passe. |
| `APP_ONLY_CLIENT_ID`, `APP_ONLY_CERT_FILE` | vide | L'[identité propre de l'outil](#agir-sans-personne-connecté), pour agir sans personne connecté. Désactivée si vide. |
| `APP_ONLY_DISABLED` | vide | `true` coupe aussitôt l'identité propre de l'outil, quoi que dise la page Automatisations. |
| `GRAPH_MAIL_SENDER` | vide | Boîte aux lettres des [notifications par e-mail par Microsoft Graph](#e-mail-par-microsoft-graph). |
| `TEAMS_WORKFLOW_URL` | vide | URL du flux [Teams Workflows](#microsoft-teams) qui publie les notifications. |
| `NOTIFY_WEBHOOK_URL`, `NOTIFY_WEBHOOK_SECRET` | vide | [Webhook](#webhook) des notifications, en HTTPS seulement, et la clé de sa signature. |
| `NOTIFY_ALLOWED_NETWORKS` | *(vide)* | Réseaux privés qu'un webhook de notification ou une URL Teams peut joindre, en CIDR séparés par des virgules. |
| `NOTIFY_ALLOWED_DOMAINS` | *(vide : tous)* | Domaines de messagerie vers lesquels les notifications peuvent partir, séparés par des virgules. |
| `X_FILE` | — | Tout réglage `X` des notifications et de l'identité propre de l'outil peut être lu dans un fichier à la place (un secret Docker). |

En dehors de `environment:`, trois autres lignes de `docker-compose.yml` peuvent être adaptées : `user:` (propriétaire du dossier `config` sous Linux), `ports:` (port local ; si vous le changez, changez aussi `PUBLIC_URL` et l'URI de redirection), et `SITE_ADDRESS` / `TLS` dans le service `https`.

## Confidentialité et sécurité

- **Aucune télémétrie.** L'outil ne contacte que Microsoft (connexion, Microsoft Graph, le stockage Azure désigné par Intune pour l'envoi), les liens de téléchargement que vous lui donnez, les canaux de notification que vous définissez et, pour les [applications automatisées](#applications-automatisées), leurs sources : le catalogue winget (`cdn.winget.microsoft.com`), ses manifestes sur `raw.githubusercontent.com`, l'API GitHub (`api.github.com`) et les sites des éditeurs vers lesquels elles pointent.
- **Rien de votre tenant ne quitte votre machine ni n'est stocké dans ce dépôt.** Vos identifiants sont dans votre propre copie de `docker-compose.yml`, et vos groupes dans votre dossier `config`.
- **Aucun mot de passe ni secret n'est stocké par l'outil.** La connexion utilise le flux par code d'autorisation avec PKCE ; les jetons restent en mémoire. Les identifiants des notifications et le certificat de l'[identité propre de l'outil](#agir-sans-personne-connecté), quand vous les définissez, sont lus dans l'environnement ou un secret Docker à chaque utilisation : jamais écrits dans `config`, dans le journal ni sur la page, qui dit seulement *configuré* ou *non configuré*.
- **Le journal du serveur ne contient aucune donnée de connexion.** Chaque requête y est notée avec sa méthode, son chemin et le code de réponse, jamais avec ses paramètres : le code d'autorisation et les identifiants de compte que Microsoft renvoie à la connexion ne sont pas écrits dans `docker compose logs`.
- **Droits délégués par défaut.** Chaque action est faite au nom de la personne connectée et apparaît à son nom dans les journaux d'audit Intune. La seule exception est facultative et désactivée tant qu'elle n'est pas configurée : l'[identité propre de l'outil](#agir-sans-personne-connecté), qui publie et promeut les applications automatisées et relève les applications winget sans personne connecté, sous son propre nom, et ne supprime jamais rien.
- **Les installeurs sont téléchargés par le serveur**, depuis des adresses publiques uniquement : un lien ou une redirection vers une adresse privée, locale ou le service de métadonnées cloud est refusé, sauf si son réseau figure dans `DOWNLOAD_ALLOWED_NETWORKS`, y compris une adresse IPv6 qui porte une telle IPv4 (mappée, compatible IPv4, NAT64 `64:ff9b::/96`, 6to4). Réservez tout de même l'accès aux administrateurs.
- Le conteneur tourne avec un utilisateur non privilégié, toutes les capacités Linux retirées.

Pour signaler un problème de sécurité, voyez la [politique de sécurité](SECURITY.md#politique-de-sécurité) : utilisez la page **Security → Report a vulnerability** du dépôt plutôt qu'un ticket public.

## Dépannage

| Message ou symptôme | Cause et solution |
|---|---|
| *Configuration nécessaire* au démarrage | `TENANT_ID` ou `CLIENT_ID` est vide dans `docker-compose.yml`. Renseignez-les et relancez `docker compose up -d`. |
| `AADSTS50011` (URI de redirection incorrect) | L'adresse du navigateur et `PUBLIC_URL` doivent correspondre exactement à un URI de redirection de l'inscription, `http`/`https` et port compris. |
| `AADSTS7000218` (secret client requis) | L'URI de redirection a été ajouté sous la plateforme *Web*. Déplacez-le dans **Applications mobiles et de bureau**, ou renseignez `CLIENT_SECRET`. |
| `AADSTS65001` (consentement requis) | Le consentement administrateur n'a pas été accordé (étape 1, point 8). |
| *Connexion refusée : l'inscription d'application Entra n'accorde pas l'autorisation DeviceManagementApps.ReadWrite.All* | L'autorisation de l'étape 1, point 7 manque, ou son consentement n'a pas été accordé. Ajoutez-la, accordez le consentement d'administrateur, reconnectez-vous. |
| Un onglet ou une partie marqués **Verrouillé** | L'inscription d'application n'accorde pas les autorisations de cette section. Ouvrez-la pour voir lesquelles, accordez-les dans Entra, puis déconnectez-vous et reconnectez-vous. Rien n'est à changer sur le serveur. |
| *La connexion Microsoft est injoignable* | `TENANT_ID` erroné, ou le conteneur n'a pas accès à Internet. |
| *Votre compte n'a pas les droits pour cette action dans Intune* | La personne connectée a besoin du rôle Administrateur Intune ou Gestionnaire d'applications. |
| *Le lien ne renvoie pas un fichier MSI ou EXE* | Le lien mène à une page web ou demande une connexion. Téléchargez le fichier vous-même et utilisez **choisir un fichier**. |
| *Intune a refusé la requête* | Le détail après le tiret est le message d'Intune. Utilisez **Télécharger le .intunewin** pour envoyer à la main, et ouvrez un ticket avec ce détail. |
| *Le dossier config n'est pas accessible en écriture* (bandeau rouge, Linux) | Docker a créé le dossier en tant que root. Donnez-le à l'utilisateur de la ligne `user:` : `sudo chown 1000:1000 config` (sans `-R`, voir la ligne suivante). |
| Le frontal HTTPS redémarre en boucle, `docker compose logs https` montre `permission denied` sous `/data/caddy` (Linux) | `config/caddy` a été donné à un autre utilisateur, par exemple par un `chown -R` sur `config`. Rendez-le à root : `sudo chown -R root:root config/caddy`. |
| `docker compose up` n'arrive pas à télécharger l'image | Vérifiez l'accès Internet de la machine et que `ghcr.io` n'est pas bloqué par un proxy ou un pare-feu. |
| L'application reste « non prête » dans Intune | Intune traite le paquet pendant quelques minutes après l'envoi. |

Journaux :

```bash
docker compose logs -f app
```

## Limites

- Applications Windows Win32 uniquement (pas le Microsoft Store, macOS ni les mobiles).
- La désinstallation de logiciels dépend de l'existence d'une désinstallation silencieuse pour chaque logiciel ; voir [Désinstaller des logiciels des postes](#désinstaller-des-logiciels-des-postes).
- Un seul fichier d'installation par application (l'outil y ajoute ses propres scripts quand vous choisissez de désinstaller d'abord une ancienne version). Un installeur qui a besoin de plusieurs fichiers à côté de lui doit d'abord être regroupé en un seul EXE ou MSI.
- La commande de désinstallation et la règle de détection d'un EXE ne se devinent pas à partir du fichier : vous les saisissez une fois, puis elles sont reprises à chaque mise à jour.
- Les règles de détection par script sont recopiées telles quelles.
- Les règles de prérequis (script, fichier, registre), les dépendances et les codes de retour ne sont pas modifiés par l'outil : une mise à jour recopie ceux qui existent. Voir [Paramètres avancés](#paramètres-avancés) pour ce qui peut être réglé.
- La version la plus ancienne est supprimée d'Intune quand une troisième est publiée (sauf si vous décochez la case).

## Technologies utilisées

L'outil est une petite application web dans un conteneur Docker. Chaque brique a été choisie pour qu'il tourne sur n'importe quelle machine équipée de Docker, sans serveur Windows, et dépende du moins de composants tiers possible.

### L'application

| Technologie | Ce qu'elle fait ici | Pourquoi celle-ci |
|---|---|---|
| [Python](https://www.python.org/) 3.12 ou plus récent (3.15 dans l'image, et pour les tests : `.python-version`) | Tout le serveur | Les bibliothèques qui lisent les fichiers MSI et EXE et fabriquent le `.intunewin` existent en Python et fonctionnent sous Linux : aucune machine Windows n'est nécessaire pour empaqueter une application. |
| [FastAPI](https://fastapi.tiangolo.com/) et [Uvicorn](https://www.uvicorn.org/) | L'API HTTP, et la mise à disposition des fichiers de l'interface | Un framework web léger et très répandu, où chaque route déclare ce qu'elle accepte ; Uvicorn est le serveur qui le fait tourner. |
| [python-multipart](https://github.com/Kludex/python-multipart) | La réception d'un installeur envoyé avec **choisir un fichier** | Ce que FastAPI utilise pour lire un fichier envoyé. |
| [httpx](https://www.python-httpx.org/) | Tous les appels à Microsoft Graph, l'envoi vers le stockage Azure désigné par Intune, le téléchargement des installeurs, les notifications Teams et webhook | Des délais d'attente explicites, et des téléchargements en flux : un gros installeur est écrit sur le disque au fur et à mesure au lieu d'être gardé en mémoire. |
| [MSAL pour Python](https://learn.microsoft.com/fr-fr/entra/msal/python/) | La connexion Microsoft (flux par code d'autorisation avec PKCE) ; les jetons de l'inscription mail et de l'identité propre de l'outil, signés avec leurs certificats | La bibliothèque de Microsoft pour Entra ID : la connexion, les jetons et leur renouvellement ne sont pas écrits à la main. |
| [olefile](https://github.com/decalage2/olefile) | La lecture d'un MSI | Un MSI est un fichier composé OLE. olefile lit sa table `Property` (nom, version, code produit, code de mise à niveau) sans `msiexec`, qui n'existe que sous Windows. |
| [pefile](https://github.com/erocarrera/pefile) | La lecture d'un EXE | Lit les informations de version d'un exécutable Windows et repère les traces laissées par Inno Setup, NSIS, WiX Burn, InstallShield, Advanced Installer ou Squirrel, pour proposer le commutateur silencieux. |
| [PyYAML](https://pyyaml.org/) | La lecture des manifestes du catalogue winget | Les manifestes de [winget-pkgs](https://github.com/microsoft/winget-pkgs) sont des fichiers YAML. Seul son chargeur sûr est utilisé, sans alias et avec 1 Mio au plus par fichier. |
| SQLite (dans Python) | La recherche dans le catalogue winget | Le catalogue est publié sous forme de base SQLite (`source2.msix`) ; elle est ouverte en lecture seule. |
| [cryptography](https://cryptography.io/) | La fabrication du `.intunewin` ; la lecture du signataire d'un installeur, des certificats de l'inscription mail et de l'identité propre de l'outil et de leur date de fin | Le paquet est chiffré en AES-256-CBC et signé en HMAC-SHA256, comme Intune l'attend. Cela remplace l'outil *IntuneWinAppUtil* de Microsoft, qui ne fonctionne que sous Windows. |
| [tzdata](https://github.com/python/tzdata) | Les fuseaux horaires de l'onglet Automatisations | Windows n'a pas de base de fuseaux horaires à lui, et une image de conteneur allégée peut ne pas en avoir. |
| [Microsoft Graph](https://learn.microsoft.com/fr-fr/graph/overview), point de terminaison beta | Tout ce que l'outil lit ou modifie dans Intune et Entra ID | La seule API d'Intune. Le point de terminaison beta est celui qu'utilise le centre d'administration Intune lui-même, et certaines ressources dont l'outil a besoin, comme les scripts de détection et de remédiation, n'existent que là. Chaque appel est vérifié sur sa page de référence (voir [Référence Microsoft Graph](#référence-microsoft-graph)). |
| HTML, CSS et JavaScript, sans framework | L'interface | Pas d'étape de compilation ni de paquet npm : le navigateur exécute tels quels les fichiers de `src/iafd/static/`. Rien à compiler, moins de dépendances tierces, et une politique de sécurité du contenu stricte (`default-src 'self'`), puisque rien n'est chargé d'ailleurs. |
| Fichiers JSON | Les textes de l'interface (`src/iafd/locales/`) et l'état local (`config/`) | Lisibles, sauvegardés comme n'importe quel fichier, sans base de données à installer. Une langue tient en un fichier. |
| Windows PowerShell 5.1 | Les scripts qu'Intune exécute sur les postes (désinstallations, modèles de scripts) | La version présente sur tous les postes Windows 10 et 11 : rien à installer sur les postes. |

### Empaquetage et exécution

| Technologie | Ce qu'elle fait ici | Pourquoi celle-ci |
|---|---|---|
| [Docker](https://www.docker.com/) et Docker Compose | L'exécution de l'outil | Un seul fichier `docker-compose.yml` constitue toute l'installation, identique sous Windows, macOS et Linux. Le conteneur tourne avec un utilisateur sans privilèges et sans aucune capacité Linux. |
| `python:3.15-slim` | La base de l'image | Une petite image Debian officielle : moins de paquets, donc moins de failles à corriger. |
| [GitHub Container Registry](https://docs.github.com/fr/packages/working-with-a-github-packages-registry/working-with-the-container-registry) (`ghcr.io`) | L'hébergement de l'image publiée | À côté du code, gratuit pour un dépôt public, et `docker compose pull` la récupère sans compte. |
| [Caddy](https://caddyserver.com/) (`caddy:2-alpine`), facultatif | Le [frontal HTTPS](#sur-un-serveur-en-https) | Obtient et renouvelle ses certificats tout seul (sa propre autorité, ou Let's Encrypt) à partir d'une configuration de quelques lignes, écrite dans `docker-compose.yml`. Ni téléchargé ni démarré sans le profil `https`. |

### Développement et qualité

| Technologie | Ce qu'elle fait ici | Pourquoi celle-ci |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | L'installation des dépendances, en local et dans l'image | Rapide, et il enregistre dans `uv.lock` la version exacte testée de chaque dépendance : l'image installe exactement ce qui a passé les tests (`uv sync --frozen`). |
| [Ruff](https://docs.astral.sh/ruff/) | L'analyse et la mise en forme du code Python | Un seul outil rapide au lieu de plusieurs ; il applique aussi les règles de sécurité de Bandit (`S`). |
| [pytest](https://docs.pytest.org/) | Les tests Python | Avec un Intune simulé en mémoire (`tests/fake_intune.py`) : les tests et la démo tournent sans locataire. |
| [Pester](https://pester.dev/) et [PSScriptAnalyzer](https://github.com/PowerShell/PSScriptAnalyzer) | Les tests des scripts des postes | Ils tournent sur un vrai Windows dans la CI, sous Windows PowerShell 5.1, avec de faux logiciels et de vrais installeurs : des scripts qui s'exécutent en SYSTEM sur les postes sont testés là où ils s'exécutent. |
| [Playwright](https://playwright.dev/) (Node.js) | Les captures d'écran de ce README | Prises sur la démo, qui repart toujours des mêmes données : les images peuvent être refaites après toute modification d'un écran. |
| [GitHub Actions](https://docs.github.com/fr/actions) | Tests, construction de l'image, publication | Chaque pull request est testée, et son image est construite et démarrée ; chaque fusion dans `main`, et chaque lundi, publie l'image. |
| [CodeQL](https://codeql.github.com/), [Semgrep](https://semgrep.dev/), [gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [Grype](https://github.com/anchore/grype), [zizmor](https://docs.zizmor.sh/) | Analyses de sécurité | Des analyseurs gratuits, chacun pour un risque différent : le code (CodeQL, Semgrep), les secrets ajoutés à n'importe quel moment de l'historique (gitleaks), les dépendances ayant une faille connue (OSV-Scanner), les paquets de l'image publiée (Grype), les fichiers de workflow (zizmor). |
| [Renovate](https://docs.renovatebot.com/) | Le maintien à jour des dépendances | Ouvre une pull request pour chaque nouvelle version d'une dépendance, de l'image de base ou d'une Action, immédiatement pour un correctif de sécurité. Il ne fusionne jamais : une personne relit chacune. |

## Développement

Prérequis : [uv](https://docs.astral.sh/uv/). `.python-version` indique le Python de l'image (3.15) : `uv sync` l'utilise, et le télécharge s'il n'est pas installé, si bien que les tests tournent sur la version que l'image embarque. Renovate fait avancer ce fichier et l'image de base du `Dockerfile` dans la même demande de fusion.

```bash
uv sync
```

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run ruff format .
```

Construire et lancer l'image à partir de votre copie du code plutôt que l'image publiée :

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Lancer l'interface face à un Intune simulé, sans connexion (développement uniquement) :

```bash
uv run python -m tests.demo
```

Elle écoute sur le port 8080. Quand ce port est pris (par l'outil lui-même, par exemple), donnez-en un autre avec `PORT` et indiquez l'adresse au script des captures : `PORT=8090 uv run python -m tests.demo`, puis `node docs/screenshots/make.js fr http://localhost:8090`.

La démo représente une inscription d'application qui accorde toutes les autorisations facultatives sauf la recherche des groupes par nom. `GROUP_PICKER=true uv run python -m tests.demo` accorde aussi celle-là, avec quelques groupes simulés à trouver ; `LOCKED=true uv run python -m tests.demo` n'en accorde aucune, pour voir toutes les sections facultatives verrouillées.

Organisation :

| Chemin | Rôle |
|---|---|
| `src/iafd/download.py`, `msi.py`, `exe.py`, `analyze.py` | Récupérer un installeur et lire ses informations |
| `src/iafd/intunewin.py` | Créer (et déballer) les paquets `.intunewin` |
| `src/iafd/appmodel.py` | Construire les données envoyées à Microsoft Graph (fonctions pures) |
| `src/iafd/graph.py`, `publish.py`, `publishflow.py` | Appels Microsoft Graph, enchaînements de publication, et publication d'un installeur depuis son analyse, commune aux pages et aux automatisations |
| `src/iafd/inventory.py` | Regroupement, recherche et pagination de l'inventaire des postes |
| `src/iafd/removal.py`, `protected.py`, `scripts/Remove-Software.ps1` | Règles de désinstallation, liste protégée et script exécuté sur les postes |
| `src/iafd/removalsweep.py`, `removalsync.py` | La vérification quotidienne qui termine les règles de désinstallation ponctuelles achevées ; les règles relues dans Intune par une instance qui ne les a pas |
| `src/iafd/auth.py`, `web.py`, `jobs.py`, `store.py` | Connexion, API HTTP, tâches de fond, configuration locale |
| `src/iafd/accesslog.py` | Journal d'accès du serveur, sans les paramètres des requêtes |
| `src/iafd/scriptoutput.py`, `healthscripts.py`, `scripttemplates.py`, `scriptsweb.py`, `csvexport.py`, `scripts/detections/*.ps1`, `static/scripts.js` | Onglet Scripts : lecture des sorties, données Graph, modèles et leurs routes ; les fichiers CSV, partagés avec le sous-onglet Versions de Windows |
| `src/iafd/winget.py`, `updatesweb.py`, `static/updates.js`, `scripts/winget/Winget-Common.ps1`, `scripts/detections/Get-WingetUpdates.ps1` | Onglet Mises à jour : Id et versions winget, les scripts de collecte et ce qu'ils rapportent, la page |
| `src/iafd/updaterule.py`, `updatepush.py`, `updatesweep.py`, `updaterulesweb.py`, `scripts/Update-WingetPackage.ps1`, `static/updaterules.js` | Déploiement des mises à jour winget : la règle et son application Intune, le déploiement, la fin quotidienne et l'expiration, leurs routes, les pages des règles |
| `src/iafd/wingetapp.py`, `scripts/Install-WingetPackage.ps1`, `scripts/winget/Winget-Package.ps1` | Le script qui installe, détecte et désinstalle un paquet winget sur les postes (la page qui l'utilise viendra ensuite), et les fonctions qu'il partage avec le script de mise à jour |
| `src/iafd/devicegroups.py`, `dailycheck.py` | Groupes d'appareils des règles de désinstallation et de mise à jour ; la vérification quotidienne à la connexion |
| `src/iafd/automations.py`, `automationstore.py`, `scheduler.py`, `actor.py`, `automationsweb.py`, `static/automations.js` | Onglet Automatisations : le registre des automatisations, `config/automations.json`, le minuteur quotidien, les routes, la page |
| `src/iafd/alerts.py`, `alertchannels.py`, `envsecrets.py`, `alertsweb.py`, `static/alerts.js` | Notifications : les événements, les réglages dans `config/alerts.json` et ce qui est déjà parti ; les canaux SMTP, e-mail Graph, Teams et webhook et l'inscription mail ; les secrets lus dans l'environnement ; les routes, la page |
| `src/iafd/windowsbuild.py`, `windowsbuildflow.py`, `windowsbuildweb.py`, `windowsbuildcheck.py`, `static/windowsbuild.js`, `static/windowsbuildparts.js` | Sous-onglet Windows : les seuils d'après le catalogue, la stratégie, la vue du parc, les routes, le relèvement automatique quotidien, la page |
| `src/iafd/windowsversions.py`, `windowsversionsweb.py`, `static/windowsversions.js`, `static/windowsversionsparts.js` | Sous-onglet Versions de Windows : le catalogue et les appareils lus pour chaque version de Windows, niveau de correctif, état et indicateurs, les rapports d'état de Windows Update, les routes et l'export CSV, la page |
| `src/iafd/static/`, `src/iafd/locales/` | Interface et ses textes |

Régénérer les captures d'écran du README après un changement d'interface (demande Node.js et Playwright ; relancez la démonstration avant chaque langue pour repartir des mêmes données) :

```bash
node docs/screenshots/make.js en
```

```bash
node docs/screenshots/make.js fr
```

### Référence Microsoft Graph

L'outil utilise le point d'accès bêta de Microsoft Graph. Pages par rapport auxquelles le code a été vérifié : [win32LobAppPowerShellScriptRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobapppowershellscriptrule?view=graph-rest-beta), [mobileAppInstallStatus](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappinstallstatus?view=graph-rest-beta), [detectedApp](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-detectedapp?view=graph-rest-beta), [win32LobApp](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobapp?view=graph-rest-beta), [win32LobAppFileSystemRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappfilesystemrule?view=graph-rest-beta), [win32LobAppRegistryRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappregistryrule?view=graph-rest-beta), [win32LobAppProductCodeRule](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappproductcoderule?view=graph-rest-beta), [mobileAppContentFile](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappcontentfile?view=graph-rest-beta), [commit](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappcontentfile-commit?view=graph-rest-beta), [renewUpload](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappcontentfile-renewupload?view=graph-rest-beta), [assign](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileapp-assign?view=graph-rest-beta), [win32LobAppAssignmentSettings](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappassignmentsettings?view=graph-rest-beta), [mobileAppSupersedence](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-mobileappsupersedence?view=graph-rest-beta), [updateRelationships](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileapp-updaterelationships?view=graph-rest-beta), [win32LobAppInstallExperience](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappinstallexperience?view=graph-rest-beta), [runAsAccountType](https://learn.microsoft.com/en-us/graph/api/resources/intune-shared-runasaccounttype?view=graph-rest-beta), [win32LobAppNotification](https://learn.microsoft.com/en-us/graph/api/resources/intune-shared-win32lobappnotification?view=graph-rest-beta), [update win32LobApp](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-update?view=graph-rest-beta), [delete win32LobApp](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-delete?view=graph-rest-beta), [win32LobAppRestartBehavior](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobapprestartbehavior?view=graph-rest-beta), [deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscript?view=graph-rest-beta), [list deviceHealthScripts](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-list?view=graph-rest-beta), [create deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-create?view=graph-rest-beta), [update deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-update?view=graph-rest-beta), [delete deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-delete?view=graph-rest-beta), [assign deviceHealthScript](https://learn.microsoft.com/en-us/graph/api/intune-devices-devicehealthscript-assign?view=graph-rest-beta), [deviceHealthScriptAssignment](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptassignment?view=graph-rest-beta), [deviceHealthScriptRunOnceSchedule](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptrunonceschedule?view=graph-rest-beta), [deviceHealthScriptHourlySchedule](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscripthourlyschedule?view=graph-rest-beta), [deviceHealthScriptDailySchedule](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptdailyschedule?view=graph-rest-beta), [deviceHealthScriptDeviceState](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptdevicestate?view=graph-rest-beta), [deviceHealthScriptRunSummary](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-devicehealthscriptrunsummary?view=graph-rest-beta), [list group members](https://learn.microsoft.com/en-us/graph/api/group-list-members?view=graph-rest-beta), [group](https://learn.microsoft.com/en-us/graph/api/resources/group?view=graph-rest-beta), [device](https://learn.microsoft.com/en-us/graph/api/resources/device?view=graph-rest-beta), [managedDevice](https://learn.microsoft.com/en-us/graph/api/resources/intune-devices-manageddevice?view=graph-rest-beta) (aussi `userDisplayName`, `emailAddress` et `skuFamily`), [list win32LobApps](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-list?view=graph-rest-beta), [list mobileApps](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileapp-list?view=graph-rest-beta), [win32LobAppMsiInformation](https://learn.microsoft.com/en-us/graph/api/resources/intune-apps-win32lobappmsiinformation?view=graph-rest-beta), [create win32LobApp](https://learn.microsoft.com/en-us/graph/api/intune-apps-win32lobapp-create?view=graph-rest-beta), [list mobileAppInstallStatuses](https://learn.microsoft.com/en-us/graph/api/intune-apps-mobileappinstallstatus-list?view=graph-rest-beta), [create group](https://learn.microsoft.com/en-us/graph/api/group-post-groups?view=graph-rest-beta), [add members](https://learn.microsoft.com/en-us/graph/api/group-post-members?view=graph-rest-beta) (un par un, ou jusqu'à 20 à la fois avec `members@odata.bind`), [update group](https://learn.microsoft.com/en-us/graph/api/group-update?view=graph-rest-beta), [delete group](https://learn.microsoft.com/en-us/graph/api/group-delete?view=graph-rest-beta), [list windowsQualityUpdateCatalogItems](https://learn.microsoft.com/en-us/graph/api/intune-softwareupdate-windowsqualityupdatecatalogitem-list?view=graph-rest-beta), [list deviceCompliancePolicies](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-devicecompliancepolicy-list?view=graph-rest-beta) (`$top=1` et `$select=id` sur cette liste et sur `mobileApps`, voir [query parameters](https://learn.microsoft.com/en-us/graph/query-parameters)), [get windows10CompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-windows10compliancepolicy-get?view=graph-rest-beta), [create windows10CompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-windows10compliancepolicy-create?view=graph-rest-beta), [update windows10CompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-windows10compliancepolicy-update?view=graph-rest-beta), [assign deviceCompliancePolicy](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-devicecompliancepolicy-assign?view=graph-rest-beta), [list deviceCompliancePolicyAssignments](https://learn.microsoft.com/en-us/graph/api/intune-deviceconfig-devicecompliancepolicyassignment-list?view=graph-rest-beta), [windowsFeatureUpdateCatalogItem](https://learn.microsoft.com/en-us/graph/api/resources/intune-softwareupdate-windowsfeatureupdatecatalogitem?view=graph-rest-beta) (`version`, `endOfSupportDate`), [windowsQualityUpdateCatalogItem](https://learn.microsoft.com/en-us/graph/api/resources/intune-softwareupdate-windowsqualityupdatecatalogitem?view=graph-rest-beta) (`cveSeverityInformation`), [getEffectivePermissions](https://learn.microsoft.com/en-us/graph/api/intune-rbac-devicemanagement-geteffectivepermissions?view=graph-rest-beta) (preuve d'écriture, `scope=''`), [user: sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-beta) (notifications, avec l'inscription mail). Pour l'e-mail sans mot de passe : [SMTP avec OAuth](https://learn.microsoft.com/fr-fr/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth) et le [RBAC pour les applications](https://learn.microsoft.com/fr-fr/exchange/permissions-exo/application-rbac).

## Ajouter une langue

1. Copiez `src/iafd/locales/en.json` vers `src/iafd/locales/<code>.json` (par exemple `de.json`).
2. Traduisez les valeurs. Gardez les clés et les `{variables}` inchangées, et mettez dans `_name` le nom de la langue tel qu'il doit apparaître dans le menu.
3. Lancez `uv run pytest` : un test vérifie qu'aucun texte ne manque.

La langue apparaît automatiquement dans le menu.

## Licence

[MIT](LICENSE)
