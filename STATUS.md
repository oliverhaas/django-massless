# Status

Last updated 2026-11-29. Overwrite a section when it changes. Git history keeps the old versions, so the repository keeps no historical plans or result files.

## Where to continue

1. Re-run `benchmarks/run_all.sh` on a quiet machine: load average below 1 from start to end, and nothing on cpu16 (the SMT sibling of cpu0). The 2026-11-29 run below had other sessions' test suites on the machine. Then decide if the gap to django-bolt in the fast tier needs profiling. The interleaved check below puts massless at about 0.7 of bolt under load.
2. Make `run_all.sh` interleave the servers (all resident on cpu0, measured in turns). It runs them one after another now, so a load change during the run skews whole columns. The interleaved checks below did not have that problem.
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
| `_middleware.py` | Native-async subclasses of the Django built-ins with the same class names, and `REGISTRY` (stock dotted path to substitute dotted path) |
| `_middleware_auth.py` | The `AuthenticationMiddleware` substitute, imported only when it is in `MIDDLEWARE` because its stock module needs `django.contrib.auth` installed |
| `responses.py` | Opt-in `massless.JsonResponse` and `massless.HttpResponse`: `HttpResponse` subclasses with a lazy msgspec body |
| `_proxy.py` | `REMOTE_ADDR` and trusted `X-Forwarded-Proto` / `X-Forwarded-For` |
| `server.py`, `supervisor.py`, `__main__.py`, `runmassless` | Worker processes on `SO_REUSEPORT`, supervisor, lifecycle hooks, CLI |

The chain substitutes these built-ins: Security, Session, Common, CSRF, Authentication, Messages, XFrameOptions, GZip and ConditionalGet. Each substitute subclasses the Django class of the installed Django and runs the inherited hooks in the event loop instead of through `sync_to_async`. Session and Messages also await an async mirror of `process_response`, because their save does I/O. Every other middleware, `LocaleMiddleware` included, runs as its Django class.

### Settings

| Setting | Default | Effect |
|---|---|---|
| `MASSLESS_POOL_LIFECYCLE` | `False` | Skips the `request_started` and `request_finished` signals and returns DB connections directly. Needs a connection pool and `CONN_MAX_AGE=0`. Your own receivers of these two signals do not run. |
| `MASSLESS_FAST_MIDDLEWARE` | `True` | Substitutes the built-ins. `False` runs every middleware as its Django class, still through the chain. |
| `MASSLESS_FORWARDED_ALLOW_IPS` | `FORWARDED_ALLOW_IPS` env var, else `127.0.0.1` | Proxies whose `X-Forwarded-*` headers massless trusts. |

### Tests

220 passed, 1 skipped on stock Django 6.0.5 and on the fork (Django 6.2.dev), Python 3.14.2, run on 2026-11-29. CI installs `--extra django`. `tests/test_chain.py` and `tests/test_fast_dispatch.py` are differential tests against Django's `get_response_async`.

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

### Interleaved check against django-bolt, 2026-11-29

massless (fork + `MASSLESS_POOL_LIFECYCLE=1`) and django-bolt both stayed resident on cpu0 and were measured in turns, so the load hit both equally (load average 4-6). Three rounds:

| Server | `/fast-root` | `/` |
|---|--:|--:|
| massless, fork + pool | 26,400 | 21,000 |
| django-bolt, 1 process | not served | 36,000 |

massless reaches about 0.72 of bolt with `massless.JsonResponse` and 0.58 with plain views. The same check with massless at b4f67e8 (2026-06-06, with its June locked dependencies and fork) gave the same numbers within noise, so massless did not get slower since June. The June notes claimed 42,678 against bolt's 41,136. No result file recorded how they were measured, and they did not reproduce.

The in-process middleware cost (`benchmarks/middleware_tax.py`, stock Django, 2026-06): about 810 requests per second with `MASSLESS_FAST_MIDDLEWARE=False` and about 3,270 with it on. Without substitution, Session, CSRF, Authentication and Messages cost 612 µs per request, and about 74% of that is `sync_to_async` thread hops.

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
- Copied Django code drifts. Upstream Django main removed `django.utils.cache.cc_delim_re` and added the QUERY method, and the copied middleware hooks broke on the fork. Subclass the Django class and inherit its hooks.
- On this shared machine, measure comparisons interleaved. The load from other sessions changes during a 45-minute sequential run.
- A byte-identical differential test does not catch a coroutine that blocks the event loop. Add a thread assertion for code that can do sync I/O. `MessageMiddleware` had this bug with session storage.

## Known gaps

- The `file` session backend's `asave` calls the sync `save` and blocks the event loop. The fork has the same behavior. The db, cached_db, cache and signed_cookies backends do not block.
- Responses use `Content-Length` framing. massless does not send chunked responses.
