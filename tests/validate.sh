#!/bin/bash
# tests/validate.sh
# vim: set tabstop=4 shiftwidth=4 expandtab:

# Without set -e every check below could fail, be ignored, and the script would
# still print "Validation passed." and exit 0 -- which is exactly how this
# suite behaved until it was fixed. Do not remove.
set -euo pipefail

repo_dir="$(CDPATH= builtin cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." > /dev/null && builtin pwd -P)"
cd "$repo_dir"

# CLAUDE.md mandates the patched venv at ~/.dib7/bin/ansible-playbook, not
# whatever ansible-playbook happens to be first on PATH.
venv_bin="${DIB7_VENV_BIN:-$HOME/.dib7/bin}"
ansible_playbook="$venv_bin/ansible-playbook"
python_bin="$venv_bin/python3"

failures=0

fail()
{
    echo "FAIL: $*" >&2
    failures=$((failures + 1))
}

echo "== environment =="
venv_root="${venv_bin%/bin}"
if [ -x "$ansible_playbook" ] && [ -x "$python_bin" ] &&
   "$ansible_playbook" --version 2>/dev/null | grep -q "ansible python module location = $venv_root/"; then
    echo "  ok   venv entry points"
else
    fail "missing venv entry point(s) under $venv_bin"
fi
# An OS upgrade can replace the Python under an existing venv, which hides every
# package installed for the old version.
if "$python_bin" - "$venv_root/pyvenv.cfg" << 'PYTHON'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
created = re.search(r"^version(?:_info)? = (\d+\.\d+)", text, flags=re.MULTILINE)
running = "%d.%d" % sys.version_info[:2]
if created and created.group(1) != running:
    raise SystemExit(f"created for Python {created.group(1)}, now runs {running}")
PYTHON
then
    echo "  ok   venv Python version"
else
    fail "recreate $venv_root; see doc/python3-virtualenv.md"
fi

echo "== collection versions =="
ansible_galaxy="$venv_bin/ansible-galaxy"
if "$python_bin" - "$ansible_galaxy" << 'PYTHON'
import json
import re
import subprocess
import sys
from pathlib import Path
import yaml

# Each pin is a commit; the comment after it gives the collection and version.
text = Path("requirements.yml").read_text(encoding="utf-8")
entries = yaml.safe_load(text)["collections"]
pins = re.findall(r"^    version: [0-9a-f]{40} # (\S+) (\S+)$", text, flags=re.MULTILINE)
if len(pins) != len(entries) or any(entry.get("type") != "git" for entry in entries):
    raise SystemExit("requirements.yml: every collection needs type: git and "
                     "'version: <40-digit commit> # <collection> <version>'")
installed = json.loads(subprocess.check_output(
    [sys.argv[1], "collection", "list", "--format", "json"],
    text=True,
    stderr=subprocess.DEVNULL,
))
versions = {}
for location in installed.values():
    for name, metadata in location.items():
        versions[name] = metadata.get("version")
missing = []
for name, expected in pins:
    actual = versions.get(name)
    if actual != expected:
        missing.append(f"{name}: expected {expected}, found {actual or 'missing'}")
if missing:
    raise SystemExit("; ".join(missing))
PYTHON
then
    echo "  ok   pinned Ansible collections"
else
    fail "installed Ansible collections do not match requirements.yml"
fi

echo "== Fedora DIB compatibility =="
site_packages="$($python_bin -c 'import site; print(site.getsitepackages()[0])')"
fedora_element="$site_packages/diskimage_builder/elements/fedora/root.d/10-fedora-cloud-image"
if [ -f "$fedora_element" ] && grep -q 'Fedora-Cloud-Base-Generic' "$fedora_element"; then
    echo "  ok   Fedora Generic-image naming is supported"
else
    dib_version="$($python_bin -c 'from importlib.metadata import version; print(version("diskimage-builder"))' 2>/dev/null || echo unknown)"
    fail "diskimage-builder $dib_version lacks Fedora Generic-image support; apply patches/diskimage-builder-fedora-generic-image.patch or upgrade to a release that includes it"
fi

echo "== CentOS Stream 10 DIB compatibility =="
centos_element="$site_packages/diskimage_builder/elements/centos/root.d/10-centos-cloud-image"
if [ -f "$centos_element" ] && grep -qF 'CentOS-Stream-${DIB_FLAVOR}-10-' "$centos_element"; then
    echo "  ok   CentOS Stream 10 GenericCloud-image naming is supported"
else
    dib_version="$($python_bin -c 'from importlib.metadata import version; print(version("diskimage-builder"))' 2>/dev/null || echo unknown)"
    fail "diskimage-builder $dib_version lacks CentOS Stream 10 GenericCloud-image support; apply patches/diskimage-builder-centos10-generic-image.patch or upgrade to a release that includes it"
fi

echo "== ansible playbook syntax =="
task_files="playbooks/common-setup.yml playbooks/publish-image-catalog.yml playbooks/verify-stamp.yml $(echo playbooks/tasks/*.yml)"
for playbook in playbooks/*.yml ; do
    # Tasks files are checked separately below.
    case " $task_files " in
        *" $playbook "*) continue ;;
    esac
    if "$ansible_playbook" -i hosts.yml "$playbook" --syntax-check > /dev/null ; then
        echo "  ok   $playbook"
    else
        fail "$playbook failed --syntax-check"
    fi
done

# --syntax-check does not follow include_tasks, so a tasks file is never parsed
# as tasks through its callers. Wrap each one in a static import_tasks play.
wrapper_dir="$(mktemp -d)"
trap 'rm -rf "$wrapper_dir" bin/__pycache__ tests/__pycache__' EXIT
for task_file in $task_files ; do
    cat > "$wrapper_dir/wrapper.yml" << EOF
- hosts: localhost
  gather_facts: false
  tasks:
    - ansible.builtin.import_tasks: $repo_dir/$task_file
EOF
    if "$ansible_playbook" -i hosts.yml "$wrapper_dir/wrapper.yml" --syntax-check > /dev/null ; then
        echo "  ok   $task_file (tasks)"
    else
        fail "$task_file failed --syntax-check as a tasks file"
    fi
done

echo "== include_tasks targets =="
# A mistyped include path passes --syntax-check and only fails mid-pipeline.
include_targets="$(grep -hoE '^[[:space:]]*(ansible\.builtin\.)?include_tasks:[[:space:]]*[^[:space:]]+' playbooks/*.yml playbooks/tasks/*.yml |
    sed -E 's/.*include_tasks:[[:space:]]*//' | sort -u)"
for target in $include_targets ; do
    if [ -f "playbooks/$target" ] ; then
        echo "  ok   playbooks/$target"
    else
        fail "include_tasks target playbooks/$target does not exist"
    fi
done

echo "== shell syntax =="
# bin/ and tests/ (plus local/ where it exists) and every element hook.
while IFS= read -r script ; do
    if bash -n "$script" ; then
        echo "  ok   $script"
    else
        fail "$script failed bash -n"
    fi
done < <(
    find bin tests local -type f -name '*.sh' 2> /dev/null
    find elements -type f \( \
        -path '*/pre-install.d/*' -o \
        -path '*/install.d/*' -o \
        -path '*/post-install.d/*' -o \
        -path '*/finalise.d/*' -o \
        -path '*/root.d/*' -o \
        -path '*/environment.d/*' -o \
        -path '*/extra-data.d/*' -o \
        -path '*/post-root.d/*' -o \
        -path '*/pre-finalise.d/*' -o \
        -path '*/block-device.d/*' -o \
        -path '*/cleanup.d/*' \
        \) 2> /dev/null
)

echo "== vault schema =="
# Optional: decrypt the vsphere/openstack vaults and check the multi-vcenter /
# multi-project schema. Skipped silently when the vault password is missing so
# the gate still runs on machines without credentials.
vault_pass="${VAULT_PASSWORD_FILE:-$HOME/.dib-vault-pass}"
if [ -s "$vault_pass" ] && [ -x "$venv_bin/ansible-vault" ] ; then
    if "$python_bin" - "$vault_pass" << 'PYTHON' ; then
import json
import os
import subprocess
import sys

import yaml

passfile = sys.argv[1]
sys.dont_write_bytecode = True
sys.path.insert(0, "bin")
from reconcile_catalog_common import default_vault_path  # noqa: E402

def load(vault):
    vault_bin = os.environ.get("DIB7_VENV_BIN", os.path.expanduser("~/.dib7/bin"))
    out = subprocess.run(
        [os.path.join(vault_bin, "ansible-vault"),
         "decrypt", "--vault-password-file", passfile, "-"],
        input=open(vault, encoding="utf-8").read(),
        capture_output=True, text=True, check=True,
    ).stdout
    return yaml.safe_load(out)

vsphere = load(default_vault_path("vsphere.yml"))
legacy_ok = all(str(vsphere.get(key) or "").strip()
                for key in ("vcenter_hostname", "vcenter_username", "vcenter_password"))
projects = vsphere.get("vsphere_projects") or {}
if not legacy_ok and not projects:
    raise SystemExit("vsphere.yml: neither the legacy flat vcenter_* "
                     "credentials nor vsphere_projects entries found")
for name, entry in projects.items():
    for key in ("vcenter_hostname", "vcenter_username", "vcenter_password"):
        if not str(entry.get(key) or "").strip():
            raise SystemExit(f"vsphere.yml: vsphere_projects[{name!r}] {key} missing or empty")

ostack = load(default_vault_path("openstack.yml"))
projects = ostack.get("openstack_projects") or {}
legacy = ostack.get("openstack_auth") or {}
if not projects and not legacy:
    raise SystemExit("openstack.yml: neither openstack_projects nor openstack_auth found")
for name, entry in projects.items():
    for key in ("auth_url", "username", "password", "project_name"):
        if not str(entry.get(key) or "").strip():
            raise SystemExit(f"openstack.yml: openstack_projects[{name!r}] {key} missing or empty")
    if str(entry.get("project_name")) != str(name):
        raise SystemExit(f"openstack.yml: openstack_projects[{name!r}] project_name disagrees with its key")

aws = load(default_vault_path("aws.yml"))
aws_projects = aws.get("aws_projects") or {}
aws_entries = aws_projects.items() if aws_projects else (["legacy", aws],) if aws.get("aws_region") else []
if not aws_entries:
    raise SystemExit("aws.yml: neither aws_projects nor legacy aws_region found")
for name, entry in aws_entries:
    for key in ("aws_region", "s3_bucket", "vmimport_role_name"):
        if not str(entry.get(key) or "").strip():
            raise SystemExit(f"aws.yml: aws_projects[{name!r}] {key} missing or empty")
    account = entry.get("aws_account_id", entry.get("account_id"))
    if account is not None and not str(account).strip():
        raise SystemExit(f"aws.yml: aws_projects[{name!r}] account ID is empty")

gcp = load(default_vault_path("gcp.yml"))
gcp_projects = gcp.get("gcp_projects") or {}
gcp_entries = gcp_projects.items() if gcp_projects else (["legacy", gcp],) if gcp.get("gcp_project") else []
if not gcp_entries:
    raise SystemExit("gcp.yml: neither gcp_projects nor legacy gcp_project found")
for name, entry in gcp_entries:
    # gcp_import_location is optional: group_vars supplies the default.
    for key in ("gcp_project", "gcs_bucket", "service_account_key"):
        if not str(entry.get(key) or "").strip():
            raise SystemExit(f"gcp.yml: gcp_projects[{name!r}] {key} missing or empty")
    if gcp_projects and str(entry.get("gcp_project")) != str(name):
        raise SystemExit(f"gcp.yml: gcp_projects[{name!r}] gcp_project disagrees with its key")
    try:
        client_email = json.loads(entry["service_account_key"]).get("client_email")
    except (TypeError, json.JSONDecodeError) as error:
        raise SystemExit(f"gcp.yml: gcp_projects[{name!r}] service_account_key is not valid JSON: {error}")
    if not str(client_email or "").strip():
        raise SystemExit(f"gcp.yml: gcp_projects[{name!r}] service_account_key.client_email missing or empty")

azure = load(default_vault_path("azure.yml"))
azure_projects = azure.get("azure_projects") or {}
if not azure_projects:
    raise SystemExit("azure.yml: no azure_projects found")
for name, entry in azure_projects.items():
    for key in ("tenant_id", "subscription_id", "client_id", "client_secret",
                "resource_group", "location", "storage_account"):
        if not str(entry.get(key) or "").strip():
            raise SystemExit(f"azure.yml: azure_projects[{name!r}] {key} missing or empty")
    account = str(entry["storage_account"])
    if not (3 <= len(account) <= 24 and account.isascii() and account.isalnum() and account == account.lower()):
        raise SystemExit(f"azure.yml: azure_projects[{name!r}] storage_account must be 3-24 lowercase letters and digits")
PYTHON
    echo "  ok   vault schemas (vsphere/openstack/aws/gcp/azure)"
else
    fail "vault schema check failed"
fi
else
    echo "  skip vault schema check (no vault password or ansible-vault)"
fi

echo "== Python syntax =="
while IFS= read -r script ; do
    if "$python_bin" -m py_compile "$script" ; then
        echo "  ok   $script"
    else
        fail "$script failed py_compile"
    fi
done < <(find bin -type f -name "*.py" 2> /dev/null)
rm -rf bin/__pycache__

echo "== catalog schema =="
if "$python_bin" - << 'PYTHON' ; then
import json
import sys
from pathlib import Path
from jsonschema import Draft202012Validator
schema = json.loads(Path("schema/image-catalog.schema.json").read_text())
validator = Draft202012Validator(schema)
sys.dont_write_bytecode = True
sys.path.insert(0, "bin")
from reconcile_catalog_common import default_catalog_path  # noqa: E402
# The live catalog, wherever it resolves. A fresh install has none yet, and
# a mistyped DIB7_CATALOG_DIR finds none either, so say so instead of "ok".
path = default_catalog_path()
if not path.is_file():
    print(f"  skip no catalog at {path}")
    raise SystemExit(0)
data = json.loads(path.read_text())
errors = sorted(validator.iter_errors(data), key=lambda error: list(error.path))
if errors:
    raise SystemExit(f"{path}: {errors[0].message}")
print(f"  ok   {path} matches the schema")
PYTHON
    :
else
    fail "catalog schema validation failed"
fi

echo "== powershell syntax =="
if command -v pwsh > /dev/null 2>&1 ; then
    for ps in bin/*.ps1 ; do
        if pwsh -NoProfile -Command "
            \$errs = \$null
            \$tokens = \$null
            [System.Management.Automation.Language.Parser]::ParseFile(
                '$repo_dir/$ps', [ref]\$tokens, [ref]\$errs) | Out-Null
            if (\$errs) { \$errs | ForEach-Object { Write-Host \$_ } ; exit 1 }
        " ; then
            echo "  ok   $ps"
        else
            fail "$ps failed to parse"
        fi
    done
else
    echo "  skip pwsh not installed"
fi

echo "== yaml parse =="
if "$python_bin" - << 'PYTHON' ; then
import sys
from pathlib import Path

import yaml

rc = 0
for path in sorted([*Path('.').glob('**/*.yml'), *Path('.').glob('**/*.yaml')]):
    # Vaults are encrypted; .git may hold sample YAML from hook templates.
    if 'vaults' in path.parts or '.git' in path.parts:
        continue
    try:
        yaml.safe_load(path.read_text())
    except Exception as exc:
        print(f"  {path}: {exc}", file=sys.stderr)
        rc = 1
sys.exit(rc)
PYTHON
    echo "  ok   all yaml parsed"
else
    fail "YAML parse error"
fi

echo "== focused unit tests =="
if "$python_bin" -m unittest discover -s tests -p 'test_*.py' ; then
    echo "  ok   catalog and pipeline regression tests"
else
    fail "focused unit tests failed"
fi

echo "== ansible lint =="
if [ ! -x "$venv_bin/ansible-lint" ] ; then
    fail "ansible-lint is missing; install requirements-dev.txt in $venv_root"
# --offline: otherwise ansible-lint downloads the collections again itself.
elif PATH="$venv_bin:$PATH" "$venv_bin/ansible-lint" --offline playbooks/ ; then
    echo "  ok   ansible-lint"
else
    fail "ansible-lint reported violations"
fi

if [ "$failures" -ne 0 ] ; then
    echo "Validation FAILED: $failures problem(s)." >&2
    exit 1
fi

echo "Validation passed."
