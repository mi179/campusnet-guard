---
name: release
description: 版本发布 — 整理差异、对齐文档、提升版本、推送 v* 标签，由 Release 工作流上传安装包
---

## release

用户说「执行 release」或「帮我发个新版」时才做。没有这句话不要打标签，也不要改版本号。

### 步骤 1：整理自上一个稳定标签以来的提交

```bash
git log "$(git describe --tags --abbrev=0 --match 'v[0-9]*' --exclude '*-*' 2>/dev/null || git rev-list --max-parents=0 HEAD)"..HEAD --oneline --no-decorate
```

按提交说明归类，不要把预发布标签（名字里有连字符）当成上一个正式版：

- 新增功能（feat）
- 修复（fix）
- 重构（refactor）
- 文档（docs）

### 步骤 2：对齐文档

README 已经存在，而且有中英两份。不要新建一份模板，也不要在 README 末尾追加「更新日志」章节；正式说明由 GitHub Release 生成。

若这次改了用户能看到的行为、命令或安装包名字，按 [doc-guard.md](doc-guard.md) 更新 `README.md` 和 `README.zh.md`。同时改 `docs/PROJECT_CONTEXT.md` 里的当前版本和发布约定。

特性说明只写代码里还有的行为。命令表必须和 `src/campusnet_guard/cli.py` 的 `build_parser()` 一致。

### 步骤 3：提升版本号

默认只加补丁号，例如 `0.1.6` → `0.1.7`。只有用户明确要求时才改次版本或主版本。不要把 `0.1.x` 加成 `0.2.0` 还称作小版本。

两处一起改：

- `src/campusnet_guard/__init__.py` 的 `__version__`
- `pyproject.toml` 的 `version`

### 步骤 4：提交并推送标签

稳定标签形如 `v0.1.7`，不要加连字符。连字符标签会被 Release 工作流标成 prerelease，并且不会成为 GitHub Latest。

标签打在已经进入 `main` 的提交上。只暂存这次发布相关的文件。不要提交 `config.json`、密钥、抓包或真实校园账号。

```bash
git add src/campusnet_guard/__init__.py pyproject.toml README.md README.zh.md docs/PROJECT_CONTEXT.md
git commit -m "chore: release vX.Y.Z"
git tag vX.Y.Z
git push origin vX.Y.Z
```

推送这个标签就会触发 `.github/workflows/release.yml`。工作流用 Actions 自带的 `GITHUB_TOKEN` 创建 Release 并上传安装包。推送标签用的是执行人自己的 Git 凭据。remote 没有内置 token，不要把 token 写进 remote URL，也不要假设推送不需要认证。

不要用 `git push origin main --tags` 当发布手段。推 `main` 只跑 CI，不会创建 Release，也不会再移动滚动 `latest` 标签。

### 步骤 5：核对 Release

工作流成功后，检查该标签的 Release 是否包含：

- `campusnet-guard-windows.zip` 和 `.sha256.txt`
- `campusnet-guard_all.deb` 和对应 sha256
- `campusnet-guard-macos-apple-silicon.dmg` / `.zip`
- `campusnet-guard-macos-intel.dmg` / `.zip`

稳定标签的 `make_latest` 为 true，下载页 <https://github.com/mi179/campusnet-guard/releases/latest> 应指向它。OpenWrt 没有包，不要在说明里写成已发布。

可以在终端打印一段给维护者看的摘要，但网页上的附件以工作流上传的为准，不要再手工上传 `cyber-lobster.exe`。
