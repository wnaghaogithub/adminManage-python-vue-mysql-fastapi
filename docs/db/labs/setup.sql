-- =============================================================
-- 数据库学习实验环境初始化脚本（MySQL 8.0+）
-- 用法：mysql -u root -p < docs/db/labs/setup.sql
--      （或在客户端中打开本文件逐段执行）
-- =============================================================

DROP DATABASE IF EXISTS db_learn;
CREATE DATABASE db_learn DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE db_learn;

-- ---------- 1. 用户表：索引实验主表 ----------
CREATE TABLE users_learn (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  username VARCHAR(50) NOT NULL,
  age INT NOT NULL DEFAULT 0,
  province VARCHAR(30) NOT NULL DEFAULT '',
  city VARCHAR(30) NOT NULL DEFAULT '',
  status TINYINT NOT NULL DEFAULT 1,          -- 1 正常 / 0 禁用
  create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_province_age (province, age),       -- 联合索引：最左前缀实验
  KEY idx_age (age)                            -- 单列索引：覆盖/回表对照
) ENGINE=InnoDB;

-- ---------- 2. 账户表：事务与死锁实验 ----------
CREATE TABLE accounts_learn (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(50) NOT NULL,
  balance DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
  version INT NOT NULL DEFAULT 0              -- 乐观锁版本号
) ENGINE=InnoDB;

-- ---------- 3. 部门表：递归 CTE 实验 ----------
CREATE TABLE dept (
  id INT PRIMARY KEY,
  parent_id INT NULL,
  name VARCHAR(50) NOT NULL
) ENGINE=InnoDB;

-- ---------- 4. 订单表：分组取 TopN / 窗口函数实验 ----------
CREATE TABLE orders_learn (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  user_id BIGINT NOT NULL,
  amount DECIMAL(10, 2) NOT NULL,
  status VARCHAR(20) NOT NULL,                -- paid / unpaid / refunded
  create_time DATETIME NOT NULL
) ENGINE=InnoDB;

-- =============================================================
-- 造数据
-- =============================================================

-- 200 个用户：用递归 CTE 生成 1..200
INSERT INTO users_learn (username, age, province, city, status)
WITH RECURSIVE seq(n) AS (
  SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 200
)
SELECT
  CONCAT('user_', LPAD(n, 4, '0')),
  18 + (n % 40),
  ELT((n % 5) + 1, '北京市', '上海市', '广东省', '浙江省', '四川省'),
  ELT((n % 5) + 1, '北京市', '上海市', '广州市', '杭州市', '成都市'),
  IF(n % 10 = 0, 0, 1)
FROM seq;

-- 5 个账户
INSERT INTO accounts_learn (name, balance, version) VALUES
  ('A', 1000.00, 0),
  ('B', 1000.00, 0),
  ('C', 1000.00, 0),
  ('D', 1000.00, 0),
  ('E', 1000.00, 0);

-- 部门树：id 1 根 -> 2,3 子 -> 4,5 孙
INSERT INTO dept (id, parent_id, name) VALUES
  (1, NULL, '总部'),
  (2, 1, '研发部'),
  (3, 1, '市场部'),
  (4, 2, '后端组'),
  (5, 2, '前端组');

-- 200 条订单：每个用户 1 单，时间递增
INSERT INTO orders_learn (user_id, amount, status, create_time)
WITH RECURSIVE seq(n) AS (
  SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 200
)
SELECT
  n,
  ROUND(10 + n * 1.5, 2),
  ELT((n % 3) + 1, 'paid', 'unpaid', 'refunded'),
  TIMESTAMP '2025-01-01 00:00:00' + INTERVAL (n * 3) HOUR
FROM seq;

-- 说明：
-- MySQL 递归 CTE 默认最大深度 1000（cte_max_recursion_depth），此处 200 足够。
-- 若版本低于 8.0，可改为存储过程循环插入。

SELECT 'users_learn' AS tbl, COUNT(*) AS cnt FROM users_learn
UNION ALL SELECT 'accounts_learn', COUNT(*) FROM accounts_learn
UNION ALL SELECT 'dept', COUNT(*) FROM dept
UNION ALL SELECT 'orders_learn', COUNT(*) FROM orders_learn;