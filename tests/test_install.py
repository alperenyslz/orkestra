"""End-to-end tests for the repo-root install.sh (owner t1).

Every test isolates HOME / ORK_HOME / ORK_CONF in a temp dir, installs from
this checkout with --local (so no network is touched), and never runs ork-setup.
"""
import hashlib
import os
import platform
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

try:
    import pty
except ImportError:  # pragma: no cover - Windows has no pty module
    pty = None

KIT = Path(__file__).resolve().parents[1]
INSTALL = KIT / "install.sh"
RIPWIRE_VERSION = "0.7.0"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ripwire_platform():
    """Release asset platform (macos-arm64, linux-arm64, linux-x64) or None."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    pkg_os = {"darwin": "macos", "linux": "linux"}.get(system)
    pkg_arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(
        machine
    )
    if not pkg_os or not pkg_arch:
        return None
    plat = "%s-%s" % (pkg_os, pkg_arch)
    return plat if plat in ("macos-arm64", "linux-arm64", "linux-x64") else None


@unittest.skipUnless(shutil.which("git"), "git is required for the install tests")
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ork-install-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.kit = self.tmp / "kit"
        self.bin_dir = self.home / "bin"
        self.source = self.git_toplevel()

        self.env = dict(os.environ)
        # Never leak or touch the real user's locations or secret backends.
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            self.env.pop(key, None)
        self.env.update(
            HOME=str(self.home),
            ORK_HOME=str(self.home / ".orkestra"),
            ORK_CONF=str(self.home / ".config" / "orkestra"),
            ORK_SECRET_BACKENDS="file",
            PATH=os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
        )

    def git_toplevel(self):
        out = subprocess.run(
            ["git", "-C", str(KIT), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        )
        return Path(out.stdout.strip())

    def run_install(self, *extra, home=None, bin_dir=None, ripwire=False, env=None,
                    setup=False, stdin=None):
        args = [
            "bash",
            str(INSTALL),
            "--local",
            str(self.source),
            "--home",
            str(home or self.kit),
            "--bin-dir",
            str(bin_dir or self.bin_dir),
        ]
        if not setup:
            args.append("--no-setup")
        if not ripwire:
            args.append("--no-ripwire")
        args.extend(extra)
        return subprocess.run(
            args,
            env=env or self.env,
            cwd=str(self.source),
            capture_output=True,
            text=True,
            stdin=stdin,
        )

    def ripwire_stub(self, plat):
        """Build a fake release tarball plus a curl stub that serves it."""
        top = "ripwire-%s-%s" % (RIPWIRE_VERSION, plat)
        build = self.tmp / "ripwire-build" / top
        build.mkdir(parents=True)
        binary = build / "ripwire"
        binary.write_text("#!/bin/sh\necho ripwire-fake\n")
        binary.chmod(0o755)
        tarball = self.tmp / ("ripwire-%s-%s.tar.gz" % (RIPWIRE_VERSION, plat))
        with tarfile.open(tarball, "w:gz") as tf:
            tf.add(str(build), arcname=top)

        stub_dir = self.tmp / "stub-bin"
        stub_dir.mkdir()
        log = self.tmp / "curl.log"
        stub = stub_dir / "curl"
        stub.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "printf '%s\\n' \"$*\" >> \"${CURL_LOG:?}\"\n"
            "out=\"\"\n"
            "while [ $# -gt 0 ]; do\n"
            "  case \"$1\" in\n"
            "    -o) out=$2; shift 2 ;;\n"
            "    --retry) shift 2 ;;\n"
            "    -*) shift ;;\n"
            "    *) shift ;;\n"
            "  esac\n"
            "done\n"
            "[ -n \"$out\" ] || exit 0\n"
            "cp \"${FAKE_TARBALL:?}\" \"$out\"\n"
        )
        stub.chmod(0o755)
        # Some sandboxes block the platform's default temp dir; make mktemp use
        # the test process's TMPDIR (which is writable) instead.
        real_mktemp = shutil.which("mktemp")
        if real_mktemp:
            mktemp = stub_dir / "mktemp"
            mktemp.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "exec %s -d \"${TMPDIR:-/tmp}/ork-install-test.XXXXXX\"\n"
                % shlex.quote(real_mktemp)
            )
            mktemp.chmod(0o755)

        env = dict(self.env)
        env["PATH"] = str(stub_dir) + os.pathsep + env["PATH"]
        env["CURL_LOG"] = str(log)
        env["FAKE_TARBALL"] = str(tarball)
        env["ORK_TEST_RIPWIRE_SHA"] = sha256(tarball)
        return env, tarball, log

    def kit_commands(self):
        return sorted(p.name for p in (self.source / "bin").glob("ork-*") if p.is_file())

    def test_fresh_install_links_commands_and_is_idempotent(self):
        expected = self.kit_commands()
        self.assertTrue(expected, "this checkout has no bin/ork-* commands")

        first = self.run_install()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue((self.kit / ".git").is_dir())
        self.assertEqual(sorted(p.name for p in self.bin_dir.iterdir()), expected)
        for name in expected:
            link = self.bin_dir / name
            self.assertTrue(link.is_symlink(), "%s is not a symlink" % link)
            self.assertEqual(
                Path(os.path.realpath(link)),
                Path(os.path.realpath(self.kit / "bin" / name)),
            )
        # Private helpers are never linked.
        self.assertFalse((self.bin_dir / "_ork_registry.py").exists())

        second = self.run_install()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(sorted(p.name for p in self.bin_dir.iterdir()), expected)
        for name in expected:
            self.assertTrue((self.bin_dir / name).is_symlink())

    def test_non_git_directory_exits_10_and_is_untouched(self):
        target = self.tmp / "not-git"
        target.mkdir()
        keep = target / "keep.txt"
        keep.write_text("user data\n")
        before = sha256(keep)

        result = self.run_install(home=target)
        self.assertEqual(result.returncode, 10, result.stderr)
        self.assertIn(str(target), result.stderr)
        self.assertIn("--home", result.stderr)
        self.assertEqual(sha256(keep), before)
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["keep.txt"])
        self.assertFalse((target / ".git").exists())
        self.assertFalse(self.bin_dir.exists())

    def test_dirty_checkout_exits_10_and_is_untouched(self):
        target = self.tmp / "dirty"
        subprocess.run(
            ["git", "clone", "-q", str(self.source), str(target)],
            check=True,
            capture_output=True,
        )
        dirty = target / "dirty.txt"
        dirty.write_text("local edit\n")

        result = self.run_install(home=target)
        self.assertEqual(result.returncode, 10, result.stderr)
        self.assertIn("local changes", result.stderr)
        self.assertEqual(dirty.read_text(), "local edit\n")
        self.assertFalse(self.bin_dir.exists())

    def test_existing_regular_file_in_bin_dir_is_kept(self):
        self.bin_dir.mkdir(parents=True)
        existing = self.bin_dir / "ork-run"
        existing.write_text("keep me\n")

        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("warning", result.stderr.lower())
        self.assertIn("ork-run", result.stderr)
        self.assertFalse(existing.is_symlink())
        self.assertEqual(existing.read_text(), "keep me\n")
        # Everything else was still linked.
        self.assertTrue((self.bin_dir / "ork-protocol").is_symlink())

    def test_uninstall_removes_only_our_links(self):
        installed = self.run_install()
        self.assertEqual(installed.returncode, 0, installed.stderr)
        ours = [p for p in self.bin_dir.iterdir() if p.is_symlink()]
        self.assertTrue(ours)

        foreign_file = self.bin_dir / "notes.txt"
        foreign_file.write_text("mine\n")
        foreign_link = self.bin_dir / "other-tool"
        foreign_link.symlink_to("/nonexistent/other-tool")

        result = subprocess.run(
            [
                "bash",
                str(INSTALL),
                "--uninstall",
                "--home",
                str(self.kit),
                "--bin-dir",
                str(self.bin_dir),
            ],
            env=self.env,
            cwd=str(self.source),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        remaining = sorted(p.name for p in self.bin_dir.iterdir())
        self.assertEqual(remaining, ["notes.txt", "other-tool"])
        self.assertTrue(foreign_link.is_symlink())
        self.assertEqual(foreign_file.read_text(), "mine\n")
        # The kit itself is kept and the user is told how to remove it.
        self.assertTrue((self.kit / "bin" / "ork-protocol").is_file())
        self.assertIn("rm -rf", result.stdout)
        self.assertIn(str(self.kit), result.stdout)

    def test_bad_usage_exits_2_and_help_exits_0(self):
        bad = subprocess.run(
            ["bash", str(INSTALL), "--nope"],
            env=self.env,
            cwd=str(self.source),
            capture_output=True,
            text=True,
        )
        self.assertEqual(bad.returncode, 2)
        help_run = subprocess.run(
            ["bash", str(INSTALL), "--help"],
            env=self.env,
            cwd=str(self.source),
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_run.returncode, 0)
        self.assertIn("--uninstall", help_run.stdout)

    def test_ripwire_download_url_matches_platform(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, log = self.ripwire_stub(plat)

        result = self.run_install(ripwire=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = (
            "https://github.com/redhat-et/ripwire/releases/download/v%s/"
            "ripwire-%s-%s.tar.gz" % (RIPWIRE_VERSION, RIPWIRE_VERSION, plat)
        )
        self.assertIn(expected, log.read_text())
        # The old (404) repository must never be contacted.
        self.assertNotIn("alperenyslz/ripwire", log.read_text())

    def test_ripwire_installs_and_links_binary(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, _ = self.ripwire_stub(plat)

        result = self.run_install(ripwire=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.kit / "vendor" / "ripwire" / "ripwire"
        self.assertTrue(target.is_file(), "ripwire was not vendored")
        link = self.bin_dir / "ripwire"
        self.assertTrue(link.is_symlink(), "ripwire was not linked into BIN_DIR")
        self.assertEqual(Path(os.path.realpath(link)), Path(os.path.realpath(target)))
        run = subprocess.run([str(link)], capture_output=True, text=True, env=env)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), "ripwire-fake")

    def test_ripwire_sha_mismatch_warns_and_does_not_link(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, _ = self.ripwire_stub(plat)
        env["ORK_TEST_RIPWIRE_SHA"] = "0" * 64

        result = self.run_install(ripwire=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SHA256 mismatch", result.stderr)
        link = self.bin_dir / "ripwire"
        self.assertFalse(link.exists())
        self.assertFalse(link.is_symlink())
        self.assertFalse((self.kit / "vendor" / "ripwire" / "ripwire").exists())

    def test_uninstall_removes_ripwire_link(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, _ = self.ripwire_stub(plat)

        installed = self.run_install(ripwire=True, env=env)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        link = self.bin_dir / "ripwire"
        self.assertTrue(link.is_symlink())

        result = subprocess.run(
            [
                "bash",
                str(INSTALL),
                "--uninstall",
                "--home",
                str(self.kit),
                "--bin-dir",
                str(self.bin_dir),
            ],
            env=self.env,
            cwd=str(self.source),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(link.exists())
        self.assertFalse(link.is_symlink())

    def test_ripwire_keeps_a_foreign_symlink(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, _ = self.ripwire_stub(plat)
        external = self.tmp / "tools" / "ripwire"
        external.parent.mkdir()
        external.write_text("#!/bin/sh\necho user-managed\n")
        external.chmod(0o755)
        self.bin_dir.mkdir(parents=True)
        link = self.bin_dir / "ripwire"
        link.symlink_to(external)

        result = self.run_install(ripwire=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("leaving it untouched", result.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.path.realpath(link)), Path(os.path.realpath(external)))
        # The kit copy is still installed; only the PATH link was preserved.
        self.assertTrue((self.kit / "vendor" / "ripwire" / "ripwire").is_file())

        # Uninstall must not remove the user's link either.
        uninstall = subprocess.run(
            ["bash", str(INSTALL), "--uninstall",
             "--home", str(self.kit), "--bin-dir", str(self.bin_dir)],
            env=self.env, cwd=str(self.source), capture_output=True, text=True,
        )
        self.assertEqual(uninstall.returncode, 0, uninstall.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.path.realpath(link)), Path(os.path.realpath(external)))

    def test_ripwire_keeps_a_symlink_chain_leaving_the_kit(self):
        # bin/ripwire -> kit/vendor/ripwire-link -> external is user-managed: the first hop
        # is inside the kit, but the chain ends outside, so it must be left untouched.
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, _ = self.ripwire_stub(plat)
        first = self.run_install(ripwire=True, env=env)
        self.assertEqual(first.returncode, 0, first.stderr)

        external = self.tmp / "tools" / "ripwire"
        external.parent.mkdir()
        external.write_text("#!/bin/sh\necho user-managed\n")
        external.chmod(0o755)
        hop = self.kit / "vendor" / "ripwire-link"
        hop.symlink_to(external)
        link = self.bin_dir / "ripwire"
        link.unlink()
        link.symlink_to(hop)

        second = self.run_install(ripwire=True, env=env)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("leaving it untouched", second.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.path.realpath(link)), Path(os.path.realpath(external)))
        # The kit copy is still installed; only the PATH link was preserved.
        self.assertTrue((self.kit / "vendor" / "ripwire" / "ripwire").is_file())

    def test_ripwire_keeps_an_existing_regular_file(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, _, _ = self.ripwire_stub(plat)
        self.bin_dir.mkdir(parents=True)
        wrapper = self.bin_dir / "ripwire"
        wrapper.write_text("#!/bin/sh\necho my wrapper\n")

        result = self.run_install(ripwire=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("leaving it untouched", result.stderr)
        self.assertFalse(wrapper.is_symlink())
        self.assertEqual(wrapper.read_text(), "#!/bin/sh\necho my wrapper\n")

    def test_failed_ripwire_reinstall_keeps_the_working_copy(self):
        plat = ripwire_platform()
        if plat is None:
            self.skipTest("no ripwire build for this platform")
        env, tarball, _ = self.ripwire_stub(plat)
        first = self.run_install(ripwire=True, env=env)
        self.assertEqual(first.returncode, 0, first.stderr)
        target = self.kit / "vendor" / "ripwire" / "ripwire"
        link = self.bin_dir / "ripwire"
        self.assertTrue(target.is_file())
        self.assertTrue(link.is_symlink())

        # Same download path and hash, but the payload no longer unpacks.
        tarball.write_bytes(b"not a tarball\n")
        env["ORK_TEST_RIPWIRE_SHA"] = sha256(tarball)
        second = self.run_install(ripwire=True, env=env)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("keeping the existing copy", second.stderr)
        self.assertTrue(target.is_file(), "the working ripwire copy was removed")
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.path.realpath(link)), Path(os.path.realpath(target)))
        run = subprocess.run([str(link)], capture_output=True, text=True, env=env)
        self.assertEqual(run.stdout.strip(), "ripwire-fake")

    @unittest.skipUnless(pty is not None, "the pty module is required")
    def test_setup_handoff_requires_a_tty_stdout(self):
        # A terminal on stdin is not enough: with stdout redirected ork-setup exits 2
        # ("no terminal and no --answers"), which made a full install report failure.
        installed = self.run_install()
        self.assertEqual(installed.returncode, 0, installed.stderr)

        try:
            master, slave = pty.openpty()
        except OSError as exc:
            self.skipTest("cannot allocate a pty: %s" % exc)
        try:
            result = self.run_install(setup=True, stdin=slave)
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("no terminal", result.stderr)
        self.assertIn("next: ork-setup", result.stdout)

    def test_help_documents_the_offline_install(self):
        help_run = subprocess.run(
            ["bash", str(INSTALL), "--help"],
            env=self.env,
            cwd=str(self.source),
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_run.returncode, 0)
        self.assertIn("--local PATH --no-ripwire", help_run.stdout)


if __name__ == "__main__":
    unittest.main()
