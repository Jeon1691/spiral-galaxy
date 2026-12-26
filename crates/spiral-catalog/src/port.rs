// SPDX-License-Identifier: GPL-2.0-only
//! Declarative per-device port profile schema, validation, and code generation.

use crate::{identity_part, slug, Catalog, DeviceId, Error, EvidenceLevel};
use serde::Deserialize;
use std::{fs, path::Path};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum PortStatus {
    Draft,
    VmVerified,
    HardwareVerified,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum BootFormat {
    AndroidSamsungDtbh,
    AndroidBoot,
    Efi,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum SparseFormat {
    #[serde(rename = "samsung-sboot-32x16")]
    SamsungSboot32x16,
    #[serde(rename = "aosp-28x12")]
    Aosp28x12,
    Raw,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DeviceTreeIdentity {
    pub model: String,
    pub compatible: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BootSpec {
    pub format: BootFormat,
    pub kernel_base: String,
    pub localversion_prefix: String,
    pub bootargs_extra: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StorageSpec {
    pub partition_name: String,
    pub device_node: String,
    pub bus_device: String,
    pub start_512b: u64,
    pub size_512b: u64,
    pub logical_block_size: u32,
    pub sealed_root_bytes: u64,
    pub seal_area_bytes: u64,
    pub writable_offset_bytes: u64,
    pub writable_length_bytes: u64,
    /// The ext4 state starts at writable_offset_bytes. Never grow it into a reserved bay.
    pub state_length_bytes: u64,
    pub ota_slot_b_offset_bytes: Option<u64>,
    pub sparse_format: SparseFormat,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NetworkSpec {
    pub ssh_port: u16,
    pub host_alias: String,
    pub wifi_link_local_ipv6: String,
    pub usb_link_local_ipv6: String,
    pub wlan_modules: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PowerSpec {
    pub min_preflight_capacity_pct: u8,
    pub charger_driver: String,
    pub wdt_keepalive: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecoverySpec {
    pub mode: String,
    pub usb_vid_pid: String,
    pub stock_backup_required: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PortProfile {
    pub schema: u32,
    pub id: DeviceId,
    pub status: PortStatus,
    pub devicetree: DeviceTreeIdentity,
    pub boot: BootSpec,
    pub storage: StorageSpec,
    pub network: NetworkSpec,
    pub power: PowerSpec,
    pub recovery: RecoverySpec,
    #[serde(default)]
    pub qualification_doc: Option<String>,
}

fn bad(field: &'static str) -> Error {
    Error::InvalidField {
        device_index: None,
        field,
    }
}

fn safe_token(value: &str) -> bool {
    !value.is_empty()
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-:,".contains(&b))
}

fn safe_printable(value: &str) -> bool {
    !value.is_empty()
        && !value.starts_with(' ')
        && !value.ends_with(' ')
        && value.bytes().all(|b| {
            (0x20..=0x7e).contains(&b) && b != b'\'' && b != b'"' && b != b'`' && b != b'$'
        })
}

fn valid_link_local_ipv6(value: &str) -> bool {
    value.starts_with("fe80::")
        && value.len() <= 39
        && value.bytes().all(|b| b.is_ascii_hexdigit() || b == b':')
}

fn valid_vid_pid(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 9
        && bytes[4] == b':'
        && bytes[..4].iter().all(u8::is_ascii_hexdigit)
        && bytes[5..].iter().all(u8::is_ascii_hexdigit)
}

impl PortProfile {
    pub fn from_file(path: &Path) -> Result<Self, Error> {
        let raw = fs::read_to_string(path).map_err(|e| Error::File {
            path: path.to_path_buf(),
            error: Box::new(Error::Read(e.to_string())),
        })?;
        Self::parse(&raw).map_err(|error| Error::File {
            path: path.to_path_buf(),
            error: Box::new(error),
        })
    }

    pub fn parse(input: &str) -> Result<Self, Error> {
        let profile: Self = serde_json::from_str(input).map_err(|e| Error::Json(e.to_string()))?;
        profile.validate()?;
        Ok(profile)
    }

    pub fn validate(&self) -> Result<(), Error> {
        self.validate_identity_and_boot()?;
        self.validate_storage_device()?;
        self.validate_storage_layout()?;
        self.validate_network()?;
        self.validate_recovery_requirements()
    }

    fn validate_identity_and_boot(&self) -> Result<(), Error> {
        if self.schema != 1 {
            return Err(Error::UnsupportedSchema(self.schema));
        }
        if !slug(&self.id.manufacturer) {
            return Err(bad("id.manufacturer"));
        }
        if !identity_part(&self.id.model) {
            return Err(bad("id.model"));
        }
        if !identity_part(&self.id.market) {
            return Err(bad("id.market"));
        }
        if !safe_printable(&self.devicetree.model) {
            return Err(bad("devicetree.model"));
        }
        if self.devicetree.compatible.is_empty()
            || !self.devicetree.compatible.iter().all(|c| safe_token(c))
        {
            return Err(bad("devicetree.compatible"));
        }
        if !safe_token(&self.boot.kernel_base) {
            return Err(bad("boot.kernel_base"));
        }
        if !self.boot.localversion_prefix.starts_with('-')
            || !safe_token(&self.boot.localversion_prefix)
        {
            return Err(bad("boot.localversion_prefix"));
        }
        if !self
            .boot
            .bootargs_extra
            .iter()
            .all(|a| !a.is_empty() && a.bytes().all(|b| (0x21..=0x7e).contains(&b)))
        {
            return Err(bad("boot.bootargs_extra"));
        }
        Ok(())
    }

    fn validate_storage_device(&self) -> Result<(), Error> {
        let s = &self.storage;
        if !safe_token(&s.partition_name) {
            return Err(bad("storage.partition_name"));
        }
        let dev_tail = s
            .device_node
            .strip_prefix("/dev/")
            .ok_or_else(|| bad("storage.device_node"))?;
        if dev_tail.is_empty()
            || dev_tail.contains('/')
            || !dev_tail
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        {
            return Err(bad("storage.device_node"));
        }
        if !safe_token(&s.bus_device) {
            return Err(bad("storage.bus_device"));
        }
        if s.logical_block_size != 512 && s.logical_block_size != 4096 {
            return Err(bad("storage.logical_block_size"));
        }
        Ok(())
    }

    fn validate_storage_layout(&self) -> Result<(), Error> {
        let s = &self.storage;
        let blk = u64::from(s.logical_block_size);
        let part_bytes = s
            .size_512b
            .checked_mul(512)
            .ok_or_else(|| bad("storage.size_512b"))?;
        if s.size_512b == 0 || !part_bytes.is_multiple_of(blk) {
            return Err(bad("storage.size_512b"));
        }
        if s.sealed_root_bytes == 0 || !s.sealed_root_bytes.is_multiple_of(blk) {
            return Err(bad("storage.sealed_root_bytes"));
        }
        if s.seal_area_bytes < 4096 || !s.seal_area_bytes.is_multiple_of(blk) {
            return Err(bad("storage.seal_area_bytes"));
        }
        let sealed_end = s
            .sealed_root_bytes
            .checked_add(s.seal_area_bytes)
            .ok_or_else(|| bad("storage.seal_area_bytes"))?;
        if s.writable_offset_bytes < sealed_end || !s.writable_offset_bytes.is_multiple_of(4096) {
            return Err(bad("storage.writable_offset_bytes"));
        }
        if s.writable_length_bytes == 0 || !s.writable_length_bytes.is_multiple_of(blk) {
            return Err(bad("storage.writable_length_bytes"));
        }
        let writable_end = s
            .writable_offset_bytes
            .checked_add(s.writable_length_bytes)
            .ok_or_else(|| bad("storage.writable_length_bytes"))?;
        if writable_end > part_bytes {
            return Err(bad("storage.writable_length_bytes"));
        }
        if s.start_512b.checked_add(writable_end / 512).is_none() {
            return Err(bad("storage.start_512b"));
        }
        if s.state_length_bytes == 0
            || !s.state_length_bytes.is_multiple_of(4096)
            || s.state_length_bytes > s.writable_length_bytes
        {
            return Err(bad("storage.state_length_bytes"));
        }
        if let Some(slot_b) = s.ota_slot_b_offset_bytes {
            let state_end = s.writable_offset_bytes + s.state_length_bytes;
            if slot_b < state_end
                || !slot_b.is_multiple_of(4096)
                || slot_b
                    .checked_add(sealed_end)
                    .is_none_or(|end| end > writable_end)
            {
                return Err(bad("storage.ota_slot_b_offset_bytes"));
            }
        }
        Ok(())
    }

    fn validate_network(&self) -> Result<(), Error> {
        if self.network.ssh_port == 0 {
            return Err(bad("network.ssh_port"));
        }
        if !slug(&self.network.host_alias) {
            return Err(bad("network.host_alias"));
        }
        if !valid_link_local_ipv6(&self.network.wifi_link_local_ipv6) {
            return Err(bad("network.wifi_link_local_ipv6"));
        }
        if !valid_link_local_ipv6(&self.network.usb_link_local_ipv6) {
            return Err(bad("network.usb_link_local_ipv6"));
        }
        if !self.network.wlan_modules.iter().all(|m| safe_token(m)) {
            return Err(bad("network.wlan_modules"));
        }
        Ok(())
    }

    fn validate_recovery_requirements(&self) -> Result<(), Error> {
        if self.power.min_preflight_capacity_pct == 0 || self.power.min_preflight_capacity_pct > 100
        {
            return Err(bad("power.min_preflight_capacity_pct"));
        }
        if !safe_token(&self.power.charger_driver) {
            return Err(bad("power.charger_driver"));
        }

        if !safe_printable(&self.recovery.mode) {
            return Err(bad("recovery.mode"));
        }
        if !valid_vid_pid(&self.recovery.usb_vid_pid) {
            return Err(bad("recovery.usb_vid_pid"));
        }
        if !self.recovery.stock_backup_required {
            return Err(bad("recovery.stock_backup_required"));
        }

        if let Some(doc) = &self.qualification_doc {
            if doc.is_empty()
                || doc.starts_with('/')
                || doc.contains("..")
                || !doc
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"/_.-".contains(&b))
            {
                return Err(bad("qualification_doc"));
            }
        }

        Ok(())
    }

    pub fn validate_against_catalog(&self, catalog: &Catalog) -> Result<(), Error> {
        self.validate()?;
        let Some(entry) = catalog.exact(&self.id) else {
            return Err(bad("id (not registered in catalog)"));
        };
        if self.status == PortStatus::HardwareVerified
            && entry.native_debian.level != EvidenceLevel::HardwareVerified
        {
            return Err(bad(
                "status (hardware-verified requires hardware-verified catalog evidence)",
            ));
        }
        Ok(())
    }

    /// Returns `(first_512b_sector, limit_512b_sector)` for the kernel SCSI write guard.
    pub fn write_window_sectors(&self) -> (u64, u64) {
        let first = self.storage.start_512b + (self.storage.writable_offset_bytes / 512);
        let limit = first + (self.storage.writable_length_bytes / 512);
        (first, limit)
    }

    /// Renders `spiral-write-window.h` deterministically from the validated storage geometry.
    pub fn render_write_window_header(&self) -> String {
        let (first, limit) = self.write_window_sectors();
        format!(
            concat!(
                "/* SPDX-License-Identifier: GPL-2.0-only */\n",
                "#ifndef SPIRAL_WRITE_WINDOW_H\n",
                "#define SPIRAL_WRITE_WINDOW_H\n",
                "/* Linux block request positions are 512-byte sectors, including on 4K UFS. */\n",
                "#define SPIRAL_DATA_FIRST {first}ULL\n",
                "#define SPIRAL_DATA_LIMIT {limit}ULL\n",
                "static inline int spiral_data_window(unsigned long long pos,\n",
                "                                     unsigned long long nr)\n",
                "{{\n",
                "    return nr && pos >= SPIRAL_DATA_FIRST && pos < SPIRAL_DATA_LIMIT &&\n",
                "           nr <= SPIRAL_DATA_LIMIT - pos;\n",
                "}}\n",
                "#endif\n",
            ),
            first = first,
            limit = limit,
        )
    }

    /// Renders shell-safe `/etc/spiral-device.conf` for shared initramfs scripts.
    pub fn render_device_conf(&self, state_uuid: &str) -> Result<String, Error> {
        self.validate()?;
        let state_uuid = state_uuid.to_ascii_lowercase();
        if state_uuid.len() != 36
            || state_uuid == "00000000-0000-0000-0000-000000000000"
            || !state_uuid.bytes().enumerate().all(|(i, b)| match i {
                8 | 13 | 18 | 23 => b == b'-',
                _ => b.is_ascii_hexdigit(),
            })
        {
            return Err(bad("state_uuid"));
        }
        let dev_name = self
            .storage
            .device_node
            .strip_prefix("/dev/")
            .unwrap_or(&self.storage.device_node);
        let root_sizelimit = self.storage.sealed_root_bytes + self.storage.seal_area_bytes;
        let ota = match self.storage.ota_slot_b_offset_bytes {
            Some(offset) => format!(
                "SPIRAL_OTA_SLOT_A_OFFSET='0'\nSPIRAL_OTA_SLOT_B_OFFSET='{offset}'\nSPIRAL_OTA_SLOT_SIZE='{root_sizelimit}'\n"
            ),
            None => String::new(),
        };
        let compat_joined = self.devicetree.compatible.join("\\000") + "\\000";
        let wlan_mods = self.network.wlan_modules.join(" ");
        Ok(format!(
            "# Generated from devices/{mfr}/{slug_model}/port.json — do not edit by hand\n\
SPIRAL_DEVICE_MODEL='{model}'\n\
SPIRAL_DT_MODEL='{dt_model}'\n\
SPIRAL_DT_COMPAT_OCTAL='{compat_octal}'\n\
SPIRAL_PART_NAME='{part_name}'\n\
SPIRAL_PART_DEV='{part_dev}'\n\
SPIRAL_PART_DEV_NAME='{dev_name}'\n\
SPIRAL_STORAGE_BUS='{bus_dev}'\n\
SPIRAL_PART_START_512B='{start}'\n\
SPIRAL_PART_SIZE_512B='{size}'\n\
SPIRAL_SECTOR_SIZE='{sector}'\n\
SPIRAL_ROOT_SIZELIMIT='{root_limit}'\n\
SPIRAL_STATE_OFFSET='{state_off}'\n\
SPIRAL_STATE_LENGTH='{state_len}'\n\
SPIRAL_STATE_SECTORS_512B='{state_512}'\n\
SPIRAL_STATE_UUID='{state_uuid}'\n\
{ota}SPIRAL_SSH_PORT='{ssh_port}'\n\
SPIRAL_WIFI_IPV6='{wifi_ipv6}'\n\
SPIRAL_USB_IPV6='{usb_ipv6}'\n\
SPIRAL_WLAN_MODULES='{wlan_mods}'\n",
            mfr = self.id.manufacturer,
            slug_model = self.id.model.to_ascii_lowercase(),
            model = self.id.model,
            dt_model = self.devicetree.model,
            compat_octal = compat_joined,
            part_name = self.storage.partition_name,
            part_dev = self.storage.device_node,
            dev_name = dev_name,
            bus_dev = self.storage.bus_device,
            start = self.storage.start_512b,
            size = self.storage.size_512b,
            sector = self.storage.logical_block_size,
            root_limit = root_sizelimit,
            state_off = self.storage.writable_offset_bytes,
            state_len = self.storage.state_length_bytes,
            state_512 = self.storage.state_length_bytes / 512,
            ota = ota,
            state_uuid = state_uuid,
            ssh_port = self.network.ssh_port,
            wifi_ipv6 = self.network.wifi_link_local_ipv6,
            usb_ipv6 = self.network.usb_link_local_ipv6,
            wlan_mods = wlan_mods,
        ))
    }
}
