# -*- coding: utf-8 -*-
"""Day 2 环境自查脚本：验证 Python 能连接 MySQL 并读取仓库管理系统数据。"""
import pymysql


def main():
    conn = pymysql.connect(
        host="localhost", port=3306, user="root", password="123456",
        database="warehouse_db", charset="utf8mb4",
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            print("MySQL 版本：", cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM goods")
            print("商品记录数：", cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM inventory")
            print("库存记录数：", cur.fetchone()[0])
        print("数据库连接测试通过！")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
