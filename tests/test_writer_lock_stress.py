"""Stress test for the writer-slot lock in bin/_ork_common.sh.

Six acquirers race for a single slot (max_parallel_writers = 1) with
ORK_WRITER_WAIT=0. Every round must leave exactly one process holding the
slot (exit 0) while the other five reroute (exit 7), and never more than one
live marker while the winner still holds it.
"""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
COMMON = BIN / "_ork_common.sh"

N_ACQUIRERS = 6
ROUNDS = 15


class WriterLockStressTest(unittest.TestCase):
    def test_six_acquirers_take_one_slot_each_round(self):
        script = (
            '. "$1"; shift\n'
            'ork_writer_slot_acquire test\n'
            'echo GOT >> "$GOT_FILE"\n'
            'for ((i = 0; i < 400; i++)); do [ ! -e "$RELEASE" ] || break; sleep 0.02; done\n'
        )
        for round_no in range(ROUNDS):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                conf = root / "conf"
                conf.mkdir()
                (conf / "policy.toml").write_text(
                    'autonomy = "auto-local"\nmax_parallel_writers = 1\n'
                )
                writers = conf / "writers"
                got = root / "writer-got"
                release = root / "writer-release"
                env = dict(
                    os.environ,
                    HOME=str(root),
                    ORK_CONF=str(conf),
                    ORK_POLICY=str(conf / "policy.toml"),
                    ORK_WRITER_WAIT="0",
                    GOT_FILE=str(got),
                    RELEASE=str(release),
                )
                procs = [
                    subprocess.Popen(
                        ["bash", "-c", script, "bash", str(COMMON)],
                        cwd=str(root),
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                    for _ in range(N_ACQUIRERS)
                ]
                try:
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        if got.exists() and got.read_text().strip():
                            break
                        time.sleep(0.01)
                    self.assertTrue(
                        got.exists() and got.read_text().strip(),
                        f"round {round_no}: no acquirer won the slot",
                    )
                    # Let every loser observe the winner's marker and reroute before we
                    # release the winner: the only process still running must be the winner.
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        alive = [p for p in procs if p.poll() is None]
                        if len(alive) == 1:
                            break
                        time.sleep(0.01)
                    self.assertEqual(
                        len([p for p in procs if p.poll() is None]),
                        1,
                        f"round {round_no}: expected only the winner to still run",
                    )
                    # The winner still holds the slot here, so at most one live marker.
                    markers = [p for p in writers.iterdir() if p.is_file()]
                    self.assertLessEqual(
                        len(markers), 1, f"round {round_no}: markers {markers}"
                    )
                finally:
                    release.touch()
                    outs = [p.communicate(timeout=15) for p in procs]

                codes = sorted(p.returncode for p in procs)
                self.assertEqual(
                    codes,
                    [0] + [7] * (N_ACQUIRERS - 1),
                    f"round {round_no}: codes {codes}, stderr {[o[1] for o in outs]}",
                )
                self.assertEqual(
                    got.read_text().splitlines(),
                    ["GOT"],
                    f"round {round_no}: {got.read_text()!r}",
                )
                for p, out in zip(procs, outs):
                    if p.returncode == 7:
                        self.assertIn("REROUTE writers:", out[1])
                # The winner releases its marker on exit and drops the lock: nothing remains.
                self.assertEqual(
                    list(writers.iterdir()),
                    [],
                    f"round {round_no}: leftovers {list(writers.iterdir())}",
                )


if __name__ == "__main__":
    unittest.main()
