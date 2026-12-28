<picture>
  <source media="(max-width: 650px)" srcset="docs/visual/hero-small.png">
  <img src="docs/visual/hero.png" alt="PR-Agent × ReviewBench · 仓库级源码检索与审查意见核验" width="100%">
</picture>

我为开源 **PR-Agent** 增加了仓库级检索和反证核验。系统沿导入关系追到定义，把每条引用固定到 Git 版本、文件与行号。只有反证推翻全部主张，才撤回整条意见。

[离线运行](#离线运行) · [核验案例](#一条意见两个主张) · [实验范围](docs/evaluation.md) · [源码](docs/guide.md) · [开发记录](docs/history.md)

## 同名方法，调用了哪一个？

120 个合成 Python 仓库，同为 6,000 token 上限。历史固定版中，字面搜索命中 103/240 行，静态绑定命中 232/240 行，**目标行命中率从 42.9% 提高到 96.7%**。修复动态属性解析后，同集命中 240/240 行。

<picture>
  <source media="(max-width: 650px)" srcset="docs/visual/retrieval-small.png">
  <img src="docs/visual/retrieval.png" alt="历史合成实验。干扰数 0、8、64、128 时，字面搜索各命中 51、51、1、0 行，静态绑定均命中 58 行，每档 60 行。" width="100%">
</picture>

图中两组误选从 364 行降至 0 行。这里测的是源码能否进入审查上下文，[不同版本分开计分](docs/evaluation.md)。公开仓提供跨文件检索与核验测试，未打包历史 Python 专项基准。

## 压缩上下文会丢掉哪些证据？

五个合成文件各有一处候选问题。把修订阶段的源码预算限制在 2,400 token 后，按证据压缩保留了全部 10 行目标源码，保留开头记录和保留末尾记录各保留 4 行。扩大到 18 组回放后，按证据压缩也多拒绝了 1 组。这个选项默认关闭。[查看完整对照与复现命令](docs/guide.md#复现证据压缩)

## 从补充上下文到撤回意见

<picture>
  <source media="(max-width: 650px)" srcset="docs/visual/architecture-small.png">
  <img src="docs/visual/architecture.png" alt="从 Git 变更定位到有预算的源码检索、候选修订和四维证据核验。无效引用或超限触发回退。" width="100%">
</picture>

[读取 Git 对象](adapter/repo_context.py) 固定证据版本，[映射改动行](adapter/diff_locations.py) 处理旧行、新行和重命名。[核验器](adapter/evidence_contract_v2.py) 检查引用是否来自已提供的源码片段，并用确定性规则合并各项判定。

## 一条意见，两个主张

[这条合成测试](tests/test_evidence_contract_v2.py) 里，两个主张的触发条件都被源码推翻。只移除第二个主张的反证引用，其他字段不变。整条意见从 `rejected` 变成 `uncertain`，留给人复核。

<picture>
  <source media="(max-width: 650px)" srcset="docs/visual/case-small.png">
  <img src="docs/visual/case.png" alt="两处反证引用都在时，导出 0 条意见。缺少第二处引用时，保留 1 条待核意见。" width="100%">
</picture>

另一个问题是多查一次值不值得。14 条开发记录里，级联复核比局部分类多用 41,515 个已报告 token。补测后，两组判定一致，含弃判。[查看用量与样本重复情况](docs/evaluation.md#分类器用量)

## 离线运行

在仓库根目录执行。需要 Python 3.10+、Git 和 POSIX shell，首次安装依赖后，无需 API Key 或 GPU。

```bash
python3 -m pip install \
  -r requirements-offline.txt
sh docs/demo.sh
```

预期为 `Ran 2 tests` 和 `OK`。第一项从临时 Git 仓库取回三个 TypeScript 文件，第二项重放上面的判定变化。两项使用脚本回复。

[完整回归与配置](docs/guide.md) · [上游 PR-Agent](https://github.com/The-PR-Agent/pr-agent) · [ReviewBench](https://github.com/review-bench/ReviewBench) · [分词器许可](configs/tokenizer-v41/LICENSE)

[![CI](https://github.com/rexwhg/pr-review-agent/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/rexwhg/pr-review-agent/actions/workflows/ci.yml)
