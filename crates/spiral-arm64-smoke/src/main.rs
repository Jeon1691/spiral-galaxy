// SPDX-License-Identifier: GPL-2.0-only
use std::{env, fs, io::Read, process::ExitCode};

const MODEL: &str = "Samsung Galaxy S8+ (SM-G955N)";
const DT_MODEL: &str = "/sys/firmware/devicetree/base/model";
const DT_COMPAT: &str = "/sys/firmware/devicetree/base/compatible";
const RELEASE: &str = "/proc/sys/kernel/osrelease";
const UPTIME: &str = "/proc/uptime";

fn read_limited(path: &str) -> Option<String> {
    let mut data = Vec::with_capacity(256);
    fs::File::open(path)
        .ok()?
        .take(513)
        .read_to_end(&mut data)
        .ok()?;
    if data.len() > 512 {
        return None;
    }
    String::from_utf8(data).ok()
}

fn target_identity(model: Option<&str>, compatible: Option<&str>) -> bool {
    model.map(|s| s.trim_end_matches('\0')) == Some(MODEL)
        && compatible.is_some_and(|s| s.split('\0').any(|id| id == "samsung,dream2lteks"))
        && compatible.is_some_and(|s| s.split('\0').any(|id| id == "samsung,exynos8895"))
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

fn run() -> Result<(), &'static str> {
    let mut args = env::args().skip(1);
    let vm = match args.next().as_deref() {
        None => false,
        Some("--vm") => true,
        _ => return Err("USAGE"),
    };
    if args.next().is_some() {
        return Err("USAGE");
    }
    if env::consts::OS != "linux" || env::consts::ARCH != "aarch64" {
        return Err("NOT_ARM64_LINUX");
    }
    let phone = target_identity(
        read_limited(DT_MODEL).as_deref(),
        read_limited(DT_COMPAT).as_deref(),
    );
    if vm == phone {
        return Err("TARGET_NOT_VERIFIED_FOR_SELECTED_MODE");
    }
    let kernel = read_limited(RELEASE).ok_or("KERNEL_READ_UNAVAILABLE")?;
    let kernel = kernel.trim();
    if kernel.is_empty()
        || !kernel
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b))
    {
        return Err("KERNEL_INVALID");
    }
    let uptime = uptime_seconds(&read_limited(UPTIME).ok_or("UPTIME_READ_UNAVAILABLE")?)
        .ok_or("UPTIME_INVALID")?;
    let (mode, model) = if vm {
        ("vm", "null")
    } else {
        ("hardware", "\"SM-G955N\"")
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
    fn exact_device_only() {
        let valid = "samsung,dream2lteks\0samsung,exynos8895\0";
        assert!(target_identity(Some(MODEL), Some(valid)));
        assert!(!target_identity(Some(MODEL), None));
        assert!(!target_identity(None, Some(valid)));
        assert!(!target_identity(
            Some("Samsung Galaxy S8 (SM-G950N)"),
            Some(valid)
        ));
        assert!(!target_identity(
            Some(MODEL),
            Some("samsung,dream2lte\0samsung,exynos8895\0")
        ));
        assert!(!target_identity(Some(MODEL), Some("samsung,dream2lteks\0")));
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
