# 仓库管理系统（Warehouse Management System）

数据库课程设计第 15 题：基于 **MySQL 8.0 + Python + Streamlit + pymysql** 开发的 Web 仓库管理系统，支持本地 MySQL 运行与 **TiDB Cloud + GitHub + Streamlit Cloud** 云端部署。

## 一、功能清单

- **课程 6 项最低功能**：数据录入、数据查询、数据修改、数据删除、统计展示、界面导航
- **4 项加分功能**：登录认证（加盐 SHA-256 摘要）、图表可视化（折线图/柱形图）、数据导出（CSV UTF-8 BOM 与多表 ZIP 备份）、多条件联合查询
- **业务特色**：
  - 单据采用“先草稿、后确认”两阶段流转：待入库/待出库草稿可修改或删除，不影响库存；确认时才在数据库事务内加锁更新库存，状态单向流转防止重复记账。
  - 防超容积与防负库存：确认入库前校验货位剩余容积上限；确认出库校验批次库存是否充足，不足则整单事务回滚。
  - 复合外键保证货位与仓库归属一致；外键删除策略采用 RESTRICT（防误删被引用主数据）或 SET NULL；CHECK 约束校验数量、体积、类别与状态取值。
  - 库存盘点自动带出账面数，确认后按盈亏差异（实盘－账面）调整库存。
  - 角色菜单隔离与数据隔离：系统管理员、仓库主管、入库员、出库员；入库员/出库员只能查看和操作所属仓库数据。
  - 商品 CSV 模板下载与批量导入；操作日志全程留痕；数据库密码通过 Streamlit Secrets 配置，不写入代码。

## 二、数据库说明

- 数据库名：`warehouse_db`，字符集 `utf8mb4`，引擎 `InnoDB`。
- 11 张数据表：`warehouse`（仓库）、`storage_location`（货位）、`goods`（商品）、`supplier`（供应商）、`customer`（客户/领用单位）、`inventory`（实时库存）、`inbound_order`（入库单）、`outbound_order`（出库单）、`stock_check`（盘点单）、`sys_user`（系统用户）、`operation_log`（操作日志）。
- 1 个视图：`v_inventory_detail`（计算占用体积、库存参考金额与库存状态：低于安全库存/正常/高于库存上限）。
- 测试数据规模：4 仓库、96 货位、30 商品、24 供应商、24 客户、50 入库单、35 出库单、42 库存批次（共 5,559 件，8 个批次低于安全库存）、12 盘点单、6 用户。

## 三、本地运行方法

1. 安装 Python 3.10+ 与本机 MySQL 8.0，启动 MySQL 服务。
2. 导入数据库（使用 MySQL 命令行客户端）：
   ```bash
   mysql -u root -p --default-character-set=utf8mb4 < warehouse_db.sql
   ```
   也可直接运行 `python init_db.py`（脚本内使用 pymysql 执行 SQL）。
3. 安装依赖：
   ```bash
   python -m pip install -r requirements.txt
   ```
4. 配置连接：默认连接 `localhost:3306`、用户 `root`、密码 `123456`、库 `warehouse_db`。若你的本机密码不同，可：
   - 新建 `.streamlit/secrets.toml`（已在 `.gitignore` 忽略，不会上传），内容参考 `.streamlit/secrets.toml.example`；或
   - 在系统登录页展开“数据库连接设置”填写主机、端口、密码并测试连接。
5. 启动应用：
   ```bash
   python -m streamlit run app.py
   ```
   浏览器打开 `http://localhost:8501`。

## 四、演示账号（密码均为 123456，仅限课程测试环境）

| 账号 | 角色 | 所属仓库 | 权限范围 |
|---|---|---|---|
| `admin` | 系统管理员 | 全部仓库 | 全部菜单与用户管理、日志备份 |
| `zhangwei` | 仓库主管 | WH0001 郑州中心仓库 | 出入库、盘点、统计、日志备份 |
| `inop1` | 入库员 | WH0001 | 仅入库相关菜单，数据限 WH0001 |
| `outop1` | 出库员 | WH0001 | 仅出库相关菜单，数据限 WH0001 |
| `liwei` | 仓库主管 | WH0002 洛阳原材料仓库 | 主管功能 |
| `inop2` | 入库员 | WH0002 | 仅入库相关菜单，数据限 WH0002 |

## 五、测试脚本

- `python test_db.py`：测试 pymysql 连接及基础表行数。
- `python test_system.py`：自动创建临时测试库 `warehouse_db_test` 并执行 26 组业务测试（包含登录、CRUD、单据确认/撤销、货位容积拦截、防负库存、盘点调整、复合外键、权限隔离、CSV 与 ZIP 导出、全量勾稽），测试结束后自动删除临时测试库，不影响 `warehouse_db` 正式数据。

## 六、云端部署与公网访问（已完成部署）

- **Streamlit Cloud 公网访问地址**：https://warehouse-system-sun580812zzz.streamlit.app/
- **GitHub 源码仓库**：https://github.com/sun580812zzz/warehouse-management-system
- **云端数据库**：TiDB Cloud Starter 免费集群（MySQL 8.5 兼容、公网 SSL 端口 4000），已完整导入同一套 `warehouse_db.sql` 数据。

部署步骤回顾（GitHub + TiDB Cloud + Streamlit Cloud）：

1. **TiDB Cloud**：创建 Starter（$0/月）集群并开启 Public Endpoint（允许公网访问，端口 4000），生成密码后用 SSL 导入 SQL：
   `mysql --ssl-mode=REQUIRED --default-character-set=utf8mb4 -h <host> -P 4000 -u <user> -p < warehouse_db.sql`
2. **GitHub**：创建仓库并上传 `app.py`、`requirements.txt`、`warehouse_db.sql`、测试脚本、`README.md`、`.gitignore` 及 `.streamlit/` 下的非敏感配置文件（**切勿上传 `.streamlit/secrets.toml`**）。
3. **Streamlit Cloud**：使用 GitHub 账号登录 https://share.streamlit.io ，Create app 选择仓库 `sun580812zzz/warehouse-management-system`、分支 `main`、Main file path `app.py`。
4. 在应用 **Settings → Secrets** 中填写（密码不要写入代码或截图）：
   ```toml
   [mysql]
   host = "你的TiDB连接主机"
   port = 4000
   user = "你的TiDB用户名.root"
   password = "你的TiDB密码"
   database = "warehouse_db"
   use_ssl = true
   ```
5. 保存 Secrets 后等待约 1 分钟并执行一次 **Reboot app** 确保配置生效；若后续推送代码到 `main` 分支，Streamlit Cloud 会自动重新部署。
