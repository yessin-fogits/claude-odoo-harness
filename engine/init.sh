#!/usr/bin/env bash
# Initialization step 1: executable environment.
# Builds the test image (the project's Dockerfile), brings the harness stack up,
# prepares the disposable test DB with demo data, installs every custom module of
# the project and runs the baseline verification. Safe to run again at any time.
# In dev DB mode (DEV_DB in harness/dev.local.env) there is no harness PostgreSQL and no test DB:
# the harness works on the dev DB, on the dev stack's server, like the developer. It is checked
# (reachable, neutralized), never created, dropped or reset; the baseline verification updates
# the custom modules on it and runs their tests there.
#
#   odoo-harness init            full initialization
#   odoo-harness init --check    quick health check (no install, no tests)
#   odoo-harness init --reset    drop the test DB and the databases older harness versions left
#                                (never the dev DB), then full initialization
set -uo pipefail
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"

mode=full
case "${1:-}" in
    --check) mode=check ;;
    --reset) mode=reset ;;
    "") ;;
    *) echo "usage: $0 [--check|--reset]" >&2; exit 2 ;;
esac

LOG_DIR="$REPO_ROOT/.harness/logs"
mkdir -p "$LOG_DIR"

require_docker() {
    if ! command -v docker >/dev/null 2>&1; then
        redpen env "docker not found" \
            "The harness runs Odoo and PostgreSQL with Docker Compose." \
            "Install Docker Engine with the compose plugin, then re-run odoo-harness init."
        exit 1
    fi
    if ! docker info >/dev/null 2>&1; then
        redpen env "docker daemon not reachable" \
            "The docker CLI is installed but cannot talk to the daemon." \
            "Start Docker (or check your permissions on the docker socket), then re-run odoo-harness init."
        exit 1
    fi
}

require_enterprise() {
    [ -z "${ENTERPRISE_DIR:-}" ] && return 0
    if [ ! -d "$REPO_ROOT/$ENTERPRISE_DIR" ] || [ -z "$(ls -A "$REPO_ROOT/$ENTERPRISE_DIR" 2>/dev/null)" ]; then
        redpen env "Odoo Enterprise not found in $ENTERPRISE_DIR" \
            "The project uses Enterprise modules (ENTERPRISE_DIR in harness/harness.env, or harness/dev.local.env on this machine); without them the custom modules cannot install." \
            "Clone odoo/enterprise branch $ODOO_VERSION into $ENTERPRISE_DIR (next to the repository, as the dev stack does), or empty ENTERPRISE_DIR if the project does not use Enterprise."
        exit 1
    fi
}

# The fogits dev stack's image (detect_project.DEV_DOCKERFILE) is used as it is, never built
# here: when it is missing, the developer builds it as the dev stack's launcher does.
build_image() {
    if [ -n "${ODOO_SOURCE_DIR:-}" ] && [ ! -f "$REPO_ROOT/$ODOO_SOURCE_DIR/release.py" ]; then
        redpen env "no Odoo source in $ODOO_SOURCE_DIR" \
            "The harness runs the dev stack's Odoo source (ODOO_SOURCE_DIR in harness/harness.env), which the dev stack copies there from its image the first time it starts." \
            "Start the dev stack once, or empty ODOO_SOURCE_DIR in harness/harness.env to run the image's Odoo."
        exit 1
    fi
    if [ -z "${ODOO_DOCKERFILE:-}" ]; then
        if [ -f "$REPO_ROOT/docker-compose/first_build/Dockerfile" ] \
                && ! docker image inspect "$ODOO_IMAGE" >/dev/null 2>&1; then
            redpen env "image $ODOO_IMAGE not found on this machine" \
                "The harness tests with the dev stack's image as it is and never builds it." \
                "Build it as the dev stack does: docker build docker-compose/first_build --tag $ODOO_IMAGE (if its base image is in a private registry, run docker login <registry> first), then re-run odoo-harness init."
            exit 1
        fi
        return 0
    fi
    local log="$LOG_DIR/build.log"
    step "building $ODOO_IMAGE from $ODOO_DOCKERFILE (log: ${log#"$REPO_ROOT"/})"
    if ! docker build -f "$REPO_ROOT/$ODOO_DOCKERFILE" -t "$ODOO_IMAGE" "$REPO_ROOT" >"$log" 2>&1; then
        tail -20 "$log" >&2
        redpen env "the project image does not build from $ODOO_DOCKERFILE" \
            "The harness tests with the project's own image, so the Python dependencies match production." \
            "If the base image is in a private registry, run docker login <registry> first. Otherwise fix the Dockerfile (a human change), or set ODOO_DOCKERFILE= and ODOO_IMAGE=odoo:$ODOO_VERSION in harness/harness.env."
        exit 1
    fi
    ok "image $ODOO_IMAGE built"
}

check_dev_db() {
    dev_mode || return 0
    step "checking the dev database '$DEV_DB'"
    python3 "$ENGINE_DIR/hlib.py" devcheck || return 1
    ok "dev database '$DEV_DB' reachable and neutralized"
}

# A .pylintrc validating another Odoo version: the harness lint passes the right version
# itself, so it only misleads CI and pre-commit. Reported, never blocking (a human change).
check_lint_config() {
    python3 "$ENGINE_DIR/static_checks.py" --lint-config >/dev/null || true
}

check() {
    local failed=0 running svc services=(db odoo)
    python3 "$ENGINE_DIR/hlib.py" submodules || failed=1
    check_lint_config
    dev_mode && services=(odoo)
    running="$(dc ps --status running --services 2>/dev/null)"
    for svc in "${services[@]}"; do
        if grep -qx "$svc" <<<"$running"; then
            ok "$svc container running"
        else
            redpen env "$svc container is not running" \
                "The stack is stopped or the container crashed." \
                "Run odoo-harness init. If it keeps failing, read: odoo-harness compose logs $svc"
            failed=1
        fi
    done
    if ! dev_mode && grep -qx db <<<"$running"; then
        if test_db_exists; then
            ok "test DB '$TEST_DB' exists"
        else
            redpen env "test DB '$TEST_DB' does not exist" \
                "The disposable test database was never created or was dropped." \
                "Run odoo-harness init to create it and install the custom modules."
            failed=1
        fi
    fi
    if grep -qx odoo <<<"$running"; then
        if curl -fsS "http://localhost:${ODOO_PORT}/web/health" >/dev/null 2>&1; then
            ok "Odoo answers on http://localhost:${ODOO_PORT}"
        else
            redpen env "Odoo does not answer on http://localhost:${ODOO_PORT}/web/health" \
                "The server is starting, crashed at startup, or the port is taken." \
                "Wait a few seconds and re-run odoo-harness init --check. Otherwise read: odoo-harness compose logs odoo"
            failed=1
        fi
    fi
    check_dev_db || failed=1
    return "$failed"
}

reset_test_db() {
    # the filestore path below is in the dev data directory in dev DB mode
    if [[ -z "$TEST_DB" || "$TEST_DB" == */* || "$TEST_DB" == . || "$TEST_DB" == .. ]]; then
        redpen env "invalid TEST_DB '$TEST_DB'" \
            "The reset deletes filestore/<TEST_DB>; an empty name or a path could delete more." \
            "Set TEST_DB in harness/harness.env to a database name, not a path (harness_test)."
        exit 1
    fi
    dc stop odoo >/dev/null 2>&1
    if dev_mode; then
        step "the dev database '$DEV_DB' is never reset; dropping what older harness versions left"
    else
        step "dropping test DB '$TEST_DB' and its filestore"
        if ! psql_db "DROP DATABASE IF EXISTS \"${TEST_DB//\"/\"\"}\" WITH (FORCE)" >/dev/null; then
            redpen env "cannot drop the test DB '$TEST_DB'" \
                "The reset starts from an empty test DB; its filestore is kept while the database stays." \
                "Read: odoo-harness compose logs db. Fix it, then re-run odoo-harness init --reset."
            exit 1
        fi
        dc run --rm -T --entrypoint rm odoo -rf "/var/lib/odoo/filestore/${TEST_DB}" >/dev/null 2>&1
    fi
    python3 "$ENGINE_DIR/hlib.py" leftovers || {
        redpen env "some databases older harness versions left could not be dropped" \
            "The reset drops them (never the dev DB); the lines above say which and why." \
            "Fix what they report, then re-run odoo-harness init --reset."
        exit 1
    }
}

install_modules() {
    local action log rc
    if test_db_exists; then action=-u; else action=-i; fi
    log="$LOG_DIR/init-install.log"
    step "odoo $action $(modules_or_base) on '$TEST_DB' (log: ${log#"$REPO_ROOT"/})"
    odoo_run -d "$TEST_DB" "$action" "$(modules_or_base)" --stop-after-init >"$log" 2>&1
    rc=$?
    if [ "$rc" -ne 0 ] || grep -qE ' (ERROR|CRITICAL) |^Traceback' "$log"; then
        grep -nE ' (ERROR|CRITICAL) |^Traceback' -A 12 "$log" | head -40 >&2
        redpen env "module install/update failed on '$TEST_DB'" \
            "Odoo logged errors while loading the custom modules (excerpt above, full log in ${log#"$REPO_ROOT"/})." \
            "Fix the first error in the log (manifest, XML, Python import, missing dependency), then re-run odoo-harness init."
        return 1
    fi
    ok "modules installed/updated: $(modules_or_base)"
}

start_server() {
    step "starting Odoo"
    if ! dc up -d odoo >/dev/null 2>&1 || ! python3 "$ENGINE_DIR/hlib.py" wait-odoo; then
        redpen env "Odoo container did not become healthy" \
            "The server crashed at startup or /web/health never answered." \
            "Read: odoo-harness compose logs odoo. Fix the first error, then re-run odoo-harness init."
        return 1
    fi
    ok "Odoo running on http://localhost:${ODOO_PORT} (db: $(dev_mode && echo "$DEV_DB" || echo "$TEST_DB"))"
}

baseline_verify() {
    step "baseline verification"
    python3 "$ENGINE_DIR/verify.py" || {
        redpen verify "baseline verification failed" \
            "The code on this branch does not pass the harness verification." \
            "Fix the failures reported above before starting any feature work."
        return 1
    }
}

require_docker

if [ "$mode" = check ]; then
    check && ok "health check OK"
    exit $?
fi

# Each developer's own settings (port, dev DB mode), from the plugin's template on a fresh checkout.
python3 "$ENGINE_DIR/hlib.py" localenv || true
python3 "$ENGINE_DIR/hlib.py" prune-images
# A submodule holding addons (often a GitLab project several projects share) must be checked out.
python3 "$ENGINE_DIR/hlib.py" submodules || exit 1
check_lint_config
require_enterprise
build_image

if dev_mode; then
    check_dev_db || exit 1
else
    step "starting database"
    if ! dc up -d --wait db >/dev/null 2>&1; then
        redpen env "PostgreSQL container did not become healthy" \
            "The db service failed to start (image pull, volume or port problem)." \
            "Read: odoo-harness compose logs db. Fix it, then re-run odoo-harness init."
        exit 1
    fi
    ok "database running"
fi

# The layers verify skips when their inputs are unchanged ran on the test DB as it was.
rm -f "$REPO_ROOT/.harness/verify-cache.json"
[ "$mode" = reset ] && reset_test_db

# In dev DB mode the baseline verification loads the modules on the dev DB itself.
dev_mode || install_modules || exit 1
start_server || exit 1
baseline_verify || exit 1
ok "baseline OK"
