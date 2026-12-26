use spiral_catalog::{Catalog, DeviceId, Error, EvidenceLevel};
use std::path::Path;

const SAMSUNG: &str = include_str!("../../../catalog/ports/samsung.json");
const EXAMPLE: &str = include_str!("../../../fixtures/catalog/example-labs.json");

fn id(manufacturer: &str, model: &str, market: &str) -> DeviceId {
    DeviceId {
        manufacturer: manufacturer.to_owned(),
        model: model.to_owned(),
        market: market.to_owned(),
    }
}

#[test]
fn loads_only_real_catalog_records_without_confirming_support() {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../catalog/ports");
    let catalog = Catalog::from_directory(&path).unwrap();
    let s8 = catalog.exact(&id("samsung", "SM-G950N", "KR")).unwrap();
    let s20 = catalog.exact(&id("samsung", "SM-G988N", "KR")).unwrap();
    assert_eq!(s8.native_debian.level, EvidenceLevel::ExternalReport);
    assert_eq!(s20.native_debian.level, EvidenceLevel::HardwareVerified);
    assert!(catalog
        .exact(&id("example-labs", "SM-G950N", "KR"))
        .is_none());
}

#[test]
fn adds_another_vendor_without_dispatch_code_and_keeps_model_ids_separate() {
    let catalog = Catalog::from_manifests([SAMSUNG, EXAMPLE]).unwrap();
    assert_eq!(
        catalog
            .exact(&id("example-labs", "SM-G950N", "KR"))
            .unwrap()
            .soc,
        "synthetic-soc"
    );
    assert_eq!(
        catalog.exact(&id("samsung", "SM-G950N", "KR")).unwrap().soc,
        "exynos8895"
    );
}

#[test]
fn never_falls_back_to_family_other_market_or_unknown_variant() {
    let catalog = Catalog::from_manifests([SAMSUNG]).unwrap();
    for input in [
        id("samsung", "SM-G988B", "KR"),
        id("samsung", "SM-G988N", "GLOBAL"),
        id("samsung", "galaxy-s20-ultra", "KR"),
        id("a-different-vendor", "SM-G988N", "KR"),
    ] {
        assert!(
            catalog.exact(&input).is_none(),
            "unexpected match: {input:?}"
        );
    }
}

#[test]
fn rejects_duplicate_identity_across_manifests() {
    assert_eq!(
        Catalog::from_manifests([SAMSUNG, SAMSUNG]).unwrap_err(),
        Error::Duplicate(id("samsung", "SM-G950N", "KR"))
    );
}

#[test]
fn rejects_misfiled_manufacturer() {
    let invalid = modified(
        "/devices/0/id/manufacturer",
        serde_json::json!("another-vendor"),
    );
    assert_eq!(
        Catalog::from_manifests([invalid.as_str()]).unwrap_err(),
        Error::InvalidField {
            device_index: Some(0),
            field: "id.manufacturer"
        }
    );
}

#[test]
fn rejects_unknown_schema_and_write_metadata() {
    let wrong_version = EXAMPLE.replace("\"schema\": 1", "\"schema\": 2");
    assert_eq!(
        Catalog::from_manifests([wrong_version.as_str()]).unwrap_err(),
        Error::UnsupportedSchema(2)
    );
    let write_field = EXAMPLE.replacen("\"family\":", "\"install\": true, \"family\":", 1);
    assert!(matches!(
        Catalog::from_manifests([write_field.as_str()]),
        Err(Error::Json(_))
    ));
}

#[cfg(unix)]
#[test]
fn discovers_added_manufacturer_file_without_changing_the_library() {
    use std::{
        fs,
        os::unix::fs::symlink,
        time::{SystemTime, UNIX_EPOCH},
    };
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!("spiral-catalog-{}-{stamp}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("samsung.json"), SAMSUNG).unwrap();
    fs::write(dir.join("example-labs.json"), EXAMPLE).unwrap();
    fs::write(dir.join("not-a-manifest.txt"), "invalid").unwrap();
    symlink(dir.join("not-a-manifest.txt"), dir.join("ignore.json")).unwrap();
    let result = Catalog::from_directory(&dir);
    fs::remove_dir_all(&dir).unwrap();
    let catalog = result.unwrap();
    assert!(catalog.exact(&id("samsung", "SM-G950N", "KR")).is_some());
    assert!(catalog
        .exact(&id("example-labs", "SM-G950N", "KR"))
        .is_some());
}

fn modified(pointer: &str, value: serde_json::Value) -> String {
    let mut input: serde_json::Value = serde_json::from_str(EXAMPLE).unwrap();
    *input.pointer_mut(pointer).expect(pointer) = value;
    input.to_string()
}

#[test]
fn rejects_noncanonical_model_and_market_on_load() {
    for (pointer, value) in [
        ("/devices/0/id/model", "sm-g950n"),
        ("/devices/0/id/market", "kr"),
        ("/devices/0/id/model", " SM-G950N"),
        ("/devices/0/id/model", "SM/G950N"),
    ] {
        let input = modified(pointer, serde_json::json!(value));
        assert!(
            Catalog::from_manifests([input.as_str()]).is_err(),
            "{pointer}: {value}"
        );
    }
}

#[test]
fn does_not_coerce_lowercase_queries() {
    let catalog = Catalog::from_manifests([SAMSUNG]).unwrap();
    assert!(catalog.exact(&id("samsung", "sm-g950n", "KR")).is_none());
    assert!(catalog.exact(&id("samsung", "SM-G950N", "kr")).is_none());
}

#[test]
fn keeps_identification_sources_out_of_native_debian_evidence() {
    let with_identity = modified(
        "/devices/0/identity_sources",
        serde_json::json!(["https://example.invalid/model"]),
    );
    let catalog = Catalog::from_manifests([with_identity.as_str()]).unwrap();
    let sample = catalog
        .exact(&id("example-labs", "SM-G950N", "KR"))
        .unwrap();
    assert_eq!(sample.native_debian.level, EvidenceLevel::CatalogOnly);
    assert!(sample.native_debian.sources.is_empty());
    assert_eq!(sample.identity_sources.len(), 1);
    let input = modified(
        "/devices/0/native_debian/sources",
        serde_json::json!(["https://example.invalid/model"]),
    );
    assert!(Catalog::from_manifests([input.as_str()]).is_err());
}

#[test]
fn rejects_empty_or_unusable_sources_for_external_reports() {
    for sources in [
        serde_json::json!([]),
        serde_json::json!([" "]),
        serde_json::json!(["https://"]),
        serde_json::json!(["file:///model"]),
        serde_json::json!(["https://example.invalid/source", ""]),
    ] {
        let input = modified(
            "/devices/0/native_debian",
            serde_json::json!({"level":"external-report", "sources":sources}),
        );
        assert!(
            Catalog::from_manifests([input.as_str()]).is_err(),
            "{input}"
        );
    }
}

#[test]
fn rejects_empty_manifest_and_malformed_platform_metadata() {
    for (pointer, value) in [
        ("/devices", serde_json::json!([])),
        ("/manufacturer", serde_json::json!("Samsung")),
        ("/devices/0/family", serde_json::json!("Mixed Case")),
        ("/devices/0/soc", serde_json::json!("")),
        ("/devices/0/arch", serde_json::json!("x86_64")),
    ] {
        let input = modified(pointer, value);
        assert!(
            Catalog::from_manifests([input.as_str()]).is_err(),
            "{pointer}"
        );
    }
}

#[test]
fn rejects_unknown_fields_at_each_manifest_level() {
    for pointer in [
        "",
        "/devices/0",
        "/devices/0/id",
        "/devices/0/native_debian",
    ] {
        let mut input: serde_json::Value = serde_json::from_str(EXAMPLE).unwrap();
        input
            .pointer_mut(pointer)
            .unwrap()
            .as_object_mut()
            .unwrap()
            .insert("unexpected".into(), serde_json::json!(true));
        assert!(
            matches!(
                Catalog::from_manifests([input.to_string().as_str()]),
                Err(Error::Json(_))
            ),
            "{pointer}"
        );
    }
}

#[test]
fn rejects_invalid_identity_reference_without_promoting_a_record() {
    let input = modified(
        "/devices/0/identity_sources",
        serde_json::json!(["https:///missing-host"]),
    );
    assert_eq!(
        Catalog::from_manifests([input.as_str()]).unwrap_err(),
        Error::InvalidField {
            device_index: Some(0),
            field: "identity_sources"
        }
    );
}

#[test]
fn directory_errors_identify_file_and_failed_rule() {
    use std::{
        fs,
        time::{SystemTime, UNIX_EPOCH},
    };
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!("spiral-errors-{}-{stamp}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let wrong_name = dir.join("other.json");
    fs::write(&wrong_name, EXAMPLE).unwrap();
    let wrong_name_result = Catalog::from_directory(&dir);
    fs::remove_file(&wrong_name).unwrap();

    let path = dir.join("example-labs.json");
    fs::write(
        &path,
        modified("/devices/0/id/market", serde_json::json!("kr")),
    )
    .unwrap();
    let wrong_market_result = Catalog::from_directory(&dir);
    fs::write(&path, "{").unwrap();
    let malformed_result = Catalog::from_directory(&dir);
    fs::remove_dir_all(&dir).unwrap();

    assert_eq!(
        wrong_name_result.unwrap_err(),
        Error::File {
            path: wrong_name,
            error: Box::new(Error::InvalidField {
                device_index: None,
                field: "manufacturer (must match the file name)"
            }),
        }
    );
    let err = wrong_market_result.unwrap_err();
    assert_eq!(
        err,
        Error::File {
            path: path.clone(),
            error: Box::new(Error::InvalidField {
                device_index: Some(0),
                field: "id.market"
            })
        }
    );
    assert!(err
        .to_string()
        .contains("example-labs.json: invalid devices[0].id.market"));
    assert!(matches!(malformed_result.unwrap_err(), Error::File {
        path: found, error
    } if found == path && matches!(*error, Error::Json(_))));
}

#[test]
fn validates_real_sm_g955n_port_profile_and_matches_committed_header() {
    use spiral_catalog::{PortProfile, PortStatus};

    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let catalog = Catalog::from_directory(&root.join("catalog/ports")).unwrap();
    let g955n = catalog.exact(&id("samsung", "SM-G955N", "KR")).unwrap();
    assert_eq!(g955n.native_debian.level, EvidenceLevel::HardwareVerified);

    let profile = PortProfile::from_file(&root.join("devices/samsung/sm-g955n/port.json")).unwrap();
    assert_eq!(profile.status, PortStatus::HardwareVerified);
    profile.validate_against_catalog(&catalog).unwrap();
    assert_eq!(profile.write_window_sectors(), (12053504, 30927872));

    let committed_header = std::fs::read_to_string(
        root.join("devices/samsung/sm-g955n/kernel/patches/spiral-write-window.h"),
    )
    .unwrap();
    assert_eq!(profile.render_write_window_header(), committed_header);

    let conf = profile
        .render_device_conf("00000000-0000-4000-8000-000000000001")
        .unwrap();
    assert!(conf.contains("SPIRAL_DEVICE_MODEL='SM-G955N'"));
    assert!(conf.contains("SPIRAL_STORAGE_BUS='11120000.ufs'"));
    assert!(conf.contains("SPIRAL_WLAN_MODULES='pcie-exynos8895 brcmfmac'"));
}

#[test]
fn validates_real_sm_g988n_port_profile_and_matches_committed_header() {
    use spiral_catalog::{PortProfile, PortStatus};

    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let catalog = Catalog::from_directory(&root.join("catalog/ports")).unwrap();
    let g988n = catalog.exact(&id("samsung", "SM-G988N", "KR")).unwrap();
    assert_eq!(g988n.native_debian.level, EvidenceLevel::HardwareVerified);

    let profile = PortProfile::from_file(&root.join("devices/samsung/sm-g988n/port.json")).unwrap();
    assert_eq!(profile.status, PortStatus::HardwareVerified);
    profile.validate_against_catalog(&catalog).unwrap();
    assert_eq!(profile.write_window_sectors(), (26218496, 42995712));

    let committed_header = std::fs::read_to_string(
        root.join("devices/samsung/sm-g988n/kernel/patches/spiral-write-window.h"),
    )
    .unwrap();
    assert_eq!(profile.render_write_window_header(), committed_header);

    let conf = profile
        .render_device_conf("85f161fa-1ba2-46db-9da2-e6760fed9f44")
        .unwrap();
    assert!(conf.contains("SPIRAL_DEVICE_MODEL='SM-G988N'"));
    assert!(conf.contains("SPIRAL_PART_NAME='userdata'"));
    assert!(conf.contains("SPIRAL_PART_DEV='/dev/sda37'"));
    assert!(conf.contains("SPIRAL_STORAGE_BUS='1d84000.ufshc'"));
    assert!(conf.contains("SPIRAL_WLAN_MODULES='brcmfmac brcmfmac-wcc'"));
}

#[test]
fn validates_real_sm_g991n_port_profile_and_matches_committed_header() {
    use spiral_catalog::{PortProfile, PortStatus};

    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let catalog = Catalog::from_directory(&root.join("catalog/ports")).unwrap();
    let g991n = catalog.exact(&id("samsung", "SM-G991N", "KR")).unwrap();
    assert_eq!(g991n.native_debian.level, EvidenceLevel::HardwareVerified);

    let profile = PortProfile::from_file(&root.join("devices/samsung/sm-g991n/port.json")).unwrap();
    assert_eq!(profile.status, PortStatus::HardwareVerified);
    profile.validate_against_catalog(&catalog).unwrap();
    assert_eq!(profile.write_window_sectors(), (29179904, 48054272));

    let committed_header = std::fs::read_to_string(
        root.join("devices/samsung/sm-g991n/kernel/patches/spiral-write-window.h"),
    )
    .unwrap();
    assert_eq!(profile.render_write_window_header(), committed_header);

    let conf = profile
        .render_device_conf("9910e210-5a21-4f88-9b34-01552100a001")
        .unwrap();
    assert!(conf.contains("SPIRAL_DEVICE_MODEL='SM-G991N'"));
    assert!(conf.contains("SPIRAL_PART_NAME='userdata'"));
    assert!(conf.contains("SPIRAL_PART_DEV='/dev/sda34'"));
    assert!(conf.contains("SPIRAL_STORAGE_BUS='13100000.ufs'"));
    assert!(conf.contains("SPIRAL_WLAN_MODULES=''"));
}

#[test]
fn validates_real_pixel_10_port_profile_and_matches_committed_header() {
    use spiral_catalog::{PortProfile, PortStatus};

    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let catalog = Catalog::from_directory(&root.join("catalog/ports")).unwrap();
    let p10 = catalog.exact(&id("google", "PIXEL-10", "GLOBAL")).unwrap();
    assert_eq!(p10.native_debian.level, EvidenceLevel::HardwareVerified);

    let profile = PortProfile::from_file(&root.join("devices/google/pixel-10/port.json")).unwrap();
    assert_eq!(profile.status, PortStatus::HardwareVerified);
    profile.validate_against_catalog(&catalog).unwrap();
    assert_eq!(profile.write_window_sectors(), (38881072, 55658288));

    let committed_header = std::fs::read_to_string(
        root.join("devices/google/pixel-10/kernel/patches/spiral-write-window.h"),
    )
    .unwrap();
    assert_eq!(profile.render_write_window_header(), committed_header);

    let conf = profile
        .render_device_conf("661e8558-1dfd-48ed-a902-4962d95a774a")
        .unwrap();
    assert!(conf.contains("SPIRAL_DEVICE_MODEL='PIXEL-10'"));
    assert!(conf.contains("SPIRAL_PART_NAME='userdata'"));
    assert!(conf.contains("SPIRAL_PART_DEV='/dev/sda35'"));
    assert!(conf.contains("SPIRAL_STORAGE_BUS='3c400000.ufs'"));
    assert!(conf.contains("SPIRAL_WLAN_MODULES='rfkill cfg80211 google-pcie bcmdhd4383'"));
}

#[test]
fn renders_disjoint_state_and_ota_ranges_without_changing_kernel_windows() {
    use spiral_catalog::PortProfile;
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../devices/samsung");
    for model in ["sm-g955n", "sm-g991n"] {
        let p = PortProfile::from_file(&root.join(model).join("port.json")).unwrap();
        let conf = p
            .render_device_conf("00000000-0000-4000-8000-000000000001")
            .unwrap();
        for line in [
            "SPIRAL_STATE_OFFSET='1073741824'",
            "SPIRAL_STATE_LENGTH='8589934592'",
            "SPIRAL_STATE_SECTORS_512B='16777216'",
            "SPIRAL_OTA_SLOT_B_OFFSET='9663676416'",
            "SPIRAL_OTA_SLOT_SIZE='805310464'",
        ] {
            assert!(conf.lines().any(|s| s == line), "{model} missing {line}");
        }
        for offset in [
            0,
            9663676416 - 4096,
            9663676416 + 1,
            10737418240 - 805306368,
            u64::MAX - 4095,
        ] {
            let mut bad = p.clone();
            bad.storage.ota_slot_b_offset_bytes = Some(offset);
            assert!(bad.validate().is_err(), "{model} accepted offset {offset}");
        }
        for length in [0, 1, 9663676416, u64::MAX] {
            let mut bad = p.clone();
            bad.storage.state_length_bytes = length;
            assert!(bad.validate().is_err(), "{model} accepted length {length}");
        }
    }
    let no_ota = PortProfile::from_file(&root.join("sm-g988n/port.json")).unwrap();
    for invalid in [
        "",
        "TEST",
        "00000000-0000-0000-0000-000000000000",
        "12345678-0000-0000-0000-00000000000Z",
    ] {
        assert!(no_ota.render_device_conf(invalid).is_err());
    }
    let mut unaligned = no_ota.clone();
    unaligned.storage.logical_block_size = 512;
    unaligned.storage.writable_offset_bytes += 512;
    assert!(unaligned.validate().is_err());
    assert!(!no_ota
        .render_device_conf("00000000-0000-4000-8000-000000000001")
        .unwrap()
        .contains("SPIRAL_OTA_"));
}

#[test]
fn validates_template_port_profile_and_rejects_unsafe_port_mutations() {
    use spiral_catalog::PortProfile;

    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let template_raw =
        std::fs::read_to_string(root.join("devices/_template/port.example.json")).unwrap();
    let template = PortProfile::parse(&template_raw).unwrap();
    assert_eq!(template.id.manufacturer, "example-labs");

    // 1. Overlapping writable window into sealed rootfs+seal must fail closed
    let mut bad_overlap: serde_json::Value = serde_json::from_str(&template_raw).unwrap();
    *bad_overlap
        .pointer_mut("/storage/writable_offset_bytes")
        .unwrap() = serde_json::json!(4096);
    assert!(PortProfile::parse(&bad_overlap.to_string()).is_err());

    // 2. Writable window exceeding partition size must fail closed
    let mut bad_overflow: serde_json::Value = serde_json::from_str(&template_raw).unwrap();
    *bad_overflow
        .pointer_mut("/storage/writable_length_bytes")
        .unwrap() = serde_json::json!(999_999_999_999_u64);
    assert!(PortProfile::parse(&bad_overflow.to_string()).is_err());

    // 3. Disabling stock backup requirement must fail closed
    let mut bad_backup: serde_json::Value = serde_json::from_str(&template_raw).unwrap();
    *bad_backup
        .pointer_mut("/recovery/stock_backup_required")
        .unwrap() = serde_json::json!(false);
    assert!(PortProfile::parse(&bad_backup.to_string()).is_err());

    // 4. Promoting an unverified catalog device (SM-G950N external-report) to hardware-verified must fail closed
    let catalog = Catalog::from_directory(&root.join("catalog/ports")).unwrap();
    let mut fake_verified: serde_json::Value = serde_json::from_str(&template_raw).unwrap();
    *fake_verified.pointer_mut("/id/manufacturer").unwrap() = serde_json::json!("samsung");
    *fake_verified.pointer_mut("/id/model").unwrap() = serde_json::json!("SM-G950N");
    *fake_verified.pointer_mut("/id/market").unwrap() = serde_json::json!("KR");
    *fake_verified.pointer_mut("/status").unwrap() = serde_json::json!("hardware-verified");
    let fake_profile = PortProfile::parse(&fake_verified.to_string()).unwrap();
    assert!(fake_profile.validate_against_catalog(&catalog).is_err());
}

#[test]
fn validates_qemu_arm64_virt_and_mediatek_qemu_scaffold_profiles() {
    use spiral_catalog::{BootFormat, PortProfile, PortStatus, SparseFormat};

    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let catalog = Catalog::from_directory(&root.join("catalog/ports")).unwrap();

    // 1. QEMU ARM64 virt reference scaffold (vm-verified)
    let qemu_cat = catalog.exact(&id("qemu", "ARM64-VIRT", "GLOBAL")).unwrap();
    assert_eq!(qemu_cat.soc, "virt-arm64");
    assert_eq!(qemu_cat.native_debian.level, EvidenceLevel::CatalogOnly);

    let qemu_port =
        PortProfile::from_file(&root.join("devices/qemu/arm64-virt/port.json")).unwrap();
    assert_eq!(qemu_port.status, PortStatus::VmVerified);
    assert_eq!(qemu_port.boot.format, BootFormat::Efi);
    assert_eq!(qemu_port.storage.sparse_format, SparseFormat::Raw);
    qemu_port.validate_against_catalog(&catalog).unwrap();
    assert_eq!(qemu_port.write_window_sectors(), (2099200, 18876416));

    let committed_header = std::fs::read_to_string(
        root.join("devices/qemu/arm64-virt/kernel/patches/spiral-write-window.h"),
    )
    .unwrap();
    assert_eq!(qemu_port.render_write_window_header(), committed_header);

    let conf = qemu_port
        .render_device_conf("00000000-0000-4000-8000-000000000002")
        .unwrap();
    assert!(conf.contains("SPIRAL_DEVICE_MODEL='ARM64-VIRT'"));
    assert!(conf.contains("SPIRAL_PART_DEV='/dev/vda1'"));
    assert!(conf.contains("SPIRAL_STORAGE_BUS='a003e00.virtio_mmio'"));

    // 2. MediaTek Helio G99 (Lenovo TB350FU) draft QEMU scaffold
    let mtk_cat = catalog.exact(&id("lenovo", "TB350FU", "GLOBAL")).unwrap();
    assert_eq!(mtk_cat.soc, "mt6789");
    assert_eq!(mtk_cat.native_debian.level, EvidenceLevel::CatalogOnly);

    let mtk_port =
        PortProfile::from_file(&root.join("devices/lenovo/tb350fu/port.qemu-scaffold.json"))
            .unwrap();
    assert_eq!(mtk_port.status, PortStatus::Draft);
    mtk_port.validate_against_catalog(&catalog).unwrap();
    assert_eq!(mtk_port.write_window_sectors(), (2099200, 18876416));

    // Must fail closed if falsely promoted to hardware-verified
    let mut bad_mtk = mtk_port;
    bad_mtk.status = PortStatus::HardwareVerified;
    assert!(bad_mtk.validate_against_catalog(&catalog).is_err());

    // 3. Samsung Galaxy S23 (SM-S911N, sm8550) HOLD / draft QEMU scaffold
    let s23_cat = catalog.exact(&id("samsung", "SM-S911N", "KR")).unwrap();
    assert_eq!(s23_cat.soc, "sm8550");
    assert_eq!(s23_cat.native_debian.level, EvidenceLevel::CatalogOnly);

    let s23_port =
        PortProfile::from_file(&root.join("devices/samsung/sm-s911n/port.qemu-scaffold.json"))
            .unwrap();
    assert_eq!(s23_port.status, PortStatus::Draft);
    s23_port.validate_against_catalog(&catalog).unwrap();
    assert_eq!(s23_port.write_window_sectors(), (2099200, 18876416));

    // Must fail closed if falsely promoted to hardware-verified while bootloader is locked (HOLD)
    let mut bad_s23 = s23_port;
    bad_s23.status = PortStatus::HardwareVerified;
    assert!(bad_s23.validate_against_catalog(&catalog).is_err());
}
