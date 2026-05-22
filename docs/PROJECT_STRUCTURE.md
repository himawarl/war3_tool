# 项目结构规划

这个项目定位为 Python 桌面工具集：主应用只负责窗口、导航、配置和工具注册；每个工具模块独立放在 `src/war3_tool/tools/<tool_id>/` 下。

## 推荐 skill

- `python-development-python-scaffold`：最适合当前阶段，用来建立现代 Python 项目的 `src/` 布局、测试、格式化和配置。
- `python-packaging`：用于把桌面应用做成可安装包，并提供 `war3-tool` 命令入口。
- `app-builder`：可作为后续新增复杂工具模块时的需求拆解参考。

本地没有专门的 Python 桌面 GUI skill。桌面框架建议选 `PySide6`，理由是 Windows 体验稳定、控件完整、适合长期扩展，许可也比 PyQt 更适合普通项目。

## 目录职责

```text
war3_tool/
  pyproject.toml
  README.md
  docs/
    PROJECT_STRUCTURE.md
  packaging/
    pyinstaller/
      war3_tool.spec
  scripts/
    build_icon.py
    new_tool.py
  src/
    war3_tool/
      app.py
      __main__.py
      core/
        config.py
        logging.py
        paths.py
        registry.py
        theme.py
        tool.py
      resources/
        icons/
          app.svg
          app.ico
        styles/
          app.qss
      ui/
        dialogs.py
        main_window.py
      tools/
        example/
          manifest.py
          panel.py
      resources/
        styles/
          app.qss
  tests/
    test_registry.py
```

## 新增工具模块约定

每个工具一个目录，至少包含：

- `manifest.py`：声明工具 id、标题、描述、分类和排序。
- `panel.py`：提供 `create_panel() -> QWidget`，返回这个工具的 UI。

`tools/example` 只作为复制参考，`manifest.hidden=True`，不会出现在主界面。

推荐结构：

```text
src/war3_tool/tools/map_info/
  __init__.py
  manifest.py
  panel.py
  service.py
  models.py
```

`panel.py` 只处理界面交互；文件解析、格式转换、业务规则放进 `service.py`，这样后续测试和复用都轻松。

## 后续扩展方向

- 工具数据统一放到用户目录 `~/.war3_tool`。
- 日志统一写入 `~/.war3_tool/logs/war3_tool.log`，便于排查桌面端问题。
- 复杂工具使用 `service.py` 加 `tests/tools/<tool_id>/`。
- 工具界面优先使用全局 QSS 和主题 token，不在单个工具里硬编码大面积颜色。
- 应用默认深色主题，用户在右上角切换 Light/Dark 后会保存到本机设置。
- 需要打包 exe 时优先用 PyInstaller，保留 `.spec` 模板但不提交生成产物。
- 如果未来工具很多，可以在 `manifest.py` 增加图标、权限、标签、快捷键字段。
