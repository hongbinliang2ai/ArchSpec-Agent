# TraceDesk 后端故障排查

输入一条告警，查看哪些 Agent 参与排查、取回了哪些证据，以及为什么建议先检查某个模块。你可以导入日志、HTTP 指标和发布记录组成的证据包，也可以从内置告警开始。演示模式使用本地的规则模型模拟工具调用，MCP、LangGraph 和 SQLite 均实际运行。

## 跑一次排查

需要 Python 3.12 或更新版本，以及 uv。第一次安装依赖时需要联网。

```bash
uv sync --locked
uv run tracedesk
```

打开 [本地工作台](http://127.0.0.1:8097/)，选择「结算接口 5xx 告警」，点击「开始排查」。时间线会显示 10:05 发布、10:08 错误率上升和同版本日志异常。录入人工复核备注，点击「确认并记住这次故障」，再运行「结算接口再次告警」。此时能看到历史案例，但本轮应优先排查上游依赖。刷新页面可以打开当前调查的最近结果。

使用「结算接口监控缺失」检查证据不足时的行为。输入「只查日志」可以查看单路分流。表里的工况和数据都是演示材料。

## 采集并重放一次本机故障

启动工作台后，在另一个终端执行：

```bash
uv run python scripts/capture_local_incident.py > local-incident.json
```

脚本启动只监听本机的结算接口，在启用故障版本前后各发出 12 次真实 HTTP 请求，采集状态码、错误日志和版本切换事件。回到工作台，用「导入证据包」选择文件，然后点击「开始排查」。结果会标出支持判断的证据编号和原始记录编号。使用「导出本轮证据包」保存可重放的输入。

你也可以把已有观测数据转成相同 JSON 结构，通过界面或 `POST /api/snapshots` 导入。每包包含一个服务、一段最长两小时的观察窗、一个告警时间，以及 `logs`、`samples` 和 `releases`。时间需要含时区。字段字典和示例可从采集输出查看，接口说明也可参考 [本机 API](http://127.0.0.1:8097/docs)。

证据包按规范化后的 SHA-256 固定，同一工作区重复导入等价的包会复用同一个编号。三路 MCP 工具从数据库按工作区和编号读取。发布记录中空数组代表已查询且无发布，null 代表该来源缺失。错误率用两段各自的错误数除以请求数，任一段不足 10 次则缺少可用趋势。达到 5 个百分点后，再检查日志与指标的时间差、版本是否吻合及是否先发布后异常。

## 看代码

| 代码 | 职责 |
|---|---|
| [flow.py](src/tracedesk/flow.py) | 调度 Agent 输出角色名单。LangGraph 并行运行选中的专业 Agent，再汇总。 |
| [roles.py](src/tracedesk/roles.py)、[tools.py](src/tracedesk/tools.py) | 为每个角色分配工具。后端绑定告警编号，校验返回证据的来源。 |
| [mcp_server.py](src/tracedesk/mcp_server.py)、[snapshots.py](src/tracedesk/snapshots.py) | MCP 子进程读取经范围校验的证据包，并返回可追溯的观测结果。 |
| [diagnosis.py](src/tracedesk/diagnosis.py) | 根据时间、版本和信号规则输出优先排查方向，带上证据编号。 |
| [memory.py](src/tracedesk/memory.py) | 通过浏览器工作区、服务和告警类型查找人工确认的历史案例。 |
| [api.py](src/tracedesk/api.py) | FastAPI 接口、工具发现、SQLite 检查点与历史确认入口。 |

工作流用 LangGraph 的 SQLite 检查点保存单次调查状态。人工确认案例单独入库，供其他调查参考。排查判断只用本次工具证据。子 Agent 使用 LangChain 的 `create_agent` 与各自的工具白名单。各角色对应独立上下文，共用同一模型接口。

部分角色配置及工具筛选思想和代码改编自 [DeerFlow 固定版本](https://github.com/bytedance/deer-flow/commit/46648fb7829ed7762ab96578466d16b594bac959)。保留上游 [MIT 许可](LICENSE) 和 [改造说明](upstream/README.md)。

## 复跑评测

```bash
uv run pytest -q
uv run python scripts/evaluate_snapshots.py
```

同一组 20 个标注合成告警中，基线使用「告警前 15 分钟有发布就优先怀疑发布」，否则提示证据不足。三路方案通过导入 API、真实 MCP stdio 调用及 LangGraph，核对日志、指标和发布。报告列出每条告警的人工预期、两种输出、证据编号和快照摘要。

| 指标 | 仅看近期发布 | 三路证据关联 |
|---|---:|---:|
| 排查方向与标注一致 | 8 / 20 | 20 / 20 |
| 非发布回归案例误指向发布 | 7 / 14 | 0 / 14 |

这些是固定合成用例的回放结果，路由用演示模型。覆盖发布回归、上游超时、跨日、版本冲突、发布晚于告警和采样不足。生产环境结论需要独立样本。

## 切换到 DeepSeek

设置 `TRACEDESK_MODEL=deepseek`，并在本项目运行环境中设置 `TRACEDESK_DEEPSEEK_API_KEY`，然后重新运行 `uv run tracedesk`。模型默认用 `deepseek-flash`，可通过 `TRACEDESK_DEEPSEEK_MODEL` 修改。该模式用服务商执行排查问题和工具结果的推理，按其标准计费。

工作台监听本机地址，运行记录保存在当前目录下的 `data/`。通过 `TRACEDESK_PORT` 可以更改本机端口。
