"""Validate explicit compatible API endpoints before freezing a model request."""
from urllib.parse import urlsplit


def api_base_url(value: str) -> str:
    url = urlsplit(value)
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or any(char.isspace() for char in value)
            or (url.scheme != 'https' and not
                (url.scheme == 'http' and url.hostname in {'localhost', '127.0.0.1', '::1'}))):
        raise ValueError('Use an HTTPS API base URL without credentials or a loopback test endpoint')
    return value.rstrip('/')
