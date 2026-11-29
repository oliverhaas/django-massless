"""No-DB benchmark endpoints with django-bolt's paths and its JSON fixtures in data/ (MIT)."""

import json
from pathlib import Path

from django.http import HttpResponse, HttpResponseRedirect, JsonResponse

_DATA = Path(__file__).parent / "data"
JSON_1K = json.loads((_DATA / "1K.json").read_text())
JSON_10K = json.loads((_DATA / "10K.json").read_text())
JSON_100K = json.loads((_DATA / "100K.json").read_text())


async def root(request):
    return JsonResponse({"message": "Hello World"})


def sync_root(request):
    return JsonResponse({"message": "Hello World"})


async def json_1k(request):
    return JsonResponse(JSON_1K, safe=False)


async def json_10k(request):
    return JsonResponse(JSON_10K, safe=False)


def sync_json_10k(request):
    return JsonResponse(JSON_10K, safe=False)


async def json_100k(request):
    return JsonResponse(JSON_100K, safe=False)


async def read_item(request, item_id: int):
    return JsonResponse({"item_id": item_id, "q": request.GET.get("q")})


async def plaintext(request):
    return HttpResponse(b"Hello, World!", content_type="text/plain")


async def html(request):
    return HttpResponse("<html><body><h1>Hello World</h1></body></html>")


async def redirect(request):
    return HttpResponseRedirect("/")


# Fast-tier variants: opt into massless's msgspec-serialized responses (no Django
# HttpResponse object / json.dumps). Same payloads as above for a direct comparison.
from massless import HttpResponse as MHttpResponse  # noqa: E402
from massless import JsonResponse as MJsonResponse  # noqa: E402


async def fast_root(request):
    return MJsonResponse({"message": "Hello World"})


async def fast_json_1k(request):
    return MJsonResponse(JSON_1K)


async def fast_json_10k(request):
    return MJsonResponse(JSON_10K)


async def fast_plaintext(request):
    return MHttpResponse(b"Hello, World!", content_type="text/plain")
