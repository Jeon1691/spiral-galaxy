import copy
import json
import unittest

from tools.model_gate import ROOT, select


class ModelGateTests(unittest.TestCase):
    def setUp(self):
        self.real = json.loads((ROOT / "catalog/models.json").read_text())
        self.fixtures = json.loads((ROOT / "fixtures/models-vm.json").read_text())
        self.req = dict(
            model="TEST-G950N", codename="test-dreamlte", soc="test-exynos",
            region="TEST-KR", mode="native-debian", build="TEST-V1",
        )

    def hold(self, request, catalog=None, synthetic=True):
        self.assertEqual(select(request, self.fixtures if catalog is None else catalog, synthetic)["decision"], "HOLD")

    def test_exact_synthetic_match(self):
        self.assertEqual(select(self.req, self.fixtures, True), {"decision":"VM_FIXTURE_ONLY","id":"fixture:g950n-v1"})

    def test_same_soc_wrong_carrier_or_model_cannot_fall_back(self):
        self.hold(dict(self.req, model="TEST-G950F"))
        self.hold(dict(self.req, region="TEST-GL"))

    def test_wrong_soc_and_codename(self):
        for key, value in [("soc","test-snapdragon"),("codename","test-dream2lte")]:
            self.hold(dict(self.req, **{key:value}))

    def test_wrong_build_and_mode(self):
        self.hold(dict(self.req, build="TEST-V2"))
        self.hold(dict(self.req, mode="android-userland"))

    def test_wifi_lte_not_interchangeable(self):
        t = dict(self.req, model="TEST-T570", codename="test-tab-wifi", region="TEST-WIFI")
        self.assertEqual(select(t,self.fixtures,True)["id"], "fixture:t570-v1")
        self.hold(dict(t, model="TEST-T575"))

    def test_missing_extra_unknown_and_malformed_identity(self):
        for key in self.req:
            self.hold({k:v for k,v in self.req.items() if key!=k})
        self.hold(dict(self.req, extra="ignored-by-no-one"))
        self.hold(dict(self.req, model="TEST-UNKNOWN"))
        self.hold(dict(self.req, build="../TEST-V1"))

    def test_production_g950n_is_held(self):
        real = dict(self.req, model="SM-G950N", codename="dreamlte", soc="exynos8895", region="KR", build="unverified")
        self.hold(real, self.real, False)
        self.hold(self.req, self.fixtures, False)

    def test_catalog_and_duplicate_fail_closed(self):
        self.hold(self.req, {"schema": True, "models": []})
        c = copy.deepcopy(self.fixtures)
        c["models"].append(c["models"][0])
        self.hold(self.req, c)

    def test_real_install_and_duplicate_assets_not_supported(self):
        c = copy.deepcopy(self.fixtures)
        c["models"][0]["artifacts"].append(c["models"][0]["artifacts"][0])
        self.hold(self.req, c)
        c = copy.deepcopy(self.fixtures)
        c["models"][0]["artifacts"][0]["id"] = "https://example.invalid/phone.img"
        self.hold(self.req, c)
        c = copy.deepcopy(self.real)
        c["models"][0]["artifacts"] = [{"build":"real","id":"phone.img"}]
        self.hold(self.req, c, False)
