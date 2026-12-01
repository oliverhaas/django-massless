# Status

Last updated 2026-12-01. Overwrite a section when it changes. Git history keeps the old versions, so the repository keeps no historical plans or result files.

## Where to continue

1. Re-run `benchmarks/run_all.sh` on a quiet machine: load average below 1 from start to end, and nothing on cpu16 (the SMT sibling of cpu0). The `run_all.sh` tables below predate the dispatch cuts of 2026-11-30, and that run had other sessions' test suites on the machine.
2. Cut the plain-view path. A plain Django view (`/`) reaches about 0.7 of django-bolt, against 1.2-1.3 for `massless.JsonResponse` (see "Interleaved check against django-bolt"). Django's `JsonResponse` costs about 5 µs in a tight loop (`json.dumps`, the full `HttpResponse.__init__`, the content setter), and `_django_response_to_massless` converts its headers.
3. Build declarative schemas on top of `massless.parse` if OpenAPI output is wanted: read the view's annotations (`body: UserIn`, `-> UserOut`) once at startup, wrap the view, and generate the spec with `msgspec.json.schema()` or pydantic's `model_json_schema()`. The wrapper costs one Python call per request. Query parameters have no typed parser yet either.
4. Make `run_all.sh` interleave the servers (all resident on cpu0, measured in turns). It runs them one after another now, so a load change during the run skews whole columns. The interleaved checks below did not have that problem.
5. Fix the `db_heavy` hang. On the fork, the parallel prefetch borrows pooled connections and hangs under concurrency when massless serves it. A single request works. The likely cause: the fork's ASGI and RSGI handlers set `django.db.utils.request_async_connections` to a new list per request, `aconnect()` appends the connection wrapper of each task of the request to it, and `aclose_old_connections()` closes them. massless never sets the list, so the wrappers of the prefetch's child tasks keep their pooled connections.
6. Close the sync-thread connection on the fork with pool lifecycle. The fork's `aclose_old_connections()` closes the connections of the sync thread only inside a `ThreadSensitiveContext`, and massless sets none. A sync view's connection therefore stays checked out of the pool after the request. On stock Django, massless closes it through `sync_to_async(close_old_connections)`.
7. Remove the request helpers from the retired bolt-style API: `get_header`, `query_param`, `auth` and the lazy `user` in `src/massless/_request.pyx`, with their tests in `tests/test_request.py`. No source module calls them.
8. Merge the duplicate fast path. `dispatch()` in `_protocol.pyx` inlines a copy of `MasslessHandler._fast_dispatch`, and `handle()` and the tests still use the original.
9. Support streaming responses (massless returns 501 now) and spool large request bodies to disk (massless buffers them in memory now).
10. Decide if `MIDDLEWARE_STACKS` (per-route middleware stacks) is still worth building. The owned chain removed most of the middleware cost that the stacks were meant to avoid.

Deferred by decision: PyPI publishing (`publish.yml` and `tag.yml` are disabled by their `.disabled` suffix) and a docs site.

## What massless is

massless serves an unmodified Django project, django-ninja included. You start the project with `manage.py runmassless` or `python -m massless` instead of uvicorn. The HTTP layer is Cython over httptools and uvloop. Django's URL patterns, your `MIDDLEWARE` and your views run unchanged, and the responses are byte-identical to Django's.

Install exactly one extra: `django-massless[django]` for stock Django, or `django-massless[django-asyncio]` for the [django-asyncio fork](https://github.com/oliverhaas/django-asyncio) with native-async middleware and ORM. The two extras conflict in uv.

### Request path

```
TCP (SO_REUSEPORT) -> uvloop -> _protocol.pyx: httptools parse -> lazy MasslessRequest
  no MIDDLEWARE, no ATOMIC_REQUESTS, router hit -> view called directly (inlined in dispatch)
  otherwise                                     -> MasslessChain.run -> middleware -> view
  -> C serialization of the response (msgspec for massless.JsonResponse) -> socket
```

| Module | Role |
|---|---|
| `_protocol.pyx` | Connection loop, parse, `dispatch()`, inlined fast path, response serialization |
| `_request.pyx` | `RequestCore` from C buffers; `MasslessRequest` (a `WSGIRequest` subclass) builds `META`, `GET`, `POST` and `COOKIES` on first access. `body` reads the buffer without building them |
| `_router.pyx` | Regex-free matcher over Django's own URL patterns: a dict for literal paths that no earlier route also matches, an ordered scan for the rest. Django's resolver takes `re_path`, custom converters and ambiguous routes |
| `handler.py` | `MasslessHandler(BaseHandler)`, `_fast_dispatch`, router-backed `resolve_request` |
| `_chain.py` | `MasslessChain`, the massless `get_response_async`; pure Python because Cython made this kind of code slower |
| `_middleware.py` | Native-async subclasses of the Django built-ins with the same class names, and `REGISTRY` (stock dotted path to substitute dotted path) |
| `_middleware_auth.py` | The `AuthenticationMiddleware` substitute, imported only when it is in `MIDDLEWARE` because its stock module needs `django.contrib.auth` installed |
| `responses.py` | Opt-in `massless.JsonResponse` and `massless.HttpResponse`: `HttpResponse` subclasses with a lazy msgspec body, and headers and cookies built on first access. pydantic models in the body encode with their own serializer |
| `schema.py` | `massless.parse` (JSON body to a msgspec or pydantic schema), `massless.ValidationError` (a `BadRequest`) and `massless.bad_request` (a `handler400` with JSON errors) |
| `_proxy.py` | `REMOTE_ADDR` and trusted `X-Forwarded-Proto` / `X-Forwarded-For` |
| `server.py`, `supervisor.py`, `__main__.py`, `runmassless` | Worker processes on `SO_REUSEPORT`, supervisor, lifecycle hooks, CLI |

The chain substitutes these built-ins: Security, Session, Common, CSRF, Authentication, Messages, XFrameOptions, GZip and ConditionalGet. Each substitute subclasses the Django class of the installed Django and runs the inherited hooks in the event loop instead of through `sync_to_async`. Session and Messages also await an async mirror of `process_response`, because their save does I/O. Every other middleware, `LocaleMiddleware` included, runs as its Django class.

### Settings

| Setting | Default | Effect |
|---|---|---|
| `MASSLESS_POOL_LIFECYCLE` | `False` | Skips the `request_started` and `request_finished` signals and returns DB connections directly. Needs a connection pool and `CONN_MAX_AGE=0`. Your own receivers of these two signals do not run. When every database has `CONN_MAX_AGE=0`, massless skips the close after a request if no DB connection opened since the last close on the same HTTP connection. |
| `MASSLESS_FAST_MIDDLEWARE` | `True` | Substitutes the built-ins. `False` runs every middleware as its Django class, still through the chain. |
| `MASSLESS_FORWARDED_ALLOW_IPS` | `FORWARDED_ALLOW_IPS` env var, else `127.0.0.1` | Proxies whose `X-Forwarded-*` headers massless trusts. |

### Tests

259 passed, 1 skipped on stock Django 6.0.5 and on the fork (Django 6.2.dev), Python 3.14.2, run on 2026-12-01. CI installs `--extra django --group dev`; the dev group has pydantic for `tests/test_schema.py`. `tests/test_chain.py` and `tests/test_fast_dispatch.py` are differential tests against Django's `get_response_async`.

## Latest results

All runs use one core: the server is pinned with `taskset -c 0`, bombardier runs on cpus 4-12 with 50 connections. Never compare these numbers with a multi-process run.

### run_all.sh, 2026-11-29

massless 27b2213, fork 596b352d22 (Django 6.2.dev), stock Django 6.0.5, django-bolt 02057c8, uvicorn 0.54.0, granian 2.8.9, Python 3.14.2, Ryzen 9 5950X with the performance governor. Each cell is the median of three 5-second runs, in requests per second. The JSON payloads are django-bolt's fixtures. `-` marks a massless-only endpoint, `n/a` an endpoint the server lacks.

The machine was not quiet: the load average rose from 1.9 at the start to 6.8 at the end, and the servers ran one after another (stock group, fork group, django-bolt last). A single cell can be far off. The `+pool` dip at `fast-10k-json` is such an artifact: interleaved, pool lifecycle is faster there too (11,600 against 6,200 on stock Django).

No middleware:

| endpoint | massless[django] | massless[django]+pool | uvicorn+django | massless[fork] | massless[fork]+pool | granian-rsgi+fork | django-bolt |
|---|--:|--:|--:|--:|--:|--:|--:|
| root | 8308 | 13599 | 2246 | 14009 | 21569 | 7226 | 34314 |
| sync-root | 6959 | 10453 | 1982 | 10459 | 14506 | 7751 | 35972 |
| 1k-json | 7595 | 12127 | 2108 | 11905 | 17694 | 6899 | 32057 |
| 10k-json | 5641 | 7528 | 2133 | 7631 | 9270 | 5316 | 23085 |
| 100k-json | 1721 | 1938 | 815 | 1910 | 1890 | 1248 | 8229 |
| items?q | 6405 | 8184 | 2278 | 9311 | 10058 | 6427 | 29868 |
| plaintext | 8914 | 11376 | 2422 | 15842 | 25593 | 8061 | n/a |
| fast-root | 8862 | 12495 | - | 16517 | 24134 | - | - |
| fast-1k-json | 8597 | 13175 | - | 15806 | 20687 | - | - |
| fast-10k-json | 7842 | 4423 | - | 13431 | 6943 | - | - |
| fast-plaintext | 8888 | 11306 | - | 16020 | 17622 | - | - |

Seven middleware (Security, Session, Common, CSRF, Authentication, Messages, XFrameOptions; cookie-backed sessions and messages). django-bolt runs no Django middleware, so it has no column here.

| endpoint | massless[django] | massless[django]+pool | massless[django] fast-mw off | uvicorn+django | massless[fork] | massless[fork]+pool | granian-rsgi+fork |
|---|--:|--:|--:|--:|--:|--:|--:|
| root | 4160 | 5830 | 1757 | 919 | 4910 | 6285 | 4159 |
| sync-root | 3898 | 5027 | 1710 | 848 | 4019 | 5029 | 4059 |
| 1k-json | 4215 | 5515 | 1736 | 898 | 4687 | 5794 | 3886 |
| 10k-json | 3486 | 4285 | 1607 | 848 | 3760 | 4592 | 3316 |
| 100k-json | 1412 | 1566 | 962 | 612 | 1486 | 1647 | 1360 |
| items?q | 4115 | 5281 | 1699 | 884 | 4570 | 5680 | 3900 |
| plaintext | 4675 | 6025 | 1800 | 921 | 5231 | 6522 | 4252 |
| fast-root | 4629 | 6080 | 1797 | - | 5103 | 6644 | - |
| fast-1k-json | 4594 | 5829 | 1786 | - | 5139 | 6426 | - |
| fast-10k-json | 4202 | 5449 | 1742 | - | 4754 | 6055 | - |
| fast-plaintext | 4597 | 5969 | 1761 | - | 5112 | 6604 | - |

### Interleaved check against django-bolt, 2026-11-30

massless before the dispatch cuts (76c0227), massless after them, and django-bolt (1 process) stayed resident on cpu0 and were measured in turns, with `MASSLESS_POOL_LIFECYCLE=1`. Each cell is the median of three 5-second rounds, in requests per second. The load average was 4-5, mostly I/O wait from other sessions.

| Django | `/fast-root` before | `/fast-root` after | `/` before | `/` after | django-bolt `/` |
|---|--:|--:|--:|--:|--:|
| stock 6.0.5 | 14,402 | 45,289 | 12,686 | 25,608 | 36,623 |
| fork 6.2.dev | 26,784 | 48,612 | 21,127 | 27,075 | 36,863 |

On one core, `/fast-root` (`massless.JsonResponse`) now serves 1.24 times django-bolt's rate on stock Django and 1.32 times on the fork. Plain views (`/`) reach 0.70 and 0.73 of bolt.

`dispatch()` per request in process (`MASSLESS_POOL_LIFECYCLE=1`, best of five loops of 20,000 requests on cpu0):

| Django | `/fast-root` before | `/fast-root` after | `/` before | `/` after |
|---|--:|--:|--:|--:|
| stock 6.0.5 | 108.6 µs | 3.9 µs | 120.1 µs | 11.9 µs |
| fork 6.2.dev | 12.1 µs | 4.1 µs | 19.2 µs | 11.9 µs |

### Where the time goes

On the fork with pool lifecycle, a `/fast-root` request takes 20.6 µs in the server (48,612 per second) and a django-bolt `/` request 27.1 µs. On 2026-11-29, the real server with `dispatch()` replaced by a stub put the HTTP layer (httptools, uvloop, syscalls, the C request and response) at 10.2 µs, the massless protocol loop at 1.8 µs and the `MasslessRequest` and `Response` build at 2.0 µs. The Django-side work in `dispatch()` is therefore about 7 µs, down from 21.6 µs.

The 2026-11-30 cuts, with their tight-loop savings per request:

- Teardown: with `CONN_MAX_AGE=0`, massless closes DB connections only after one opened (`connection_created` sets a flag of the HTTP connection's task). On stock Django each close was a `sync_to_async` thread hop of about 100 µs, because stock Django has no `aclose_old_connections`. On the fork it saves about 1 µs.
- urlconf gate: `dispatch()` reads the context variable under `django.urls.base._urlconfs` (about 50 ns) instead of calling `get_urlconf()` (about 1.7 µs). An import-time round trip through `set_urlconf()` picks the storage layout of asgiref 3.11 or 3.13, and `get_urlconf()` stays the fallback.
- Router: routes without path parameters are looked up in a dict, so the cost no longer grows with the number of earlier routes (about 75 ns per route passed). A literal path goes into the dict only when the ordered scan returns the same route.
- Responses: `massless.JsonResponse` and `massless.HttpResponse` build headers and cookies on first access, about 1 µs. `dispatch()` copies them only when they exist and builds the C response without the Python `__init__`.

The in-process middleware cost (`benchmarks/middleware_tax.py`, stock Django, 2026-06): about 810 requests per second with `MASSLESS_FAST_MIDDLEWARE=False` and about 3,270 with it on. Without substitution, Session, CSRF, Authentication and Messages cost 612 µs per request, and about 74% of that is `sync_to_async` thread hops.

### Schema cost, 2026-12-01

In-process `dispatch()` on cpu0, pool lifecycle on, a POST with a five-field JSON body, best of 7 runs of 20,000 requests. Each view returns `massless.JsonResponse` of what it decoded.

| View | Stock 6.0.5 | Fork 6.2.dev |
|---|--:|--:|
| untyped `msgspec` decode, `request.body` promoting the request (the old `body`) | 26.3 µs | 22.3 µs |
| untyped `msgspec` decode | 4.9 µs | 4.9 µs |
| `massless.parse` with a `msgspec.Struct` | 5.1 µs | 5.0 µs |
| `massless.parse` with a pydantic 2.14 model | 7.4 µs | 6.7 µs |

`request.body` built the whole WSGI request before 2026-12-01. It now returns the buffer after Django's `DATA_UPLOAD_MAX_MEMORY_SIZE` check, which saves 17 to 21 µs on every view that reads the body.

### Database

The fork's harness (`django-asyncio/benchmarks/run.py`), Postgres behind Toxiproxy, full middleware, 2026-06-03. These runs predate the owned chain.

| Scenario | massless[django] | massless[django-asyncio] | granian RSGI + fork |
|---|--:|--:|--:|
| io (50 ms sleep, c=100) | 916 | 1,909 | 1,791 |
| db (1 row, 1 ms latency, c=100) | 488 | 1,788 | 1,667 |
| db_heavy (16-lookup prefetch, 5 ms, c=50) | 12.5 | hangs | 39.8 |

### HTTP layer ceiling

`benchmarks/ceiling/`: raw httptools + uvloop with no framework serves 125,501 requests per second, and 105,023 with the massless request build and response serialization added. In a massless[django] request, Django's Python pipeline takes about 95% of the time.

## Lessons that steer the work

- The HTTP layer is not the bottleneck. Django's Python pipeline is.
- Cython over Django's pipeline made it 5-14% slower on Python 3.14, because the specializing interpreter beats unspecialized C-API calls. Speed comes from less work: fewer objects, signals, tasks and awaits.
- The biggest wins removed asyncio overhead. One drain task per connection replaced two tasks per request (+43%), and one inlined coroutine replaced a chain of five.
- On stock Django, the middleware cost is the `sync_to_async(thread_sensitive=True)` hop per hook (about 57 µs), not the middleware logic.
- Copied Django code drifts. Upstream Django main removed `django.utils.cache.cc_delim_re` and added the QUERY method, and the copied middleware hooks broke on the fork. Subclass the Django class and inherit its hooks. Where massless must copy, a test compares the result with Django's: `_lazy_init` in `responses.py` copies `HttpResponseBase.__init__`, and `tests/test_fast_responses.py` checks attributes, status handling and Content-Type against Django.
- Code in the request path costs about twice as much inside the server as in a tight loop, because the CPU caches run colder between requests. A microbenchmark saving underestimates the server saving.
- Measure an optimization on both dependency sets. The direct urlconf read fell back to `get_urlconf()` on the fork, which installs asgiref 3.13, and no test failed. `tests/test_fast_dispatch.py` now fails if `dispatch()` calls `get_urlconf()`.
- On this shared machine, measure comparisons interleaved. The load from other sessions changes during a 45-minute sequential run.
- A byte-identical differential test does not catch a coroutine that blocks the event loop. Add a thread assertion for code that can do sync I/O. `MessageMiddleware` had this bug with session storage.

## Known gaps

- The `file` session backend's `asave` calls the sync `save` and blocks the event loop. The fork has the same behavior. The db, cached_db, cache and signed_cookies backends do not block.
- Responses use `Content-Length` framing. massless does not send chunked responses.
