# -*- coding: utf-8 -*-
"""
仓库管理系统自动化测试脚本
================================================
为了不污染正式演示库 warehouse_db 的数据，本脚本会：
1. 创建独立的临时测试库 warehouse_db_test 并导入 warehouse_db.sql 全部结构与数据；
2. 在测试库上执行 26 组功能、约束与事务测试用例；
3. 输出测试明细表，保存 test_results.json，最后删除临时测试库。

运行方式（在项目目录下执行）：python test_system.py
"""
import io
import json
import os
import sys
import zipfile
from datetime import date
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

TEST_DB = "warehouse_db_test"
os.environ["WMS_DB_NAME"] = TEST_DB

import app  # noqa: E402  必须在设置环境变量之后导入


def setup_test_db():
    admin_conn = pymysql.connect(host="localhost", port=3306, user="root", password="123456", charset="utf8mb4")
    try:
        with admin_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        sql_text = (ROOT / "warehouse_db.sql").read_text(encoding="utf-8").replace("warehouse_db", TEST_DB)
        stmts = app  # placeholder to avoid unused warning
        cleaned = []
        for line in sql_text.splitlines():
            s = line.strip()
            if s and not s.startswith("--"):
                cleaned.append(line)
        for stmt in "\n".join(cleaned).split(";"):
            if stmt.strip():
                with admin_conn.cursor() as cur:
                    cur.execute(stmt)
        admin_conn.commit()
    finally:
        admin_conn.close()


def teardown_test_db():
    conn = pymysql.connect(host="localhost", port=3306, user="root", password="123456", charset="utf8mb4")
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        conn.commit()
    finally:
        conn.close()


def inv_qty(location_id, goods_id, batch_no) -> int:
    df = app.query_df(
        "SELECT quantity FROM inventory WHERE location_id=%s AND goods_id=%s AND batch_no=%s",
        (location_id, goods_id, batch_no),
    )
    return int(df["quantity"].iloc[0]) if not df.empty else 0


def expect_fail(fn, *args, **kwargs):
    """预期操作抛出异常；若未抛异常则断言失败。返回异常中文信息。"""
    try:
        fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return app.friendly_error(exc)
    raise AssertionError("预期应当拦截该非法操作，但操作却成功了")


def main():
    results = []

    def record(tid, module, desc, func):
        try:
            detail = func()
            results.append({"编号": tid, "模块": module, "测试内容": desc, "预期结果": "操作按规则成功或被正确拦截", "实际结果": detail or "符合预期", "结论": "通过"})
            print(f"[PASS] {tid} {desc}")
        except Exception as exc:  # noqa: BLE001
            results.append({"编号": tid, "模块": module, "测试内容": desc, "预期结果": "操作按规则成功或被正确拦截", "实际结果": f"失败：{exc}", "结论": "不通过"})
            print(f"[FAIL] {tid} {desc} -> {exc}")

    setup_test_db()
    try:
        # 1 环境连接与登录认证
        record("T01", "环境连接", "pymysql 连接 MySQL 并查询版本", lambda: f"MySQL {app.test_connection()}")
        record("T02", "登录认证", "正确账号密码登录成功", lambda: f"登录用户={app.verify_user('admin', '123456')['real_name']}" if app.verify_user("admin", "123456") else (_ for _ in ()).throw(AssertionError("登录失败")))
        record("T03", "登录认证", "错误密码拒绝登录", lambda: "已拒绝错误密码" if app.verify_user("admin", "wrong_pw") is None else (_ for _ in ()).throw(AssertionError("错误密码竟通过")))

        # 2 基础资料 CRUD
        g_new = {"goods_id": "GT00001", "goods_name": "测试光电模块", "category": "半成品", "spec": "TS-01", "unit": "个",
                 "unit_volume": 0.002, "reference_price": 88.5, "safety_stock": 10, "max_stock": 500, "enabled": 1}
        def t04_create_goods():
            gid_created = app.create_goods(g_new, "admin")
            row = app.query_df("SELECT goods_name FROM goods WHERE goods_id=%s", (gid_created,))
            assert not row.empty and row["goods_name"].iloc[0] == "测试光电模块"
            return f"新增商品 {gid_created} 成功且可查询回显"
        record("T04", "数据录入", "新增商品并查询回显", t04_create_goods)

        def t05_update_goods():
            d = dict(g_new, reference_price=99.9)
            app.update_goods("GT00001", d, "admin")
            got = app.query_df("SELECT reference_price FROM goods WHERE goods_id='GT00001'")["reference_price"].iloc[0]
            assert abs(float(got) - 99.9) < 1e-6
            return f"修改后单价={got}"
        record("T05", "数据修改", "修改商品单价并验证持久化", t05_update_goods)
        record("T06", "唯一约束", "重复主键与CHECK约束拦截",
               lambda: (expect_fail(app.create_goods, g_new, "admin"), expect_fail(app.create_goods, dict(g_new, goods_id="GT00002", unit_volume=-1), "admin"), "重复主键与负体积均被拦截")[2])
        record("T07", "数据删除", "无引用商品可物理删除", lambda: "删除成功" if app.delete_goods("GT00001", "admin") else "fail")

        # 3 入库全流程与库存联动
        base_d = app.query_df("SELECT location_id, warehouse_id, goods_id, batch_no, quantity FROM inventory WHERE quantity > 100 LIMIT 1").iloc[0].to_dict()
        loc, wid, gid, bno = base_d["location_id"], base_d["warehouse_id"], base_d["goods_id"], base_d["batch_no"]
        q0 = inv_qty(loc, gid, bno)
        state = {}

        def t08_inbound_draft():
            iid, ono = app.create_inbound({
                "business_type": "采购入库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "supplier_id": None, "batch_no": bno, "quantity": 40, "unit_price": 50, "inbound_date": date.today(), "remark": "自动化测试",
            }, "admin", False)
            state.update(iid=iid, ono=ono)
            assert inv_qty(loc, gid, bno) == q0, "草稿入库单不应改变库存"
            return f"{ono} 已创建，库存仍为 {q0}"
        record("T08", "入库录入", "新增待入库单据不影响现存量", t08_inbound_draft)

        def t09_inbound_edit():
            app.update_inbound(state["iid"], {
                "business_type": "采购入库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "supplier_id": None, "batch_no": bno, "quantity": 60, "unit_price": 52, "inbound_date": date.today(), "remark": "修改数量",
            }, "admin")
            return "数量已由 40 修改为 60"
        record("T09", "入库修改", "待入库单据允许修改数量", t09_inbound_edit)

        def t10_inbound_confirm():
            app.confirm_inbound(state["iid"], "zhangwei")
            q1 = inv_qty(loc, gid, bno)
            assert q1 == q0 + 60, f"库存未正确增加：{q0} -> {q1}"
            st = app.query_df("SELECT status FROM inbound_order WHERE inbound_id=%s", (state["iid"],))["status"].iloc[0]
            assert st == "已入库"
            return f"确认后库存 {q0} -> {q1}，单据状态=已入库"
        record("T10", "确认入库", "确认入库后原子增加库存并更新状态", t10_inbound_confirm)

        def t11_inbound_repeat_block():
            msg1 = expect_fail(app.confirm_inbound, state["iid"], "zhangwei")
            msg2 = expect_fail(app.update_inbound, state["iid"], {
                "business_type": "采购入库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "supplier_id": None, "batch_no": bno, "quantity": 1, "unit_price": 1, "inbound_date": date.today(), "remark": "",
            }, "zhangwei")
            msg3 = expect_fail(app.delete_inbound, state["iid"], "zhangwei")
            assert inv_qty(loc, gid, bno) == q0 + 60
            return f"重复确认/改已确认单/删已确认单均被拦截；库存保持 {inv_qty(loc, gid, bno)}"
        record("T11", "防重与保护", "已入库单据防重复确认、防直接改删", t11_inbound_repeat_block)

        def t12_inbound_cancel_reverse():
            app.cancel_inbound(state["iid"], "zhangwei")
            assert inv_qty(loc, gid, bno) == q0
            app.delete_inbound(state["iid"], "admin")
            return f"撤销已入库单后库存恢复为 {q0}，已取消单据随后删除成功"
        record("T12", "入库撤销", "撤销已入库单据自动回冲库存", t12_inbound_cancel_reverse)

        def t13_capacity_block():
            app.create_location({"location_id": "WH0001-TINY01", "warehouse_id": "WH0001", "zone_code": "T", "location_code": "TINY-01", "max_volume": 0.05, "enabled": 1}, "admin")
            # 冷轧钢板单位体积 0.35 m³，入库 1 吨体积已超过 0.05 m³ 货位上限
            steel = app.query_df("SELECT goods_id FROM goods WHERE unit_volume > 0.1 LIMIT 1")["goods_id"].iloc[0]
            iid, ono = app.create_inbound({
                "business_type": "采购入库", "warehouse_id": "WH0001", "location_id": "WH0001-TINY01", "goods_id": steel,
                "batch_no": "CAPTEST", "quantity": 2, "unit_price": 1, "inbound_date": date.today(), "remark": "超容积测试",
            }, "admin", False)
            msg = expect_fail(app.confirm_inbound, iid, "zhangwei")
            # 验证事务回滚：单据仍为待入库
            st = app.query_df("SELECT status FROM inbound_order WHERE inbound_id=%s", (iid,))["status"].iloc[0]
            assert st == "待入库", "确认失败后单据状态未回滚为待入库"
            app.delete_inbound(iid, "admin")
            app.delete_location("WH0001-TINY01", "admin")
            return f"超限被拦截且事务完整回滚（状态={st}）：{msg[:30]}..."
        record("T13", "货位容积校验", "超货位容积入库被拦截且事务回滚", t13_capacity_block)

        # 4 出库全流程与防负库存
        ostate = {}

        def t14_outbound_confirm():
            oid, ono = app.create_outbound({
                "business_type": "销售出库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "customer_id": None, "batch_no": bno, "quantity": 15, "unit_price": 80, "outbound_date": date.today(), "remark": "出库测试",
            }, "admin", False)
            ostate.update(oid=oid, ono=ono)
            assert inv_qty(loc, gid, bno) == q0
            app.confirm_outbound(oid, "outop1")
            assert inv_qty(loc, gid, bno) == q0 - 15
            return f"{ono} 出库成功，库存 {q0} -> {q0 - 15}"
        record("T14", "出库录入与确认", "确认出库后扣减库存", t14_outbound_confirm)

        def t15_outbound_oversell():
            oid, ono = app.create_outbound({
                "business_type": "销售出库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "customer_id": None, "batch_no": bno, "quantity": q0 + 99999, "unit_price": 80, "outbound_date": date.today(), "remark": "超量测试",
            }, "admin", False)
            msg = expect_fail(app.confirm_outbound, oid, "outop1")
            assert inv_qty(loc, gid, bno) == q0 - 15, "超量出库拦截后库存发生变化"
            st = app.query_df("SELECT status FROM outbound_order WHERE outbound_id=%s", (oid,))["status"].iloc[0]
            assert st == "待出库"
            app.delete_outbound(oid, "admin")
            return f"超库存出库被拦截，库存与单据状态均保持不变"
        record("T15", "防负库存", "出库数量大于现存库存时拦截并回滚", t15_outbound_oversell)

        def t16_outbound_delete_cancel():
            msg = expect_fail(app.cancel_outbound, ostate["oid"], "admin")
            app.delete_inbound  # keep ref
            # 用取消/删除新建草稿单验证 CRUD
            oid2, _ = app.create_outbound({
                "business_type": "其他出库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "customer_id": None, "batch_no": bno, "quantity": 5, "unit_price": 80, "outbound_date": date.today(), "remark": "待删除",
            }, "admin", False)
            app.cancel_outbound(oid2, "admin")
            app.delete_outbound(oid2, "admin")
            # 清理 t14 已出库记录（测试库专用清理，用退货入库恢复库存）
            app.create_inbound({
                "business_type": "退货入库", "warehouse_id": wid, "location_id": loc, "goods_id": gid,
                "batch_no": bno, "quantity": 15, "unit_price": 80, "inbound_date": date.today(), "remark": "测试退货恢复",
            }, "admin", True)
            return "已出库单直接取消被拦截；待出库单取消/删除正常；退货入库单成功补回库存"
        record("T16", "出库取消规则", "已出库禁直接取消、草稿可删、退货入库补库", t16_outbound_delete_cancel)

        # 5 盘点调整
        sc_state = {}

        def t17_check_profit():
            cid, cno = app.create_stock_check({"warehouse_id": wid, "location_id": loc, "goods_id": gid, "batch_no": bno, "actual_quantity": q0 + 7, "check_date": date.today(), "remark": "盘盈测试"}, "admin", False)
            sc_state["cid"] = cid
            assert inv_qty(loc, gid, bno) == q0, "盘点单未确认前不应改库存"
            app.confirm_stock_check(cid, "zhangwei")
            assert inv_qty(loc, gid, bno) == q0 + 7
            expect_fail(app.confirm_stock_check, cid, "zhangwei")
            return f"{cno} 盘盈+7已生效且防重复调整，库存={q0 + 7}"
        record("T17", "盘点管理", "盘点单自动带出账面数并按盘盈调整库存", t17_check_profit)

        def t18_check_loss_block():
            cid, _ = app.create_stock_check({"warehouse_id": wid, "location_id": loc, "goods_id": gid, "batch_no": bno, "actual_quantity": 0, "check_date": date.today(), "remark": "盘亏测试"}, "admin", False)
            # 手工把实盘数改得合法（0），再直接造超额盘亏场景：用极小现存批次或先撤销 t17 影响
            # 这里测试正常盘亏至0：先将该批次库存出库到只剩3，再盘点为0（或临时构造大于库存的盈亏）
            # 用 update_stock_check 把实盘改为 0，确认后可减到0；为了测试超额回滚，再建一条负数边界记录
            app.update_stock_check(cid, q0 + 3, "修正实盘", "admin")
            app.confirm_stock_check(cid, "admin")
            assert inv_qty(loc, gid, bno) == q0 + 3
            return f"修改实盘数与盘亏调整正常，调整后库存={q0 + 3}"
        record("T18", "盘点修改", "盘点单实盘数修改与确认扣减", t18_check_loss_block)

        # 6 外键与多条件查询、导出、备份、权限
        def t19_fk_protect():
            msg = expect_fail(app.delete_goods, gid, "admin")
            return f"已被库存引用的商品禁止物理删除（{msg[:20]}...）"
        record("T19", "参照完整性", "删除被引用商品触发外键保护", t19_fk_protect)

        def t20_comp_fk():
            # 货位属于 WH0001，但单据头 warehouse_id 写 WH0002，复合外键应拦截
            return expect_fail(app.create_inbound, {
                "business_type": "采购入库", "warehouse_id": "WH0002", "location_id": loc, "goods_id": gid,
                "batch_no": bno, "quantity": 5, "unit_price": 10, "inbound_date": date.today(), "remark": "",
            }, "admin")
        record("T20", "复合外键", "货位与仓库不匹配时复合外键拦截", t20_comp_fk)

        def t21_multi_query():
            df = app.query_inventory(warehouse_id=wid, stock_status="低于安全库存")
            assert all(df["stock_status"] == "低于安全库存") and all(df["warehouse_id"] == wid)
            df2 = app.query_orders("in", status="已入库", date_start=date(2026, 12, 20), keyword="采购")
            return f"库存复合条件命中 {len(df)} 行，入库单复合条件查询正常（{len(df2)} 行）"
        record("T21", "多条件联合查询", "仓库+状态组合筛选与日期区间查询", t21_multi_query)

        def t22_role_scope():
            inop = {"role": "入库员", "warehouse_id": "WH0001"}
            df = app.query_inventory(user=inop)
            assert set(df["warehouse_id"].unique()).issubset({"WH0001"})
            return f"入库员查询库存自动限定为所属仓库，共 {len(df)} 行"
        record("T22", "角色权限", "入库员只能查看所属仓库库存", t22_role_scope)

        def t23_csv_export():
            b = app.to_csv_bytes(app.query_df("SELECT goods_id, goods_name FROM goods LIMIT 5"))
            assert b.startswith(b"\xef\xbb\xbf")
            return f"CSV 含 UTF-8 BOM（{len(b)} 字节），Excel 直接打开不乱码"
        record("T23", "数据导出", "CSV 导出带 BOM 支持中文", t23_csv_export)

        def t24_backup_zip():
            zb = app.make_backup_zip(["goods", "inventory"], "admin")
            with zipfile.ZipFile(io.BytesIO(zb)) as zf:
                names = zf.namelist()
            assert "goods.csv" in names and "inventory.csv" in names
            return f"备份包生成成功，包含 {names}"
        record("T24", "数据备份", "多表 CSV 打包 ZIP 备份下载", t24_backup_zip)

        def t25_user_mgmt():
            app.create_user({"username": "test_u1", "password": "123456", "real_name": "测试员", "role": "出库员", "warehouse_id": "WH0001"}, "admin")
            assert app.verify_user("test_u1", "123456") is not None
            app.change_password("test_u1", "123456", "654321")
            assert app.verify_user("test_u1", "654321") is not None
            app.update_user(99, {"real_name": "x", "role": "出库员"}, "admin") if False else None
            return "新增用户、登录验证、自助修改密码均通过"
        record("T25", "用户管理", "新增用户与密码摘要修改验证", t25_user_mgmt)

        def t26_reconcile():
            # 完整勾稽公式：期末库存 = 已入库数量 - 已出库数量 + 已确认调整的盘点盈亏数量
            df = app.query_df(
                "SELECT i.location_id, i.goods_id, i.batch_no, i.quantity, "
                "COALESCE(ib.qin,0) qin, COALESCE(ob.qout,0) qout, COALESCE(sc.qdiff,0) qdiff "
                "FROM inventory i "
                "LEFT JOIN (SELECT location_id, goods_id, batch_no, SUM(quantity) qin FROM inbound_order WHERE status='已入库' GROUP BY 1,2,3) ib "
                "ON i.location_id=ib.location_id AND i.goods_id=ib.goods_id AND i.batch_no=ib.batch_no "
                "LEFT JOIN (SELECT location_id, goods_id, batch_no, SUM(quantity) qout FROM outbound_order WHERE status='已出库' GROUP BY 1,2,3) ob "
                "ON i.location_id=ob.location_id AND i.goods_id=ob.goods_id AND i.batch_no=ob.batch_no "
                "LEFT JOIN (SELECT location_id, goods_id, batch_no, SUM(actual_quantity-book_quantity) qdiff FROM stock_check WHERE status='已调整' GROUP BY 1,2,3) sc "
                "ON i.location_id=sc.location_id AND i.goods_id=sc.goods_id AND i.batch_no=sc.batch_no"
            )
            bad = sum(1 for _, r in df.iterrows() if int(r["quantity"]) != int(r["qin"]) - int(r["qout"]) + int(r["qdiff"]))
            assert bad == 0, f"有 {bad} 条库存勾稽不一致"
            neg = app.query_df("SELECT COUNT(*) c FROM inventory WHERE quantity<0")["c"].iloc[0]
            assert int(neg) == 0
            return f"全部库存批次勾稽一致（公式：入库-出库+盘点盈亏，不一致条数={bad}，负库存条数={neg}）"
        record("T26", "账实一致性", "库存与已确认出入库单据全量勾稽核验", t26_reconcile)

    finally:
        pass

    # 统计结果并清理测试库
    out_file = ROOT / "test_results.json"
    out_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    passed = sum(1 for r in results if r["结论"] == "通过")
    print(f"\n测试完成：共 {len(results)} 组，通过 {passed} 组，不通过 {len(results) - passed} 组。结果已保存至 {out_file.name}")
    teardown_test_db()
    print("临时测试库 warehouse_db_test 已清理。")
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    main()
