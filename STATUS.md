# Status

Last updated 2026-11-29. Overwrite a section when it changes. Git history keeps the old versions, so the repository keeps no historical plans or result files.

## Where to continue

1. Re-run the benchmarks on one core and replace the numbers in [Latest results](#latest-results). `benchmarks/run_all.sh` does not cover the `/fast-*` endpoints, `MASSLESS_POOL_LIFECYCLE=1` or the full middleware stack next to django-bolt. Add those configurations first. Run django-bolt as one process.
2. Measure the full 7-middleware stack end to end with bombardier. All nine built-ins are substituted now, but only the in-process number exists for that state.
3. Fix the `db_heavy` hang. On the fork, the parallel prefetch borrows pooled connections and hangs under concurrency when massless serves it. A single request works.
4. Remove the request helpers from the retired bolt-style API: `get_header`, `query_param`, `auth` and the lazy `user` in `src/massless/_request.pyx`, with their tests in `tests/test_request.py`. No source module calls them.
5. Merge the duplicate fast path. `dispatch()` in `_protocol.pyx` inlines a copy of `MasslessHandler._fast_dispatch`, and `handle()` and the tests still use the original.
6. Support streaming responses (massless returns 501 now) and spool large request bodies to disk (massless buffers them in memory now).
7. Decide if `MIDDLEWARE_STACKS` (per-route middleware stacks) is still worth building. The owned chain removed most of the middleware cost that the stacks were meant to avoid.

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
| `_request.pyx` | `RequestCore` from C buffers; `MasslessRequest` (a `WSGIRequest` subclass) builds `META`, `GET`, `POST` and `COOKIES` on first access |
| `_router.pyx` | Regex-free matcher over Django's own URL patterns; Django's resolver takes `re_path`, custom converters and ambiguous routes |
| `handler.py` | `MasslessHandler(BaseHandler)`, `_fast_dispatch`, router-backed `resolve_request` |
| `_chain.py` | `MasslessChain`, the massless `get_response_async`; pure Python because Cython made this kind of code slower |
| `_middleware.py` | Native-async re-implementations with the same class names as Django's, and `REGISTRY` |
| `responses.py` | Opt-in `massless.JsonResponse` and `massless.HttpResponse`: `HttpResponse` subclasses with a lazy msgspec body |
| `_proxy.py` | `REMOTE_ADDR` and trusted `X-Forwarded-Proto` / `X-Forwarded-For` |
| `server.py`, `supervisor.py`, `__main__.py`, `runmassless` | Worker processes on `SO_REUSEPORT`, supervisor, lifecycle hooks, CLI |

The chain substitutes these built-ins: Security, Session, Common, CSRF, Authentication, Messages, XFrameOptions, GZip and ConditionalGet. Session, CSRF, Authentication and Messages subclass the Django class and replace only `__acall__`. Every other middleware, `LocaleMiddleware` included, runs as its Django class.

### Settings

| Setting | Default | Effect |
|---|---|---|
| `MASSLESS_POOL_LIFECYCLE` | `False` | Skips the `request_started` and `request_finished` signals and returns DB connections directly. Needs a connection pool and `CONN_MAX_AGE=0`. Your own receivers of these two signals do not run. |
| `MASSLESS_FAST_MIDDLEWARE` | `True` | Substitutes the built-ins. `False` runs every middleware as its Django class, still through the chain. |
| `MASSLESS_FORWARDED_ALLOW_IPS` | `FORWARDED_ALLOW_IPS` env var, else `127.0.0.1` | Proxies whose `X-Forwarded-*` headers massless trusts. |

### Tests

219 passed, 1 skipped (fork-only) on stock Django 6.0.5 and Python 3.14.2, run on 2026-11-29. CI installs `--extra django`. `tests/test_chain.py` and `tests/test_fast_dispatch.py` are differential tests against Django's `get_response_async`.

## Latest results

All runs use one core: the server is pinned with `taskset -c 0`, bombardier runs on cpus 4-12. Never compare these numbers with a multi-process run. The numbers come from runs between 2026-06-03 and 2026-06-06 with different scripts. Step 1 of [Where to continue](#where-to-continue) replaces them with one consistent run.

### No middleware

Fork with `MASSLESS_POOL_LIFECYCLE=1`, median of 3 runs, requests per second.

| Endpoint | massless + `massless.JsonResponse` | massless + plain Django views | django-bolt, 1 process |
|---|--:|--:|--:|
| `/` | 42,678 | 26,947 | 41,136 |
| `/1k-json` | 38,185 | 20,060 | 33,901 |
| `/10k-json` | 24,673 | not measured | 26,495 |
| `/plaintext` | 41,990 | 33,436 | not measured |

uvicorn with stock Django serves `/` at about 2,750 requests per second.

### Full middleware stack

`BENCH_FULL_MIDDLEWARE=1`: Security, Session, Common, CSRF, Authentication, Messages and XFrameOptions, with cookie-backed sessions and messages.

- In process (`benchmarks/middleware_tax.py`, stock Django): about 810 requests per second with `MASSLESS_FAST_MIDDLEWARE=False`, about 3,270 with it on. Without substitution, Session, CSRF, Authentication and Messages cost 612 µs per request, and about 74% of that is `sync_to_async` thread hops.
- End to end on `/`, measured when only Security, Common and XFrameOptions were substituted: uvicorn + stock Django 942, massless + stock Django 2,182, massless + fork 5,885.

django-bolt runs no Django middleware, so this stack has no django-bolt number.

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
- A byte-identical differential test does not catch a coroutine that blocks the event loop. Add a thread assertion for code that can do sync I/O. `MessageMiddleware` had this bug with session storage.

## Known gaps

- The `file` session backend's `asave` calls the sync `save` and blocks the event loop. The fork has the same behavior. The db, cached_db, cache and signed_cookies backends do not block.
- Responses use `Content-Length` framing. massless does not send chunked responses.
