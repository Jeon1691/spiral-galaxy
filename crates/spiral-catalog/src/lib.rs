//! Offline inventory only. Recognition is not boot, recovery or install approval.

pub mod port;
pub use port::{BootFormat, PortProfile, PortStatus, SparseFormat};

use serde::Deserialize;
use std::{
    collections::HashMap,
    fmt, fs,
    path::{Path, PathBuf},
};

#[derive(Debug, Clone, PartialEq, Eq, Hash, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DeviceId {
    pub manufacturer: String,
    pub model: String,
    pub market: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum EvidenceLevel {
    CatalogOnly,
    ExternalReport,
    HardwareVerified,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Evidence {
    pub level: EvidenceLevel,
    pub sources: Vec<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Device {
    pub id: DeviceId,
    pub family: String,
    pub soc: String,
    pub arch: String,
    /// Identification references are not reports of Debian running.
    pub identity_sources: Vec<String>,
    pub native_debian: Evidence,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    schema: u32,
    manufacturer: String,
    devices: Vec<Device>,
}

#[derive(Debug, Default)]
pub struct Catalog {
    records: HashMap<DeviceId, Device>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Read(String),
    Json(String),
    UnsupportedSchema(u32),
    InvalidField {
        device_index: Option<usize>,
        field: &'static str,
    },
    File {
        path: PathBuf,
        error: Box<Error>,
    },
    Duplicate(DeviceId),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Read(message) | Self::Json(message) => f.write_str(message),
            Self::UnsupportedSchema(version) => write!(f, "unsupported manifest schema {version}"),
            Self::InvalidField {
                device_index: Some(index),
                field,
            } => {
                write!(f, "invalid devices[{index}].{field}")
            }
            Self::InvalidField {
                device_index: None,
                field,
            } => write!(f, "invalid {field}"),
            Self::File { path, error } => write!(f, "{}: {error}", path.display()),
            Self::Duplicate(id) => write!(
                f,
                "duplicate model: {}/{}/{}",
                id.manufacturer, id.market, id.model
            ),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::File { error, .. } => Some(error),
            _ => None,
        }
    }
}

fn at_file(path: &Path, error: Error) -> Error {
    Error::File {
        path: path.to_path_buf(),
        error: Box::new(error),
    }
}

impl Catalog {
    /// Reads data-only JSON manifests from a trusted local directory. Symlink
    /// entries are ignored, and source URLs are never fetched.
    pub fn from_directory(path: &Path) -> Result<Self, Error> {
        let mut paths = Vec::new();
        for entry in fs::read_dir(path).map_err(|e| at_file(path, Error::Read(e.to_string())))? {
            let entry = entry.map_err(|e| at_file(path, Error::Read(e.to_string())))?;
            let candidate = entry.path();
            if candidate.extension().is_some_and(|ext| ext == "json")
                && entry
                    .file_type()
                    .map_err(|e| at_file(&candidate, Error::Read(e.to_string())))?
                    .is_file()
            {
                paths.push(candidate);
            }
        }
        paths.sort();
        let mut catalog = Self::default();
        for path in paths {
            let input = fs::read_to_string(&path)
                .map_err(|e| at_file(&path, Error::Read(e.to_string())))?;
            catalog
                .add_manifest(&input, Some(&path))
                .map_err(|error| at_file(&path, error))?;
        }
        Ok(catalog)
    }

    pub fn from_manifests<'a>(inputs: impl IntoIterator<Item = &'a str>) -> Result<Self, Error> {
        let mut catalog = Self::default();
        for input in inputs {
            catalog.add_manifest(input, None)?;
        }
        Ok(catalog)
    }

    fn add_manifest(&mut self, input: &str, path: Option<&Path>) -> Result<(), Error> {
        let manifest: Manifest =
            serde_json::from_str(input).map_err(|e| Error::Json(e.to_string()))?;
        if manifest.schema != 1 {
            return Err(Error::UnsupportedSchema(manifest.schema));
        }
        let invalid_root = |field| Error::InvalidField {
            device_index: None,
            field,
        };
        if !slug(&manifest.manufacturer) {
            return Err(invalid_root("manufacturer"));
        }
        if let Some(path) = path {
            if path.file_stem().and_then(std::ffi::OsStr::to_str)
                != Some(manifest.manufacturer.as_str())
            {
                return Err(invalid_root("manufacturer (must match the file name)"));
            }
        }
        if manifest.devices.is_empty() {
            return Err(invalid_root("devices"));
        }
        for (index, entry) in manifest.devices.into_iter().enumerate() {
            let checks = [
                (
                    entry.id.manufacturer == manifest.manufacturer,
                    "id.manufacturer",
                ),
                (identity_part(&entry.id.model), "id.model"),
                (identity_part(&entry.id.market), "id.market"),
                (slug(&entry.family), "family"),
                (slug(&entry.soc), "soc"),
                (entry.arch == "aarch64", "arch"),
                (
                    entry.identity_sources.iter().all(|s| source_ref(s)),
                    "identity_sources",
                ),
                (
                    match entry.native_debian.level {
                        EvidenceLevel::CatalogOnly => entry.native_debian.sources.is_empty(),
                        EvidenceLevel::ExternalReport | EvidenceLevel::HardwareVerified => {
                            !entry.native_debian.sources.is_empty()
                                && entry.native_debian.sources.iter().all(|s| source_ref(s))
                        }
                    },
                    "native_debian.sources",
                ),
            ];
            if let Some((_, field)) = checks.into_iter().find(|(valid, _)| !valid) {
                return Err(Error::InvalidField {
                    device_index: Some(index),
                    field,
                });
            }
            let id = entry.id.clone();
            match self.records.entry(id) {
                std::collections::hash_map::Entry::Vacant(slot) => {
                    slot.insert(entry);
                }
                std::collections::hash_map::Entry::Occupied(slot) => {
                    return Err(Error::Duplicate(slot.key().clone()));
                }
            }
        }
        Ok(())
    }

    /// Case-sensitive, exact identity only. Family and SoC are not aliases.
    pub fn exact(&self, id: &DeviceId) -> Option<&Device> {
        self.records.get(id)
    }

    /// Returns all registered devices in deterministic sorted order.
    pub fn list(&self) -> Vec<&Device> {
        let mut out: Vec<&Device> = self.records.values().collect();
        out.sort_by(|a, b| {
            (
                a.id.manufacturer.as_str(),
                a.id.market.as_str(),
                a.id.model.as_str(),
            )
                .cmp(&(
                    b.id.manufacturer.as_str(),
                    b.id.market.as_str(),
                    b.id.model.as_str(),
                ))
        });
        out
    }
}

pub(crate) fn slug(value: &str) -> bool {
    !value.is_empty()
        && value
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
}

pub(crate) fn identity_part(value: &str) -> bool {
    !value.is_empty()
        && value.bytes().all(|byte| {
            byte.is_ascii_uppercase() || byte.is_ascii_digit() || byte == b'-' || byte == b'_'
        })
}

// Basic hygiene for inert source references, not URL resolution or proof of accuracy.
fn source_ref(value: &str) -> bool {
    let Some(rest) = value.strip_prefix("https://") else {
        return false;
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or_default();
    !authority.is_empty()
        && !authority.contains('@')
        && authority.bytes().any(|byte| byte.is_ascii_alphanumeric())
        && !rest
            .chars()
            .any(|ch| ch.is_whitespace() || ch.is_control() || ch == '\\')
}
