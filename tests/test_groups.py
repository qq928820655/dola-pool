"""分组判定单测（2026-09-23 大迭代 P1）。

口径（用户拍板）：满额=剩余4点（2.0 专用）、半额=剩余2点（2.5 优先）、冷却=剩余0或1点；
风控永久、待激活=未完成首次激活探测、异常=5 分钟无回执、生成中=被任务占用。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dola_pool.scheduling import browser_pool as bp

NOW = 1_700_000_000.0


def acct(remaining=4, **kw):
    """一个「面板 dict」形状的账号；limit 显式给 4，避免受别的测试改全局 DAILY_LIMIT 影响。"""
    a = {
        "name": "acc1", "remaining": remaining, "limit": 4, "login_ok": 1, "risk_control": False,
        "abnormal_until": 0, "scheduling": True, "busy": False,
    }
    a.update(kw)
    return a


def group(a, **kw):
    return bp.group_of(a, NOW, **kw)[0]


def test_quota_maps_to_groups():
    assert group(acct(4)) == bp.GROUP_FULL
    assert group(acct(2)) == bp.GROUP_HALF
    # 2.0 用剩的 1 点和 2×2.5 用尽的 0 点都进冷却
    assert group(acct(1)) == bp.GROUP_COOLING
    assert group(acct(0)) == bp.GROUP_COOLING
    # 3 点属于半额（2 ≤ 剩余 < 上限），2.5 可用、2.0 不够
    assert group(acct(3)) == bp.GROUP_HALF


def test_risk_is_sticky_and_wins():
    risky = acct(4, risk_control=True, risk_reason="你好无回复")
    assert group(risky) == bp.GROUP_RISK
    assert bp.group_of(risky, NOW)[1] == "你好无回复"
    # 风控优先于待激活/异常/生成中
    assert group(acct(4, risk_control=True, login_ok=None, abnormal_until=NOW + 60)) == bp.GROUP_RISK


def test_pending_before_activation():
    assert group(acct(4, login_ok=None)) == bp.GROUP_PENDING
    assert group(acct(2, login_ok=None)) == bp.GROUP_PENDING


def test_upstream_quota_and_limit_states_are_cooling():
    """上游自己报「额度不足/今日次数用完」的号不能出片 → 归冷却组，原因给人看得懂。"""
    quota = acct(4, quota_blocked=True, quota_reason="upstream", credit_balance=0)
    assert group(quota) == bp.GROUP_COOLING
    assert bp.group_of(quota, NOW)[1] == "上游报额度不足（今日剩余 0）"

    explained = acct(4, quota_blocked=True, quota_reason="额度不足: upstream: no credits")
    assert bp.group_of(explained, NOW)[1] == "额度不足: upstream: no credits"

    limited = acct(4, rate_limited=True, limit_reason="今天的生成次数已经达到上限")
    assert group(limited) == bp.GROUP_COOLING
    assert bp.group_of(limited, NOW)[1] == "今天的生成次数已经达到上限"


def test_abnormal_group_expires():
    assert group(acct(4, abnormal_until=NOW + 60)) == bp.GROUP_ABNORMAL
    assert group(acct(4, abnormal_until=NOW - 1)) == bp.GROUP_FULL   # 到期自动回满额


def test_busy_group_from_lock_or_task_table():
    assert group(acct(2), busy=True) == bp.GROUP_BUSY
    assert group(acct(2), processing_accounts={"acc1"}) == bp.GROUP_BUSY
    assert group(acct(2), processing_accounts={"acc2"}) == bp.GROUP_HALF


def test_priority_order_abnormal_beats_busy_and_cooling():
    assert group(acct(0, abnormal_until=NOW + 60), busy=True) == bp.GROUP_ABNORMAL
    assert group(acct(4), busy=True) == bp.GROUP_BUSY


def test_active_groups_are_the_valid_set():
    assert set(bp.ACTIVE_GROUPS) == {bp.GROUP_FULL, bp.GROUP_HALF, bp.GROUP_COOLING, bp.GROUP_BUSY}
    assert bp.GROUP_RISK not in bp.ACTIVE_GROUPS
    assert bp.GROUP_PENDING not in bp.ACTIVE_GROUPS
    assert bp.GROUP_ABNORMAL not in bp.ACTIVE_GROUPS


def test_group_order_covers_all_buttons():
    assert set(bp.GROUP_ORDER) == {
        bp.GROUP_FULL, bp.GROUP_HALF, bp.GROUP_COOLING, bp.GROUP_BUSY,
        bp.GROUP_RISK, bp.GROUP_PENDING, bp.GROUP_ABNORMAL}


def test_doubao_personal_uses_the_daily_credit_limit():
    ready = acct(10, site=bp.sites.DOUBAO, doubao_account_type="personal", limit=10, used_today=0)
    assert group(ready) == bp.GROUP_FULL
    assert "今日已用 0/10 个 5 秒额度" in bp.group_of(ready, NOW)[1]
    used = acct(0, site=bp.sites.DOUBAO, doubao_account_type="personal", limit=10, used_today=10)
    assert group(used) == bp.GROUP_COOLING
    assert "今日额度已用完（10 个 5 秒额度）" in bp.group_of(used, NOW)[1]


def test_doubao_work_is_weekly_and_cools_when_credits_are_gone():
    ready = acct(2, site=bp.sites.DOUBAO, doubao_account_type="work", limit=2,
                 used_today=0, work_blocked_until=0)
    assert group(ready) == bp.GROUP_FULL
    assert "本周可用 2/2 个 5 秒额度" in bp.group_of(ready, NOW)[1]
    blocked = acct(0, site=bp.sites.DOUBAO, doubao_account_type="work", limit=2,
                   used_today=2, work_blocked_until=NOW + 7 * 86400)
    assert group(blocked) == bp.GROUP_COOLING
    assert "工作号本周额度已用完" in bp.group_of(blocked, NOW)[1]


def test_doubao_all_locked_reports_weekly_work_cooldown():
    rows = [{"name": "w1", "site": bp.sites.DOUBAO, "scheduling": True, "tier": "",
             "doubao_account_type": "work", "work_blocked_until": NOW + 3600,
             "rate_limited_until": 0, "quota_blocked_until": 0, "abnormal_until": 0}]
    message = bp.doubao_all_locked(rows, "doubao-seedance-2.0-mini", False, NOW)
    assert "工作号本周额度已用完" in message


def test_doubao_credit_cost_by_5_second_units():
    # 个人号：5s=1、10s=2、15s=3
    assert bp.doubao_credit_cost("personal", 5) == 1
    assert bp.doubao_credit_cost("personal", 10) == 2
    assert bp.doubao_credit_cost("personal", 15) == 3
    # 工作号：10s/15s 都封顶 2（钻空子）
    assert bp.doubao_credit_cost("work", 5) == 1
    assert bp.doubao_credit_cost("work", 10) == 2
    assert bp.doubao_credit_cost("work", 15) == 2
