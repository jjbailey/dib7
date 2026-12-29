# Ansible Collection List

The authoritative versions live in `requirements.yml`, pinned against
ansible-core 2.18.18. To install the pinned set in one step:

```bash
~/.dib7/bin/ansible-galaxy collection install --no-deps -r requirements.yml
```

The `ansible-galaxy` command is only the installer here. The collections come
from their Git repositories at pinned commits, not from the Ansible Galaxy
site, whose servers were breached in December 2026. Keep `--no-deps`, so that
nothing is looked up there, and do not install collections by bare name, such
as `amazon.aws`: that downloads from Galaxy. `requirements.yml` explains how to
update a pin. Add `--force` to reinstall a version that is already present.

Each collection declares a floor in its `meta/runtime.yml`. Against
ansible-core 2.18.18 the pinned set stands at:

| Collection           | Pinned | `requires_ansible` | Status |
| -------------------- | ------ | ------------------ | ------ |
| `amazon.aws`         | 11.4.0 | `>=2.17.0`         | OK     |
| `azure.azcollection` | 4.1.0  | `>=2.16.0`         | OK     |
| `google.cloud`       | 1.13.0 | `>=2.16.0`         | OK     |
| `openstack.cloud`    | 2.6.0  | `>=2.8`            | OK     |

To re-check after any upgrade:

```bash
grep -m1 requires_ansible \
  ~/.ansible/collections/ansible_collections/*/*/meta/runtime.yml
```

## Unpinned collections present on the build host

`community.general` (12.6.4) and `community.vmware` (5.10.0) are installed but
are not listed in `requirements.yml` and are not referenced by any playbook —
the vSphere workflows shell out to PowerShell helpers instead. Both declare
`requires_ansible: >=2.17.0`, so both are satisfiable on ansible-core 2.18.18
if a playbook ever starts using them.

---

## Azure

`azure.azcollection` 4.1.0 is pinned in `requirements.yml` and used by
`import-qcow2-azure.yml`. After installing the collection, install its Python
SDK dependencies into `~/.dib7` from the collection's own requirements file:

```bash
~/.dib7/bin/python3 -m pip install -r \
  ~/.ansible/collections/ansible_collections/azure/azcollection/requirements.txt
```

This step follows the collection's installation instructions. See
[azure.md](azure.md) for the complete Azure workstation setup, including the
Azure CLI.

---

## AWS

Verify AWS Collections:

```bash
~/.dib7/bin/ansible-galaxy collection list | grep aws
```

---

## GCP

Verify GCP Collections:

```bash
~/.dib7/bin/ansible-galaxy collection list | grep google
```

---

## OpenStack

Verify OpenStack Collections:

```bash
~/.dib7/bin/ansible-galaxy collection list | grep openstack
```

---

## VMware

The current vSphere playbooks shell out to local PowerShell helper scripts and
do not use Ansible VMware collections, so no additional collections are
required for those workflows.
