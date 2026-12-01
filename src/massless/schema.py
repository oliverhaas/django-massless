"""Typed JSON request bodies: pydantic models validate with pydantic, other types with msgspec.

README.md ("API schemas") shows the usage.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

import msgspec
from django.core.exceptions import BadRequest
from django.views.defaults import bad_request as _django_bad_request

from massless.responses import JsonResponse

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest, HttpResponseBase

# One decoder per schema type, built on first use.
_decoders: dict[object, tuple[Callable[[bytes], Any], type[Exception]]] = {}


class ValidationError(BadRequest):
    """The request body is not valid JSON for the schema.

    ``errors`` is a list of dicts with at least a ``"msg"`` key. pydantic adds
    ``"type"`` and ``"loc"``.
    """

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("; ".join(str(error["msg"]) for error in errors))
        self.errors = errors


def parse[T](request: HttpRequest, schema: type[T]) -> T:
    """Return the JSON body of ``request`` as an instance of ``schema``.

    Raise ``ValidationError`` when the body is not JSON or does not match ``schema``.
    """
    try:
        decode, error = _decoders[schema]
    except KeyError:
        # A pydantic model implies an imported pydantic, so massless never imports it.
        pydantic = sys.modules.get("pydantic")
        if pydantic is not None and isinstance(schema, type) and issubclass(schema, pydantic.BaseModel):
            model: Any = schema
            decode, error = model.model_validate_json, pydantic.ValidationError
        else:
            decode, error = msgspec.json.Decoder(schema).decode, msgspec.DecodeError
        _decoders[schema] = (decode, error)
    try:
        return decode(request.body)
    except error as exc:
        if isinstance(exc, msgspec.DecodeError):
            raise ValidationError([{"msg": str(exc)}]) from exc
        errors = exc.errors(include_url=False, include_context=False, include_input=False)  # type: ignore[attr-defined]
        raise ValidationError(errors) from exc


def bad_request(request: HttpRequest, exception: Exception) -> HttpResponseBase:
    """Answer a ``ValidationError`` with ``{"detail": errors}`` and status 400.

    Any other bad request gets Django's default 400 page.
    """
    if isinstance(exception, ValidationError):
        return JsonResponse({"detail": exception.errors}, status=400)
    return _django_bad_request(request, exception)
