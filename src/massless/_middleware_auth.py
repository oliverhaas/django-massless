"""Native-async AuthenticationMiddleware, apart from massless._middleware because its stock base
module imports the user model, which needs django.contrib.auth in INSTALLED_APPS."""

from __future__ import annotations

from django.contrib.auth.middleware import AuthenticationMiddleware as _DjangoAuthenticationMiddleware

from massless._middleware import _FastMiddleware


class AuthenticationMiddleware(_FastMiddleware, _DjangoAuthenticationMiddleware):
    """Runs the inherited lazy-user ``process_request`` inline (no I/O, no thread hop)."""
