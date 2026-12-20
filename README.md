# PLE V5 · 单模型工程智能体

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

## 真实工况和能力边界

系统为单模型提供 40 项按需操作指南、7 个领域入口和 12 类物理复算。工程指南列出核对步骤，公式只能验证所输入的量。没有接入外部搜索、真实天气服务或在线事故库。现场条件和规范适用性应由题面、图纸和有依据的资料确定。

1. 调用 engineering_skill(topic="catalog") 查看指南。加载 wind、load_combinations、units 等流程。用 search_evidence 在项目内指定文件中按关键词定位段落，检查上下文、版本与适用条件。PDF 依赖任务侧 PyMuPDF，XLSX 依赖 openpyxl，扫描件需要查看原图。
2. 调用 engineering_skill(topic="physics") 查看计算列表。再次传入公式名查询所需输入、允许单位及计算边界。用 physics_case 传递原值、原单位、来源、适用工况及限值依据。温差使用 K 或 delta_degC。缺少输入为 unknown，维度不兼容时报错。
3. required 用于有依据的硬约束。sensitivity 用于探索假设，例如风速改变和设备停机。两者分开记账，假设不构成正式约束。覆盖新文件后，已登记的硬约束须从新文件取数复算，再由后续轮次 engineering_review 回读。文件摘要不能证明模型提取的参数正确，程序也不能保证所有应查工况均已登记。
4. 失败工况不会阻止保存首版。复核未完成时会拒绝正常结束，预算耗尽会返回 UNVERIFIED。重复两次交付错误时在剩余预算允许下重新开放资料工具。ENABLE_SKILLS=0 用于关闭新工具和提示的对照实验。
5. 复算覆盖动压、均布合力、单力矩、力的需求容量比、质量流率、恒定流量的蓄量变化、显热、泵输入功率、直流压降、电阻损耗、坡度和一维净距。已有 verify_engineering 额外支持正交三维路线、包围盒和平衡。没有实现自动规范认证、有限元求解器、瞬态仿真或全模型碰撞认证。

## 计算与交付

在 build_delivery 的 Python 生成器中，MODEL 只在本轮候选内有效。先声明预期工况、结果字段和要求。如果项目提供验证例，启用 verify 并先检查独立参考值。用 result 保存有限标量或具有明确形状的数组，再用 value 生成文件。bind 将结果绑定到工作簿单元格、CSV 行列、JSON 路径或带标签的文本数值，保存时重新核对文件。cite 把要求关联到具体文档、条款和版本。计算记录保存在任务临时目录，和最终交付包分开。

多份工况表全部为零、明确未完成的文字或已声明的工况缺失，会触发初稿保护和返修。真实零值可用 explain_zero 附计算依据，仍需人工或独立复核。数值或维度错误会阻止该候选替换已有文件。已保存文件和计算记录的摘要变化也会触发复查。求解器出现索引错误时，预算允许下恢复调试工具。

检查覆盖取决于模型实际登记的输入、要求和数值绑定。文件检索只能提示条款位置和附近数值，需要核实适用性。复杂图纸、扫描件及完整工程求解仍由专门工具处理。不能据此推定所有工况在物理上均已满足。

## 数据与输出
- 首版通过后，程序先保留备份，再要求后续轮次用 engineering_review 回读。可继续改进，不会因首版存在就直接发送 done。
- 预算取轮数、已报告输出、时间消耗三者的最大比例。30% 仍缺文件时收窄工具，每四轮保留一次恢复机会，最后 3% 除特殊阻塞外只做交付。80% 以后优先收尾。纯文本或应用内任务不会仅因缺 ZIP 被强制打包。
- build_delivery 在题目容器运行 Python。OUT 是独立目录。ZIP 按显式成员名打包，单文件写 TARGET。文件回读失败时拒绝替换。基础保护不覆盖任意脚本破坏备份、外部断电或超时清理。
- 方案比较先排除失败检查或检查覆盖退化，再比较提示数量、检查覆盖和同一目标。检查输入、证据与目标值需由模型据实提供。检查通过仅代表这些测试条件成立。
- 若连续 6 次提请结束且没有成功的工具反馈，或硬预算不足以继续，返回 UNVERIFIED。评测器取消优先。程序不伪造占位文件。正式产物只允许由 eval/run.py 生成。

## 目录结构
serve.py 对接模型、WebSocket 与 MCP。controller.py 控制阶段、候选和回滚。engineering.py 复算平衡、包围盒间距、直流电压降、限值和费用。vision.py 提供限尺寸页图。harness.py 复核模板、条款、单位与包结构。taskbridge.py 保留官方协议。src/physics.py 处理物理工况，src/skills.py 提供流程与文件检索。src/solution.py 管理求解结果与交付数值绑定，src/task_result.py 负责区分结构化返回值与诊断日志。tests/ 使用本地临时文件与模拟模型回答。

## 版本与变更
本版来自 V4。详见 CHANGELOG.md。本次修复只做离线回归，仍未生成定版 artifacts。
