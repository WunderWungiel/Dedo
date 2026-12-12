"""JAD rewriting and download client keys, without any Flask routes."""

import hashlib
import os
import secrets

# Phones pick the installer by Content-Type. Python knows these types only from
# the host's /etc/mime.types, which the Alpine image lacks, so set them here.
DOWNLOAD_TYPES = {
    '.sis': 'application/vnd.symbian.install',
    '.sisx': 'x-epoc/x-sisx-app',
    '.jar': 'application/java-archive',
    '.jad': 'text/vnd.sun.j2me.app-descriptor',
    '.zip': 'application/zip',
}

# Keep client keys stable for the life of the process, and across processes
# only when the operator sets a salt.
SECRET = os.environ.get('DEDO_DOWNLOAD_SALT') or secrets.token_hex(32)

JAR_URL_KEY = 'midlet-jar-url'
JAR_SIZE_KEY = 'midlet-jar-size'


def rewrite_jad(data: bytes, jar_url: str, jar_size: int | None) -> bytes:
    """Point a JAD at Dedo's jar URL, keeping its encoding and line endings."""
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('latin-1')

    newline = '\r\n' if '\r\n' in text else '\n'
    trailing_newline = text.endswith(('\n', '\r'))
    lines = []
    jar_url_written = False
    jar_size_written = False

    for line in text.splitlines():
        key, separator, _ = line.partition(':')
        key = key.strip().lower() if separator else None

        if key == JAR_URL_KEY:
            if not jar_url_written:
                lines.append(f'MIDlet-Jar-URL: {jar_url}')
                jar_url_written = True
        elif key == JAR_SIZE_KEY and jar_size is not None:
            if not jar_size_written:
                lines.append(f'MIDlet-Jar-Size: {jar_size}')
                jar_size_written = True
        else:
            lines.append(line)

    if not jar_url_written:
        lines.append(f'MIDlet-Jar-URL: {jar_url}')
    if jar_size is not None and not jar_size_written:
        lines.append(f'MIDlet-Jar-Size: {jar_size}')

    rewritten = newline.join(lines)
    if trailing_newline:
        rewritten += newline
    return rewritten.encode('utf-8')


def client_key(remote_addr: str, user_agent: str, secret: str) -> str:
    """A stable identifier for one phone, independent of app.secret_key."""
    payload = f'{secret}|{remote_addr or ""}|{user_agent or ""}'
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()
