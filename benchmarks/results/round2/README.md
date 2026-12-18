# 第二轮评测：证据分层

## 实际结果

- 原 120 题和历史报告不变。固定 Git 快照 `9d07746` 在独立目录复跑：4 个评测测试通过；C 留出集 60 题中 27 SQL 执行正确、6 正确报告不支持，合计 33/60；零模型调用。按题类给 C 输入已知结构化计划，只验证编译和执行子集，不能代表中文 NL 准确率。
- 本轮固定业务时钟 2027-01-15、随机种子 1729／20261218／20270115、10／40／150 表各三档，题库版本 `trade-v1-unchanged`。九套环境各核对全部 120 条，合计 1,080 条参考核对通过；判拒和澄清是离线契约，不等价于执行 SQL。
- C 在 9 套环境各为 27 道执行正确、6 正确不支持、合计 33/60；不与 A／B／D 混算。“含已验证模板”单列 54/54，未裁剪的合成订单库存有多个员工，取值取决于宿主绑定。每条还验证标点空白等价变体和缺身份澄清，零模型调用；不从这个子集推断其他业务范围。
- A 真正安装并走 Vanna 2.0.2 legacy 提示生成、SQL 提取；B 直接生成；D 走当前 N2SQL。各三例正常库存查询以固定模型替身实测，SQLite 受控执行对账成功，只证明线路可执行。独立回归另验证两笔同金额明细／三笔回款、退货、无回款、跨年和错误不从评测分母删除。
- 未获得已授权可控的**真实模型端点**；未执行 A／B／D 实模开发集与留出集，实模准确率、模型耗时、token、成本、“Vanna 对而 N2SQL 错”均**未测**，不能判断不低于 Vanna 的验收线。该结论不是两个模型成绩相同，也不是零失败。
- 本轮私有临时 AF_UNIX 最小预检实际返回 `PermissionError: [Errno 1] Operation not permitted`；未重试绕过。上一轮 PG 16.2、MySQL 8.4.9 可初始化但无法启动私有 socket，MySQL 5.7 未获取运行证据。三个版本本轮均无原生 SQL 结果。SQLite 转译证据单列。原生启动器加入原生参数绑定、权限、金额聚合、跨年日期、联合查询、语句超时和截断用例，仅做过语法及静态检查，未记为运行通过。

## 公平口径

第二轮 A／B／D 使用同一模型版本、温度 0、题库、业务时钟、合成数据、权限、零示例、零模板和零重试预算。各策略可自行安排授权字典及规则的检索和上下文，但不能给某组增加业务事实。A 的 Vanna 2.0.2 legacy 使用词法召回，不等价于案上现有 PGVector 向量路径；不得把这个实验包装成生产等价性。B 用同一授权字典直接生成；D 自行发现授权资产、构建上下文。本人任务三组使用同样按宿主人员映射裁剪的合成读库，不把员工编号写进问题或交给模型。D 若没有可信的本人模板而澄清，照样按事先标准记入分母。已验证模板整链不进入纯生成成绩。

在成功实测后，逐条记录问题、权限标签、候选与实际表、标准行为、实际结果、错误类别、是否截断、首次／最终正确、调用次数、token、运行时间、重试。耗用金额无计价数据则为空；A 对 D 错按同一 case ID 逐题列出并标记可观察原因，不把自动标签当根因分析。

## 复现

在已安装当前核心包的环境，运行离线证据：

```bash
python -m benchmarks.evaluators.round2_offline --output /tmp/n2sql-round2-offline.json
python -m unittest discover -s tests/benchmark -v
```

经授权再配置同一个模型的稳定版本 ID、兼容 URL、可选密钥，独立环境安装 `benchmarks/baselines/vanna-requirements.txt` 与核心包。密钥由外部环境注入，不能写入仓库或报告。先开发集，固定配置后只跑留出集：

```bash
python -m benchmarks.evaluators.round2 --split development --allow-configured-model --output /tmp/n2sql-dev.json
python -m benchmarks.evaluators.round2 --split holdout --allow-configured-model --output /tmp/n2sql-holdout.json
```

每次默认跑三种子，留出集每组有 180 道次，三组最多 540 次模型调用；确认实际请求预算后才运行。未配置或未显式允许会直接退出。原生数据库使用 `bash scripts/benchmark_native.sh postgres|mysql <该版本数据库bin目录> <装有 psycopg 或 pymysql 的测试Python>`；只启动独立临时库，不使用已有库。
