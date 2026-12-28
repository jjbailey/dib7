# group_vars/&lt;distro&gt;/main.yml

Each Ansible inventory group has a distro-specific variable file that overrides
defaults from `group_vars/all/main.yml`. The following groups are defined:

- `group_vars/centos/main.yml`
- `group_vars/debian/main.yml`
- `group_vars/fedora/main.yml`
- `group_vars/rocky/main.yml`
- `group_vars/ubuntu/main.yml`

Each file now holds only what actually differs between distros -
`elements_base`, `image_ssh_username`, `vm_os_type` and `vm_os_description`.
Everything the five
groups share (block device, bootloader command line, element path, VM sizing,
swap and network) is defined once in `group_vars/all/main.yml`; see
[group-vars-all.md](group-vars-all.md). The
[Per-Distro Differences](#per-distro-differences) table is therefore the whole
per-distro story.

---

## Build Environment

`venv_bin`, `path`, and `build_dir` are no longer per-distro. Every group
builds from the single `~/.dib7` virtualenv, so all three now live in
`group_vars/all/main.yml` — see [group-vars-all.md](group-vars-all.md) and
[python3-virtualenv.md](python3-virtualenv.md).

---

## Disk Image Builder (DIB) Settings

These variables are exported as environment variables when `disk-image-create`
is invoked in `playbooks/build-qcow2.yml`. They are identical for every distro,
so they are defined once in `group_vars/all/main.yml`; they are documented here
because they are DIB inputs.

<!-- markdownlint-disable MD013 MD060 -->

| Variable                         | Value                                 | Description                                                                         |
| -------------------------------- | ------------------------------------- | ----------------------------------------------------------------------------------- |
| `dib_block_device`               | `gpt`                                 | Partition table type. Exported as `DIB_BLOCK_DEVICE`.                               |
| `dib_block_device_config`        | path to `block-device-efi-config.yml` | LVM/EFI block device layout file. Exported as `DIB_BLOCK_DEVICE_CONFIG`.            |
| `dib_openssh_server_hardening`   | `0`                                   | Disables the DIB SSH hardening element. Exported as `DIB_OPENSSH_SERVER_HARDENING`. |
| `image_ssh_password_auth`        | `false`                               | Allow SSH password logins. Exported as `DIB7_SSH_PASSWORD_AUTH`.                    |
| `dib_bootloader_default_cmdline` | kernel parameters                     | Default kernel command line. Exported as `DIB_BOOTLOADER_DEFAULT_CMDLINE`.          |

<!-- markdownlint-enable MD013 MD060 -->

The default kernel command line applied to all distros:

```text
biosdevname=0 iommu=on net.ifnames=0 dm_mod.use_blk_mq=Y scsi_mod.use_blk_mq=Y
```

---

## DIB Elements

DIB elements are the modular build components assembled by `disk-image-create`.

<!-- markdownlint-disable MD013 MD060 -->

| Variable          | Value                         | Description                                                                              |
| ----------------- | ----------------------------- | ---------------------------------------------------------------------------------------- |
| `elements_base`   | space-separated element names | Core elements passed as positional arguments to `disk-image-create`. Differs per distro. |
| `elements_path`   | `../elements`                 | Path to the custom elements directory. Exported as `ELEMENTS_PATH`.                      |
| `elements_custom` | `custom-{{ target_group }}`   | Distro-specific custom element appended after `elements_base`.                           |

<!-- markdownlint-enable MD013 MD060 -->

`elements_path` and `elements_custom` are shared and live in
`group_vars/all/main.yml`; only `elements_base` and `image_ssh_username` are
per-distro.

The `elements_base` for each group:

<!-- markdownlint-disable MD013 -->

| Group    | `elements_base`                                                       |
| -------- | --------------------------------------------------------------------- |
| `centos` | `bootloader block-device-efi-lvm centos dracut-regenerate`            |
| `debian` | `bootloader block-device-efi-lvm debian-minimal`                      |
| `fedora` | `bootloader block-device-efi-lvm fedora dracut-regenerate`            |
| `rocky`  | `bootloader block-device-efi-lvm rocky-cloud-image dracut-regenerate` |
| `ubuntu` | `bootloader block-device-efi-lvm ubuntu-minimal`                      |

<!-- markdownlint-enable MD013 -->

---

## Virtual Machine Specifications

Used in `templates/ovf-file.j2` to generate the OVF descriptor for VMware.

<!-- markdownlint-disable MD013 -->

| Variable       | Value                | Description                                                                                                                       |
| -------------- | -------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `vm_memory_mb` | `4096`               | VM memory allocation in MB.                                                                                                       |
| `vm_cpus`      | `4`                  | Number of virtual CPUs.                                                                                                           |
| `vm_os_type`   | e.g. `ubuntu64Guest` | VMware guest OS identifier used in the OVF `OperatingSystemSection`. Debian Trixie uses the Debian 12 guest ID for compatibility. |

<!-- markdownlint-enable MD013 -->

Broadcom's [guest OS identifier list](https://developer.broadcom.com/xapis/vsphere-web-services-api/latest/vim.vm.GuestOsDescriptor.GuestOsIdentifier.html)
includes `debian13_64Guest` starting with vSphere API 9.0. The repository
continues to use `debian12_64Guest`; check target vSphere compatibility before
overriding it.

`vm_memory_mb` and `vm_cpus` are shared and live in
`group_vars/all/main.yml`; only `vm_os_type` is per-distro.

---

## Swap Configuration

Controls whether a swap logical volume is created inside the built image.
The swap setup runs via `guestfish` in `playbooks/build-qcow2.yml` after the
image is built, conditionally on `add_swap`. All three are shared and live in
`group_vars/all/main.yml`.

<!-- markdownlint-disable MD013 -->

| Variable      | Value                                   | Description                                                                |
| ------------- | --------------------------------------- | -------------------------------------------------------------------------- |
| `add_swap`    | `true`                                  | When `true`, enables the swap configuration task after image build.        |
| `swap_device` | `/dev/mapper/{{ dib_vg_name }}-lv_swap` | Block device path for the swap LV, added to `/etc/fstab` inside the image. |
| `swap_size`   | `4096`                                  | Swap LV size in MB, passed to `lvcreate`.                                  |

<!-- markdownlint-enable MD013 -->

---

## VMware / vSphere

<!-- markdownlint-disable MD013 -->

| Variable            | Value                        | Description                                                                  |
| ------------------- | ---------------------------- | ---------------------------------------------------------------------------- |
| `vm_network`        | `VM Network`                 | Network name written into the OVF `NetworkSection`.                          |
| `vm_os_description` | e.g. `Ubuntu Linux (64-bit)` | Human-readable OS description written into the OVF `OperatingSystemSection`. |

<!-- markdownlint-enable MD013 -->

`vm_network` is shared and lives in `group_vars/all/main.yml`;
`vm_os_description` is per-distro.

---

## Per-Distro Differences

Variables that differ across the five groups. These four are the only
variables defined in the per-distro files; everything else is defined once in
`group_vars/all/main.yml` and is identical for all five groups.

<!-- markdownlint-disable MD013 MD060 -->

| Group    | `elements_base`                                                       | `image_ssh_username` | `vm_os_type`       | `vm_os_description`            |
| -------- | --------------------------------------------------------------------- | -------------------- | ------------------ | ------------------------------ |
| `centos` | `bootloader block-device-efi-lvm centos dracut-regenerate`            | `cloud-user`         | `centos9_64Guest`  | `CentOS 10 (64-bit)`           |
| `debian` | `bootloader block-device-efi-lvm debian-minimal`                      | `debian`             | `debian12_64Guest` | `Debian GNU/Linux 12 (64-bit)` |
| `fedora` | `bootloader block-device-efi-lvm fedora dracut-regenerate`            | `fedora`             | `centos9_64Guest`  | `Red Hat Fedora (64-bit)`      |
| `rocky`  | `bootloader block-device-efi-lvm rocky-cloud-image dracut-regenerate` | `rocky`              | `centos9_64Guest`  | `Rocky Linux 10 (64-bit)`      |
| `ubuntu` | `bootloader block-device-efi-lvm ubuntu-minimal`                      | `ubuntu`             | `ubuntu64Guest`    | `Ubuntu Linux (64-bit)`        |

<!-- markdownlint-enable MD013 MD060 -->

All five groups build from the same `~/.dib7` virtualenv. The Fedora patch it
carries touches only the `fedora` element, so it has no effect on the other
builds; see [fedora.md](fedora.md).

The vSphere content-library and template settings are not per-distro: their
defaults are in `group_vars/all/main.yml`, and `vaults/vsphere.yml` may
override them for a site.
