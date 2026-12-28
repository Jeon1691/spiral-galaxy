# SPDX-License-Identifier: GPL-2.0-only
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import nrwave_handover as move

SOURCE = """[NGAP    ] [I] Tx PDU ue=0: HandoverRequired
[NGAP    ] [I] Rx PDU ue=0: HandoverCommand"""
TARGET = """[NGAP    ] [I] Rx PDU amf_ue=2: HandoverRequest
[NGAP    ] [I] Tx PDU ue=0: HandoverRequestAcknowledge
[NGAP    ] [I] Tx PDU: HandoverNotify"""
TRACE = """cell 1
160 ms  Network(Registered)
204 ms  Network(Online([10, 45, 0, 2]))
303 ms  sent 0 on pci 1
338 ms  ping 0 came back after 35 ms
1203 ms  sent 1 on pci 1
1204 ms  moved; the base station says Ok("trigger_handover")
1217 ms  Moving(2)
uplink drain samples 128
1217 ms  Moved { offset_hz: -48, advance: 0 }
1268 ms  ping 1 came back after 65 ms
1303 ms  sent 2 on pci 2
1343 ms  ping 2 came back after 40 ms
3 pings sent; 1 came back before the move, 2 after, on address 0x4602
final pci 2 same_ip true"""


class HandoverTests(unittest.TestCase):
    def test_cross_cell_probes_are_separate(self):
        result = move.evaluate(TRACE, SOURCE, TARGET, 1)
        self.assertEqual(result["ping_received"], 3)
        self.assertEqual(result["sent_and_received_on_target"], 1)
        self.assertEqual(result["in_flight"], 1)
        self.assertEqual(result["first_target_reply_slot_ms"], 1343)
        self.assertEqual(result["drained_samples"], 128)
        self.assertNotIn("0x4602", str(result))

    def test_repeated_assignment_with_extra_whitespace_still_rejected(self):
        trace = TRACE.replace("303 ms", "205 ms\tNetwork(Online([10, 45, 0, 3]))\n303 ms")
        with self.assertRaises(ValueError):
            move.evaluate(trace, SOURCE, TARGET, 1)

    def test_rejects_registration_change_or_wrong_final_state(self):
        for trace in (
            TRACE.replace("303 ms  sent 0", "215 ms  Network(Online([10, 45, 0, 3]))\n303 ms  sent 0"),
            TRACE.replace("final pci 2", "final pci 1"),
            TRACE.replace("same_ip true", "same_ip false"),
            TRACE + "\nfinal pci 2 same_ip true",
            TRACE.replace("Moving(2)", "Moving(1)"),
            TRACE.replace("uplink drain samples 128", "1217 ms  Lost"),
        ):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                move.evaluate(trace, SOURCE, TARGET, 1)
        with self.assertRaises(ValueError):
            move.evaluate(TRACE, SOURCE, TARGET, 2)

    def test_ngap_is_required_on_both_cells(self):
        for source, target in (
            (SOURCE.replace("Tx", "Rx"), TARGET),
            (SOURCE, TARGET.replace("HandoverNotify", "")),
            (SOURCE, TARGET.replace("Rx", "Tx")),
            ("", TARGET), (SOURCE, ""),
        ):
            with self.assertRaises(ValueError):
                move.evaluate(TRACE, source, target, 1)

    def test_trigger_and_in_flight_reply_do_not_prove_arrival(self):
        for missing in ("1343 ms  ping 2 came back after 40 ms", "Moved { offset_hz: -48, advance: 0 }"):
            incomplete = TRACE.replace(missing, "")
            with self.assertRaises(ValueError):
                move.evaluate(incomplete, SOURCE, TARGET, 1)

    def test_rejects_duplicate_ping_wrong_pci_and_inconsistent_slot_times(self):
        for key, new in (("ping 2", "ping 1"), ("sent 2 on pci 2", "sent 2 on pci 1"),
                         ("1303 ms", "1205 ms"), ("40 ms", "41 ms"), ("3 pings sent", "4 pings sent")):
            malformed = TRACE.replace(key, new)
            with self.assertRaises(ValueError):
                move.evaluate(malformed, SOURCE, TARGET, 1)

    def test_virtual_cell_pair(self):
        for pci, local, remote, port in ((1, 6733825, 6750210, 4556), (2, 6750210, 6733825, 4566)):
            config = move.cell_config(pci)
            self.assertLess(config.index(str(local)), config.index(str(remote)))
            for key in (f"tx_port=tcp://127.0.0.1:{port}", f"rx_port=tcp://127.0.0.1:{port+1}",
                        "device_driver: zmq", "tac: 7", 'plmn: "00101"', "band: 53"):
                self.assertIn(key, config)
        with self.assertRaises(ValueError):
            move.cell_config(3)

    def test_timeout_removes_lab_ue(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "nr-move").touch()
            timeout = subprocess.TimeoutExpired("move", 110)
            with patch.object(move.lab, "docker", side_effect=["ue-id", timeout, ""]) as docker:
                with self.assertRaises(subprocess.TimeoutExpired):
                    move.exchange("test", root, root)
            self.assertEqual(docker.call_args.args, ("rm", "-fv", "ue-id"))
            create = docker.call_args_list[0].args
            self.assertIn("container:test", create)
            self.assertNotIn("--device", create)
            self.assertNotIn("--publish", create)
