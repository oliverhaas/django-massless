# django-massless

[![CI](https://github.com/oliverhaas/django-massless/actions/workflows/ci.yml/badge.svg)](https://github.com/oliverhaas/django-massless/actions/workflows/ci.yml)

A **drop-in, high-performance server and request pipeline for an unmodified Django
project** (including django-ninja apps). You keep your `urls.py`, your views, your
`settings` and your `MIDDLEWARE`. You run the project under massless instead of
uvicorn or gunicorn, and it serves the normal Django stack faster.

> [!WARNING]
> **Alpha, in active development.** APIs are unstable and the package is not on PyPI yet.
> [STATUS.md](STATUS.md) has the current state, the latest benchmark numbers and the next steps.

## Install

massless needs Django but does not pin which one. Install exactly one extra. Both
provide the `django` package, so they are mutually exclusive:

```console
pip install django-massless[django]          # stock Django
pip install django-massless[django-asyncio]  # the async-optimized Django fork
```

`[django-asyncio]` installs the [django-asyncio fork](https://github.com/oliverhaas/django-asyncio),
which makes Django's middleware and ORM native-async. It is experimental and tracks a dev branch.

## Quick start

Point massless at your existing Django project. No app code changes:

```console
# inside a Django project:
python manage.py runmassless --host 0.0.0.0 --port 8000 --processes 4

# or standalone:
DJANGO_SETTINGS_MODULE=myproject.settings python -m massless --host 0.0.0.0 --port 8000 --processes 4
```

Sync views run on Django's thread-sensitive executor, as under uvicorn.

## How it works

```
TCP (SO_REUSEPORT) -> uvloop -> Cython protocol -> httptools parse
  -> lazy MasslessRequest (META/GET/POST/body/COOKIES built on first access)
  -> Cython router over your urlpatterns -> massless middleware chain -> your view
  -> HttpResponse -> C serialization (status/headers/Set-Cookie/body) -> socket
```

- **Lazy request.** `MasslessRequest` is a `WSGIRequest` subclass built from C buffers. A
  parity suite keeps it identical to a stock Django request, attribute by attribute.
- **Owned middleware chain.** massless runs `settings.MIDDLEWARE` itself. It replaces the
  common built-ins (Security, Session, Common, CSRF, Authentication, Messages,
  XFrameOptions, GZip, ConditionalGet) with native-async versions that give byte-identical
  responses without stock Django's per-hook `sync_to_async` thread hops. Other middleware
  runs as the real Django class. Set `MASSLESS_FAST_MIDDLEWARE = False` to turn the
  replacement off.
- **Fast path.** With no middleware and no `ATOMIC_REQUESTS`, massless calls the view
  directly and skips Django's handler wrappers.
- **Fast responses (opt-in).** Return `massless.JsonResponse` or `massless.HttpResponse`
  from a hot view. They are `HttpResponse` subclasses, and msgspec serializes the body
  only when the response is sent or a middleware reads `.content`.
- **Signal-free lifecycle (opt-in).** `MASSLESS_POOL_LIFECYCLE = True` skips the
  `request_started` and `request_finished` signals and returns DB connections directly.
  This needs a connection pool and `CONN_MAX_AGE = 0`.

## API schemas

`massless.parse(request, Schema)` decodes the JSON body and validates it against `Schema`.
A pydantic model validates with pydantic. Any other type validates with msgspec: a
`msgspec.Struct`, a dataclass, a `TypedDict` or a container such as `list[Item]`.
`massless.JsonResponse` encodes msgspec types itself and pydantic models with their own
serializer, so the bytes equal `model_dump_json()`. pydantic is optional.

```python
import msgspec
import massless


class UserIn(msgspec.Struct):
    name: str
    email: str


async def create_user(request):
    user = massless.parse(request, UserIn)
    return massless.JsonResponse(user, status=201)
```

An invalid body raises `massless.ValidationError`, a subclass of Django's `BadRequest`.
The view therefore answers 400 under every server, the Django test client included. To
send the errors as JSON, set the 400 handler in the root URLconf:

```python
handler400 = "massless.bad_request"  # 400 {"detail": [{"msg": "..."}]}
```

With `DEBUG = True`, Django shows its debug page for a `BadRequest` instead of calling the
handler. On one core, a msgspec schema adds about 0.2 µs per request over an untyped decode
of a five-field body, and a pydantic schema about 2 µs.

## HTTP fidelity

massless matches the same project under uvicorn+Django. On the request side that covers
`META`, the client address, the scheme behind a trusted proxy (`MASSLESS_FORWARDED_ALLOW_IPS`),
headers, cookies and the percent-decoded path. On the response side it covers the status
line and reason phrase, `Content-Type`, `Content-Length`, `Set-Cookie`, `Date`,
HEAD/204/304 framing and keep-alive. `request_started` and `request_finished` fire, so
Django's DB connection management works.

Known gaps: streaming responses return a clear `501`, request bodies are buffered in
memory, and responses use `Content-Length` framing, never chunked.

## Performance

On one CPU core with no middleware, the django-asyncio fork and `MASSLESS_POOL_LIFECYCLE`,
massless serves a JSON root endpoint about 10 times as fast as uvicorn with stock Django. It
serves about 1.3 times django-bolt's rate with `massless.JsonResponse` and about 0.7 with plain
views. With seven common middleware, massless is about 4.5 times as fast as uvicorn on stock
Django and about 7 times with the fork and pool lifecycle. See
[STATUS.md](STATUS.md#latest-results) for all numbers and the conditions they were measured in.

## License

MIT
