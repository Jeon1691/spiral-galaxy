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
    seen = set()
    matches = []
    for record in catalog["models"]:
        if not isinstance(record, dict) or any(
            not valid_token(record.get(key)) for key in FIELDS
        ):
            return hold("invalid_catalog_record")
        key = tuple(record[field] for field in FIELDS)
        if key in seen:
            return hold("duplicate_catalog_record")
        seen.add(key)
        state = record.get("state")
        builds = record.get("verified_builds")
        assets = record.get("artifacts")
        if not isinstance(builds, list) or not isinstance(assets, list):
            return hold("invalid_catalog_record")
        if state == "synthetic-vm":
            if not synthetic or not record["model"].startswith("TEST-"):
                return hold("fixture_in_nonfixture_catalog")
            if (
                not builds
                or any(not valid_token(build) or not build.startswith("TEST-") for build in builds)
                or len(set(builds)) != len(builds)
            ):
                return hold("invalid_fixture_build")
            seen_builds = set()
            for item in assets:
                if not isinstance(item, dict) or set(item) != {"build", "id"}:
                    return hold("invalid_fixture_artifact")
                build = item["build"]
                if (
                    not valid_token(build)
                    or build not in builds
                    or build in seen_builds
                    or not isinstance(item["id"], str)
                    or not FIXTURE.fullmatch(item["id"])
                ):
                    return hold("invalid_fixture_artifact")
                seen_builds.add(build)
            if seen_builds != set(builds):
                return hold("invalid_fixture_artifact")
        elif not isinstance(state, str) or state not in REAL_STATES or builds or assets:
            return hold("real_image_selection_disabled")
        if key == tuple(request[field] for field in FIELDS):
            matches.append(record)
    if not matches:
        return hold("no_exact_identity_match")
    record = matches[0]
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
