from sqlmodel import func,SQLModel, Field, create_engine, Session, select
from datetime import datetime, date, time, timedelta
from typing import Optional,Dict, List, Tuple, Any
import calendar
from sqlalchemy import UniqueConstraint, delete, event, text


# === 数据库模型定义 ===
class GameRecord(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

    # =========================
    # 一、基础信息
    # =========================
    store_name: str  # 门店名称

    # V2：序号口径调整为“同一门店、同一自然月内递增”
    serial_number: int  # 月序号（按预约时间所属月份生成）

    # V2：沿用旧字段，统一解释为“预约时间”
    record_date: date  # 预约日期
    start_time: str  # 预约时间（存字符串 "14:30" 方便）

    # =========================
    # 二、牌局参数
    # =========================
    stakes: str  # 分数大小（如 "10分"、"20分"）
    game_type: str  # 玩法（如 "血战"、"换三张"）

    # =========================
    # 三、参与人（4个坑位）
    # =========================
    player_1: Optional[str] = None
    player_2: Optional[str] = None
    player_3: Optional[str] = None
    player_4: Optional[str] = None

    # 参与人微信号（用于关联顾客表）
    player_1_wechat: Optional[str] = None
    player_2_wechat: Optional[str] = None
    player_3_wechat: Optional[str] = None
    player_4_wechat: Optional[str] = None

    # =========================
    # 四、备注信息
    # =========================
    # V1.1 原有字段：未组齐区“特殊备注”沿用它
    tags: Optional[str] = None  # 特殊备注（前端列表显示摘要，悬浮显示全文）

    # V2：已组齐区每个参与人一条备注
    player_1_note: Optional[str] = None
    player_2_note: Optional[str] = None
    player_3_note: Optional[str] = None
    player_4_note: Optional[str] = None

    # V2：整桌备注
    table_note: Optional[str] = None

    # =========================
    # 五、正式订单信息
    # =========================
    # V3：溢出单专用，记录外部安排门店
    external_store_name: Optional[str] = Field(default=None, index=True)
    # V2：未组齐阶段默认允许为空；已组齐编辑保存时前端要求必填
    room_name: Optional[str] = None  # 包间名

    # 继续沿用你当前字段名
    payment_method: Optional[str] = None  # 下单/支付方式

    # V2：这里的 room_fee 统一解释为“本单金额（手工录入）”，不等于实收
    room_fee: float = 0.0

    # V2：实际订单开始时间（兼容旧数据，允许为空）
    order_start_time: Optional[str] = None  # 例如 "19:30"
    order_end_time: Optional[str] = None
    order_end_time_manually_set: bool = Field(default=False)

    # =========================
    # 六、状态控制
    # =========================
    status: str = Field(default="unformed")  # unformed(未组齐), formed(已组齐)

    # V3：记录来源
    # normal = 常规牌局（未组齐 -> 已组齐）
    # self_arrival = 自主到店登记单（直接进入已组齐）
    record_source: str = Field(default="normal", index=True)

    # V4：自主到店登记专用，下单用户的小程序资料。
    self_arrival_app_nickname: Optional[str] = None
    self_arrival_phone: Optional[str] = None

    # 接待店长：
    # 1. 未组齐新增时：谁点“确定新增”，who_did 先记谁
    # 2. 点击“组齐”时：再覆盖为谁点“组齐”
    # 3. 已组齐后：who_did 不再变更
    who_did: Optional[str] = None

    # =========================
    # 七、财务结算字段
    # =========================
    is_payAll: bool = Field(default=False)  # 是否已收齐
    wechat_pay: float = Field(default=0.0)  # 微信收款
    Alipay: float = Field(default=0.0)  # 支付宝收款

    # 门店账户余额的内部计账基准（不是余额流水）。
    # 保存“上次已经计入门店余额”的数值，用于编辑、重试和并发提交时只计算差额。
    balance_accounting_initialized: bool = Field(default=False, index=True)
    balance_accounted_store_name: Optional[str] = Field(default=None, index=True)
    balance_accounted_wechat: float = Field(default=0.0)
    balance_accounted_alipay: float = Field(default=0.0)
    balance_accounted_overflow_expense: float = Field(default=0.0)

    # =========================
    # 八、审计字段
    # =========================
    # V2：用于未组齐“6小时后任意店长可撤销”的权限判断
    created_at: datetime = Field(default_factory=datetime.now, index=True)

    # V2：记录最后一次编辑时间
    updated_at: datetime = Field(default_factory=datetime.now, index=True)

    # V2：记录最后一次编辑人（显示名）
    updated_by: Optional[str] = None


class GamePaymentItem(SQLModel, table=True):
    """
    Payment detail rows for formed games.
    Keeps extra payment channels out of the large legacy GameRecord table.
    """
    __tablename__ = "gamepaymentitem"
    __table_args__ = (
        UniqueConstraint("game_id", "payment_type", name="uq_gamepaymentitem_game_type"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="gamerecord.id", index=True)
    store_name: str = Field(index=True)
    payment_type: str = Field(index=True)
    amount: float = Field(default=0.0)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_by: Optional[str] = None

# === 门店配置表（新增） ===
class Store(SQLModel, table=True):
    """
    门店主表：
    以后系统中的门店应优先从这个表读取，而不是再从 Room.store_name 去重得到。
    """
    __table_args__ = (
        UniqueConstraint("name", name="uq_store_name"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    # 核心信息
    name: str = Field(index=True)  # 门店全称（唯一）
    short_name: Optional[str] = None  # 门店简称（可选）

    # 联系信息
    address: Optional[str] = None  # 地址
    contact_phone: Optional[str] = None  # 联系电话

    # 状态与排序
    is_active: bool = Field(default=True, index=True)  # 是否启用
    sort_order: int = Field(default=0, index=True)  # 排序值，越小越靠前

    # 备注
    remark: Optional[str] = None

    # 当前门店实时账户余额。余额版本用于防止手工“设为某金额”覆盖并发收支。
    wechat_balance: float = Field(default=0.0)
    alipay_balance: float = Field(default=0.0)
    balance_version: int = Field(default=0)
    balance_updated_at: Optional[datetime] = None
    balance_updated_by: Optional[str] = None

    # 时间字段
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)


class GameParticipantNoteBalance(SQLModel, table=True):
    """只跟踪功能启用后参与人备注的记账状态，不回填历史余额。"""
    __tablename__ = "gameparticipantnotebalance"

    game_id: int = Field(primary_key=True)
    slot: int = Field(primary_key=True)
    store_name: str
    nickname: str = ""
    wechat_id: str = ""
    note: str = ""
    # 使用分保存已实际入账的押金及待结清欠款。
    wechat_deposit_cents: int = 0
    alipay_deposit_cents: int = 0
    debt_cents: int = 0
    updated_at: datetime = Field(default_factory=datetime.now)


class StoreBalanceChangeRecord(SQLModel, table=True):
    """门店微信/支付宝余额的不可变审计流水。"""
    __tablename__ = "storebalancechangerecord"

    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str = Field(index=True)

    # manual_entry / manual_entry_reversal / manual_adjustment /
    # game / maintenance / participant_note
    source_type: str = Field(index=True)
    source_id: Optional[int] = Field(default=None, index=True)
    original_record_id: Optional[int] = Field(default=None, index=True)

    direction: str = Field(default="adjustment", index=True)
    account: str = Field(default="mixed", index=True)
    item_type: Optional[str] = Field(default=None, index=True)
    operation_content: str
    remark: Optional[str] = None

    wechat_delta: float = Field(default=0.0)
    alipay_delta: float = Field(default=0.0)
    wechat_balance_before: float = Field(default=0.0)
    wechat_balance_after: float = Field(default=0.0)
    alipay_balance_before: float = Field(default=0.0)
    alipay_balance_after: float = Field(default=0.0)

    game_serial_number: Optional[int] = Field(default=None, index=True)
    order_start_time: Optional[str] = None
    room_name: Optional[str] = None
    payment_status: Optional[str] = None
    earned_difference: float = Field(default=0.0)

    operator_name: str = Field(default="系统", index=True)
    operated_at: datetime = Field(default_factory=datetime.now, index=True)

    is_reversed: bool = Field(default=False, index=True)
    reversed_at: Optional[datetime] = None
    reversed_by: Optional[str] = None
    reversal_record_id: Optional[int] = Field(default=None, index=True)

# === 包间与门店配置表（增强） ===
class Room(SQLModel, table=True):
    """
    兼容过渡设计：
    1. 保留旧字段 store_name，避免你现有业务代码立刻报错；
    2. 新增 store_id，后续逐步切换到真正的门店外键；
    3. 增加启用状态、排序、时间字段，为“设置页”做准备。
    """
    __table_args__ = (
        # 同一门店下，包间名唯一
        UniqueConstraint("store_id", "name", name="uq_room_storeid_name"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    # 核心字段
    name: str = Field(index=True)  # 包间名称

    # 新版推荐字段：门店外键
    store_id: Optional[int] = Field(default=None, foreign_key="store.id", index=True)

    # 兼容旧逻辑：暂时保留
    store_name: Optional[str] = Field(default=None, index=True)

    # 附加信息
    description: Optional[str] = None  # 描述（如“自动麻将机”“靠窗”）
    room_price: float = Field(default=0.0)  # 包间定价
    is_active: bool = Field(default=True, index=True)  # 是否启用
    sort_order: int = Field(default=0, index=True)  # 排序值

    # 时间字段
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

# === 操作员账号、权限表 ===
class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(unique=True, index=True)  # 登录账号
    hashed_password: str
    display_name: str  # 显示名称
    role: str = "operator"  # admin / operator
    employee_type: str = Field(default="regular", index=True)  # management / regular / probation / logistics / flexible / foreman / hourly

    # V3：员工软删除 / 停用
    is_active: bool = Field(default=True, index=True)
    deleted_at: Optional[datetime] = Field(default=None, index=True)

    # V4：离职。离职员工当月可只读登录，次月起不可登录。
    employment_status: str = Field(default="active", index=True)  # active / resigned / inactive
    resignation_date: Optional[date] = Field(default=None, index=True)
    resigned_at: Optional[datetime] = Field(default=None, index=True)
    resigned_by_user_id: Optional[int] = Field(default=None, index=True)
    resigned_by_name: Optional[str] = None

    # V3：展示过滤字段
    # True = 账号仍可正常登录，但不展示在排班表、店长业绩-各班次业绩-耍牌绩效考核表中
    hide_from_schedule_performance: bool = Field(default=False, index=True)

    # V4：密码重置流程
    must_change_password: bool = Field(default=False, index=True)
    password_reset_at: Optional[datetime] = Field(default=None, index=True)
    password_reset_by_user_id: Optional[int] = Field(default=None, index=True)
    password_reset_by_name: Optional[str] = None


class EmployeeTypeChangeRecord(SQLModel, table=True):
    """
    员工类型变更记录。

    effective_from 始终保存某个月的 1 日，同一员工同一月份最多一条记录。
    月末提交的记录从次月生效；月初提交的记录从当月生效。
    """
    __tablename__ = "employeetypechangerecord"
    __table_args__ = (
        UniqueConstraint("user_id", "effective_from", name="uq_employee_type_change_user_month"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)
    employee_type: str = Field(index=True)
    effective_from: date = Field(index=True)
    changed_by_user_id: int = Field(foreign_key="user.id", index=True)
    changed_by_name: str
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class EmployeeDutySession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(index=True)
    employee_name: str = Field(index=True)

    action_type: str = Field(index=True)  # store_duty / review_info
    store_names_json: Optional[str] = None

    started_at: Optional[datetime] = Field(default=None, index=True)
    reviewed_at: Optional[datetime] = Field(default=None, index=True)
    ended_at: Optional[datetime] = Field(default=None, index=True)
    lunch_breaks_json: Optional[str] = None

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)

# === 顾客主表 ===
class Customer(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

    # 核心身份
    nickname: str = Field(index=True)  # 昵称
    wechat_id: str = Field(unique=True, index=True)  # 微信号 (唯一标识)
    gender: str = Field(default="未知")  # 性别 (男/女/未知)

    # 押金
    guarantee_deposit: float = Field(default=0.0)  # 保证金 (可增删改)

    # 流失状态控制
    # 存储 last_visit_date，由程序实时计算是否流失。
    is_loss: bool = Field(default=False)
    last_visit_date: Optional[date] = None  # 最后一次到店日期 (用于计算流失)

    # 创建时间
    created_at: date = Field(default_factory=date.today)

    # 软删除
    is_deleted: bool = Field(default=False, index=True)
    deleted_at: Optional[datetime] = Field(default=None, index=True)
    deleted_by: Optional[str] = Field(default=None, index=True)

# === 顾客-门店关联表 ===
class CustomerStoreLink(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(foreign_key="customer.id")  # 关联顾客
    store_name: str  # 关联门店

    # 顾客首次进入该门店组局散客池的时间
    created_at: date = Field(default_factory=date.today)

    # 可以在这里也加一个 last_visit，精确记录在这个店的最后一次时间
    last_visit_at_store: date = Field(default_factory=date.today)

    # 组局散客跟进信息，由店长在组局散客列表中维护
    in_group_chat: bool = Field(default=False, index=True)
    has_tag: bool = Field(default=False, index=True)
    remark_updated: bool = Field(default=False, index=True)
    remark: Optional[str] = None
    followup_updated_at: datetime = Field(default_factory=datetime.now, index=True)
    followup_updated_by: Optional[str] = Field(default=None, index=True)


class CustomerDepositExemption(SQLModel, table=True):
    """顾客级免押状态；跨门店全局生效。"""
    __tablename__ = "customerdepositexemption"
    __table_args__ = (
        UniqueConstraint("customer_id", name="uq_customerdepositexemption_customer_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(foreign_key="customer.id", index=True)
    added_from_store: Optional[str] = Field(default=None, index=True)
    is_active: bool = Field(default=True, index=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    created_by: Optional[str] = Field(default=None, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    revoked_at: Optional[datetime] = Field(default=None, index=True)
    revoked_by: Optional[str] = Field(default=None, index=True)


class CustomerComplaintRecord(SQLModel, table=True):
    """
    客户异常行为及投诉记录。
    不改 GameRecord 大表；用独立表保存投诉双方快照，并用可空 ID/微信号关联顾客。
    """
    __tablename__ = "customercomplaintrecord"

    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str = Field(index=True)

    complained_customer_id: Optional[int] = Field(default=None, foreign_key="customer.id", index=True)
    complained_nickname: str = Field(index=True)
    complained_wechat_id: str = Field(index=True)

    complainant_customer_id: Optional[int] = Field(default=None, foreign_key="customer.id", index=True)
    complainant_nickname: str = Field(index=True)
    complainant_wechat_id: str = Field(index=True)

    complaint_kind: str = Field(default="", index=True)
    complainant_user_id: Optional[int] = Field(default=None, index=True)
    related_customer_id: Optional[int] = Field(default=None, index=True)
    related_nickname: str = ""
    related_wechat_id: str = Field(default="", index=True)
    occurred_at: Optional[datetime] = Field(default=None, index=True)
    source_event_key: Optional[str] = Field(default=None, unique=True, index=True)
    revision: int = 1
    voided_at: Optional[datetime] = None
    voided_by: Optional[str] = None
    complaint_content: str
    complaint_date: date = Field(default_factory=date.today, index=True)

    source_game_id: Optional[int] = Field(default=None, foreign_key="gamerecord.id", index=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    created_by: Optional[str] = Field(default=None, index=True)


class CustomerRestriction(SQLModel, table=True):
    """投诉产生的品牌黑名单历史；独立于人工黑名单，解封不删除证据。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    event_key: str = Field(unique=True, index=True)
    trigger_complaint_id: int = Field(index=True)
    complaint_kind: str = Field(index=True)
    rule_code: str
    customer_id: Optional[int] = Field(default=None, index=True)
    wechat_id: str = Field(index=True)
    nickname: str
    related_customer_id: Optional[int] = Field(default=None, index=True)
    related_wechat_id: str = Field(default="", index=True)
    related_nickname: str = ""
    restriction_type: str = Field(default="all", index=True)
    evidence_json: str = "[]"
    reason: str
    started_at: datetime = Field(default_factory=datetime.now)
    expires_at: Optional[datetime] = Field(default=None, index=True)
    is_active: bool = Field(default=True, index=True)
    revoked_at: Optional[datetime] = None
    revoked_by: Optional[str] = None
    revoked_by_user_id: Optional[int] = None


class CustomerDebtEpisode(SQLModel, table=True):
    """上线后新登记的一笔欠款；改金额不重置起算时间，结清不抹除超时投诉。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(index=True)
    slot: int
    customer_id: Optional[int] = Field(default=None, index=True)
    wechat_id: str = Field(index=True)
    nickname: str
    store_name: str
    amount_cents: int
    started_at: datetime = Field(default_factory=datetime.now, index=True)
    started_by: str
    settled_at: Optional[datetime] = Field(default=None, index=True)
    delay_recorded: bool = False
    default_recorded: bool = False


class ComplaintRulesActivation(SQLModel, table=True):
    """一次性切换标记，确保重复启动不清空新投诉或回填旧欠款。"""
    id: int = Field(default=1, primary_key=True)
    activated_at: datetime = Field(default_factory=datetime.now)
    removed_legacy_count: int = 0
    backup_path: str = ""


class ContactCustomerFollowup(SQLModel, table=True):
    """
    我的接触顾客跟进状态。
    以微信号全局保存，任一店长勾选后所有店长视图共享状态。
    """
    __tablename__ = "contactcustomerfollowup"
    __table_args__ = (
        UniqueConstraint("wechat_id", name="uq_contactcustomerfollowup_wechat_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    wechat_id: str = Field(index=True)
    has_tag: bool = Field(default=False, index=True)
    in_group_chat: bool = Field(default=False, index=True)
    remark_updated: bool = Field(default=False, index=True)
    remark: Optional[str] = Field(default=None)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_by: Optional[str] = Field(default=None, index=True)


class StoreWechatRestrictionEvent(SQLModel, table=True):
    """门店微信整体受限事件；由店长手动开启和关闭。"""
    __tablename__ = "storewechatrestrictionevent"

    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str = Field(index=True)
    started_at: datetime = Field(index=True)
    # 兼容旧库的非空字段；新事件不再使用该字段判断是否恢复。
    expected_recovery_at: datetime = Field(index=True)
    closed_at: Optional[datetime] = Field(default=None, index=True)
    closed_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    closed_by_name: Optional[str] = Field(default=None, index=True)

    created_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    created_by_name: str = Field(index=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class CancelledGameContactSnapshot(SQLModel, table=True):
    """未组齐牌局撤销前的接触顾客快照，仅用于“我的接触顾客”。"""
    __tablename__ = "cancelledgamecontactsnapshot"

    id: Optional[int] = Field(default=None, primary_key=True)
    source_game_id: int = Field(index=True)
    source_player_index: int = Field(index=True)

    employee_name: str = Field(index=True)
    store_name: str = Field(index=True)
    nickname: str
    wechat_id: str = Field(index=True)
    reservation_time: datetime = Field(index=True)

    cancelled_at: datetime = Field(default_factory=datetime.now, index=True)
    cancelled_by: Optional[str] = Field(default=None, index=True)


class SelfArrivalCustomer(SQLModel, table=True):
    """
    自主到店用户池。
    同一门店内优先按“小程序昵称+电话”合并；只有微信资料时按“微信昵称+微信号”合并。
    """
    __tablename__ = "selfarrivalcustomer"
    __table_args__ = (
        UniqueConstraint("store_name", "identity_key", name="uq_selfarrivalcustomer_store_identity"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str = Field(index=True)
    identity_key: str = Field(index=True)

    app_nickname: Optional[str] = Field(default=None, index=True)
    phone: Optional[str] = Field(default=None, index=True)
    wechat_nickname: Optional[str] = None
    wechat_id: Optional[str] = Field(default=None, index=True)

    last_source_game_id: Optional[int] = Field(default=None, foreign_key="gamerecord.id", index=True)
    last_arrival_at: datetime = Field(default_factory=datetime.now, index=True)
    store_visit_count: int = Field(default=0, index=True)
    first_receptionist: Optional[str] = Field(default=None, index=True)
    receptionist: Optional[str] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_by: Optional[str] = Field(default=None, index=True)



# === 黑名单表 ===
class NewCustomerPullRecord(SQLModel, table=True):
    """
    待拉新记录。
    一条记录对应一个来源牌局里的一个“耍牌万能替身号/ShuaPai24H”占位。
    """
    __tablename__ = "newcustomerpullrecord"
    __table_args__ = (
        UniqueConstraint("source_game_id", "source_player_index", name="uq_newcustomerpullrecord_source_slot"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    source_game_id: int = Field(index=True)
    source_player_index: int = Field(index=True)

    pull_employee: str = Field(index=True)
    store_name: str = Field(index=True)
    order_start_time: datetime = Field(index=True)
    room_name: Optional[str] = None
    game_type: Optional[str] = None

    customer_nickname: Optional[str] = None
    customer_wechat_id: Optional[str] = Field(default=None, index=True)
    has_tag: bool = Field(default=False, index=True)
    in_group_chat: bool = Field(default=False, index=True)
    remark_updated: bool = Field(default=False, index=True)
    remark: Optional[str] = None
    # 旧版团队待拉新字段已退出业务逻辑，但部分现有数据库仍要求该列 NOT NULL。
    # 保留 ORM 映射并始终使用默认 False，避免新增待拉新记录时遗漏该列。
    transferred_to_team: bool = Field(default=False)
    friend_request_not_approved_current_shift: bool = Field(default=False, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_by: Optional[str] = Field(default=None, index=True)


class Blacklist(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

    initiator_id: int = Field(foreign_key="customer.id")  # 谁提出来的 (比如张三)
    target_id: int = Field(foreign_key="customer.id")  # 他不想跟谁玩 (比如李四)

    reason: Optional[str] = None  # 理由 (比如：牌品差、欠钱、吵过架)
    created_at: date = Field(default_factory=date.today)


# === 品牌黑名单表（新增） ===
class BrandBlacklistEntry(SQLModel, table=True):
    """
    品牌黑名单表：
    用于记录“全品牌范围内禁止参与组局的人”。

    业务口径：
    1. 不按门店隔离，所有门店共用
    2. 一条记录对应一个被品牌封禁的人
    3. 以 wechat_id 作为强标识；nickname 作为展示冗余
    4. 仅 admin 可新增 / 编辑 / 撤销，operator 只读
    """
    __tablename__ = "brandblacklistentry"
    __table_args__ = (
        UniqueConstraint("wechat_id", name="uq_brand_blacklist_wechat_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    nickname: str = Field(index=True)
    # 含义：被拉黑人的昵称（展示用）

    wechat_id: str = Field(index=True)
    # 含义：被拉黑人的微信号（品牌黑名单唯一标识）

    reason: str
    # 含义：拉黑原因

    is_active: bool = Field(default=True, index=True)
    # 含义：是否仍生效
    # True = 生效中；False = 已撤销

    created_by_user_id: int = Field(foreign_key="user.id", index=True)
    created_by_name: str
    # 含义：创建人

    updated_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    updated_by_name: Optional[str] = None
    # 含义：最后编辑/撤销人

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    revoked_at: Optional[datetime] = Field(default=None, index=True)
    # 含义：撤销时间，未撤销则为空

# === 同场次记录表 ===
class PlayFrequency(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

    # 为了防止重复存储 (A+B 和 B+A)，逻辑上我们可以规定 player_1_id 必须小于 player_2_id
    player_1_id: int = Field(foreign_key="customer.id")
    player_2_id: int = Field(foreign_key="customer.id")

    count: int = Field(default=0)  # 同场次数
    last_play_date: date = Field(default_factory=date.today)  # 最后一次同场时间

class CustomerPlayTypeStat(SQLModel, table=True):
    """
    顾客常玩玩法统计表。
    按微信号聚合，避免顾客表尚未建档时丢失牌局参与统计。
    """
    __tablename__ = "customerplaytypestat"
    __table_args__ = (
        UniqueConstraint("wechat_id", "play_label", name="uq_customer_play_type_stat"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    wechat_id: str = Field(index=True)
    play_label: str = Field(index=True)
    play_count: int = Field(default=0, index=True)
    last_played_at: datetime = Field(index=True)
    updated_at: datetime = Field(default_factory=datetime.now)


class GameSmokeSetting(SQLModel, table=True):
    """牌局烟局设置，独立于 GameRecord 大表保存。"""
    __tablename__ = "gamesmokesetting"
    __table_args__ = (
        UniqueConstraint("game_id", name="uq_gamesmokesetting_game_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="gamerecord.id", index=True)
    smoke_type: str = Field(default="smoking", index=True)  # smoking / non_smoking
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_by: Optional[str] = Field(default=None, index=True)


class CustomerRecommendationBlock(SQLModel, table=True):
    """顾客智能推荐屏蔽状态，按门店组局散客池生效。"""
    __tablename__ = "customerrecommendationblock"
    __table_args__ = (
        UniqueConstraint("customer_id", "store_name", name="uq_customer_recommendation_block_customer_store"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(foreign_key="customer.id", index=True)
    store_name: str = Field(index=True)
    mode: str = Field(default="temporary", index=True)  # temporary / permanent
    hidden_until: Optional[date] = Field(default=None, index=True)
    is_active: bool = Field(default=True, index=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_by: Optional[str] = Field(default=None, index=True)


class CustomerRecommendationTimeBucketStat(SQLModel, table=True):
    """智能推荐强关联时间轴统计，排除自主到店来源。"""
    __tablename__ = "customerrecommendationtimebucketstat"
    __table_args__ = (
        UniqueConstraint(
            "wechat_id",
            "store_name",
            "play_label",
            "smoke_type",
            "time_bucket",
            name="uq_customer_recommendation_time_bucket",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    wechat_id: str = Field(index=True)
    store_name: str = Field(index=True)
    play_label: str = Field(index=True)
    smoke_type: str = Field(default="smoking", index=True)
    time_bucket: int = Field(index=True)  # 0..4，对应智能推荐的 5 个时间轴
    play_count: int = Field(default=0, index=True)
    last_played_at: datetime = Field(index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class RecommendationHolidayDate(SQLModel, table=True):
    """智能推荐日期偏好使用的法定节假日日期表，不处理调休。"""
    __tablename__ = "recommendationholidaydate"
    __table_args__ = (
        UniqueConstraint("holiday_date", name="uq_recommendation_holiday_date"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    holiday_date: date = Field(index=True)
    name: Optional[str] = Field(default=None)
    is_active: bool = Field(default=True, index=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class RecommendationDailySnapshot(SQLModel, table=True):
    """智能推荐日粒度偏好快照，可按最近 14 天滚动重算。"""
    __tablename__ = "recommendationdailysnapshot"
    __table_args__ = (
        UniqueConstraint(
            "stat_date",
            "wechat_id",
            "store_name",
            "play_label",
            "smoke_type",
            "date_type",
            "time_bucket",
            name="uq_recommendation_daily_snapshot",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    stat_date: date = Field(index=True)
    wechat_id: str = Field(index=True)
    store_name: str = Field(index=True)
    play_label: str = Field(index=True)
    smoke_type: str = Field(default="smoking", index=True)
    date_type: str = Field(index=True)
    time_bucket: int = Field(index=True)
    play_count: int = Field(default=0, index=True)
    last_played_at: datetime = Field(index=True)
    snapshot_at: datetime = Field(default_factory=datetime.now, index=True)


class RecommendationPreferenceSnapshot(SQLModel, table=True):
    """智能推荐查询用汇总偏好快照。"""
    __tablename__ = "recommendationpreferencesnapshot"
    __table_args__ = (
        UniqueConstraint(
            "wechat_id",
            "store_name",
            "play_label",
            "smoke_type",
            "date_type",
            "time_bucket",
            name="uq_recommendation_preference_snapshot",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    wechat_id: str = Field(index=True)
    store_name: str = Field(index=True)
    play_label: str = Field(index=True)
    smoke_type: str = Field(default="smoking", index=True)
    date_type: str = Field(index=True)
    time_bucket: int = Field(index=True)
    play_count: int = Field(default=0, index=True)
    last_played_at: datetime = Field(index=True)
    snapshot_at: datetime = Field(default_factory=datetime.now, index=True)


class RecommendationPoolSnapshot(SQLModel, table=True):
    """智能推荐三维池快照；点击推荐时只按池键查询，不再扫描历史牌局。"""
    __tablename__ = "recommendationpoolsnapshot"
    __table_args__ = (
        UniqueConstraint(
            "store_name",
            "customer_id",
            "play_label",
            "smoke_type",
            "time_bucket",
            name="uq_recommendation_pool_member",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(foreign_key="customer.id", index=True)
    wechat_id: str = Field(index=True)
    store_name: str = Field(index=True)
    play_label: str = Field(index=True)
    smoke_type: str = Field(index=True)  # smoking / non_smoking
    time_bucket: int = Field(index=True)  # 0早场/1下午场/2晚场/3凌晨场

    visit_count_30d: int = Field(default=0, index=True)
    play_count: int = Field(default=0)
    huansan_count: int = Field(default=0)
    dingque_count: int = Field(default=0)
    smoking_count: int = Field(default=0)
    non_smoking_count: int = Field(default=0)
    early_count: int = Field(default=0)
    afternoon_count: int = Field(default=0)
    evening_count: int = Field(default=0)
    overnight_count: int = Field(default=0)

    last_visit_at: datetime = Field(index=True)
    window_start: date = Field(index=True)
    window_end: date = Field(index=True)
    snapshot_at: datetime = Field(default_factory=datetime.now, index=True)


class RecommendationPoolSnapshotState(SQLModel, table=True):
    """记录最近一次推荐池生成状态，即使结果为零行也能识别为有效快照。"""
    __tablename__ = "recommendationpoolsnapshotstate"

    id: int = Field(default=1, primary_key=True)
    window_start: date = Field(index=True)
    window_end: date = Field(index=True)
    snapshot_at: datetime = Field(default_factory=datetime.now, index=True)
    scanned_game_count: int = Field(default=0)
    active_customer_count: int = Field(default=0)
    pool_snapshot_count: int = Field(default=0)

# === 人情维护表 ===
class MaintenanceRecord(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

    # 归属信息
    store_name: str = Field(index=True)  # 门店
    room_name: str = Field(index=True)   # 包间（必须属于 store_name）
    record_date: date = Field(default_factory=date.today, index=True)  # 维护日期

    # 维护对象
    customer_id: int = Field(foreign_key="customer.id", index=True)  # 被维护顾客（创建后不可改）

    # 操作信息
    operator_name: str = Field(index=True)  # 操作员（who_did）

    # 维护内容
    gift_name: str  # 赠送物品
    amount: float = Field(default=0.0)  # 金额（业务上要求 > 0，建议在接口层校验）
    payment_account: str  # 付款账号（如：公司备用金、店长垫付）
    reason: str  # 赠送理由（如：生日、安抚输家）

    # 门店余额内部计账基准；历史记录初始化时只建立基准，不回算余额。
    balance_accounting_initialized: bool = Field(default=False, index=True)
    balance_accounted_store_name: Optional[str] = Field(default=None, index=True)
    balance_accounted_account: Optional[str] = Field(default=None, index=True)
    balance_accounted_amount: float = Field(default=0.0)

    # 状态控制
    is_deleted: bool = Field(default=False, index=True)  # 软删除标记
    deleted_at: Optional[datetime] = Field(default=None)  # 删除时间

    # 时间戳
    created_at: datetime = Field(default_factory=datetime.now, index=True)  # 创建时间
    updated_at: datetime = Field(default_factory=datetime.now)  # 最后更新时间

# === 排班表 ===
class ShiftSchedule(SQLModel, table=True):
    """
    排班记录：一个“店长/操作员 + 某天”对应一个班次。
    不按门店隔离，属于全局排班。
    """
    id: Optional[int] = Field(default=None, primary_key=True)

    # 排班日期（按天）
    work_date: date = Field(index=True)

    # 店长/操作员显示名（与 User.display_name 对齐）
    operator_name: str = Field(index=True)

    # 班次：early / mid / bigmid / night1 / night2 / off
    shift_type: str = Field(default="off", index=True)


class MobileHandoverRule(SQLModel, table=True):
    """排班表与手机交接的门店范围绑定规则。"""
    __tablename__ = "mobilehandoverrule"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    active_assignments_json: str = Field(default="[]")
    inactive_assignments_json: str = Field(default="[]")
    is_enabled: bool = Field(default=False, index=True)
    created_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    created_by_name: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)

# ===================== 新增：待办及信息同步业务表 =====================
class HandoverTodo(SQLModel, table=True):
    """
    待办及信息同步主表。
    一条记录代表“某门店在交班/跟班过程中需要同步的一件事项”。

    设计目标：
    1. 支持一个待办项关联多个顾客（通过关联表实现）
    2. 支持包间可空
    3. 支持“概述 / 详细说明 / 备注 / 处理过程”分层表达
    4. 支持置顶、解决、改回未解决、持续补充处理过程
    """
    __tablename__ = "handovertodo"

    id: Optional[int] = Field(default=None, primary_key=True)

    # ===== 归属信息 =====
    store_name: str = Field(index=True)
    # 含义：该待办属于哪个门店。
    # 用途：列表筛选、统计筛选、门店隔离展示。

    room_id: Optional[int] = Field(default=None, foreign_key="room.id")
    # 含义：关联的包间ID，可为空。
    # 用途：支持“某件事对应具体包间”的场景；如果事项不绑定包间，则为空。

    room_name: Optional[str] = Field(default=None)
    # 含义：冗余保存包间名称。
    # 用途：减少展示时联表压力；即使后续包间名被修改，历史记录也能保留当时显示名称。

    # ===== 事项内容 =====
    summary: str = Field(index=True)
    # 含义：事件概述 / 待办标题。
    # 用途：列表卡片主标题，要求简短明确。

    detail: Optional[str] = Field(default=None)
    # 含义：事件详细说明。
    # 用途：详情页、编辑页完整展示事件背景与说明。

    remark: Optional[str] = Field(default=None)
    # 含义：备注。
    # 用途：补充记录额外说明；前端若该字段有值，则自动显示“已备注”标签。

    # ===== 状态与标签 =====
    is_pinned: bool = Field(default=False, index=True)
    # 含义：是否置顶。
    # 用途：仅对“未解决”事项生效，控制列表置顶排序。

    status: str = Field(default="unresolved", index=True)
    # 含义：当前待办状态。
    # 约定值：unresolved(未解决) / resolved(已解决)
    # 用途：控制展示分组、操作按钮、统计数量。

    # ===== 处理过程 =====
    process_note: Optional[str] = Field(default=None)
    # 含义：处理过程 / 解决过程。
    # 用途：记录当前事项是如何被跟进、处理、解决的。
    # 规则：保存处理过程时不能为空；标记已解决时也必须至少填写一句说明。

    # ===== 创建人（登记人） =====
    created_by_user_id: int = Field(foreign_key="user.id")
    # 含义：登记人用户ID。
    # 用途：审计、关联用户、避免仅存名字带来的歧义。

    created_by_name: str
    # 含义：登记人显示名。
    # 用途：前端直接展示，不必每次联 User 表。

    # ===== 处理人 =====
    handled_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    # 含义：最后一次保存处理过程 / 标记已解决 / 改回未解决 的操作人ID。
    # 用途：责任留痕。

    handled_by_name: Optional[str] = Field(default=None)
    # 含义：最后处理人的显示名。
    # 用途：前端直接展示。

    # ===== 时间字段 =====
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    # 含义：登记时间。
    # 用途：默认筛选依据、列表排序、详情展示。

    updated_at: datetime = Field(default_factory=datetime.now, index=True)
    # 含义：最后更新时间。
    # 用途：只要记录被编辑、置顶、保存处理过程、状态变更，就更新该字段。

    resolved_at: Optional[datetime] = Field(default=None, index=True)
    # 含义：最近一次进入“已解决”状态的时间。
    # 用途：展示解决时间；如果已解决后再次修改处理过程，也会同步更新该时间。
    # 规则：改回未解决时清空该字段。

class HandoverTodoCustomerLink(SQLModel, table=True):
    """
    待办-顾客 关联表。
    一条记录表示：某个待办项关联了某一个顾客。
    这样可以支持“一个待办包含多个顾客”。
    """
    __tablename__ = "handovertodocustomerlink"
    __table_args__ = (
        UniqueConstraint("todo_id", "customer_id", name="uq_handover_todo_customer"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    todo_id: int = Field(foreign_key="handovertodo.id")
    # 含义：所属待办项ID。
    # 用途：定位该顾客关联到哪一条待办。

    customer_id: int = Field(foreign_key="customer.id")
    # 含义：被关联的顾客ID。
    # 用途：支持一个待办项挂多个顾客。

class FormedGameHandoverLink(SQLModel, table=True):
    """
    已组齐牌局 - 待办 关联表

    设计目标：
    1. 不修改 HandoverTodo 主表结构
    2. 一条已组齐牌局最多对应 1 条“备注同步类待办”
    3. 一条待办也只允许对应 1 条已组齐牌局来源
    4. 便于后续硬删除待办时同步清理关联关系
    """
    __tablename__ = "formedgamehandoverlink"
    __table_args__ = (
        # 一个牌局最多挂一条联动待办
        UniqueConstraint("game_id", name="uq_formedgamehandoverlink_game_id"),
        # 一条待办只允许对应一个牌局联动来源
        UniqueConstraint("todo_id", name="uq_formedgamehandoverlink_todo_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    game_id: int = Field(foreign_key="gamerecord.id", index=True)
    # 含义：来源牌局ID（必须是已组齐牌局）
    # 用途：已组齐区保存时，先根据 game_id 查是否已有对应待办

    todo_id: int = Field(foreign_key="handovertodo.id", index=True)
    # 含义：关联的待办ID
    # 用途：定位“这局牌当前对应的是哪一条待办”

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    # 含义：建立关联的时间
    # 用途：审计留痕；删除待办时也方便排查历史


class PublicTrafficLead(SQLModel, table=True):
    """
    公域流量池线索。
    同一微信号可来自多个端口，但同一端口下同一微信号只允许登记一次。
    转化状态不落表，由已组齐牌局全历史实时推导。
    """
    __tablename__ = "publictrafficlead"
    __table_args__ = (
        UniqueConstraint("source_port", "wechat_id", name="uq_publictrafficlead_source_wechat"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    source_port: str = Field(index=True)
    wechat_id: str = Field(index=True)
    intended_store_names_json: Optional[str] = Field(default=None)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    created_by: Optional[str] = Field(default=None, index=True)



# ===================== 新增：自主到店登记表 =====================
class SelfArrivalRecord(SQLModel, table=True):
    """
    自主到店登记表：
    记录“非牌局流程”产生的自主到店订单登记信息。
    该表按门店隔离展示，并纳入业绩统计中的“销售订单”口径。
    """
    __tablename__ = "selfarrivalrecord"

    id: Optional[int] = Field(default=None, primary_key=True)

    # ===== 归属信息 =====
    store_name: str = Field(index=True)
    # 含义：该登记记录属于哪个门店

    serial_number: int = Field(index=True)
    # 含义：月序号（同一门店、同一自然月内递增）

    room_name: str = Field(index=True)
    # 含义：预约包间

    order_date: date = Field(index=True)
    # 含义：订单开始时间对应的日期（用于按月统计、按日统计）

    order_start_time: str
    # 含义：订单开始时间，建议存 "YYYY-%m-%d %H:%M"

    # ===== 下单用户信息 =====
    customer_name: str
    # 含义：下单用户小程序名称 / 微信昵称

    customer_contact: str
    # 含义：下单用户手机号 / 微信号

    order_method: str = Field(index=True)
    # 含义：下单方式
    # 约定值：
    # 美团团购、抖音团购、美团预定、小程序端口预约、代客收款下单、代客验券下单

    # ===== 操作人信息 =====
    operator_user_id: int = Field(foreign_key="user.id", index=True)
    # 含义：谁点击“确定保存”

    operator_name: str = Field(index=True)
    # 含义：操作人显示名，前端直接展示

    # ===== 审计时间 =====
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)

# ===================== V3 员工管理模块：员工档案表 =====================
class EmployeeProfile(SQLModel, table=True):
    """
    员工扩展档案表。

    说明：
    1. User 表只负责登录账号、角色、是否停用；
    2. EmployeeProfile 负责员工业务档案和工资基础参数；
    3. 后续若某个员工基础工资、日薪、岗位不同，不需要改 User 表。
    """
    __tablename__ = "employeeprofile"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_employeeprofile_user_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    # 关联系统登录账号
    user_id: int = Field(foreign_key="user.id", index=True)

    # 冗余快照：防止员工改名后，历史工资档案展示混乱
    display_name_snapshot: str = Field(index=True)

    # 岗位：operator / supervisor / manager / admin 等，后续可扩展
    position: str = Field(default="operator", index=True)

    # 工资基础参数
    base_salary: float = Field(default=2800.0)              # 月基础工资
    normal_daily_salary: float = Field(default=107.0)       # 普通班次日薪
    hourly_salary: float = Field(default=11.74)             # 时薪
    bigmid_extra_salary: float = Field(default=25.0)        # 大中班额外补贴
    bigmid_daily_salary: float = Field(default=132.0)       # 大中班日薪

    # 入离职信息
    join_date: date = Field(default_factory=date.today, index=True)
    leave_date: Optional[date] = Field(default=None, index=True)

    remark: Optional[str] = None

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：团队表 =====================
class EmployeeTeam(SQLModel, table=True):
    """
    团队表。

    说明：
    1. 团队成员不能简单按 role != admin 判断；
    2. 管理员也可能属于某个团队；
    3. 团队奖金池、团队负责门店、团队考核都基于该表。
    """
    __tablename__ = "employeeteam"

    id: Optional[int] = Field(default=None, primary_key=True)

    name: str = Field(index=True)
    description: Optional[str] = None

    is_active: bool = Field(default=True, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class EmployeeTeamMember(SQLModel, table=True):
    """
    团队成员表。

    说明：
    1. 一名员工可以在不同时间加入/退出团队；
    2. 是否参与当月团队奖金，后续按 joined_at / left_at / is_active 判断；
    3. 不按 User.role 判断，所以管理员也可以被加入团队。
    """
    __tablename__ = "employeeteammember"
    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_employeeteammember_team_user"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    team_id: int = Field(foreign_key="employeeteam.id", index=True)
    user_id: int = Field(foreign_key="user.id", index=True)

    joined_at: date = Field(default_factory=date.today, index=True)
    left_at: Optional[date] = Field(default=None, index=True)

    is_active: bool = Field(default=True, index=True)
    remark: Optional[str] = None

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class TeamStoreAssignment(SQLModel, table=True):
    """
    团队负责门店表。

    说明：
    1. 第一版可以默认一个团队负责所有门店；
    2. 后续如果多个团队负责不同门店，不需要重构工资逻辑；
    3. store_name_snapshot 用于保留当时门店名称，避免门店改名影响历史展示。
    """
    __tablename__ = "teamstoreassignment"
    __table_args__ = (
        UniqueConstraint("team_id", "store_id", name="uq_teamstoreassignment_team_store"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    team_id: int = Field(foreign_key="employeeteam.id", index=True)
    store_id: int = Field(foreign_key="store.id", index=True)

    store_name_snapshot: str = Field(index=True)

    is_active: bool = Field(default=True, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：请假申请表 =====================
class EmployeeLeaveRequest(SQLModel, table=True):
    """
    请假申请表。

    说明：
    1. 员工提交请假申请；
    2. 管理员审批；
    3. 审批通过后再生成考勤记录和工资流水；
    4. 请假通过不影响全勤奖，但会按当天班次扣基础日薪；
    5. 休息日请假不扣款。
    """
    __tablename__ = "employeeleaverequest"

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)

    leave_date: date = Field(index=True)                  # 请假日期
    leave_end_date: Optional[date] = Field(default=None, index=True)  # 公休结束日期（普通请假为空）
    apply_date: date = Field(default_factory=date.today)  # 申请日期

    # 系统根据 ShiftSchedule 自动读取并保存快照
    shift_type: str = Field(default="off", index=True)    # early / mid / bigmid / night1 / night2 / off / public_rest
    leave_type: str = Field(default="leave", index=True)  # leave / retro_leave / public_rest
    shift_snapshot_json: Optional[str] = None             # 公休区间内原始班次快照

    reason: str
    remark: Optional[str] = None

    # pending_admin_review / pending / replacement_rejected_wait_employee /
    # force_leave_deducted / approved / approved_with_flexible / rejected / cancelled
    status: str = Field(default="pending", index=True)

    # 指定休班顶班人
    replacement_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    replacement_employee_name_snapshot: Optional[str] = Field(default=None, index=True)
    replacement_response: Optional[str] = Field(default=None, index=True)  # accepted / rejected
    replacement_response_at: Optional[datetime] = Field(default=None, index=True)
    flexible_replacement_snapshot_json: Optional[str] = None  # 机动顶班按日期保存：{date: {user_id, employee_name, shift_type, ...}}

    # 是否满足至少提前一天申请
    is_before_one_day: bool = Field(default=False, index=True)

    # 预计扣款与最终扣款分开，避免审批时管理员修正金额
    estimated_deduct_amount: float = Field(default=0.0)
    final_deduct_amount: float = Field(default=0.0)
    month_leave_count_snapshot: int = Field(default=1)
    trigger_personal_store_bonus_halve: bool = Field(default=False, index=True)

    approved_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = Field(default=None, index=True)
    approval_note: Optional[str] = None

    # 审批通过后关联生成的考勤记录和工资流水
    attendance_record_id: Optional[int] = Field(default=None, index=True)
    salary_flow_id: Optional[int] = Field(default=None, index=True)
    replacement_salary_flow_id: Optional[int] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：换班申请表 =====================
class EmployeeShiftSwapRequest(SQLModel, table=True):
    """员工之间的换班申请、确认与撤回记录。"""
    __tablename__ = "employeeshiftswaprequest"

    id: Optional[int] = Field(default=None, primary_key=True)

    applicant_user_id: int = Field(foreign_key="user.id", index=True)
    applicant_name_snapshot: str = Field(index=True)
    target_user_id: int = Field(foreign_key="user.id", index=True)
    target_name_snapshot: str = Field(index=True)

    swap_date: date = Field(index=True)
    applicant_original_shift_type: str = Field(index=True)
    target_original_shift_type: str = Field(index=True)

    # pending / rejected / active / cancel_pending / cancel_rejected / cancelled
    status: str = Field(default="pending", index=True)
    reason: Optional[str] = None
    remark: Optional[str] = None

    responded_at: Optional[datetime] = Field(default=None, index=True)
    cancel_requested_at: Optional[datetime] = Field(default=None, index=True)
    cancel_responded_at: Optional[datetime] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：时薪补贴申请表 =====================
class EmployeeHourlySubsidyRequest(SQLModel, table=True):
    """员工主动申请时薪补贴，由管理员审批后生成工资流水。"""
    __tablename__ = "employeehourlysubsidyrequest"

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)

    work_date: date = Field(index=True)
    apply_date: date = Field(default_factory=date.today, index=True)
    hours: int = Field(index=True)
    hourly_rate: float = Field(default=12.5)
    amount: float = Field(default=0.0)

    reason: Optional[str] = None
    remark: Optional[str] = None

    # pending / approved / rejected / cancelled
    status: str = Field(default="pending", index=True)

    approved_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = Field(default=None, index=True)
    approval_note: Optional[str] = None

    salary_flow_id: Optional[int] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：考勤事件表 =====================
class EmployeeAttendanceRecord(SQLModel, table=True):
    """
    员工考勤事件表。

    说明：
    1. 记录请假、补假、迟到、旷工、工作失误等事实；
    2. 请假和补假一般由 EmployeeLeaveRequest 审批通过后自动生成；
    3. 迟到、旷工、工作失误由管理员手动登记；
    4. 若产生扣款，需要同步生成 SalaryFlowRecord。
    """
    __tablename__ = "employeeattendancerecord"

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)

    event_date: date = Field(index=True)

    # leave / retro_leave / late / absent / mistake / other
    event_type: str = Field(index=True)

    # 当天班次快照：early / mid / bigmid / night1 / night2 / off
    shift_type: str = Field(default="off", index=True)

    reason: str
    remark: Optional[str] = None

    # pending / approved / rejected / recorded
    # 请假类可用 approved，迟到旷工类一般用 recorded
    status: str = Field(default="recorded", index=True)

    # 是否影响全勤奖：
    # 审批通过请假 = False；迟到/旷工通常 = True
    affect_full_attendance: bool = Field(default=False, index=True)

    # 本事件产生的扣款金额，正数存储，生成工资流水时转成负数
    deduct_amount: float = Field(default=0.0)

    # 是否已经生成工资流水，防止重复生成
    is_salary_generated: bool = Field(default=False, index=True)

    salary_flow_id: Optional[int] = Field(default=None, index=True)
    # 含义：关联生成的工资流水 ID。
    # 用途：审批通过请假、迟到扣款、旷工扣款等生成 SalaryFlowRecord 后，用这个字段记录对应流水。

    # 来源请假申请，可为空
    leave_request_id: Optional[int] = Field(default=None, foreign_key="employeeleaverequest.id", index=True)

    created_by_user_id: int = Field(foreign_key="user.id", index=True)
    created_by_name: str

    approved_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = Field(default=None, index=True)
    approval_note: Optional[str] = None

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：工资流水表 =====================
class SalaryFlowRecord(SQLModel, table=True):
    """
    工资流动记录表。

    说明：
    1. 这是“我的工资”页面的核心数据源；
    2. 所有加钱、扣钱、奖金、提成、补贴、修正都必须进入这张表；
    3. MonthlySalarySettlement 只做汇总，不替代工资流水；
    4. amount 正数表示加钱，负数表示扣钱。
    """
    __tablename__ = "salaryflowrecord"

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)

    salary_year: int = Field(index=True)
    salary_month: int = Field(index=True)

    # 这笔工资变动实际发生或归属的日期
    flow_date: date = Field(default_factory=date.today, index=True)

    # 大类：base_salary / personal_commission / team_commission / bonus /
    # deduction / attendance / manual_adjustment / replacement_work / settlement
    flow_category: str = Field(index=True)

    # 小类：monthly_base_salary / leave_deduct / retro_leave_deduct / late_deduct / personal_order_commission 等
    flow_type: str = Field(index=True)

    # 正数=加钱，负数=扣钱
    amount: float = Field(default=0.0)

    # 给员工看的简短标题
    title: str

    # 详细说明，例如“4月12日迟到20分钟，管理员登记扣款20元”
    description: Optional[str] = None

    # 来源类型：leave_request / attendance_record / salary_settlement / manual / team_assessment 等
    source_type: Optional[str] = Field(default=None, index=True)

    # 来源记录ID，可为空
    source_id: Optional[int] = Field(default=None, index=True)

    # 自动生成还是管理员手工录入
    is_auto: bool = Field(default=False, index=True)

    # 工资锁定后，对应流水不允许直接修改
    is_locked: bool = Field(default=False, index=True)

    # 是否在员工“我的工资”里展示
    is_visible_to_employee: bool = Field(default=True, index=True)

    created_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    created_by_name: Optional[str] = None

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class EmployeeWorkMistakeRecord(SQLModel, table=True):
    """管理员发布的员工工作失误记录，同步生成一条 mistake_deduct 工资流水。"""
    __tablename__ = "employeeworkmistakerecord"

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)

    mistake_date: date = Field(index=True)
    salary_year: int = Field(index=True)
    salary_month: int = Field(index=True)

    content: str
    deduct_amount: float = Field(default=0.0)

    # active / withdrawn / deleted
    status: str = Field(default="active", index=True)
    is_deleted: bool = Field(default=False, index=True)

    salary_flow_id: Optional[int] = Field(default=None, index=True)

    created_by_user_id: int = Field(foreign_key="user.id", index=True)
    created_by_name: str
    withdrawn_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    withdrawn_by_name: Optional[str] = None
    withdrawn_at: Optional[datetime] = Field(default=None, index=True)
    deleted_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    deleted_by_name: Optional[str] = None
    deleted_at: Optional[datetime] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：月度工资结算表 =====================
class MonthlySalarySettlement(SQLModel, table=True):
    """
    月度工资结算表。

    说明：
    1. 一名员工一个月份一条工资汇总；
    2. 汇总结果来自 SalaryFlowRecord；
    3. 真正的明细仍然看 SalaryFlowRecord；
    4. 锁定后不能直接改旧流水，只能新增工资修正流水。
    """
    __tablename__ = "monthlysalarysettlement"
    __table_args__ = (
        UniqueConstraint("user_id", "salary_year", "salary_month", name="uq_monthlysalary_user_month"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(foreign_key="user.id", index=True)
    employee_name_snapshot: str = Field(index=True)

    salary_year: int = Field(index=True)
    salary_month: int = Field(index=True)

    base_salary_total: float = Field(default=0.0)
    personal_commission_total: float = Field(default=0.0)
    personal_store_bonus_total: float = Field(default=0.0)
    team_commission_total: float = Field(default=0.0)
    bonus_total: float = Field(default=0.0)
    deduction_total: float = Field(default=0.0)
    manual_adjustment_total: float = Field(default=0.0)

    final_salary: float = Field(default=0.0)
    employee_social_security_amount: float = Field(default=0.0)
    social_security_amount: float = Field(default=0.0)

    # 本月个人订单总量：阶梯有效私域 + 新店保护期私域 + 自主到店
    personal_order_count: int = Field(default=0)

    team_id: Optional[int] = Field(default=None, foreign_key="employeeteam.id", index=True)
    team_name_snapshot: Optional[str] = None

    # draft / pending_employee_confirmation / confirmed / paid / locked
    status: str = Field(default="draft", index=True)

    calculated_at: Optional[datetime] = Field(default=None, index=True)

    employee_confirmed: bool = Field(default=False, index=True)
    employee_confirmed_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    employee_confirmed_by_name: Optional[str] = None
    employee_confirmed_at: Optional[datetime] = Field(default=None, index=True)
    # 管理员每次发送/重发待确认工资时清空；员工打开“我的工资”后写入。
    employee_confirmation_viewed_at: Optional[datetime] = Field(default=None, index=True)

    confirmed_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    confirmed_by_name: Optional[str] = None
    confirmed_at: Optional[datetime] = Field(default=None, index=True)

    paid_at: Optional[datetime] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：团队月度考核表 =====================
class TeamMonthlyAssessment(SQLModel, table=True):
    """
    团队月度考核表。

    说明：
    1. 团队奖金池 = 1000 × 团队成员数；
    2. 目标业绩池 = 团队奖金池 × 60%；
    3. 非结果性考核池 = 团队奖金池 × 40%；
    4. 团队零失误奖 1000 元是团队总额；
    5. 团队总奖金最终由团队成员平均分。
    """
    __tablename__ = "teammonthlyassessment"
    __table_args__ = (
        UniqueConstraint("team_id", "year", "month", name="uq_teammonthlyassessment_team_month"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    team_id: int = Field(foreign_key="employeeteam.id", index=True)
    team_name_snapshot: str = Field(index=True)

    year: int = Field(index=True)
    month: int = Field(index=True)

    team_member_count: int = Field(default=0)

    base_pool_amount: float = Field(default=0.0)          # 1000 × 团队人数
    target_pool_amount: float = Field(default=0.0)        # base_pool × 60%
    non_result_pool_amount: float = Field(default=0.0)    # base_pool × 40%

    responsible_store_count: int = Field(default=0)
    target_reached_store_count: int = Field(default=0)
    target_bonus_released_amount: float = Field(default=0.0)

    non_result_score: float = Field(default=100.0)
    non_result_release_rate: float = Field(default=1.0)
    non_result_bonus_amount: float = Field(default=0.0)

    zero_mistake_bonus_amount: float = Field(default=0.0)

    total_team_bonus_amount: float = Field(default=0.0)
    per_member_bonus_amount: float = Field(default=0.0)

    # draft / confirmed / locked
    status: str = Field(default="draft", index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class TeamAssessmentDeductionItem(SQLModel, table=True):
    """
    团队非结果性考核扣分明细表。

    说明：
    管理员逐条填写扣分项，TeamMonthlyAssessment.non_result_score 根据明细汇总得到。
    """
    __tablename__ = "teamassessmentdeductionitem"

    id: Optional[int] = Field(default=None, primary_key=True)

    assessment_id: int = Field(foreign_key="teammonthlyassessment.id", index=True)
    team_id: int = Field(foreign_key="employeeteam.id", index=True)

    deduct_date: date = Field(default_factory=date.today, index=True)

    deduct_points: float = Field(default=0.0)
    reason: str
    remark: Optional[str] = None

    created_by_user_id: int = Field(foreign_key="user.id", index=True)
    created_by_name: str

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：门店月目标快照表 =====================
class StoreMonthlyTargetSnapshot(SQLModel, table=True):
    """
    门店月目标快照表。

    说明：
    1. 门店自动目标按上月私域组局日均折算，并且不低于启用包间数 × 当月天数；
    2. 用快照保存历史月份目标，避免后续包间数量变化后影响历史统计；
    3. 激励白板和团队目标业绩考核都可以读取该表。
    """
    __tablename__ = "storemonthlytargetsnapshot"
    __table_args__ = (
        UniqueConstraint("store_id", "year", "month", name="uq_storemonthlytarget_store_month"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    store_id: int = Field(foreign_key="store.id", index=True)
    store_name_snapshot: str = Field(index=True)

    year: int = Field(index=True)
    month: int = Field(index=True)

    active_room_count: int = Field(default=0)
    days_in_month: int = Field(default=0)

    # 最终目标订单量；管理员手工调整后保留手工值。
    target_order_count: int = Field(default=0)

    # True 表示管理员手工调整过该月目标，后续刷新不再被自动目标覆盖。
    is_manual_target: bool = Field(default=False, index=True)

    # 实际订单量，仅统计已组齐的常规单 + 溢出单。
    actual_order_count: int = Field(default=0)

    is_reached: bool = Field(default=False, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== V3 员工管理模块：员工通知表 =====================
class EmployeeNotification(SQLModel, table=True):
    """
    员工通知表。

    说明：
    1. 第一版采用“每个接收人一条通知”的方式，便于独立标记已读；
    2. 管理员新增迟到/旷工扣款时，给其他员工生成通知；
    3. 前端后续通过轮询 unread 通知实现弹窗。
    """
    __tablename__ = "employeenotification"

    id: Optional[int] = Field(default=None, primary_key=True)

    # 接收通知的员工
    target_user_id: int = Field(foreign_key="user.id", index=True)
    target_user_name_snapshot: str = Field(index=True)

    title: str
    content: str

    # attendance_late / attendance_absent / salary_deduct / leave / other
    notification_type: str = Field(index=True)

    # 触发通知的员工，可为空
    related_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    related_user_name_snapshot: Optional[str] = None

    # 来源：attendance_record / salary_flow / leave_request / manual
    source_type: Optional[str] = Field(default=None, index=True)
    source_id: Optional[int] = Field(default=None, index=True)

    is_read: bool = Field(default=False, index=True)
    read_at: Optional[datetime] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== 当天门店工作内容 =====================
class DailyStoreWorkCompletion(SQLModel, table=True):
    __tablename__ = "dailystoreworkcompletion"
    __table_args__ = (UniqueConstraint("item_id", "user_id", name="uq_daily_work_completer"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="dailystoreworkitem.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    employee_name: str
    completed_at: datetime = Field(default_factory=datetime.now)


class DailyStoreWorkRule(SQLModel, table=True):
    __tablename__ = "dailystoreworkrule"
    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str
    shift_type: str
    content: str
    start_date: date
    end_date: Optional[date] = None
    is_active: bool = True
    is_deleted: bool = False
    assigned_by_user_id: int
    assigned_by_name: str
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)


class DailyStoreWorkItem(SQLModel, table=True):
    """
    管理员按门店派发的当天工作内容。
    """
    __tablename__ = "dailystoreworkitem"
    __table_args__ = (UniqueConstraint("rule_id", "work_date", name="uq_daily_work_rule_date_model"),)

    id: Optional[int] = Field(default=None, primary_key=True)

    store_name: str = Field(index=True)
    content: str
    work_date: Optional[date] = Field(default=None, index=True)
    shift_type: str = ""
    rule_id: Optional[int] = Field(default=None, index=True)
    is_deleted: bool = False

    # pending / completed
    status: str = Field(default="pending", index=True)

    assigned_by_user_id: int = Field(foreign_key="user.id", index=True)
    assigned_by_name: str = Field(index=True)
    assigned_at: datetime = Field(default_factory=datetime.now, index=True)

    completed_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    completed_by_name: Optional[str] = Field(default=None, index=True)
    completed_at: Optional[datetime] = Field(default=None, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


# ===================== 常见问题如何处理 =====================
class CommonIssue(SQLModel, table=True):
    """
    常见问题主表。
    """
    __tablename__ = "commonissue"

    id: Optional[int] = Field(default=None, primary_key=True)

    question: str = Field(index=True)
    is_pinned: bool = Field(default=False, index=True)

    created_by_user_id: int = Field(foreign_key="user.id", index=True)
    created_by_name: str = Field(index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)


class CommonIssueReasonSolution(SQLModel, table=True):
    """
    常见问题的原因-解决方法明细。
    """
    __tablename__ = "commonissuereasonsolution"

    id: Optional[int] = Field(default=None, primary_key=True)

    issue_id: int = Field(foreign_key="commonissue.id", index=True)
    reason: str
    solution: str
    sort_order: int = Field(default=0, index=True)

    created_at: datetime = Field(default_factory=datetime.now, index=True)
    updated_at: datetime = Field(default_factory=datetime.now, index=True)

class StoreAttendanceActivity(SQLModel, table=True):
    """每店每月独立的到店奖励配置，金额以分保存。"""
    __table_args__ = (UniqueConstraint("store_name", "month", name="uq_store_attendance_month"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str = Field(index=True)
    month: str = Field(index=True)
    enabled: bool = False
    rules_json: str = "[]"
    version: int = 1
    updated_by: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.now)


class InformationSyncPost(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    content: str
    author_id: int = Field(foreign_key="user.id", index=True)
    author_name: str
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    revision: int = 1
    updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None
    is_deleted: bool = False


class InformationSyncReceipt(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("post_id", "user_id", name="uq_information_sync_recipient"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    post_id: int = Field(foreign_key="informationsyncpost.id", index=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    recipient_name: str
    viewed_at: Optional[datetime] = None
    acknowledged_at: Optional[datetime] = Field(default=None, index=True)


class LostPropertyRecord(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    store_name: str = Field(index=True)
    owner_name: str = ""
    room_name: str = ""
    registered_on: date = Field(default_factory=date.today, index=True)
    registered_by_id: int = Field(foreign_key="user.id")
    registered_by_name: str
    storage_location: str
    item_description: str
    status: str = "待认领"
    version: int = 1
    created_at: datetime = Field(default_factory=datetime.now)


class LostPropertyStatusLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    record_id: int = Field(foreign_key="lostpropertyrecord.id", index=True)
    operator_id: int = Field(foreign_key="user.id")
    operator_name: str
    old_status: str
    new_status: str
    operated_at: datetime = Field(default_factory=datetime.now, index=True)


# =========== 函数定义 =============

def migrate_information_sync_fields(target_engine=None):
    with (target_engine or engine).begin() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(informationsyncpost)")}
        if not columns:
            return
        for name, ddl in {
            "revision": "INTEGER NOT NULL DEFAULT 1",
            "updated_at": "DATETIME",
            "updated_by": "VARCHAR",
            "is_deleted": "BOOLEAN NOT NULL DEFAULT 0",
        }.items():
            if name not in columns:
                conn.exec_driver_sql(f"ALTER TABLE informationsyncpost ADD COLUMN {name} {ddl}")


def create_db_and_tables():
    SQLModel.metadata.create_all(engine)
    migrate_information_sync_fields()

    migrate_store_room_settings_table()
    migrate_store_balance_fields()
    migrate_user_password_reset_fields()
    migrate_customer_soft_delete_fields()
    migrate_customer_store_link_table()
    migrate_customer_deposit_exemption_table()
    migrate_customer_complaint_record_table()
    migrate_complaint_rules()
    migrate_contact_customer_followup_table()
    migrate_store_wechat_restriction_event_table()
    migrate_cancelled_game_contact_snapshot_table()
    migrate_self_arrival_customer_table()
    migrate_new_customer_pull_record_table()
    migrate_game_record_table()
    migrate_game_payment_item_table()
    migrate_balance_accounting_fields()
    migrate_customer_play_type_stat_table()
    migrate_recommendation_prerequisite_tables()
    migrate_formed_game_handover_link_table()
    migrate_public_traffic_lead_table()
    migrate_brand_blacklist_entry_table()
    migrate_blacklist_bidirectional_records()
    migrate_user_table()
    migrate_employee_type_tables()
    migrate_shift_and_daily_salary_rules()

    # V3 员工管理模块初始化：
    # 1. 为已有账号补员工档案；
    # 2. 初始化默认团队；
    # 3. 不强行把所有员工加入团队，避免管理员被默认计入奖金池。
    migrate_employee_module_tables()
    # V3 员工管理模块：
    # 补充员工考勤表后续新增字段，避免旧库已有表时 create_all 不自动加列。
    migrate_employee_duty_session_table()
    migrate_employee_leave_request_table()
    migrate_employee_attendance_record_table()
    migrate_monthly_salary_settlement_table()
    migrate_store_monthly_target_snapshot_table()
    migrate_daily_store_work_item_table()
    migrate_common_issue_tables()
    initialize_mobile_handover_rules()

def _normalize_migration_text(value: Optional[str]) -> str:
    return (value or "").strip()


def migrate_customer_soft_delete_fields():
    """为顾客主表补充软删除字段，兼容旧库。"""
    with engine.begin() as conn:
        columns = conn.execute(text("PRAGMA table_info(customer)")).fetchall()
        existing_columns = {col[1] for col in columns}

        if "is_deleted" not in existing_columns:
            conn.execute(text("ALTER TABLE customer ADD COLUMN is_deleted BOOLEAN NOT NULL DEFAULT 0"))
        if "deleted_at" not in existing_columns:
            conn.execute(text("ALTER TABLE customer ADD COLUMN deleted_at DATETIME"))
        if "deleted_by" not in existing_columns:
            conn.execute(text("ALTER TABLE customer ADD COLUMN deleted_by TEXT"))

        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customer_is_deleted ON customer(is_deleted)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customer_deleted_at ON customer(deleted_at)"))


def migrate_customer_deposit_exemption_table():
    """创建顾客级免押表，并为旧数据库补齐索引。"""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS customerdepositexemption (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL,
                added_from_store TEXT,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                created_by TEXT,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                revoked_at DATETIME,
                revoked_by TEXT,
                CONSTRAINT uq_customerdepositexemption_customer_id UNIQUE (customer_id),
                FOREIGN KEY(customer_id) REFERENCES customer (id)
            )
        """))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_customerdepositexemption_customer_id
            ON customerdepositexemption (customer_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_customerdepositexemption_is_active
            ON customerdepositexemption (is_active)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_customerdepositexemption_added_from_store
            ON customerdepositexemption (added_from_store)
        """))


def migrate_customer_complaint_record_table():
    """
    客户异常行为及投诉记录表。
    独立承载投诉业务，避免给 GameRecord 大表加列迁移。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS customercomplaintrecord (
                id INTEGER PRIMARY KEY,
                store_name TEXT NOT NULL,
                complained_customer_id INTEGER,
                complained_nickname TEXT NOT NULL,
                complained_wechat_id TEXT NOT NULL,
                complainant_customer_id INTEGER,
                complainant_nickname TEXT NOT NULL,
                complainant_wechat_id TEXT NOT NULL,
                complaint_content TEXT NOT NULL,
                complaint_date DATE NOT NULL,
                source_game_id INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                created_by TEXT
            )
        """))
        for col_name in [
            "store_name",
            "complained_customer_id",
            "complained_wechat_id",
            "complainant_customer_id",
            "complainant_wechat_id",
            "complaint_date",
            "source_game_id",
            "created_at",
            "created_by",
        ]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_customercomplaintrecord_{col_name}
                ON customercomplaintrecord ({col_name})
            """))


def migrate_complaint_rules(db_engine=None, backup_dir=None):
    """获授权的一次性旧投诉清理：先完整备份被删行，失败则不删除。"""
    import json
    import os
    import uuid
    from pathlib import Path

    target_engine = db_engine if db_engine is not None else engine
    additions = {
        "complaint_kind": "TEXT NOT NULL DEFAULT ''",
        "complainant_user_id": "INTEGER", "related_customer_id": "INTEGER",
        "related_nickname": "TEXT NOT NULL DEFAULT ''", "related_wechat_id": "TEXT NOT NULL DEFAULT ''",
        "occurred_at": "DATETIME", "source_event_key": "TEXT", "revision": "INTEGER NOT NULL DEFAULT 1",
        "voided_at": "DATETIME", "voided_by": "TEXT",
    }
    with target_engine.begin() as conn:
        conn.execute(text("BEGIN IMMEDIATE"))
        columns = {r[1] for r in conn.execute(text("PRAGMA table_info(customercomplaintrecord)"))}
        for name, definition in additions.items():
            if name not in columns:
                conn.execute(text(f"ALTER TABLE customercomplaintrecord ADD COLUMN {name} {definition}"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_complaint_source_event ON customercomplaintrecord(source_event_key)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_complaint_kind_identity_time ON customercomplaintrecord(complaint_kind, complained_wechat_id, occurred_at)"))
        if conn.execute(text("SELECT id FROM complaintrulesactivation WHERE id=1")).first():
            return
        rows = [dict(r) for r in conn.execute(text("SELECT * FROM customercomplaintrecord")).mappings()]
        now = datetime.now()
        backup_path = ""
        if rows:
            base = Path(backup_dir) if backup_dir else Path(target_engine.url.database).resolve().parent / "backups" / "complaints"
            base.mkdir(parents=True, exist_ok=True)
            path = base / f"before-complaint-rules-{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.json"
            with path.open("x", encoding="utf-8") as output:
                json.dump({"created_at": now.isoformat(), "count": len(rows), "records": rows}, output, ensure_ascii=False, indent=2, default=str)
                output.flush()
                os.fsync(output.fileno())
            backup_path = str(path)
        conn.execute(text("DELETE FROM customercomplaintrecord"))
        conn.execute(text("INSERT INTO complaintrulesactivation(id, activated_at, removed_legacy_count, backup_path) VALUES (1,:now,:count,:path)"),
                     {"now":now, "count":len(rows), "path":backup_path})


def migrate_blacklist_bidirectional_records():
    """
    补齐顾客黑名单反向记录：
    A 拉黑 B 后，B 的黑名单中也展示 A，理由为“被A用户拉黑”。
    """
    with engine.begin() as conn:
        table_exists = conn.execute(
            text("""
                SELECT name
                FROM sqlite_master
                WHERE type='table' AND name='blacklist'
            """)
        ).fetchone()
        if not table_exists:
            return

        conn.execute(text("""
            INSERT INTO blacklist (initiator_id, target_id, reason, created_at)
            SELECT DISTINCT
                b.target_id,
                b.initiator_id,
                '被' || COALESCE(NULLIF(TRIM(c.nickname), ''), NULLIF(TRIM(c.wechat_id), ''), '该') || '用户拉黑',
                DATE('now')
            FROM blacklist b
            JOIN customer c ON c.id = b.initiator_id
            WHERE b.initiator_id != b.target_id
              AND NOT EXISTS (
                  SELECT 1
                  FROM blacklist r
                  WHERE r.initiator_id = b.target_id
                    AND r.target_id = b.initiator_id
              )
        """))


def migrate_shift_and_daily_salary_rules():
    """Remove legacy flexible shifts and apply the unified daily salary rules."""
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE shiftschedule
            SET shift_type = 'off'
            WHERE shift_type = 'flexible'
        """))
        conn.execute(text("""
            UPDATE employeeprofile
            SET normal_daily_salary = 107.0,
                bigmid_extra_salary = 25.0,
                bigmid_daily_salary = 132.0
        """))

def migrate_public_traffic_lead_table():
    """
    公域流量池线索表及查询索引。
    create_all 可创建新表；这里补齐旧库和高频筛选/去重索引。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS publictrafficlead (
                id INTEGER PRIMARY KEY,
                source_port TEXT NOT NULL,
                wechat_id TEXT NOT NULL,
                intended_store_names_json TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                created_by TEXT,
                CONSTRAINT uq_publictrafficlead_source_wechat UNIQUE (source_port, wechat_id)
            )
        """))
        columns = conn.execute(text("PRAGMA table_info(publictrafficlead)")).fetchall()
        column_names = {col[1] for col in columns}
        if "intended_store_names_json" not in column_names:
            conn.execute(text("ALTER TABLE publictrafficlead ADD COLUMN intended_store_names_json TEXT"))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_publictrafficlead_source_wechat
            ON publictrafficlead (source_port, wechat_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_publictrafficlead_created_at
            ON publictrafficlead (created_at)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_publictrafficlead_wechat_id
            ON publictrafficlead (wechat_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_publictrafficlead_source_port
            ON publictrafficlead (source_port)
        """))

def migrate_contact_customer_followup_table():
    """
    我的接触顾客跟进状态表，按微信号全局共享。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS contactcustomerfollowup (
                id INTEGER PRIMARY KEY,
                wechat_id TEXT NOT NULL,
                has_tag BOOLEAN NOT NULL DEFAULT 0,
                in_group_chat BOOLEAN NOT NULL DEFAULT 0,
                remark_updated BOOLEAN NOT NULL DEFAULT 0,
                remark TEXT,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT,
                CONSTRAINT uq_contactcustomerfollowup_wechat_id UNIQUE (wechat_id)
            )
        """))
        columns = conn.execute(text("PRAGMA table_info(contactcustomerfollowup)")).fetchall()
        column_names = {col[1] for col in columns}
        if "remark" not in column_names:
            conn.execute(text("ALTER TABLE contactcustomerfollowup ADD COLUMN remark TEXT"))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_contactcustomerfollowup_wechat_id
            ON contactcustomerfollowup (wechat_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_contactcustomerfollowup_updated_at
            ON contactcustomerfollowup (updated_at)
        """))


def migrate_store_wechat_restriction_event_table():
    """创建门店微信整体受限事件表，并兼容迁移为手动关闭。"""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS storewechatrestrictionevent (
                id INTEGER PRIMARY KEY,
                store_name TEXT NOT NULL,
                started_at DATETIME NOT NULL,
                expected_recovery_at DATETIME NOT NULL,
                closed_at DATETIME,
                closed_by_user_id INTEGER,
                closed_by_name TEXT,
                created_by_user_id INTEGER,
                created_by_name TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(created_by_user_id) REFERENCES user(id),
                FOREIGN KEY(closed_by_user_id) REFERENCES user(id)
            )
        """))
        columns = conn.execute(text(
            "PRAGMA table_info(storewechatrestrictionevent)"
        )).fetchall()
        column_names = {col[1] for col in columns}
        closed_at_added = "closed_at" not in column_names
        if closed_at_added:
            conn.execute(text(
                "ALTER TABLE storewechatrestrictionevent ADD COLUMN closed_at DATETIME"
            ))
        if "closed_by_user_id" not in column_names:
            conn.execute(text(
                "ALTER TABLE storewechatrestrictionevent ADD COLUMN closed_by_user_id INTEGER"
            ))
        if "closed_by_name" not in column_names:
            conn.execute(text(
                "ALTER TABLE storewechatrestrictionevent ADD COLUMN closed_by_name TEXT"
            ))
        if closed_at_added:
            # 仅把迁移时已经超过预计恢复时间的历史事件标记为关闭；
            # 尚未到期的旧事件转为手动关闭，避免部署时突然失效。
            conn.execute(text("""
                UPDATE storewechatrestrictionevent
                SET closed_at = expected_recovery_at,
                    closed_by_name = '系统（历史预计恢复时间）',
                    updated_at = COALESCE(updated_at, expected_recovery_at)
                WHERE closed_at IS NULL
                  AND DATETIME(expected_recovery_at) <= CURRENT_TIMESTAMP
            """))
        for col_name in [
            "store_name",
            "started_at",
            "expected_recovery_at",
            "closed_at",
            "closed_by_user_id",
            "closed_by_name",
            "created_by_user_id",
            "created_by_name",
            "created_at",
        ]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_storewechatrestrictionevent_{col_name}
                ON storewechatrestrictionevent ({col_name})
            """))


def migrate_cancelled_game_contact_snapshot_table():
    """创建未组齐牌局撤销前的接触顾客快照表；不回填历史撤销数据。"""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS cancelledgamecontactsnapshot (
                id INTEGER PRIMARY KEY,
                source_game_id INTEGER NOT NULL,
                source_player_index INTEGER NOT NULL,
                employee_name TEXT NOT NULL,
                store_name TEXT NOT NULL,
                nickname TEXT NOT NULL,
                wechat_id TEXT NOT NULL,
                reservation_time DATETIME NOT NULL,
                cancelled_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                cancelled_by TEXT
            )
        """))
        for col_name in [
            "source_game_id",
            "source_player_index",
            "employee_name",
            "store_name",
            "wechat_id",
            "reservation_time",
            "cancelled_at",
            "cancelled_by",
        ]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_cancelledgamecontactsnapshot_{col_name}
                ON cancelledgamecontactsnapshot ({col_name})
            """))


def migrate_self_arrival_customer_table():
    """
    自主到店用户池表。
    保存从已组齐牌局-自主到店登记同步出来的用户维度数据。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS selfarrivalcustomer (
                id INTEGER PRIMARY KEY,
                store_name TEXT NOT NULL,
                identity_key TEXT NOT NULL,
                app_nickname TEXT,
                phone TEXT,
                wechat_nickname TEXT,
                wechat_id TEXT,
                last_source_game_id INTEGER,
                last_arrival_at DATETIME NOT NULL,
                store_visit_count INTEGER NOT NULL DEFAULT 0,
                first_receptionist TEXT,
                receptionist TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT,
                CONSTRAINT uq_selfarrivalcustomer_store_identity UNIQUE (store_name, identity_key)
            )
            """))
        columns = conn.execute(text("PRAGMA table_info(selfarrivalcustomer)")).fetchall()
        column_names = {col[1] for col in columns}
        if "first_receptionist" not in column_names:
            conn.execute(text("ALTER TABLE selfarrivalcustomer ADD COLUMN first_receptionist TEXT"))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_selfarrivalcustomer_store_identity
            ON selfarrivalcustomer (store_name, identity_key)
        """))
        for col_name in [
            "store_name",
            "identity_key",
            "app_nickname",
            "phone",
            "wechat_id",
            "last_source_game_id",
            "last_arrival_at",
            "store_visit_count",
            "first_receptionist",
            "receptionist",
        ]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_selfarrivalcustomer_{col_name}
                ON selfarrivalcustomer ({col_name})
            """))


def migrate_new_customer_pull_record_table():
    """
    待拉新记录表。
    以来源牌局+玩家位去重，支持同一来源牌局多个替身号生成多条记录。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS newcustomerpullrecord (
                id INTEGER PRIMARY KEY,
                source_game_id INTEGER NOT NULL,
                source_player_index INTEGER NOT NULL,
                pull_employee TEXT NOT NULL,
                store_name TEXT NOT NULL,
                order_start_time DATETIME NOT NULL,
                room_name TEXT,
                game_type TEXT,
                customer_nickname TEXT,
                customer_wechat_id TEXT,
                has_tag BOOLEAN NOT NULL DEFAULT 0,
                in_group_chat BOOLEAN NOT NULL DEFAULT 0,
                remark_updated BOOLEAN NOT NULL DEFAULT 0,
                remark TEXT,
                transferred_to_team BOOLEAN NOT NULL DEFAULT 0,
                friend_request_not_approved_current_shift BOOLEAN NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT,
                CONSTRAINT uq_newcustomerpullrecord_source_slot UNIQUE (source_game_id, source_player_index)
            )
        """))
        columns = conn.execute(text("PRAGMA table_info(newcustomerpullrecord)")).fetchall()
        column_names = {col[1] for col in columns}
        if "remark" not in column_names:
            conn.execute(text("ALTER TABLE newcustomerpullrecord ADD COLUMN remark TEXT"))
        if "transferred_to_team" not in column_names:
            conn.execute(text("""
                ALTER TABLE newcustomerpullrecord
                ADD COLUMN transferred_to_team BOOLEAN NOT NULL DEFAULT 0
            """))
        if "friend_request_not_approved_current_shift" not in column_names:
            conn.execute(text("""
                ALTER TABLE newcustomerpullrecord
                ADD COLUMN friend_request_not_approved_current_shift BOOLEAN NOT NULL DEFAULT 0
            """))
        if "transferred_to_team" in column_names:
            conn.execute(text("""
                UPDATE newcustomerpullrecord
                SET transferred_to_team = 0
                WHERE transferred_to_team = 1
            """))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_newcustomerpullrecord_source_slot
            ON newcustomerpullrecord (source_game_id, source_player_index)
        """))
        for col_name in [
            "source_game_id",
            "pull_employee",
            "store_name",
            "order_start_time",
            "customer_wechat_id",
            "has_tag",
            "in_group_chat",
            "remark_updated",
            "friend_request_not_approved_current_shift",
        ]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_newcustomerpullrecord_{col_name}
                ON newcustomerpullrecord ({col_name})
            """))

def _migration_game_play_label(game: GameRecord) -> str:
    stakes = _normalize_migration_text(game.stakes)
    game_type = _normalize_migration_text(game.game_type)
    if not stakes or not game_type or stakes == "无" or game_type == "无":
        return ""
    return f"{stakes}{game_type}"

def _migration_game_played_at(game: GameRecord) -> datetime:
    raw_order_start = _normalize_migration_text(game.order_start_time)
    if raw_order_start:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
            try:
                return datetime.strptime(raw_order_start, fmt)
            except ValueError:
                pass

    record_date = game.record_date or date.today()
    start_time = _normalize_migration_text(game.start_time)
    if start_time:
        try:
            if len(start_time) >= 11 and "-" in start_time and ":" in start_time:
                return datetime.strptime(f"{record_date.year}-{start_time}", "%Y-%m-%d %H:%M")
            parsed_time = datetime.strptime(start_time[:5], "%H:%M").time()
            return datetime.combine(record_date, parsed_time)
        except Exception:
            pass

    return datetime.combine(record_date, time.min)

def _migration_game_player_wechats(game: GameRecord) -> List[str]:
    result = []
    seen = set()
    for wx in [
        game.player_1_wechat,
        game.player_2_wechat,
        game.player_3_wechat,
        game.player_4_wechat,
    ]:
        clean = _normalize_migration_text(wx)
        if not clean or clean in seen:
            continue
        seen.add(clean)
        result.append(clean)
    return result

MIGRATION_RECOMMENDATION_TIME_BUCKETS = (
    (0, 9),
    (9, 13),
    (13, 17),
    (17, 20),
    (20, 24),
)
RECOMMENDATION_DATE_TYPE_WORKDAY = "workday"
RECOMMENDATION_DATE_TYPE_WEEKEND = "weekend"
RECOMMENDATION_DATE_TYPE_HOLIDAY = "holiday"
RECOMMENDATION_SNAPSHOT_WINDOW_DAYS = 30

def _migration_recommendation_time_bucket(played_at: datetime) -> int:
    hour = int((played_at or datetime.min).hour)
    for idx, (start_hour, end_hour) in enumerate(MIGRATION_RECOMMENDATION_TIME_BUCKETS):
        if start_hour <= hour < end_hour:
            return idx
    return 0


def _recommendation_pool_time_bucket(played_at: datetime) -> int:
    """新版四段时间轴：早场、下午场、晚场、凌晨场。"""
    hour = int((played_at or datetime.min).hour)
    if 1 <= hour < 12:
        return 0
    if 12 <= hour < 17:
        return 1
    if 17 <= hour < 22:
        return 2
    return 3


def _recommendation_top_time_pools(time_counts: Dict[int, int]) -> List[int]:
    """Return time pools in the top two distinct positive count tiers, including ties."""
    top_count_tiers = sorted(
        {int(count or 0) for count in time_counts.values() if int(count or 0) > 0},
        reverse=True,
    )[:2]
    return [
        bucket
        for bucket, count in time_counts.items()
        if int(count or 0) in top_count_tiers
    ]

def _migration_recommendation_date_type(played_date: date, holiday_dates: set[date]) -> str:
    if played_date in holiday_dates:
        return RECOMMENDATION_DATE_TYPE_HOLIDAY
    if played_date.weekday() >= 5:
        return RECOMMENDATION_DATE_TYPE_WEEKEND
    return RECOMMENDATION_DATE_TYPE_WORKDAY

def _rebuild_recommendation_time_bucket_stats(session: Session) -> int:
    smoke_rows = session.exec(select(GameSmokeSetting)).all()
    smoke_by_game_id = {
        row.game_id: row.smoke_type
        for row in smoke_rows
        if row.game_id is not None and row.smoke_type in {"smoking", "non_smoking"}
    }

    stats: Dict[Tuple[str, str, str, str, int], Dict[str, Any]] = {}
    games = session.exec(
        select(GameRecord).where(
            GameRecord.status == "formed",
            GameRecord.record_source != "self_arrival"
        )
    ).all()

    for game in games:
        play_label = _migration_game_play_label(game)
        store_name = _normalize_migration_text(game.store_name)
        if not play_label or not store_name:
            continue

        played_at = _migration_game_played_at(game)
        time_bucket = _migration_recommendation_time_bucket(played_at)
        smoke_type = smoke_by_game_id.get(game.id or 0, "smoking")
        if smoke_type not in {"smoking", "non_smoking"}:
            smoke_type = "smoking"

        for wechat_id in _migration_game_player_wechats(game):
            key = (wechat_id, store_name, play_label, smoke_type, time_bucket)
            item = stats.setdefault(key, {"count": 0, "last_played_at": played_at})
            item["count"] += 1
            if played_at > item["last_played_at"]:
                item["last_played_at"] = played_at

    for row in session.exec(select(CustomerRecommendationTimeBucketStat)).all():
        session.delete(row)
    session.flush()

    now = datetime.now()
    for (wechat_id, store_name, play_label, smoke_type, time_bucket), item in stats.items():
        session.add(CustomerRecommendationTimeBucketStat(
            wechat_id=wechat_id,
            store_name=store_name,
            play_label=play_label,
            smoke_type=smoke_type,
            time_bucket=time_bucket,
            play_count=item["count"],
            last_played_at=item["last_played_at"],
            updated_at=now,
        ))

    return len(stats)

def _load_active_recommendation_holiday_dates(session: Session) -> set[date]:
    return {
        row.holiday_date
        for row in session.exec(
            select(RecommendationHolidayDate).where(RecommendationHolidayDate.is_active == True)
        ).all()
        if row.holiday_date
    }

def _build_recommendation_daily_snapshot_rows(
        session: Session,
        start_date: Optional[date] = None,
) -> Tuple[List[RecommendationDailySnapshot], int]:
    smoke_rows = session.exec(select(GameSmokeSetting)).all()
    smoke_by_game_id = {
        row.game_id: row.smoke_type
        for row in smoke_rows
        if row.game_id is not None and row.smoke_type in {"smoking", "non_smoking"}
    }
    holiday_dates = _load_active_recommendation_holiday_dates(session)

    stmt = select(GameRecord).where(
        GameRecord.status == "formed",
        GameRecord.record_source != "self_arrival",
    )
    if start_date:
        stmt = stmt.where(GameRecord.record_date >= start_date)

    stats: Dict[Tuple[date, str, str, str, str, str, int], Dict[str, Any]] = {}
    scanned_game_count = 0
    for game in session.exec(stmt).all():
        play_label = _migration_game_play_label(game)
        store_name = _normalize_migration_text(game.store_name)
        if not play_label or not store_name:
            continue

        played_at = _migration_game_played_at(game)
        stat_date = played_at.date()
        if start_date and stat_date < start_date:
            continue

        time_bucket = _migration_recommendation_time_bucket(played_at)
        date_type = _migration_recommendation_date_type(stat_date, holiday_dates)
        smoke_type = smoke_by_game_id.get(game.id or 0, "smoking")
        if smoke_type not in {"smoking", "non_smoking"}:
            smoke_type = "smoking"

        scanned_game_count += 1
        for wechat_id in _migration_game_player_wechats(game):
            key = (stat_date, wechat_id, store_name, play_label, smoke_type, date_type, time_bucket)
            item = stats.setdefault(key, {"count": 0, "last_played_at": played_at})
            item["count"] += 1
            if played_at > item["last_played_at"]:
                item["last_played_at"] = played_at

    snapshot_at = datetime.now()
    rows = [
        RecommendationDailySnapshot(
            stat_date=stat_date,
            wechat_id=wechat_id,
            store_name=store_name,
            play_label=play_label,
            smoke_type=smoke_type,
            date_type=date_type,
            time_bucket=time_bucket,
            play_count=item["count"],
            last_played_at=item["last_played_at"],
            snapshot_at=snapshot_at,
        )
        for (stat_date, wechat_id, store_name, play_label, smoke_type, date_type, time_bucket), item in stats.items()
    ]
    return rows, scanned_game_count

def _rebuild_recommendation_preference_snapshot(session: Session) -> int:
    for row in session.exec(select(RecommendationPreferenceSnapshot)).all():
        session.delete(row)
    session.flush()

    stats: Dict[Tuple[str, str, str, str, str, int], Dict[str, Any]] = {}
    for row in session.exec(select(RecommendationDailySnapshot)).all():
        key = (
            row.wechat_id,
            row.store_name,
            row.play_label,
            row.smoke_type,
            row.date_type,
            int(row.time_bucket or 0),
        )
        item = stats.setdefault(key, {"count": 0, "last_played_at": row.last_played_at})
        item["count"] += int(row.play_count or 0)
        if row.last_played_at and row.last_played_at > item["last_played_at"]:
            item["last_played_at"] = row.last_played_at

    snapshot_at = datetime.now()
    for (wechat_id, store_name, play_label, smoke_type, date_type, time_bucket), item in stats.items():
        session.add(RecommendationPreferenceSnapshot(
            wechat_id=wechat_id,
            store_name=store_name,
            play_label=play_label,
            smoke_type=smoke_type,
            date_type=date_type,
            time_bucket=time_bucket,
            play_count=item["count"],
            last_played_at=item["last_played_at"],
            snapshot_at=snapshot_at,
        ))

    return len(stats)

def rebuild_recommendation_snapshots(
        session: Session,
        *,
        start_date: Optional[date] = None,
        full_rebuild: bool = False,
) -> Dict[str, Any]:
    if full_rebuild:
        start_date = None

    if start_date:
        for row in session.exec(
            select(RecommendationDailySnapshot).where(
                RecommendationDailySnapshot.stat_date >= start_date
            )
        ).all():
            session.delete(row)
    else:
        for row in session.exec(select(RecommendationDailySnapshot)).all():
            session.delete(row)
    session.flush()

    daily_rows, scanned_game_count = _build_recommendation_daily_snapshot_rows(
        session,
        start_date=start_date,
    )
    for row in daily_rows:
        session.add(row)
    session.flush()

    preference_count = _rebuild_recommendation_preference_snapshot(session)
    snapshot_at = datetime.now()
    return {
        "start_date": start_date,
        "full_rebuild": full_rebuild,
        "scanned_game_count": scanned_game_count,
        "daily_snapshot_count": len(daily_rows),
        "preference_snapshot_count": preference_count,
        "snapshot_at": snapshot_at,
    }


def rebuild_recommendation_pool_snapshot(
        session: Session,
        *,
        as_of: Optional[datetime] = None,
        window_days: int = RECOMMENDATION_SNAPSHOT_WINDOW_DAYS,
) -> Dict[str, Any]:
    """按本门店近 30 天记录生成玩法分数、烟局、时间段三维推荐池。"""
    snapshot_at = as_of or datetime.now()
    window_end = snapshot_at.date()
    clean_window_days = max(1, int(window_days or RECOMMENDATION_SNAPSHOT_WINDOW_DAYS))
    window_start = window_end - timedelta(days=clean_window_days - 1)

    smoke_by_game_id = {
        row.game_id: row.smoke_type
        for row in session.exec(select(GameSmokeSetting)).all()
        if row.game_id is not None and row.smoke_type in {"smoking", "non_smoking"}
    }
    customers_by_wechat = {
        _normalize_migration_text(customer.wechat_id): customer
        for customer in session.exec(select(Customer)).all()
        if (
            customer.id is not None
            and not bool(getattr(customer, "is_deleted", False))
            and _normalize_migration_text(customer.wechat_id)
        )
    }

    stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
    games = session.exec(
        select(GameRecord).where(
            GameRecord.status == "formed",
            GameRecord.record_date >= window_start,
            GameRecord.record_date <= window_end,
        )
    ).all()
    scanned_game_count = 0
    for game in games:
        played_at = _migration_game_played_at(game)
        if played_at < datetime.combine(window_start, time.min) or played_at > snapshot_at:
            continue
        store_name = _normalize_migration_text(game.store_name)
        if not store_name:
            continue

        scanned_game_count += 1
        play_label = _migration_game_play_label(game)
        game_type = _normalize_migration_text(game.game_type)
        is_preference_game = _normalize_migration_text(game.record_source) != "self_arrival"
        smoke_type = smoke_by_game_id.get(game.id or 0, "smoking")
        if smoke_type not in {"smoking", "non_smoking"}:
            smoke_type = "smoking"
        time_bucket = _recommendation_pool_time_bucket(played_at)

        for wechat_id in _migration_game_player_wechats(game):
            customer = customers_by_wechat.get(wechat_id)
            if not customer:
                continue
            key = (store_name, wechat_id)
            item = stats.setdefault(key, {
                "customer_id": customer.id,
                "visit_count": 0,
                "last_visit_at": played_at,
                "play_counts": {},
                "smoke_counts": {"smoking": 0, "non_smoking": 0},
                "time_counts": {0: 0, 1: 0, 2: 0, 3: 0},
                "huansan_count": 0,
                "dingque_count": 0,
            })
            item["visit_count"] += 1
            if played_at > item["last_visit_at"]:
                item["last_visit_at"] = played_at
            # 自主到店属于真实到店，可更新30天次数和最近到店时间；
            # 但其记录通常没有可靠的玩法、烟局信息，不用于三个偏好池的归属计算。
            if not is_preference_game:
                continue
            item["smoke_counts"][smoke_type] += 1
            item["time_counts"][time_bucket] += 1
            if play_label:
                item["play_counts"][play_label] = item["play_counts"].get(play_label, 0) + 1
                if game_type == "换三":
                    item["huansan_count"] += 1
                elif game_type == "定缺":
                    item["dingque_count"] += 1

    # 删除和写入均在调度器同一事务内完成；失败会回滚，查询方仍看到上一版快照。
    session.exec(delete(RecommendationPoolSnapshot))
    session.exec(delete(RecommendationPoolSnapshotState))
    session.flush()

    pool_rows = 0
    active_customer_count = 0
    for (store_name, wechat_id), item in stats.items():
        last_visit_at = item["last_visit_at"]

        # 按完整的“分数＋玩法”比较次数，仅进入最多的规则池；并列最多时同时入池。
        max_play_count = max(item["play_counts"].values(), default=0)
        allowed_play_labels = [
            play_label
            for play_label, play_count in item["play_counts"].items()
            if play_count == max_play_count and play_count > 0
        ]
        if not allowed_play_labels:
            continue

        max_smoke_count = max(item["smoke_counts"].values())
        smoke_pools = [
            smoke_type
            for smoke_type, count in item["smoke_counts"].items()
            if count == max_smoke_count and count > 0
        ]
        time_pools = _recommendation_top_time_pools(item["time_counts"])
        if not smoke_pools or not time_pools:
            continue

        active_customer_count += 1
        for play_label in allowed_play_labels:
            for smoke_type in smoke_pools:
                for time_bucket in time_pools:
                    session.add(RecommendationPoolSnapshot(
                        customer_id=item["customer_id"],
                        wechat_id=wechat_id,
                        store_name=store_name,
                        play_label=play_label,
                        smoke_type=smoke_type,
                        time_bucket=time_bucket,
                        visit_count_30d=item["visit_count"],
                        play_count=item["play_counts"][play_label],
                        huansan_count=item["huansan_count"],
                        dingque_count=item["dingque_count"],
                        smoking_count=item["smoke_counts"]["smoking"],
                        non_smoking_count=item["smoke_counts"]["non_smoking"],
                        early_count=item["time_counts"][0],
                        afternoon_count=item["time_counts"][1],
                        evening_count=item["time_counts"][2],
                        overnight_count=item["time_counts"][3],
                        last_visit_at=last_visit_at,
                        window_start=window_start,
                        window_end=window_end,
                        snapshot_at=snapshot_at,
                    ))
                    pool_rows += 1

    session.add(RecommendationPoolSnapshotState(
        id=1,
        window_start=window_start,
        window_end=window_end,
        snapshot_at=snapshot_at,
        scanned_game_count=scanned_game_count,
        active_customer_count=active_customer_count,
        pool_snapshot_count=pool_rows,
    ))
    session.flush()
    return {
        "start_date": window_start,
        "window_end": window_end,
        "full_rebuild": True,
        "scanned_game_count": scanned_game_count,
        "daily_snapshot_count": 0,
        "preference_snapshot_count": pool_rows,
        "pool_snapshot_count": pool_rows,
        "active_customer_count": active_customer_count,
        "snapshot_at": snapshot_at,
    }


def refresh_recommendation_snapshots(
        session: Session,
        *,
        window_days: int = RECOMMENDATION_SNAPSHOT_WINDOW_DAYS,
        force_full: bool = False,
        as_of: Optional[datetime] = None,
) -> Dict[str, Any]:
    # 保留旧函数名供凌晨调度器和启动补偿调用；新版始终严格重建滚动窗口。
    return rebuild_recommendation_pool_snapshot(
        session,
        as_of=as_of,
        window_days=window_days,
    )

def migrate_customer_play_type_stat_table():
    """
    创建并首次回填顾客常玩玩法统计表。
    如果表中已有数据，则认为后续由增量逻辑维护，不再重复扫描历史牌局。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS customerplaytypestat (
                id INTEGER PRIMARY KEY,
                wechat_id TEXT NOT NULL,
                play_label TEXT NOT NULL,
                play_count INTEGER NOT NULL DEFAULT 0,
                last_played_at DATETIME NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_customer_play_type_stat UNIQUE (wechat_id, play_label)
            )
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_customerplaytypestat_wechat_id
            ON customerplaytypestat (wechat_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_customerplaytypestat_play_label
            ON customerplaytypestat (play_label)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_customerplaytypestat_play_count
            ON customerplaytypestat (play_count)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_customerplaytypestat_last_played_at
            ON customerplaytypestat (last_played_at)
        """))

        for col_name in ["status", "record_source", "player_1_wechat", "player_2_wechat", "player_3_wechat", "player_4_wechat"]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS idx_gamerecord_{col_name}
                ON gamerecord ({col_name})
            """))

    with Session(engine) as session:
        existing_count = session.exec(select(func.count(CustomerPlayTypeStat.id))).first() or 0
        if existing_count > 0:
            return

        stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
        games = session.exec(
            select(GameRecord).where(
                GameRecord.status == "formed",
                GameRecord.record_source != "self_arrival"
            )
        ).all()

        for game in games:
            label = _migration_game_play_label(game)
            if not label:
                continue
            played_at = _migration_game_played_at(game)
            for wx in _migration_game_player_wechats(game):
                key = (wx, label)
                item = stats.setdefault(key, {"count": 0, "last_played_at": played_at})
                item["count"] += 1
                if played_at > item["last_played_at"]:
                    item["last_played_at"] = played_at

        now = datetime.now()
        for (wechat_id, play_label), item in stats.items():
            session.add(CustomerPlayTypeStat(
                wechat_id=wechat_id,
                play_label=play_label,
                play_count=item["count"],
                last_played_at=item["last_played_at"],
                updated_at=now
            ))

        session.commit()
        print(f"已回填顾客常玩玩法统计 {len(stats)} 条")


def migrate_recommendation_prerequisite_tables():
    """
    智能推荐前置表：
    1. gamesmokesetting：牌局烟局设置，不改 GameRecord 大表；
    2. customerrecommendationblock：组局散客推荐屏蔽；
    3. 旧统计表继续保留，兼容已有数据库。
    4. recommendationpoolsnapshot：近 30 天三维推荐池快照。
    """
    time_bucket_version_key = "recommendation_time_bucket_version"
    time_bucket_version = "5_bucket_v1"
    snapshot_version_key = "recommendation_snapshot_version"
    snapshot_version = "recommendation_pool_v6"
    needs_time_bucket_rebuild = True
    needs_snapshot_full_rebuild = True

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS systemmigrationstate (
                key_name TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """))
        for sql in [
            "CREATE INDEX IF NOT EXISTS ix_gamesmokesetting_game_id ON gamesmokesetting (game_id)",
            "CREATE INDEX IF NOT EXISTS ix_gamesmokesetting_smoke_type ON gamesmokesetting (smoke_type)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationblock_customer_id ON customerrecommendationblock (customer_id)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationblock_store_name ON customerrecommendationblock (store_name)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationblock_mode ON customerrecommendationblock (mode)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationblock_hidden_until ON customerrecommendationblock (hidden_until)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationblock_is_active ON customerrecommendationblock (is_active)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_wechat_id ON customerrecommendationtimebucketstat (wechat_id)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_store_name ON customerrecommendationtimebucketstat (store_name)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_play_label ON customerrecommendationtimebucketstat (play_label)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_smoke_type ON customerrecommendationtimebucketstat (smoke_type)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_time_bucket ON customerrecommendationtimebucketstat (time_bucket)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_play_count ON customerrecommendationtimebucketstat (play_count)",
            "CREATE INDEX IF NOT EXISTS ix_customerrecommendationtimebucketstat_last_played_at ON customerrecommendationtimebucketstat (last_played_at)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationholidaydate_holiday_date ON recommendationholidaydate (holiday_date)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationholidaydate_is_active ON recommendationholidaydate (is_active)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_stat_date ON recommendationdailysnapshot (stat_date)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_wechat_id ON recommendationdailysnapshot (wechat_id)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_store_name ON recommendationdailysnapshot (store_name)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_play_label ON recommendationdailysnapshot (play_label)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_smoke_type ON recommendationdailysnapshot (smoke_type)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_date_type ON recommendationdailysnapshot (date_type)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_time_bucket ON recommendationdailysnapshot (time_bucket)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_play_count ON recommendationdailysnapshot (play_count)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationdailysnapshot_last_played_at ON recommendationdailysnapshot (last_played_at)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_wechat_id ON recommendationpreferencesnapshot (wechat_id)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_store_name ON recommendationpreferencesnapshot (store_name)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_play_label ON recommendationpreferencesnapshot (play_label)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_smoke_type ON recommendationpreferencesnapshot (smoke_type)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_date_type ON recommendationpreferencesnapshot (date_type)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_time_bucket ON recommendationpreferencesnapshot (time_bucket)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_play_count ON recommendationpreferencesnapshot (play_count)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpreferencesnapshot_last_played_at ON recommendationpreferencesnapshot (last_played_at)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_customer_id ON recommendationpoolsnapshot (customer_id)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_wechat_id ON recommendationpoolsnapshot (wechat_id)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_store_name ON recommendationpoolsnapshot (store_name)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_play_label ON recommendationpoolsnapshot (play_label)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_smoke_type ON recommendationpoolsnapshot (smoke_type)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_time_bucket ON recommendationpoolsnapshot (time_bucket)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_visit_count_30d ON recommendationpoolsnapshot (visit_count_30d)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_last_visit_at ON recommendationpoolsnapshot (last_visit_at)",
            "CREATE INDEX IF NOT EXISTS ix_recommendationpoolsnapshot_snapshot_at ON recommendationpoolsnapshot (snapshot_at)",
            "CREATE INDEX IF NOT EXISTS ix_recommendation_pool_lookup ON recommendationpoolsnapshot (store_name, play_label, smoke_type, time_bucket, visit_count_30d)",
        ]:
            conn.execute(text(sql))

        version_row = conn.execute(
            text("SELECT value FROM systemmigrationstate WHERE key_name = :key_name"),
            {"key_name": time_bucket_version_key}
        ).fetchone()
        # 旧5段时间轴表已退出智能推荐查询链路，不再为它执行昂贵的全量重建。
        needs_time_bucket_rebuild = False
        snapshot_version_row = conn.execute(
            text("SELECT value FROM systemmigrationstate WHERE key_name = :key_name"),
            {"key_name": snapshot_version_key}
        ).fetchone()
        needs_snapshot_full_rebuild = not snapshot_version_row or snapshot_version_row[0] != snapshot_version

    rebuilt_count = 0
    snapshot_result = None
    if needs_time_bucket_rebuild or needs_snapshot_full_rebuild:
        with Session(engine) as session:
            if needs_time_bucket_rebuild:
                rebuilt_count = _rebuild_recommendation_time_bucket_stats(session)
            if needs_snapshot_full_rebuild:
                snapshot_result = refresh_recommendation_snapshots(session, force_full=True)
            session.commit()

    with engine.begin() as conn:
        if needs_time_bucket_rebuild:
            conn.execute(
                text("DELETE FROM systemmigrationstate WHERE key_name = :key_name"),
                {"key_name": time_bucket_version_key}
            )
            conn.execute(
                text("""
                    INSERT INTO systemmigrationstate (key_name, value, updated_at)
                    VALUES (:key_name, :value, :updated_at)
                """),
                {
                    "key_name": time_bucket_version_key,
                    "value": time_bucket_version,
                    "updated_at": datetime.now(),
                }
            )
        if needs_snapshot_full_rebuild:
            conn.execute(
                text("DELETE FROM systemmigrationstate WHERE key_name = :key_name"),
                {"key_name": snapshot_version_key}
            )
            conn.execute(
                text("""
                    INSERT INTO systemmigrationstate (key_name, value, updated_at)
                    VALUES (:key_name, :value, :updated_at)
                """),
                {
                    "key_name": snapshot_version_key,
                    "value": snapshot_version,
                    "updated_at": datetime.now(),
                }
            )

    if needs_time_bucket_rebuild:
        print(f"已按新版智能推荐时间轴重建统计 {rebuilt_count} 条")
    if snapshot_result:
        print(
            "已构建智能推荐三维池快照 "
            f"{snapshot_result['pool_snapshot_count']} 条池成员 / "
            f"{snapshot_result['active_customer_count']} 个入池顾客门店组合"
        )

def migrate_brand_blacklist_entry_table():
    """
    新增品牌黑名单表：
    用于全品牌范围的统一封禁名单，不按门店隔离。
    """
    with engine.begin() as conn:
        table_exists = conn.execute(
            text("""
                SELECT name
                FROM sqlite_master
                WHERE type='table' AND name='brandblacklistentry'
            """)
        ).fetchone()

        if table_exists:
            return

        conn.execute(text("""
            CREATE TABLE brandblacklistentry (
                id INTEGER PRIMARY KEY,
                nickname TEXT NOT NULL,
                wechat_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,

                created_by_user_id INTEGER NOT NULL,
                created_by_name TEXT NOT NULL,

                updated_by_user_id INTEGER,
                updated_by_name TEXT,

                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                revoked_at DATETIME,

                CONSTRAINT uq_brand_blacklist_wechat_id UNIQUE (wechat_id),
                FOREIGN KEY (created_by_user_id) REFERENCES user (id),
                FOREIGN KEY (updated_by_user_id) REFERENCES user (id)
            )
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_brandblacklistentry_nickname
            ON brandblacklistentry (nickname)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_brandblacklistentry_wechat_id
            ON brandblacklistentry (wechat_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_brandblacklistentry_is_active
            ON brandblacklistentry (is_active)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_brandblacklistentry_created_at
            ON brandblacklistentry (created_at)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_brandblacklistentry_revoked_at
            ON brandblacklistentry (revoked_at)
        """))

        print("已创建 brandblacklistentry 表（品牌黑名单表）")

def migrate_store_balance_fields():
    """给旧门店表补充实时微信/支付宝余额及并发版本字段。"""
    with engine.begin() as conn:
        table_exists = conn.execute(text("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='store'
        """)).fetchone()
        if not table_exists:
            return

        col_names = {col[1] for col in conn.execute(text("PRAGMA table_info(store)")).fetchall()}
        alter_columns = [
            ("wechat_balance", "REAL NOT NULL DEFAULT 0"),
            ("alipay_balance", "REAL NOT NULL DEFAULT 0"),
            ("balance_version", "INTEGER NOT NULL DEFAULT 0"),
            ("balance_updated_at", "DATETIME"),
            ("balance_updated_by", "TEXT"),
        ]
        for col_name, col_type in alter_columns:
            if col_name not in col_names:
                conn.execute(text(f"ALTER TABLE store ADD COLUMN {col_name} {col_type}"))

        conn.execute(text("""
            UPDATE store
            SET wechat_balance = COALESCE(wechat_balance, 0),
                alipay_balance = COALESCE(alipay_balance, 0),
                balance_version = COALESCE(balance_version, 0)
        """))


def migrate_balance_accounting_fields():
    """
    为牌局、人情维护补充差额计账基准。
    首次迁移只把历史记录的现状记为基准，不把历史收支回算到初始为 0 的门店余额。
    """
    with engine.begin() as conn:
        game_exists = conn.execute(text("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='gamerecord'
        """)).fetchone()
        if game_exists:
            game_cols = {col[1] for col in conn.execute(text("PRAGMA table_info(gamerecord)")).fetchall()}
            game_alter_columns = [
                ("balance_accounting_initialized", "BOOLEAN NOT NULL DEFAULT 0"),
                ("balance_accounted_store_name", "TEXT"),
                ("balance_accounted_wechat", "REAL NOT NULL DEFAULT 0"),
                ("balance_accounted_alipay", "REAL NOT NULL DEFAULT 0"),
                ("balance_accounted_overflow_expense", "REAL NOT NULL DEFAULT 0"),
            ]
            for col_name, col_type in game_alter_columns:
                if col_name not in game_cols:
                    conn.execute(text(f"ALTER TABLE gamerecord ADD COLUMN {col_name} {col_type}"))

            conn.execute(text("""
                UPDATE gamerecord
                SET balance_accounted_store_name = store_name,
                    balance_accounted_wechat = CASE
                        WHEN status = 'formed'
                         AND (record_source = 'overflow' OR payment_method = '代客收款')
                        THEN CASE
                            WHEN store_name = '金牛万达店'
                             AND COALESCE((
                                SELECT SUM(ABS(COALESCE(gpi.amount, 0)))
                                FROM gamepaymentitem gpi
                                WHERE gpi.game_id = gamerecord.id
                             ), 0) > 0
                            THEN ROUND(COALESCE((
                                SELECT SUM(COALESCE(gpi.amount, 0))
                                FROM gamepaymentitem gpi
                                WHERE gpi.game_id = gamerecord.id
                                  AND gpi.payment_type IN (
                                      'enterprise_wechat',
                                      'normal_wechat_shuapai9725',
                                      'enterprise_wechat_red_packet_shuapai888'
                                  )
                            ), 0), 2)
                            ELSE ROUND(COALESCE(wechat_pay, 0), 2)
                        END
                        ELSE 0
                    END,
                    balance_accounted_alipay = CASE
                        WHEN status = 'formed'
                         AND (record_source = 'overflow' OR payment_method = '代客收款')
                        THEN CASE
                            WHEN store_name = '金牛万达店'
                             AND COALESCE((
                                SELECT SUM(ABS(COALESCE(gpi.amount, 0)))
                                FROM gamepaymentitem gpi
                                WHERE gpi.game_id = gamerecord.id
                             ), 0) > 0
                            THEN ROUND(COALESCE((
                                SELECT SUM(COALESCE(gpi.amount, 0))
                                FROM gamepaymentitem gpi
                                WHERE gpi.game_id = gamerecord.id
                                  AND gpi.payment_type = 'alipay'
                            ), 0), 2)
                            ELSE ROUND(COALESCE(Alipay, 0), 2)
                        END
                        ELSE 0
                    END,
                    balance_accounted_overflow_expense = CASE
                        WHEN status = 'formed' AND record_source = 'overflow'
                        THEN ROUND(COALESCE(room_fee, 0), 2)
                        ELSE 0
                    END,
                    balance_accounting_initialized = 1
                WHERE COALESCE(balance_accounting_initialized, 0) = 0
            """))
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_gamerecord_balance_accounting_initialized
                ON gamerecord(balance_accounting_initialized)
            """))
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_gamerecord_balance_accounted_store_name
                ON gamerecord(balance_accounted_store_name)
            """))

        maintenance_exists = conn.execute(text("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='maintenancerecord'
        """)).fetchone()
        if maintenance_exists:
            maintenance_cols = {
                col[1] for col in conn.execute(text("PRAGMA table_info(maintenancerecord)")).fetchall()
            }
            maintenance_alter_columns = [
                ("balance_accounting_initialized", "BOOLEAN NOT NULL DEFAULT 0"),
                ("balance_accounted_store_name", "TEXT"),
                ("balance_accounted_account", "TEXT"),
                ("balance_accounted_amount", "REAL NOT NULL DEFAULT 0"),
            ]
            for col_name, col_type in maintenance_alter_columns:
                if col_name not in maintenance_cols:
                    conn.execute(text(f"ALTER TABLE maintenancerecord ADD COLUMN {col_name} {col_type}"))

            conn.execute(text("""
                UPDATE maintenancerecord
                SET balance_accounted_store_name = store_name,
                    balance_accounted_account = CASE
                        WHEN LOWER(TRIM(COALESCE(payment_account, ''))) IN ('wechat', '微信')
                        THEN 'wechat'
                        WHEN LOWER(TRIM(COALESCE(payment_account, ''))) IN ('alipay', '支付宝')
                        THEN 'alipay'
                        ELSE 'legacy'
                    END,
                    balance_accounted_amount = ROUND(COALESCE(amount, 0), 2),
                    balance_accounting_initialized = 1
                WHERE COALESCE(balance_accounting_initialized, 0) = 0
            """))
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_maintenancerecord_balance_accounting_initialized
                ON maintenancerecord(balance_accounting_initialized)
            """))


def migrate_store_room_settings_table():
    """
    V3 门店/包间设置迁移：
    1. 保留 room.store_name 等旧字段；
    2. 只在新字段不存在时补列；
    3. 回填 created_at / updated_at / store_id 时只处理空值，避免覆盖旧数据。
    """
    with engine.begin() as conn:
        room_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='room'
        """)).fetchone()

        if not room_exists:
            return

        room_columns = conn.execute(text("PRAGMA table_info(room)")).fetchall()
        room_col_names = {col[1] for col in room_columns}

        alter_columns = [
            ("store_id", "INTEGER"),
            ("room_price", "REAL NOT NULL DEFAULT 0"),
            ("is_active", "BOOLEAN NOT NULL DEFAULT 1"),
            ("sort_order", "INTEGER NOT NULL DEFAULT 0"),
            ("created_at", "DATETIME"),
            ("updated_at", "DATETIME"),
        ]

        for col_name, col_type in alter_columns:
            if col_name not in room_col_names:
                conn.execute(text(f"""
                    ALTER TABLE room
                    ADD COLUMN {col_name} {col_type}
                """))

        now = datetime.now()

        conn.execute(text("""
            UPDATE room
            SET created_at = :now
            WHERE created_at IS NULL OR TRIM(CAST(created_at AS TEXT)) = ''
        """), {"now": now})

        conn.execute(text("""
            UPDATE room
            SET updated_at = :now
            WHERE updated_at IS NULL OR TRIM(CAST(updated_at AS TEXT)) = ''
        """), {"now": now})

        store_names = set()
        source_tables = [
            ("room", "store_name"),
            ("gamerecord", "store_name"),
            ("customerstorelink", "store_name"),
            ("maintenancerecord", "store_name"),
        ]

        for table_name, column_name in source_tables:
            table_exists = conn.execute(text("""
                SELECT name
                FROM sqlite_master
                WHERE type='table' AND name=:table_name
            """), {"table_name": table_name}).fetchone()
            if not table_exists:
                continue

            columns = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            if column_name not in {col[1] for col in columns}:
                continue

            rows = conn.execute(text(f"""
                SELECT DISTINCT TRIM({column_name})
                FROM {table_name}
                WHERE {column_name} IS NOT NULL
                  AND TRIM({column_name}) != ''
            """)).fetchall()
            store_names.update(row[0] for row in rows if row[0])

        for store_name in sorted(store_names):
            exists = conn.execute(text("""
                SELECT id
                FROM store
                WHERE name = :name
                LIMIT 1
            """), {"name": store_name}).fetchone()
            if exists:
                continue

            conn.execute(text("""
                INSERT INTO store
                (name, short_name, address, contact_phone, is_active, sort_order, remark, created_at, updated_at)
                VALUES (:name, NULL, NULL, NULL, 1, 0, :remark, :now, :now)
            """), {
                "name": store_name,
                "remark": "由历史数据自动迁移生成",
                "now": now,
            })

        if "store_name" in room_col_names:
            conn.execute(text("""
                UPDATE room
                SET store_id = (
                    SELECT s.id
                    FROM store s
                    WHERE s.name = room.store_name
                    LIMIT 1
                )
                WHERE (store_id IS NULL OR TRIM(CAST(store_id AS TEXT)) = '')
                  AND store_name IS NOT NULL
                  AND TRIM(store_name) != ''
            """))

        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_room_store_id ON room(store_id)"))
        if "store_name" in room_col_names:
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_room_store_name ON room(store_name)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_room_is_active ON room(is_active)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_room_sort_order ON room(sort_order)"))


def migrate_user_password_reset_fields():
    """
    V4 密码重置流程：
    只给 user 表补充密码重置相关字段，不改变用户 id 和历史业务关联。
    """
    with engine.begin() as conn:
        user_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='user'
        """)).fetchone()

        if not user_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(user)")).fetchall()
        col_names = {col[1] for col in columns}

        alter_columns = [
            ("must_change_password", "BOOLEAN NOT NULL DEFAULT 0"),
            ("password_reset_at", "DATETIME"),
            ("password_reset_by_user_id", "INTEGER"),
            ("password_reset_by_name", "TEXT"),
        ]

        for col_name, col_type in alter_columns:
            if col_name not in col_names:
                conn.execute(text(f"""
                    ALTER TABLE user
                    ADD COLUMN {col_name} {col_type}
                """))

        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_must_change_password ON user(must_change_password)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_password_reset_at ON user(password_reset_at)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_password_reset_by_user_id ON user(password_reset_by_user_id)"))


def migrate_customer_store_link_table():
    """
    兼容老数据库：
    1. 如果 customerstorelink 表没有 created_at，则自动补上
    2. 如果 created_at 为空，则回填今天
    3. 补充组局散客跟进字段
    """
    with engine.begin() as conn:
        # 检查表字段
        columns = conn.execute(text("PRAGMA table_info(customerstorelink)")).fetchall()
        col_names = [col[1] for col in columns]

        # 1. 补 created_at 字段
        if "created_at" not in col_names:
            conn.execute(text("ALTER TABLE customerstorelink ADD COLUMN created_at DATE"))
            conn.execute(text("UPDATE customerstorelink SET created_at = DATE('now') WHERE created_at IS NULL"))
            print("已为 customerstorelink 表补充 created_at 字段")

        alter_columns = [
            ("in_group_chat", "BOOLEAN NOT NULL DEFAULT 0"),
            ("has_tag", "BOOLEAN NOT NULL DEFAULT 0"),
            ("remark_updated", "BOOLEAN NOT NULL DEFAULT 0"),
            ("remark", "TEXT"),
            ("followup_updated_at", "DATETIME"),
            ("followup_updated_by", "TEXT"),
        ]
        for col_name, col_type in alter_columns:
            if col_name not in col_names:
                conn.execute(text(f"ALTER TABLE customerstorelink ADD COLUMN {col_name} {col_type}"))

        conn.execute(text("""
            UPDATE customerstorelink
            SET followup_updated_at = CURRENT_TIMESTAMP
            WHERE followup_updated_at IS NULL
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customerstorelink_in_group_chat ON customerstorelink(in_group_chat)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customerstorelink_has_tag ON customerstorelink(has_tag)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customerstorelink_remark_updated ON customerstorelink(remark_updated)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customerstorelink_followup_updated_at ON customerstorelink(followup_updated_at)"))

def migrate_game_record_table():
    """
    兼容旧版本 -> 当前版本 的 GameRecord 表结构升级。

    当前目标结构包含：
    1. player_1_note ~ player_4_note
    2. table_note
    3. order_start_time
    4. created_at
    5. updated_at
    6. updated_by
    7. record_source
    8. external_store_name   <-- 溢出单专用字段
    9. self_arrival_app_nickname / self_arrival_phone   <-- 自主到店专用字段

    迁移原则：
    - 有旧值就保留
    - 旧表没有该字段时，才补默认值
    - room_name / payment_method 保持可空
    - record_source 若旧表没有，则补 'normal'
    - external_store_name 若旧表没有，则补 NULL
    - 自主到店小程序资料字段若旧表没有，则补 NULL
    """

    with engine.begin() as conn:
        table_exists = conn.execute(
            text("""
                SELECT name
                FROM sqlite_master
                WHERE type='table' AND name='gamerecord'
            """)
        ).fetchone()

        if not table_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(gamerecord)")).fetchall()
        col_map = {
            col[1]: {
                "type": col[2],
                "notnull": col[3],
                "default": col[4],
                "pk": col[5],
            }
            for col in columns
        }

        required_new_cols = [
            "player_1_note",
            "player_2_note",
            "player_3_note",
            "player_4_note",
            "table_note",
            "order_start_time",
            "created_at",
            "updated_at",
            "updated_by",
            "record_source",
            "external_store_name",
            "order_end_time",
            "order_end_time_manually_set",
            "self_arrival_app_nickname",
            "self_arrival_phone",
        ]

        need_rebuild = False

        for c in required_new_cols:
            if c not in col_map:
                need_rebuild = True
                break

        # 若旧版本里 room_name / payment_method 是 NOT NULL，也需要重建为可空
        if (
            "room_name" in col_map and col_map["room_name"]["notnull"] == 1
        ) or (
            "payment_method" in col_map and col_map["payment_method"]["notnull"] == 1
        ):
            need_rebuild = True

        # ===== 不需要重建：只做补列 / 回填 =====
        if not need_rebuild:
            if "created_at" in col_map:
                conn.execute(text("""
                    UPDATE gamerecord
                    SET created_at = CURRENT_TIMESTAMP
                    WHERE created_at IS NULL
                """))

            if "updated_at" in col_map:
                conn.execute(text("""
                    UPDATE gamerecord
                    SET updated_at = CURRENT_TIMESTAMP
                    WHERE updated_at IS NULL
                """))

            if "record_source" in col_map:
                conn.execute(text("""
                    UPDATE gamerecord
                    SET record_source = 'normal'
                    WHERE record_source IS NULL OR TRIM(record_source) = ''
                """))

            if "order_end_time" in col_map and "order_start_time" in col_map:
                conn.execute(text("""
                    UPDATE gamerecord
                    SET order_end_time = strftime('%Y-%m-%d %H:%M', datetime(order_start_time, '+4 hours'))
                    WHERE order_start_time IS NOT NULL
                      AND TRIM(order_start_time) != ''
                      AND (order_end_time IS NULL OR TRIM(order_end_time) = '')
                """))

            if "order_end_time_manually_set" in col_map:
                conn.execute(text("""
                    UPDATE gamerecord
                    SET order_end_time_manually_set = 0
                    WHERE order_end_time_manually_set IS NULL
                """))

            # external_store_name 若列已存在，无需额外回填；保持 NULL 即可
            print("GameRecord 表结构已是目标结构，无需重建，仅完成空值回填。")
            return

        print("检测到 GameRecord 表需要迁移，开始重建...")

        # ===== 记录旧表中哪些列存在：有则保留，没有才补默认 =====
        has_old_player_1_note = "player_1_note" in col_map
        has_old_player_2_note = "player_2_note" in col_map
        has_old_player_3_note = "player_3_note" in col_map
        has_old_player_4_note = "player_4_note" in col_map
        has_old_table_note = "table_note" in col_map

        has_old_order_start_time = "order_start_time" in col_map
        has_old_order_end_time = "order_end_time" in col_map
        has_old_order_end_time_manually_set = "order_end_time_manually_set" in col_map
        has_old_created_at = "created_at" in col_map
        has_old_updated_at = "updated_at" in col_map
        has_old_updated_by = "updated_by" in col_map
        has_old_record_source = "record_source" in col_map
        has_old_external_store_name = "external_store_name" in col_map
        has_old_self_arrival_app_nickname = "self_arrival_app_nickname" in col_map
        has_old_self_arrival_phone = "self_arrival_phone" in col_map

        # 重命名旧表
        conn.execute(text("ALTER TABLE gamerecord RENAME TO gamerecord_old"))

        # 创建新表
        conn.execute(text("""
            CREATE TABLE gamerecord (
                id INTEGER PRIMARY KEY,

                store_name TEXT NOT NULL,
                serial_number INTEGER NOT NULL,
                record_date DATE NOT NULL,
                start_time TEXT NOT NULL,

                stakes TEXT NOT NULL,
                game_type TEXT NOT NULL,

                player_1 TEXT,
                player_2 TEXT,
                player_3 TEXT,
                player_4 TEXT,

                player_1_wechat TEXT,
                player_2_wechat TEXT,
                player_3_wechat TEXT,
                player_4_wechat TEXT,

                tags TEXT,

                player_1_note TEXT,
                player_2_note TEXT,
                player_3_note TEXT,
                player_4_note TEXT,
                table_note TEXT,

                external_store_name TEXT,

                room_name TEXT,
                payment_method TEXT,
                room_fee REAL NOT NULL DEFAULT 0,

                order_start_time TEXT,
                order_end_time TEXT,
                order_end_time_manually_set INTEGER NOT NULL DEFAULT 0,

                status TEXT NOT NULL DEFAULT 'unformed',
                record_source TEXT NOT NULL DEFAULT 'normal',
                self_arrival_app_nickname TEXT,
                self_arrival_phone TEXT,
                who_did TEXT,

                is_payAll INTEGER NOT NULL DEFAULT 0,
                wechat_pay REAL NOT NULL DEFAULT 0,
                Alipay REAL NOT NULL DEFAULT 0,

                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT
            )
        """))

        select_sql = f"""
            SELECT
                id,
                store_name,
                serial_number,
                record_date,
                start_time,
                stakes,
                game_type,
                player_1,
                player_2,
                player_3,
                player_4,
                player_1_wechat,
                player_2_wechat,
                player_3_wechat,
                player_4_wechat,
                tags,

                {"player_1_note" if has_old_player_1_note else "NULL"} AS player_1_note,
                {"player_2_note" if has_old_player_2_note else "NULL"} AS player_2_note,
                {"player_3_note" if has_old_player_3_note else "NULL"} AS player_3_note,
                {"player_4_note" if has_old_player_4_note else "NULL"} AS player_4_note,
                {"table_note" if has_old_table_note else "NULL"} AS table_note,

                {"external_store_name" if has_old_external_store_name else "NULL"} AS external_store_name,

                room_name,
                payment_method,
                COALESCE(room_fee, 0) AS room_fee,

                {"order_start_time" if has_old_order_start_time else "NULL"} AS order_start_time,
                {"order_end_time" if has_old_order_end_time else ("strftime('%Y-%m-%d %H:%M', datetime(order_start_time, '+4 hours'))" if has_old_order_start_time else "NULL")} AS order_end_time,
                {"COALESCE(order_end_time_manually_set, 0)" if has_old_order_end_time_manually_set else "0"} AS order_end_time_manually_set,

                COALESCE(status, 'unformed') AS status,
                {"COALESCE(record_source, 'normal')" if has_old_record_source else "'normal'"} AS record_source,
                {"self_arrival_app_nickname" if has_old_self_arrival_app_nickname else "NULL"} AS self_arrival_app_nickname,
                {"self_arrival_phone" if has_old_self_arrival_phone else "NULL"} AS self_arrival_phone,
                who_did,

                COALESCE(is_payAll, 0) AS is_payAll,
                COALESCE(wechat_pay, 0) AS wechat_pay,
                COALESCE(Alipay, 0) AS Alipay,

                {"COALESCE(created_at, CURRENT_TIMESTAMP)" if has_old_created_at else "CURRENT_TIMESTAMP"} AS created_at,
                {"COALESCE(updated_at, CURRENT_TIMESTAMP)" if has_old_updated_at else "CURRENT_TIMESTAMP"} AS updated_at,
                {"updated_by" if has_old_updated_by else "NULL"} AS updated_by

            FROM gamerecord_old
        """

        conn.execute(text(f"""
            INSERT INTO gamerecord (
                id,
                store_name,
                serial_number,
                record_date,
                start_time,
                stakes,
                game_type,
                player_1,
                player_2,
                player_3,
                player_4,
                player_1_wechat,
                player_2_wechat,
                player_3_wechat,
                player_4_wechat,
                tags,
                player_1_note,
                player_2_note,
                player_3_note,
                player_4_note,
                table_note,
                external_store_name,
                room_name,
                payment_method,
                room_fee,
                order_start_time,
                order_end_time,
                order_end_time_manually_set,
                status,
                record_source,
                self_arrival_app_nickname,
                self_arrival_phone,
                who_did,
                is_payAll,
                wechat_pay,
                Alipay,
                created_at,
                updated_at,
                updated_by
            )
            {select_sql}
        """))

        conn.execute(text("DROP TABLE gamerecord_old"))

        # ===== 索引重建 =====
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamerecord_record_source
            ON gamerecord (record_source)
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamerecord_created_at
            ON gamerecord (created_at)
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamerecord_updated_at
            ON gamerecord (updated_at)
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamerecord_external_store_name
            ON gamerecord (external_store_name)
        """))


def migrate_game_payment_item_table():
    """
    Payment detail table for store-specific expanded settlement channels.
    Existing GameRecord payment fields remain untouched for legacy data.
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS gamepaymentitem (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL,
                store_name VARCHAR NOT NULL,
                payment_type VARCHAR NOT NULL,
                amount REAL NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_by VARCHAR,
                CONSTRAINT uq_gamepaymentitem_game_type UNIQUE (game_id, payment_type),
                FOREIGN KEY(game_id) REFERENCES gamerecord (id)
            )
        """))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_gamepaymentitem_game_type
            ON gamepaymentitem (game_id, payment_type)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamepaymentitem_game_id
            ON gamepaymentitem (game_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamepaymentitem_store_name
            ON gamepaymentitem (store_name)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamepaymentitem_payment_type
            ON gamepaymentitem (payment_type)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_gamepaymentitem_store_type
            ON gamepaymentitem (store_name, payment_type)
        """))

def migrate_formed_game_handover_link_table():
    """
    兼容新增：
    为“已组齐牌局 - 待办”联动增加独立关联表。

    设计口径：
    1. 不修改 HandoverTodo 主表
    2. 用独立关联表记录 game_id <-> todo_id
    3. 一个 game_id 最多只允许对应一条待办
    4. 一个 todo_id 也只允许对应一个牌局来源
    """
    with engine.begin() as conn:
        table_exists = conn.execute(
            text("""
                SELECT name
                FROM sqlite_master
                WHERE type='table' AND name='formedgamehandoverlink'
            """)
        ).fetchone()

        if table_exists:
            return

        conn.execute(text("""
            CREATE TABLE formedgamehandoverlink (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL,
                todo_id INTEGER NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,

                CONSTRAINT uq_formedgamehandoverlink_game_id UNIQUE (game_id),
                CONSTRAINT uq_formedgamehandoverlink_todo_id UNIQUE (todo_id),

                FOREIGN KEY (game_id) REFERENCES gamerecord (id),
                FOREIGN KEY (todo_id) REFERENCES handovertodo (id)
            )
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_formedgamehandoverlink_game_id
            ON formedgamehandoverlink (game_id)
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_formedgamehandoverlink_todo_id
            ON formedgamehandoverlink (todo_id)
        """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_formedgamehandoverlink_created_at
            ON formedgamehandoverlink (created_at)
        """))

        print("已创建 formedgamehandoverlink 表（已组齐牌局-待办关联表）")

def migrate_user_table():
    """
    V3/V4 员工管理：为 user 表增加软删除、离职和展示过滤字段。
    """
    with engine.connect() as conn:
        columns = conn.execute(text("PRAGMA table_info(user)")).fetchall()
        existing_columns = {col[1] for col in columns}

        if "is_active" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN is_active BOOLEAN DEFAULT 1"))

        if "deleted_at" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN deleted_at DATETIME"))

        if "employment_status" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN employment_status VARCHAR DEFAULT 'active'"))
            conn.execute(text("""
                UPDATE user
                SET employment_status = CASE
                    WHEN COALESCE(is_active, 1) = 1 THEN 'active'
                    ELSE 'inactive'
                END
                WHERE employment_status IS NULL OR TRIM(employment_status) = ''
            """))

        if "resignation_date" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN resignation_date DATE"))

        if "resigned_at" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN resigned_at DATETIME"))

        if "resigned_by_user_id" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN resigned_by_user_id INTEGER"))

        if "resigned_by_name" not in existing_columns:
            conn.execute(text("ALTER TABLE user ADD COLUMN resigned_by_name VARCHAR"))

        if "hide_from_schedule_performance" not in existing_columns:
            conn.execute(text("""
                ALTER TABLE user 
                ADD COLUMN hide_from_schedule_performance BOOLEAN DEFAULT 0
            """))

        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_employment_status ON user (employment_status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_resignation_date ON user (resignation_date)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_resigned_at ON user (resigned_at)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_resigned_by_user_id ON user (resigned_by_user_id)"))

        conn.commit()


def migrate_employee_type_tables():
    """
    为账号补充当前员工类型，并初始化按月份生效的员工类型变更记录。
    """
    with engine.begin() as conn:
        columns = conn.execute(text("PRAGMA table_info(user)")).fetchall()
        existing_columns = {col[1] for col in columns}
        employee_type_added = "employee_type" not in existing_columns

        if employee_type_added:
            conn.execute(text("""
                ALTER TABLE user
                ADD COLUMN employee_type VARCHAR
            """))

            conn.execute(text("""
                UPDATE user
                SET employee_type = CASE
                    WHEN role = 'admin' THEN 'management'
                    ELSE 'regular'
                END
                WHERE employee_type IS NULL OR TRIM(employee_type) = ''
            """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_user_employee_type
            ON user (employee_type)
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS employeetypechangerecord (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                employee_name_snapshot VARCHAR NOT NULL,
                employee_type VARCHAR NOT NULL,
                effective_from DATE NOT NULL,
                changed_by_user_id INTEGER NOT NULL,
                changed_by_name VARCHAR NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES user (id),
                FOREIGN KEY (changed_by_user_id) REFERENCES user (id),
                CONSTRAINT uq_employee_type_change_user_month UNIQUE (user_id, effective_from)
            )
        """))
        for col_name in [
            "user_id",
            "employee_name_snapshot",
            "employee_type",
            "effective_from",
            "changed_by_user_id",
            "created_at",
            "updated_at",
        ]:
            conn.execute(text(f"""
                CREATE INDEX IF NOT EXISTS ix_employeetypechangerecord_{col_name}
                ON employeetypechangerecord ({col_name})
            """))

        conn.execute(text("""
            INSERT OR IGNORE INTO employeetypechangerecord (
                user_id,
                employee_name_snapshot,
                employee_type,
                effective_from,
                changed_by_user_id,
                changed_by_name,
                created_at,
                updated_at
            )
            SELECT
                id,
                display_name,
                COALESCE(NULLIF(TRIM(employee_type), ''), CASE WHEN role = 'admin' THEN 'management' ELSE 'regular' END),
                DATE('now', 'localtime', 'start of month'),
                id,
                '系统初始化',
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP
            FROM user
        """))


def migrate_daily_store_work_item_table(target_engine=None):
    """
    当天门店工作内容表。
    """
    with (target_engine or engine).begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS dailystoreworkitem (
                id INTEGER PRIMARY KEY,
                store_name VARCHAR NOT NULL,
                content VARCHAR NOT NULL,
                status VARCHAR NOT NULL DEFAULT 'pending',
                assigned_by_user_id INTEGER NOT NULL,
                assigned_by_name VARCHAR NOT NULL,
                assigned_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                completed_by_user_id INTEGER,
                completed_by_name VARCHAR,
                completed_at DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (assigned_by_user_id) REFERENCES user (id),
                FOREIGN KEY (completed_by_user_id) REFERENCES user (id)
            )
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_dailystoreworkitem_store_name
            ON dailystoreworkitem (store_name)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_dailystoreworkitem_status
            ON dailystoreworkitem (status)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_dailystoreworkitem_assigned_at
            ON dailystoreworkitem (assigned_at)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_dailystoreworkitem_assigned_by_user_id
            ON dailystoreworkitem (assigned_by_user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_dailystoreworkitem_completed_by_user_id
            ON dailystoreworkitem (completed_by_user_id)
        """))


    with (target_engine or engine).begin() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(dailystoreworkitem)")}
        for name, ddl in {"work_date": "DATE", "shift_type": "VARCHAR NOT NULL DEFAULT ''",
                          "rule_id": "INTEGER", "is_deleted": "BOOLEAN NOT NULL DEFAULT 0"}.items():
            if name not in columns:
                conn.exec_driver_sql(f"ALTER TABLE dailystoreworkitem ADD COLUMN {name} {ddl}")
        conn.exec_driver_sql("UPDATE dailystoreworkitem SET work_date = date(assigned_at) WHERE work_date IS NULL")
        conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_daily_work_rule_date ON dailystoreworkitem(rule_id, work_date) WHERE rule_id IS NOT NULL")


    DailyStoreWorkCompletion.__table__.create(target_engine or engine, checkfirst=True)
    with (target_engine or engine).begin() as conn:
        conn.exec_driver_sql("""
            INSERT OR IGNORE INTO dailystoreworkcompletion (item_id, user_id, employee_name, completed_at)
            SELECT id, completed_by_user_id, COALESCE(completed_by_name, ''),
                   COALESCE(completed_at, updated_at, assigned_at, CURRENT_TIMESTAMP)
            FROM dailystoreworkitem
            WHERE status = 'completed' AND completed_by_user_id IS NOT NULL
        """)


def migrate_common_issue_tables():
    """
    常见问题如何处理：问题主表和原因-解决方法明细表。
    """
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS commonissue (
                id INTEGER PRIMARY KEY,
                question VARCHAR NOT NULL,
                is_pinned BOOLEAN NOT NULL DEFAULT 0,
                created_by_user_id INTEGER NOT NULL,
                created_by_name VARCHAR NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (created_by_user_id) REFERENCES user (id)
            )
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_commonissue_question
            ON commonissue (question)
        """))
        columns = conn.execute(text("PRAGMA table_info(commonissue)")).fetchall()
        col_names = {col[1] for col in columns}
        if "is_pinned" not in col_names:
            conn.execute(text("ALTER TABLE commonissue ADD COLUMN is_pinned BOOLEAN NOT NULL DEFAULT 0"))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_commonissue_is_pinned
            ON commonissue (is_pinned)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_commonissue_created_by_user_id
            ON commonissue (created_by_user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_commonissue_updated_at
            ON commonissue (updated_at)
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS commonissuereasonsolution (
                id INTEGER PRIMARY KEY,
                issue_id INTEGER NOT NULL,
                reason VARCHAR NOT NULL,
                solution VARCHAR NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (issue_id) REFERENCES commonissue (id)
            )
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_commonissuereasonsolution_issue_id
            ON commonissuereasonsolution (issue_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_commonissuereasonsolution_sort_order
            ON commonissuereasonsolution (sort_order)
        """))

def migrate_employee_leave_request_table():
    """
    V3 员工请假表迁移：
    为“指定休班员工顶班确认”流程补充字段。
    """
    with engine.begin() as conn:
        table_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='employeeleaverequest'
        """)).fetchone()

        if not table_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(employeeleaverequest)")).fetchall()
        col_names = {col[1] for col in columns}

        alter_columns = [
            ("replacement_user_id", "INTEGER"),
            ("replacement_employee_name_snapshot", "VARCHAR"),
            ("replacement_response", "VARCHAR"),
            ("replacement_response_at", "DATETIME"),
            ("replacement_salary_flow_id", "INTEGER"),
        ]

        for col_name, col_type in alter_columns:
            if col_name not in col_names:
                conn.execute(text(f"""
                    ALTER TABLE employeeleaverequest
                    ADD COLUMN {col_name} {col_type}
                """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_replacement_user_id
            ON employeeleaverequest (replacement_user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_replacement_employee_name_snapshot
            ON employeeleaverequest (replacement_employee_name_snapshot)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_replacement_response
            ON employeeleaverequest (replacement_response)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_replacement_response_at
            ON employeeleaverequest (replacement_response_at)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_replacement_salary_flow_id
            ON employeeleaverequest (replacement_salary_flow_id)
        """))

        if "month_leave_count_snapshot" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeleaverequest
                ADD COLUMN month_leave_count_snapshot INTEGER NOT NULL DEFAULT 1
            """))

        if "trigger_personal_store_bonus_halve" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeleaverequest
                ADD COLUMN trigger_personal_store_bonus_halve INTEGER NOT NULL DEFAULT 0
            """))
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_trigger_personal_store_bonus_halve
                ON employeeleaverequest (trigger_personal_store_bonus_halve)
            """))

        if "leave_type" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeleaverequest
                ADD COLUMN leave_type TEXT NOT NULL DEFAULT 'leave'
            """))
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_leave_type
                ON employeeleaverequest (leave_type)
            """))

        if "leave_end_date" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeleaverequest
                ADD COLUMN leave_end_date DATE
            """))
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_employeeleaverequest_leave_end_date
                ON employeeleaverequest (leave_end_date)
            """))

        if "shift_snapshot_json" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeleaverequest
                ADD COLUMN shift_snapshot_json TEXT
            """))

        if "flexible_replacement_snapshot_json" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeleaverequest
                ADD COLUMN flexible_replacement_snapshot_json TEXT
            """))


def migrate_employee_duty_session_table():
    """
    员工上班/带店记录表迁移：
    补充午休明细 JSON，用于扣除午休在岗时长并展示午休异常。
    """
    with engine.begin() as conn:
        table_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='employeedutysession'
        """)).fetchone()

        if not table_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(employeedutysession)")).fetchall()
        col_names = {col[1] for col in columns}

        if "lunch_breaks_json" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeedutysession
                ADD COLUMN lunch_breaks_json TEXT
            """))

def migrate_employee_attendance_record_table():
    """
    V3 员工考勤表迁移：
    为 employeeattendancerecord 表补充 salary_flow_id 字段。

    原因：
    审批通过请假后，会同时生成 EmployeeAttendanceRecord 和 SalaryFlowRecord；
    salary_flow_id 用于让考勤记录能反查对应的工资流水。
    """
    with engine.begin() as conn:
        table_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='employeeattendancerecord'
        """)).fetchone()

        if not table_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(employeeattendancerecord)")).fetchall()
        col_names = {col[1] for col in columns}

        if "salary_flow_id" not in col_names:
            conn.execute(text("""
                ALTER TABLE employeeattendancerecord
                ADD COLUMN salary_flow_id INTEGER
            """))

            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_employeeattendancerecord_salary_flow_id
                ON employeeattendancerecord (salary_flow_id)
            """))

            print("已为 employeeattendancerecord 表补充 salary_flow_id 字段")


def migrate_monthly_salary_settlement_table():
    """
    V3 工资结算表迁移：
    为 monthlysalarysettlement 表补充社保字段。

    employee_social_security_amount：员工社保，公司缴纳部分，计入应发工资；
    social_security_amount：代缴社保，公司代个人缴纳部分，从实发工资中扣除；
    employee_confirmed_*：普通员工在“我的工资”中确认本月工资。
    """
    with engine.begin() as conn:
        table_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='monthlysalarysettlement'
        """)).fetchone()

        if not table_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(monthlysalarysettlement)")).fetchall()
        col_names = {col[1] for col in columns}

        if "employee_social_security_amount" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN employee_social_security_amount REAL NOT NULL DEFAULT 0
            """))
            print("已为 monthlysalarysettlement 表补充 employee_social_security_amount 字段")

        if "social_security_amount" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN social_security_amount REAL NOT NULL DEFAULT 0
            """))
            print("已为 monthlysalarysettlement 表补充 social_security_amount 字段")

        if "personal_store_bonus_total" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN personal_store_bonus_total REAL NOT NULL DEFAULT 0
            """))
            print("已为 monthlysalarysettlement 表补充 personal_store_bonus_total 字段")

        employee_confirmed_added = "employee_confirmed" not in col_names

        if employee_confirmed_added:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN employee_confirmed BOOLEAN NOT NULL DEFAULT 0
            """))
            print("已为 monthlysalarysettlement 表补充 employee_confirmed 字段")

        if "employee_confirmed_by_user_id" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN employee_confirmed_by_user_id INTEGER
            """))

        if "employee_confirmed_by_name" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN employee_confirmed_by_name VARCHAR
            """))

        if "employee_confirmed_at" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN employee_confirmed_at DATETIME
            """))

        if "employee_confirmation_viewed_at" not in col_names:
            conn.execute(text("""
                ALTER TABLE monthlysalarysettlement
                ADD COLUMN employee_confirmation_viewed_at DATETIME
            """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_monthlysalarysettlement_employee_confirmed
            ON monthlysalarysettlement (employee_confirmed)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_monthlysalarysettlement_employee_confirmed_by_user_id
            ON monthlysalarysettlement (employee_confirmed_by_user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_monthlysalarysettlement_employee_confirmed_at
            ON monthlysalarysettlement (employee_confirmed_at)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_monthlysalarysettlement_employee_confirmation_viewed_at
            ON monthlysalarysettlement (employee_confirmation_viewed_at)
        """))

        if employee_confirmed_added:
            conn.execute(text("""
                UPDATE monthlysalarysettlement
                SET employee_confirmed = 1,
                    employee_confirmed_by_name = COALESCE(employee_confirmed_by_name, '历史确认'),
                    employee_confirmed_at = COALESCE(employee_confirmed_at, confirmed_at, paid_at, calculated_at, updated_at)
                WHERE status IN ('confirmed', 'paid', 'locked')
                  AND employee_confirmed = 0
            """))

        # 新版简化流程中，员工确认即为最终确认并锁定。
        # 兼容旧流程里“员工已确认、仍等待管理员确认”的 draft 记录。
        conn.execute(text("""
            UPDATE monthlysalarysettlement
            SET status = 'confirmed'
            WHERE status = 'draft'
              AND employee_confirmed = 1
        """))

        salary_flow_table_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='salaryflowrecord'
        """)).fetchone()
        if salary_flow_table_exists:
            conn.execute(text("""
                UPDATE salaryflowrecord
                SET is_locked = 1
                WHERE EXISTS (
                    SELECT 1
                    FROM monthlysalarysettlement settlement
                    WHERE settlement.user_id = salaryflowrecord.user_id
                      AND settlement.salary_year = salaryflowrecord.salary_year
                      AND settlement.salary_month = salaryflowrecord.salary_month
                      AND settlement.employee_confirmed = 1
                      AND settlement.status IN ('confirmed', 'paid', 'locked')
                )
            """))


def migrate_store_monthly_target_snapshot_table():
    """为门店月目标快照补充管理员手工目标标记。"""
    with engine.begin() as conn:
        table_exists = conn.execute(text("""
            SELECT name
            FROM sqlite_master
            WHERE type='table' AND name='storemonthlytargetsnapshot'
        """)).fetchone()
        if not table_exists:
            return

        columns = conn.execute(text("PRAGMA table_info(storemonthlytargetsnapshot)")).fetchall()
        col_names = {col[1] for col in columns}
        if "is_manual_target" not in col_names:
            conn.execute(text("""
                ALTER TABLE storemonthlytargetsnapshot
                ADD COLUMN is_manual_target BOOLEAN NOT NULL DEFAULT 0
            """))
            # 旧版系统默认值是“启用包间数 × 当月天数 × 2”。与该值不同的历史快照
            # 视为管理员调整过，升级后继续保留，避免新自动公式覆盖人工目标。
            conn.execute(text("""
                UPDATE storemonthlytargetsnapshot
                SET is_manual_target = 1
                WHERE target_order_count != active_room_count * days_in_month * 2
            """))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_storemonthlytargetsnapshot_is_manual_target
            ON storemonthlytargetsnapshot (is_manual_target)
        """))


def migrate_employee_module_tables():
    """
    V3 员工管理模块初始化。

    注意：
    1. 新表由 SQLModel.metadata.create_all(engine) 自动创建；
    2. 这里不重复手写 CREATE TABLE，避免和 SQLModel 模型定义不一致；
    3. 这里主要做默认数据初始化：
       - 给已有 User 补 EmployeeProfile；
       - 初始化一个“默认团队”；
       - 不默认把所有人加入团队，后续由管理员在团队管理页选择。
    """
    with Session(engine) as session:
        # ===== 1. 为已有 User 补员工档案 =====
        users = session.exec(select(User).order_by(User.id)).all()

        for u in users:
            existing_profile = session.exec(
                select(EmployeeProfile).where(EmployeeProfile.user_id == u.id)
            ).first()

            if existing_profile:
                continue

            # position 仅作为员工业务岗位，不直接等同于登录权限 role
            position = "admin" if u.role == "admin" else "operator"

            session.add(EmployeeProfile(
                user_id=u.id,
                display_name_snapshot=u.display_name,
                position=position,
                base_salary=2800.0,
                normal_daily_salary=107.0,
                hourly_salary=11.74,
                bigmid_extra_salary=25.0,
                bigmid_daily_salary=132.0,
                join_date=date.today(),
                remark="系统初始化自动创建员工档案"
            ))

        # ===== 2. 初始化默认团队 =====
        default_team = session.exec(
            select(EmployeeTeam).where(EmployeeTeam.name == "默认团队")
        ).first()

        if not default_team:
            session.add(EmployeeTeam(
                name="默认团队",
                description="V3员工管理模块初始化团队。团队成员后续由管理员手动维护，可包含管理员。",
                is_active=True
            ))

        session.commit()

        print("员工管理模块表结构已检查，员工档案和默认团队已初始化。")


def initialize_mobile_handover_rules():
    """新功能首次启用时提供一个可编辑但默认未启用的规则。"""
    with Session(engine) as session:
        existing = session.exec(
            select(MobileHandoverRule).order_by(MobileHandoverRule.id)
        ).first()
        if existing:
            return
        session.add(MobileHandoverRule(name="默认规则1"))
        session.commit()

def get_session():
    with Session(engine) as session:
        yield session

def get_visible_employee_names_for_month(
    session: Session,
    year: int,
    month: int
) -> List[str]:
    """
    V3 员工管理联动规则：
    1. 在职员工：始终展示；
    2. 已停用员工：展示到停用月份为止；
       例如 2026-04-24 停用，则 2026年4月仍展示，2026年5月开始不展示。
    """
    month_start = date(year, month, 1)

    users = session.exec(
        select(User).order_by(User.id)
    ).all()

    visible_names = []

    for u in users:
        # 被设置为隐藏展示的账号：仍可登录，但不进入排班表和各班次业绩展示
        if getattr(u, "hide_from_schedule_performance", False):
            continue

        is_active = getattr(u, "is_active", True)

        if is_active:
            visible_names.append(u.display_name)
            continue

        deleted_at = getattr(u, "deleted_at", None)
        if not deleted_at:
            continue

        if isinstance(deleted_at, str):
            parsed = None
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    parsed = datetime.strptime(deleted_at[:19], fmt)
                    break
                except Exception:
                    pass
            if not parsed:
                continue
            deleted_at = parsed

        deleted_month_start = date(deleted_at.year, deleted_at.month, 1)

        if month_start <= deleted_month_start:
            visible_names.append(u.display_name)

    return list(dict.fromkeys(visible_names))

def get_month_date_range(year: int, month: int) -> Tuple[date, date]:
    """
    返回某年某月的 [month_start, next_month_start) 日期范围（左闭右开）。
    用 date 类型过滤最稳，不受时间边界影响。
    """
    month_start = date(year, month, 1)
    if month == 12:
        month_end = date(year + 1, 1, 1)
    else:
        month_end = date(year, month + 1, 1)
    return month_start, month_end


def get_manager_performance_stats(
    session: Session,
    store_name: str,
    year: int,
    month: int,
) -> Dict[str, Any]:
    """
    店长业绩月度总结统计（按操作员聚合），返回给前端画图。

    返回：
    {
      "operators": [...],
      "tables": [...],
      "private_tables": [...],
      "self_arrival_tables": [...],
      "totals": {"tables": int, "private_tables": int, "self_arrival_tables": int}
    }
    """
    month_start, month_end = get_month_date_range(year, month)

    # who_did 为空时归为“未标注”
    operator_col = func.coalesce(GameRecord.who_did, "未标注").label("operator")

    # 1) 销售订单数 = 私域组局桌数 + 自主到店桌数

    # 1.1 私域组局：常规单 + 溢出单（排除自主到店单）
    private_formed_stmt = (
        select(
            operator_col,
            func.count(GameRecord.id).label("cnt"),
        )
        .where(GameRecord.store_name == store_name)
        .where(GameRecord.status == "formed")
        .where(func.coalesce(GameRecord.record_source, "normal") != "self_arrival")
        .where(GameRecord.record_date >= month_start)
        .where(GameRecord.record_date < month_end)
        .group_by(operator_col)
    )
    private_formed_rows = session.exec(private_formed_stmt).all()
    private_map = {r.operator: int(r.cnt) for r in private_formed_rows}

    # 1.2 自主到店：新口径来自 GameRecord.record_source=self_arrival
    self_arrival_game_stmt = (
        select(
            operator_col,
            func.count(GameRecord.id).label("cnt"),
        )
        .where(GameRecord.store_name == store_name)
        .where(GameRecord.status == "formed")
        .where(GameRecord.record_source == "self_arrival")
        .where(GameRecord.record_date >= month_start)
        .where(GameRecord.record_date < month_end)
        .group_by(operator_col)
    )
    self_arrival_game_rows = session.exec(self_arrival_game_stmt).all()
    self_arrival_map = {r.operator: int(r.cnt) for r in self_arrival_game_rows}

    # 1.3 兼容旧自主到店登记表
    self_arrival_stmt = (
        select(
            func.coalesce(SelfArrivalRecord.operator_name, "未标注").label("operator"),
            func.count(SelfArrivalRecord.id).label("cnt"),
        )
        .where(SelfArrivalRecord.store_name == store_name)
        .where(SelfArrivalRecord.order_date >= month_start)
        .where(SelfArrivalRecord.order_date < month_end)
        .group_by(func.coalesce(SelfArrivalRecord.operator_name, "未标注"))
    )
    self_arrival_rows = session.exec(self_arrival_stmt).all()
    for r in self_arrival_rows:
        self_arrival_map[r.operator] = self_arrival_map.get(r.operator, 0) + int(r.cnt)

    # 1.4 合并为销售订单总数
    sales_order_map = {}
    all_sales_ops = set(private_map.keys()) | set(self_arrival_map.keys())
    for op in all_sales_ops:
        sales_order_map[op] = private_map.get(op, 0) + self_arrival_map.get(op, 0)

    # V3 员工管理联动：
    # 在职员工始终展示；已停用员工只展示到停用月份为止，下个月开始不展示
    visible_operator_names = set(
        get_visible_employee_names_for_month(session, year, month)
    )

    raw_operators = sorted(sales_order_map.keys())

    operators = [
        op for op in raw_operators
        if op in visible_operator_names
    ]

    tables = [sales_order_map.get(op, 0) for op in operators]
    private_tables = [private_map.get(op, 0) for op in operators]
    self_arrival_tables = [self_arrival_map.get(op, 0) for op in operators]

    totals = {
        "tables": int(sum(tables)),
        "private_tables": int(sum(private_tables)),
        "self_arrival_tables": int(sum(self_arrival_tables)),
    }

    return {
        "operators": operators,
        "tables": tables,
        "private_tables": private_tables,
        "self_arrival_tables": self_arrival_tables,
        "totals": totals,
        "month_start": month_start,  # 便于前端展示（可选）
        "month_end": month_end,      # 便于前端展示（可选）
    }


def get_shift_performance_stats(
    session: Session,
    year: int,
    month: int,
) -> Dict[str, Any]:
    """
    获取“各班次业绩”页面所需数据（不按门店隔离）。

    统计规则：
    1. 只要 who_did 是该店长，就算该店长业绩，不区分门店；
    2. 统计项：
       - 私域组局：status='formed' 且 record_source 非 self_arrival 的桌数
       - 自然到店：record_source='self_arrival' 的桌数，并兼容旧 SelfArrivalRecord
    3. 若某天是“休息(off/公休)”，则该天产生的业绩统一并入前一天；
       班次行始终展示当天真实排班，不因次日休息而改写为晚1班。
    """
    month_start, month_end = get_month_date_range(year, month)
    _, days_in_month = calendar.monthrange(year, month)
    day_list = [date(year, month, d) for d in range(1, days_in_month + 1)]

    # 为了处理“1号休息 -> 归到上个月最后一天晚班”的情况，这里把前一天也纳入排班查询范围
    prev_day = month_start.replace(day=1)
    from datetime import timedelta
    prev_day = prev_day - timedelta(days=1)

    # 1) 参与统计的员工
    # V3 员工管理联动：
    # 在职员工始终展示；已停用员工只展示到停用月份为止，下个月开始不展示
    operator_names = get_visible_employee_names_for_month(session, year, month)

    # 2) 读取排班（多查前一天，便于处理月初休息日归前一天）
    shift_rows = session.exec(
        select(ShiftSchedule).where(
            ShiftSchedule.work_date >= prev_day,
            ShiftSchedule.work_date < month_end
        )
    ).all()
    shift_map = {
        (r.operator_name, r.work_date): normalize_shift_type(r.shift_type)
        for r in shift_rows
    }
    rest_shift_types = {"off", "public_rest"}

    # 3) 查询本月所有已组齐牌局（不按门店过滤）
    games = session.exec(
        select(GameRecord).where(
            GameRecord.status == "formed",
            GameRecord.record_date >= month_start,
            GameRecord.record_date < month_end
        )
    ).all()
    # 4) 查询本月所有自然登记牌局（不按门店过滤）
    self_arrival_records = session.exec(
        select(SelfArrivalRecord).where(
            SelfArrivalRecord.order_date >= month_start,
            SelfArrivalRecord.order_date < month_end
        )
    ).all()

    game_names = set([g.who_did for g in games if g.who_did])
    self_arrival_names = set([r.operator_name for r in self_arrival_records if r.operator_name])

    hidden_names = set()
    all_users = session.exec(select(User).order_by(User.id)).all()
    for u in all_users:
        if getattr(u, "hide_from_schedule_performance", False):
            hidden_names.add(u.display_name)

    extra_names = sorted(list((game_names | self_arrival_names) - set(operator_names) - hidden_names))
    operator_names.extend(extra_names)

    # 4) 初始化“最终归属日期”的逐日统计
    # 注意：这里存的是“业绩最终应该落在哪一天那一列”
    operator_daily_orders = {}
    operator_daily_private_orders = {}
    operator_daily_self_arrival_orders = {}

    for name in operator_names:
        for d in day_list:
            operator_daily_orders[(name, d)] = 0
            operator_daily_private_orders[(name, d)] = 0
            operator_daily_self_arrival_orders[(name, d)] = 0

    # 5) 核心归属逻辑：
    #    如果当天排班是 off，则业绩归到前一天；并且前一天在表头班次显示为晚班
    for g in games:
        if not g.who_did:
            continue

        operator_name = g.who_did
        raw_date = g.record_date

        assigned_shift = shift_map.get((operator_name, raw_date), "off")

        # 默认归属当天
        target_date = raw_date

        # 如果当天是休息，则业绩归到前一天晚班
        if assigned_shift in rest_shift_types:
            target_date = raw_date - timedelta(days=1)

        # 只统计最终归属仍落在当前月份表格内的数据
        if target_date < month_start or target_date >= month_end:
            continue

        key = (operator_name, target_date)

        if key not in operator_daily_orders:
            operator_daily_orders[key] = 0

        operator_daily_orders[key] += 1
        if (g.record_source or "normal").strip() == "self_arrival":
            if key not in operator_daily_self_arrival_orders:
                operator_daily_self_arrival_orders[key] = 0
            operator_daily_self_arrival_orders[key] += 1
        else:
            if key not in operator_daily_private_orders:
                operator_daily_private_orders[key] = 0
            operator_daily_private_orders[key] += 1

    # 5.2 旧自主到店登记：计入自然到店
    for r in self_arrival_records:
        if not r.operator_name:
            continue

        operator_name = r.operator_name
        raw_date = r.order_date

        assigned_shift = shift_map.get((operator_name, raw_date), "off")

        target_date = raw_date
        if assigned_shift in rest_shift_types:
            target_date = raw_date - timedelta(days=1)

        if target_date < month_start or target_date >= month_end:
            continue

        key = (operator_name, target_date)

        if key not in operator_daily_orders:
            operator_daily_orders[key] = 0
        if key not in operator_daily_self_arrival_orders:
            operator_daily_self_arrival_orders[key] = 0

        operator_daily_orders[key] += 1
        operator_daily_self_arrival_orders[key] += 1

    # 6) 上半部分：耍牌绩效考核表
    #    班次显示逻辑：始终显示当天原始排班。
    #    销售订单仍按上面的归属逻辑统计，避免早班/中班被展示层误改成晚1班。
    operator_rows = []
    for name in operator_names:
        daily = []
        for d in day_list:
            today_shift = shift_map.get((name, d), "off")

            daily.append({
                "date": d,
                "shift_type": today_shift,
                "orders": operator_daily_orders.get((name, d), 0),
                "private_orders": operator_daily_private_orders.get((name, d), 0),
                "self_arrival_orders": operator_daily_self_arrival_orders.get((name, d), 0),
            })
        operator_rows.append({
            "name": name,
            "daily": daily
        })

    return {
        "day_list": day_list,
        "operator_rows": operator_rows
    }

def upsert_shift(
    session: Session,
    operator_name: str,
    work_date: date,
    shift_type: str
):
    """
    新增或更新某人某天班次（UPSERT）。
    """
    record = session.exec(
        select(ShiftSchedule).where(
            ShiftSchedule.operator_name == operator_name,
            ShiftSchedule.work_date == work_date
        )
    ).first()

    if record:
        record.shift_type = shift_type
        session.add(record)
    else:
        session.add(ShiftSchedule(
            operator_name=operator_name,
            work_date=work_date,
            shift_type=shift_type
        ))


def normalize_shift_type(shift_type: str) -> str:
    """将拆分前保存的晚班记录兼容映射为晚1班。"""
    if shift_type == "night":
        return "night1"
    if shift_type in {"public-rest", "public_rest", "gongxiu", "publicrest"}:
        return "public_rest"
    return shift_type


def get_month_shifts_map(
    session: Session,
    year: int,
    month: int
):
    """
    获取某年某月所有排班记录，返回：
    {(operator_name, work_date): shift_type}
    """
    month_start, month_end = get_month_date_range(year, month)

    rows = session.exec(
        select(ShiftSchedule).where(
            ShiftSchedule.work_date >= month_start,
            ShiftSchedule.work_date < month_end
        )
    ).all()

    return {
        (r.operator_name, r.work_date): normalize_shift_type(r.shift_type)
        for r in rows
    }

# === 数据库连接设置 ===
sqlite_file_name = "mahjong.db"
sqlite_url = f"sqlite:///{sqlite_file_name}"

engine = create_engine(
    sqlite_url,
    connect_args={
        "timeout": 15.0,
        "check_same_thread": False,
    },
)


@event.listens_for(engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record):
    """
    6-9 人并发下允许读写并行；写请求遇到短暂锁占用时等待，而不是立即失败。
    SQLite 仍保持单写者，余额写事务另用 BEGIN IMMEDIATE 串行化。
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()
