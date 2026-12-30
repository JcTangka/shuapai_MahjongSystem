"""Recurring daily work generation; caller owns the transaction."""
from datetime import date, datetime, timedelta
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select
from database import DailyStoreWorkItem, DailyStoreWorkRule, DailyStoreWorkCompletion


def materialize(session, through, rule_ids=None):
    rules = session.exec(select(DailyStoreWorkRule).where(
        DailyStoreWorkRule.is_active == True, DailyStoreWorkRule.is_deleted == False,
        DailyStoreWorkRule.start_date <= through,
    )).all()
    now = datetime.now()
    for rule in rules:
        if rule_ids is not None and rule.id not in rule_ids:
            continue
        end = min(through, rule.end_date) if rule.end_date else through
        existing = set(session.exec(select(DailyStoreWorkItem.work_date).where(
            DailyStoreWorkItem.rule_id == rule.id,
        )).all())
        day = rule.start_date
        while day <= end:
            if day not in existing:
                session.execute(insert(DailyStoreWorkItem).values(
                    rule_id=rule.id, work_date=day, store_name=rule.store_name,
                    shift_type=rule.shift_type, content=rule.content, status="pending",
                    is_deleted=False, assigned_by_user_id=rule.assigned_by_user_id,
                    assigned_by_name=rule.assigned_by_name, assigned_at=datetime.combine(day, rule.created_at.time()),
                    created_at=now, updated_at=now,
                ).on_conflict_do_nothing())
            day += timedelta(days=1)


def revise_pending(session, rule, today):
    # Keep past and completed work as evidence. Tombstones prevent regeneration.
    for item in session.exec(select(DailyStoreWorkItem).where(
        DailyStoreWorkItem.rule_id == rule.id, DailyStoreWorkItem.work_date >= today,
        DailyStoreWorkItem.status == "pending", DailyStoreWorkItem.is_deleted == False,
    )).all():
        if rule.is_deleted or not rule.is_active or (rule.end_date and item.work_date > rule.end_date):
            item.is_deleted = True
        else:
            item.content = rule.content
            item.shift_type = rule.shift_type
            item.updated_at = datetime.now()
        session.add(item)


def completions(session, item_id):
    return session.exec(select(DailyStoreWorkCompletion).where(
        DailyStoreWorkCompletion.item_id == item_id,
    ).order_by(DailyStoreWorkCompletion.completed_at, DailyStoreWorkCompletion.id)).all()


def sync_completion_summary(session, item):
    session.flush()
    rows = completions(session, item.id)
    item.status = "completed" if rows else "pending"
    item.completed_by_user_id = rows[0].user_id if rows else None
    item.completed_by_name = "、".join(row.employee_name for row in rows) or None
    item.completed_at = rows[-1].completed_at if rows else None
    item.updated_at = datetime.now()
    session.add(item)


def complete(session, item, user):
    session.execute(insert(DailyStoreWorkCompletion).values(
        item_id=item.id, user_id=user.id, employee_name=user.display_name,
        completed_at=datetime.now(),
    ).on_conflict_do_nothing())
    sync_completion_summary(session, item)


def retract(session, item, user_id=None):
    for row in completions(session, item.id):
        if user_id is None or row.user_id == user_id:
            session.delete(row)
    sync_completion_summary(session, item)


def update_rule_details(session, rule, content, shift_type):
    rule.content = content
    rule.shift_type = shift_type
    rule.updated_at = datetime.now()
    session.add(rule)
    for item in session.exec(select(DailyStoreWorkItem).where(
        DailyStoreWorkItem.rule_id == rule.id,
        DailyStoreWorkItem.status == "pending", DailyStoreWorkItem.is_deleted == False,
    )).all():
        item.content = content
        item.shift_type = shift_type
        item.updated_at = rule.updated_at
        session.add(item)
