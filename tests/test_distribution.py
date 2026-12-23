"""Cross-check identifiers and synthetic examples before packaging."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Distribution(unittest.TestCase):
    def test_demo_disks_are_examples(self):
        text = (ROOT / 'demo.html').read_text()
        names = set(re.findall(r'/dev/disk/by-id/(ata-[a-zA-Z0-9_]+)', text))
        self.assertTrue(names)
        for name in names:
            self.assertTrue(name.startswith('ata-DEMO_SSD_'), name)
        self.assertIn('lab-01', text)

    def test_fixture_has_only_synthetic_drives(self):
        snapshot = (ROOT / 'tests/mirror-status.txt').read_text()
        disks = re.findall(r'/dev/[^ ]+', snapshot)
        self.assertEqual(len(disks), 2)
        for disk in disks:
            self.assertRegex(disk, r'^/dev/disk/by-id/ata-DEMO_SSD_A_DEMO[A-Z]+[0-9]{3,4}-part3$')

    def test_api_path_matches_ui(self):
        api = (ROOT / 'api.pl').read_text()
        path = re.search(r"path => '([a-z]+)'", api).group(1)
        self.assertIn('/' + path + "'", (ROOT / 'ui.js').read_text())
        self.assertIn('/' + path + "'", (ROOT / 'install.py').read_text())

    def test_unit_and_backend_agree(self):
        unit = (ROOT / 'disk-replace-wizard-render.service').read_text()
        self.assertIn('/usr/lib/disk-replace-wizard/install.py render', unit)
        self.assertIn('/usr/lib/disk-replace-wizard/replacement.py', (ROOT / 'api.pl').read_text())
        for script in ('install.py', 'replacement.py'):
            self.assertIn("Path('/run/disk-replace-wizard')", (ROOT / script).read_text())

    def test_release_metadata(self):
        control = (ROOT / 'build.py').read_text()
        self.assertIn('Version: 1.1.0~beta', control)
        for file in ('README.md', 'RELEASE.md', 'GUIDE.pt-PT.md', 'scripts/package.sh',
                     '.github/workflows/build.yml'):
            self.assertIn('disk-replace-wizard_1.1.0-beta_all.deb', (ROOT / file).read_text())

    def test_workflow_publish_gate(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        for rule in ("github.event_name == 'push'", "github.ref == 'refs/tags/v1.1.0-beta'",
                     'github.event.repository.private == false', 'github.event.repository.fork == false',
                     'needs: [build, firmware]', '--verify-tag', '--prerelease'):
            self.assertIn(rule, workflow)
        self.assertNotIn('pull_request_target', workflow)
        self.assertEqual(workflow.count('contents: write'), 1)
        self.assertIn('contents: read', workflow.split('jobs:')[0])

    def test_readme_diagnostics(self):
        for file in ('README.md', 'GUIDE.pt-PT.md'):
            doc = (ROOT / file).read_text()
            for step in ('systemctl daemon-reload', 'systemctl restart disk-replace-wizard-render.service',
                         'test -s /run/disk-replace-wizard-ui/pvemanagerlib.js', 'systemctl restart pveproxy',
                         'disk-replace-wizard-plugin status', 'Ctrl+F5', 'window.diskReplaceWizardInstalled'):
                self.assertIn(step, doc)

    def test_logo_is_static(self):
        import xml.etree.ElementTree as ET
        tree = ET.parse(ROOT / 'docs/logo.svg')
        for node in tree.iter():
            self.assertIn(node.tag.split('}')[-1], {'svg','rect','circle','path','g','title'})
            self.assertFalse(any('href' in key or key.startswith('on') for key in node.attrib))
