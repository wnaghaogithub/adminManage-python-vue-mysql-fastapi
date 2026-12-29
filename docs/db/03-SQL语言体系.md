# 第 3 章 SQL 语言体系

## 3.1 语言分类

| 类别 | 全称 | 语句 | 是否可回滚（事务内） |
|---|---|---|---|
| DDL | Data Definition | `CREATE/ALTER/DROP/TRUNCATE/RENAME` | MySQL 中**不可回滚**（隐式提交） |
| DML | Data Manipulation | `INSERT/UPDATE/DELETE` | 可 |
| DQL | Data Query | `SELECT` | 是查询 |
| DCL | Data Control | `GRANT/REVOKE` | 权限操作 |
| TCL | Transaction Control | `BEGIN/COMMIT/ROLLBACK/SAVEPOINT` | — |

## 3.2 逻辑执行顺序（写 SQL 的心法）

```sql
SELECT DISTINCT <列>
FROM <表> JOIN <表> ON <条件>
WHERE <过滤>
GROUP BY <分组>
HAVING <分组后过滤>
ORDER BY <排序>
LIMIT <分页>
```

**实际执行顺序**：
`FROM/JOIN → ON → WHERE → GROUP BY → HAVING → SELECT(投影+别名) → DISTINCT → ORDER BY → LIMIT`

推论：

- `WHERE` 不能用 `SELECT` 里的别名，`ORDER BY` 可以（MySQL 放宽）。
- `WHERE` 过滤行，`HAVING` 过滤分组后的聚合结果。
- 计数不准先想是不是 `JOIN` 造成行膨胀。
- `LEFT JOIN ... WHERE 右表条件` 会退化为内连接，右表条件应写在 `ON` 里。

## 3.3 常用语法速查

### 增删改查

```sql
INSERT INTO users (username, age) VALUES ('张三', 18), ('李四', 20);
INSERT INTO users (username, age) SELECT name, 0 FROM tmp_users; -- 批量迁移
UPDATE users SET age = age + 1 WHERE id = 1;
DELETE FROM users WHERE id = 1;
REPLACE INTO users (id, username) VALUES (1, '张三');               -- 存在则删后插（慎用）
INSERT INTO users (id, username) VALUES (1, '张三')
  ON DUPLICATE KEY UPDATE username = VALUES(username);              -- upsert
```

### JOIN 类型

| 类型 | 结果 |
|---|---|
| `INNER JOIN` | 两表匹配到的行（交集） |
| `LEFT JOIN` | 左表全部 + 右表匹配，无匹配为 NULL |
| `RIGHT JOIN` | 右表全部 |
| `FULL JOIN` | 两边全部（MySQL 用 `UNION` 模拟） |
| `CROSS JOIN` | 笛卡尔积（大坑，注意条件） |
| `SELF JOIN` | 自连接（员工-上级） |

```sql
-- 查没有文章的用户
SELECT u.id, u.username FROM users u
LEFT JOIN articles a ON a.user_id = u.id
WHERE a.id IS NULL;
```

### 子查询与 CTE

```sql
SELECT username FROM users WHERE age > (SELECT AVG(age) FROM users);
SELECT * FROM users u WHERE EXISTS (SELECT 1 FROM orders o WHERE o.user_id = u.id);
WITH top_users AS (
  SELECT user_id, COUNT(*) AS cnt FROM orders GROUP BY user_id
)
SELECT * FROM top_users WHERE cnt > 10;

-- 递归 CTE：树形查询
WITH RECURSIVE tree AS (
  SELECT id, parent_id, name, 0 AS depth FROM dept WHERE parent_id IS NULL
  UNION ALL
  SELECT d.id, d.parent_id, d.name, t.depth + 1
  FROM dept d JOIN tree t ON d.parent_id = t.id
)
SELECT * FROM tree;
```

### 聚合与分组

```sql
SELECT province, COUNT(*) AS user_count, AVG(age) AS avg_age
FROM users
WHERE age > 0
GROUP BY province
HAVING COUNT(*) >= 5
ORDER BY user_count DESC;
```

聚合：`COUNT / SUM / AVG / MAX / MIN / GROUP_CONCAT`。
注意：`COUNT(*)` 统计行数（含 NULL 行），`COUNT(列)` 跳过 NULL；`WHERE` 里不能使用聚合函数。

### 窗口函数（MySQL 8+）

```sql
SELECT id, province, age,
       ROW_NUMBER() OVER (PARTITION BY province ORDER BY age DESC) AS rn,
       RANK()       OVER (PARTITION BY province ORDER BY age DESC) AS rk,
       SUM(age)     OVER (PARTITION BY province) AS province_total,
       LAG(age, 1)  OVER (ORDER BY id) AS prev_age
FROM users;
```

| 函数 | 作用 |
|---|---|
| `ROW_NUMBER` | 组内序号，无并列（1,2,3） |
| `RANK` | 并列跳号（1,1,3） |
| `DENSE_RANK` | 并列不跳号（1,1,2） |
| `LAG/LEAD` | 取前/后一行 |
| `SUM/AVG OVER` | 累计/分组聚合，不折叠行 |
| `FIRST_VALUE/LAST_VALUE` | 窗口首尾 |

**分组取每组 Top N**：

```sql
SELECT * FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY type ORDER BY create_time DESC) AS rn
  FROM articles
) t WHERE rn <= 3;
```

### UNION / UNION ALL

- `UNION` 去重（有排序开销），`UNION ALL` 不去重（更快，优先用）。
- 各分支列数、类型需兼容。

### 分页

```sql
-- 常规分页（深分页会慢）
SELECT * FROM users ORDER BY id LIMIT 20 OFFSET 100000;
-- 键集/游标分页（推荐）
SELECT * FROM users WHERE id < :last_id ORDER BY id DESC LIMIT 20;
```

### 条件表达式

```sql
CASE WHEN age < 18 THEN '未成年'
     WHEN age < 60 THEN '成年'
     ELSE '老年' END AS stage
COALESCE(nickname, username, '匿名')  -- 第一个非 NULL
IFNULL(x, 0)                          -- MySQL 两参数
NULLIF(a, b)                          -- a=b 返回 NULL
```

### DDL

```sql
CREATE TABLE users (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  username VARCHAR(50) NOT NULL UNIQUE,
  age INT NOT NULL DEFAULT 0,
  create_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  update_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
    ON UPDATE CURRENT_TIMESTAMP(3),
  INDEX idx_age (age)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE users ADD COLUMN city VARCHAR(50) DEFAULT '';
ALTER TABLE users ADD INDEX idx_city_age (city, age);
DROP TABLE IF EXISTS users;
TRUNCATE TABLE users; -- 清空并重置自增，DDL 不可回滚，比 DELETE 快
```

## 3.4 NULL 语义

- `NULL = NULL` 结果是 `UNKNOWN`，判断用 `IS NULL / IS NOT NULL`。
- 三值逻辑：`TRUE / FALSE / UNKNOWN`。
- 聚合忽略 NULL；`NOT IN (子查询含 NULL)` 会整条不返回（经典坑），改用 `NOT EXISTS`。
- 唯一索引中的 NULL：MySQL / PostgreSQL 允许多行 NULL（唯一约束对 NULL 不生效）。

## 3.5 视图、存储过程、触发器

- **视图（View）**：虚拟表，封装查询、简化权限；MySQL 视图不能建索引、更新受限。
- **存储过程 / 函数**：封装逻辑、减少网络往返；缺点是难调试、难版本管理、跨库迁移难，互联网业务较少用。
- **触发器（Trigger）**：表上自动执行，逻辑隐蔽易失控；复杂项目避免。
- **事件（Event Scheduler）**：库内定时任务，生产中更常用外部调度器。

> **自检**：`WHERE` 与 `HAVING` 区别？逻辑执行顺序？为什么 `LEFT JOIN ... WHERE 右表条件` 会失效为内连接？窗口函数与 `GROUP BY` 的区别？
>
> 可运行示例见 [`labs/可运行练习.md`](labs/可运行练习.md)。