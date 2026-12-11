# 栈讯 · AI coding 项目的技术选型与架构评审

小团队在 AI coding（AI 辅助编程）项目动工前，可以用栈讯比较技术路线。提交目标、预算、团队能力和工期后，工作台根据这些约束生成带资料引用的方案。免费咨询提供通用建议，付费流程由管理员审核后交付。客户可以补充需求、查看进度并联系管理员。

Zhanxun helps teams plan AI coding projects. It compares technology choices against budget, staffing and schedule constraints, then produces an architecture proposal with references.

## 架构与数据流

```mermaid
flowchart LR
    Client[客户与管理员] --> UI[Vue 工作台]
    UI --> API[FastAPI]
    API --> DB[(SQLite)]
    DB <--> Worker[咨询 Worker]
    Worker --> Engine[四阶段咨询引擎]
    Engine --> Model[MiMo 或演示模式]
    Collector[资料采集进程] --> DB
    GitHub[GitHub 仓库资料] --> Collector
```

| 模块 | 职责 | 入口 |
| --- | --- | --- |
| Vue 3 + Vite | 客户下单、进度与报告，管理员审核、客服及知识库 | [客户工作台](frontend/src/App.vue)、[管理员工作台](frontend/src/BossWorkspace.vue) |
| FastAPI + SQLite | 身份与会话、订单归属、日额度、任务队列、版本与交付记录 | [API](backend/app/main.py)、[数据库](backend/app/db.py) |
| Worker 与咨询引擎 | 领取任务、续约、读取资料、调用模型并保存阶段结果 | [Worker](backend/app/worker.py)、[协议适配](backend/app/b_adapter.py)、[阶段校验](backend/app/b_engine/workflow.py) |
| 资料采集与检索 | 按主题采集 GitHub 仓库的提交快照及依赖清单，按可见范围检索案例摘要和技术资料 | [采集器](backend/app/collector.py)、[知识库](backend/app/library.py) |

## 所用模型与 Skills

默认模型模式为 `mimo`。四种角色共享小米 MiMo 的模型配置，代码内的默认模型 ID 为 `mimo-v2.6-flash`。调用使用 Chat Completions 接口，Worker 从环境变量 `MIMO_API_KEY` 读取密钥。部署者可用 `MIMO_MODEL` 和 `MIMO_ENDPOINT` 覆盖模型 ID 和完整接口地址。模型可用性取决于部署时的服务与账户权限。[模型适配器](backend/app/b_engine/studio.py)

`MODEL_MODE=demo` 使用内置场景生成结果，可在无模型密钥时体验订单流转。资料采集和免费额度校时仍可能访问网络。

| 工作流角色 | 职责 |
| --- | --- |
| 需求顾问 | 整理需求和约束，信息不足时组织追问。 |
| 技术研究员 | 结合允许使用的资料快照比较候选技术，记录引用编号。 |
| 方案架构师 | 基于研究结果和预算、团队能力、工期等约束形成方案。 |
| 方案审核员 | 检查方案、引用与关键约束，指出需返工的阶段。 |

这四种能力由 Python 中的角色提示、结构化交接与校验规则实现。项目包未包含可独立安装的 `SKILL.md`。前端另使用标注为 `taste-skill` 的动效资源，源码中保留了它们随附的 MIT 许可。[前端动效](frontend/src/taste/assets/motion/motion.js) · [资源许可](frontend/src/taste/LICENSE)

## 设计思路

- **把下单和推理分开。** API 写入订单和排队任务后即可返回。独立 Worker 用租约和心跳记录进度，按订单版本提交结果，避免旧任务覆盖客户补充需求后生成的方案。
- **把资料出处带入报告。** 上游阶段传递结构化工作单，下游阶段核对引用编号。模型返回无法匹配的引用时，工作流要求修正，并记录仍未通过校验的失败。
- **按订单类型安排人工审核。** 免费结果自动交付，付费报告由管理员验收，可退回指定阶段。知识库区分客户私有案例与共享摘要，共享摘要要求客户授权、管理员审核并通过标识信息检查。

## 本机运行

准备 Python 3.11 或更新版本、Node.js 24 和 pnpm。以下命令适用于 Windows PowerShell，从仓库根目录执行。

```powershell
Push-Location frontend
pnpm install --frozen-lockfile
pnpm run build
Pop-Location

py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
$env:MODEL_MODE = 'demo'
$env:ZHANXUN_BOSS_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host '设置首次管理员密码（8 至 128 字符）' -AsSecureString)).Password
.\.venv\Scripts\python.exe portable_start.py
```

启动器在本地启动 API、Worker 与资料采集器，并打开浏览器。默认地址是 `http://127.0.0.1:8000`。如该端口被占用，以终端显示的地址为准。第一次启动使用上述口令创建管理员账号 `boss`，客户可在网页上自行注册。运行数据写入被 Git 忽略的 `data/` 目录。

如需实际调用模型，先退出正在运行的服务，在同一终端把 `MODEL_MODE` 设为 `mimo`，再设置密钥并重新运行启动器。

```powershell
$env:MODEL_MODE = 'mimo'
$env:MIMO_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host '输入 MiMo API Key' -AsSecureString)).Password
.\.venv\Scripts\python.exe portable_start.py
```

## 测试与边界

- [后端测试](backend/tests) 涵盖额度、客户与管理员权限、客服、模型重试、工作流校验、资料共享撤回和备用 Worker。安装 `pytest` 后，可在 `backend/` 下执行 `..\.venv\Scripts\python.exe -m pytest`。
- 结算页默认演示一笔 3 元订单，点击「确认演示订单」可继续体验。自行部署时可以在构建前设置 `VITE_COLLECTION_QR_URL` 指向自己的收款码图片。系统记录用户确认，不接收支付渠道的到账回调。
- 免费额度按北京时间自然日计算。外部授时不可用且缓存过期时，免费下单可能暂不可用；GitHub 采集也受网络连接和接口配额影响。

