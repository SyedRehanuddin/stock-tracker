"""No environment toggle, proxy-header trust or production publication switch."""
from urllib.parse import urlsplit


def local_preview_allowed(request, *, navigation=False) -> bool:
    try:
        raw_host = request.headers.get('host', '')
        if any(ord(char) <= 32 or ord(char) >= 127 for char in raw_host):
            return False
        host = urlsplit('https://' + raw_host)
        port = host.port  # urlsplit defers malformed/out-of-range port validation.
        origin = request.headers.get('origin')
        referer = request.headers.get('referer')
        return (request.app.state.tracking_preview is True
            and request.scope.get('scheme') == 'https'
            and request.client.host in {'127.0.0.1', '::1'}
            and host.hostname in {'localhost', '127.0.0.1', '::1'}
            and (port is None or 1 <= port <= 65535)
            and not host.username and not host.password and not host.path and not host.query and not host.fragment
            and (request.headers.get('sec-fetch-site') in {None, 'same-origin'}
                 or (navigation is True and request.method == 'GET' and request.url.path == '/clair-private/'
                     and request.headers.get('sec-fetch-site') == 'none'
                     and request.headers.get('sec-fetch-mode') == 'navigate'
                     and request.headers.get('sec-fetch-dest') == 'document'))
            and (origin is None or origin == 'https://' + host.netloc)
            and (referer is None or urlsplit(referer).scheme + '://' + urlsplit(referer).netloc == 'https://' + host.netloc))
    except (AttributeError, TypeError, ValueError):
        return False
