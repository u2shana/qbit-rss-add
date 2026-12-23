"""Desktop GUI for batch-adding qBittorrent RSS download rules."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Any, Callable

from core import (
    DEFAULT_RULE_TEMPLATE,
    AppConfig,
    BatchPreview,
    DetectedPath,
    FeedItem,
    RuleHistoryEntry,
    apply_batch_add,
    dedupe_preserve_order,
    detect_qbittorrent_paths,
    format_qbit_json,
    get_default_backup_dir,
    is_qbittorrent_running,
    list_rule_history,
    load_app_config,
    load_feeds_from_qbittorrent,
    load_rules_file,
    parse_titles,
    preview_batch_add,
    resolve_download_rules_path,
    save_app_config,
    update_single_rule,
    validate_rule_template,
    validate_single_rule_entry,
)


APP_TITLE = "qBittorrent RSS 下载规则批量添加工具"

# Subtle Windows 11-inspired palette.
BG_CARD = "#FFFFFF"
BG_SUBTLE = "#F6F8FA"
BORDER_COLOR = "#D0D7DE"
TEXT_PRIMARY = "#1F2328"
TEXT_MUTED = "#59636E"
ACCENT = "#0067C0"
ACCENT_HOVER = "#005A9E"
ACCENT_DISABLED = "#9FC5E8"
COLOR_OK = "#1A7F37"
COLOR_WARN = "#9A6700"
COLOR_ERR = "#CF222E"
COLOR_INFO = "#0969DA"
WARN_BG = "#FFF8C5"


def _enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _pick_ui_font(root: tk.Tk) -> str:
    available = set(tkfont.families(root))
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "SimHei"):
        if name in available:
            return name
    return "TkDefaultFont"


def _pick_mono_font(root: tk.Tk) -> str:
    available = set(tkfont.families(root))
    for name in ("Cascadia Mono", "Consolas", "Courier New"):
        if name in available:
            return name
    return "TkFixedFont"


def _center_window(win: tk.Toplevel | tk.Tk, width: int, height: int, parent: tk.Misc | None = None) -> None:
    win.update_idletasks()
    if parent is not None and parent.winfo_viewable():
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        x = px + max(0, (pw - width) // 2)
        y = py + max(0, (ph - height) // 2)
    else:
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2)
    win.geometry(f"{width}x{height}+{x}+{y}")


def _open_folder_in_explorer(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(folder))  # type: ignore[attr-defined]


class _BaseModal(tk.Toplevel):
    """Modal helper dialog centered over parent with Esc cancel."""

    def __init__(self, parent: tk.Misc, title: str, width: int, height: int) -> None:
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.grab_set()
        self.resizable(True, True)
        self.bind("<Escape>", lambda _e: self.destroy())
        _center_window(self, width, height, parent)


class FeedEditDialog(_BaseModal):
    """Add or edit a single RSS feed preset."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: str,
        existing_urls: set[str],
        item: FeedItem | None = None,
    ) -> None:
        super().__init__(parent, "编辑订阅源" if item else "新增订阅源", 520, 210)
        self.resizable(False, False)
        self.result: FeedItem | None = None
        self._existing_urls = existing_urls
        self._original_url = item.url if item else ""

        self.name_var = tk.StringVar(value=item.name if item else "")
        self.url_var = tk.StringVar(value=item.url if item else "")

        container = ttk.Frame(self, padding=16)
        container.pack(fill=tk.BOTH, expand=True)
        container.columnconfigure(1, weight=1)

        ttk.Label(container, text="备注名称（可选）：", font=(ui_font, 9)).grid(
            row=0, column=0, sticky=tk.W, pady=(0, 8)
        )
        name_entry = ttk.Entry(container, textvariable=self.name_var, font=(ui_font, 9))
        name_entry.grid(row=0, column=1, sticky=tk.EW, pady=(0, 8))

        ttk.Label(container, text="订阅源 URL（必填）：", font=(ui_font, 9)).grid(
            row=1, column=0, sticky=tk.W, pady=(0, 6)
        )
        url_entry = ttk.Entry(container, textvariable=self.url_var, font=(ui_font, 9))
        url_entry.grid(row=1, column=1, sticky=tk.EW, pady=(0, 6))

        ttk.Label(
            container,
            text="提示：请填写真实的 RSS 订阅链接，需与 qBittorrent 订阅源 URL 一致。",
            foreground=TEXT_MUTED,
            font=(ui_font, 8),
        ).grid(row=2, column=0, columnspan=2, sticky=tk.W, pady=(0, 14))

        btn_row = ttk.Frame(container)
        btn_row.grid(row=3, column=0, columnspan=2, sticky=tk.E)

        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ok_btn = tk.Button(
            btn_row,
            text="保存",
            command=self._on_save,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=16,
            pady=4,
            font=(ui_font, 9, "bold"),
            cursor="hand2",
        )
        ok_btn.pack(side=tk.RIGHT)

        self.bind("<Return>", lambda _e: self._on_save())
        if item:
            url_entry.focus_set()
        else:
            name_entry.focus_set()

    def _on_save(self) -> None:
        url = self.url_var.get().strip()
        name = self.name_var.get().strip() or url
        if not url:
            messagebox.showwarning("提示", "请输入订阅源 URL。", parent=self)
            return
        if url != self._original_url and url in self._existing_urls:
            messagebox.showwarning("提示", "该订阅源 URL 已存在于列表中。", parent=self)
            return
        self.result = FeedItem(name=name, url=url)
        self.destroy()


class PathPickerDialog(_BaseModal):
    """Picker shown when auto-detection finds multiple qBittorrent locations."""

    def __init__(self, parent: tk.Misc, ui_font: str, detected: list[DetectedPath]) -> None:
        super().__init__(parent, "选择检测到的 qBittorrent 配置路径", 700, 320)
        self.result: DetectedPath | None = None
        self._detected = detected

        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text=f"检测到 {len(detected)} 个候选位置，请选择要使用的 download_rules.json：",
            font=(ui_font, 9),
        ).pack(anchor=tk.W, pady=(0, 8))

        btn_row = ttk.Frame(container)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(12, 0))
        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        self.confirm_btn = ttk.Button(btn_row, text="使用选中项", command=self._on_confirm)
        self.confirm_btn.pack(side=tk.RIGHT)

        columns = ("source", "status", "path")
        self.tree = ttk.Treeview(container, columns=columns, show="headings", height=7, selectmode="browse")
        self.tree.heading("source", text="来源")
        self.tree.heading("status", text="状态")
        self.tree.heading("path", text="配置文件路径")
        self.tree.column("source", width=150, stretch=False)
        self.tree.column("status", width=80, stretch=False, anchor=tk.CENTER)
        self.tree.column("path", width=430, stretch=True)

        for idx, item in enumerate(detected):
            status = "已存在" if item.exists else "未创建"
            self.tree.insert("", tk.END, iid=str(idx), values=(item.source, status, str(item.rules_path)))
        self.tree.selection_set("0")
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<Double-1>", lambda _e: self._on_confirm())

    def _on_confirm(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        self.result = self._detected[int(sel[0])]
        self.destroy()


class ImportFeedsDialog(_BaseModal):
    """Import feeds from sibling qBittorrent feeds.json."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: str,
        feeds: list[FeedItem],
        existing_urls: set[str],
    ) -> None:
        super().__init__(parent, "从 qBittorrent feeds.json 导入订阅源", 660, 420)
        self.result: list[FeedItem] = []
        self._feeds = feeds
        self._vars: list[tk.BooleanVar] = []

        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text=f"从 feeds.json 读取到 {len(feeds)} 个订阅源，勾选要保存到工具预设的项：",
            font=(ui_font, 9),
        ).pack(side=tk.TOP, anchor=tk.W, pady=(0, 8))

        btn_row = ttk.Frame(container)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(12, 0))
        ttk.Button(btn_row, text="全选", command=lambda: [v.set(True) for v in self._vars]).pack(side=tk.LEFT)
        ttk.Button(btn_row, text="全不选", command=lambda: [v.set(False) for v in self._vars]).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        self.confirm_btn = tk.Button(
            btn_row,
            text="导入所选",
            command=self._on_confirm,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=14,
            pady=4,
            font=(ui_font, 9, "bold"),
            cursor="hand2",
        )
        self.confirm_btn.pack(side=tk.RIGHT)

        list_frame = tk.Frame(container, bg=BG_CARD, highlightbackground=BORDER_COLOR, highlightthickness=1)
        list_frame.pack(fill=tk.BOTH, expand=True)

        canvas = tk.Canvas(list_frame, bg=BG_CARD, highlightthickness=0)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=canvas.yview)
        inner = tk.Frame(canvas, bg=BG_CARD)
        win_id = canvas.create_window((0, 0), window=inner, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)

        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.bind(
            "<MouseWheel>",
            lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"),
        )

        for item in feeds:
            already = item.url in existing_urls
            var = tk.BooleanVar(value=not already)
            self._vars.append(var)
            row = tk.Frame(inner, bg=BG_CARD, pady=4, padx=8)
            row.pack(fill=tk.X)
            suffix = "  （已保存）" if already else ""
            cb = tk.Checkbutton(
                row,
                text=f"{item.name}{suffix}",
                variable=var,
                bg=BG_CARD,
                activebackground=BG_CARD,
                fg=TEXT_MUTED if already else TEXT_PRIMARY,
                font=(ui_font, 9, "bold" if not already else "normal"),
                anchor=tk.W,
                justify=tk.LEFT,
            )
            cb.pack(fill=tk.X, anchor=tk.W)
            tk.Label(
                row,
                text=item.url,
                bg=BG_CARD,
                fg=TEXT_MUTED,
                font=(ui_font, 8),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=560,
            ).pack(fill=tk.X, anchor=tk.W, padx=(24, 0))

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    def _on_confirm(self) -> None:
        self.result = [item for item, var in zip(self._feeds, self._vars) if var.get()]
        self.destroy()


class TemplateDialog(_BaseModal):
    """Editable modal for the JSON rule template with reset-to-default support."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: str,
        mono_font: str,
        current_template: dict[str, Any],
    ) -> None:
        super().__init__(parent, "编辑规则模板", 700, 600)
        self.result: dict[str, Any] | None = None
        template_text = format_qbit_json(current_template).rstrip("\n")

        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text=(
                "直接编辑单条规则的 JSON 内容（不包含作品名键）。\n"
                "添加规则时，作品名会自动写入键名与 mustContain，勾选的订阅源会自动写入 affectedFeeds。"
            ),
            font=(ui_font, 9),
            wraplength=650,
            justify=tk.LEFT,
        ).pack(side=tk.TOP, anchor=tk.W, pady=(0, 8))

        btn_row = ttk.Frame(container)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))

        self.reset_btn = ttk.Button(btn_row, text="重置为默认模板", command=self._on_reset)
        self.reset_btn.pack(side=tk.LEFT)
        ttk.Button(btn_row, text="复制模板 JSON", command=self._on_copy).pack(side=tk.LEFT, padx=(6, 0))

        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        self.save_btn = tk.Button(
            btn_row,
            text="保存模板",
            command=self._on_save,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=18,
            pady=4,
            font=(ui_font, 9, "bold"),
            cursor="hand2",
        )
        self.save_btn.pack(side=tk.RIGHT)

        self.hint_var = tk.StringVar(value="")
        self.hint_label = tk.Label(
            container,
            textvariable=self.hint_var,
            font=(ui_font, 8),
            fg=TEXT_MUTED,
            anchor=tk.W,
        )
        self.hint_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        text_frame = tk.Frame(container, highlightbackground=BORDER_COLOR, highlightthickness=1)
        text_frame.pack(fill=tk.BOTH, expand=True)

        self.txt = tk.Text(
            text_frame,
            width=40,
            height=12,
            font=(mono_font, 9),
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            relief=tk.FLAT,
            padx=10,
            pady=8,
            wrap=tk.NONE,
            undo=True,
        )
        ybar = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.txt.yview)
        xbar = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self.txt.xview)
        self.txt.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        self.txt.insert("1.0", template_text)
        xbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ybar.pack(side=tk.RIGHT, fill=tk.Y)
        self.txt.focus_set()

    def _on_reset(self) -> None:
        default_text = format_qbit_json(DEFAULT_RULE_TEMPLATE).rstrip("\n")
        self.txt.delete("1.0", tk.END)
        self.txt.insert("1.0", default_text)
        self.hint_label.configure(fg=COLOR_INFO)
        self.hint_var.set("已恢复为默认模板，点击“保存模板”后生效。")

    def _on_copy(self) -> None:
        content = self.txt.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(content)
        self.hint_label.configure(fg=COLOR_OK)
        self.hint_var.set("当前模板 JSON 已复制到剪贴板。")

    def _on_save(self) -> None:
        raw = self.txt.get("1.0", "end-1c")
        try:
            parsed = validate_rule_template(raw)
        except ValueError as exc:
            self.hint_label.configure(fg=COLOR_ERR)
            self.hint_var.set(str(exc))
            messagebox.showerror("模板无效", str(exc), parent=self)
            return
        self.result = parsed
        self.destroy()


class RestoreRuleDialog(_BaseModal):
    """Pick a historical version (session snapshot or backup) to restore one rule."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: str,
        mono_font: str,
        rule_name: str,
        entries: list[RuleHistoryEntry],
        qbit_running: bool,
    ) -> None:
        super().__init__(parent, f"还原规则：{rule_name}", 760, 520)
        self.result: RuleHistoryEntry | None = None
        self._entries = entries

        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        if qbit_running:
            tk.Label(
                container,
                text="⚠ 检测到 qBittorrent 正在运行，建议先关闭后再还原，以免退出时被旧配置覆盖。",
                bg=WARN_BG,
                fg=COLOR_WARN,
                font=(ui_font, 8, "bold"),
                anchor=tk.W,
                padx=8,
                pady=4,
                relief=tk.SOLID,
                bd=1,
            ).pack(side=tk.TOP, fill=tk.X, pady=(0, 8))

        ttk.Label(
            container,
            text=f"找到 {len(entries)} 个可还原的历史版本（默认按时间倒序），选中后点击“还原选中版本”：",
            font=(ui_font, 9),
        ).pack(side=tk.TOP, anchor=tk.W, pady=(0, 8))

        btn_row = ttk.Frame(container)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        self.restore_btn = tk.Button(
            btn_row,
            text="还原选中版本",
            command=self._on_confirm,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=16,
            pady=4,
            font=(ui_font, 9, "bold"),
            cursor="hand2",
        )
        self.restore_btn.pack(side=tk.RIGHT)

        paned = ttk.PanedWindow(container, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True)

        list_frame = ttk.Frame(paned)
        paned.add(list_frame, weight=42)

        cols = ("source", "name", "enabled", "must_contain", "must_not_contain")
        self.tree = ttk.Treeview(list_frame, columns=cols, show="headings", selectmode="browse", height=5)
        self.tree.heading("source", text="来源 / 时间")
        self.tree.heading("name", text="规则名")
        self.tree.heading("enabled", text="启用")
        self.tree.heading("must_contain", text="必须包含")
        self.tree.heading("must_not_contain", text="必须不含")
        self.tree.column("source", width=200, stretch=False)
        self.tree.column("name", width=180, stretch=True)
        self.tree.column("enabled", width=52, stretch=False, anchor=tk.CENTER)
        self.tree.column("must_contain", width=160, stretch=True)
        self.tree.column("must_not_contain", width=130, stretch=True)

        t_ybar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=t_ybar.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_ybar.pack(side=tk.RIGHT, fill=tk.Y)

        for idx, entry in enumerate(entries):
            enabled = "是" if entry.rule_data.get("enabled", False) else "否"
            must_contain = str(entry.rule_data.get("mustContain", ""))
            must_not_contain = str(entry.rule_data.get("mustNotContain", ""))
            self.tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(entry.source_label, entry.rule_name, enabled, must_contain, must_not_contain),
            )

        preview_frame = ttk.LabelFrame(paned, text="该版本 JSON 预览", padding=6)
        paned.add(preview_frame, weight=58)

        self.preview_text = tk.Text(
            preview_frame,
            width=40,
            height=8,
            font=(mono_font, 9),
            bg=BG_SUBTLE,
            fg=TEXT_PRIMARY,
            relief=tk.FLAT,
            padx=8,
            pady=6,
            wrap=tk.NONE,
        )
        p_ybar = ttk.Scrollbar(preview_frame, orient=tk.VERTICAL, command=self.preview_text.yview)
        self.preview_text.configure(yscrollcommand=p_ybar.set)
        self.preview_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        p_ybar.pack(side=tk.RIGHT, fill=tk.Y)
        self.preview_text.configure(state=tk.DISABLED)

        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_preview())
        if entries:
            self.tree.selection_set("0")
            self._update_preview()

    def _update_preview(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        entry = self._entries[int(sel[0])]
        text = format_qbit_json({entry.rule_name: entry.rule_data}).rstrip("\n")
        self.preview_text.configure(state=tk.NORMAL)
        self.preview_text.delete("1.0", tk.END)
        self.preview_text.insert("1.0", text)
        self.preview_text.configure(state=tk.DISABLED)

    def _on_confirm(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        self.result = self._entries[int(sel[0])]
        self.destroy()


class ExistingRulesDialog(_BaseModal):
    """Browse, search, edit, and restore individual rules in download_rules.json."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: str,
        mono_font: str,
        rules_path: Path,
        create_backup: bool = True,
        backup_dir: Path | None = None,
    ) -> None:
        super().__init__(parent, "全部现有规则", 940, 660)
        self._ui_font = ui_font
        self._mono_font = mono_font
        self._rules_path = rules_path
        self._create_backup = create_backup
        self._backup_dir = backup_dir
        self._rules: dict[str, Any] = {}
        self._initial_rules: dict[str, Any] = {}
        self._rename_origin: dict[str, str] = {}
        self._filtered_names: list[str] = []

        self._current_rule_name: str | None = None
        self._current_iid: str | None = None
        self._saved_detail_text = ""
        self._detail_dirty = False
        self._suppress_select = False
        self.did_modify = False

        self.search_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value="")
        self.detail_status_var = tk.StringVar(value="选中一条规则后可直接修改其 JSON 并保存")

        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        top_bar = ttk.Frame(container)
        top_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, 8))

        ttk.Label(top_bar, text="搜索：", font=(ui_font, 9)).pack(side=tk.LEFT)
        search_entry = ttk.Entry(top_bar, textvariable=self.search_var, font=(ui_font, 9), width=28)
        search_entry.pack(side=tk.LEFT, padx=(4, 6))
        self.search_var.trace_add("write", lambda *_a: self._apply_filter())
        ttk.Button(top_bar, text="清空", command=lambda: self.search_var.set("")).pack(side=tk.LEFT)

        ttk.Button(top_bar, text="刷新", command=self._on_refresh_clicked).pack(side=tk.RIGHT)
        ttk.Label(
            top_bar,
            textvariable=self.count_var,
            foreground=COLOR_INFO,
            font=(ui_font, 9, "bold"),
        ).pack(side=tk.RIGHT, padx=(0, 12))

        ttk.Label(
            container,
            text=f"文件：{rules_path}",
            foreground=TEXT_MUTED,
            font=(ui_font, 8),
        ).pack(side=tk.TOP, anchor=tk.W, pady=(0, 6))

        btn_row = ttk.Frame(container)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        ttk.Button(btn_row, text="复制选中规则名", command=self._copy_selected_name).pack(side=tk.LEFT)
        ttk.Button(btn_row, text="复制当前 JSON", command=self._copy_selected_json).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        self.close_btn = ttk.Button(btn_row, text="关闭", command=self._on_close)
        self.close_btn.pack(side=tk.RIGHT)

        paned = ttk.PanedWindow(container, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True)

        table_frame = ttk.Frame(paned)
        paned.add(table_frame, weight=52)

        cols = ("idx", "name", "enabled", "feeds", "must_contain", "must_not_contain")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("idx", text="#")
        self.tree.heading("name", text="规则名")
        self.tree.heading("enabled", text="启用")
        self.tree.heading("feeds", text="订阅源数")
        self.tree.heading("must_contain", text="必须包含")
        self.tree.heading("must_not_contain", text="必须不含")
        self.tree.column("idx", width=48, stretch=False, anchor=tk.CENTER)
        self.tree.column("name", width=230, stretch=True)
        self.tree.column("enabled", width=55, stretch=False, anchor=tk.CENTER)
        self.tree.column("feeds", width=72, stretch=False, anchor=tk.CENTER)
        self.tree.column("must_contain", width=210, stretch=True)
        self.tree.column("must_not_contain", width=190, stretch=True)

        t_ybar = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=t_ybar.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_ybar.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        detail_frame = ttk.LabelFrame(paned, text="选中规则详情 (JSON 可直接编辑)", padding=8)
        paned.add(detail_frame, weight=48)

        detail_bar = ttk.Frame(detail_frame)
        detail_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))

        self.detail_status_label = tk.Label(
            detail_bar,
            textvariable=self.detail_status_var,
            font=(ui_font, 8),
            fg=TEXT_MUTED,
            anchor=tk.W,
        )
        self.detail_status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.restore_btn = ttk.Button(
            detail_bar,
            text="还原历史版本...",
            command=self._on_restore_clicked,
            state=tk.DISABLED,
        )
        self.restore_btn.pack(side=tk.RIGHT)

        self.discard_btn = ttk.Button(
            detail_bar,
            text="放弃编辑",
            command=self._on_discard_clicked,
            state=tk.DISABLED,
        )
        self.discard_btn.pack(side=tk.RIGHT, padx=(0, 6))

        self.save_rule_btn = tk.Button(
            detail_bar,
            text="保存修改",
            command=self._save_current_rule,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            disabledforeground="#F0F0F0",
            relief=tk.FLAT,
            padx=14,
            pady=4,
            font=(ui_font, 9, "bold"),
            cursor="arrow",
            state=tk.DISABLED,
        )
        self.save_rule_btn.pack(side=tk.RIGHT, padx=(0, 6))

        editor_wrap = tk.Frame(detail_frame, highlightbackground=BORDER_COLOR, highlightthickness=1, bg=BG_CARD)
        editor_wrap.pack(fill=tk.BOTH, expand=True)

        self.detail_text = tk.Text(
            editor_wrap,
            width=40,
            height=9,
            font=(mono_font, 9),
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            relief=tk.FLAT,
            padx=8,
            pady=6,
            wrap=tk.NONE,
            undo=True,
        )
        d_ybar = ttk.Scrollbar(editor_wrap, orient=tk.VERTICAL, command=self.detail_text.yview)
        d_xbar = ttk.Scrollbar(editor_wrap, orient=tk.HORIZONTAL, command=self.detail_text.xview)
        self.detail_text.configure(yscrollcommand=d_ybar.set, xscrollcommand=d_xbar.set)
        d_xbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.detail_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        d_ybar.pack(side=tk.RIGHT, fill=tk.Y)
        self.detail_text.configure(state=tk.DISABLED, bg=BG_SUBTLE)

        self.detail_text.bind("<KeyRelease>", lambda _e: self._sync_dirty_state())
        self.detail_text.bind("<<Paste>>", lambda _e: self.after(10, self._sync_dirty_state))
        self.detail_text.bind("<<Cut>>", lambda _e: self.after(10, self._sync_dirty_state))
        self.bind("<Escape>", lambda _e: self._on_close())
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._reload(capture_initial=True)

    def _set_detail_status(self, text: str, color: str = TEXT_MUTED) -> None:
        self.detail_status_var.set(text)
        self.detail_status_label.configure(fg=color)

    def _update_detail_buttons(self) -> None:
        has_rule = self._current_rule_name is not None
        self.restore_btn.configure(state=tk.NORMAL if has_rule else tk.DISABLED)
        self.discard_btn.configure(state=tk.NORMAL if (has_rule and self._detail_dirty) else tk.DISABLED)
        can_save = has_rule and self._detail_dirty
        self.save_rule_btn.configure(
            state=tk.NORMAL if can_save else tk.DISABLED,
            bg=ACCENT if can_save else ACCENT_DISABLED,
            cursor="hand2" if can_save else "arrow",
        )

    def _sync_dirty_state(self) -> None:
        if self._current_rule_name is None:
            self._detail_dirty = False
            self._update_detail_buttons()
            return
        current_text = self.detail_text.get("1.0", "end-1c")
        is_dirty = current_text != self._saved_detail_text
        if is_dirty != self._detail_dirty:
            self._detail_dirty = is_dirty
            if is_dirty:
                self._set_detail_status(f"规则「{self._current_rule_name}」有未保存的修改", COLOR_WARN)
            else:
                self._set_detail_status(f"当前规则：{self._current_rule_name}", TEXT_MUTED)
        self._update_detail_buttons()

    def _reload(self, capture_initial: bool = False, select_name: str | None = None) -> None:
        try:
            rules, _, _ = load_rules_file(self._rules_path)
        except ValueError as exc:
            messagebox.showerror("读取失败", str(exc), parent=self)
            self._rules = {}
        else:
            self._rules = rules
            if capture_initial:
                import copy as _copy

                self._initial_rules = _copy.deepcopy(rules)
        target = select_name if select_name is not None else self._current_rule_name
        self._apply_filter(preferred_name=target, preserve_dirty_editor=False)

    def _on_refresh_clicked(self) -> None:
        if not self._confirm_leave_dirty():
            return
        self._reload(capture_initial=False)
        self._set_status_if_clean("已从磁盘重新读取全部规则。")

    def _set_status_if_clean(self, text: str) -> None:
        if not self._detail_dirty:
            self._set_detail_status(text, COLOR_INFO)

    def _apply_filter(self, preferred_name: str | None = None, preserve_dirty_editor: bool = True) -> None:
        keyword = self.search_var.get().strip().lower()
        target_name = preferred_name if preferred_name is not None else self._current_rule_name

        self._suppress_select = True
        try:
            for iid in self.tree.get_children():
                self.tree.delete(iid)

            self._filtered_names = []
            matched_iid: str | None = None
            for name, rule in self._rules.items():
                rule_dict: dict[str, Any] = rule if isinstance(rule, dict) else {}
                must_contain = str(rule_dict.get("mustContain", ""))
                must_not_contain = str(rule_dict.get("mustNotContain", ""))
                feeds = rule_dict.get("affectedFeeds", [])
                feeds_str = " ".join(str(u) for u in feeds) if isinstance(feeds, list) else ""
                if keyword and keyword not in f"{name} {must_contain} {must_not_contain} {feeds_str}".lower():
                    continue

                self._filtered_names.append(name)
                iid = str(len(self._filtered_names) - 1)
                if target_name is not None and name == target_name:
                    matched_iid = iid
                enabled = "是" if rule_dict.get("enabled", False) else "否"
                feed_count = len(feeds) if isinstance(feeds, list) else 0
                idx = len(self._filtered_names)
                self.tree.insert(
                    "",
                    tk.END,
                    iid=iid,
                    values=(idx, name, enabled, feed_count, must_contain, must_not_contain),
                )

            self.count_var.set(f"显示 {len(self._filtered_names)} / {len(self._rules)} 条")

            if preserve_dirty_editor and self._detail_dirty and self._current_rule_name is not None:
                if matched_iid is not None:
                    self.tree.selection_set(matched_iid)
                    self._current_iid = matched_iid
                else:
                    self._current_iid = None
                return

            if matched_iid is not None:
                self.tree.selection_set(matched_iid)
                self.tree.see(matched_iid)
                self._load_rule_into_editor(target_name, matched_iid)
            elif self._filtered_names:
                first_name = self._filtered_names[0]
                self.tree.selection_set("0")
                self._load_rule_into_editor(first_name, "0")
            else:
                self._load_rule_into_editor(None, None)
        finally:
            self._suppress_select = False

    def _on_tree_select(self, _event: tk.Event) -> None:
        if self._suppress_select:
            return
        sel = self.tree.selection()
        if not sel:
            return
        new_iid = sel[0]
        idx = int(new_iid)
        if not (0 <= idx < len(self._filtered_names)):
            return
        new_name = self._filtered_names[idx]
        if new_name == self._current_rule_name:
            self._current_iid = new_iid
            return

        if not self._confirm_leave_dirty():
            self._suppress_select = True
            try:
                if self._current_iid is not None and self.tree.exists(self._current_iid):
                    self.tree.selection_set(self._current_iid)
                else:
                    self.tree.selection_remove(sel)
            finally:
                self._suppress_select = False
            return

        self._load_rule_into_editor(new_name, new_iid)

    def _confirm_leave_dirty(self) -> bool:
        if not self._detail_dirty or self._current_rule_name is None:
            return True
        choice = messagebox.askyesnocancel(
            "未保存的修改",
            f"规则「{self._current_rule_name}」有未保存的修改，是否先保存？",
            parent=self,
        )
        if choice is None:
            return False
        if choice is True:
            return self._save_current_rule()
        return True

    def _load_rule_into_editor(self, name: str | None, iid: str | None) -> None:
        self._current_rule_name = name
        self._current_iid = iid
        self._detail_dirty = False
        self.detail_text.configure(state=tk.NORMAL)
        self.detail_text.delete("1.0", tk.END)
        if name is None or name not in self._rules:
            self._saved_detail_text = ""
            self.detail_text.configure(state=tk.DISABLED, bg=BG_SUBTLE)
            self._set_detail_status("没有匹配的规则", TEXT_MUTED)
        else:
            formatted = format_qbit_json({name: self._rules[name]}).rstrip("\n")
            self._saved_detail_text = formatted
            self.detail_text.insert("1.0", formatted)
            self.detail_text.edit_reset()
            self.detail_text.configure(bg=BG_CARD)
            self._set_detail_status(f"当前规则：{name}", TEXT_MUTED)
        self._update_detail_buttons()

    def _save_current_rule(self) -> bool:
        if self._current_rule_name is None:
            return False
        raw = self.detail_text.get("1.0", "end-1c")
        try:
            new_name, new_rule = validate_single_rule_entry(raw)
        except ValueError as exc:
            self._set_detail_status(str(exc), COLOR_ERR)
            messagebox.showerror("JSON 无效", str(exc), parent=self)
            return False

        old_name = self._current_rule_name
        try:
            result = update_single_rule(
                rules_path=self._rules_path,
                original_name=old_name,
                new_name=new_name,
                new_rule=new_rule,
                create_backup=self._create_backup,
                backup_dir=self._backup_dir,
            )
        except Exception as exc:
            self._set_detail_status(str(exc), COLOR_ERR)
            messagebox.showerror("保存失败", f"保存规则失败：\n{exc}", parent=self)
            return False

        if result.changed:
            self.did_modify = True
            if new_name != old_name:
                origin = self._rename_origin.pop(old_name, old_name)
                self._rename_origin[new_name] = origin
            self._reload(capture_initial=False, select_name=new_name)
            msg = f"已保存对「{new_name}」的修改"
            if result.backup_path is not None:
                msg += "（已自动备份）"
            if is_qbittorrent_running():
                msg += "；提示：qBittorrent 正在运行"
            self._set_detail_status(msg, COLOR_OK)
        else:
            self._detail_dirty = False
            self._saved_detail_text = format_qbit_json({new_name: new_rule}).rstrip("\n")
            self._load_rule_into_editor(new_name, self._current_iid)
            self._set_detail_status("内容无变化，未写入文件。", TEXT_MUTED)
        return True

    def _on_discard_clicked(self) -> None:
        if self._current_rule_name is None:
            return
        self._load_rule_into_editor(self._current_rule_name, self._current_iid)
        self._set_detail_status(f"已放弃对「{self._current_rule_name}」的未保存修改。", TEXT_MUTED)

    def _on_restore_clicked(self) -> None:
        if self._current_rule_name is None:
            return
        name = self._current_rule_name
        alias = [self._rename_origin[name]] if name in self._rename_origin else []
        current_rule = self._rules.get(name) if isinstance(self._rules.get(name), dict) else None
        entries = list_rule_history(
            rule_name=name,
            current_rule=current_rule,
            backup_dir=self._backup_dir,
            initial_rules=self._initial_rules,
            alias_names=alias,
        )
        if not entries:
            if self._detail_dirty:
                self._on_discard_clicked()
            else:
                messagebox.showinfo(
                    "暂无历史版本",
                    f"未在当前会话或备份目录中找到规则「{name}」的其他历史版本。",
                    parent=self,
                )
            return

        dlg = RestoreRuleDialog(
            parent=self,
            ui_font=self._ui_font,
            mono_font=self._mono_font,
            rule_name=name,
            entries=entries,
            qbit_running=is_qbittorrent_running(),
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return

        chosen = dlg.result
        try:
            result = update_single_rule(
                rules_path=self._rules_path,
                original_name=name,
                new_name=chosen.rule_name,
                new_rule=chosen.rule_data,
                create_backup=self._create_backup,
                backup_dir=self._backup_dir,
            )
        except Exception as exc:
            self._set_detail_status(str(exc), COLOR_ERR)
            messagebox.showerror("还原失败", f"还原规则失败：\n{exc}", parent=self)
            return

        if result.changed:
            self.did_modify = True
            if chosen.rule_name != name:
                self._rename_origin.pop(name, None)
        self._reload(capture_initial=False, select_name=chosen.rule_name)
        msg = f"已从「{chosen.source_label}」还原规则「{chosen.rule_name}」"
        if is_qbittorrent_running():
            msg += "；提示：qBittorrent 正在运行"
        self._set_detail_status(msg, COLOR_OK)

    def _copy_selected_name(self) -> None:
        if self._current_rule_name is None:
            return
        self.clipboard_clear()
        self.clipboard_append(self._current_rule_name)
        self._set_detail_status(f"已复制规则名：{self._current_rule_name}", COLOR_OK)

    def _copy_selected_json(self) -> None:
        if self._current_rule_name is None:
            return
        content = self.detail_text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(content)
        self._set_detail_status("已复制当前 JSON。", COLOR_OK)

    def _on_close(self) -> None:
        if not self._confirm_leave_dirty():
            return
        self.destroy()


class ConfirmPreviewDialog(_BaseModal):
    """Show batch operation preview and confirm writing to download_rules.json."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: str,
        mono_font: str,
        preview: BatchPreview,
        blank_count: int,
        duplicate_count: int,
        create_backup: bool,
        qbit_running: bool,
        primary_label: str = "确认写入",
    ) -> None:
        super().__init__(parent, "预览与确认写入", 720, 560)
        self.confirmed = False

        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        if qbit_running:
            warn_bar = tk.Label(
                container,
                text="⚠ 检测到 qBittorrent 正在运行！建议先退出 qBittorrent 再写入，否则退出时可能被旧配置覆盖。",
                bg=WARN_BG,
                fg=COLOR_WARN,
                font=(ui_font, 9, "bold"),
                anchor=tk.W,
                padx=10,
                pady=6,
                relief=tk.SOLID,
                bd=1,
            )
            warn_bar.pack(fill=tk.X, pady=(0, 10))

        summary_card = tk.Frame(
            container,
            bg=BG_SUBTLE,
            highlightbackground=BORDER_COLOR,
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        summary_card.pack(fill=tk.X, pady=(0, 10))

        file_note = f"当前已有 {preview.existing_count} 条" if preview.file_exists else "文件尚不存在，将自动创建"
        tk.Label(
            summary_card,
            text=f"目标文件：{preview.rules_path}（{file_note}）",
            bg=BG_SUBTLE,
            fg=TEXT_PRIMARY,
            font=(ui_font, 9),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=660,
        ).pack(fill=tk.X)

        stats_text = (
            f"本次变更：新增 {len(preview.to_add)} 条  |  "
            f"覆盖 {len(preview.to_overwrite)} 条  |  "
            f"跳过 {len(preview.to_skip)} 条"
        )
        if duplicate_count > 0:
            stats_text += f"  （已合并 {duplicate_count} 行重复输入）"
        if blank_count > 0:
            stats_text += f"  （忽略 {blank_count} 空行）"

        tk.Label(
            summary_card,
            text=stats_text,
            bg=BG_SUBTLE,
            fg=COLOR_INFO,
            font=(ui_font, 9, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(4, 2))

        backup_note = "是（自动备份原文件）" if (create_backup and preview.file_exists) else "否"
        tk.Label(
            summary_card,
            text=f"已选订阅源（{len(preview.affected_feeds)} 条）  |  写入前备份：{backup_note}",
            bg=BG_SUBTLE,
            fg=TEXT_MUTED,
            font=(ui_font, 8),
            anchor=tk.W,
        ).pack(fill=tk.X)

        btn_row = ttk.Frame(container)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(12, 0))
        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))

        has_changes = bool(preview.to_add or preview.to_overwrite)
        self.write_btn = tk.Button(
            btn_row,
            text=primary_label if has_changes else "无可写入项",
            command=self._on_confirm,
            bg=ACCENT if has_changes else ACCENT_DISABLED,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            disabledforeground="#F0F0F0",
            relief=tk.FLAT,
            padx=18,
            pady=5,
            font=(ui_font, 9, "bold"),
            cursor="hand2" if has_changes else "arrow",
            state=tk.NORMAL if has_changes else tk.DISABLED,
        )
        self.write_btn.pack(side=tk.RIGHT)

        notebook = ttk.Notebook(container)
        notebook.pack(fill=tk.BOTH, expand=True)

        # Tab 1: rule actions list
        tab_list = ttk.Frame(notebook, padding=8)
        notebook.add(tab_list, text=f"规则清单 ({len(preview.actions)})")

        tree = ttk.Treeview(
            tab_list,
            columns=("idx", "title", "action"),
            show="headings",
            selectmode="none",
        )
        tree.heading("idx", text="#")
        tree.heading("title", text="作品名")
        tree.heading("action", text="操作")
        tree.column("idx", width=50, stretch=False, anchor=tk.CENTER)
        tree.column("title", width=480, stretch=True)
        tree.column("action", width=110, stretch=False, anchor=tk.CENTER)
        tree.tag_configure("add", foreground=COLOR_OK)
        tree.tag_configure("overwrite", foreground=COLOR_WARN)
        tree.tag_configure("skip", foreground=TEXT_MUTED)

        action_label = {"add": "新增", "overwrite": "覆盖", "skip": "跳过（已存在）"}
        for idx, act in enumerate(preview.actions, start=1):
            tree.insert("", tk.END, values=(idx, act.title, action_label[act.action]), tags=(act.action,))

        ybar = ttk.Scrollbar(tab_list, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=ybar.set)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ybar.pack(side=tk.RIGHT, fill=tk.Y)

        # Tab 2: affected feeds
        tab_feeds = ttk.Frame(notebook, padding=8)
        notebook.add(tab_feeds, text=f"订阅源 ({len(preview.affected_feeds)})")
        feeds_box = tk.Text(
            tab_feeds,
            width=40,
            height=8,
            font=(mono_font, 9),
            bg=BG_SUBTLE,
            fg=TEXT_PRIMARY,
            relief=tk.FLAT,
            padx=8,
            pady=6,
            wrap=tk.NONE,
        )
        feeds_box.insert("1.0", "\n".join(preview.affected_feeds))
        feeds_box.configure(state=tk.DISABLED)
        feeds_box.pack(fill=tk.BOTH, expand=True)

        # Tab 3: JSON sample
        tab_json = ttk.Frame(notebook, padding=8)
        notebook.add(tab_json, text="单条 JSON 示例")
        json_box = tk.Text(
            tab_json,
            width=40,
            height=8,
            font=(mono_font, 9),
            bg=BG_SUBTLE,
            fg=TEXT_PRIMARY,
            relief=tk.FLAT,
            padx=8,
            pady=6,
            wrap=tk.NONE,
        )
        json_y = ttk.Scrollbar(tab_json, orient=tk.VERTICAL, command=json_box.yview)
        json_box.configure(yscrollcommand=json_y.set)
        json_box.insert("1.0", preview.sample_json)
        json_box.configure(state=tk.DISABLED)
        json_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        json_y.pack(side=tk.RIGHT, fill=tk.Y)

    def _on_confirm(self) -> None:
        self.confirmed = True
        self.destroy()


class QbitRssApp:
    """Main application window."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        dpi_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        win_w = min(sw - 60, int(980 * dpi_scale))
        win_h = min(sh - 80, int(680 * dpi_scale))
        self.root.minsize(min(win_w, int(780 * dpi_scale)), min(win_h, int(520 * dpi_scale)))
        _center_window(self.root, win_w, win_h)

        self.ui_font = _pick_ui_font(root)
        self.mono_font = _pick_mono_font(root)

        self._configure_styles()

        self.config: AppConfig = load_app_config()
        self.qbit_path_var = tk.StringVar(value=self.config.qbit_path)
        self.strategy_var = tk.StringVar(value=self.config.duplicate_strategy)
        self.backup_var = tk.BooleanVar(value=self.config.create_backup)
        self.status_var = tk.StringVar(value="就绪")
        self.resolved_var = tk.StringVar(value="")
        self.running_warn_var = tk.StringVar(value="")
        self.title_count_var = tk.StringVar(value="已识别 0 个作品名")
        self.feed_count_var = tk.StringVar(value="已选 0 / 0")

        self._feed_vars: dict[str, tk.BooleanVar] = {}
        self._feed_url_labels: list[tk.Label] = []
        self._resolved_rules_path: Path | None = None
        self._refresh_job: str | None = None
        self._mousewheel_bound = False

        self._build_ui()
        self._render_feeds()

        # Auto-detect on first run when no path has been saved yet.
        if not self.qbit_path_var.get().strip():
            self._auto_detect_path(silent_if_missing=True)
        else:
            self._refresh_path_status()

        self._update_title_count()
        self.root.bind("<Control-Return>", lambda _e: self._on_apply_clicked())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure("TLabel", font=(self.ui_font, 9))
        style.configure("TButton", font=(self.ui_font, 9), padding=(8, 3))
        style.configure("TRadiobutton", font=(self.ui_font, 9))
        style.configure("TCheckbutton", font=(self.ui_font, 9))
        style.configure("TLabelframe.Label", font=(self.ui_font, 9, "bold"), foreground=TEXT_PRIMARY)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        # --- Section 1: qBittorrent path ---
        path_frame = ttk.LabelFrame(outer, text="1. qBittorrent 路径设置", padding=10)
        path_frame.pack(side=tk.TOP, fill=tk.X, pady=(0, 10))
        path_frame.columnconfigure(0, weight=1)

        entry_row = ttk.Frame(path_frame)
        entry_row.grid(row=0, column=0, sticky=tk.EW)
        entry_row.columnconfigure(0, weight=1)

        self.path_entry = ttk.Entry(entry_row, textvariable=self.qbit_path_var, font=(self.ui_font, 9))
        self.path_entry.grid(row=0, column=0, sticky=tk.EW, padx=(0, 8))
        self.path_entry.bind("<KeyRelease>", lambda _e: self._schedule_path_refresh())
        self.path_entry.bind("<FocusOut>", lambda _e: self._refresh_path_status(save=True))

        ttk.Button(entry_row, text="自动检测", command=self._auto_detect_path).grid(row=0, column=1, padx=(0, 4))
        ttk.Button(entry_row, text="选择目录...", command=self._browse_dir).grid(row=0, column=2, padx=(0, 4))
        ttk.Button(entry_row, text="选择JSON...", command=self._browse_json).grid(row=0, column=3, padx=(0, 4))
        ttk.Button(entry_row, text="打开位置", command=self._open_rules_folder).grid(row=0, column=4)

        status_row = ttk.Frame(path_frame)
        status_row.grid(row=1, column=0, sticky=tk.EW, pady=(6, 0))
        status_row.columnconfigure(0, weight=1)

        self.resolved_label = tk.Label(
            status_row,
            textvariable=self.resolved_var,
            font=(self.ui_font, 8),
            fg=TEXT_MUTED,
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self.resolved_label.grid(row=0, column=0, sticky=tk.EW)

        self.view_rules_btn = ttk.Button(
            status_row,
            text="查看全部规则",
            command=self._show_existing_rules,
            state=tk.DISABLED,
        )
        self.view_rules_btn.grid(row=0, column=1, sticky=tk.E, padx=(8, 0))

        self.running_warn_label = tk.Label(
            path_frame,
            textvariable=self.running_warn_var,
            font=(self.ui_font, 8, "bold"),
            fg=COLOR_WARN,
            bg=WARN_BG,
            anchor=tk.W,
            padx=8,
            pady=3,
        )

        # --- Pack bottom bars FIRST so resizing/text size can never clip them ---
        action_bar = ttk.Frame(outer)
        action_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        self.status_label = ttk.Label(
            action_bar,
            textvariable=self.status_var,
            foreground=TEXT_MUTED,
            font=(self.ui_font, 9),
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.apply_btn = tk.Button(
            action_bar,
            text="新增规则",
            command=self._on_apply_clicked,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_HOVER,
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=24,
            pady=6,
            font=(self.ui_font, 10, "bold"),
            cursor="hand2",
        )
        self.apply_btn.pack(side=tk.RIGHT, padx=(8, 0))

        ttk.Button(action_bar, text="预览变更", command=self._on_preview_clicked).pack(side=tk.RIGHT)

        opt_frame = ttk.Frame(outer)
        opt_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 6))

        ttk.Label(opt_frame, text="同名规则：", font=(self.ui_font, 9)).pack(side=tk.LEFT)
        ttk.Radiobutton(
            opt_frame,
            text="跳过（推荐）",
            variable=self.strategy_var,
            value="skip",
            command=self._save_config,
        ).pack(side=tk.LEFT, padx=(4, 8))
        ttk.Radiobutton(
            opt_frame,
            text="覆盖",
            variable=self.strategy_var,
            value="overwrite",
            command=self._save_config,
        ).pack(side=tk.LEFT, padx=(0, 16))

        ttk.Checkbutton(
            opt_frame,
            text="写入前自动备份原文件",
            variable=self.backup_var,
            command=self._save_config,
        ).pack(side=tk.LEFT)

        ttk.Button(opt_frame, text="编辑规则模板", command=self._show_template).pack(side=tk.RIGHT)
        ttk.Button(opt_frame, text="打开备份目录", command=self._open_backups_folder).pack(
            side=tk.RIGHT, padx=(0, 6)
        )

        # --- Section 2: Main split (Titles | Feeds) ---
        paned = ttk.PanedWindow(outer, orient=tk.HORIZONTAL)
        paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=(0, 6))

        # Left panel: batch titles
        left_frame = ttk.LabelFrame(paned, text="2. 批量输入作品名（每行一个）", padding=10)
        paned.add(left_frame, weight=45)

        left_top = ttk.Frame(left_frame)
        left_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(
            left_top,
            text="自动去首尾空格、忽略空行和重复项",
            foreground=TEXT_MUTED,
            font=(self.ui_font, 8),
        ).pack(side=tk.LEFT)
        ttk.Label(
            left_top,
            textvariable=self.title_count_var,
            foreground=COLOR_INFO,
            font=(self.ui_font, 8, "bold"),
        ).pack(side=tk.RIGHT)

        text_box_wrap = tk.Frame(left_frame, highlightbackground=BORDER_COLOR, highlightthickness=1, bg=BG_CARD)
        text_box_wrap.pack(fill=tk.BOTH, expand=True)

        self.titles_text = tk.Text(
            text_box_wrap,
            width=28,
            height=10,
            font=(self.ui_font, 10),
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            relief=tk.FLAT,
            padx=8,
            pady=8,
            undo=True,
            wrap=tk.NONE,
        )
        t_ybar = ttk.Scrollbar(text_box_wrap, orient=tk.VERTICAL, command=self.titles_text.yview)
        self.titles_text.configure(yscrollcommand=t_ybar.set)
        self.titles_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_ybar.pack(side=tk.RIGHT, fill=tk.Y)
        self.titles_text.bind("<KeyRelease>", lambda _e: self._update_title_count())
        self.titles_text.bind("<<Paste>>", lambda _e: self.root.after(10, self._update_title_count))

        left_btns = ttk.Frame(left_frame)
        left_btns.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(left_btns, text="粘贴并追加", command=self._paste_append_titles).pack(side=tk.LEFT)
        ttk.Button(left_btns, text="清空", command=self._clear_titles).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(
            left_btns,
            text="Ctrl+Enter 快速确认",
            foreground=TEXT_MUTED,
            font=(self.ui_font, 8),
        ).pack(side=tk.RIGHT)

        # Right panel: feeds checklist
        right_frame = ttk.LabelFrame(paned, text="3. 订阅源预设与勾选（affectedFeeds）", padding=10)
        paned.add(right_frame, weight=55)

        right_top = ttk.Frame(right_frame)
        right_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(right_top, text="全选", width=6, command=lambda: self._set_all_feeds(True)).pack(side=tk.LEFT)
        ttk.Button(right_top, text="全不选", width=7, command=lambda: self._set_all_feeds(False)).pack(
            side=tk.LEFT, padx=(4, 0)
        )
        ttk.Label(
            right_top,
            textvariable=self.feed_count_var,
            foreground=COLOR_INFO,
            font=(self.ui_font, 8, "bold"),
        ).pack(side=tk.RIGHT)

        feed_box_wrap = tk.Frame(right_frame, highlightbackground=BORDER_COLOR, highlightthickness=1, bg=BG_CARD)
        feed_box_wrap.pack(fill=tk.BOTH, expand=True)

        self.feeds_canvas = tk.Canvas(feed_box_wrap, bg=BG_CARD, highlightthickness=0, width=320, height=200)
        f_ybar = ttk.Scrollbar(feed_box_wrap, orient=tk.VERTICAL, command=self.feeds_canvas.yview)
        self.feeds_inner = tk.Frame(self.feeds_canvas, bg=BG_CARD)
        self._feeds_win_id = self.feeds_canvas.create_window((0, 0), window=self.feeds_inner, anchor=tk.NW)
        self.feeds_canvas.configure(yscrollcommand=f_ybar.set)

        self.feeds_inner.bind(
            "<Configure>",
            lambda _e: self.feeds_canvas.configure(scrollregion=self.feeds_canvas.bbox("all")),
        )
        self.feeds_canvas.bind("<Configure>", self._on_feeds_canvas_configure)
        self.feeds_canvas.bind("<Enter>", lambda _e: self._bind_feed_mousewheel(True))
        self.feeds_canvas.bind("<Leave>", lambda _e: self._bind_feed_mousewheel(False))

        self.feeds_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        f_ybar.pack(side=tk.RIGHT, fill=tk.Y)

        right_btns = ttk.Frame(right_frame)
        right_btns.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(right_btns, text="新增订阅源", command=self._add_feed).pack(side=tk.LEFT)
        ttk.Button(right_btns, text="从 feeds.json 导入", command=self._import_feeds_from_qbit).pack(
            side=tk.LEFT, padx=(6, 0)
        )

    def _on_feeds_canvas_configure(self, event: tk.Event) -> None:
        self.feeds_canvas.itemconfigure(self._feeds_win_id, width=event.width)
        wrap = max(160, event.width - 135)
        for lbl in self._feed_url_labels:
            if lbl.winfo_exists():
                lbl.configure(wraplength=wrap)

    def _bind_feed_mousewheel(self, enable: bool) -> None:
        if enable and not self._mousewheel_bound:
            self.feeds_canvas.bind_all("<MouseWheel>", self._on_feed_mousewheel)
            self._mousewheel_bound = True
        elif not enable and self._mousewheel_bound:
            self.feeds_canvas.unbind_all("<MouseWheel>")
            self._mousewheel_bound = False

    def _on_feed_mousewheel(self, event: tk.Event) -> None:
        if self.feeds_canvas.winfo_exists():
            self.feeds_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # --- Path helpers ---

    def _schedule_path_refresh(self) -> None:
        if self._refresh_job is not None:
            self.root.after_cancel(self._refresh_job)
        self._refresh_job = self.root.after(250, lambda: self._refresh_path_status(save=False))

    def _refresh_path_status(self, save: bool = False) -> None:
        self._refresh_job = None
        raw = self.qbit_path_var.get().strip()
        if not raw:
            self._resolved_rules_path = None
            self.resolved_var.set("未设置路径。可点击“自动检测”或手动选择 qBittorrent 目录 / download_rules.json。")
            self.resolved_label.configure(fg=TEXT_MUTED)
            self.view_rules_btn.configure(text="查看全部规则", state=tk.DISABLED)
            self._update_running_warning()
            return

        try:
            rules_path = resolve_download_rules_path(raw)
        except ValueError as exc:
            self._resolved_rules_path = None
            self.resolved_var.set(f"路径无效：{exc}")
            self.resolved_label.configure(fg=COLOR_ERR)
            self.view_rules_btn.configure(text="查看全部规则", state=tk.DISABLED)
            self._update_running_warning()
            return

        self._resolved_rules_path = rules_path
        if save:
            self._save_config()

        if rules_path.is_file():
            try:
                rules, _, _ = load_rules_file(rules_path)
            except ValueError as exc:
                self.resolved_var.set(f"配置文件读取失败：{rules_path}  —  {exc}")
                self.resolved_label.configure(fg=COLOR_ERR)
                self.view_rules_btn.configure(text="查看全部规则", state=tk.DISABLED)
            else:
                self.resolved_var.set(f"目标文件：{rules_path}（当前已有 {len(rules)} 条规则）")
                self.resolved_label.configure(fg=COLOR_OK)
                self.view_rules_btn.configure(text=f"查看全部规则 ({len(rules)})", state=tk.NORMAL)
        else:
            self.resolved_var.set(f"目标文件：{rules_path}（文件尚不存在，写入时将自动创建）")
            self.resolved_label.configure(fg=COLOR_INFO)
            self.view_rules_btn.configure(text="查看全部规则", state=tk.DISABLED)

        self._update_running_warning()

    def _update_running_warning(self) -> None:
        if is_qbittorrent_running():
            self.running_warn_var.set("⚠ 检测到 qBittorrent 正在运行，建议先关闭后再写入，以免退出时被旧配置覆盖。")
            self.running_warn_label.grid(row=2, column=0, sticky=tk.EW, pady=(6, 0))
        else:
            self.running_warn_var.set("")
            self.running_warn_label.grid_forget()

    def _auto_detect_path(self, silent_if_missing: bool = False) -> None:
        detected = detect_qbittorrent_paths()
        if not detected:
            if not silent_if_missing:
                messagebox.showinfo(
                    "未检测到",
                    "未自动检测到 qBittorrent 安装或配置目录，请手动选择目录或 download_rules.json 文件。",
                    parent=self.root,
                )
            self._refresh_path_status()
            return

        chosen: DetectedPath | None
        if silent_if_missing or len(detected) == 1:
            chosen = detected[0]
        else:
            dlg = PathPickerDialog(self.root, self.ui_font, detected)
            self.root.wait_window(dlg)
            chosen = dlg.result

        if chosen is not None:
            # Prefer displaying install dir when portable install was detected, otherwise JSON path.
            display_val = str(chosen.install_dir or chosen.rules_path)
            self.qbit_path_var.set(display_val)
            self._save_config()
            self._refresh_path_status()
            self._set_status(f"已自动定位到：{chosen.rules_path}（{chosen.source}）")

    def _browse_dir(self) -> None:
        initial = self.qbit_path_var.get().strip() or None
        folder = filedialog.askdirectory(
            parent=self.root,
            title="选择 qBittorrent 安装目录或配置目录",
            initialdir=initial if initial and Path(initial).is_dir() else None,
        )
        if folder:
            self.qbit_path_var.set(folder)
            self._save_config()
            self._refresh_path_status()

    def _browse_json(self) -> None:
        initial_dir = None
        if self._resolved_rules_path and self._resolved_rules_path.parent.is_dir():
            initial_dir = str(self._resolved_rules_path.parent)
        file_path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 download_rules.json",
            initialdir=initial_dir,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if file_path:
            self.qbit_path_var.set(file_path)
            self._save_config()
            self._refresh_path_status()

    def _open_rules_folder(self) -> None:
        if self._resolved_rules_path is None:
            messagebox.showinfo("提示", "请先设置有效的 qBittorrent 路径。", parent=self.root)
            return
        folder = self._resolved_rules_path.parent
        if not folder.exists():
            messagebox.showinfo("提示", f"目录尚不存在：\n{folder}", parent=self.root)
            return
        _open_folder_in_explorer(folder)

    def _open_backups_folder(self) -> None:
        _open_folder_in_explorer(get_default_backup_dir())

    # --- Titles helpers ---

    def _update_title_count(self) -> None:
        parsed = parse_titles(self.titles_text.get("1.0", tk.END))
        text = f"已识别 {len(parsed.titles)} 个作品名"
        if parsed.duplicate_count > 0:
            text += f"（去重 {parsed.duplicate_count}）"
        self.title_count_var.set(text)

    def _paste_append_titles(self) -> None:
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            return
        if not clip.strip():
            return
        current = self.titles_text.get("1.0", "end-1c")
        sep = "\n" if current and not current.endswith("\n") else ""
        self.titles_text.insert(tk.END, f"{sep}{clip.rstrip()}\n")
        self._update_title_count()

    def _clear_titles(self) -> None:
        self.titles_text.delete("1.0", tk.END)
        self._update_title_count()

    # --- Feeds helpers ---

    def _render_feeds(self) -> None:
        for child in self.feeds_inner.winfo_children():
            child.destroy()

        prev_checked = {url for url, var in self._feed_vars.items() if var.get()}
        if not prev_checked and not self._feed_vars:
            prev_checked = set(self.config.selected_feed_urls)

        self._feed_vars.clear()
        self._feed_url_labels.clear()

        if not self.config.feeds:
            tk.Label(
                self.feeds_inner,
                text="暂无预设订阅源。\n请点击下方“新增订阅源”或“从 feeds.json 导入”。",
                bg=BG_CARD,
                fg=TEXT_MUTED,
                font=(self.ui_font, 9),
                pady=30,
            ).pack(fill=tk.X)
            self._update_feed_count()
            return

        for idx, item in enumerate(self.config.feeds):
            row_bg = BG_CARD if idx % 2 == 0 else "#FAFBFC"
            row = tk.Frame(self.feeds_inner, bg=row_bg, padx=8, pady=6)
            row.pack(fill=tk.X)
            row.columnconfigure(0, weight=1)

            var = tk.BooleanVar(value=item.url in prev_checked)
            self._feed_vars[item.url] = var

            left_box = tk.Frame(row, bg=row_bg)
            left_box.grid(row=0, column=0, sticky=tk.EW)

            cb = tk.Checkbutton(
                left_box,
                text=item.name,
                variable=var,
                command=self._on_feed_toggle,
                bg=row_bg,
                activebackground=row_bg,
                fg=TEXT_PRIMARY,
                font=(self.ui_font, 9, "bold"),
                anchor=tk.W,
                justify=tk.LEFT,
                cursor="hand2",
            )
            cb.pack(fill=tk.X, anchor=tk.W)

            url_label = tk.Label(
                left_box,
                text=item.url,
                bg=row_bg,
                fg=TEXT_MUTED,
                font=(self.ui_font, 8),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=max(160, self.feeds_canvas.winfo_width() - 135),
            )
            url_label.pack(fill=tk.X, anchor=tk.W, padx=(24, 6))
            url_label.bind("<Button-1>", lambda _e, v=var: self._toggle_var(v))
            self._feed_url_labels.append(url_label)

            btn_box = tk.Frame(row, bg=row_bg)
            btn_box.grid(row=0, column=1, sticky=tk.NE, padx=(6, 0))

            tk.Button(
                btn_box,
                text="编辑",
                command=lambda i=idx: self._edit_feed(i),
                bg=row_bg,
                fg=COLOR_INFO,
                activebackground=row_bg,
                relief=tk.FLAT,
                font=(self.ui_font, 8),
                cursor="hand2",
                padx=4,
            ).pack(side=tk.LEFT)
            tk.Button(
                btn_box,
                text="删除",
                command=lambda i=idx: self._delete_feed(i),
                bg=row_bg,
                fg=COLOR_ERR,
                activebackground=row_bg,
                relief=tk.FLAT,
                font=(self.ui_font, 8),
                cursor="hand2",
                padx=4,
            ).pack(side=tk.LEFT)

            sep = tk.Frame(self.feeds_inner, bg="#EAEEF2", height=1)
            sep.pack(fill=tk.X)

        self._update_feed_count()

    def _toggle_var(self, var: tk.BooleanVar) -> None:
        var.set(not var.get())
        self._on_feed_toggle()

    def _on_feed_toggle(self) -> None:
        self._update_feed_count()
        self._save_config()

    def _update_feed_count(self) -> None:
        selected = sum(1 for var in self._feed_vars.values() if var.get())
        total = len(self.config.feeds)
        self.feed_count_var.set(f"已选 {selected} / {total}")

    def _set_all_feeds(self, checked: bool) -> None:
        for var in self._feed_vars.values():
            var.set(checked)
        self._on_feed_toggle()

    def _get_selected_feed_urls(self) -> list[str]:
        return [item.url for item in self.config.feeds if self._feed_vars.get(item.url) and self._feed_vars[item.url].get()]

    def _add_feed(self) -> None:
        existing_urls = {f.url for f in self.config.feeds}
        dlg = FeedEditDialog(self.root, self.ui_font, existing_urls)
        self.root.wait_window(dlg)
        if dlg.result is None:
            return
        self.config.feeds.append(dlg.result)
        self._render_feeds()
        self._feed_vars[dlg.result.url].set(False)
        self._on_feed_toggle()
        self._set_status(f"已新增订阅源：{dlg.result.name}")

    def _edit_feed(self, index: int) -> None:
        current = self.config.feeds[index]
        was_checked = self._feed_vars.get(current.url) and self._feed_vars[current.url].get()
        existing_urls = {f.url for f in self.config.feeds}
        dlg = FeedEditDialog(self.root, self.ui_font, existing_urls, item=current)
        self.root.wait_window(dlg)
        if dlg.result is None:
            return
        self.config.feeds[index] = dlg.result
        self._render_feeds()
        if was_checked:
            self._feed_vars[dlg.result.url].set(True)
        self._update_feed_count()
        self._save_config()
        self._set_status(f"已更新订阅源：{dlg.result.name}")

    def _delete_feed(self, index: int) -> None:
        current = self.config.feeds[index]
        if not messagebox.askyesno(
            "确认删除",
            f"确定要删除以下订阅源预设吗？\n\n{current.name}\n{current.url}",
            parent=self.root,
        ):
            return
        self.config.feeds.pop(index)
        self._render_feeds()
        self._save_config()
        self._set_status(f"已删除订阅源：{current.name}")

    def _import_feeds_from_qbit(self) -> None:
        self._refresh_path_status()
        if self._resolved_rules_path is None:
            messagebox.showwarning("提示", "请先设置有效的 qBittorrent 路径。", parent=self.root)
            return
        try:
            items = load_feeds_from_qbittorrent(self._resolved_rules_path)
        except Exception as exc:
            messagebox.showerror("读取失败", f"读取 feeds.json 失败：\n{exc}", parent=self.root)
            return
        if not items:
            feeds_path = self._resolved_rules_path.parent / "feeds.json"
            messagebox.showinfo(
                "未找到订阅源",
                f"未在以下位置找到可用的 feeds.json 或其中没有订阅源：\n{feeds_path}",
                parent=self.root,
            )
            return

        existing_urls = {f.url for f in self.config.feeds}
        dlg = ImportFeedsDialog(self.root, self.ui_font, items, existing_urls)
        self.root.wait_window(dlg)
        if not dlg.result:
            return

        added_count = 0
        new_urls: list[str] = []
        for item in dlg.result:
            if item.url in existing_urls:
                continue
            self.config.feeds.append(item)
            existing_urls.add(item.url)
            new_urls.append(item.url)
            added_count += 1

        if added_count:
            self._render_feeds()
            for url in new_urls:
                if url in self._feed_vars:
                    self._feed_vars[url].set(False)
            self._update_feed_count()
            self._save_config()
            self._set_status(f"已从 feeds.json 导入 {added_count} 条新订阅源。")
        else:
            self._set_status("所选订阅源已全部存在于预设列表中。")

    # --- Preview & Apply ---

    def _validate_and_preview(self) -> tuple[BatchPreview, int, int, list[str], list[str]] | None:
        self._refresh_path_status(save=True)
        if self._resolved_rules_path is None:
            messagebox.showwarning("提示", "请先设置有效的 qBittorrent 安装目录或 download_rules.json 路径。", parent=self.root)
            return None

        parsed = parse_titles(self.titles_text.get("1.0", tk.END))
        if not parsed.titles:
            messagebox.showwarning("提示", "请先输入至少一个作品名（每行一个）。", parent=self.root)
            self.titles_text.focus_set()
            return None

        selected_feeds = dedupe_preserve_order(self._get_selected_feed_urls())
        if not selected_feeds:
            messagebox.showwarning("提示", "请至少勾选一个订阅源（affectedFeeds）。", parent=self.root)
            return None

        try:
            preview = preview_batch_add(
                rules_path=self._resolved_rules_path,
                titles=parsed.titles,
                affected_feeds=selected_feeds,
                duplicate_strategy=self.strategy_var.get(),
                template=self.config.rule_template,
            )
        except ValueError as exc:
            messagebox.showerror("读取失败", str(exc), parent=self.root)
            return None

        return preview, parsed.blank_count, parsed.duplicate_count, parsed.titles, selected_feeds

    def _run_preview_and_maybe_write(self, primary_label: str) -> None:
        bundle = self._validate_and_preview()
        if bundle is None:
            return
        preview, blank_count, dup_count, titles, selected_feeds = bundle
        qbit_running = is_qbittorrent_running()

        dlg = ConfirmPreviewDialog(
            parent=self.root,
            ui_font=self.ui_font,
            mono_font=self.mono_font,
            preview=preview,
            blank_count=blank_count,
            duplicate_count=dup_count,
            create_backup=self.backup_var.get(),
            qbit_running=qbit_running,
            primary_label=primary_label,
        )
        self.root.wait_window(dlg)
        if not dlg.confirmed:
            return

        try:
            result = apply_batch_add(
                rules_path=preview.rules_path,
                titles=titles,
                affected_feeds=selected_feeds,
                duplicate_strategy=self.strategy_var.get(),
                create_backup=self.backup_var.get(),
                template=self.config.rule_template,
            )
        except Exception as exc:
            messagebox.showerror("写入失败", f"保存 download_rules.json 时出错：\n{exc}", parent=self.root)
            return

        self._refresh_path_status()
        summary_lines = [
            f"写入完成：{result.rules_path}",
            "",
            f"• 新增：{len(result.added)} 条",
            f"• 覆盖：{len(result.overwritten)} 条",
            f"• 跳过：{len(result.skipped)} 条",
            f"• 文件当前总规则数：{result.total_count} 条",
        ]
        if result.backup_path is not None:
            summary_lines.extend(["", f"原文件已备份至：\n{result.backup_path}"])
        if is_qbittorrent_running():
            summary_lines.extend(["", "提示：检测到 qBittorrent 正在运行，若未重启可能不会立即加载新规则。"])

        self._set_status(
            f"已完成：新增 {len(result.added)} 条，覆盖 {len(result.overwritten)} 条，跳过 {len(result.skipped)} 条。"
        )
        messagebox.showinfo("完成", "\n".join(summary_lines), parent=self.root)

    def _on_preview_clicked(self) -> None:
        self._run_preview_and_maybe_write(primary_label="直接写入")

    def _on_apply_clicked(self) -> None:
        self._run_preview_and_maybe_write(primary_label="确认写入")

    def _show_template(self) -> None:
        dlg = TemplateDialog(self.root, self.ui_font, self.mono_font, self.config.rule_template)
        self.root.wait_window(dlg)
        if dlg.result is not None:
            self.config.rule_template = dlg.result
            self._save_config()
            self._set_status("已保存自定义规则模板。")

    def _show_existing_rules(self) -> None:
        if self._resolved_rules_path is None or not self._resolved_rules_path.is_file():
            messagebox.showinfo("提示", "当前配置文件尚不存在。", parent=self.root)
            return
        dlg = ExistingRulesDialog(
            self.root,
            self.ui_font,
            self.mono_font,
            self._resolved_rules_path,
            create_backup=self.backup_var.get(),
        )
        self.root.wait_window(dlg)
        if dlg.did_modify:
            self._refresh_path_status()
            self._set_status("已更新现有规则，规则数量已刷新。")

    # --- Persistence & misc ---

    def _save_config(self) -> None:
        self.config.qbit_path = self.qbit_path_var.get().strip()
        self.config.selected_feed_urls = self._get_selected_feed_urls()
        self.config.duplicate_strategy = self.strategy_var.get()
        self.config.create_backup = bool(self.backup_var.get())
        try:
            save_app_config(self.config)
        except OSError:
            pass

    def _set_status(self, message: str) -> None:
        self.status_var.set(message)

    def _on_close(self) -> None:
        if self._refresh_job is not None:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None
        self._save_config()
        self.root.destroy()


def run() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    QbitRssApp(root)
    root.mainloop()
