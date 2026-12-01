#!/usr/bin/env python3
# tests/test_artifact_root_paths.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Every tool finds its data under ARTIFACT_ROOT the same way.

A directory's own variable wins. Otherwise the ARTIFACT_ROOT location is used
when it exists, then the pre-ARTIFACT_ROOT location when that exists, and the
ARTIFACT_ROOT location again when neither does. ARTIFACT_ROOT defaults to
/work/dib7. The playbooks (group_vars/all/main.yml), the bin/ Python tools,
and bin/edit-vault.sh must agree.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
VENV_BIN = Path(os.environ.get("DIB7_VENV_BIN", Path.home() / ".dib7/bin"))
sys.path.insert(0, str(ROOT / "bin"))

import reconcile_catalog_common as common  # noqa: E402

LEGACY_BUILD_DIR = Path("/work/dib-builds")
OVERRIDES = {"DIB7_VAULT_DIR": "/elsewhere/vaults",
             "DIB7_CATALOG_DIR": "/elsewhere/catalogs",
             "DIB7_BUILD_DIR": "/elsewhere/builds"}

def populate(root):
    """Create every directory and the catalog under an artifact root."""
    for sub in ("vaults", "builds", "catalogs"):
        (root / sub).mkdir(parents=True)
    (root / "catalogs/image-catalog.json").write_text("{}")

def python_paths(env):
    with mock.patch.dict(os.environ, env, clear=True):
        return {"vault_dir": common.default_vault_dir(),
                "image_catalog_path": common.default_catalog_path()}

def legacy_expected(root):
    """What an empty artifact root falls back to on this checkout."""
    vaults = ROOT / "vaults"
    catalog = ROOT / "catalogs/image-catalog.json"
    return {"vault_dir": vaults if any(path.is_file() for path in vaults.glob("*.yml")) else root / "vaults",
            "image_catalog_path": catalog if catalog.is_file()
            else root / "catalogs/image-catalog.json",
            "build_dir": LEGACY_BUILD_DIR if LEGACY_BUILD_DIR.is_dir() else root / "builds"}

class PythonPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_default_root(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(common.artifact_root(), Path("/work/dib7"))

    def test_existing_artifact_root_locations_win(self):
        populate(self.root)
        self.assertEqual(python_paths({"ARTIFACT_ROOT": str(self.root)}), {
            "vault_dir": self.root / "vaults",
            "image_catalog_path": self.root / "catalogs/image-catalog.json"})

    def test_missing_artifact_root_locations_fall_back(self):
        expected = legacy_expected(self.root)
        expected.pop("build_dir")
        self.assertEqual(python_paths({"ARTIFACT_ROOT": str(self.root)}), expected)

    def test_catalog_falls_back_per_file(self):
        # An empty catalogs/ under the root is not a catalog to switch to.
        (self.root / "catalogs").mkdir()
        catalog = python_paths({"ARTIFACT_ROOT": str(self.root)})["image_catalog_path"]
        self.assertEqual(catalog, legacy_expected(self.root)["image_catalog_path"])

    def test_own_variable_wins(self):
        populate(self.root)
        self.assertEqual(python_paths({"ARTIFACT_ROOT": str(self.root), **OVERRIDES}), {
            "vault_dir": Path("/elsewhere/vaults"),
            "image_catalog_path": Path("/elsewhere/catalogs/image-catalog.json")})

PLAYBOOK = """
- hosts: {host}
  gather_facts: false
  tasks:
    - ansible.builtin.copy:
        dest: {out}
        content: "{{{{ {{'artifact_root': artifact_root, 'vault_dir': vault_dir,
                     'image_catalog_path': image_catalog_path,
                     'build_dir': build_dir}} | to_json }}}}"
        mode: "0600"
"""

def first_inventory_host():
    def walk(group):
        for host in (group.get("hosts") or {}):
            return host
        for child in (group.get("children") or {}).values():
            found = walk(child or {})
            if found:
                return found
        return None
    return walk(yaml.safe_load((ROOT / "hosts.yml").read_text())["all"])

@unittest.skipUnless((VENV_BIN / "ansible-playbook").is_file(), "requires project Ansible venv")
class PlaybookPathTests(unittest.TestCase):
    """group_vars/all/main.yml resolves what the Python tools resolve."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.root = self.tmp / "root"
        self.root.mkdir()

    def resolve(self, env, extra_vars=(), inventory=None):
        out = self.tmp / "paths.json"
        playbook = self.tmp / "paths.yml"
        playbook.write_text(PLAYBOOK.format(host=first_inventory_host(), out=out))
        args = [str(VENV_BIN / "ansible-playbook"), str(playbook)]
        if inventory is not None:
            args += ["-i", str(inventory)]
        for value in extra_vars:
            args += ["-e", value]
        base = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        result = subprocess.run(args, cwd=ROOT, env={**base, **env}, capture_output=True,
                                text=True, check=False, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return {k: Path(v) for k, v in json.loads(out.read_text()).items()}

    def assert_matches_python(self, env, expected_build_dir):
        paths = self.resolve(env)
        self.assertEqual(paths.pop("build_dir"), expected_build_dir)
        self.assertEqual(paths.pop("artifact_root"),
                         Path(env.get("ARTIFACT_ROOT", "/work/dib7")))
        self.assertEqual(paths, python_paths(env))

    def test_existing_artifact_root_matches_python_tools(self):
        populate(self.root)
        self.assert_matches_python({"ARTIFACT_ROOT": str(self.root)}, self.root / "builds")

    def test_fallback_matches_python_tools(self):
        self.assert_matches_python({"ARTIFACT_ROOT": str(self.root)},
                                   legacy_expected(self.root)["build_dir"])

    def test_legacy_placeholder_does_not_select_checkout_for_new_vaults(self):
        checkout = self.tmp / "checkout"
        legacy_vaults = checkout / "vaults"
        legacy_vaults.mkdir(parents=True)
        (legacy_vaults / ".gitignore").touch()
        (legacy_vaults / "not-a-vault.yml").mkdir()
        inventory = checkout / "hosts.yml"
        shutil.copyfile(ROOT / "hosts.yml", inventory)
        (checkout / "group_vars").symlink_to(ROOT / "group_vars", target_is_directory=True)
        checkout_bin = checkout / "bin"
        checkout_bin.mkdir()
        shutil.copy2(ROOT / "bin/edit-vault.sh", checkout_bin)
        helper = checkout_bin / "aws-vault.sh"
        helper.symlink_to("edit-vault.sh")
        env = {"ARTIFACT_ROOT": str(self.root)}
        for has_legacy in (False, True):
            with self.subTest(has_legacy=has_legacy):
                if has_legacy:
                    (legacy_vaults / "gcp.yml").write_text("old vault")
                expected = legacy_vaults if has_legacy else self.root / "vaults"
                self.assertEqual(self.resolve(env, inventory=inventory)["vault_dir"], expected)
                with mock.patch.object(common, "REPO_ROOT", checkout):
                    self.assertEqual(python_paths(env)["vault_dir"], expected)
                self.assertEqual(VaultHelperPathTests.vault_used(env, helper), expected / "aws.yml")
                if not has_legacy:
                    expected.rmdir()

    def test_own_variable_matches_python_tools(self):
        populate(self.root)
        self.assert_matches_python({"ARTIFACT_ROOT": str(self.root), **OVERRIDES},
                                   Path("/elsewhere/builds"))

    def test_tilde_is_not_expanded_by_any_resolver(self):
        # Ansible and edit-vault.sh take the values literally, so Python must too.
        overrides = {"DIB7_VAULT_DIR": "~/vaults", "DIB7_CATALOG_DIR": "~/catalogs",
                     "DIB7_BUILD_DIR": "~/builds"}
        self.assert_matches_python({"ARTIFACT_ROOT": "~/dib7", **overrides}, Path("~/builds"))
        self.assertEqual(python_paths({"ARTIFACT_ROOT": "~/dib7"})["vault_dir"].parts[0], "~")
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp).resolve()
            self.assertEqual(VaultHelperPathTests.vault_used({"DIB7_VAULT_DIR": "~/vaults"}, cwd=cwd),
                             cwd / "~/vaults/aws.yml")

    def test_extra_var_moves_every_directory(self):
        populate(self.root)
        paths = self.resolve({"ARTIFACT_ROOT": "/nonexistent"},
                             [f"artifact_root={self.root}"])
        self.assertEqual(paths, {
            "artifact_root": self.root, "vault_dir": self.root / "vaults",
            "image_catalog_path": self.root / "catalogs/image-catalog.json",
            "build_dir": self.root / "builds"})

class VaultHelperPathTests(unittest.TestCase):
    """edit-vault.sh opens the same vault the Python tools read."""

    @staticmethod
    def vault_used(env, helper=ROOT / "bin/aws-vault.sh", cwd=None):
        # The helper creates the vault's directory, so never run it from the
        # repo: a relative or literal-tilde path would land in the checkout.
        with tempfile.TemporaryDirectory() as tmp:
            cwd = cwd or tmp
            stub_bin = Path(tmp, "bin")
            stub_bin.mkdir()
            record = Path(tmp, "argv")
            stub = stub_bin / "ansible-vault"
            stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {record}\n')
            stub.chmod(0o755)
            run_env = {"PATH": "/usr/bin:/bin", "HOME": tmp,
                       "DIB7_VENV_BIN": str(stub_bin), **env}
            subprocess.run([str(helper)], env=run_env, cwd=cwd,
                           stdin=subprocess.DEVNULL, capture_output=True,
                           check=False, timeout=60)
            argv = record.read_text().split("\n") if record.exists() else []
            return next((Path(a) for a in argv if a.endswith("aws.yml")), None)

    def test_vault_helper_matches_python_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "root")
            root.mkdir()
            cases = {"fallback": {"ARTIFACT_ROOT": str(root)},
                     "override": {"ARTIFACT_ROOT": str(root),
                                  "DIB7_VAULT_DIR": str(Path(tmp, "other"))}}
            for name, env in cases.items():
                with self.subTest(name):
                    expected = python_paths(env)["vault_dir"] / "aws.yml"
                    self.assertEqual(self.vault_used(env), expected)
            (root / "vaults").mkdir(exist_ok=True)
            env = {"ARTIFACT_ROOT": str(root)}
            self.assertEqual(self.vault_used(env), root / "vaults/aws.yml")

class VaultHelperBehaviorTests(unittest.TestCase):
    """edit-vault.sh behaviors shared with migrate-v2v's copy."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        stub_bin = self.tmp / "bin"
        stub_bin.mkdir()
        self.calls = self.tmp / "calls"
        stub = stub_bin / "ansible-vault"
        # One line per call: the action and the vault path (its last argument).
        stub.write_text('#!/bin/sh\nfor last; do :; done\n'
                        f'printf "%s %s\\n" "$1" "$last" >> {self.calls}\n')
        stub.chmod(0o755)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp),
                    "DIB7_VENV_BIN": str(stub_bin)}

    def run_helper(self, cwd=None, **env):
        result = subprocess.run([str(ROOT / "bin/aws-vault.sh")], env={**self.env, **env},
                                cwd=cwd or self.tmp, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, check=False, timeout=60)
        calls = self.calls.read_text().splitlines() if self.calls.exists() else []
        return result, calls

    def test_empty_vault_is_encrypted_then_edited(self):
        vault = self.tmp / "aws.yml"
        vault.touch()
        _, calls = self.run_helper(VAULT=str(vault))
        self.assertEqual(calls, [f"encrypt {vault}", f"edit {vault}"])

    def test_missing_vault_is_created(self):
        vault = self.tmp / "new/aws.yml"
        _, calls = self.run_helper(VAULT=str(vault))
        self.assertEqual(calls, [f"create {vault}"])
        self.assertTrue(vault.parent.is_dir())

    def test_relative_vault_is_relative_to_current_directory(self):
        _, calls = self.run_helper(cwd=self.tmp, VAULT="sub/aws.yml")
        self.assertEqual(calls, [f"create {self.tmp / 'sub/aws.yml'}"])

    def test_unusable_password_file_warns(self):
        result, _ = self.run_helper(VAULT=str(self.tmp / "aws.yml"),
                                    VAULT_PASSWORD_FILE=str(self.tmp / "missing"))
        self.assertIn("VAULT_PASSWORD_FILE", result.stderr)

if __name__ == "__main__":
    unittest.main()
