import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys

import pytest

from conftest import CLI, ENGINE, ODOO_VERSION, ROOT, add_feature

HARNESS = ROOT / "engine"


def load(name):
    sys.path.insert(0, str(HARNESS))
    spec = importlib.util.spec_from_file_location(name, HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify = load("verify")


# --- parsers ------------------------------------------------------------------

def test_parse_odoo_test_summary():
    log = ("x odoo.tests.result: 1 failed, 2 error(s) of 10 tests when loading database 'd'\n"
           "x odoo.tests.result: 0 failed, 0 error(s) of 5 tests when loading database 'd'\n")
    assert verify.parse_odoo_tests(log) == (15, 1, 2)
    assert verify.parse_odoo_tests("Ran 4 tests in 0.1s") == (4, 0, 0)
    assert verify.parse_odoo_tests("no summary") is None


def test_odoo_error_blocks_keep_tracebacks():
    log = ("2026-10-27 10:00:00,100 1 INFO db a: fine\n"
           "2026-10-27 10:00:00,200 1 ERROR db b: boom\n"
           "Traceback (most recent call last):\n"
           "  File x\n"
           "2026-10-27 10:00:00,300 1 INFO db c: fine\n")
    blocks = verify.odoo_error_blocks(log)
    assert len(blocks) == 1 and "Traceback" in blocks[0] and "fine" not in blocks[0]


def test_parse_pytest_summary():
    assert verify.parse_pytest("..F\n1 failed, 2 passed in 3.1s") == {
        "passed": 2, "failed": 1, "errors": 0}
    assert verify.parse_pytest("no tests ran in 0.01s")["passed"] == 0


MOD = "extra-addons/client/demo_mod"
OTHER = "extra-addons/client/other_mod"


@pytest.mark.parametrize("files,expected", [
    ({f"{MOD}/models/x.py"}, (False, ["demo_mod"], [])),
    ({f"{MOD}/models/x.py", "e2e/test_T1_1_x.py", "PROGRESS.md"}, (False, ["demo_mod"], [])),
    ({f"{MOD}/x.py", f"{OTHER}/y.py"}, (True, ["demo_mod", "other_mod"], [])),
    ({f"{MOD}/x.py", "e2e/conftest.py"}, (True, ["demo_mod"], ["e2e/conftest.py"])),
    ({f"{MOD}/x.py", "Dockerfile"}, (True, ["demo_mod"], ["Dockerfile"])),
    ({f"{MOD}/x.py", "extra-addons/oca/web_x/models.py"},
     (True, ["demo_mod"], ["extra-addons/oca/web_x/models.py"])),
])
def test_cross_component(hrepo, monkeypatch, files, expected):
    (hrepo.path / OTHER).mkdir()
    (hrepo.path / OTHER / "__manifest__.py").write_text("{'name': 'o', 'depends': ['demo_mod']}")
    monkeypatch.setattr(verify.hlib, "REPO_ROOT", hrepo.path)
    env = {"CUSTOM_ADDONS": "extra-addons/client", "THIRD_PARTY_ADDONS": "extra-addons/oca"}
    assert verify.cross_component(env, files) == expected
    assert verify.hlib.dependents(env, ["demo_mod"]) == ["other_mod"]
    assert verify.hlib.dependents(env, ["other_mod"]) == []


# --- tool images: one per machine --------------------------------------------------

def test_tool_images_are_shared_and_named_by_recipe():
    hlib = verify.hlib
    env = hlib.compose_env({"ODOO_VERSION": ODOO_VERSION})
    compose = (HARNESS / "docker-compose.yml").read_text()
    for name in hlib.TOOL_IMAGES:
        digest = hashlib.sha256((HARNESS / "docker" / f"{name}.Dockerfile").read_bytes())
        assert env[f"HARNESS_{name.upper()}_IMAGE"] == \
            f"odoo-harness-{name}:{digest.hexdigest()[:12]}"
        # without an image name, compose builds a private copy per project
        assert f"image: ${{HARNESS_{name.upper()}_IMAGE:?" in compose


def test_stale_tool_images(monkeypatch):
    hlib = verify.hlib
    lint, e2e = hlib.tool_image("lint"), hlib.tool_image("e2e")
    local = {  # what `docker image ls --filter ...` answers
        ("reference=acme-harness-lint:latest", "label=com.docker.compose.project=acme-harness",
         "label=com.docker.compose.service=lint"): ["acme-harness-lint:latest"],
        ("reference=odoo-harness-lint",): [lint, "odoo-harness-lint:0ld0ld0ld0ld"],
        ("reference=odoo-harness-e2e",): [e2e],
    }
    monkeypatch.setattr(hlib, "docker_refs", lambda *filters: local.get(filters, []))
    assert hlib.stale_tool_images("acme-harness") == ["acme-harness-lint:latest",
                                                      "odoo-harness-lint:0ld0ld0ld0ld"]
    # no project name: only the shared images of an older recipe
    assert hlib.stale_tool_images("") == ["odoo-harness-lint:0ld0ld0ld0ld"]


# --- layers, through the real script with a fake docker compose -------------------

def test_baseline_runs_all_layers_and_full_e2e(hrepo):
    result = hrepo.verify()
    assert result.returncode == 0, result.stderr
    assert "✓ verification passed" in result.stdout
    e2e_call = [c for c in hrepo.calls() if "e2e" in c and "pytest" in c][0]
    assert e2e_call[e2e_call.index("pytest") + 1] == "e2e"


def test_static_failure_stops_before_runtime(hrepo):
    (hrepo.path / "extra-addons/client/demo_mod/models/thing.py").write_text("def broken(:\n")
    result = hrepo.verify()
    assert result.returncode == 1
    assert "✗ [L1 static] extra-addons/client/demo_mod/models/thing.py:1: Python syntax error" in result.stderr
    assert "odoo" not in hrepo.services_run()


def touch(hrepo, rel=f"{MOD}/models/thing.py"):
    path = hrepo.path / rel
    path.write_text(path.read_text() + "\n# changed\n")


def test_pylint_messages_fail_layer_one_with_fix(hrepo):
    touch(hrepo)
    out = "extra-addons/client/demo_mod/models/thing.py:9: [W8116(print-used)] Print used.\n"
    result = hrepo.verify(fake_pylint_out=out)
    assert result.returncode == 1
    assert "✗ [L1 lint] extra-addons/client/demo_mod/models/thing.py:9: print-used" in result.stderr
    assert "_logger" in result.stderr


ZERO_TESTS = "x odoo.tests.result: 0 failed, 0 error(s) of 0 tests when loading database 'd'\n"


def test_zero_tests_is_a_failure_for_a_feature(hrepo):
    result = hrepo.verify("--tags", "/demo_mod:TestThing", fake_odoo_log=ZERO_TESTS)
    assert result.returncode == 1
    assert "no Odoo test ran" in result.stderr


def test_baseline_of_modules_without_tests_passes(hrepo):
    """Legacy projects often have no tests: the baseline installs and updates every module."""
    result = hrepo.verify(fake_odoo_log=ZERO_TESTS)
    assert result.returncode == 0, result.stderr
    assert "no Odoo test exists yet" in result.stdout


def test_static_checks_only_cover_changed_modules(hrepo):
    """Debt in modules this branch does not touch does not block; --all reports it."""
    legacy = hrepo.path / "extra-addons/client/legacy_mod"
    legacy.mkdir()
    (legacy / "__manifest__.py").write_text("{'name': 'legacy', 'version': '1.0', 'depends': []}")
    (legacy / "__init__.py").write_text("import pdb\n")
    hrepo.commit("legacy module")
    result = hrepo.verify("--only", "1")
    assert result.returncode == 0, result.stderr
    assert "no custom module changed" in result.stdout
    debt = hrepo.run(CLI, "static", "--all")
    assert debt.returncode == 1 and "legacy_mod/__init__.py:1" in debt.stderr
    touch(hrepo, "extra-addons/client/legacy_mod/__init__.py")
    result = hrepo.verify("--only", "1")
    assert result.returncode == 1 and "no-debug-leftovers" in result.stderr


def test_feature_runs_only_its_own_tests(hrepo):
    other = hrepo.path / OTHER
    other.mkdir()
    (other / "__manifest__.py").write_text("{'name': 'o', 'depends': ['demo_mod']}")
    hrepo.commit("other module")
    add_feature(hrepo)
    hrepo.feature("start", "F-T1-1")
    touch(hrepo)
    result = hrepo.feature("verify", "F-T1-1")
    assert result.returncode == 0, result.stderr
    odoo = [c for c in hrepo.calls() if "--test-tags" in c][0]
    # only the changed module is loaded (Odoo updates other_mod with it), and only the tests
    # the feature declares run: not every test of demo_mod, nor other_mod's
    assert odoo[odoo.index("-u") + 1] == "demo_mod"
    assert odoo[odoo.index("--test-tags") + 1] == "/demo_mod:TestThing"
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    assert report["tested_modules"] == ["demo_mod"]


def test_feature_without_odoo_tests_is_verified_by_its_e2e_test(hrepo):
    result = hrepo.feature("add", "--task", "T1", "--behavior", "x",
                           "--verify", "e2e: e2e/test_T1_1_thing.py")
    assert result.returncode == 0, result.stderr
    (hrepo.path / "e2e/test_T1_1_thing.py").write_text("def test_thing(odoo_page):\n    pass\n")
    hrepo.feature("start", "F-T1-1")
    touch(hrepo)
    result = hrepo.feature("verify", "F-T1-1")
    assert result.returncode == 0, result.stderr
    odoo = [c for c in hrepo.calls() if "odoo" in c and "-u" in c][0]
    assert "--test-tags" not in odoo and odoo[odoo.index("-u") + 1] == "demo_mod"
    assert "the feature declares no Odoo test, its e2e test verifies it" in result.stdout
    assert "e2e" in hrepo.services_run()


def third_party_module(hrepo):
    """extra-addons/oca/web_x (THIRD_PARTY_ADDONS) and the custom other_mod that uses it."""
    for rel, depends in (("extra-addons/oca/web_x", "base"), (OTHER, "web_x")):
        (hrepo.path / rel).mkdir(parents=True)
        (hrepo.path / rel / "__manifest__.py").write_text(f"{{'name': 'x', 'depends': ['{depends}']}}")
        (hrepo.path / rel / "__init__.py").write_text("")
    hrepo.commit("third-party module")


def test_feature_updates_and_tests_changed_third_party_modules(hrepo):
    third_party_module(hrepo)
    add_feature(hrepo)
    hrepo.feature("start", "F-T1-1")
    touch(hrepo, "extra-addons/oca/web_x/__init__.py")
    result = hrepo.feature("verify", "F-T1-1")
    assert result.returncode == 0, result.stderr
    odoo = [c for c in hrepo.calls() if "--test-tags" in c][0]
    # the changed third-party module, and demo_mod for the feature's declared test
    assert odoo[odoo.index("-u") + 1] == "demo_mod,web_x"
    assert odoo[odoo.index("--test-tags") + 1] == "/demo_mod:TestThing"
    assert "third-party modules changed on this branch are updated: web_x" in result.stdout
    assert "no custom module changed on this branch" in result.stdout  # not linted
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    assert report["changed_modules"] == [] and report["changed_third_party_modules"] == ["web_x"]


def test_baseline_updates_changed_third_party_modules(hrepo):
    third_party_module(hrepo)
    touch(hrepo, "extra-addons/oca/web_x/__init__.py")
    result = hrepo.verify()
    assert result.returncode == 0, result.stderr
    odoo = [c for c in hrepo.calls() if "--test-tags" in c][0]
    assert odoo[odoo.index("-u") + 1] == "demo_mod,other_mod,web_x"


def test_unknown_error_asks_to_extend_the_catalog(hrepo):
    log = ("2026-10-27 10:00:00,200 1 ERROR db x: something nobody has seen\n"
           "x odoo.tests.result: 0 failed, 0 error(s) of 3 tests when loading database 'd'\n")
    result = hrepo.verify(fake_odoo_log=log)
    assert result.returncode == 1
    assert "something nobody has seen" in result.stderr
    assert "add a pattern for it in harness/errors_project.py" in result.stderr


def test_e2e_timeout_is_explained(hrepo):
    out = ("F\nFAILED e2e/test_smoke.py::test_web_client_loads - playwright._impl._errors."
           "TimeoutError: Locator.click: Timeout 30000ms exceeded.\n1 failed in 31.0s\n")
    result = hrepo.verify(fake_e2e_out=out, fake_e2e_rc=1)
    assert result.returncode == 1
    assert "✗ [L3 e2e] e2e/test_smoke.py::test_web_client_loads failed" in result.stderr
    assert "Open the trace" in result.stderr


def test_e2e_running_no_test_fails(hrepo):
    result = hrepo.verify(fake_e2e_out="no tests ran in 0.01s\n", fake_e2e_rc=5)
    assert result.returncode == 1


def test_server_log_errors_fail_system_layer(hrepo):
    log = "odoo-1  | 2026-10-27 10:00:00,200 1 ERROR db odoo.http: Exception during request\n"
    result = hrepo.verify(fake_server_log=log)
    assert result.returncode == 1
    assert "the server logged errors during the e2e run" in result.stderr


def test_feature_runs_only_its_e2e_when_single_module(hrepo):
    add_feature(hrepo)
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    (hrepo.path / "extra-addons/client/demo_mod/models/thing.py").write_text(
        (hrepo.path / "extra-addons/client/demo_mod/models/thing.py").read_text() + "\n")
    assert hrepo.feature("verify", "F-T1-1").returncode == 0
    e2e_call = [c for c in hrepo.calls() if "pytest" in c][0]
    assert e2e_call[e2e_call.index("pytest") + 1] == "e2e/test_T1_1_thing.py"


def test_cross_module_feature_runs_full_e2e(hrepo):
    add_feature(hrepo)
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    other = hrepo.path / "extra-addons/client/other_mod"
    shutil.copytree(hrepo.path / "extra-addons/client/demo_mod", other)
    thing = hrepo.path / "extra-addons/client/demo_mod/models/thing.py"
    thing.write_text(thing.read_text() + "\n")
    result = hrepo.feature("verify", "F-T1-1")
    assert result.returncode == 0, result.stderr
    assert "full e2e suite required" in result.stdout
    e2e_call = [c for c in hrepo.calls() if "pytest" in c][0]
    assert e2e_call[e2e_call.index("pytest") + 1] == "e2e"


def test_missing_feature_e2e_file_is_reported(hrepo):
    add_feature(hrepo)
    (hrepo.path / "e2e/test_T1_1_thing.py").unlink()
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    result = hrepo.feature("verify", "F-T1-1")
    assert result.returncode == 1
    assert "e2e test file missing: e2e/test_T1_1_thing.py" in result.stderr


def test_verify_sh_wrapper(hrepo):
    result = hrepo.run(CLI, "verify", "--only", "1")
    assert result.returncode == 0, result.stderr


# --- pylint-odoo config, against the real linter when available ----------------------

@pytest.mark.skipif(shutil.which("pylint") is None, reason="pylint-odoo not installed")
def test_pylintrc_is_valid_and_finds_odoo_issues(hrepo):
    thing = hrepo.path / "extra-addons/client/demo_mod/models/thing.py"
    thing.write_text(thing.read_text() + "\n    def act(self):\n        print('x')\n")
    result = subprocess.run(
        ["pylint", "--rcfile=.pylintrc", verify.PYLINT_DISABLE,
         f"--msg-template={verify.PYLINT_TEMPLATE}", "extra-addons/client/demo_mod"],
        cwd=hrepo.path, capture_output=True, text=True)
    messages = [m.group("symbol") for m in map(verify.PYLINT_RE.match, result.stdout.splitlines())
                if m]
    assert "config-parse-error" not in result.stdout
    assert messages == ["print-used"], result.stdout


ODOO20_FAILED_LOG = """\
2026-10-27 11:10:24,300 1 ERROR harness_test odoo.addons.demo_mod.tests.test_thing: FAIL: TestThing.test_create
Traceback (most recent call last):
  File "/mnt/extra-extra-addons/client/demo_mod/tests/test_thing.py", line 7, in test_create
    self.assertEqual(thing.name, "x")
AssertionError: 'X' != 'x'
2026-10-27 11:10:24,406 1 ERROR harness_test odoo.tests.result: 1 failed, 0 error(s) of 1 tests when loading database 'harness_test'
"""


def test_failure_shows_the_assertion_once(hrepo):
    """Real Odoo 20 output: one red pen, with the assertion text, no summary duplicate."""
    result = hrepo.verify(fake_odoo_log=ODOO20_FAILED_LOG, fake_odoo_rc=1)
    assert result.returncode == 1
    assert result.stderr.count("✗ [L2 runtime]") == 1
    assert "AssertionError: 'X' != 'x'" in result.stderr
    assert "No catalog entry" not in result.stderr


def test_cross_component_names_shared_files(hrepo):
    add_feature(hrepo)
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    (hrepo.path / "notes.log").write_text("x")
    hrepo.commit("a shared file, committed on the task branch")
    result = hrepo.feature("verify", "F-T1-1")
    assert "cross-component change (shared files notes.log)" in result.stdout


def test_untracked_scratch_files_do_not_force_the_full_e2e_suite(hrepo):
    """Notes and logs an agent writes next to the code (here the output of verify itself) are
    not part of the change: the feature's own e2e file runs, not the whole suite."""
    add_feature(hrepo)
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    thing = hrepo.path / "extra-addons/client/demo_mod/models/thing.py"
    thing.write_text(thing.read_text() + "\n")
    (hrepo.path / ".techlead/T1").mkdir(parents=True)
    (hrepo.path / ".techlead/T1/verify.log").write_text("x")
    result = hrepo.feature("verify", "F-T1-1")
    assert result.returncode == 0, result.stderr
    assert "not part of the change: .techlead/T1/verify.log" in result.stdout
    assert "full e2e suite required" not in result.stdout
    e2e_call = [c for c in hrepo.calls() if "pytest" in c][0]
    assert e2e_call[e2e_call.index("pytest") + 1] == "e2e/test_T1_1_thing.py"


def test_untracked_code_still_counts(hrepo, monkeypatch):
    """A new module, a new e2e helper or a new file of a third-party addon is code: untracked
    or not, it is part of the change."""
    monkeypatch.setattr(verify.hlib, "REPO_ROOT", hrepo.path)
    env = {"CUSTOM_ADDONS": "extra-addons/client", "THIRD_PARTY_ADDONS": "extra-addons/oca"}
    files = {"notes/x.log", "e2e/helpers.py", "extra-addons/oca/web_x/models.py",
             f"{MOD}/models/new.py", "Dockerfile"}
    untracked = files - {"Dockerfile"}
    assert verify.scratch_files(env, files, untracked) == ["notes/x.log"]


def test_report_times_each_layer_and_step(hrepo):
    result = hrepo.verify()
    assert result.returncode == 0, result.stderr
    assert re.search(r"verification passed in \d+\.\d s", result.stdout)
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    assert report["duration_s"] >= 0
    assert all("duration_s" in layer for layer in report["layers"].values())
    steps = [s["step"] for s in report["steps"]]
    assert {"odoo-tests", "restart", "wait-healthy", "e2e"} <= set(steps)


def test_restart_waits_for_health_without_up_wait(hrepo):
    """`up --wait` waits for the container healthcheck (every 10 s): the harness polls
    /web/health itself."""
    assert hrepo.verify().returncode == 0
    calls = hrepo.calls()
    assert not [c for c in calls if "up" in c and "--wait" in c and "odoo" in c]
    assert [c for c in calls if "exec" in c and "/web/health" in " ".join(c)]


ODOO17_FAILED_LOG = """\
2026-10-27 11:28:16,223 1 ERROR harness_test odoo.addons.demo_mod.tests.test_thing: FAIL: TestThing.test_create
Traceback (most recent call last):
  File "/mnt/extra-extra-addons/client/demo_mod/tests/test_thing.py", line 7, in test_create
    self.assertEqual(thing.name, "x")
AssertionError: 'X' != 'x'
2026-10-27 11:28:16,248 1 ERROR harness_test odoo.modules.loading: Module demo_mod: 1 failures, 0 errors of 1 tests
2026-10-27 11:28:16,570 1 ERROR harness_test odoo.modules.loading: At least one test failed when loading the modules.
2026-10-27 11:28:16,600 1 INFO harness_test odoo.tests.result: 1 failed, 0 error(s) of 1 tests when loading database 'harness_test'
"""


def test_odoo17_summary_records_are_not_separate_errors(hrepo):
    """Real Odoo 17 output (odoo-e2e CI): one red pen with the assertion."""
    result = hrepo.verify(fake_odoo_log=ODOO17_FAILED_LOG, fake_odoo_rc=1)
    assert result.returncode == 1
    assert result.stderr.count("✗ [L2 runtime]") == 1
    assert "AssertionError: 'X' != 'x'" in result.stderr
    assert "No catalog entry" not in result.stderr


def test_older_findings_in_a_touched_module_are_debt_not_blockers(hrepo):
    """Touching a module does not make its whole history the feature's problem."""
    thing = hrepo.path / f"{MOD}/models/thing.py"
    thing.write_text(thing.read_text() + "\nimport pdb  # left by someone, long ago\n")
    hrepo.commit("legacy debug leftover")
    old_line = len(thing.read_text().splitlines())
    thing.write_text("# a new comment at the top\n" + thing.read_text())
    lint = (f"{MOD}/models/thing.py:{old_line + 1}: [W8116(print-used)] Print used.\n"
            f"{MOD}/models/thing.py:1: [C8107(translation-required)] needs translation.\n")
    result = hrepo.verify("--only", "1", fake_pylint_out=lint)
    assert result.returncode == 1
    assert "translation-required" in result.stderr  # on a changed line: blocks
    assert "print-used" not in result.stderr and "no-debug-leftovers" not in result.stderr
    assert "older finding(s) on lines this branch did not change" in result.stdout
    result = hrepo.verify("--only", "1", fake_pylint_out=lint.splitlines()[0] + "\n")
    assert result.returncode == 0, result.stderr
    # the hooks' command line follows the same rule; --all still lists everything
    assert hrepo.run(CLI, "static").returncode == 0
    assert hrepo.run(CLI, "static", "--all").returncode == 1
    thing.write_text(thing.read_text() + "breakpoint()\n")
    result = hrepo.run(CLI, "static")
    assert result.returncode == 1 and "no-debug-leftovers" in result.stderr


def test_project_rcfile_and_odoo_version_are_passed_to_pylint(hrepo):
    (hrepo.path / ".pylintrc-mandatory").write_text("[ODOOLINT]\nvalid-odoo-versions=11.0\n")
    hrepo.commit("project lint config")
    (hrepo.path / f"{MOD}/models/thing.py").write_text(
        (hrepo.path / f"{MOD}/models/thing.py").read_text() + "\n# x\n")
    hrepo.verify("--only", "1")
    lint = [c for c in hrepo.calls() if "pylint" in c][0]
    assert "--rcfile=.pylintrc-mandatory" in lint
    assert f"--valid-odoo-versions={ODOO_VERSION}" in lint
    assert any("unknown-option-value" in a for a in lint)
    debt = hrepo.run(CLI, "static", "--all")
    assert "lint config validates Odoo 11.0" in debt.stderr


def test_init_reports_a_lint_config_for_another_odoo_version(hrepo):
    rcfile = hrepo.path / ".pylintrc-mandatory"  # the demo's fogits rcfile
    rcfile.write_text(f"[ODOOLINT]\nvalid-odoo-versions=16.0,{ODOO_VERSION}\n")
    lint = hrepo.run(CLI, "static", "--lint-config")
    assert lint.returncode == 0 and "lint config" not in lint.stderr
    rcfile.write_text("[ODOOLINT]\nvalid-odoo-versions=11.0\n")
    lint = hrepo.run(CLI, "static", "--lint-config")
    assert lint.returncode == 1
    assert (f".pylintrc-mandatory:1: lint config validates Odoo 11.0, the project runs Odoo "
            f"{ODOO_VERSION}") in lint.stderr
    # init and init --check run it without stopping on it
    init = (ENGINE / "init.sh").read_text()
    assert init.count("check_lint_config\n") == 2
    assert 'static_checks.py" --lint-config >/dev/null || true' in init


# --- dev DB mode ----------------------------------------------------------------

DEV_SECRETS = "DEV_DB_PASSWORD=pg-secret\nDEV_ODOO_LOGIN=bot\nDEV_ODOO_PASSWORD=pw\n"


def dev_mode(hrepo, secrets=DEV_SECRETS, **values):
    """Turn hrepo into a dev DB mode project: DEV_* and secrets in this machine's
    dev.local.env; a project setting (TEST_DB) in harness.env."""
    data = hrepo.path / "devdata"
    data.mkdir(exist_ok=True)
    settings = {"DEV_DB": "client_dev", "DEV_DB_HOST": "pg_dev", "DEV_NETWORK": "client_default",
                "DEV_DATA_DIR": str(data), **values}
    machine = {k: v for k, v in settings.items() if k.startswith("DEV_") or k == "ODOO_PORT"}
    local = "".join(f"{key}={value}\n" for key, value in machine.items())
    (hrepo.path / "harness/dev.local.env").write_text(local + (secrets or ""))
    env_file = hrepo.path / "harness/harness.env"
    text = env_file.read_text()
    for key, value in settings.items():
        if key not in machine:
            text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    env_file.write_text(text)


def hlib_cmd(hrepo, *args, **fake):
    return hrepo.run(sys.executable, str(ROOT / "engine" / "hlib.py"), *args, **fake)


def test_machine_settings_come_from_the_local_file(hrepo):
    """harness.env is shared: the port and the dev DB come from this developer's
    dev.local.env, the environment winning over both, and a project setting cannot be
    changed locally. The shell scripts read the same settings as Python, without secrets."""
    (hrepo.path / "harness/dev.local.env").write_text(
        "ODOO_PORT=18100\nDEV_DB=client_dev\nTEST_DB=mine\nDEV_DB_PASSWORD=pg-secret\n")
    out = hlib_cmd(hrepo, "shellenv").stdout
    assert "export ODOO_PORT=18100\n" in out and "export DEV_DB=client_dev\n" in out
    assert "export TEST_DB=harness_test\n" in out
    assert "pg-secret" not in out
    assert "export ODOO_PORT=18200\n" in hlib_cmd(hrepo, "shellenv", odoo_port="18200").stdout
    (hrepo.path / "harness/dev.local.env").write_text("")
    assert "export ODOO_PORT=18069\n" in hlib_cmd(hrepo, "shellenv").stdout


def test_compose_interpolates_the_local_settings(hrepo):
    dev_mode(hrepo, ODOO_PORT="18100")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import hlib; env = hlib.compose_env(); "
            "print(env['ODOO_PORT'], env['DEV_DATA_DIR'], env['DEV_NETWORK'], "
            "'DEV_DB_PASSWORD' in env)")
    out = hrepo.run(sys.executable, "-c", code, str(ROOT / "engine")).stdout.split()
    assert out == ["18100", str(hrepo.path / "devdata"), "client_default", "False"]


def test_init_creates_the_local_file_only_where_git_ignores_it(hrepo):
    local = hrepo.path / "harness/dev.local.env"
    local.unlink()
    result = hlib_cmd(hrepo, "localenv")
    assert result.returncode == 0 and "created harness/dev.local.env" in result.stdout
    assert "ODOO_PORT=18069\n" in local.read_text() and "DEV_DB=\n" in local.read_text()
    assert hlib_cmd(hrepo, "localenv").stdout == ""  # never overwritten
    local.unlink()
    gitignore = hrepo.path / ".gitignore"
    gitignore.write_text(gitignore.read_text().replace("harness/dev.local.env\n", ""))
    result = hlib_cmd(hrepo, "localenv")
    assert result.returncode == 1 and "is not ignored by git" in result.stderr
    assert not local.exists()


def test_without_dev_db_the_harness_keeps_its_own_postgres(hrepo):
    assert hrepo.verify().returncode == 0
    assert hrepo.compose_files() == ["docker-compose.yml", "docker-compose.own-db.yml"]
    conf = (hrepo.path / ".harness/odoo.conf").read_text()
    assert "db_host = db\n" in conf and "dbfilter = ^harness_test$" in conf
    runs = odoo_runs(hrepo)
    assert runs and all(r[0] == "harness_test" for r in runs)
    # no fresh-install or template database any more
    assert not [c for c in hrepo.calls() if "DROP" in " ".join(c) or "CREATE" in " ".join(c)]


def test_dev_mode_works_on_the_dev_db_only(hrepo, tmp_path):
    dev_mode(hrepo)
    e2e_env = tmp_path / "e2e-env.jsonl"
    result = hrepo.verify(fake_e2e_env=e2e_env)
    assert result.returncode == 0, result.stderr
    assert hrepo.compose_files() == ["docker-compose.yml", "docker-compose.dev-db.yml",
                                     "docker-compose.dev-network.yml"]
    conf = (hrepo.path / ".harness/odoo.conf").read_text()
    assert "db_host = pg_dev\n" in conf and "dbfilter = ^client_dev$" in conf
    assert "pg-secret" not in conf and "db_password" not in conf
    # no demo data into the client's copy, even for a module the harness installs
    expected = ("with_demo = False" if tuple(map(int, ODOO_VERSION.split("."))) >= (19, 0)
                else "without_demo = all")
    assert expected in conf
    assert ("client_dev", "SELECT value FROM ir_config_parameter "
            "WHERE key = 'database.is_neutralized'") in hrepo.psql_calls()
    # one Odoo run: L2 updates the modules and runs their tests on the dev DB, L3 reuses it
    runs = odoo_runs(hrepo)
    assert runs == [["client_dev", "-u", "demo_mod", "--test-tags", "/demo_mod",
                     "--stop-after-init"]]
    assert json.loads(e2e_env.read_text()) == {"HARNESS_E2E_DB": "client_dev",
                                              "HARNESS_E2E_LOGIN": "bot",
                                              "HARNESS_E2E_PASSWORD": "pw"}
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    # the report becomes committed evidence: it never names a developer's own database
    assert report["layers"]["runtime"]["db"] == "DEV_DB"
    assert report["layers"]["system"]["e2e_db"] == "DEV_DB"
    assert "client_dev" not in json.dumps(report)
    assert "on 'client_dev'" in result.stdout
    assert not [sql for _db, sql in hrepo.psql_calls() if "DROP" in sql.upper()]


def test_dev_mode_installs_a_changed_module_the_dev_db_lacks(hrepo):
    dev_mode(hrepo)
    add_feature(hrepo)
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    thing = hrepo.path / "extra-addons/client/demo_mod/models/thing.py"
    thing.write_text(thing.read_text() + "\n")
    result = hrepo.verify("--feature", "F-T1-1", "--tags", "/demo_mod",
                          "--e2e", "e2e/test_T1_1_thing.py", fake_installed="")
    assert result.returncode == 0, result.stderr
    assert odoo_runs(hrepo) == [["client_dev", "-i", "demo_mod", "--test-tags", "/demo_mod",
                                 "--stop-after-init"]]


def test_dev_mode_leaves_out_unchanged_modules_the_dev_db_lacks(hrepo):
    dev_mode(hrepo)
    result = hrepo.verify(fake_installed="")
    assert result.returncode == 0, result.stderr
    assert "not installed on 'client_dev', so not tested: demo_mod" in result.stdout
    assert "L2 runtime: no custom module to test, skipped" in result.stdout
    # never installed into the client's copy: it is not this branch's change
    assert not [r for r in odoo_runs(hrepo) if "-i" in r]


def test_dev_mode_l3_updates_the_dev_db_when_l2_did_not_run(hrepo):
    dev_mode(hrepo)
    assert hrepo.verify("--only", "3").returncode == 0
    assert odoo_runs(hrepo) == [["client_dev", "-u", "demo_mod", "--stop-after-init"]]


def test_dev_mode_failing_odoo_tests_explain_the_missing_demo_data(hrepo):
    dev_mode(hrepo)
    result = hrepo.verify(fake_odoo_log="2026-10-27 10:00:00,100 42 INFO client_dev "
                          "odoo.tests.result: 1 failed, 0 error(s) of 3 tests\n")
    assert result.returncode == 1
    assert "without demo data" in result.stderr


def test_odoo_source_dir_mounts_the_dev_stack_odoo(hrepo):
    env_file = hrepo.path / "harness/harness.env"
    env_file.write_text(re.sub(r"^ODOO_SOURCE_DIR=.*$", "ODOO_SOURCE_DIR=../addons",
                               env_file.read_text(), flags=re.M))
    assert hrepo.verify().returncode == 0
    assert hrepo.compose_files() == ["docker-compose.yml", "docker-compose.own-db.yml",
                                     "docker-compose.odoo-source.yml"]


def test_dev_mode_without_network_reaches_postgres_through_the_host(hrepo):
    dev_mode(hrepo, DEV_NETWORK="", DEV_DB_HOST="host.docker.internal")
    assert hrepo.verify().returncode == 0
    assert hrepo.compose_files() == ["docker-compose.yml", "docker-compose.dev-db.yml"]


def test_dev_db_updated_from_another_branch_runs_l2_and_l3_again(hrepo):
    dev_mode(hrepo)
    state = hrepo.path / ".harness/state.json"
    assert hrepo.verify(harness_no_cache="").returncode == 0
    # another branch verified on the same dev DB since
    state.write_text(json.dumps({**json.loads(state.read_text()), "dev_db_branch": "T2"}))
    hrepo.calls_file.unlink(missing_ok=True)
    result = hrepo.verify(harness_no_cache="")
    assert result.returncode == 0, result.stderr
    assert "L1 static: unchanged" in result.stdout
    assert "L2 runtime: unchanged" not in result.stdout and "e2e" in hrepo.services_run()
    # back on this branch's state: cached again
    hrepo.calls_file.unlink(missing_ok=True)
    result = hrepo.verify(harness_no_cache="")
    assert result.stdout.count("not run again") == 3


def test_evidence_lists_the_modules_actually_tested(hrepo):
    dev_mode(hrepo)
    assert hrepo.verify(fake_installed="").returncode == 0
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    assert report["tested_modules"] == []
    assert hrepo.verify().returncode == 0
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    assert report["tested_modules"] == ["demo_mod"]


def test_a_failed_e2e_after_a_branch_change_is_not_followed_by_the_old_pass(hrepo):
    dev_mode(hrepo)
    state = hrepo.path / ".harness/state.json"
    assert hrepo.verify(harness_no_cache="").returncode == 0
    state.write_text(json.dumps({**json.loads(state.read_text()), "dev_db_branch": "T2"}))
    assert hrepo.verify(harness_no_cache="", fake_e2e_rc=1,
                        fake_e2e_out="1 failed in 1s\n").returncode == 1
    hrepo.calls_file.unlink(missing_ok=True)
    result = hrepo.verify(harness_no_cache="")
    assert "L3 system: unchanged" not in result.stdout and "e2e" in hrepo.services_run()


@pytest.mark.parametrize("tags,modules", [
    (["/demo_mod"], {"demo_mod"}),
    (["post_install/demo_mod:TestThing.test_x"], {"demo_mod"}),
    (["/demo_mod,-/other_mod"], {"demo_mod"}),
    (["+at_install/a, -standard"], {"a"}),
])
def test_tagged_modules_reads_test_tags_selectors(tags, modules):
    assert verify.tagged_modules(tags) == modules


def test_the_test_db_gets_every_module_it_lacks(hrepo):
    # a module pulled from the base branch since init: the disposable test DB installs it
    result = hrepo.verify(fake_installed="")
    assert result.returncode == 0, result.stderr
    assert odoo_runs(hrepo)[0][:3] == ["harness_test", "-i", "demo_mod"]


def test_a_module_marked_for_removal_stops_the_update(hrepo):
    dev_mode(hrepo)
    result = hrepo.verify(fake_to_remove="crm")
    assert result.returncode == 1
    assert "has modules marked for removal: crm" in result.stderr
    assert odoo_runs(hrepo) == []


def test_a_feature_tagging_a_module_the_db_lacks_fails(hrepo):
    dev_mode(hrepo)
    result = hrepo.verify("--tags", "/demo_mod", fake_installed="")
    assert result.returncode == 1
    assert "the feature's tests are in demo_mod, not installed on 'client_dev'" in result.stderr


def test_the_server_runs_crons_on_the_harness_db_only(hrepo):
    dev_mode(hrepo)
    assert hrepo.verify().returncode == 0
    assert "db_name = client_dev\n" in (hrepo.path / ".harness/odoo.conf").read_text()


def test_a_comma_in_the_dev_db_name_is_refused(hrepo):
    dev_mode(hrepo, DEV_DB="client_dev,other")
    result = hrepo.verify()
    assert result.returncode == 1 and "DEV_DB must not hold a comma" in result.stderr


def test_leftover_databases_of_older_versions(hrepo, monkeypatch):
    monkeypatch.setattr(verify.hlib, "REPO_ROOT", hrepo.path)
    names = ["harness_test", "harness_test_fresh", "harness_test_tpl_0123456789ab",
             "harness_test_tpl_0123456789ab_build", "harness_test_tpl_x", "harness_test_fresh2",
             "client_dev", "t11011_odoo_0305", "postgres"]
    own = {"TEST_DB": "harness_test", "DEV_DB": ""}
    assert verify.hlib.leftover_dbs(own, names) == [
        "harness_test_fresh", "harness_test_tpl_0123456789ab",
        "harness_test_tpl_0123456789ab_build"]
    # dev DB mode has no test DB: it goes too, never the dev DB
    dev = {"TEST_DB": "harness_test", "DEV_DB": "client_dev"}
    assert verify.hlib.leftover_dbs(dev, names)[0] == "harness_test"
    assert verify.hlib.leftover_dbs({"TEST_DB": "harness_test", "DEV_DB": "HARNESS_TEST"},
                                    names)[0] == "harness_test_fresh"
    assert verify.hlib.leftover_dbs({"TEST_DB": "../x", "DEV_DB": ""}, ["../x_fresh"]) == []


def test_reset_drops_the_leftovers_then_their_filestore(hrepo):
    dev_mode(hrepo)
    result = hlib_cmd(hrepo, "leftovers", fake_databases="client_dev\nharness_test\n"
                      "harness_test_tpl_0123456789ab\nother\n")
    assert result.returncode == 0, result.stderr
    drops = [sql for _db, sql in hrepo.psql_calls() if "DROP" in sql]
    assert drops == ['DROP DATABASE IF EXISTS "harness_test" WITH (FORCE)',
                     'DROP DATABASE IF EXISTS "harness_test_tpl_0123456789ab" WITH (FORCE)']
    removed = [c[-1] for c in hrepo.calls() if "rm" in c]
    assert removed == ["/var/lib/odoo/filestore/harness_test",
                       "/var/lib/odoo/filestore/harness_test_tpl_0123456789ab"]
    # a drop that fails keeps the filestore
    hrepo.calls_file.unlink(missing_ok=True)
    result = hlib_cmd(hrepo, "leftovers", fake_databases="harness_test\n", fake_drop_rc=1)
    assert "cannot drop 'harness_test'" in result.stderr
    assert not [c for c in hrepo.calls() if "rm" in c]


def test_dev_db_not_neutralized_blocks_the_e2e_layer(hrepo):
    dev_mode(hrepo)
    result = hrepo.verify(fake_neutralized="")
    assert result.returncode == 1
    assert "✗ [dev db] the dev database 'client_dev' is not neutralized" in result.stderr
    assert "odoo-bin neutralize -d client_dev" in result.stderr
    assert "e2e" not in hrepo.services_run()


def test_dev_db_missing_or_unreachable_blocks_the_e2e_layer(hrepo):
    dev_mode(hrepo)
    result = hrepo.verify(fake_db_exists="")
    assert result.returncode == 1 and "'client_dev' does not exist" in result.stderr
    result = hrepo.verify(fake_psql_rc=2)
    assert result.returncode == 1 and "is not reachable" in result.stderr


@pytest.mark.parametrize("values,secrets,message", [
    ({}, "", "DEV_ODOO_LOGIN is not set"),
    ({"DEV_DATA_DIR": "/nowhere/odoo"}, DEV_SECRETS, "DEV_DATA_DIR /nowhere/odoo is not a directory"),
])
def test_incomplete_dev_settings_are_refused(hrepo, values, secrets, message):
    dev_mode(hrepo, secrets=secrets, **values)
    result = hrepo.verify()
    assert result.returncode == 1
    assert "the dev database settings are incomplete" in result.stderr and message in result.stderr
    assert "e2e" not in hrepo.services_run()


def test_dev_secrets_from_the_environment_win(hrepo, tmp_path):
    dev_mode(hrepo, secrets="")
    e2e_env = tmp_path / "e2e-env.jsonl"
    result = hrepo.verify(fake_e2e_env=e2e_env, dev_odoo_login="ci", dev_odoo_password="ci-pw")
    assert result.returncode == 0, result.stderr
    assert json.loads(e2e_env.read_text())["HARNESS_E2E_LOGIN"] == "ci"


def test_dev_db_last_updated_from_another_branch_warns(hrepo):
    dev_mode(hrepo)
    state = hrepo.path / ".harness/state.json"
    state.parent.mkdir(exist_ok=True)
    state.write_text(json.dumps({"dev_db_branch": "T1111"}))
    result = hrepo.verify()
    assert result.returncode == 0, result.stderr
    assert "last updated from branch T1111, this is staging" in result.stdout
    assert json.loads(state.read_text())["dev_db_branch"] == "staging"


@pytest.mark.parametrize("dev_db,test_db,problems", [
    ("stca-sta-22092026-dup", "harness_test", []),
    ("Client.Dev-2026", "harness-test", []),
    # the test DB is not used in dev DB mode
    ("client_dev", "", []),
])
def test_dev_config_accepts_any_database_name(hrepo, monkeypatch, dev_db, test_db, problems):
    monkeypatch.setattr(verify.hlib, "REPO_ROOT", hrepo.path)
    (hrepo.path / "dev-data").mkdir(exist_ok=True)
    env = {"DEV_DB": dev_db, "TEST_DB": test_db, "DEV_DB_HOST": "pg_dev",
           "DEV_DATA_DIR": "dev-data", "DEV_DB_PASSWORD": "x", "DEV_ODOO_LOGIN": "admin",
           "DEV_ODOO_PASSWORD": "admin"}
    assert verify.hlib.dev_config_problems(env) == problems


def test_dbfilter_matches_the_database_names_literally():
    conf = verify.hlib.render_odoo_conf({"TEST_DB": "harness_test", "DEV_DB": "client.dev-1",
                                         "DEV_DB_HOST": "pg_dev", "ODOO_VERSION": ODOO_VERSION})
    assert re.search(r"dbfilter = (.*)", conf).group(1) == r"^client\.dev\-1$"


# --- Odoo runs and module dependencies ---------------------------------------------

def odoo_runs(hrepo):
    out = []
    for argv in hrepo.calls():
        args = argv[argv.index("--env-file") + 2:]
        if args[0] == "run" and "odoo" in args and "--entrypoint=sh" not in args \
                and "-d" in args:
            out.append(args[args.index("-d") + 1:])
    return out


def test_dependencies_of_the_tested_modules(hrepo, monkeypatch):
    monkeypatch.setattr(verify.hlib, "REPO_ROOT", hrepo.path)
    env = {"CUSTOM_ADDONS": "extra-addons/client", "THIRD_PARTY_ADDONS": "extra-addons/oca",
           "TEST_DB": "harness_test", "ODOO_IMAGE": "img", "ODOO_VERSION": ODOO_VERSION,
           "DEV_DB": ""}
    for path, depends in (("extra-addons/client/sale_x", ["sale_stock", "web_y"]),
                          ("extra-addons/client/sale_x_report", ["sale_x"]),
                          ("extra-addons/oca/web_y", ["web"])):
        (hrepo.path / path).mkdir(parents=True)
        (hrepo.path / path / "__manifest__.py").write_text(repr({"depends": depends}))
    assert verify.dependencies(env, ["sale_x", "sale_x_report"]) == [
        "sale_stock", "web", "web_y"]
    assert verify.dependencies(env, ["demo_mod"]) == ["base"]


# --- layers whose inputs did not change ----------------------------------------------

FEATURE_ARGS = ("--feature", "F-T1-1", "--tags", "/demo_mod", "--e2e", "e2e/test_T1_1_thing.py")


def test_unchanged_layers_are_not_run_again(hrepo):
    add_feature(hrepo)
    hrepo.commit("add feature")
    hrepo.feature("start", "F-T1-1")
    thing = hrepo.path / "extra-addons/client/demo_mod/models/thing.py"
    thing.write_text(thing.read_text() + "\n")
    assert hrepo.verify(*FEATURE_ARGS, harness_no_cache="").returncode == 0
    assert hrepo.services_run().count("e2e") == 1

    # nothing changed: no layer runs, the feature still passes
    hrepo.calls_file.unlink(missing_ok=True)
    result = hrepo.verify(*FEATURE_ARGS, harness_no_cache="")
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("not run again") == 3
    assert hrepo.services_run() == []
    report = json.loads((hrepo.path / ".harness/last-verify.json").read_text())
    assert all(layer["cached_from"] for layer in report["layers"].values())

    # only the e2e test changed: L1 and L2 are kept, L3 runs
    hrepo.calls_file.unlink(missing_ok=True)
    test = hrepo.path / "e2e/test_T1_1_thing.py"
    test.write_text(test.read_text() + "\n")
    result = hrepo.verify(*FEATURE_ARGS, harness_no_cache="")
    assert result.returncode == 0, result.stderr
    assert "L1 static: unchanged" in result.stdout and "L2 runtime: unchanged" in result.stdout
    assert "e2e" in hrepo.services_run() and "lint" not in hrepo.services_run()

    # the module changed: every layer runs again
    hrepo.calls_file.unlink(missing_ok=True)
    thing.write_text(thing.read_text() + "\n")
    result = hrepo.verify(*FEATURE_ARGS, harness_no_cache="")
    assert "not run again" not in result.stdout
    assert hrepo.services_run()[:2] == ["lint", "odoo"]


def test_no_cache_runs_every_layer(hrepo):
    assert hrepo.verify(harness_no_cache="").returncode == 0
    hrepo.calls_file.unlink(missing_ok=True)
    result = hrepo.verify("--no-cache", harness_no_cache="")
    assert "not run again" not in result.stdout
    assert "e2e" in hrepo.services_run()


def test_a_failed_layer_is_never_reused(hrepo):
    assert hrepo.verify(harness_no_cache="", fake_e2e_rc=1,
                        fake_e2e_out="1 failed in 1s\n").returncode == 1
    hrepo.calls_file.unlink(missing_ok=True)
    result = hrepo.verify(harness_no_cache="")
    assert result.returncode == 0
    # L2 passed the first time and is reused; L3 failed then, so it runs
    assert "L2 runtime: unchanged" in result.stdout
    assert "e2e" in hrepo.services_run()
