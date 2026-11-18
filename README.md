# 外部开发协作环境

这是给外部开发团队使用的独立私有仓库。获授权的开发者在自己的电脑上启动网站和测试数据库，使用虚构数据开发功能并提交 PR。

## 首次启动

安装 Git、Python 3.10+（只执行启动工具）、Docker Desktop 的 Linux 容器模式或 Linux Docker Engine，并确认 `docker compose version` 可用。容器运行时为 Python 3.12、Node 24、PostgreSQL 16、MySQL 8.0。首次构建需要下载公开依赖。

```sh
git clone https://github.com/Maiwei-Tech/Maiwei_External_Collab.git
cd Maiwei_External_Collab
python dev.py up
python dev.py verify
```

Linux/macOS 如果没有 `python` 命令，使用 `python3`。Windows PowerShell 可直接执行以上 Python 命令；不要裸跑 `backend/main.py`。

打开 **http://127.0.0.1:18980**。首次启动会先创建两套新数据库，再显式初始化表和模拟数据，最后启动网站。首次 MySQL 初始化和依赖下载可能需要几分钟。

PostgreSQL 的库名是 `portal_collab_test`，保存用户、流程和权限等门户数据。MySQL 的库名是 `business_collab_test`，保存模拟店铺、销量和进货发货记录。两套库都在开发者自己的 Docker 容器内，数据分别存在当前 Compose 项目的 `pg-data` 和 `mysql-data` 卷里。

密码保存在本机 `.local-test/test.env`，此文件由启动工具随机生成，已被 Git 和镜像构建排除。不要把整个文件贴到 PR、聊天或截图里。

| 账号 | 身份 | 本地密码字段 |
|---|---|---|
| `demo_admin` | 管理员，管理演示用户、部门、店铺 | `TEST_ADMIN_PASSWORD` |
| `demo_manager` | 甲组组长，兼演示数字化开发人 | `TEST_USER_PASSWORD` |
| `demo_ops_a` | 甲组运营，只授权店铺 DEMO-A-US | `TEST_USER_PASSWORD` |
| `demo_ops_b` | 乙组运营，只授权店铺 DEMO-B-US | `TEST_USER_PASSWORD` |
| `demo_buyer` | 演示采购 | `TEST_USER_PASSWORD` |

这些是个人本地环境的测试身份。不要用本机密码开设共享测试站点。

## 日常开发

后端源码已只读挂入容器，修改保存后自动重载。后端产生的日志、附件和数据库内容写入本次项目专属 Docker 卷，不会改写源码目录，也不会访问原共享盘。

前端页面需要即时预览时，在宿主机安装 Node 24、pnpm 10，然后打开另一个终端：

```sh
cd pure-admin-thin
pnpm install --frozen-lockfile
pnpm exec vite --host 127.0.0.1 --port 18981
```

打开 **http://127.0.0.1:18981**。此开发服务器把 API 代理到本机 18980。前端依赖或构建有变更时，回到根目录执行 `python dev.py rebuild`，更新 18980 上的构建版本。

```sh
python dev.py status       # 查看本仓库的容器
python dev.py verify       # 实际 HTTP 登录、权限、数据库及外联阻断检查
python dev.py stop         # 停止，保留全部测试数据
python dev.py up           # 再次启动，保留已编辑的测试数据
```

重置会删除**这一份 clone**的测试库、上传文件和日志，恢复初始模拟数据：

```sh
python dev.py reset --confirm-test-data-reset
```

每份 clone 会生成不同的 Compose 项目名和数据卷；默认网页端口相同，同一机器同时运行多份前需调整 `compose.yaml` 的网关端口及对应 CORS/前端代理。不要复制别人的 `.local-test` 目录。

## 可用的模拟业务页面

先用 `demo_admin` 查看各入口，再用 `demo_ops_a` 或 `demo_ops_b` 对比店铺和清仓方案的可见范围。

| 页面 | 可操作的模拟场景 |
|---|---|
| 采购清仓 | 每日库存含超龄和临期 SKU、待填方案、已填方案和待核对项。两位运营各有一条填写任务；管理员能打开模拟批次和库存文件。 |
| 云仓 | 3 个收货箱，覆盖待取货、质检中和待上板。从异常列表可以打开 `DEMO-SKU-001` 的短缺详情。 |
| 运营首页、产品经营、备货和发货进度 | 真实页面查询读取虚构销量、利润、补货快照和周重点。发货列表包含已开售及待开售商品。 |
| 数字化工作台 | 待受理和开发中两条需求。管理员担任演示受理人，组长可作为开发人被分配。 |
| 在线考试和我的账号 | 每位演示成员有一份两题练习卷和一个只用于测试查看流程的虚构账号。 |
| 公司日历 | 初始化当天起有四个虚构运营事件，可切换国家查看。 |

在已有的第一版环境执行 `python dev.py up` 会增补上述样例，保留已有编辑和测试数据。已有清仓库存台账时，只补独立的模拟批次。销量、日历和周重点的日期按首次加载样例当天生成。验收命令 `python dev.py verify` 用于检查这批初始样例和权限。

| 范围 | 已提供 |
|---|---|
| Portal 主库 | ORM 当前模型建表；5 个虚构账号、2 个部门、角色、菜单权限、2 家店铺、个人待办、示例工具 |
| MySQL | 6 个 DEMO SKU。运营首页读取 `sale_all`、`margin` 和模拟汇率；备货和发货入口读取模拟 Listing、库存历史和发货记录。 |
| 初始销量示例 | `collab_demo_sales` 是额外的 84 行独立示例，供查询练习。 |
| 权限验证 | 两个运营的店铺可见范围、个人待办隔离、普通账号不能执行管理员操作 |
| 外部系统 | 不配真实凭据；外联被阻断。尚未提供完整飞书、领星、Amazon、AI 模拟服务 |

上表是当前已准备的场景。其它业务模块可能还需补测试表、附件或外部接口的模拟响应。

开发具体模块时，在 `sandbox/` 下添加该模块的虚构场景数据及验证脚本，记录哪些表、字段和状态已覆盖。不要通过复制生产库、真实 Excel、业务截图或真实账号来填补缺口。保留实际 SQL 所需的字段类型、collation、关联约束；`productList` 使用 `utf8mb4_0900_ai_ci`，`fs_data` 使用 `utf8mb4_general_ci`。

首次初始化只接受空库。已有数据且缺少初始化标记时会拒绝继续；先排查失败原因，确认不需要保留后才重置。不要把初始化代码放进 Web 启动过程。需要新增结构时，随任务提供独立测试迁移和回退说明；本仓库不携带生产历史数据迁移。

## 环境边界

数据库没有宿主机端口映射。后端和数据库只连接 Docker `internal` 网络，网关只开放 `127.0.0.1:18980`。启动前会检查所有数据库目标，Python 连接保护再次拒绝其它数据库和外部网络。Web 不启动全局 Scheduler，也不消费出图/供应链队列。

Python 保护用于防止误连；网络隔离是独立的一层保护。不能把这个本地环境当成运行恶意代码的安全沙箱。禁止挂入宿主机凭据目录、生产共享盘、Docker socket，禁止加入生产网络或配置生产密钥。

人物默认值和历史操作说明已清理，涉及特定人员/业务身份的规则在协作副本中使用演示值，需为任务配置对应测试身份。内部回收变更时只回收任务的业务改动，不回带这些演示值。

## 提交与回收

从协作仓库创建功能分支，提交 PR，写清功能、模拟场景、验证结果和未覆盖范围。内部人员审核后，把相对协作基线的业务改动应用到内部仓库，继续原有合并与上线流程。

`sandbox/`、`dev.py`、测试配置和本地 Compose 不用于生产部署。不要合并两个仓库的完整历史，不要向外部仓库同步原仓库配置、历史提交或内部文档。每次内部源码向外更新都需要重新清理和扫描。

仓库已准备 `.github/workflows/checks.yml`，但初始 GitHub Actions 保持关闭。管理员确认组织共享 Secrets 没有授权给本仓库，并核对工作流和 runner 范围后再启用；只使用 GitHub 托管 runner，不连接内部自托管 runner。当前验收通过本机 Linux 容器执行。

## 常见问题

- Docker 不可用：先启动 Docker Desktop 并切换 Linux containers；确认 CLI 能连接当前本机 daemon。
- 端口被占用：先确认占用者，不停止未知容器。选择其它本机端口，并一起更新前端代理和 CORS。
- 登录失败：核对 `.local-test/test.env` 中对应字段。手工改密码文件不会更新已初始化数据库；已有账号应通过页面改密，或明确重置测试数据。
- 依赖修改：Python 依赖来源为 `requirements.txt`，本次 Linux 验证版本锁在 `requirements-linux-py312.lock`；新增/升级依赖时在独立 Linux 环境更新并验证锁文件。前端沿用 `pnpm-lock.yaml`。随后 `python dev.py rebuild`，不要改本机其它项目的解释器环境。
- 模块报缺表/外部服务不可用：对照上面的覆盖表，为该模块补测试结构/模拟适配器；不要解除网络限制连接真实业务。
