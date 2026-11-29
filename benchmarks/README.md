# Benchmarks

Every benchmark runs on one core. Pin the server to cpu0 (`taskset -c 0`) and run the load
generator on other cores (cpus 4-12). Force a framework that defaults to several processes
down to one. The latest numbers live in [../STATUS.md](../STATUS.md#latest-results).

The load generator is [bombardier](https://github.com/codesenberg/bombardier):

```console
go install github.com/codesenberg/bombardier@latest
```

setuptools editable installs do not rebuild on `.pyx` changes. Run `uv sync` after you edit
Cython sources, before you benchmark.

## Tools

| Path | Measures |
|---|---|
| [`run_all.sh`](run_all.sh) | End to end: massless (stock and fork), uvicorn + stock Django, granian RSGI + fork and django-bolt on the same endpoints. Prints a markdown table. |
| [`bench/`](bench/) | The Django app that `run_all.sh` serves: the plain endpoints and the `/fast-*` variants that return `massless.JsonResponse`. |
| [`middleware_tax.py`](middleware_tax.py) | In process: the cost of each middleware in the full stack, with substitution on and off, and the cost of one bare `sync_to_async` hop. |
| [`ceiling/`](ceiling/) | The HTTP layer alone: raw httptools + uvloop, then the massless request build and response serialization, both without Django. `profile_pipeline.py` profiles the Django path. |
| [`pool_lifecycle_pg.py`](pool_lifecycle_pg.py) | Correctness under load: `MASSLESS_POOL_LIFECYCLE` returns every connection to a 2-connection Postgres pool. Needs the fork and Postgres on 127.0.0.1:55432. |

## run_all.sh

`run_all.sh` swaps the Django in `.venv` between stock and the fork, so do not run tests in
parallel with it. It restores stock Django at the end.

```console
benchmarks/run_all.sh                            # no middleware
BENCH_FULL_MIDDLEWARE=1 benchmarks/run_all.sh    # 7-middleware production stack
```

| Env var | Default | Meaning |
|---|---|---|
| `SRV_CPU` / `CLI_CPU` | `0` / `4-12` | cores for the server and for bombardier |
| `C` / `DUR` | `50` / `5s` | bombardier connections and duration per endpoint |
| `PORT` | `8500` | port for each server in turn |
| `FORK_SRC` | `../django-asyncio` | django-asyncio checkout |
| `BOLT_REPO` | `../django-bolt` | django-bolt checkout with its own `.venv` |
| `BENCH_FULL_MIDDLEWARE` | `0` | `1` enables Security, Session, Common, CSRF, Authentication, Messages and XFrameOptions |

`bench/settings.py` also reads `MASSLESS_POOL_LIFECYCLE=1` and `MASSLESS_FAST_MIDDLEWARE=0`
from the environment.
