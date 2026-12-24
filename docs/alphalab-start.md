# AlphaLab 本地使用与开发

[V7.0 智能选股](http://127.0.0.1:19899/app/#/picks) · [多维选股、模拟卖出与对照实验](alphalab-v6.md)

第五版入口为 [模拟与监控](http://127.0.0.1:19899/app/#/pilot)，详见 [第五版使用说明与可选服务](alphalab-v5.md)。

第四版入口为 [自主研究](http://127.0.0.1:19899/app/#/loop)，详见 [多轮实验与可选容器复核](alphalab-loop.md)。

第三版入口为 [协作研究室](http://127.0.0.1:19899/app/#/team)，详见 [自然语言研究、代码生成与模型配置](alphalab-team.md)。

## 本机启动

从项目根目录运行。当前目录已经创建 .venv 并构建前端。服务已启动时可直接打开 [因子研究实验室](http://127.0.0.1:19899/app/#/lab) 或 [CSV 周期分析](http://127.0.0.1:19899/app/#/horizons)。要重启，先关闭自己启动的服务，再从 PowerShell 执行下列命令。

```powershell
Set-Location -LiteralPath E:\wjy\AlphaLab
$env:PYTHONUTF8 = "1"
$env:LITELLM_LOCAL_MODEL_COST_MAP = "True"
.\.venv\Scripts\python.exe -m rdagent.log.server.app --host 127.0.0.1 --port 19899
```

前台运行时按 Ctrl+C 停止。服务只供本机开发。不要暴露到公网。前端和 API 同源，无需单独启动 Vite。上游 Vue Playground 未构建。

## 第二版 · 历史行情研究

默认选用沪深 300 历史成分。选择动量、反转或低波动，设定回看期与评价周期，点「运行研究」。下方显示上次完成的报告，报告标题和时间对应实际使用的参数。切换下拉选项后需运行才会更新报告。可从最近 20 份报告中打开历史结果，用「原快照复跑」重新计算，用「导出报告」保存 JSON。报告含两段逐日序列、数据来源、原快照摘要、参数与规则版本，不附带原始行情。快照和报告保存在 git_ignore_folder/alphalab，均排除在 Git 之外。复跑需要保留本地 prices 文件，算法与依赖按当前环境执行。

本机已校验并解包 [2026-12-21 社区快照](https://github.com/chenditc/investment_data/releases/tag/2026-12-21)，归档 SHA-256 为 3d90ff535eba8ce16ba46e257d2345ff886cd0d93da5a8a3a4aa6d596e90aa69。启动时优先读取显式 QLIB_PROVIDER_URI，否则本机模块入口会使用 git_ignore_folder/market/qlib_bin。左侧行情范围表示 Qlib 全库，实验室使用构建时末尾 500 个交易日的独立切片。

同步或更换 Qlib 数据后，在项目根目录执行下列命令重新生成研究快照，然后刷新页面。新环境需先将包含 calendars、instruments 和 features 的 Qlib 数据准备在相应目录。如果另选数据目录，将命令末尾替换为该目录。

```powershell
.\.venv\Scripts\python.exe -m rdagent.log.server.lab_qlib git_ignore_folder/market/qlib_bin
```

「固定 16 股」为单独的对照池。选择后可请求腾讯前复权日线，排除北京时间当日记录。单只获取失败、日期不一致或数据格式异常时保留旧快照。手选标的存在选择偏差，不作指数替代。数据仅供本地研究，拉取和使用须遵守各来源条款。

本机验证记录为 20 日价格动量、5 日评价。沪深 300 快照覆盖 2024-11-29 至 2026-12-21，累计涉及 385 个标的，期末 300 个。研究期 324 个有效日，验证期 144 个有效日。Rank IC 均值分别为 0.0023 和 −0.0623。均值的符号变化不等于显著性结论，也不代表交易收益。界面显示的节点均为确定性 Python 函数，不调用大模型或提交交易。

## 第一版 · CSV 验证

1. 打开「因子周期分析」。默认载入固定种子的合成面板，包含 24 个虚构标的和 200 个工作日，人工注入弱相关信号。日期未按交易所节假日调整。
2. 下载样例 CSV，查看四列格式。每个日期和标的只允许一行。日期为 YYYY-MM-DD，instrument 保留前导零，close 为正且复权口径一致，factor 必须是信号日已知的有限值。不要混用市场日历。
3. 用「导入 CSV」读取本地数据。UTF-8 文件上限 4 MiB，日期和标的各限 10000 个，两者乘积上限 100 万。上传只用于本地请求计算，应用不留存原文件。输入错误不会触发样例回填。
4. 读取表格，点击图例开关曲线。收益标签为 close[T+1+N] / close[T+1] − 1，N 分别取 1、5、10 和 20。T 为信号日，日期按面板并集排序。如果整天行情均缺失，程序无法恢复该交易日。跨停牌缺失不向后补价。
5. 每日按标的计算 Pearson IC 和并列取平均排名的 Spearman Rank IC，等权平均有效日期。任一侧没有变化或配对少于 6 个就跳过当天。各周期尾部、可用日期与样本数会不同。横线表示无有效值。这里没有模拟手续费、成交、建仓与调仓，不能据此推断实盘收益。

## 新环境与验证

首选 Windows x64、Python 3.11、uv、Node 22 以上和 npm。本机运行时使用 Node 26。新环境从项目根目录执行下面的步骤。已有环境可直接运行最后一行。

```powershell
uv venv --python 3.11 .venv
uv pip install -r requirements/alphalab-win-py311.txt
npm.cmd --prefix studio ci --ignore-scripts --no-fund --no-audit
.\.venv\Scripts\python.exe scripts/check_alphalab.py
```

检查程序在项目 .cache 下创建独立测试临时目录。检查项包括新增 Python 文件的 Ruff 格式和规则、Studio 与因子周期测试、前端 Vitest、TypeScript 和 Vite 生产构建。上游其他场景未纳入此检查。前端开发可另起终端执行 `npm.cmd --prefix studio run dev`，后端端口保持 19899。

## 代码规范

- 计算、HTTP 接口和展示分别维护在 [horizons.py](../rdagent/log/server/horizons.py)、[horizon_api.py](../rdagent/log/server/horizon_api.py) 和 [HorizonsPage.tsx](../studio/src/pages/HorizonsPage.tsx)。计算函数不调用模型，不访问网络，不写文件。
- Python 使用 UTF-8、4 空格、类型注解和 Ruff。由 [检查脚本](../scripts/check_alphalab.py) 统一执行新模块规则，行宽 120。修改上游文件保持原风格，避免全库自动重排。新增模块应加入 TARGETS 并补测试。
- 前端使用 TypeScript，保留原有 API 客户端、工作区切换和中英文词典。分别处理加载中、无有效观察和失败。每项研究指标必须能解释输入数据、时点、分母和无效值处理。
- 变更计算规则时先写手算或固定输入的反例。测试不得依赖个人行情、网络和付费密钥。当前用例覆盖时间错位、无变异、缺失标的、并列排名、负信号、上传与格式错误。
- 每个新依赖说明用途、替代方案、运行成本和退出条件，参见 [技术决策记录](alphalab-decisions.md)。不要提交本地令牌、交易数据、模型产物、虚拟环境或构建缓存。

## 上游范围与限制

基于 [mailbobg/3rdmind](https://github.com/mailbobg/3rdmind/tree/b176352123b79fd1893d89c8a06bab2f6a73239b) 的 GitHub 源码归档，保留 [Apache-2.0](../LICENSE) 与 [RD-Agent MIT](../LICENSE.RD-Agent) 文件。归档 SHA-256 为 `1a79aface0c5136146718359e0dff2eb3e5128f8e8a97d3048efa8c3ff065208`。本地仓库由归档初始化，没有上游 Git 提交历史。

第一版修改包括增加周期分析模块、注册路由、更新导航与图表说明、窄屏布局、调整离线测试夹具和补充文档。不改原版训练标签、回测规则和单因子缓存。上游研究功能见 [中文说明](../README.zh-CN.md)。原有 AI 研究功能仍需另行配置模型和安全执行环境。Windows 不使用 POSIX 权限位，当前测试核对密钥不会从 API 返回，未验证本地文件的 Windows ACL。建议使用单独进程环境变量，避免在页面保存密钥。未配置受限沙箱前不要运行模型生成的代码。当前未接入实盘。
