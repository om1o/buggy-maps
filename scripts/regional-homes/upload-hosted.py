"""Upload an immutable regional snapshot to an explicitly configured HTTPS endpoint."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import random
import re
import secrets
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


REGIONS = ('ny-metro', 'broward')
BUNDLE_PATTERN = re.compile(r'rows-[0-9]{3,}\.bin\Z')
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 524}
TOKEN_PATTERN = re.compile(r'[a-fA-F0-9]{64}\Z')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def https_url(value):
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or
            parsed.query or parsed.fragment or any(ch.isspace() for ch in value)):
        raise argparse.ArgumentTypeError('Supply an HTTPS URL with no credentials, query or fragment')
    return value.rstrip('/')


def find_files(root, regions, max_bytes):
    root = root.resolve(strict=True)
    files = []
    for region in regions:
        directory = root / region
        manifest = directory / 'manifest.json.gz'
        if not manifest.is_file():
            raise ValueError(f'{region}: manifest.json.gz is missing')
        bundles = sorted(path for path in directory.iterdir() if BUNDLE_PATTERN.fullmatch(path.name))
        if not bundles:
            raise ValueError(f'{region}: no packed row bundles were found')
        for path in [*bundles, manifest]:
            relative = path.relative_to(root)
            if path.is_symlink() or path.resolve() != path or not path.is_file():
                raise ValueError(f'{relative.as_posix()}: expected a regular snapshot file')
            size = path.stat().st_size
            if not 0 < size <= max_bytes:
                raise ValueError(f'{relative.as_posix()}: size exceeds the configured upload range')
            files.append((relative.as_posix(), path, size))
    return files


def wait_seconds(error, attempt):
    value = getattr(error, 'headers', {}).get('Retry-After') if isinstance(error, HTTPError) else None
    if value:
        if value.isdecimal():
            return min(int(value), 30)
        try:
            return min(max(parsedate_to_datetime(value).timestamp() - time.time(), 0), 30)
        except (ValueError, TypeError, OverflowError):
            pass
    return min(2 ** attempt + random.random(), 30)


def ssl_error(error):
    return isinstance(error, ssl.SSLCertVerificationError) or (
        isinstance(error, URLError) and isinstance(error.reason, ssl.SSLCertVerificationError)
    )


def answer_hash(response):
    digest = response.headers.get('x-content-sha256')
    if digest:
        return digest.strip().lower()
    if response.headers.get_content_type() != 'application/json':
        return None
    try:
        data = json.loads(response.read(8193))
    except (ValueError, OSError):
        return None
    digest = data.get('sha256') if isinstance(data, dict) else None
    return digest.strip().lower() if isinstance(digest, str) else None


def verify_download(opener, base_url, name, size, expected, timeout):
    url = f'{base_url}/{quote(name, safe="/")}'
    digest = hashlib.sha256()
    count = 0
    with opener.open(url, timeout=timeout) as response:
        while True:
            chunk = response.read(128 * 1024)
            if not chunk:
                break
            count += len(chunk)
            if count > size:
                raise ValueError('download size differs')
            digest.update(chunk)
    if count != size or not hmac.compare_digest(expected, digest.hexdigest()):
        raise ValueError('download digest differs')


def request_with_retry(options, send):
    for attempt in range(options.attempts):
        try:
            return send()
        except HTTPError as error:
            with error:
                if error.code not in RETRYABLE_STATUS or attempt + 1 == options.attempts:
                    raise ValueError(f'HTTP {error.code}') from None
                delay = wait_seconds(error, attempt)
        except (URLError, TimeoutError, ConnectionError, ssl.SSLError) as error:
            if ssl_error(error):
                raise ValueError('HTTPS certificate verification failed') from None
            if attempt + 1 == options.attempts:
                raise ValueError('connection failed after retries') from None
            delay = wait_seconds(error, attempt)
        time.sleep(delay)


def initialize_bucket(options, token):
    opener = build_opener(NoRedirect())
    headers = {'Authorization': f'Bearer {token}', 'X-Snapshot-Path': '__init__'}

    def initialize():
        request = Request(options.url, data=b'', headers=headers, method='POST')
        with opener.open(request, timeout=options.timeout):
            return None

    request_with_retry(options, initialize)


def upload(job, options, token):
    name, path, size = job
    payload = path.read_bytes()
    if len(payload) != size:
        raise ValueError('local file changed during upload')
    digest = hashlib.sha256(payload).hexdigest()
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/octet-stream',
        'X-Snapshot-Path': name,
        'X-Content-Sha256': digest,
    }
    opener = build_opener(NoRedirect())

    def send():
        request = Request(options.url, data=payload, headers=headers, method='POST')
        try:
            with opener.open(request, timeout=options.timeout) as response:
                remote_digest = answer_hash(response)
        except HTTPError as error:
            if error.code != 409:
                raise
            with error:
                remote_digest = answer_hash(error)
            if not remote_digest and not options.verify_base_url:
                raise ValueError('immutable object already exists; unable to verify its contents') from None
        if remote_digest and (not TOKEN_PATTERN.fullmatch(remote_digest) or not hmac.compare_digest(digest, remote_digest)):
            raise ValueError('server digest differs')
        if options.verify_base_url:
            verify_download(opener, options.verify_base_url, name, size, digest, options.timeout)
        elif options.require_server_hash and not remote_digest:
            raise ValueError('server did not provide a checksum')

    request_with_retry(options, send)


def upload_group(files, options, token, uploaded, total):
    if not files:
        return uploaded
    with ThreadPoolExecutor(max_workers=options.workers) as executor:
        futures = {executor.submit(upload, item, options, token): item[0] for item in files}
        try:
            for future in as_completed(futures):
                name = futures[future]
                try:
                    future.result()
                except (ValueError, OSError) as error:
                    raise ValueError(f'{name}: {error}') from None
                uploaded += 1
                if uploaded % 25 == 0 or uploaded == total:
                    print(f'Uploaded {uploaded:,}/{total:,} files', flush=True)
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return uploaded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path, help='Directory containing both regional snapshots')
    parser.add_argument('--url', type=https_url, required=True, help='Temporary upload endpoint')
    parser.add_argument('--region', choices=REGIONS, action='append', help='Limit upload to selected regions')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--token-env', metavar='NAME', help='Read the upload token from this session variable')
    group.add_argument('--generate-token', action='store_true',
                       help='Show only the generated token digest and wait for an empty line before uploading')
    parser.add_argument('--workers', type=int, choices=range(1, 7), default=5)
    parser.add_argument('--attempts', type=int, choices=range(1, 7), default=5)
    parser.add_argument('--timeout', type=int, choices=range(10, 151), default=60)
    parser.add_argument('--max-bytes', type=int, default=6_000_000)
    parser.add_argument('--require-server-hash', action='store_true', help='Require an acknowledgement checksum')
    parser.add_argument('--verify-base-url', type=https_url, help='Verify each upload by downloading it from this public base URL')
    parser.add_argument('--init', action='store_true', help='Initialize the dedicated bucket before uploading')
    options = parser.parse_args()
    if not 0 < options.max_bytes <= 50_000_000:
        parser.error('--max-bytes must be at most 50,000,000')

    try:
        files = find_files(options.root, tuple(dict.fromkeys(options.region or REGIONS)), options.max_bytes)
        if options.generate_token:
            token = secrets.token_hex(32)
            print(f'Upload token SHA-256: {hashlib.sha256(token.encode()).hexdigest()}', flush=True)
            print('Deploy the temporary upload endpoint, then send an empty line to begin.', flush=True)
            if sys.stdin.readline() not in ('\n', '\r\n'):
                raise ValueError('upload cancelled')
        elif options.token_env:
            token = os.environ.get(options.token_env, '')
        elif sys.stdin.isatty():
            token = getpass.getpass('Upload token: ')
        else:
            token = sys.stdin.readline().strip()
        if not TOKEN_PATTERN.fullmatch(token):
            raise ValueError('upload token must be 64 hexadecimal characters')
        if options.init:
            initialize_bucket(options, token)

        total_bytes = sum(item[2] for item in files)
        print(f'Uploading {len(files):,} immutable snapshot files ({total_bytes:,} bytes)', flush=True)
        payloads = [item for item in files if not item[0].endswith('/manifest.json.gz')]
        manifests = [item for item in files if item[0].endswith('/manifest.json.gz')]
        uploaded = upload_group(payloads, options, token, 0, len(files))
        upload_group(manifests, options, token, uploaded, len(files))
    except (ValueError, OSError, KeyboardInterrupt) as error:
        print(f'Upload failed: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
