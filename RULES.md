# castpermit 字段与裁决规则说明

合成园区通知成员记录校验。纯 Python 3.12 标准库，单前台进程同步处理内存数据；
无网络、并行、子进程、后台任务、临时文件与系统权限变更。

## 输入字段

### 区域 zones（≤7，单根无环树）
| 字段 | 含义 |
|---|---|
| `id` | 区域标识 |
| `parent` | 父区 id，根为 `None` |

### 通知类别 categories
`{名称: {"delegable": bool}}`。`delegable=False` 的类别不可下传：
父区对该类别的授予在下游区域无效（仅本区有效）。

### 事件 events（≤24）
公共字段：`type`、`slot`（生效时隙）、`recorded`（录入的快照版本）。

| type | 额外字段 | 语义 |
|---|---|---|
| `issue` | `auth_id`, `batch`, `member`, `category`, `zone`, `effect`(`allow`/`deny`), `final`(仅 deny，默认 False), `valid_until`(含端点，`None` 不过期) | 签发授权记录 |
| `revoke` | `batch` | 撤权，**只撤指定签发批次**中已存在的记录 |
| `expire` | `auth_id` | 提前作废指定记录 |

`member`/`category` 中 `"*"` 为通配。

### 申请 applications（≤8）
`app_id`, `member`, `category`, `zone`, `slot`。

## 时隙与快照语义

- **时隙内顺序**：先过期（`valid_until < slot` 的自然过期与 `expire` 事件）与撤权，
  再签发，最后处理申请。同时隙的 `revoke` 只撤更早签发的记录，同槽后续签发不受影响。
- **快照版本**：仅 `recorded <= version` 的事件可见。晚到补录（`recorded` 大、`slot` 小）
  只影响新快照；历史版本重放保留当时可见的事件，结果字节级不变。

## 裁决规则（对申请 member/category/zone/slot，按序判定）

1. **final-deny**：祖先路径（含本区）上匹配的不可委托拒绝（`final=True`）绝对优先，
   任何例外（包括本区更具体的许可）都不能打破 → 拒绝。
2. **deny**：匹配的普通拒绝沿祖先路径继承。仅当**同一区域**存在严格更具体
   （匹配域为其真子集）且有效的许可例外时才被打破；下层区域的许可不能打破上层拒绝。
   存在未被打破的拒绝 → 拒绝。
3. **allow**：存在有效许可 → 允许。有效许可 = 本区许可，或祖先区且类别可下传的许可。
4. **default-deny**：无任何匹配记录 → 默认拒绝。

**证据选择**：多条候选取离申请区最近（最深）者，并列取 `auth_id` 最小者。

## 输出字段

每个申请（`decisions`）：
`decision`(`allow`/`deny`)、`slot`（有效时隙）、`batch`（使用的批准批次，拒绝为 `None`）、
`evidence`（证据路径：`rule`、`auth_id`、`batch`、`zone_path` = 从决定记录所在区到申请区的继承路径）。

区间（`intervals`）：同一成员、类别、区域，决策相同且证据完全相同的相邻时隙合并为
`[start, end]`，附 `slots`、`app_ids`、`batch`、`evidence`。

`canonical_json(run(...))`：键排序、紧凑分隔的规范字节串；
申请输入顺序变化时输出逐字节一致。

## 文件

- `castpermit.py` — 实现（`run` / `evaluate_application` / `canonical_json`）
- `fixtures.py` — 内存 fixture（主场景 5 区/9 事件/8 申请；补录场景 2 区/3 事件/3 申请）
- `test_castpermit.py` — 可直接运行的 unittest：`python -m unittest test_castpermit -v`
- `example.py` — 示例：`python example.py`
