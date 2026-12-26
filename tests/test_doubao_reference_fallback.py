"""豆包参考图上传：代理出口连不上字节 CDN 时改用直连重传一次。"""
from __future__ import annotations

import types
from pathlib import Path

import pytest

from dola_pool.generation import doubao_gen
from dola_pool.generation import pure_api_gen


class Img:
    def __init__(self, name):
        self.name = name


class UploadError(Exception):
    pass


class FakeDp:
    """只实现 _upload_references 用到的协议方法。"""

    def __init__(self, fail_on=None, exc=None, fail_direct=False):
        self.fail_on = fail_on
        self.exc = exc
        self.fail_direct = fail_direct
        self.calls = []

    def normalize_image_paths(self, paths):
        return [Img(f"img{i}.png") for i, _ in enumerate(paths, 1)]

    def upload_image(self, session, ctx, headers, img):
        label = getattr(session, "label", session)
        self.calls.append((label, img.name))
        if label == "direct":
            if self.fail_direct:
                raise UploadError("直连也不通")
            return {"uri": f"uri://{img.name}"}
        if img.name == self.fail_on:
            raise self.exc
        return {"uri": f"uri://{img.name}"}


@pytest.fixture()
def direct_enabled(monkeypatch):
    monkeypatch.setattr(doubao_gen.config, "REFERENCE_UPLOAD_DIRECT_FALLBACK", True)


@pytest.fixture()
def direct_session(monkeypatch):
    setup = []
    closed = []

    def fake_session(dp, state_file, proxy):
        setup.append(proxy)
        session = types.SimpleNamespace(close=lambda: closed.append(1), label="direct")
        return session, "direct-ctx", {"h": "2"}

    monkeypatch.setattr(doubao_gen, "_session", fake_session)
    return setup, closed


def test_all_uploads_ok_without_fallback(direct_enabled, direct_session):
    dp = FakeDp()
    out = doubao_gen._upload_references(
        dp, "primary", "ctx", {"h": "1"}, ["a", "b"],
        state_file=Path("state.json"))
    assert [i["uri"] for i in out] == ["uri://img1.png", "uri://img2.png"]
    setup, closed = direct_session
    assert setup == [] and closed == []


def test_ssl_error_on_second_image_falls_back_to_direct(direct_enabled, direct_session):
    dp = FakeDp(fail_on="img2.png",
                exc=UploadError("HTTPSConnectionPool: Max retries exceeded with url ... (Caused by SSLError)"))
    out = doubao_gen._upload_references(
        dp, "primary", "ctx", {"h": "1"}, ["a", "b", "c"],
        state_file=Path("state.json"))
    assert [i["uri"] for i in out] == ["uri://img1.png", "uri://img2.png", "uri://img3.png"]
    setup, closed = direct_session
    assert setup == [""]                 # 只有上传段换直连
    assert closed == [1]                  # 回落后关掉临时会话
    assert dp.calls[1] == ("primary", "img2.png")   # 代理上传失败的那次
    assert dp.calls[2] == ("direct", "img2.png")    # 直连重传
    assert dp.calls[3] == ("direct", "img3.png")    # 后续图片沿用直连会话


def test_non_proxy_error_does_not_fallback(direct_enabled, direct_session):
    dp = FakeDp(fail_on="img1.png", exc=ValueError("参考文件不是有效图片"))
    with pytest.raises(pure_api_gen.PureApiError) as excinfo:
        doubao_gen._upload_references(
            dp, "primary", "ctx", {"h": "1"}, ["a"],
            state_file=Path("state.json"))
    assert "参考图上传失败" in str(excinfo.value)
    setup, closed = direct_session
    assert setup == [] and closed == []


def test_fallback_disabled_by_config(monkeypatch, direct_session):
    monkeypatch.setattr(doubao_gen.config, "REFERENCE_UPLOAD_DIRECT_FALLBACK", False)
    dp = FakeDp(fail_on="img1.png",
                exc=UploadError("Max retries exceeded (Caused by ProxyError)"))
    with pytest.raises(pure_api_gen.PureApiError):
        doubao_gen._upload_references(
            dp, "primary", "ctx", {"h": "1"}, ["a"],
            state_file=Path("state.json"))
    setup, _closed = direct_session
    assert setup == []


def test_direct_fallback_failure_reported(direct_enabled, direct_session):
    dp = FakeDp(fail_on="img1.png",
                exc=UploadError("Max retries exceeded (Caused by SSLError)"),
                fail_direct=True)
    with pytest.raises(pure_api_gen.PureApiError) as excinfo:
        doubao_gen._upload_references(
            dp, "primary", "ctx", {"h": "1"}, ["a"],
            state_file=Path("state.json"))
    assert "直连上传也失败" in str(excinfo.value)


@pytest.mark.parametrize("text", [
    "HTTPSConnectionPool: Max retries exceeded with url",
    "SSLError: EOF occurred in violation of protocol",
    "ProxyError('Unable to connect to proxy')",
    "403 tunnel connection failed",
])
def test_proxy_block_markers_include_tls_and_retries(text):
    assert pure_api_gen._looks_like_proxy_block(UploadError(text))


def test_business_error_is_not_proxy_block():
    assert not pure_api_gen._looks_like_proxy_block(ValueError("参考文件不是有效图片"))
