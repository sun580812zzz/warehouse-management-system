# -*- coding: utf-8 -*-
"""
一键初始化数据库脚本：使用 Python pymysql 执行 warehouse_db.sql。
不需要配置 mysql.exe 环境变量，适合在任意电脑上初始化本地数据库。
运行方式：python init_db.py
注意：脚本会重建 warehouse_db 库中的 11 张业务表并重新导入演示数据！
"""
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parent


def split_sql_statements(text: str) -> list:
    """按分号切分 SQL 语句（去除纯注释行，兼容本脚本的建库建表与 INSERT 语句）。"""
    cleaned_lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("--") or not stripped:
            continue
        cleaned_lines.append(line)
    body = "\n".join(cleaned_lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def main():
    sql_path = ROOT / "warehouse_db.sql"
    sql_text = sql_path.read_text(encoding="utf-8")
    conn = pymysql.connect(
        host="localhost", port=3306, user="root", password="123456",
        charset="utf8mb4", autocommit=False,
    )
    try:
        with conn.cursor() as cur:
            for stmt in split_sql_statements(sql_text):
                cur.execute(stmt)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM warehouse_db.inventory")
            inv_cnt = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM warehouse_db.inbound_order")
            inb_cnt = cur.fetchone()[0]
        print(f"数据库初始化成功！warehouse_db 现有库存记录 {inv_cnt} 条、入库单 {inb_cnt} 张。")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
