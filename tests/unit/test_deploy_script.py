"""The deploy script and the pipeline step that runs it, against stand-in commands."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "infra" / "aws" / "templates" / "deploy.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
REPO = "registry/app"

DOCKER = r"""#!/bin/bash
echo "docker $*" >> "$LOG"
case "$*" in
  *" up "*) exit "${UP:-0}" ;;
  *"--status restarting"*) echo -n "${RESTARTING:-}" ;;
  *"ps -q api"*) echo box ;;
  "inspect -f"*) echo "$LIVE" ;;
  "image inspect"*previous) [ -n "$KEPT" ] && echo "$KEPT" ;;
  "image inspect"*) echo new ;;
  "images -q"*) printf 'new\nold\nolder\n' ;;
esac
"""
CURL = '#!/bin/bash\nn=$(cat "$COUNT"); echo $((n+1)) > "$COUNT"\n[ "${HEALTH:$n:1}" = 1 ]\n'
AWS = """#!/bin/bash
echo "aws $*" >> "$LOG"
case "$*" in
  *DB*) echo '{"username":"u","password":"p","dbname":"d"}' ;;
  *APP*) echo '{"secret_key":"s","api_key":"a","secret_encryption_key":"k"}' ;;
  *send-command*) echo cmd-1 ;;
  *"--query Status"*) n=$(cat "$COUNT"); echo $((n+1)) > "$COUNT"; set -- $STATUSES; echo "${@:n+1:1}" ;;
esac
"""


@pytest.fixture
def run(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {
        "docker": DOCKER,
        "curl": CURL,
        "aws": AWS,
        "sleep": "#!/bin/bash\n",
    }.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    shutil.copy(SCRIPT, tmp_path / "deploy.sh")
    log = tmp_path / "log"

    def go(command, **env):
        log.write_text("")
        (tmp_path / "count").write_text("0")
        base = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "LOG": str(log),
            "COUNT": str(tmp_path / "count"),
            "AWS_REGION": "r",
            "DB_SECRET_ARN": "DB",
            "APP_SECRET_ARN": "APP",
            "ECR_REPOSITORY_URL": REPO,
            "IMAGE_TAG": "2",
            "HEALTH": "11",
            "LIVE": "old",
            "KEPT": "old",
        }
        done = subprocess.run(
            command, cwd=tmp_path, env=base | env, capture_output=True, text=True, timeout=60
        )
        return done, log.read_text()

    return go


DEPLOY = ["bash", "deploy.sh"]
KEEP = "docker tag old deeptech-outreach:previous"


def test_a_good_deploy_keeps_the_version_it_replaces(run, tmp_path):
    done, log = run(DEPLOY)
    assert done.returncode == 0, done.stderr
    assert f"ECR_IMAGE={REPO}:2" in (tmp_path / ".env").read_text()
    assert log.index(KEEP) < log.index(" up ")
    removed = re.findall(r"docker rmi (\S+)", log)
    assert removed == ["older"]
    assert "prune" not in log


@pytest.mark.parametrize("bad", [{"UP": "1"}, {"HEALTH": "10"}, {"RESTARTING": "box"}])
def test_a_deploy_that_does_not_come_up_fails_and_removes_nothing(run, bad):
    done, log = run(DEPLOY, **bad)
    assert done.returncode != 0
    assert "did not become healthy" in done.stderr
    assert "Deploy complete" not in done.stdout
    assert "rmi" not in log


def test_a_broken_version_never_replaces_the_one_kept(run):
    done, log = run(DEPLOY, HEALTH="01", LIVE="broken")
    assert done.returncode == 0, done.stderr
    assert "docker tag" not in log


def test_the_same_version_again_keeps_the_older_one(run):
    done, log = run(DEPLOY, LIVE="new")
    assert done.returncode == 0, done.stderr
    assert "docker tag" not in log


def test_rollback_starts_the_kept_version(run, tmp_path):
    (tmp_path / ".env").write_text(f"API_KEY=a\nECR_IMAGE={REPO}:2\n")
    done, log = run([*DEPLOY, "rollback"])
    assert done.returncode == 0, done.stderr
    assert (tmp_path / ".env").read_text() == "API_KEY=a\nECR_IMAGE=deeptech-outreach:previous\n"
    assert " up " in log and "pull" not in log and "aws" not in log


def test_rollback_without_a_kept_version_changes_nothing(run, tmp_path):
    (tmp_path / ".env").write_text("ECR_IMAGE=x\n")
    done, log = run([*DEPLOY, "rollback"], KEPT="")
    assert done.returncode != 0
    assert (tmp_path / ".env").read_text() == "ECR_IMAGE=x\n"
    assert " up " not in log


@pytest.mark.parametrize(
    "statuses,code",
    [
        ("Pending InProgress Success", 0),
        ("InProgress Failed", 1),
        ("TimedOut", 1),
        ("InProgress " * 120, 1),
    ],
)
def test_the_pipeline_reports_what_happened_on_the_server(run, statuses, code):
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["deploy"]["steps"]
    script = next(s["run"] for s in steps if "SSM" in s["name"])
    script = re.sub(r"\$\{\{.*?\}\}", "x", script)
    done, log = run(
        ["bash", "-e", "-c", script], STATUSES=statuses, INSTANCE_ID="i", IMAGE_URI=f"{REPO}:2"
    )
    assert done.returncode == code, done.stdout + done.stderr
    assert log.count("send-command") == 1


def test_the_first_boot_script_fits_in_user_data():
    """AWS refuses more than 16 KB, and Terraform puts all three files in it."""
    files = (
        ROOT / "infra/aws/templates/bootstrap.sh.tpl",
        SCRIPT,
        ROOT / "docker/docker-compose.prod.yml",
    )
    assert sum(f.stat().st_size for f in files) + 512 < 16384, json.dumps([str(f) for f in files])


def test_no_service_switches_its_health_check_off():
    """``up --wait`` fails on one that does, which failed the first real deploy."""
    compose = yaml.safe_load((ROOT / "docker/docker-compose.prod.yml").read_text())
    off = [n for n, s in compose["services"].items() if (s.get("healthcheck") or {}).get("disable")]
    assert off == []


@pytest.mark.parametrize("there,pushes", [("0", 0), ("1", 1)])
def test_an_image_is_pushed_once_under_its_commit(run, tmp_path, there, pushes):
    """Tags in the registry are immutable; pushing ``latest`` failed the second release."""
    docker = '#!/bin/bash\necho "docker $*" >> "$LOG"\n[ "$1" != manifest ] || exit "$MISSING"\n'
    (tmp_path / "bin" / "docker").write_text(docker)
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    script = next(s["run"] for s in steps if s.get("id") == "image")
    out = tmp_path / "output"
    done, log = run(
        ["bash", "-e", "-c", script],
        MISSING=there,
        ECR_REGISTRY="registry",
        ECR_REPOSITORY="app",
        IMAGE_TAG="abc",
        GITHUB_OUTPUT=str(out),
    )
    assert done.returncode == 0, done.stderr
    assert re.findall(r"docker push (\S+)", log) == ["registry/app:abc"] * pushes
    assert out.read_text() == "uri=registry/app:abc\n"
