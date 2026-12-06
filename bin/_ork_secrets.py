#!/usr/bin/env python3
"""Portable secret store for the orkestra kit. Values never reach argv, logs, or any file but the secrets file.

Backend chain for `get` (the bash caller reads the env var first, see ork_secret in _ork_common.sh):
  keychain     macOS `security` (account "orkestra")      value written through `security -i` on stdin (-X hex)
  secret-tool  Linux libsecret (attributes service <service>, account orkestra)   value on stdin
  file         $ORK_CONF/secrets   one `service=value` line each; dir 0700, file 0600, owned by the user.
               A file that is wider than 0600, owned by someone else, or not a regular file is REFUSED
               on read (one warning on stderr, nothing returned) and on write.
ORK_SECRET_BACKENDS (comma list of keychain,secret-tool,file) limits the chain (used by tests).

CLI (used by ork_secret and by bin/ork-secret):
  _ork_secrets.py get <service>      print the value (no trailing newline); exit 1 and print nothing when missing
"""
import binascii
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ACCOUNT = "orkestra"
BACKENDS = ("keychain", "secret-tool", "file")
SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
TIMEOUT = 20


class SecretError(Exception):
    pass


def warn(msg):
    sys.stderr.write("ork-secret: %s\n" % msg)


def conf_dir(env=None):
    env = os.environ if env is None else env
    return env.get("ORK_CONF") or os.path.join(os.path.expanduser("~"), ".config", "orkestra")


def secrets_path(env=None):
    return os.path.join(conf_dir(env), "secrets")


def check_service(service):
    if not isinstance(service, str) or not SERVICE_RE.match(service) or len(service) > 128:
        raise SecretError("bad service name (letters, digits, . _ - only)")
    return service


def check_value(value):
    if not value:
        raise SecretError("empty value refused")
    if "\n" in value or "\r" in value or "\0" in value:
        raise SecretError("value must be a single line without NUL")
    return value


def available(env=None):
    """Backends usable here, in chain order."""
    env = os.environ if env is None else env
    allowed = [b.strip() for b in (env.get("ORK_SECRET_BACKENDS") or ",".join(BACKENDS)).split(",") if b.strip()]
    out = []
    for b in BACKENDS:
        if b not in allowed:
            continue
        if b == "keychain" and shutil.which("security", path=env.get("PATH")):
            out.append(b)
        elif b == "secret-tool" and shutil.which("secret-tool", path=env.get("PATH")):
            out.append(b)
        elif b == "file":
            out.append(b)
    return out


def _run(argv, stdin=None, env=None):
    # env: the same mapping available() resolved the binary with (its PATH), so the binary that was found is the one run
    try:
        return subprocess.run(argv, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=TIMEOUT, env=None if env is None else dict(env))
    except (OSError, subprocess.SubprocessError):
        return None


# --- keychain / secret-tool ---------------------------------------------------------------------------
def _kc_get(service, env=None):
    r = _run(["security", "find-generic-password", "-a", ACCOUNT, "-s", service, "-w"], env=env)
    if r is None or r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace").rstrip("\n") or None


def _kc_set(service, value, env=None):
    # `security add-generic-password -w` would need the value in argv or a TTY prompt; `security -i` reads the
    # command from stdin instead, and -X takes the value as hex (no quoting problems, never in argv).
    hexv = binascii.hexlify(value.encode("utf-8")).decode("ascii")
    cmd = "add-generic-password -U -a %s -s %s -X %s\n" % (ACCOUNT, service, hexv)
    r = _run(["security", "-i"], stdin=cmd.encode("ascii"), env=env)
    if r is None or r.returncode != 0:
        raise SecretError("security add-generic-password failed")


def _kc_delete(service, env=None):
    r = _run(["security", "delete-generic-password", "-a", ACCOUNT, "-s", service], env=env)
    return r is not None and r.returncode == 0


def _st_get(service, env=None):
    r = _run(["secret-tool", "lookup", "service", service, "account", ACCOUNT], env=env)
    if r is None or r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace").rstrip("\n") or None


def _st_set(service, value, env=None):
    r = _run(["secret-tool", "store", "--label=orkestra " + service, "service", service, "account", ACCOUNT],
             stdin=(value + "\n").encode("utf-8"), env=env)
    if r is None or r.returncode != 0:
        raise SecretError("secret-tool store failed")


def _st_delete(service, env=None):
    r = _run(["secret-tool", "clear", "service", service, "account", ACCOUNT], env=env)
    return r is not None and r.returncode == 0


# --- file backend -------------------------------------------------------------------------------------
def _st_unsafe(st):
    """None when an lstat/fstat result describes a safe secrets file, else the reason."""
    if not stat.S_ISREG(st.st_mode):
        return "not a regular file"
    if st.st_uid != os.geteuid():
        return "not owned by you"
    if stat.S_IMODE(st.st_mode) != 0o600:
        return "mode %04o is not 0600 (run: chmod 600 file)" % stat.S_IMODE(st.st_mode)
    return None


def _file_unsafe(path):
    """None when `path` is a safe secrets file, else the reason (the file is then neither read nor written)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return "cannot stat (%s)" % exc.strerror
    return _st_unsafe(st)


def _file_read_all(env=None, quiet=False):
    path = secrets_path(env)
    why = _file_unsafe(path)
    if not why:
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return {}
        except OSError as exc:
            fd, why = None, "cannot open (%s)" % exc.strerror
        else:
            # re-check the file we actually hold: the path may have been swapped between lstat and open
            why = _st_unsafe(os.fstat(fd))
            if why:
                os.close(fd)
    if why:
        if not quiet:
            warn("refusing to use %s: %s" % (path, why))
        return None
    with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as fh:
        data = {}
        for line in fh.read().splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v
        return data


def _file_get(service, env=None):
    data = _file_read_all(env)
    return (data or {}).get(service) or None


def _file_write_all(data, env=None):
    path = secrets_path(env)
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    why = _file_unsafe(path)
    if why:
        raise SecretError("refusing to write %s: %s" % (path, why))
    fd, tmp = tempfile.mkstemp(prefix=".secrets.", dir=d)   # mkstemp creates 0600
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for k in sorted(data):
                fh.write("%s=%s\n" % (k, data[k]))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _file_set(service, value, env=None):
    data = _file_read_all(env, quiet=True)
    path = secrets_path(env)
    if data is None:
        raise SecretError("refusing to write %s: %s" % (path, _file_unsafe(path) or "unreadable"))
    data[service] = value
    _file_write_all(data, env)


def _file_delete(service, env=None):
    data = _file_read_all(env, quiet=True)
    if data is None:
        warn("not deleting from %s: %s" % (secrets_path(env), _file_unsafe(secrets_path(env)) or "unreadable"))
        return False
    if service not in data:
        return False
    del data[service]
    _file_write_all(data, env)
    return True


# --- public API ---------------------------------------------------------------------------------------
def get_from(backend, service, env=None):
    check_service(service)
    if backend == "keychain":
        return _kc_get(service, env)
    if backend == "secret-tool":
        return _st_get(service, env)
    return _file_get(service, env)


def get(service, env=None):
    """(value, backend) from the first backend holding it, else (None, None)."""
    check_service(service)
    for b in available(env):
        v = get_from(b, service, env)
        if v:
            return v, b
    return None, None


def state(service, env=None):
    """(present?, backend name or None). Never returns the value."""
    v, b = get(service, env)
    return (v is not None), b


def set(service, value, backend=None, env=None):
    check_service(service)
    check_value(value)
    avail = available(env)
    if backend is None:
        if not avail:
            raise SecretError("no backend available")
        backend = avail[0]
    elif backend not in avail:
        raise SecretError("backend %s is not available" % backend)
    if backend == "keychain":
        _kc_set(service, value, env)
    elif backend == "secret-tool":
        _st_set(service, value, env)
    else:
        _file_set(service, value, env)
    return backend


def delete(service, env=None):
    """Remove the service from every available backend; returns the backends that held it."""
    check_service(service)
    gone = []
    for b in available(env):
        if b == "keychain":
            if _kc_get(service, env) is not None and _kc_delete(service, env):
                gone.append(b)
        elif b == "secret-tool":
            if _st_get(service, env) is not None and _st_delete(service, env):
                gone.append(b)
        elif _file_delete(service, env):
            gone.append(b)
    return gone


def main(argv):
    if len(argv) == 3 and argv[1] == "get":
        try:
            v, _ = get(argv[2])
        except SecretError as exc:
            warn(str(exc))
            return 1
        if v is None:
            return 1
        sys.stdout.write(v)
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
