#!/usr/bin/env python3
"""Encrypt and decrypt backup sets to the operator's OpenPGP key, and make that key.

`gpg` is run as a separate program, by a fixed path per platform, against a
throwaway GnuPG home this module makes and removes — never the account's own
`~/.gnupg`. Every call is `--batch --no-tty`, so a missing passphrase or a
prompt gpg would otherwise raise fails the call instead of hanging it.

    with GpgHome() as home:          # one throwaway home for a whole run
        for source, destination in files:
            home.encrypt(source, destination, public_key_file)

`encrypt`, `decrypt`, `new_key` and `check_public_key` below are the same four
operations as plain functions, each opening its own throwaway home for a
single call — fine for `new_key` and `check_public_key`, which run once, but
wasteful for a backup run's many files, which is what `GpgHome` is for.

A passphrase is always passed to gpg over a pipe file descriptor
(`--passphrase-fd`), never on the command line or in the environment, and
`new_key` never writes the passphrase or an unprotected private key to disk —
it returns them, and printing them is the caller's choice, not this module's.
"""

from __future__ import annotations

import os
import platform
import secrets
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

# As bin/deploy_core.py's GPG_PROGRAMS: payload/ code cannot import from bin/,
# so the constant is copied rather than shared.
GPG_PROGRAMS = {"Darwin": "/opt/homebrew/bin/gpg", "Linux": "/usr/bin/gpg"}
GPGCONF_PROGRAMS = {"Darwin": "/opt/homebrew/bin/gpgconf", "Linux": "/usr/bin/gpgconf"}

# A throwaway home's agent socket is a Unix domain socket, and macOS refuses
# to bind one past about 104 bytes. `tempfile.mkdtemp`'s default directory
# honours `$TMPDIR`, which on a sandboxed or per-session run can already be
# most of that budget, so the home is made under `/tmp` directly instead,
# whatever `$TMPDIR` is set to.
SHORT_TMP = "/tmp"

# The user ID a generated key carries. It names nothing about the account or
# machine it was made on, only what the key is for.
KEY_USER_ID = "Builder backup key"


class Failed(Exception):
    """A gpg operation that did not succeed, with the reason in words."""


def _program(programs: dict, what: str) -> str:
    system = platform.system()
    try:
        return programs[system]
    except KeyError:
        raise Failed(f"no {what} is known for {system}") from None


def gpg_program() -> str:
    return _program(GPG_PROGRAMS, "gpg program")


def gpgconf_program() -> str:
    return _program(GPGCONF_PROGRAMS, "gpgconf program")


def _tail(data: bytes, limit: int = 4000) -> str:
    return data.decode("utf-8", "replace").strip()[-limit:]


def _env(home: str) -> dict:
    """A minimal environment: gpg reads its state from `home` alone, and
    never the account's own `~/.gnupg` or dotfiles."""
    return {"GNUPGHOME": home, "HOME": home, "PATH": "/usr/bin:/bin"}


def _gpg(home: str, args: list[str], *, passphrase: str | None = None,
         stdout=subprocess.PIPE) -> subprocess.CompletedProcess:
    """Run gpg against `home`. `passphrase`, when given, is handed to gpg over
    a pipe file descriptor that is never on the command line or in the
    environment, with `--pinentry-mode loopback` so gpg reads it there instead
    of raising a prompt `--batch` would otherwise fail on."""
    common = [gpg_program(), "--homedir", home, "--batch", "--no-tty", "--quiet"]
    if passphrase is None:
        return subprocess.run([*common, *args], env=_env(home), stdout=stdout,
                              stderr=subprocess.PIPE)
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, (passphrase + "\n").encode("utf-8"))
    finally:
        os.close(write_fd)
    try:
        full = [*common, "--pinentry-mode", "loopback", "--passphrase-fd", str(read_fd), *args]
        return subprocess.run(full, env=_env(home), pass_fds=(read_fd,), stdout=stdout,
                              stderr=subprocess.PIPE)
    finally:
        os.close(read_fd)


@contextmanager
def _replacing(destination: Path):
    """An open file, mode 0600, that becomes `destination` when the block
    succeeds and is deleted when it does not.

    gpg writes to this file through its standard output rather than opening a
    name itself: gpg would create the file readable by other accounts, and
    would follow a link planted at a name somebody could guess."""
    fd, tmp = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.")
    try:
        with open(fd, "wb") as f:
            yield f
        os.replace(tmp, destination)
    except BaseException:
        os.unlink(tmp)
        raise


class GpgHome:
    """A throwaway GnuPG home, mode 0700 under `/tmp`, removed on exit.

    Any gpg-agent an operation starts is stopped with `gpgconf --kill all`
    before the directory goes. One instance may run many calls — a backup of
    about 100,000 files, say — so `encrypt` and `decrypt` are instance methods
    rather than something that rebuilds the home per call.
    """

    def __init__(self) -> None:
        self.path: str | None = None
        self._imported: set[str] = set()

    def __enter__(self) -> "GpgHome":
        self.path = tempfile.mkdtemp(prefix="bb-gnupg-", dir=SHORT_TMP)
        os.chmod(self.path, 0o700)
        return self

    def __exit__(self, *exc) -> None:
        if self.path is None:
            return
        try:
            subprocess.run([gpgconf_program(), "--homedir", self.path, "--kill", "all"],
                           env=_env(self.path), capture_output=True)
        except OSError:
            pass
        shutil.rmtree(self.path, ignore_errors=True)
        self.path = None

    def encrypt(self, source, destination, public_key_file, *, compress: bool = True) -> None:
        """Encrypt `source` to `destination`, to the key in `public_key_file`.

        Written to a temporary name in `destination`'s directory, mode 0600,
        and renamed into place on success. `source` is never touched, so it
        may be a hard link to a live file."""
        args = ["--trust-model", "always"]
        if not compress:
            args += ["--compress-level", "0"]
        args += ["--encrypt", "--recipient-file", str(public_key_file),
                 "--output", "-", str(source)]
        with _replacing(Path(destination)) as out:
            result = _gpg(self.path, args, stdout=out)
            if result.returncode != 0:
                raise Failed(f"gpg could not encrypt {source}: {_tail(result.stderr)}")

    def decrypt(self, source, destination, private_key_file, passphrase: str) -> None:
        """Decrypt `source` to `destination`, importing `private_key_file` into
        this home the first time it is used. `destination` is mode 0600, and a
        failure leaves no part of it."""
        if str(private_key_file) not in self._imported:
            imported = _gpg(self.path, ["--import", str(private_key_file)], passphrase=passphrase)
            if imported.returncode != 0:
                raise Failed(f"gpg could not import {private_key_file}: {_tail(imported.stderr)}")
            self._imported.add(str(private_key_file))
        with _replacing(Path(destination)) as out:
            result = _gpg(self.path, ["--decrypt", "--output", "-", str(source)],
                          passphrase=passphrase, stdout=out)
            if result.returncode != 0:
                raise Failed(f"gpg could not decrypt {source}: {_tail(result.stderr)}")


def encrypt(source, destination, public_key_file, *, compress: bool = True) -> None:
    with GpgHome() as home:
        home.encrypt(source, destination, public_key_file, compress=compress)


def decrypt(source, destination, private_key_file, passphrase: str) -> None:
    with GpgHome() as home:
        home.decrypt(source, destination, private_key_file, passphrase)


def new_key() -> tuple[str, str, str]:
    """Make an encryption key in a throwaway home, protected by a random
    passphrase. Returns `(public_key, private_key, passphrase)`, each key
    armoured text; the private key stays passphrase-protected. Neither the
    passphrase nor an unprotected private key is ever written to disk — this
    function returns them and prints nothing."""
    passphrase = secrets.token_urlsafe(32)
    with GpgHome() as home:
        made = _gpg(home.path, ["--quick-gen-key", KEY_USER_ID, "rsa3072", "encr", "never"],
                   passphrase=passphrase)
        if made.returncode != 0:
            raise Failed(f"gpg could not generate a key: {_tail(made.stderr)}")

        listed = _gpg(home.path, ["--with-colons", "--list-keys"])
        fpr = next((line.split(":")[9] for line in listed.stdout.decode("utf-8", "replace").splitlines()
                   if line.startswith("fpr:")), None)
        if not fpr:
            raise Failed("gpg listed no key after generating one")

        public = _gpg(home.path, ["--export", "--armor", fpr])
        if public.returncode != 0 or not public.stdout:
            raise Failed(f"gpg could not export the public key: {_tail(public.stderr)}")

        private = _gpg(home.path, ["--export-secret-keys", "--armor", fpr], passphrase=passphrase)
        if private.returncode != 0 or not private.stdout:
            raise Failed(f"gpg could not export the private key: {_tail(private.stderr)}")

    return public.stdout.decode("ascii"), private.stdout.decode("ascii"), passphrase


def check_public_key(file) -> str:
    """The fingerprint of the one usable encryption key in `file`. Refuses a
    file holding a private key, no key, several keys, or a key that cannot
    encrypt, is expired or is revoked."""
    with GpgHome() as home:
        packets = _gpg(home.path, ["--list-packets", str(file)])
        packet_text = packets.stdout.decode("utf-8", "replace")
        if "secret key packet" in packet_text or "secret-subkey packet" in packet_text:
            raise Failed(f"{file} holds a private key, not a public key")

        shown = _gpg(home.path, ["--with-colons", "--dry-run",
                                 "--import-options", "import-show", "--import", str(file)])
        lines = shown.stdout.decode("utf-8", "replace").splitlines()
        pubs = [line.split(":") for line in lines if line.startswith("pub:")]
        if not pubs:
            raise Failed(f"{file} holds no usable key: {_tail(shown.stderr)}")
        if len(pubs) > 1:
            raise Failed(f"{file} holds {len(pubs)} public keys, not one")

        fields = pubs[0]
        validity = fields[1] if len(fields) > 1 else ""
        if "r" in validity:
            raise Failed(f"{file}'s key is revoked")
        if "e" in validity:
            raise Failed(f"{file}'s key is expired")
        capabilities = (fields[11] if len(fields) > 11 else "").lower()
        if "e" not in capabilities:
            raise Failed(f"{file}'s key cannot encrypt")

        fpr_fields = next((line.split(":") for line in lines if line.startswith("fpr:")), [])
        fingerprint = fpr_fields[9] if len(fpr_fields) > 9 else ""
        if not fingerprint:
            raise Failed(f"{file}'s key has no fingerprint gpg will report")
        return fingerprint
