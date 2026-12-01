"""massless.parse validates JSON bodies with msgspec or pydantic; JsonResponse encodes both."""

import asyncio
import datetime as dt
import json

import msgspec
import pydantic
import pytest
from django.core.exceptions import BadRequest
from django.test import override_settings
from django.urls import path
from massless._protocol import dispatch, parse_request

import massless
from massless.handler import MasslessHandler


class UserStruct(msgspec.Struct):
    name: str
    age: int


class UserModel(pydantic.BaseModel):
    name: str
    age: int


class Event(pydantic.BaseModel):
    id: int
    at: dt.datetime


async def struct_view(request):
    return massless.JsonResponse(massless.parse(request, UserStruct))


async def model_view(request):
    return massless.JsonResponse(massless.parse(request, UserModel))


async def plain_bad_request_view(request):
    raise BadRequest("nope")


urlpatterns = [path("struct", struct_view), path("model", model_view), path("plain", plain_bad_request_view)]
handler400 = "massless.bad_request"


def _post(server, client, target, body):
    """Return (status, content type, body) of a POST to ``target`` through ``server``."""
    if server == "django":
        response = client.post(target, body, content_type="application/json")
        return response.status_code, response["Content-Type"], response.content
    raw = f"POST {target} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body
    wire, _keep_alive = asyncio.run(dispatch(MasslessHandler(), parse_request(raw)))
    head, _sep, content = wire.partition(b"\r\n\r\n")
    lines = head.decode("latin1").split("\r\n")
    content_type = next(line.split(": ", 1)[1] for line in lines if line.startswith("Content-Type: "))
    return int(lines[0].split()[1]), content_type, content


@pytest.mark.parametrize("schema", [UserStruct, UserModel])
def test_parse_returns_a_validated_instance(rf, schema):
    request = rf.post("/", b'{"name": "Ada", "age": 36}', content_type="application/json")
    assert massless.parse(request, schema) == schema(name="Ada", age=36)


@pytest.mark.django_db
@override_settings(MIDDLEWARE=[], ROOT_URLCONF=__name__, DEBUG=False)
@pytest.mark.parametrize("server", ["django", "massless"])
@pytest.mark.parametrize("target", ["/struct", "/model"])
@pytest.mark.parametrize("body", [b'{"name": "Ada", "age": "old"}', b'{"name": '])
def test_invalid_body_gets_a_json_400(client, server, target, body):
    status, content_type, content = _post(server, client, target, body)
    assert (status, content_type) == (400, "application/json")
    assert json.loads(content)["detail"]


@override_settings(MIDDLEWARE=[], ROOT_URLCONF=__name__, DEBUG=False)
def test_bad_request_handler_leaves_other_bad_requests_to_django(client):
    response = client.get("/plain")
    assert response.status_code == 400
    assert response["Content-Type"].startswith("text/html")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (Event(id=1, at=dt.datetime(2026, 1, 2, tzinfo=dt.UTC)), b'{"id":1,"at":"2026-01-02T00:00:00Z"}'),
        (
            {"items": [Event(id=2, at=dt.datetime(2026, 1, 2, tzinfo=dt.UTC))]},
            b'{"items":[{"id":2,"at":"2026-01-02T00:00:00Z"}]}',
        ),
    ],
)
def test_jsonresponse_encodes_pydantic_models(data, expected):
    assert massless.JsonResponse(data).content == expected
