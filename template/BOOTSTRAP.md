# Bootstrap contract

This file is the contract between the humans and the agents working on this repository.
`odoo-harness init` must satisfy it before any feature work starts. If it does not, fixing it is the first task.

## Environment
- Odoo version: {{ODOO_VERSION}}, test image `{{ODOO_IMAGE}}` (built from `{{ODOO_DOCKERFILE}}` when set), PostgreSQL image `{{POSTGRES_IMAGE}}`
- Test runtime: the harness's own compose stack (its own containers, database and port; `odoo-harness init`), settings in `harness/harness.env` (shared) and `harness/dev.local.env` (each developer's machine, not versioned)
- Custom addons (the project's code): `{{CUSTOM_ADDONS}}`
- Third-party addons (OCA and vendors, may be changed): `{{THIRD_PARTY_ADDONS}}`
- Odoo Enterprise (read-only, outside the repository): `{{ENTERPRISE_DIR}}`
- Test database: `{{TEST_DB}}` with demo data (disposable, recreated by `odoo-harness init --reset`)
- Dev database (dev DB mode only, `DEV_DB` in a developer's `harness/dev.local.env`): the harness works on it alone, like the developer: the Odoo tests and the e2e tests run there. A neutralized copy of the client's data, without demo data; verify installs the modules changed on the branch that it lacks and updates the others; never dropped or reset. There is no test database in this mode.
- Git: task branches, named after the task, start from `{{BASE_BRANCH}}`; merge requests target it (GitLab project `{{GITLAB_PROJECT}}`)

## Commands
| Purpose | Command |
|---|---|
| Start / initialize | `odoo-harness init` |
| Quick health check | `odoo-harness init --check` |
| Reset the test DB (and drop what older harness versions left) | `odoo-harness init --reset` |
| Verify (3 layers) | `odoo-harness verify` |
| Feature workflow | `odoo-harness feature status \| add \| start \| block \| verify` |
| Web UI | http://localhost:<ODOO_PORT> (`harness/dev.local.env`, default 18069) |

## Expected baseline
`odoo-harness init` ends with `✓ baseline OK`, which means:
- the `db` (not in dev DB mode) and `odoo` containers are running and Odoo answers on `/web/login`;
- in dev DB mode: the dev DB is reachable and neutralized;
- the test DB exists and every custom module installs without error (in dev DB mode: every custom module the dev DB has installed updates there);
- `odoo-harness verify` passes on the current code.

## Off-limits
- Odoo core and Odoo Enterprise: extend them in custom modules.
- Deployment files, changed by a human: `{{PROTECTED_PATHS}}`.
- Dropping, resetting or restoring the dev DB (`DEV_DB`): a human does. Any other database may be created and dropped as needed.
- Credentials: never write a token or password in a tracked file.

## Ready means
The four initialization steps are done:
1. [ ] Executable environment: `odoo-harness init` reaches `✓ baseline OK`.
2. [ ] Verifiable test frame: at least one passing test at each level (unit, integration, e2e).
3. [ ] This contract is filled in and reviewed by a human.
4. [ ] The work is split into features (`tasks/<task>.json`), reviewed by a human; or, with several developers, each one adds a task's features when taking it.
