# 端到端延迟与成本压测报告（Benchmarks）

> 生成时间：`2026-12-23 06:49:50 UTC` | 运行环境：`Python 3.12.13` on `Linux x86_64`  
> 复现命令：`cd apps/api && .venv/bin/python -m evals.run_benchmark --save-json evals/benchmark_report.json --write-markdown ../../docs/benchmarks.md`

---

## 1. 服务层延迟压测（本地实测）

### 1.1 Hybrid RAG 混合检索（BM25 词法打分 + RRF 融合）

| 语料切片规模 | 迭代次数 | P50 (ms) | P95 (ms) | P99 (ms) | 吞吐 (QPS) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 14 chunks | 80 | 0.494 | 0.616 | 0.885 | 1959.9 |
| 100 chunks | 80 | 3.223 | 3.635 | 4.161 | 306.8 |
| 500 chunks | 80 | 16.696 | 19.358 | 21.431 | 59.0 |

### 1.2 流式 Generative UI 编译器与 Agent 沙箱状态机

| 压测链路 | 样本量 | P50 (ms) | P95 (ms) | P99 (ms) | 吞吐 (ops/s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `StreamingUiCompiler`（426 字符分片解析 + JSON 自动闭合 + XSS 过滤） | 200 | 0.501 | 0.660 | 0.949 | 1913.8 |
| Sandbox Agent 全链路（ReAct + HITL 审批/拒绝 + RBAC/SoD 校验，14 场景） | 70 | 1.187 | 1.947 | 11.970 | 924.9 |

---

## 2. Token 开销与千次对话成本模型

> Prompt Token 由代码内 `estimate_messages_tokens` 按真实 System Prompt、RAG Top-3 片段与 6 个工具 Schema 实测计算；单价按常见高性价比模型缓存未命中价（输入 `¥2 / 1M tokens`、输出 `¥8 / 1M tokens`）折算，启用前缀缓存命中后输入成本可进一步下降。

| 业务场景 | 实测 Prompt Tokens | 典型输出 Tokens | 单轮总 Tokens | 千次对话估算成本（RMB） |
| --- | ---: | ---: | ---: | ---: |
| 纯对话问答（无 RAG / 无工具） | 23 | 220 | 243 | ¥1.8060 |
| 知识库混合检索（RAG Top-3 + 长期记忆） | 101 | 280 | 381 | ¥2.4420 |
| ReAct 多步工具 + HITL 工单草拟（含 6 工具 Schema） | 885 | 340 | 1225 | ¥4.4900 |

---

## 3. 线上大模型端到端 TTFT 与总耗时（`--live`）

本次生成运行于离线环境（未启用 `--live`），因此**未填入未经实测的线上模型 TTFT 数据**。

在配置好 `.env` 中的 `LLM_API_KEY` 后，运行以下命令即可采集真实上游 TTFT、总耗时与 Token 并自动回填本表：

```bash
cd apps/api
.venv/bin/python -m evals.run_benchmark --live --save-json evals/benchmark_report.json --write-markdown ../../docs/benchmarks.md
```
