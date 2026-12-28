"""Complaint rules, migration and route regression tests; only temporary SQLite writes."""
import asyncio
import inspect
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.params import Form
from sqlalchemy import text
from sqlmodel import SQLModel, Session, create_engine, select
from starlette.requests import Request

import main
import complaint_rules as rules
from database import (BrandBlacklistEntry, ComplaintRulesActivation, Customer, CustomerComplaintRecord,
                      CustomerDebtEpisode, CustomerRestriction, GameParticipantNoteBalance, GameRecord,
                      Room, Store, StoreBalanceChangeRecord, User, migrate_complaint_rules)


class ComplaintRulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.engine=create_engine('sqlite:///'+str(Path(self.tmp.name)/'test.sqlite'),
                                  connect_args={'check_same_thread':False,'timeout':10})
        SQLModel.metadata.create_all(self.engine)
        self.now=datetime.now().replace(microsecond=0)
        with Session(self.engine) as s:
            s.add(ComplaintRulesActivation(activated_at=self.now-timedelta(days=90)))
            s.add(Store(name='A店',wechat_balance=100,alipay_balance=200))
            s.add(Store(name='B店',wechat_balance=10,alipay_balance=20))
            s.add(User(id=1,username='admin',display_name='管理员',hashed_password='unused',role='admin'))
            s.add(User(id=2,username='manager',display_name='店长甲',hashed_password='unused',role='operator'))
            for i,name in enumerate(('张三','李四','王五','赵六'),1):
                s.add(Customer(id=i,nickname=name,wechat_id=f'wx_test{i}'))
            s.add(Room(name='一号房',store_name='A店',room_price=0))
            s.add(GameRecord(id=1,store_name='A店',serial_number=1,record_date=self.now.date(),start_time='14:00',
                             stakes='10分',game_type='血战',status='formed',room_name='一号房',
                             player_1='张三',player_1_wechat='wx_test1',balance_accounting_initialized=True,
                             balance_accounted_store_name='A店'))
            s.commit()

    def tearDown(self):
        self.engine.dispose();self.tmp.cleanup()

    def rows(self,model):
        with Session(self.engine) as s:return s.exec(select(model)).all()

    def add(self,kind,subject=1,related=None,when=None,store='A店',evaluate=True):
        with Session(self.engine) as s:
            c=s.get(Customer,subject);other=s.get(Customer,related) if related else None
            when=when or self.now
            record=CustomerComplaintRecord(store_name=store,complained_customer_id=c.id,
                complained_nickname=c.nickname,complained_wechat_id=c.wechat_id,
                complainant_nickname='店长甲',complainant_wechat_id='',complainant_user_id=2,
                complaint_kind=kind,complaint_content=rules.RULE_BY_KEY[kind]['label'],complaint_date=when.date(),
                occurred_at=when,created_at=when,created_by='店长甲',
                related_customer_id=other.id if other else None,related_nickname=other.nickname if other else '',
                related_wechat_id=other.wechat_id if other else '')
            s.add(record);s.flush()
            if evaluate:rules.apply_complaint_rule(s,record,self.now)
            s.commit();return record.id

    def slot(self,i):
        return {'idx':i,'name':('张三','李四','王五','赵六')[i-1],'wechat':f'wx_test{i}'}

    def call(self,fn,actor=2,**overrides):
        sig=inspect.signature(fn)
        kwargs={name:p.default.default for name,p in sig.parameters.items() if isinstance(p.default,Form)}
        kwargs.update(overrides)
        with Session(self.engine) as s:
            kwargs.update(session=s,user=s.get(User,actor))
            if 'request' in sig.parameters:
                kwargs['request']=Request({'type':'http','method':'GET','path':'/customers','scheme':'http',
                    'server':('testserver',80),'query_string':b'', 'headers':[(b'x-requested-with',b'XMLHttpRequest')],
                    'app':main.app,'router':main.app.router})
            return asyncio.run(fn(**{k:v for k,v in kwargs.items() if k in sig.parameters}))

    def route_complaint(self,kind,**kw):
        values=dict(store='A店',complained_customer_id='1',complainant_user_id='2',
                    complaint_kind=kind,complaint_date=self.now.date().isoformat())
        values.update(kw);return self.call(main.add_customer_complaint_record,**values)

    def debt(self,start=None,game_id=1,slot=1,wx='wx_test1',store='A店'):
        with Session(self.engine) as s:
            e=CustomerDebtEpisode(game_id=game_id,slot=slot,customer_id=1,wechat_id=wx,nickname='张三',store_name=store,
                                  amount_cents=1950,started_at=start or self.now,started_by='店长甲')
            s.add(e);s.commit();return e.id

    def process(self,now):
        with Session(self.engine) as s:
            main._begin_immediate_write(s);rules.process_due_debts(s,now);s.commit()

    def test_brand_wide_week_rule_and_evidence(self):
        self.add('water',when=self.now-timedelta(days=2),store='A店')
        self.add('water',store='B店')
        row=self.rows(CustomerRestriction)[0]
        self.assertEqual(row.expires_at,self.now+timedelta(days=7))
        self.assertIn('A店',row.reason);self.assertIn('B店',row.reason);self.assertIn('店长甲',row.reason)
        self.assertEqual(len(json.loads(row.evidence_json)),2)
        self.assertIn('剩余7日',rules.remaining_label(row,self.now))

    def test_categories_do_not_mix_and_grouped_conduct_escalates(self):
        self.add('late');self.add('water');self.add('conduct')
        self.assertEqual(self.rows(CustomerRestriction),[])
        self.add('conduct')
        self.assertEqual(self.rows(CustomerRestriction)[0].complaint_kind,'conduct')

    def test_month_and_lifetime_take_priority(self):
        for i in range(4):self.add('water',when=self.now-timedelta(days=8+i),evaluate=False)
        self.add('water')
        self.assertEqual(self.rows(CustomerRestriction)[0].expires_at,rules.month_shift(self.now,1))
        for i in range(5):self.add('water',when=self.now-timedelta(days=50+i),evaluate=False)
        with Session(self.engine) as s:
            record=s.exec(select(CustomerComplaintRecord).order_by(CustomerComplaintRecord.id.desc())).first()
            rules.apply_complaint_rule(s,record,self.now);s.commit()
        self.assertIsNone(self.rows(CustomerRestriction)[-1].expires_at)

    def test_rolling_window_excludes_expired_evidence(self):
        self.add('late',when=self.now-timedelta(days=7),evaluate=False)
        self.add('late')
        self.assertEqual(self.rows(CustomerRestriction),[])

    def test_calendar_month_ends_and_year_boundary(self):
        self.assertEqual(rules.month_shift(datetime(2026,1,31,14),1),datetime(2026,2,28,14))
        self.assertEqual(rules.month_shift(datetime(2024,1,31),1),datetime(2024,2,29))
        self.assertEqual(rules.month_shift(datetime(2026,12,25),1),datetime(2027,1,25))

    def test_permanent_categories(self):
        for kind in ('cheating','abuse','epilepsy','rules','fee_default'):
            self.add(kind)
        rows=self.rows(CustomerRestriction)
        self.assertEqual(len(rows),5)
        self.assertTrue(all(r.expires_at is None for r in rows))

    def test_chips_and_early_end_thresholds(self):
        self.add('chips');self.add('chips');self.assertEqual(self.rows(CustomerRestriction),[])
        self.add('chips');self.assertIsNone(self.rows(CustomerRestriction)[0].expires_at)
        self.add('early_end',subject=2);self.add('early_end',subject=2)
        self.assertEqual(self.rows(CustomerRestriction)[-1].expires_at,rules.month_shift(self.now,1))

    def test_pair_only_same_pair_and_reversed_orientation(self):
        self.add('couple',subject=1,related=2)
        self.add('couple',subject=2,related=1)
        self.add('couple',subject=1,related=3)
        self.add('couple',subject=2,related=4)
        self.assertEqual(self.rows(CustomerRestriction),[])
        self.add('couple',subject=2,related=1)
        with Session(self.engine) as s:
            self.assertEqual(rules.restriction_conflicts(s,[self.slot(1)],self.now),[])
            self.assertEqual(rules.restriction_conflicts(s,[self.slot(1),self.slot(3)],self.now),[])
            self.assertEqual(len(rules.restriction_conflicts(s,[self.slot(1),self.slot(2)],self.now)),2)
            self.assertEqual(rules.blocked_wechats(s,['wx_test1'],self.now),{'wx_test2'})

    def test_expiry_release_and_no_reban_from_same_event(self):
        self.add('late');record_id=self.add('late')
        row=self.rows(CustomerRestriction)[0]
        with Session(self.engine) as s:
            with self.assertRaises(PermissionError):rules.release_restriction(s,row.id,s.get(User,2),self.now)
            rules.release_restriction(s,row.id,s.get(User,1),self.now)
            s.commit()
            rules.apply_complaint_rule(s,s.get(CustomerComplaintRecord,record_id),self.now)
            s.commit()
            self.assertEqual(rules.active_restrictions(s,self.now),[])
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),2)
        self.add('late')
        self.assertEqual(len(self.rows(CustomerRestriction)),2)
        self.process(self.now+timedelta(days=8))
        with Session(self.engine) as s:self.assertEqual(rules.active_restrictions(s,self.now+timedelta(days=8)),[])

    def test_exact_12_hours_and_once_per_debt(self):
        self.debt()
        self.process(self.now+timedelta(hours=12));self.assertEqual(self.rows(CustomerComplaintRecord),[])
        self.process(self.now+timedelta(hours=12,seconds=1));self.process(self.now+timedelta(hours=18))
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)
        self.assertEqual(self.rows(CustomerComplaintRecord)[0].complaint_kind,'fee_delay')

    def test_three_distinct_late_payments_restrict_three_days(self):
        for i in range(3):self.debt(start=self.now-timedelta(days=i+1),game_id=i+1)
        self.process(self.now)
        rows=self.rows(CustomerRestriction)
        self.assertEqual(len(rows),1)
        latest_due=self.now-timedelta(hours=12)
        self.assertEqual(rows[0].expires_at,latest_due+timedelta(days=3))
        self.process(self.now);self.assertEqual(len(self.rows(CustomerComplaintRecord)),3)

    def test_overdue_month_generates_permanent_once(self):
        start=datetime(2026,1,31,14)
        self.debt(start=start)
        self.process(datetime(2026,2,28,13,59,59))
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)
        self.process(datetime(2026,2,28,14));self.process(datetime(2026,3,2))
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),2)
        self.assertIsNone(self.rows(CustomerRestriction)[0].expires_at)

    def test_startup_catchup_preserves_event_time(self):
        for i in range(3):self.debt(start=self.now-timedelta(days=60+i),game_id=i+1)
        self.process(self.now)
        rows=self.rows(CustomerRestriction)
        short=[r for r in rows if r.complaint_kind=='fee_delay']
        self.assertTrue(short and not short[0].is_active)
        self.assertEqual(len([r for r in rows if r.complaint_kind=='fee_default' and r.is_active]),3)

    def test_existing_debt_excluded_new_debt_clock_not_reset(self):
        with Session(self.engine) as s:
            game=s.get(GameRecord,1);player={'nickname':'张三','wechat_id':'wx_test1'}
            rules.sync_debt_episode(s,game,1,player,{'debt':1950},{'debt':2000},'店长甲',self.now)
            s.commit();self.assertEqual(self.rows(CustomerDebtEpisode),[])
            rules.sync_debt_episode(s,game,1,player,{}, {'debt':1950},'店长甲',self.now)
            rules.sync_debt_episode(s,game,1,player,{'debt':1950},{'debt':1000},'店长甲',self.now+timedelta(hours=10))
            s.commit()
        episode=self.rows(CustomerDebtEpisode)[0]
        self.assertEqual(episode.started_at,self.now);self.assertEqual(episode.amount_cents,1000)

    def test_payment_before_background_scan_keeps_late_event(self):
        self.debt()
        with Session(self.engine) as s:
            rules.sync_debt_episode(s,s.get(GameRecord,1),1,{'nickname':'张三','wechat_id':'wx_test1'},
                                   {'debt':1950},{},'店长甲',self.now+timedelta(hours=13))
            s.commit()
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)
        self.assertIsNotNone(self.rows(CustomerDebtEpisode)[0].settled_at)
        self.process(rules.month_shift(self.now,2))
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)

    def test_manager_search_and_manager_complaint_without_wechat(self):
        result=self.call(main.search_complaint_people,keyword='店长',include_managers=True)
        self.assertTrue(any(r['kind']=='manager' and r['id']==2 for r in result))
        self.route_complaint('water',store='B店')
        record=self.rows(CustomerComplaintRecord)[0]
        self.assertEqual(record.complainant_user_id,2);self.assertEqual(record.complainant_wechat_id,'')
        self.assertEqual(record.store_name,'B店')

    def test_custom_does_not_restrict_and_automatic_cannot_be_forged(self):
        self.route_complaint('custom',complaint_content='自定义说明')
        self.assertEqual(self.rows(CustomerRestriction),[])
        self.route_complaint('fee_default')
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)

    def test_protected_complaint_cannot_be_deleted_by_operator(self):
        self.add('water');record_id=self.add('water')
        with self.assertRaises(HTTPException) as caught:self.call(main.delete_customer_complaint_record,record_id=record_id,store='A店')
        self.assertEqual(caught.exception.status_code,403)
        self.call(main.delete_customer_complaint_record,actor=1,record_id=record_id,store='A店')
        self.assertIsNotNone(self.rows(CustomerComplaintRecord)[-1].voided_at)
        self.assertTrue(self.rows(CustomerRestriction)[0].is_active)

    def test_release_api_is_admin_only_and_keeps_manual_blacklist(self):
        self.add('abuse')
        row=self.rows(CustomerRestriction)[0]
        with Session(self.engine) as s:
            s.add(BrandBlacklistEntry(nickname='张三',wechat_id='wx_test1',reason='人工原因',created_by_user_id=1,created_by_name='管理员'));s.commit()
        with self.assertRaises(HTTPException):self.call(main.release_complaint_restriction,restriction_id=row.id)
        self.call(main.release_complaint_restriction,actor=1,restriction_id=row.id)
        self.assertFalse(self.rows(CustomerRestriction)[0].is_active)
        self.assertTrue(self.rows(BrandBlacklistEntry)[0].is_active)

    def test_preflight_and_backend_show_remaining_days(self):
        self.add('water');self.add('water')
        response=self.call(main.validate_unformed_game_players,player_1='张三',player_1_wechat='wx_test1')
        data=json.loads(response.body)
        self.assertFalse(data['ok']);self.assertIn('剩余',data['message'])
        with Session(self.engine) as s:
            ok,msg=main._check_brand_blacklist_for_slots(s,[self.slot(1)])
            self.assertFalse(ok);self.assertIn('日解封',msg)

    def test_blocked_customer_can_settle_existing_debt(self):
        # Enter debt through the actual formed-edit route, then age that new episode.
        args=dict(game_id=1,store_name='A店',start_time_full=f'{self.now.date()}T14:00',
                  stakes_select='10分',game_type='血战',room_name='一号房',player_1='张三',player_1_wechat='wx_test1')
        result=self.call(main.update_formed_game,player_1_note='欠19.5包间费',**args)
        self.assertEqual(result.status_code,200,result.body)
        with Session(self.engine) as s:
            episode=s.exec(select(CustomerDebtEpisode)).one()
            episode.started_at=rules.month_shift(self.now,-1)-timedelta(days=1)
            s.add(episode);s.commit()
        self.process(self.now)
        result=self.call(main.update_formed_game,player_1_note='',**args)
        self.assertEqual(result.status_code,200,result.body)
        with Session(self.engine) as s:
            self.assertEqual(s.exec(select(Store).where(Store.name=='A店')).one().wechat_balance,119.5)
        self.assertTrue(any(r.is_active and r.complaint_kind=='fee_default' for r in self.rows(CustomerRestriction)))
        self.assertEqual(len(self.rows(StoreBalanceChangeRecord)),1)

    def test_existing_table_exception_cannot_move_time_or_add_players(self):
        self.add('abuse')
        args=dict(game_id=1,store_name='A店',start_time_full=f'{self.now.date()}T14:00',
                  stakes_select='10分',game_type='血战',room_name='一号房',player_1='张三',player_1_wechat='wx_test1')
        for change in ({'start_time_full':f'{self.now.date()}T15:00'},
                       {'order_start_time_full':f'{self.now.date()}T16:00'},
                       {'player_2':'李四','player_2_wechat':'wx_test2'}):
            result=self.call(main.update_formed_game,**{**args,**change})
            self.assertEqual(result.status_code,400)
            self.assertIn('永久限制',result.body.decode())
        response=self.call(main.validate_unformed_game_players,game_id=1,player_1='张三',player_1_wechat='wx_test1')
        self.assertTrue(json.loads(response.body)['ok'])

    def test_customer_wechat_change_preserves_counts_and_restrictions(self):
        self.add('water')
        self.call(main.update_customer,customer_id=1,nickname='张三新昵称',wechat_id='wx_changed',gender='未知',store_name='A店')
        self.add('water')
        with Session(self.engine) as s:
            rows=s.exec(select(CustomerRestriction)).all()
            self.assertEqual(len(rows),1)
            self.assertEqual(len(json.loads(rows[0].evidence_json)),2)
            self.assertTrue(rules.restriction_conflicts(s,[{'idx':1,'name':'张三新昵称','wechat':'WX_CHANGED'}]))
        self.call(main.update_customer,customer_id=1,nickname='张三新昵称',wechat_id='wx_changed_again',gender='未知',store_name='A店')
        with Session(self.engine) as s:
            self.assertTrue(rules.restriction_conflicts(s,[{'idx':1,'wechat':'wx_changed_again'}]))
            self.assertIn('wx_changed_again',rules.blocked_wechats(s))

    def test_pair_identity_survives_wechat_change_and_customer_merge(self):
        self.add('couple',subject=1,related=2)
        self.add('couple',subject=2,related=1)
        with Session(self.engine) as s:
            c=s.get(Customer,1);c.wechat_id='wx_newname';s.add(c);s.commit()
        self.add('couple',subject=1,related=2)
        with Session(self.engine) as s:
            self.assertEqual(len(rules.restriction_conflicts(s,[{'idx':1,'wechat':'wx_newname'},self.slot(2)])),2)
            rules.merge_customer_identity(s,1,3)
            s.commit()
            self.assertEqual(len(rules.restriction_conflicts(s,[self.slot(3),self.slot(2)])),2)
            self.assertEqual(s.exec(select(CustomerComplaintRecord).where(CustomerComplaintRecord.complained_customer_id==1)).all(),[])

    def test_old_schema_upgrade_then_cleanup_is_usable(self):
        with self.engine.begin() as c:
            c.execute(text('DELETE FROM complaintrulesactivation'))
            c.execute(text('DROP TABLE customercomplaintrecord'))
            c.execute(text("CREATE TABLE customercomplaintrecord (id INTEGER PRIMARY KEY, store_name TEXT NOT NULL, complained_customer_id INTEGER, complained_nickname TEXT NOT NULL, complained_wechat_id TEXT NOT NULL, complainant_customer_id INTEGER, complainant_nickname TEXT NOT NULL, complainant_wechat_id TEXT NOT NULL, complaint_content TEXT NOT NULL, complaint_date DATE NOT NULL, source_game_id INTEGER, created_at DATETIME NOT NULL, created_by TEXT)"))
            c.execute(text("INSERT INTO customercomplaintrecord (store_name,complained_nickname,complained_wechat_id,complainant_nickname,complainant_wechat_id,complaint_content,complaint_date,created_at) VALUES ('A店','张三','wx_test1','店长甲','','旧记录','2026-01-01','2026-01-01 14:00:00')"))
        SQLModel.metadata.create_all(self.engine)
        migrate_complaint_rules(self.engine,Path(self.tmp.name)/'old-schema-backup')
        self.assertEqual(self.rows(ComplaintRulesActivation)[0].removed_legacy_count,1)
        self.route_complaint('abuse')
        self.assertEqual(len(self.rows(CustomerRestriction)),1)
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)

    def test_global_list_and_blacklist_render_valid_javascript(self):
        self.route_complaint('water',store='A店');self.route_complaint('water',store='B店')
        for actor in (1,2):
            for fn,kwargs in [(main.read_customers,{'store':'A店','tab':'customer_complaints'}),
                              (main.brand_blacklist_page,{'status_filter':'all'})]:
                response=self.call(fn,actor=actor,**kwargs)
                self.assertEqual(response.status_code,200)
                html=response.body.decode()
                if fn==main.read_customers:
                    self.assertIn('全品牌投诉记录数',html);self.assertIn('B店',html)
                    self.assertIn('complaintRuleDialog',html)
                else:self.assertIn('auto-',html);self.assertIn('日解封',html)
                if shutil.which('node'):
                    for script in re.findall(r'<script[^>]*>(.*?)</script>',html,re.S):
                        result=subprocess.run(['node','--check','-'],input=script,text=True,capture_output=True,encoding='utf-8')
                        self.assertEqual(result.returncode,0,result.stderr)

    def test_backup_migration_runs_once_and_preserves_manual_records(self):
        self.add('custom')
        with self.engine.begin() as c:c.execute(text('DELETE FROM complaintrulesactivation'))
        with Session(self.engine) as s:
            s.add(BrandBlacklistEntry(nickname='李四',wechat_id='wx_test2',reason='人工拉黑',created_by_user_id=1,created_by_name='管理员'));s.commit()
        migrate_complaint_rules(self.engine,Path(self.tmp.name)/'backups')
        marker=self.rows(ComplaintRulesActivation)[0]
        self.assertEqual(marker.removed_legacy_count,1)
        data=json.loads(Path(marker.backup_path).read_text(encoding='utf-8'))
        self.assertEqual(data['count'],1);self.assertEqual(len(self.rows(CustomerComplaintRecord)),0)
        self.assertEqual(len(self.rows(BrandBlacklistEntry)),1)
        self.add('custom');migrate_complaint_rules(self.engine,Path(self.tmp.name)/'backups')
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)

    def test_backup_failure_never_deletes_old_complaints(self):
        self.add('custom')
        with self.engine.begin() as c:c.execute(text('DELETE FROM complaintrulesactivation'))
        bad=Path(self.tmp.name)/'not-a-directory';bad.write_text('x')
        with self.assertRaises(OSError):migrate_complaint_rules(self.engine,bad)
        self.assertEqual(len(self.rows(CustomerComplaintRecord)),1)
        self.assertEqual(self.rows(ComplaintRulesActivation),[])


if __name__=='__main__':unittest.main()
