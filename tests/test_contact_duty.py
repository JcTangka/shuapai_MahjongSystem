"""Contact eligibility and duty checks; all database writes use in-memory SQLite."""
import asyncio
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from sqlmodel import SQLModel, Session, create_engine
from starlette.requests import Request
import main
from database import (GameRecord, EmployeeDutySession, StoreWechatRestrictionEvent,
                      Customer, CustomerStoreLink, ContactCustomerFollowup,
                      CancelledGameContactSnapshot, Store, User)


class ContactDutyTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(self.engine)
        self.s = Session(self.engine)
        self.now = datetime.now().replace(hour=20, minute=0, second=0, microsecond=0)
        self.s.add(Store(name='A店'))
        self.user = User(id=1, username='manager', display_name='甲', hashed_password='unused', role='operator')
        self.s.add(self.user)
        self.game = GameRecord(store_name='A店', serial_number=1, record_date=self.now.date(),
            start_time='12:00', stakes='10分', game_type='血战', status='formed',
            who_did='甲', player_1='顾客甲', player_1_wechat='wx_contact1')
        self.event = StoreWechatRestrictionEvent(store_name='A店',
            started_at=self.now.replace(hour=0), expected_recovery_at=self.now,
            created_by_name='甲', created_at=self.now.replace(hour=0))
        self.s.add(self.game); self.s.add(self.event); self.s.commit()

    def tearDown(self):
        self.s.close(); self.engine.dispose()

    def duty(self, name='甲'):
        return EmployeeDutySession(user_id=1, employee_name=name, action_type='store_duty',
            store_names_json='["A店"]', started_at=self.now.replace(hour=8))

    def check(self, name='甲', **kwargs):
        return main._run_store_duty_contact_customer_self_check(self.s, self.duty(name), self.now, **kwargs)['blocking_messages']

    def close_event(self):
        self.event.closed_at=self.now.replace(hour=18)
        self.s.add(self.event); self.s.commit()

    def page(self):
        request=Request({'type':'http','method':'GET','path':'/customers','headers':[],
            'query_string':b'', 'app':main.app, 'router':main.app.router})
        with patch.object(main.templates, 'TemplateResponse', side_effect=lambda template, context: context):
            return asyncio.run(main.read_customers(request=request, store='A店', tab='contact_customers',
                session=self.s, user=self.user))['contact_customer_list']

    def test_active_then_closed_then_invited(self):
        self.assertEqual(self.check(), [])
        self.close_event()
        self.assertTrue(self.check())
        self.assertTrue(self.check(recovered_only=True))
        self.s.add(ContactCustomerFollowup(wechat_id='wx_contact1', in_group_chat=True, remark='已处理'))
        self.s.commit()
        self.assertTrue(self.check())  # A global checkbox must not replace this store's invite.
        c=Customer(nickname='顾客甲', wechat_id='wx_contact1')
        self.s.add(c); self.s.flush()
        self.s.add(CustomerStoreLink(customer_id=c.id, store_name='A店', in_group_chat=True))
        self.s.commit()
        self.assertEqual(self.check(), [])

    def test_pending_invitation_matches_wechat_case_insensitively(self):
        self.game.player_1_wechat = 'keepintouchMgal'
        self.s.add(self.game)
        customer = Customer(nickname='顾客甲', wechat_id='keepintouchMgAl')
        self.s.add(customer)
        self.s.flush()
        link = CustomerStoreLink(customer_id=customer.id, store_name='A店', in_group_chat=False)
        self.s.add(link)
        self.s.add(ContactCustomerFollowup(wechat_id='keepintouchMgal', in_group_chat=True))
        self.s.commit()
        self.close_event()
        self.assertTrue(self.page()[0]['restriction_pending'])
        self.assertTrue(self.check())

        # 其他门店已邀请不能解除当前门店的待补拉状态。
        self.s.add(CustomerStoreLink(customer_id=customer.id, store_name='B店', in_group_chat=True))
        self.s.commit()
        self.assertTrue(self.page()[0]['restriction_pending'])

        link.in_group_chat = True
        self.s.add(link)
        self.s.commit()
        row = self.page()[0]
        self.assertFalse(row['restriction_pending'])
        self.assertEqual(row['restriction_remark'], '')
        self.assertTrue(row['in_group_chat'])
        self.assertEqual(self.check(), [])

    def test_unrelated_manager_never_notified_or_blocked(self):
        for closed in (False, True):
            if closed: self.close_event()
            self.assertEqual(self.check('乙'), [])
            self.assertEqual(main._build_store_wechat_restriction_duty_notice(self.s,self.duty('乙'),self.now),'')
            self.assertEqual(main._build_recovered_store_wechat_pending_notice(
                self.s,['A店'],self.now,employee_name='乙'),'')
        self.assertIn('1',main._build_store_wechat_restriction_duty_notice(self.s,self.duty(),self.now))

    def test_older_recovered_backlog_still_blocks(self):
        self.game.record_date -= timedelta(days=2)
        self.event.started_at -= timedelta(days=2)
        self.s.add(self.game); self.s.add(self.event); self.s.commit()
        self.close_event()
        self.assertTrue(self.check())

    def test_unformed_and_cancelled_snapshot_excluded(self):
        self.game.status='unformed'; self.s.add(self.game)
        self.s.add(CancelledGameContactSnapshot(source_game_id=999,source_player_index=1,
            employee_name='甲',store_name='A店',nickname='已撤销',wechat_id='wx_cancelled',
            reservation_time=self.now.replace(hour=12)))
        self.s.commit(); self.close_event()
        self.assertEqual(self.check(),[])
        self.assertEqual(self.page(),[])

    def test_formation_and_participant_edits_update_page_and_checks(self):
        self.game.status='unformed'; self.s.add(self.game); self.s.commit()
        self.close_event()
        self.assertEqual(self.page(),[])
        self.game.status='formed'; self.s.add(self.game); self.s.commit()
        self.assertEqual([x['wechat_id'] for x in self.page()],['wx_contact1'])
        self.game.player_1='新顾客'; self.game.player_1_wechat='wx_replaced'
        self.s.add(self.game); self.s.commit()
        self.assertEqual([x['wechat_id'] for x in self.page()],['wx_replaced'])
        self.assertIn('wx_replaced','\n'.join(self.check()))
        self.assertNotIn('wx_contact1','\n'.join(self.check()))
        self.game.player_1=None; self.game.player_1_wechat=None
        self.s.add(self.game); self.s.commit()
        self.assertEqual(self.page(),[])
        self.assertEqual(self.check(),[])

    def test_self_arrival_excluded(self):
        self.game.record_source=main.FORMED_SOURCE_SELF_ARRIVAL
        self.s.add(self.game); self.s.commit(); self.close_event()
        self.assertEqual(self.check(),[])
        self.assertEqual(self.page(),[])


if __name__ == '__main__':
    unittest.main()
