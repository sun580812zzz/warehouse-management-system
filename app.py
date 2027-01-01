# -*- coding: utf-8 -*-
"""
仓库管理系统（Warehouse Management System）
================================================
技术栈：Python 3 + Streamlit + pymysql + MySQL 8.0 / TiDB Cloud

代码结构说明（便于答辩讲解）：
1. 配置与连接层：get_db_config / get_connection / query_df / transaction
   - 所有 SQL 均使用 %s 参数化查询，防止 SQL 注入；
   - 每次操作使用独立短连接并及时关闭，避免多用户并发时共享连接冲突；
   - 事务上下文管理器 transaction() 在异常时自动 rollback，保证单据与库存一致。
2. 核心业务层（可直接被测试脚本 import 调用，不会触发界面运行）：
   - 基础资料 CRUD、入库/出库单据 CRUD 与状态流转、库存原子增减、
     货位容积校验、负库存拦截、盘点盈亏调整、用户认证与操作日志。
3. 界面展示层：main() 及各 page_* 函数，使用 st.sidebar 做按角色导航。
"""
import hashlib
import hmac
import io
import os
import re
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal

import pandas as pd
import pymysql
import streamlit as st
from pymysql.cursors import DictCursor

# 密码盐值（教学演示用途；生产环境应使用 bcrypt/argon2 等慢哈希算法）
PASSWORD_SALT = "wms_salt_2027"

ROLE_ADMIN = "系统管理员"
ROLE_MANAGER = "仓库主管"
ROLE_IN = "入库员"
ROLE_OUT = "出库员"
ALL_ROLES = [ROLE_ADMIN, ROLE_MANAGER, ROLE_IN, ROLE_OUT]

WAREHOUSE_TYPES = ["综合仓", "原材料仓", "成品仓", "恒温仓"]
CATEGORIES = ["原材料", "半成品", "成品", "包装耗材", "备品备件"]
INBOUND_TYPES = ["采购入库", "退货入库", "盘盈入库", "调拨入库"]
OUTBOUND_TYPES = ["销售出库", "生产领料", "调拨出库", "其他出库"]


# =====================================================================
# 一、数据库连接与通用查询
# =====================================================================
def get_db_config() -> dict:
    """读取数据库连接参数，优先级：会话手动设置 > 环境变量 > Streamlit Secrets > 本地默认值。"""
    cfg = {
        "host": "localhost",
        "port": 3306,
        "user": "root",
        "password": "123456",
        "database": "warehouse_db",
        "use_ssl": False,
    }
    env_map = {
        "host": "WMS_DB_HOST", "port": "WMS_DB_PORT", "user": "WMS_DB_USER",
        "password": "WMS_DB_PASSWORD", "database": "WMS_DB_NAME", "use_ssl": "WMS_DB_SSL",
    }
    # 仅在 Streamlit Web 运行上下文中读取 Secrets 和会话配置（脚本 import 时不触发上下文警告）
    in_web = False
    try:
        in_web = bool(st.runtime.exists())
    except Exception:
        in_web = False
    if in_web:
        try:
            secrets_dict = dict(st.secrets)
            if "mysql" in secrets_dict:
                m = secrets_dict["mysql"]
                if hasattr(m, "keys"):
                    for k in cfg:
                        if k in m:
                            cfg[k] = m[k]
            flat_map = {
                "DB_HOST": "host", "DB_PORT": "port", "DB_USER": "user",
                "DB_PASSWORD": "password", "DB_NAME": "database", "DB_SSL": "use_ssl",
            }
            for sk, ck in flat_map.items():
                if sk in secrets_dict:
                    cfg[ck] = secrets_dict[sk]
        except Exception:
            pass

    # 环境变量优先级高于 Secrets 文件，便于自动化测试脚本指定独立测试库
    for k, env_name in env_map.items():
        if os.getenv(env_name):
            cfg[k] = os.getenv(env_name)

    if in_web:
        try:
            cfg.update(dict(st.session_state.get("db_override", {})))
        except Exception:
            pass
    cfg["port"] = int(cfg["port"])
    cfg["use_ssl"] = str(cfg["use_ssl"]).lower() in ("1", "true", "yes", "是")
    return cfg


def get_connection(database: str = None, cfg_override: dict = None):
    """创建一个 pymysql 连接（调用方负责关闭，推荐使用 query_df 或 transaction）。"""
    cfg = get_db_config()
    if cfg_override:
        cfg.update(cfg_override)
    params = {
        "host": cfg["host"],
        "port": int(cfg["port"]),
        "user": cfg["user"],
        "password": cfg["password"],
        "database": database or cfg["database"],
        "charset": "utf8mb4",
        "cursorclass": DictCursor,
        "autocommit": False,
        "connect_timeout": 10,
        "read_timeout": 30,
        "write_timeout": 30,
    }
    if cfg.get("use_ssl"):
        # TiDB Cloud 强制 SSL；cryptography 依赖用于 SSL 支持
        params["ssl"] = {"ssl": True}
    return pymysql.connect(**params)


@contextmanager
def transaction():
    """事务上下文：正常结束自动 commit，抛出异常自动 rollback，最后关闭游标和连接。"""
    conn = get_connection()
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def query_df(sql: str, params=None) -> pd.DataFrame:
    """执行只读查询并返回 DataFrame（空结果也保留正确的列名）。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
            return pd.DataFrame(list(rows), columns=cols)
    finally:
        conn.close()


def test_connection(cfg_override: dict = None) -> str:
    """测试连接并返回数据库版本字符串。"""
    conn = get_connection(cfg_override=cfg_override)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION() AS v")
            return cur.fetchone()["v"]
    finally:
        conn.close()


def friendly_error(exc: Exception) -> str:
    """把常见 MySQL 错误码翻译成易懂的中文提示。"""
    if isinstance(exc, ValueError):
        return str(exc)
    code = exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else None
    mapping = {
        1062: "编号或名称与已有记录重复（违反唯一约束 UNIQUE），请更换后重试。",
        1451: "该记录已被库存、单据或下级数据引用（违反外键约束 ON DELETE RESTRICT），不能物理删除，建议改为停用。",
        1452: "关联的编号在对应主表中不存在（违反外键约束 FOREIGN KEY）。",
        3819: "数据未通过 CHECK 检查约束（例如数量必须大于0或库存不能为负）。",
        1045: "数据库用户名或密码错误（Access denied）。",
        2003: "无法连接到数据库服务器，请确认 MySQL 服务已启动或云数据库地址端口正确。",
        1049: "数据库不存在，请先导入 warehouse_db.sql 建库脚本。",
    }
    if code in mapping:
        return mapping[code]
    return f"操作失败：{exc}"


def run_safe(func, *args, **kwargs):
    """供界面按钮调用的安全包装器：返回 (是否成功, 结果或错误提示)。"""
    try:
        return True, func(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 统一在界面给出中文提示
        return False, friendly_error(exc)


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    """导出带 UTF-8 BOM 的 CSV，保证 Excel 双击打开中文不乱码。"""
    return df.to_csv(index=False).encode("utf-8-sig")


# =====================================================================
# 二、认证、日志与编号生成
# =====================================================================
def hash_password(password: str) -> str:
    return hashlib.sha256((PASSWORD_SALT + password).encode("utf-8")).hexdigest()


def verify_user(username: str, password: str):
    """校验账号密码，成功返回用户字典，失败返回 None。"""
    df = query_df(
        "SELECT user_id, username, password_hash, real_name, role, warehouse_id, enabled "
        "FROM sys_user WHERE username=%s",
        (username.strip(),),
    )
    if df.empty:
        return None
    u = df.iloc[0].to_dict()
    if int(u["enabled"]) != 1:
        raise ValueError("该账号已被停用，请联系系统管理员。")
    if not hmac.compare_digest(u["password_hash"], hash_password(password)):
        return None
    u.pop("password_hash", None)
    return u


def add_log(cur, username: str, action: str, table: str, record_key: str = "", detail: str = ""):
    cur.execute(
        "INSERT INTO operation_log (username, action_type, table_name, record_key, detail) "
        "VALUES (%s, %s, %s, %s, %s)",
        (username, action, table, str(record_key), detail[:500]),
    )


def next_order_no(cur, prefix: str, table: str, day_val, id_col: str = "order_no") -> str:
    """在事务内生成单据号：前缀 + YYYYMMDD + 4位序号，保证并发与唯一约束。"""
    d = day_val if isinstance(day_val, date) else datetime.strptime(str(day_val)[:10], "%Y-%m-%d").date()
    head = f"{prefix}{d.strftime('%Y%m%d')}-"
    # table 与 id_col 仅由内部白名单调用传入，用户输入不会拼接到表名中
    cur.execute(
        f"SELECT {id_col} FROM {table} WHERE {id_col} LIKE %s ORDER BY {id_col} DESC LIMIT 1 FOR UPDATE",
        (head + "%",),
    )
    row = cur.fetchone()
    seq = int(row[id_col][-4:]) + 1 if row else 1
    return f"{head}{seq:04d}"


def change_password(username: str, old_password: str, new_password: str, operator: str = None):
    if len(new_password) < 6:
        raise ValueError("新密码长度至少为 6 位。")
    if verify_user(username, old_password) is None:
        raise ValueError("原密码不正确。")
    with transaction() as cur:
        cur.execute("UPDATE sys_user SET password_hash=%s WHERE username=%s", (hash_password(new_password), username))
        add_log(cur, operator or username, "修改密码", "sys_user", username, "用户自助修改登录密码")
    return True


# =====================================================================
# 三、内部库存与货位校验函数（必须在事务内调用）
# =====================================================================
def _validate_location(cur, warehouse_id: str, location_id: str, lock: bool = True):
    suffix = " FOR UPDATE" if lock else ""
    cur.execute(
        "SELECT l.location_id, l.warehouse_id, l.enabled, l.max_volume, w.status AS wh_status "
        "FROM storage_location l JOIN warehouse w ON l.warehouse_id=w.warehouse_id "
        f"WHERE l.location_id=%s AND l.warehouse_id=%s{suffix}",
        (location_id, warehouse_id),
    )
    row = cur.fetchone()
    if not row:
        raise ValueError(f"货位 {location_id} 不存在或不属于仓库 {warehouse_id}（复合外键一致性校验）。")
    if int(row["enabled"]) != 1 or row["wh_status"] != "启用":
        raise ValueError(f"货位 {location_id} 或其所属仓库处于停用状态，不能进行出入库。")
    return row


def _validate_goods(cur, goods_id: str, lock: bool = True):
    suffix = " FOR UPDATE" if lock else ""
    cur.execute(f"SELECT goods_id, goods_name, unit_volume, enabled FROM goods WHERE goods_id=%s{suffix}", (goods_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"商品 {goods_id} 不存在。")
    if int(row["enabled"]) != 1:
        raise ValueError(f"商品 {goods_id} 已停用。")
    return row


def _adjust_inventory(cur, warehouse_id: str, location_id: str, goods_id: str, batch_no: str,
                      delta_qty: int, check_capacity: bool = True) -> int:
    """
    在事务内调整库存（正数入库、负数出库），返回调整后的数量。
    1) 对货位行加 FOR UPDATE 排他锁，串行化同一货位并发入库；
    2) 入库前校验货位剩余容积（现存各商品数量 × 单位体积 之和 + 本次体积 <= 货位上限）；
    3) 对库存行加锁读取，显式检查数量不为负，杜绝超卖与负库存。
    """
    loc = _validate_location(cur, warehouse_id, location_id, lock=True)
    g = _validate_goods(cur, goods_id, lock=True)
    batch_no = (batch_no or "").strip()

    if delta_qty > 0 and check_capacity:
        cur.execute(
            "SELECT COALESCE(SUM(i.quantity * g.unit_volume), 0) AS used_vol "
            "FROM inventory i JOIN goods g ON i.goods_id=g.goods_id WHERE i.location_id=%s",
            (location_id,),
        )
        used_vol = float(cur.fetchone()["used_vol"])
        add_vol = float(delta_qty) * float(g["unit_volume"])
        max_vol = float(loc["max_volume"])
        if used_vol + add_vol > max_vol + 1e-6:
            raise ValueError(
                f"货位容积不足：{location_id} 上限 {max_vol:.3f} m³，已占 {used_vol:.3f} m³，"
                f"本次需 {add_vol:.3f} m³，合计超限。"
            )

    cur.execute(
        "SELECT inventory_id, quantity FROM inventory WHERE location_id=%s AND goods_id=%s AND batch_no=%s FOR UPDATE",
        (location_id, goods_id, batch_no),
    )
    row = cur.fetchone()
    if row:
        new_qty = int(row["quantity"]) + int(delta_qty)
        if new_qty < 0:
            raise ValueError(
                f"库存不足：货位 {location_id} 商品 {goods_id} 批次[{batch_no}] "
                f"现存 {row['quantity']}，本次需扣减 {-delta_qty}。"
            )
        cur.execute("UPDATE inventory SET quantity=%s WHERE inventory_id=%s", (new_qty, row["inventory_id"]))
        return new_qty
    if delta_qty < 0:
        raise ValueError(f"库存不足：货位 {location_id} 商品 {goods_id} 批次[{batch_no}] 没有库存记录。")
    cur.execute(
        "INSERT INTO inventory (warehouse_id, location_id, goods_id, batch_no, quantity) VALUES (%s,%s,%s,%s,%s)",
        (warehouse_id, location_id, goods_id, batch_no, int(delta_qty)),
    )
    return int(delta_qty)


# =====================================================================
# 四、基础资料 CRUD（仓库、货位、商品、供应商、客户）
# =====================================================================
def _check_positive_int(val, field_name: str):
    try:
        v = int(val)
    except Exception:
        raise ValueError(f"{field_name}必须为整数。")
    if v <= 0:
        raise ValueError(f"{field_name}必须大于 0。")
    return v


def _check_nonneg_int(val, field_name: str):
    try:
        v = int(val)
    except Exception:
        raise ValueError(f"{field_name}必须为整数。")
    if v < 0:
        raise ValueError(f"{field_name}不能为负数。")
    return v


def create_warehouse(d: dict, username: str = "admin") -> str:
    wid = d["warehouse_id"].strip().upper()
    if not wid:
        raise ValueError("仓库编号不能为空。")
    if d["warehouse_type"] not in WAREHOUSE_TYPES:
        raise ValueError("仓库类型不合法。")
    status = d.get("status", "启用")
    with transaction() as cur:
        cur.execute(
            "INSERT INTO warehouse (warehouse_id, warehouse_name, warehouse_type, address, manager_name, phone, status, remark) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (wid, d["warehouse_name"].strip(), d["warehouse_type"], d.get("address", "").strip(),
             d.get("manager_name", "").strip(), d.get("phone", "").strip(), status, d.get("remark", "").strip()),
        )
        add_log(cur, username, "新增仓库", "warehouse", wid, d["warehouse_name"])
    return wid


def update_warehouse(warehouse_id: str, d: dict, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute(
            "UPDATE warehouse SET warehouse_name=%s, warehouse_type=%s, address=%s, manager_name=%s, phone=%s, status=%s, remark=%s "
            "WHERE warehouse_id=%s",
            (d["warehouse_name"].strip(), d["warehouse_type"], d.get("address", "").strip(),
             d.get("manager_name", "").strip(), d.get("phone", "").strip(), d["status"], d.get("remark", "").strip(), warehouse_id),
        )
        if cur.rowcount == 0:
            raise ValueError("未找到要修改的仓库记录。")
        add_log(cur, username, "修改仓库", "warehouse", warehouse_id, d["warehouse_name"])
    return True


def delete_warehouse(warehouse_id: str, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute("DELETE FROM warehouse WHERE warehouse_id=%s", (warehouse_id,))
        if cur.rowcount == 0:
            raise ValueError("未找到要删除的仓库记录。")
        add_log(cur, username, "删除仓库", "warehouse", warehouse_id, "物理删除仓库记录")
    return True


def create_location(d: dict, username: str = "admin") -> str:
    lid = d["location_id"].strip().upper()
    with transaction() as cur:
        cur.execute("SELECT warehouse_id FROM warehouse WHERE warehouse_id=%s FOR UPDATE", (d["warehouse_id"],))
        if not cur.fetchone():
            raise ValueError("所属仓库不存在。")
        cur.execute(
            "INSERT INTO storage_location (location_id, warehouse_id, zone_code, location_code, max_volume, enabled) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (lid, d["warehouse_id"], d["zone_code"].strip().upper(), d["location_code"].strip(),
             float(d["max_volume"]), int(d.get("enabled", 1))),
        )
        add_log(cur, username, "新增货位", "storage_location", lid, f"所属仓库 {d['warehouse_id']}")
    return lid


def update_location(location_id: str, d: dict, username: str = "admin") -> bool:
    if float(d["max_volume"]) <= 0:
        raise ValueError("最大容积必须大于 0。")
    with transaction() as cur:
        # 若缩小容积，不能小于当前已占用容积
        cur.execute(
            "SELECT COALESCE(SUM(i.quantity*g.unit_volume),0) AS uv FROM inventory i "
            "JOIN goods g ON i.goods_id=g.goods_id WHERE i.location_id=%s",
            (location_id,),
        )
        used = float(cur.fetchone()["uv"])
        if float(d["max_volume"]) < used - 1e-6:
            raise ValueError(f"新容积不能小于该货位当前已占用容积 {used:.3f} m³。")
        cur.execute(
            "UPDATE storage_location SET warehouse_id=%s, zone_code=%s, location_code=%s, max_volume=%s, enabled=%s "
            "WHERE location_id=%s",
            (d["warehouse_id"], d["zone_code"].strip(), d["location_code"].strip(),
             float(d["max_volume"]), int(d["enabled"]), location_id),
        )
        if cur.rowcount == 0:
            raise ValueError("未找到要修改的货位。")
        add_log(cur, username, "修改货位", "storage_location", location_id, "更新货位属性")
    return True


def delete_location(location_id: str, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute("DELETE FROM storage_location WHERE location_id=%s", (location_id,))
        if cur.rowcount == 0:
            raise ValueError("未找到要删除的货位。")
        add_log(cur, username, "删除货位", "storage_location", location_id, "物理删除货位")
    return True


def _validate_goods_dict(d: dict):
    if not d["goods_name"].strip():
        raise ValueError("商品名称不能为空。")
    if d["category"] not in CATEGORIES:
        raise ValueError("商品类别不合法。")
    vol = float(d["unit_volume"])
    if vol <= 0:
        raise ValueError("单位体积必须大于 0。")
    price = float(d["reference_price"])
    if price < 0:
        raise ValueError("参考单价不能为负数。")
    ss = _check_nonneg_int(d["safety_stock"], "安全库存")
    ms = _check_positive_int(d["max_stock"], "库存上限")
    if ms < ss:
        raise ValueError("库存上限不能小于安全库存下限。")
    return vol, price, ss, ms


def create_goods(d: dict, username: str = "admin") -> str:
    gid = d["goods_id"].strip().upper()
    vol, price, ss, ms = _validate_goods_dict(d)
    with transaction() as cur:
        cur.execute(
            "INSERT INTO goods (goods_id, goods_name, category, spec, unit, unit_volume, reference_price, safety_stock, max_stock, enabled) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (gid, d["goods_name"].strip(), d["category"], d.get("spec", "").strip(), d.get("unit", "件").strip(),
             vol, price, ss, ms, int(d.get("enabled", 1))),
        )
        add_log(cur, username, "新增商品", "goods", gid, d["goods_name"])
    return gid


def update_goods(goods_id: str, d: dict, username: str = "admin") -> bool:
    vol, price, ss, ms = _validate_goods_dict(d)
    with transaction() as cur:
        cur.execute(
            "UPDATE goods SET goods_name=%s, category=%s, spec=%s, unit=%s, unit_volume=%s, reference_price=%s, "
            "safety_stock=%s, max_stock=%s, enabled=%s WHERE goods_id=%s",
            (d["goods_name"].strip(), d["category"], d.get("spec", "").strip(), d.get("unit", "件").strip(),
             vol, price, ss, ms, int(d.get("enabled", 1)), goods_id),
        )
        if cur.rowcount == 0:
            raise ValueError("未找到要修改的商品。")
        add_log(cur, username, "修改商品", "goods", goods_id, d["goods_name"])
    return True


def delete_goods(goods_id: str, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute("DELETE FROM goods WHERE goods_id=%s", (goods_id,))
        if cur.rowcount == 0:
            raise ValueError("未找到要删除的商品。")
        add_log(cur, username, "删除商品", "goods", goods_id, "物理删除商品记录")
    return True


def create_supplier(d: dict, username: str = "admin") -> str:
    sid = d["supplier_id"].strip().upper()
    if not d["supplier_name"].strip():
        raise ValueError("供应商名称不能为空。")
    if d.get("credit_level", "B") not in ("A", "B", "C"):
        raise ValueError("信用等级只能为 A、B 或 C。")
    with transaction() as cur:
        cur.execute(
            "INSERT INTO supplier (supplier_id, supplier_name, contact_person, phone, address, credit_level, enabled) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (sid, d["supplier_name"].strip(), d.get("contact_person", "").strip(), d.get("phone", "").strip(),
             d.get("address", "").strip(), d.get("credit_level", "B"), int(d.get("enabled", 1))),
        )
        add_log(cur, username, "新增供应商", "supplier", sid, d["supplier_name"])
    return sid


def update_supplier(supplier_id: str, d: dict, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute(
            "UPDATE supplier SET supplier_name=%s, contact_person=%s, phone=%s, address=%s, credit_level=%s, enabled=%s "
            "WHERE supplier_id=%s",
            (d["supplier_name"].strip(), d.get("contact_person", "").strip(), d.get("phone", "").strip(),
             d.get("address", "").strip(), d["credit_level"], int(d["enabled"]), supplier_id),
        )
        if cur.rowcount == 0:
            raise ValueError("未找到要修改的供应商。")
        add_log(cur, username, "修改供应商", "supplier", supplier_id, d["supplier_name"])
    return True


def delete_supplier(supplier_id: str, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute("DELETE FROM supplier WHERE supplier_id=%s", (supplier_id,))
        if cur.rowcount == 0:
            raise ValueError("未找到要删除的供应商。")
        add_log(cur, username, "删除供应商", "supplier", supplier_id, "物理删除供应商")
    return True


def create_customer(d: dict, username: str = "admin") -> str:
    cid = d["customer_id"].strip().upper()
    if not d["customer_name"].strip():
        raise ValueError("客户名称不能为空。")
    if d.get("customer_type", "销售客户") not in ("销售客户", "内部领用"):
        raise ValueError("客户类型不合法。")
    with transaction() as cur:
        cur.execute(
            "INSERT INTO customer (customer_id, customer_name, customer_type, contact_person, phone, address, enabled) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (cid, d["customer_name"].strip(), d["customer_type"], d.get("contact_person", "").strip(),
             d.get("phone", "").strip(), d.get("address", "").strip(), int(d.get("enabled", 1))),
        )
        add_log(cur, username, "新增客户", "customer", cid, d["customer_name"])
    return cid


def update_customer(customer_id: str, d: dict, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute(
            "UPDATE customer SET customer_name=%s, customer_type=%s, contact_person=%s, phone=%s, address=%s, enabled=%s "
            "WHERE customer_id=%s",
            (d["customer_name"].strip(), d["customer_type"], d.get("contact_person", "").strip(),
             d.get("phone", "").strip(), d.get("address", "").strip(), int(d["enabled"]), customer_id),
        )
        if cur.rowcount == 0:
            raise ValueError("未找到要修改的客户。")
        add_log(cur, username, "修改客户", "customer", customer_id, d["customer_name"])
    return True


def delete_customer(customer_id: str, username: str = "admin") -> bool:
    with transaction() as cur:
        cur.execute("DELETE FROM customer WHERE customer_id=%s", (customer_id,))
        if cur.rowcount == 0:
            raise ValueError("未找到要删除的客户。")
        add_log(cur, username, "删除客户", "customer", customer_id, "物理删除客户")
    return True


def import_goods_rows(rows: list, username: str = "admin") -> tuple:
    """批量导入商品：逐行独立事务，返回 (成功条数, [(行号, 错误原因), ...])。"""
    ok_cnt, errors = 0, []
    for idx, d in enumerate(rows, start=1):
        ok, res = run_safe(create_goods, d, username)
        if ok:
            ok_cnt += 1
        else:
            errors.append((idx, res))
    return ok_cnt, errors


# =====================================================================
# 五、入库单业务（录入 -> 修改/查询 -> 确认入库 / 撤销 / 删除）
# =====================================================================
def _normalize_order_input(d: dict, business_types: list, partner_key: str) -> tuple:
    if d["business_type"] not in business_types:
        raise ValueError("业务类型不在允许范围内。")
    qty = _check_positive_int(d["quantity"], "单据数量")
    price = float(d.get("unit_price", 0))
    if price < 0:
        raise ValueError("单价不能为负数。")
    day_val = d["inbound_date"] if "inbound_date" in d else d.get("outbound_date")
    if isinstance(day_val, datetime):
        day_str = day_val.strftime("%Y-%m-%d")
    elif isinstance(day_val, date):
        day_str = day_val.isoformat()
    else:
        day_str = str(day_val)[:10]
    return qty, price, day_str, (d.get(partner_key) or None)


def _check_partner(cur, partner_id, table: str):
    if not partner_id:
        return None
    assert table in ("supplier", "customer")
    cur.execute(f"SELECT enabled FROM {table} WHERE {'supplier_id' if table == 'supplier' else 'customer_id'}=%s", (partner_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"往来单位编号 {partner_id} 不存在。")
    if int(row["enabled"]) != 1:
        raise ValueError(f"往来单位 {partner_id} 已停用。")
    return partner_id


def create_inbound(d: dict, username: str = "admin", confirm_now: bool = False):
    qty, price, day_str, sup_id = _normalize_order_input(d, INBOUND_TYPES, "supplier_id")
    with transaction() as cur:
        _validate_location(cur, d["warehouse_id"], d["location_id"], lock=False)
        _validate_goods(cur, d["goods_id"], lock=False)
        _check_partner(cur, sup_id, "supplier")
        ono = next_order_no(cur, "IN", "inbound_order", day_str)
        cur.execute(
            "INSERT INTO inbound_order (order_no, business_type, warehouse_id, location_id, goods_id, supplier_id, "
            "batch_no, quantity, unit_price, inbound_date, status, operator, remark) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'待入库',%s,%s)",
            (ono, d["business_type"], d["warehouse_id"], d["location_id"], d["goods_id"], sup_id,
             (d.get("batch_no") or "").strip(), qty, price, day_str, username, d.get("remark", "").strip()),
        )
        iid = cur.lastrowid
        add_log(cur, username, "录入入库单", "inbound_order", ono, f"数量 {qty}，货位 {d['location_id']}")
        if confirm_now:
            _confirm_inbound_tx(cur, iid, username)
    return iid, ono


def update_inbound(inbound_id: int, d: dict, username: str = "admin") -> bool:
    qty, price, day_str, sup_id = _normalize_order_input(d, INBOUND_TYPES, "supplier_id")
    with transaction() as cur:
        cur.execute("SELECT order_no, status FROM inbound_order WHERE inbound_id=%s FOR UPDATE", (inbound_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("未找到该入库单。")
        if row["status"] != "待入库":
            raise ValueError(f"只有“待入库”状态的单据可直接修改，当前状态为“{row['status']}”。")
        _validate_location(cur, d["warehouse_id"], d["location_id"], lock=False)
        _validate_goods(cur, d["goods_id"], lock=False)
        _check_partner(cur, sup_id, "supplier")
        cur.execute(
            "UPDATE inbound_order SET business_type=%s, warehouse_id=%s, location_id=%s, goods_id=%s, supplier_id=%s, "
            "batch_no=%s, quantity=%s, unit_price=%s, inbound_date=%s, remark=%s WHERE inbound_id=%s",
            (d["business_type"], d["warehouse_id"], d["location_id"], d["goods_id"], sup_id,
             (d.get("batch_no") or "").strip(), qty, price, day_str, d.get("remark", "").strip(), inbound_id),
        )
        add_log(cur, username, "修改入库单", "inbound_order", row["order_no"], f"修改数量为 {qty} 等字段")
    return True


def _confirm_inbound_tx(cur, inbound_id: int, username: str):
    cur.execute("SELECT * FROM inbound_order WHERE inbound_id=%s FOR UPDATE", (inbound_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError("入库单不存在。")
    if row["status"] != "待入库":
        raise ValueError(f"该入库单当前状态为“{row['status']}”，不能重复确认入库（防止重复加库存）。")
    new_qty = _adjust_inventory(
        cur, row["warehouse_id"], row["location_id"], row["goods_id"], row["batch_no"], int(row["quantity"])
    )
    cur.execute(
        "UPDATE inbound_order SET status='已入库', operator=%s, confirmed_at=NOW() WHERE inbound_id=%s",
        (username, inbound_id),
    )
    add_log(cur, username, "确认入库", "inbound_order", row["order_no"], f"库存增加 {row['quantity']}，货位现存量 {new_qty}")
    return row["order_no"]


def confirm_inbound(inbound_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        return _confirm_inbound_tx(cur, inbound_id, username)


def cancel_inbound(inbound_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        cur.execute("SELECT * FROM inbound_order WHERE inbound_id=%s FOR UPDATE", (inbound_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("入库单不存在。")
        if row["status"] == "已取消":
            raise ValueError("该入库单已经是已取消状态。")
        detail = "取消待入库单据（不影响库存）"
        if row["status"] == "已入库":
            # 已入库撤销需保证对应库存未被发出，数量足够扣回
            _adjust_inventory(cur, row["warehouse_id"], row["location_id"], row["goods_id"], row["batch_no"], -int(row["quantity"]))
            detail = f"撤销已入库单据，扣回库存 {row['quantity']}"
        cur.execute(
            "UPDATE inbound_order SET status='已取消', confirmed_at=NULL WHERE inbound_id=%s",
            (inbound_id,),
        )
        add_log(cur, username, "取消入库单", "inbound_order", row["order_no"], detail)
        return row["order_no"]


def delete_inbound(inbound_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        cur.execute("SELECT order_no, status FROM inbound_order WHERE inbound_id=%s FOR UPDATE", (inbound_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("入库单不存在。")
        if row["status"] == "已入库":
            raise ValueError("已入库单据已引起库存变动，不能直接物理删除；如需冲销请先执行“撤销入库”。")
        cur.execute("DELETE FROM inbound_order WHERE inbound_id=%s", (inbound_id,))
        add_log(cur, username, "删除入库单", "inbound_order", row["order_no"], "删除未生效入库单据")
        return row["order_no"]


# =====================================================================
# 六、出库单业务（录入 -> 修改/查询 -> 确认出库 / 取消 / 删除）
# =====================================================================
def create_outbound(d: dict, username: str = "admin", confirm_now: bool = False):
    qty, price, day_str, cust_id = _normalize_order_input(d, OUTBOUND_TYPES, "customer_id")
    with transaction() as cur:
        _validate_location(cur, d["warehouse_id"], d["location_id"], lock=False)
        _validate_goods(cur, d["goods_id"], lock=False)
        _check_partner(cur, cust_id, "customer")
        ono = next_order_no(cur, "OUT", "outbound_order", day_str)
        cur.execute(
            "INSERT INTO outbound_order (order_no, business_type, warehouse_id, location_id, goods_id, customer_id, "
            "batch_no, quantity, unit_price, outbound_date, status, operator, remark) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'待出库',%s,%s)",
            (ono, d["business_type"], d["warehouse_id"], d["location_id"], d["goods_id"], cust_id,
             (d.get("batch_no") or "").strip(), qty, price, day_str, username, d.get("remark", "").strip()),
        )
        oid = cur.lastrowid
        add_log(cur, username, "录入出库单", "outbound_order", ono, f"数量 {qty}，货位 {d['location_id']}")
        if confirm_now:
            _confirm_outbound_tx(cur, oid, username)
    return oid, ono


def update_outbound(outbound_id: int, d: dict, username: str = "admin") -> bool:
    qty, price, day_str, cust_id = _normalize_order_input(d, OUTBOUND_TYPES, "customer_id")
    with transaction() as cur:
        cur.execute("SELECT order_no, status FROM outbound_order WHERE outbound_id=%s FOR UPDATE", (outbound_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("未找到该出库单。")
        if row["status"] != "待出库":
            raise ValueError(f"只有“待出库”状态的单据可直接修改，当前状态为“{row['status']}”。")
        _validate_location(cur, d["warehouse_id"], d["location_id"], lock=False)
        _validate_goods(cur, d["goods_id"], lock=False)
        _check_partner(cur, cust_id, "customer")
        cur.execute(
            "UPDATE outbound_order SET business_type=%s, warehouse_id=%s, location_id=%s, goods_id=%s, customer_id=%s, "
            "batch_no=%s, quantity=%s, unit_price=%s, outbound_date=%s, remark=%s WHERE outbound_id=%s",
            (d["business_type"], d["warehouse_id"], d["location_id"], d["goods_id"], cust_id,
             (d.get("batch_no") or "").strip(), qty, price, day_str, d.get("remark", "").strip(), outbound_id),
        )
        add_log(cur, username, "修改出库单", "outbound_order", row["order_no"], f"修改数量为 {qty} 等字段")
    return True


def _confirm_outbound_tx(cur, outbound_id: int, username: str):
    cur.execute("SELECT * FROM outbound_order WHERE outbound_id=%s FOR UPDATE", (outbound_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError("出库单不存在。")
    if row["status"] != "待出库":
        raise ValueError(f"该出库单当前状态为“{row['status']}”，不能重复确认出库。")
    new_qty = _adjust_inventory(
        cur, row["warehouse_id"], row["location_id"], row["goods_id"], row["batch_no"], -int(row["quantity"])
    )
    cur.execute(
        "UPDATE outbound_order SET status='已出库', operator=%s, confirmed_at=NOW() WHERE outbound_id=%s",
        (username, outbound_id),
    )
    add_log(cur, username, "确认出库", "outbound_order", row["order_no"], f"库存减少 {row['quantity']}，货位剩余 {new_qty}")
    return row["order_no"]


def confirm_outbound(outbound_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        return _confirm_outbound_tx(cur, outbound_id, username)


def cancel_outbound(outbound_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        cur.execute("SELECT * FROM outbound_order WHERE outbound_id=%s FOR UPDATE", (outbound_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("出库单不存在。")
        if row["status"] == "已出库":
            raise ValueError("已出库单据货物已离开仓库，不能直接取消，请通过“退货入库”单办理退回。")
        if row["status"] == "已取消":
            raise ValueError("该出库单已经是已取消状态。")
        cur.execute("UPDATE outbound_order SET status='已取消' WHERE outbound_id=%s", (outbound_id,))
        add_log(cur, username, "取消出库单", "outbound_order", row["order_no"], "取消待出库单据")
        return row["order_no"]


def delete_outbound(outbound_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        cur.execute("SELECT order_no, status FROM outbound_order WHERE outbound_id=%s FOR UPDATE", (outbound_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("出库单不存在。")
        if row["status"] == "已出库":
            raise ValueError("已出库单据已引起库存变动，不能直接物理删除，请保留痕迹备查。")
        cur.execute("DELETE FROM outbound_order WHERE outbound_id=%s", (outbound_id,))
        add_log(cur, username, "删除出库单", "outbound_order", row["order_no"], "删除未生效出库单据")
        return row["order_no"]


# =====================================================================
# 七、库存盘点业务
# =====================================================================
def create_stock_check(d: dict, username: str = "admin", confirm_now: bool = False):
    actual = _check_nonneg_int(d["actual_quantity"], "实盘数量")
    with transaction() as cur:
        _validate_location(cur, d["warehouse_id"], d["location_id"], lock=False)
        _validate_goods(cur, d["goods_id"], lock=False)
        bno = (d.get("batch_no") or "").strip()
        cur.execute(
            "SELECT quantity FROM inventory WHERE location_id=%s AND goods_id=%s AND batch_no=%s",
            (d["location_id"], d["goods_id"], bno),
        )
        r = cur.fetchone()
        book = int(r["quantity"]) if r else 0
        cno = next_order_no(cur, "ST", "stock_check", d.get("check_date") or date.today(), id_col="check_no")
        cur.execute(
            "INSERT INTO stock_check (check_no, warehouse_id, location_id, goods_id, batch_no, book_quantity, "
            "actual_quantity, diff_quantity, check_date, status, operator, remark) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'待处理',%s,%s)",
            (cno, d["warehouse_id"], d["location_id"], d["goods_id"], bno, book, actual, actual - book,
             d.get("check_date") or date.today(), username, d.get("remark", "").strip()),
        )
        cid = cur.lastrowid
        add_log(cur, username, "新建盘点单", "stock_check", cno, f"账面 {book}，实盘 {actual}")
        if confirm_now:
            _confirm_stock_check_tx(cur, cid, username)
    return cid, cno


def _confirm_stock_check_tx(cur, check_id: int, username: str):
    cur.execute("SELECT * FROM stock_check WHERE check_id=%s FOR UPDATE", (check_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError("盘点单不存在。")
    if row["status"] != "待处理":
        raise ValueError(f"该盘点单当前状态为“{row['status']}”，不能重复调整库存。")
    diff = int(row["actual_quantity"]) - int(row["book_quantity"])
    if diff != 0:
        _adjust_inventory(cur, row["warehouse_id"], row["location_id"], row["goods_id"], row["batch_no"], diff)
    cur.execute(
        "UPDATE stock_check SET diff_quantity=%s, status='已调整', operator=%s, confirmed_at=NOW() WHERE check_id=%s",
        (diff, username, check_id),
    )
    add_log(cur, username, "盘点调整库存", "stock_check", row["check_no"], f"盈亏调整 {diff:+d}")
    return row["check_no"]


def confirm_stock_check(check_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        return _confirm_stock_check_tx(cur, check_id, username)


def update_stock_check(check_id: int, actual_quantity: int, remark: str = "", username: str = "admin") -> bool:
    actual = _check_nonneg_int(actual_quantity, "实盘数量")
    with transaction() as cur:
        cur.execute("SELECT check_no, book_quantity, status FROM stock_check WHERE check_id=%s FOR UPDATE", (check_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("盘点单不存在。")
        if row["status"] != "待处理":
            raise ValueError("只有待处理盘点单可以修改实盘数。")
        cur.execute(
            "UPDATE stock_check SET actual_quantity=%s, diff_quantity=%s, remark=%s WHERE check_id=%s",
            (actual, actual - int(row["book_quantity"]), remark, check_id),
        )
        add_log(cur, username, "修改盘点单", "stock_check", row["check_no"], f"实盘数改为 {actual}")
    return True


def delete_stock_check(check_id: int, username: str = "admin") -> str:
    with transaction() as cur:
        cur.execute("SELECT check_no, status FROM stock_check WHERE check_id=%s FOR UPDATE", (check_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("盘点单不存在。")
        if row["status"] == "已调整":
            raise ValueError("已完成库存调整的盘点单不能删除。")
        cur.execute("DELETE FROM stock_check WHERE check_id=%s", (check_id,))
        add_log(cur, username, "删除盘点单", "stock_check", row["check_no"], "删除待处理盘点单")
        return row["check_no"]


# =====================================================================
# 八、系统用户管理与备份
# =====================================================================
def create_user(d: dict, username: str = "admin") -> str:
    uname = d["username"].strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", uname):
        raise ValueError("用户名只能包含字母、数字和下划线，长度 3~30 位。")
    if len(d["password"]) < 6:
        raise ValueError("初始密码至少 6 位。")
    if d["role"] not in ALL_ROLES:
        raise ValueError("角色不合法。")
    with transaction() as cur:
        cur.execute(
            "INSERT INTO sys_user (username, password_hash, real_name, role, warehouse_id, enabled) VALUES (%s,%s,%s,%s,%s,%s)",
            (uname, hash_password(d["password"]), d["real_name"].strip(), d["role"],
             d.get("warehouse_id") or None, int(d.get("enabled", 1))),
        )
        add_log(cur, username, "新增用户", "sys_user", uname, f"角色 {d['role']}")
    return uname


def update_user(user_id: int, d: dict, username: str = "admin") -> bool:
    if d["role"] not in ALL_ROLES:
        raise ValueError("角色不合法。")
    with transaction() as cur:
        if d.get("password"):
            if len(d["password"]) < 6:
                raise ValueError("重置密码至少 6 位。")
            cur.execute(
                "UPDATE sys_user SET real_name=%s, role=%s, warehouse_id=%s, enabled=%s, password_hash=%s WHERE user_id=%s",
                (d["real_name"].strip(), d["role"], d.get("warehouse_id") or None, int(d["enabled"]),
                 hash_password(d["password"]), user_id),
            )
        else:
            cur.execute(
                "UPDATE sys_user SET real_name=%s, role=%s, warehouse_id=%s, enabled=%s WHERE user_id=%s",
                (d["real_name"].strip(), d["role"], d.get("warehouse_id") or None, int(d["enabled"]), user_id),
            )
        add_log(cur, username, "修改用户", "sys_user", str(user_id), f"角色调整为 {d['role']}")
    return True


def make_backup_zip(tables: list, username: str = "admin") -> bytes:
    """将指定业务表导出为多个 CSV 并打包为 ZIP（仅内部白名单表名）。"""
    allowed = {
        "warehouse", "storage_location", "goods", "supplier", "customer",
        "inventory", "inbound_order", "outbound_order", "stock_check", "sys_user", "operation_log",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for t in tables:
            if t in allowed:
                df = query_df(f"SELECT * FROM {t}")
                zf.writestr(f"{t}.csv", to_csv_bytes(df))
    with transaction() as cur:
        add_log(cur, username, "数据备份", "database", "ALL", f"导出 {len(tables)} 张表的 CSV 备份包")
    buf.seek(0)
    return buf.getvalue()


# =====================================================================
# 九、多条件联合查询辅助函数
# =====================================================================
def _warehouse_scope_clause(user, params: list, column: str = "warehouse_id") -> str:
    """根据登录用户角色限定可见仓库（入库员/出库员只能操作所属仓库）。"""
    if user and user["role"] in (ROLE_IN, ROLE_OUT) and user.get("warehouse_id"):
        params.append(user["warehouse_id"])
        return f" AND {column}=%s"
    return ""


def query_inventory(user=None, warehouse_id=None, category=None, keyword=None, stock_status=None,
                    min_qty=None, max_qty=None) -> pd.DataFrame:
    sql = "SELECT * FROM v_inventory_detail WHERE 1=1"
    params = []
    if user:
        scope = _warehouse_scope_clause(user, params, "warehouse_id")
        if scope:
            sql = sql.replace("WHERE 1=1", "WHERE 1=1" + scope)
    if warehouse_id:
        sql += " AND warehouse_id=%s"
        params.append(warehouse_id)
    if category:
        sql += " AND category=%s"
        params.append(category)
    if keyword:
        sql += " AND (goods_id LIKE %s OR goods_name LIKE %s OR spec LIKE %s OR batch_no LIKE %s OR location_code LIKE %s)"
        kw = f"%{keyword.strip()}%"
        params.extend([kw, kw, kw, kw, kw])
    if stock_status and stock_status != "全部":
        sql += " AND stock_status=%s"
        params.append(stock_status)
    if min_qty is not None and min_qty != "":
        sql += " AND quantity >= %s"
        params.append(int(min_qty))
    if max_qty is not None and max_qty != "":
        sql += " AND quantity <= %s"
        params.append(int(max_qty))
    sql += " ORDER BY warehouse_id, location_code, goods_id"
    return query_df(sql, params)


def query_orders(kind: str, user=None, warehouse_id=None, status=None, business_type=None,
                 date_start=None, date_end=None, keyword=None, partner_id=None) -> pd.DataFrame:
    if kind == "in":
        base = (
            "SELECT o.inbound_id AS 单据ID, o.order_no AS 单号, o.business_type AS 业务类型, o.warehouse_id AS 仓库编号, "
            "w.warehouse_name AS 仓库名称, o.location_id AS 货位编号, l.location_code AS 货位编码, o.goods_id AS 商品编号, "
            "g.goods_name AS 商品名称, o.supplier_id AS 供应商编号, s.supplier_name AS 供应商名称, o.batch_no AS 批次号, "
            "o.quantity AS 数量, o.unit_price AS 单价, ROUND(o.quantity*o.unit_price,2) AS 金额, o.inbound_date AS 单据日期, "
            "o.status AS 状态, o.operator AS 经办人, o.remark AS 备注, o.confirmed_at AS 确认时间 "
            "FROM inbound_order o JOIN warehouse w ON o.warehouse_id=w.warehouse_id "
            "JOIN storage_location l ON o.location_id=l.location_id "
            "JOIN goods g ON o.goods_id=g.goods_id "
            "LEFT JOIN supplier s ON o.supplier_id=s.supplier_id WHERE 1=1"
        )
        status_col, date_col, partner_col, table = "o.status", "o.inbound_date", "o.supplier_id", "inbound_order"
    else:
        base = (
            "SELECT o.outbound_id AS 单据ID, o.order_no AS 单号, o.business_type AS 业务类型, o.warehouse_id AS 仓库编号, "
            "w.warehouse_name AS 仓库名称, o.location_id AS 货位编号, l.location_code AS 货位编码, o.goods_id AS 商品编号, "
            "g.goods_name AS 商品名称, o.customer_id AS 客户编号, c.customer_name AS 客户名称, o.batch_no AS 批次号, "
            "o.quantity AS 数量, o.unit_price AS 单价, ROUND(o.quantity*o.unit_price,2) AS 金额, o.outbound_date AS 单据日期, "
            "o.status AS 状态, o.operator AS 经办人, o.remark AS 备注, o.confirmed_at AS 确认时间 "
            "FROM outbound_order o JOIN warehouse w ON o.warehouse_id=w.warehouse_id "
            "JOIN storage_location l ON o.location_id=l.location_id "
            "JOIN goods g ON o.goods_id=g.goods_id "
            "LEFT JOIN customer c ON o.customer_id=c.customer_id WHERE 1=1"
        )
        status_col, date_col, partner_col, table = "o.status", "o.outbound_date", "o.customer_id", "outbound_order"

    params = []
    scope = _warehouse_scope_clause(user, params, "o.warehouse_id") if user else ""
    sql = base + scope
    if warehouse_id:
        sql += " AND o.warehouse_id=%s"
        params.append(warehouse_id)
    if status and status != "全部":
        sql += f" AND {status_col}=%s"
        params.append(status)
    if business_type and business_type != "全部":
        sql += " AND o.business_type=%s"
        params.append(business_type)
    if date_start:
        sql += f" AND {date_col} >= %s"
        params.append(date_start)
    if date_end:
        sql += f" AND {date_col} <= %s"
        params.append(date_end)
    if partner_id:
        sql += f" AND {partner_col}=%s"
        params.append(partner_id)
    if keyword:
        sql += " AND (o.order_no LIKE %s OR g.goods_name LIKE %s OR o.batch_no LIKE %s OR o.remark LIKE %s)"
        kw = f"%{keyword.strip()}%"
        params.extend([kw, kw, kw, kw])
    sql += " ORDER BY o." + ("inbound_id" if kind == "in" else "outbound_id") + " DESC"
    return query_df(sql, params)


# =====================================================================
# 十、Streamlit 界面层
# =====================================================================
DISPLAY_COLS_INV = {
    "warehouse_name": "仓库", "location_code": "货位", "goods_id": "商品编号", "goods_name": "商品名称",
    "category": "类别", "spec": "规格型号", "batch_no": "批次号", "quantity": "现存数量", "unit": "单位",
    "safety_stock": "安全库存", "max_stock": "库存上限", "stock_amount": "库存金额(元)",
    "stock_status": "库存状态", "updated_at": "更新时间",
}


def inv_view(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df.rename(columns=DISPLAY_COLS_INV)
    return df[list(DISPLAY_COLS_INV.keys())].rename(columns=DISPLAY_COLS_INV)


def num_series(s: pd.Series) -> pd.Series:
    """将 pymysql 返回的 Decimal/数值列统一转成 float，避免图表库把数值误判为离散类别。"""
    return pd.to_numeric(s, errors="coerce").astype(float)


def option_map(df: pd.DataFrame, id_col: str, label_col: str, extra_col: str = None) -> dict:
    result = {}
    if df.empty:
        return result
    for _, r in df.iterrows():
        label = f"{r[id_col]}｜{r[label_col]}"
        if extra_col and pd.notna(r.get(extra_col)) and str(r[extra_col]) != "":
            label += f"（{r[extra_col]}）"
        result[label] = r[id_col]
    return result


def allowed_warehouse_options(user: dict, include_blank: bool = False):
    df = query_df("SELECT warehouse_id, warehouse_name FROM warehouse WHERE status='启用' ORDER BY warehouse_id")
    if user["role"] in (ROLE_IN, ROLE_OUT) and user.get("warehouse_id"):
        df = df[df["warehouse_id"] == user["warehouse_id"]]
    opts = option_map(df, "warehouse_id", "warehouse_name")
    if include_blank:
        opts = {"全部仓库": None, **opts}
    return opts


def render_login():
    st.markdown(
        "<style>.stApp{background:linear-gradient(180deg,#eef4fb 0%,#ffffff 60%);}"
        ".login-card{max-width:460px;margin:6vh auto 0;padding:32px 36px;background:#fff;border-radius:14px;"
        "box-shadow:0 8px 30px rgba(30,64,120,.10);border:1px solid #dbe6f5;}</style>",
        unsafe_allow_html=True,
    )
    st.markdown("<h1 style='text-align:center;color:#1e3a8a;margin-top:6vh;'>📦 仓库管理系统</h1>", unsafe_allow_html=True)
    st.markdown("<p style='text-align:center;color:#64748b;'>Warehouse Management System · MySQL 8.0 + Streamlit</p>", unsafe_allow_html=True)
    left, mid, right = st.columns([1, 1.3, 1])
    with mid:
        with st.form("login_form"):
            st.subheader("用户登录")
            username = st.text_input("用户名", value="admin", placeholder="请输入用户名")
            password = st.text_input("密码", value="", type="password", placeholder="默认演示密码 123456")
            submitted = st.form_submit_button("登 录", type="primary", use_container_width=True)
            if submitted:
                try:
                    user = verify_user(username, password)
                    if user:
                        st.session_state["user"] = user
                        st.rerun()
                    else:
                        st.error("用户名或密码错误。")
                except Exception as exc:  # noqa: BLE001
                    st.error(friendly_error(exc))
        with st.expander("演示账号（密码均为 123456）"):
            st.markdown(
                "- `admin`：系统管理员（全部菜单、全部仓库、用户管理）\n"
                "- `zhangwei`：仓库主管（业务与基础资料管理）\n"
                "- `inop1`：入库员（仅所属仓库 WH0001 的入库业务）\n"
                "- `outop1`：出库员（仅所属仓库 WH0001 的出库业务）"
            )
        with st.expander("数据库连接设置（本地 MySQL 连不上时点这里修改）"):
            cfg = get_db_config()
            with st.form("db_cfg_form"):
                host = st.text_input("主机 Host", value=str(cfg["host"]))
                port = st.number_input("端口 Port", value=int(cfg["port"]), min_value=1, max_value=65535)
                dbname = st.text_input("数据库名", value=str(cfg["database"]))
                user = st.text_input("数据库用户名", value=str(cfg["user"]))
                pwd = st.text_input("数据库密码", value=str(cfg["password"]), type="password")
                use_ssl = st.checkbox("启用 SSL（TiDB Cloud 必须勾选）", value=bool(cfg["use_ssl"]))
                if st.form_submit_button("测试并应用连接"):
                    override = {"host": host, "port": int(port), "database": dbname, "user": user, "password": pwd, "use_ssl": use_ssl}
                    try:
                        ver = test_connection(override)
                        st.session_state["db_override"] = override
                        st.success(f"连接成功！MySQL 版本：{ver}")
                    except Exception as exc:  # noqa: BLE001
                        st.error(friendly_error(exc))


def page_dashboard(user):
    st.header("📊 运营驾驶舱")
    scope_params = []
    scope_sql = _warehouse_scope_clause(user, scope_params, "warehouse_id")
    inv_df = query_inventory(user=user)
    k1, k2, k3, k4, k5 = st.columns(5)
    total_qty = int(inv_df["quantity"].sum()) if not inv_df.empty else 0
    total_amt = float(inv_df["stock_amount"].sum()) if not inv_df.empty else 0.0
    low_cnt = int((inv_df["stock_status"] == "低于安全库存").sum()) if not inv_df.empty else 0
    high_cnt = int((inv_df["stock_status"] == "高于库存上限").sum()) if not inv_df.empty else 0
    k1.metric("库存总件数", f"{total_qty:,}")
    k2.metric("库存参考金额", f"{total_amt / 10000:,.2f} 万")
    k3.metric("低于安全库存批次数", low_cnt, delta=f"-{low_cnt}" if low_cnt else "0", delta_color="inverse")
    k4.metric("高于库存上限批次数", high_cnt)
    pend_in = query_orders("in", user=user, status="待入库")
    pend_out = query_orders("out", user=user, status="待出库")
    k5.metric("待办单据（入/出）", f"{len(pend_in)} / {len(pend_out)}")

    st.divider()
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("近 14 日出入库数量趋势")
        start_day = (date.today() - timedelta(days=13)).isoformat()
        trend_in = query_df(
            "SELECT inbound_date AS 日期, SUM(quantity) AS 入库数量 FROM inbound_order "
            f"WHERE status='已入库' AND inbound_date>=%s {scope_sql} GROUP BY inbound_date ORDER BY inbound_date",
            tuple([start_day] + scope_params),
        )
        trend_out = query_df(
            "SELECT outbound_date AS 日期, SUM(quantity) AS 出库数量 FROM outbound_order "
            f"WHERE status='已出库' AND outbound_date>=%s {scope_sql} GROUP BY outbound_date ORDER BY outbound_date",
            tuple([start_day] + scope_params),
        )
        all_days = pd.DataFrame({"日期": [(date.today() - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]})
        if not trend_in.empty:
            trend_in["日期"] = trend_in["日期"].astype(str).str[:10]
            trend_in["入库数量"] = num_series(trend_in["入库数量"])
        if not trend_out.empty:
            trend_out["日期"] = trend_out["日期"].astype(str).str[:10]
            trend_out["出库数量"] = num_series(trend_out["出库数量"])
        merged = all_days.merge(trend_in, on="日期", how="left").merge(trend_out, on="日期", how="left").fillna(0).set_index("日期")
        st.line_chart(merged)
    with c2:
        st.subheader("各商品类别库存金额分布")
        cat_df = query_df(
            "SELECT g.category AS 商品类别, COALESCE(SUM(i.quantity*g.reference_price),0) AS 库存金额 "
            "FROM goods g LEFT JOIN inventory i ON g.goods_id=i.goods_id "
            f"{('WHERE i.warehouse_id=%s' if scope_sql else '')} GROUP BY g.category ORDER BY 库存金额 DESC",
            tuple(scope_params) if scope_sql else (),
        )
        if not cat_df.empty:
            cat_df["库存金额"] = num_series(cat_df["库存金额"])
            st.bar_chart(cat_df.set_index("商品类别"))

    st.divider()
    st.subheader("⚠️ 库存预警提醒")
    warn = inv_df[inv_df["stock_status"] != "正常"] if not inv_df.empty else inv_df
    if warn.empty:
        st.success("当前各批次库存均处于安全库存与库存上限之间，无需补货预警。")
    else:
        st.dataframe(inv_view(warn), use_container_width=True, hide_index=True)

    with st.expander("仓库与货位使用概况"):
        wh_sql = (
            "SELECT w.warehouse_id AS 仓库编号, w.warehouse_name AS 仓库名称, w.warehouse_type AS 类型, w.status AS 状态, "
            "COUNT(DISTINCT l.location_id) AS 货位总数, COALESCE(SUM(i.quantity*g.unit_volume),0) AS 已占体积 "
            "FROM warehouse w LEFT JOIN storage_location l ON w.warehouse_id=l.warehouse_id "
            "LEFT JOIN inventory i ON l.location_id=i.location_id LEFT JOIN goods g ON i.goods_id=g.goods_id "
            "GROUP BY w.warehouse_id, w.warehouse_name, w.warehouse_type, w.status ORDER BY w.warehouse_id"
        )
        wh_df = query_df(wh_sql)
        st.dataframe(wh_df, use_container_width=True, hide_index=True)


def page_inventory(user):
    st.header("📦 库存查询与预警")
    with st.expander("多条件联合筛选", expanded=True):
        c1, c2, c3 = st.columns(3)
        wh_opts = allowed_warehouse_options(user, include_blank=True)
        wh_label = c1.selectbox("所属仓库", list(wh_opts.keys()))
        cat = c2.selectbox("商品类别", ["全部"] + CATEGORIES)
        kw = c3.text_input("关键字（名称/编号/货位/批次）", "")
        c4, c5, c6 = st.columns(3)
        st_filter = c4.selectbox("库存状态", ["全部", "正常", "低于安全库存", "高于库存上限"])
        min_q = c5.number_input("最小数量（-1 表示不限）", min_value=-1, value=-1)
        max_q = c6.number_input("最大数量（-1 表示不限）", min_value=-1, value=-1)
    df = query_inventory(
        user=user, warehouse_id=wh_opts[wh_label], category=None if cat == "全部" else cat,
        keyword=kw or None, stock_status=st_filter, min_qty=min_q if min_q >= 0 else None,
        max_qty=max_q if max_q >= 0 else None,
    )
    vdf = inv_view(df)
    st.write(f"共查询到 **{len(vdf)}** 条库存批次记录。")
    st.dataframe(vdf, use_container_width=True, hide_index=True)
    st.download_button("📥 导出查询结果为 CSV", to_csv_bytes(vdf), file_name=f"库存明细_{date.today()}.csv", mime="text/csv")

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("各仓库库存件数对比")
        if not df.empty:
            s = df.assign(quantity=num_series(df["quantity"])).groupby("warehouse_name")["quantity"].sum()
            st.bar_chart(s)
    with c2:
        st.subheader("库存状态批次数对比")
        if not df.empty:
            st.bar_chart(df.groupby("stock_status")["inventory_id"].count().rename("批次数"))


def _order_form_fields(user, kind: str, prefix: str, existing: dict = None):
    """出入库共用表单字段；existing 非空时作为修改表单的默认值。"""
    existing = existing or {}
    is_in = kind == "in"
    btypes = INBOUND_TYPES if is_in else OUTBOUND_TYPES
    wh_opts = allowed_warehouse_options(user)
    wh_keys = list(wh_opts.keys())
    def_wh = existing.get("warehouse_id") or user.get("warehouse_id") or (wh_keys[0] if wh_keys else None)
    def_idx = 0
    for i, k in enumerate(wh_keys):
        if wh_opts[k] == def_wh:
            def_idx = i
            break
    wh_label = st.selectbox("所属仓库", wh_keys, index=def_idx, key=f"{prefix}_wh")
    wid = wh_opts[wh_label]

    loc_df = query_df("SELECT location_id, location_code, max_volume FROM storage_location WHERE warehouse_id=%s AND enabled=1 ORDER BY location_id", (wid,))
    loc_opts = option_map(loc_df.assign(label=loc_df["location_code"] + "（限容" + loc_df["max_volume"].astype(str) + "m³）"), "location_id", "label")
    if not loc_opts:
        st.warning("该仓库下没有启用的货位，请先在“仓库与货位”中新增货位。")
        return None
    lkeys = list(loc_opts.keys())
    def_lid = existing.get("location_id")
    lidx = [loc_opts[k] for k in lkeys].index(def_lid) if def_lid in loc_opts.values() else 0
    loc_label = st.selectbox("目标货位" if is_in else "出货货位", lkeys, index=lidx, key=f"{prefix}_loc")
    lid = loc_opts[loc_label]

    g_df = query_df("SELECT goods_id, goods_name, spec, reference_price, unit FROM goods WHERE enabled=1 ORDER BY goods_id")
    g_opts = option_map(g_df, "goods_id", "goods_name", "spec")
    gkeys = list(g_opts.keys())
    def_gid = existing.get("goods_id")
    gidx = [g_opts[k] for k in gkeys].index(def_gid) if def_gid in g_opts.values() else 0
    g_label = st.selectbox("商品", gkeys, index=gidx, key=f"{prefix}_goods")
    gid = g_opts[g_label]
    default_price = float(existing.get("unit_price") or g_df[g_df["goods_id"] == gid]["reference_price"].iloc[0])

    c1, c2 = st.columns(2)
    btype = c1.selectbox("业务类型", btypes, index=btypes.index(existing["business_type"]) if existing.get("business_type") in btypes else 0, key=f"{prefix}_btype")

    # 往来单位
    if is_in:
        p_df = query_df("SELECT supplier_id AS pid, supplier_name AS pname FROM supplier WHERE enabled=1 ORDER BY supplier_id")
        p_opts = {"（无/非采购）": None, **option_map(p_df, "pid", "pname")}
    else:
        p_df = query_df("SELECT customer_id AS pid, customer_name AS pname FROM customer WHERE enabled=1 ORDER BY customer_id")
        p_opts = {"（无指定客户）": None, **option_map(p_df, "pid", "pname")}
    pkeys = list(p_opts.keys())
    def_pid = existing.get("supplier_id" if is_in else "customer_id")
    pidx = list(p_opts.values()).index(def_pid) if def_pid in p_opts.values() else 0
    partner = c2.selectbox("供应商" if is_in else "客户/领用单位", pkeys, index=pidx, key=f"{prefix}_partner")

    # 批次与现存提示
    bno_default = existing.get("batch_no", "") or f"PC{date.today().strftime('%y%m%d')}-{gid[-3:]}"
    bno = st.text_input("批次号（留空也可，默认填入商品批次）", value=bno_default, key=f"{prefix}_batch")
    stock_now = query_df(
        "SELECT quantity FROM inventory WHERE location_id=%s AND goods_id=%s AND batch_no=%s",
        (lid, gid, bno.strip()),
    )
    avail_qty = int(stock_now["quantity"].iloc[0]) if not stock_now.empty else 0
    if not is_in:
        st.info(f"当前所选货位 + 商品 + 批次可用库存为：**{avail_qty}**（确认出库数量不可超过该值）")

    c3, c4 = st.columns(2)
    qty = c3.number_input("数量", min_value=1, value=int(existing.get("quantity", 50)), step=1, key=f"{prefix}_qty")
    price = c4.number_input("单价（元）", min_value=0.0, value=default_price, step=1.0, key=f"{prefix}_price")
    dkey = "inbound_date" if is_in else "outbound_date"
    default_day = existing.get(dkey) or date.today()
    if isinstance(default_day, str):
        default_day = datetime.strptime(default_day[:10], "%Y-%m-%d").date()
    day_val = st.date_input("单据日期", value=default_day, key=f"{prefix}_date")
    remark = st.text_input("备注", value=existing.get("remark", ""), key=f"{prefix}_remark")
    return {
        "business_type": btype, "warehouse_id": wid, "location_id": lid, "goods_id": gid,
        "batch_no": bno.strip(), "quantity": int(qty), "unit_price": float(price), "remark": remark,
        dkey: day_val,
        ("supplier_id" if is_in else "customer_id"): p_opts[partner],
    }


def page_orders(user, kind: str):
    is_in = kind == "in"
    title = "📥 入库管理" if is_in else "📤 出库管理"
    st.header(title)
    st.caption("业务规则：录入后默认为“待入库/待出库”，此时可任意修改或删除；点击“确认入库/出库”后才在事务中变动库存；状态一次性流转防止重复记账。")
    tab1, tab2, tab3 = st.tabs(["新增单据", "多条件查询与导出", "单据处理（确认/修改/撤销/删除）"])

    create_fn = create_inbound if is_in else create_outbound
    confirm_fn = confirm_inbound if is_in else confirm_outbound
    cancel_fn = cancel_inbound if is_in else cancel_outbound
    delete_fn = delete_inbound if is_in else delete_outbound
    update_fn = update_inbound if is_in else update_outbound
    status_pending = "待入库" if is_in else "待出库"
    status_done = "已入库" if is_in else "已出库"
    id_col = "inbound_id" if is_in else "outbound_id"
    tname = "inbound_order" if is_in else "outbound_order"

    with tab1:
        st.subheader("录入新单据")
        data = _order_form_fields(user, kind, prefix=f"new_{kind}")
        confirm_now = st.checkbox("保存后立即确认生效（直接变动库存）", value=False, key=f"new_{kind}_imm")
        if st.button("提交新增单据", type="primary", key=f"new_{kind}_btn"):
            if data is None:
                st.error("请先完善货位等信息。")
            else:
                ok, res = run_safe(create_fn, data, user["username"], confirm_now)
                if ok:
                    st.success(f"入库单 {res[1]} 已保存" if is_in else f"出库单 {res[1]} 已保存")
                else:
                    st.error(res)

    with tab2:
        c1, c2, c3, c4 = st.columns(4)
        wh_opts = allowed_warehouse_options(user, include_blank=True)
        wh_label = c1.selectbox("仓库筛选", list(wh_opts.keys()), key=f"{kind}_q_wh")
        st_filter = c2.selectbox("状态筛选", ["全部", status_pending, status_done, "已取消"], key=f"{kind}_q_st")
        bt_opts = ["全部"] + (INBOUND_TYPES if is_in else OUTBOUND_TYPES)
        bt_filter = c3.selectbox("业务类型", bt_opts, key=f"{kind}_q_bt")
        kw = c4.text_input("单号/商品/批次/备注关键字", key=f"{kind}_q_kw")
        d1, d2 = st.columns(2)
        d_start = d1.date_input("开始日期", value=date.today() - timedelta(days=30), key=f"{kind}_q_d1")
        d_end = d2.date_input("结束日期", value=date.today() + timedelta(days=1), key=f"{kind}_q_d2")
        df = query_orders(kind, user=user, warehouse_id=wh_opts[wh_label], status=st_filter,
                          business_type=bt_filter, date_start=d_start, date_end=d_end, keyword=kw or None)
        st.write(f"查询结果：**{len(df)}** 张单据")
        st.dataframe(df.drop(columns=["单据ID"]), use_container_width=True, hide_index=True)
        st.download_button("📥 导出查询结果 CSV", to_csv_bytes(df.drop(columns=["单据ID"])),
                           file_name=f"{'入库' if is_in else '出库'}单据导出.csv", mime="text/csv", key=f"{kind}_dl")

    with tab3:
        df = query_orders(kind, user=user)
        if df.empty:
            st.info("当前暂无可操作单据。")
            return
        labels = df.apply(lambda r: f"{r['单号']}｜{r['商品名称']}｜数量 {r['数量']}｜{r['状态']}", axis=1).tolist()
        sel_label = st.selectbox("选择要处理的单据", labels, key=f"{kind}_op_sel")
        sel_row = df.iloc[labels.index(sel_label)]
        rid = int(sel_row["单据ID"])
        cur_status = sel_row["状态"]
        st.write(f"当前选中：**{sel_row['单号']}**，状态：**{cur_status}**，货位：`{sel_row['货位编号']}`")

        b1, b2, b3, b4 = st.columns(4)
        if b1.button(f"✅ 确认{'入库' if is_in else '出库'}", type="primary", use_container_width=True, key=f"{kind}_cf"):
            ok, res = run_safe(confirm_fn, rid, user["username"])
            (st.success(f"已确认，单号 {res}，库存已同步更新！") if ok else st.error(res))
            if ok:
                st.rerun()
        if b2.button("↩️ 取消/撤销单据", use_container_width=True, key=f"{kind}_cc"):
            ok, res = run_safe(cancel_fn, rid, user["username"])
            (st.success(f"单据 {res} 已取消/撤销。") if ok else st.error(res))
            if ok:
                st.rerun()

        with st.expander("🗑️ 物理删除单据（二次确认，仅未生效单据可删）"):
            st.warning("物理删除将永久移除该条单据记录。已入库/已出库单据受保护，系统会拦截删除。")
            confirm_del = st.checkbox("我已确认删除该单据", key=f"{kind}_del_chk")
            if st.button("确认执行删除", key=f"{kind}_del_btn"):
                if not confirm_del:
                    st.warning("请先勾选确认框。")
                else:
                    ok, res = run_safe(delete_fn, rid, user["username"])
                    (st.success(f"单据 {res} 已删除。") if ok else st.error(res))
                    if ok:
                        st.rerun()

        st.markdown("---")
        st.subheader("修改选中的单据（仅限待处理状态）")
        raw = query_df(f"SELECT * FROM {tname} WHERE {id_col}=%s", (rid,)).iloc[0].to_dict()
        if raw["status"] != status_pending:
            st.info(f"当前单据状态为“{raw['status']}”，不可直接修改。仅“{status_pending}”状态可修改。")
        else:
            data = _order_form_fields(user, kind, prefix=f"edit_{kind}_{rid}", existing=raw)
            if st.button("💾 保存修改", type="secondary", key=f"{kind}_save_edit"):
                ok, res = run_safe(update_fn, rid, data, user["username"])
                (st.success("单据修改成功！") if ok else st.error(res))
                if ok:
                    st.rerun()


def page_stock_check(user):
    st.header("🔍 库存盘点与盈亏调整")
    st.caption("盘点说明：选择现有库存批次后自动带出账面数；录入实盘数后系统计算盈亏差异（实盘－账面），确认调整后按差异原子增减库存。")
    t1, t2 = st.tabs(["新建盘点单", "盘点单查询与处理"])

    with t1:
        wh_opts = allowed_warehouse_options(user)
        wh_label = st.selectbox("盘点仓库", list(wh_opts.keys()), key="sc_wh")
        wid = wh_opts[wh_label]
        inv_all = query_inventory(user=user, warehouse_id=wid)
        if inv_all.empty:
            st.warning("该仓库暂无库存记录可供盘点。")
        else:
            opts = inv_all.apply(lambda r: f"{r['location_code']}｜{r['goods_id']} {r['goods_name']}｜批次 {r['batch_no']}｜账面 {r['quantity']}", axis=1).tolist()
            sel = st.selectbox("选择盘点批次（货位/商品/批次）", opts, key="sc_item")
            row = inv_all.iloc[opts.index(sel)]
            st.info(f"当前账面库存：**{int(row['quantity'])} {row['unit']}**（安全库存 {int(row['safety_stock'])}）")
            actual = st.number_input("实盘清点数量", min_value=0, value=int(row["quantity"]), step=1)
            diff = int(actual) - int(row["quantity"])
            st.write(f"预计盈亏差异：**{diff:+d}**")
            remark = st.text_input("盘点说明", value="月度抽盘", key="sc_remark")
            cdate = st.date_input("盘点日期", value=date.today(), key="sc_date")
            imm = st.checkbox("保存后立即确认调整库存", value=False)
            if st.button("保存盘点单", type="primary"):
                d = {"warehouse_id": wid, "location_id": row["location_id"], "goods_id": row["goods_id"],
                     "batch_no": row["batch_no"], "actual_quantity": int(actual), "check_date": cdate, "remark": remark}
                ok, res = run_safe(create_stock_check, d, user["username"], imm)
                (st.success(f"盘点单 {res[1]} 已创建。") if ok else st.error(res))

    with t2:
        c1, c2 = st.columns(2)
        st_f = c1.selectbox("状态筛选", ["全部", "待处理", "已调整", "已取消"], key="sc_filter_st")
        kw = c2.text_input("单号/货位关键字", key="sc_filter_kw")
        sql = ("SELECT s.check_id, s.check_no AS 盘点单号, w.warehouse_name AS 仓库, l.location_code AS 货位, "
               "s.goods_id AS 商品编号, g.goods_name AS 商品名称, s.batch_no AS 批次号, s.book_quantity AS 账面数, "
               "s.actual_quantity AS 实盘数, s.diff_quantity AS 盈亏数, s.check_date AS 盘点日期, s.status AS 状态, s.remark AS 备注 "
               "FROM stock_check s JOIN warehouse w ON s.warehouse_id=w.warehouse_id "
               "JOIN storage_location l ON s.location_id=l.location_id "
               "JOIN goods g ON s.goods_id=g.goods_id WHERE 1=1")
        params = []
        if st_f != "全部":
            sql += " AND s.status=%s"
            params.append(st_f)
        if kw:
            sql += " AND (s.check_no LIKE %s OR s.location_id LIKE %s)"
            params.extend([f"%{kw}%", f"%{kw}%"])
        sql += " ORDER BY s.check_id DESC"
        df = query_df(sql, params)
        st.dataframe(df.drop(columns=["check_id"]), use_container_width=True, hide_index=True)
        st.download_button("📥 导出盘点单 CSV", to_csv_bytes(df.drop(columns=["check_id"])), "盘点单导出.csv", "text/csv")

        pending = df[df["状态"] == "待处理"]
        if not pending.empty:
            st.subheader("处理选中的待处理盘点单")
            labels = [f"{r['盘点单号']}｜{r['商品名称']}｜盈亏 {r['盈亏数']:+d}" for _, r in pending.iterrows()]
            plabel = st.selectbox("选择盘点单", labels)
            crow = pending.iloc[labels.index(plabel)]
            cid = int(crow["check_id"])
            b1, b2 = st.columns(2)
            if b1.button("✅ 确认调整库存", type="primary"):
                ok, res = run_safe(confirm_stock_check, cid, user["username"])
                (st.success(f"盘点单 {res} 已完成库存调整。") if ok else st.error(res))
                if ok:
                    st.rerun()
            new_act = b2.number_input("修改实盘数（先改后点下方保存）", min_value=0, value=int(crow["实盘数"]), key="sc_edit_act")
            b3, b4 = st.columns(2)
            if b3.button("💾 保存实盘数修改"):
                ok, res = run_safe(update_stock_check, cid, int(new_act), crow["备注"], user["username"])
                (st.success("实盘数量已修改。") if ok else st.error(res))
                if ok:
                    st.rerun()
            if b4.button("🗑️ 删除该盘点单"):
                ok, res = run_safe(delete_stock_check, cid, user["username"])
                (st.success(f"盘点单 {res} 已删除。") if ok else st.error(res))
                if ok:
                    st.rerun()


def _generic_master_crud(user, table_label: str, table: str, pk_col: str, fields_spec: list, query_cols: str,
                         create_fn, update_fn, delete_fn, order_by: str, label_formatter):
    """基础资料页通用渲染器（字段定义驱动，避免重复表单代码）。"""
    can_edit = user["role"] in (ROLE_ADMIN, ROLE_MANAGER)
    df = query_df(f"SELECT {query_cols} FROM {table} ORDER BY {order_by}")
    c1, c2 = st.columns([2, 1])
    kw = c1.text_input(f"{table_label}关键字筛选", placeholder="输入编号或名称过滤", key=f"{table}_kw")
    if kw:
        mask = df.astype(str).apply(lambda col: col.str.contains(kw, case=False, na=False)).any(axis=1)
        view_df = df[mask]
    else:
        view_df = df
    st.dataframe(view_df, use_container_width=True, hide_index=True)
    st.download_button(f"📥 导出{table_label} CSV", to_csv_bytes(view_df), f"{table_label}.csv", "text/csv", key=f"{table}_csv")

    if not can_edit:
        st.info("当前角色仅可查看资料；修改基础资料需“系统管理员”或“仓库主管”权限。")
        return

    t1, t2 = st.tabs(["新增记录", "修改/删除记录"])
    with t1:
        vals = {}
        cols = st.columns(2)
        for i, spec in enumerate(fields_spec):
            key, label, ftype, opts, default = spec
            if key == pk_col or ftype == "readonly_new":
                continue
            vals[key] = _widget_input(f"add_{table}_{key}", label, ftype, opts, default, cols[i % 2])
        pk_default = str(defaults_for_pk(table)).strip()
        new_pk = st.text_input(f"新增{table_label}编号（主键）", value=pk_default, key=f"add_{table}_{pk_col}")
        if st.button(f"新增{table_label}", type="primary", key=f"add_{table}_btn"):
            vals[pk_col] = new_pk
            ok, res = run_safe(create_fn, vals, user["username"])
            (st.success(f"新增成功：{res}") if ok else st.error(res))
            if ok:
                st.rerun()

    with t2:
        if df.empty:
            st.info("暂无数据。")
            return
        pk_opts = {label_formatter(r): r[pk_col] for _, r in df.iterrows()}
        sel = st.selectbox(f"选择要修改/删除的{table_label}", list(pk_opts.keys()), key=f"upd_{table}_sel")
        pk_val = pk_opts[sel]
        row = df[df[pk_col] == pk_val].iloc[0].to_dict()
        uvals = {}
        cols = st.columns(2)
        for i, spec in enumerate(fields_spec):
            key, label, ftype, opts, default = spec
            if key == pk_col or ftype == "readonly_new":
                continue
            current = row.get(key, default)
            if ftype in ("int", "bool_int") and current is not None:
                current = int(current)
            uvals[key] = _widget_input(f"upd_{table}_{pk_val}_{key}", label, ftype, opts, current, cols[i % 2])
        if st.button("💾 保存修改", type="primary", key=f"upd_{table}_btn"):
            ok, res = run_safe(update_fn, pk_val, uvals, user["username"])
            (st.success("修改成功！") if ok else st.error(res))
            if ok:
                st.rerun()

        st.markdown("---")
        st.warning("删除前系统会自动检查外键引用。若已被库存或单据引用，建议将状态改为“停用”。")
        del_ok = st.checkbox("确认删除当前选中记录", key=f"del_{table}_chk")
        if st.button("🗑️ 执行物理删除", key=f"del_{table}_btn"):
            if not del_ok:
                st.warning("请先勾选确认框。")
            else:
                ok, res = run_safe(delete_fn, pk_val, user["username"])
                (st.success("删除成功。") if ok else st.error(res))
                if ok:
                    st.rerun()


def defaults_for_pk(table: str) -> str:
    prefixes = {"goods": "G", "supplier": "S", "customer": "C", "warehouse": "WH"}
    p = prefixes.get(table, "X")
    try:
        df = query_df(f"SELECT { {'goods':'goods_id','supplier':'supplier_id','customer':'customer_id','warehouse':'warehouse_id'}[table] } AS id FROM {table} ORDER BY id DESC LIMIT 1")
        if df.empty:
            n = 1
        else:
            digits = "".join(ch for ch in str(df["id"].iloc[0]) if ch.isdigit())
            n = int(digits) + 1
    except Exception:
        n = 1
    width = 7 if p in ("G", "S", "C") else 4
    return f"{p}{n:0{width}d}"


def _widget_input(key, label, ftype, opts, default, col):
    with col:
        if ftype == "text":
            return st.text_input(label, value="" if default is None else str(default), key=key)
        if ftype == "select":
            options = list(opts)
            idx = options.index(default) if default in options else 0
            return st.selectbox(label, options, index=idx, key=key)
        if ftype == "int":
            return int(st.number_input(label, value=int(default if default is not None else 0), step=1, key=key))
        if ftype == "float":
            return float(st.number_input(label, value=float(default if default is not None else 0.0), step=0.01, key=key))
        if ftype == "bool_int":
            v = st.selectbox(label, ["启用(1)", "停用(0)"], index=0 if int(default if default is not None else 1) == 1 else 1, key=key)
            return 1 if v.startswith("启用") else 0
    return default


def page_goods(user):
    st.header("🏷️ 商品资料维护")
    specs = [
        ("goods_id", "商品编号", "readonly_new", None, ""),
        ("goods_name", "商品名称", "text", None, ""),
        ("category", "商品类别", "select", CATEGORIES, CATEGORIES[0]),
        ("spec", "规格型号", "text", None, ""),
        ("unit", "计量单位", "text", None, "件"),
        ("unit_volume", "单位体积(m³)", "float", None, 0.01),
        ("reference_price", "参考单价(元)", "float", None, 100.0),
        ("safety_stock", "安全库存", "int", None, 50),
        ("max_stock", "库存上限", "int", None, 1000),
        ("enabled", "启用状态", "bool_int", None, 1),
    ]
    _generic_master_crud(
        user, "商品资料", "goods", "goods_id", specs,
        "goods_id, goods_name, category, spec, unit, unit_volume, reference_price, safety_stock, max_stock, enabled",
        create_goods, update_goods, delete_goods, "goods_id",
        lambda r: f"{r['goods_id']}｜{r['goods_name']}（{r['category']}）",
    )

    can_edit = user["role"] in (ROLE_ADMIN, ROLE_MANAGER)
    with st.expander("📤 商品 CSV 批量导入（功能扩展）"):
        st.write("支持批量导入新商品。请先下载模板，按列填写后上传（重复商品编号会被跳过并提示原因）。")
        tpl = pd.DataFrame([
            {"goods_id": "G0000101", "goods_name": "示例电子元件A", "category": "半成品", "spec": "M-100", "unit": "个",
             "unit_volume": 0.001, "reference_price": 25.5, "safety_stock": 50, "max_stock": 2000, "enabled": 1}
        ])
        st.download_button("下载导入模板 CSV", to_csv_bytes(tpl), "goods_import_template.csv", "text/csv", key="goods_tpl_dl")
        up = st.file_uploader("上传填写好的商品 CSV 文件", type=["csv"], key="goods_upload")
        if up is not None and can_edit and st.button("执行批量导入", key="goods_import_btn"):
            try:
                udf = pd.read_csv(up, dtype={"goods_id": str}).fillna("")
                ok_cnt, errors = import_goods_rows(udf.to_dict("records"), user["username"])
                st.success(f"成功导入 {ok_cnt} 条商品。")
                if errors:
                    st.error(f"共 {len(errors)} 行失败：{errors[:10]}")
            except Exception as exc:  # noqa: BLE001
                st.error(friendly_error(exc))


def page_warehouses(user):
    st.header("🏭 仓库与货位管理")
    t1, t2 = st.tabs(["仓库信息维护", "货位信息维护与容积占用"])
    wh_specs = [
        ("warehouse_id", "仓库编号", "readonly_new", None, ""),
        ("warehouse_name", "仓库名称", "text", None, ""),
        ("warehouse_type", "仓库类型", "select", WAREHOUSE_TYPES, "综合仓"),
        ("address", "仓库地址", "text", None, ""),
        ("manager_name", "负责人", "text", None, ""),
        ("phone", "联系电话", "text", None, ""),
        ("status", "仓库状态", "select", ["启用", "停用"], "启用"),
        ("remark", "备注", "text", None, ""),
    ]
    with t1:
        _generic_master_crud(
            user, "仓库", "warehouse", "warehouse_id", wh_specs,
            "warehouse_id, warehouse_name, warehouse_type, address, manager_name, phone, status, remark",
            create_warehouse, update_warehouse, delete_warehouse, "warehouse_id",
            lambda r: f"{r['warehouse_id']}｜{r['warehouse_name']}",
        )

    with t2:
        loc_df = query_df(
            "SELECT l.location_id AS 货位编号, l.warehouse_id AS 仓库编号, l.zone_code AS 库区, l.location_code AS 货位编码, "
            "l.max_volume AS 最大容积m3, COALESCE(SUM(i.quantity*g.unit_volume),0) AS 已占容积m3, "
            "CASE WHEN l.max_volume>0 THEN ROUND(COALESCE(SUM(i.quantity*g.unit_volume),0)/l.max_volume*100,1) ELSE 0 END AS 容积使用率百分比, "
            "l.enabled AS 启用标记 FROM storage_location l "
            "LEFT JOIN inventory i ON l.location_id=i.location_id LEFT JOIN goods g ON i.goods_id=g.goods_id "
            "GROUP BY l.location_id, l.warehouse_id, l.zone_code, l.location_code, l.max_volume, l.enabled ORDER BY l.location_id"
        )
        st.dataframe(loc_df, use_container_width=True, hide_index=True)
        can_edit = user["role"] in (ROLE_ADMIN, ROLE_MANAGER)
        if can_edit:
            loc_specs = [
                ("location_id", "货位主键编号", "readonly_new", None, ""),
                ("warehouse_id", "所属仓库编号", "select", [w["warehouse_id"] for _, w in query_df("SELECT warehouse_id FROM warehouse ORDER BY warehouse_id").iterrows()], "WH0001"),
                ("zone_code", "库区代码", "text", None, "A"),
                ("location_code", "货位编码", "text", None, "A02-01"),
                ("max_volume", "最大容积(m³)", "float", None, 30.0),
                ("enabled", "是否启用", "bool_int", None, 1),
            ]
            st.subheader("新增/修改/删除货位")
            ta, tb = st.tabs(["新增货位", "修改/删除货位"])
            with ta:
                vals = {}
                cs = st.columns(2)
                for i, spec in enumerate(loc_specs[1:], 1):
                    vals[spec[0]] = _widget_input(f"addloc_{spec[0]}", spec[1], spec[2], spec[3], spec[4], cs[i % 2])
                wid_for_default = vals.get("warehouse_id", "WH0001")
                lid_new = st.text_input("货位主键编号（建议 仓库编号-编码）", value=f"{wid_for_default}-A02-01", key="new_loc_pk")
                if st.button("新增货位", type="primary"):
                    vals["location_id"] = lid_new
                    ok, res = run_safe(create_location, vals, user["username"])
                    (st.success(f"货位 {res} 已新增。") if ok else st.error(res))
                    if ok:
                        st.rerun()
            with tb:
                lopts = {r["货位编号"]: r for _, r in loc_df.iterrows()}
                sel_l = st.selectbox("选择货位", list(lopts.keys()))
                lrow = lopts[sel_l]
                lvals = {}
                ecs = st.columns(2)
                for i, spec in enumerate(loc_specs[1:], 1):
                    k = spec[0]
                    cur = lrow["仓库编号"] if k == "warehouse_id" else (lrow["最大容积m3"] if k == "max_volume" else (lrow["启用标记"] if k == "enabled" else lrow[{"zone_code": "库区", "location_code": "货位编码"}[k]]))
                    lvals[k] = _widget_input(f"editloc_{k}", spec[1], spec[2], spec[3], cur, ecs[i % 2])
                if st.button("保存货位修改", type="primary"):
                    ok, res = run_safe(update_location, sel_l, lvals, user["username"])
                    (st.success("货位已更新。") if ok else st.error(res))
                if st.button("删除货位（需无引用）"):
                    ok, res = run_safe(delete_location, sel_l, user["username"])
                    (st.success("货位已删除。") if ok else st.error(res))


def page_partners(user):
    st.header("🤝 往来单位维护（供应商与客户）")
    t1, t2 = st.tabs(["供应商管理", "客户/领用单位管理"])
    sup_specs = [
        ("supplier_id", "供应商编号", "readonly_new", None, ""),
        ("supplier_name", "供应商名称", "text", None, ""),
        ("contact_person", "联系人", "text", None, ""),
        ("phone", "联系电话", "text", None, ""),
        ("address", "联系地址", "text", None, ""),
        ("credit_level", "信用等级", "select", ["A", "B", "C"], "B"),
        ("enabled", "是否启用", "bool_int", None, 1),
    ]
    cust_specs = [
        ("customer_id", "客户编号", "readonly_new", None, ""),
        ("customer_name", "客户/单位名称", "text", None, ""),
        ("customer_type", "类型", "select", ["销售客户", "内部领用"], "销售客户"),
        ("contact_person", "联系人", "text", None, ""),
        ("phone", "联系电话", "text", None, ""),
        ("address", "联系地址", "text", None, ""),
        ("enabled", "是否启用", "bool_int", None, 1),
    ]
    with t1:
        _generic_master_crud(
            user, "供应商", "supplier", "supplier_id", sup_specs,
            "supplier_id, supplier_name, contact_person, phone, address, credit_level, enabled",
            create_supplier, update_supplier, delete_supplier, "supplier_id",
            lambda r: f"{r['supplier_id']}｜{r['supplier_name']}",
        )
    with t2:
        _generic_master_crud(
            user, "客户", "customer", "customer_id", cust_specs,
            "customer_id, customer_name, customer_type, contact_person, phone, address, enabled",
            create_customer, update_customer, delete_customer, "customer_id",
            lambda r: f"{r['customer_id']}｜{r['customer_name']}",
        )


def page_statistics(user):
    st.header("📈 统计分析与可视化")
    inv_df = query_inventory(user=user)
    in_df = query_orders("in", user=user, status="已入库")
    out_df = query_orders("out", user=user, status="已出库")

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("各商品类别库存金额（元）")
        if not inv_df.empty:
            tmp = inv_df.copy()
            tmp["stock_amount"] = num_series(tmp["stock_amount"])
            st.bar_chart(tmp.groupby("category")["stock_amount"].sum())
        cat_summary = inv_df.groupby(["category", "unit"]).agg(库存总数量=("quantity", "sum"), 库存金额合计=("stock_amount", "sum")).reset_index() if not inv_df.empty else pd.DataFrame()
        st.dataframe(cat_summary, use_container_width=True, hide_index=True)

    with c2:
        st.subheader("各仓库入库/出库累计数量对比")
        wh_in = in_df.assign(数量=num_series(in_df["数量"])).groupby("仓库名称")["数量"].sum().rename("已入库数量") if not in_df.empty else pd.Series(dtype=float)
        wh_out = out_df.assign(数量=num_series(out_df["数量"])).groupby("仓库名称")["数量"].sum().rename("已出库数量") if not out_df.empty else pd.Series(dtype=float)
        comp = pd.concat([wh_in, wh_out], axis=1).fillna(0)
        st.bar_chart(comp)
        st.dataframe(comp.reset_index(), use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("供应商供货入库排行 TOP 10")
    if not in_df.empty:
        in_tmp = in_df.copy()
        in_tmp["数量"] = num_series(in_tmp["数量"])
        in_tmp["金额"] = num_series(in_tmp["金额"])
        top_sup = in_tmp.groupby("供应商名称").agg(累计入库数量=("数量", "sum"), 采购金额=("金额", "sum")).sort_values("累计入库数量", ascending=False).head(10)
        st.bar_chart(top_sup[["采购金额"]])
        st.dataframe(top_sup.reset_index(), use_container_width=True, hide_index=True)

    st.subheader("货品出入库周转排行（按出入库总件数）")
    if not in_df.empty or not out_df.empty:
        gi = in_df.groupby(["商品编号", "商品名称"])["数量"].sum() if not in_df.empty else pd.Series(dtype=float)
        go = out_df.groupby(["商品编号", "商品名称"])["数量"].sum() if not out_df.empty else pd.Series(dtype=float)
        turn = pd.DataFrame({"累计入库": gi, "累计出库": go}).fillna(0)
        turn["出入库合计"] = turn["累计入库"] + turn["累计出库"]
        turn = turn.sort_values("出入库合计", ascending=False).head(15)
        st.dataframe(turn.reset_index(), use_container_width=True, hide_index=True)
        st.download_button("📥 导出周转统计 CSV", to_csv_bytes(turn.reset_index()), "商品周转统计.csv", "text/csv")


def page_users(user):
    st.header("👤 系统用户与权限管理")
    df = query_df(
        "SELECT u.user_id, u.username AS 用户名, u.real_name AS 姓名, u.role AS 角色, u.warehouse_id AS 所属仓库, "
        "w.warehouse_name AS 仓库名称, u.enabled AS 启用标记, u.created_at AS 创建时间 FROM sys_user u "
        "LEFT JOIN warehouse w ON u.warehouse_id=w.warehouse_id ORDER BY u.user_id"
    )
    st.dataframe(df, use_container_width=True, hide_index=True)
    t1, t2 = st.tabs(["新增系统用户", "修改用户/重置密码"])
    wh_opts = {"（不限仓库）": None, **{f"{r['warehouse_id']}｜{r['warehouse_name']}": r["warehouse_id"] for _, r in query_df("SELECT warehouse_id, warehouse_name FROM warehouse").iterrows()}}
    with t1:
        c1, c2 = st.columns(2)
        uname = c1.text_input("登录用户名（字母数字下划线）", key="nu_uname")
        pwd = c2.text_input("初始密码（≥6位）", type="password", key="nu_pwd")
        real = c1.text_input("真实姓名", key="nu_real")
        role = c2.selectbox("角色", ALL_ROLES, key="nu_role")
        whl = st.selectbox("所属仓库（入库员/出库员按所属仓库隔离数据）", list(wh_opts.keys()), key="nu_wh")
        if st.button("创建用户", type="primary"):
            d = {"username": uname, "password": pwd, "real_name": real, "role": role, "warehouse_id": wh_opts[whl]}
            ok, res = run_safe(create_user, d, user["username"])
            (st.success(f"用户 {res} 创建成功！") if ok else st.error(res))
            if ok:
                st.rerun()

    with t2:
        if not df.empty:
            opts = {f"{r['用户名']}｜{r['姓名']}（{r['角色']}）": int(r["user_id"]) for _, r in df.iterrows()}
            sel = st.selectbox("选择用户", list(opts.keys()))
            uid = opts[sel]
            row = df[df["user_id"] == uid].iloc[0]
            c1, c2 = st.columns(2)
            real = c1.text_input("姓名", value=row["姓名"], key="eu_real")
            role = c2.selectbox("角色", ALL_ROLES, index=ALL_ROLES.index(row["角色"]), key="eu_role")
            whl = st.selectbox("所属仓库", list(wh_opts.keys()), index=list(wh_opts.values()).index(row["所属仓库"]), key="eu_wh")
            en = st.selectbox("账号状态", ["启用", "停用"], index=0 if int(row["启用标记"]) == 1 else 1, key="eu_en")
            newp = st.text_input("重置密码（留空表示不修改密码）", value="", type="password", key="eu_pwd")
            if st.button("保存用户设置", type="primary"):
                d = {"real_name": real, "role": role, "warehouse_id": wh_opts[whl], "enabled": 1 if en == "启用" else 0, "password": newp}
                ok, res = run_safe(update_user, uid, d, user["username"])
                (st.success("用户设置已保存。") if ok else st.error(res))
                if ok:
                    st.rerun()


def page_logs_backup(user):
    st.header("🗂️ 操作日志与数据备份")
    t1, t2 = st.tabs(["操作日志查询", "数据备份与恢复"])
    with t1:
        c1, c2, c3 = st.columns(3)
        u_filter = c1.text_input("操作账号筛选")
        a_filter = c2.text_input("操作类型筛选（如 确认入库）")
        limit = c3.number_input("最多显示条数", min_value=20, value=200, step=20)
        sql = "SELECT log_id, username AS 操作账号, action_type AS 操作类型, table_name AS 数据表, record_key AS 记录标识, detail AS 详情, created_at AS 操作时间 FROM operation_log WHERE 1=1"
        params = []
        if u_filter:
            sql += " AND username LIKE %s"
            params.append(f"%{u_filter}%")
        if a_filter:
            sql += " AND action_type LIKE %s"
            params.append(f"%{a_filter}%")
        sql += f" ORDER BY log_id DESC LIMIT {int(limit)}"
        df = query_df(sql, params)
        st.dataframe(df.drop(columns=["log_id"]), use_container_width=True, hide_index=True)
        st.download_button("📥 导出日志 CSV", to_csv_bytes(df), "操作日志.csv", "text/csv")

    with t2:
        st.subheader("一键备份业务数据")
        st.write("将系统主要业务表分别导出为 CSV（UTF-8 编码，可直接用 Excel 打开），并打包为一个 ZIP 文件下载保存。")
        all_tables = ["warehouse", "storage_location", "goods", "supplier", "customer", "inventory",
                      "inbound_order", "outbound_order", "stock_check", "operation_log"]
        picked = st.multiselect("选择要备份的数据表", all_tables, default=all_tables[:9])
        if st.button("生成备份压缩包"):
            data = make_backup_zip(picked, user["username"])
            st.session_state["last_backup_bytes"] = data
            st.success("备份包已生成，请点击下方按钮下载。")
        if st.session_state.get("last_backup_bytes"):
            st.download_button("⬇️ 下载 ZIP 备份文件", st.session_state["last_backup_bytes"],
                               file_name=f"wms_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip", mime="application/zip")


def render_main_app():
    user = st.session_state["user"]
    st.markdown(
        "<style>.stApp{background-color:#ffffff;} [data-testid='stMetric']{background:#f8fafc;padding:12px;border-radius:10px;border:1px solid #e2e8f0;}"
        "h1,h2,h3{color:#1e3a8a;} section[data-testid='stSidebar']{background-color:#f4f7fb;}</style>",
        unsafe_allow_html=True,
    )
    st.sidebar.title("📦 仓库管理系统")
    st.sidebar.write(f"当前用户：**{user['real_name']}**（{user['username']}）")
    st.sidebar.caption(f"角色：{user['role']}")
    if user.get("warehouse_id") and user["role"] in (ROLE_IN, ROLE_OUT):
        st.sidebar.caption(f"数据权限：仅限仓库 {user['warehouse_id']}")

    pages = {
        "📊 运营驾驶舱": page_dashboard,
        "📦 库存查询与预警": page_inventory,
        "📥 入库管理": lambda u: page_orders(u, "in"),
        "📤 出库管理": lambda u: page_orders(u, "out"),
        "🔍 库存盘点": page_stock_check,
        "🏷️ 商品资料维护": page_goods,
        "🏭 仓库与货位": page_warehouses,
        "🤝 往来单位维护": page_partners,
        "📈 统计分析": page_statistics,
        "👤 系统用户管理": page_users,
        "🗂️ 操作日志与备份": page_logs_backup,
    }
    role_pages = {
        ROLE_ADMIN: list(pages.keys()),
        ROLE_MANAGER: [k for k in pages if k != "👤 系统用户管理"],
        ROLE_IN: ["📊 运营驾驶舱", "📦 库存查询与预警", "📥 入库管理"],
        ROLE_OUT: ["📊 运营驾驶舱", "📦 库存查询与预警", "📤 出库管理"],
    }[user["role"]]

    choice = st.sidebar.radio("功能导航菜单", role_pages, label_visibility="collapsed")
    st.sidebar.divider()
    with st.sidebar.expander("修改我的密码"):
        old_p = st.text_input("原密码", type="password", key="cp_old")
        new_p = st.text_input("新密码（≥6位）", type="password", key="cp_new")
        if st.button("确认修改密码", key="cp_btn"):
            ok, res = run_safe(change_password, user["username"], old_p, new_p, user["username"])
            (st.success("密码修改成功！") if ok else st.error(res))

    if st.sidebar.button("退出登录", use_container_width=True):
        st.session_state.pop("user", None)
        st.rerun()

    try:
        pages[choice](user)
    except Exception as exc:  # noqa: BLE001
        st.error(f"页面数据加载失败：{friendly_error(exc)}")
        st.caption("请检查数据库连接、网络状态以及 warehouse_db.sql 是否已完整导入。")


def main():
    st.set_page_config(page_title="仓库管理系统", page_icon="📦", layout="wide")
    if "user" not in st.session_state:
        render_login()
    else:
        render_main_app()


# Streamlit 运行时 __name__ 为 "__main__"，自动进入界面；测试脚本 import app 时不会触发界面执行
if __name__ == "__main__":
    main()
