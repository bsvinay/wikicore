"""search defaults to view="sections" only for clients named in WIKICORE_SECTIONS_CLIENTS, decided at the tool layer."""

import pytest
from mcp import Client
from starlette.testclient import TestClient

from test_e2e import mcp_session
from wikicore.auth import TokenStore
from wikicore.config import Config
from wikicore.server import build_asgi, build_server
from wikicore.wiki import Wiki

PAGE_BODY = """## Intro

racks hold the engines on the floor.

## Power

The power feed for rack-a runs through port 7.
"""


def data(result):
    if result.structured_content:
        return result.structured_content.get("result", result.structured_content)
    import json
    return json.loads(result.content[0].text)


@pytest.fixture
def wiki(vault_dir, tmp_path, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE_BODY)

    def make(clients):
        w = Wiki(Config(vault=vault_dir, state_dir=tmp_path / "state", git_push=False,
                        dev_client="tester", sections_clients=clients))
        w.vault.load()
        return w

    return make


async def call(wiki, args):
    async with Client(build_server(wiki)) as c:
        return data(await c.call_tool("search", {"query": "racks", **args}))


async def test_listed_client_defaults_to_sections(wiki):
    r = await call(wiki(["tester"]), {})
    assert r["results"], r
    assert "section" in r["results"][0] and "text" in r["results"][0]


async def test_listed_client_can_still_ask_for_pages(wiki):
    r = await call(wiki(["tester"]), {"view": "pages"})
    assert r["results"], r
    assert "score" in r["results"][0]


async def test_unlisted_client_defaults_to_pages(wiki):
    w = wiki(["someone-else"])
    assert await call(w, {}) == await call(w, {"view": "pages"})


async def test_empty_setting_leaves_default_pages(wiki):
    w = wiki([])
    assert await call(w, {}) == await call(w, {"view": "pages"})


def test_env_parsing(monkeypatch):
    monkeypatch.setenv("WIKICORE_SECTIONS_CLIENTS", " a, b ,,")
    assert Config.from_env().sections_clients == ["a", "b"]


def test_key_name_decides(vault_dir, tmp_path, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE_BODY)
    cfg = Config(vault=vault_dir, state_dir=tmp_path / "state", git_push=False, public_url="https://testserver",
                 allowed_hosts=["testserver"], sections_clients=["listed-one"])
    store = TokenStore(tmp_path / "state" / "tokens.json")
    keys = {"listed-one": store.add("listed-one"), "plain": store.add("plain")}
    wiki = Wiki(cfg)
    wiki.vault.load()
    with TestClient(build_asgi(wiki)) as http:
        for client, expect_sections in (("listed-one", True), ("plain", False)):
            # a raw wk_ key authenticates as its key name (oauth.py resolve(): subject = client)
            r = mcp_session(http, keys[client])("search", {"query": "racks"})
            assert r["results"], r
            hit = r["results"][0]
            assert ("section" in hit and "text" in hit) is expect_sections, client