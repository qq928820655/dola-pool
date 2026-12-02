"""计算派单所需额度、实际计费点数以及额度日边界。"""
import math
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import config
from dola_pool.generation import sites


def doubao_credit_cost(kind: str, duration: int) -> int:
    """豆包额度单位：5 秒为 1 个额度。

    个人号：ceil(时长 / 5)，5s=1、10s=2、15s=3（每天 10 个单位）。
    工作号：同口径但封顶 2 —— 实测一次生成 10s 或 15s 都只扣 2 个额度（每周 2 个单位）。
    """
    units = max(1, math.ceil(max(5, int(duration or 5)) / 5))
    return min(units, 2) if kind == "work" else units


def duration_cost(model: str, duration: int = 0) -> int:
    """出一条视频上游要扣（报价）的点数：按「模型 + 时长」（2.1.9 起，见 config.credit_cost）。

    DOLA_30S_MODE=pair 的 30 秒按「请求一次 PAIR_SEGMENT_SECONDS 秒」的价派号（2.5 = 2 点）：
    实测多数一次就出满 30 秒；只出了半截要补后半段时，出片路径自己再查余额。
    认不出的模型一律按 2.0 计（宁可少派，也不要拿号去白撞额度）。
    """
    if sites.is_doubao_model(model):
        # 豆包按 5 秒额度单位记账（个人号口径）；工作号封顶 2，由调用方按账号类型换算
        return doubao_credit_cost("personal", duration)
    m = (model or "").lower().replace("_", "-")
    if "2.5" in m or "2-5" in m:
        version = "seedance-2.5"
    elif "2.0" in m or "2-0" in m:
        version = "seedance-2.0"
    else:
        return config.DEFAULT_CREDIT_COST
    if _is_pair_duration(duration):
        return config.credit_cost(version, config.PAIR_SEGMENT_SECONDS)
    return config.credit_cost(version, duration)


def start_need(model: str, duration: int = 0) -> int:
    """派号门槛：号里至少剩多少点才派这一单（见 config.start_cost；2.0 不按这一单的价卡）。"""
    cost = duration_cost(model, duration)
    if sites.is_doubao_model(model) or _is_pair_duration(duration):
        return cost
    m = (model or "").lower().replace("_", "-")
    if "2.0" in m or "2-0" in m:
        return config.start_cost("seedance-2.0", duration)
    return cost


_QUOTE_RE = re.compile(r"需要消耗\s*(\d+)\s*个.*?剩余\s*(\d+)\s*个")


def parse_quota_quote(message: str) -> tuple[int, int] | None:
    """「本次视频生成需要消耗 N 个视频生成额度，今日剩余 M 个…无法生成」→ (N, M)。"""
    m = _QUOTE_RE.search(message or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _is_pair_duration(duration) -> bool:
    """这个时长在 DOLA_30S_MODE=pair 下要走「两段 15 秒拼接」（额度按两条算）。"""
    try:
        return int(duration or 0) > 15 and config.LONG_VIDEO_MODE == "pair"
    except (TypeError, ValueError):
        return False


def _reset_tz():
    """额度重置时区：config.LIMIT_RESET_TZ，缺 tzdata 时用固定偏移兜底。"""
    try:
        return ZoneInfo(config.LIMIT_RESET_TZ)
    except Exception:
        offsets = {"Asia/Tokyo": 9, "Asia/Hong_Kong": 8, "Asia/Shanghai": 8, "UTC": 0}
        return timezone(timedelta(hours=offsets.get(config.LIMIT_RESET_TZ, 9)))


def quota_day_anchor(now: datetime | None = None) -> datetime:
    """now 所属「额度日」的起点：LIMIT_RESET_TZ 的 LIMIT_RESET_HOUR:00（默认北京 00:00）。"""
    now = now or datetime.now(_reset_tz())
    anchor = now.replace(hour=config.LIMIT_RESET_HOUR, minute=0, second=0, microsecond=0)
    if now < anchor:
        anchor -= timedelta(days=1)
    return anchor


def usage_day() -> str:
    """当前额度「日」：以 config.LIMIT_RESET_HOUR 为界的当地日期。

    Dola 的每日免费额度按当地零点滚动（2026-09-15 实测修正，原先按 11:00 记界偏晚），
    号池的计数日必须与它一致，否则会出现「额度已刷新但本地计数仍挡着」或
    「本地还有额度、上游已经用完」。上游回执里的「今日剩余 N 个」会实时回写校正。
    """
    return quota_day_anchor().date().isoformat()


def usage_day_start_ts(day: str) -> float:
    """usage_day() 字符串（当地日期）→ 该额度日起点时间戳（当地 LIMIT_RESET_HOUR:00）。"""
    d = date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, config.LIMIT_RESET_HOUR, tzinfo=_reset_tz()).timestamp()


def doubao_week_start_day() -> str:
    """豆包工作号「一周」滚动窗口的起始额度日（含今天共 DOUBAO_WEEK_DAYS 天）。"""
    anchor = quota_day_anchor() - timedelta(days=max(1, config.DOUBAO_WEEK_DAYS) - 1)
    return anchor.date().isoformat()


def reset_clock_text() -> str:
    """「每天北京时间 0:00」：面板和报错里说清额度几点刷新。"""
    anchor = quota_day_anchor()
    if config.LIMIT_RESET_TZ == "Asia/Shanghai":
        return f"每天北京时间 {anchor.hour}:00"
    beijing = anchor.astimezone(timezone(timedelta(hours=8)))
    return f"每天 {config.LIMIT_RESET_TZ} {anchor.hour}:00（北京时间 {beijing.hour}:00）"


def next_quota_reset_at() -> float:
    """下一次额度重置的时间戳（当地 LIMIT_RESET_HOUR:00）。"""
    return (quota_day_anchor() + timedelta(days=1)).timestamp()
