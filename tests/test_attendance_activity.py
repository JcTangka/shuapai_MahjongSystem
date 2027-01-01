"""Activity regression tests. All writes use an isolated temporary database."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlmodel import SQLModel, Session, create_engine, select
from starlette.requests import Request

import main
from attendance_activity import attendance_rows, month_bounds, parse_rules
from database import Store, StoreAttendanceActivity, User, Customer, GameRecord
from datetime import date


class AttendanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine('sqlite:///' + str(Path(self.tmp.name) / 'test.db'))
        SQLModel.metadata.create_all(self.engine)
        self.admin = User(id=100, username='admin_test', hashed_password='unused', role='admin', display_name='管理员')
        self.staff = User(id=101, username='staff_test', hashed_password='unused', role='manager', display_name='店长')
        with Session(self.engine) as session:
            session.add_all([Store(name='甲店'), Store(name='乙店'), Customer(nickname='新昵称', wechat_id='wx_a')])
            for store, day, status, wx2 in [('甲店', date(2026,11,13), 'formed', 'wx_a'),
                                            ('甲店', date(2026,11,13), 'formed', 'wx_b'),
                                            ('甲店', date(2026,11,14), 'unformed', None),
                                            ('甲店', date(2026,12,1), 'formed', None),
                                            ('乙店', date(2026,11,13), 'formed', None)]:
                session.add(GameRecord(store_name=store, record_date=day, serial_number=1, start_time='13:00',
                                       stakes='2-32', game_type='换三', status=status,
                                       player_1='旧昵称', player_1_wechat='wx_a', player_2='乙用户', player_2_wechat=wx2))
            session.commit()

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def save(self, action, version=0, user=None, **kw):
        args = dict(store='甲店', month='2026-11', action=action, version=version,
                    counts=['2','5'], amounts=['10.50','30'], user=user or self.admin)
        args.update(kw)
        with Session(self.engine) as session:
            return asyncio.run(main.save_store_attendance(session=session, **args))

    def activity(self):
        with Session(self.engine) as session:
            return session.exec(select(StoreAttendanceActivity)).all()

    def test_month_and_money_validation(self):
        self.assertEqual(month_bounds('2026-12')[1], date(2027,1,1))
        self.assertEqual(parse_rules(['5','2'], ['30','10.50']), [{'count':2,'cents':1050},{'count':5,'cents':3000}])
        for counts, amounts in [([], []), (['0'], ['1']), (['2','2'], ['1','2']), (['1'], ['NaN']),
                                (['1'], ['Infinity']), (['1'], ['0.001']), (['1'], ['-1']), (['1'], [])]:
            with self.assertRaises(ValueError):
                parse_rules(counts, amounts)
        for month in ['2026-13', '2026-1', 'bad']:
            with self.assertRaises(ValueError):
                month_bounds(month)

    def test_visits_scope_dedup_search(self):
        with Session(self.engine) as session:
            rows = attendance_rows(session, '甲店', '2026-11')
            self.assertEqual([(r['wechat_id'], r['count']) for r in rows], [('wx_a',2), ('wx_b',1)])
            self.assertEqual(rows[0]['nickname'], '新昵称')
            self.assertEqual(rows[0]['visits'][0]['date'], '11.13')
            self.assertEqual(len(attendance_rows(session, '甲店','2026-11','新昵称')), 1)
            self.assertEqual(len(attendance_rows(session, '甲店','2026-11','WX_B')), 1)
            self.assertEqual(attendance_rows(session, '甲店','2026-11','没有'), [])

    def test_create_enable_disable_edit_and_stale_form(self):
        self.assertEqual(self.save('create').status_code, 303)
        self.assertFalse(self.activity()[0].enabled)
        self.save('create')
        self.assertEqual(len(self.activity()), 1)
        self.save('enable', 1)
        self.assertTrue(self.activity()[0].enabled)
        self.save('disable', 1)  # stale page cannot overwrite
        self.assertTrue(self.activity()[0].enabled)
        self.save('disable', 2)
        self.assertFalse(self.activity()[0].enabled)
        self.save('rules', 3, counts=['3'], amounts=['8.88'])
        self.assertEqual(json.loads(self.activity()[0].rules_json), [{'count':3,'cents':888}])
        self.save('create', month='2026-12')
        self.save('create', store='乙店')
        self.assertEqual(len(self.activity()), 3)

    def test_invalid_rule_does_not_write(self):
        self.save('create', amounts=['NaN','30'])
        self.assertEqual(self.activity(), [])

    def test_staff_without_duty_can_read_and_manage_all_active_stores(self):
        request = Request({'type':'http','method':'GET','path':'/store-attendance','query_string':b'', 'headers':[], 'app':main.app,'router':main.app.router})
        with patch.object(main, '_get_employee_duty_store_names_for_date', return_value=[]):
            for store in ['甲店', '乙店']:
                self.save('create', user=self.staff, store=store)
                self.save('enable', 1, user=self.staff, store=store)
                self.save('rules', 2, user=self.staff, store=store, counts=['3'], amounts=['8.88'])
                self.save('disable', 3, user=self.staff, store=store)
                with Session(self.engine) as session:
                    response = asyncio.run(main.store_attendance_page(request, store, '2026-11', '', session, self.staff))
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.context['store_options'], ['甲店', '乙店'])
            activities = self.activity()
            self.assertEqual(len(activities), 2)
            for activity in activities:
                self.assertFalse(activity.enabled)
                self.assertEqual(activity.updated_by, self.staff.display_name)
                self.assertEqual(json.loads(activity.rules_json), [{'count':3,'cents':888}])

    def test_unknown_store_is_still_rejected(self):
        with self.assertRaises(HTTPException) as exc:
            self.save('create', user=self.staff, store='不存在的店')
        self.assertEqual(exc.exception.status_code, 403)
        self.assertEqual(self.activity(), [])

    def test_anonymous_users_must_log_in(self):
        request = Request({'type':'http','method':'GET','path':'/store-attendance','query_string':b'', 'headers':[]})
        with Session(self.engine) as session:
            page = asyncio.run(main.store_attendance_page(request, '甲店', '2026-11', '', session, None))
            save = asyncio.run(main.save_store_attendance(store='甲店', month='2026-11', action='create', session=session, user=None))
        for response in [page, save]:
            self.assertEqual(response.status_code, 303)
            self.assertTrue(response.headers['location'].startswith('/login'))
        self.assertEqual(self.activity(), [])

    def test_render_progress_and_navigation(self):
        self.save('create')
        request = Request({'type':'http','method':'GET','scheme':'http','server':('testserver',80),
                           'path':'/store-attendance','query_string':b'', 'headers':[], 'app':main.app,'router':main.app.router})
        with Session(self.engine) as session:
            response = asyncio.run(main.store_attendance_page(request, '甲店', '2026-11', '', session, self.admin))
            html = response.body.decode()
        for text in ['门店工作管理', '当天门店工作内容', '到店打卡满勤活动', '新昵称', '已达标（还剩0次）',
                     '距离奖励 30.00 元还剩', '<strong>3</strong>', '11.13号 13:00 2-32 换三 甲店', '<details>']:
            self.assertIn(text, html)
        self.assertIn('storeWorkMenu', html)


if __name__ == '__main__':
    unittest.main()
