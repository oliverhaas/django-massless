"""Drop-in, high-performance server and request pipeline for an unmodified Django
project: a Cython HTTP parse + uvloop transport feeds a lazy Django request through
Django's real URL resolver and middleware chain, deferring Django object
materialization until a handler touches it.
"""

from massless.responses import HttpResponse, JsonResponse
from massless.schema import ValidationError, bad_request, parse

__all__ = ["HttpResponse", "JsonResponse", "ValidationError", "bad_request", "parse"]
