# 开发记录

[返回项目](../README.md) · [运行当前版本](guide.md)

第二轮检索碰到 `getattr(api, name)` 时，怎样判断 `name` 指向哪个函数？先看[常量拼接与重赋值的回归测试](https://github.com/rexwhg/PR-Review-Agent/commit/d326886ba6e799b3decbe71e7e213502ec53210c)。再看[源码被压缩到只剩索引时的回退逻辑](https://github.com/rexwhg/PR-Review-Agent/commit/214ae5ce1bb386d55f07ec3f7adb65ed117f7075)，了解为什么系统会保留原审查意见。

## 逐次改动

点击提交号查看代码和测试差异。日期按原作者所在时区显示。

| 作者日期 | 提交 | 改动 |
| --- | --- | --- |
| 2026-12-07 | [`19740835`](https://github.com/rexwhg/PR-Review-Agent/commit/197408357fa87eb6d22d014f8be78a088aa423b4) | 按版本读取仓库上下文，检查审查意见的源码引用 |
| 2026-12-12 | [`be29c560`](https://github.com/rexwhg/PR-Review-Agent/commit/be29c560bad5825dfd16858950254c67529286d4) | 用合成 Git 仓库比较第二轮检索，追踪 Python 补丁指向的定义 |
| 2026-12-15 | [`d326886b`](https://github.com/rexwhg/PR-Review-Agent/commit/d326886ba6e799b3decbe71e7e213502ec53210c) | 解析常量拼接的属性名，补测重赋值和歧义情况 |
| 2026-12-24 | [`aced9111`](https://github.com/rexwhg/PR-Review-Agent/commit/aced91118519df2095efe88bb5aa166f30d9c6db) | 在固定 token 预算下保留源码证据，测试超限回退 |
| 2026-12-24 | [`214ae5ce`](https://github.com/rexwhg/PR-Review-Agent/commit/214ae5ce1bb386d55f07ec3f7adb65ed117f7075) | 只剩索引、看不到源码时保留原审查意见 |
| 2026-12-24 | [`11a850b1`](https://github.com/rexwhg/PR-Review-Agent/commit/11a850b170681d11563572252dd1f71ab09d8511) | 修复 f-string 边界，用相同样例对比三种压缩策略 |
| 2026-12-24 | [`19c49c0c`](https://github.com/rexwhg/PR-Review-Agent/commit/19c49c0cc0c03c396b505f6495cb29a352201ab2) | 截断字符串后保留函数签名，统计配对样例的目标行保留数 |

## 迁移范围

2026 年 12 月 28 日整理了 7 笔开发记录。每笔对应一次实际提交，保留作者时间、提交时间和各自的时区。个人邮箱已隐藏，开发环境的通用署名沿用项目名。筛选文件、改写提交说明和替换服务配置后，提交号随之改变。

历史版本包含 Python 静态绑定和合成回放脚本。公开主线把压缩测试需要的辅助函数放在测试脚本旁，单独运行时无需检出旧版本。

这里只收录选定的源码、离线测试和配套资源。依赖私有运行记录的部分已移除。中间版本保留了当时尚未修好的问题，复现当前结果请使用 `main`。
