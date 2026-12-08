# claude-odoo-harness

A [Claude Code](https://claude.com/claude-code) plugin for working on Odoo projects, from 16.0
to 20.0.

> 🇫🇷 [Version française](README.fr.md)

With the harness:

- **Claude works on one feature at a time.** Starting a second one is refused.
- **A feature is done only when it passes verification**: static checks, Odoo tests and
  Playwright end-to-end tests.
- **Progress is saved in your repository**, so any session or teammate can pick up the work.

## Contents

- [Requirements](#requirements)
- [Install](#install)
- [Build a feature](#build-a-feature)
- [Commands](#commands)
- [Files added to your repository](#files-added-to-your-repository)
- [What Claude Code gains](#what-claude-code-gains)
- [Autonomous loop](#autonomous-loop)
- [Teammates](#teammates)
- [Update](#update)
- [Uninstall](#uninstall)
- [Work on the harness](#work-on-the-harness)

## Requirements

- Claude Code
- Docker with the compose plugin
- Python 3.10+
- git

## Install

### 1. Once per machine: install the plugin

In Claude Code, keep the default user scope:

```
/plugin marketplace add yessin-fogits/claude-odoo-harness@main
/plugin install odoo-harness@odoo-harness
```

No SSH key is needed: the plugin is cloned over HTTPS.

### 2. Once per project: set up the harness

Start Claude Code in one of these folders, then run `/odoo-harness:init`:

- the root of the Odoo repository;
- the client workspace, `~/Project/<client>`, with the repository in `git/` and Odoo Enterprise
  in `enterprise/`.

In an Odoo repository without the harness, the first session offers this once.

`init` reads your project and asks you to confirm what it found: custom and third-party
addons, Enterprise, Odoo version and image, base branch, GitLab project and deployment files.

On a project that already has code, it also writes a map of the modules in `ARCHITECTURE.md`
and proposes the open tasks from your Odoo as features, through the Odoo MCP connector.

Documents the project already had under other names (`Architecture.md`, `docs/decisions.md`,
`claude.md`...) are moved to the harness names instead of getting an empty template next to
them, and a second copy is reported. `init` then checks what they say against the code and
corrects what is false. Past decisions are never rewritten: a new dated decision supersedes them.

It then goes through four steps:

| Step | Result |
|---|---|
| 1. Test environment | The project's image with its own PostgreSQL, port and disposable test database, and every custom module installed. Your dev stack is not touched. In dev DB mode (`DEV_DB`), it has no database of its own: it works on your dev database, like you (neutralized, no demo data, never reset), and runs every test there. |
| 2. Tests | One passing test at each level: unit, integration and e2e |
| 3. `BOOTSTRAP.md` | How to start, verify and reset the project, for you to review |
| 4. `tasks/` | The work split into small features, one file per task, for you to review. With several developers, each one adds a task's features when taking it |

`init` also offers to allow the `odoo-harness` command in your user settings, so Claude stops
asking permission for it. To open merge requests, set `GITLAB_TOKEN` (api scope) in your
environment or in the git-ignored `.env` file. Never commit it.

`init` commits the harness on your current branch. Merge that commit into the base branch before
teammates start task branches.

## Build a feature

You can ask Claude to do all of this, or run the commands yourself:

```bash
# 1. Describe the behavior and how to check it
odoo-harness feature add \
  --task T2003 \
  --behavior "Salesperson applies a 10% discount on a quotation line" \
  --verify "unit: /sale_discount" \
  --verify "e2e: e2e/test_T2003_1_discount.py"
#    this checks out the T2003 branch (yours, a teammate's from GitLab, or a new one)
#    and writes tasks/T2003.json there; the feature is F-T2003-1

# 2. Start it
odoo-harness feature start F-T2003-1

# 3. Write the code and the tests, then verify
odoo-harness feature verify F-T2003-1

# 4. Once every feature of the task passes, commit with your own message
#    (Claude asks you for it), then open the merge request
odoo-harness gitlab mr T2003
```

If verification fails, each error says why it happened and how to fix it. Fix the problem and
run `feature verify` again.

No Odoo task yet? Use a short name as `--task` (letters, digits, `-` and `_`), and give it the
real code later:

```bash
odoo-harness feature rename-task remise-devis T2003
```

## Commands

Run them from the repository or the client workspace.

### Features

| Command | What it does |
|---|---|
| `feature status` | Shows the features and their state |
| `feature add --task T2003 --behavior ... --verify ... [--id F-T2003-1] [--no-branch]` | Adds a feature to a task, on the task's branch. `--verify` is repeatable: `unit: <test-tags>`, `integration: <test-tags>` or `e2e: <file>` |
| `feature start F-T2003-1 [--reopen] [--no-branch]` | Starts a feature and checks out its task branch: the local one, a teammate's from GitLab (brought up to date), or a new one from the base branch. Refused if another feature is in progress in this checkout or in its task |
| `feature verify F-T2003-1` | Runs the verification. This is the only way to mark a feature `passing` |
| `feature block F-T2003-1 --reason ...` | Marks a feature as blocked |
| `feature rename-task OLD NEW` | Renames a task: its files in `tasks/` and its local branch. Feature ids and existing commits keep the old name. If the old branch or merge request is on GitLab, close it yourself |
| `feature check` | Checks `tasks/*.json`: valid files, unique ids, one feature in progress per task at most, and evidence for each passing feature |
| `feature list` | Every feature as JSON, with those in progress in this checkout |

### Checks

| Command | What it does |
|---|---|
| `verify` | Runs the three layers below on what changed on the branch |
| `static [--all \| FILE...]` | Runs the static checks. `--all` lists the existing problems across the project |
| `map [--json]` | Shows the modules, models and dependencies |

Verification runs in this order and stops at the first failure:

1. **Static**: syntax, XML, manifests, project checks and pylint-odoo, on the changed custom
   modules.
2. **Odoo tests**: on the test database (in dev DB mode, on your dev database). A feature
   loads only the modules it changes (third-party ones included) and runs only the Odoo tests
   it declares (`unit:` / `integration:`); a feature with only an e2e test is verified by it.
   The baseline (`odoo-harness verify`, `init`) still runs every module's tests.
3. **End-to-end**: Playwright tests, with a clean server log.

Syntax, XML, manifest and security CSV errors always block. Project checks and pylint block
only on lines changed on the branch.

### Environment

| Command | What it does |
|---|---|
| `init` | Builds the test environment |
| `init --check` | Runs a quick health check |
| `init --reset` | Drops the test database and the databases older harness versions left (never the dev DB), then rebuilds |
| `compose ...` | Runs `docker compose` on the harness stack, such as `compose ps` or `compose logs odoo` |

**Disk.** The lint and e2e tool images (about 1.5 GB) exist once per machine, shared by every
project; `init` removes the per-project copies older engines built. A project adds only its
test database and filestore (a few hundred MB): `compose down -v` frees them, `init`
recreates them. With the fogits dev stack (`docker-compose/first_build`), the harness builds
and copies no Odoo image: it uses the dev stack's image as it is and mounts its Odoo source
(`ODOO_SOURCE_DIR`, `../addons`) read-only. When that image is missing, `init` prints the
`docker build` command to run and stops.

### Delivery

| Command | What it does |
|---|---|
| `gitlab push T2003` | Pushes the task branch |
| `gitlab mr T2003 [--title ...]` | Pushes the task branch and opens its merge request to the base branch (`staging` by default), once every feature of the task passes |
| `gitlab shared T2003` | Adds the knowledge files to every shared submodule that lacks them: the branch `T2003` and a merge request in each submodule's project. Run it twice: the first run writes the files, the second ships them once `ARCHITECTURE.md` is filled (see "Shared submodules") |
| `guide capture T2003`, `guide build T2003` | Produces the French user guide of a completed task, with screenshots from its e2e tests. `/odoo-harness:guide T2003` runs the whole process |
| `guide check` | Lists the guides that no longer match their task |

### Harness

| Command | What it does |
|---|---|
| `loop run`, `loop status` | Runs the [autonomous loop](#autonomous-loop), or shows its last run |
| `where` | Shows the repository, the engine and their versions |
| `link` | Refreshes the `~/.local/bin/odoo-harness` command |

## Files added to your repository

| File | Purpose |
|---|---|
| `CLAUDE.md` | The rules Claude follows on this project |
| `BOOTSTRAP.md` | How to start, verify and reset the project |
| `PROGRESS.md` | What concerns the whole project: known issues, next steps. The harness does not write it |
| `DECISIONS.md` | Dated decisions of the project |
| `ARCHITECTURE.md` | Modules, models, dependencies, risks and debt |
| `tasks/<task>.json` | The features of one task and their state. Changed only by `odoo-harness feature` |
| `tasks/<task>.md` | The notes of one task: its features, what is done and left, known issues, decisions, next steps |
| `.gitattributes` | `DECISIONS.md merge=union`, so two branches that append decisions merge |
| `e2e/` | Playwright tests |
| `harness/harness.env` | Project settings, shared by the team: Odoo version and image, addon folders, Enterprise checkout, test database, base branch, GitLab project, protected paths, minimum harness version |
| `harness/dev.local.env` | Each developer's own settings, git-ignored: the harness Odoo's port, the dev database mode (`DEV_*`), the e2e login and passwords, an Enterprise checkout elsewhere. Created by `odoo-harness init` when missing |
| `harness/checks/` | Checks specific to the project |
| `harness/errors_project.py` | Project-specific "why / how to fix" messages |
| `harness/evidence/` | One proof file per passing feature |

## What Claude Code gains

**Automatic actions**

- **At session start:** loads the project state and the guide for its Odoo version.
- **After each edit:** runs the static checks.
- **At the end of each turn:** checks that the work is left in a clean state.
- **At all times, blocks:**
  - edits to the feature list, the evidence and the harness engine;
  - edits to Odoo core, Enterprise and deployment files;
  - commands that drop or target a database other than the test one;
  - commands that delete Docker volumes or skip git hooks;
  - pushes to `main`, `master`, `production` and the base branch.

**Skills**

| Skill | Use |
|---|---|
| `/odoo-harness:init` | Set up the harness in a project |
| `/odoo-harness:update` | Refresh the project's harness files |
| `/odoo-harness:guide T2003` | Write the user guide of a completed task |
| `/odoo-harness:add-harness-check` | Turn a mistake found in review into an automatic check |
| `odoo` | Odoo reference for each version: ORM, views, security, OWL, controllers, tests, migrations. Claude uses it on its own |

**Agents**

| Agent | Use |
|---|---|
| `odoo-reviewer` | Reviews the current feature and proposes new checks |
| `odoo-explorer` | Finds parent definitions in the Odoo source of your version |

## Autonomous loop

`odoo-harness loop run` lets a headless Claude Code session implement and verify the next feature
of `tasks/`, one feature per run. It never commits: you review the result and commit it with your
own message.
It leaves alone the tasks whose branch is already on GitLab: a teammate is on them.

```mermaid
flowchart TD
    P["Preflight checks"] --> S{"Feature to work on?"}
    S -->|"no"| E(["End"])
    S -->|"yes"| M["Claude implements it"]
    M --> V["odoo-harness feature verify"]
    V -->|"pass, with --review"| R["odoo-reviewer agent"]
    V -->|"pass, no --review"| C(["End: verified, not committed"])
    V -->|"fail"| A{"Attempts left?"}
    R -->|"accepted"| C
    R -->|"rejected"| A
    A -->|"yes"| M
    A -->|"no"| B(["End: work stashed,<br/>feature blocked, not committed"])
```

**Before you start**

- The working tree must be clean.
- `odoo-harness init --check` must pass.
- The `claude` CLI must be logged in, with the plugin installed.

**Good to know**

- The loop picks the feature in progress, otherwise the first one not started.
- The loop does not commit, push or open the merge request. Commit its work with your own
  message before the next run, which needs a clean tree; open the merge request with
  `odoo-harness gitlab mr <task>` once the task is complete.
- Failed work is kept in a named `git stash`. The name and the reason are in the task's notes.

| Option | Effect | Default |
|---|---|---|
| `--attempts N` | Attempts per feature | 3 |
| `--review` | Also requires an Accept from the `odoo-reviewer` agent | off |
| `--branch NAME` | Creates this branch first and works on it | none |
| `--max-turns N` | Turn limit per agent call | 80 |
| `--max-budget-usd N` | Dollar limit per agent call | none |
| `--timeout N` | Time limit per agent call, in seconds | 3600 |

Logs are in `.harness/loop/<run>/`.

## Teammates

Each person installs the plugin once, as in [Install](#install), step 1. Claude Code also offers
it when you open a repository that uses the harness. A fresh clone needs nothing else.

Several developers share a project by working on separate tasks. Each task has its own branch
and its own files, `tasks/<task>.json` and `tasks/<task>.md`, so two merge requests never
conflict on the harness files. A task is in progress on one branch at a time: `feature status`
shows a teammate's work as `in_progress, other branch`, and it does not block yours. To take
over a teammate's task, run `feature start` on one of its features: the harness checks out the
task branch from GitLab and brings it up to date.

A project installed by an engine before 3.0 has a single `feature_list.json`.
`/odoo-harness:update` splits it into task files. Merge that into the base branch before anyone
opens a task branch.

If the plugin is older than the project's `HARNESS_VERSION`, `odoo-harness` refuses to run and
asks you to update it.

### Shared submodules

Some modules live in a GitLab project that several projects include as a git submodule (for
example `extra-addons/l10n_tn_account`, branch `19.0` in `.gitmodules`). A task may change
both the project and such a module. The harness handles that case:

- Verify looks inside the submodule. A changed shared module is linted, upgraded and tested
  like a custom one (Odoo also updates the project's modules that depend on it).
- `odoo-harness gitlab mr <task>` ships it in two merge requests:
  - **First run:** it pushes the submodule's commit to the branch `<task>` of its project and
    opens that project's merge request (target: the `.gitmodules` branch). It also opens this
    project's merge request as Draft.
  - **Once the submodule's merge request is merged:** run the command again. It pulls the
    branch into the task branch (the pointer moves to the merged commit), commits, pushes, and
    marks the project's merge request ready. If the pull brought changes the evidence did not
    test, it stays Draft until you verify again.
- The shared project carries its own `CLAUDE.md`, `DECISIONS.md` and `ARCHITECTURE.md`, so its
  rules and decisions travel with its code. The first task that changes it adds them, in the
  same commit as its change (`feature verify` gives the command; `gitlab mr` refuses without
  them). To add them to every shared submodule at once, before any task changes one (at
  install, for example), use `odoo-harness gitlab shared <task>`:
  - **First run:** for each submodule in `CUSTOM_ADDONS`, on the project's GitLab, whose branch
    lacks the files, it writes them in a worktree of the branch tip,
    `.harness/shared/<path>/`. Nothing is pushed. Fill each `ARCHITECTURE.md` from the code in
    the same folder.
  - **Second run:** it commits the files there, pushes the branch `<task>` of the submodule's
    project and opens its merge request to the `.gitmodules` branch.
  - The project and its pointers do not change: it gets the files when its pointer moves. A
    task that changes the submodule from an older pointer is not asked to add them again.
- The session start names each shared submodule in one line, and shows its last decisions only
  when the current task branch changes it.
- The guard denies pushes to the submodule's branch, and `feature start` checks out the
  submodule commit that each task branch records.

Another project gets the change when it moves its own pointer. Its verify then tests the
changed shared modules with its own modules.

## Update

**The plugin** updates automatically when a new version is released (its `version` in
`marketplace.json`). Claude Code then asks you to run `/reload-plugins`. To update right away
(the desktop app: Customize → Odoo harness → **Update**):

```bash
claude plugin update odoo-harness@odoo-harness
```

To turn off automatic updates, go to `/plugin` → **Marketplaces** → `odoo-harness` →
**Disable auto-update**.

**A project's harness files**: run `/odoo-harness:update` in the project, then commit the
result. It refreshes the `CLAUDE.md` block, the settings and the minimum version, and keeps
your state and configuration.

**A project installed before 2.0**, with a copy of the engine in `harness/`:

1. Install `odoo-harness`. The old `odoo-harness-<N>` plugin keeps driving the project until the
   next step.
2. Run `/odoo-harness:update` in the project.
3. Once all your projects are migrated, remove the old plugin:

```bash
claude plugin uninstall odoo-harness-<N>@odoo-harness
```

**A new Odoo version** is a migration. Change `ODOO_VERSION` and `ODOO_IMAGE` in
`harness/harness.env`, then follow `references/migrations.md` in the new version's guide, in
the `odoo` skill.

## Uninstall

**Turn it off for yourself in one project:**

```bash
claude plugin disable odoo-harness@odoo-harness --scope local
```

**Remove the plugin from your machine.** This does not change your Odoo repositories.

```bash
claude plugin uninstall odoo-harness@odoo-harness
```

Then delete `~/.odoo-harness/` and `~/.local/bin/odoo-harness`. To also remove the marketplace
and every plugin installed from it:

```bash
claude plugin marketplace remove odoo-harness
```

**Remove the harness from a repository.** Do this before uninstalling the plugin:

1. Stop the containers with `odoo-harness compose down`. Add `-v` only if you also want to
   delete the test database volumes.
2. In `CLAUDE.md`, delete the block between `<!-- odoo-harness:start -->` and
   `<!-- odoo-harness:end -->`.
3. In `.claude/settings.json`, remove `odoo-harness@odoo-harness` from `enabledPlugins`,
   `odoo-harness` from `extraKnownMarketplaces`, and any harness permissions you no longer want.
4. Delete `harness/` and `.harness/`, plus `e2e/`, `.pylintrc` and `.pre-commit-config.yaml` if
   you don't keep them.
5. Keep or archive `PROGRESS.md`, `DECISIONS.md`, `tasks/` and `BOOTSTRAP.md`, which
   hold the project's history.

## Work on the harness

Run the tests:

```bash
pip install pytest shellcheck-py "pylint-odoo==10.0.12"
```

```bash
python -m pytest -q
```

- **Add an Odoo version:** add it to `versions.json`, write its guide in
  `skills/odoo/versions/<version>/` with the help of `tools/odoo-skill-extract/`, add
  `odoo-version-api` rules for what changes at its boundary with the next version
  (`engine/checks/odoo_version_api.py`, each checked against the core of both versions), and
  add it to the CI matrix in `.github/workflows/ci.yml`.
- **Change the engine:** bump `engine/VERSION` whenever a change can alter a verdict or a
  command.
- **Release:** raise `version` of the `odoo-harness` entry in `.claude-plugin/marketplace.json`
  in every pull request that changes a shipped file (the `release-version` CI job checks it).
  Claude Code and the desktop app offer the update only when this version goes up.

Design and decisions: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[DECISIONS.md](DECISIONS.md). The harness is based on
[Learn Harness Engineering](https://walkinglabs.github.io/learn-harness-engineering/fr/).
