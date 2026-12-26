# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests of the generated builders and their per-device inputs."""

import hashlib
import json
import os
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from profiles.os import provision_rootfs as provision
from tools.build_release import build_plan, init_keys
from tools.build_rootfs import generate_rootfs_bundle, validate_os_profile

ROOT = Path(__file__).resolve().parents[1]
OS = ROOT / "profiles/os"


class RootfsProvisioningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.env = {"PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
                    "TMPDIR": tempfile.gettempdir(),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)

    def run_tool(self, *args, **env):
        return subprocess.run(args, env={**self.env, **env}, cwd=self.work,
                              capture_output=True, text=True)

    def test_readme_generate_commands_and_size_limit(self):
        examples = [line for line in (OS / "README.md").read_text().splitlines()
                    if line.startswith("python3 tools/build_rootfs.py generate ")]
        self.assertEqual(len(examples), 4)
        for example in examples:
            args = shlex.split(example)
            # Resolve repository inputs while keeping every output under the temp directory.
            args[0], args[1] = sys.executable, ROOT / args[1]
            if args[4].endswith(".json"):
                args[4] = ROOT / args[4]
            result = self.run_tool(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((self.work / args[-1] / "provision_rootfs.py").is_file())
        profile = json.loads((OS / "debian-13.json").read_text())
        with self.assertRaises(ValueError):
            validate_os_profile(dict(profile, recommended_rootfs_mib=4096))
        with self.assertRaises(ValueError):
            generate_rootfs_bundle("debian-13", self.work, size_mib=4096)
        generate_rootfs_bundle("debian-13", self.work, size_mib=4095)
        for method in ("native", "oci"):
            proc = self.run_tool("sh", self.work / f"build-rootfs-{method}.sh", "never.ext4", "4096")
            self.assertEqual(proc.returncode, 64)
            self.assertFalse((self.work / "never.ext4").exists())

    def test_native_dnf_selects_only_profile_repo_and_checks_os_before_pack(self):
        self.stub("dnf", """
for arg do
    case "$arg" in
        --installroot=*) tree=${arg#*=} ;;
        clean) exit 0 ;;
    esac
done
printf '%s\\n' "$@" > dnf.args
mkdir -p "$tree/etc" "$tree/usr/lib"
printf 'ID=%s\\nVERSION_ID="%s"\\n' "$ID" "$VERSION" > "$tree/usr/lib/os-release"
ln -s ../usr/lib/os-release "$tree/etc/os-release"
""")
        self.stub("mkfs.ext4", "echo packed")
        for name, distro, version in [("rocky-9", "rocky", "9.9"), ("alma-9", "almalinux", "9.5"),
                                       ("fedora-41", "fedora", "41")]:
            generate_rootfs_bundle(name, self.work)
            script = self.work / "build-rootfs-native.sh"
            for bad, ver in (("other", version), (distro, "99")):
                p = self.run_tool("sh", script, "never.ext4", ID=bad, VERSION=ver)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("does not match", p.stderr)
                self.assertFalse((self.work / "never.ext4").exists())
            p = self.run_tool("sh", script, ID=distro, VERSION=version)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("stage=base", p.stdout)
            self.assertIn("packed", p.stdout)
            args = (self.work / "dnf.args").read_text().splitlines()
            mirror = json.loads((OS / (name + ".json")).read_text())["bootstrap"]["mirror"]
            self.assertIn(f"--repofrompath=spiral-{distro},{mirror}", args)
            self.assertIn(f"--repo=spiral-{distro}", args)

    def test_builders_publish_only_complete_images_without_overwrite(self):
        generate_rootfs_bundle("debian-12", self.work, size_mib=64)
        self.stub("debootstrap", 'mkdir -p "$5/etc"')
        self.stub("fixture-oci", """
if [ "$1" = export ]; then
    mkdir -p tree/etc
    tar -cf "$3" -C tree etc
fi
""")
        self.stub("mkfs.ext4", """
for arg do image=$arg; done
[ "$image" != "$OUT" ] && [ ! -e "$OUT" ] || exit 91
printf partial > "$image"
case "$MODE" in
    fail) exit 42 ;;
    race) printf winner > "$OUT" ;;
esac
printf complete > "$image"
""")
        for method in ("oci", "native"):
            script = self.work / f"build-rootfs-{method}.sh"
            for mode in ("fail", "race", "success"):
                with self.subTest(method=method, mode=mode):
                    out = self.work / f"image {method}-{mode}.ext4"

                    def build():
                        return self.run_tool("sh", script, out, MODE=mode, OUT=str(out),
                                             SPIRAL_OCI_BIN="fixture-oci")

                    result = build()
                    if mode == "fail":
                        self.assertEqual(result.returncode, 42, result.stderr)
                        self.assertFalse(out.exists())
                    elif mode == "race":
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(out.read_bytes(), b"winner")
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("_ROOTFS_BUILT", result.stdout)
                        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
                        self.assertNotEqual(build().returncode, 0)
                        self.assertEqual(out.read_bytes(), b"complete")
                    if mode != "success":
                        self.assertNotIn("_ROOTFS_BUILT", result.stdout)
                    self.assertFalse(list(self.work.glob("*.tmp.*")))

    def test_standalone_signing_restricts_paths_and_allows_explicit_private_volume(self):
        generate_rootfs_bundle("debian-12", self.work)
        helper = self.work / "provision_rootfs.py"
        private = self.work / "signing volume"
        inputs = private / "input"
        inputs.mkdir(parents=True)
        keys = init_keys(private / "keys")
        key = Path(keys["private_key"])
        self.stub("dropbearkey", "echo 'ssh-ed25519 fixture'")
        provision.write_private(inputs / "wifi", b"00\n" + b"a" * 64 + b"\n")
        provision.write_private(inputs / "ssh-host", b"test-only")
        # Limit default roots to a separate directory, as on a mounted signing volume.
        cwd = self.work / "builder"
        cwd.mkdir()
        env = dict(self.env, HOME=str(cwd), TMPDIR=str(cwd))

        def sign(out, *, allowed="", signing_key=key, source=inputs):
            return subprocess.run(
                [sys.executable, helper, "sign", "--key", signing_key, "--input-dir", source,
                 "--out", out, "--generation", "1"],
                env=dict(env, SPIRAL_ALLOWED_ROOTS=allowed), cwd=cwd, capture_output=True, text=True,
            )

        output = private / "profiles" / "new"
        alias = private / "alias"
        alias.symlink_to(inputs)
        linked_key = private / "key-link"
        linked_key.symlink_to(key)
        for path, kwargs in [
            (output, {}),
            (output, {"allowed": "/"}),
            (alias / "new", {"allowed": str(private)}),
            (private / "input/../new", {"allowed": str(private)}),
            (output, {"allowed": str(private), "signing_key": linked_key}),
            (output, {"allowed": str(private), "signing_key": inputs}),
            (output, {"allowed": str(private), "source": alias}),
        ]:
            with self.subTest(path=path, kwargs=kwargs):
                proc = sign(path, **kwargs)
                self.assertNotEqual(proc.returncode, 0)
                self.assertFalse(path.exists())
        self.assertFalse(output.parent.exists())
        result = sign(output, allowed=str(private))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((output / "wifi.signed").is_file())
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
        self.assertNotEqual(sign(output, allowed=str(private)).returncode, 0)

    def test_key_path_is_not_passed_to_openssl_as_an_argument(self):
        keys = init_keys(self.work / "keys")
        key = Path(keys["private_key"]).rename(self.work / "-signing key.pem")
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            signature = provision.openssl_header(b"fixture", key)
            provision.openssl_header(b"fixture", Path(keys["public_der"]), signature)
        for call, path in zip(run.call_args_list, (key, Path(keys["public_der"])), strict=True):
            argv = call.args[0]
            self.assertTrue(Path(argv[0]).is_absolute())
            self.assertNotIn(str(path), [str(arg) for arg in argv])
            self.assertEqual(call.kwargs["stdin"].name, str(path.resolve()))

    def compile_verifier(self, filename):
        # Compile against the generated ephemeral public key, including the shared envelope reader.
        source = ROOT / "verifiers"
        build = self.work / "keys"
        shutil.copyfile(source / "verify-profile.h", build / "verify-profile.h")
        local = shutil.copyfile(source / filename, build / filename)
        binary = self.bin / local.stem
        flags = []
        brew = Path("/opt/homebrew/opt/openssl@3")
        if brew.is_dir():
            flags = [f"-I{brew}/include", f"-L{brew}/lib"]
        subprocess.run(["cc", *flags, local, "-o", binary, "-lcrypto"], check=True)
        return binary

    def test_release_verifier_streams_and_cleans_up_failed_output(self):
        keys = init_keys(self.work / "keys")
        binary = self.compile_verifier("verify-release.c")
        payload = b"A" * 65536 + b"tail"
        header = b"SPGRFS01" + struct.pack(">II", 7, len(payload)) + hashlib.sha256(payload).digest()
        signature = provision.openssl_header(header, Path(keys["private_key"]))
        signed = self.work / "release.signed"
        output = self.work / "output"

        signed.write_bytes(header + signature + payload[:-1] + b"X")
        self.assertEqual(self.run_tool(binary, signed, output).returncode, 1)
        self.assertFalse(output.exists())

        signed.write_bytes(header + signature + payload)
        result = self.run_tool(binary, signed, output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "7")
        self.assertEqual(output.read_bytes(), payload)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(self.run_tool(binary, signed, output).returncode, 1)
        self.assertEqual(output.read_bytes(), payload)

    def test_signed_profiles_match_device_verifiers_and_state_plan(self):
        keys = init_keys(self.work / "keys")
        plan = build_plan(ROOT / "devices/samsung/sm-g991n/port.json", self.work / "plan",
                          state_uuid=keys["state_uuid"])
        bundle = Path(plan["generated_files"]["rootfs_builder_dir"])
        conf = Path(plan["generated_files"]["device_conf"])
        inputs, signed, root = self.work / "inputs", self.work / "signed", self.work / "tree"
        (root / "etc").mkdir(parents=True)
        inputs.mkdir()
        # No live wireless profile or host key. Only Dropbear parsing is substituted.
        self.stub("dropbearkey", """[ "$(cat "$3")" = test-only ] && echo 'ssh-ed25519 fixture'""")
        provision.write_private(inputs / "wifi", b"00\n" + b"a" * 64 + b"\n")
        provision.write_private(inputs / "ssh-host", b"test-only")
        p = self.run_tool(sys.executable, bundle / "provision_rootfs.py", "sign",
                          "--key", keys["private_key"], "--input-dir", inputs,
                          "--out", signed, "--generation", "7")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("test-only", p.stdout + p.stderr)
        cmd = ["sh", bundle / "prepare-rootfs-tree.sh", root]
        env = dict(SPIRAL_RELEASE_PUB=keys["public_der"], SPIRAL_DEVICE_CONF=str(conf),
                   SPIRAL_PROVISION_DIR=str(signed))
        self.assertNotEqual(self.run_tool(*cmd, SPIRAL_DEVICE_CONF=str(conf)).returncode, 0)
        self.assertNotEqual(self.run_tool(*cmd, "767", **env).returncode, 0)
        for name, verifier in [("wifi", "wifi"), ("ssh-host", "hostkey")]:
            binary = self.compile_verifier(f"verify-{verifier}-profile.c")
            p = self.run_tool(binary, signed / (name + ".signed"), self.work / name)
            self.assertEqual(p.stdout.strip(), "7", p.stderr)
            self.assertEqual((self.work / name).read_bytes(), (inputs / name).read_bytes())

        wifi = signed / "wifi.signed"
        original = wifi.read_bytes()
        wifi.chmod(0o644)
        self.assertNotEqual(self.run_tool(*cmd, **env).returncode, 0)
        wifi.chmod(0o600)
        wifi.write_bytes(original[:-1] + b"X")
        self.assertIn("digest", self.run_tool(*cmd, **env).stderr)
        wifi.write_bytes(original)
        with patch.dict(os.environ, self.env):
            provision.sign_profiles(inputs, self.work / "new", Path(keys["private_key"]), 8)
        wifi.write_bytes((self.work / "new/wifi.signed").read_bytes())
        self.assertIn("generations differ", self.run_tool(*cmd, **env).stderr)
        wifi.write_bytes(original)
        self.assertFalse((root / "etc/spiral/wifi.signed").exists())
        raw_conf = conf.read_text()
        conf.write_text(raw_conf.replace(keys["state_uuid"], "invalid"))
        with self.assertRaises(ValueError):
            provision.persistence_plan(conf, 768)
        conf.write_text(raw_conf.replace("OTA_SLOT_B_OFFSET='9663676416'", "OTA_SLOT_B_OFFSET='8589934592'"))
        with self.assertRaisesRegex(ValueError, "overlap"):
            provision.persistence_plan(conf, 768)
        conf.write_text(raw_conf.replace("1073741824", "1٠73741824"))
        with self.assertRaisesRegex(ValueError, "invalid SPIRAL_STATE_OFFSET"):
            provision.persistence_plan(conf, 768)
        conf.write_text(raw_conf + "SPIRAL_STATE_LENGTH='1'\n")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            provision.persistence_plan(conf, 768)
        conf.write_text(raw_conf)
        # Emulate mapped root for only the staged files, leaving host ownership unchanged.
        lstat = Path.lstat
        staged = root.resolve() / "etc/spiral"

        def mapped_stat(path):
            info = lstat(path)
            if path.parent == staged:
                return os.stat_result((*info[:4], 0, *info[5:]))
            return info

        with patch.dict(os.environ, {**self.env, **env}), patch.object(os, "geteuid", return_value=0), \
                patch.object(Path, "lstat", mapped_stat):
            self.assertEqual(provision.prepare(root, 768), "provisioned")
        self.assertEqual((staged / "persistence.plan").read_text(),
                         "SPIRAL_STATE_V1 MODEL=SM-G991N OFFSET=1073741824 LENGTH=8589934592 "
                         f"UUID={keys['state_uuid']}\n")
        for name in ("wifi.signed", "ssh-host.signed"):
            self.assertEqual(stat.S_IMODE((staged / name).stat().st_mode), 0o600)
            self.assertEqual((staged / name).read_bytes(), (signed / name).read_bytes())
        self.assertNotEqual(self.run_tool(*cmd).returncode, 0)


if __name__ == "__main__":
    unittest.main()
