# 运行与源码导航

[返回项目](../README.md) · [实验设计](evaluation.md)

## 先跑合成测试

Python 3.10+、Git。建议使用独立虚拟环境。Windows 可在 WSL 运行 README 中的 POSIX 命令。

```bash
python3 -m pip install -r requirements-offline.txt
python3 -B -m unittest discover -s tests -p 'test_*.py' -q
```

基线快照共 104 项测试。测试只在临时目录构造 Git 历史并读取脚本回复，不评论真实 PR。首次安装依赖需要能访问包源。

## 一条证据如何被定位

1. [差异坐标](../adapter/diff_locations.py) 区分 old 和 new 侧，并保留重命名关系。[仓库读取](../adapter/repo_context.py) 要求唯一合并基点，限定目录，直接读取 Git 对象，不依赖工作区当前内容。
2. [上下文选择](../adapter/repo_review.py) 最多两轮选择、一次修订，共六次工具操作。单次读取最多 200 行，上下文限制为 24,000 字节和 6,000 个本地 tokenizer token。超限或引用无效时回退，轨迹保留失败原因。
3. [跨文件样例](../tests/test_repo_review_imports.py) 从 `consumer.ts` 的 `call({visible:false})` 出发，找到 `defs.ts` 中的函数和 `types/state.ts` 中的类型声明。断言检索结果恰好覆盖这三份文件，且引用带有提交和 blob 标识。这里测的是证据到达，不评估模型推理。
4. [四维契约](../adapter/evidence_contract_v2.py) 对每个主张检查代码事实、触发条件、潜在影响和反证。前三项获支持且有据排除反证，才标为 `verified`。前三项有一项被推翻且有定位反证，才标为 `rejected`。主张间结论不一致、维度未知或引用无效都保留为 `uncertain`。[局部引用 ID](../adapter/evidence_v2_pilot.py) 限制每个候选能引用的材料。

## 工程边界

本项目在 [PR-Agent](https://github.com/The-PR-Agent/pr-agent/tree/10f6429f22c2fafb54d54600085e299efbc8190e) 的审查流程上扩展检索、引用检查和证据核验，评测对接 [ReviewBench](https://github.com/review-bench/ReviewBench/tree/228f2a8d662c9c1c12d25757e23c52c9a6170d5a)。历史评测以 Docker 隔离审查和评分。公开快照不含容器部署、网关、第三方基准、历史记录或上游仓。

需要在线推理时，参考 [.env.example](../.env.example)，通过环境变量提供 HTTPS 兼容端点 `PR_REVIEW_ENDPOINT`、`PR_REVIEW_MODEL` 和 `OPENAI_API_KEY`。隔离网关另需明确授权及 `PRLAB_REVIEW_APPROVED=1`，在线调用可能产生费用。不要提交密钥。

[分词器许可](../configs/tokenizer-v41/LICENSE) 仅适用于对应分词器材料。[来源与校验值](../configs/tokenizer-v41/provenance.json) 说明本地计数的适用范围。

## 首页示例的完整命令

[离线脚本](demo.sh) 在仓库根目录执行以下命令。

```bash
PYTHONPATH=.:tests python3 -B -m unittest -v \
  test_repo_review_imports.ImportsTest.test_one_real_model_stage_contains_located_import_type_and_window \
  test_evidence_contract_v2.ContractTest.test_only_all_claims_refuted_with_located_counterevidence_remove
```
