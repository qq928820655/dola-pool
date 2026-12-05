"""对外视频地址：没配 DOLA_PUBLIC_BASE 时按请求 Host / 转发头推导，不能回 127.0.0.1。"""
from types import SimpleNamespace

import server


def _req(headers, scheme="http"):
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme))


def test_local_base_rewritten_to_forwarded_host(monkeypatch):
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "http://127.0.0.1:8003")
    req = _req({"x-forwarded-proto": "https",
                "x-forwarded-host": "8003-x.monkeycode-ai.online"})
    assert server._publicize_url("http://127.0.0.1:8003/videos/a.mp4", req) == (
        "https://8003-x.monkeycode-ai.online/videos/a.mp4")
    assert server._publicize_url("http://localhost:8003/v/abc.mp4", req) == (
        "https://8003-x.monkeycode-ai.online/v/abc.mp4")


def test_host_header_fallback(monkeypatch):
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "http://127.0.0.1:8003")
    req = _req({"host": "pub.example"}, scheme="https")
    assert server._publicize_url("http://127.0.0.1:8003/videos/a.mp4", req) == (
        "https://pub.example/videos/a.mp4")


def test_referer_fallback_when_host_is_local(monkeypatch):
    """反向代理把 Host 改写成 127.0.0.1 时，用浏览器 Referer 的页面来源兜底。"""
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "http://127.0.0.1:8003")
    req = _req({"host": "127.0.0.1:8003",
                "referer": "https://panel.example/console?x=1"})
    assert server._publicize_url("http://127.0.0.1:8003/videos/a.mp4", req) == (
        "https://panel.example/videos/a.mp4")


def test_origin_fallback_when_host_is_local(monkeypatch):
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "http://127.0.0.1:8003")
    req = _req({"host": "127.0.0.1:8003", "origin": "https://panel.example"})
    assert server._publicize_url("http://127.0.0.1:8003/videos/a.mp4", req) == (
        "https://panel.example/videos/a.mp4")


def test_public_base_config_wins(monkeypatch):
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "https://pub.example/")
    req = _req({"host": "other.example"})
    assert server._publicize_url("http://127.0.0.1:8003/videos/a.mp4", req) == (
        "https://pub.example/videos/a.mp4")


def test_public_urls_and_videos_untouched(monkeypatch):
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "http://127.0.0.1:8003")
    req = _req({"host": "pub.example"}, scheme="https")
    assert server._publicize_url("https://cdn.example/a.mp4", req) == "https://cdn.example/a.mp4"
    out = server._publicize_videos(
        [{"video_url": "http://127.0.0.1:8003/videos/a.mp4", "n": 1}], req)
    assert out[0]["video_url"] == "https://pub.example/videos/a.mp4" and out[0]["n"] == 1


def test_admin_tasks_rewrites_local_video_url(monkeypatch):
    """面板任务列表返回的 video_url 也要换成对外地址。"""
    import asyncio
    import httpx

    monkeypatch.setattr(server, "_admin_auth", lambda key: None)
    monkeypatch.setattr(server.config, "PUBLIC_BASE", "http://127.0.0.1:8003")

    class Store:
        def recent_tasks(self, limit):
            return [{"id": "t1", "status": "completed", "model": "x", "account": "",
                     "video_url": "http://127.0.0.1:8003/videos/a.mp4",
                     "work_video_results": "[]", "upscale_status": None}]

        def search_tasks(self, q, limit):
            return []

    monkeypatch.setattr(server, "store", Store())
    monkeypatch.setattr(server, "pool", SimpleNamespace(site_of=lambda name: "dola"))

    async def go():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(
                "/api/admin/tasks",
                headers={"x-admin-key": "k", "x-forwarded-proto": "https",
                         "x-forwarded-host": "pub.example"})

    resp = asyncio.run(go())
    assert resp.status_code == 200
    assert resp.json()["tasks"][0]["video_url"] == "https://pub.example/videos/a.mp4"
    assert resp.headers.get("cache-control") == "no-store"
