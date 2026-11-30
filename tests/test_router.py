"""The router's index of literal paths must return what the ordered scan and Django return."""

import pytest
from django.urls import include, path, re_path, resolve
from massless._router import build_router


def first(request):
    return None


def second(request):
    return None


urlpatterns = [
    path("", first),
    path("p/<slug:page>", first),
    path("p/about", second),
    path("dup", first),
    path("dup", second),
    path("defaults", second, {"flag": True}),
    path("api/", include([path("users", second)])),
    re_path(r"^opaque", first),
    path("opaque-x", second),
]


@pytest.fixture(autouse=True)
def _urlconf(settings):
    settings.ROOT_URLCONF = __name__


@pytest.mark.parametrize("target", ["/", "/p/about", "/p/other", "/dup", "/defaults", "/api/users"])
def test_match_equals_django_resolve(target):
    match = build_router().match(target.encode())
    resolved = resolve(target)
    assert match is not None
    assert (match[0], match[2], match[3]) == (resolved.func, resolved.kwargs, resolved.route)


@pytest.mark.parametrize("target", ["/opaque-x", "/missing", "/dup/"])
def test_match_defers_to_django(target):
    assert build_router().match(target.encode()) is None


def test_literal_match_returns_fresh_kwargs():
    router = build_router()
    router.match(b"/defaults")[2]["flag"] = False
    assert router.match(b"/defaults")[2] == {"flag": True}
