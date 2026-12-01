# Image Catalog Contract

DIB7 produces images; the deployment project consumes them. The import
playbooks publish a machine-readable JSON catalog at `image_catalog_path`
(default: `$ARTIFACT_ROOT/catalogs/image-catalog.json`, see
[Artifact Root](../README.md#artifact-root)) after a successful provider
import. Until that file exists, the catalog at `catalogs/image-catalog.json` in
the repo is used instead. The catalog is an output artifact, not an Ansible
inventory. It lives outside `build_dir` so it survives a wipe of the build tree.
It can contain site-specific identifiers, so do not publish it when
synchronizing a public source tree.

## Browsing Available Images

Use the read-only report from the repository root to see all published entries
or filter to a provider and logical image name:

```bash
python3 bin/list-image-catalog.py
python3 bin/list-image-catalog.py --provider openstack --image ubuntu26041-base
```

Each result includes the provider artifact type, published version, project,
region, scope, artifact ID, architecture, boot mode, and SSH username. The
report shows `published` entries by default; use `--status all` to include
retired rows. `--project`, `--region`, `--scope KEY=VALUE`, and
`--artifact-type` further narrow the results. This command reads the catalog
only and does not contact a cloud provider or change the file.

The schema is [schema/image-catalog.schema.json](../schema/image-catalog.schema.json).
It is code, not data, so it stays in the repo; only the catalog lives under
`ARTIFACT_ROOT`.
Each entry is identified by `(logical_name, provider, artifact_type, version,
project, region, scope)`. For superseding providers, `version` is omitted
from replacement matching; project/region/scope remain part of the identity so
separate cloud projects, regions, and vCenters cannot evict one another.
Re-publishing that same tuple replaces the entry atomically. Whether older
versions survive alongside the new one is a per-provider policy described
below. A small lock file prevents concurrent publishers from losing entries.

`artifact_type` is part of the identity because one image can reach a provider
as more than one kind of artifact. A vSphere run publishes both the content
library OVA and the template cloned from it; a provider that later grows a
second artifact kind - an AMI alongside a snapshot, say - needs the same room.
The consequence for consumers is that resolving a logical name for a provider
can return more than one row, so **filter on `artifact_type` before pinning a
version**. Terraform cloning a vSphere VM wants `content_library_template`;
something staging an OVA elsewhere wants `content_library_ova`.

Example entry:

```json
{
  "logical_name": "ubuntu24045-base",
  "provider": "aws",
  "artifact_id": "ami-0a6f5113e545a1f52",
  "artifact_type": "ami",
  "version": "1786293956",
  "architecture": "amd64",
  "boot_mode": "uefi",
  "source_build": "ubuntu24045-base",
  "ssh_username": "ubuntu",
  "status": "published",
  "region": "us-west-2"
}
```

`ssh_username` records the default non-root login configured in the image.
Deployment tools can use it to report the login name without inferring it from
the image name. Provider credentials, key pairs, and other launch settings
remain deployment-side configuration.

vSphere `content_library_ova` rows record `ova_sha1` when they are imported or
backfilled. Template recreation compares it with the checksum in the library
item's description and takes the template version from that OVA row.

Whether older versions survive depends on the provider, and the test is whether
a new run destroys what the older rows point at:

<!-- markdownlint-disable MD013 -->

| provider    | what a new run does to the previous artifact                                                       | catalog policy      |
| ----------- | -------------------------------------------------------------------------------------------------- | ------------------- |
| `aws`       | nothing; a new AMI id is minted and the old AMI persists                                           | versions accumulate |
| `azure`     | managed image deleted and recreated under the same name, so the resource ID is stable              | supersedes          |
| `gcp`       | image deleted and recreated under the same name, so the selfLink is stable and its content changes | supersedes          |
| `openstack` | image deleted by name; the old UUID stops resolving even though each upload mints a new one        | supersedes          |
| `vsphere`   | content library item and template are named for the image and overwritten in place                 | supersedes          |

<!-- markdownlint-enable MD013 -->

Note that a unique-looking `artifact_id` is not the test - OpenStack mints a
fresh UUID every upload and still supersedes, because the previous image is
deleted. The publishers for the four superseding providers pass `--supersede`,
which drops `version` from the match while retaining project, region, and
scope, so a new entry replaces every version of that artifact in the same
target scope.

The practical rule for consumers: **for `azure`, `gcp`, `openstack`, and
`vsphere` there is exactly one current row per image, artifact type, and target scope.** Version
pinning is only meaningful for `aws`.

A publisher only ever rewrites rows matching its own `provider`, so entries for
other providers are left untouched. That is what makes it safe to re-run one
provider's import, or `backfill-vsphere-ova-catalog.yml`, against a catalog
holding entries an operator maintains by other means.

`version` is the run id, passed to every stage as `-e run_id=...` by whatever
driver invokes the pipeline. The convention is Unix epoch seconds stamped once
when the run begins, so every image built and imported by that run shares a
version - which is what lets a deployment pin a whole run's artifacts as a set
rather than image by image. Epoch seconds also sort correctly as strings, so
"newest version of this image" is a plain lexicographic comparison.

Conversion and import stages invoked without `-e run_id=...` preserve the run
recorded in the preceding artifact's stamp. When an explicit `run_id` is also
present, stamp verification requires them to agree. A build invoked without a
run ID writes `manual`, which subsequent stages preserve even though they
verify the stamp. Legacy conversion stamps may also contain `manual`; rerun
conversion to inherit the build stamp's ID. Use one explicit run ID from the
build onward for release versioning; `manual` does not identify a unique build.

Provider-specific identifiers are recorded directly: AWS AMI IDs, Azure
managed-image resource IDs, GCP image self-links, and OpenStack Glance image
IDs. Azure rows record the subscription ID as `project`, the location as
`region`, and `scope.resource_group`. For vSphere, OVA entries record the
OVA filename (for example, `image.ova`); template entries record the inventory
template name (for example, `image.tmpl`). Additional scope fields identify a
GCP project or vSphere content library where needed. Terraform should resolve a
logical name for convenience rather than hardcoding an artifact id.

How to pin depends on the provider, and follows from the table above. For
`aws`, pin `version` or the AMI id: both are stable, and older entries stay in
the catalog. For `azure`, `gcp`, `openstack` and `vsphere` there is nothing
durable to pin - the single row is current state by construction, and the
artifact behind it is replaced by the next run - so a deployment that must not
move underneath itself has to capture the catalog at release time instead of
resolving it live.

## Catalog Reconciliation

The provider reconcilers compare published catalog rows with live cloud state
and remove stale rows entirely. They also remove rows already marked `retired`,
so the catalog does not accumulate historical tombstones. Each script reads a
snapshot without holding the lock during cloud calls, then re-reads the catalog
under an exclusive lock before an atomic replacement.

```bash
~/.dib7/bin/python3 bin/reconcile-catalog-aws.py --region us-west-2 --dry-run
~/.dib7/bin/python3 bin/reconcile-catalog-azure.py --dry-run
~/.dib7/bin/python3 bin/reconcile-catalog-gcp.py --dry-run
~/.dib7/bin/python3 bin/reconcile-catalog-openstack.py --dry-run
~/.dib7/bin/python3 bin/reconcile-catalog-vsphere.py --dry-run
```

Use the project virtualenv interpreter for these commands. The GCP and
OpenStack reconcilers depend on SDK packages installed there, and the vSphere
reconciler also requires `pwsh` with PowerCLI. The vSphere reconciler looks
for templates only in the `--template-folder` inventory folder (default
`Templates`, the `vsphere_template_folder` default), since template names are
unique only per folder. Pass the same folder the import playbooks used.

### Credentials

Every reconciler chooses credentials in the same order and prints its choice
to stderr (for example `AWS credentials: aws.yml aws_projects[lab]`):

1. An explicit flag: `--profile` (AWS), `--credentials-file` (GCP), or
   `--cloud` (OpenStack).
2. Credential variables exported in the shell: `AWS_PROFILE`,
   `AWS_ACCESS_KEY_ID`, or `AWS_WEB_IDENTITY_TOKEN_FILE`; `AZURE_TENANT`,
   `AZURE_CLIENT_ID`, and `AZURE_SECRET` (or the SDK's `*_ID`/`CLIENT_SECRET`
   spellings); `GOOGLE_APPLICATION_CREDENTIALS`; `OS_CLOUD` or `OS_AUTH_URL`
   with the rest of `OS_*`; all three of `vcenter_hostname`,
   `vcenter_username`, and `vcenter_password` (or `VCENTER_*`).
3. The vault entry for the scope being reconciled, matched the way the import
   playbooks match it: `aws_projects` by key or `aws_account_id`,
   `azure_projects` by `subscription_id`, `gcp_projects` by key or
   `gcp_project`, `openstack_projects` by key, `project_name`, or
   `project_id` (used alone, nothing filled in from `clouds.yaml`), and the
   vSphere vault by the row's `scope.vcenter` label (a `vsphere_projects` key,
   or `legacy` for the flat mapping). When several entries match, set the
   `*_TARGET_PROJECT` variable the playbooks take (`AWS_TARGET_PROJECT`,
   `AZURE_TARGET_PROJECT`, `GCP_TARGET_PROJECT`, `OPENSTACK_TARGET_PROJECT`).
   `--vault-file` reads another vault. The AWS, GCP, and OpenStack reconcilers
   also accept the legacy flat vault shapes when no target is explicitly
   requested and the entry matches the catalog scope. As in the import
   playbooks, a matching legacy entry takes precedence over a project map.
4. Whatever the SDK or CLI finds on its own: the default `~/.aws` profile or
   an instance profile, `az login` or managed identity, the gcloud
   application-default login. OpenStack and vSphere have no such fallback and
   stop with a message naming what to set.

The vault is opened only when steps 1 and 2 did not decide, and only with
`VAULT_PASSWORD_FILE` or `~/.dib-vault-pass`; without either it is
skipped instead of prompting. A vault that is present but will not decrypt is
an error. Exported credentials override the vault for that shell, so an
unexpected `environment` in the stderr line is the cue to look for a stale
export.

Each reconciler works on one target scope and auto-selects it when the catalog
holds exactly one; when the catalog holds several targets for a provider, the
script fails and names the flag to disambiguate:

- **AWS** groups AMI checks by region and supports `--region` and `--profile`.
  The scope is the account, selected with `--project` (`--account-id` is an
  alias) when the catalog contains rows for more than one AWS account.
- **Azure** checks managed-image resource IDs and infers the subscription when
  the catalog contains one; use `--subscription` (alias `--project`) otherwise.
  A row whose resource ID names a different
  subscription is refused rather than checked.
- **GCP** checks image self-links and infers the project when the catalog
  contains one; use `--project` or `--credentials-file` when needed. The
  resolved credentials must belong to the selected project, and the script
  fails with both project IDs when they disagree.
- **OpenStack** checks Glance image IDs and supports `--cloud`, `--project-id`, and `--region-name`. It requires
  `--project-id` when the catalog holds several OpenStack projects and
  `--region-name` when it holds several regions, and it verifies the
  authenticated project against the selection before touching anything. A row
  recorded for a different region is left alone. A row with no region predates
  the field and is still checked.
- **vSphere** checks content-library items and templates through
  `pwsh`/PowerCLI. It selects the content library
  automatically when the catalog holds one (`--library` otherwise). Pass
  `--vcenter` when the catalog holds several vCenters, or when some rows name a
  vCenter and others do not. A row with no `scope.vcenter` is not treated as
  every vCenter. Removal deletes the exact row that was checked, not every row
  that shares its artifact name.

All five scripts accept `--force` when more than half of the active provider
rows in the selected scope would be removed. Successful reconciliation exits
zero, including when rows were removed; errors exit nonzero.
`tests/validate.sh` checks syntax and catalog shape, but deliberately does not
perform live cloud calls.

### OpenStack Credentials

Without `--cloud`, exported `OS_*` variables, or a matching
`vaults/openstack.yml` entry, `reconcile-catalog-openstack.py` stops before
connecting and names what is missing. To use an RC environment instead of the
vault, export these (project ID may be used instead of project name):

```bash
export OS_AUTH_URL=https://keystone.example.com:5000/v3
export OS_USERNAME=my-username
export OS_PASSWORD=...
export OS_PROJECT_NAME=my-project
# Or use OS_PROJECT_ID instead of OS_PROJECT_NAME.
```

`OS_USER_ID` may be used instead of `OS_USERNAME`, and `OS_TOKEN` instead of
`OS_PASSWORD` when using token authentication. If credentials are stored in a
`clouds.yaml` entry, pass its name with `--cloud <name>` or set `OS_CLOUD`
instead; those modes do not require the individual `OS_*` variables.

## Release Capture

Because Azure, GCP, OpenStack, and vSphere replace prior artifacts, a release that
needs a stable record of what it deployed must capture the catalog at release
time. A release process can commit the generated file to a catalog repository
or copy it to object storage. Set `image_catalog_path` accordingly; credentials
remain external to this contract and are configured independently by each
project.
