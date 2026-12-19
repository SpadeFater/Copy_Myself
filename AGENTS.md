# Copy_Myself 项目规则

## 项目事实

- 安装：`python -m pip install -e .[dev]`
- 测试：`python -m pytest -v`；Rust：`cargo test --manifest-path rust/Cargo.toml`
- 编译检查：`python -m compileall -q .`；Rust 构建：`cargo build --release --manifest-path rust/Cargo.toml`
- GUI：`copy-myself-gui`（改 GUI 后必须实际启动窗口确认）
- 入口：CLI `copy-myself` / API `api.app:main` / GUI `gui.app:main` / 内置 MCP Rust 二进制 `copy-myself-builtin-mcp`（`rust/builtin_mcp`）
- 技能根目录：`D:\CodexPlace\skills`（见 `skills/catalog.py`）
- 其余开发约定见 `CONTRIBUTING.md`

## 模块化开发

- 所有功能必须进行模块化开发，每个功能必须放在其对应的功能模块中。
