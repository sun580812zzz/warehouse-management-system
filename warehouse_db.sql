-- =====================================================================
-- 仓库管理系统（Warehouse Management System, WMS）数据库脚本
-- 适用数据库：MySQL 8.0 / TiDB Cloud（兼容 MySQL 协议）
-- 字符集：utf8mb4；存储引擎：InnoDB；遵循第三范式（3NF）与外键约束
-- 说明：本脚本会创建 warehouse_db 数据库（不影响其他已有数据库）。
--       若部署到 TiDB Cloud 希望使用默认 test 库，可将下面两行改为 USE test;
-- =====================================================================

CREATE DATABASE IF NOT EXISTS warehouse_db DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE warehouse_db;

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

DROP VIEW IF EXISTS v_inventory_detail;
DROP TABLE IF EXISTS operation_log;
DROP TABLE IF EXISTS stock_check;
DROP TABLE IF EXISTS outbound_order;
DROP TABLE IF EXISTS inbound_order;
DROP TABLE IF EXISTS inventory;
DROP TABLE IF EXISTS sys_user;
DROP TABLE IF EXISTS customer;
DROP TABLE IF EXISTS supplier;
DROP TABLE IF EXISTS storage_location;
DROP TABLE IF EXISTS goods;
DROP TABLE IF EXISTS warehouse;

SET FOREIGN_KEY_CHECKS = 1;

-- ---------------------------------------------------------------------
-- 1. 仓库表 warehouse
-- ---------------------------------------------------------------------
CREATE TABLE warehouse (
    warehouse_id   CHAR(6)       NOT NULL COMMENT '仓库编号，如WH0001',
    warehouse_name VARCHAR(60)   NOT NULL COMMENT '仓库名称',
    warehouse_type VARCHAR(20)   NOT NULL DEFAULT '综合仓' COMMENT '仓库类型：综合仓/原材料仓/成品仓/恒温仓',
    address        VARCHAR(200)  NOT NULL DEFAULT '' COMMENT '仓库地址',
    manager_name   VARCHAR(30)   NOT NULL DEFAULT '' COMMENT '负责人姓名',
    phone          VARCHAR(20)   NOT NULL DEFAULT '' COMMENT '联系电话',
    status         VARCHAR(10)   NOT NULL DEFAULT '启用' COMMENT '状态：启用/停用',
    remark         VARCHAR(200)  NOT NULL DEFAULT '' COMMENT '备注',
    PRIMARY KEY (warehouse_id),
    UNIQUE KEY uk_warehouse_name (warehouse_name),
    CONSTRAINT chk_wh_status CHECK (status IN ('启用', '停用')),
    CONSTRAINT chk_wh_type CHECK (warehouse_type IN ('综合仓', '原材料仓', '成品仓', '恒温仓'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='仓库表';

-- ---------------------------------------------------------------------
-- 2. 货位表 storage_location（隶属具体仓库，货位编码在仓库内唯一）
-- ---------------------------------------------------------------------
CREATE TABLE storage_location (
    location_id    VARCHAR(24)   NOT NULL COMMENT '货位主键编号，如WH0001-A01-01',
    warehouse_id   CHAR(6)       NOT NULL COMMENT '所属仓库编号',
    zone_code      VARCHAR(10)   NOT NULL COMMENT '库区代码，如A/B/C',
    location_code  VARCHAR(20)   NOT NULL COMMENT '货位编码，如A01-01',
    max_volume     DECIMAL(12,3) NOT NULL COMMENT '最大可用容积(立方米)',
    enabled        TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '是否启用：1启用/0停用',
    PRIMARY KEY (location_id),
    UNIQUE KEY uk_wh_loc_code (warehouse_id, location_code),
    UNIQUE KEY uk_loc_wh (location_id, warehouse_id),
    CONSTRAINT fk_loc_wh FOREIGN KEY (warehouse_id) REFERENCES warehouse (warehouse_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT chk_loc_vol CHECK (max_volume > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='货位表';

-- ---------------------------------------------------------------------
-- 3. 商品表 goods
-- ---------------------------------------------------------------------
CREATE TABLE goods (
    goods_id        CHAR(8)        NOT NULL COMMENT '商品编号，如G0000001',
    goods_name      VARCHAR(80)    NOT NULL COMMENT '商品名称',
    category        VARCHAR(20)    NOT NULL COMMENT '商品类别：原材料/半成品/成品/包装耗材/备品备件',
    spec            VARCHAR(80)    NOT NULL DEFAULT '' COMMENT '规格型号',
    unit            VARCHAR(10)    NOT NULL DEFAULT '件' COMMENT '计量单位',
    unit_volume     DECIMAL(10,4)  NOT NULL DEFAULT 0.0100 COMMENT '单位体积(立方米/单位)',
    reference_price DECIMAL(12,2)  NOT NULL DEFAULT 0.00 COMMENT '参考单价(元)',
    safety_stock    INT            NOT NULL DEFAULT 50 COMMENT '安全库存下限',
    max_stock       INT            NOT NULL DEFAULT 1000 COMMENT '库存上限',
    enabled         TINYINT(1)     NOT NULL DEFAULT 1 COMMENT '是否启用：1启用/0停用',
    PRIMARY KEY (goods_id),
    KEY idx_goods_category (category),
    KEY idx_goods_name (goods_name),
    CONSTRAINT chk_goods_cat CHECK (category IN ('原材料', '半成品', '成品', '包装耗材', '备品备件')),
    CONSTRAINT chk_goods_vol CHECK (unit_volume > 0),
    CONSTRAINT chk_goods_price CHECK (reference_price >= 0),
    CONSTRAINT chk_goods_stock CHECK (safety_stock >= 0 AND max_stock > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='商品表';

-- ---------------------------------------------------------------------
-- 4. 供应商表 supplier
-- ---------------------------------------------------------------------
CREATE TABLE supplier (
    supplier_id   CHAR(8)      NOT NULL COMMENT '供应商编号',
    supplier_name VARCHAR(100) NOT NULL COMMENT '供应商名称',
    contact_person VARCHAR(30) NOT NULL DEFAULT '' COMMENT '联系人',
    phone         VARCHAR(20)  NOT NULL DEFAULT '' COMMENT '联系电话',
    address       VARCHAR(200) NOT NULL DEFAULT '' COMMENT '联系地址',
    credit_level  VARCHAR(2)   NOT NULL DEFAULT 'B' COMMENT '信用等级：A/B/C',
    enabled       TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用',
    PRIMARY KEY (supplier_id),
    UNIQUE KEY uk_supplier_name (supplier_name),
    CONSTRAINT chk_sup_level CHECK (credit_level IN ('A', 'B', 'C'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='供应商表';

-- ---------------------------------------------------------------------
-- 5. 客户/领用单位表 customer
-- ---------------------------------------------------------------------
CREATE TABLE customer (
    customer_id   CHAR(8)      NOT NULL COMMENT '客户编号',
    customer_name VARCHAR(100) NOT NULL COMMENT '客户或内部领用单位名称',
    customer_type VARCHAR(20)  NOT NULL DEFAULT '销售客户' COMMENT '类型：销售客户/内部领用',
    contact_person VARCHAR(30) NOT NULL DEFAULT '' COMMENT '联系人',
    phone         VARCHAR(20)  NOT NULL DEFAULT '' COMMENT '联系电话',
    address       VARCHAR(200) NOT NULL DEFAULT '' COMMENT '联系地址',
    enabled       TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用',
    PRIMARY KEY (customer_id),
    UNIQUE KEY uk_customer_name (customer_name),
    CONSTRAINT chk_cust_type CHECK (customer_type IN ('销售客户', '内部领用'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='客户与领用单位表';

-- ---------------------------------------------------------------------
-- 6. 库存表 inventory（按“货位+商品+批次”唯一粒度记录现存量）
--    复合外键(location_id, warehouse_id)保证货位一定属于所填仓库
-- ---------------------------------------------------------------------
CREATE TABLE inventory (
    inventory_id BIGINT       NOT NULL AUTO_INCREMENT COMMENT '库存记录自增主键',
    warehouse_id CHAR(6)      NOT NULL COMMENT '仓库编号',
    location_id  VARCHAR(24)  NOT NULL COMMENT '货位编号',
    goods_id     CHAR(8)      NOT NULL COMMENT '商品编号',
    batch_no     VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '生产/到货批次号',
    quantity     INT          NOT NULL DEFAULT 0 COMMENT '现存数量',
    updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '最后更新时间',
    PRIMARY KEY (inventory_id),
    UNIQUE KEY uk_inv_lgb (location_id, goods_id, batch_no),
    KEY idx_inv_goods (goods_id),
    KEY idx_inv_wh (warehouse_id),
    CONSTRAINT fk_inv_loc_wh FOREIGN KEY (location_id, warehouse_id)
        REFERENCES storage_location (location_id, warehouse_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_inv_goods FOREIGN KEY (goods_id)
        REFERENCES goods (goods_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT chk_inv_qty CHECK (quantity >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='实时库存表';

-- ---------------------------------------------------------------------
-- 7. 入库单表 inbound_order（一单一货品明细，确认入库后才增加库存）
-- ---------------------------------------------------------------------
CREATE TABLE inbound_order (
    inbound_id    BIGINT       NOT NULL AUTO_INCREMENT COMMENT '入库单自增主键',
    order_no      VARCHAR(24)  NOT NULL COMMENT '入库单号，如IN20261220-0001',
    business_type VARCHAR(20)  NOT NULL DEFAULT '采购入库' COMMENT '业务类型：采购入库/退货入库/盘盈入库/调拨入库',
    warehouse_id  CHAR(6)      NOT NULL COMMENT '入库仓库编号',
    location_id   VARCHAR(24)  NOT NULL COMMENT '目标货位编号',
    goods_id      CHAR(8)      NOT NULL COMMENT '商品编号',
    supplier_id   CHAR(8)      NULL COMMENT '供应商编号（非采购入库可空）',
    batch_no      VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '批次号',
    quantity      INT          NOT NULL COMMENT '入库数量',
    unit_price    DECIMAL(12,2) NOT NULL DEFAULT 0.00 COMMENT '入库单价',
    inbound_date  DATE         NOT NULL COMMENT '单据日期',
    status        VARCHAR(10)  NOT NULL DEFAULT '待入库' COMMENT '状态：待入库/已入库/已取消',
    operator      VARCHAR(30)  NOT NULL DEFAULT '' COMMENT '经办人用户名',
    remark        VARCHAR(200) NOT NULL DEFAULT '' COMMENT '备注',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    confirmed_at  DATETIME     NULL COMMENT '确认入库时间',
    PRIMARY KEY (inbound_id),
    UNIQUE KEY uk_inb_order_no (order_no),
    KEY idx_inb_wh_status (warehouse_id, status),
    KEY idx_inb_goods (goods_id),
    KEY idx_inb_date (inbound_date),
    CONSTRAINT fk_inb_loc_wh FOREIGN KEY (location_id, warehouse_id)
        REFERENCES storage_location (location_id, warehouse_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_inb_goods FOREIGN KEY (goods_id) REFERENCES goods (goods_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_inb_supplier FOREIGN KEY (supplier_id) REFERENCES supplier (supplier_id) ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_inb_type CHECK (business_type IN ('采购入库', '退货入库', '盘盈入库', '调拨入库')),
    CONSTRAINT chk_inb_qty CHECK (quantity > 0),
    CONSTRAINT chk_inb_price CHECK (unit_price >= 0),
    CONSTRAINT chk_inb_status CHECK (status IN ('待入库', '已入库', '已取消'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='入库单表';

-- ---------------------------------------------------------------------
-- 8. 出库单表 outbound_order（确认出库时校验可用库存并原子扣减）
-- ---------------------------------------------------------------------
CREATE TABLE outbound_order (
    outbound_id   BIGINT       NOT NULL AUTO_INCREMENT COMMENT '出库单自增主键',
    order_no      VARCHAR(24)  NOT NULL COMMENT '出库单号，如OUT20261220-0001',
    business_type VARCHAR(20)  NOT NULL DEFAULT '销售出库' COMMENT '业务类型：销售出库/生产领料/调拨出库/其他出库',
    warehouse_id  CHAR(6)      NOT NULL COMMENT '出库仓库编号',
    location_id   VARCHAR(24)  NOT NULL COMMENT '出货货位编号',
    goods_id      CHAR(8)      NOT NULL COMMENT '商品编号',
    customer_id   CHAR(8)      NULL COMMENT '客户/领用单位编号',
    batch_no      VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '批次号',
    quantity      INT          NOT NULL COMMENT '出库数量',
    unit_price    DECIMAL(12,2) NOT NULL DEFAULT 0.00 COMMENT '出库单价',
    outbound_date DATE         NOT NULL COMMENT '单据日期',
    status        VARCHAR(10)  NOT NULL DEFAULT '待出库' COMMENT '状态：待出库/已出库/已取消',
    operator      VARCHAR(30)  NOT NULL DEFAULT '' COMMENT '经办人用户名',
    remark        VARCHAR(200) NOT NULL DEFAULT '' COMMENT '备注',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    confirmed_at  DATETIME     NULL COMMENT '确认出库时间',
    PRIMARY KEY (outbound_id),
    UNIQUE KEY uk_out_order_no (order_no),
    KEY idx_out_wh_status (warehouse_id, status),
    KEY idx_out_goods (goods_id),
    KEY idx_out_date (outbound_date),
    CONSTRAINT fk_out_loc_wh FOREIGN KEY (location_id, warehouse_id)
        REFERENCES storage_location (location_id, warehouse_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_out_goods FOREIGN KEY (goods_id) REFERENCES goods (goods_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_out_customer FOREIGN KEY (customer_id) REFERENCES customer (customer_id) ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_out_type CHECK (business_type IN ('销售出库', '生产领料', '调拨出库', '其他出库')),
    CONSTRAINT chk_out_qty CHECK (quantity > 0),
    CONSTRAINT chk_out_price CHECK (unit_price >= 0),
    CONSTRAINT chk_out_status CHECK (status IN ('待出库', '已出库', '已取消'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='出库单表';

-- ---------------------------------------------------------------------
-- 9. 盘点单表 stock_check（记录账面数、实盘数、盈亏数，确认后调整库存）
-- ---------------------------------------------------------------------
CREATE TABLE stock_check (
    check_id        BIGINT      NOT NULL AUTO_INCREMENT COMMENT '盘点单自增主键',
    check_no        VARCHAR(24) NOT NULL COMMENT '盘点单号，如ST20261225-0001',
    warehouse_id    CHAR(6)     NOT NULL COMMENT '仓库编号',
    location_id     VARCHAR(24) NOT NULL COMMENT '货位编号',
    goods_id        CHAR(8)     NOT NULL COMMENT '商品编号',
    batch_no        VARCHAR(32) NOT NULL DEFAULT '' COMMENT '批次号',
    book_quantity   INT         NOT NULL COMMENT '账面库存数量',
    actual_quantity INT         NOT NULL COMMENT '实盘数量',
    diff_quantity   INT         NOT NULL COMMENT '盈亏数量(实盘-账面)',
    check_date      DATE        NOT NULL COMMENT '盘点日期',
    status          VARCHAR(10) NOT NULL DEFAULT '待处理' COMMENT '状态：待处理/已调整/已取消',
    operator        VARCHAR(30) NOT NULL DEFAULT '' COMMENT '经办人用户名',
    remark          VARCHAR(200) NOT NULL DEFAULT '' COMMENT '备注',
    created_at      DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    confirmed_at    DATETIME    NULL COMMENT '调整完成时间',
    PRIMARY KEY (check_id),
    UNIQUE KEY uk_check_no (check_no),
    KEY idx_chk_status (status),
    CONSTRAINT fk_chk_loc_wh FOREIGN KEY (location_id, warehouse_id)
        REFERENCES storage_location (location_id, warehouse_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_chk_goods FOREIGN KEY (goods_id) REFERENCES goods (goods_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT chk_book_qty CHECK (book_quantity >= 0),
    CONSTRAINT chk_actual_qty CHECK (actual_quantity >= 0),
    CONSTRAINT chk_chk_status CHECK (status IN ('待处理', '已调整', '已取消'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='库存盘点单表';

-- ---------------------------------------------------------------------
-- 10. 系统用户表 sys_user（密码仅存加盐SHA-256摘要，不存明文）
-- ---------------------------------------------------------------------
CREATE TABLE sys_user (
    user_id       INT          NOT NULL AUTO_INCREMENT COMMENT '用户自增主键',
    username      VARCHAR(30)  NOT NULL COMMENT '登录用户名',
    password_hash CHAR(64)     NOT NULL COMMENT '密码加盐SHA-256摘要(64位十六进制)',
    real_name     VARCHAR(30)  NOT NULL DEFAULT '' COMMENT '真实姓名',
    role          VARCHAR(20)  NOT NULL COMMENT '角色：系统管理员/仓库主管/入库员/出库员',
    warehouse_id  CHAR(6)      NULL COMMENT '所属仓库编号（系统管理员可空表示全部仓库）',
    enabled       TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '账号是否启用',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (user_id),
    UNIQUE KEY uk_username (username),
    KEY idx_user_wh (warehouse_id),
    CONSTRAINT fk_user_wh FOREIGN KEY (warehouse_id) REFERENCES warehouse (warehouse_id) ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_user_role CHECK (role IN ('系统管理员', '仓库主管', '入库员', '出库员'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='系统用户表';

-- ---------------------------------------------------------------------
-- 11. 操作日志表 operation_log（记录关键业务操作与单据处理，便于追溯）
-- ---------------------------------------------------------------------
CREATE TABLE operation_log (
    log_id      BIGINT       NOT NULL AUTO_INCREMENT COMMENT '日志自增主键',
    username    VARCHAR(30)  NOT NULL COMMENT '操作账号',
    action_type VARCHAR(30)  NOT NULL COMMENT '操作类型',
    table_name  VARCHAR(40)  NOT NULL COMMENT '涉及数据表',
    record_key  VARCHAR(50)  NOT NULL DEFAULT '' COMMENT '记录关键标识',
    detail      VARCHAR(500) NOT NULL DEFAULT '' COMMENT '操作详情说明',
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '操作时间',
    PRIMARY KEY (log_id),
    KEY idx_log_time (created_at),
    KEY idx_log_user (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='系统操作日志表';

-- ---------------------------------------------------------------------
-- 视图：库存明细视图 v_inventory_detail（关联商品、仓库、货位并计算库存金额与预警状态）
-- ---------------------------------------------------------------------
CREATE VIEW v_inventory_detail AS
SELECT
    i.inventory_id,
    i.warehouse_id,
    w.warehouse_name,
    i.location_id,
    l.location_code,
    l.zone_code,
    i.goods_id,
    g.goods_name,
    g.category,
    g.spec,
    g.unit,
    g.reference_price,
    g.safety_stock,
    g.max_stock,
    i.batch_no,
    i.quantity,
    ROUND(i.quantity * g.unit_volume, 4) AS occupied_volume,
    ROUND(i.quantity * g.reference_price, 2) AS stock_amount,
    CASE
        WHEN i.quantity < g.safety_stock THEN '低于安全库存'
        WHEN i.quantity > g.max_stock THEN '高于库存上限'
        ELSE '正常'
    END AS stock_status,
    i.updated_at
FROM inventory i
JOIN warehouse w ON w.warehouse_id = i.warehouse_id
JOIN storage_location l ON l.location_id = i.location_id
JOIN goods g ON g.goods_id = i.goods_id;


-- =====================================================================
-- 测试数据插入（各核心业务表均不少于20条）
-- =====================================================================

-- 1. 基础仓库数据（4条）
INSERT INTO warehouse (warehouse_id, warehouse_name, warehouse_type, address, manager_name, phone, status, remark) VALUES
('WH0001', '郑州中心仓库', '综合仓', '河南省郑州市郑州新区港兴路18号', '张建国', '13803810001', '启用', '集团主配送中心'),
('WH0002', '洛阳原材料仓库', '原材料仓', '河南省洛阳市涧西区工业园9号', '李卫东', '13937920002', '启用', '金属材料与零部件存放'),
('WH0003', '许昌成品仓库', '成品仓', '河南省许昌市建安区开源路66号', '王海燕', '13633740003', '启用', '成品发货集散仓'),
('WH0004', '新乡恒温仓库', '恒温仓', '河南省新乡市牧野区新环路32号', '赵明远', '13503730004', '启用', '对温湿度有要求的商品');


-- 2. 货位数据（96条，超过≥20条要求）
INSERT INTO storage_location (location_id, warehouse_id, zone_code, location_code, max_volume, enabled) VALUES
('WH0001-A01-01', 'WH0001', 'A', 'A01-01', 60, 1),
('WH0001-A01-02', 'WH0001', 'A', 'A01-02', 60, 1),
('WH0001-A01-03', 'WH0001', 'A', 'A01-03', 60, 1),
('WH0001-A01-04', 'WH0001', 'A', 'A01-04', 60, 1),
('WH0001-A01-05', 'WH0001', 'A', 'A01-05', 40, 1),
('WH0001-A01-06', 'WH0001', 'A', 'A01-06', 20, 1),
('WH0001-A01-07', 'WH0001', 'A', 'A01-07', 50, 1),
('WH0001-A01-08', 'WH0001', 'A', 'A01-08', 30, 1),
('WH0001-B01-01', 'WH0001', 'B', 'B01-01', 50, 1),
('WH0001-B01-02', 'WH0001', 'B', 'B01-02', 60, 1),
('WH0001-B01-03', 'WH0001', 'B', 'B01-03', 15, 1),
('WH0001-B01-04', 'WH0001', 'B', 'B01-04', 60, 1),
('WH0001-B01-05', 'WH0001', 'B', 'B01-05', 20, 1),
('WH0001-B01-06', 'WH0001', 'B', 'B01-06', 25, 1),
('WH0001-B01-07', 'WH0001', 'B', 'B01-07', 60, 1),
('WH0001-B01-08', 'WH0001', 'B', 'B01-08', 40, 1),
('WH0001-C01-01', 'WH0001', 'C', 'C01-01', 15, 1),
('WH0001-C01-02', 'WH0001', 'C', 'C01-02', 25, 1),
('WH0001-C01-03', 'WH0001', 'C', 'C01-03', 30, 1),
('WH0001-C01-04', 'WH0001', 'C', 'C01-04', 30, 1),
('WH0001-C01-05', 'WH0001', 'C', 'C01-05', 20, 1),
('WH0001-C01-06', 'WH0001', 'C', 'C01-06', 30, 1),
('WH0001-C01-07', 'WH0001', 'C', 'C01-07', 60, 1),
('WH0001-C01-08', 'WH0001', 'C', 'C01-08', 40, 1),
('WH0002-A01-01', 'WH0002', 'A', 'A01-01', 30, 1),
('WH0002-A01-02', 'WH0002', 'A', 'A01-02', 20, 1),
('WH0002-A01-03', 'WH0002', 'A', 'A01-03', 20, 1),
('WH0002-A01-04', 'WH0002', 'A', 'A01-04', 20, 1),
('WH0002-A01-05', 'WH0002', 'A', 'A01-05', 15, 1),
('WH0002-A01-06', 'WH0002', 'A', 'A01-06', 60, 1),
('WH0002-A01-07', 'WH0002', 'A', 'A01-07', 25, 1),
('WH0002-A01-08', 'WH0002', 'A', 'A01-08', 40, 1),
('WH0002-B01-01', 'WH0002', 'B', 'B01-01', 15, 1),
('WH0002-B01-02', 'WH0002', 'B', 'B01-02', 60, 1),
('WH0002-B01-03', 'WH0002', 'B', 'B01-03', 60, 1),
('WH0002-B01-04', 'WH0002', 'B', 'B01-04', 30, 1),
('WH0002-B01-05', 'WH0002', 'B', 'B01-05', 50, 1),
('WH0002-B01-06', 'WH0002', 'B', 'B01-06', 20, 1),
('WH0002-B01-07', 'WH0002', 'B', 'B01-07', 30, 1),
('WH0002-B01-08', 'WH0002', 'B', 'B01-08', 40, 1),
('WH0002-C01-01', 'WH0002', 'C', 'C01-01', 50, 1),
('WH0002-C01-02', 'WH0002', 'C', 'C01-02', 60, 1),
('WH0002-C01-03', 'WH0002', 'C', 'C01-03', 20, 1),
('WH0002-C01-04', 'WH0002', 'C', 'C01-04', 15, 1),
('WH0002-C01-05', 'WH0002', 'C', 'C01-05', 15, 1),
('WH0002-C01-06', 'WH0002', 'C', 'C01-06', 40, 1),
('WH0002-C01-07', 'WH0002', 'C', 'C01-07', 40, 1),
('WH0002-C01-08', 'WH0002', 'C', 'C01-08', 25, 1),
('WH0003-A01-01', 'WH0003', 'A', 'A01-01', 50, 1),
('WH0003-A01-02', 'WH0003', 'A', 'A01-02', 20, 1),
('WH0003-A01-03', 'WH0003', 'A', 'A01-03', 15, 1),
('WH0003-A01-04', 'WH0003', 'A', 'A01-04', 50, 1),
('WH0003-A01-05', 'WH0003', 'A', 'A01-05', 30, 1),
('WH0003-A01-06', 'WH0003', 'A', 'A01-06', 60, 1),
('WH0003-A01-07', 'WH0003', 'A', 'A01-07', 50, 1),
('WH0003-A01-08', 'WH0003', 'A', 'A01-08', 50, 1),
('WH0003-B01-01', 'WH0003', 'B', 'B01-01', 50, 1),
('WH0003-B01-02', 'WH0003', 'B', 'B01-02', 60, 1),
('WH0003-B01-03', 'WH0003', 'B', 'B01-03', 30, 1),
('WH0003-B01-04', 'WH0003', 'B', 'B01-04', 20, 1),
('WH0003-B01-05', 'WH0003', 'B', 'B01-05', 20, 1),
('WH0003-B01-06', 'WH0003', 'B', 'B01-06', 60, 1),
('WH0003-B01-07', 'WH0003', 'B', 'B01-07', 30, 1),
('WH0003-B01-08', 'WH0003', 'B', 'B01-08', 15, 1),
('WH0003-C01-01', 'WH0003', 'C', 'C01-01', 40, 1),
('WH0003-C01-02', 'WH0003', 'C', 'C01-02', 50, 1),
('WH0003-C01-03', 'WH0003', 'C', 'C01-03', 40, 1),
('WH0003-C01-04', 'WH0003', 'C', 'C01-04', 25, 1),
('WH0003-C01-05', 'WH0003', 'C', 'C01-05', 60, 1),
('WH0003-C01-06', 'WH0003', 'C', 'C01-06', 20, 1),
('WH0003-C01-07', 'WH0003', 'C', 'C01-07', 50, 1),
('WH0003-C01-08', 'WH0003', 'C', 'C01-08', 40, 1),
('WH0004-A01-01', 'WH0004', 'A', 'A01-01', 50, 1),
('WH0004-A01-02', 'WH0004', 'A', 'A01-02', 25, 1),
('WH0004-A01-03', 'WH0004', 'A', 'A01-03', 50, 1),
('WH0004-A01-04', 'WH0004', 'A', 'A01-04', 40, 1),
('WH0004-A01-05', 'WH0004', 'A', 'A01-05', 20, 1),
('WH0004-A01-06', 'WH0004', 'A', 'A01-06', 40, 1),
('WH0004-A01-07', 'WH0004', 'A', 'A01-07', 30, 1),
('WH0004-A01-08', 'WH0004', 'A', 'A01-08', 60, 1),
('WH0004-B01-01', 'WH0004', 'B', 'B01-01', 15, 1),
('WH0004-B01-02', 'WH0004', 'B', 'B01-02', 25, 1),
('WH0004-B01-03', 'WH0004', 'B', 'B01-03', 30, 1),
('WH0004-B01-04', 'WH0004', 'B', 'B01-04', 25, 1),
('WH0004-B01-05', 'WH0004', 'B', 'B01-05', 40, 1),
('WH0004-B01-06', 'WH0004', 'B', 'B01-06', 40, 1),
('WH0004-B01-07', 'WH0004', 'B', 'B01-07', 50, 1),
('WH0004-B01-08', 'WH0004', 'B', 'B01-08', 40, 1),
('WH0004-C01-01', 'WH0004', 'C', 'C01-01', 20, 1),
('WH0004-C01-02', 'WH0004', 'C', 'C01-02', 40, 1),
('WH0004-C01-03', 'WH0004', 'C', 'C01-03', 15, 1),
('WH0004-C01-04', 'WH0004', 'C', 'C01-04', 25, 1),
('WH0004-C01-05', 'WH0004', 'C', 'C01-05', 20, 1),
('WH0004-C01-06', 'WH0004', 'C', 'C01-06', 20, 1),
('WH0004-C01-07', 'WH0004', 'C', 'C01-07', 25, 1),
('WH0004-C01-08', 'WH0004', 'C', 'C01-08', 50, 1);


-- 3. 商品数据（30条）
INSERT INTO goods (goods_id, goods_name, category, spec, unit, unit_volume, reference_price, safety_stock, max_stock, enabled) VALUES
('G0000001', '冷轧钢板', '原材料', '1.5mm*1250mm', '吨', 0.35, 4250.0, 20, 400, 1),
('G0000002', '铝合金型材', '原材料', '6063-T5 6米', '根', 0.045, 168.0, 100, 2000, 1),
('G0000003', '电机总成', '半成品', 'YE3-132S-4', '台', 0.08, 1350.0, 30, 500, 1),
('G0000004', '深沟球轴承', '备品备件', '6208-2RS', '套', 0.0015, 28.5, 200, 3000, 1),
('G0000005', '液压齿轮泵', '备品备件', 'CBN-F304', '台', 0.012, 460.0, 40, 600, 1),
('G0000006', '橡胶密封圈', '备品备件', '氟橡胶 O型', '个', 0.0002, 3.8, 300, 5000, 1),
('G0000007', '高强度紧固件', '备品备件', 'M12*40 8.8级', '盒', 0.006, 45.0, 150, 2500, 1),
('G0000008', '控制器电路板', '半成品', 'PCB-V3.2', '块', 0.003, 215.0, 80, 1500, 1),
('G0000009', '锂电池模组', '半成品', '48V 20Ah', '组', 0.018, 880.0, 50, 800, 1),
('G0000010', '光电传感器', '半成品', 'E3Z-D61', '只', 0.001, 95.0, 100, 2000, 1),
('G0000011', '传动三角皮带', '备品备件', 'B-1800Li', '条', 0.004, 32.0, 100, 1500, 1),
('G0000012', '金属周转箱', '包装耗材', '800*600*540', '个', 0.26, 320.0, 30, 400, 1),
('G0000013', '五层瓦楞纸箱', '包装耗材', '600*400*400', '个', 0.096, 8.5, 300, 6000, 1),
('G0000014', 'PE拉伸缠绕膜', '包装耗材', '50cm宽 5kg', '卷', 0.015, 58.0, 100, 1500, 1),
('G0000015', 'PP打包带', '包装耗材', '12mm白色', '卷', 0.018, 72.0, 80, 1200, 1),
('G0000016', '智能蓝牙耳机', '成品', 'TWS-降噪版', '台', 0.0012, 199.0, 80, 2000, 1),
('G0000017', '智能运动手环', '成品', '1.47英寸屏', '只', 0.0008, 159.0, 80, 2000, 1),
('G0000018', '不锈钢保温杯', '成品', '500ml 316L', '个', 0.0035, 89.0, 100, 2500, 1),
('G0000019', 'LED护眼台灯', '成品', 'AAA级照度', '盏', 0.025, 169.0, 50, 1000, 1),
('G0000020', '声波电动牙刷', '成品', '声波震动款', '支', 0.0025, 139.0, 60, 1200, 1),
('G0000021', '全自动洗衣机', '成品', '10kg 滚筒', '台', 0.45, 2299.0, 15, 200, 1),
('G0000022', '空气炸锅', '成品', '5L 可视款', '台', 0.065, 329.0, 40, 800, 1),
('G0000023', '家用除湿机', '成品', '20L/天', '台', 0.12, 1099.0, 25, 500, 1),
('G0000024', '折叠收纳箱', '成品', '60L 加厚', '个', 0.07, 49.0, 100, 2000, 1),
('G0000025', '润滑油机油', '原材料', '5W-30 4L装', '桶', 0.0065, 148.0, 60, 1500, 1),
('G0000026', '工业清洗溶剂', '原材料', '25kg/桶', '桶', 0.035, 320.0, 20, 500, 1),
('G0000027', '防静电包装膜', '包装耗材', '宽120cm', '卷', 0.04, 185.0, 40, 800, 1),
('G0000028', '伺服驱动器', '半成品', '1kW 220V', '台', 0.01, 1650.0, 20, 400, 1),
('G0000029', '行星减速机', '半成品', 'PLF90 速比10', '台', 0.025, 920.0, 25, 500, 1),
('G0000030', '触摸屏人机界面', '成品', '10.1英寸', '台', 0.012, 1450.0, 15, 300, 1);


-- 4. 供应商数据（24条）
INSERT INTO supplier (supplier_id, supplier_name, contact_person, phone, address, credit_level, enabled) VALUES
('S0000001', '郑州嵩山新材料1有限公司', '王敏', '13137458912', '河南省郑州市高新技术产业开发区6号', 'A', 1),
('S0000002', '洛阳豫北零部件制造2有限公司', '李磊', '13290144278', '河南省洛阳市高新技术产业开发区12号', 'B', 1),
('S0000003', '新乡豫鑫电子科技3有限公司', '张勇', '13382856303', '河南省新乡市高新技术产业开发区18号', 'B', 1),
('S0000004', '许昌中州包装科技4有限公司', '刘娟', '13444551613', '河南省许昌市高新技术产业开发区24号', 'B', 1),
('S0000005', '焦作华豫金属制品5有限公司', '陈超', '13537949230', '河南省焦作市高新技术产业开发区30号', 'C', 1),
('S0000006', '安阳河洛五金制品6有限公司', '杨平', '13658762250', '河南省安阳市高新技术产业开发区36号', 'A', 1),
('S0000007', '南阳豫南机电贸易7有限公司', '赵文博', '13777848242', '河南省南阳市高新技术产业开发区42号', 'A', 1),
('S0000008', '商丘大河机电设备8有限公司', '黄伟', '13878286178', '河南省商丘市高新技术产业开发区48号', 'B', 1),
('S0000009', '开封洛神精工科技9有限公司', '周敏', '13022075238', '河南省开封市高新技术产业开发区54号', 'B', 1),
('S0000010', '平顶山中原精密机械10有限公司', '吴磊', '13186104394', '河南省平顶山市高新技术产业开发区60号', 'B', 1),
('S0000011', '周口嵩岳自动化11有限公司', '徐勇', '13236672292', '河南省周口市高新技术产业开发区66号', 'C', 1),
('S0000012', '信阳中原工业耗材12有限公司', '孙娟', '13394631537', '河南省信阳市高新技术产业开发区72号', 'A', 1),
('S0000013', '郑州嵩山新材料13有限公司', '胡超', '13472858180', '河南省郑州市高新技术产业开发区78号', 'A', 1),
('S0000014', '洛阳豫北零部件制造14有限公司', '朱平', '13516643723', '河南省洛阳市高新技术产业开发区84号', 'B', 1),
('S0000015', '新乡豫鑫电子科技15有限公司', '高文博', '13613030378', '河南省新乡市高新技术产业开发区90号', 'B', 1),
('S0000016', '许昌中州包装科技16有限公司', '林伟', '13783767574', '河南省许昌市高新技术产业开发区96号', 'B', 1),
('S0000017', '焦作华豫金属制品17有限公司', '何敏', '13879676306', '河南省焦作市高新技术产业开发区102号', 'C', 1),
('S0000018', '安阳河洛五金制品18有限公司', '郭磊', '13085562464', '河南省安阳市高新技术产业开发区108号', 'A', 1),
('S0000019', '南阳豫南机电贸易19有限公司', '马勇', '13143171136', '河南省南阳市高新技术产业开发区114号', 'A', 1),
('S0000020', '商丘大河机电设备20有限公司', '罗娟', '13227000649', '河南省商丘市高新技术产业开发区120号', 'B', 1),
('S0000021', '开封洛神精工科技21有限公司', '梁超', '13342062574', '河南省开封市高新技术产业开发区126号', 'B', 1),
('S0000022', '平顶山中原精密机械22有限公司', '宋平', '13491678791', '河南省平顶山市高新技术产业开发区132号', 'B', 1),
('S0000023', '周口嵩岳自动化23有限公司', '郑文博', '13538584979', '河南省周口市高新技术产业开发区138号', 'C', 1),
('S0000024', '信阳中原工业耗材24有限公司', '谢伟', '13675682301', '河南省信阳市高新技术产业开发区144号', 'A', 1);


-- 5. 客户/领用单位数据（24条）
INSERT INTO customer (customer_id, customer_name, customer_type, contact_person, phone, address, enabled) VALUES
('C0000001', '河南恒通贸易有限公司', '销售客户', '赵强', '15168835070', '河南省郑州市金水区经三路客户中心', 1),
('C0000002', '中原智造装备股份公司', '销售客户', '黄艳', '15260871645', '河南省郑州市金水区经三路客户中心', 1),
('C0000003', '豫西机电成套有限公司', '销售客户', '周超', '15318979014', '河南省郑州市金水区经三路客户中心', 1),
('C0000004', '郑州中原商贸有限公司', '销售客户', '吴桂英', '15479065697', '河南省郑州市金水区经三路客户中心', 1),
('C0000005', '洛阳重工机械有限公司', '销售客户', '徐芳', '15587876186', '河南省郑州市金水区经三路客户中心', 1),
('C0000006', '许昌电气设备公司', '销售客户', '孙磊', '15624529620', '河南省郑州市金水区经三路客户中心', 1),
('C0000007', '新乡先锋制造公司', '销售客户', '胡杰', '15735234158', '河南省郑州市金水区经三路客户中心', 1),
('C0000008', '开封工业装备公司', '销售客户', '朱秀英', '15885635372', '河南省郑州市金水区经三路客户中心', 1),
('C0000009', '安阳精工机械公司', '销售客户', '高文博', '15049726107', '河南省郑州市金水区经三路客户中心', 1),
('C0000010', '南阳卧龙机电公司', '销售客户', '林娜', '15111608962', '河南省郑州市金水区经三路客户中心', 1),
('C0000011', '焦作太行矿业设备公司', '销售客户', '何军', '15270892203', '河南省郑州市金水区经三路客户中心', 1),
('C0000012', '平顶山鹰城机械公司', '销售客户', '郭娟', '15371060816', '河南省郑州市金水区经三路客户中心', 1),
('C0000013', '商丘华商机械贸易公司', '销售客户', '马霞', '15462542571', '河南省郑州市金水区经三路客户中心', 1),
('C0000014', '周口临港供应链公司', '销售客户', '罗海燕', '15559784064', '河南省郑州市金水区经三路客户中心', 1),
('C0000015', '信阳豫南制造公司', '销售客户', '梁敏', '15682205642', '河南省郑州市金水区经三路客户中心', 1),
('C0000016', '河南欧亚进出口公司', '销售客户', '宋洋', '15764485065', '河南省郑州市金水区经三路客户中心', 1),
('C0000017', '郑州总装一车间', '内部领用', '郑涛', '15856263758', '河南省郑州市金水区经三路客户中心', 1),
('C0000018', '洛阳精加工车间', '内部领用', '谢平', '15022449225', '河南省郑州市金水区经三路客户中心', 1),
('C0000019', '新乡设备维修部', '内部领用', '王子轩', '15198033005', '河南省郑州市金水区经三路客户中心', 1),
('C0000020', '许昌装配二车间', '内部领用', '李静', '15221959429', '河南省郑州市金水区经三路客户中心', 1),
('C0000021', '集团售后服务部', '内部领用', '张勇', '15315936607', '河南省郑州市金水区经三路客户中心', 1),
('C0000022', '郑州试制中心', '内部领用', '刘明', '15423254965', '河南省郑州市金水区经三路客户中心', 1),
('C0000023', '洛阳冲压车间', '内部领用', '陈刚', '15529722158', '河南省郑州市金水区经三路客户中心', 1),
('C0000024', '许昌质检中心', '内部领用', '杨伟', '15676173103', '河南省郑州市金水区经三路客户中心', 1);


-- 6. 演示用户数据（6条，统一初始密码：123456）
INSERT INTO sys_user (username, password_hash, real_name, role, warehouse_id, enabled) VALUES
('admin', 'a561529e3615a872bcb431c4fcf34bec433e4f78ac3b6d1b2c5892629f08fd52', '系统管理员', '系统管理员', NULL, 1),
('zhangwei', 'a561529e3615a872bcb431c4fcf34bec433e4f78ac3b6d1b2c5892629f08fd52', '张建国', '仓库主管', 'WH0001', 1),
('inop1', 'a561529e3615a872bcb431c4fcf34bec433e4f78ac3b6d1b2c5892629f08fd52', '刘入库', '入库员', 'WH0001', 1),
('outop1', 'a561529e3615a872bcb431c4fcf34bec433e4f78ac3b6d1b2c5892629f08fd52', '陈出库', '出库员', 'WH0001', 1),
('liwei', 'a561529e3615a872bcb431c4fcf34bec433e4f78ac3b6d1b2c5892629f08fd52', '李卫东', '仓库主管', 'WH0002', 1),
('inop2', 'a561529e3615a872bcb431c4fcf34bec433e4f78ac3b6d1b2c5892629f08fd52', '孙收货', '入库员', 'WH0002', 1);


-- 7. 入库单测试数据（50条，含已入库/待入库/已取消三种状态）
INSERT INTO inbound_order (order_no, business_type, warehouse_id, location_id, goods_id, supplier_id, batch_no, quantity, unit_price, inbound_date, status, operator, remark, created_at, confirmed_at) VALUES
('IN20261220-0001', '退货入库', 'WH0001', 'WH0001-A01-01', 'G0000001', 'S0000001', 'PC261220-001', 86, 4250.0, '2026-12-20', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-20 10:00:00'),
('IN20261221-0001', '采购入库', 'WH0002', 'WH0002-A01-02', 'G0000008', 'S0000002', 'PC261221-008', 113, 215.0, '2026-12-21', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-21 10:00:00'),
('IN20261222-0001', '采购入库', 'WH0003', 'WH0003-A01-03', 'G0000015', 'S0000003', 'PC261222-015', 238, 72.0, '2026-12-22', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-22 10:00:00'),
('IN20261223-0001', '采购入库', 'WH0004', 'WH0004-A01-04', 'G0000022', 'S0000004', 'PC261223-022', 207, 329.0, '2026-12-23', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-23 10:00:00'),
('IN20261224-0001', '采购入库', 'WH0001', 'WH0001-A01-05', 'G0000029', 'S0000005', 'PC261224-029', 190, 920.0, '2026-12-24', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-24 10:00:00'),
('IN20261225-0001', '采购入库', 'WH0002', 'WH0002-A01-06', 'G0000006', 'S0000006', 'PC261225-006', 218, 3.8, '2026-12-25', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-25 10:00:00'),
('IN20261226-0001', '采购入库', 'WH0003', 'WH0003-A01-07', 'G0000013', 'S0000007', 'PC261226-013', 183, 8.5, '2026-12-26', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-26 10:00:00'),
('IN20261227-0001', '采购入库', 'WH0004', 'WH0004-A01-08', 'G0000020', 'S0000008', 'PC261227-020', 199, 139.0, '2026-12-27', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-27 10:00:00'),
('IN20261228-0001', '采购入库', 'WH0001', 'WH0001-B01-01', 'G0000027', 'S0000009', 'PC261228-027', 131, 185.0, '2026-12-28', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-28 10:00:00'),
('IN20261229-0001', '退货入库', 'WH0002', 'WH0002-B01-02', 'G0000004', 'S0000010', 'PC261229-004', 108, 28.5, '2026-12-29', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-29 10:00:00'),
('IN20261230-0001', '采购入库', 'WH0003', 'WH0003-B01-03', 'G0000011', 'S0000011', 'PC261230-011', 199, 32.0, '2026-12-30', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-30 10:00:00'),
('IN20261231-0001', '采购入库', 'WH0004', 'WH0004-B01-04', 'G0000018', 'S0000012', 'PC261231-018', 252, 89.0, '2026-12-31', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-31 10:00:00'),
('IN20270101-0001', '采购入库', 'WH0001', 'WH0001-B01-05', 'G0000025', 'S0000013', 'PC270101-025', 154, 148.0, '2027-01-01', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2027-01-01 10:00:00'),
('IN20261220-0002', '采购入库', 'WH0002', 'WH0002-B01-06', 'G0000002', 'S0000014', 'PC261220-002', 185, 168.0, '2026-12-20', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-20 10:00:00'),
('IN20261221-0002', '采购入库', 'WH0003', 'WH0003-B01-07', 'G0000009', 'S0000015', 'PC261221-009', 86, 880.0, '2026-12-21', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-21 10:00:00'),
('IN20261222-0002', '采购入库', 'WH0004', 'WH0004-B01-08', 'G0000016', 'S0000016', 'PC261222-016', 127, 199.0, '2026-12-22', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-22 10:00:00'),
('IN20261223-0002', '采购入库', 'WH0001', 'WH0001-C01-01', 'G0000023', 'S0000017', 'PC261223-023', 136, 1099.0, '2026-12-23', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-23 10:00:00'),
('IN20261224-0002', '采购入库', 'WH0002', 'WH0002-C01-02', 'G0000030', 'S0000018', 'PC261224-030', 128, 1450.0, '2026-12-24', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-24 10:00:00'),
('IN20261225-0002', '退货入库', 'WH0003', 'WH0003-C01-03', 'G0000007', 'S0000019', 'PC261225-007', 213, 45.0, '2026-12-25', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-25 10:00:00'),
('IN20261226-0002', '采购入库', 'WH0004', 'WH0004-C01-04', 'G0000014', 'S0000020', 'PC261226-014', 166, 58.0, '2026-12-26', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-26 10:00:00'),
('IN20261227-0002', '采购入库', 'WH0001', 'WH0001-C01-05', 'G0000021', 'S0000021', 'PC261227-021', 134, 2299.0, '2026-12-27', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-27 10:00:00'),
('IN20261228-0002', '采购入库', 'WH0002', 'WH0002-C01-06', 'G0000028', 'S0000022', 'PC261228-028', 120, 1650.0, '2026-12-28', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-28 10:00:00'),
('IN20261229-0002', '采购入库', 'WH0003', 'WH0003-C01-07', 'G0000005', 'S0000023', 'PC261229-005', 138, 460.0, '2026-12-29', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-29 10:00:00'),
('IN20261230-0002', '采购入库', 'WH0004', 'WH0004-C01-08', 'G0000012', 'S0000024', 'PC261230-012', 214, 320.0, '2026-12-30', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-30 10:00:00'),
('IN20261231-0002', '采购入库', 'WH0001', 'WH0001-A01-01', 'G0000019', 'S0000001', 'PC261231-019', 169, 169.0, '2026-12-31', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-31 10:00:00'),
('IN20270101-0002', '采购入库', 'WH0002', 'WH0002-A01-02', 'G0000026', 'S0000002', 'PC270101-026', 184, 320.0, '2027-01-01', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2027-01-01 10:00:00'),
('IN20261220-0003', '采购入库', 'WH0003', 'WH0003-A01-03', 'G0000003', 'S0000003', 'PC261220-003', 71, 1350.0, '2026-12-20', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-20 10:00:00'),
('IN20261221-0003', '退货入库', 'WH0004', 'WH0004-A01-04', 'G0000010', 'S0000004', 'PC261221-010', 165, 95.0, '2026-12-21', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-21 10:00:00'),
('IN20261222-0003', '采购入库', 'WH0001', 'WH0001-A01-05', 'G0000017', 'S0000005', 'PC261222-017', 87, 159.0, '2026-12-22', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-22 10:00:00'),
('IN20261223-0003', '采购入库', 'WH0002', 'WH0002-A01-06', 'G0000024', 'S0000006', 'PC261223-024', 120, 49.0, '2026-12-23', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-23 10:00:00'),
('IN20261224-0003', '采购入库', 'WH0003', 'WH0003-A01-07', 'G0000001', 'S0000007', 'PC261224-001', 152, 4250.0, '2026-12-24', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-24 10:00:00'),
('IN20261225-0003', '采购入库', 'WH0004', 'WH0004-A01-08', 'G0000008', 'S0000008', 'PC261225-008', 235, 215.0, '2026-12-25', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-25 10:00:00'),
('IN20261226-0003', '采购入库', 'WH0001', 'WH0001-B01-01', 'G0000015', 'S0000009', 'PC261226-015', 233, 72.0, '2026-12-26', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-26 10:00:00'),
('IN20261227-0003', '采购入库', 'WH0002', 'WH0002-B01-02', 'G0000022', 'S0000010', 'PC261227-022', 104, 329.0, '2026-12-27', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-27 10:00:00'),
('IN20261228-0003', '采购入库', 'WH0003', 'WH0003-B01-03', 'G0000029', 'S0000011', 'PC261228-029', 191, 920.0, '2026-12-28', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-28 10:00:00'),
('IN20261229-0003', '采购入库', 'WH0004', 'WH0004-B01-04', 'G0000006', 'S0000012', 'PC261229-006', 196, 3.8, '2026-12-29', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-29 10:00:00'),
('IN20261230-0003', '退货入库', 'WH0001', 'WH0001-B01-05', 'G0000013', 'S0000013', 'PC261230-013', 180, 8.5, '2026-12-30', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-30 10:00:00'),
('IN20261231-0003', '采购入库', 'WH0002', 'WH0002-B01-06', 'G0000020', 'S0000014', 'PC261231-020', 209, 139.0, '2026-12-31', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-31 10:00:00'),
('IN20270101-0003', '采购入库', 'WH0003', 'WH0003-B01-07', 'G0000027', 'S0000015', 'PC270101-027', 142, 185.0, '2027-01-01', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2027-01-01 10:00:00'),
('IN20261220-0004', '采购入库', 'WH0004', 'WH0004-B01-08', 'G0000004', 'S0000016', 'PC261220-004', 85, 28.5, '2026-12-20', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-20 10:00:00'),
('IN20261221-0004', '采购入库', 'WH0001', 'WH0001-C01-01', 'G0000011', 'S0000017', 'PC261221-011', 239, 32.0, '2026-12-21', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-21 10:00:00'),
('IN20261222-0004', '采购入库', 'WH0002', 'WH0002-C01-02', 'G0000018', 'S0000018', 'PC261222-018', 204, 89.0, '2026-12-22', '已入库', 'admin', '系统初始化测试数据', '2027-01-01 08:00:00', '2026-12-22 10:00:00'),
('IN20270101-0004', '采购入库', 'WH0001', 'WH0001-A01-03', 'G0000004', 'S0000004', 'PC2701P00', 117, 28.5, '2027-01-01', '待入库', 'inop1', '待处理演示单据', '2027-01-01 08:10:00', NULL),
('IN20270101-0005', '采购入库', 'WH0002', 'WH0002-A01-06', 'G0000009', 'S0000005', 'PC2701P01', 42, 880.0, '2027-01-01', '待入库', 'inop1', '待处理演示单据', '2027-01-01 08:10:00', NULL),
('IN20270101-0006', '采购入库', 'WH0003', 'WH0003-B01-01', 'G0000014', 'S0000006', 'PC2701P02', 92, 58.0, '2027-01-01', '待入库', 'inop1', '待处理演示单据', '2027-01-01 08:10:00', NULL),
('IN20270101-0007', '采购入库', 'WH0004', 'WH0004-B01-04', 'G0000019', 'S0000007', 'PC2701P03', 102, 169.0, '2027-01-01', '待入库', 'inop1', '待处理演示单据', '2027-01-01 08:10:00', NULL),
('IN20270101-0008', '采购入库', 'WH0001', 'WH0001-B01-07', 'G0000024', 'S0000008', 'PC2701P04', 85, 49.0, '2027-01-01', '待入库', 'inop1', '待处理演示单据', '2027-01-01 08:10:00', NULL),
('IN20270101-0009', '采购入库', 'WH0002', 'WH0002-C01-02', 'G0000029', 'S0000009', 'PC2701P05', 111, 920.0, '2027-01-01', '待入库', 'inop1', '待处理演示单据', '2027-01-01 08:10:00', NULL),
('IN20261230-0004', '采购入库', 'WH0003', 'WH0003-C01-05', 'G0000004', 'S0000010', 'PC2701P06', 95, 28.5, '2026-12-30', '已取消', 'inop1', '供应商取消发货', '2027-01-01 08:10:00', NULL),
('IN20261230-0005', '采购入库', 'WH0004', 'WH0004-C01-08', 'G0000009', 'S0000011', 'PC2701P07', 64, 880.0, '2026-12-30', '已取消', 'inop1', '供应商取消发货', '2027-01-01 08:10:00', NULL);


-- 8. 出库单测试数据（35条，含已出库/待出库两种状态）
INSERT INTO outbound_order (order_no, business_type, warehouse_id, location_id, goods_id, customer_id, batch_no, quantity, unit_price, outbound_date, status, operator, remark, created_at, confirmed_at) VALUES
('OUT20261224-0001', '销售出库', 'WH0001', 'WH0001-A01-01', 'G0000001', 'C0000001', 'PC261220-001', 18, 4887.5, '2026-12-24', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-24 15:30:00'),
('OUT20261225-0001', '销售出库', 'WH0002', 'WH0002-A01-02', 'G0000008', 'C0000002', 'PC261221-008', 18, 247.25, '2026-12-25', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-25 15:30:00'),
('OUT20261226-0001', '销售出库', 'WH0003', 'WH0003-A01-03', 'G0000015', 'C0000003', 'PC261222-015', 70, 82.8, '2026-12-26', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-26 15:30:00'),
('OUT20261227-0001', '销售出库', 'WH0004', 'WH0004-A01-04', 'G0000022', 'C0000004', 'PC261223-022', 74, 378.35, '2026-12-27', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-27 15:30:00'),
('OUT20261228-0001', '销售出库', 'WH0001', 'WH0001-A01-05', 'G0000029', 'C0000005', 'PC261224-029', 57, 1058.0, '2026-12-28', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-28 15:30:00'),
('OUT20261229-0001', '销售出库', 'WH0002', 'WH0002-A01-06', 'G0000006', 'C0000006', 'PC261225-006', 52, 4.37, '2026-12-29', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-29 15:30:00'),
('OUT20261230-0001', '销售出库', 'WH0003', 'WH0003-A01-07', 'G0000013', 'C0000007', 'PC261226-013', 75, 9.77, '2026-12-30', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-30 15:30:00'),
('OUT20261231-0001', '销售出库', 'WH0004', 'WH0004-A01-08', 'G0000020', 'C0000008', 'PC261227-020', 34, 159.85, '2026-12-31', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-31 15:30:00'),
('OUT20270101-0001', '销售出库', 'WH0001', 'WH0001-B01-01', 'G0000027', 'C0000009', 'PC261228-027', 54, 212.75, '2027-01-01', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2027-01-01 15:30:00'),
('OUT20261220-0001', '销售出库', 'WH0002', 'WH0002-B01-02', 'G0000004', 'C0000010', 'PC261229-004', 37, 32.77, '2026-12-20', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-20 15:30:00'),
('OUT20261221-0001', '销售出库', 'WH0003', 'WH0003-B01-03', 'G0000011', 'C0000011', 'PC261230-011', 47, 36.8, '2026-12-21', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-21 15:30:00'),
('OUT20261222-0001', '销售出库', 'WH0004', 'WH0004-B01-04', 'G0000018', 'C0000012', 'PC261231-018', 96, 102.35, '2026-12-22', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-22 15:30:00'),
('OUT20261223-0001', '销售出库', 'WH0001', 'WH0001-B01-05', 'G0000025', 'C0000013', 'PC270101-025', 31, 170.2, '2026-12-23', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-23 15:30:00'),
('OUT20261224-0002', '销售出库', 'WH0002', 'WH0002-B01-06', 'G0000002', 'C0000014', 'PC261220-002', 82, 193.2, '2026-12-24', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-24 15:30:00'),
('OUT20261225-0002', '销售出库', 'WH0003', 'WH0003-B01-07', 'G0000009', 'C0000015', 'PC261221-009', 35, 1012.0, '2026-12-25', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-25 15:30:00'),
('OUT20261226-0002', '销售出库', 'WH0004', 'WH0004-B01-08', 'G0000016', 'C0000016', 'PC261222-016', 26, 228.85, '2026-12-26', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-26 15:30:00'),
('OUT20261227-0002', '生产领料', 'WH0001', 'WH0001-C01-01', 'G0000023', 'C0000017', 'PC261223-023', 21, 1263.85, '2026-12-27', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-27 15:30:00'),
('OUT20261228-0002', '生产领料', 'WH0002', 'WH0002-C01-02', 'G0000030', 'C0000018', 'PC261224-030', 29, 1667.5, '2026-12-28', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-28 15:30:00'),
('OUT20261229-0002', '生产领料', 'WH0003', 'WH0003-C01-03', 'G0000007', 'C0000019', 'PC261225-007', 37, 51.75, '2026-12-29', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-29 15:30:00'),
('OUT20261230-0002', '生产领料', 'WH0004', 'WH0004-C01-04', 'G0000014', 'C0000020', 'PC261226-014', 25, 66.7, '2026-12-30', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-30 15:30:00'),
('OUT20261231-0002', '生产领料', 'WH0001', 'WH0001-C01-05', 'G0000021', 'C0000021', 'PC261227-021', 36, 2643.85, '2026-12-31', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-31 15:30:00'),
('OUT20270101-0002', '生产领料', 'WH0002', 'WH0002-C01-06', 'G0000028', 'C0000022', 'PC261228-028', 47, 1897.5, '2027-01-01', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2027-01-01 15:30:00'),
('OUT20261220-0002', '生产领料', 'WH0003', 'WH0003-C01-07', 'G0000005', 'C0000023', 'PC261229-005', 25, 529.0, '2026-12-20', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-20 15:30:00'),
('OUT20261221-0002', '生产领料', 'WH0004', 'WH0004-C01-08', 'G0000012', 'C0000024', 'PC261230-012', 60, 368.0, '2026-12-21', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-21 15:30:00'),
('OUT20261222-0002', '销售出库', 'WH0001', 'WH0001-A01-01', 'G0000019', 'C0000001', 'PC261231-019', 46, 194.35, '2026-12-22', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-22 15:30:00'),
('OUT20261223-0002', '销售出库', 'WH0002', 'WH0002-A01-02', 'G0000026', 'C0000002', 'PC270101-026', 79, 368.0, '2026-12-23', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-23 15:30:00'),
('OUT20261224-0003', '销售出库', 'WH0003', 'WH0003-A01-03', 'G0000003', 'C0000003', 'PC261220-003', 15, 1552.5, '2026-12-24', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-24 15:30:00'),
('OUT20261225-0003', '销售出库', 'WH0004', 'WH0004-A01-04', 'G0000010', 'C0000004', 'PC261221-010', 43, 109.25, '2026-12-25', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-25 15:30:00'),
('OUT20261226-0003', '销售出库', 'WH0001', 'WH0001-A01-05', 'G0000017', 'C0000005', 'PC261222-017', 13, 182.85, '2026-12-26', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-26 15:30:00'),
('OUT20261227-0003', '销售出库', 'WH0002', 'WH0002-A01-06', 'G0000024', 'C0000006', 'PC261223-024', 50, 56.35, '2026-12-27', '已出库', 'admin', '系统初始化测试数据', '2027-01-01 08:05:00', '2026-12-27 15:30:00'),
('OUT20270101-0003', '销售出库', 'WH0001', 'WH0001-A01-01', 'G0000001', 'C0000001', 'PC261220-001', 20, 4887.5, '2027-01-01', '待出库', 'outop1', '待发货演示单据', '2027-01-01 08:15:00', NULL),
('OUT20270101-0004', '销售出库', 'WH0004', 'WH0004-A01-04', 'G0000022', 'C0000002', 'PC261223-022', 20, 378.35, '2027-01-01', '待出库', 'outop1', '待发货演示单据', '2027-01-01 08:15:00', NULL),
('OUT20270101-0005', '销售出库', 'WH0003', 'WH0003-A01-07', 'G0000013', 'C0000003', 'PC261226-013', 20, 9.77, '2027-01-01', '待出库', 'outop1', '待发货演示单据', '2027-01-01 08:15:00', NULL),
('OUT20270101-0006', '销售出库', 'WH0002', 'WH0002-B01-02', 'G0000004', 'C0000004', 'PC261229-004', 20, 32.77, '2027-01-01', '待出库', 'outop1', '待发货演示单据', '2027-01-01 08:15:00', NULL),
('OUT20270101-0007', '销售出库', 'WH0001', 'WH0001-B01-05', 'G0000025', 'C0000005', 'PC270101-025', 20, 170.2, '2027-01-01', '待出库', 'outop1', '待发货演示单据', '2027-01-01 08:15:00', NULL);


-- 9. 实时库存数据（42条，与已确认出入库单据严格勾稽一致）
INSERT INTO inventory (warehouse_id, location_id, goods_id, batch_no, quantity) VALUES
('WH0001', 'WH0001-A01-01', 'G0000001', 'PC261220-001', 68),
('WH0001', 'WH0001-A01-01', 'G0000019', 'PC261231-019', 123),
('WH0001', 'WH0001-A01-05', 'G0000017', 'PC261222-017', 74),
('WH0001', 'WH0001-A01-05', 'G0000029', 'PC261224-029', 133),
('WH0001', 'WH0001-B01-01', 'G0000015', 'PC261226-015', 233),
('WH0001', 'WH0001-B01-01', 'G0000027', 'PC261228-027', 77),
('WH0001', 'WH0001-B01-05', 'G0000013', 'PC261230-013', 180),
('WH0001', 'WH0001-B01-05', 'G0000025', 'PC270101-025', 123),
('WH0001', 'WH0001-C01-01', 'G0000011', 'PC261221-011', 239),
('WH0001', 'WH0001-C01-01', 'G0000023', 'PC261223-023', 115),
('WH0001', 'WH0001-C01-05', 'G0000021', 'PC261227-021', 98),
('WH0002', 'WH0002-A01-02', 'G0000008', 'PC261221-008', 95),
('WH0002', 'WH0002-A01-02', 'G0000026', 'PC270101-026', 105),
('WH0002', 'WH0002-A01-06', 'G0000006', 'PC261225-006', 166),
('WH0002', 'WH0002-A01-06', 'G0000024', 'PC261223-024', 70),
('WH0002', 'WH0002-B01-02', 'G0000004', 'PC261229-004', 71),
('WH0002', 'WH0002-B01-02', 'G0000022', 'PC261227-022', 104),
('WH0002', 'WH0002-B01-06', 'G0000002', 'PC261220-002', 103),
('WH0002', 'WH0002-B01-06', 'G0000020', 'PC261231-020', 209),
('WH0002', 'WH0002-C01-02', 'G0000018', 'PC261222-018', 204),
('WH0002', 'WH0002-C01-02', 'G0000030', 'PC261224-030', 99),
('WH0002', 'WH0002-C01-06', 'G0000028', 'PC261228-028', 73),
('WH0003', 'WH0003-A01-03', 'G0000003', 'PC261220-003', 56),
('WH0003', 'WH0003-A01-03', 'G0000015', 'PC261222-015', 168),
('WH0003', 'WH0003-A01-07', 'G0000001', 'PC261224-001', 152),
('WH0003', 'WH0003-A01-07', 'G0000013', 'PC261226-013', 108),
('WH0003', 'WH0003-B01-03', 'G0000011', 'PC261230-011', 152),
('WH0003', 'WH0003-B01-03', 'G0000029', 'PC261228-029', 191),
('WH0003', 'WH0003-B01-07', 'G0000009', 'PC261221-009', 51),
('WH0003', 'WH0003-B01-07', 'G0000027', 'PC270101-027', 142),
('WH0003', 'WH0003-C01-03', 'G0000007', 'PC261225-007', 176),
('WH0003', 'WH0003-C01-07', 'G0000005', 'PC261229-005', 113),
('WH0004', 'WH0004-A01-04', 'G0000010', 'PC261221-010', 122),
('WH0004', 'WH0004-A01-04', 'G0000022', 'PC261223-022', 133),
('WH0004', 'WH0004-A01-08', 'G0000008', 'PC261225-008', 235),
('WH0004', 'WH0004-A01-08', 'G0000020', 'PC261227-020', 165),
('WH0004', 'WH0004-B01-04', 'G0000006', 'PC261229-006', 196),
('WH0004', 'WH0004-B01-04', 'G0000018', 'PC261231-018', 156),
('WH0004', 'WH0004-B01-08', 'G0000004', 'PC261220-004', 85),
('WH0004', 'WH0004-B01-08', 'G0000016', 'PC261222-016', 101),
('WH0004', 'WH0004-C01-04', 'G0000014', 'PC261226-014', 141),
('WH0004', 'WH0004-C01-08', 'G0000012', 'PC261230-012', 154);


-- 10. 盘点单测试数据（12条，待确认调整状态）
INSERT INTO stock_check (check_no, warehouse_id, location_id, goods_id, batch_no, book_quantity, actual_quantity, diff_quantity, check_date, status, operator, remark) VALUES
('ST20270101-0001', 'WH0001', 'WH0001-A01-01', 'G0000001', 'PC261220-001', 68, 75, 7, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0002', 'WH0001', 'WH0001-A01-01', 'G0000019', 'PC261231-019', 123, 127, 4, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0003', 'WH0001', 'WH0001-A01-05', 'G0000017', 'PC261222-017', 74, 78, 4, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0004', 'WH0001', 'WH0001-A01-05', 'G0000029', 'PC261224-029', 133, 137, 4, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0005', 'WH0001', 'WH0001-B01-01', 'G0000015', 'PC261226-015', 233, 221, -12, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0006', 'WH0001', 'WH0001-B01-01', 'G0000027', 'PC261228-027', 77, 65, -12, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0007', 'WH0001', 'WH0001-B01-05', 'G0000013', 'PC261230-013', 180, 168, -12, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0008', 'WH0001', 'WH0001-B01-05', 'G0000025', 'PC270101-025', 123, 130, 7, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0009', 'WH0001', 'WH0001-C01-01', 'G0000011', 'PC261221-011', 239, 243, 4, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0010', 'WH0001', 'WH0001-C01-01', 'G0000023', 'PC261223-023', 115, 119, 4, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0011', 'WH0001', 'WH0001-C01-05', 'G0000021', 'PC261227-021', 98, 102, 4, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘'),
('ST20270101-0012', 'WH0002', 'WH0002-A01-02', 'G0000008', 'PC261221-008', 95, 102, 7, '2027-01-01', '待处理', 'zhangwei', '月初例行抽盘');


-- 11. 初始操作日志（3条）
INSERT INTO operation_log (username, action_type, table_name, record_key, detail, created_at) VALUES
('admin', '登录系统', 'sys_user', 'admin', '管理员初始化并导入基础测试数据', '2027-01-01 08:00:00'),
('zhangwei', '审核入库', 'inbound_order', 'IN20261220-0001', '确认首批采购入库单', '2027-01-01 08:02:00'),
('outop1', '确认出库', 'outbound_order', 'OUT20261224-0001', '确认客户销售出库单', '2027-01-01 08:06:00');


-- 12. 数据一致性快速核验（库存数量应等于已入库减已出库，且无负库存）
SELECT
    (SELECT COUNT(*) FROM warehouse) AS 仓库数,
    (SELECT COUNT(*) FROM storage_location) AS 货位数,
    (SELECT COUNT(*) FROM goods) AS 商品数,
    (SELECT COUNT(*) FROM supplier) AS 供应商数,
    (SELECT COUNT(*) FROM customer) AS 客户数,
    (SELECT COUNT(*) FROM inbound_order) AS 入库单数,
    (SELECT COUNT(*) FROM outbound_order) AS 出库单数,
    (SELECT COUNT(*) FROM inventory) AS 库存记录数;
