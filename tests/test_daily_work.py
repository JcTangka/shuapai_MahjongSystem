"""Daily recurring work regressions. All writes use isolated SQLite databases."""
import asyncio
import inspect
import unittest
from datetime import date, datetime, timedelta
from fastapi import HTTPException
from fastapi.params import Form
from sqlalchemy import text
from sqlmodel import SQLModel, Session, create_engine, select
from starlette.requests import Request
import main
import daily_work
from database import (DailyStoreWorkItem as Item, DailyStoreWorkRule as Rule,
    Store, User, ShiftSchedule, EmployeeDutySession, DailyStoreWorkCompletion, migrate_daily_store_work_item_table)

class DailyWorkTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        SQLModel.metadata.create_all(self.engine)
        self.s=Session(self.engine)
        self.today=date.today()
        self.admin=User(id=1,username='admin',display_name='Admin',role='admin',hashed_password='x')
        self.worker=User(id=2,username='worker',display_name='Worker',role='operator',hashed_password='x')
        self.s.add_all([self.admin,self.worker,Store(name='A'),Store(name='B')]);self.s.commit()

    def tearDown(self):
        self.s.close();self.engine.dispose()

    def call(self, fn, **kwargs):
        args={k:v.default.default for k,v in inspect.signature(fn).parameters.items() if isinstance(v.default,Form)}
        args.update(session=self.s,user=self.admin)
        args.update(kwargs)
        return asyncio.run(fn(**args))

    def add(self, **kwargs):
        args=dict(work_date=str(self.today),store_names=['A'],content='Clean',shift_type='early',recurrence='once')
        args.update(kwargs)
        return self.call(main.add_daily_store_work,**args)

    def items(self):
        return self.s.exec(select(Item).order_by(Item.work_date,Item.store_name)).all()

    def page(self, user=None, **kwargs):
        req=Request({'type':'http','method':'GET','path':'/daily-store-work','headers':[],
            'query_string':b'', 'app':main.app,'router':main.app.router})
        return self.call(main.daily_store_work_page,request=req,user=user or self.admin,**kwargs)

    def test_single_uses_selected_execution_date(self):
        day=self.today+timedelta(days=3)
        self.add(work_date=str(day))
        self.assertEqual(self.items()[0].work_date,day)
        self.assertEqual(self.items()[0].assigned_at.date(),day)
        self.assertEqual(self.items()[0].created_at.date(),self.today)
        self.assertEqual(len(self.page(work_date=str(day)).context['work_items']),1)
        self.assertEqual(len(self.page(work_date=str(self.today)).context['work_items']),0)

    def test_month_batch_multiple_stores_and_leap_year(self):
        self.add(work_date='2028-02-27',recurrence='month',store_names=['A','B','A'])
        self.assertEqual(len(self.items()),6)
        self.assertEqual({i.work_date for i in self.items()}, {date(2028,2,d) for d in (27,28,29)})
        daily_work.materialize(self.s,date(2028,3,2));self.s.commit()
        self.assertEqual(len(self.items()),6)

    def test_ongoing_cross_year_idempotence_and_delete_exception(self):
        self.add(work_date='2027-12-31',recurrence='ongoing')
        daily_work.materialize(self.s,date(2028,1,2));self.s.commit()
        self.assertEqual(len(self.items()),3)
        item=self.items()[0]
        self.call(main.delete_daily_store_work,item_id=item.id)
        daily_work.materialize(self.s,date(2028,1,2));self.s.commit()
        self.assertEqual(len(self.items()),3)
        self.assertTrue(self.items()[0].is_deleted)

    def test_rule_edit_preserves_past_and_completed(self):
        self.add(work_date=str(self.today-timedelta(days=2)),recurrence='ongoing')
        rule=self.s.exec(select(Rule)).one()
        future=self.today+timedelta(days=2)
        daily_work.materialize(self.s,future);self.s.commit()
        rows=self.items();rows[-1].status='completed';self.s.add(rows[-1]);self.s.commit()
        self.call(main.manage_daily_work_rule,rule_id=rule.id,action='update',content='Updated',shift_type='mid')
        for row in self.items():
            expected='Clean' if row.status=='completed' else 'Updated'
            self.assertEqual(row.content,expected)

    def test_stop_preserves_history_and_prevents_new_work(self):
        self.add(work_date=str(self.today-timedelta(days=1)),recurrence='ongoing')
        rule=self.s.exec(select(Rule)).one()
        daily_work.materialize(self.s,self.today+timedelta(days=2));self.s.commit()
        self.call(main.manage_daily_work_rule,rule_id=rule.id,action='stop')
        daily_work.materialize(self.s,self.today+timedelta(days=20));self.s.commit()
        self.assertEqual(len(self.items()),4)
        for row in self.items():self.assertEqual(row.is_deleted,row.work_date>=self.today)

    def test_rule_delete_hides_rule_and_preserves_completion(self):
        self.add(recurrence='ongoing')
        rule=self.s.exec(select(Rule)).one()
        row=self.items()[0];row.status='completed';self.s.add(row);self.s.commit()
        self.call(main.manage_daily_work_rule,rule_id=rule.id,action='delete')
        self.assertTrue(rule.is_deleted)
        self.assertFalse(self.items()[0].is_deleted)
        self.assertEqual(self.page().context['work_rules'],[])

    def test_employee_shift_and_store_permissions(self):
        self.add();self.add(shift_type='mid');self.add(store_names=['B'])
        self.s.add(ShiftSchedule(operator_name='Worker',work_date=self.today,shift_type='early'))
        self.s.add(EmployeeDutySession(user_id=2,employee_name='Worker',action_type='store_duty',
            store_names_json='["A"]',started_at=datetime.now()))
        self.s.commit()
        rows=self.page(user=self.worker).context['work_items']
        self.assertEqual(len(rows),1)
        for item in self.items():
            allowed=item.store_name=='A' and item.shift_type=='early'
            self.call(main.complete_daily_store_work,item_id=item.id,user=self.worker)
            self.assertEqual(item.status=='completed',allowed)
        before=len(self.items());self.add(user=self.worker)
        self.assertEqual(len(self.items()),before)

    def test_invalid_and_unauthorized_rule_changes(self):
        self.add(shift_type='off');self.assertEqual(self.items(),[])
        self.add(recurrence='bad');self.assertEqual(self.items(),[])
        self.add(recurrence='ongoing');rule=self.s.exec(select(Rule)).one()
        with self.assertRaises(HTTPException):
            self.call(main.manage_daily_work_rule,rule_id=rule.id,action='delete',user=self.worker)
        self.assertFalse(rule.is_deleted)

    def test_render_admin_and_worker(self):
        self.add(recurrence='month')
        for user in (self.admin,self.worker):
            response=self.page(user=user)
            self.assertEqual(response.status_code,200)
            self.assertIn(b'<html',response.body)
        html=self.page().body.decode()
        self.assertIn('name="recurrence"',html)
        self.assertIn('name="shift_type"',html)

    def test_multi_shift_batch_deduplicates_and_validates(self):
        self.add(work_date='2028-02-28',recurrence='month',store_names=['A','B'],
                 shift_types=['early','night1','early'])
        self.assertEqual(len(self.items()),8)
        self.assertEqual({i.shift_type for i in self.items()},{'early','night1'})
        self.assertEqual(len(self.s.exec(select(Rule)).all()),4)
        self.add(shift_types=['early','invalid'])
        self.assertEqual(len(self.items()),8)

    def test_multiple_completers_repeat_and_personal_retraction(self):
        second=User(id=3,username='second',display_name='Second',role='operator',hashed_password='x')
        self.s.add(second)
        for uid,name in [(2,'Worker'),(3,'Second')]:
            self.s.add(ShiftSchedule(operator_name=name,work_date=self.today,shift_type='early'))
            self.s.add(EmployeeDutySession(user_id=uid,employee_name=name,action_type='store_duty',
                store_names_json='["A"]',started_at=datetime.now()))
        self.s.commit();self.add();item=self.items()[0]
        for actor in [self.worker,self.worker,second]:
            self.call(main.complete_daily_store_work,item_id=item.id,user=actor)
        self.assertEqual(len(daily_work.completions(self.s,item.id)),2)
        self.assertIn('Worker',item.completed_by_name)
        self.assertIn('Second',item.completed_by_name)
        self.assertTrue(self.page(user=self.worker).context['work_items'][0]['completed_by_me'])
        self.call(main.reopen_daily_store_work,item_id=item.id,user=self.worker)
        self.assertEqual(item.status,'completed')
        self.assertEqual(item.completed_by_name,'Second')
        self.assertFalse(self.page(user=self.worker).context['work_items'][0]['completed_by_me'])
        self.call(main.reopen_daily_store_work,item_id=item.id,user=self.worker)
        self.assertEqual(item.completed_by_name,'Second')
        self.call(main.reopen_daily_store_work,item_id=item.id,user=second)
        self.assertEqual(item.status,'pending')

    def test_edit_clears_completions_and_migration_keeps_old_completer(self):
        self.add();item=self.items()[0]
        item.status='completed';item.completed_by_user_id=2;item.completed_by_name='Worker'
        item.completed_at=datetime.now();self.s.add(item);self.s.commit()
        migrate_daily_store_work_item_table(self.engine)
        migrate_daily_store_work_item_table(self.engine)
        self.assertEqual(len(daily_work.completions(self.s,item.id)),1)
        self.call(main.update_daily_store_work,item_id=item.id,content='Revised',shift_type='early')
        self.assertEqual(daily_work.completions(self.s,item.id),[])
        self.assertEqual(item.status,'pending')
        migrate_daily_store_work_item_table(self.engine)
        self.assertEqual(daily_work.completions(self.s,item.id),[])

    def test_backdated_recurring_work_is_listed_with_execution_date(self):
        day=self.today-timedelta(days=3)
        response=self.add(work_date=str(day),recurrence='ongoing',shift_types=['early','night1'])
        self.assertIn('#dailyWorkRules',response.headers['location'])
        page=self.page(work_date=str(day))
        self.assertEqual(len(page.context['work_rules']),2)
        self.assertEqual(len(page.context['work_items']),2)
        for row in page.context['work_items']:
            self.assertTrue(row['assigned_at_str'].startswith(str(day)))
        for row in self.items():
            self.assertEqual(row.assigned_at.date(),row.work_date)
            self.assertEqual(row.created_at.date(),self.today)

    def test_edit_recurring_item_syncs_rule_and_other_pending_dates(self):
        self.add(work_date=str(self.today-timedelta(days=2)),recurrence='ongoing')
        self.add(store_names=['B'],recurrence='ongoing')
        rows=[r for r in self.items() if r.store_name=='A']
        rows[-1].status='completed';self.s.add(rows[-1]);self.s.commit()
        self.call(main.update_daily_store_work,item_id=rows[0].id,content='Synced',shift_type='night1')
        rule=self.s.get(Rule,rows[0].rule_id)
        self.assertEqual((rule.content,rule.shift_type),('Synced','night1'))
        for row in self.items():
            if row.store_name=='A' and row.status=='pending':
                self.assertEqual((row.content,row.shift_type),('Synced','night1'))
            else:self.assertEqual(row.content,'Clean')
        daily_work.materialize(self.s,self.today+timedelta(days=1));self.s.commit()
        future=[r for r in self.items() if r.store_name=='A' and r.work_date>self.today][0]
        self.assertEqual((future.content,future.shift_type),('Synced','night1'))
        self.call(main.manage_daily_work_rule,rule_id=rule.id,action='update',content='Reverse',shift_type='mid')
        self.assertEqual((rows[0].content,rows[0].shift_type),('Reverse','mid'))
        self.assertIn('id="workRuleSearchForm"',self.page().body.decode())

    def test_legacy_migration_is_repeatable(self):
        old=create_engine('sqlite://')
        with old.begin() as c:
            c.execute(text('CREATE TABLE dailystoreworkitem (id INTEGER PRIMARY KEY, store_name VARCHAR, content VARCHAR, status VARCHAR, assigned_by_user_id INTEGER, assigned_by_name VARCHAR, assigned_at DATETIME, completed_by_user_id INTEGER, completed_by_name VARCHAR, completed_at DATETIME, created_at DATETIME, updated_at DATETIME)'))
            c.execute(text("INSERT INTO dailystoreworkitem (store_name,content,status,assigned_at) VALUES ('A','Old','completed','2025-06-10 15:00:00')"))
        migrate_daily_store_work_item_table(old);migrate_daily_store_work_item_table(old)
        with old.connect() as c:
            row=c.execute(text('SELECT work_date, shift_type, is_deleted, status FROM dailystoreworkitem')).one()
            self.assertEqual(tuple(row),('2025-06-10','',0,'completed'))
        old.dispose()

if __name__=='__main__':unittest.main()
