// SPDX-License-Identifier: GPL-2.0-only
//! Minimal ARM64 hardware/VM identity smoke probe supporting any SpiralGalaxy device port.

use std::{env, fs, io::Read, process::ExitCode};

const DEFAULT_MODEL_ID: &str = "SM-G955N";
const DEFAULT_DT_MODEL: &str = "Samsung Galaxy S8+ (SM-G955N)";
const DEFAULT_DT_COMPAT: &[&str] = &["samsung,dream2lteks", "samsung,exynos8895"];
const DEFAULT_CONF_PATH: &str = "/etc/spiral-device.conf";

const DT_MODEL_PATH: &str = "/sys/firmware/devicetree/base/model";
const DT_COMPAT_PATH: &str = "/sys/firmware/devicetree/base/compatible";
const RELEASE_PATH: &str = "/proc/sys/kernel/osrelease";
const UPTIME_PATH: &str = "/proc/uptime";

#[derive(Debug, Clone, PartialEq, Eq)]
struct TargetSpec {
    model_id: String,
    dt_model: String,
    dt_compat: Vec<String>,
}

impl TargetSpec {
    fn default_g955n() -> Self {
        Self {
            model_id: DEFAULT_MODEL_ID.to_owned(),
            dt_model: DEFAULT_DT_MODEL.to_owned(),
            dt_compat: DEFAULT_DT_COMPAT.iter().map(|s| (*s).to_owned()).collect(),
        }
    }

    fn validate(&self) -> Result<(), &'static str> {
        if self.model_id.is_empty()
            || !self
                .model_id
                .bytes()
                .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
        {
            return Err("TARGET_MODEL_INVALID");
        }
        if self.dt_model.is_empty() || self.dt_model.bytes().any(|b| !(0x20..=0x7e).contains(&b)) {
            return Err("TARGET_DT_MODEL_INVALID");
        }
        if self.dt_compat.is_empty()
            || self.dt_compat.iter().any(|c| {
                c.is_empty()
                    || !c
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b",._-".contains(&b))
            })
        {
            return Err("TARGET_DT_COMPAT_INVALID");
        }
        Ok(())
    }
}

fn read_limited(path: &str) -> Option<String> {
    let mut data = Vec::with_capacity(256);
    fs::File::open(path)
        .ok()?
        .take(4097)
        .read_to_end(&mut data)
        .ok()?;
    if data.len() > 4096 {
        return None;
    }
    String::from_utf8(data).ok()
}

fn parse_device_conf(content: &str) -> Result<TargetSpec, &'static str> {
    let mut model_id = None;
    let mut dt_model = None;
    let mut compat_octal = None;

    for raw_line in content.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((k, v)) = line.split_once('=') else {
            continue;
        };
        let val = v.trim();
        let val = val
            .strip_prefix('\'')
            .and_then(|s| s.strip_suffix('\''))
            .unwrap_or(val);
        match k.trim() {
            "SPIRAL_DEVICE_MODEL" => model_id = Some(val.to_owned()),
            "SPIRAL_DT_MODEL" => dt_model = Some(val.to_owned()),
            "SPIRAL_DT_COMPAT_OCTAL" => compat_octal = Some(val.to_owned()),
            _ => {}
        }
    }

    let compat: Vec<String> = compat_octal
        .ok_or("CONF_MISSING_COMPAT")?
        .split("\\000")
        .filter(|s| !s.is_empty())
        .map(ToOwned::to_owned)
        .collect();

    let spec = TargetSpec {
        model_id: model_id.ok_or("CONF_MISSING_MODEL")?,
        dt_model: dt_model.ok_or("CONF_MISSING_DT_MODEL")?,
        dt_compat: compat,
    };
    spec.validate()?;
    Ok(spec)
}

fn target_identity(spec: &TargetSpec, model: Option<&str>, compatible: Option<&str>) -> bool {
    if model.map(|s| s.trim_end_matches('\0')) != Some(spec.dt_model.as_str()) {
        return false;
    }
    let Some(compat) = compatible else {
        return false;
    };
    spec.dt_compat
        .iter()
        .all(|expected| compat.split('\0').any(|id| id == expected.as_str()))
}

fn uptime_seconds(value: &str) -> Option<u64> {
    let first = value.split_ascii_whitespace().next()?;
    let (secs, frac) = first.split_once('.')?;
    if secs.is_empty()
        || frac.is_empty()
        || !secs.bytes().chain(frac.bytes()).all(|b| b.is_ascii_digit())
    {
        return None;
    }
    secs.parse().ok()
}

fn parse_args<I: IntoIterator<Item = String>>(args: I) -> Result<(bool, TargetSpec), &'static str> {
    let mut vm = false;
    let mut conf_path: Option<String> = None;
    let mut model_id: Option<String> = None;
    let mut dt_model: Option<String> = None;
    let mut dt_compat: Vec<String> = Vec::new();

    let mut it = args.into_iter();
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--vm" => vm = true,
            "--conf" => conf_path = Some(it.next().ok_or("USAGE")?),
            "--model" => model_id = Some(it.next().ok_or("USAGE")?),
            "--dt-model" => dt_model = Some(it.next().ok_or("USAGE")?),
            "--dt-compat" => dt_compat.push(it.next().ok_or("USAGE")?),
            _ => return Err("USAGE"),
        }
    }

    let explicit_flags = model_id.is_some() || dt_model.is_some() || !dt_compat.is_empty();
    let spec = if explicit_flags {
        if conf_path.is_some() {
            return Err("USAGE");
        }
        let s = TargetSpec {
            model_id: model_id.ok_or("USAGE")?,
            dt_model: dt_model.ok_or("USAGE")?,
            dt_compat,
        };
        s.validate()?;
        s
    } else if let Some(path) = conf_path {
        let content = read_limited(&path).ok_or("CONF_READ_UNAVAILABLE")?;
        parse_device_conf(&content)?
    } else if let Some(content) = read_limited(DEFAULT_CONF_PATH) {
        parse_device_conf(&content)?
    } else {
        TargetSpec::default_g955n()
    };

    Ok((vm, spec))
}

fn run() -> Result<(), &'static str> {
    let (vm, spec) = parse_args(env::args().skip(1))?;
    if env::consts::OS != "linux" || env::consts::ARCH != "aarch64" {
        return Err("NOT_ARM64_LINUX");
    }
    let phone = target_identity(
        &spec,
        read_limited(DT_MODEL_PATH).as_deref(),
        read_limited(DT_COMPAT_PATH).as_deref(),
    );
    if vm == phone {
        return Err("TARGET_NOT_VERIFIED_FOR_SELECTED_MODE");
    }
    let kernel = read_limited(RELEASE_PATH).ok_or("KERNEL_READ_UNAVAILABLE")?;
    let kernel = kernel.trim();
    if kernel.is_empty()
        || !kernel
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b))
    {
        return Err("KERNEL_INVALID");
    }
    let uptime = uptime_seconds(&read_limited(UPTIME_PATH).ok_or("UPTIME_READ_UNAVAILABLE")?)
        .ok_or("UPTIME_INVALID")?;
    let (mode, model) = if vm {
        ("vm", "null".to_owned())
    } else {
        ("hardware", format!("\"{}\"", spec.model_id))
    };
    println!(
        "{{\"schema_version\":1,\"probe\":\"spiral-arm64-smoke\",\"mode\":\"{mode}\",\"model\":{model},\"os\":\"linux\",\"arch\":\"aarch64\",\"kernel\":\"{kernel}\",\"uptime_seconds\":{uptime}}}"
    );
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("SPIRAL_ARM64_SMOKE: {err}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_device_only_default_g955n() {
        let spec = TargetSpec::default_g955n();
        let valid = "samsung,dream2lteks\0samsung,exynos8895\0";
        assert!(target_identity(&spec, Some(DEFAULT_DT_MODEL), Some(valid)));
        assert!(!target_identity(&spec, Some(DEFAULT_DT_MODEL), None));
        assert!(!target_identity(&spec, None, Some(valid)));
        assert!(!target_identity(
            &spec,
            Some("Samsung Galaxy S8 (SM-G950N)"),
            Some(valid)
        ));
        assert!(!target_identity(
            &spec,
            Some(DEFAULT_DT_MODEL),
            Some("samsung,dream2lte\0samsung,exynos8895\0")
        ));
        assert!(!target_identity(
            &spec,
            Some(DEFAULT_DT_MODEL),
            Some("samsung,dream2lteks\0")
        ));
    }

    #[test]
    fn supports_arbitrary_device_via_conf_or_cli() {
        let conf = "\
SPIRAL_DEVICE_MODEL='SM-G988N'
SPIRAL_DT_MODEL='Samsung Galaxy S20 Ultra (SM-G988N)'
SPIRAL_DT_COMPAT_OCTAL='samsung,z3q\\000qcom,sm8250\\000'
";
        let spec = parse_device_conf(conf).unwrap();
        assert_eq!(spec.model_id, "SM-G988N");
        assert!(target_identity(
            &spec,
            Some("Samsung Galaxy S20 Ultra (SM-G988N)\0"),
            Some("samsung,z3q\0qcom,sm8250\0")
        ));
        assert!(!target_identity(
            &spec,
            Some(DEFAULT_DT_MODEL),
            Some("samsung,dream2lteks\0samsung,exynos8895\0")
        ));

        let (vm, cli_spec) = parse_args(
            [
                "--vm",
                "--model",
                "PIXEL-6",
                "--dt-model",
                "Google Pixel 6",
                "--dt-compat",
                "google,oriole",
                "--dt-compat",
                "google,gs101",
            ]
            .into_iter()
            .map(ToOwned::to_owned),
        )
        .unwrap();
        assert!(vm);
        assert_eq!(cli_spec.model_id, "PIXEL-6");
        assert_eq!(cli_spec.dt_compat, vec!["google,oriole", "google,gs101"]);
    }

    #[test]
    fn rejects_invalid_target_model_characters() {
        assert!(parse_args(
            [
                "--model",
                "bad\"json",
                "--dt-model",
                "Some Phone",
                "--dt-compat",
                "vendor,board"
            ]
            .into_iter()
            .map(ToOwned::to_owned)
        )
        .is_err());
    }

    #[test]
    fn parse_uptime_without_defaulting_missing_to_zero() {
        assert_eq!(uptime_seconds("42.20 130.00\n"), Some(42));
        assert_eq!(uptime_seconds("0.01 0.03"), Some(0));
        assert_eq!(uptime_seconds("42.x"), None);
        assert_eq!(uptime_seconds("42."), None);
        assert_eq!(uptime_seconds(""), None);
    }
}
