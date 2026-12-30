"""Collaboration regression tests; no production DB or application startup is used."""
import asyncio
import json
import re
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit, quote
from sqlmodel import SQLModel, Session, create_engine, select

import main
from database import (User, Store, Room, InformationSyncPost, InformationSyncReceipt,
                      LostPropertyRecord, LostPropertyStatusLog, get_session)


class Cookies(dict):
    def set(self, name, value):
        self[name] = value


class LocalASGIClient:
    """Exercise the full HTTP stack without lifespan or optional HTTP client packages."""
    def __init__(self, app, **kwargs):
        self.app = app
        self.cookies = Cookies()

    def close(self):
        pass

    def get(self, url):
        return self.request('GET', url)

    def post(self, url, data=None):
        return self.request('POST', url, data)

    def request(self, method, url, data=None):
        async def run():
            parts = urlsplit(url)
            body = urlencode(data or {}).encode()
            headers = [(b'host', b'testserver'), (b'content-type', b'application/x-www-form-urlencoded'),
                       (b'cookie', '; '.join(f'{k}={v}' for k,v in self.cookies.items()).encode())]
            scope = dict(type='http', asgi={'version':'3.0','spec_version':'2.4'}, http_version='1.1',
                         method=method, scheme='http', path=parts.path, raw_path=parts.path.encode(),
                         query_string=quote(parts.query, safe='=&%').encode(), root_path='', headers=headers,
                         server=('testserver',80), client=('testclient',1234))
            finished = asyncio.Event()
            received = False
            messages = []
            async def receive():
                nonlocal received
                if not received:
                    received = True
                    return {'type':'http.request','body':body,'more_body':False}
                await finished.wait()
                return {'type':'http.disconnect'}
            async def send(message):
                messages.append(message)
                if message['type'] == 'http.response.body' and not message.get('more_body'):
                    finished.set()
            await self.app(scope, receive, send)
            start = next(m for m in messages if m['type'] == 'http.response.start')
            payload = b''.join(m.get('body',b'') for m in messages if m['type'] == 'http.response.body')
            return SimpleNamespace(status_code=start['status'], headers={k.decode():v.decode() for k,v in start['headers']}, text=payload.decode())
        return asyncio.run(run())


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine('sqlite:///' + str(Path(self.tmp.name) / 'test.db'), connect_args={'check_same_thread': False})
        SQLModel.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add_all([
                User(id=1, username='admin', hashed_password='unused', display_name='管理员', role='admin'),
                User(id=2, username='a', hashed_password='unused', display_name='店长甲', role='operator'),
                User(id=3, username='b', hashed_password='unused', display_name='店长乙', role='operator'),
                User(id=4, username='disabled', hashed_password='unused', display_name='停用', role='operator', is_active=False),
                Store(id=1, name='甲店'), Store(id=2, name='乙店'),
                Room(name='一号房', store_id=1, store_name='甲店', room_price=0),
            ])
            session.commit()
        def session_override():
            with Session(self.engine) as session:
                yield session
        main.app.dependency_overrides[get_session] = session_override
        self.engine_patch = patch.object(main, 'engine', self.engine)
        self.engine_patch.start()
        self.duty_patch = patch.object(main, '_build_employee_duty_status', return_value={'is_released': True})
        self.duty_patch.start()
        self.client = LocalASGIClient(main.app, follow_redirects=False)  # no lifespan/startup
        self.login(1)

    def tearDown(self):
        self.client.close()
        self.duty_patch.stop()
        self.engine_patch.stop()
        main.app.dependency_overrides.clear()
        self.engine.dispose()
        self.tmp.cleanup()

    def login(self, user_id):
        self.client.cookies.set('user_id', str(user_id))

    def publish(self, content='同步测试内容'):
        response = self.client.post('/information-sync/publish', data={'content': content})
        self.assertEqual(response.status_code, 303, response.text)
        return int(response.headers['location'].split('/')[-1])

    def test_recipients_offline_gate_and_ack(self):
        post_id = self.publish('<script>alert(1)</script>\n请阅读')
        with Session(self.engine) as session:
            self.assertEqual([r.user_id for r in session.exec(select(InformationSyncReceipt)).all()], [2,3])
        self.login(3)  # no online session existed at publication time
        response = self.client.get('/lost-property')
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers['location'], '/information-sync?required=1')
        self.assertEqual(self.client.post('/formed-games/store-balance/entry').status_code, 423)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge').status_code, 400)
        detail = self.client.get(f'/information-sync/{post_id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', detail.text)
        self.assertIn('我已阅读 / 我已知晓', detail.text)
        with Session(self.engine) as session:
            receipt = session.exec(select(InformationSyncReceipt).where(InformationSyncReceipt.user_id == 3)).one()
            self.assertIsNotNone(receipt.viewed_at)
            self.assertIsNone(receipt.acknowledged_at)
        self.assertEqual(self.client.get('/lost-property').status_code, 303)  # opening isn't acknowledgement
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge').status_code, 303)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge').status_code, 303)
        self.assertEqual(self.client.get('/lost-property').status_code, 200)
        self.assertIn('已知晓', self.client.get('/information-sync').text)
        self.assertEqual(self.client.get(f'/information-sync/{post_id}').status_code, 200)
        self.login(2)
        self.assertEqual(self.client.get('/lost-property').status_code, 303)

    def test_multiple_posts_and_no_duty_deadlock(self):
        first = self.publish('第一条')
        second = self.publish('第二条')
        self.login(2)
        with patch.object(main, '_build_employee_duty_status', return_value={'is_released': False}):
            self.assertEqual(self.client.get('/information-sync').status_code, 200)
            self.assertEqual(self.client.get(f'/information-sync/{first}').status_code, 200)
            response = self.client.post(f'/information-sync/{first}/acknowledge')
            self.assertEqual(response.headers['location'], f'/information-sync/{second}')
            self.assertEqual(self.client.get(f'/information-sync/{second}').status_code, 200)
            self.client.post(f'/information-sync/{second}/acknowledge')
            self.assertEqual(self.client.get('/lost-property').headers['location'].split('?')[0], '/')

    def test_operator_publish_and_exclusions(self):
        self.login(2)
        post_id = self.publish()
        self.assertEqual(self.client.post('/information-sync/publish', data={'content':'又一条'}).status_code, 423)
        self.login(1)
        self.assertEqual(self.client.get('/lost-property').status_code, 200)
        self.assertNotIn('id="informationSyncPrompt"', self.client.get('/information-sync').text)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge').status_code, 400)
        self.login(4)
        self.assertIn(self.client.get('/information-sync').status_code, [401,403])
        self.assertIn(self.client.post('/information-sync/publish', data={'content':'test'}).status_code, [401,403])

    def test_stream_detects_online_publication_and_ack(self):
        route = next(r for r in main.app.routes if getattr(r, 'path', '') == '/information-sync/events')
        class Request:
            async def is_disconnected(self): return False
        async def exercise():
            with Session(self.engine) as session:
                user = session.get(User, 2)
                response = await route.endpoint(Request(), user)
            iterator = response.body_iterator
            self.assertIn('data: null', await iterator.__anext__())
            with Session(self.engine) as session:
                post = InformationSyncPost(content='实时消息', author_id=1, author_name='管理员')
                session.add(post)
                session.flush()
                session.add(InformationSyncReceipt(post_id=post.id, user_id=2, recipient_name='店长甲'))
                session.commit()
                post_id = post.id
            event = await asyncio.wait_for(iterator.__anext__(), timeout=4)
            self.assertEqual(json.loads(event.split('data: ')[1])['post_id'], post_id)
            await iterator.aclose()
        asyncio.run(exercise())

    def test_lost_property_creation_status_history_and_stale_write(self):
        self.login(2)
        response = self.client.post('/lost-property/add', data=dict(store_name='甲店', registered_on='2026-12-20',
                                    storage_location='前台柜子', item_description='雨伞', owner_name='', room_name=''))
        self.assertEqual(response.status_code, 303, response.text)
        with Session(self.engine) as session:
            record = session.exec(select(LostPropertyRecord)).one()
            self.assertEqual(record.status, '待认领')
            self.assertEqual(record.registered_on, date(2026,12,20))
            self.assertEqual(record.registered_by_name, '店长甲')
            record_id = record.id
        html = self.client.get('/lost-property?store=甲店').text
        self.assertIn('当前为物品主动登记，暂无人认领', html)
        self.assertNotIn('雨伞', self.client.get('/lost-property?store=乙店').text)
        self.login(3)
        self.client.post(f'/lost-property/{record_id}/status', data={'status':'已告知阿姨待答复','version':1})
        self.client.post(f'/lost-property/{record_id}/status', data={'status':'遗失人已领取','version':1})
        with Session(self.engine) as session:
            record = session.get(LostPropertyRecord, record_id)
            self.assertEqual(record.status, '已告知阿姨待答复')
            logs = session.exec(select(LostPropertyStatusLog).order_by(LostPropertyStatusLog.id)).all()
            self.assertEqual(len(logs), 2)
            self.assertEqual((logs[1].operator_name, logs[1].old_status, logs[1].new_status),
                             ('店长乙', '待认领', '已告知阿姨待答复'))
        self.assertEqual(self.client.post(f'/lost-property/{record_id}/status', data={'status':'非法','version':2}).status_code,400)
        self.assertEqual(self.client.post('/lost-property/add', data=dict(store_name='乙店', room_name='一号房',
                         registered_on='2026-12-20',storage_location='柜子',item_description='伞')).status_code,400)

    def test_edit_renotifies_and_rejects_old_acknowledgements(self):
        post_id = self.publish('原内容')
        self.login(2)
        self.client.get(f'/information-sync/{post_id}')
        self.client.post(f'/information-sync/{post_id}/acknowledge')
        with Session(self.engine) as session:
            disabled = session.get(User, 3)
            disabled.is_active = False
            activated = session.get(User, 4)
            activated.is_active = True
            session.add_all([disabled, activated])
            session.commit()
        self.login(1)
        response = self.client.post(f'/information-sync/{post_id}/edit', data={'content':'更新内容', 'revision':1})
        self.assertEqual(response.status_code, 303, response.text)
        with Session(self.engine) as session:
            receipts = session.exec(select(InformationSyncReceipt)).all()
            self.assertEqual(sorted(r.user_id for r in receipts), [2,4])
            self.assertTrue(all(r.viewed_at is None and r.acknowledged_at is None for r in receipts))
            self.assertEqual(session.get(InformationSyncPost, post_id).revision, 2)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/edit', data={'content':'过期修改', 'revision':1}).status_code, 409)
        self.login(2)
        self.assertEqual(self.client.get('/lost-property').status_code, 303)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge', data={'revision':1}).status_code, 409)
        detail = self.client.get(f'/information-sync/{post_id}')
        self.assertIn('更新内容', detail.text)
        self.assertIn('data-revision="2"', detail.text)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge', data={'revision':1}).status_code, 409)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge', data={'revision':2}).status_code, 303)
        self.assertEqual(self.client.get('/lost-property').status_code, 200)

    def test_author_admin_permissions_and_delete_cancels_pending(self):
        self.login(2)
        post_id = self.publish('可编辑的内容')
        self.client.get(f'/information-sync/{post_id}')
        self.client.post(f'/information-sync/{post_id}/acknowledge')
        self.login(3)
        self.client.get(f'/information-sync/{post_id}')
        self.client.post(f'/information-sync/{post_id}/acknowledge')
        for action, data in [('edit', {'revision':1,'content':'越权'}), ('delete', {'revision':1})]:
            self.assertEqual(self.client.post(f'/information-sync/{post_id}/{action}', data=data).status_code, 403)
        self.assertNotIn(f'action="/information-sync/{post_id}/delete"', self.client.get('/information-sync').text)
        self.login(2)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/edit', data={'revision':1,'content':'本人修改'}).status_code,303)
        self.login(1)
        self.assertIn('保存并重新通知', self.client.get(f'/information-sync/{post_id}?edit=1').text)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/delete', data={'revision':1}).status_code,409)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/delete', data={'revision':2}).status_code,303)
        with Session(self.engine) as session:
            self.assertTrue(session.get(InformationSyncPost, post_id).is_deleted)
            self.assertEqual(session.exec(select(InformationSyncReceipt)).all(), [])
        self.assertNotIn('本人修改', self.client.get('/information-sync').text)
        self.assertEqual(self.client.get(f'/information-sync/{post_id}').status_code,404)
        self.login(2)
        self.assertEqual(self.client.get('/lost-property').status_code,200)
        self.assertEqual(self.client.post(f'/information-sync/{post_id}/acknowledge', data={'revision':2}).status_code,404)

    def test_stream_emits_revision_change_and_deletion(self):
        post_id = self.publish()
        endpoints = {r.path:r.endpoint for r in main.app.routes if hasattr(r, 'endpoint')}
        class Request:
            async def is_disconnected(self): return False
        async def exercise():
            with Session(self.engine) as session:
                user = session.get(User, 2)
                response = await endpoints['/information-sync/events'](Request(), user)
            iterator = response.body_iterator
            first = json.loads((await iterator.__anext__()).split('data: ')[1])
            with Session(self.engine) as session:
                await endpoints['/information-sync/{post_id}/edit'](post_id, '已修改', 1, session, session.get(User,1))
            second = json.loads((await asyncio.wait_for(iterator.__anext__(),4)).split('data: ')[1])
            self.assertEqual(first['post_id'], second['post_id'])
            self.assertEqual((first['revision'], second['revision']), (1,2))
            with Session(self.engine) as session:
                await endpoints['/information-sync/{post_id}/delete'](post_id, 2, session, session.get(User,1))
            self.assertIn('data: null', await asyncio.wait_for(iterator.__anext__(),4))
            await iterator.aclose()
        asyncio.run(exercise())

    def test_existing_information_table_upgrade(self):
        from database import migrate_information_sync_fields
        legacy = create_engine('sqlite://')
        with legacy.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE informationsyncpost (id INTEGER PRIMARY KEY, content VARCHAR, author_id INTEGER, author_name VARCHAR, created_at DATETIME)')
            conn.exec_driver_sql("INSERT INTO informationsyncpost VALUES (1,'existing',1,'admin','2026-12-29 12:00:00')")
        migrate_information_sync_fields(legacy)
        migrate_information_sync_fields(legacy)
        with Session(legacy) as session:
            post = session.get(InformationSyncPost, 1)
            self.assertEqual(post.content, 'existing')
            self.assertEqual(post.revision, 1)
            self.assertFalse(post.is_deleted)
        legacy.dispose()

    def test_navigation_icons_and_rendered_javascript(self):
        self.login(2)
        html = self.client.get('/information-sync').text
        for name in ['门店信息协作','客户/门店备注记录','信息同步','遗失物品登记','bi-journal-text', 'bi-megaphone', 'bi-box-seam', 'bi-calendar-check']:
            self.assertIn(name, html)
        for script in re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.S):
            result = subprocess.run(['node','--check','-'], input=script, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        css = Path('static/css/bootstrap-icons.css').read_text(encoding='utf-8')
        for icon in ['people','journal-text','megaphone','box-seam','clipboard2-check','calendar-check']:
            self.assertIn(f'.bi-{icon}::before', css)


if __name__ == '__main__':
    unittest.main()
