# DIB7 - Disk Image Builder

[![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Ansible](https://img.shields.io/badge/Ansible-2.21.7-orange.svg)](https://ansible.com/)

DIB7 is an automated pipeline for building and deploying virtual machine disk
images across multiple cloud platforms using Ansible and diskimage-builder (DIB).

## Overview

DIB7 streamlines the entire lifecycle of VM image creation and deployment:

- **Build**: Create base QCOW2 images using diskimage-builder
- **Convert**: Transform images to platform-specific formats (OVA)
- **Deploy**: Import and publish images to AWS, Azure, GCP, OpenStack and
  VMware vSphere

## Architecture

```mermaid
flowchart TB
    DIB["diskimage-builder"] --> QCOW2["QCOW2"]
    QCOW2 --> VMDK["VMDK"]
    VMDK --> OVF["OVF"]
    OVF --> OVA["OVA"]
    QCOW2 --> GCS["GCS Bucket"]
    GCS --> GCP_IMG["GCP Image"]
    QCOW2 --> OPENSTACK_IMG["OpenStack Image"]
    QCOW2 --> VHD["Fixed VHD"]
    VHD --> AZURE_IMG["Azure Managed Image"]
    OVA --> S3["S3 Bucket"]
    S3 --> AWS_IMG["AWS AMI"]
    OVA --> VSPHERE_IMG["vSphere OVA"]
    VSPHERE_IMG --> VSPHERE_TPL["vSphere Template"]
    AWS_IMG --> CATALOG["Versioned Image Catalog"]
    GCP_IMG --> CATALOG
    OPENSTACK_IMG --> CATALOG
    VSPHERE_IMG --> CATALOG
    VSPHERE_TPL --> CATALOG
    AZURE_IMG --> CATALOG
```

## Supported Platforms

### Cloud Providers

- **AWS** - AMI import via S3 and VM Import/Export
- **Azure** - managed images imported from fixed VHDs staged in Blob Storage
- **GCP** - Compute Engine images via Cloud Storage (GCS)
- **OpenStack** - Glance images via direct upload
- **VMware vSphere** - Content Library OVA deployment and vSphere template creation

### Operating Systems by Provider

Provider support is separate from DIB7 inventory support: a distro can be built
here and still not be importable by every provider. Re-check the provider matrix
before enabling a new target release. The per-release matrices, the DIB7 target
coverage tables, and known issues live in `doc/` - the links below are the
canonical copies, so add detail there rather than here:

- **AWS VM Import/Export** -
  [doc/aws-supported-images.md](doc/aws-supported-images.md)
- **Azure managed images** - this repository does not maintain a
  vendor-backed per-release guest OS matrix. See [doc/azure.md](doc/azure.md)
  for the import workflow and Azure-specific requirements.
- **GCP Compute Engine** (Migrate to Virtual Machines) -
  [doc/gcp-supported-images.md](doc/gcp-supported-images.md)
- **OpenStack Glance** - no provider-wide OS version list. Glance stores and
  serves bootable disk images; guest support depends on the cloud operator, the
  Nova hypervisor, image metadata, and local policy. DIB7 uploads QCOW2 images
  directly, so validate each target against the destination cloud's image policy
  and compute driver.
- **VMware vSphere** - DIB7 can deploy OVA files and create templates, but this
  repository does not maintain a vendor-backed per-release guest OS matrix.
  Newer targets may need the closest supported `vm_os_type` guest ID until the
  VMware/Broadcom compatibility documentation exposes an exact identifier.

The OpenStack and vSphere notes above have no separate page under `doc/`, so they
are the only copy.

### Configured DIB7 Operating System Targets

- CentOS Stream 10
- Debian 12 (Bookworm)
- Debian 13 (Trixie)
- Fedora 45
- Rocky Linux 10
- Ubuntu 24.04 LTS (Noble)
- Ubuntu 26.04 LTS (Resolute)

### Examples of Upstream diskimage-builder Operating System Elements

- Debian
- Ubuntu
- Fedora
- Red Hat Enterprise Linux (RHEL)
- CentOS
- Gentoo
- `opensuse`
- `rocky-container`
- `almalinux-container`
- `openeuler-minimal`

This is a short list of OS-related elements, not a complete inventory of DIB's
elements or variants.

The import playbooks publish provider-specific artifact IDs to a versioned image
catalog. Browse available entries with `python3 bin/list-image-catalog.py`; add
`--provider openstack --image ubuntu26041-base` to filter it. See
[doc/image-catalog.md](doc/image-catalog.md) for the catalog format and Terraform
hand-off.

## Quick Start

### Prerequisites

1. **Python Environment**

   The control node can run Ubuntu 24.04 or 26.04 with its default `python3`
   (3.12 or 3.14). The pinned ansible-core 2.21 supports Python 3.12 through
   3.14. After upgrading Ubuntu, recreate `~/.dib7`: packages installed for the
   old Python version are not visible to the new one.

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip git
   python3 --version   # must report 3.12, 3.13, or 3.14
   python3 -m venv ~/.dib7
   ~/.dib7/bin/python3 -m ensurepip --upgrade
   ```

   `~/.dib7` is the single virtualenv for the whole project — every distro
   builds from it. See
   [doc/python3-virtualenv.md](doc/python3-virtualenv.md).

2. **diskimage-builder, Python, and Ansible Collection Dependencies**

   ```bash
   ~/.dib7/bin/python3 -m pip install -r requirements.txt
   ~/.dib7/bin/ansible-galaxy collection install --no-deps -r requirements.yml
   ```

   The `ensurepip` command bootstraps pip in the venv. The `pip install`
   command installs `diskimage-builder` itself, including `disk-image-create`,
   into `~/.dib7`. Its version is pinned in `requirements.txt`; no separate
   DIB install command is needed. If an existing venv reports
   `No module named pip`, install the venv support package matching the Python
   used to create it, then run the `ensurepip` command above.

   Install via `~/.dib7/bin/python3 -m pip` rather than `~/.dib7/bin/pip` — the
   interpreter path is what activates the venv and sets the shebangs on the
   installed console scripts.

   Fedora builds need an installed DIB element that supports Fedora's
   Generic cloud-image naming. If the installed DIB does not include that fix,
   apply the repository patch from the project root:

   <!-- markdownlint-disable MD013 -->

   ```bash
   DIB7_SITE=$(~/.dib7/bin/python3 -c "import site; print(site.getsitepackages()[0])")
   patch -b -d "$DIB7_SITE/diskimage_builder/elements/fedora/root.d" \
         < patches/diskimage-builder-fedora-generic-image.patch
   ```

   <!-- markdownlint-enable MD013 -->

   The validation gate checks the installed element and accepts either an
   upstream fix or this patch. The patch touches only the `fedora` element, so
   it is inert for the other builds sharing the venv. See
   [doc/fedora.md](doc/fedora.md).

   CentOS Stream 10 builds need the corresponding fix for CentOS's new
   GenericCloud filename convention. Apply it from the project root:

   ```bash
   DIB7_SITE=$(~/.dib7/bin/python3 -c "import site; print(site.getsitepackages()[0])")
   patch -b -d "$DIB7_SITE/diskimage_builder/elements/centos/root.d" \
         < patches/diskimage-builder-centos10-generic-image.patch
   ```

   This patch is specific to `10-stream` and is inert for other CentOS
   releases. See [doc/centos.md](doc/centos.md). Reapply it after upgrading
   `diskimage-builder` unless the installed element has gained the upstream
   fix.

   `requirements.txt` also pins `ansible-core`, `PyYAML`, and the
   controller-side Python SDKs required by the AWS, GCP, and OpenStack
   playbooks. The Azure collection's SDKs are installed from that collection's
   own `requirements.txt`; see [doc/azure.md](doc/azure.md). The project is
   validated with ansible-core 2.21.7. Keep the collection versions in
   `requirements.yml` aligned with that core version — `amazon.aws` 11.x in
   particular requires ansible-core 2.17 or newer.

3. **System Dependencies**

   ```bash
   sudo apt install -y qemu-utils kpartx debootstrap parted dosfstools \
       gdisk squashfs-tools libguestfs-tools lvm2 curl unzip
   ```

   Ubuntu 25.10 and later use sudo-rs by default, which ignores DIB's bare
   `sudo -E`. The build playbook adds a project-local wrapper for DIB that
   passes exported variables with `--preserve-env`, except `PATH` and the
   login name, which stay root's; no system sudo changes are needed.

   `ovftool` is installed separately; see
   [doc/ovftool.md](doc/ovftool.md) for the tested 5.1.0 Linux installation.
   PowerShell with PowerCLI and the Google Cloud CLI (`gcloud`) are installed
   separately for existing workflows. The Azure import needs only `qemu-img`
   (from `qemu-utils`); the Azure CLI (`az`) is optional and is useful for
   inspecting results. See [doc/azure.md](doc/azure.md).

### Artifact Root

`ARTIFACT_ROOT` (default `/work/dib7`) is the root of the data DIB7 keeps on
the control host. Each kind of data has its own subdirectory:

| Subdirectory | Holds                       | Override variable  | Default location          |
| ------------ | --------------------------- | ------------------ | ------------------------- |
| `builds`     | QCOW2, OVA, logs, stamps    | `DIB7_BUILD_DIR`   | `$ARTIFACT_ROOT/builds`   |
| `vaults`     | encrypted credential vaults | `DIB7_VAULT_DIR`   | `$ARTIFACT_ROOT/vaults`   |
| `catalogs`   | the published image catalog | `DIB7_CATALOG_DIR` | `$ARTIFACT_ROOT/catalogs` |

Build outputs use `DIB7_BUILD_DIR` when set and otherwise always go under
`$ARTIFACT_ROOT/builds`. The vault and catalog resolvers use their own
environment overrides, then prefer `$ARTIFACT_ROOT` when the vault directory
or catalog file exists. If not, they keep using existing repository data: the
vault directory must contain a `.yml` file, and the catalog check looks for
`image-catalog.json` itself.

To move repository vaults and catalog data under `ARTIFACT_ROOT`, copy them
once and then use the new copies:

```bash
export ARTIFACT_ROOT=/work/dib7        # absolute; omit to use the default
install -d -m 0700 "$ARTIFACT_ROOT/vaults" "$ARTIFACT_ROOT/catalogs"
cp -p vaults/*.yml "$ARTIFACT_ROOT/vaults/"
cp -p catalogs/image-catalog.json "$ARTIFACT_ROOT/catalogs/"
```

Once the new vault or catalog exists, its repository copy is no longer used.
Remove that copy or keep it as a backup, but do not keep editing it. The schema,
`schema/image-catalog.schema.json`, stays in the repo. To use an existing build
directory elsewhere, set `DIB7_BUILD_DIR` explicitly.

To point a single playbook run at a different artifact root, pass
`-e artifact_root=/path`. The `bin/` tools do not see that setting; export
`ARTIFACT_ROOT` for a setting shared with those tools.

### Basic Usage

For a multi-stage run, create one run ID and pass it to every stage so the
stamp gates can detect artifacts left by an earlier run:

```bash
RUN_ID=$(date +%s)
~/.dib7/bin/ansible-playbook -e "run_id=$RUN_ID" playbooks/build-qcow2.yml
~/.dib7/bin/ansible-playbook -e "run_id=$RUN_ID" playbooks/convert-qcow2-to-ova.yml
```

A manually driven stage without `run_id` still requires the preceding stamp and
uses the run recorded in that stamp for catalog versioning. The commands below
assume `RUN_ID` remains set; include `-e "run_id=$RUN_ID"` on each build,
conversion, and import invocation. A manually driven invocation can nevertheless
consume an older artifact if that old stamp remains, so use one run ID for a
release pipeline.

1. **Configure Vaults** (see [Vault Configuration](#vault-configuration))

2. **Build Base Image**

   ```bash
   # Build all hosts in the inventory
   ~/.dib7/bin/ansible-playbook playbooks/build-qcow2.yml \
     -e "run_id=$RUN_ID"

   # Build a specific host
   ~/.dib7/bin/ansible-playbook playbooks/build-qcow2.yml \
     -e "run_id=$RUN_ID" -l ubuntu24045

   # Build all hosts in a group
   ~/.dib7/bin/ansible-playbook playbooks/build-qcow2.yml \
     -e "run_id=$RUN_ID" -l ubuntu
   ```

   Omit `-l` to run against every host in `hosts.yml`. Use `-l` only when you
   want to limit the run to a specific host or inventory group.

3. **Deploy to Target Platform**

   **AWS:** Only import releases whose exact kernel is supported by VM
   Import/Export. The `aws_import` group limits the run to the inventory's AWS
   candidates but does not guarantee that every release in the group is
   supported. See [doc/aws-supported-images.md](doc/aws-supported-images.md).

   ```bash
   ~/.dib7/bin/ansible-playbook playbooks/convert-qcow2-to-ova.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ~/.dib7/bin/ansible-playbook playbooks/import-ova-aws.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ```

   **GCP:**

   ```bash
   ~/.dib7/bin/ansible-playbook playbooks/import-qcow2-gcp.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ```

   **Azure:**

   ```bash
   ~/.dib7/bin/ansible-playbook playbooks/import-qcow2-azure.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ```

   **OpenStack:**

   ```bash
   ~/.dib7/bin/ansible-playbook playbooks/import-qcow2-openstack.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ```

   **vSphere:**

   `import-ova-vsphere.yml` and `import-ova-vsphere-template.yml` are
   alternatives, not a chain — each independently uploads the OVA, so only run
   the one(s) you actually need.

   ```bash
   # vSphere OVA (content library item) only
   ~/.dib7/bin/ansible-playbook playbooks/convert-qcow2-to-ova.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ~/.dib7/bin/ansible-playbook playbooks/import-ova-vsphere.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass

   # vSphere Template instead
   ~/.dib7/bin/ansible-playbook playbooks/convert-qcow2-to-ova.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ~/.dib7/bin/ansible-playbook playbooks/import-ova-vsphere-template.yml \
     -e "run_id=$RUN_ID" -l <host-or-group> --ask-vault-pass
   ```

## Project Structure

```bash
dib7/
├── ansible.cfg                  # Ansible configuration
├── bin/                         # Utility scripts
│   ├── import-ova-vsphere.ps1   # PowerShell vSphere import script
│   ├── import-ova-vsphere-template.ps1  # PowerShell template import script
│   ├── list-image-catalog.py    # Read-only catalog report
│   ├── publish-image-catalog.py # Catalog publisher
│   ├── reconcile-catalog-aws.py # Removes catalog AMIs gone from AWS
│   ├── reconcile-catalog-azure.py # Removes catalog images gone from Azure
│   ├── reconcile-catalog-gcp.py # Removes catalog images gone from GCP
│   ├── reconcile-catalog-openstack.py # Removes catalog images gone from OpenStack
│   ├── reconcile-catalog-vsphere.py # Removes catalog objects gone from vSphere
│   ├── reconcile_catalog_common.py # Shared catalog reconciliation logic
│   ├── check-build-host.sh      # Checks the venv and system packages before a build
│   ├── cleanup-dib-build.sh     # Removes leftovers from failed DIB builds
│   ├── inspect-qcow2.sh         # Script for examining and modifying virtual machines
│   └── *-vault.sh               # Vault management scripts
├── block-device-config/         # example DIB block-device layouts
├── doc/                         # Documentation
├── elements/                    # DIB elements for custom OS configurations
├── group_vars/                  # Ansible group variables
├── hosts.yml                    # Inventory file
├── local/                       # Site-local run wrappers and helpers
├── patches/                     # Venv fixes; see doc/fedora.md, doc/centos.md
├── playbooks/                   # Ansible playbooks
├── requirements.txt             # Python dependencies; core build tools are pinned
├── requirements.yml             # Pinned Ansible collections
├── schema/                      # Image catalog JSON schema
├── templates/                   # Jinja2 templates
├── tests/                       # Syntax and data validation
└── vaults/                      # Older vault location (see Artifact Root)
```

## Documentation

- `doc/adding-distros-and-releases.md` - how to add a new distro family or a
  new version of an existing distro
- `doc/ansible-galaxy.md` - installing and verifying the Ansible
  collections used by DIB7
- `doc/aws-supported-images.md` - AWS VM Import/Export Linux distribution support
- `doc/azure.md` - Azure managed-image import, its vault, collection, and reconciler
- `MAINTENANCE-TERMS.md` - maintenance and support terms
- `doc/centos.md` - CentOS Stream 10 cloud-image compatibility and patching
- `doc/fedora.md` - Fedora Server 43+ diskimage-builder compatibility and patch
- `doc/gcloud.md` - installing the Google Cloud CLI (`gcloud`)
- `doc/gcp-supported-images.md` - GCP Compute Engine Linux distribution support
- `doc/group-vars-all.md` - defaults shared by all builds
- `doc/group-vars-distro.md` - per-distro variables and differences
- `doc/image-catalog.md` - catalog format, reconciliation, and Terraform
  hand-off contract
- `doc/phases.md` - DIB phase subdirectories, execution order, and chroot behavior
- `doc/playbooks-overview.md` - what each playbook does and when to run it
- `doc/python3-virtualenv.md` - setting up the diskimage-builder Python
  virtual environment
- `doc/ovftool.md` - downloading and installing the tested VMware OVF Tool
- `doc/vaults.md` - vault file layout required by each playbook
- [DIB7 contact sheet](doc/dib7-contact-sheet.png) - visual overview of the
  project and image pipeline
- [DIB7 presentation](doc/dib7-presentation.pptx) - project presentation slides
- [DIB7 presentation video](doc/dib7-presentation.mp4) - recorded video of the
  project presentation

## Playbooks

- `build-qcow2.yml`: Build base QCOW2 image.
  Dependencies: diskimage-builder.
- `convert-qcow2-to-ova.yml`: Convert QCOW2 to OVA.
  Dependencies: qemu-img and [ovftool](doc/ovftool.md) (tested with 5.1.0).
- `import-ova-aws.yml`: Upload OVA to S3, import to AWS AMI.
  Dependencies: `amazon.aws` collection, S3, VM Import.
  For direct playbook calls, pass `-e aws_target_project=<target>`;
  the target may be a vault key, account ID, or profile. The `local/` wrappers
  instead accept the environment variable `AWS_TARGET_PROJECT`.
- `import-ova-vsphere.yml`: Import OVA to vSphere content library.
  This produces the `vSphere OVA` branch in the workflow.
  Dependencies: pwsh, PowerCLI.
- `recreate-vsphere-template.yml`: Recreate a vSphere template from an OVA
  already in the content library. The OVA's catalog checksum must match the
  checksum in the library item's description. For older catalog entries,
  backfill from the matching local OVA or re-import it first.
  Dependencies: pwsh, PowerCLI.
- `import-ova-vsphere-template.yml`: Import the vSphere OVA and create
  a vSphere template in `Templates`. The playbook publishes the OVA catalog
  entry before deploying the template.
  Dependencies: pwsh, PowerCLI.
- `import-qcow2-gcp.yml`: Import QCOW2 to GCP. Always re-uploads the QCOW2
  to GCS, and by default deletes and replaces any existing Compute image of
  the same name (see `gcp_replace_existing_image`).
  Dependencies: gcloud (including `gcloud storage`).
  For direct playbook calls, pass `-e gcp_target_project=<target>`;
  the target may be a vault key or project ID. The `local/` shell wrappers instead
  accept the environment variable `GCP_TARGET_PROJECT`.
- `import-qcow2-azure.yml`: Import QCOW2 to an Azure managed image. Converts
  the QCOW2 to a fixed VHD, uploads it as a page blob (creating the staging
  storage account and container when missing), and by default replaces any
  existing image of the same name (see `azure_replace_existing_image`).
  Dependencies: qemu-img, `azure.azcollection` collection.
  For direct playbook calls, pass `-e azure_target_project=<target>`;
  the target may be a vault key or subscription ID. The `local/` shell wrappers
  instead accept the environment variable `AZURE_TARGET_PROJECT`.
- `import-qcow2-openstack.yml`: Import QCOW2 to OpenStack.
  Dependencies: `openstack.cloud` collection.
  For direct playbook calls, pass `-e openstack_target_project=<target>`;
  the target may be a vault key, project name, or project ID. The `local/`
  wrappers instead accept the environment variable `OPENSTACK_TARGET_PROJECT`.
- `backfill-vsphere-ova-catalog.yml`: Rebuild missing vSphere OVA catalog rows
  for artifacts already imported into the content library.

## Vault Configuration

DIB7 uses Ansible Vault for secure credential management. Create encrypted
vault files with `bin/<target>-vault.sh`. A path below such as
`vaults/aws.yml` means that file in the vault directory, normally
`$ARTIFACT_ROOT/vaults` (see [Artifact Root](#artifact-root)):

### AWS Vault (`vaults/aws.yml`)

```yaml
aws_projects:
  "123456789012":
    aws_account_id: "123456789012"
    aws_region: "my-region"
    s3_bucket: "my-bucket"
    vmimport_role_name: "vmimport-role"
    # Optional selector aliases: aws_account_id/account_id, aws_profile/profile.
    # Optional credentials: aws_access_key_id, aws_secret_access_key, aws_session_token.
```

Select an AWS entry by its map key, `aws_account_id`/`account_id`, or
`aws_profile`/`profile` with `-e aws_target_project=<key-or-account-id-or-profile>`.
A single-entry map is selected automatically. A legacy flat mapping remains
supported for one account.

### GCP Vault (`vaults/gcp.yml`)

```yaml
gcp_projects:
  my-project-a:
    gcp_project: "my-project-a"
    gcs_bucket: "my-bucket-a"
    gcp_import_location: "us-central1"
    service_account_key: |
      { ... JSON ... }
  my-project-b:
    gcp_project: "my-project-b"
    gcs_bucket: "my-bucket-b"
    gcp_import_location: "us-east1"
    service_account_key: |
      { ... JSON ... }
```

Select one GCP project with `-e gcp_target_project=<key-or-project-id>`; a
single-entry map is selected automatically. A legacy flat mapping remains
supported for one project.

### Azure Vault (`vaults/azure.yml`)

```yaml
azure_projects:
  my-subscription:
    tenant_id: "..."
    subscription_id: "..."
    client_id: "..."
    client_secret: "..."
    resource_group: "my-resource-group"
    location: "westus2"
    storage_account: "mystagingaccount"
    storage_container: "dib7-images" # optional
```

Select one subscription with `-e azure_target_project=<key-or-subscription-id>`;
a single-entry map is auto-selected. The storage account and container are
created when missing. See [doc/vaults.md](doc/vaults.md) and
[doc/azure.md](doc/azure.md).

### OpenStack Vault (`vaults/openstack.yml`)

```yaml
openstack_projects:
  my-project-a:
    auth_url: "https://keystone.example.com:5000/v3"
    username: "my-username"
    password: "my-password"
    project_name: "my-project-a"
    project_id: "project-id-a"
    region_name: "my-region"
    user_domain_name: "Default"
    project_domain_name: "Default"
  my-project-b:
    auth_url: "https://keystone.example.com:5000/v3"
    username: "my-username"
    password: "my-password"
    project_name: "my-project-b"
    project_id: "project-id-b"
    region_name: "my-region"
    user_domain_name: "Default"
    project_domain_name: "Default"

# A legacy single-project openstack_auth mapping remains supported.
```

### vSphere Vault (`vaults/vsphere.yml`)

`vsphere_projects`, a mapping of vCenter key to a vCenter entry:
`vcenter_hostname`, `vcenter_username`, `vcenter_password`, optional
`datacenter` (falls back to `"Datacenter"`), and optional `validate_certs`
(default `true`). One run targets one vCenter, selected with
`-e vsphere_target_vcenter=<key-or-hostname>`; the selector
(`playbooks/tasks/select-vcenter.yml`) matches a vault key or a
`vcenter_hostname`, auto-selects a single-entry map, and fails loud listing
available keys. A legacy vault holding only the flat
`vcenter_hostname`/`vcenter_username`/`vcenter_password` still works
unmodified: with no explicit `-e vsphere_target_vcenter` the legacy
credentials are used as-is even when `vsphere_projects` is also present (the
same rule as `openstack_projects` in `vaults/openstack.yml`).

```yaml
vsphere_projects:
  example:
    vcenter_hostname: "vc.example.com"
    vcenter_username: "administrator@example.com"
    vcenter_password: "secure-password"
    datacenter: "Datacenter"
    validate_certs: false
  other-site:
    vcenter_hostname: "vc.other.example.com"
    vcenter_username: "administrator@other.example.com"
    vcenter_password: "other-secure-password"
    datacenter: "Other-DC"
    validate_certs: true

# A legacy single-vCenter flat vcenter_hostname/vcenter_username/
# vcenter_password block remains supported.
```

The selector is mirrored in the sibling `migrate-v2v` repo at
`playbooks/tasks/migration/common/select-vcenter.yml`; the two copies differ
only in the header path comment, so port any change to both. It also derives
the `GOVC_URL` / `GOVC_USERNAME` / `GOVC_PASSWORD` / `GOVC_INSECURE` and
lowercase `govc_*` compatibility variables; keep them.

The template playbook also uses these non-secret variables (site defaults in
`group_vars/all/main.yml`):

```yaml
vsphere_content_library: "my-content-library"
vsphere_template_name: "inventory-item-base.tmpl"
```

## Default Image Users

Each custom element creates one bootstrap account for console access: the
distro's own name (`ubuntu`, `debian`, `fedora`, `rocky`), except CentOS Stream,
which uses `cloud-user`. The temporary password is the account name in every
case, `root`/`root` also works, and each account has passwordless sudo.

Images accept SSH keys only, so deployments must supply a public key. The
element's `finalise.d/10-sshd` hook does this, and the build stops if the hook
is missing or not executable. To allow the passwords over SSH too,
including for root, build with `-e image_ssh_password_auth=true`. Do that only
for images that stay on a private network. Images built before this option
existed accept the passwords until they are rebuilt.

These passwords are predictable on purpose as a bootstrap path for test images.
They must be changed immediately after deployment. The image build does not know
whether its eventual target is test or production, so the deployment or
configuration step owns that rotation.

The password hashes use SHA-512; this improves storage resistance but does not
make the bootstrap passwords secret or suitable for long-term use.

The account names come from each element's `post-install.d/20-useradd`, which is
the source of truth if this list and an image ever disagree.

Each distro's `image_ssh_username` setting publishes this account name as
`ssh_username` in the image catalog. AWS key-pair names are selected by the
deployment environment and are not properties of the built image.

## Custom Elements

DIB7 includes custom diskimage-builder elements for supported operating systems:

- `elements/custom-centos/` - CentOS Stream 10 customizations
- `elements/custom-debian/` - Debian customizations
- `elements/custom-fedora/` - Fedora customizations
- `elements/custom-rocky/` - Rocky Linux customizations
- `elements/custom-ubuntu/` - Ubuntu customizations

Builds fail if cloud-init, disk-growth tools, LVM, OpenSSH, or the VMware and
QEMU guest agents are missing. Individual distro hooks may require additional
packages; failures to install optional packages are logged.

DIB7 also carries one base OS element of its own, because diskimage-builder
does not ship a cloud-image element for it:

- `elements/rocky-cloud-image/` - fetches a Rocky Linux cloud image, modelled on
  the upstream `centos` element. See
  [elements/rocky-cloud-image/README.rst](elements/rocky-cloud-image/README.rst).

Each element directory can contain standard diskimage-builder phase
subdirectories. Common phases include:

- `pre-install.d/` - Pre-installation setup
- `install.d/` - Package installation
- `post-install.d/` - Post-installation configuration
- `finalise.d/` - Image finalization

See [doc/phases.md](doc/phases.md) for the complete ordered list of DIB phases
and whether each phase runs inside or outside the chroot.

## Variables

The defaults live in [`group_vars/all/main.yml`](group_vars/all/main.yml). The two
pages below document them and are the canonical reference - add or change
documentation there rather than here:

- [doc/group-vars-all.md](doc/group-vars-all.md) - every global default, including
  the distro-independent DIB inputs, VM sizing, swap, and the catalog and stamp
  contract
- [doc/group-vars-distro.md](doc/group-vars-distro.md) - what each
  `group_vars/<distro>/main.yml` sets, and how the five distros differ

## Development

### Testing Image Builds

```bash
# Test basic DIB functionality
export DIB_RELEASE=noble
~/.dib7/bin/disk-image-create ubuntu vm -o test-ubuntu

# Inspect QCOW2 contents
./bin/inspect-qcow2.sh -i test-ubuntu.qcow2
```

### Adding New OS Support

1. Add the host and `dib_release` to the appropriate group in `hosts.yml`
2. Create or update the distro variables in `group_vars/`
3. Create or update the custom element in `elements/`
4. Update documentation in `doc/`

For a full walkthrough, including how to add a new release of an existing
distro such as Ubuntu `26.04`, see
`doc/adding-distros-and-releases.md`.

## Validation

Run the local validation suite before committing changes:

```bash
~/.dib7/bin/python3 -m pip install -r requirements-dev.txt
./tests/validate.sh
```

The same validation runs in GitHub Actions on pushes and pull requests. The CI
job creates the project virtual environment, installs the pinned collections
and Azure SDK dependencies, applies the DIB compatibility patches, and then
runs this script without cloud credentials.

This checks every actual playbook with Ansible syntax validation, wraps task
files to parse them as tasks, and checks that `include_tasks` targets exist. It
verifies the pinned Ansible collections and the Fedora and CentOS Stream 10 DIB
compatibility, validates the vault schemas when the password file is available,
validates the catalog schema, parses non-secret YAML and PowerShell, runs
`bash -n` against the shell helpers, compiles the Python
utilities with `py_compile`, runs `ansible-lint`, and runs the catalog tests in
`tests/test_catalog.py` plus the Ansible and PowerShell regressions in
`tests/test_pipeline.py`. These regressions use temporary files and mocked
cloud tools. Live cloud imports require provider credentials and are not
executed by the local suite.

## Troubleshooting

### Common Issues

1. **DIB Build Failures**
   - Ensure all system dependencies are installed
   - Check available disk space (>50GB recommended)
   - Confirm `~/.dib7` contains the project dependencies and that commands use
     its executables. The playbooks do not require the environment to be activated.

2. **Stamp-gate Failures**
   - If a stage says an artifact did not complete for the current host, inspect
     the preceding stage log and its `.built`/`.converted` stamp. Do not bypass
     the gate by reusing an artifact from an older run; rerun the failed stage
     with one shared `run_id`.

3. **Cloud Import Failures**
   - Validate vault credentials
   - Check cloud provider quotas and permissions
   - Review cloud provider import logs
   - AWS imports are meant only for the inventory's `aws_import` group; limit
     the AWS stage with `-l aws_import` rather than attempting every distro.
   - GCP: reruns delete and replace any existing Compute image with the same
     name by default (`gcp_replace_existing_image: true`); set it to `false`
     first if you need to keep the existing image

4. **Ansible Collection Issues**
   - Reinstall the pinned collections:
     `~/.dib7/bin/ansible-galaxy collection install --force --no-deps -r requirements.yml`
   - Check collection compatibility with Ansible version

### Debug Mode

Run playbooks with verbose output:

```bash
~/.dib7/bin/ansible-playbook -e "run_id=$RUN_ID" playbooks/build-qcow2.yml -vvv
```

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make changes with proper documentation
4. Test thoroughly across all supported platforms
5. Submit a pull request

## License

dib7: Ansible-based diskimage-builder

Copyright (C) 2024-2026 Jack Bailey

This program is free software: you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the Free
Software Foundation, either version 3 of the License, or (at your option)
any later version.

This program is distributed in the hope that it will be useful, but WITHOUT
ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
FITNESS FOR A PARTICULAR PURPOSE. See the [LICENSE](LICENSE) file for
details.

## Support

For issues and questions:

- Check existing documentation in `doc/`
- Review Ansible playbook logs
- Validate cloud provider service status
- Create an issue with detailed error logs and configuration
