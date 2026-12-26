// SPDX-License-Identifier: GPL-2.0-only
//! Manufacturer-agnostic CLI for SpiralGalaxy catalog lookups and device port validation.

use spiral_catalog::{Catalog, DeviceId, EvidenceLevel, PortProfile};
use std::{
    env,
    path::{Path, PathBuf},
    process::ExitCode,
};

fn usage() -> &'static str {
    "Usage:\n\
  spiralctl catalog list [--ports-dir <dir>]\n\
  spiralctl catalog lookup --manufacturer <m> --model <M> --market <K> [--ports-dir <dir>]\n\
  spiralctl port validate <port.json> [--ports-dir <dir>]\n\
  spiralctl port render <port.json> --state-uuid <uuid> [--ports-dir <dir>]\n\
  spiralctl port generate-header <port.json>\n\
  spiralctl port render-conf <port.json> --state-uuid <uuid>"
}

fn level_str(level: EvidenceLevel) -> &'static str {
    match level {
        EvidenceLevel::CatalogOnly => "catalog-only",
        EvidenceLevel::ExternalReport => "external-report",
        EvidenceLevel::HardwareVerified => "hardware-verified",
    }
}

fn default_ports_dir() -> PathBuf {
    PathBuf::from("catalog/ports")
}

fn take_opt(args: &[String], flag: &str) -> Result<Option<String>, String> {
    let mut found = None;
    let mut i = 0;
    while i < args.len() {
        if args[i] == flag {
            let val = args
                .get(i + 1)
                .ok_or_else(|| format!("missing value for {flag}"))?;
            if found.is_some() {
                return Err(format!("duplicate flag {flag}"));
            }
            found = Some(val.clone());
            i += 2;
        } else {
            i += 1;
        }
    }
    Ok(found)
}

fn run(args: &[String]) -> Result<ExitCode, String> {
    if args.len() < 2 {
        return Err(usage().to_owned());
    }
    match (args[0].as_str(), args[1].as_str()) {
        ("catalog", "list") => {
            let dir =
                take_opt(&args[2..], "--ports-dir")?.map_or_else(default_ports_dir, PathBuf::from);
            let catalog = Catalog::from_directory(&dir).map_err(|e| e.to_string())?;
            for d in catalog.list() {
                println!(
                    "{}/{}/{}\tfamily={}\tsoc={}\tarch={}\tlevel={}",
                    d.id.manufacturer,
                    d.id.market,
                    d.id.model,
                    d.family,
                    d.soc,
                    d.arch,
                    level_str(d.native_debian.level),
                );
            }
            Ok(ExitCode::SUCCESS)
        }
        ("catalog", "lookup") => {
            let rest = &args[2..];
            let manufacturer = take_opt(rest, "--manufacturer")?
                .ok_or_else(|| "missing --manufacturer".to_owned())?;
            let model = take_opt(rest, "--model")?.ok_or_else(|| "missing --model".to_owned())?;
            let market =
                take_opt(rest, "--market")?.ok_or_else(|| "missing --market".to_owned())?;
            let dir = take_opt(rest, "--ports-dir")?.map_or_else(default_ports_dir, PathBuf::from);
            let catalog = Catalog::from_directory(&dir).map_err(|e| e.to_string())?;
            let id = DeviceId {
                manufacturer,
                model,
                market,
            };
            match catalog.exact(&id) {
                Some(d) => {
                    println!(
                        "MATCH {}/{}/{} family={} soc={} arch={} level={}",
                        d.id.manufacturer,
                        d.id.market,
                        d.id.model,
                        d.family,
                        d.soc,
                        d.arch,
                        level_str(d.native_debian.level),
                    );
                    Ok(ExitCode::SUCCESS)
                }
                None => {
                    eprintln!(
                        "HOLD: no exact catalog match for {}/{}/{}",
                        id.manufacturer, id.market, id.model
                    );
                    Ok(ExitCode::from(2))
                }
            }
        }
        ("port", "validate" | "render") => {
            let profile_path = args
                .get(2)
                .ok_or_else(|| "missing <port.json>".to_owned())?;
            let dir =
                take_opt(&args[3..], "--ports-dir")?.map_or_else(default_ports_dir, PathBuf::from);
            let catalog = Catalog::from_directory(&dir).map_err(|e| e.to_string())?;
            let profile =
                PortProfile::from_file(Path::new(profile_path)).map_err(|e| e.to_string())?;
            profile
                .validate_against_catalog(&catalog)
                .map_err(|e| e.to_string())?;
            let (first, limit) = profile.write_window_sectors();
            if args[1] == "render" {
                let uuid = take_opt(&args[3..], "--state-uuid")?
                    .ok_or_else(|| "missing --state-uuid".to_owned())?;
                let conf = profile
                    .render_device_conf(&uuid)
                    .map_err(|e| e.to_string())?;
                let bundle = serde_json::json!({
                    "write_window_512b": [first, limit],
                    "write_window_header": profile.render_write_window_header(),
                    "device_conf": conf,
                });
                println!("{bundle}");
                return Ok(ExitCode::SUCCESS);
            }
            println!(
                "PORT_PROFILE_OK {}/{}/{} status={:?} write_window_512b=[{}, {})",
                profile.id.manufacturer,
                profile.id.market,
                profile.id.model,
                profile.status,
                first,
                limit
            );
            Ok(ExitCode::SUCCESS)
        }
        ("port", "generate-header") => {
            let profile_path = args
                .get(2)
                .ok_or_else(|| "missing <port.json>".to_owned())?;
            let profile =
                PortProfile::from_file(Path::new(profile_path)).map_err(|e| e.to_string())?;
            print!("{}", profile.render_write_window_header());
            Ok(ExitCode::SUCCESS)
        }
        ("port", "render-conf") => {
            let profile_path = args
                .get(2)
                .ok_or_else(|| "missing <port.json>".to_owned())?;
            let uuid = take_opt(&args[3..], "--state-uuid")?
                .ok_or_else(|| "missing --state-uuid".to_owned())?;
            let profile =
                PortProfile::from_file(Path::new(profile_path)).map_err(|e| e.to_string())?;
            let conf = profile
                .render_device_conf(&uuid)
                .map_err(|e| e.to_string())?;
            print!("{conf}");
            Ok(ExitCode::SUCCESS)
        }
        _ => Err(usage().to_owned()),
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    match run(&args) {
        Ok(code) => code,
        Err(msg) => {
            eprintln!("spiralctl: {msg}");
            ExitCode::FAILURE
        }
    }
}
