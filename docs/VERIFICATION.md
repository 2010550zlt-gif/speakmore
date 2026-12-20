# 验证体系

## 1. 原则

1. 证据优先：每个结论必须能落到 `validation/runs/<运行编号>/report.json` 或明确的原始文件。
2. 分层验收：逻辑、合成、设备、真人四层分开，不拿低层结果冒充高层结果。
3. 冻结快照：每次运行先复制产品与测试工具并计算哈希，执行的是快照而不是可变工作区。
4. 失败保留：新批次不覆盖旧批次；失败样本、慢样本和未完成场景都保留。
5. 不接受人工“已通过”标记代替证据。

## 2. 四层门禁

| 层 | 命令 | 必需场景 | 说明 |
|---|---|---|---|
| logic | `python sm.py gate logic` | `validation.test_regressions`、`validation.test_product`、`validation.test_cli`、`validation.test_audit`、`validation.test_optimization`、`validation.test_local_fallback`、`validation.test_local_experience`、`validation.test_clipboard_compat`、`validation.test_trace`、`validation.test_polish_switch`、`validation.test_clipboard_owner`、`validation.test_history_mutations` | 不访问麦克风、剪贴板、云端 |
| device | `python sm.py gate device --evidence <DIR>` | `device_capture` | 判定已有采集证据；不现场采集 |
| synthetic | `python sm.py gate synthetic --evidence <DIR>` | `synthetic_receiver_delivery` | 判定已有云端 + TTS + 接收端证据 |
| human | `python sm.py gate human --evidence <DIR>` | `physical_key`、`human_speech`、`receiver_readback` | 判定已有物理键/真人语音/回读证据 |

入口实现：`validation/verify.py` 定义逻辑套件、期望项数和必需场景。非逻辑层的 `--evidence` **必填**（缺失退出 2），报告内记录 `judgement_mode=evidence-judgement`、`evidence_source`、`evidence_declared_at`、`evidence_files`（逐文件 sha256/字节/时间）与 `product_version`。新的实测批次必须先由采集脚本产生证据，不能把新的判定目录当作新采集。

## 3. 证据契约

- 运行目录：`validation/runs/<YYYYMMDDTHHMMSSZ>-<layer>/`。
- `manifest.json`：平台、Python 版本、依赖版本、冻结文件与 SHA-256。
- `report.json`：必需场景、完成场景、功能状态、退出码、耗时；非逻辑层另有 `judgement_mode`、`evidence_source`、`evidence_declared_at`、`evidence_files` 与 `product_version`。
- `tests.stdout.txt` / `tests.stderr.txt`：逻辑层原始输出。
- 非逻辑层的证据文件会先复制到运行目录，再交给 `validation/evidence_gate.py` 判定。
- 最新证据由 `validation/gate_index.py` 按运行时间选择，并对比 manifest 与当前源码；`sm evidence --strict` 要求四层齐全、最新均 PASS、退出码为整数 0 和源码明确匹配。缺项、未知、冲突或存在坏报告均返回 1，`sm evidence --history` 列出每层历史运行。

退出码：

| 码 | 含义 |
|---|---|
| `0` | 所选层全部通过 |
| `1` | 检查失败 |
| `2` | 运行异常、证据不足或必需场景未完成 |

## 4. 当前基线

2026-11-07 0.2.4 补齐 CLI 体系，CLI 回归由 69 增至 98 项；随后新增独立的历史变更套件 29 项，覆盖指定范围、备份失败、严格提交、缓存与并发冲突、核心占位及真实隔离命名管道。2026-11-16 开启 message 云端流式上屏（`intermediate_result_enabled`，+2）与常驻热麦极致模式（`mic_warm`/`mic_preroll_ms`，+6），共新增 8 项产品回归；同日补全全链路只读跟踪（云端真实请求记录与中间结果时序/计数、预览来源链路、trace 投影与回执版本，产品 +3、链路 +2），新增 5 项。当前 logic 预期 392 项（产品 95 项、CLI 108 项、历史变更 29 项、部署 10 项、恢复与图标 8 项）；用 `sm docs contract --json` 获取源码计数。此前 363/357/355/310/281/280/275 项及更早报告保留为历史基线，不证明本次改动通过。全部编辑后重新执行 `sm gate logic`，用新报告的 PASS、退出码、产品版本和 `sm evidence --json` 源码匹配作结论。

2026-10-30 新鲜实时麦克风诊断：`本地文件：validation/runs/20261030T065820972895Z-local-live/report.json`，90 秒，零丢块/溢出/削波，松手→ASR 97.9 ms；首预览距开始录音 3190 ms，不等于开口延迟。无参考稿、未做接收端投递，不能计算 CER 或冒充 human/device 门禁。本地复核有改错风险，默认关闭。详见 history/LOCAL-LIVE-OPTIMIZATION-20261030.md（本地资料，未上传）。

2026-10-28：`sm local test --limit 40` 完成真实本机服务文件回放，40/40 有效，归一 CER 1.11%，整句一致 34/40，p50/p95 2442/2998 ms（nearest-rank）。报告 `本地文件：validation/runs/20261027T173442741112Z-local-integration/report.json`。该报告不属于四层门禁，不访问麦克风、剪贴板或用户历史库；回退仅通过离线 HTTP 故障注入验证，未实测云端。下表非 logic 层为旧版证据，当前源码不匹配。后续效果/速度表亦为旧版云端基线。

| 层 | 结果 | 运行编号 |
|---|---|---|
| logic | 当前预期 392 项（20 回归 + 95 产品 + 108 CLI + 4 审查复现 + 7 优化 + 26 本地回退 + 28 实时体验 + 13 剪贴板兼容 + 29 链路门控 + 7 校对开关 + 8 剪贴板所有者 + 29 历史变更 + 10 部署一致性 + 8 恢复与图标） | 新运行以 `sm evidence --json` 查询；历史：`20261106-release-0.2.3-logic`、`20261031-docsync-logic-final` |
| synthetic | PASS（40 条语料、三组 50 次、静音） | `20261020-r7-synthetic` |
| device | PASS（采集矩阵、长录音、立体声下混、无效设备关闭、真实声学回环 3/3） | `20261020-r7-device` |
| human | PASS（物理键 + 真人语音 + 接收端回读） | `20261020-r7-human` |
| human | PASS（物理键 + 真人语音 + 接收端回读） | `20261020-real-gate-human-final` |

效果与性能：

| 指标 | 结果 |
|---|---|
| 40 条 TTS 语料 | 归一 CER 3.45%，整句一致 77.5%，数字 100%，专名 90%，否定 100%，整理事实保真 100%（40/40） |
| 冷连接 50 次 | 50/50 实收，识别完成 p50/p95 = 155.6/173.0 ms；松手→实收 201.4/360.4 ms |
| 热复用 50 次 | 50/50 实收，156.0/355.7 ms；松手→实收 200.1/436.3 ms |
| 空闲恢复 50 次 | 50/50 实收，155.4/185.1 ms；松手→实收 189.1/387.9 ms |
| 模型对比 | 12/12 完全一致；fun 中位 214 ms，qwen-audio-3.1 中位 443 ms |
| 采集块 A/B | 100 ms p50 125 ms；50 ms p50 168 ms，保持 100 ms |
| 自动聚焦实机 | 松手→落字 307 ms |
| 真实链路抽测 | 10 条 ITN 归一 10/10，9/10 落字，p50 262.3 ms、p95 654.1 ms |

早先 100 次批次的实收 89/99/100/95 作为失败历史保留，不用后续 50 次结果覆盖；本轮因验收工具焦点缺陷而重采的中间批次（`idle-50d`、`cold-50h`/`warm-50f`/`idle-50e`、`cold-50i`/`warm-50g`/`cold-50j`）同样留盘。

## 5. 指标口径

- **松手→识别完成**：`finish-task` 发出到最终文本返回；不含说话时长。
- **松手→接收端实收**：从物理/合成松手事件到受控接收端读回文本；含投递链路。
- **尾延迟**：最后一个音频块发出到最终结果；与整段 `elapsed_ms` 不同。
- **p50/p95**：对有效样本做线性插值分位；样本不足时不给结论。
- **实收率**：接收端实际读到目标文本的会话数 / 尝试数；不能只看产品状态。
- **CER**：ITN 归一后的字符错误率；数字、专名、否定单独统计表面保真。
- **TTS 语料**：合成语音，不等于真人、口音、房间噪声或接收端应用矩阵。

## 6. 新增检查

1. 逻辑检查：在 `validation/test_*.py` 任一套件增加测试，并同步 `validation/verify.py` 的 `EXPECTED_LOGIC_COUNTS`，否则该 suite 会判为 INCOMPLETE；新文件本身还要登记进 `LOGIC_SUITES`。
2. CLI 检查：`validation/test_cli.py` 覆盖退出码、只读访问、`VOICEDICT_DATA_DIR` 隔离（两个独立夹具库）、凭证来源、证据转发与必填、麦克风假成功、空/失败基准、预算台账与无样本重评；全部离线，不触碰真实会话库。
3. 审查复现：`validation/audit_cli.py` 的 15 条探针（14 条判定 + 1 条只读体检）对应 2026-10-20 审查报告里的每条失败复现，由 `validation/test_audit.py` 纳入门禁；改动 `audit_cli.py` 的探针集合时必须同步 `PROBE_NAMES`。
4. 场景检查：在 `validation/evidence_gate.py` 增加判定，并在 `validation/verify.py` 的 `REQUIRED` 必需场景中登记。
5. 新增产品文件：如果文件必须进入冻结快照，把它加入 `validation/verify.py` 的文件清单。
6. 先更新 [能力清单](CAPABILITIES.md)、相关稳定文档与 CLI 契约，再运行 `python sm.py docs check`、`python sm.py gate logic` 和 `python sm.py evidence --json`。文档也在冻结指纹内，门禁后再改文档需重跑。真实采集或付费验收须另行授权，不能仅重判旧证据来宣称当前版本体验通过。
7. `validation/test_cli.py` 的 6 项契约测试覆盖只读导出、正确契约、版本/默认值/套件/命令漂移、跨文件版本不一致、缺失/非法/重复契约及原有引用检查；不自动验证任意说明文字。

## 7. 已知限制

- device 层已通过真实声学回环（TTS→真实麦克风→云端 ASR→接收端，3/3 句命中）；但这是 TTS 回声，不是真人语音，口音与房间噪声覆盖仍缺。
- 声学回环依赖扬声器输出路由与麦克风增益：本次用 MME 数字输出（设备索引 3）在 gain 1.5 下取得，换设备或换房间需重新测量。
- human 层通过不等于覆盖所有应用、所有口音或管理员窗口。
- 安装/退出隔离复核仍待补；看板数据不替代发布验收。
- 逻辑门禁通过不代表真实麦克风识别准确、物理热键可用或普通应用已实收。
- 投递链路已逐段计时上报（`clipboard` 事件）：2026-10-20 一次真人实测出现“识别完成→发起粘贴”5.0 s 空档，后续实测为 24 ms / 19 ms 且分段合计约 12 ms，未复现；再次出现时按事件里的 `delivery_phases` 直接定位阶段。
- `validation/test_cli.py` 用合成库和替身验证 CLI 行为；真实麦克风采集、付费基准与云端鉴权仍需单独验收。
- 合成层的性能批次由受控 Tk 接收端观测：受控接收端实测约 1%–10% 的情况下整次收不到注入的按键（焦点、剪贴板内容都正确，按键就是没派发到控件）。工具按用户的方式重贴，最多三次，尝试次数、每次的焦点检查与重试瞬间的剪贴板内容都写进证据行；产品本身只投递一次，不重试。
- 历史记录显示看板曾为 public 且内嵌真实正文，策略接口当时故障；本次未查询远端，不能把旧故障当作当前状态。发布前必须重新核实访问策略；页面 CSS 模糊不是脱敏，需受控访问或真正移除正文。
- 预算台账只约束经 `sm bench` 与验收脚本发起的请求；产品日常听写不计入台账。`sm key verify` 证明“此刻该凭证被云端接受”，不等于核对用户级权限与配额。
- 会话库损坏：隔离实验（`validation/db_corruption_lab.py`）能复现审查时的 `btreeInitPage` / `malformed` 签名，但来源是主库文件被外部覆盖或截断，产品自身的并发写无法复现；覆盖具体是哪个工具仍未查明。
- 历史基准（20261017）没有记录音频哈希，参考稿只能按时长弱绑定，组级 CER 不可用。

## 8. 证据位置

| 内容 | 路径 |
|---|---|
| 逻辑门禁 | 用 `sm evidence --json` 查询当前源码匹配报告；历史封版：`本地文件：validation/runs/20261106-release-0.2.3-logic/` |
| 合成层 | `本地文件：validation/runs/20261020-r7-synthetic/` |
| 设备层 | `本地文件：validation/runs/20261020-r7-device/` |
| 真人层 | `本地文件：validation/runs/20261020-r7-human/` |
| 会话库损坏实验 | `本地文件：validation/runs/20261020T093714Z-db-lab/` |
| CLI 审查复现探针 | `本地文件：validation/runs/20261020T094144Z-cli-audit/` |
| 效果报告 | `本地文件：validation/runs/20261020-real/effects-report.json` |
| 模型对比 | `本地文件：validation/runs/20261020-asr-models/compare.json` |
| 采集块 A/B | `本地文件：validation/runs/20261020-asr-models/blocksize-ab.json` |
| 自动聚焦 | `本地文件：validation/runs/20261020-uia/autofill.json` |
| 价目快照 | `本地文件：validation/pricing-official-20261020.html`、`validation/pricing.json` |
| 最新总报告 | `本地文件：docs/history/REAL-VALIDATION-20261020.md` |
| 声学回环证据 | `本地文件：validation/runs/20261020-real/device-speech-v6.jsonl` |
| 真人语音证据 | `本地文件：validation/runs/20261020-real/human-v5.jsonl` |
