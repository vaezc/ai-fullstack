# 文档解析实施与本地验收

收敛：文档导入实现与本地试点验收已完成。生产部署、GPU和真实业务资料不在本次已验证范围。

**当前状态补充：** Ollama已启动，API与worker均已撤掉临时向量覆盖，按原`.env`使用`embeddinggemma-2`。真实客户端确认输出768维。下文local-hash部分为首次验收历史，当前预览已不再使用该模式。

## Ollama恢复后的补充验收

找到并启动既有`ollama`容器，现有`embeddinggemma-2:latest`模型无需重新下载；`ollama ps`显示该向量模型运行于GPU。这里的GPU状态只针对Ollama embedding模型，不等于PaddleOCR GPU已验收。

API和worker按原`.env`重启，未修改配置文件。再次运行`scripts/document_smoke.py --ask-model`退出0：扫描PDF、表格PDF、PNG均经真实OCR与Ollama向量入库并成功检索，原文件逐字节回读一致。上传到ready分别48.50、60.45、15.14秒，其中表格任务有其他验收任务排队，不能直接作为纯推理耗时。

真实聊天模型再次回答“武汉住宿费每晚不超过350元”，附三份文件第1页引用。证据：[Ollama真实链路报告](../reviews/2026-12-14-document-parsing-assets/http-smoke-ollama-report.json)。

浏览器验收账号的原合成文档已重新计算3个768维Ollama向量，原文档、切片及引用ID保留。仅处理本轮生成的验收资料，未重算其他用户文档。浏览器查询“上海的住宿上限和餐补”返回HTTP200，表格排首位（score=0.8371），provider=openai-compatible，实际上游为localhost:11434。

日期：2026-12-14。分支 `codex/document-parsing`，基于 `b139799`。保留本轮前已有的 auth/chat/llm/UI/样式/测试/锁文件改动；未提交、未推送。原 `package-lock.json` 差异仍为1584行新增、85行删除，本轮未升级前端依赖。

## 实现

- 保留原文本JSON接口；新增PDF/PNG/JPEG multipart上传、20 MiB/30页限制与签名检查。
- 原文件私有保存；数据库pending → processing → ready/failed，由独立worker执行，失败可重试，重启可恢复过期租约；删除处理中的任务不会复活。
- 独立PaddleOCR服务，默认PP-StructureV3 + CPU，支持切换PaddleOCR-VL。按页识别，保留页码、块类型、比例坐标；表格整体切片。
- 受监督子进程执行推理，默认240秒硬超时后终止进程；后续请求可以重建，忙碌时拒绝排队。API等待默认300秒，长文档可拆分。
- 前端上传、状态轮询、失败原因、重试和原文件查看；检索、SSE、历史引用均增加页码，PDF链接带`#page=N`。表格引用preview清洗HTML，模型上下文只提供文件名/页码和正文，避免调试分数混入回答。
- 配置、共享契约、Compose、私有卷和Nginx上传上限同步。原文件与解析JSON默认放`.data/documents`，已忽略Git。

## 模型比较

独立环境`apps/parser/.venv`：Python 3.13.14，PaddleOCR/PaddleX 3.8.0、PaddlePaddle 3.3.1，CPU。检测到RTX 5060 Laptop GPU、8151 MiB显存，本轮未用GPU推理。

样本由`apps/parser/benchmark.py`生成，明确标注“合成测试资料”：2页纯图片扫描PDF、1页表格PDF、PNG截图。PDF无文本层，这里确实执行OCR。

| 样本 | PP-StructureV3 | PaddleOCR-VL | 实际观察 |
|---|---:|---:|---|
| 扫描PDF（2页） | 90.58秒 | 268.33秒 | 均识别武汉；VL将金额写为`3 5 0 元`，直接匹配350为false，去空白后为true |
| 表格PDF | 32.42秒 | 52.14秒 | 均识别表格与350元；结构模型保留城市/住宿/餐补行列 |
| PNG截图 | 18.79秒 | 84.94秒 | 均识别武汉与350 |

时间为本机墙钟时间，首文件包括初始化，VL首次还包含模型下载；不能当作纯推理性能或通用准确率。基于这组样本选择structure为默认，并不宣称它在所有文档上都优于VL。

首次structure实际遇到`ConvertPirAttribute2RuntimeAttribute ... onednn_instruction.cc`；设`enable_mkldnn=False`后同文件跑通，未修改驱动或CUDA。

证据：[structure报告](../reviews/2026-12-14-document-parsing-assets/structure-report.json)、[VL报告](../reviews/2026-12-14-document-parsing-assets/vl-report.json)、[结构化表格](../reviews/2026-12-14-document-parsing-assets/structure-table.pdf.json)、[VL扫描结果](../reviews/2026-12-14-document-parsing-assets/vl-scan.pdf.json)。

## 真实链路

PostgreSQL/Redis均healthy；`/health`、`/health/ready`均HTTP200，后者postgres/redis均ok；parser health观察到model_loaded=true、busy=false。

`scripts/document_smoke.py --ask-model`通过真实HTTP注册一次性账号、上传三文件，经独立模型服务和worker入库，随后检索并逐字节比对原文件：

| 文件 | 上传到ready | 切片数 | 原文件一致 | 页码 |
|---|---:|---:|---|---|
| scan.pdf | 57.42秒 | 6 | 是 | 1、2 |
| table.pdf | 39.35秒 | 3 | 是 | 1 |
| screenshot.png | 18.15秒 | 3 | 是 | 1 |

真实聊天模型返回`provider=openai-compatible`，回答“住宿费每晚不超过350元”，带三文件第1页引用。脚本没有绕过上传/入库接口，结束后仅清理本次账号和文件。[HTTP报告与完整回答](../reviews/2026-12-14-document-parsing-assets/http-smoke-report.json)。

**首次验收的向量环境：** 当时localhost Ollama未启动，首次API和worker临时使用`local-hash`，聊天仍为真实模型，未改`.env`。之后已恢复Ollama并完成补充验收，见本文开头。生产必须让API与worker使用同一向量配置。

浏览器`http://localhost:3000`独立上下文中，实际注册账号并触发File/change → FormData上传，观察“等待处理 → 已就绪”。提问上海住宿和餐补，真实回答“500元/晚、100元/天”；展开引用为PDF第1页，点击后浏览器PDF查看器打开第1页。刷新后历史回答和引用仍在。保留一个验收账号及合成PDF供当前浏览器上下文复核。

**浏览器输入边界：** Chrome上传工具对WSL路径报告工作区映射拒绝，本机浏览器控制接口不可用。因此通过仅监听127.0.0.1的测试fixture服务获取合成PDF，在页面创建真实File/DataTransfer并触发change事件，再走产品真实上传/API/worker。系统文件选择器本身未自动验收。辅助fixture服务已关闭。

## 测试与审查

最终后端全套pytest、解析测试、前端测试/typecheck/build均有实际运行记录；具体数量和命令见附件日志。前端没有独立lint脚本，不报告lint通过。`git diff --check`及本地/生产`docker compose config --quiet`退出0；生产语法验证使用临时占位JWT，未打印实际凭据。

标准build首次退出0，但SWC锁文件自动修补因npm PATH/注册表联网失败告警；最终在正确Node PATH下以`NEXT_IGNORE_INCORRECT_LOCKFILE=1`构建退出0，保留原锁文件。它验证产品代码能构建，不代表旧锁缺项已修。当地预览`next start`仍有standalone提示，生产Docker沿用既有standalone server方式。

独立审查确认一个Important：HTTP超时不能终止底层推理，可能堵住后续请求。已改为受监督子进程。`test_timeout_terminates_inference_and_next_request_recovers`在临时去掉`stop_worker()`时实际失败于`process.is_alive()`，恢复后通过，全套也通过。此实验用受控阻塞进程验证生命周期，不冒充模型性能数据。

审查另列Minor：未补专门的“账号A延迟列表/上传响应在B登录后才返回”回归；现有代码有身份检查，已有草稿切换和后端隔离测试。该异步时序专项测试可后续补。

日志和JSON在[附件目录](../reviews/2026-12-14-document-parsing-assets/)，可用`scripts/collect_document_evidence.py`收集本轮合成数据与日志，不涉及真实资料/凭据。

## 需求对照

| # | 需求 | 状态 | 证据 |
|---|---|---|---|
| 1 | 两种模型、三种文件实际比较 | 已完成 | 两模型JSON、benchmark.py |
| 2 | 二进制上传、限制、保留文本接口 | 已完成 | upload_document/ingest_document；签名与大小测试 |
| 3 | 后台处理、恢复、重试、删除竞争 | 已完成 | document_worker.py；持久化集成测试 |
| 4 | 页码、结构、表格完整与原文隔离 | 已完成 | build_parsed_chunks、search_user_chunks、source接口；HTTP报告 |
| 5 | 前端上传、轮询、重试、引用、原文 | 已完成 | document-upload.test.tsx；浏览器真实表格问答与PDF查看 |
| 6 | 推理超时释放和恢复 | 已完成 | run_isolated/stop_worker；阻塞进程红→绿回归 |
| 7 | 配置、契约、文档与证据 | 已完成 | README、shared契约、Compose、.env.example、本文 |

brief未要求但额外改动：无；表格preview清洗属于普通界面可读性接入。

## 未验证范围与使用

未构建启动完整生产容器栈，未验收GPU/CUDA，未用真实合同、倾斜照片或大量长文档评测；配置语法通过不等于部署通过。测试样本清晰且合成，实际识别率仍需用户样本验证。

当前预览前端3000、API8000、parser8010及worker保持运行，Ollama11434、数据库Redis也运行。API与worker均使用原`.env`的Ollama配置，演示文档已重新向量化。本轮没有修改用户原有文档数据。
