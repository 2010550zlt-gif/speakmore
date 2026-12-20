---
name: speakmore
description: 在 Windows 的 SpeakMore（voicedict）项目中查询能力、核实运行状态和识别路径、诊断预览或输入延迟、调整热键与尾音、查看费用及验证部署。适用于“刚才走本机还是云端”“末尾漏字”“松手太慢”“客户端是否在线”等问题。普通音视频文件转写使用 local-asr。
---

# SpeakMore 操作指南

从包含 `sm.py` 的项目根目录运行 PowerShell。命令示例在本机执行。先用只读命令定位问题，按用户授权执行变更。

```powershell
Set-Location <repo>
$app = "$env:LOCALAPPDATA\Programs\SpeakMore\SpeakMore.exe"
python sm.py capabilities
python sm.py capabilities --topic latency --json
```

## 选择入口

| 用户意图 | 从这里开始 | 判断依据 |
|---|---|---|
| 当前版本、热键、后台是否可用 | `python sm.py app status --app $app --json` | 先看 `runtime_config_verified`，再查 `runtime.version`、`runtime.config`、`runtime.health`。仅有进程不保证能听写 |
| 刚才谁先出字、谁定稿 | `python sm.py trace list --limit 3 --json` | 选正确的会话 ID，再查下方单条命令。核对预览来源、识别尝试、最终选稿和投递状态 |
| 最近识别慢、漏尾音 | `python sm.py trace stats --window 24h --json` | 可选 `7d`、`30d`。按指标报告样本数、P50、P95，缺失保持未知。单条看时间线 |
| 识别模式、热词、校对 | `python sm.py capabilities --topic models` | 对照运行回执和已保存配置。快速模式跳过校对，云端识别仍可能收费 |
| 费用与历史 | `python sm.py history costs --days 7 --json` | 区分调用回执与估算。数据损坏按 check、diagnose、backup、recover 顺序，输出到新库 |
| 安装、守护、升级 | `python sm.py deploy check --json` | 看安装文件、快捷方式、守护数、核心、历史库和热麦。核对实际启动路径 |
| 查源码能力与验证 | `python sm.py docs contract --json` | 查看源码版本、默认参数、命令动作和测试数量。以 evidence 的源码匹配结果为准 |

保活排查先用 `python sm.py guard status --app $app --json`。分开看守护心跳、`guardian.stop_requested`、`recovery.enabled`、`last_result`、`age_s`、`last_check.decision` 与 `recent_events`。完全退出后禁止自行清标记。授权注册当前用户每分钟巡检用 `python sm.py guard enable --app $app --yes`，移除用 `guard disable --app $app --yes`。巡检恢复可能重新开热麦和联网，先说明影响。验证进程故障另需授权。

每分钟闪窗时查看 `recovery.launch_mode`。经授权用上述 enable 命令把 `legacy-powershell` 原位迁移为 `windowless`。确认 `windowless_ready=true`，等待下一轮并核对 `last_check.at` 更新和 `last_result=0`。

1.0.0 的安装包、便携版和校验清单由 `python sm.py build` 生成。部署核验时同时查看 `receipt_recent`、`config_differences` 和 `startup_adjustments`。旧默认分块和预览间隔的成对转换只在启动时生效。故障验证须另获授权，回执过期、核心忙碌或实时通道不可用时停止。

## 本地回放与离线配置

- `python sm.py local test --limit 1` 使用项目文件回放，强制禁用热麦。自定义语料仅用于本地回放。付费校对只接受经核验的项目 TTS 报告，`polish-test` 上限 40 条，仍需确认内容与费用。
- 获准切换到本地听写时，`python sm.py local configure --no-cloud-fallback` 同时关闭云端回退和远端文字校对。获准重启后核对 `runtime.config.engine` 为 `local` 或 `local-http`、`local_cloud_fallback=false` 和 `mode=quick`。单独修改回退配置键不会改变校对模式。
- `evidence --strict` 要求四层最新报告齐全、均 PASS、退出码为 0、源码明确匹配且无坏报告。单层结论单独核对。

## 单条听写

从列表选择用户所指的时间和 ID，避免默认最近一条就是目标。可用下面命令只显示时间线，避免回显听写正文。

```powershell
$recent = (python sm.py trace list --limit 5 --json | ConvertFrom-Json).sessions
$recent | Select-Object id,created,state,engine,mode
# 仅在确认目标为最近一条时选 [0]
$row = python sm.py trace get --session-id $recent[0].id --json | ConvertFrom-Json
$row.timings
$row.attempts | Select-Object kind,model,purpose,status
$row.text_processing | Select-Object operation,selected_source
$row.delivery.status
```

- 默认 Message 模式下，SenseVoice 和 Qwen 并行。看 `first_preview_source` 区分本机草稿和云端预览。云端接管后本机继续分段；云端失败时通过检查的本机候选只供手动复制。
- 按键到首次预览看 `first_preview_ms`，界面回执看 `first_hud_ms`。松手到定稿和发出输入分别看 `release_to_asr_ms`、`release_to_input_ms`。发出输入不等于目标应用已接收。
- 按住模式松手后默认约 150 ms 收框，同时补录约 200 ms。只改收框时用 `python sm.py config set --set hud_hide_delay_ms=150`（0–1000 ms，0 立即隐藏），重启后核对 `runtime.config.hud_hide_delay_ms`，保留尾音设置。比较 `mic_tail_requested_ms`、`mic_tail_ms` 和 `mic_tail_audio_ms`。这些时间已包含在松手到输入的总耗时内。Esc 取消、显式停止和切换模式不追加录音。

## 调整尾音

先运行 `python sm.py config get --key mic_tail_ms`，记录原值。确认用户所指的是漏录尾音、收框动画还是投递等待。只在要求改变采集时长时调整尾音，告知这段声音会随本次录音交给所选引擎。

```powershell
# 获准后按需要写入 0–500 ms，0 关闭补录
python sm.py config set --set mic_tail_ms=200
```

写盘后需重启。获准且确认空闲才运行 `python sm.py app restart --app $app --json`。随后查 app status 核对 `runtime.config.mic_tail_ms`。回退时写回之前记录的数值。不要通过改云端断句、长按起录阈值或热麦开关来补尾音。

## 授权与交付

- 启停客户端、录音、输入注入、外部调用及费用分别确认。常开麦克风需明确授权。会话 start 开始录音，stop 可能投递，cancel 丢弃。云端定稿失败时不得自动粘贴候选。
- 历史、链路和导出可含正文。仅在本机按需读取。删除、恢复覆盖、重整理和公开分享须明确授权。密钥只走文件或 stdin，不回显。运行中历史变更不得绕过核心，超时不自动重试。
- 改源码时先读 [项目约定](../../../AGENTS.md) 和 [工程运维流程](../../../.qoder/skills/speakmore-ops/SKILL.md)。依次执行 `python sm.py docs check`、`python sm.py gate logic`、`python sm.py evidence --json`，给出具体批次、退出码和源码匹配状态。逻辑验收、设备实测与真人体验分别说明。
- 回复优先给结论、支撑数据、未验证事项。命令参数与副作用见 [CLI 参考](../../../docs/CLI.md)，功能边界见 [能力清单](../../../docs/CAPABILITIES.md)。
