---
name: doc-guard
description: 文档卫士 — 代码变更后比对中英文 README，过期就改，一致就说明
---

## doc-guard

用户说「验证说明书」，或这次改动了用户能看到的程序行为时，按下面的顺序做。

### 步骤 1：看这次动了什么

```bash
git diff HEAD --name-only
git diff HEAD -- README.md README.en.md | head -80
```

同时记下这次对话里已经改过的文件。

### 步骤 2：读文档

两份都要读：

- `README.md`（简体中文，仓库首页）
- `README.en.md`（英文）

`README.zh.md` 只是跳转页，指向上面两份，不用改。

重点看这些还存在的章节，不要去找已经删掉的「核心特性表格 / 菜单展示 / 工作流程图 / README 更新日志」：

- 项目名和命令名
- 下载（唯一入口是 `https://github.com/mi179/campusnet-guard/releases/latest`）
- Windows 快速开始和 GUI 页面
- Linux、macOS
- CLI 命令表
- 发布包说明（含 OpenWrt 不打包）
- 前身仓库说明

用户能感知的行为还要对照 `docs/PROJECT_CONTEXT.md`、`docs/LINUX_USAGE.md` 和 `site/index.html`。下载页不能再指向已删除的滚动 `latest` 标签工作流。

### 步骤 3：和代码比对

| 比对项 | 对照 |
|--------|------|
| CLI 子命令 | `src/cyber_lobster/cli.py` 里 `build_parser()` 注册的命令和别名 |
| 终端菜单 | `src/cyber_lobster/menu.py` 里实际打印的选项 |
| 版本号 | `src/cyber_lobster/__init__.py` 的 `__version__` 和 `pyproject.toml` 的 `version` |
| 安装包文件名 | `release.yml` 上传的文件，而不是旧的 `cyber-lobster.exe` |
| 配置路径 | `src/cyber_lobster/config.py` 的默认目录；旧的 `~/.cyber_lobster_config.json` 只算迁移来源 |
| 本次新增行为 | README 中英两边是否都写到了 |

判定：

- 中英两边都和代码一致 → 【文档完美同步】
- 有过期描述、缺了新行为、或两边互相矛盾 → 【文档已过期】

### 步骤 4：改或不动

文档已过期：改正 `README.md` 和 `README.en.md` 里过期的句子，缺的功能补上，版本号两边对齐。然后说明改了哪几处。

文档完美同步：不改文件，直接说明代码和说明书一致。
