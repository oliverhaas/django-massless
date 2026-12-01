"""Optional fast-tier responses: lazy ``HttpResponse`` subclasses.

Plain Django views keep returning ``django.http`` responses (handled unchanged). For hot
endpoints, return one of these instead: the body is serialized with msgspec, and on the
clean fast path the C dispatcher serializes it directly (no ``json.dumps``, no Django body
re-fold). They ARE real ``HttpResponse`` subclasses, so they carry the full response API
(``headers``/``cookies``/``content``/``streaming``) and flow correctly through any
middleware: a middleware that reads or rewrites ``.content`` (gzip, conditional-get)
materializes the body via msgspec on first touch and from then on behaves like a normal
``HttpResponse``. Opt in per view; lose nothing for the rest.

    from massless import JsonResponse

    async def view(request):
        return JsonResponse({"hello": "world"})
"""

from __future__ import annotations

from functools import cached_property
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING

from django.conf import settings
from django.http import HttpResponse as _DjangoHttpResponse
from django.http.response import ResponseHeaders

from massless._response import serialize_body

if TYPE_CHECKING:
    from collections.abc import Callable


class _Fast(_DjangoHttpResponse):
    """Marker base for massless opt-in fast responses.

    The C dispatcher recognizes ``_Fast`` to call ``_serialize()`` (msgspec) instead of
    re-reading a Django body. Subclasses are real ``HttpResponse`` objects, so any middleware
    that touches the response through the standard API just works.
    """

    # JsonResponse flips this to False until its body is materialized; a plain massless
    # HttpResponse holds eager bytes and is always "materialized".
    _materialized = True

    def _lazy_init(self, content_type: str | None, status: int | None) -> None:
        """Set what ``HttpResponseBase.__init__`` sets, except ``headers`` and ``cookies``."""
        # Building both costs about 1 µs, and most fast responses never read them.
        # tests/test_fast_responses.py compares the attributes with Django's.
        if content_type is None:
            content_type = f"text/html; charset={settings.DEFAULT_CHARSET}"
        self._lazy_content_type = content_type
        self._charset = None
        self._resource_closers: list[Callable[[], object]] = []
        self._handler_class = None
        self.closed = False
        self._reason_phrase = None
        if status is not None:
            try:
                self.status_code = int(status)
            except (ValueError, TypeError):
                msg = "HTTP status code must be an integer."
                raise TypeError(msg) from None
            if not 100 <= self.status_code <= 599:  # noqa: PLR2004 - Django's range
                msg = "HTTP status code must be an integer from 100 to 599."
                raise ValueError(msg)
        if not (isinstance(content_type, str) and content_type.isascii() and content_type.isprintable()):
            self.headers  # noqa: B018 - Django's header validation raises here, as in its __init__

    @cached_property
    def headers(self) -> ResponseHeaders:  # type: ignore[override]
        return ResponseHeaders({"Content-Type": self._lazy_content_type})

    @cached_property
    def cookies(self) -> SimpleCookie:  # type: ignore[override]
        return SimpleCookie()

    def _content_type_bytes(self) -> bytes:
        if "headers" not in self.__dict__:
            return self._lazy_content_type.encode("latin1")
        ct = self.headers.get("Content-Type", "")
        return ct.encode("latin1") if isinstance(ct, str) else (ct or b"")

    def _serialize(self) -> tuple[bytes, bytes]:
        """Return (body_bytes, content_type_bytes) for the C serializer."""
        return bytes(self.content), self._content_type_bytes()


class JsonResponse(_Fast):
    """A JSON response serialized with msgspec, lazily; pydantic models encode as ``model_dump_json()``.

    The body is not encoded until something reads ``.content`` (msgspec, once) or the C
    serializer calls ``_serialize()`` on the clean fast path (msgspec, no materialization).
    """

    def __init__(self, data: object, status: int = 200) -> None:
        # Skip HttpResponse.__init__, which would encode the body now.
        self._lazy_init("application/json", status)
        self.data = data
        self._materialized = False

    @property
    def content(self) -> bytes:
        if not self._materialized:
            body, _ctype = serialize_body(self.data)
            self._container = [body]
            self._materialized = True
        return b"".join(self._container)

    @content.setter
    def content(self, value: object) -> None:
        # A middleware rewriting the body (gzip etc.) materializes us; defer to Django's setter.
        _DjangoHttpResponse.content.fset(self, value)  # type: ignore[attr-defined]
        self._materialized = True

    def _serialize(self) -> tuple[bytes, bytes]:
        if not self._materialized:
            body, _ctype = serialize_body(self.data)
            return body, self._content_type_bytes()
        return bytes(self.content), self._content_type_bytes()


class HttpResponse(_Fast):
    """A raw bytes/str body with an explicit content type, serialized at the C layer.

    A plain ``django.http.HttpResponse`` works just as well under massless; this exists for
    symmetry with ``JsonResponse`` and as an explicit opt-in marker.
    """

    def __init__(
        self,
        content: bytes | str = b"",
        content_type: str = "application/octet-stream",
        status: int = 200,
    ) -> None:
        self._lazy_init(content_type, status)
        self.content = content
