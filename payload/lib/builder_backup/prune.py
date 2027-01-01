"""`builder-backup prune <bucket>`: delete archives blobs no retained manifest names.

**WHY THIS NEEDS BOTH AN UNSTORED CREDENTIAL AND THE PRIVATE KEY.** `settings.credential_policy`
denies the stored bucket credential `s3:DeleteObjectVersion`, so pruning needs the same kind of
operator-typed, never-stored credential `retention.py` does — see `payload/bin/builder-backup`'s
own `prune` command. The list of blob names each manifest carries is itself encrypted, so reading
it needs the private key too; it is imported into a throwaway GnuPG home, exactly as `crypt.py`
already does for every other decrypt, and that home is removed whether this finishes or fails.

**WHAT COUNTS AS RETAINED.** Every manifest still present under the archives set's own `daily/`
and `monthly/` prefixes — read from `s3.Client.list_versions` so the manifest's own current
version carries its bucket `LastModified` along, and a manifest a lifecycle rule has expired
and removed is simply absent from that listing, never specially excluded here. Each one is
decrypted, and every blob ref it names (its own `extra_manifest_fields`, from
`sets._archives_manifest_fields`) is collected into one set.

**WHAT GETS DELETED.** A version under the archives set's own `blobs/` prefix, named by none of
those refs, older than the newest retained manifest's own upload time — the bucket's own
`LastModified` on that manifest, never the `created_at` field inside it, since that field is
written by whoever uploads the manifest and the stored bucket credential can upload one with
any `created_at` it likes (the operator's public key, which manifests are encrypted to, is
public). The age check is what protects a blob a backup still running right now has just
uploaded but no manifest yet names (see the build plan's own "Catch"): the next backup simply
uploads it again if this run deletes it, but skipping anything newer than the newest manifest
means an ordinary prune never has to.
Nothing outside `blobs/` is ever touched; a delete marker among the blob versions is left alone,
never deleted itself, since object versions is all `s3.Client.delete_object_version` takes.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import tempfile
from datetime import datetime, timezone

from . import crypt, s3, sets

ARCHIVES_PREFIX = sets.KINDS["archives"].prefix(None)
MANIFEST_NAME = "manifest.json.gpg"
# S3's own ListVersions LastModified format: always exactly three fractional-second digits.
LAST_MODIFIED_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


class PruneError(Exception):
    """A prune operation could not be completed, in words."""


def _manifest_folders(client: s3.Client, period_prefix: str) -> dict[str, list[s3.ObjectVersion]]:
    """{folder: [current-version part objects, sorted by key]} for every manifest still present
    under `period_prefix` (`<archives prefix>/daily/` or `.../monthly/`) — one folder per backup,
    its manifest's own parts named `manifest.json.gpg.000`, `.001`, ... by `engine.split_file`.
    Read from `list_versions`, not `list_keys`, so each part's own bucket `LastModified` comes
    along for free, with no extra request per manifest."""
    folders: dict[str, list[s3.ObjectVersion]] = {}
    for version in client.list_versions(prefix=period_prefix):
        if version.is_delete_marker or not version.is_latest:
            continue
        folder, _, name = version.key[len(period_prefix):].partition("/")
        if name.startswith(f"{MANIFEST_NAME}."):
            folders.setdefault(folder, []).append(version)
    for parts in folders.values():
        parts.sort(key=lambda version: version.key)
    return folders


def _retained_manifests(client: s3.Client, prefix: str, private_key_file: pathlib.Path,
                        passphrase: str, work: pathlib.Path) -> list[tuple[dict, str]]:
    """Every retained manifest under `prefix`'s own daily/ and monthly/ folders, decrypted and
    parsed, paired with its own bucket upload time — the newest `LastModified` among its parts,
    as the bucket's own listing reports it, never the manifest's own `created_at` field (see the
    module docstring). One `GpgHome` for every manifest, so the private key is imported once."""
    manifests = []
    with crypt.GpgHome() as home:
        for period in ("daily", "monthly"):
            period_prefix = f"{prefix}/{period}/"
            for folder, parts in sorted(_manifest_folders(client, period_prefix).items()):
                concatenated = work / f"{period}-{folder.replace('/', '_')}.gpg"
                with open(concatenated, "wb") as out:
                    for index, version in enumerate(parts):
                        part = work / f"{period}-{folder.replace('/', '_')}-{index}.part"
                        client.get_object(version.key, part)
                        out.write(part.read_bytes())
                        part.unlink()
                decrypted = concatenated.with_suffix(".json")
                try:
                    home.decrypt(concatenated, decrypted, private_key_file, passphrase)
                except crypt.Failed as exc:
                    raise PruneError(f"could not decrypt a retained manifest: {exc}") from exc
                try:
                    manifest = json.loads(decrypted.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise PruneError(f"a retained manifest could not be read: {exc}") from exc
                # sets._archives_manifest_fields writes blob_refs on every Archives manifest,
                # an empty list included, so one without a list is not ours to read as "names
                # nothing": that reading would delete every blob older than the newest manifest.
                if not isinstance(manifest, dict) or not isinstance(manifest.get("blob_refs"), list):
                    raise PruneError("a retained manifest has no blob_refs list")
                uploaded_at = max(version.last_modified for version in parts)
                manifests.append((manifest, uploaded_at))
                concatenated.unlink()
                decrypted.unlink()
    return manifests


@dataclasses.dataclass(frozen=True)
class PruneReport:
    kept: list[str]
    deleted: list[str]
    newest_manifest_at: str | None  # the newest retained manifest's own bucket LastModified.


def run_prune(client: s3.Client, private_key_file: pathlib.Path, passphrase: str, *,
             dry_run: bool = False) -> PruneReport:
    """Delete every version under the archives set's own `blobs/` prefix that no retained
    manifest names and that is older than the newest retained manifest — see the module
    docstring. `dry_run` reports exactly what would be deleted, deleting nothing."""
    with tempfile.TemporaryDirectory(prefix="builder-backup-prune-") as tmp:
        try:
            manifests = _retained_manifests(
                client, ARCHIVES_PREFIX, private_key_file, passphrase, pathlib.Path(tmp))
        except s3.S3Error as exc:
            raise PruneError(f"could not list or read a retained manifest: {exc}") from exc

    if not manifests:
        return PruneReport(kept=[], deleted=[], newest_manifest_at=None)

    named_refs = {ref for manifest, _ in manifests for ref in manifest["blob_refs"]}
    newest_at = max(uploaded_at for _, uploaded_at in manifests)
    newest = datetime.strptime(newest_at, LAST_MODIFIED_FORMAT).replace(tzinfo=timezone.utc)

    blobs_prefix = f"{ARCHIVES_PREFIX}/blobs/"
    try:
        versions = client.list_versions(prefix=blobs_prefix)
    except s3.S3Error as exc:
        raise PruneError(f"could not list {blobs_prefix}: {exc}") from exc

    kept, to_delete = [], []
    for version in versions:
        if version.is_delete_marker:
            continue
        ref = version.key[len(blobs_prefix):].split("/", 1)[-1]
        if ref.endswith(".gpg"):
            ref = ref[: -len(".gpg")]
        last_modified = datetime.strptime(
            version.last_modified, LAST_MODIFIED_FORMAT).replace(tzinfo=timezone.utc)
        if ref in named_refs or last_modified >= newest:
            kept.append(version.key)
        else:
            to_delete.append(version)

    if not dry_run:
        for version in to_delete:
            try:
                client.delete_object_version(version.key, version.version_id)
            except s3.S3Error as exc:
                raise PruneError(f"could not delete {version.key}: {exc}") from exc

    return PruneReport(kept=kept, deleted=[v.key for v in to_delete], newest_manifest_at=newest_at)
