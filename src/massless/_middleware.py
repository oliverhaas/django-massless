"""Native-async subclasses of the common Django middleware, and the substitution registry.

Each subclass keeps the stock hooks and runs them in the event loop instead of through the
per-hook ``sync_to_async`` hop of ``MiddlewareMixin``. Auth lives in massless._middleware_auth.
"""

from __future__ import annotations

import time
from importlib import import_module
from typing import TYPE_CHECKING

from asgiref.sync import iscoroutinefunction, markcoroutinefunction, sync_to_async
from django.conf import settings
from django.contrib.messages.middleware import MessageMiddleware as _DjangoMessageMiddleware
from django.contrib.messages.storage.cookie import CookieStorage as _CookieStorage
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware as _DjangoSessionMiddleware
from django.middleware.clickjacking import XFrameOptionsMiddleware as _DjangoXFrameOptionsMiddleware
from django.middleware.common import CommonMiddleware as _DjangoCommonMiddleware
from django.middleware.csrf import CsrfViewMiddleware as _DjangoCsrfViewMiddleware
from django.middleware.gzip import GZipMiddleware as _DjangoGZipMiddleware
from django.middleware.http import ConditionalGetMiddleware as _DjangoConditionalGetMiddleware
from django.middleware.security import SecurityMiddleware as _DjangoSecurityMiddleware
from django.utils.cache import patch_vary_headers
from django.utils.http import http_date

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest, HttpResponseBase

_SERVER_ERROR = 500  # SessionMiddleware skips the session save for 5xx responses


class _FastMiddleware:
    """Mixin, listed first in the bases: ``MiddlewareMixin.__acall__`` without the thread hops.

    Use it only for middleware whose hooks do no I/O. The stock ``__init__`` runs unchanged."""

    async_capable = True
    sync_capable = False

    async def __call__(self, request: HttpRequest) -> HttpResponseBase:
        response = None
        process_request = getattr(self, "process_request", None)
        if process_request is not None:
            response = process_request(request)
        if response is None:
            response = await self.get_response(request)
        process_response = getattr(self, "process_response", None)
        if process_response is not None:
            response = process_response(request, response)
        return response


class XFrameOptionsMiddleware(_FastMiddleware, _DjangoXFrameOptionsMiddleware):
    """Native-async drop-in for django.middleware.clickjacking.XFrameOptionsMiddleware."""


class SecurityMiddleware(_FastMiddleware, _DjangoSecurityMiddleware):
    """Native-async drop-in for django.middleware.security.SecurityMiddleware."""


class ConditionalGetMiddleware(_FastMiddleware, _DjangoConditionalGetMiddleware):
    """Native-async drop-in for django.middleware.http.ConditionalGetMiddleware."""


class CommonMiddleware(_FastMiddleware, _DjangoCommonMiddleware):
    """Native-async drop-in for django.middleware.common.CommonMiddleware."""


class GZipMiddleware(_FastMiddleware, _DjangoGZipMiddleware):
    """Native-async drop-in for django.middleware.gzip.GZipMiddleware."""


# ---------------------------------------------------------------- stateful built-ins
# Session and Messages save in process_response, so each awaits an async mirror of that hook.


class SessionMiddleware(_DjangoSessionMiddleware):
    """Native-async drop-in for django.contrib.sessions.middleware.SessionMiddleware.

    ``process_request`` only attaches a lazy ``SessionStore`` (no I/O) and runs inline.
    ``process_response`` is the one hook that does backend I/O -- the session save when the
    session was modified -- so it runs as an async mirror (``_aprocess_response``) that awaits the
    backend's async API (``asave``/``aget_expiry_age``/``aget_expire_at_browser_close``) instead of
    paying ``MiddlewareMixin``'s thread hop. ``SessionBase`` defines those async methods for every
    backend; ``db``/``cached_db``/``cache``/``signed_cookies`` are genuinely non-blocking, while
    the ``file`` backend's ``asave`` is a sync passthrough (``return self.save()``) that still
    blocks the loop on save -- a rare-in-async-deployments trade-off, matching django-asyncio.
    Mirrors django-asyncio's native-async SessionMiddleware.
    """

    async_capable = True
    sync_capable = False

    def __init__(self, get_response: Callable) -> None:
        self.get_response = get_response
        if iscoroutinefunction(get_response):
            markcoroutinefunction(self)
        engine = import_module(settings.SESSION_ENGINE)
        self.SessionStore = engine.SessionStore

    async def __call__(self, request: HttpRequest) -> HttpResponseBase:
        self.process_request(request)  # inherited; attaches a lazy store, no I/O
        # django-stubs types the inherited get_response as a sync/async union; the chain only ever
        # builds us with an async get_response, so the await is valid (hence the ignore[misc]).
        response = await self.get_response(request)  # type: ignore[misc]
        return await self._aprocess_response(request, response)

    async def _aprocess_response(self, request: HttpRequest, response: HttpResponseBase) -> HttpResponseBase:
        # Async mirror of the inherited process_response: identical branches, but the expiry reads
        # and the session save go through the backend's async API so the loop is never blocked.
        try:
            accessed = request.session.accessed
            modified = request.session.modified
            empty = request.session.is_empty()
        except AttributeError:
            return response
        if settings.SESSION_COOKIE_NAME in request.COOKIES and empty:
            response.delete_cookie(
                settings.SESSION_COOKIE_NAME,
                path=settings.SESSION_COOKIE_PATH,
                domain=settings.SESSION_COOKIE_DOMAIN,
                samesite=settings.SESSION_COOKIE_SAMESITE,
            )
            need_vary_cookie = True
        else:
            need_vary_cookie = accessed
            if (modified or settings.SESSION_SAVE_EVERY_REQUEST) and not empty:
                if await request.session.aget_expire_at_browser_close():
                    max_age = None
                    expires = None
                else:
                    max_age = await request.session.aget_expiry_age()
                    expires = http_date(time.time() + max_age)
                if response.status_code < _SERVER_ERROR:
                    try:
                        await request.session.asave()
                    except UpdateError:
                        raise SessionInterrupted(
                            "The request's session was deleted before the request completed. "
                            "The user may have logged out in a concurrent request, for example.",
                        ) from None
                    response.set_cookie(
                        settings.SESSION_COOKIE_NAME,
                        request.session.session_key,
                        max_age=max_age,
                        expires=expires,
                        domain=settings.SESSION_COOKIE_DOMAIN,
                        path=settings.SESSION_COOKIE_PATH,
                        secure=settings.SESSION_COOKIE_SECURE or None,
                        httponly=settings.SESSION_COOKIE_HTTPONLY or None,
                        samesite=settings.SESSION_COOKIE_SAMESITE,
                    )
                    need_vary_cookie = True
        if need_vary_cookie:
            patch_vary_headers(response, ("Cookie",))
        return response


class MessageMiddleware(_DjangoMessageMiddleware):
    """Native-async drop-in for django.contrib.messages.middleware.MessageMiddleware.

    ``process_request`` attaches lazy storage (no I/O) and runs inline. ``process_response`` saves
    the messages via ``storage.update()``: for ``CookieStorage`` that is pure CPU (a signed cookie)
    and runs inline -- the thread hop is gone. But ``SessionStorage``/``FallbackStorage`` (the
    default) and custom backends can touch ``request.session`` or do backend I/O inside
    ``update()``, so for those it runs the inherited ``update()`` through ``sync_to_async`` exactly
    as stock ``MiddlewareMixin`` does -- off the event loop -- keeping the output byte-identical
    without blocking the loop. (A storage that grows a native ``aupdate()`` is awaited directly.)
    """

    async_capable = True
    sync_capable = False

    def __init__(self, get_response: Callable) -> None:
        self.get_response = get_response
        if iscoroutinefunction(get_response):
            markcoroutinefunction(self)

    async def __call__(self, request: HttpRequest) -> HttpResponseBase:
        self.process_request(request)  # inherited; attaches lazy storage, no I/O
        # django-stubs types the inherited get_response as a sync/async union (see SessionMiddleware).
        response = await self.get_response(request)  # type: ignore[misc]
        return await self._aprocess_response(request, response)

    async def _aprocess_response(self, request: HttpRequest, response: HttpResponseBase) -> HttpResponseBase:
        # Mirror of the inherited process_response, but the storage save never blocks the loop:
        # CookieStorage.update() is pure CPU so it runs inline; any other storage may touch the
        # session or do I/O, so it runs through sync_to_async exactly as stock does. Byte-identical.
        storage = getattr(request, "_messages", None)
        if storage is None:
            return response
        aupdate = getattr(storage, "aupdate", None)
        if aupdate is not None:
            unstored_messages = await aupdate(response)
        elif type(storage) is _CookieStorage:
            unstored_messages = storage.update(response)
        else:
            unstored_messages = await sync_to_async(storage.update, thread_sensitive=True)(response)
        if unstored_messages and settings.DEBUG:
            msg = "Not all temporary messages could be stored."
            raise ValueError(msg)
        return response


class CsrfViewMiddleware(_FastMiddleware, _DjangoCsrfViewMiddleware):
    """Native-async drop-in for django.middleware.csrf.CsrfViewMiddleware.

    Token setup (``process_request``) and the outgoing-cookie write (``process_response``) are
    pure-CPU crypto, run inline by the generic ``__call__``. Enforcement (``process_view``) is
    exposed as a native ``aprocess_view`` so the chain invokes it directly instead of through
    ``adapt_method_mode``'s ``sync_to_async`` wrap. Every CSRF accept/reject decision is the
    inherited stock code, byte-for-byte.
    """

    async def aprocess_view(
        self,
        request: HttpRequest,
        callback: Callable,
        callback_args: tuple,
        callback_kwargs: dict,
    ) -> HttpResponseBase | None:
        return self.process_view(request, callback, callback_args, callback_kwargs)


# Stock dotted path -> substitute dotted path. The chain imports only the listed entries, like Django.
REGISTRY = {
    "django.middleware.clickjacking.XFrameOptionsMiddleware": f"{__name__}.XFrameOptionsMiddleware",
    "django.middleware.security.SecurityMiddleware": f"{__name__}.SecurityMiddleware",
    "django.middleware.http.ConditionalGetMiddleware": f"{__name__}.ConditionalGetMiddleware",
    "django.middleware.common.CommonMiddleware": f"{__name__}.CommonMiddleware",
    "django.middleware.gzip.GZipMiddleware": f"{__name__}.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware": f"{__name__}.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware": "massless._middleware_auth.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware": f"{__name__}.MessageMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware": f"{__name__}.CsrfViewMiddleware",
}
