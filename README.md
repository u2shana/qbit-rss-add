# qBittorrent RSS 下载规则批量添加工具

一个零第三方依赖（仅使用 Python 标准库与 `tkinter`）的 Windows 桌面小工具，用于向 qBittorrent 内置 RSS 下载规则配置文件 `download_rules.json` 批量快速追加规则。

## 使用方式

### 下载 `.exe` 直接运行（推荐）

- 前往 [GitHub Releases](https://github.com/u2shana/qbit-rss-add/releases) 下载 `qbit-rss-add.exe`，双击即可运行（无需安装 Python 环境）。
- 工具的订阅源预设、自定义规则模板（`app_config.json`）及自动备份目录（`backups\`）均保存在 `.exe` 同级目录。

### 从源码运行

- 双击 [启动工具.bat](启动工具.bat)（无黑框启动）
- 或命令行运行：`python main.py`

### 自行构建 `.exe`

需要已安装 `pyinstaller`，在项目根目录执行：

```powershell
pyinstaller --onefile --windowed --clean --name qbit-rss-add main.py
```

构建产物位于 `dist\qbit-rss-add.exe`（已通过 `.gitignore` 忽略，不会被 Git 追踪）。

## 主要功能

1. **自动检测 & 自定义路径**：启动时自动检测运行中的 qBittorrent、注册表安装信息（支持便携版 `profile\qBittorrent\config\rss\download_rules.json` 与默认 `%APPDATA%\qBittorrent\rss\download_rules.json`），也支持手动选择安装目录、配置目录或直接指定 `download_rules.json`。
2. **订阅源预设（`affectedFeeds`）持久化**：可预先新增、编辑、删除多条订阅源并保存至同目录 `app_config.json`，下次打开自动记住列表与勾选状态；也支持一键从同目录 `feeds.json` 导入现有订阅源。
3. **批量输入与预览确认**：每行输入一个作品名（自动去首尾空格、忽略空行和重复项），勾选需要绑定的订阅源，点击 **预览变更** 或 **新增规则**（`Ctrl+Enter`），确认弹窗可查看操作清单与生成的 JSON 示例。
4. **可编辑规则模板**：点击 **编辑规则模板** 可直接修改单条规则的 JSON 模板（不含作品名键）并持久化保存至 `app_config.json`，也支持一键 **重置为默认模板**。添加规则时自动将作品名写入键名与 `mustContain`、将勾选订阅源写入 `affectedFeeds`，保持 qBittorrent 的 4 空格缩进与空数组格式。
5. **查看、修改与还原现有规则**：路径识别后点击 **查看全部规则 (N)** 即可浏览、搜索当前 `download_rules.json` 中的全部规则（展示 `必须包含` / `必须不含`），直接编辑单条 JSON 并 **保存修改**（自动备份、支持重命名且保持原位置顺序），也可 **放弃编辑** 或点击 **还原历史版本...** 从本次打开时的原始快照或 `backups\` 历史备份中还原单条规则。
6. **安全写入**：写入前自动在 `backups\` 目录创建时间戳备份，使用临时文件原子替换防止文件损坏，并在检测到 `qbittorrent.exe` 运行时发出提示以免退出时被旧配置覆盖。
