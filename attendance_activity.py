"""Monthly attendance rules and per-game customer visit aggregation."""
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlmodel import select
from database import Customer, GameRecord


def month_bounds(value):
    if not re.fullmatch(r"\d{4}-\d{2}", value or ""):
        raise ValueError("请选择有效月份")
    try:
        start = date.fromisoformat(value + "-01")
        end = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
    except ValueError:
        raise ValueError("请选择有效月份")
    return start, end


def parse_rules(counts, amounts):
    if not counts or len(counts) != len(amounts) or len(counts) > 50:
        raise ValueError("请设置1至50条完整奖励规则")
    rules, seen = [], set()
    for count, amount in zip(counts, amounts):
        if not re.fullmatch(r"[0-9]{1,6}", count.strip()) or int(count) <= 0:
            raise ValueError("到店次数须为1至999999的整数")
        count = int(count)
        if count in seen:
            raise ValueError("同一到店次数不能重复设置")
        try:
            money = Decimal(amount.strip())
            if not money.is_finite() or money <= 0 or money > Decimal('99999999.99') or money != money.quantize(Decimal('0.01')):
                raise ValueError()
        except (InvalidOperation, ValueError):
            raise ValueError("奖励金额须大于0，最多两位小数且不超过99999999.99元")
        seen.add(count)
        rules.append({'count': count, 'cents': int(money * 100)})
    return sorted(rules, key=lambda rule: rule['count'])


def display_rules(activity):
    return [dict(rule, amount=f"{Decimal(rule['cents']) / 100:.2f}")
            for rule in json.loads(activity.rules_json)] if activity else []


def attendance_rows(session, store, month, keyword=''):
    start, end = month_bounds(month)
    games = session.exec(select(GameRecord).where(
        GameRecord.store_name == store, GameRecord.status == 'formed',
        GameRecord.record_date >= start, GameRecord.record_date < end,
    ).order_by(GameRecord.record_date.desc(), GameRecord.start_time.desc(), GameRecord.id.desc())).all()
    rows = {}
    for game in games:
        seen = set()
        for slot in range(1, 5):
            wx = (getattr(game, f'player_{slot}_wechat') or '').strip()
            if not wx or wx in seen:
                continue
            seen.add(wx)
            row = rows.setdefault(wx, {'wechat_id': wx, 'nickname': getattr(game, f'player_{slot}') or wx, 'visits': []})
            row['visits'].append({'date': game.record_date.strftime('%m.%d'), 'time': game.start_time,
                                  'stakes': game.stakes, 'game_type': game.game_type, 'store': game.store_name})
    # Query only participating customers, in batches within SQLite parameter limits.
    keys = list(rows)
    for offset in range(0, len(keys), 500):
        for customer in session.exec(select(Customer).where(Customer.wechat_id.in_(keys[offset:offset + 500]))).all():
            rows[customer.wechat_id]['nickname'] = customer.nickname
    keyword = keyword.strip().casefold()
    return sorted((dict(row, count=len(row['visits'])) for row in rows.values()
                   if not keyword or keyword in row['nickname'].casefold() or keyword in row['wechat_id'].casefold()),
                  key=lambda row: (-row['count'], row['wechat_id']))
