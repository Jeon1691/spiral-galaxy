# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests for Passive Phone Baseband RX Observer and Commercial Cell Signal Analyzer."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.baseband_rx_analyze import (
    analyze_directory,
    earfcn_to_band_mhz,
    grade_rf_quality,
    infer_nr_band,
    lookup_plmn,
    nr_arfcn_to_mhz,
    parse_radio_logcat,
    parse_telephony_registry,
)

ROOT = Path(__file__).resolve().parents[1]

SAMPLE_NSA_REGISTRY = """
  mServiceState={mVoiceRegState=0(IN_SERVICE), mDataRegState=0(IN_SERVICE), getRilDataRadioTechnology=14(LTE), isEndcAvailable=true, nrState=CONNECTED}
  mCellInfo=[
    CellInfoLte:{mRegistered=YES mTimeStamp=12345 CellIdentityLte:{ mCi=26843545 mPci=123 mTac=4101 mEarfcn=1350 mBandwidth=20000 mMcc=450 mMnc=05 } CellSignalStrengthLte: rssi=-61 rsrp=-86 rsrq=-9 rssnr=14 cqi=11 ta=6 level=4},
    CellInfoNr:{mRegistered=NO mTimeStamp=12346 CellIdentityNr:{ mPci=411 mTac=4101 mNrArfcn=641664 mNrarfcn=641664 mBands=[78] mMcc=450 mMnc=05 mNci=123456789 } CellSignalStrengthNr:{ csiRsrp=2147483647 ssRsrp=-91 ssRsrq=-10 ssSinr=18 level=4 }}
  ]
"""

SAMPLE_SA_REGISTRY = """
  mServiceState={mVoiceRegState=0(IN_SERVICE), mDataRegState=0(IN_SERVICE), getRilDataRadioTechnology=20(NR_SA), isEndcAvailable=false, nrState=CONNECTED}
  mCellInfo=[
    CellInfoNr:{mRegistered=YES mTimeStamp=22345 CellIdentityNr:{ mPci=1 mTac=7 mNrarfcn=368500 mBands=[3] mMcc=001 mMnc=01 mNci=6733824 } CellSignalStrengthNr:{ ssRsrp=-72 ssRsrq=-8 ssSinr=24 level=4 }},
    CellInfoNr:{mRegistered=NO mTimeStamp=22346 CellIdentityNr:{ mPci=2 mTac=7 mNrarfcn=632628 mBands=[78] mMcc=001 mMnc=01 mNci=2147483647 } CellSignalStrengthNr:{ ssRsrp=-112 ssRsrq=-15 ssSinr=-2 level=1 }}
  ]
"""

SAMPLE_RADIO_LOGCAT = """
12-27 08:30:01.123  1234  1235 D RILJ    : [0101]> DATA_REGISTRATION_STATE NR_SA
12-27 08:30:01.456  1234  1235 I RILC    : RRC Connected pci=1 arfcn=368500
12-27 08:30:02.001  1234  1235 I QCRIL   : NAS 5GMM Registration Accept PLMN=001-01
12-27 08:30:05.789  1234  1235 W RILJ    : HANDOVER preparation target_pci=2
12-27 08:30:09.012  1234  1235 E RILJ    : NAS Reject cause=20 MAC failure
"""


class BasebandRxAnalyzerTests(unittest.TestCase):
    def test_nr_arfcn_and_earfcn_3gpp_conversion(self):
        self.assertEqual(nr_arfcn_to_mhz(368500), 1842.5)
        self.assertEqual(infer_nr_band(1842.5), "n3")
        self.assertEqual(nr_arfcn_to_mhz(632628), 3489.42)
        self.assertEqual(infer_nr_band(3489.42), "n78")
        self.assertEqual(nr_arfcn_to_mhz(640000), 3600.0)
        self.assertEqual(nr_arfcn_to_mhz(2079167), 28000.08)
        self.assertIsNone(nr_arfcn_to_mhz(-1))

        self.assertEqual(earfcn_to_band_mhz(1350), ("B3", 1820.0))
        self.assertEqual(earfcn_to_band_mhz(2500), ("B5", 879.0))
        self.assertEqual(earfcn_to_band_mhz(2147483647), ("unknown", None))

        self.assertEqual(lookup_plmn("450", "05"), "SK Telecom (KR)")
        self.assertEqual(lookup_plmn("450", "06"), "LG U+ (KR)")
        self.assertEqual(lookup_plmn("450", "08"), "KT (KR)")
        self.assertEqual(lookup_plmn("001", "01"), "ITU-T Test Network (Lab)")
        self.assertEqual(grade_rf_quality(-75, 20), "excellent")
        self.assertEqual(grade_rf_quality(-90, 10), "good")
        self.assertEqual(grade_rf_quality(-102, 2), "fair")
        self.assertEqual(grade_rf_quality(-115, -3), "cell-edge")

    def test_parse_commercial_korean_5g_nsa_endc_telephony_registry(self):
        parsed = parse_telephony_registry(SAMPLE_NSA_REGISTRY)
        self.assertEqual(parsed["deployment_mode"], "5G-NSA (EN-DC)")
        self.assertTrue(parsed["endc_available"])
        self.assertEqual(parsed["nr_state"], "CONNECTED")
        self.assertEqual(len(parsed["serving_lte_cells"]), 1)
        self.assertEqual(len(parsed["neighbor_nr_cells"]), 1)

        lte = parsed["serving_lte_cells"][0]
        self.assertEqual(lte["operator"], "SK Telecom (KR)")
        self.assertEqual(lte["band"], "B3")
        self.assertEqual(lte["freq_mhz"], 1820.0)
        self.assertEqual(lte["pci"], 123)
        self.assertEqual(lte["ta_max_distance_m"], 468.7)
        self.assertEqual(lte["rf_grade"], "good")

        nr = parsed["neighbor_nr_cells"][0]
        self.assertEqual(nr["band"], "n78")
        self.assertEqual(nr["pci"], 411)
        self.assertEqual(nr["ss_rsrp_dbm"], -91)
        self.assertEqual(nr["rf_grade"], "good")

    def test_parse_5g_sa_and_radio_logcat_and_offline_directory_report(self):
        with tempfile.TemporaryDirectory() as td:
            in_dir = Path(td) / "cap"
            out_dir = Path(td) / "out"
            in_dir.mkdir()
            (in_dir / "telephony_registry.txt").write_text(SAMPLE_SA_REGISTRY, encoding="utf-8")
            (in_dir / "radio_logcat.txt").write_text(SAMPLE_RADIO_LOGCAT, encoding="utf-8")
            (in_dir / "device_props.txt").write_text(
                "model=SM-S911N\nbaseband=S911NKSU2Test\n", encoding="utf-8"
            )

            report = analyze_directory(in_dir, out_dir)
            self.assertEqual(report["device_model"], "SM-S911N")
            self.assertEqual(report["telephony"]["deployment_mode"], "5G-SA")
            self.assertEqual(report["telephony"]["serving_nr_cells"][0]["rf_grade"], "excellent")
            self.assertEqual(report["telephony"]["neighbor_nr_cells"][0]["rf_grade"], "cell-edge")

            radio = parse_radio_logcat(SAMPLE_RADIO_LOGCAT)
            self.assertGreaterEqual(radio["matched_keyword_counts"].get("NR_SA", 0), 1)
            self.assertGreaterEqual(radio["matched_keyword_counts"].get("RRC", 0), 1)
            self.assertGreaterEqual(radio["matched_keyword_counts"].get("NAS", 0), 1)
            self.assertGreaterEqual(radio["matched_keyword_counts"].get("HANDOVER", 0), 1)

            rep_json = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep_json["telephony"]["total_cells_observed"], 2)
            rep_md = (out_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("5G-SA", rep_md)
            self.assertIn("ITU-T Test Network", rep_md)

    def test_baseband_observe_script_and_zmq_broker_source_invariants(self):
        script = ROOT / "profiles/ran-5g/baseband-rx-observe.sh"
        self.assertTrue(script.is_file())
        res = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        broker_c = (ROOT / "profiles/ran-5g/spiral-zmq-rf-broker.c").read_text(encoding="utf-8")
        self.assertIn("ZMQ_REQ_CORRELATE", broker_c)
        self.assertIn("CLOCK_MONOTONIC", broker_c)
        self.assertIn("nanosleep", broker_c)
        self.assertNotIn("usleep(", broker_c)

    def test_rejects_path_traversal_outside_allowed_roots(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                analyze_directory(Path("/etc"), Path(td) / "out")
            with self.assertRaises(ValueError):
                analyze_directory(Path(td), Path("/etc/spiral-should-fail"))


if __name__ == "__main__":
    unittest.main()
