# GLM-5.2 · Xlite 适配 PCP 学习路线与进度

2026-12-11 · 16 卡 · PCP=2 · TP=8 · DP=1 · 暂不展开 EP

**下次从第 5 节中段继续。** 已经讲清卡 0 如何拿到卡 8 的 KV。接下来跟着卡 0 的一个 Query，先看 Indexer 如何从可见的历史中选出 TopK，再看 MLA 怎样使用这些位置。最后再讨论输出投影和通信重叠。

> 续讲提示（可直接复制给 AI）
>
> 按本文配置，从第 5 节的 Indexer 开始。用 Chunk D 的第一个 Query 举例，说明它能看到哪些位置、TopK 由谁算、结果在哪些层复用。每次讲一个设计问题，从 Token 和权重分布推导通信。先讲设计，走读代码时再展开函数，暂不诊断性能。

## 一、学习路线

| 阶段 | 内容 | 进度 |
|---|---|---|
| 1 | 旧 DSA CP 与 PCP 的职责变化 | 已讲 |
| 2 | TP、PCP 通信组与 Rank | 已讲 |
| 3 | Prefill 首尾切分 | 已讲单请求 |
| 4 | 本地 Query 与全局 KV 的 Metadata | 已讲 |
| 5 | 一层 Attention 的数据流 | **已到 KV 汇集和写入**，接着讲 Indexer、TopK、MLA 和输出投影 |
| 6 | 权重分布及显存与通信的取舍 | 已讲概览，待推导 Embedding、输出投影和 LM Head |
| 7 | MoE 数据分发与专家并行 | 暂缓 |
| 8 | Prefill 与 Decode | 待对比切分与复制两种 Batch 的通信 |
| 9 | 端到端串联 | 待从输入一路推到恢复全局顺序和计算 logits |
| 10–13 | 代码走读上半程 | Python 适配 → C++ 接口 → Runtime 建组 → Metadata 与内存准备 |
| 14–17 | 代码走读下半程 | Attention 主流程 → 权重异步汇集 → Embedding 与 MoE → 按需查看布局相关算子 |
| 18–21 | 性能分析 | 对照原生执行顺序 → 估算计算、通信和访存量 → 提出假设 → 用 Profiling 验证 |

每个模块都沿着同一条线理解。先确定本卡有哪些 Token、持有哪些权重，再判断缺什么、跟谁通信、最晚何时需要结果。最后一个问题决定了哪些通信有机会与计算重叠。

## 二、已讲设计，用卡 0 复盘

### 1–2 · 谁和谁协作

旧版 Xlite 在满足条件的长 Prefill 路径中复用 TP 组切 Token，每卡算本地 Query 的全部 Head。新版由 PCPManager 在进入 Xlite 前分好 Token，TP 仍可同时切 Head。

| PCP Rank | TP Rank 0 | TP Rank 1 | TP Rank 2 | TP Rank 3 | TP Rank 4 | TP Rank 5 | TP Rank 6 | TP Rank 7 |
|---|---|---|---|---|---|---|---|---|
| 0 | **卡 0** | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
| 1 | **卡 8** | 9 | 10 | 11 | 12 | 13 | 14 | 15 |

横向有 2 个 TP 组，每组 8 卡。纵向有 8 个 PCP 组，每组 2 卡。并行度表示组内 Rank 数。

- 卡 0 和卡 1 处理相同的 Prefill Token，分别算 Attention Head 0–7 和 8–15。
- 卡 0 和卡 8 都是 TP Rank 0，负责同样的 Head 0–7，处理不同的 Prefill Token。

### 3–4 · 为什么本地只有 8K Query，却能看到 16K 上下文

假设一个 16,384 Token 的请求一次完成 Prefill，无历史前缀、无额外 Padding。DualChunkSwap 按请求切成 4 段，首尾配对，以平衡因果注意力下各段可见的历史长度。

| Chunk | 原始位置（含两端） | 负责的卡 |
|---|---|---|
| A | 0–4095 | 0–7 |
| B | 4096–8191 | 8–15 |
| C | 8192–12287 | 8–15 |
| D | 12288–16383 | 0–7 |

卡 0 把 A、D 连续存放，却要保留两段各自在原序列里的位置。框架为同一请求生成两条本地片段记录。

| 字段 | 卡 0 的值 | 用途 |
|---|---|---|
| lens | [4096, 4096] | 每段有多少个本地 Query |
| query_start_loc | [0, 4096, 8192] | 在本地缓冲区中找到每段的起止边界 |
| positions | 0–4095，12288–16383 | 保留原始位置，供 RoPE 等计算使用 |
| cached_lens | [0, 12288] | 每段之前有多少个逻辑 Token |
| slot_mapping | 按 A、D、B、C 排列的物理槽位 | 将汇集后的每一行写到正确的缓存位置 |
| block_tables | 两条记录指向同一请求的缓存块 | 读取时把逻辑块号映射到物理块号 |
| pcp_token_capacity | 8192 | 各 PCP Rank 对齐后的本地通信行数，可能含 Padding |
| pcp_replicated_batch | false | 本批各 PCP Rank 持有不同 Token，需要汇集增量 KV |

**D 的第一个 Query 在本地第 4096 行，原始位置是 12288。** 它前面有 12288 个 Token，包括本轮由卡 8 处理的 B、C。因此 cached_lens 描述逻辑前缀长度，不能据此判断 KV 是否已写完。

### 5 · 什么保证 D 读取 KV 时数据已经就绪

1. 每层开始时，卡 0 用本地 Hidden States 生成 A、D 的增量 KV，卡 8 同时生成 B、C 的增量 KV。这个投影只依赖各自的输入。
2. 两卡在 PCP 组内 AllGather，各自拿到按 Rank 拼接的 A、D、B、C。已有历史 KV 留在缓存中，只交换本轮增量。
3. 两卡按同序的 slot_mapping 写入缓存，省去把汇集结果先重排成 A、B、C、D 的步骤。
4. 有独立 Indexer 的层还会汇集并写入 Indexer K。随后每卡为自己的 Query 做选取和 Attention。

当前 Xlite 路径把 KV 汇集、写缓存和后续读取排在同一条主 Stream 上。设备按序执行，因而无需 CPU 额外等待。**缓存里有完整数据，单个 Query 仍受因果限制。** D 的第一个 Query 最多可见位置 0–12288，后续 D 中的 Token 对它仍不可见。

### 6 · 已知的权重布局

| 权重 | 卡 0 和卡 8 的关系 |
|---|---|
| fused_qkv_a_proj、独立 Indexer 的投影、RMSNorm | 各自持有完整权重 |
| q_b_proj、W_UK_T、W_UV | 按 TP 切分，两卡持有相同的 1/8，负责相同的 8 个 Attention Head |
| o_proj | 若该层启用且支持 PCP 切分，两卡各存 TP Rank 0 所需权重的一半，Prefill 时再汇齐 |
| Embedding、LM Head | 开启词表 PCP 切分时，按 TP × PCP 分成 16 份 |

下次要区分两类 AllGather。KV 汇集补齐其他 Token 的信息，输出投影权重汇集补齐本卡缺少的输入通道权重。后者可以提前在侧流发起，等到输出投影使用前再等待。实际重叠了多少仍需测量。

## 三、走读时用的代码版本

按两个仓库的 myfork/dsacp_pcp 记录。整理时本地同名分支与该引用曾分叉，换机器后先核对提交。

| 仓库 | 提交 | 入口 |
|---|---|---|
| vllm-ascend | d3b4d6bc1 | vllm_ascend/worker/v2/pcp_manager.py、vllm_ascend/xlite/xlite.py |
| GVirt | 39bf3ee | xlite/csrc/runtime.cpp、model.cpp 中的 ForwardAttnMLAV2Pcp 和 ForwardPcpOutput、op.cpp |
| vLLM | 本次未固定提交 | vllm/v1/worker/gpu/pcp_manager.py 中的片段分配逻辑 |

已有功能测试结果符合预期。短 Prefill 时 Xlite 略快，Token 增多后原生 vLLM Ascend 可能反超，这是目前的测试观察。尚未确定交叉点或原因，等设计与代码走读完成再分析。
