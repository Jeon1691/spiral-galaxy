# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for sample alignment, overlap proof and isolated cleanup."""

import io
import json
import runpy
import struct
import subprocess
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import nrwave_multiue as multi

PAIR = SimpleNamespace(**runpy.run_path(str(multi.lab.LAB / "multiue/pair.py")))


def traces():
    return [dict(pci=1, registered=True, ipv4=f"10.45.0.{i}", online_ms=i * 100,
                 last_reply_ms=i * 100 + 125, ping_ids=list(range(5)), complete=True,
                 released=False, exit=0, trace=["147 ms  Network(Registered)"]) for i in (3, 2)]


def sessions(ip1="10.45.0.3", ip2="10.45.0.2"):
    return "\n".join(f"UE SUPI[imsi-00101000000000{i}] DNN[internet] IPv4[{ip}] IPv6[]"
                     for i, ip in enumerate((ip1, ip2), 1))


class MultiUETests(unittest.TestCase):
    def test_unequal_chunks_keep_remaining_samples_and_pad_departed_ue(self):
        radio = PAIR.Radio(lambda *_, **__: None, 4600, 0)
        iq = struct.pack("ff", 1, -1)
        radio.buffer.extend(iq * 2)
        self.assertEqual(radio.samples(8), iq)
        self.assertEqual(radio.samples(16), iq + bytes(8))
        self.assertEqual(PAIR.combine(iq, iq), struct.pack("ff", 2, -2))
        self.assertEqual(PAIR.combine(iq, bytes(8)), iq)
        for other in (b"bad", iq * 2):
            with self.assertRaisesRegex(ValueError, "Unaligned"):
                PAIR.combine(iq, other)

    def test_bidirectional_attenuation_and_muting_across_chunk_boundary(self):
        iq = struct.pack("ff", 1, -1)
        replies = []
        down = SimpleNamespace(send=replies.append, receive=lambda _: b"\0")
        radio = PAIR.Radio(lambda *_, **__: down, 4700, 0, 6)
        radio.muted_bytes = 8
        radio.buffer.extend(iq)
        active = iter([True, False])
        station = SimpleNamespace(send=lambda: None, receive=lambda _: iq * 2)
        PAIR.downlink(station, [radio], lambda: next(active))
        self.assertEqual(replies[0][:8], bytes(8))
        self.assertEqual(replies[0][8:], radio.samples(8))
        re, im = struct.unpack("ff", replies[0][8:])
        self.assertAlmostEqual(re, 10 ** (-6 / 20))
        self.assertAlmostEqual(im, -re)

    def test_whitelist_and_milestone_order(self):
        row = dict(trace=[], ping_ids=[], registered=False, ipv4=None)
        for line in ("secret data", "1 ms  Bearer extra", "123 ms  Network(Online([10, 45, 0, 2]))"):
            PAIR.observe(row, line, 1)
        self.assertIsNone(row["ipv4"])
        self.assertNotIn("secret", str(row))
        self.assertNotIn("extra", str(row))
        for time, line in enumerate(("cell 1 frame 39, -1 Hz off", "123 ms  Network(Registered)",
                                     "234 ms  Network(Online([10, 45, 0, 2]))",
                                     "444 ms  ping 0 came back after 14 ms", "456 ms  Released")):
            PAIR.observe(row, line, time)
        self.assertEqual(row["pci"], 1)
        self.assertEqual(row["online_ms"], 2)
        self.assertEqual(row["last_reply_ms"], 3)
        self.assertTrue(row["released"])

    def test_requires_dual_smf_mapping_amf_delta_and_overlap(self):
        result = multi.evaluate(traces(), 5, 7, sessions())
        self.assertTrue(result["passed"])
        self.assertEqual(result["overlap_ms"], 25)
        self.assertNotIn("imsi", json.dumps(result))
        for log in ("", sessions("10.45.0.2", "10.45.0.3"), sessions("10.45.0.2")):
            self.assertFalse(multi.evaluate(traces(), 5, 7, log)["passed"])
        for delta in (0, 1, 3):
            self.assertFalse(multi.evaluate(traces(), 0, delta, sessions())["passed"])
        for field, value in (("ping_ids", [0, 1, 2, 3, 3]), ("complete", False), ("online_ms", 325),
                             ("exit", 9), ("released", True), ("registered", False), ("pci", 2)):
            rows = traces()
            rows[0][field] = value
            self.assertFalse(multi.evaluate(rows, 0, 2, sessions())["passed"], field)

    def test_reject_ambiguous_or_out_of_pool_session(self):
        for log in (sessions("10.45.0.0"), sessions("10.45.0.1"), sessions("10.45.255.255"),
                    sessions("10.46.0.2"), sessions() + sessions("10.45.0.4")):
            with self.assertRaises(ValueError):
                multi.session_ips(log)

    def test_timeout_disposes_only_owned_container(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                multi.lab, "docker", side_effect=["pair-id", subprocess.TimeoutExpired("test", 1), ""]) as docker:
            (Path(tmp) / "nr-ue").touch()
            with self.assertRaises(subprocess.TimeoutExpired):
                multi.pair("test-core", Path(tmp), 0)
            create, _, cleanup = [call.args for call in docker.call_args_list]
            self.assertIn("container:test-core", create)
            self.assertIn("--read-only", create)
            self.assertEqual(create[-1], multi.lab.GATEWAY)
            self.assertIn("TMPDIR=/run/nrwave", create)
            self.assertNotIn("--cap-add", create)
            self.assertEqual(cleanup, ("rm", "-fv", "pair-id"))

    def test_failed_report_kept_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(multi.lab, "core", return_value=nullcontext("test")), \
                patch.object(multi.lab, "station", return_value=nullcontext()), \
                patch.object(multi.lab, "registrations", side_effect=[0, 1]), \
                patch.object(multi.lab, "docker", side_effect=["", sessions()]), \
                patch.object(multi, "pair", return_value=traces()), redirect_stdout(io.StringIO()):
            out = Path(tmp) / "report"
            with self.assertRaisesRegex(RuntimeError, "verification"):
                multi.run(Path(tmp), out)
            self.assertFalse(json.loads((out / "multiue.json").read_text())["passed"])
            self.assertIn("Network(Registered)", (out / "ue-2.log").read_text())
            with self.assertRaises(FileExistsError):
                multi.run(Path(tmp), out)


if __name__ == "__main__":
    unittest.main()
