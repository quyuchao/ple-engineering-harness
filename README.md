# PLE V7 · 单模型工程智能体

## 项目简介
任务级控制器将探索、首版交付、独立回读、改进、收尾分开。默认正式模型为 google-cloud/gemini-4-neon。工具只处理当前任务提供的资料，候选检查不是官方评分。

## 环境与依赖
使用官方 Google PLE Kit、Ubuntu 或 WSL、Docker、Python 3.12。依赖固定在 requirements.txt。图纸裁剪在题目容器中使用可用的 PyMuPDF 或 Pillow。模型端点不支持图像时使用文本和矢量工具。

## 安装
由 Kit 执行 submission.yaml 中的安装命令。独立单测可以在隔离的 Python 环境执行 `python -m pip install -r requirements.txt`。

## 运行与使用
在本目录执行 `python -B -m unittest discover -s tests -v`。从官方 Kit 目录运行以下命令，ENTRY 指向本目录在 Linux 文件系统上的副本。联网模型和裁判调用会消耗额度。

```bash
uv run python -m kit check "$ENTRY" --env-file local.env --cancel-test
uv run python eval/run.py "$ENTRY" --env-file local.env --trials 1 --attempts 1 --no-export --tasks "$DEV_TASK"
```

## 工具菜单

开局展示 bash、read_file、write_file、edit_file、engineering_review 和 skill。任务自带的应用工具另计。skill(topic="suggest") 获取当前题目的指南线索。skill(enable="search_evidence") 会在随后三轮显示检索参数。需要继续使用时可续期。用同一方式展开 requirements_board、record_evidence、physics_case、verify_engineering、build_delivery 和支持图像的模型上的 view_region。菜单只控制模型可见性，权限仍由任务环境和工具处理器控制。

遇到未解决的数值比较或必查工况，相关工具自动显示。进入准备交付阶段或已有受保护文件时显示 build_delivery。skill(topic="delivery") 获取完整生成器说明。关闭 ENABLE_SKILLS 后仍保留交付功能。候选发布后，结束前的另一个模型轮次可以触发自动文件回读，未通过的物理检查、缺件和恢复失败仍会阻止确认。

## 真实工况和能力边界

系统为单模型提供 40 项按需操作指南、7 个领域入口和 12 类物理复算。工程指南列出核对步骤，公式只能验证所输入的量。没有接入外部搜索、真实天气服务或在线事故库。现场条件和规范适用性应由题面、图纸和有依据的资料确定。

1. 调用 skill(topic="catalog") 查看指南。加载 wind、load_combinations、units 等流程。用 search_evidence 在项目内指定文件中按关键词定位段落，检查上下文、版本与适用条件。PDF 依赖任务侧 PyMuPDF，XLSX 依赖 openpyxl，扫描件需要查看原图。
2. 调用 skill(topic="physics") 查看计算列表。再次传入公式名查询所需输入、允许单位及计算边界。用 physics_case 传递原值、原单位、来源、适用工况及限值依据。温差使用 K 或 delta_degC。缺少输入为 unknown，维度不兼容时报错。
3. required 用于有依据的硬约束。sensitivity 用于探索假设，例如风速改变和设备停机。两者分开记账，假设不构成正式约束。覆盖新文件后，已登记的硬约束须从新文件取数复算，再由后续轮次 engineering_review 回读。文件摘要不能证明模型提取的参数正确，程序也不能保证所有应查工况均已登记。
4. 失败工况不会阻止保存首版。复核未完成时会拒绝正常结束，预算耗尽会返回 UNVERIFIED。重复两次交付错误时在剩余预算允许下重新开放资料工具。ENABLE_SKILLS=0 用于关闭新工具和提示的对照实验。
5. 复算覆盖动压、均布合力、单力矩、力的需求容量比、质量流率、恒定流量的蓄量变化、显热、泵输入功率、直流压降、电阻损耗、坡度和一维净距。已有 verify_engineering 额外支持正交三维路线、包围盒和平衡。没有实现自动规范认证、有限元求解器、瞬态仿真或全模型碰撞认证。

## 计算与交付

在 build_delivery 的 Python 生成器中，MODEL 只在本轮候选内有效。先声明预期工况、结果字段和要求。如果项目提供验证例，启用 verify 并先检查独立参考值。用 result 保存有限标量或具有明确形状的数组，再用 value 生成文件。bind 将结果绑定到工作簿单元格、CSV 行列、JSON 路径或带标签的文本数值，保存时重新核对文件。cite 把要求关联到具体文档、条款和版本。计算记录保存在任务临时目录，和最终交付包分开。

多份工况表全部为零、明确未完成的文字或已声明的工况缺失，会触发初稿保护和返修。真实零值可用 explain_zero 附计算依据，仍需人工或独立复核。数值或维度错误会阻止该候选替换已有文件。已保存文件和计算记录的摘要变化也会触发复查。求解器出现索引错误时，可继续调用调试工具。

检查覆盖取决于模型实际登记的输入、要求和数值绑定。文件检索只能提示条款位置和附近数值，需要核实适用性。复杂图纸、扫描件及完整工程求解仍由专门工具处理。不能据此推定所有工况在物理上均已满足。

## V7 工程检查

- requirements_board 从题面和传入的摘录提取可能的要求。offset 分页浏览。先登记文件，再对有约束表的目标传 rows，逐条提供 id、document、clause、revision、rule。仅确认过的记录会进入生成程序的 REGISTER，并与实际登记表核对。首版保存后可用 MODEL.plan 和 cite 扩展要求。
- 为每个设计使用独立 draft。仅当 ZIP 生成程序正常结束但缺文件时，缓存本次非空成员的摘要。相同目标、成员清单、条款和 draft 才能复用，下一轮逐个检查摘要。更换输入、设计或计算假设时必须换 draft，重复生成全部 MODEL 数据。工具无法推断所有语义变动。
- MODEL.limit 对所有已计划工况执行标量或数组逐元素检查。MODEL.shortlist 只比较所有工况均符合已声明限值的方案。传入值必须先统一单位。模型仍须独立求解、核实来源、回读文件，不得把筛选当作评分。

```python
MODEL.plan(["nominal", "peak"], ["travel"])
MODEL.limit("travel", lower=-2, upper=2, source="synthetic example, mm")
options = {"light": (10, {"nominal":{"travel":1}, "peak":{"travel":3}}),
           "stiff": (15, {"nominal":{"travel":1}, "peak":{"travel":2}})}
choice = MODEL.shortlist(options)["winner"]
assert choice == "stiff"
for case, values in options[choice][1].items():
    MODEL.result(case,"travel",values["travel"],"mm","synthetic fixture")
```

## 数据与输出
- 首版通过后，程序先保留备份，再要求后续轮次用 engineering_review 回读。可继续改进，不会因首版存在就直接发送 done。
- 轮数、输出和时间的消耗取最大比例。文件任务通常到 45% 提醒准备首版，72% 强调交付，80% 起加强复核。必要时可提前提示。控制器在交付阶段仍保留读写、计算和修复工具。
- build_delivery 在题目容器运行 Python。OUT 是独立目录。ZIP 按显式成员名打包，单文件写 TARGET。文件回读失败时拒绝替换。基础保护不覆盖任意脚本破坏备份、外部断电或超时清理。
- 方案比较先排除失败检查或检查覆盖退化，再比较提示数量、检查覆盖和同一目标。检查输入、证据与目标值需由模型据实提供。检查通过仅代表这些测试条件成立。
- 若连续 6 次提请结束且没有成功的工具反馈，或硬预算不足以继续，返回 UNVERIFIED。评测器取消优先。程序不伪造占位文件。正式产物只允许由 eval/run.py 生成。

## 目录结构
serve.py 对接模型、WebSocket 与 MCP。controller.py 控制阶段、候选和回滚。engineering.py 复算平衡、包围盒间距、直流电压降、限值和费用。vision.py 提供限尺寸页图。harness.py 复核模板、条款、单位与包结构。taskbridge.py 保留官方协议。src/physics.py 处理物理工况，src/skills.py 提供流程与文件检索。src/solution.py 管理求解结果与交付数值绑定，src/task_result.py 负责区分结构化返回值与诊断日志。tests/ 使用本地临时文件与模拟模型回答。

## 版本与变更
本版来自 V6。详见 CHANGELOG.md。本次修复只做离线回归，仍未生成定版 artifacts。
