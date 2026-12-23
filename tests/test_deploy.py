"""The server scripts (docs/deploy.md): launch.sh refuses to start until the settings only a person can give are in
.env, and the pieces agree on where things are."""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL = {"PORTAL_DOMAIN": "entrylib.org", "POSTGRES_PASSWORD": "a" * 64, "OPENALEX_API_KEY": "k",
        "ORCID_CLIENT_ID": "APP-X", "ORCID_CLIENT_SECRET": "s", "PORTAL_REGISTRY_MODE": "github", "GITHUB_APP_ID": "1"}


def launch(tmp_path, env):
    (tmp_path / "deploy").mkdir(exist_ok=True)
    shutil.copy(ROOT / "deploy" / "launch.sh", tmp_path / "deploy" / "launch.sh")
    (tmp_path / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    return subprocess.run(["bash", str(tmp_path / "deploy" / "launch.sh")], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin"})


def test_launch_refuses_missing_settings(tmp_path):
    out = launch(tmp_path, {**FULL, "ORCID_CLIENT_SECRET": "", "GITHUB_APP_ID": "",
                            "GITHUB_APP_PRIVATE_KEY_PATH": str(tmp_path / "nope.pem")})
    assert out.returncode == 1
    assert "ORCID_CLIENT_SECRET" in out.stderr and "GITHUB_APP_ID" in out.stderr and "GitHub App key" in out.stderr
    assert "PORTAL_DOMAIN" not in out.stderr


def test_launch_refuses_the_example_password(tmp_path):
    key = tmp_path / "github-app.pem"
    key.write_text("-----BEGIN RSA PRIVATE KEY-----\n")
    key.chmod(0o600)
    out = launch(tmp_path, {**FULL, "POSTGRES_PASSWORD": "change-me", "GITHUB_APP_PRIVATE_KEY_PATH": str(key)})
    assert out.returncode == 1 and "example value" in out.stderr and "GitHub App key" not in out.stderr
    assert key.stat().st_mode & 0o777 == 0o644          # readable by the app's user in its container


def test_the_pieces_agree():
    setup = (ROOT / "deploy" / "server-setup.sh").read_text()
    init = (ROOT / "deploy" / "cloud-init.yaml").read_text()
    assert init.startswith("#cloud-config\n")
    assert "git clone -q https://github.com/entrylib/portal /opt/entrylib/portal" in init
    assert "bash /opt/entrylib/portal/deploy/server-setup.sh" in init and 'PORTAL="$ROOT/portal"' in setup
    compose = (ROOT / "compose.yaml").read_text()
    for name in ("POSTGRES_PASSWORD", "OPENALEX_API_KEY", "ORCID_CLIENT_ID", "ORCID_CLIENT_SECRET", "GITHUB_APP_ID",
                 "GITHUB_APP_PRIVATE_KEY_PATH", "PORTAL_DOMAIN", "PORTAL_REGISTRY_MODE", "ORCID_BASE"):
        assert f"{name}=" in setup and name in compose, name


def test_the_app_is_given_every_secret_it_reads():
    """A setting the app reads from the environment reaches it only if compose passes it by name: a key put in .env
    and not listed in compose.yaml is never seen (the conversion route stayed off)."""
    compose = (ROOT / "compose.yaml").read_text()
    for name in ("ORCID_CLIENT_SECRET", "PORTAL_CONVERSION_KEY"):
        assert f"{name}: ${{{name}:-}}" in compose, name
        assert f"{name}=" in (ROOT / ".env.example").read_text(), name


def test_start_updates_the_rubric_from_pypi():
    # a release has a new version number, so --upgrade installs it, as for claimset
    line = next(x for x in (ROOT / "deploy" / "start.sh").read_text().splitlines()
                if "pip install" in x and "entrylib-rubric" in x)
    assert "--upgrade" in line and "git+" not in line


def test_an_update_rebuilds_the_portal_without_its_dependencies():
    """The dependencies are installed from a file that holds only them (read from pyproject.toml in a stage of its
    own), before the code is copied: a change to the code or to the version number reuses that layer."""
    lines = (ROOT / "Dockerfile").read_text().splitlines()
    deps = next(i for i, x in enumerate(lines) if x.startswith("RUN pip install -r /tmp/requirements.txt"))
    code = next(i for i, x in enumerate(lines) if x.startswith("COPY src "))
    assert deps < code
    assert "RUN pip install --no-deps ." in lines[code + 1:]
    assert "FROM python:3.12-slim AS deps" in lines


def test_an_update_removes_the_images_it_replaces_and_bounds_the_build_cache():
    launch_sh = (ROOT / "deploy" / "launch.sh").read_text()
    build = launch_sh.index("docker compose up -d --build")
    assert launch_sh.index("docker image prune -f") > build
    assert launch_sh.index("docker builder prune -f --max-used-space 10GB") > build   # recent cache kept, not all of it
    assert "system prune" not in launch_sh and "builder prune -af" not in launch_sh


def test_the_classifier_installs_cpu_only_pytorch_and_one_copy_of_the_weights(monkeypatch):
    """The classifier runs on CPU: PyTorch comes from its CPU-only index before the requirements (from PyPI it is the
    CUDA build, several GB larger), and the model is fetched without other frameworks' weights or a second copy."""
    import importlib
    import sys
    import types
    lines = (ROOT / "classifier" / "Dockerfile").read_text().splitlines()
    cpu = next(i for i, x in enumerate(lines) if "download.pytorch.org/whl/cpu" in x and "pip install" in x)
    reqs = next(i for i, x in enumerate(lines) if "pip install -r requirements.txt" in x)
    assert cpu <= reqs
    hub = types.ModuleType("huggingface_hub")
    hub.HfApi, hub.snapshot_download = object, None
    labels = types.ModuleType("labels")
    labels.build_table = None
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "labels", labels)
    monkeypatch.syspath_prepend(str(ROOT / "classifier"))
    download = importlib.import_module("download")
    both = ["config.json", "model.safetensors", "pytorch_model.bin", "tf_model.h5", "vocab.txt"]
    assert "*.bin" in download.ignored(both) and "*.h5" in download.ignored(both)
    assert "*.bin" not in download.ignored(["config.json", "pytorch_model.bin", "tf_model.h5"])   # the only copy
