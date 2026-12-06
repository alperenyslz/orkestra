#!/usr/bin/env python3
"""Advisory lock holder for ork_writer_lock in bin/_ork_common.sh.

Usage: _ork_lock.py <dir> <ready-file> <release-file> <parent-pid> <timeout-seconds>

Opens the directory <dir> and takes an exclusive fcntl.flock on it. The lock is held by this
process and released automatically when it exits for any reason, so a killed writer never leaves
a stale lock behind. Writes <ready-file> once the lock is held, then holds it until <release-file>
appears or the parent process (the bash caller) is gone.
"""
import fcntl
import os
import sys
import time


def main():
    if len(sys.argv) != 6:
        print(__doc__, file=sys.stderr)
        return 2
    dirpath, ready, release, parent_s, timeout_s = sys.argv[1:6]
    parent = int(parent_s)
    timeout = float(timeout_s)
    try:
        fd = os.open(dirpath, os.O_RDONLY)
    except OSError:
        return 1
    held = False
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    return 1
                time.sleep(0.05)
        try:
            with open(ready, "w") as fh:
                fh.write(str(os.getpid()))
        except OSError:
            return 1
        while True:
            if os.path.exists(release) or os.getppid() != parent:
                break
            time.sleep(0.05)
        return 0
    finally:
        if held:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)
        for path in (ready, release):
            try:
                os.remove(path)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
