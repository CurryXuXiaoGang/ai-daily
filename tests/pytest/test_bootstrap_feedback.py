"""Lightsail bootstrap 测试：只测语法与 --dry-run，绝不真正改动系统"""

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "bootstrap-feedback.sh"


def _dry_run(**env):
    base = {
        "PATH": os.environ["PATH"],
        "APP_USER": "aidaily-test-nouser",
        "APP_DIR": "/tmp/aidaily-bootstrap-test-should-not-exist",
    }
    return subprocess.run(
        ["bash", str(SCRIPT), "--dry-run"],
        capture_output=True,
        text=True,
        env={**base, **env},
        timeout=30,
    )


def test_script_has_valid_bash_syntax():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_dry_run_prints_every_step_and_changes_nothing(tmp_path):
    app_dir = tmp_path / "app"
    result = _dry_run(APP_DIR=str(app_dir))
    assert result.returncode == 0, result.stderr
    for fragment in [
        "useradd",
        "git clone",
        "pull_config.py",
        "_gen_units.py",
        "--only-feedback",
        "systemctl enable dnews-feedback.service dnews-feedback-sync.timer",
        "systemctl restart dnews-feedback.service",
    ]:
        assert fragment in result.stdout, fragment
    assert not app_dir.exists()


def test_dry_run_honours_overrides():
    result = _dry_run(
        APP_USER="someone-else-nouser",
        CONFIG_SECRET="x/config",
        ENV_SECRET="x/env",
        AWS_DEFAULT_REGION="eu-west-1",
    )
    assert "someone-else-nouser" in result.stdout
    assert "x/config" in result.stdout and "x/env" in result.stdout
    assert "eu-west-1" in result.stdout


def test_script_never_touches_other_services_or_the_network():
    text = SCRIPT.read_text()
    forbidden = [
        "ufw", "iptables", "nftables", "openvpn", "wireguard", "wg-quick", "sshd",
        "netplan", "resolv.conf", "systemctl stop", "systemctl disable",
        "systemctl mask", "apt-get remove", "apt-get purge", "reboot", "shutdown",
    ]
    assert [word for word in forbidden if word in text] == []
