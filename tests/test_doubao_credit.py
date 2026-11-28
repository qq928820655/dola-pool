"""豆包 5 秒额度单位记账：个人号每天 10、工作号滚动一周 2（10s/15s 封顶 2）。"""
from __future__ import annotations

import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
from dola_pool.scheduling import browser_pool
from test_doubao import _pool


def _rows(bp):
    return {a["name"]: a for a in bp.list_accounts()}


def _mark_work(bp, name):
    bp._conn.execute("UPDATE accounts_meta SET doubao_account_type='work' WHERE name=?", (name,))
    bp._conn.commit()


def test_personal_credit_limit_and_cost(tmp_path, monkeypatch):
    browser_pool_mod, bp = _pool(tmp_path, monkeypatch, dola=(), doubao=("db1",))
    row = _rows(bp)["db1"]
    assert row["doubao_account_type"] == "personal"
    assert row["limit"] == config.DOUBAO_DAILY_LIMIT == 10
    assert row["remaining"] == 10
    # 个人号 15 秒记 3 个额度
    assert bp._duration_cost("doubao-seedance-2.0-fast", 15, account="db1") == 3
    assert bp._duration_cost("doubao-seedance-2.0-fast", 5, account="db1") == 1


def test_work_credits_cap_at_two_and_cool_down(tmp_path, monkeypatch):
    browser_pool_mod, bp = _pool(tmp_path, monkeypatch, dola=(), doubao=("db1",))
    _mark_work(bp, "db1")
    row = _rows(bp)["db1"]
    assert row["doubao_account_type"] == "work"
    assert row["limit"] == config.DOUBAO_WEEKLY_LIMIT == 2
    assert row["remaining"] == 2
    assert row["group"] == browser_pool_mod.GROUP_FULL
    assert "本周可用 2/2" in row["group_reason"]

    # 工作号 15 秒封顶记 2（不是 3）
    cost = bp._duration_cost("doubao-seedance-2.0-fast", 15, account="db1")
    assert cost == 2
    bp._claim_for("db1", cost, {})
    row = _rows(bp)["db1"]
    assert row["used_week"] == 2 and row["remaining"] == 0
    assert row["work_blocked_until"] > time.time()
    assert row["group"] == browser_pool_mod.GROUP_COOLING
    assert "本周额度已用完" in row["group_reason"]


def test_work_five_seconds_leaves_one_credit(tmp_path, monkeypatch):
    browser_pool_mod, bp = _pool(tmp_path, monkeypatch, dola=(), doubao=("db1",))
    _mark_work(bp, "db1")
    bp._claim_for("db1", bp._duration_cost("doubao-seedance-2.0-fast", 5, account="db1"), {})
    row = _rows(bp)["db1"]
    assert row["used_week"] == 1 and row["remaining"] == 1
    assert row["work_blocked_until"] == 0
    assert row["group"] == browser_pool_mod.GROUP_FULL


def test_used_week_ignores_rows_outside_the_window(tmp_path, monkeypatch):
    browser_pool_mod, bp = _pool(tmp_path, monkeypatch, dola=(), doubao=("db1",))
    _mark_work(bp, "db1")
    old_day = (browser_pool.quota_day_anchor() - timedelta(days=config.DOUBAO_WEEK_DAYS)).date().isoformat()
    bp._conn.execute("INSERT INTO usage(account, day, used) VALUES (?,?,?)", ("db1", old_day, 2))
    bp._conn.commit()
    assert bp.used_week("db1") == 0
    assert _rows(bp)["db1"]["remaining"] == 2
