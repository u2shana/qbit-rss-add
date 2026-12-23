"""Core logic for qBittorrent RSS download_rules.json batch management."""

from __future__ import annotations

import copy
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Any

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows fallback
    winreg = None  # type: ignore[assignment]


DEFAULT_FEED_URL = "https://acg.rip/team/173.xml"
DEFAULT_FEED_NAME = "ANi (acg.rip)"

DEFAULT_RULE_TEMPLATE: dict[str, Any] = {
    "addPaused": None,
    "affectedFeeds": [],
    "assignedCategory": "",
    "enabled": True,
    "episodeFilter": "",
    "ignoreDays": 0,
    "lastMatch": "19 Dec 2026 15:01:00 +0000",
    "mustContain": "",
    "mustNotContain": "",
    "previouslyMatchedEpisodes": [],
    "priority": 0,
    "savePath": "",
    "smartFilter": False,
    "torrentContentLayout": None,
    "torrentParams": {
        "category": "",
        "download_limit": -1,
        "download_path": "",
        "inactive_seeding_time_limit": -2,
        "operating_mode": "AutoManaged",
        "ratio_limit": -2,
        "save_path": "",
        "seed_mode": False,
        "seeding_time_limit": -2,
        "share_limit_action": "Default",
        "share_limits_mode": "Default",
        "ssl_certificate": "",
        "ssl_dh_params": "",
        "ssl_private_key": "",
        "tags": [],
        "upload_limit": -1,
    },
    "useRegex": False,
}

# Candidate relative paths from a qBittorrent install or config root directory.
_RELATIVE_RULE_CANDIDATES: tuple[tuple[str, ...], ...] = (
    ("download_rules.json",),
    ("rss", "download_rules.json"),
    ("config", "rss", "download_rules.json"),
    ("qBittorrent", "rss", "download_rules.json"),
    ("qBittorrent", "config", "rss", "download_rules.json"),
    ("profile", "qBittorrent", "config", "rss", "download_rules.json"),
    ("profile", "qBittorrent", "rss", "download_rules.json"),
    ("profile", "config", "rss", "download_rules.json"),
    ("profile", "rss", "download_rules.json"),
)


@dataclass(frozen=True)
class DetectedPath:
    rules_path: Path
    install_dir: Path | None
    source: str
    exists: bool


@dataclass(frozen=True)
class FeedItem:
    name: str
    url: str


@dataclass
class AppConfig:
    qbit_path: str = ""
    feeds: list[FeedItem] = field(default_factory=list)
    selected_feed_urls: list[str] = field(default_factory=list)
    duplicate_strategy: str = "skip"  # "skip" | "overwrite"
    create_backup: bool = True
    rule_template: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULT_RULE_TEMPLATE))


@dataclass(frozen=True)
class ParsedTitles:
    titles: list[str]
    blank_count: int
    duplicate_count: int


@dataclass(frozen=True)
class RuleAction:
    title: str
    action: str  # "add" | "overwrite" | "skip"


@dataclass(frozen=True)
class BatchPreview:
    rules_path: Path
    file_exists: bool
    existing_count: int
    actions: list[RuleAction]
    to_add: list[str]
    to_overwrite: list[str]
    to_skip: list[str]
    affected_feeds: list[str]
    sample_json: str


@dataclass(frozen=True)
class BatchResult:
    rules_path: Path
    added: list[str]
    overwritten: list[str]
    skipped: list[str]
    backup_path: Path | None
    total_count: int


@dataclass(frozen=True)
class SingleRuleUpdateResult:
    rules_path: Path
    old_name: str
    new_name: str
    changed: bool
    backup_path: Path | None
    total_count: int


@dataclass(frozen=True)
class RuleHistoryEntry:
    source_label: str
    backup_file: Path | None
    rule_name: str
    rule_data: dict[str, Any]
    is_same_as_current: bool


def get_app_dir() -> Path:
    """Return the directory holding the script or frozen executable."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_config_file_path() -> Path:
    return get_app_dir() / "app_config.json"


def get_default_backup_dir() -> Path:
    return get_app_dir() / "backups"


def validate_rule_template(raw: str | dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a rule template JSON object (without title wrapper)."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError("规则模板不能为空。")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"规则模板 JSON 格式错误：{exc}") from exc
    else:
        data = raw

    if not isinstance(data, dict) or not data:
        raise ValueError("规则模板必须是非空的 JSON 对象（{ ... }）。")

    if (
        len(data) == 1
        and isinstance(next(iter(data.values())), dict)
        and "mustContain" not in data
        and "affectedFeeds" not in data
    ):
        raise ValueError("模板似乎多包了一层作品名键，请只保留规则内容对象（{ ... }）。")

    return copy.deepcopy(data)


def build_rule(
    title: str,
    affected_feeds: list[str],
    template: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a rule object from the given template (or DEFAULT_RULE_TEMPLATE)."""
    base = validate_rule_template(template) if template is not None else copy.deepcopy(DEFAULT_RULE_TEMPLATE)
    base["affectedFeeds"] = dedupe_preserve_order(affected_feeds)
    base["mustContain"] = title
    return base


def dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        item = raw.strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def parse_titles(raw_text: str) -> ParsedTitles:
    """Split raw multiline input into clean, unique work titles."""
    titles: list[str] = []
    seen: set[str] = set()
    blank_count = 0
    duplicate_count = 0

    for line in raw_text.splitlines():
        cleaned = line.strip()
        if not cleaned:
            blank_count += 1
            continue
        if cleaned in seen:
            duplicate_count += 1
            continue
        seen.add(cleaned)
        titles.append(cleaned)

    return ParsedTitles(
        titles=titles,
        blank_count=blank_count,
        duplicate_count=duplicate_count,
    )


def format_qbit_json(data: dict[str, Any], newline: str = "\n") -> str:
    """Serialize JSON matching qBittorrent (QJsonDocument::Indented) formatting.

    Uses 4-space indentation, UTF-8 characters unescaped, and formats empty
    arrays across two lines (`[\\n<indent>]`).
    """
    text = json.dumps(data, ensure_ascii=False, indent=4)
    text = re.sub(
        r'^( *)("(?:\\.|[^"\\])*": )\[\](,?)$',
        r"\1\2[\n\1]\3",
        text,
        flags=re.MULTILINE,
    )
    text += "\n"
    if newline != "\n":
        text = text.replace("\n", newline)
    return text


def _detect_newline(raw_bytes: bytes) -> str:
    if b"\r\n" in raw_bytes:
        return "\r\n"
    return "\n"


def load_rules_file(rules_path: Path) -> tuple[dict[str, Any], bool, str]:
    """Load download_rules.json.

    Returns (rules_dict, file_exists, newline_style).
    Raises ValueError on malformed JSON or non-object top-level JSON.
    """
    if not rules_path.exists():
        return {}, False, "\n"

    raw_bytes = rules_path.read_bytes()
    newline = _detect_newline(raw_bytes)
    text = raw_bytes.decode("utf-8-sig")
    if not text.strip():
        return {}, True, newline

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"配置文件 JSON 格式错误：{exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("配置文件根节点必须是 JSON 对象（{}）。")

    return data, True, newline


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _create_backup(rules_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = backup_dir / f"download_rules_{stamp}.json"
    counter = 1
    while candidate.exists():
        candidate = backup_dir / f"download_rules_{stamp}_{counter}.json"
        counter += 1
    shutil.copy2(rules_path, candidate)
    return candidate


def resolve_download_rules_path(user_path: str | Path) -> Path:
    """Resolve a user-supplied install dir, config dir, rss dir, or JSON file."""
    raw = str(user_path).strip().strip('"').strip("'")
    if not raw:
        raise ValueError("路径不能为空。")

    path = Path(os.path.expandvars(raw)).expanduser()

    # If pointing directly to a JSON file (existing or intended).
    if path.suffix.lower() == ".json":
        return path

    # If pointing directly to a folder named `rss`.
    if path.name.lower() == "rss":
        return path / "download_rules.json"

    # Look for an existing download_rules.json in standard layouts.
    for rel in _RELATIVE_RULE_CANDIDATES:
        candidate = path.joinpath(*rel)
        if candidate.is_file():
            return candidate

    # Fall back to existing config/profile directories even if JSON isn't created yet.
    if (path / "profile" / "qBittorrent" / "config").is_dir():
        return path / "profile" / "qBittorrent" / "config" / "rss" / "download_rules.json"
    if (path / "profile" / "qBittorrent").is_dir():
        return path / "profile" / "qBittorrent" / "config" / "rss" / "download_rules.json"
    if (path / "profile").is_dir():
        return path / "profile" / "qBittorrent" / "config" / "rss" / "download_rules.json"
    if (path / "config").is_dir() and path.name.lower() == "qbittorrent":
        return path / "config" / "rss" / "download_rules.json"

    # Standard non-portable install folder containing qbittorrent.exe: check %APPDATA%.
    if (path / "qbittorrent.exe").is_file():
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            appdata_rules = Path(appdata) / "qBittorrent" / "rss" / "download_rules.json"
            if appdata_rules.exists() or appdata_rules.parent.parent.is_dir():
                return appdata_rules
        # Portable default if no %APPDATA%\qBittorrent exists.
        return path / "profile" / "qBittorrent" / "config" / "rss" / "download_rules.json"

    # If user picked %APPDATA%\qBittorrent or a config dir directly.
    if path.name.lower() in {"qbittorrent", "config"}:
        return path / "rss" / "download_rules.json"

    return path / "qBittorrent" / "rss" / "download_rules.json"


def _extract_dir_from_cmd(value: str) -> Path | None:
    if not value:
        return None
    text = value.strip()
    match = re.match(r'^"([^"]+)"', text)
    if match:
        candidate = match.group(1)
    else:
        # Handle unquoted path like D:\Software\qBittorrent\qbittorrent.exe,0
        candidate = text.split(",", 1)[0].strip()
    if not candidate:
        return None
    expanded = os.path.expandvars(candidate)
    path = Path(expanded)
    if path.suffix.lower() in {".exe", ".ico"}:
        return path.parent
    return path


def _iter_registry_install_dirs() -> list[tuple[Path, str]]:
    if winreg is None:
        return []

    found: list[tuple[Path, str]] = []
    uninstall_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey_path in uninstall_roots:
        try:
            with winreg.OpenKey(hive, subkey_path) as root_key:
                sub_count = winreg.QueryInfoKey(root_key)[0]
                for idx in range(sub_count):
                    try:
                        name = winreg.EnumKey(root_key, idx)
                        with winreg.OpenKey(root_key, name) as item_key:
                            display_name = ""
                            try:
                                display_name = str(winreg.QueryValueEx(item_key, "DisplayName")[0])
                            except OSError:
                                pass
                            if "qbittorrent" not in display_name.lower() and "qbittorrent" not in name.lower():
                                continue
                            for field_name in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                try:
                                    raw_val = str(winreg.QueryValueEx(item_key, field_name)[0])
                                except OSError:
                                    continue
                                folder = _extract_dir_from_cmd(raw_val)
                                if folder and folder.is_dir():
                                    found.append((folder, "注册表安装信息"))
                                    break
                    except OSError:
                        continue
        except OSError:
            continue

    app_paths_roots = [
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\qbittorrent.exe",
        ),
        (
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\qbittorrent.exe",
        ),
    ]
    for hive, subkey_path in app_paths_roots:
        try:
            with winreg.OpenKey(hive, subkey_path) as key:
                raw_val = str(winreg.QueryValueEx(key, "")[0])
                folder = _extract_dir_from_cmd(raw_val)
                if folder and folder.is_dir():
                    found.append((folder, "注册表 App Paths"))
        except OSError:
            continue

    return found


def get_running_qbittorrent_exe_paths() -> list[Path]:
    """Return executable paths of running qbittorrent.exe processes on Windows."""
    if os.name != "nt":
        return []

    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE or not snapshot:
        return []

    exe_paths: list[Path] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == "qbittorrent.exe":
                proc = kernel32.OpenProcess(
                    PROCESS_QUERY_LIMITED_INFORMATION,
                    False,
                    entry.th32ProcessID,
                )
                if proc:
                    try:
                        buf_len = wintypes.DWORD(32768)
                        buf = ctypes.create_unicode_buffer(buf_len.value)
                        if kernel32.QueryFullProcessImageNameW(
                            proc, 0, buf, ctypes.byref(buf_len)
                        ):
                            exe_paths.append(Path(buf.value))
                    finally:
                        kernel32.CloseHandle(proc)
                else:
                    # Process exists even if path cannot be queried.
                    exe_paths.append(Path("qbittorrent.exe"))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)

    return exe_paths


def is_qbittorrent_running() -> bool:
    return bool(get_running_qbittorrent_exe_paths())


def detect_qbittorrent_paths() -> list[DetectedPath]:
    """Auto-detect qBittorrent download_rules.json paths on Windows."""
    raw_candidates: list[tuple[Path, str]] = []

    for exe in get_running_qbittorrent_exe_paths():
        if exe.parent != Path(".") and exe.parent.is_dir():
            raw_candidates.append((exe.parent, "运行中的 qBittorrent"))

    raw_candidates.extend(_iter_registry_install_dirs())

    for env_key, label in (("APPDATA", "APPDATA 默认配置目录"), ("LOCALAPPDATA", "LOCALAPPDATA 目录")):
        base = os.environ.get(env_key, "")
        if base:
            qdir = Path(base) / "qBittorrent"
            if qdir.is_dir():
                raw_candidates.append((qdir, label))

    common_dirs = [
        r"C:\Program Files\qBittorrent",
        r"C:\Program Files (x86)\qBittorrent",
        r"D:\Program Files\qBittorrent",
        r"D:\Software\qBittorrent",
        r"E:\Software\qBittorrent",
    ]
    for d in common_dirs:
        p = Path(d)
        if p.is_dir():
            raw_candidates.append((p, "常见安装目录"))

    seen_rules: set[str] = set()
    detected: list[DetectedPath] = []
    for base_dir, source in raw_candidates:
        try:
            rules_path = resolve_download_rules_path(base_dir)
        except ValueError:
            continue
        norm = os.path.normcase(os.path.normpath(str(rules_path)))
        if norm in seen_rules:
            continue
        seen_rules.add(norm)
        install_dir = base_dir if (base_dir / "qbittorrent.exe").is_file() else None
        detected.append(
            DetectedPath(
                rules_path=rules_path,
                install_dir=install_dir,
                source=source,
                exists=rules_path.is_file(),
            )
        )

    # Prefer existing download_rules.json files first.
    detected.sort(key=lambda item: (not item.exists,))
    return detected


def _collect_feeds_recursive(node: Any, prefix: str = "") -> list[FeedItem]:
    if not isinstance(node, dict):
        return []
    result: list[FeedItem] = []
    for key, value in node.items():
        if not isinstance(value, dict):
            continue
        label = f"{prefix}/{key}" if prefix else str(key)
        url = value.get("url")
        if isinstance(url, str) and url.strip():
            result.append(FeedItem(name=label, url=url.strip()))
        else:
            result.extend(_collect_feeds_recursive(value, prefix=label))
    return result


def load_feeds_from_qbittorrent(rules_path: Path) -> list[FeedItem]:
    """Read sibling feeds.json next to download_rules.json if present."""
    feeds_path = rules_path.parent / "feeds.json"
    if not feeds_path.is_file():
        return []
    raw = feeds_path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return []
    data = json.loads(raw)
    items = _collect_feeds_recursive(data)
    seen: set[str] = set()
    unique: list[FeedItem] = []
    for item in items:
        if item.url in seen:
            continue
        seen.add(item.url)
        unique.append(item)
    return unique


def preview_batch_add(
    rules_path: Path,
    titles: list[str],
    affected_feeds: list[str],
    duplicate_strategy: str = "skip",
    template: dict[str, Any] | None = None,
) -> BatchPreview:
    if duplicate_strategy not in {"skip", "overwrite"}:
        raise ValueError(f"不支持的重名策略：{duplicate_strategy}")

    clean_titles = dedupe_preserve_order(titles)
    clean_feeds = dedupe_preserve_order(affected_feeds)
    existing_rules, file_exists, _ = load_rules_file(rules_path)

    actions: list[RuleAction] = []
    to_add: list[str] = []
    to_overwrite: list[str] = []
    to_skip: list[str] = []

    for title in clean_titles:
        if title in existing_rules:
            if duplicate_strategy == "overwrite":
                actions.append(RuleAction(title=title, action="overwrite"))
                to_overwrite.append(title)
            else:
                actions.append(RuleAction(title=title, action="skip"))
                to_skip.append(title)
        else:
            actions.append(RuleAction(title=title, action="add"))
            to_add.append(title)

    sample_title = (to_add or to_overwrite or clean_titles or ["示例作品"])[0]
    sample_obj = {sample_title: build_rule(sample_title, clean_feeds, template=template)}
    sample_json = format_qbit_json(sample_obj).rstrip("\n")

    return BatchPreview(
        rules_path=rules_path,
        file_exists=file_exists,
        existing_count=len(existing_rules),
        actions=actions,
        to_add=to_add,
        to_overwrite=to_overwrite,
        to_skip=to_skip,
        affected_feeds=clean_feeds,
        sample_json=sample_json,
    )


def apply_batch_add(
    rules_path: Path,
    titles: list[str],
    affected_feeds: list[str],
    duplicate_strategy: str = "skip",
    create_backup: bool = True,
    backup_dir: Path | None = None,
    template: dict[str, Any] | None = None,
) -> BatchResult:
    if duplicate_strategy not in {"skip", "overwrite"}:
        raise ValueError(f"不支持的重名策略：{duplicate_strategy}")

    clean_titles = dedupe_preserve_order(titles)
    clean_feeds = dedupe_preserve_order(affected_feeds)
    if not clean_titles:
        raise ValueError("请至少输入一个作品名。")
    if not clean_feeds:
        raise ValueError("请至少勾选一个订阅源。")

    rules, file_exists, newline = load_rules_file(rules_path)
    added: list[str] = []
    overwritten: list[str] = []
    skipped: list[str] = []

    for title in clean_titles:
        if title in rules:
            if duplicate_strategy == "overwrite":
                rules[title] = build_rule(title, clean_feeds, template=template)
                overwritten.append(title)
            else:
                skipped.append(title)
        else:
            rules[title] = build_rule(title, clean_feeds, template=template)
            added.append(title)

    backup_path: Path | None = None
    if added or overwritten:
        if create_backup and file_exists:
            target_backup_dir = backup_dir or get_default_backup_dir()
            backup_path = _create_backup(rules_path, target_backup_dir)
        serialized = format_qbit_json(rules, newline=newline)
        _atomic_write_text(rules_path, serialized)

    return BatchResult(
        rules_path=rules_path,
        added=added,
        overwritten=overwritten,
        skipped=skipped,
        backup_path=backup_path,
        total_count=len(rules),
    )


def validate_single_rule_entry(raw: str) -> tuple[str, dict[str, Any]]:
    """Validate a single `{ "ruleName": { ... } }` JSON snippet."""
    text = raw.strip()
    if not text:
        raise ValueError("规则 JSON 不能为空。")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 格式错误：{exc}") from exc

    if not isinstance(data, dict) or len(data) != 1:
        raise ValueError("请保持外层为仅包含 1 条规则的 JSON 对象：{ \"规则名\": { ... } }。")

    rule_name, rule_body = next(iter(data.items()))
    if not isinstance(rule_name, str) or not rule_name.strip():
        raise ValueError("规则名不能为空。")
    if not isinstance(rule_body, dict):
        raise ValueError("规则内容必须是 JSON 对象（{ ... }）。")

    return rule_name, copy.deepcopy(rule_body)


def update_single_rule(
    rules_path: Path,
    original_name: str,
    new_name: str,
    new_rule: dict[str, Any],
    create_backup: bool = True,
    backup_dir: Path | None = None,
) -> SingleRuleUpdateResult:
    """Update (and optionally rename) a single rule in place, preserving key order."""
    if not isinstance(new_name, str) or not new_name.strip():
        raise ValueError("规则名不能为空。")
    if not isinstance(new_rule, dict):
        raise ValueError("规则内容必须是 JSON 对象（{ ... }）。")

    rules, file_exists, newline = load_rules_file(rules_path)
    if original_name not in rules:
        raise ValueError(f"文件中已不存在规则「{original_name}」，请先刷新列表。")
    if new_name != original_name and new_name in rules:
        raise ValueError(f"规则名「{new_name}」已存在，无法重命名。")

    if new_name == original_name and rules[original_name] == new_rule:
        return SingleRuleUpdateResult(
            rules_path=rules_path,
            old_name=original_name,
            new_name=new_name,
            changed=False,
            backup_path=None,
            total_count=len(rules),
        )

    updated: dict[str, Any] = {}
    for key, val in rules.items():
        if key == original_name:
            updated[new_name] = copy.deepcopy(new_rule)
        else:
            updated[key] = val

    backup_path: Path | None = None
    if create_backup and file_exists:
        target_backup_dir = backup_dir or get_default_backup_dir()
        backup_path = _create_backup(rules_path, target_backup_dir)
    serialized = format_qbit_json(updated, newline=newline)
    _atomic_write_text(rules_path, serialized)

    return SingleRuleUpdateResult(
        rules_path=rules_path,
        old_name=original_name,
        new_name=new_name,
        changed=True,
        backup_path=backup_path,
        total_count=len(updated),
    )


def _format_backup_label(backup_file: Path) -> str:
    match = re.match(r"^download_rules_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:_(\d+))?\.json$", backup_file.name)
    if match:
        y, m, d, hh, mm, ss, seq = match.groups()
        suffix = f" ({seq})" if seq else ""
        return f"备份 {y}-{m}-{d} {hh}:{mm}:{ss}{suffix}"
    return f"备份 {backup_file.name}"


def list_rule_history(
    rule_name: str,
    current_rule: dict[str, Any] | None,
    backup_dir: Path | None = None,
    initial_rules: dict[str, Any] | None = None,
    alias_names: list[str] | None = None,
) -> list[RuleHistoryEntry]:
    """Collect distinct historical versions of a rule from session start and backups."""
    lookup_names = dedupe_preserve_order([rule_name, *(alias_names or [])])
    current_sig = (
        json.dumps({rule_name: current_rule}, ensure_ascii=False, sort_keys=True)
        if current_rule is not None
        else None
    )

    seen_sigs: set[str] = set()
    entries: list[RuleHistoryEntry] = []

    def _add_candidate(source_label: str, backup_file: Path | None, name: str, data: Any) -> None:
        if not isinstance(data, dict):
            return
        sig = json.dumps({name: data}, ensure_ascii=False, sort_keys=True)
        is_same = current_sig is not None and sig == current_sig
        if is_same or sig in seen_sigs:
            return
        seen_sigs.add(sig)
        entries.append(
            RuleHistoryEntry(
                source_label=source_label,
                backup_file=backup_file,
                rule_name=name,
                rule_data=copy.deepcopy(data),
                is_same_as_current=is_same,
            )
        )

    if initial_rules is not None:
        for candidate_name in lookup_names:
            if candidate_name in initial_rules:
                _add_candidate("打开列表时的原始版本", None, candidate_name, initial_rules[candidate_name])
                break

    target_backup_dir = backup_dir or get_default_backup_dir()
    if target_backup_dir.is_dir():
        backup_files = sorted(
            target_backup_dir.glob("download_rules_*.json"),
            key=lambda p: (p.name, p.stat().st_mtime),
            reverse=True,
        )
        for bf in backup_files:
            try:
                data, _, _ = load_rules_file(bf)
            except (OSError, ValueError):
                continue
            for candidate_name in lookup_names:
                if candidate_name in data:
                    _add_candidate(_format_backup_label(bf), bf, candidate_name, data[candidate_name])
                    break

    return entries


def load_app_config(config_path: Path | None = None) -> AppConfig:
    path = config_path or get_config_file_path()
    default_feeds = [FeedItem(name=DEFAULT_FEED_NAME, url=DEFAULT_FEED_URL)]
    if not path.is_file():
        return AppConfig(
            qbit_path="",
            feeds=default_feeds,
            selected_feed_urls=[DEFAULT_FEED_URL],
            duplicate_strategy="skip",
            create_backup=True,
        )

    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return AppConfig(
            qbit_path="",
            feeds=default_feeds,
            selected_feed_urls=[DEFAULT_FEED_URL],
            duplicate_strategy="skip",
            create_backup=True,
        )

    feeds: list[FeedItem] = []
    seen_urls: set[str] = set()
    raw_feeds = data.get("feeds")
    if isinstance(raw_feeds, list):
        for entry in raw_feeds:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url", "")).strip()
            if not url or url in seen_urls:
                continue
            name = str(entry.get("name", "")).strip() or url
            seen_urls.add(url)
            feeds.append(FeedItem(name=name, url=url))

    strategy = data.get("duplicate_strategy", "skip")
    if strategy not in {"skip", "overwrite"}:
        strategy = "skip"

    raw_selected = data.get("selected_feed_urls")
    selected = (
        [str(u).strip() for u in raw_selected if str(u).strip() in seen_urls]
        if isinstance(raw_selected, list)
        else []
    )

    raw_template = data.get("rule_template")
    rule_template = copy.deepcopy(DEFAULT_RULE_TEMPLATE)
    if isinstance(raw_template, dict):
        try:
            rule_template = validate_rule_template(raw_template)
        except ValueError:
            rule_template = copy.deepcopy(DEFAULT_RULE_TEMPLATE)

    return AppConfig(
        qbit_path=str(data.get("qbit_path", "")).strip(),
        feeds=feeds,
        selected_feed_urls=dedupe_preserve_order(selected),
        duplicate_strategy=strategy,
        create_backup=bool(data.get("create_backup", True)),
        rule_template=rule_template,
    )


def save_app_config(config: AppConfig, config_path: Path | None = None) -> None:
    path = config_path or get_config_file_path()
    payload = {
        "qbit_path": config.qbit_path.strip(),
        "feeds": [{"name": item.name.strip() or item.url.strip(), "url": item.url.strip()} for item in config.feeds],
        "selected_feed_urls": dedupe_preserve_order(config.selected_feed_urls),
        "duplicate_strategy": config.duplicate_strategy if config.duplicate_strategy in {"skip", "overwrite"} else "skip",
        "create_backup": bool(config.create_backup),
        "rule_template": validate_rule_template(config.rule_template),
    }
    _atomic_write_text(path, format_qbit_json(payload))
