"""An S3 client for the off-site backup plan, hand-signed with AWS Signature Version 4.

**WHAT THIS IS.** A `Client` holds an endpoint (Amazon's own for its region, by default), a
region, a bucket, an access key and a secret key, and whether the bucket is addressed in the
path or in the host name. A custom endpoint may use plain `http` only for a loopback address,
which the rehearsal server needs; any other endpoint is `https`, with the connection's
certificate checked by Python's default SSL context. **The secret key and the signature this
client computes never appear in an exception, in `repr(client)`, or in anything this module
prints.**

Built on `http.client`, `hashlib`, `hmac` and `xml.etree.ElementTree` alone: no `boto3`, no
`requests`. `xml.etree.ElementTree` already refuses to resolve an external entity (CPython has
since 2.7.9/3.4.3) rather than fetching or inlining it, so parsing a server's XML response with
`ET.fromstring` carries that protection without this module adding any of its own.

**RETRIES.** A 500, a 503 (which Amazon documents as S3's ordinary "slow down" answer) or a
dropped connection is retried a small fixed number of times with a growing wait. Every other
error raises `S3Error` with the HTTP status, the S3 error code and the operation name.
A 409 `ConditionalRequestConflict` on a put is retried too: Amazon answers it when another
request touched the key during the upload, and says to send the upload again.
`put_object`'s own wrinkle: a connection can drop after S3 has already stored the object but
before the response reaches this client. An answer of 500 can hide the same thing. A retry of that same
`put_object` call then finds the key it is trying to create with `If-None-Match: *` already present — which this client tells
apart from a key that was already there before the call, by comparing the existing object's
ETag and size against what was just sent, and treating a match as the success it is.

**NO MULTIPART UPLOAD.** `put_object` sends one object in one request. A caller with a file
over S3's single-PUT limit splits it into numbered objects; that split is a later slice's job,
not this module's.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import http.client
import ipaddress
import os
import pathlib
import re
import ssl
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

_CHUNK = 65536

# A dropped connection, a 500 or a 503 is retried this many times in total,
# with the wait before each retry doubling: 1s, 2s, 4s.
_MAX_ATTEMPTS = 4
_RETRY_BASE_DELAY = 1.0

_RETRYABLE_STATUSES = (500, 503)

# How long one connect, send or read may stall before it counts as a dropped
# connection. Without it a connection that dies silently blocks for ever.
_TIMEOUT = 120.0

_NAMESPACE = "http://s3.amazonaws.com/doc/2006-03-01/"


class S3Error(Exception):
    """An S3 operation failed. Never built with the secret key or a signature in its message."""

    def __init__(self, message: str, *, operation: str, status: int | None = None,
                code: str | None = None) -> None:
        super().__init__(message)
        self.operation = operation
        self.status = status
        self.code = code


class KeyExists(S3Error):
    """`put_object` found the key already present: its `If-None-Match: *` was refused."""


@dataclasses.dataclass(frozen=True)
class ObjectVersion:
    """One entry from `list_versions`: a version of a key, or a delete marker."""

    key: str
    version_id: str
    size: int | None  # None for a delete marker, which has no content.
    last_modified: str
    is_latest: bool
    is_delete_marker: bool


@dataclasses.dataclass(frozen=True)
class DefaultRetention:
    """A bucket's object-lock default retention: a mode and a length in days or in years."""

    mode: str
    days: int | None = None
    years: int | None = None


class _Retryable(Exception):
    """Raised internally for a 500, a 503 or a dropped connection; never escapes `Client`."""


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _amz_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _trim(value: str) -> str:
    """A canonical header value: leading/trailing space gone, internal runs collapsed to one."""
    return re.sub(r"[ \t]+", " ", str(value).strip())


def _canonical_uri(path: str) -> str:
    """`path`, percent-encoded per segment; the slashes between segments are never encoded."""
    return "/".join(urllib.parse.quote(segment, safe="-_.~") for segment in path.split("/"))


def _canonical_query_string(query: dict[str, str]) -> str:
    encoded = sorted(
        (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~"))
        for k, v in query.items()
    )
    return "&".join(f"{k}={v}" for k, v in encoded)


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _decode_key(text: str | None) -> str:
    """A key or key marker from a listing asked for with `encoding-type=url`, where S3 writes
    a space as `+` and a plus sign as `%2B`."""
    return urllib.parse.unquote_plus(text or "")


def _without_namespace(element: ET.Element) -> ET.Element:
    """A copy of `element` with plain tag names, for a document whose root declares S3's
    namespace: a rule read from S3 and one built here are then written the same way."""
    copy = ET.Element(_local_tag(element.tag), element.attrib)
    copy.text, copy.tail = element.text, element.tail
    copy.extend([_without_namespace(child) for child in element])
    return copy


def check_endpoint(endpoint: str) -> urllib.parse.SplitResult:
    """`endpoint` parsed, or ValueError: it must be https with a host, or plain http to a
    loopback address. `builder-backup set bucket` checks a custom endpoint with this before
    saving it, so a run never meets one the client refuses."""
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"endpoint must be http or https, not {parsed.scheme!r}")
    if not parsed.hostname:
        raise ValueError("endpoint must name a host")
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname):
        raise ValueError(
            "a plain http endpoint is allowed only for a loopback address; "
            "every other endpoint must be https"
        )
    return parsed


class Client:
    """One bucket, one region, one pair of credentials."""

    def __init__(self, *, bucket: str, access_key: str, secret_key: str,
                region: str = "us-east-1", endpoint: str | None = None,
                path_style: bool = False) -> None:
        self.bucket = bucket
        self.access_key = access_key
        self._secret_key = secret_key
        self.region = region
        self.path_style = path_style
        self.endpoint = endpoint or f"https://s3.{region}.amazonaws.com"
        parsed = check_endpoint(self.endpoint)
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = parsed.port

    def __repr__(self) -> str:
        return (f"{self.__class__.__module__}.{self.__class__.__qualname__}"
                f"(bucket={self.bucket!r}, region={self.region!r}, endpoint={self.endpoint!r}, "
                f"path_style={self.path_style!r}, access_key={self.access_key!r})")

    # -- addressing ---------------------------------------------------------

    def _bucket_path(self) -> str:
        return f"/{self.bucket}" if self.path_style else "/"

    def _object_path(self, key: str) -> str:
        base = self._bucket_path()
        return f"/{key}" if base == "/" else f"{base}/{key}"

    def _connect_host(self) -> str:
        return self._host if self.path_style else f"{self.bucket}.{self._host}"

    def _host_header_value(self) -> str:
        host = self._connect_host()
        return host if self._port is None else f"{host}:{self._port}"

    def _connect(self) -> http.client.HTTPConnection:
        if self._scheme == "https":
            return http.client.HTTPSConnection(
                self._connect_host(), self._port, timeout=_TIMEOUT,
                context=ssl.create_default_context())
        return http.client.HTTPConnection(self._connect_host(), self._port, timeout=_TIMEOUT)

    # -- signing --------------------------------------------------------------

    def _signing_key(self, date_stamp: str) -> bytes:
        k_date = hmac.new(("AWS4" + self._secret_key).encode(), date_stamp.encode(),
                          hashlib.sha256).digest()
        k_region = hmac.new(k_date, self.region.encode(), hashlib.sha256).digest()
        k_service = hmac.new(k_region, b"s3", hashlib.sha256).digest()
        return hmac.new(k_service, b"aws4_request", hashlib.sha256).digest()

    def _authorization(self, method: str, canonical_uri: str, canonical_query: str,
                       signed_headers: dict[str, str], payload_hash: str, amz_date: str,
                       date_stamp: str) -> str:
        names = sorted(signed_headers)
        canonical_headers = "".join(f"{name}:{_trim(signed_headers[name])}\n" for name in names)
        signed_headers_list = ";".join(names)
        canonical_request = "\n".join([
            method, canonical_uri, canonical_query, canonical_headers, signed_headers_list,
            payload_hash,
        ])
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        hashed_request = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
        string_to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashed_request])
        signature = hmac.new(self._signing_key(date_stamp), string_to_sign.encode("utf-8"),
                             hashlib.sha256).hexdigest()
        return (f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
                f"SignedHeaders={signed_headers_list}, Signature={signature}")

    # -- one request, not retried --------------------------------------------

    def _send(self, conn: http.client.HTTPConnection, method: str, path: str,
              query: dict[str, str], extra_headers: dict[str, str], payload_hash: str,
              body: bytes):
        amz_date = _amz_date()
        date_stamp = amz_date[:8]
        signed_headers = {
            "host": self._host_header_value(),
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
        }
        for name, value in extra_headers.items():
            signed_headers[name.lower()] = value
        canonical_query = _canonical_query_string(query)
        canonical_uri = _canonical_uri(path)
        authorization = self._authorization(method, canonical_uri, canonical_query,
                                            signed_headers, payload_hash, amz_date, date_stamp)
        target = canonical_uri if not canonical_query else f"{canonical_uri}?{canonical_query}"
        conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
        for name, value in signed_headers.items():
            conn.putheader(name, value)
        conn.putheader("authorization", authorization)
        conn.putheader("content-length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        return response.status, response.headers, response

    def _send_streaming_put(self, conn: http.client.HTTPConnection, key: str, size: int,
                            payload_hash: str, content_md5: str) -> None:
        """Send a PUT's headers, signed, with no body yet; the caller streams the body after."""
        amz_date = _amz_date()
        date_stamp = amz_date[:8]
        signed_headers = {
            "host": self._host_header_value(),
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "content-md5": content_md5,
            "if-none-match": "*",
        }
        canonical_uri = _canonical_uri(self._object_path(key))
        authorization = self._authorization("PUT", canonical_uri, "", signed_headers,
                                            payload_hash, amz_date, date_stamp)
        conn.putrequest("PUT", canonical_uri, skip_host=True, skip_accept_encoding=True)
        for name, value in signed_headers.items():
            conn.putheader(name, value)
        conn.putheader("authorization", authorization)
        conn.putheader("content-length", str(size))
        conn.endheaders()

    # -- retrying -------------------------------------------------------------

    def _with_retries(self, operation: str, attempt_fn):
        for attempt in range(_MAX_ATTEMPTS):
            try:
                return attempt_fn()
            except _Retryable as exc:
                if attempt + 1 >= _MAX_ATTEMPTS:
                    raise S3Error(f"{operation}: failed after {_MAX_ATTEMPTS} attempts: {exc}",
                                 operation=operation) from None
                time.sleep(_RETRY_BASE_DELAY * (2 ** attempt))
        raise AssertionError("unreachable")  # the loop above always returns or raises

    def _query(self, method: str, path: str, query: dict[str, str], operation: str, *,
              body: bytes = b"", extra_headers: dict[str, str] | None = None):
        """A small, non-streamed request, retried; returns (status, headers, body)."""
        payload_hash = hashlib.sha256(body).hexdigest()
        extra = dict(extra_headers or {})
        if body:
            extra.setdefault("content-md5", base64.b64encode(hashlib.md5(body).digest())
                             .decode("ascii"))

        def one_attempt():
            conn = self._connect()
            try:
                status, headers_obj, response = self._send(conn, method, path, query, extra,
                                                            payload_hash, body)
                resp_body = response.read()
            except (http.client.HTTPException, OSError) as exc:
                raise _Retryable(str(exc)) from None
            finally:
                conn.close()
            if status in _RETRYABLE_STATUSES:
                raise _Retryable(f"status {status}")
            return status, headers_obj, resp_body

        return self._with_retries(operation, one_attempt)

    # -- XML -------------------------------------------------------------------

    def _parse_xml(self, body: bytes, operation: str) -> ET.Element:
        try:
            return ET.fromstring(body)
        except ET.ParseError as exc:
            raise S3Error(f"{operation}: could not parse S3's response: {exc}",
                         operation=operation) from None

    def _try_parse_xml(self, body: bytes) -> ET.Element | None:
        try:
            return ET.fromstring(body)
        except ET.ParseError:
            return None

    def _error_from_response(self, status: int, body: bytes, operation: str) -> S3Error:
        root = self._try_parse_xml(body)
        code = root.findtext("{*}Code") if root is not None else None
        message = root.findtext("{*}Message") if root is not None else None
        detail = f"{code}: {message}" if code else (message or "no error body")
        return S3Error(f"{operation}: HTTP {status}: {detail}", operation=operation,
                      status=status, code=code)

    # -- objects -----------------------------------------------------------------

    def _head_object(self, key: str) -> dict | None:
        status, headers_obj, body = self._query("HEAD", self._object_path(key), {},
                                                 "head_object")
        if status == 404:
            return None
        if status != 200:
            raise self._error_from_response(status, body, "head_object")
        length = headers_obj.get("Content-Length")
        return {"etag": (headers_obj.get("ETag") or "").strip('"'),
               "size": int(length) if length is not None else None}

    def put_object(self, key: str, path: pathlib.Path | str) -> dict:
        """Upload `path` to `key`, refusing to overwrite an existing key.

        Streamed: the file is read once to compute its MD5 and SHA-256, then read again to
        send the body, so the whole file is never held in memory at once. Raises `KeyExists`
        if the key is already there — unless an earlier attempt of this same call may have
        stored it, which is told apart by the stored object's ETag and size matching what was
        just sent.
        """
        path = pathlib.Path(path)
        size = path.stat().st_size
        sha256 = hashlib.sha256()
        md5 = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(_CHUNK), b""):
                sha256.update(chunk)
                md5.update(chunk)
        payload_hash = sha256.hexdigest()
        content_md5 = base64.b64encode(md5.digest()).decode("ascii")
        expected_etag = md5.hexdigest()
        may_have_landed = False

        def one_attempt():
            nonlocal may_have_landed
            conn = self._connect()
            try:
                self._send_streaming_put(conn, key, size, payload_hash, content_md5)
                with open(path, "rb") as f:
                    for chunk in iter(lambda: f.read(_CHUNK), b""):
                        try:
                            conn.send(chunk)
                        except (BrokenPipeError, ConnectionResetError):
                            # A server may refuse an existing key and close before it has
                            # read the body. Its answer is then waiting to be read; if it
                            # is not, getresponse() raises and this is a dropped connection.
                            break
                response = conn.getresponse()
                status = response.status
                headers_obj = response.headers
                resp_body = response.read()
            except (http.client.HTTPException, OSError) as exc:
                may_have_landed = True
                raise _Retryable(str(exc)) from None
            finally:
                conn.close()

            if status == 200:
                return {"etag": (headers_obj.get("ETag") or "").strip('"')}
            if status in _RETRYABLE_STATUSES:
                may_have_landed = True
                raise _Retryable(f"status {status}")
            error = self._error_from_response(status, resp_body, "put_object")
            if status == 409 and error.code == "ConditionalRequestConflict":
                raise _Retryable(f"status {status} {error.code}")
            if status == 412:
                if may_have_landed:
                    head = self._head_object(key)
                    if (head is not None and head["size"] == size
                            and head["etag"] == expected_etag):
                        return {"etag": head["etag"]}
                raise KeyExists(f"put_object: {key!r} already exists in {self.bucket!r}",
                                operation="put_object", status=status, code=error.code)
            raise error

        return self._with_retries("put_object", one_attempt)

    def get_object(self, key: str, dest: pathlib.Path | str) -> dict:
        """Download `key` to `dest`, streamed, writing to a temporary name and renaming.
        The file is mode 0600.

        Fails, leaving no file at `dest`, if the bytes received differ in number from the
        response's `Content-Length`.
        """
        dest = pathlib.Path(dest)

        def one_attempt():
            conn = self._connect()
            tmp = None
            written = 0
            headers_obj = None
            try:
                status, headers_obj, response = self._send(
                    conn, "GET", self._object_path(key), {}, {},
                    hashlib.sha256(b"").hexdigest(), b"")
                if status in _RETRYABLE_STATUSES:
                    response.read()
                    raise _Retryable(f"status {status}")
                if status != 200:
                    body = response.read()
                    raise self._error_from_response(status, body, "get_object")
                content_length = headers_obj.get("Content-Length")
                expected = int(content_length) if content_length is not None else None
                # mkstemp never opens a name that exists, so a link planted in this
                # directory cannot send the download elsewhere. The file is mode 0600.
                fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.")
                with open(fd, "wb") as f:
                    while True:
                        chunk = response.read(_CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                        written += len(chunk)
                if expected is not None and written != expected:
                    raise _Retryable(
                        f"downloaded {written} bytes, Content-Length said {expected}")
            except (http.client.HTTPException, OSError) as exc:
                if tmp is not None:
                    os.unlink(tmp)
                raise _Retryable(str(exc)) from None
            except (_Retryable, S3Error):
                if tmp is not None:
                    os.unlink(tmp)
                raise
            finally:
                conn.close()
            os.replace(tmp, dest)
            return {"size": written, "etag": (headers_obj.get("ETag") or "").strip('"')}

        return self._with_retries("get_object", one_attempt)

    def list_keys(self, prefix: str = "") -> list[str]:
        """Every key under `prefix`, following every page."""
        keys: list[str] = []
        token: str | None = None
        while True:
            query = {"list-type": "2", "encoding-type": "url"}
            if prefix:
                query["prefix"] = prefix
            if token is not None:
                query["continuation-token"] = token
            status, _, body = self._query("GET", self._bucket_path(), query, "list_keys")
            if status != 200:
                raise self._error_from_response(status, body, "list_keys")
            root = self._parse_xml(body, "list_keys")
            for contents in root.findall("{*}Contents"):
                keys.append(_decode_key(contents.findtext("{*}Key")))
            if (root.findtext("{*}IsTruncated") or "false") != "true":
                break
            token = root.findtext("{*}NextContinuationToken")
            if not token:
                raise S3Error("list_keys: S3 said there is another page and gave no token for it",
                              operation="list_keys", status=status)
        return keys

    def list_versions(self, prefix: str = "") -> list[ObjectVersion]:
        """Every version and delete marker under `prefix`, following every page."""
        versions: list[ObjectVersion] = []
        key_marker: str | None = None
        version_id_marker: str | None = None
        while True:
            query = {"versions": "", "encoding-type": "url"}
            if prefix:
                query["prefix"] = prefix
            if key_marker is not None:
                query["key-marker"] = key_marker
            if version_id_marker is not None:
                query["version-id-marker"] = version_id_marker
            status, _, body = self._query("GET", self._bucket_path(), query, "list_versions")
            if status != 200:
                raise self._error_from_response(status, body, "list_versions")
            root = self._parse_xml(body, "list_versions")
            for child in root:
                local = _local_tag(child.tag)
                if local not in ("Version", "DeleteMarker"):
                    continue
                key = _decode_key(child.findtext("{*}Key"))
                version_id = child.findtext("{*}VersionId") or ""
                last_modified = child.findtext("{*}LastModified") or ""
                is_latest = (child.findtext("{*}IsLatest") or "false") == "true"
                size_text = child.findtext("{*}Size")
                size = int(size_text) if size_text is not None else None
                versions.append(ObjectVersion(key, version_id, size, last_modified, is_latest,
                                              local == "DeleteMarker"))
            if (root.findtext("{*}IsTruncated") or "false") != "true":
                break
            key_marker = _decode_key(root.findtext("{*}NextKeyMarker"))
            version_id_marker = root.findtext("{*}NextVersionIdMarker")
            if not key_marker:
                raise S3Error("list_versions: S3 said there is another page and gave no marker "
                              "for it", operation="list_versions", status=status)
        return versions

    def delete_object_version(self, key: str, version_id: str) -> None:
        """Delete one named version of `key`."""
        status, _, body = self._query("DELETE", self._object_path(key),
                                      {"versionId": version_id}, "delete_object_version")
        if status not in (200, 204):
            raise self._error_from_response(status, body, "delete_object_version")

    # -- bucket configuration -----------------------------------------------------

    def get_lifecycle_rules(self) -> list[ET.Element] | None:
        """The bucket's lifecycle rules, kept whole so writing them back loses nothing this
        code does not itself know about. `None` if the bucket has none — not an error."""
        status, _, body = self._query("GET", self._bucket_path(), {"lifecycle": ""},
                                      "get_lifecycle_rules")
        if status == 404:
            root = self._try_parse_xml(body)
            code = root.findtext("{*}Code") if root is not None else None
            if code == "NoSuchLifecycleConfiguration":
                return None
            raise self._error_from_response(status, body, "get_lifecycle_rules")
        if status != 200:
            raise self._error_from_response(status, body, "get_lifecycle_rules")
        root = self._parse_xml(body, "get_lifecycle_rules")
        return list(root)

    def put_lifecycle_rules(self, rules: list[ET.Element]) -> None:
        """Replace the bucket's lifecycle rules with exactly `rules`."""
        root = ET.Element("LifecycleConfiguration", xmlns=_NAMESPACE)
        root.extend([_without_namespace(rule) for rule in rules])
        body = ET.tostring(root, encoding="utf-8")
        status, _, resp_body = self._query("PUT", self._bucket_path(), {"lifecycle": ""},
                                           "put_lifecycle_rules", body=body)
        if status not in (200, 204):
            raise self._error_from_response(status, resp_body, "put_lifecycle_rules")

    def delete_lifecycle_rules(self) -> None:
        """Remove the bucket's lifecycle configuration. S3 refuses a configuration with no rules,
        so this is how a bucket is left with none."""
        status, _, resp_body = self._query("DELETE", self._bucket_path(), {"lifecycle": ""},
                                           "delete_lifecycle_rules")
        if status not in (200, 204):
            raise self._error_from_response(status, resp_body, "delete_lifecycle_rules")

    def get_default_retention(self) -> DefaultRetention | None:
        """The bucket's object-lock default retention, or `None` if it has none set."""
        status, _, body = self._query("GET", self._bucket_path(), {"object-lock": ""},
                                      "get_default_retention")
        if status != 200:
            raise self._error_from_response(status, body, "get_default_retention")
        root = self._parse_xml(body, "get_default_retention")
        rule = root.find("{*}Rule")
        if rule is None:
            return None
        retention = rule.find("{*}DefaultRetention")
        if retention is None:
            return None
        mode = retention.findtext("{*}Mode") or ""
        days_text = retention.findtext("{*}Days")
        years_text = retention.findtext("{*}Years")
        return DefaultRetention(mode, int(days_text) if days_text else None,
                                int(years_text) if years_text else None)

    def put_default_retention(self, retention: DefaultRetention) -> None:
        """Set the bucket's object-lock default retention."""
        root = ET.Element("ObjectLockConfiguration", xmlns=_NAMESPACE)
        ET.SubElement(root, "ObjectLockEnabled").text = "Enabled"
        rule = ET.SubElement(root, "Rule")
        default = ET.SubElement(rule, "DefaultRetention")
        ET.SubElement(default, "Mode").text = retention.mode
        if retention.days is not None:
            ET.SubElement(default, "Days").text = str(retention.days)
        if retention.years is not None:
            ET.SubElement(default, "Years").text = str(retention.years)
        body = ET.tostring(root, encoding="utf-8")
        status, _, resp_body = self._query("PUT", self._bucket_path(), {"object-lock": ""},
                                           "put_default_retention", body=body)
        if status not in (200, 204):
            raise self._error_from_response(status, resp_body, "put_default_retention")
