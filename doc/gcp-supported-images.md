# GCP Supported Linux Distributions

Mirrors the Linux distribution rows relevant to DIB7 and selected comparison
families in the Migrate to Virtual Machines image-import table. Checked against
upstream on 2026-12-18. AlmaLinux,
RHEL, and Oracle Linux are included for reference even though DIB7 does not
currently build them. The upstream table also includes SLES 12 SP5 / 15 SP5–SP7
/ 16 and Windows rows, which are omitted here.

<https://docs.cloud.google.com/migrate/virtual-machines/docs/5.0/discover/supported-os-versions>

`playbooks/import-qcow2-gcp.yml` imports through `gcloud compute migration
image-imports create`, which is Migrate to Virtual Machines (M2VM), so this is
the table that applies. The older `gcloud compute images import` path has a
different support matrix and is not what this repo uses.

## Import behavior

- M2VM performs "OS adaptation" on import: it modifies the guest so it boots and
  runs on Compute Engine. There is a skip toggle, but it is not recommended.
- Accepted formats include QCOW2, which is why this playbook uploads the qcow2
  directly rather than converting to VMDK the way the vSphere and AWS paths do.
  Google [recommends VMDK](https://docs.cloud.google.com/migrate/virtual-machines/docs/5.0/migrate/image_import#supported_formats)
  for faster imports.
- The image-import table also lists Arm support for selected distributions;
  see the [import limitations](https://docs.cloud.google.com/migrate/virtual-machines/docs/5.0/migrate/image_import#limitations)
  for regional restrictions. This repository currently builds x86-64 images.
- The upstream tables carry a "BIOS to UEFI conversion supported" column. That
  is an opt-in security upgrade for BIOS-booting source VMs, not a constraint on
  images that are already UEFI. Every image in this repo is built UEFI-native
  from `block-device-efi-config.yml`, so that column does not apply.
- Distributions absent from the table are not listed as supported. Google takes
  support requests at <m2vm-os-support-request@google.com>.

## AlmaLinux

- 8.3–8.10
- 9.0–9.8
- 10.0–10.2

## CentOS Stream

- CentOS Stream 9
- CentOS Stream 10

CentOS Stream 8 has been moved upstream to the "Operating systems with
migration support only" section (for EOL operating systems) and is no
longer listed for standard image imports.

## Debian

- Debian 11.0–11.7
- Debian 12.0–12.10
- Debian 13.0–13.2

## Red Hat Enterprise Linux (RHEL)

- RHEL 7.9
- RHEL 8.0–8.10
- RHEL 9.0–9.7
- RHEL 10.0–10.2

Standard and SAP variants are both listed.

## Rocky Linux

- Rocky Linux 8.4–8.10
- Rocky Linux 9.0–9.7
- Rocky Linux 10.0–10.1

## Ubuntu

- Ubuntu 22.04
- Ubuntu 24.04
- Ubuntu 26.04

Ubuntu 18.04 and 20.04 have been moved upstream to the "Operating systems
with migration support only" section (for EOL operating systems) and are no
longer listed for standard image imports.

## Supported by partners

Listed separately under "Operating systems supported by partners":

- Oracle Linux 6.0–10.1

An earlier revision of this doc also listed Amazon Linux here. The live
partner table (verified 2026-10-17) lists Oracle Linux only; Amazon Linux 2
appears upstream only in the AWS-source migration table, not in the partner
or image-import tables. Not build-affecting — dib7 builds no Amazon Linux
images.

## Coverage of the images built here

<!-- markdownlint-disable MD013 -->

| Build         | GCP                     | Notes                                                                                                        |
| ------------- | ----------------------- | ------------------------------------------------------------------------------------------------------------ |
| `centos10s`   | Yes                     | CentOS Stream 10                                                                                             |
| `debian1215`  | **Check point release** | DIB tracks rolling `bookworm`; GCP lists Debian 12.0–12.10, so confirm the built point release               |
| `debian1308`  | **Check point release** | DIB tracks rolling `trixie`; GCP lists Debian 13.0–13.2, so confirm the built point release before importing |
| `fedora45`    | **Not listed**          | Fedora does not appear in the table at all                                                                   |
| `rocky103`    | **Not listed**          | Built as Rocky 10.3; GCP lists only 10.0–10.1                                                                |
| `ubuntu24045` | Yes                     | Known good, imports successfully                                                                             |
| `ubuntu26041` | Yes                     | GCP lists Ubuntu 26.04; AWS also specifies a kernel — see below                                              |

<!-- markdownlint-enable MD013 -->

Fedora is absent from the M2VM table entirely. AWS lists Fedora releases through
43, so `fedora45` is off-matrix on both clouds.

## Ubuntu 26.04 import to GCP

GCP and AWS both list Ubuntu 26.04 as supported. AWS additionally specifies
kernel 7.0.0; see [aws-supported-images.md](aws-supported-images.md).

For both Debian builds, check the built point release against each provider's
matrix before importing. AWS also specifies kernel versions; see
[aws-supported-images.md](aws-supported-images.md).
