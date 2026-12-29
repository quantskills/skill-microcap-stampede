# China small-cap stress monitor and defensive ETF rotation

[中文](README.md) · QuantSkills community project · TS20261207D2D556 · GPL-3.0-only.

[Daily example](examples/daily/report.md) · [Historical results](examples/sample_out/report.md) · [Evidence and checks](EVIDENCE_INDEX.md) · [Tested source](https://github.com/quantskills/skill-microcap-stampede/tree/v1.1.1)

During the January–February 2024 stress window the simulated rotation lost 2.23% versus 22.55% for the small-cap ETF. The rotation lagged the subsequent rebound by 8.34 percentage points. Across 724 sessions through 28 December 2026, it returned 11.11% after costs versus 11.97% for holding the small-cap ETF. The results do not establish a long-term return advantage.

Use the v1.1.1 tag to reproduce the exact 24 files loaded in the local QuantStudio runs. The main branch adds public examples, documentation and publication metadata. It excludes licensed inputs, credentials and private snapshots.

Open the full Skill folder in QuantStudio through local Skill authoring. Select **daily** for the next-session plan or **verify** for the fixed historical comparison. Install the dependencies in a Python 3.11 or 3.12 environment. Supply PandaData credentials through the environment or a private configuration file. Never paste them into the form.

```bash
python3 -m pip install -r requirements.txt
python3 -B scripts/run.py --mode verify --as-of 2026-12-28 --cache stampede_cache --out audit
python3 -B -m unittest discover -s tests
```

Open report.html and check report.json, signals.csv and trades.csv. The small-cap target for green, yellow and red is 100%, 50% and 0% respectively. The remaining sleeve tracks the CSI 300. Grey suspends reallocation. The score is a rule-based measure of stress. It is not a probability.

Version 1.1 adds a cross-check against the prior session’s 400 smallest Shanghai and Shenzhen A shares by positive market capitalization. The report distinguishes exposure before an initial sell-off from warnings issued afterwards. Candidate changes were designed after observing the history. They run only in the comparison tables and never override the frozen daily targets.

Only domestic PandaData observations are used. Signals combine relative weakness, drawdown, trading concentration, margin balance, size returns and a relative valuation proxy. The last three are lagged by one session. The comparison starts on 2024-01-02, uses actual daily quotes for 563300.SH and 510300.SH, carries old positions overnight and assumes a 10 bp cost on each leg. The January–February 2024 event was given in the task. Historical data may be revised. ETF liquidity cannot be assumed for individual microcaps. For research only. No trading or investment advice.
