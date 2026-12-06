"""Newline rejection for bin/ork-registry (owner f2).

`ork-registry get` prints one `key<TAB>value` line per field and bin/ork-run reads it line by
line; a newline inside a string field would silently truncate the value. Every command that
loads the registry must reject it with the same status/output as the other field errors.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(KIT, "bin")
REGISTRY = os.path.join(BIN, "ork-registry")
SETUP = os.path.join(BIN, "ork-setup")

CONDUCTOR = '[conductor]\nhost = "claude-code"\n\n'
NEWLINE_MSG = ("instrument 'mycli' field 'run' contains a newline; "
               "put multi-line commands in a script and call it")


class RegistryNewlineTest(unittest.TestCase):
    """Isolates ORK_CONF / ORK_INSTRUMENTS so the user's real config is never read or written."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ork-registry-newline-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        os.makedirs(self.conf)
        self._saved = {k: os.environ.get(k) for k in ("ORK_CONF", "ORK_INSTRUMENTS")}
        os.environ["ORK_CONF"] = self.conf
        os.environ.pop("ORK_INSTRUMENTS", None)
        self.addCleanup(self._restore_env)
        self.env = dict(os.environ)
        self.env["HOME"] = self.tmp

    def _restore_env(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write_registry(self, body, name="mycli"):
        """A registry in $ORK_CONF with one `cli` instrument built from `body`."""
        path = os.path.join(self.conf, "instruments.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(CONDUCTOR
                     + "[instrument.%s]\nkind = \"cli\"\n%s\n"
                     % (name, textwrap.dedent(body).strip("\n")))
        return path

    def registry(self, *args):
        return subprocess.run([sys.executable, REGISTRY] + list(args),
                              capture_output=True, text=True, env=self.env)

    def test_newline_run_fails_validate(self):
        self.write_registry('run = "printf \'a\\nb\'"')  # TOML \n -> a real newline in run
        p = self.registry("validate")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(NEWLINE_MSG, p.stderr)
        self.assertEqual(p.stdout, "")

    def test_newline_run_fails_get_without_partial_dump(self):
        self.write_registry('run = "printf \'a\\nb\'"')
        p = self.registry("get", "mycli")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(NEWLINE_MSG, p.stderr)
        self.assertEqual(p.stdout, "", "a rejected instrument must not be dumped")

    def test_multiline_toml_string_is_rejected_too(self):
        self.write_registry('run = """printf \'a\nb\'"""')
        p = self.registry("validate")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(NEWLINE_MSG, p.stderr)

    def test_nested_newline_names_the_field_path(self):
        self.write_registry('run = "mycli {worktree}"\n'
                            'models = { default = "a\\nb" }\n'
                            'roles = ["code", "a\\rb"]')
        p = self.registry("validate")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("instrument 'mycli' field 'models.default' contains a newline", p.stderr)
        self.assertIn("instrument 'mycli' field 'roles[1]' contains a newline", p.stderr)

    def test_setup_answers_reject_a_newline_before_saving(self):
        # _ork_setup validates through _ork_registry.validate, so a newline that every
        # CLI lookup rejects must also fail here instead of being written to disk.
        answers = os.path.join(self.tmp, "answers.toml")
        with open(answers, "w", encoding="utf-8") as fh:
            fh.write('[setup]\nconductor = "none"\n\n'
                     '[[instrument]]\nname = "mycli"\nkind = "cli"\nrun = "echo ok"\n'
                     'description = "first\\nsecond"\n')
        p = subprocess.run([sys.executable, SETUP, "--answers", answers, "--dry-run"],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("instrument 'mycli' field 'description' contains a newline", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.conf, "instruments.toml")))

    def test_newline_in_table_name_is_rejected(self):
        # The table name is part of the normalized instrument and is dumped by `get`.
        self.write_registry('run = "printf ok"', name='"bad\\nname"')
        p = self.registry("validate")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("field 'name' contains a newline", p.stderr)
        p = self.registry("get", "bad\nname")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(p.stdout, "", "a rejected instrument must not be dumped")

    def test_ignored_name_field_does_not_fail_validation(self):
        # A body `name` is shadowed by the table name and is never dumped, so a newline
        # there must not reject an otherwise valid instrument.
        self.write_registry('run = "printf ok"\nname = "extra\\nmetadata"')
        p = self.registry("validate")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = self.registry("get", "mycli")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("name\tmycli", p.stdout)
        self.assertNotIn("extra", p.stdout)

    def test_single_line_run_still_ok(self):
        self.write_registry('run = "printf \'a b\'"')
        p = self.registry("validate")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(p.stdout.startswith("valid: "), p.stdout)
        p = self.registry("get", "mycli")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("run\tprintf 'a b'", p.stdout)


if __name__ == "__main__":
    unittest.main()
