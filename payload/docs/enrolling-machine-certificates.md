# Enrolling this machine's certificates

This is for the two- and three-account install. Until you finish it, `bosun-server` refuses to
start, the Library's own `GET /registry` route has no mutual-TLS listener to answer on, and the
root Individuator cannot register with the Library at all, so the first `agentctl spawn` on this
machine refuses with `registration_refused: certificate_missing`, and a direct sync or a merge
admission refuses with `registry_unavailable`.

The root key that signs every certificate here lives on your signing Mac, a Secure Enclave key
behind Touch ID, the same root that [Approving from Deck with a Touch ID
press](after-installing.md#approving-from-deck-with-a-touch-id-press) uses for a different
certificate. Only a certificate signing request ever leaves the server; only a signed certificate
and the root certificate ever come back. That makes each of the two ceremonies below a two-pass
round trip, with a signing step on the signing Mac in between — do both ceremonies in one trip to
the signing Mac if you like, by carrying every `.csr` file over together and signing all three
before carrying the signed certificates back.

**Do this once per server**, right after a fresh `--shape two` or `--shape three` install finishes;
it prints the first command below and reminds you to come back here. Running it again on a
machine already enrolled does nothing further.

**Do the Library's own ceremony ("Giving the Library its own certificate" below) before "Pass one
again, on the server: finish".** The root Individuator's forwarding endpoint needs the Library
already serving TLS and the registry-read credential already bound before `--finish` points it at
`127.0.0.1:8443`.

## What you need

- The signing Mac, with a root certificate already made (`root-ca generate-root`, covered in
  [Approving from Deck with a Touch ID press](after-installing.md#on-the-mac-make-the-root-once))
  and Touch ID set up with an enrolled finger. Making the root is a once-ever act; a server never
  makes its own.
- A way to copy small files to the signing Mac and back: `scp` or any other way you already
  trust.

## Pass one, on the server: make the keys and the two requests

The install already ran this for you, as its last step, printing the two commands in "Pass two"
below with your server's own name filled in. To run it again by hand, or on a machine that was
installed before this step existed, run it the same way the install did: as root, from the
root-owned tree at the commit the install placed, with the absolute interpreter root runs it with,
`/opt/homebrew/bin/python3.11`. `grep '^shipwright ' /opt/builder/src/installed` prints one
line, `shipwright <commit>`; put that commit in place of `<that commit>`:

```
sudo /opt/homebrew/bin/python3.11 -I /opt/builder/src/shipwright@<that commit>/bin/enroll-machine-certificates \
  --prepare --machine-name <name>
```

`<name>` is this machine's own name: lowercase letters, digits and hyphens, the same name
`install-individuator` already derived from this machine's hostname, which the install passes by
default. This makes `_bosun`'s own key, under its own home, once, and reuses it on every later
call rather than replacing it; a key already there is reported as reused, not remade. It then asks
the root Individuator for its own certificate signing request, and copies both requests, never a
key, into `~/builder-enrollment` under the account you ran it as, printing the exact commands
below with your files' own names filled in — and, before those, the `--prepare-library` command
"Giving the Library its own certificate" below starts with, as the step to run before `--finish`.

## Pass two, on the signing Mac: sign both requests

Copy the two `.csr` files `--prepare` printed into a folder on the signing Mac, then run both
commands there, naming your own root certificate in place of `root-ca.crt`:

```
root-ca sign --machine <name>-bosun --kind server --csr <name>-bosun.csr --custody file \
  --root-cert root-ca.crt --out <name>-bosun.crt
root-ca sign --machine <name> --kind client --csr <name>.csr --custody root-file \
  --root-cert root-ca.crt --out <name>.crt
```

Each asks for Touch ID, to use the root's key, and prints the request's own public-key fingerprint
before it signs; there is nothing here to compare it against by hand, since `--finish` below
checks it for you, against the key each request was actually made for. Each then prints an
`enroll_machine.py issue ...` line. **Do not run that line.** It is what `root-ca sign` would use to
enroll the certificate itself, for a server that has no way to run it automatically; `--finish`
below runs the equivalent registration for both machines as part of finishing the ceremony. If you
run the printed line anyway, the Library refuses it because the fingerprint is already registered —
that refusal means `--finish` already registered the certificate, not that anything is wrong.

`root-ca enroll <host>` is a second way to reach the same result, driving the whole exchange over
ssh as the `agents` account rather than copying files by hand. On the two- and three-account
shapes, pass `--register-command`, since the Library runs as its own account there, `_library`,
never as `agents`. This page covers the file-copying route because it needs nothing already set up
between the two Macs.

## Giving the Library its own certificate

A separate, one-shot ceremony: it refuses outright, changing nothing, if the Library already
serves TLS, so run it exactly once, after "Pass one" above (it reads this machine's own name back
from the record `--prepare` left) and before "Pass one again, on the server: finish" below.

On the server, as root, the same way you ran `--prepare` above:

```
sudo /opt/homebrew/bin/python3.11 /opt/builder/src/shipwright@<that commit>/bin/enroll-machine-certificates \
  --prepare-library
```

This makes `_library`'s own key, inside `_library`'s own account — the key never leaves it — with
the Library's own `generate_csr.py --server`, and prints its own public-key fingerprint:

```
enroll-machine-certificates: _library's own key fingerprint is <64 hex characters> — compare this
against the fingerprint `root-ca sign` prints before giving it the Touch ID gesture below
```

**Compare that fingerprint against the one `root-ca sign` prints below, by eye, before giving the
Touch ID gesture.** It refuses first if the Library's own registry already holds an active
certificate named `<name>-library` — that name is reserved for the Library's own certificate
alone, and this ceremony never runs twice. It then copies `<name>-library.csr` into
`~/builder-enrollment-library` under the account you ran it as, printing the exact command below
with your file's own name filled in.

On the signing Mac, naming your own root certificate in place of `root-ca.crt`:

```
root-ca sign --machine <name>-library --kind server --csr <name>-library.csr --custody file \
  --root-cert root-ca.crt --out <name>-library.crt
```

This asks for Touch ID and prints the request's own public-key fingerprint before it signs —
compare it against the one `--prepare-library` printed above. It also prints an
`enroll_machine.py issue ...` line; **do not run it**, for the same reason "Pass two" above tells
you not to run the Bosun's and the Individuator's own lines.

Copy `<name>-library.crt` and a copy of your root certificate named `root.crt` back into
`~/builder-enrollment-library` on the server, then run:

```
sudo /opt/homebrew/bin/python3.11 /opt/builder/src/shipwright@<that commit>/bin/enroll-machine-certificates \
  --finish-library --from ~/builder-enrollment-library
```

This refuses, changing nothing, if this install's own Bosun or Individuator machine already has
an active certificate registered with the Library — that means `--finish` below already ran, so
staging the Library's own certificate now would run the two ceremonies out of order — or if any
of the Library's own served TLS files already exists. Otherwise it checks that the certificate
chains directly to `root.crt`'s own key and carries the public key `_library`'s own request was
actually made for, and that it names, in its own `subjectAltName`, this machine's own reserved
name — the same checks `--finish` below makes for the Bosun's and the Individuator's own
certificates. Once everything checks out, it writes all three, owned by `_library`, mode 0600;
restarts the Library; confirms that `127.0.0.1:8443` actually presents the certificate just
written; and registers it with the Library under custody `file`.

**If a check fails**, it says which one and changes nothing; delete the folder's contents and
start again from `--prepare-library` if you are not sure which file is which. This ceremony does
not resume after a partial failure the way `--finish` below does: once any of the Library's own
served TLS files exists, a rerun always refuses, so take a failure partway to whoever administers
this server rather than re-running it.

## Pass one again, on the server: finish

Copy `<name>-bosun.crt`, `<name>.crt` and a copy of your root certificate named `root.crt` back
into the same folder on the server. `--prepare` already printed the exact command to run next, in
this shape:

```
sudo /opt/homebrew/bin/python3.11 /opt/builder/src/shipwright@<that commit>/bin/enroll-machine-certificates \
  --finish --from ~/builder-enrollment
```

This checks everything before it changes anything. First, that none of the Library's own served
TLS files (`LIBRARY_TLS_CERT`/`LIBRARY_TLS_KEY`/`LIBRARY_TLS_CA`) is missing — run "Giving the
Library its own certificate" above first if any of this page's steps were run out of order, since
`--finish` now refuses outright, naming `--prepare-library` and `--finish-library` as the step to
run first, rather than reporting no anchor configured and proceeding anyway. (A certificate or key
file present while the CA file is missing means something else, a Library serving TLS whose CA
file this ceremony cannot find, and `--finish` refuses that case too, with its own message.) Then,
that `root.crt` is the TLS anchor this server's own Library actually serves with — the one "Giving
the Library its own certificate" above just wrote. It also refuses outright, before changing
anything, if either certificate's own `subjectAltName` names this install's own reserved name,
`<name>-library`: that name is reserved for the Library's own certificate alone. (A machine whose
own name happens to end in `-library` is not refused for that reason; only a certificate actually
carrying the reserved name is.) It then checks that each certificate chains directly to
`root.crt`'s own key and carries the public key its own request was actually made for, and that
each names, in its own `subjectAltName`, the same machine name `--prepare` used for that key. Once
everything checks out, in order, it: installs `_bosun`'s own certificate; mints
the Library credential `bosun-server` presents to verify a registering Individuator, and delivers
it to `_bosun`; enrolls both machines with the Library, reporting when enrolling one revokes a
certificate already active under that name; starts `bosun-server`; points the root Individuator at
the Bosun's own channel; mints and binds the root-held `registry.read` credential the
Individuator's forwarding endpoint presents to the Library's own `GET /registry` route, and the
root-held redeemer credential (`call_slip.mint`, `token.redeem`, `token.revoke`, `reference.read`)
its card transport presents to the Library's `POST /tokens/redeem` and `POST /tokens/revoke`
routes — without it, every carded run refuses with a transport error; then points the Individuator
at the Library's own address and name, handing both credentials' files to `install-individuator` in
the same call, which reads the registry-read one back and shreds its own copy, while `--finish`
itself shreds its own staging copy of the redeemer one, since `install-individuator` never deletes
that one's source; lets the Individuator adopt its own certificate; and makes one registration, as
the `agents` account, to confirm the whole chain actually lets a dispatch through. It prints that
registration's own result, `ok` or the refusal, last.

**If a check fails**, it says which one and changes nothing; delete the folder's contents and
start again from "Pass one" if you are not sure which file is which.

**If `--finish` itself fails partway**, its own message says which step refused; every step before
it already took effect. Re-running `--finish` with the same folder resumes and finishes the
remaining steps, never minting a second machine-verify, registry-read or redeemer credential,
never binding the registry-read or redeemer credential a second time, and never registering a
certificate already registered. A `library-machine-verify.token` file under `_bosun` whose bytes do
not match the Library's own staged copy for `<name>-bosun-machine-verify` is the one case to take
to whoever administers this server, rather than re-running `--finish`.
