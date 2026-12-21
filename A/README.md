# Task A — Inventory Reservation Ledger

确定性的单 SKU 库存预留命令处理器，跟踪 `on_hand`、`reserved`、各订单预留量和已处理事件 ID。仅使用 Python 标准库。

## 运行

要求 Python 3.10+，在仓库根目录执行：

```bash
# 使用题目示例
python3 A/run_ledger.py < A/tests/fixtures/example.txt

# 启动器也已添加执行权限，可直接运行
./A/run_ledger.py < A/tests/fixtures/example.txt

# Task A 全部测试
python3 -m unittest A.tests.test_ledger A.tests.test_replay A.tests.test_validation A.tests.test_cli -v

# 仓库全量回归
python3 run_tests.py
```

程序从标准输入读取，从标准输出打印结果。示例输出为：

```text
OK 10 4
REJECTED 10 4
OK 8 2
OK 8 0
OK 11 0
DUPLICATE 11 0
OPEN 0
```

## 业务规则

| 命令 | 成功条件 | 状态变化 |
|---|---|---|
| `RESERVE event_id order_id qty` | `qty <= on_hand - reserved` | 增加该订单预留和总预留，不减少在手库存 |
| `RELEASE event_id order_id qty` | `qty <= 该订单当前预留` | 减少该订单预留和总预留，不减少在手库存 |
| `SHIP event_id order_id qty` | `qty <= 该订单当前预留` | 同时减少在手库存、该订单预留和总预留 |
| `RESTOCK event_id qty` | 命令格式合法 | 增加在手库存 |

- 超出可用库存或订单预留量时整单拒绝，不允许部分执行。
- 业务拒绝也记录 `event_id`；之后重放返回 `DUPLICATE`。
- 同一 `event_id` 即使更换命令类型、订单或数量，也返回 `DUPLICATE`。
- 重放不改变库存、订单明细或已处理事件集合。
- 订单预留变为 0 后不再出现在开放预留中。

## 输入校验与失败行为

- `S` 范围为 `0..10^12`，`N` 范围为 `1..200000`。
- `qty` 必须是 ASCII 十进制正整数，范围为 `1..10^12`；不接受正负号、小数或 Unicode 数字。
- `event_id` 和 `order_id` 必须是非空、无空白的可见 ASCII token。
- 命令动词和参数个数必须严格匹配。
- 单条 malformed 命令输出 `REJECTED on_hand reserved`，库存、订单和事件记录均不变，后续命令继续执行。
- 格式校验先于幂等检查，因此 malformed 命令不消耗其 `event_id`。
- 首行非法、输入为空、命令数与 `N` 不一致属于文件级错误：向 `stderr` 报告并以状态码 2 退出，不输出部分处理结果。

## 输出格式

每条命令输出：

```text
STATUS on_hand reserved
```

其中 `STATUS` 为 `OK`、`REJECTED` 或 `DUPLICATE`。

全部命令结束后输出：

```text
OPEN <开放预留订单数>
<order_id> <qty>
<order_id> <qty>
...
```

明细按 `order_id` 的 ASCII 字典序排列，只包含预留量大于 0 的订单。

> 题目示例仅展示无开放预留时的 `OPEN 0`，未明确非空明细格式。本实现采用“OPEN 计数行 + 后续订单明细行”的约定；如果后续评测给出另一种明确格式，只需调整 `src/cli.py` 的输出部分。

## 测试覆盖

当前 Task A 共 66 个测试，覆盖：

- **正向**：示例轨迹、同订单累计预留、多订单预留、部分及全部释放/发货、补货、完整混合生命周期。
- **跨订单隔离**：对某订单释放或超量发货被拒时，不影响其他订单预留及总预留。
- **边界**：零初始库存、恰好用尽可用库存、最小/最大数量、累计大数、订单预留归零、预留被拒后不产生部分预留或空订单条目。
- **业务异常**：库存不足、释放/发货超量、未知订单，并验证无部分状态变化。
- **格式异常**：未知动词、大小写错误动词、参数数量错误、非法数字（含全角及阿拉伯-印度数字）、非 ASCII ID、非法首行、命令数不匹配。
- **幂等重放**：四类成功命令重放、业务拒绝后重放（含未知订单）、补货后不得重试、跨命令/订单/数量重放、多次重复重放。
- **状态不变量**：`reserved >= 0`、`available = on_hand - reserved`、总预留等于订单预留之和。
- **端到端**：通过真实子进程执行启动器，比对 stdout、stderr 和退出码；覆盖 CRLF、命令数不一致、多余尾部空行。
- **规模**：完整处理 200,000 条唯一补货命令。

## 复杂度分析

设命令数为 \(N\)，出现过非零预留的订单数为 \(K\)：

- 每条命令的解析、哈希查重和库存更新平均为 \(O(1)\)。
- 最终开放预留排序为 \(O(K\log K)\)。
- 总时间复杂度为 **\(O(N+K\log K)\)**。
- 已处理事件集合使用 \(O(N)\) 空间，订单表使用 \(O(K)\) 空间；CLI 一次性保存输入与输出行，额外使用 \(O(N)\) 空间。
- 总空间复杂度为 **\(O(N+K)\)**。
- Python 整数为任意精度，多次补货后的累计库存超过 `10^12` 仍可正确计算。

## 已知局限

- 仅处理单 SKU、单进程输入，不包含数据库持久化、并发控制或崩溃恢复。
- CLI 一次性读取输入并组装输出；适合题目给定的 20 万命令上限，不面向无界流式输入。
- 非空开放预留的输出格式是基于示例作出的明确假设。
