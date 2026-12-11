from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "scripts" / "install_sec_contact.sh"
APPROVED = "Hermes Digital Consulting besse.niort@gmail.com"


class InstallSecContactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="buffett-sec-install-")
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "systemctl.log"
        self.fake_systemctl = self.bin / "systemctl"
        self.fake_systemctl.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$SYSTEMCTL_LOG\"\n"
            "if [ \"$2\" = show ]; then printf 'EnvironmentFiles=%s/.config/buffettvalue/sec.env (ignore_errors=no)\\n' \"$HOME\"; fi\n"
            "if [ \"$2\" = is-active ] && [ \"${FAIL_ACTIVE:-0}\" = 1 ]; then exit 1; fi\n"
        )
        self.fake_systemctl.chmod(0o755)
        self.source = self.root / "buffettvalue-sec.env"
        self.source.write_text(f'SEC_USER_AGENT="{APPROVED}"\n')
        self.source.chmod(0o600)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_installer(self, *, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            HOME=str(self.home),
            PATH=f"{self.bin}:{env['PATH']}",
            SYSTEMCTL_BIN=str(self.fake_systemctl),
            SYSTEMCTL_LOG=str(self.log),
            BUFFETTVALUE_PREVIEW_ROOT=str(self.home / "buffettvalue-preview"),
        )
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(INSTALLER), str(self.source)],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def test_installs_exact_contact_privately_and_restarts_only_api(self) -> None:
        result = self.run_installer()
        target = self.home / ".config/buffettvalue/sec.env"
        dropin = self.home / ".config/systemd/user/buffettvalue-preview-api.service.d/10-sec-contact.conf"
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(target.read_text(), self.source.read_text())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertTrue(dropin.is_file())
        self.assertIn("EnvironmentFile=-%h/.config/buffettvalue/sec.env", dropin.read_text())
        calls = self.log.read_text()
        self.assertIn("--user daemon-reload", calls)
        self.assertIn("--user restart buffettvalue-preview-api.service", calls)
        self.assertNotIn("paper-daily", calls)
        self.assertNotIn(APPROVED, result.stdout + result.stderr)
        self.assertTrue((self.home / "buffettvalue-preview/backups").is_dir())

    def test_rejects_nonapproved_contact_without_installing(self) -> None:
        self.source.write_text("SEC_USER_AGENT=replace-me\n")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".config/buffettvalue/sec.env").exists())
        self.assertFalse(self.log.exists())

    def test_rejects_old_qa_contact_without_installing(self) -> None:
        self.source.write_text("SEC_USER_AGENT=Hermes Digital Consulting sec-qa@hermes-digital.dev\n")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("founder-approved SEC User-Agent", result.stderr)
        self.assertFalse((self.home / ".config/buffettvalue/sec.env").exists())
        self.assertFalse(self.log.exists())

    def test_rolls_back_new_files_if_api_restart_fails(self) -> None:
        result = self.run_installer(extra_env={"FAIL_ACTIVE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".config/buffettvalue/sec.env").exists())
        self.assertFalse(
            (self.home / ".config/systemd/user/buffettvalue-preview-api.service.d/10-sec-contact.conf").exists()
        )

    def test_preserves_an_existing_different_contact_file(self) -> None:
        target = self.home / ".config/buffettvalue/sec.env"
        target.parent.mkdir(parents=True)
        target.write_text("SEC_USER_AGENT=existing-value\n")
        target.chmod(0o600)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(target.read_text(), "SEC_USER_AGENT=existing-value\n")
        self.assertFalse(self.log.exists())

    def test_preview_deployment_wires_existing_sec_file_without_printing_it(self) -> None:
        installer = (REPO / "scripts" / "install_preview.sh").read_text()
        self.assertIn("BUFFETTVALUE_SEC_ENV_SOURCE", installer)
        self.assertIn("$HOME/trading-factory-closure/paper-ledgers/config/buffettvalue-sec.env", installer)
        self.assertIn('"$src/scripts/install_sec_contact.sh" "$sec_source"', installer)


if __name__ == "__main__":
    unittest.main()
