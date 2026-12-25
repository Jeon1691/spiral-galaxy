# SPDX-License-Identifier: GPL-2.0-only
import json
import tempfile
import unittest
from pathlib import Path

from tools.gen_cluster_mesh import generate_cluster_bundle, validate_cluster

ROOT = Path(__file__).resolve().parents[1]


class ClusterMeshTests(unittest.TestCase):
    def test_generates_sanitized_three_vendor_cluster_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mesh"
            res = generate_cluster_bundle(
                ROOT / "profiles/cluster/cluster.example.json",
                out,
                repo_root=ROOT,
            )
            self.assertEqual(res["cluster"], "spiral-home")
            self.assertEqual(res["node_count"], 3)

            s8_wg = (out / "node-s8plus/wg0.conf").read_text(encoding="utf-8")
            self.assertIn("Address = 10.77.0.1/24", s8_wg)
            self.assertIn("PrivateKey = <REPLACE_WITH_NODE-S8PLUS_WG_PRIVATE_KEY>", s8_wg)
            self.assertIn("AllowedIPs = 10.77.0.2/32", s8_wg)
            self.assertIn("AllowedIPs = 10.77.0.3/32", s8_wg)
            self.assertNotIn("AllowedIPs = 10.77.0.1/32", s8_wg)

            prom = (out / "prometheus.yml").read_text(encoding="utf-8")
            self.assertIn("model: 'SM-G955N'", prom)
            self.assertIn("model: 'SM-G988N'", prom)
            self.assertIn("model: 'PIXEL-10'", prom)
            self.assertIn("10.77.0.1:9100", prom)
            self.assertIn("10.77.0.3:9100", prom)

            hosts = (out / "hosts.cluster").read_text(encoding="utf-8")
            self.assertIn("10.77.0.2\tnode-s20ultra node-s20ultra.spiral-home.internal", hosts)

    def test_rejects_duplicate_ips_and_out_of_subnet_nodes(self):
        bad_dup = {
            "schema": 1,
            "cluster_name": "test",
            "mesh_cidr": "10.77.0.0/24",
            "nodes": [
                {"name": "a", "mesh_ip": "10.77.0.1"},
                {"name": "b", "mesh_ip": "10.77.0.1"},
            ],
        }
        with self.assertRaises(ValueError):
            validate_cluster(bad_dup)

        bad_net = {
            "schema": 1,
            "cluster_name": "test",
            "mesh_cidr": "10.77.0.0/24",
            "nodes": [
                {"name": "a", "mesh_ip": "10.77.0.1"},
                {"name": "b", "mesh_ip": "10.88.0.2"},
            ],
        }
        with self.assertRaises(ValueError):
            validate_cluster(bad_net)

        bad_single = {
            "schema": 1,
            "cluster_name": "test",
            "mesh_cidr": "10.77.0.0/24",
            "nodes": [{"name": "solo", "mesh_ip": "10.77.0.1"}],
        }
        with self.assertRaises(ValueError):
            validate_cluster(bad_single)


if __name__ == "__main__":
    unittest.main()
