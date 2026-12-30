"""Store collaboration: durable mandatory acknowledgements and lost property."""
import asyncio
import json
import re
from datetime import date, datetime
from typing import Optional
from urllib.parse import urlencode

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from sqlalchemy import update, delete
from sqlmodel import Session, select

from database import (User, InformationSyncPost, InformationSyncReceipt,
                      LostPropertyRecord, LostPropertyStatusLog, get_session)

LOST_STATUSES = ('待认领', '已告知阿姨待答复', '已告知遗失人', '遗失人已领取', '阿姨答复未收取到遗失物品')


def pending_receipt(session, user):
    if not user or not user.is_active or user.role == 'admin' or user.employment_status == 'resigned':
        return None
    return session.exec(select(InformationSyncReceipt).join(InformationSyncPost, InformationSyncPost.id == InformationSyncReceipt.post_id).where(
        InformationSyncPost.is_deleted == False,
        InformationSyncReceipt.user_id == user.id,
        InformationSyncReceipt.acknowledged_at == None,
    ).order_by(InformationSyncReceipt.post_id)).first()


def pending_payload(session, user):
    receipt = pending_receipt(session, user)
    if not receipt:
        return None
    post = session.get(InformationSyncPost, receipt.post_id)
    return {'post_id': receipt.post_id, 'revision': post.revision, 'url': f'/information-sync/{receipt.post_id}'}


def require_active(user):
    if not user:
        raise HTTPException(401, '请先登录')
    if not user.is_active or user.employment_status == 'resigned':
        raise HTTPException(403, '停用或离职账号不能操作')


def register_collaboration(app, api):
    current_user = api['get_current_user']
    templates = api['templates']

    @app.middleware('http')
    async def enforce_information_ack(request, call_next):
        path = request.url.path
        if path.startswith('/static/') or path in {'/login', '/logout', '/change-password'}:
            return await call_next(request)
        try:
            user_id = int(request.cookies.get('user_id', ''))
        except ValueError:
            return await call_next(request)
        with Session(api['engine']) as session:
            user = session.get(User, user_id)
            if not user or user.must_change_password:
                pending = None
            else:
                pending = pending_payload(session, user)
        request.state.information_sync_pending = pending
        if pending:
            readable = request.method in {'GET', 'HEAD'} and (
                path in {'/information-sync', '/information-sync/events'} or re.fullmatch(r'/information-sync/\d+', path))
            acknowledge = request.method == 'POST' and re.fullmatch(r'/information-sync/\d+/acknowledge', path)
            if not readable and not acknowledge:
                if request.method not in {'GET', 'HEAD'} or path.startswith('/api/'):
                    return JSONResponse({'ok': False, 'message': '请先阅读并确认信息同步内容',
                                         'information_sync_required': pending}, status_code=423)
                return RedirectResponse('/information-sync?required=1', status_code=303)
        return await call_next(request)

    @app.get('/information-sync/events')
    async def information_events(request: Request, user: Optional[User] = Depends(current_user)):
        require_active(user)
        user_id = user.id

        async def stream():
            previous = object()
            ticks = 0
            while not await request.is_disconnected():
                with Session(api['engine']) as session:
                    live_user = session.get(User, user_id)
                    if not live_user or not live_user.is_active or live_user.employment_status == 'resigned':
                        yield 'event: expired\ndata: {}\n\n'
                        return
                    payload = pending_payload(session, live_user)
                if payload != previous:
                    yield 'data: ' + json.dumps(payload) + '\n\n'
                    previous = payload
                elif ticks % 15 == 0:
                    yield ': heartbeat\n\n'
                ticks += 1
                await asyncio.sleep(1)

        return StreamingResponse(stream(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache, no-store', 'X-Accel-Buffering': 'no'})

    @app.get('/information-sync')
    async def information_list(request: Request, page: int = 1, session: Session = Depends(get_session),
                               user: Optional[User] = Depends(current_user)):
        require_active(user)
        page = max(1, page)
        posts = session.exec(select(InformationSyncPost).where(InformationSyncPost.is_deleted == False).order_by(InformationSyncPost.id.desc())
                             .offset((page - 1) * 30).limit(31)).all()
        ids = [post.id for post in posts[:30]]
        receipts = session.exec(select(InformationSyncReceipt).where(
            InformationSyncReceipt.user_id == user.id, InformationSyncReceipt.post_id.in_(ids))).all() if ids else []
        return templates.TemplateResponse('information_sync.html', dict(
            request=request, current_user=user, current_store='', page_name='information_sync',
            posts=posts[:30], receipt_map={r.post_id: r for r in receipts}, page=page, has_more=len(posts) > 30,
            pending=pending_payload(session, user)))

    @app.post('/information-sync/publish')
    async def publish_information(content: str = Form(...), session: Session = Depends(get_session),
                                  user: Optional[User] = Depends(current_user)):
        require_active(user)
        content = content.strip()
        if not content or len(content) > 20000:
            raise HTTPException(400, '请输入1至20000字的同步内容')
        api['_begin_immediate_write'](session)
        if pending_receipt(session, user):
            session.rollback()
            raise HTTPException(409, '请先确认已有同步内容')
        post = InformationSyncPost(content=content, author_id=user.id, author_name=user.display_name)
        session.add(post)
        session.flush()
        recipients = session.exec(select(User).where(User.role == 'operator', User.is_active == True,
                                                      User.employment_status != 'resigned')).all()
        for recipient in recipients:
            session.add(InformationSyncReceipt(post_id=post.id, user_id=recipient.id, recipient_name=recipient.display_name))
        session.commit()
        return RedirectResponse(f'/information-sync/{post.id}', status_code=303)

    @app.get('/information-sync/{post_id}')
    async def information_detail(post_id: int, request: Request, session: Session = Depends(get_session),
                                 user: Optional[User] = Depends(current_user)):
        require_active(user)
        api['_begin_immediate_write'](session)
        post = session.get(InformationSyncPost, post_id)
        if not post or post.is_deleted:
            raise HTTPException(404, '同步内容不存在')
        session.execute(update(InformationSyncReceipt).where(
            InformationSyncReceipt.post_id == post_id, InformationSyncReceipt.user_id == user.id,
            InformationSyncReceipt.viewed_at == None).values(viewed_at=datetime.now()))
        session.flush()
        receipt = session.exec(select(InformationSyncReceipt).where(
            InformationSyncReceipt.post_id == post_id, InformationSyncReceipt.user_id == user.id)).first()
        receipts = session.exec(select(InformationSyncReceipt).where(InformationSyncReceipt.post_id == post_id)
                                .order_by(InformationSyncReceipt.id)).all() if user.role == 'admin' or post.author_id == user.id else []
        response = templates.TemplateResponse('information_sync_detail.html', dict(
            request=request, current_user=user, current_store='', page_name='information_sync',
            post=post, receipt=receipt, receipts=receipts))
        session.commit()
        return response

    def editable_post(session, user, post_id, revision):
        post = session.get(InformationSyncPost, post_id)
        if not post or post.is_deleted:
            raise HTTPException(404, '同步内容不存在或已删除')
        if user.role != 'admin' and post.author_id != user.id:
            raise HTTPException(403, '仅发布人或管理员可编辑、删除')
        if post.revision != revision:
            raise HTTPException(409, '内容已更新，请刷新页面后重试')
        return post

    @app.post('/information-sync/{post_id}/edit')
    async def edit_information(post_id: int, content: str = Form(...), revision: int = Form(...),
                               session: Session = Depends(get_session), user: Optional[User] = Depends(current_user)):
        require_active(user)
        content = content.strip()
        if not content or len(content) > 20000:
            raise HTTPException(400, '请输入1至20000字的同步内容')
        api['_begin_immediate_write'](session)
        post = editable_post(session, user, post_id, revision)
        post.content = content
        post.revision += 1
        post.updated_at = datetime.now()
        post.updated_by = user.display_name
        session.add(post)
        # Every saved edit starts a new confirmation round for currently active managers.
        session.execute(delete(InformationSyncReceipt).where(InformationSyncReceipt.post_id == post_id))
        recipients = session.exec(select(User).where(User.role == 'operator', User.is_active == True,
                                                      User.employment_status != 'resigned')).all()
        for recipient in recipients:
            session.add(InformationSyncReceipt(post_id=post_id, user_id=recipient.id, recipient_name=recipient.display_name))
        session.commit()
        return RedirectResponse(f'/information-sync/{post_id}', status_code=303)

    @app.post('/information-sync/{post_id}/delete')
    async def delete_information(post_id: int, revision: int = Form(...),
                                 session: Session = Depends(get_session), user: Optional[User] = Depends(current_user)):
        require_active(user)
        api['_begin_immediate_write'](session)
        post = editable_post(session, user, post_id, revision)
        post.is_deleted = True
        post.updated_at = datetime.now()
        post.updated_by = user.display_name
        session.add(post)
        session.execute(delete(InformationSyncReceipt).where(InformationSyncReceipt.post_id == post_id))
        session.commit()
        return RedirectResponse('/information-sync', status_code=303)

    @app.post('/information-sync/{post_id}/acknowledge')
    async def acknowledge_information(post_id: int, revision: int = Form(1), session: Session = Depends(get_session),
                                     user: Optional[User] = Depends(current_user)):
        require_active(user)
        api['_begin_immediate_write'](session)
        post = session.get(InformationSyncPost, post_id)
        if not post or post.is_deleted:
            raise HTTPException(404, '同步内容已删除')
        if post.revision != revision:
            raise HTTPException(409, '内容已更新，请重新打开并阅读后确认')
        receipt = session.exec(select(InformationSyncReceipt).where(
            InformationSyncReceipt.post_id == post_id, InformationSyncReceipt.user_id == user.id)).first()
        if not receipt or not receipt.viewed_at:
            session.rollback()
            raise HTTPException(400, '请先打开并阅读对应同步内容')
        if not receipt.acknowledged_at:
            receipt.acknowledged_at = datetime.now()
            session.add(receipt)
        session.commit()
        next_pending = pending_payload(session, user)
        return RedirectResponse(next_pending['url'] if next_pending else '/information-sync', status_code=303)

    def lost_redirect(store, **message):
        return RedirectResponse('/lost-property?' + urlencode(dict(store=store, **message)), status_code=303)

    @app.get('/lost-property')
    async def lost_property_page(request: Request, store: str = '', page: int = 1,
                                 session: Session = Depends(get_session), user: Optional[User] = Depends(current_user)):
        require_active(user)
        stores = api['get_active_store_name_list'](session)
        store = store or (stores[0] if stores else '')
        if store and store not in stores:
            raise HTTPException(400, '门店不存在或已停用')
        page = max(1, page)
        records = session.exec(select(LostPropertyRecord).where(LostPropertyRecord.store_name == store)
                               .order_by(LostPropertyRecord.registered_on.desc(), LostPropertyRecord.id.desc())
                               .offset((page - 1) * 30).limit(31)).all() if store else []
        log_map = {row.id: [] for row in records[:30]}
        if log_map:
            for log in session.exec(select(LostPropertyStatusLog).where(LostPropertyStatusLog.record_id.in_(list(log_map)))
                                     .order_by(LostPropertyStatusLog.id.desc())).all():
                log_map[log.record_id].append(log)
        return templates.TemplateResponse('lost_property.html', dict(
            request=request, current_user=user, page_name='lost_property', current_store=store,
            store_options=stores, rooms=api['get_active_room_list_by_store'](session, store) if store else [],
            records=records[:30], logs=log_map, page=page, has_more=len(records) > 30,
            statuses=LOST_STATUSES, today=date.today().isoformat()))

    @app.post('/lost-property/add')
    async def add_lost_property(store_name: str = Form(...), owner_name: str = Form(''), room_name: str = Form(''),
                                registered_on: date = Form(...), storage_location: str = Form(...),
                                item_description: str = Form(...), status: str = Form('待认领'),
                                session: Session = Depends(get_session), user: Optional[User] = Depends(current_user)):
        require_active(user)
        if store_name not in api['get_active_store_name_list'](session):
            raise HTTPException(400, '门店不存在或已停用')
        if room_name and room_name not in api['get_active_room_list_by_store'](session, store_name):
            raise HTTPException(400, '请选择当前门店包间')
        if status not in LOST_STATUSES:
            raise HTTPException(400, '无效状态')
        owner_name, storage_location, item_description = owner_name.strip(), storage_location.strip(), item_description.strip()
        if not storage_location or not item_description or len(storage_location) > 500 or len(item_description) > 2000 or len(owner_name) > 100:
            raise HTTPException(400, '请填写存放位置（最多500字）及遗失物品（最多2000字），遗失人最多100字')
        record = LostPropertyRecord(store_name=store_name, owner_name=owner_name, room_name=room_name,
                                    registered_on=registered_on, registered_by_id=user.id, registered_by_name=user.display_name,
                                    storage_location=storage_location, item_description=item_description, status=status)
        session.add(record)
        session.flush()
        session.add(LostPropertyStatusLog(record_id=record.id, operator_id=user.id, operator_name=user.display_name,
                                          old_status='', new_status=status))
        session.commit()
        return lost_redirect(store_name, success='遗失物品已登记')

    @app.post('/lost-property/{record_id}/status')
    async def change_lost_status(record_id: int, status: str = Form(...), version: int = Form(...),
                                 session: Session = Depends(get_session), user: Optional[User] = Depends(current_user)):
        require_active(user)
        if status not in LOST_STATUSES:
            raise HTTPException(400, '无效状态')
        api['_begin_immediate_write'](session)
        record = session.get(LostPropertyRecord, record_id)
        if not record:
            raise HTTPException(404, '登记不存在')
        if record.store_name not in api['get_active_store_name_list'](session):
            raise HTTPException(400, '门店已停用')
        if record.version != version:
            session.rollback()
            return lost_redirect(record.store_name, error='记录已被其他人修改，请刷新后重试')
        if record.status != status:
            session.add(LostPropertyStatusLog(record_id=record.id, operator_id=user.id, operator_name=user.display_name,
                                              old_status=record.status, new_status=status))
            record.status = status
            record.version += 1
            session.add(record)
        session.commit()
        return lost_redirect(record.store_name, success='状态已保存')
