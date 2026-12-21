# Aeris Health 项目说明（TaskA / TaskB / TaskC / Full-Stack App - Variant PDP）

本仓库包含四个交付项：TaskA、TaskB 已按规格实现并通过测试；TaskC 按评审题要求交付
Markdown 答案（`C/README.md`）、文档契约测试及 C1–C6 可执行参考实现；`app/` 已实现
FastAPI 后端与 React/TypeScript 前端的 Variant PDP，服务启动、测试命令见第 4、5 节。

---

## 1. 目录结构

```
.
├── README.md                  # 本文件：部署步骤、命令、假设、架构、局限
├── requirements.txt           # 仓库级依赖说明（A/B/C 仅标准库；app 依赖见 app/requirements.txt）
├── run_tests.py               # 仓库级测试入口，一次性运行全部模块测试
├── .gitignore
├── .env.example               # 环境变量样例（仅占位，不含真实密钥）
│
├── A/                         # TaskA - Inventory Reservation Ledger（已实现）
│   ├── README.md              # 规则、测试覆盖、复杂度分析、假设与局限
│   ├── run_ledger.py          # 可执行启动器（标准输入）
│   ├── src/
│   │   ├── ledger.py          # 台账状态机：命令规则、幂等、开放预留
│   │   └── cli.py             # 标准输入 / 标准输出命令行入口
│   └── tests/
│       ├── test_ledger.py     # 状态机场景测试（正向/边界/异常/幂等）
│       ├── test_replay.py     # 成功、业务拒绝及 malformed 命令的重放测试
│       ├── test_validation.py # 输入约束与库存状态不变量
│       ├── test_cli.py        # 端到端、文件结构及 20 万命令测试
│       └── fixtures/example.txt# 题目示例输入
│
├── B/                         # TaskB - Fulfilment Split Optimiser（已实现）
│   ├── README.md              # 状态表示、字典序回溯、复杂度与测试说明
│   ├── run_optimiser.py       # 可执行启动器（标准输入）
│   ├── src/
│   │   ├── fulfilment.py      # 最小仓库数、滑动窗口 DP、字典序回溯
│   │   └── fulfilment_cli.py  # 输入解析与输出格式化
│   └── tests/
│       ├── fixtures/example.txt
│       ├── test_fulfilment.py
│       ├── test_fulfilment_bruteforce.py
│       └── test_fulfilment_cli.py
│
├── C/                         # TaskC - Xero Integration Review（评审答案 + 可执行参考实现）
│   ├── README.md              # C1–C6 答案、前提假设、测试设计、官方文档引用
│   ├── requirements.txt       # 无第三方依赖说明
│   ├── src/xero_sync/         # SDK 中立参考实现：连接/诊断/同步/重试/幂等/安全
│   └── tests/
│       ├── support.py         # 确定性 Fake Xero 传输与 FakeTokenProvider
│       ├── test_answer.py     # 答案契约测试：章节/要点/官方引用/无占位与密钥
│       ├── test_connection.py # C1/C2 可执行测试
│       ├── test_sync.py       # C3 可执行测试
│       ├── test_retry.py      # C4 可执行测试
│       ├── test_outbox.py     # C5 可执行测试
│       └── test_security.py   # C6 可执行测试
│
└── app/                       # Full-Stack App - Variant PDP
    ├── README.md              # API 契约、运行命令、架构与已知限制
    ├── requirements.txt       # FastAPI / uvicorn / httpx
    ├── run.py                 # uvicorn 启动入口
    ├── src/pdp/
    │   ├── errors.py          # 稳定错误码与 JSON 错误信封
    │   ├── models.py          # 领域模型与入参校验
    │   ├── catalog.py         # 种子商品与 SKU
    │   ├── service.py         # 库存/购物车/幂等（线程安全）
    │   └── web.py             # FastAPI 路由、错误映射、CORS
    ├── tests/
    │   ├── test_service.py    # 业务规则、幂等、清空购物车、库存竞争
    │   └── test_web.py        # TestClient API 测试（含 DELETE /api/cart）
    └── frontend/              # React + TypeScript + Vite
        ├── src/api.ts         # 唯一感知 HTTP 的模块
        ├── src/analytics.ts   # 类型安全的埋点事件发射器
        ├── src/domain.ts      # 纯 SKU 解析与数量钳制
        ├── src/components/    # 展示组件
        ├── src/App.tsx        # 状态编排
        └── src/__tests__/     # Node test runner + Testing Library 测试
```

> 命名说明：`app/` 为部署目录，其内部 Python 包名为 `pdp`，避免与目录名 `app` 产生导入冲突。

---

## 2. 前提假设

- **运行环境**：Python 3.11 及以上（A/B/C 只需 3.10+），Node 18+ 仅用于 `app/frontend`；命令行 `python3` 与 `npm` 可用。
- **依赖策略**：A/B/C 仅使用 Python 标准库；`app` 后端使用 FastAPI/uvicorn/httpx，前端使用 React/TypeScript/Vite，测试使用 Node 内置 test runner + tsx + jsdom + Testing Library，依赖分别在 `app/requirements.txt` 与 `app/frontend/package.json` 登记。
- **业务实现状态**：TaskA 已完成确定性命令处理、严格校验与幂等重放；TaskB 已完成最小仓库数判定、滑动窗口费用 DP 和字典序回溯；TaskC 交付 Markdown 评审答案及 SDK 中立参考实现；`app` 已实现 FastAPI 后端与 React/TS 前端（内存存储、种子数据、幂等与防超卖）。
- **配置方式**：应用仅从环境变量读取 `HOST` / `PORT`，由 shell 直接注入（样例见 `.env.example`）。
- **数据合规**：仓库内不存放任何密钥、令牌、真实客户数据；样例中的商品、价格、库存均为虚构占位。

---

## 3. 架构说明

### 3.1 模块划分

- **A / B / C**：三个相互独立的任务模块，各自包含 `src`（源码）与 `tests`（测试），模块间不互相依赖，便于单独交付与替换。
- **app（Variant PDP）**：分层结构，依赖方向自上而下，下层不感知上层：

  | 层 | 职责 | 对应文件 |
  |---|---|---|
  | web 接入层 | FastAPI 路由、请求解析、异常 → HTTP 状态码与 JSON 错误体 | `src/pdp/web.py` |
  | service 业务层 | 库存校验、购物车、幂等、并发锁 | `src/pdp/service.py` |
  | models/catalog 层 | 数据结构、入参校验、种子商品与 SKU | `src/pdp/models.py`, `src/pdp/catalog.py` |
  | frontend | API 客户端（唯一感知 HTTP）、纯领域解析、展示组件、状态编排与类型安全埋点 | `app/frontend/src/`（`analytics.ts` 为 `view_item` / `select_item` / `add_to_cart` 事件入口） |

### 3.2 统一约定

- **异常与结果**：TaskA 使用 `CommandResult` 返回 `OK / REJECTED / DUPLICATE`，文件级输入错误使用 `InputFormatError`；TaskB 使用 `FulfilmentResult` 返回最优分配，输入错误使用 `InputFormatError` / `ProblemValidationError`；TaskC 的 `test_answer.py` 校验评审答案是否满足题目硬性要求，其余测试针对 `C/src/xero_sync/` 参考实现；app 使用带 HTTP 状态码的业务异常。
- **入参校验**：在进入业务逻辑前完成类型与取值校验；校验失败不产生库存或订单的半写状态。
- **失败行为**：可预期失败走业务异常并返回结构化错误；A/B/C 的未捕获异常直接向上抛出，不做静默兜底。app 的 `web.py` 额外捕获未预期异常，返回通用 `500 E_INTERNAL` 消息，内部异常文本只写服务端日志，不返回给客户端。
- **可测试性**：service 层不依赖 HTTP，可直接单测；web 层通过 FastAPI `TestClient` 校验状态码与错误信封；前端领域逻辑为纯函数，组件通过 Node test runner + Testing Library 验证行为。

---

## 4. 部署步骤

1. 确认版本：`python3 --version`（要求 3.11+ 以运行 app），`node --version`（18+）。
2. 进入仓库根目录：`cd "Aeris Health"`。**以下命令均假设当前目录为仓库根目录**；若已在
   `app/frontend` 中，先执行 `cd ../..`（`app/requirements.txt` 相对该目录不存在）。
3. 创建并激活虚拟环境（macOS Homebrew Python 等受 PEP 668 保护的系统解释器不允许全局
   `pip install`；不要使用 `--break-system-packages`）：
   `python3 -m venv .venv && source .venv/bin/activate`（Windows 为 `.venv\Scripts\activate`）。
   `.venv/` 已在 `.gitignore` 中。新开终端后需重新执行 `source .venv/bin/activate`。
4. 安装后端依赖：`python -m pip install -r app/requirements.txt`。
5. 安装前端依赖：`cd app/frontend && npm install && cd ../..`。
6. 运行 Python 全量测试：`python run_tests.py`；运行前端测试：`cd app/frontend && npm test`。
7. 启动 API：`python app/run.py`（127.0.0.1:8000）。
8. 另开终端（同样先进入仓库根目录并激活 venv）启动 UI：`cd app/frontend && npm run dev`（127.0.0.1:5173）。
9. 详细 API 契约、状态码与示例见 `app/README.md`。A/B/C 模块仅用标准库，不激活 venv 也可运行其测试。

---

## 5. 执行命令

### 5.1 自动化测试

在**仓库根目录**执行（先 `source .venv/bin/activate`；激活后 `python3` 即指向 venv 内的解释器，
A/B/C 模块本身不依赖第三方包，未激活时也可单独运行）：

```bash
# 运行全部模块测试（A / B / C / app）
python3 run_tests.py

# 仅运行 TaskA（含边界、异常、重放、端到端与规模测试）
python3 -m unittest A.tests.test_ledger A.tests.test_replay A.tests.test_validation A.tests.test_cli -v
# 仅运行 TaskB（含小规模穷举对照与大数量测试）
python3 -m unittest B.tests.test_fulfilment B.tests.test_fulfilment_bruteforce B.tests.test_fulfilment_cli -v
# 仅运行 TaskC（答案契约 + C1–C6 可执行测试）
python3 -m unittest discover -s C/tests -t . -v

# app 模块：业务层 / HTTP 层
python3 -m unittest app.tests.test_service app.tests.test_web -v

# 前端（在 app/frontend 目录执行）
cd app/frontend && npm test
cd app/frontend && npm run build
```

### 5.2 执行 Task A

```bash
python3 A/run_ledger.py < A/tests/fixtures/example.txt
```

### 5.3 执行 Task B

```bash
python3 B/run_optimiser.py < B/tests/fixtures/example.txt
```

### 5.4 查看 Task C 评审答案

Task C 为 Markdown 交付，直接阅读：

```bash
sed -n '1,260p' C/README.md
```

答案包含 C1–C6、前提假设、场景测试用例设计及 Xero 官方文档引用。

### 5.5 启动应用（app / Variant PDP）

```bash
# 默认监听 127.0.0.1:8000
python3 app/run.py

# 通过环境变量指定地址与端口
HOST=127.0.0.1 PORT=8000 python3 app/run.py
```

前端开发服务器另开终端启动：`cd app/frontend && npm run dev`（127.0.0.1:5173）。

API 摘要（完整契约与示例见 `app/README.md`）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/products/{id}` | 商品、选项维度与当前库存的 SKU |
| POST | `/api/cart/items` | 加购；需 `Idempotency-Key`，服务端校验库存 |
| GET | `/api/cart` | 当前购物车与总件数 |
| DELETE | `/api/cart` | 清空购物车并归还已预留库存 |
| GET | `/healthz` | 健康检查 |

---

## 6. 依赖清单

### A / B / C

仅 Python 标准库（`unittest`、`json`、`dataclasses`、`urllib`、`pathlib`、`http.server` 等）。

### app 后端（`app/requirements.txt`）

| 依赖 | 用途 |
|---|---|
| `fastapi>=0.110,<1` | HTTP 路由、请求校验、OpenAPI |
| `uvicorn[standard]>=0.27,<1` | ASGI 服务器 |
| `httpx>=0.27,<1` | `TestClient` 测试客户端 |

### app 前端（`app/frontend/package.json`）

运行时：`react`、`react-dom`。开发/测试：`typescript`、`vite`、`@vitejs/plugin-react`、
`tsx`、`jsdom`、`@testing-library/react`、`@testing-library/user-event`、
`@types/node`、`@types/jsdom`、`@types/react`、`@types/react-dom`。

---

## 7. 已知局限

- **Task C 范围**：Task C 评审答案以 `C/README.md` 交付；`C/src/xero_sync/` 是 SDK 中立的参考实现，通过本地 Fake Xero 传输执行，不连接真实租户。测试覆盖文档契约与 C1–C6 的可观察行为，但不代表对真实 Xero 租户的联调验证。
- **app 内存存储**：库存、购物车与幂等历史都在进程内存，重启即丢失；多进程部署需改用数据库条件更新（方案见 `app/README.md`）。
- **无鉴权与限流**：app 未接入身份认证、权限校验与限流，且题目明确不在范围内。
- **配置加载**：尚未实现 `.env` 文件读取，环境变量需由运行环境注入。
- **可观测性**：app 只有结构化错误体与服务端日志，未接入链路追踪与指标。
- **静态检查**：前端已启用 `tsc --noEmit` 严格类型检查；Python 侧未接入 `mypy` / `ruff`。

---

## 8. 安全与数据约束

- 仓库内**禁止**提交密钥、令牌、证书、数据库连接串；敏感配置仅通过环境变量或本地 `.env`（已忽略）注入。
- **禁止**写入真实客户数据、真实订单 / 库存等生产信息；测试一律使用虚构样例。
- 后续新增第三方依赖时，需在本文件「依赖清单」中显式登记，避免隐式引入未审计组件。
