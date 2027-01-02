"""PR workflow contracts and executable trigger/report gates.

Keep/Replace/Remove map: tests/README.md. Workflow structure is configuration;
the security decision and skipped-test decision execute their real CI code.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


def workflow(name):
    # BaseLoader preserves GitHub's `on` key instead of treating it as YAML 1.1 true.
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def test_pr_workflow_runs_on_every_wordpress_pr_without_credentials():
    config = workflow("validate-wordpress-pr.yml")
    assert config["on"] == {"pull_request": {"branches": ["wordpress"]}}
    assert config["permissions"] == {"contents": "read"}
    assert "github.event.pull_request.number" in config["concurrency"]["group"]
    assert config["concurrency"]["cancel-in-progress"] == "true"
    assert {job["name"] for job in config["jobs"].values()} == {
        "WordPress tests", "WordPress test part ${{ matrix.part }}", "WordPress PHP and shell lint",
        "WordPress generation and conformance",
    }
    for name, job in config["jobs"].items():
        assert "environment" not in job
        assert "permissions" not in job
        assert "continue-on-error" not in job
        assert job.get("if") == ("${{ always() }}" if name == "tests" else None)
        for step in job["steps"]:
            assert step.get("continue-on-error", "false") == "false"
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] == "false"
    text = (WORKFLOWS / "validate-wordpress-pr.yml").read_text()
    assert "secrets." not in text
    assert "STAGING_" not in text
    assert "release-wordpress-staging.sh" not in text
    assert "https://bioco.ch" not in text


def test_pr_tests_install_release_dependencies_and_keep_failure_evidence():
    job = workflow("validate-wordpress-pr.yml")["jobs"]["test-parts"]
    steps = job["steps"]
    commands = "\n".join(step.get("run", "") for step in steps)
    assert "--require-hashes -r .github/workflows/requirements-ci.txt" in commands
    assert "playwright install --with-deps chromium" in commands
    assert "apt-get install -y apache2" in commands
    suite = next(step for step in steps if step.get("name") == "Run this part of the full suite")
    assert 'python3 -m pytest tests -q --part="$PART" ' in suite["run"]
    assert "--junitxml=output/pr-gates/pytest.xml" in suite["run"]
    assert suite["env"] == {"PART": "${{ strategy.job-index }}/${{ strategy.job-total }}"}
    assert job["strategy"]["fail-fast"] == "false"
    assert set(job["strategy"]["matrix"]) == {"part"}
    assert job["env"]["BIOCO_APACHE_TESTS"] == "1"
    assert job["env"]["BIOCO_BUTTON_BROWSER_TESTS"] == "1"
    assert any(step.get("with", {}).get("php-version") == "8.2" for step in steps)
    assert any(step.get("with", {}).get("extensions") == "dom" for step in steps)
    forms = next(step for step in steps if step.get("name") == "Run isolated form browsers")
    assert forms["env"]["BIOCO_FORMS_BROWSER_TESTS"] == "1"
    assert forms["if"] == "${{ !cancelled() && strategy.job-index == 0 }}"
    policy = json.loads((WORKFLOWS / "wordpress-required-tests.json").read_text())
    for node in policy["operator_only_nodes"]:
        assert f"--deselect={node}" in forms["run"]
    report, upload = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert report["if"] == "${{ !cancelled() }}"
    assert report["with"]["path"] == "output/pr-gates/*.xml"
    assert report["with"]["if-no-files-found"] == "error"
    assert report["with"]["name"] == "wordpress-test-report-${{ strategy.job-index }}-${{ github.run_attempt }}"
    assert upload["if"] == "${{ failure() }}"
    assert upload["with"]["path"] == "output/"
    assert upload["with"]["retention-days"] == "14"
    assert "github.event.pull_request.head.sha" in upload["with"]["name"]


def test_required_check_needs_every_part_and_the_combined_reports():
    jobs = workflow("validate-wordpress-pr.yml")["jobs"]
    job = jobs["tests"]
    assert job["needs"] == "test-parts"
    gate = job["steps"][0]
    assert gate["env"] == {"RESULT": "${{ needs.test-parts.result }}"}
    assert "if" not in gate
    for result in ("success", "failure", "cancelled", "skipped", ""):
        run = subprocess.run(["bash", "-eo", "pipefail", "-c", gate["run"]],
                             env=os.environ | {"RESULT": result}, capture_output=True)
        assert (run.returncode == 0) == (result == "success"), result
    download = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/download-artifact@"))
    assert download["with"] == {"pattern": "wordpress-test-report-*", "path": "output/reports"}
    guard = job["steps"][-1]
    assert guard["if"] == "${{ !cancelled() }}"
    assert "check-test-parts.py output/reports > output/reports.txt" in guard["run"]
    assert 'check-required-tests.py "${reports[@]}"' in guard["run"]


def collect(root, *args):
    result = subprocess.run([sys.executable, "-B", "-m", "pytest", "tests", "--collect-only", "-q",
                             "-p", "no:cacheprovider", *args], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if "::" in line]


def assert_parts_are_the_suite(root, total):
    # Separate processes, as on the runners: a test whose name changes between runs would show up here.
    parts = [collect(root, f"--part={index}/{total}") for index in range(total)]
    suite = collect(root)
    assert len(set(suite)) == len(suite)
    assert sorted(sum(parts, [])) == sorted(suite)
    return suite


def test_parts_together_are_exactly_the_full_suite():
    matrix = workflow("validate-wordpress-pr.yml")["jobs"]["test-parts"]["strategy"]["matrix"]
    assert_parts_are_the_suite(ROOT, len(matrix["part"]))


def small_suite(root):
    (root / "tests/nested").mkdir(parents=True)
    shutil.copy2(ROOT / "tests/conftest.py", root / "tests")
    for name in ("test_plain.py", "nested/test_deep.py", "suffix_test.py"):
        (root / "tests" / name).write_text(
            "import pytest\n@pytest.mark.parametrize('n', range(8))\ndef test_case(n):\n    assert n < 8\n")


def test_every_file_pytest_finds_joins_a_part(tmp_path):
    small_suite(tmp_path)
    assert {node.split("::")[0] for node in assert_parts_are_the_suite(tmp_path, 2)} == {
        "tests/test_plain.py", "tests/nested/test_deep.py", "tests/suffix_test.py"}


@pytest.fixture
def part_reports(tmp_path):
    """The reports of a real two-part run, laid out as the summary job downloads them."""
    small_suite(tmp_path)
    for index in range(2):
        folder = tmp_path / f"reports/wordpress-test-report-{index}-1"
        folder.mkdir(parents=True)
        subprocess.run([sys.executable, "-B", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider",
                        f"--part={index}/2", f"--junitxml={folder / 'pytest.xml'}"],
                       cwd=tmp_path, check=True, capture_output=True)
    write_report(tmp_path / "reports/wordpress-test-report-0-1/forms.xml", [("test_forms", "test_ok", "passed")])
    return tmp_path / "reports"


def check_parts(reports):
    return subprocess.run([sys.executable, str(WORKFLOWS / "check-test-parts.py"), str(reports)],
                          capture_output=True, text=True)


def edit_report(path, change):
    tree = ET.parse(path)
    change(next(tree.iter("testsuite")))
    tree.write(path)


def set_property(name, value):
    return lambda suite: suite.find(f"properties/property[@name='{name}']").set("value", value)


def fail_first(kind):
    return lambda suite: ET.SubElement(suite.find("testcase"), kind)


def drop_cases(count):
    def change(suite):
        for case in suite.findall("testcase")[:count]:
            suite.remove(case)
    return change


def rename_to_second(suite):
    cases = suite.findall("testcase")
    cases[0].attrib.update(cases[1].attrib)


def test_complete_parts_are_accepted_and_listed(part_reports):
    result = check_parts(part_reports)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [str(part_reports / name) for name in (
        "wordpress-test-report-0-1/pytest.xml", "wordpress-test-report-0-1/forms.xml",
        "wordpress-test-report-1-1/pytest.xml")]


def test_newest_attempt_of_each_part_decides(part_reports):
    first = part_reports / "wordpress-test-report-1-1"
    for attempt in (2, 10):
        shutil.copytree(first, part_reports / f"wordpress-test-report-1-{attempt}")
    edit_report(first / "pytest.xml", fail_first("failure"))
    edit_report(part_reports / "wordpress-test-report-1-2/pytest.xml", fail_first("failure"))
    result = check_parts(part_reports)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "wordpress-test-report-1-10/pytest.xml" in result.stdout
    assert "report-1-1/" not in result.stdout and "report-1-2/" not in result.stdout
    edit_report(part_reports / "wordpress-test-report-1-10/pytest.xml", fail_first("error"))
    assert check_parts(part_reports).returncode == 1


@pytest.mark.parametrize("change,reason", [
    (fail_first("failure"), "failed test"),
    (fail_first("error"), "failed test"),
    (drop_cases(None), "no test cases"),
    (drop_cases(1), "reported"),
    (rename_to_second, "more than once"),
    (set_property("collection", "0" * 64), "different"),
    (set_property("collected", "25"), "different"),
    (set_property("part", "0/2"), "names itself"),
    (set_property("part", "1/3"), "different"),
    (lambda suite: suite.remove(suite.find("properties")), "no part record"),
])
def test_incomplete_or_contradicting_part_fails(part_reports, change, reason):
    edit_report(part_reports / "wordpress-test-report-1-1/pytest.xml", change)
    result = check_parts(part_reports)
    assert result.returncode == 1
    assert reason in result.stderr


@pytest.mark.parametrize("name", [
    "wordpress-test-report-0-1", "wordpress-test-report-1-1",
    "wordpress-test-report-1-1/pytest.xml", "wordpress-test-report-0-1/forms.xml",
])
def test_missing_part_or_report_fails(part_reports, name):
    path = part_reports / name
    shutil.rmtree(path) if path.is_dir() else path.unlink()
    result = check_parts(part_reports)
    assert result.returncode == 1
    assert "missing" in result.stderr


def test_failed_or_empty_forms_report_fails(part_reports):
    forms = part_reports / "wordpress-test-report-0-1/forms.xml"
    for status, rows in (("failed test", [("test_forms", "test_ok", "failure")]), ("no test cases", [])):
        write_report(forms, rows)
        result = check_parts(part_reports)
        assert result.returncode == 1 and status in result.stderr


def test_no_reports_at_all_fail(tmp_path):
    assert check_parts(tmp_path).returncode == 1


@pytest.mark.parametrize("part", ["4/4", "1", "x/4", "-1/4", "0/0", ""])
def test_invalid_part_stops_instead_of_running_nothing(part):
    result = subprocess.run([sys.executable, "-B", "-m", "pytest", "tests/test_wordpress_catalog.py", "--collect-only",
                             "-p", "no:cacheprovider", f"--part={part}"], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, result.stdout + result.stderr


def test_workflow_lint_steps_parse_as_bash_and_fail_on_bad_php(tmp_path):
    job = workflow("validate-wordpress-pr.yml")["jobs"]["lint"]
    php_step = next(step["run"] for step in job["steps"] if step.get("name") == "Lint owned PHP")
    shell_step = next(step["run"] for step in job["steps"] if step.get("name") == "Lint shell scripts")
    for directory in ("wordpress/web/app/mu-plugins", "wordpress/web/app/themes/bioco-divi",
                      "tests", "wordpress/scripts"):
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
    php_file = tmp_path / "wordpress/web/app/mu-plugins/broken.php"
    php_file.write_text("<?php function broken( {\n")
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", php_step], cwd=tmp_path, capture_output=True)
    assert result.returncode != 0
    php_file.write_text("<?php function valid() {}\n")
    subprocess.run(["bash", "-eo", "pipefail", "-c", php_step], cwd=tmp_path, check=True, capture_output=True)
    script = tmp_path / "wordpress/scripts/broken.sh"
    script.write_text("if then\n")
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", shell_step], cwd=tmp_path, capture_output=True)
    assert result.returncode != 0
    script.write_text("#!/usr/bin/env bash\nexit 0\n")
    subprocess.run(["bash", "-eo", "pipefail", "-c", shell_step], cwd=tmp_path, check=True, capture_output=True)
    for filename in ("validate-wordpress-pr.yml", "claude.yml", "claude-task.yml"):
        for job in workflow(filename)["jobs"].values():
            for step in job["steps"]:
                if "run" in step:
                    subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)


def test_conformance_runs_the_existing_read_only_gates():
    job = workflow("validate-wordpress-pr.yml")["jobs"]["conformance"]
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    for command in (
        "python3 wordpress/scripts/build-divi-design-system.py --check",
        "python3 wordpress/scripts/check-divi-design-system.py",
        "python3 wordpress/scripts/build-native-modules.py --components events_feed schnuppertage --check",
        "php wordpress/scripts/check-hardcoded-content.php",
        "php wordpress/scripts/check-seed-plan.php",
        "diff -ru wordpress/content-seed cms/content-seed",
    ):
        assert command in commands
    upload = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["if"] == "${{ failure() }}"


def write_report(path, rows):
    suite = ET.Element("testsuite")
    for module, name, status in rows:
        case = ET.SubElement(suite, "testcase", classname=f"tests.{module}", name=name)
        if status != "passed":
            ET.SubElement(case, status)
    ET.ElementTree(suite).write(path)


def report_gate(tmp_path, rows, second_rows=None):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({
        "required_modules": ["tests/test_example.py", "tests/test_browser.py"],
        "operator_only_nodes": ["tests/test_browser.py::test_local_wordpress"],
    }))
    report = tmp_path / "report.xml"
    write_report(report, rows)
    args = [sys.executable, str(WORKFLOWS / "check-required-tests.py"), "--policy", str(policy), str(report)]
    if second_rows is not None:
        second = tmp_path / "second.xml"
        write_report(second, second_rows)
        args.append(str(second))
    return subprocess.run(args, capture_output=True, text=True)


def test_required_reports_accept_passes_from_both_runs(tmp_path):
    result = report_gate(tmp_path, [
        ("test_example", "test_ok", "passed"), ("test_browser", "test_fixture", "skipped"),
        ("test_browser", "test_local_wordpress", "skipped"),
    ], [("test_browser", "test_fixture", "passed")])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "operator follow-up" in result.stdout


@pytest.mark.parametrize("rows,reason", [
    ([("test_example", "test_ok", "passed")], "missing"),
    ([("test_example", "test_ok", "passed"), ("test_browser", "test_fixture", "skipped")], "skipped"),
    ([("test_example", "test_ok", "passed"), ("test_browser", "test_one", "passed"),
      ("test_browser", "test_two", "skipped")], "skipped"),
    ([("test_example", "test_ok", "passed"), ("test_browser", "test_fixture", "failure")], "failed"),
    ([("test_example", "test_ok", "passed"), ("test_browser", "test_fixture", "error")], "failed"),
])
def test_required_reports_reject_controlled_failures(tmp_path, rows, reason):
    result = report_gate(tmp_path, rows)
    assert result.returncode != 0
    assert reason in result.stdout + result.stderr


def test_required_report_cannot_hide_a_failure_with_a_later_pass(tmp_path):
    result = report_gate(tmp_path, [
        ("test_example", "test_ok", "passed"), ("test_browser", "test_fixture", "failure"),
    ], [("test_browser", "test_fixture", "passed")])
    assert result.returncode != 0


@pytest.mark.parametrize("contents", [None, "<broken"])
def test_required_reports_fail_if_junit_is_absent_or_malformed(tmp_path, contents):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({
        "required_modules": ["tests/test_example.py"],
        "operator_only_nodes": [],
    }))
    valid = tmp_path / "valid.xml"
    write_report(valid, [("test_example", "test_ok", "passed")])
    args = [sys.executable, str(WORKFLOWS / "check-required-tests.py"),
            "--policy", str(policy), str(valid)]
    green = subprocess.run(args, capture_output=True, text=True)
    assert green.returncode == 0, green.stdout + green.stderr
    report = tmp_path / "missing.xml"
    if contents is not None:
        report.write_text(contents)
    result = subprocess.run(args + [str(report)], capture_output=True, text=True)
    assert result.returncode != 0
    assert f"missing or malformed report {report}:" in result.stdout + result.stderr


def test_report_gate_consumes_real_pytest_pass_and_entire_module_skip(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_example.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    browser = tests / "test_browser.py"
    browser.write_text("def test_fixture():\n    assert True\n")
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({
        "required_modules": ["tests/test_example.py", "tests/test_browser.py"],
        "operator_only_nodes": [],
    }))
    report = tmp_path / "real.xml"
    pytest_args = [sys.executable, "-m", "pytest", "tests", "-q", f"--junitxml={report}"]
    guard_args = [sys.executable, str(WORKFLOWS / "check-required-tests.py"),
                  "--policy", str(policy), str(report)]
    subprocess.run(pytest_args, cwd=tmp_path, check=True, capture_output=True)
    green = subprocess.run(guard_args, text=True, capture_output=True)
    assert green.returncode == 0, green.stdout + green.stderr
    browser.write_text(
        "import pytest\npytestmark = pytest.mark.skip(reason='controlled missing browser')\n"
        "def test_fixture():\n    assert True\n"
    )
    # Pytest itself exits successfully when this required module is all skipped.
    subprocess.run(pytest_args, cwd=tmp_path, check=True, capture_output=True)
    red = subprocess.run(guard_args, text=True, capture_output=True)
    assert red.returncode == 1
    assert "entire required module skipped" in red.stdout


def test_required_policy_references_existing_modules_and_only_declared_runtime_exclusions():
    policy = json.loads((WORKFLOWS / "wordpress-required-tests.json").read_text())
    assert len(policy["required_modules"]) == len(set(policy["required_modules"]))
    for module in policy["required_modules"]:
        assert (ROOT / module).is_file()
    assert "tests/test_wordpress_visual_parity.py" in policy["required_modules"]
    assert len(policy["operator_only_nodes"]) == 3
    assert all(node.startswith("tests/test_wordpress_forms_lifecycle.py::test_wordpress_")
               for node in policy["operator_only_nodes"])


def authorize(event_name, payload, permission="write"):
    config = workflow("claude.yml")
    script = config["jobs"]["authorize"]["steps"][0]["with"]["script"]
    harness = r"""
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const outputs = {};
const core = {setOutput: (key, value) => outputs[key] = String(value), info: () => {}};
const context = {eventName: input.event_name, payload: input.payload, repo: {owner: 'org', repo: 'repo'}};
const github = {rest: {repos: {getCollaboratorPermissionLevel: async () => {
  if (input.permission === 'error') throw new Error('API unavailable');
  return {data: {permission: input.permission}};
}}}};
const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
(async () => {await new AsyncFunction('github', 'context', 'core', input.script)(github, context, core);
process.stdout.write(JSON.stringify(outputs));})().catch(error => {console.error(error); process.exit(1);});
"""
    result = subprocess.run(["node", "-e", harness], input=json.dumps({
        "script": script, "event_name": event_name, "payload": payload, "permission": permission,
    }), text=True, capture_output=True, check=True)
    return json.loads(result.stdout)["authorized"] == "true"


def payload(kind="comment", body="@claude fix this", association="COLLABORATOR", action="created"):
    return {"action": action, "sender": {"login": "maintainer", "type": "User"},
            kind: {"body": body, "author_association": association,
                   "user": {"login": "maintainer", "type": "User"}}}


@pytest.mark.parametrize("event,kind,action", [
    ("issue_comment", "comment", "created"), ("issue_comment", "comment", "edited"),
    ("pull_request_review_comment", "comment", "created"),
    ("pull_request_review", "review", "submitted"), ("issues", "issue", "opened"),
])
def test_explicit_writer_requests_authorize_claude(event, kind, action):
    assert authorize(event, payload(kind, action=action))
    assert authorize(event, payload(kind, action=action), "admin")
    assert authorize(event, payload(kind, action=action), "maintain")


@pytest.mark.parametrize("body", ["@claude.", "@CLAUDE. Fix this", "@claude, fix",
                                  "@claude: fix", "@claude; fix", "@claude!", "@claude?"])
def test_claude_mentions_accept_trailing_punctuation(body):
    assert authorize("issue_comment", payload(body=body))


@pytest.mark.parametrize("title,body", [
    ("@claude. Fix this", "No mention here"), ("@claude fix this", None),
    ("Ordinary title", "@claude. Fix this"),
])
def test_opened_issues_authorize_mentions_in_title_or_body(title, body):
    event = payload("issue", body=body, action="opened")
    event["issue"]["title"] = title
    assert authorize("issues", event)
    assert not authorize("issues", event, "triage")


@pytest.mark.parametrize("association,permission,body", [
    ("NONE", "write", "@claude fix"), ("CONTRIBUTOR", "write", "@claude fix"),
    ("MEMBER", "read", "@claude fix"), ("COLLABORATOR", "triage", "@claude fix"),
    ("OWNER", "error", "@claude fix"), ("OWNER", "write", "fix this"),
    ("OWNER", "write", "@claude-other fix"), ("OWNER", "write", "mail@claude.example"),
])
def test_untrusted_or_nonexplicit_requests_do_not_authorize(association, permission, body):
    assert not authorize("issue_comment", payload(body=body, association=association), permission)


def test_ordinary_assignment_never_authorizes_even_with_mention_in_issue():
    event = payload("issue", action="assigned")
    event["assignee"] = {"login": "ordinary-maintainer"}
    assert not authorize("issues", event)
    event["assignee"]["login"] = "claude[bot]"
    assert authorize("issues", event)
    assert not authorize("issues", event, "triage")
    event["sender"]["type"] = "Bot"
    assert not authorize("issues", event)


def test_bot_and_edited_someone_elses_request_never_authorize():
    event = payload()
    event["sender"]["type"] = "Bot"
    assert not authorize("issue_comment", event)
    event["sender"]["type"] = "User"
    event["comment"]["user"]["login"] = "someone-else"
    assert not authorize("issue_comment", event)


def test_claude_permissions_are_scoped_to_authorized_jobs_and_actions_pinned():
    config = workflow("claude.yml")
    assert config["permissions"] == {"contents": "read"}
    assert config["jobs"]["authorize"].get("permissions", config["permissions"]) == {"contents": "read"}
    assert config["jobs"]["claude"]["needs"] == "authorize"
    assert config["jobs"]["claude"]["if"] == "needs.authorize.outputs.authorized == 'true'"
    manual = workflow("claude-task.yml")
    assert set(manual["on"]) == {"workflow_dispatch"}
    assert manual["permissions"] == {"contents": "read"}
    for job in (config["jobs"]["claude"], manual["jobs"]["claude-task"]):
        assert job["permissions"] == {
            "contents": "write", "pull-requests": "write", "issues": "write", "id-token": "write",
        }
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] == "false"
            if step.get("uses", "").startswith("anthropics/claude-code-action@"):
                assert "allowed_non_write_users" not in step["with"]
    action = config["jobs"]["claude"]["steps"][-1]
    assert action["with"]["assignee_trigger"] == "claude[bot]"


VISIBLE = "tests/test_wordpress_visible_elements.py"
INVENTORY = "test_every_visible_element_has_one_recorded_owner"


def mandatory_tests():
    spec = importlib.util.spec_from_file_location("check_required_tests", WORKFLOWS / "check-required-tests.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.MANDATORY_TESTS


def mandatory_cases():
    return [f"{name}[{case}]" if case else name
            for name, cases in mandatory_tests()[VISIBLE].items() for case in cases or [None]]


def default_gate(tmp_path, statuses, drop_policy_entry=False):
    """Run the gate exactly as CI does, without --policy, beside a possibly edited list."""
    shutil.copy2(WORKFLOWS / "check-required-tests.py", tmp_path)
    policy = json.loads((WORKFLOWS / "wordpress-required-tests.json").read_text())
    if drop_policy_entry:
        policy["required_modules"].remove(VISIBLE)
    (tmp_path / "wordpress-required-tests.json").write_text(json.dumps(policy))
    rows = [(Path(path).stem, "test_fixture", "passed") for path in policy["required_modules"] if path != VISIBLE]
    rows += [(Path(VISIBLE).stem, name, status) for name, status in statuses.items() if status]
    report = tmp_path / "report.xml"
    write_report(report, rows)
    return subprocess.run([sys.executable, str(tmp_path / "check-required-tests.py"), str(report)],
                          capture_output=True, text=True)


def visible_statuses(**changes):
    return {name: "passed" for name in mandatory_cases()} | changes


def test_gate_accepts_the_complete_visible_element_guard(tmp_path):
    result = default_gate(tmp_path, visible_statuses())
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("status,reason", [
    (None, "missing mandatory test"), ("skipped", "skipped"), ("failure", "failed"),
])
@pytest.mark.parametrize("drop_policy_entry", [False, True])
@pytest.mark.parametrize("name", [
    INVENTORY, "test_new_shortcode_fails_with_name_and_location", "test_side_effect_stops_the_check[wp_mail]",
])
def test_gate_requires_each_visible_element_test_by_name(tmp_path, name, status, reason, drop_policy_entry):
    result = default_gate(tmp_path, visible_statuses(**{name: status}), drop_policy_entry)
    assert result.returncode == 1, result.stdout
    assert any(reason in line and f"{VISIBLE}::{name}" in line for line in result.stdout.splitlines()), result.stdout


def test_gate_fails_when_guard_module_and_policy_entry_are_both_removed(tmp_path):
    result = default_gate(tmp_path, {}, drop_policy_entry=True)
    assert result.returncode == 1
    assert f"missing mandatory test: {VISIBLE}::{INVENTORY}" in result.stdout


def collected_cases(path):
    result = subprocess.run([sys.executable, "-B", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                             "--rootdir", str(path.parents[1]), str(path)], cwd=path.parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return [line.split("::", 1)[1] for line in result.stdout.splitlines() if "::" in line]


def test_gate_lists_every_case_that_pytest_collects():
    """The gate's list is written out on purpose: a list derived from the module
    would shrink together with it. This test keeps the two from drifting apart."""
    assert sorted(mandatory_cases()) == sorted(collected_cases(ROOT / VISIBLE))


def test_case_removed_from_a_parameter_list_is_missing_in_the_gate(tmp_path):
    shutil.copytree(ROOT / "tests/visible_elements", tmp_path / "tests/visible_elements",
                    ignore=shutil.ignore_patterns("__pycache__"))
    text = (ROOT / VISIBLE).read_text()
    shorter = text.replace('"month-13"]', "]").replace(', "2026-13-01"]', "]")
    assert shorter != text
    (tmp_path / VISIBLE).write_text(shorter)
    assert set(mandatory_cases()) - set(collected_cases(tmp_path / VISIBLE)) == {
        "test_exception_without_valid_date_fails[month-13]"}


def test_pull_request_checkout_contains_the_base_commit():
    """The guard compares its exception list with the first parent of the merge commit."""
    steps = workflow("validate-wordpress-pr.yml")["jobs"]["test-parts"]["steps"]
    assert int(steps[0]["with"]["fetch-depth"]) == 2


def test_ci_uses_the_gate_with_its_own_policy():
    """--policy replaces the list and the mandatory tests; it is for fixtures only."""
    for path in (WORKFLOWS / "validate-wordpress-pr.yml", ROOT / "wordpress/scripts/release-wordpress-preflight.sh"):
        text = path.read_text()
        assert "check-required-tests.py" in text
        assert "--policy" not in text
