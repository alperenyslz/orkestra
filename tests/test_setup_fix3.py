"""Regression tests for the fix3 review advisories: case-insensitive credential schemes in install.sh and
leading whitespace in the setup URL check. Temp HOME / ORK_CONF, no network."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_setup_fix1 import Base, InstallScriptBase, S  # noqa: E402


class InstallerCredentialSchemeTest(InstallScriptBase):
    def test_uppercase_scheme_with_userinfo_is_rejected(self):
        for scheme in ("HTTPS://", "HttpS://", "FTP://", "FTPS://"):
            with self.subTest(scheme=scheme):
                kit = self.tmp / ("kit-" + scheme.rstrip("/:").lower())
                token = "FAKE-upload-token-1234"
                url = scheme + token + "@git.example.invalid/org/repo.git"
                result = self.install("--home", str(kit), "--repo", url)
                self.assertEqual(result.returncode, 2, result.stderr)
                out = result.stdout + result.stderr
                self.assertNotIn(token, out)
                self.assertNotIn("git.example.invalid", out)
                self.assertFalse(kit.exists())

    def test_uppercase_scheme_with_password_holding_at_is_rejected(self):
        kit = self.tmp / "kit-pass"
        password = "pa@ss"
        url = "HTTPS://user:%s@git.example.invalid/org/repo.git" % password
        result = self.install("--home", str(kit), "--repo", url)
        self.assertEqual(result.returncode, 2, result.stderr)
        out = result.stdout + result.stderr
        self.assertNotIn(password, out)
        self.assertNotIn("git.example.invalid", out)
        self.assertFalse(kit.exists())

    def test_leading_whitespace_before_credentials_is_rejected(self):
        kit = self.tmp / "kit-ws"
        token = "FAKE-t"
        url = " https://%s@host/r.git" % token
        result = self.install("--home", str(kit), "--repo", url)
        self.assertEqual(result.returncode, 2, result.stderr)
        out = result.stdout + result.stderr
        self.assertNotIn(token, out)
        self.assertNotIn("host/r.git", out)
        self.assertFalse(kit.exists())


class SetupUrlWhitespaceTest(Base):
    def test_leading_whitespace_still_detects_credentials(self):
        self.assertTrue(S.url_has_credentials("  HTTPS://user:ab/cd@api.example.invalid/v1"))
        self.assertTrue(S.url_has_credentials("\tHTTPS://token@api.example.invalid/v1"))
        self.assertTrue(S.url_has_credentials("  ftp://user:secret@files.example.invalid/x  "))

    def test_plain_urls_are_not_credentials(self):
        self.assertFalse(S.url_has_credentials("  https://api.example.invalid/v1"))
        self.assertFalse(S.url_has_credentials("\thttp://127.0.0.1:11434/v1\n"))
        self.assertFalse(S.is_loopback_url("  HTTPS://user:ab/cd@127.0.0.1/v1"))


if __name__ == "__main__":
    unittest.main()
