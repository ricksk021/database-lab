-- =============================================================================
-- 数据库应用大实验 · 智能商品与库存管理系统（题目四 + 方向B）
-- 文件：sql/01_schema.sql
-- 目标引擎：seekdb 1.4.0.post1（OceanBase MySQL 兼容模式）
-- 设计说明见 docs/数据库设计.md（角色矩阵、ER 图、关系模式、索引与数据字典）
--
-- 约定：
--   1) 所有表使用 ORGANIZATION = HEAP：seekdb 的向量索引与全文索引要求堆表；
--   2) 所有表/字段带 COMMENT，供报告 5.2「数据字典」直接引用；
--   3) 金额统一 DECIMAL，数量统一 INT，时间统一 DATETIME（默认值由数据库给）；
--   4) 枚举统一用 ENUM，非法值由数据库直接拒绝（已实测）；
--      注意：**ENUM 列不能出现在任何索引里**（单列索引、复合索引的首列或非首列都不行）。
--      seekdb 1.4.0.post1 实测缺陷：只要该索引被优化器选中，且查询对 ENUM 列做等值
--      （`=` / `IN`）过滤，就报 errno 1210 Invalid argument，连 EXPLAIN 都失败；
--      把 ENUM 移出索引后，同样的等值过滤作为"行过滤"执行就完全正常。
--      `<>`、`IS NOT NULL`、`GROUP BY`、`ORDER BY` 不受影响。
--      复现脚本：scripts/probe_enum_index.py（单列索引）、scripts/probe_enum_index2.py（复合索引）。
--      因此本库所有 ENUM 列（products.status、suppliers.status、orders.status/order_type、
--      stock_movements.movement_type/ref_type）一律不进索引；这些列本身也只有 2~3 个取值，
--      属于低选择性列，不做索引在查询计划上没有实质损失。
--   5) 外键显式声明 ON DELETE 行为：明细随单据级联删除，主数据被引用时禁止删除。
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. 角色
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roles (
    id          INT          NOT NULL COMMENT '角色ID',
    code        VARCHAR(20)  NOT NULL COMMENT '角色代码：admin/operator/viewer',
    name        VARCHAR(40)  NOT NULL COMMENT '角色名称',
    description VARCHAR(255) NOT NULL DEFAULT '' COMMENT '职责说明',
    PRIMARY KEY (id),
    UNIQUE KEY uq_roles_code (code)
) ORGANIZATION = HEAP COMMENT = '角色表：管理员/仓库操作员/查询用户';

-- -----------------------------------------------------------------------------
-- 2. 用户
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            INT          NOT NULL AUTO_INCREMENT COMMENT '用户ID',
    username      VARCHAR(40)  NOT NULL COMMENT '登录名',
    password_hash VARCHAR(255) NOT NULL COMMENT '口令散列（scrypt，含参数前缀）',
    salt          VARCHAR(64)  NOT NULL COMMENT '口令盐值',
    role_id       INT          NOT NULL COMMENT '所属角色',
    full_name     VARCHAR(40)  NOT NULL DEFAULT '' COMMENT '姓名',
    email         VARCHAR(80)  NOT NULL DEFAULT '' COMMENT '邮箱',
    is_active     TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用：1启用 0停用',
    last_login_at DATETIME     NULL COMMENT '最近登录时间',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_users_username (username),
    KEY idx_users_role (role_id),
    CONSTRAINT fk_users_role FOREIGN KEY (role_id) REFERENCES roles (id) ON DELETE RESTRICT
) ORGANIZATION = HEAP COMMENT = '用户表：登录、角色归属与启用状态';

-- -----------------------------------------------------------------------------
-- 3. 商品分类
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categories (
    id          INT          NOT NULL AUTO_INCREMENT COMMENT '分类ID',
    name        VARCHAR(40)  NOT NULL COMMENT '分类名称',
    description VARCHAR(255) NOT NULL DEFAULT '' COMMENT '分类说明',
    sort_order  INT          NOT NULL DEFAULT 0 COMMENT '前台展示顺序',
    PRIMARY KEY (id),
    UNIQUE KEY uq_categories_name (name)
) ORGANIZATION = HEAP COMMENT = '商品分类表';

-- -----------------------------------------------------------------------------
-- 4. 供应商
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS suppliers (
    id           INT          NOT NULL AUTO_INCREMENT COMMENT '供应商ID',
    code         VARCHAR(20)  NOT NULL COMMENT '供应商编码',
    name         VARCHAR(80)  NOT NULL COMMENT '供应商名称',
    contact_name VARCHAR(40)  NOT NULL DEFAULT '' COMMENT '联系人',
    phone        VARCHAR(30)  NOT NULL DEFAULT '' COMMENT '联系电话',
    email        VARCHAR(80)  NOT NULL DEFAULT '' COMMENT '邮箱',
    address      VARCHAR(200) NOT NULL DEFAULT '' COMMENT '地址',
    status       ENUM('active','inactive') NOT NULL DEFAULT 'active' COMMENT '合作状态',
    created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_suppliers_code (code)
) ORGANIZATION = HEAP COMMENT = '供应商表';

-- -----------------------------------------------------------------------------
-- 5. 商品（业务主表 + 语义检索向量）
--    说明：embedding 是商品表的一列，而不是另库另表的副本；
--          商品名称/描述修改时在同一事务内重算，保证检索与业务同源。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS products (
    id           INT           NOT NULL AUTO_INCREMENT COMMENT '商品ID',
    sku          VARCHAR(32)   NOT NULL COMMENT '商品编码（业务唯一键）',
    name         VARCHAR(120)  NOT NULL COMMENT '商品名称',
    description  TEXT          NOT NULL COMMENT '商品描述（语义检索的主要来源）',
    category_id  INT           NOT NULL COMMENT '所属分类',
    price        DECIMAL(10,2) NOT NULL COMMENT '销售单价（元）',
    stock        INT           NOT NULL DEFAULT 0 COMMENT '当前库存（受控冗余：与库存流水同事务更新）',
    safety_stock INT           NOT NULL DEFAULT 10 COMMENT '安全库存，低于该值触发预警',
    status       ENUM('on_sale','off_sale') NOT NULL DEFAULT 'on_sale' COMMENT '销售状态',
    image_url    VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '商品图片地址（可为空）',
    created_at   DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at   DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '最近修改时间',
    embedding    VECTOR(512)   NOT NULL COMMENT 'BGE-small-zh 语义向量（L2 归一化）',
    PRIMARY KEY (id),
    UNIQUE KEY uq_products_sku (sku),
    KEY idx_products_category (category_id),
    VECTOR INDEX idx_products_vec (embedding)
        WITH (DISTANCE=l2, TYPE=hnsw, LIB=vsag, SYNC_MODE=ASYNC),
    FULLTEXT INDEX idx_products_ft (name, description) WITH PARSER ik,
    CONSTRAINT fk_products_category FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE RESTRICT,
    CONSTRAINT ck_products_price CHECK (price >= 0),
    CONSTRAINT ck_products_stock CHECK (stock >= 0),
    CONSTRAINT ck_products_safety CHECK (safety_stock >= 0)
) ORGANIZATION = HEAP COMMENT = '商品表：业务数据与语义向量同表';

-- -----------------------------------------------------------------------------
-- 6. 供货关系（商品 × 供应商，多对多，带供货价与起订量）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_suppliers (
    id             INT           NOT NULL AUTO_INCREMENT COMMENT '关系ID',
    product_id     INT           NOT NULL COMMENT '商品ID',
    supplier_id    INT           NOT NULL COMMENT '供应商ID',
    supply_price   DECIMAL(10,2) NOT NULL COMMENT '供货单价（成本口径，仅管理员可见）',
    min_order_qty  INT           NOT NULL DEFAULT 1 COMMENT '最小起订量',
    lead_time_days INT           NOT NULL DEFAULT 7 COMMENT '供货周期（天）',
    is_primary     TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '是否主供应商：1是 0否',
    PRIMARY KEY (id),
    UNIQUE KEY uq_ps_product_supplier (product_id, supplier_id),
    KEY idx_ps_supplier (supplier_id),
    CONSTRAINT fk_ps_product FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE,
    CONSTRAINT fk_ps_supplier FOREIGN KEY (supplier_id) REFERENCES suppliers (id) ON DELETE CASCADE,
    CONSTRAINT ck_ps_price CHECK (supply_price >= 0),
    CONSTRAINT ck_ps_min_qty CHECK (min_order_qty > 0),
    CONSTRAINT ck_ps_lead_time CHECK (lead_time_days >= 0)
) ORGANIZATION = HEAP COMMENT = '供货关系表：商品与供应商的多对多关系';

-- -----------------------------------------------------------------------------
-- 7. 出库单（销售出库 / 领料出库）
--    先建出库单，因为退货入库单要引用它（source_out_order_id）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_out_orders (
    id            INT           NOT NULL AUTO_INCREMENT COMMENT '出库单ID',
    order_no      VARCHAR(32)   NOT NULL COMMENT '出库单号',
    order_type    ENUM('sale','issue') NOT NULL DEFAULT 'sale' COMMENT '出库类型：sale销售 issue领料',
    customer_name VARCHAR(80)   NOT NULL DEFAULT '' COMMENT '销售对象/领用部门',
    created_by    INT           NOT NULL COMMENT '制单人',
    confirmed_by  INT           NULL COMMENT '确认人',
    status        ENUM('draft','confirmed','cancelled') NOT NULL DEFAULT 'draft' COMMENT '单据状态',
    total_amount  DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '单据金额合计',
    remark        VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '备注',
    created_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    confirmed_at  DATETIME      NULL COMMENT '确认时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_out_order_no (order_no),
    KEY idx_out_created_by (created_by),
    KEY idx_out_created_at (created_at),
    CONSTRAINT fk_out_created FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT,
    CONSTRAINT fk_out_confirmed FOREIGN KEY (confirmed_by) REFERENCES users (id) ON DELETE RESTRICT,
    CONSTRAINT ck_out_amount CHECK (total_amount >= 0)
) ORGANIZATION = HEAP COMMENT = '出库单表：销售出库与领料出库';

-- -----------------------------------------------------------------------------
-- 8. 出库明细
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_out_items (
    id         INT           NOT NULL AUTO_INCREMENT COMMENT '明细ID',
    order_id   INT           NOT NULL COMMENT '所属出库单',
    product_id INT           NOT NULL COMMENT '商品',
    qty        INT           NOT NULL COMMENT '出库数量',
    unit_price DECIMAL(10,2) NOT NULL COMMENT '成交单价',
    amount     DECIMAL(12,2) NOT NULL COMMENT '行金额 = qty * unit_price',
    PRIMARY KEY (id),
    UNIQUE KEY uq_out_items_order_product (order_id, product_id),
    KEY idx_out_items_product (product_id),
    CONSTRAINT fk_out_items_order FOREIGN KEY (order_id) REFERENCES stock_out_orders (id) ON DELETE CASCADE,
    CONSTRAINT fk_out_items_product FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE RESTRICT,
    CONSTRAINT ck_out_items_qty CHECK (qty > 0),
    CONSTRAINT ck_out_items_price CHECK (unit_price >= 0),
    CONSTRAINT ck_out_items_amount CHECK (amount >= 0)
) ORGANIZATION = HEAP COMMENT = '出库明细表：一张单内同一商品只允许一行';

-- -----------------------------------------------------------------------------
-- 9. 入库单（采购入库 / 退货入库）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_in_orders (
    id                  INT           NOT NULL AUTO_INCREMENT COMMENT '入库单ID',
    order_no            VARCHAR(32)   NOT NULL COMMENT '入库单号',
    order_type          ENUM('purchase','return_in') NOT NULL DEFAULT 'purchase' COMMENT '入库类型：purchase采购 return_in退货',
    supplier_id         INT           NULL COMMENT '供应商（退货入库可为空）',
    source_out_order_id INT           NULL COMMENT '退货时关联的原出库单',
    created_by          INT           NOT NULL COMMENT '制单人',
    confirmed_by        INT           NULL COMMENT '确认人',
    status              ENUM('draft','confirmed','cancelled') NOT NULL DEFAULT 'draft' COMMENT '单据状态',
    total_amount        DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '单据金额合计',
    remark              VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '备注',
    created_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    confirmed_at        DATETIME      NULL COMMENT '确认时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_in_order_no (order_no),
    KEY idx_in_supplier (supplier_id),
    KEY idx_in_created_by (created_by),
    KEY idx_in_created_at (created_at),
    KEY idx_in_source_out (source_out_order_id),
    CONSTRAINT fk_in_supplier FOREIGN KEY (supplier_id) REFERENCES suppliers (id) ON DELETE RESTRICT,
    CONSTRAINT fk_in_source_out FOREIGN KEY (source_out_order_id) REFERENCES stock_out_orders (id) ON DELETE RESTRICT,
    CONSTRAINT fk_in_created FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT,
    CONSTRAINT fk_in_confirmed FOREIGN KEY (confirmed_by) REFERENCES users (id) ON DELETE RESTRICT,
    CONSTRAINT ck_in_amount CHECK (total_amount >= 0)
) ORGANIZATION = HEAP COMMENT = '入库单表：采购入库与退货入库';

-- -----------------------------------------------------------------------------
-- 10. 入库明细
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_in_items (
    id         INT           NOT NULL AUTO_INCREMENT COMMENT '明细ID',
    order_id   INT           NOT NULL COMMENT '所属入库单',
    product_id INT           NOT NULL COMMENT '商品',
    qty        INT           NOT NULL COMMENT '入库数量',
    unit_price DECIMAL(10,2) NOT NULL COMMENT '采购/退货单价',
    amount     DECIMAL(12,2) NOT NULL COMMENT '行金额 = qty * unit_price',
    PRIMARY KEY (id),
    UNIQUE KEY uq_in_items_order_product (order_id, product_id),
    KEY idx_in_items_product (product_id),
    CONSTRAINT fk_in_items_order FOREIGN KEY (order_id) REFERENCES stock_in_orders (id) ON DELETE CASCADE,
    CONSTRAINT fk_in_items_product FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE RESTRICT,
    CONSTRAINT ck_in_items_qty CHECK (qty > 0),
    CONSTRAINT ck_in_items_price CHECK (unit_price >= 0),
    CONSTRAINT ck_in_items_amount CHECK (amount >= 0)
) ORGANIZATION = HEAP COMMENT = '入库明细表：一张单内同一商品只允许一行';

-- -----------------------------------------------------------------------------
-- 11. 库存流水（库存变动的唯一真相，台账与对账依据）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_movements (
    id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '流水ID',
    product_id    INT          NOT NULL COMMENT '商品',
    movement_type ENUM('purchase_in','sale_out','issue_out','return_in','adjust') NOT NULL COMMENT '变动类型',
    qty_delta     INT          NOT NULL COMMENT '变动数量（入库为正、出库为负）',
    qty_after     INT          NOT NULL COMMENT '变动后结存',
    ref_type      ENUM('stock_in','stock_out','manual') NOT NULL DEFAULT 'manual' COMMENT '来源单据类型',
    ref_id        INT          NULL COMMENT '来源单据ID',
    operator_id   INT          NOT NULL COMMENT '操作人',
    remark        VARCHAR(255) NOT NULL DEFAULT '' COMMENT '备注',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '发生时间',
    PRIMARY KEY (id),
    KEY idx_mv_product_time (product_id, created_at),
    KEY idx_mv_created_at (created_at),
    KEY idx_mv_operator (operator_id),
    KEY idx_mv_ref_id (ref_id),  -- 只索引 ref_id：ref_type 是 ENUM，不能进索引（见文件头说明）
    CONSTRAINT fk_mv_product FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE RESTRICT,
    CONSTRAINT fk_mv_operator FOREIGN KEY (operator_id) REFERENCES users (id) ON DELETE RESTRICT,
    CONSTRAINT ck_mv_delta CHECK (qty_delta <> 0),
    CONSTRAINT ck_mv_after CHECK (qty_after >= 0)
) ORGANIZATION = HEAP COMMENT = '库存流水表：每次库存变动的不可变记录';
