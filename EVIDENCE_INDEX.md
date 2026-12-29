# 小微盘踩踏预警灯 · 复现证据

量枢院任务 `TS20261207D2D556`，QuantSkills 社区项目。以下是本机 QuantStudio v0.1.36 的历史运行记录。图中日期固定，使用当日计划前需重新取数。仅供研究。

## 三次工作台运行

| 运行 | 结果 | 会话与原始回执 | 工作台回读 |
|---|---|---|---:|
| 2026-12-28 盘后 | [风险分数、仓位、恢复](examples/daily/report.md) | [绑定](platform_evidence/quantstudio/daily/session-excerpt.jsonl) · [脱敏回执](platform_evidence/quantstudio/daily/receipt.json) | 7 份 |
| 2026-12-28 历史验证 | [724 日留出检验](examples/sample_out/report.md) | [绑定](platform_evidence/quantstudio/verify/session-excerpt.jsonl) · [脱敏回执](platform_evidence/quantstudio/verify/receipt.json) | 19 份 |
| 2024-01-10 单独截断 | [60 分红灯，下一开盘降至零小盘](examples/shock/report.md) | [绑定](platform_evidence/quantstudio/shock/session-excerpt.jsonl) · [脱敏回执](platform_evidence/quantstudio/shock/receipt.json) | 7 份 |

本地适配器调用工作台的技能保存、会话绑定和表单渲染接口，通过原生 bash 工具执行，再比对工作台回读的文件摘要。三次均使用同一份源码和国内 PandaData 1.0.7。历史批次部分复用缓存。验证不覆盖自由对话模型、实盘下单或平台审核。

[原生表单](examples/screens/form.png) · [盘后首屏](examples/screens/report-1420.png) · [历史图表](examples/screens/history.png) · [示例 HTML](examples/sample_out/report.html)（下载到本地后用浏览器打开）

## 核对交易结果

- [冻结规则](references/freeze.md)与[数据边界](references/source_boundary.md)列明交易时点、两融与估值滞后、手续费、未成交假设及中证 1000 相对 PB 代理。2024 年初的压力事件由题面指定，留出检验属于历史回放。
- [净值](examples/sample_out/nav.csv)和[窗口收益](examples/sample_out/windows.csv)保留下一交易日开盘换仓的成本。年初压力窗采用真实延续的模型仓位，期初红灯来自预热期。
- [误报](examples/sample_out/red_windows.csv)按新红灯首次可执行开盘后十日内小盘 ETF 最低收盘相对开盘是否跌满 6% 判断。19 次中有 1 次待观察。另见[完整防御回合](examples/sample_out/episodes.csv)。
- [逐月表现](examples/sample_out/regimes.csv)与[候选方案](examples/sample_out/variants.csv)用于解释减损和踏空。[复盘计划](references/revision.md)在观察历史后形成，候选规则没有替换主信号。

## 离线核对

克隆仓库并保留标签后，在主分支根目录执行第一条命令。只需 Git 和 Python 标准库。第二条命令运行程序测试，需先安装 [Python 依赖](requirements.txt)。

```bash
python3 -B platform_evidence/check_public.py
python3 -B -m unittest discover -s tests -v
```

第一条命令检查三次回执对应的 24 个源文件、公开示例的 SHA-256、净值与各期收益和回撤，以及十日误报数。可查看[单元测试](platform_evidence/validation/tests.txt)、[历史对照](platform_evidence/validation/compare.json)和[原始快照复算记录](platform_evidence/validation/replay-verify.json)。

## 版本和附件

工作台实测的 [v1.1.1](https://github.com/quantskills/skill-microcap-stampede/tree/v1.1.1) 对应 Git 提交 `19017c3dbdbcbf238a3950ee6e8c8e104a3a03ce`。工作台内部版本号 `4f3fabbe236d8799e83a63b80a5344d666ae7c2e` 由本地创作服务生成。主分支补充了示例与复核材料，更新了两份 README 和 SKILL.md 的发布声明。运行程序、测试、参数表单和冻结规则与实测版一致。

公开目录只选取 15 份结果文件。量枢院任务只附一个 ZIP。解压后，`skill-microcap-stampede/` 存放工作台实测版源码，`复现证据/` 存放全部 33 份工作台输出、逐日账本和核验程序。先看根目录的 `00-请先阅读.md`，安装时只需复制源码目录。公开材料和任务附件均不含授权行情快照、逐股输入或账户凭据。如需从行情重新计算，请在有 PandaData 权限的环境按[运行说明](README.md)执行，并先核对输入摘要。

以下 SHA-256 对应量枢院单包附件。GitHub 自动生成的源码压缩包具有不同的根目录和压缩元数据，应按解压后的文件核对。

```text
8fbb1c3a73b1ee667b3a4deeeff759c4a38bdbd5e52df276d71de9e74b073094  TS20261207D2D556_小微盘踩踏预警灯_v1.1.1.zip
```
