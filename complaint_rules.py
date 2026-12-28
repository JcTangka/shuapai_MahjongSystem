"""Brand-wide complaint rules. Call mutations inside the caller's write transaction.

This module never commits or opens the production database. Local timestamps follow
this application's Asia/Shanghai server clock. Manual blacklists stay independent.
"""
import calendar
import json
import math
from datetime import datetime, timedelta

from sqlalchemy import or_, func
from sqlmodel import select
from database import (ComplaintRulesActivation, Customer, CustomerComplaintRecord,
                      CustomerDebtEpisode, CustomerRestriction)

_ESCALATION = '同类行为全品牌累计：近7天2次限制7天，近一个月5次限制一个月，历史累计10次永久限制。各类别分别计数；解封不清除投诉历史。'
COMPLAINT_RULES = [
    {'key':'water','label':'水局','description':_ESCALATION},
    {'key':'late','label':'迟到','description':_ESCALATION},
    {'key':'conduct','label':'脾气不好/砸牌/牌品差/素质差/超雄/观棋一直语/中途换人','description':'本组选项合并计数。'+_ESCALATION},
    {'key':'cheating','label':'跑路、盒子牌','description':'发生一次，永久限制全品牌组局，仅管理员可人工解除。'},
    {'key':'couple','label':'打感情牌/疑似情侣','description':'必须选择关联顾客。同一对顾客共同被投诉累计3次，双方永久禁止同桌，但各自可与其他顾客组局。A关联B与B关联A合并计算，每条投诉只计一次，仅管理员可解除。'},
    {'key':'chips','label':'筹码数额不对','description':'全品牌历史累计3次，永久限制组局，仅管理员可人工解除。'},
    {'key':'early_end','label':'提前结束','description':'近一个月全品牌累计2次，限制组局一个月，到期自动解封。'},
    {'key':'abuse','label':'辱骂店长/诋毁门店','description':'发生一次，永久限制全品牌组局，仅管理员可人工解除。'},
    {'key':'epilepsy','label':'癫痫','description':'登记一次，永久限制全品牌组局，仅管理员可人工解除。'},
    {'key':'fee_default','label':'跑包间费','description':'系统自动判定：上线后新登记的欠xxx包间费，满一个自然月仍未结清，自动生成一次投诉并永久限制组局。后续付款不自动解除限制，需管理员处理。上线时已有欠款不纳入。','automatic':True},
    {'key':'rules','label':'不遵守门店规则/拒交押金','description':'发生一次，永久限制全品牌组局，仅管理员可人工解除。'},
    {'key':'fee_delay','label':'包间费延迟支付','description':'系统自动判定：从新登记欠xxx包间费开始，超过12小时未结清计一次；同一笔欠款只计一次，后续付款仍保留次数。近一个月全品牌累计3次，限制3天。修改金额或重复保存不重置时间，旧欠款不纳入。','automatic':True},
    {'key':'custom','label':'自定义','description':'填写自定义投诉内容并保留记录，不自动触发组局限制。'},
]
RULE_BY_KEY = {r['key']: r for r in COMPLAINT_RULES}


def month_shift(value, months):
    year, month0 = divmod(value.year * 12 + value.month - 1 + months, 12)
    return value.replace(year=year, month=month0 + 1,
                         day=min(value.day, calendar.monthrange(year, month0 + 1)[1]))


def occurrence(record):
    return record.occurred_at or datetime.combine(record.complaint_date, datetime.min.time())


def apply_complaint_rule(session, record, now=None):
    """Evaluate only a newly added/meaningfully corrected complaint, never on page reads."""
    now = now or datetime.now()
    kind = record.complaint_kind
    if record.voided_at or kind not in RULE_BY_KEY or kind == 'custom':
        return None
    query = select(CustomerComplaintRecord).where(
        CustomerComplaintRecord.complaint_kind == kind,
        CustomerComplaintRecord.voided_at == None,
    )
    def identity_filter(id_column, wx_column, customer_id, wx):
        by_wx = func.lower(wx_column) == wx.strip().lower()
        return or_(id_column == customer_id, by_wx) if customer_id else by_wx
    subject = lambda i, w: identity_filter(i, w, record.complained_customer_id, record.complained_wechat_id)
    related = lambda i, w: identity_filter(i, w, record.related_customer_id, record.related_wechat_id)
    if kind == 'couple':
        if (not record.related_wechat_id or record.complained_wechat_id.lower() == record.related_wechat_id.lower()
                or (record.complained_customer_id and record.complained_customer_id == record.related_customer_id)):
            raise ValueError('关联人必须是另一位顾客')
        query = query.where(or_(
            subject(CustomerComplaintRecord.complained_customer_id, CustomerComplaintRecord.complained_wechat_id)
            & related(CustomerComplaintRecord.related_customer_id, CustomerComplaintRecord.related_wechat_id),
            related(CustomerComplaintRecord.complained_customer_id, CustomerComplaintRecord.complained_wechat_id)
            & subject(CustomerComplaintRecord.related_customer_id, CustomerComplaintRecord.related_wechat_id),
        ))
    else:
        query = query.where(subject(CustomerComplaintRecord.complained_customer_id, CustomerComplaintRecord.complained_wechat_id))
    rows = [r for r in session.exec(query).all() if occurrence(r) <= now]
    week = [r for r in rows if occurrence(r) > now - timedelta(days=7)]
    month = [r for r in rows if occurrence(r) > month_shift(now, -1)]
    expiry, rule_code, evidence = None, '', rows
    if kind in {'water','late','conduct'}:
        if len(rows) >= 10:
            rule_code = 'lifetime_10'
        elif len(month) >= 5:
            rule_code, expiry, evidence = 'month_5', month_shift(now, 1), month
        elif len(week) >= 2:
            rule_code, expiry, evidence = 'week_2', now + timedelta(days=7), week
    elif kind in {'cheating','abuse','epilepsy','rules','fee_default'}:
        rule_code, evidence = 'once_permanent', [record]
    elif kind == 'chips' and len(rows) >= 3:
        rule_code = 'lifetime_3'
    elif kind == 'couple' and len(rows) >= 3:
        rule_code = 'pair_3'
    elif kind == 'early_end' and len(month) >= 2:
        rule_code, expiry, evidence = 'month_2', month_shift(now, 1), month
    elif kind == 'fee_delay' and len(month) >= 3:
        rule_code, expiry, evidence = 'month_3', now + timedelta(days=3), month
    if not rule_code:
        return None
    event_key = f'{record.id}:{record.revision}:{rule_code}'
    existing = session.exec(select(CustomerRestriction).where(CustomerRestriction.event_key == event_key)).first()
    if existing:
        return existing
    evidence = sorted(evidence, key=lambda r:(occurrence(r),r.id))
    snapshots = [{'id':r.id,'date':occurrence(r).isoformat(sep=' ',timespec='seconds'),
                  'store':r.store_name,'complainant':r.complainant_nickname,
                  'manager':bool(r.complainant_user_id),'registered_by':r.created_by or '系统'} for r in evidence]
    detail = '；'.join(f"{x['date']} {x['store']} 被{x['complainant']}{'（店长）' if x['manager'] else ''}投诉" for x in snapshots)
    label = RULE_BY_KEY[kind]['label']
    scope = '同一对顾客禁止同桌' if kind == 'couple' else '全品牌禁止组局'
    restriction = CustomerRestriction(
        event_key=event_key, trigger_complaint_id=record.id, complaint_kind=kind, rule_code=rule_code,
        customer_id=record.complained_customer_id,
        related_customer_id=record.related_customer_id if kind == 'couple' else None,
        wechat_id=record.complained_wechat_id, nickname=record.complained_nickname,
        related_wechat_id=record.related_wechat_id if kind == 'couple' else '',
        related_nickname=record.related_nickname if kind == 'couple' else '',
        restriction_type='pair' if kind == 'couple' else 'all',
        evidence_json=json.dumps(snapshots,ensure_ascii=False),
        reason=f'{label}：触发规则累计{len(evidence)}次，{scope}。{detail}',
        started_at=now, expires_at=expiry,
    )
    session.add(restriction)
    session.flush()
    return restriction


def active_restrictions(session, now=None):
    now = now or datetime.now()
    return session.exec(select(CustomerRestriction).where(
        CustomerRestriction.is_active == True,
        or_(CustomerRestriction.expires_at == None, CustomerRestriction.expires_at > now),
    )).all()


def remaining_label(record, now=None):
    now = now or datetime.now()
    if not record.is_active:
        return '已解除' if record.revoked_by != '系统到期' else '已到期解封'
    if record.expires_at and record.expires_at <= now:
        return '已到期解封'
    if not record.expires_at:
        return '永久限制（仅管理员可解除）'
    days = max(1, math.ceil((record.expires_at - now).total_seconds()/86400))
    return f'剩余{days}日解封（{record.expires_at:%Y-%m-%d %H:%M}到期）'


def restriction_payload(record, now=None):
    now = now or datetime.now()
    active = record.is_active and (record.expires_at is None or record.expires_at > now)
    return {'id':f'auto-{record.id}', 'restriction_id':record.id, 'automatic':True,
            'nickname':record.nickname, 'wechat_id':record.wechat_id, 'reason':record.reason,
            'related_nickname':record.related_nickname, 'related_wechat_id':record.related_wechat_id,
            'restriction_type':record.restriction_type, 'is_active':active,
            'remaining':remaining_label(record,now), 'created_at':record.started_at,
            'updated_at':record.revoked_at or record.started_at, 'created_by_name':'投诉规则自动判定',
            'updated_by_name':record.revoked_by or '', 'revoked_at':record.revoked_at}


def identity_aliases(session, customer_id, wx):
    customer = session.get(Customer, customer_id) if customer_id else None
    return {value.strip() for value in (wx, customer.wechat_id if customer else '') if value and value.strip()}


def blocked_wechats(session, existing_wechats=(), now=None):
    blocked, existing = set(), {wx.lower() for wx in existing_wechats if wx}
    for r in active_restrictions(session,now):
        subject = identity_aliases(session,r.customer_id,r.wechat_id)
        related = identity_aliases(session,r.related_customer_id,r.related_wechat_id)
        if r.restriction_type == 'all':
            blocked.update(subject)
        else:
            if existing & {wx.lower() for wx in subject}:
                blocked.update(related)
            if existing & {wx.lower() for wx in related}:
                blocked.update(subject)
    return blocked


def restriction_conflicts(session, slots, now=None):
    now = now or datetime.now()
    by_wx = {}
    for s in slots:
        wx = (s.get('wechat') or '').strip()
        if not wx and s.get('name'):
            customer = session.exec(select(Customer).where(Customer.nickname == s['name'])).first()
            wx = customer.wechat_id if customer else ''
        if wx:
            by_wx.setdefault(wx.lower(),[]).append(s)
    conflicts = []
    for r in active_restrictions(session,now):
        subject = {wx.lower() for wx in identity_aliases(session,r.customer_id,r.wechat_id)} & by_wx.keys()
        related = {wx.lower() for wx in identity_aliases(session,r.related_customer_id,r.related_wechat_id)} & by_wx.keys()
        if not subject or (r.restriction_type == 'pair' and not related):
            continue
        identities = subject | (related if r.restriction_type == 'pair' else set())
        for wx in identities:
            for slot in by_wx[wx]:
                conflicts.append({'index':slot.get('idx'), 'nickname':slot.get('name') or r.nickname,
                                  'wechat_id':slot.get('wechat') or wx,'reason':r.reason+'；'+remaining_label(r,now)})
    return conflicts


def merge_customer_identity(session, source_id, target_id):
    # Preserve complaint/blacklist evidence snapshots, but retain the surviving customer link.
    for model, fields in (
        (CustomerComplaintRecord, ('complained_customer_id','complainant_customer_id','related_customer_id')),
        (CustomerRestriction, ('customer_id','related_customer_id')),
        (CustomerDebtEpisode, ('customer_id',)),
    ):
        for field in fields:
            for record in session.exec(select(model).where(getattr(model,field)==source_id)).all():
                setattr(record,field,target_id)
                session.add(record)
    session.flush()


def complaint_is_protected(session, record):
    if record.source_event_key:
        return True
    for row in session.exec(select(CustomerRestriction)).all():
        if any(e['id'] == record.id for e in json.loads(row.evidence_json)):
            return True
    return False


def release_restriction(session, restriction_id, actor, now=None):
    if actor.role != 'admin':
        raise PermissionError('仅管理员可提前人工解封')
    row = session.get(CustomerRestriction,restriction_id)
    if row is None:
        raise ValueError('限制记录不存在')
    if row.is_active:
        row.is_active=False
        row.revoked_at=now or datetime.now()
        row.revoked_by=actor.display_name
        row.revoked_by_user_id=actor.id
        session.add(row)
    return row


def _record_debt_complaint(session, episode, kind, occurred_at, evaluated_at):
    event_key=f'debt:{episode.id}:{kind}'
    record=session.exec(select(CustomerComplaintRecord).where(CustomerComplaintRecord.source_event_key==event_key)).first()
    if not record:
        customer=session.get(Customer,episode.customer_id) if episode.customer_id else None
        customer=customer or session.exec(select(Customer).where(func.lower(Customer.wechat_id)==episode.wechat_id.lower())).first()
        record=CustomerComplaintRecord(
            store_name=episode.store_name, complained_customer_id=customer.id if customer else None,
            complained_nickname=episode.nickname, complained_wechat_id=episode.wechat_id,
            complainant_nickname='系统自动判定', complainant_wechat_id='', complaint_kind=kind,
            complaint_content=RULE_BY_KEY[kind]['label'], complaint_date=occurred_at.date(), occurred_at=occurred_at,
            source_game_id=episode.game_id, source_event_key=event_key, created_at=evaluated_at,
            created_by=f'系统（欠款登记人：{episode.started_by}）',
        )
        session.add(record)
        session.flush()
    # 判定时间使用到期事件时间，停机补跑也不会把历史事件塞进当前统计窗口。
    apply_complaint_rule(session,record,now=occurred_at)
    return record


def process_due_debts(session, now=None):
    now=now or datetime.now()
    events=[]
    for episode in session.exec(select(CustomerDebtEpisode)).all():
        cutoff=min(episode.settled_at,now) if episode.settled_at else now
        delay_due=episode.started_at+timedelta(hours=12)
        default_due=month_shift(episode.started_at,1)
        if not episode.delay_recorded and cutoff > delay_due:
            events.append((delay_due,episode.id,'fee_delay',episode))
        if not episode.default_recorded and cutoff >= default_due:
            events.append((default_due,episode.id,'fee_default',episode))
    # 多笔欠款补跑严格按发生顺序判定，结果不随扫描顺序变化。
    for due, _, kind, episode in sorted(events,key=lambda e:(e[0],e[1],e[2])):
        _record_debt_complaint(session,episode,kind,due,now)
        if kind=='fee_delay':
            episode.delay_recorded=True
        else:
            episode.default_recorded=True
        session.add(episode)
    for r in session.exec(select(CustomerRestriction).where(
        CustomerRestriction.is_active==True, CustomerRestriction.expires_at!=None,
        CustomerRestriction.expires_at<=now,
    )).all():
        r.is_active=False
        r.revoked_at=r.expires_at
        r.revoked_by='系统到期'
        session.add(r)
    session.flush()


def sync_debt_episode(session, game, slot, player, old_amounts, new_amounts, operator_name, now=None):
    """Only new debt clauses after activation create episodes. Legacy debt is ignored."""
    now=now or datetime.now()
    activation=session.get(ComplaintRulesActivation,1)
    if activation is None or now < activation.activated_at:
        return
    episode=session.exec(select(CustomerDebtEpisode).where(
        CustomerDebtEpisode.game_id==game.id, CustomerDebtEpisode.slot==slot,
        CustomerDebtEpisode.wechat_id==player['wechat_id'], CustomerDebtEpisode.settled_at==None,
    ).order_by(CustomerDebtEpisode.id.desc())).first()
    if episode:
        # 先补判超过12h/月的事件，再结清，避免恰好在后台检查前清空而漏计。
        process_due_debts(session,now)
        if 'debt' not in new_amounts:
            episode.settled_at=now
        else:
            episode.amount_cents=new_amounts['debt']
        session.add(episode)
    elif 'debt' in new_amounts and 'debt' not in old_amounts:
        customer=session.exec(select(Customer).where(func.lower(Customer.wechat_id)==player['wechat_id'].lower())).first()
        session.add(CustomerDebtEpisode(game_id=game.id,slot=slot,customer_id=customer.id if customer else None,wechat_id=player['wechat_id'],
                    nickname=player['nickname'],store_name=game.store_name,amount_cents=new_amounts['debt'],
                    started_at=now,started_by=operator_name))
    session.flush()
