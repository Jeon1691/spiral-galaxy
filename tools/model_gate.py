#!/usr/bin/env python3
"""Offline catalog/fixture matcher. It never returns a real image or touches a device."""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("model", "codename", "soc", "region", "mode")
REAL_STATES = {"catalog-only", "external-report"}
TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
FIXTURE = re.compile(r"^fixture:[a-z0-9][a-z0-9-]{0,79}$")


def valid_token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _valid_artifacts(assets, builds):
    seen = set()
    for item in assets:
        if not isinstance(item, dict) or set(item) != {"build", "id"}:
            return False
        build = item["build"]
        if not valid_token(build) or build not in builds or build in seen:
            return False
        if not isinstance(item["id"], str) or not FIXTURE.fullmatch(item["id"]):
            return False
        seen.add(build)
    return seen == set(builds)


def _record_error(record, synthetic):
    builds = record.get("verified_builds")
    assets = record.get("artifacts")
    if not isinstance(builds, list) or not isinstance(assets, list):
        return "invalid_catalog_record"
    state = record.get("state")
    if state != "synthetic-vm":
        if not isinstance(state, str) or state not in REAL_STATES or builds or assets:
            return "real_image_selection_disabled"
        return None

    if not synthetic or not record["model"].startswith("TEST-"):
        return "fixture_in_nonfixture_catalog"
    if not builds or any(not valid_token(build) or not build.startswith("TEST-") for build in builds):
        return "invalid_fixture_build"
    if len(set(builds)) != len(builds):
        return "invalid_fixture_build"
    if not _valid_artifacts(assets, builds):
        return "invalid_fixture_artifact"
    return None


def _match_record(records, identity, synthetic):
    # Validate the complete catalog, including records after an exact match.
    seen = set()
    match = None
    for record in records:
        if not isinstance(record, dict) or any(not valid_token(record.get(key)) for key in FIELDS):
            return None, "invalid_catalog_record"
        key = tuple(record[field] for field in FIELDS)
        if key in seen:
            return None, "duplicate_catalog_record"
        seen.add(key)
        error = _record_error(record, synthetic)
        if error:
            return None, error
        if key == identity:
            match = record
    if match is None:
        return None, "no_exact_identity_match"
    return match, None


def select(request, catalog, synthetic=False):
    def hold(reason):
        return {"decision": "HOLD", "reason": reason}

    if not isinstance(request, dict) or set(request) != {*FIELDS, "build"}:
        return hold("missing_or_unexpected_identity_fields")
    if any(not valid_token(request[key]) for key in (*FIELDS, "build")):
        return hold("invalid_identity_field")
    if (
        not isinstance(catalog, dict)
        or type(catalog.get("schema")) is not int
        or catalog["schema"] != 1
        or not isinstance(catalog.get("models"), list)
    ):
        return hold("invalid_catalog")
    identity = tuple(request[field] for field in FIELDS)
    record, error = _match_record(catalog["models"], identity, synthetic)
    if error:
        return hold(error)
    if record["state"] != "synthetic-vm":
        return hold("no_device_validation")
    if request["build"] not in record["verified_builds"]:
        return hold("exact_build_not_verified")
    asset = next(item for item in record["artifacts"] if item["build"] == request["build"])
    return {"decision": "VM_FIXTURE_ONLY", "id": asset["id"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in (*FIELDS, "build"):
        parser.add_argument(f"--{key}", required=True)
    parser.add_argument("--synthetic", action="store_true", help="use non-installable VM fixtures")
    args = vars(parser.parse_args())
    synthetic = args.pop("synthetic")
    catalog_file = ROOT / ("fixtures/models-vm.json" if synthetic else "catalog/models.json")
    try:
        result = select(args, json.loads(catalog_file.read_text(encoding="utf-8")), synthetic)
    except (ValueError, OSError):
        result = {"decision": "HOLD", "reason": "unreadable_catalog"}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["decision"] == "VM_FIXTURE_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
