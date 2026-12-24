"""The deploy script and the pipeline step that runs it, against stand-in commands."""

import gzip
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
    """AWS refuses more than 16 KB, and Terraform puts these files in it, compressed."""
    files = (
        *(ROOT / "infra/aws/templates").iterdir(),
        ROOT / "docker/docker-compose.prod.yml",
        ROOT / "docker/Caddyfile",
    )
    size = len(gzip.compress(b"".join(f.read_bytes() for f in files)))
    assert size + 1024 < 16384, json.dumps([str(f) for f in files])
    assert "base64gzip(templatefile(" in (ROOT / "infra/aws/ec2.tf").read_text()


def env_of(tmp_path):
    return dict(line.split("=", 1) for line in (tmp_path / ".env").read_text().splitlines())


def test_a_domain_turns_https_on_and_hides_port_8000(run, tmp_path):
    (tmp_path / "site.conf").write_text("APP_DOMAIN=app.example.com\nBACKUP_BUCKET=b\n")
    done, _ = run(DEPLOY)
    assert done.returncode == 0, done.stderr
    env = env_of(tmp_path)
    assert env["COMPOSE_PROFILES"] == "https" and env["API_BIND"] == "127.0.0.1"
    assert env["PUBLIC_BASE_URL"] == "https://app.example.com"

    (tmp_path / "site.conf").write_text("APP_DOMAIN=\n")
    done, log = run([*DEPLOY, "restart"])
    assert done.returncode == 0, done.stderr
    env = env_of(tmp_path)
    assert not {"COMPOSE_PROFILES", "API_BIND", "APP_DOMAIN", "FORWARDED_ALLOW_IPS"} & set(env)
    assert env["PUBLIC_BASE_URL"] == "" and env["API_KEY"] == "a"
    assert "rm -sf caddy" in log and "aws" not in log


def test_without_a_domain_nothing_changes(run, tmp_path):
    run(DEPLOY)
    assert not {"COMPOSE_PROFILES", "API_BIND"} & set(env_of(tmp_path))
    services = yaml.safe_load((ROOT / "docker/docker-compose.prod.yml").read_text())["services"]
    assert services["caddy"]["profiles"] == ["https"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_backup_comes_before_the_change_and_stops_it_if_it_fails(run, tmp_path, fails):
    (tmp_path / "backup.sh").write_text(
        f'#!/bin/bash\necho "backup $*" >> "$LOG"\nexit {int(fails)}\n'
    )
    (tmp_path / "backup.sh").chmod(0o755)
    docker = tmp_path / "bin" / "docker"
    docker.write_text(
        docker.read_text().replace('"$*" in\n', '"$*" in\n  *"running db"*) echo box ;;\n')
    )
    done, log = run(DEPLOY)
    assert (done.returncode != 0) is fails
    assert "backup local" in log
    if fails:
        assert " up " not in log
    else:
        assert log.index("backup local") < log.index(" up ")


@pytest.mark.parametrize(
    "bad",
    [
        {"COMMIT": "main"},
        {"APP_DOMAIN": "https://app.example.com"},
        {"APP_DOMAIN": "a.com; reboot"},
        {"BACKUP_BUCKET": "s3://x"},
    ],
)
def test_the_installer_refuses_bad_values(tmp_path, bad):
    base = {"PATH": os.environ["PATH"], "DIR": str(tmp_path), "COMMIT": "a" * 40}
    done = subprocess.run(
        ["bash", str(ROOT / "infra/aws/install.sh")], env=base | bad, capture_output=True, text=True
    )
    assert done.returncode == 1 and "ERROR" in done.stderr
    assert list(tmp_path.iterdir()) == []


def test_the_server_may_add_backups_but_not_read_or_delete_them():
    class Loader(yaml.SafeLoader):
        pass

    Loader.add_multi_constructor(
        "!", lambda load, tag, node: getattr(load, f"construct_{node.id}")(node)
    )
    stack = yaml.load((ROOT / "infra/aws/https-and-backups.yaml").read_text(), Loader)["Resources"]
    (allowed,) = stack["AddBackups"]["Properties"]["PolicyDocument"]["Statement"]
    assert allowed["Action"] == ["s3:PutObject", "s3:AbortMultipartUpload"]
    assert stack["Backups"]["DeletionPolicy"] == "Retain"
    assert all(stack["Backups"]["Properties"]["PublicAccessBlockConfiguration"].values())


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
