# TraceDesk 后端故障排查

输入一条告警，查看哪些 Agent 参与排查、取回了哪些证据，以及为什么建议先检查某个模块。项目自带 4 个合成告警。演示模式使用本地的规则模型模拟工具调用，MCP、LangGraph 和 SQLite 均实际运行。

## 跑一次排查

需要 Python 3.12 或更新版本，以及 uv。第一次安装依赖时需要联网。

```bash
uv sync --locked
uv run tracedesk
```

打开 [本地工作台](http://127.0.0.1:8097/)，选择「结算接口 5xx 告警」，点击「开始排查」。时间线会显示 10:05 发布、10:08 错误率上升和同版本日志异常。录入人工复核备注，点击「确认并记住这次故障」，再运行「结算接口再次告警」。此时能看到历史案例，但本轮应优先排查上游依赖。刷新页面可以打开当前调查的最近结果。

使用「结算接口监控缺失」检查证据不足时的行为。输入「只查日志」可以查看单路分流。表里的工况和数据都是演示材料。

## 看代码

| 代码 | 职责 |
|---|---|
| [flow.py](src/tracedesk/flow.py) | 调度 Agent 输出角色名单。LangGraph 并行运行选中的专业 Agent，再汇总。 |
| [roles.py](src/tracedesk/roles.py)、[tools.py](src/tracedesk/tools.py) | 为每个角色分配工具。后端绑定告警编号，校验返回证据的来源。 |
| [mcp_server.py](src/tracedesk/mcp_server.py) | 独立 MCP 子进程通过 stdio 提供只读日志、指标和发布记录。 |
| [diagnosis.py](src/tracedesk/diagnosis.py) | 根据时间、版本和信号规则输出优先排查方向，带上证据编号。 |
| [memory.py](src/tracedesk/memory.py) | 通过浏览器工作区、服务和告警类型查找人工确认的历史案例。 |
| [api.py](src/tracedesk/api.py) | FastAPI 接口、工具发现、SQLite 检查点与历史确认入口。 |

工作流用 LangGraph 的 SQLite 检查点保存单次调查状态。人工确认案例单独入库，供其他调查参考。排查判断只用本次工具证据。子 Agent 使用 LangChain 的 `create_agent` 与各自的工具白名单。各角色对应独立上下文，共用同一模型接口。

部分角色配置及工具筛选思想和代码改编自 [DeerFlow 固定版本](https://github.com/bytedance/deer-flow/commit/46648fb7829ed7762ab96578466d16b594bac959)。保留上游 [MIT 许可](LICENSE) 和 [改造说明](upstream/README.md)。

## 复跑评测

```bash
uv run pytest -q
uv run python scripts/evaluate.py
```

对同一组 4 个合成告警，固定演示模型和判断规则，对照只查日志和三路调查。3 个证据完整案例中，符合预期且有证据支持的判断从 0/3 到 3/3。1 个指标缺失案例在两种模式下都给出证据不足。这个对照衡量证据覆盖，模型能力需要用真实模型和独立案例另测。

## 切换到 DeepSeek

设置 `TRACEDESK_MODEL=deepseek`，并在本项目运行环境中设置 `TRACEDESK_DEEPSEEK_API_KEY`，然后重新运行 `uv run tracedesk`。模型默认用 `deepseek-flash`，可通过 `TRACEDESK_DEEPSEEK_MODEL` 修改。该模式用服务商执行排查问题和工具结果的推理，按其标准计费。

工作台监听本机地址，运行记录保存在当前目录下的 `data/`。通过 `TRACEDESK_PORT` 可以更改本机端口。
