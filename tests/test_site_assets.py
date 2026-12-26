# SPDX-License-Identifier: GPL-2.0-only
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE_DIR = ROOT / "site"
DOCS_ASSETS = ROOT / "docs/assets"


class SiteAndReleaseInfraTests(unittest.TestCase):
    def test_static_site_files_exist_and_follow_modern_web_invariants(self):
        html = (SITE_DIR / "index.html").read_text(encoding="utf-8")
        css = (SITE_DIR / "styles.css").read_text(encoding="utf-8")
        js = (SITE_DIR / "app.js").read_text(encoding="utf-8")

        # Color scheme, LCP priority, accessible navigation, tabs, and responsive tables
        self.assertIn('<meta name="color-scheme" content="light dark">', html)
        self.assertIn('fetchpriority="high"', html)
        self.assertIn('popover="auto"', html)
        self.assertIn('role="tablist"', html)
        self.assertIn('hidden="until-found"', html)
        self.assertIn('<fieldset class="filter-bar" aria-label="Filter devices by verification status">', html)
        captions = re.findall(r'<section aria-labelledby="([^"]+)" class="table-wrapper">', html)
        self.assertCountEqual(captions, ["device-table-caption", "cluster-caption", "bench-caption"])
        for caption in captions:
            self.assertIn(f'<caption id="{caption}">', html)
        self.assertIn("spiral-galaxy.develicit.dev", html)

        self.assertIn("color-scheme: light dark;", css)
        self.assertIn("light-dark(", css)
        self.assertIn("@container", css)
        self.assertIn("beforematch", js)

        # Every local asset referenced by site/index.html must exist in docs/assets/
        for rel in re.findall(r'src="assets/([^"]+)"', html):
            self.assertTrue((DOCS_ASSETS / rel).is_file(), f"Missing docs/assets/{rel}")

        # Zero personal LAN IPs or local user paths
        for txt in (html, css, js):
            self.assertNotIn("192.168.", txt)
            self.assertNotIn("/" + "Users/", txt)

    def test_pages_and_ghcr_workflows_are_present_and_scoped(self):
        pages_yml = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        ghcr_yml = (ROOT / ".github/workflows/ghcr-builder.yml").read_text(encoding="utf-8")

        self.assertIn("spiral-galaxy.develicit.dev", pages_yml)
        self.assertIn("actions/deploy-pages@d6db90164ac5ed86f2b6aed7e0febac5b3c0c03e", pages_yml)
        self.assertIn("ghcr.io/jeon1691/spiral-galaxy-builder", ghcr_yml)
        self.assertIn("linux/amd64", ghcr_yml)
        self.assertIn("linux/arm64", ghcr_yml)


if __name__ == "__main__":
    unittest.main()
