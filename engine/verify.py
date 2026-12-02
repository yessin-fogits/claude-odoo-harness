#!/usr/bin/env python3
"""Three-layer completion validation. Run it through odoo-harness verify.

  L1 static   static_checks.py + pylint-odoo (lint container, the project's rcfile)
              on the custom modules changed on this branch
  L2 runtime  Odoo tests on the test DB: the changed modules, third-party (OCA)
              ones included, and every custom module that depends on them
              (odoo -u ... --test-tags); the baseline (no feature) updates and tests
              every custom module and the changed third-party ones
  L3 system   Playwright e2e against the restarted server, clean server log,
              optional install of the changed modules on a fresh DB. In dev DB mode
              (DEV_DB) the e2e tests run on the dev DB, updated with -u first, after a
              check that it is reachable and neutralized

Layers run in order and stop at the first failure. Without --e2e the whole e2e
suite runs. With --feature, the whole suite also runs when the feature's changes
touch more than one module or shared files (cross-component change).
Pre-existing problems of modules this branch does not touch do not block: they are
reported by `odoo-harness static --all` (debt), and fixed when a feature touches them.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import errors  # noqa: E402
import hlib  # noqa: E402
import static_checks  # noqa: E402

PYLINT_TEMPLATE = "{path}:{line}: [{msg_id}({symbol})] {msg}"
# OCA-only rules, not relevant for client projects (cannot be disabled in .pylintrc), and
# the warnings about messages a project's older rcfile enables but this pylint-odoo removed.
PYLINT_DISABLE = ("--disable=manifest-required-author,missing-readme,unknown-option-value,"
                  "useless-option-value,bad-option-value")
# The project's mandatory lint config first (OCA template), then the optional one.
PYLINT_RCFILES = (".pylintrc-mandatory", ".pylintrc")
PYLINT_RE = re.compile(r"^(?P<path>[^\s:]+):(?P<line>\d+): \[(?P<id>\w+)\((?P<symbol>[\w-]+)\)\] "
                       r"(?P<msg>.*)$")
ODOO_LOG_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \d+ (?P<level>[A-Z]+) ")
ODOO_RESULT_RE = re.compile(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests")
ODOO_RAN_RE = re.compile(r"Ran (\d+) tests?")
# Test summary records (16.0-20.0) that Odoo logs at ERROR level after real failures.
ODOO_SUMMARY_RE = re.compile(r"odoo\.tests\.result: |Module \w+: \d+ failures?, \d+ errors? of "
                             r"\d+ tests|At least one test failed when loading the modules")
PYTEST_COUNT_RE = re.compile(r"(\d+) (passed|failed|errors?)\b")
PYTEST_FAILED_RE = re.compile(r"^(FAILED|ERROR) (\S+)(?: - (.*))?$", re.M)
DOC_SUFFIXES = {".md", ".rst", ".txt"}
TAG_MODULE_RE = re.compile(r"(?:^|[,\s])[-+]?/(\w+)")
EXCERPT_LINES = 15
# The engine is mounted read-only in the lint and e2e containers (repository in /work).
ENGINE_MOUNT = "/opt/odoo-harness"
# pytest plugins of the harness, as seen from the e2e container.
E2E_PLUGINS = f"{ENGINE_MOUNT}/e2e_plugins"
E2E_WARMUP = f"{ENGINE_MOUNT}/e2e_warmup"


LAYER_LABELS = {"static": "L1 static", "runtime": "L2 runtime", "system": "L3 system"}


class LayerFailed(Exception):
    pass


# Duration of each compose step of this run, in order: [{"step": log name, "seconds": s}]. The
# report keeps them, and the end of the run names the slowest ones.
TIMINGS = []


# --- process helpers ----------------------------------------------------------

def run_logged(args, log_path, extra_env=None):
    """Run a compose sub-command, save its combined output, return (rc, output)."""
    started = time.monotonic()
    proc = subprocess.run(hlib.compose_cmd() + args, cwd=hlib.REPO_ROOT,
                          env={**hlib.compose_env(), **(extra_env or {})},
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(proc.stdout)
    TIMINGS.append({"step": Path(log_path).stem, "seconds": round(time.monotonic() - started, 1)})
    return proc.returncode, proc.stdout


def restart_odoo(run_dir):
    """Restart the harness Odoo with the current code; True once /web/health answers."""
    log = run_dir / "restart.log"
    rc, _out = run_logged(["restart", "odoo"], log)
    if rc == 0:
        rc, _out = run_logged(["up", "-d", "odoo"], log)
    if rc != 0:
        return False
    started = time.monotonic()
    healthy = hlib.wait_odoo_healthy()
    TIMINGS.append({"step": "wait-healthy", "seconds": round(time.monotonic() - started, 1)})
    return healthy


def timing_summary(total):
    """'43.4 s (slowest: fresh-install 19.0 s, e2e 5.6 s, odoo-tests 5.0 s)'"""
    merged = {}
    for t in TIMINGS:
        merged[t["step"]] = merged.get(t["step"], 0) + t["seconds"]
    slowest = sorted(merged.items(), key=lambda kv: -kv[1])[:3]
    detail = ", ".join(f"{step} {seconds:.1f} s" for step, seconds in slowest if seconds >= 1)
    return f"{total:.1f} s" + (f" (slowest: {detail})" if detail else "")


def rel(path):
    try:
        return str(Path(path).resolve().relative_to(hlib.REPO_ROOT))
    except ValueError:
        return str(path)


def step(msg):
    print(f"→ {msg}", flush=True)


def ok(msg):
    print(f"✓ {msg}", flush=True)


def excerpt(text, lines=25):
    return "\n".join(text.strip().splitlines()[-lines:])


def redpen_from_text(layer, what, text, log_path):
    """Print the catalog explanation of text, or the unknown-error fallback."""
    print(excerpt(text, EXCERPT_LINES), file=sys.stderr)
    matches = errors.explain(text)
    if matches:
        _id, why, fix = matches[0]
        hlib.print_redpen(layer, what, why, f"{fix} (log: {rel(log_path)})")
    else:
        hlib.print_redpen(layer, what, f"See the excerpt above (full log: {rel(log_path)}).",
                          errors.UNKNOWN_FIX)


# --- L1 static --------------------------------------------------------------

def lint_rcfile():
    return next((f for f in PYLINT_RCFILES if (hlib.REPO_ROOT / f).is_file()), None)


def layer_static(env, names, since, run_dir):
    """Breaking findings always block; quality findings (project checks, pylint) block only
    on the lines changed since `since`, older ones are counted as debt."""
    modules = static_checks.module_dirs(env, names)
    if not modules:
        ok("L1 static: no custom module changed on this branch, nothing to check")
        return {"status": "pass", "modules": [], "static_findings": 0, "lint_messages": 0}
    lines = hlib.changed_lines(since)
    findings, debt = [], 0
    for finding in static_checks.run(env, modules=names):
        if finding.breaking or hlib.is_changed(lines, finding.path, finding.line):
            findings.append(finding)
        else:
            debt += 1
    for finding in findings:
        print(finding.redpen(), file=sys.stderr)
    lint_messages = []
    rcfile = lint_rcfile()
    if modules:
        log = run_dir / "pylint.log"
        rc, out = run_logged(["run", "--rm", "-T", "lint", "pylint",
                              *([f"--rcfile={rcfile}"] if rcfile else []), PYLINT_DISABLE,
                              f"--valid-odoo-versions={env.get('ODOO_VERSION', '')}",
                              f"--msg-template={PYLINT_TEMPLATE}",
                              *[rel(m) for m in modules]], log)
        all_messages = [m.groupdict() for m in map(PYLINT_RE.match, out.splitlines()) if m]
        lint_messages = [m for m in all_messages
                         if hlib.is_changed(lines, m["path"], int(m["line"]))]
        debt += len(all_messages) - len(lint_messages)
        for msg in lint_messages:
            hlib.print_redpen("L1 lint", f"{msg['path']}:{msg['line']}: {msg['symbol']} "
                              f"({msg['id']})", msg["msg"], errors.pylint_fix(msg["symbol"]))
        if not lint_messages and rc & (1 | 32):
            print(excerpt(out), file=sys.stderr)
            hlib.print_redpen("L1 lint", "pylint-odoo could not run",
                              f"The lint container failed (exit {rc}); see the excerpt above.",
                              "Build the lint image: odoo-harness compose --profile tools build lint. "
                              "If the error is in .pylintrc, fix the config.")
            lint_messages.append({"symbol": "lint-tool-error"})
    result = {"status": "pass" if not findings and not lint_messages else "fail",
              "modules": [m.name for m in modules], "rcfile": rcfile,
              "static_findings": len(findings), "lint_messages": len(lint_messages),
              "preexisting": debt}
    if debt:
        print(f"  {debt} older finding(s) on lines this branch did not change: debt, not "
              "blocking (odoo-harness static --all)", flush=True)
    if result["status"] == "fail":
        raise LayerFailed(result)
    ok(f"L1 static: {len(modules)} module(s), no finding on the changed lines")
    return result


# --- L2 runtime -------------------------------------------------------------

def odoo_error_blocks(log_text):
    """Each ERROR/CRITICAL log record with its continuation lines (tracebacks)."""
    blocks, current = [], None
    for line in log_text.splitlines():
        record = ODOO_LOG_RE.match(line)
        if record:
            if current:
                blocks.append("\n".join(current))
            current = [line] if record.group("level") in ("ERROR", "CRITICAL") else None
        elif current is not None:
            current.append(line)
    if current:
        blocks.append("\n".join(current))
    return blocks


def parse_odoo_tests(log_text):
    """(tests, failed, errors) from the Odoo test summary, or None if no summary."""
    totals = [0, 0, 0]
    found = False
    for failed, errs, tests in ODOO_RESULT_RE.findall(log_text):
        found = True
        totals[0] += int(tests)
        totals[1] += int(failed)
        totals[2] += int(errs)
    if not found:
        ran = ODOO_RAN_RE.findall(log_text)
        if not ran:
            return None
        totals[0] = sum(int(n) for n in ran)
    return tuple(totals)


def layer_runtime(env, tags, modules, run_dir):
    """Update `modules` and run the feature's tags plus every test of those modules."""
    modules = sorted(set(modules) | {m for tag in tags for m in TAG_MODULE_RE.findall(tag)})
    if not modules:
        ok("L2 runtime: no custom module yet, skipped")
        return {"status": "skipped"}
    spec = ",".join(dict.fromkeys([*tags, *(f"/{m}" for m in modules)]))
    log = run_dir / "odoo-tests.log"
    step(f"L2 runtime: odoo -u {','.join(modules)} --test-tags {spec}")
    rc, out = run_logged(["run", "--rm", "-T", "odoo", "odoo", "-d", env["TEST_DB"],
                          "-u", ",".join(modules), "--test-tags", spec, "--stop-after-init"], log)
    counts = parse_odoo_tests(out)
    tests, failed, errs = counts or (0, 0, 0)
    blocks = odoo_error_blocks(out)
    result = {"status": "pass", "test_tags": spec, "tests": tests, "failed": failed,
              "errors": errs, "log_errors": len(blocks), "log": rel(log)}
    if rc != 0 or failed or errs or blocks:
        result["status"] = "fail"
        # Summary records logged at ERROR level repeat the failures above them.
        blocks = [b for b in blocks if not ODOO_SUMMARY_RE.search(b.splitlines()[0])] or blocks
        for block in blocks[:5] or [out]:
            redpen_from_text("L2 runtime", f"Odoo tests failed ({failed} failed, {errs} errors "
                             f"of {tests})", block, log)
        raise LayerFailed(result)
    if tests == 0 and not tags:
        ok(f"L2 runtime: {len(modules)} module(s) updated, no Odoo test exists yet in them")
        return result
    if tests == 0:
        result["status"] = "fail"
        hlib.print_redpen("L2 runtime", f"no Odoo test ran for --test-tags {spec}",
                          "A verification with zero tests proves nothing.",
                          "Write the tests in <module>/tests/ (imported in tests/__init__.py), "
                          "or fix the unit/integration entries of the feature to match "
                          "real test classes, e.g. 'unit: /my_module:TestMyFeature'.")
        raise LayerFailed(result)
    ok(f"L2 runtime: {tests} test(s) passed")
    return result


# --- L3 system --------------------------------------------------------------

def parse_pytest(out):
    counts = {"passed": 0, "failed": 0, "errors": 0}
    summary = [ln for ln in out.splitlines() if re.search(r"\b(passed|failed|error|no tests ran)\b",
                                                         ln)]
    if summary:
        for n, kind in PYTEST_COUNT_RE.findall(summary[-1]):
            counts["errors" if kind.startswith("error") else kind] += int(n)
    return counts


def cross_component(env, files):
    """(is_cross_component, touched_modules, shared_files) for a set of changed paths."""
    modules, shared = set(), []
    for name in files:
        parts = Path(name).parts
        module = hlib.module_of(env, name)
        if module:
            modules.add(module)
        elif Path(name).suffix in DOC_SUFFIXES or parts[0] == "tasks":
            continue
        elif parts[0] in (".harness",) or name.startswith("harness/evidence/"):
            continue
        elif parts[0] == "e2e" and Path(name).name.startswith("test_"):
            continue
        else:
            shared.append(name)
    return (len(modules) > 1 or bool(shared)), sorted(modules), sorted(shared)


def scratch_files(env, files, untracked):
    """The untracked files among files that are not in an addon folder or in e2e/: notes, logs
    and other scratch output next to the code. Nothing ships them until they are committed,
    so they do not make a change cross-component."""
    roots = [r.resolve() for r in hlib.custom_roots(env) + hlib.third_party_roots(env)]

    def in_code(name):
        path = (hlib.REPO_ROOT / name).resolve()
        return Path(name).parts[0] == "e2e" or any(r == path or r in path.parents
                                                   for r in roots)
    return sorted(n for n in files if n in untracked and not in_code(n))


SERIALIZATION_RE = re.compile(r"could not serialize access due to concurrent update")
DOCKER_PREFIX_RE = re.compile(r"^\S+\s+\| ?")


def server_log_errors(since, run_dir, parallel=False):
    """ERROR/CRITICAL lines and tracebacks the server logged since `since`. In a parallel run,
    the records about serialization failures of concurrent requests are left out (with their
    tracebacks): the same user's browsers write the same rows (res_users, bus and mail
    presence) at once, PostgreSQL refuses one of them and Odoo retries or drops it."""
    log = run_dir / "odoo-server.log"
    _rc, out = run_logged(["logs", "--no-color", "--since", since, "odoo"], log)
    raw = out.splitlines()
    skip = set()
    if parallel:
        # a record is a timestamped line and the lines after it, up to the next record
        records, current = [], []
        for n, line in enumerate(raw):
            if ODOO_LOG_RE.match(DOCKER_PREFIX_RE.sub("", line)) and current:
                records.append(current)
                current = []
            current.append(n)
        records.append(current)
        for record in records:
            if any(SERIALIZATION_RE.search(raw[n]) for n in record):
                skip.update(record)
    lines = [ln for n, ln in enumerate(raw) if n not in skip
             and re.search(r" (ERROR|CRITICAL) |Traceback \(most recent call last\)", ln)]
    return lines, log


# --- fresh-DB install, from a template database ---------------------------------
#
# Installing the tested modules on an empty database installs their whole dependency tree
# (sale, stock, account... with demo data) every time: minutes on a client project. The
# harness keeps a template database with those dependencies installed, copies it (CREATE
# DATABASE ... TEMPLATE, under a second) and installs only the tested modules on the copy.
# The template's name holds a hash of what it was built from (TEMPLATE_KEY_PARTS), so a new
# image, a changed dependency or another set of dependencies builds a new one.

TEMPLATE_INFIX = "_tpl_"


def fresh_db(env):
    return env["TEST_DB"] + "_fresh"


def addon_dirs(env):
    """{module: dir} of every module the host can read: custom, third-party, Enterprise."""
    roots = hlib.custom_roots(env) + hlib.third_party_roots(env)
    enterprise = env.get("ENTERPRISE_DIR", "").strip()
    if enterprise:
        roots.append((hlib.REPO_ROOT / enterprise).resolve())
    found = {}
    for root in roots:
        if root.is_dir():
            for manifest in sorted(root.glob("*/__manifest__.py")):
                found.setdefault(manifest.parent.name, manifest.parent)
    return found


def template_modules(env, names):
    """The modules the tested ones depend on, directly or not, without the tested ones. Odoo
    core modules are not on the host: they are kept as they are, Odoo installs their own
    dependencies."""
    dirs = addon_dirs(env)
    found, frontier = set(), set(names)
    while frontier:
        deps = set()
        for name in frontier:
            if name in dirs:
                deps |= set(hlib.read_manifest(dirs[name]).get("depends") or [])
        frontier = deps - found - set(names)
        found |= frontier
    return sorted(found) or ["base"]


def tree_digest(folder):
    """sha256 of the files of a folder (paths and contents), caches left out."""
    digest = hashlib.sha256()
    for path in sorted(Path(folder).rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            digest.update(str(path.relative_to(folder)).encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def image_id(image):
    try:
        out = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                             capture_output=True, text=True)
    except OSError:
        return image
    return out.stdout.strip() or image


def template_name(env, modules):
    """<TEST_DB>_tpl_<hash of what the template is built from>."""
    dirs = addon_dirs(env)
    source = env.get("ODOO_SOURCE_DIR", "").strip()
    parts = {"image": image_id(env.get("ODOO_IMAGE", "")),
             "odoo_source": hlib.git("rev-parse", "HEAD", cwd=hlib.REPO_ROOT / source)
             if source else "",
             "odoo_conf": hlib.render_odoo_conf(env),
             "modules": {m: tree_digest(dirs[m]) if m in dirs else "" for m in modules}}
    key = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return env["TEST_DB"] + TEMPLATE_INFIX + key[:12]


def psql_ok(env, sql, run_dir, name):
    rc, out = run_logged(hlib.psql_args(env, sql), run_dir / f"{name}.log")
    return rc == 0, out.strip()


FILESTORE_SCRIPTS = {
    # a database without attachments has no filestore folder
    "cp": '[ ! -d "$1" ] || cp -a "$1" "$2"',
    "mv": '[ ! -d "$1" ] || mv "$1" "$2"',
    "rm": 'rm -rf "$1"',
}


def filestore(action, *dbs, run_dir):
    """cp/mv the filestore of dbs[0] to dbs[1], or rm the one of dbs[0], in the Odoo data
    directory (the dev stack's in dev DB mode)."""
    paths = [f"/var/lib/odoo/filestore/{db}" for db in dbs]
    rc, _out = run_logged(["run", "--rm", "-T", "--entrypoint=sh", "odoo", "-c",
                           FILESTORE_SCRIPTS[action], "filestore", *paths],
                          run_dir / f"filestore-{action}.log")
    return rc == 0


def drop_db(env, db, run_dir):
    psql_ok(env, f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)', run_dir, "fresh-drop")
    filestore("rm", db, run_dir=run_dir)


def psql_alone(env, sql, db, run_dir, name):
    """Run sql, which needs db to have no session: PostgreSQL refuses to copy or rename a
    database while a session is open on it, and the running Odoo opens one on every database
    it sees. Its sessions are closed first; retried, since it may open another."""
    for _attempt in range(3):
        psql_ok(env, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = "
                f"{hlib.sql_literal(db)}", run_dir, "template-sessions")
        done, _out = psql_ok(env, sql, run_dir, name)
        if done:
            return True
        time.sleep(1)
    return False


def copy_db(env, template, db, run_dir):
    """CREATE DATABASE db TEMPLATE template, with its filestore."""
    return (psql_alone(env, f'CREATE DATABASE "{db}" TEMPLATE "{template}"', template, run_dir,
                       "template-copy")
            and filestore("cp", template, db, run_dir=run_dir))


def ensure_template(env, modules, run_dir):
    """The name of a template database with modules installed, built when missing, or None
    when it cannot be built (the full install then reports why)."""
    name = template_name(env, modules)
    _ok, out = psql_ok(env, f"SELECT 1 FROM pg_database WHERE datname = "
                       f"{hlib.sql_literal(name)}", run_dir, "template-check")
    if out == "1":
        return name
    building = name + "_build"
    drop_db(env, building, run_dir)
    step(f"L3 system: building the template DB of the fresh install ({','.join(modules)}); "
         "the next runs reuse it")
    rc, out = run_logged(["run", "--rm", "-T", "odoo", "odoo", "-d", building, "-i",
                          ",".join(modules), "--stop-after-init"], run_dir / "template-build.log")
    if rc != 0 or odoo_error_blocks(out):
        drop_db(env, building, run_dir)
        return None
    # renamed only once complete, so a build that was cut short is never used
    renamed = psql_alone(env, f'ALTER DATABASE "{building}" RENAME TO "{name}"', building,
                         run_dir, "template-rename")
    if not renamed or not filestore("mv", building, name, run_dir=run_dir):
        drop_db(env, building if not renamed else name, run_dir)
        return None
    # the templates of older images or dependencies are not used any more
    prefix = env["TEST_DB"] + TEMPLATE_INFIX
    _ok, out = psql_ok(env, "SELECT string_agg(datname, ',') FROM pg_database WHERE "
                       f"left(datname, {len(prefix)}) = {hlib.sql_literal(prefix)}",
                       run_dir, "template-list")
    for old in out.split(","):
        if old.strip() and old.strip() != name:
            drop_db(env, old.strip(), run_dir)
    return name


def fresh_install(env, names, run_dir):
    db = fresh_db(env)
    modules = ",".join(names) or "base"
    drop_db(env, db, run_dir)
    template = ensure_template(env, template_modules(env, names), run_dir) if names else None
    if template and not copy_db(env, template, db, run_dir):
        drop_db(env, db, run_dir)
        template = None
    log = run_dir / "fresh-install.log"
    step(f"L3 system: install {modules} on a fresh DB '{db}'"
         + (" (copied from the template DB)" if template else ""))
    rc, out = run_logged(["run", "--rm", "-T", "odoo", "odoo", "-d", db, "-i", modules,
                          "--stop-after-init"], log)
    drop_db(env, db, run_dir)
    blocks = odoo_error_blocks(out)
    if rc != 0 or blocks:
        for block in blocks[:5] or [out]:
            redpen_from_text("L3 system", "module install on a fresh DB failed", block, log)
        return False
    return True


def update_dev_db(env, modules, run_dir, result):
    """Dev DB mode: check DEV_DB, then update the modules on it (never install, never drop)."""
    dev_db = env["DEV_DB"].strip()
    pen = hlib.dev_db_check(env)
    if pen:
        print(pen, file=sys.stderr)
        raise LayerFailed(result)
    state = hlib.load_state()
    branch, last = hlib.current_branch(), state.get("dev_db_branch")
    if last and branch and last != branch:
        print(f"⚠ the dev DB '{dev_db}' was last updated from branch {last}, this is {branch}: "
              "its schema and data may hold that branch's changes. If a test fails on data it "
              "did not create, restore the dev DB.", flush=True)
    if not modules:
        return
    log = run_dir / "dev-db-update.log"
    step(f"L3 system: odoo -u {','.join(modules)} on the dev DB '{dev_db}'")
    rc, out = run_logged(["run", "--rm", "-T", "odoo", "odoo",
                          f"--config={hlib.NODEMO_CONF_MOUNT}", "-d", dev_db,
                          "-u", ",".join(modules), "--stop-after-init"], log)
    blocks = odoo_error_blocks(out)
    if rc != 0 or blocks:
        for block in blocks[:5] or [out]:
            redpen_from_text("L3 system", f"module update on the dev DB '{dev_db}' failed",
                             block, log)
        raise LayerFailed(result)
    state["dev_db_branch"] = branch
    hlib.save_state(state)


DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)s (?:setup|call|teardown)\s+(\S+)$", re.M)


def e2e_workers(env, targets):
    """How many browsers run the e2e tests at once: E2E_WORKERS (a number, or auto: half the
    CPUs, at most 4), never more than the test files (a file runs in one browser)."""
    if targets == ["e2e"]:
        files = len(list((hlib.REPO_ROOT / "e2e").rglob("test_*.py")))
    else:
        files = len({t.split("::")[0] for t in targets})
    setting = str(env.get("E2E_WORKERS", "auto")).strip().lower() or "auto"
    if setting == "auto":
        wanted = min(4, max(1, (os.cpu_count() or 2) // 2))
    else:
        try:
            wanted = max(1, int(setting))
        except ValueError:
            wanted = 1
    return max(1, min(wanted, files))


def run_e2e(env, dev, targets, artifacts, log, workers):
    # harness_guide (engine/e2e_plugins/) gives the tests their `guide` fixture.
    parallel = ["-n", str(workers), "--dist", "loadfile"] if workers > 1 else []
    return run_logged(["run", "--rm", "-T", f"--env=PYTHONPATH={E2E_PLUGINS}", "e2e",
                       "pytest", *targets, *parallel,
                       "--base-url", "http://odoo:8069", "--output", rel(artifacts),
                       "--tracing", "retain-on-failure", "--screenshot", "only-on-failure",
                       "--durations=10", "--durations-min=1",
                       "-p", "harness_guide", "-p", "no:cacheprovider", "-q"], log,
                      hlib.dev_e2e_env(env) if dev else None)


def warm_up(env, dev, run_dir):
    """One browser logs in and loads the web client before the parallel run (see
    e2e_warmup/test_harness_warmup.py). Its result does not count."""
    run_logged(["run", "--rm", "-T", "e2e", "pytest", f"{E2E_WARMUP}/test_harness_warmup.py",
                "--base-url", "http://odoo:8069", "-p", "no:cacheprovider", "-q",
                f"--rootdir={E2E_WARMUP}"], run_dir / "e2e-warmup.log",
               hlib.dev_e2e_env(env) if dev else None)


def slowest_tests(out):
    """{test: seconds (setup + call + teardown)} of the slowest e2e tests, slowest first."""
    totals = {}
    for seconds, test in DURATION_RE.findall(out):
        totals[test] = round(totals.get(test, 0) + float(seconds), 1)
    return dict(sorted(totals.items(), key=lambda kv: -kv[1])[:10])


def layer_system(env, e2e_files, full, fresh, modules, run_dir):
    targets = ["e2e"] if full else e2e_files
    missing = [f for f in targets if not (hlib.REPO_ROOT / f).exists()]
    dev = hlib.dev_mode(env)
    e2e_db = env["DEV_DB"].strip() if dev else env.get("TEST_DB", "harness_test")
    # the report becomes committed evidence: the setting's name, not this developer's database
    result = {"status": "fail", "e2e_targets": targets, "full_suite": full,
              "e2e_db": "DEV_DB" if dev else e2e_db}
    if missing:
        hlib.print_redpen("L3 system", f"e2e test file missing: {', '.join(missing)}",
                          "Every feature needs its own Playwright test; only e2e is real "
                          "verification.",
                          "Write the test in e2e/ (see e2e/test_smoke.py and the odoo_page fixture "
                          "in e2e/conftest.py), then verify again.")
        raise LayerFailed(result)
    if dev:
        update_dev_db(env, modules, run_dir, result)
    step("L3 system: restarting Odoo with the new code")
    if not restart_odoo(run_dir):
        hlib.print_redpen("L3 system", "Odoo did not come back healthy after restart",
                          "The server crashes at startup with the current code.",
                          "Read `odoo-harness compose logs odoo`, fix the first error, verify again.")
        raise LayerFailed(result)
    since = hlib.now_iso()
    artifacts = run_dir / "e2e"
    log = run_dir / "e2e.log"
    workers = e2e_workers(env, targets)
    step(f"L3 system: playwright {' '.join(targets)} on '{e2e_db}'"
         + (f" ({workers} browsers in parallel)" if workers > 1 else ""))
    if workers > 1:
        warm_up(env, dev, run_dir)
    rc, out = run_e2e(env, dev, targets, artifacts, log, workers)
    counts = parse_pytest(out)
    result.update(counts, artifacts=rel(artifacts), log=rel(log), workers=workers,
                  slowest_tests=slowest_tests(out))
    failures = PYTEST_FAILED_RE.findall(out)
    if workers > 1 and failures and counts["passed"]:
        # Tests that share records can fail only when they run at the same time: the failed
        # ones run again one at a time, as they did before the parallel run.
        again = sorted({test for _kind, test, _msg in failures})
        step(f"L3 system: {len(again)} e2e test(s) failed in parallel, run again one at a time")
        since = hlib.now_iso()
        log = run_dir / "e2e-alone.log"
        rc, out = run_e2e(env, dev, again, run_dir / "e2e-alone", log, 1)
        alone = parse_pytest(out)
        if rc == 0 and not alone["failed"] and not alone["errors"] and alone["passed"]:
            print(f"⚠ {', '.join(again)} passed only when run alone: they share records with "
                  "other e2e tests (give each test its own records, or put the tests that "
                  "share records in one file: a file runs in one browser).", flush=True)
            result["passed_alone"] = again
            counts = {"passed": counts["passed"] + alone["passed"], "failed": 0, "errors": 0}
            result.update(counts, log=rel(log))
            rc = 0
        else:
            result.update(alone, log=rel(log))
            counts = alone
    if rc != 0 or counts["failed"] or counts["errors"] or not counts["passed"]:
        failures = PYTEST_FAILED_RE.findall(out)
        for _kind, test, msg in failures[:5]:
            redpen_from_text("L3 e2e", f"{test} failed", f"{msg}\n{out}", log)
        if not failures:
            redpen_from_text("L3 e2e", "the e2e run failed or ran no test", out, log)
        raise LayerFailed(result)
    log_errors, server_log = server_log_errors(since, run_dir, parallel=workers > 1)
    result["server_log_errors"] = len(log_errors)
    if log_errors:
        print("\n".join(log_errors[:20]), file=sys.stderr)
        redpen_from_text("L3 system", "the server logged errors during the e2e run",
                         "\n".join(log_errors), server_log)
        raise LayerFailed(result)
    if fresh:
        result["fresh_install"] = fresh_install(env, modules, run_dir)
        if not result["fresh_install"]:
            raise LayerFailed(result)
    result["status"] = "pass"
    ok(f"L3 system: {counts['passed']} e2e test(s) passed on '{e2e_db}'"
       f"{' (full suite)' if full else ''}, clean server log")
    return result


# --- layers whose inputs did not change -------------------------------------------
#
# A layer that passed is not run again while nothing it reads has changed: re-verifying after
# an edit of the e2e test alone runs only the e2e layer, and a verify with no change at all
# (the Stop gate) is instant. Each layer's key hashes what it reads (LAYER_INPUTS); --no-cache
# or HARNESS_NO_CACHE=1 runs every layer.

CACHE_FILE = "verify-cache.json"
CACHE_SIZE = 50


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def modules_digest(env, names):
    """The code of the modules and of every dependency the host can read."""
    dirs = addon_dirs(env)
    names = sorted(set(names) | set(template_modules(env, names)))
    return {n: tree_digest(dirs[n]) for n in names if n in dirs}


def common_inputs(env):
    """What every layer depends on: the engine, the settings, the Odoo image."""
    return [tree_digest(hlib.ENGINE_DIR), hlib.render_odoo_conf(env),
            image_id(env.get("ODOO_IMAGE", "")), env.get("ODOO_VERSION", "")]


def layer_keys(env, args, changed, scope, since, full):
    common = common_inputs(env)
    rcfiles = {f: (hlib.REPO_ROOT / f).read_text() for f in PYLINT_RCFILES
               if (hlib.REPO_ROOT / f).is_file()}
    static = digest("static", common, modules_digest(env, changed) if changed else {},
                    rcfiles, hlib.git("rev-parse", since) if since else "")
    runtime = digest("runtime", common, sorted(args.tags), modules_digest(env, scope))
    e2e = hlib.REPO_ROOT / "e2e"
    system = digest("system", runtime, sorted(args.e2e), full, args.fresh_install,
                    tree_digest(e2e) if e2e.is_dir() else "", hlib.dev_mode(env))
    return {"static": static, "runtime": runtime, "system": system}


def load_cache():
    try:
        return json.loads((hlib.STATE_DIR / CACHE_FILE).read_text())
    except (OSError, ValueError):
        return {}


def save_cache(cache):
    keep = dict(list(cache.items())[-CACHE_SIZE:])
    hlib.write_atomic(hlib.STATE_DIR / CACHE_FILE, json.dumps(keep, indent=2) + "\n")


# --- main -------------------------------------------------------------------

def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", type=int, choices=(1, 2, 3), help="run only this layer")
    p.add_argument("--feature", help="feature id, recorded in the report")
    p.add_argument("--tags", action="append", default=[], help="Odoo --test-tags spec")
    p.add_argument("--e2e", action="append", default=[], help="e2e test file")
    p.add_argument("--full-e2e", action="store_true", help="run the whole e2e suite")
    p.add_argument("--fresh-install", action="store_true",
                   help="also install the modules on a fresh DB (L3)")
    p.add_argument("--report", type=Path, help="where to write the JSON report")
    p.add_argument("--no-cache", action="store_true",
                   help="run every layer, even one that passed with the same inputs")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    env = hlib.load_env()
    stamp = hlib.now_iso().replace(":", "").replace("+0000", "Z")
    run_dir = hlib.STATE_DIR / "runs" / f"{stamp}-{args.feature or 'baseline'}"
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {"feature": args.feature, "started_at": hlib.now_iso(),
              "commit": hlib.head_commit(), "dirty": hlib.working_tree_dirty(),
              "run_dir": rel(run_dir), "layers": {}, "result": "fail"}

    full = args.full_e2e or not args.e2e
    start = hlib.load_state().get(args.feature, {}).get("start_commit") if args.feature else None
    changed = hlib.changed_modules(env)
    # Patched third-party addons are updated and tested like the custom modules, but not
    # linted: L1 holds the project's own code to the house rules.
    third_party = hlib.changed_modules(env, roots=hlib.third_party_roots(env))
    if start:
        changed = sorted(set(changed) | set(hlib.changed_modules(env, start)))
        third_party = sorted(set(third_party) | set(
            hlib.changed_modules(env, start, hlib.third_party_roots(env))))
    if args.feature:
        modified = set(changed) | set(third_party)
        scope = sorted(modified | set(hlib.dependents(env, modified)))
    else:
        scope = sorted(set(hlib.custom_modules(env)) | set(third_party))
    report["changed_modules"] = changed
    report["changed_third_party_modules"] = third_party
    report["tested_modules"] = scope
    # The tree of each submodule as the run tested it (committed or not): gitlab mr marks a
    # merge request ready only when the pointers it ships hold that code.
    subs = {s["path"]: hlib.working_tree(hlib.REPO_ROOT / s["path"])
            for s in hlib.submodules() if s["initialized"]}
    if subs:
        report["submodules"] = subs
    if args.feature and not full:
        files = hlib.changed_files(start or hlib.base_ref(env))
        scratch = scratch_files(env, files, hlib.untracked_files())
        if scratch:
            step(f"untracked files outside the modules and e2e/ are not part of the change: "
                 f"{', '.join(scratch[:5])}{' ...' if len(scratch) > 5 else ''}")
        is_cross, touched, shared = cross_component(env, set(files) - set(scratch))
        report["touched_modules"] = touched
        report["shared_files"] = shared
        if is_cross:
            full = True
            reason = (f"modules {', '.join(touched)}" if len(touched) > 1
                      else f"shared files {', '.join(shared[:5])}")
            step(f"cross-component change ({reason}): full e2e suite required")
    if third_party:
        step(f"third-party modules changed on this branch are updated and tested: "
             f"{', '.join(third_party)}")
    if args.feature and set(scope) != set(changed) | set(third_party):
        step(f"modules depending on the change are tested too: "
             f"{', '.join(sorted(set(scope) - set(changed) - set(third_party)))}")

    since = hlib.base_ref(env) or start
    layers = [(1, "static", lambda: layer_static(env, changed, since, run_dir)),
              (2, "runtime", lambda: layer_runtime(env, args.tags, scope, run_dir)),
              (3, "system", lambda: layer_system(env, args.e2e, full, args.fresh_install,
                                                 scope, run_dir))]
    run_started = time.monotonic()
    use_cache = not (args.no_cache or os.environ.get("HARNESS_NO_CACHE"))
    keys = layer_keys(env, args, changed, scope, since, full)
    try:
        for number, name, fn in layers:
            if args.only and args.only != number:
                continue
            layer_started = time.monotonic()
            cached = load_cache().get(keys[name]) if use_cache else None
            if cached:
                ok(f"{LAYER_LABELS[name]}: unchanged since the run that passed at "
                   f"{cached['passed_at']}, not run again (--no-cache to run it)")
                report["layers"][name] = {**cached["result"], "cached_from": cached["run_dir"],
                                          "duration_s": 0.0}
                continue
            report["layers"][name] = {**fn(),
                                      "duration_s": round(time.monotonic() - layer_started, 1)}
            if report["layers"][name].get("status") == "pass":
                cache = load_cache()
                cache[keys[name]] = {"result": report["layers"][name], "run_dir": rel(run_dir),
                                     "passed_at": hlib.now_iso()}
                save_cache(cache)
        report["result"] = "pass"
    except LayerFailed as exc:
        report["layers"][name] = {**exc.args[0],
                                  "duration_s": round(time.monotonic() - layer_started, 1)}
    finally:
        duration = time.monotonic() - run_started
        report["duration_s"] = round(duration, 1)
        report["steps"] = TIMINGS
        report["finished_at"] = hlib.now_iso()
        report_path = args.report.resolve() if args.report else run_dir / "report.json"
        hlib.write_atomic(report_path, json.dumps(report, indent=2) + "\n")
        hlib.write_atomic(hlib.STATE_DIR / "last-verify.json", json.dumps(report, indent=2) + "\n")
    if report["result"] == "pass":
        ok(f"verification passed in {timing_summary(duration)} (report: {rel(report_path)})")
        return 0
    print(f"✗ verification failed at layer '{name}' after {timing_summary(duration)} "
          f"(report: {rel(report_path)})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except hlib.RedPen as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
