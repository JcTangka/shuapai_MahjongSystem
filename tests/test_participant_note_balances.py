"""Run: shuapai/Scripts/python.exe -m unittest discover -s tests -v.

All writes use a temporary SQLite database; the application startup hook is never run.
"""
import asyncio
import inspect
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from fastapi.params import Form
from sqlmodel import Session, SQLModel, create_engine, select
from starlette.requests import Request

import main
from database import (Customer, GameRecord, GameParticipantNoteBalance, Room, Store,
                      StoreBalanceChangeRecord, User)


class ParticipantNoteBalanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            'sqlite:///' + str(Path(self.tmp.name) / 'test.sqlite'),
            connect_args={'check_same_thread': False, 'timeout': 10},
        )
        SQLModel.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            store = Store(name='测试店', wechat_balance=100, alipay_balance=200)
            session.add(store)
            session.add(Store(name='另一店', wechat_balance=10, alipay_balance=20))
            session.add(Customer(nickname='张三', wechat_id='wx_test1'))
            session.add(User(username='tester', hashed_password='unused', display_name='测试店长', role='admin'))
            session.flush()
            session.add(Room(name='一号房', store_id=store.id, store_name=store.name, room_price=0))
            game = GameRecord(store_name=store.name, serial_number=1, record_date=date(2026,12,24),
                              start_time='14:00', stakes='10分', game_type='血战', status='formed',
                              room_name='一号房', player_1='张三', player_1_wechat='wx_test1',
                              balance_accounting_initialized=True, balance_accounted_store_name=store.name)
            session.add(game)
            session.commit()
            self.game_id = game.id

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def edit(self, note, **fields):
        with Session(self.engine) as session:
            main._begin_immediate_write(session)
            game = session.get(GameRecord, self.game_id)
            old = main._game_participant_balance_snapshot(game)
            game.player_1_note = note
            for key, value in fields.items():
                setattr(game, key, value)
            main._sync_participant_note_balances(session, game, old, operator_name='测试店长')
            session.add(game)
            session.commit()

    def balance(self, store='测试店'):
        with Session(self.engine) as session:
            row = session.exec(select(Store).where(Store.name == store)).one()
            return row.wechat_balance, row.alipay_balance

    def records(self):
        with Session(self.engine) as session:
            return session.exec(select(StoreBalanceChangeRecord).order_by(StoreBalanceChangeRecord.id)).all()

    def legacy(self, note):
        with Session(self.engine) as session:
            game = session.get(GameRecord, self.game_id)
            game.player_1_note = note
            session.add(game)
            session.commit()

    def call_route(self, fn, note='', **overrides):
        kwargs = {name: arg.default.default for name, arg in inspect.signature(fn).parameters.items()
                  if isinstance(arg.default, Form)}
        kwargs.update(game_id=self.game_id, store_name='测试店', start_time_full='2026-12-24T14:00',
                      stakes_select='10分', game_type='血战', room_name='一号房',
                      player_1='张三', player_1_wechat='wx_test1', player_1_note=note)
        kwargs.update(overrides)
        with Session(self.engine) as session:
            kwargs.update(session=session, user=session.exec(select(User)).one())
            if 'request' in inspect.signature(fn).parameters:
                kwargs['request'] = Request({'type':'http', 'method':'POST', 'path':'/',
                                             'headers':[(b'x-requested-with', b'XMLHttpRequest')]})
            kwargs = {k:v for k,v in kwargs.items() if k in inspect.signature(fn).parameters}
            return asyncio.run(fn(**kwargs))

    def test_deposit_difference_switch_and_clear(self):
        self.edit('支付宝押金余额300')
        self.assertEqual(self.balance(), (100, 500))
        self.edit('支付宝押金余额300')
        self.assertEqual(len(self.records()), 1)
        self.edit('支付宝押金余额200')
        self.assertEqual(self.balance(), (100, 400))
        self.edit('微信押金余额200')
        self.assertEqual(self.balance(), (300, 200))
        self.edit('普通备注')
        self.assertEqual(self.balance(), (100, 200))
        self.assertEqual(len(self.records()), 5)

    def test_debt_settles_once_and_has_exact_remark(self):
        self.edit('欠19.5包间费')
        self.assertEqual(self.balance(), (100, 200))
        self.assertEqual(self.records(), [])
        self.edit('欠19.5包间费，晚到')
        self.edit('晚到')
        self.edit('晚到')
        self.assertEqual(self.balance(), (119.5, 200))
        self.assertEqual(len(self.records()), 1)
        record = self.records()[0]
        self.assertEqual(record.remark, '张三参与人已结清19.5元欠款')
        self.assertEqual((record.wechat_balance_before, record.wechat_balance_after), (100,119.5))
        self.assertEqual(record.operator_name, '测试店长')

    def test_debt_amount_edit_is_not_partial_collection(self):
        self.edit('欠19.5包间费')
        self.edit('欠9.25包间费')
        self.assertEqual(self.balance(), (100,200))
        self.edit('')
        self.assertEqual(self.balance(), (109.25,200))

    def test_legacy_notes_are_not_backfilled_or_settled(self):
        self.legacy('支付宝押金余额300 / 欠19.5包间费')
        self.edit('支付宝押金余额300 / 欠19.5包间费，晚到')
        self.edit('')
        self.assertEqual(self.balance(), (100,200))
        self.assertEqual(self.records(), [])
        self.edit('支付宝押金余额300 / 欠19.5包间费')
        self.edit('')
        self.assertEqual(self.balance(), (119.5,200))
        self.assertEqual(len(self.records()), 3)

    def test_legacy_deposit_only_new_increase_is_accounted(self):
        self.legacy('支付宝押金余额300')
        self.edit('支付宝押金余额400')
        self.assertEqual(self.balance(), (100,300))
        self.edit('支付宝押金余额200')
        self.assertEqual(self.balance(), (100,200))
        self.edit('')
        self.assertEqual(self.balance(), (100,200))

    def test_multi_clause_and_exact_cents(self):
        self.edit('晚到；微信押金余额0.01 / 支付宝押金余额25.25 / 欠9.99包间费')
        self.assertEqual(self.balance(), (100.01,225.25))
        self.edit('晚到')
        self.assertEqual(self.balance(), (109.99,200))
        self.assertEqual(len(self.records()), 5)

    def test_malformed_financial_note_is_rejected_without_settling(self):
        self.edit('欠19.5包间费')
        for note in ('微信押金余额-300', '微信押金余额3.141', '微信押金余额1e3',
                     '微信押金余额3000.123', '微信押金余额1,000', '微信押金余额0',
                     '支付宝押金余额xxx', '欠19.555包间费', '欠-19.5包间费',
                     '欠1,000包间费', '欠1，000包间费', '微信押金余额300．50',
                     '微信押金余额30 微信押金余额40'):
            with self.subTest(note=note), self.assertRaises(ValueError):
                self.edit(note)
        self.assertEqual(self.balance(), (100,200))
        self.assertEqual(self.records(), [])
        self.edit('')
        self.assertEqual(self.balance(), (119.5,200))

    def test_identity_replacement_is_not_a_settlement(self):
        self.edit('欠19.5包间费')
        self.edit('', player_1='李四', player_1_wechat='wx_test2')
        self.assertEqual(self.balance(), (100,200))
        self.assertEqual(self.records(), [])

    def test_move_store_transfers_only_tracked_deposit(self):
        self.edit('微信押金余额30 / 欠19.5包间费')
        self.edit('微信押金余额30 / 欠19.5包间费', store_name='另一店')
        self.assertEqual(self.balance(), (100,200))
        self.assertEqual(self.balance('另一店'), (40,20))
        self.edit('')
        self.assertEqual(self.balance('另一店'), (29.5,20))

    def test_full_transaction_rollback(self):
        with Session(self.engine) as session:
            main._begin_immediate_write(session)
            game = session.get(GameRecord, self.game_id)
            old = main._game_participant_balance_snapshot(game)
            game.player_1_note = '微信押金余额300'
            main._sync_participant_note_balances(session, game, old, operator_name='测试店长')
            session.rollback()
        self.assertEqual(self.balance(), (100,200))
        self.assertEqual(self.records(), [])
        with Session(self.engine) as session:
            self.assertIsNone(session.get(GameParticipantNoteBalance, (self.game_id,1)))
            self.assertIsNone(session.get(GameRecord, self.game_id).player_1_note)

    def test_concurrent_identical_saves_credit_once(self):
        barrier = threading.Barrier(2)
        def save():
            barrier.wait(timeout=10)
            self.edit('微信押金余额300')
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(save) for _ in range(2)]
            for task in tasks:
                task.result(timeout=15)
        self.assertEqual(self.balance(), (400,200))
        self.assertEqual(len(self.records()), 1)

    def test_normal_edit_route_and_validation_rollback(self):
        response = self.call_route(main.update_formed_game, '支付宝押金余额300')
        self.assertEqual(response.status_code, 200, response.body)
        self.assertEqual(self.balance(), (100,500))
        response = self.call_route(main.update_formed_game, '微信押金余额3.141')
        self.assertEqual(response.status_code, 400, response.body)
        self.assertEqual(self.balance(), (100,500))
        response = self.call_route(main.update_formed_game, '')
        self.assertEqual(response.status_code, 200, response.body)
        self.assertEqual(self.balance(), (100,200))

    def test_overflow_edit_route(self):
        with Session(self.engine) as session:
            game = session.get(GameRecord,self.game_id)
            game.record_source='overflow'
            session.add(game)
            session.commit()
        response = self.call_route(main.update_overflow_game, '欠19.5包间费',
                                   external_store_name='外部店', tags='测试预订')
        self.assertIn(response.status_code, (200,303), response.body)
        response = self.call_route(main.update_overflow_game, '',
                                   external_store_name='外部店', tags='测试预订')
        self.assertEqual(self.balance(), (119.5,200), response.body)

    def test_legacy_edit_route_cannot_bypass_note_accounting(self):
        response = self.call_route(main.update_game, '微信押金余额300')
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.balance(), (400,200))
        self.call_route(main.update_game, '')
        self.assertEqual(self.balance(), (100,200))

    def test_overflow_creation_and_invalid_note_roll_back_entire_order(self):
        response = self.call_route(main.add_overflow_game, '微信押金余额30 / 欠19.5包间费',
                                   external_store_name='外部店', room_fee=10)
        self.assertEqual(response.status_code,303, response.body)
        # Reservation expense -10 and deposit +30 are separate records.
        self.assertEqual(self.balance(), (120,200))
        with Session(self.engine) as session:
            games = session.exec(select(GameRecord).where(GameRecord.record_source=='overflow')).all()
            self.assertEqual(len(games),1)
            added_id = games[0].id
        response = self.call_route(main.update_overflow_game, '', game_id=added_id,
                                   external_store_name='外部店', room_fee=10)
        self.assertEqual(self.balance(), (109.5,200), response.body)
        count = len(self.records())
        response = self.call_route(main.add_overflow_game, '支付宝押金余额xxx',
                                   external_store_name='外部店', room_fee=20)
        self.assertEqual(response.status_code,400, response.body)
        self.assertEqual(self.balance(), (109.5,200))
        self.assertEqual(len(self.records()),count)
        with Session(self.engine) as session:
            games = session.exec(select(GameRecord)).all()
            self.assertEqual(len(games),2)

    def test_concurrent_debt_clear_collects_once(self):
        self.edit('欠19.5包间费')
        barrier = threading.Barrier(2)
        def clear():
            barrier.wait(timeout=10)
            self.edit('')
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(clear) for _ in range(2)]
            for future in futures:
                future.result(timeout=15)
        self.assertEqual(self.balance(), (119.5,200))
        self.assertEqual(len(self.records()),1)

    def test_large_amount_is_not_truncated_in_audit_remark(self):
        self.edit('欠1234567.89包间费')
        self.edit('')
        self.assertEqual(self.records()[0].remark, '张三参与人已结清1234567.89元欠款')

    def test_formed_page_renders_note_hints_and_valid_javascript(self):
        with Session(self.engine) as session:
            user = session.exec(select(User)).one()
            request = Request({'type':'http', 'method':'GET', 'path':'/formed-games',
                               'scheme':'http', 'server':('testserver',80), 'query_string':b'',
                               'headers':[], 'app':main.app, 'router':main.app.router})
            for source in ('normal','overflow','self_arrival'):
                response = asyncio.run(main.formed_games(request=request, store='测试店',
                                       source_filter=source, session=session, user=user))
                self.assertEqual(response.status_code,200)
                html = response.body.decode('utf-8')
                self.assertEqual(html.count('participant-balance-note-hint'),3)
                for hint in ('支付宝押金余额xxx','微信押金余额xxx','欠xxx包间费'):
                    self.assertIn(hint,html)
                if shutil.which('node'):
                    for script in re.findall(r'<script[^>]*>(.*?)</script>',html,re.S):
                        checked = subprocess.run(['node','--check','-'],input=script,
                                                 text=True,capture_output=True,encoding='utf-8')
                        self.assertEqual(checked.returncode,0,checked.stderr)

    def test_unformed_and_self_arrival_are_outside_scope(self):
        self.edit('微信押金余额300', status='unformed')
        self.assertEqual(self.balance(), (100,200))
        self.edit('微信押金余额400', status='formed', record_source='self_arrival')
        self.assertEqual(self.balance(), (100,200))


if __name__ == '__main__':
    unittest.main()
