# claude-odoo-harness

Un plugin [Claude Code](https://claude.com/claude-code) pour travailler sur les projets Odoo,
de la 16.0 à la 20.0.

> 🇬🇧 [English version](README.md)

Avec le harness :

- **Claude travaille sur une seule fonctionnalité à la fois.** En démarrer une deuxième est
  refusé.
- **Une fonctionnalité n'est terminée que si elle passe la vérification** : contrôles statiques,
  tests Odoo et tests de bout en bout Playwright.
- **L'avancement est enregistré dans votre dépôt**, pour que n'importe quelle session ou
  personne de l'équipe puisse reprendre le travail.

## Sommaire

- [Prérequis](#prérequis)
- [Installation](#installation)
- [Réaliser une fonctionnalité](#réaliser-une-fonctionnalité)
- [Commandes](#commandes)
- [Fichiers ajoutés à votre dépôt](#fichiers-ajoutés-à-votre-dépôt)
- [Ce que Claude Code y gagne](#ce-que-claude-code-y-gagne)
- [Boucle autonome](#boucle-autonome)
- [Équipe](#équipe)
- [Mise à jour](#mise-à-jour)
- [Désinstallation](#désinstallation)
- [Travailler sur le harness](#travailler-sur-le-harness)

## Prérequis

- Claude Code
- Docker avec le plugin compose
- Python 3.10+
- git

## Installation

### 1. Une fois par machine : installer le plugin

Dans Claude Code, gardez le niveau utilisateur proposé par défaut :

```
/plugin marketplace add yessin-fogits/claude-odoo-harness@main
/plugin install odoo-harness@odoo-harness
```

Aucune clé SSH n'est nécessaire : le plugin est cloné en HTTPS.

### 2. Une fois par projet : mettre en place le harness

Lancez Claude Code dans l'un de ces dossiers, puis exécutez `/odoo-harness:init` :

- la racine du dépôt Odoo ;
- l'espace client, `~/Project/<client>`, avec le dépôt dans `git/` et Odoo Enterprise dans
  `enterprise/`.

Dans un dépôt Odoo sans harness, la première session le propose une fois.

`init` lit votre projet et vous demande de confirmer ce qu'il a trouvé : addons personnalisés et
tiers, Enterprise, version et image d'Odoo, branche de base, projet GitLab et fichiers de
déploiement.

Sur un projet qui contient déjà du code, il écrit aussi une carte des modules dans
`ARCHITECTURE.md` et propose les tâches ouvertes de votre Odoo comme fonctionnalités, via le
connecteur MCP Odoo.

Les documents que le projet avait déjà sous d'autres noms (`Architecture.md`,
`docs/decisions.md`, `claude.md`...) sont déplacés sous les noms du harness au lieu de recevoir
un modèle vide à côté, et une seconde copie est signalée. `init` vérifie ensuite ce qu'ils disent
contre le code et corrige ce qui est faux. Les décisions passées ne sont jamais réécrites : une
nouvelle décision datée les remplace.

Il enchaîne ensuite quatre étapes :

| Étape | Résultat |
|---|---|
| 1. Environnement de test | L'image du projet avec son propre PostgreSQL, son port et une base de test jetable, et tous les modules personnalisés installés. Votre stack de développement n'est pas touchée. En mode base de dev (`DEV_DB`), il n'a pas de base à lui : il travaille sur votre base de dev, comme vous (neutralisée, sans données de démo, jamais réinitialisée), et y lance tous les tests. |
| 2. Tests | Un test qui passe à chaque niveau : unitaire, intégration et e2e |
| 3. `BOOTSTRAP.md` | Comment démarrer, vérifier et réinitialiser le projet, à relire par vous |
| 4. `tasks/` | Le travail découpé en petites fonctionnalités, un fichier par tâche, à relire par vous. À plusieurs développeurs, chacun ajoute les fonctionnalités d'une tâche quand il la prend |

`init` propose aussi d'autoriser la commande `odoo-harness` dans vos réglages utilisateur, pour
que Claude ne demande plus la permission de l'utiliser. Pour ouvrir des merge requests, définissez
`GITLAB_TOKEN` (portée api) dans votre environnement ou dans le fichier `.env` ignoré par git. Ne
le committez jamais.

`init` committe le harness sur votre branche courante. Fusionnez ce commit dans la branche de base
avant que l'équipe démarre des branches de tâche.

## Réaliser une fonctionnalité

Vous pouvez demander tout cela à Claude, ou lancer les commandes vous-même :

```bash
# 1. Décrire le comportement et comment le vérifier
odoo-harness feature add \
  --task T2003 \
  --behavior "Le commercial applique une remise de 10 % sur une ligne de devis" \
  --verify "unit: /sale_discount" \
  --verify "e2e: e2e/test_T2003_1_discount.py"
#    cela bascule sur la branche T2003 (la vôtre, celle d'un collègue sur GitLab, ou une nouvelle)
#    et y écrit tasks/T2003.json ; la fonctionnalité est F-T2003-1

# 2. La démarrer
odoo-harness feature start F-T2003-1

# 3. Écrire le code et les tests, puis vérifier
odoo-harness feature verify F-T2003-1

# 4. Une fois que toutes les fonctionnalités de la tâche passent, committer avec votre
#    propre message (Claude vous le demande), puis ouvrir la merge request
odoo-harness gitlab mr T2003
```

Si la vérification échoue, chaque erreur indique sa cause et comment la corriger. Corrigez le
problème et relancez `feature verify`.

Pas encore de tâche Odoo ? Utilisez un nom court comme `--task` (lettres, chiffres, `-` et `_`),
et donnez-lui son vrai code plus tard :

```bash
odoo-harness feature rename-task remise-devis T2003
```

## Commandes

Lancez-les depuis le dépôt ou l'espace client.

### Fonctionnalités

| Commande | Effet |
|---|---|
| `feature status` | Affiche les fonctionnalités et leur état |
| `feature add --task T2003 --behavior ... --verify ... [--id F-T2003-1] [--no-branch]` | Ajoute une fonctionnalité à une tâche, sur la branche de la tâche. `--verify` peut être répété : `unit: <test-tags>`, `integration: <test-tags>` ou `e2e: <fichier>` |
| `feature start F-T2003-1 [--reopen] [--no-branch]` | Démarre une fonctionnalité et bascule sur la branche de sa tâche : la branche locale, celle d'un collègue sur GitLab (mise à jour), ou une nouvelle depuis la branche de base. Refusé si une autre fonctionnalité est en cours dans ce checkout ou dans sa tâche |
| `feature verify F-T2003-1` | Lance la vérification. C'est le seul moyen de marquer une fonctionnalité `passing` |
| `feature block F-T2003-1 --reason ...` | Marque une fonctionnalité comme bloquée |
| `feature rename-task ANCIEN NOUVEAU` | Renomme une tâche : ses fichiers dans `tasks/` et sa branche locale. Les identifiants des fonctionnalités et les commits existants gardent l'ancien nom. Si l'ancienne branche ou merge request est sur GitLab, fermez-la vous-même |
| `feature check` | Contrôle `tasks/*.json` : fichiers valides, identifiants uniques, une fonctionnalité en cours par tâche au maximum, et une preuve pour chaque fonctionnalité `passing` |
| `feature list` | Toutes les fonctionnalités en JSON, avec celles en cours dans ce checkout |

### Contrôles

| Commande | Effet |
|---|---|
| `verify` | Lance les trois couches ci-dessous sur ce qui a changé sur la branche |
| `static [--all \| FICHIER...]` | Lance les contrôles statiques. `--all` liste les problèmes existants de tout le projet |
| `map [--json]` | Affiche les modules, les modèles et les dépendances |

La vérification se déroule dans cet ordre et s'arrête au premier échec :

1. **Statique** : syntaxe, XML, manifestes, contrôles du projet et pylint-odoo, sur les modules
   personnalisés modifiés.
2. **Tests Odoo** : sur la base de test (en mode base de dev, sur votre base de dev). Une
   fonctionnalité charge seulement les modules qu'elle modifie (addons tiers compris) et ne lance
   que les tests Odoo qu'elle déclare (`unit:` / `integration:`) ; une fonctionnalité qui n'a
   qu'un test e2e est vérifiée par lui. La vérification de base (`odoo-harness verify`, `init`)
   lance toujours les tests de tous les modules.
3. **Bout en bout** : tests Playwright, avec un log serveur propre.

Les erreurs de syntaxe, de XML, de manifeste et de CSV de sécurité bloquent toujours. Les
contrôles du projet et pylint ne bloquent que sur les lignes modifiées sur la branche.

### Environnement

| Commande | Effet |
|---|---|
| `init` | Construit l'environnement de test |
| `init --check` | Lance un contrôle de santé rapide |
| `init --reset` | Supprime la base de test et les bases laissées par les anciennes versions du harness (jamais la base de dev), puis reconstruit tout |
| `compose ...` | Lance `docker compose` sur la stack du harness, par exemple `compose ps` ou `compose logs odoo` |

**Disque.** Les images d'outils lint et e2e (environ 1,5 Go) existent une fois par machine,
partagées par tous les projets ; `init` supprime les copies par projet construites par les
anciens moteurs. Un projet n'ajoute que sa base de test et son filestore (quelques centaines
de Mo) : `compose down -v` les libère, `init` les recrée. Avec la stack de dev fogits
(`docker-compose/first_build`), le harness ne construit ni ne copie aucune image Odoo : il
utilise l'image de la stack de dev telle quelle et monte ses sources d'Odoo
(`ODOO_SOURCE_DIR`, `../addons`) en lecture seule. Quand cette image manque, `init` affiche la
commande `docker build` à lancer et s'arrête.

### Livraison

| Commande | Effet |
|---|---|
| `gitlab push T2003` | Pousse la branche de la tâche |
| `gitlab mr T2003 [--title ...]` | Pousse la branche de la tâche et ouvre sa merge request vers la branche de base (`staging` par défaut), une fois que toutes les fonctionnalités de la tâche passent |
| `gitlab shared T2003` | Ajoute les fichiers de connaissance à chaque sous-module partagé qui ne les a pas : la branche `T2003` et une merge request dans le projet de chaque sous-module. À lancer deux fois : le premier lancement écrit les fichiers, le second les livre une fois `ARCHITECTURE.md` rempli (voir « Sous-modules partagés ») |
| `guide capture T2003`, `guide build T2003` | Produit le guide utilisateur en français d'une tâche terminée, avec des captures de ses tests e2e. `/odoo-harness:guide T2003` déroule tout le processus |
| `guide check` | Liste les guides qui ne correspondent plus à leur tâche |

### Harness

| Commande | Effet |
|---|---|
| `loop run`, `loop status` | Lance la [boucle autonome](#boucle-autonome), ou affiche sa dernière exécution |
| `where` | Affiche le dépôt, le moteur et leurs versions |
| `link` | Rafraîchit la commande `~/.local/bin/odoo-harness` |

## Fichiers ajoutés à votre dépôt

| Fichier | Rôle |
|---|---|
| `CLAUDE.md` | Les règles que Claude suit sur ce projet |
| `BOOTSTRAP.md` | Comment démarrer, vérifier et réinitialiser le projet |
| `PROGRESS.md` | Ce qui concerne tout le projet : problèmes connus, prochaines étapes. Le harness ne l'écrit pas |
| `DECISIONS.md` | Décisions datées du projet |
| `ARCHITECTURE.md` | Modules, modèles, dépendances, risques et dette |
| `tasks/<tâche>.json` | Les fonctionnalités d'une tâche et leur état. Modifié uniquement par `odoo-harness feature` |
| `tasks/<tâche>.md` | Les notes d'une tâche : ses fonctionnalités, ce qui est fait et ce qui reste, problèmes connus, décisions, prochaines étapes |
| `.gitattributes` | `DECISIONS.md merge=union`, pour que deux branches qui ajoutent des décisions fusionnent |
| `e2e/` | Tests Playwright |
| `harness/harness.env` | Réglages du projet, partagés par l'équipe : version et image d'Odoo, dossiers d'addons, dépôt Enterprise, base de test, branche de base, projet GitLab, chemins protégés, version minimale du harness |
| `harness/dev.local.env` | Réglages propres à chaque développeur, ignorés par git : port de l'Odoo du harness, mode base de dev (`DEV_*`), identifiant e2e et mots de passe, dépôt Enterprise ailleurs. Créé par `odoo-harness init` s'il manque |
| `harness/checks/` | Contrôles propres au projet |
| `harness/errors_project.py` | Messages « pourquoi / comment corriger » propres au projet |
| `harness/evidence/` | Un fichier de preuve par fonctionnalité `passing` |

## Ce que Claude Code y gagne

**Actions automatiques**

- **Au démarrage de la session :** charge l'état du projet et le guide de sa version d'Odoo.
- **Après chaque modification :** lance les contrôles statiques.
- **À la fin de chaque tour :** vérifie que le travail est laissé dans un état propre.
- **En permanence, bloque :**
  - les modifications de la liste des fonctionnalités, des preuves et du moteur du harness ;
  - les modifications d'Odoo core, d'Enterprise et des fichiers de déploiement ;
  - les commandes qui suppriment ou ciblent une autre base que celle de test ;
  - les commandes qui suppriment des volumes Docker ou contournent les hooks git ;
  - les push vers `main`, `master`, `production` et la branche de base.

**Skills**

| Skill | Usage |
|---|---|
| `/odoo-harness:init` | Mettre en place le harness dans un projet |
| `/odoo-harness:update` | Rafraîchir les fichiers du harness dans le projet |
| `/odoo-harness:guide T2003` | Écrire le guide utilisateur d'une tâche terminée |
| `/odoo-harness:add-harness-check` | Transformer une erreur trouvée en revue en contrôle automatique |
| `odoo` | Référence Odoo pour chaque version : ORM, vues, sécurité, OWL, contrôleurs, tests, migrations. Claude l'utilise de lui-même |

**Agents**

| Agent | Usage |
|---|---|
| `odoo-reviewer` | Relit la fonctionnalité en cours et propose de nouveaux contrôles |
| `odoo-explorer` | Trouve les définitions parentes dans le source Odoo de votre version |

## Boucle autonome

`odoo-harness loop run` laisse une session Claude Code sans interface implémenter et vérifier
la fonctionnalité suivante de `tasks/`, une par exécution. Elle ne committe jamais : vous relisez
le résultat et le committez avec votre propre message. Elle laisse de côté les tâches dont la branche est déjà sur
GitLab : un collègue y travaille.

```mermaid
flowchart TD
    P["Contrôles préalables"] --> S{"Fonctionnalité à traiter ?"}
    S -->|"non"| E(["Fin"])
    S -->|"oui"| M["Claude l'implémente"]
    M --> V["odoo-harness feature verify"]
    V -->|"réussite, avec --review"| R["Agent odoo-reviewer"]
    V -->|"réussite, sans --review"| C(["Fin : vérifiée, non committée"])
    V -->|"échec"| A{"Reste-t-il des tentatives ?"}
    R -->|"acceptée"| C
    R -->|"refusée"| A
    A -->|"oui"| M
    A -->|"non"| B(["Fin : travail en stash,<br/>fonctionnalité bloquée, non committé"])
```

**Avant de commencer**

- L'arbre de travail doit être propre.
- `odoo-harness init --check` doit réussir.
- La CLI `claude` doit être connectée, avec le plugin installé.

**Bon à savoir**

- La boucle prend la fonctionnalité en cours, sinon la première non démarrée.
- La boucle ne committe pas, ne pousse pas et n'ouvre pas de merge request. Committez son
  travail avec votre propre message avant l'exécution suivante, qui exige un arbre propre ;
  ouvrez la merge request avec `odoo-harness gitlab mr <tâche>` une fois la tâche terminée.
- Le travail en échec est conservé dans un `git stash` nommé. Le nom et la raison sont dans
  les notes de la tâche.

| Option | Effet | Défaut |
|---|---|---|
| `--attempts N` | Tentatives par fonctionnalité | 3 |
| `--review` | Exige aussi un Accept de l'agent `odoo-reviewer` | désactivé |
| `--branch NOM` | Crée d'abord cette branche et travaille dessus | aucune |
| `--max-turns N` | Limite de tours par appel d'agent | 80 |
| `--max-budget-usd N` | Limite en dollars par appel d'agent | aucune |
| `--timeout N` | Limite de temps par appel d'agent, en secondes | 3600 |

Les logs sont dans `.harness/loop/<exécution>/`.

## Équipe

Chaque personne installe le plugin une fois, comme à l'étape 1 de l'[installation](#installation).
Claude Code le propose aussi quand vous ouvrez un dépôt qui utilise le harness. Un clone neuf n'a
besoin de rien d'autre.

Plusieurs développeurs partagent un projet en travaillant sur des tâches différentes. Chaque
tâche a sa branche et ses fichiers, `tasks/<tâche>.json` et `tasks/<tâche>.md` : deux merge
requests n'entrent jamais en conflit sur les fichiers du harness. Une tâche est en cours sur une
seule branche à la fois : `feature status` affiche le travail d'un collègue en
`in_progress, other branch`, et il ne bloque pas le vôtre. Pour reprendre la tâche d'un
collègue, lancez `feature start` sur l'une de ses fonctionnalités : le harness récupère la
branche de la tâche depuis GitLab et la met à jour.

Un projet installé par un moteur antérieur à 3.0 a un seul `feature_list.json`.
`/odoo-harness:update` le découpe en fichiers de tâche. Fusionnez-le dans la branche de base
avant que quiconque ouvre une branche de tâche.

Si le plugin est plus ancien que le `HARNESS_VERSION` du projet, `odoo-harness` refuse de
s'exécuter et vous demande de le mettre à jour.

### Sous-modules partagés

Certains modules vivent dans un projet GitLab que plusieurs projets incluent comme sous-module
git (par exemple `extra-addons/l10n_tn_account`, branche `19.0` dans `.gitmodules`). Une tâche
peut modifier à la fois le projet et un tel module. Le harness gère ce cas :

- La vérification regarde dans le sous-module. Un module partagé modifié est analysé, mis à
  jour et testé comme un module du projet (Odoo met aussi à jour les modules du projet qui en
  dépendent).
- `odoo-harness gitlab mr <tâche>` le livre en deux merge requests :
  - **Premier lancement :** il pousse le commit du sous-module sur la branche `<tâche>` de son
    projet et ouvre la merge request de ce projet (cible : la branche de `.gitmodules`). Il
    ouvre aussi la merge request du projet en Draft.
  - **Une fois la merge request du sous-module fusionnée :** relancez la commande. Elle tire la
    branche dans la branche de la tâche (le pointeur passe au commit fusionné), commite, pousse
    et marque la merge request du projet comme prête. Si le pull a apporté des changements que
    la preuve n'a pas testés, elle reste en Draft jusqu'à une nouvelle vérification.
- Le projet partagé porte ses propres `CLAUDE.md`, `DECISIONS.md` et `ARCHITECTURE.md` : ses
  règles et ses décisions voyagent avec son code. La première tâche qui le modifie les ajoute,
  dans le même commit que sa modification (`feature verify` donne la commande ; `gitlab mr`
  refuse sans eux). Pour les ajouter d'un coup à tous les sous-modules partagés, avant
  qu'une tâche n'en modifie un (à l'installation par exemple), lancez
  `odoo-harness gitlab shared <tâche>` :
  - **Premier lancement :** pour chaque sous-module de `CUSTOM_ADDONS`, sur le GitLab du
    projet, dont la branche n'a pas les fichiers, elle les écrit dans un worktree de la pointe
    de cette branche, `.harness/shared/<chemin>/`. Rien n'est poussé. Remplissez chaque
    `ARCHITECTURE.md` à partir du code du même dossier.
  - **Second lancement :** elle y commite les fichiers, pousse la branche `<tâche>` du projet
    du sous-module et ouvre sa merge request vers la branche du `.gitmodules`.
  - Le projet et ses pointeurs ne changent pas : il reçoit les fichiers quand son pointeur
    avance. Une tâche qui modifie le sous-module depuis un pointeur plus ancien n'a pas à les
    ajouter de nouveau.
- Le début de session nomme chaque sous-module partagé en une ligne, et n'affiche ses dernières
  décisions que si la branche de la tâche en cours le modifie.
- Le garde refuse les push sur la branche du sous-module, et `feature start` récupère le commit
  du sous-module que chaque branche de tâche enregistre.

Un autre projet reçoit la modification quand il déplace son propre pointeur. Sa vérification
teste alors les modules partagés modifiés avec ses propres modules.

## Mise à jour

**Le plugin** se met à jour automatiquement quand une nouvelle version est publiée (sa `version`
dans `marketplace.json`). Claude Code vous demande ensuite de lancer `/reload-plugins`. Pour
mettre à jour tout de suite (application de bureau : Customize → Odoo harness → **Update**) :

```bash
claude plugin update odoo-harness@odoo-harness
```

Pour désactiver les mises à jour automatiques, allez dans `/plugin` → **Marketplaces** →
`odoo-harness` → **Disable auto-update**.

**Les fichiers du harness d'un projet** : lancez `/odoo-harness:update` dans le projet, puis
committez le résultat. Il rafraîchit le bloc de `CLAUDE.md`, les réglages et la version minimale,
et conserve votre état et votre configuration.

**Un projet installé avant la 2.0**, avec une copie du moteur dans `harness/` :

1. Installez `odoo-harness`. L'ancien plugin `odoo-harness-<N>` continue de piloter le projet
   jusqu'à l'étape suivante.
2. Lancez `/odoo-harness:update` dans le projet.
3. Une fois tous vos projets migrés, supprimez l'ancien plugin :

```bash
claude plugin uninstall odoo-harness-<N>@odoo-harness
```

**Une nouvelle version d'Odoo** est une migration. Changez `ODOO_VERSION` et `ODOO_IMAGE` dans
`harness/harness.env`, puis suivez `references/migrations.md` dans le guide de la nouvelle version,
dans le skill `odoo`.

## Désinstallation

**Le désactiver pour vous dans un projet :**

```bash
claude plugin disable odoo-harness@odoo-harness --scope local
```

**Retirer le plugin de votre machine.** Cela ne change pas vos dépôts Odoo.

```bash
claude plugin uninstall odoo-harness@odoo-harness
```

Supprimez ensuite `~/.odoo-harness/` et `~/.local/bin/odoo-harness`. Pour retirer aussi la
marketplace et tous les plugins installés depuis elle :

```bash
claude plugin marketplace remove odoo-harness
```

**Retirer le harness d'un dépôt.** Faites-le avant de désinstaller le plugin :

1. Arrêtez les conteneurs avec `odoo-harness compose down`. Ajoutez `-v` seulement si vous voulez
   aussi supprimer les volumes de la base de test.
2. Dans `CLAUDE.md`, supprimez le bloc entre `<!-- odoo-harness:start -->` et
   `<!-- odoo-harness:end -->`.
3. Dans `.claude/settings.json`, retirez `odoo-harness@odoo-harness` de `enabledPlugins`,
   `odoo-harness` de `extraKnownMarketplaces`, et les permissions du harness dont vous ne voulez
   plus.
4. Supprimez `harness/` et `.harness/`, ainsi que `e2e/`, `.pylintrc` et
   `.pre-commit-config.yaml` si vous ne les gardez pas.
5. Gardez ou archivez `PROGRESS.md`, `DECISIONS.md`, `tasks/` et `BOOTSTRAP.md`, qui
   contiennent l'historique du projet.

## Travailler sur le harness

Lancez les tests :

```bash
pip install pytest shellcheck-py "pylint-odoo==10.0.12"
```

```bash
python -m pytest -q
```

- **Ajouter une version d'Odoo :** ajoutez-la à `versions.json`, écrivez son guide dans
  `skills/odoo/versions/<version>/` à l'aide de `tools/odoo-skill-extract/`, ajoutez les règles
  `odoo-version-api` de ce qui change à sa frontière avec la version suivante
  (`engine/checks/odoo_version_api.py`, chacune vérifiée sur le cœur des deux versions), et
  ajoutez-la à la matrice CI dans `.github/workflows/ci.yml`.
- **Modifier le moteur :** augmentez `engine/VERSION` dès qu'un changement peut modifier un verdict
  ou une commande.
- **Publier :** augmentez `version` de l'entrée `odoo-harness` dans
  `.claude-plugin/marketplace.json` dans chaque pull request qui change un fichier livré (le job CI
  `release-version` le vérifie). Claude Code et l'application de bureau ne proposent la mise à
  jour que lorsque cette version augmente.

Conception et décisions : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) et
[DECISIONS.md](DECISIONS.md). Le harness s'appuie sur
[Learn Harness Engineering](https://walkinglabs.github.io/learn-harness-engineering/fr/).
