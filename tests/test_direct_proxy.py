"""显式直连：账号绑定 direct 时不走 DOLA_PROXY，隔离模式也不把它当成「代理不可用」。"""
from __future__ import annotations

import pytest

import config
from dola_pool.network import account_proxy_selection as selection
from dola_pool.network import account_transport, proxy_store


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(proxy_store, "DB_PATH", tmp_path / "pool_usage.db")
    monkeypatch.setattr(config, "PROXY", "http://default:8080")
    proxy_store._ready_paths.clear()
    yield


def test_direct_binding_bypasses_the_default_proxy():
    proxy_store.set_account_proxy("acc1", proxy_store.DIRECT_ID)
    info = proxy_store.get_account_proxy("acc1")
    assert info and info["id"] == proxy_store.DIRECT_ID and info["mode"] == "direct"
    assert proxy_store.is_direct("acc1") is True
    assert proxy_store.proxy_url_for("acc1") == ""
    assert proxy_store.egress_key_for("acc1") == "direct"
    assert proxy_store.binding_disabled("acc1") is False


def test_unbound_account_keeps_using_the_default_proxy():
    assert proxy_store.get_account_proxy("acc1") is None
    assert proxy_store.proxy_url_for("acc1") == "http://default:8080"
    assert proxy_store.is_direct("acc1") is False


def test_clearing_the_binding_restores_the_default_proxy():
    proxy_store.set_account_proxy("acc1", proxy_store.DIRECT_ID)
    proxy_store.set_account_proxy("acc1", None)
    assert proxy_store.get_account_proxy("acc1") is None
    assert proxy_store.proxy_url_for("acc1") == "http://default:8080"


def test_transport_never_treats_direct_as_a_broken_proxy(monkeypatch):
    monkeypatch.setattr(config, "ISOLATE_SHARED_EGRESS", True)
    proxy_store.set_account_proxy("acc1", proxy_store.DIRECT_ID)
    assert account_transport.account_proxy_url("acc1") is None
    assert account_transport.browser_proxy("acc1") is None
    assert account_transport.requests_proxy("acc1") is None


def test_disabled_real_proxy_still_blocks_under_isolation(monkeypatch):
    monkeypatch.setattr(config, "ISOLATE_SHARED_EGRESS", True)
    proxy = proxy_store.create_proxy("p1", "http", "10.0.0.1", 8080)
    proxy_store.set_account_proxy("acc1", proxy["id"])
    proxy_store.update_proxy(proxy["id"], enabled=False)
    assert proxy_store.binding_disabled("acc1") is True
    with pytest.raises(RuntimeError, match="禁止直连"):
        account_transport.account_proxy_url("acc1")


def test_selection_accepts_direct(monkeypatch):
    calls = []
    monkeypatch.setattr(proxy_store, "set_account_proxy", lambda n, p: calls.append((n, p)))
    assert selection.validate_proxy_ids([proxy_store.DIRECT_ID]) == [proxy_store.DIRECT_ID]
    selection.bind_selected_proxy("acc1", proxy_store.DIRECT_ID)
    assert calls == [("acc1", proxy_store.DIRECT_ID)]


def test_import_proxy_selection_accepts_direct():
    """Cookie / 账号导入的 proxy_ids 允许显式 direct，并在导入前完成绑定。"""
    assert selection.validate_proxy_ids([proxy_store.DIRECT_ID, proxy_store.DIRECT_ID]) == [
        proxy_store.DIRECT_ID]
    selection.bind_selected_proxy("acc1", proxy_store.DIRECT_ID)
    assert proxy_store.is_direct("acc1") is True
    assert proxy_store.proxy_url_for("acc1") == ""
