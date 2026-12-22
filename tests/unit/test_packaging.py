"""Tests for the deployment manifest: Dockerfile, compose and dependencies.

These exist because of a specific failure. Moving ``alembic.ini`` into ``src/``
left ``COPY alembic.ini ./alembic.ini`` in the Dockerfile pointing at a path
that no longer existed, so ``docker build`` failed, so the build job failed, so
the deploy job never ran. Nothing in the test suite noticed, because nothing in
the test suite looked at the Dockerfile.

A unit test cannot run a Docker build, but it can assert that every path the
build copies is actually present, and that the environment the containers need
is actually passed to them. That covers the mistakes that are easy to make and
invisible until a deploy silently stops happening.
"""

import re
import tomllib
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO_ROOT / "docker" / "Dockerfile"
COMPOSE_PROD = REPO_ROOT / "docker" / "docker-compose.prod.yml"
PYPROJECT = REPO_ROOT / "pyproject.toml"
REQUIREMENTS = REPO_ROOT / "requirements.txt"
DEPLOY_SH = REPO_ROOT / "infra" / "aws" / "templates" / "deploy.sh"


def _pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))


def _compose_prod() -> dict:
    return yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))


# -- Dockerfile ------------------------------------------------------------


def test_every_path_the_dockerfile_copies_exists():
    """A COPY of a missing path fails the build and therefore the deploy."""
    text = DOCKERFILE.read_text(encoding="utf-8")

    missing = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("COPY "):
            continue
        if "--from=" in stripped:
            continue  # copied from an earlier build stage, not the repo

        # COPY <src>... <dest>; the final argument is the destination.
        parts = stripped.split()[1:]
        for source in parts[:-1]:
            if not (REPO_ROOT / source).exists():
                missing.append(source)

    assert missing == [], f"Dockerfile copies paths that do not exist: {missing}"


def test_the_image_includes_the_operator_interface():
    """The UI is served by this image; it has no build or image of its own."""
    text = DOCKERFILE.read_text(encoding="utf-8")

    assert "COPY src/ ./src/" in text
    assert (REPO_ROOT / "src" / "dashboard" / "frontend" / "index.html").is_file()


def test_alembic_config_lands_where_alembic_will_look_for_it():
    """script_location is resolved relative to the config file's directory.

    alembic.ini says ``script_location = alembic``, so the config has to end up
    beside the ``alembic/`` directory it names -- at the image root, not under
    src/ where it lives in the repo.
    """
    text = DOCKERFILE.read_text(encoding="utf-8")
    config = REPO_ROOT / "src" / "alembic.ini"

    assert config.is_file()
    assert "COPY src/alembic.ini ./alembic.ini" in text
    assert "COPY alembic/ ./alembic/" in text
    assert "script_location = alembic" in config.read_text(encoding="utf-8")


# -- dependencies ----------------------------------------------------------


def test_cryptography_is_declared_not_merely_transitive():
    """src/config/secrets.py imports it directly to encrypt every credential."""
    declared = _pyproject()["project"]["dependencies"]

    assert any(dep.startswith("cryptography") for dep in declared)
    assert "cryptography" in REQUIREMENTS.read_text(encoding="utf-8")


def test_docling_is_optional_rather_than_required():
    """It needs ~3 GB and the adapter runs guarded without it.

    As a hard dependency it was installed by every CI run and every image
    build, on a runner that had already exhausted its disk once.
    """
    project = _pyproject()["project"]

    assert not any(d.startswith("docling") for d in project["dependencies"])
    assert any(d.startswith("docling") for d in project["optional-dependencies"]["documents"])


def test_requirements_and_pyproject_agree_on_docling():
    body = "\n".join(
        line
        for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("#")
    )

    assert "docling" not in body


def _requirement_names() -> set[str]:
    names = set()
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(_base_name(line))
    return names


def _base_name(spec: str) -> str:
    for separator in (">=", "==", "[", ">", "<", "~", "!"):
        spec = spec.split(separator)[0]
    return spec.strip().lower().replace("_", "-")


def test_nothing_is_in_requirements_but_missing_from_pyproject():
    """CI installs with `pip install -e ".[dev]"`, which never reads requirements.txt.

    A package listed only in requirements.txt is therefore present on a
    developer machine and absent in CI. That is how `aiosqlite` -- the driver
    almost every unit test needs -- went missing in CI while the suite passed
    locally, and the resulting failure says nothing about the real cause.
    """
    declared = {_base_name(d) for d in _pyproject()["project"]["dependencies"]}
    optional = {
        _base_name(d)
        for group in _pyproject()["project"]["optional-dependencies"].values()
        for d in group
    }

    missing = sorted(_requirement_names() - declared - optional)

    assert missing == [], (
        f"declared in requirements.txt but not pyproject.toml: {missing}. "
        "CI installs from pyproject, so these would be absent there."
    )


# -- credential plumbing ---------------------------------------------------


def test_non_api_services_do_not_inherit_the_api_healthcheck():
    """The image's HEALTHCHECK curls the API's /health on port 8000.

    Only the api service serves that. Inherited by worker, scheduler and
    flower it can never pass, and three permanently "unhealthy" containers
    train everyone to ignore the column.
    """
    services = _compose_prod()["services"]

    for name in ("worker", "scheduler", "flower"):
        assert (
            "healthcheck" in services[name]
        ), f"{name} inherits the image healthcheck, which cannot pass there"


def test_the_worker_rereads_credentials_per_task():
    """Loading once at process start leaves a stale worker stale.

    A worker that booted before the tables existed, or before anything was
    entered, would otherwise never see a credential until someone restarted it.
    """
    source = (REPO_ROOT / "src" / "scheduler" / "celery_app.py").read_text(encoding="utf-8")

    assert "task_prerun" in source


def test_api_and_worker_both_receive_the_master_key():
    """Without it the API refuses credential writes and the worker cannot send.

    The worker is the process that dispatches outreach, so a Gmail credential
    entered in Settings has no effect on sending unless the worker can decrypt
    it too.
    """
    services = _compose_prod()["services"]

    for name in ("api", "worker"):
        env = services[name]["environment"]
        assert any(
            entry.startswith("SECRET_ENCRYPTION_KEY=") for entry in env
        ), f"{name} is missing SECRET_ENCRYPTION_KEY"


def test_the_master_key_is_not_defaulted_to_empty_in_production():
    """``${VAR:-}`` would start a stack where credential storage silently fails.

    Compose should fail on a missing value instead, which is a loud error an
    operator can act on.
    """
    services = _compose_prod()["services"]

    for name in ("api", "worker"):
        entry = next(
            e for e in services[name]["environment"] if e.startswith("SECRET_ENCRYPTION_KEY=")
        )
        assert ":-" not in entry, f"{name} defaults the master key to empty"


def test_the_deploy_script_writes_the_master_key_and_refuses_without_it():
    text = DEPLOY_SH.read_text(encoding="utf-8")

    assert "secret_encryption_key" in text
    assert "SECRET_ENCRYPTION_KEY=$SECRET_ENCRYPTION_KEY" in text
    # It must stop rather than deploy a stack where Settings cannot store
    # anything, and say how to fix it.
    assert "exit 1" in text
    assert "put-secret-value" in text


def test_the_worker_loads_credentials_on_startup():
    """The API does this in its lifespan; the worker has no lifespan."""
    source = (REPO_ROOT / "src" / "scheduler" / "celery_app.py").read_text(encoding="utf-8")

    assert "worker_process_init" in source
    assert "load_stored_credentials_sync" in source


# -- CI --------------------------------------------------------------------


def test_the_blocking_lint_gates_are_still_blocking():
    """mypy is advisory; the three that pass must not quietly become advisory."""
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["test"]["steps"]

    lint = next(s for s in steps if s.get("name") == "Run linting")
    assert lint.get("continue-on-error") is not True

    for tool in ("black --check", "isort --check-only", "ruff check"):
        assert tool in lint["run"]

    # mypy must not be in the blocking step.
    assert "mypy" not in lint["run"]


def test_deploy_only_runs_from_main():
    """A deploy from a feature branch would ship unreviewed code."""
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )

    condition = workflow["jobs"]["deploy"]["if"]
    assert "refs/heads/main" in condition
    assert "push" in condition


def test_integration_tests_create_their_own_schema():
    """CI starts an empty PostgreSQL on every run.

    The integration conftest used to assume the tables already existed, which
    was true only on a machine where someone had run the migrations by hand.
    Against a fresh database every test there failed on a missing relation.
    """
    conftest = (REPO_ROOT / "tests" / "integration" / "conftest.py").read_text(encoding="utf-8")

    assert "upgrade_database(DATABASE_URL)" in conftest
    assert 'scope="session"' in conftest


def test_the_test_job_runs_against_a_real_database():
    """Several guarantees (send-once, NUMERIC precision) only hold on Postgres."""
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    test_job = workflow["jobs"]["test"]

    assert "postgres" in test_job["services"]
    pytest_step = next(s for s in test_job["steps"] if "pytest" in str(s.get("run", "")))
    assert "DATABASE_URL" in pytest_step["env"]


def test_no_workflow_step_references_a_missing_dockerfile():
    workflow_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    for path in re.findall(r"-f\s+(\S+Dockerfile\S*)", workflow_text):
        assert (REPO_ROOT / path).is_file(), f"workflow references missing {path}"
