# GLM-5.2 PCP 功能与性能测试

当前目标：单 Atlas A3 16 dies，TP8 × PCP2、DCP1、EP，GLM-5.2 W8A8。先测运行与性能，模型精度暂不测试。默认 C1，默认命令只跑 3 请求 smoke。

本目录可整体搬迁，脚本通过自身目录寻找辅助文件；输出默认写在调用者当前目录。需要服务器已安装 vLLM/vllm-ascend/xlite；脚本不会编译、安装、杀服务或切换代码版本。

## 1. 起服与 smoke

建议起服前在 **GVirt/xlite** 目录运行已有设备回归：

```bash
pytest -q tests/kernels/reorder_gathered_weight.py
```

这是字节布局/边界保护检查，真实耗时待测，不是模型精度评测。记录测试结果；未运行时不要标通过。

回到测试工作目录，指定脚本目录（以下假设当前目录含 `scripts/`）：

```bash
set -o pipefail
bash scripts/start_single_xlite.sh xlite 2>&1 | tee server-xlite.log
```

默认：模型 `/mnt/hulk_sfs/models/GLM-5.2-w8a8`、端口8077、model-len20000、batched-tokens1024、max-num-seqs1、block128、显存比例0.93、HCCL_BUFFSIZE256；async scheduling开、prefix cache关。生成 `server.json` 记录实际传入命令与环境参数。等待 `Application startup complete`，另一个终端执行：

```bash
bash scripts/bench_single.sh                 # smoke：1024输入/1输出，C1，3请求
bash scripts/bench_single.sh prefill         # 用户原9个长度，输出1，每点5请求
bash scripts/bench_single.sh boundary        # token-ID精确输入：1,3,4,5,127,128,129,2047,2049
bash scripts/bench_single.sh decode          # 输入128/2048/8192，输出512，每点5请求
```

按顺序执行，前一项通过再继续。服务器与客户端需使用同一 Python 环境。`PYTHON` 可指定解释器路径，`VLLM_BIN` 可指定 vllm 可执行文件。边界客户端额外使用已安装的 transformers 加载 tokenizer，通过标准库 HTTP 发请求，不需要新服务。

**通过条件**：命令退出0，`run-status.txt` 为0，所有正式行 `status=PASS`，请求完成数/失败数和逐请求输入输出 token 数符合预期；服务无 worker退出、OOM、HCCL/ACL错误或契约异常，结束后再次 smoke 通过。JSON/usage长度缺失、提前结束、CLI失败都会停止并保留证据。`ignore_eos` 固定输出长度，不评价文本内容。

bench结果检查的是详细JSON里的 `input_lens/output_lens` 与总数；这些字段由安装版本的bench客户端提供，旧客户端可能使用tokenizer估算。精确边界直接核对服务端usage，不能以bench估算值代替token-ID边界证据。

启动记录只表示**请求配置**：应确认端口上的服务确为这次启动。切换配置前自行停止旧服务，等待设备资源释放，再启动新服务；不要在旧服务仍占端口时覆盖记录后继续压测。

## 2. 性能：显式启用，多轮、独立热身

功能通过后才运行。性能服务关闭 profile/debug，取消 `ASCEND_LAUNCH_BLOCKING`。

```bash
# 先选短/长两点看趋势，避免默认一上来跑完整性能矩阵
LENGTHS='1024 16384' bash scripts/bench_single.sh perf-prefill
LENGTHS='8192' bash scripts/bench_single.sh perf-decode

# 然后按需完整跑
bash scripts/bench_single.sh perf-prefill
bash scripts/bench_single.sh perf-decode
```

默认每点每轮热身5请求、正式3轮：prefill短中点30请求，8192及16384为12请求；长输出decode为12请求。首轮长点12×3用于趋势判断，后续可扩到30×3。

```bash
NUM_PROMPTS=15 ROUNDS=3 WARMUPS=5 LENGTHS='16384' bash scripts/bench_single.sh perf-prefill
NUM_PROMPTS=30 LENGTHS='8192' bash scripts/bench_single.sh perf-decode
# 诊断短跑，非正式性能结果
NUM_PROMPTS=1 OUTPUT_LEN=32 LENGTHS='8192' bash scripts/bench_single.sh decode
```

参数：`LENGTHS`（空格分隔）、`NUM_PROMPTS`（统一覆盖每点）、`LONG_NUM_PROMPTS`（perf-prefill长点默认12）、`ROUNDS`、`WARMUPS`、`CONCURRENCY`、decode的`OUTPUT_LEN`、`SEED`（默认42）。`CELL_TIMEOUT` 为每次bench调用上限，默认1800秒；token-ID边界的`REQUEST_TIMEOUT`默认300秒。超时后先确认服务空闲或重启，再重测，不继续混入残留请求。

TTFT包含调度、分块prefill和首token输出；batched-tokens1024下的长输入不是一次大kernel。TPOT是**每请求** `(E2E−TTFT)/(输出数−1)`，不是所有逐token间隔样本；ITL是流式间隔，可能受输出合并影响。输出1不测decode，汇总TPOT/ITL写N/A。主报每轮mean/median及跨轮变化；不以5请求P99作稳定尾延迟结论。

## 3. 真实对照模式

| 启动模式 | 配置 | 用途 |
|---|---|---|
| `xlite` | xlite enabled/full_mode，显式eager；上游有效图模式NONE | 当前测试 |
| `native-eager` | xlite disabled，显式eager | 同拓扑、同图条件的后端对照 |
| `native-production` | xlite disabled，请求FULL_DECODE_ONLY/[16] | 各自配置的部署对照；记录最终生效图模式 |

切换后必须重新起服。bench从对应的 `SERVER_RECORD` 读取模式/模型/端口/容量，**标签不会修改服务**，旧on/off/baseline参数已移除。

```bash
# 自行停止上一服务后，在服务终端执行
SERVER_RECORD=server-native-eager.json bash scripts/start_single_xlite.sh native-eager 2>&1 | tee server-native-eager.log
# 客户端
SERVER_RECORD=server-native-eager.json bash scripts/bench_single.sh
SERVER_RECORD=server-native-eager.json LENGTHS='1024 16384' bash scripts/bench_single.sh perf-prefill
```

三种模式保持同TP8/PCP2、模型、资源及请求。纯后端对照与生产配置对照分表。TP16/PCP1也是16dies，但权重/计算分布改变，只能作为部署取舍，不能把差异全部归因PCP。历史DSACP数据不作当前代码的严格A/B。

启动可用 `MODEL/PORT/TP/PCP/MAX_MODEL_LEN/MAX_NUM_BATCHED_TOKENS/MAX_NUM_SEQS/HCCL_BUFFSIZE/SERVER_RECORD` 参数化。DCP固定1、DP固定默认1，TP×PCP须为16。默认保留两项PCP权重分片优化，不关闭它们。

## 4. 产物与失败处理

每次生成独立 `bench_results/<server-mode>_<test-mode>_<time>_<pid>/`，可用 `RESULT_DIR=路径` 指定**不存在**的新目录：

- `server.json`、`manifest.json`：启动请求与测试参数；`bench-help.txt`：实际客户端接口。
- `warmup/` 与 `measured/`：每点原始JSON、日志、命令、期望值、退出码和validation。warmup不进入正式summary；vLLM额外的`.pytorch.json`也不被混入。
- `summary.csv`：每轮正式结果，含失败行。缺失指标写N/A，不伪填0。
- `run-status.txt`：整个运行的退出状态；热身失败时正式summary可能只有表头，**不代表通过**。

所需CLI参数在执行前检查；缺`--save-detailed`等会明确失败。单次bench可能自带initial test，它不是JSON里的正式样本；profiling时须区分。当前不依赖 `--num-warmups`，用独立调用完成热身。

## 5. 显存与真实执行取证

每个对照保存服务日志、三仓SHA/dirty状态、包版本、CANN/驱动版本、xlite实际`.so`路径/hash，避免源码更新但仍加载旧构建。示例（仓库根路径按服务器实际设置）：

```bash
mkdir -p evidence
ROOT=/home/yjc/dsacp
for repo in GVirt vllm-ascend vllm; do
  git -C "$ROOT/$repo" rev-parse HEAD > "evidence/$repo.sha"
  git -C "$ROOT/$repo" status --short > "evidence/$repo.status"
done
python -m pip show vllm vllm-ascend xlite torch torch-npu > evidence/packages.txt
python - <<'PY'
import hashlib
from pathlib import Path
import xlite._C as extension
p = Path(extension.__file__)
print(p, hashlib.sha256(p.read_bytes()).hexdigest())
PY
npu-smi info > evidence/npu-before.txt
# 热身后、长prefill/长decode过程中分别再保存快照
grep -E 'built model config|built model weights|runtime pool size|Available KV cache|KV cache size|Xlite graph enabled|exceeded expected limit|Traceback|ERROR' server-xlite.log > evidence/server-key-lines.txt
```

记录model loading、xlite pool、KV容量及HBM占用。npu-smi快照可能漏瞬时峰值，不称为精确峰值；KV使用率与预分配HBM分别看。A7提前汇集的池开销和TTFT净收益待实测，组合版本收益不能单独归因A7。

仅在独立诊断服务加profile（先停止旧服务）：

```bash
PROFILE_DIR=./pcp_profile SERVER_RECORD=server-profile.json bash scripts/start_single_xlite.sh xlite 2>&1 | tee server-profile.log
```

客户端先warm，再短窗口取证，保证失败也停止profile：

```bash
SERVER_RECORD=server-profile.json bash scripts/bench_single.sh
(
  set -e
  trap "curl --noproxy '*' --max-time 120 -fsS -X POST http://127.0.0.1:8077/stop_profile" EXIT
  curl --noproxy '*' --max-time 30 -fsS -X POST http://127.0.0.1:8077/start_profile
  SERVER_RECORD=server-profile.json NUM_PROMPTS=1 LENGTHS='8192' bash scripts/bench_single.sh prefill
  SERVER_RECORD=server-profile.json NUM_PROMPTS=1 LENGTHS='8192' OUTPUT_LEN=32 bash scripts/bench_single.sh decode
)
```

非8077时修改profile URL。profile结果不入性能对照；脚本会拒绝用带profile的启动记录跑perf模式。检查请求期间xlite kernel和PCP通信、对应rank/规模，核对复制decode的本地Wᴼ路径；不是要求所有TP/EP AllGather消失。缺少fallback warning和HTTP成功都不能独立证明PCP分支生效。私有流不可见则保留“证据不足”，再用既有msprof补证。短长度不保证空rank；未在trace/debug确认的路径保留“未覆盖”。

## 6. 后续手工扩展

先通过C1再扩C4。服务端显式改容量并重启；仅提高客户端并发会被脚本拒绝：

```bash
MAX_NUM_SEQS=4 SERVER_RECORD=server-c4.json bash scripts/start_single_xlite.sh xlite 2>&1 | tee server-c4.log
# 客户端
SERVER_RECORD=server-c4.json CONCURRENCY=4 NUM_PROMPTS=16 LENGTHS='1025' bash scripts/bench_single.sh prefill
SERVER_RECORD=server-c4.json CONCURRENCY=4 NUM_PROMPTS=16 LENGTHS='8192' bash scripts/bench_single.sh decode
```

- **混合batch**：后续用SSE客户端先发128/512，收到首个生成token后再发8192/1、1025/128。请求时间重叠不等于同一步mixed，需trace确认；本轮不提供该客户端。
- **MTP3/7**：后续在启动命令分别加 `--speculative-config '{"method":"mtp","num_speculative_tokens":3}'` / 7，重启后先C1再C4；检查实际draft计数。随机数据接受率不代表模型精度或生产收益。
- **B2分页Top-K**：C1/C4不能覆盖；后续C8/C16还需满足实际batch、tile和上下文条件，不能只据数字勾选。
- **DP2/PCP2/TP4、KV-consumer、其他PCP拓扑**：需另行受控配置，不纳入这两个单机脚本的首轮范围。DCP、full_mode=false、XCCL和模型精度继续后置。

本机检查（无需NPU）：`bash -n scripts/start_single_xlite.sh`、`bash -n scripts/bench_single.sh`、`python3 scripts/test_pcp_testing.py`。这些是测试工具的mock验证，不证明服务器推理成功或任何性能收益。
