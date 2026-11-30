import asyncio

import massless._protocol
import pytest
from django.db import connection, connections
from django.db.backends.signals import connection_created
from django.http import HttpResponse
from django.test import override_settings
from django.urls import path
from massless._protocol import dispatch, parse_request

from massless.handler import MasslessHandler, db_connected

pytestmark = pytest.mark.usefixtures("allow_db_connection_management")


def test_parse_get_request_to_core():
    raw = b"GET /items/12345?q=hello HTTP/1.1\r\nHost: x\r\nX-Test: val\r\n\r\n"
    core = parse_request(raw)
    assert core.method == "GET"
    assert core.path == "/items/12345"
    assert core.query_param("q") == "hello"
    assert core.get_header("x-test") == "val"


def test_dispatch_runs_request_through_handler():
    core = parse_request(b"GET /items/7?q=hi HTTP/1.1\r\nHost: x\r\n\r\n")
    handler = MasslessHandler()
    raw, keep_alive = asyncio.run(dispatch(handler, core))
    assert raw.startswith(b"HTTP/1.1 200 OK\r\n")
    assert b'"item_id": 7' in raw
    assert keep_alive is True


async def v_ok(request):
    return HttpResponse(b"ok")


urlpatterns = [path("ok", v_ok)]
POOL = override_settings(MIDDLEWARE=[], ROOT_URLCONF=__name__, MASSLESS_POOL_LIFECYCLE=True)


@POOL
def test_pool_teardown_closes_only_after_a_db_connect(monkeypatch):
    closes = []

    async def aclose_old_connections():
        closes.append(len(closes))

    monkeypatch.setattr(massless._protocol, "_aclose_old_connections", aclose_old_connections)
    handler = MasslessHandler()
    flag = [True]

    async def serve():
        await dispatch(handler, parse_request(b"GET /ok HTTP/1.1\r\nHost: x\r\n\r\n"))

    async def go():
        db_connected.set(flag)
        await serve()
        await serve()
        connection_created.send(sender=type(connection), connection=connection)
        await serve()
        await connection_created.asend(sender=type(connection), connection=connection)
        await serve()
        await serve()

    asyncio.run(go())
    assert len(closes) == 3
    assert flag == [False]


@POOL
def test_pool_teardown_closes_every_time_with_persistent_connections(monkeypatch):
    monkeypatch.setitem(connections.settings["default"], "CONN_MAX_AGE", 60)
    closes = []

    async def aclose_old_connections():
        closes.append(len(closes))

    monkeypatch.setattr(massless._protocol, "_aclose_old_connections", aclose_old_connections)
    handler = MasslessHandler()

    async def go():
        db_connected.set([False])
        for _ in range(3):
            await dispatch(handler, parse_request(b"GET /ok HTTP/1.1\r\nHost: x\r\n\r\n"))

    asyncio.run(go())
    assert len(closes) == 3
