"""Accept the interface at whatever address it was opened at.

ShellPair is reached at several addresses (localhost, a public name, its address inside a WireGuard
subnet the operator picks in Settings), so there is no list of hosts to compare an Origin with.
Instead a request is trusted when its Origin is the page it claims to come from:

- HTTP: the browser talks to Next, which proxies to Django and says in `X-Forwarded-Host` which
  host the browser addressed. An Origin equal to that host is the interface itself. A foreign
  page cannot fake it: a cross-site form cannot set headers, and a script that tries gets a CORS
  preflight this API never answers.
- WebSocket: the browser connects to the backend directly, so the Origin's host must be the
  host of the socket's own URL.

A name that merely points at ShellPair (DNS rebinding) passes both checks but has no session cookie,
so it is still nobody. `CSRF_TRUSTED_ORIGINS` and `ALLOWED_HOSTS` keep working as before.
"""

from urllib.parse import urlsplit

from channels.security.websocket import AllowedHostsOriginValidator
from django.middleware.csrf import CsrfViewMiddleware
from rest_framework import authentication, exceptions


class SameOriginCsrfMiddleware(CsrfViewMiddleware):
    def _origin_verified(self, request) -> bool:
        if super()._origin_verified(request):
            return True
        forwarded = request.META.get("HTTP_X_FORWARDED_HOST", "").split(",")[0].strip()
        return bool(forwarded) and urlsplit(request.META["HTTP_ORIGIN"]).netloc == forwarded


class _Check(SameOriginCsrfMiddleware):
    def _reject(self, request, reason):
        return reason  # the reason instead of a 403 page: DRF raises its own error


class SessionAuthentication(authentication.SessionAuthentication):
    """DRF checks CSRF itself, with Django's plain middleware class; use ours."""

    def enforce_csrf(self, request) -> None:
        check = _Check(lambda request: None)
        check.process_request(request)
        reason = check.process_view(request, None, (), {})
        if reason:
            raise exceptions.PermissionDenied(f"CSRF Failed: {reason}")


def same_host_origin(application):
    """WebSocket origin check: the socket's own host, or anything `ALLOWED_HOSTS` allows."""
    by_list = AllowedHostsOriginValidator(application)

    async def app(scope, receive, send):
        if scope["type"] == "websocket" and _same_host(scope):
            return await application(scope, receive, send)
        return await by_list(scope, receive, send)

    return app


def _same_host(scope) -> bool:
    headers = {name: value.decode("latin1") for name, value in scope.get("headers", [])}
    origin = urlsplit(headers.get(b"origin", "")).hostname
    host = urlsplit("//" + headers.get(b"host", "")).hostname
    return bool(origin) and origin == host
