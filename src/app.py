import ctypes
import io
import os
import queue
import sys
import tkinter as tk
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk
from tkinterdnd2 import DND_FILES, TkinterDnD

import catalogs
from appearance import PALETTES, brand_mark, rounded_surface, system_theme
from catalogs import Match
from library import FIELDS, IMAGES, MAX_IMAGE, OTHER, SUPPORTED, Book, image_bytes, read_book, writable_fields, write_book

FONT = "Segoe UI"
PARALLEL_SEARCHES = 2
WRITE_STATES = {"In coda", "Salvataggio…"}
LIBRARY_FILTERS = {
    "Tutti gli stati": None,
    "Da cercare": {"Da cercare", "Lettura…"},
    "Da rivedere": {"Da rivedere"},
    "Salvati": {"Salvato"},
    "Con problemi": {"Errore", "Nessuna proposta", "Non supportato"},
}


@dataclass
class Row:
    path: Path
    status: str = "Da cercare"
    book: Book | None = None
    query: tuple = ("", "", "")
    matches: list = field(default_factory=list)
    reports: dict = field(default_factory=dict)
    current: Match | None = None
    local_cover: bytes | None = None
    error: str = ""


class App:
    def __init__(self, root):
        self.root = root
        self.rows = {}
        self.paths = set()
        self.cache = {}
        self.image_jobs = set()
        self.events = queue.Queue()
        self.io = ThreadPoolExecutor(max_workers=4)
        self.network = ThreadPoolExecutor(max_workers=PARALLEL_SEARCHES)
        self.batch = deque()
        self.searching = set()
        self.loading = {}
        self.active_id = None
        self.displayed = []
        self.writes = 0
        self.closing = False
        self.refreshing = False
        self.preview_refresh = None
        self.filter_job = None
        self.metadata_preference = None
        self.theme = system_theme()
        self.palette = PALETTES[self.theme]
        self.skins = {}
        self.brand_small = ImageTk.PhotoImage(brand_mark(38), master=root)
        self.brand_large = ImageTk.PhotoImage(brand_mark(76), master=root)
        self.query = tk.StringVar()
        self.volume = tk.StringVar()
        self.isbn = tk.StringVar()
        self.library_query = tk.StringVar()
        self.library_state = tk.StringVar(value="Tutti gli stati")
        self.style()
        self.build()
        self.root.after_idle(self.title_bar)
        self.root.after(70, self.poll)

    def style(self):
        palette = self.palette
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), background=palette.background, foreground=palette.text)
        style.configure("TFrame", background=palette.background)
        style.configure("Panel.TFrame", background=palette.panel)
        style.configure("Card.TFrame", background=palette.background, relief="solid", borderwidth=1,
                        bordercolor=palette.line, lightcolor=palette.line, darkcolor=palette.line)
        style.configure("Divider.TFrame", background=palette.line)
        style.configure("TPanedwindow", background=palette.background, sashwidth=12)
        style.configure("TSeparator", background=palette.line)
        style.configure("TLabel", background=palette.background, foreground=palette.text)
        style.configure("Panel.TLabel", background=palette.panel, foreground=palette.text)
        style.configure("Muted.TLabel", foreground=palette.muted)
        style.configure("PanelMuted.TLabel", background=palette.panel, foreground=palette.muted)
        style.configure("Title.TLabel", font=(FONT, 20, "bold"))
        style.configure("Welcome.TLabel", font=(FONT, 29, "bold"))
        style.configure("Section.TLabel", font=(FONT, 14, "bold"), background=palette.panel)
        style.configure("Workspace.TLabel", font=(FONT, 20, "bold"))
        style.configure("CardTitle.TLabel", font=(FONT, 13, "bold"), background=palette.panel)
        style.configure("Status.TLabel", font=(FONT, 9), foreground=palette.muted)
        style.configure("Accent.TLabel", font=(FONT, 9, "bold"), background=palette.panel, foreground=palette.accent)
        style.configure("Warning.TLabel", background=palette.panel, foreground=palette.warning)
        style.configure("TButton", background=palette.panel, foreground=palette.text, padding=(12, 7))
        style.configure("Primary.TButton", foreground=palette.on_accent, font=(FONT, 10, "bold"))
        style.configure("Compact.TButton", padding=(7, 5), font=(FONT, 9))
        style.configure("Apple.TButton", foreground=palette.accent, font=(FONT, 9, "bold"), padding=(9, 5))
        style.map("TButton", foreground=[("disabled", palette.muted)])
        style.map("Primary.TButton", foreground=[("disabled", palette.muted), ("!disabled", palette.on_accent)])
        style.map("Apple.TButton", foreground=[("disabled", palette.muted)])
        self.button_surfaces(style)
        card = f"{self.theme}.card.surface"
        if card not in self.skins:
            card_image = ImageTk.PhotoImage(rounded_surface(palette.panel, palette.line, size=34, radius=12),
                                            master=self.root)
            style.element_create(card, "image", card_image, border=14, sticky="nswe")
            self.skins[card] = card_image
        style.layout("Card.TFrame", [(card, {"sticky": "nswe"})])
        style.configure("Horizontal.TProgressbar", background=palette.accent, troughcolor=palette.raised,
                        bordercolor=palette.raised, lightcolor=palette.accent, darkcolor=palette.accent, thickness=6)
        for field in ("TEntry", "TCombobox"):
            style.configure(field, fieldbackground=palette.inset, background=palette.raised, foreground=palette.text,
                            insertcolor=palette.text, bordercolor=palette.line, padding=6,
                            lightcolor=palette.line, darkcolor=palette.line, arrowcolor=palette.muted)
            style.map(field, bordercolor=[("focus", palette.accent)],
                      fieldbackground=[("readonly", palette.inset), ("disabled", palette.panel)],
                      foreground=[("disabled", palette.muted), ("readonly", palette.text)])
        self.root.option_add("*TCombobox*Listbox.background", palette.panel)
        self.root.option_add("*TCombobox*Listbox.foreground", palette.text)
        self.root.option_add("*TCombobox*Listbox.selectBackground", palette.selection)
        self.root.option_add("*TCombobox*Listbox.selectForeground", palette.text)
        style.configure("Treeview", background=palette.panel, fieldbackground=palette.panel, foreground=palette.text,
                        rowheight=37, borderwidth=0, bordercolor=palette.panel, relief="flat",
                        lightcolor=palette.panel, darkcolor=palette.panel)
        style.configure("Treeview.Heading", background=palette.raised, foreground=palette.muted, font=(FONT, 9, "bold"),
                        padding=(9, 7), borderwidth=0)
        style.map("Treeview", background=[("selected", palette.selection)], foreground=[("selected", palette.text)],
                  bordercolor=[("focus", palette.accent)])
        style.map("Treeview.Heading", background=[("active", palette.raised)])
        for name, background in (("TCheckbutton", palette.background), ("Panel.TCheckbutton", palette.panel)):
            style.configure(name, background=background, foreground=palette.text, focuscolor=palette.accent,
                            indicatorcolor=palette.inset)
            style.map(name, background=[("active", background)], foreground=[("disabled", palette.muted)],
                      indicatorcolor=[("selected", palette.accent)])
        style.configure("Vertical.TScrollbar", background=palette.raised, troughcolor=palette.panel,
                        bordercolor=palette.panel, arrowcolor=palette.muted, arrowsize=8,
                        lightcolor=palette.raised, darkcolor=palette.raised, gripcount=0)

    def button_surfaces(self, style):
        palette = self.palette
        for name, kind in (("TButton", "neutral"), ("Compact.TButton", "neutral"),
                           ("Primary.TButton", "primary"), ("Apple.TButton", "apple")):
            element = f"{self.theme}.{kind}.surface"
            if element not in self.skins:
                colors = {
                    "neutral": ((palette.panel, palette.line), (palette.raised, palette.line)),
                    "primary": ((palette.accent, palette.accent), (palette.hover, palette.hover)),
                    "apple": ((palette.selection, palette.line), (palette.raised, palette.accent)),
                }
                normal, hover = colors[kind]
                swatches = (normal, hover, (normal[0], palette.accent if kind != "primary" else palette.text),
                            (palette.inset, palette.line))
                images = [ImageTk.PhotoImage(rounded_surface(*swatch), master=self.root) for swatch in swatches]
                style.element_create(element, "image", images[0], ("disabled", images[3]), ("focus", images[2]),
                                     ("active", images[1]), border=7, sticky="nswe")
                self.skins[element] = images
            style.layout(name, [(element, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})
            ]})])

    def title_bar(self):
        if sys.platform == "win32":
            try:
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                enabled = ctypes.c_int(self.theme == "dark")
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
            except OSError:
                pass

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.palette = palette = PALETTES[self.theme]
        self.style()
        self.root.configure(background=palette.background)
        self.title_bar()
        self.theme_button.configure(text="Tema chiaro" if self.theme == "dark" else "Tema scuro")
        self.values.configure(bg=palette.panel, fg=palette.text, highlightbackground=palette.line,
                              highlightcolor=palette.accent, selectbackground=palette.selection)
        self.values.tag_configure("label", foreground=palette.muted)
        self.values.tag_configure("previous", foreground=palette.muted)
        for canvas in (self.current_canvas, self.match_canvas):
            canvas.configure(background=palette.panel)
            self.redraw(canvas)
        self.files.tag_configure("saved", foreground=palette.good)
        self.render()

    def build(self):
        root = self.root
        palette = self.palette
        root.title("MangaIndex")
        root.iconphoto(True, self.brand_large)
        root.configure(background=palette.background)
        width = min(1230, root.winfo_screenwidth() - 34)
        height = min(780, root.winfo_screenheight() - 82)
        root.geometry(f"{width}x{height}")
        root.minsize(950, 630)
        shell = ttk.Frame(root, padding=(19, 12))
        shell.pack(fill="both", expand=True)
        head = ttk.Frame(shell)
        head.pack(fill="x", pady=(0, 11))
        ttk.Label(head, image=self.brand_small).pack(side="left", padx=(0, 9))
        ttk.Label(head, text="MangaIndex", style="Title.TLabel").pack(side="left")
        self.theme_button = ttk.Button(head, text="Tema chiaro" if self.theme == "dark" else "Tema scuro",
                                       command=self.toggle_theme)
        self.theme_button.pack(side="right", padx=(12, 0))
        self.open_folder_button = ttk.Button(head, text="Apri cartella", command=self.open_folder)
        self.open_files_button = ttk.Button(head, text="Apri file", command=self.open_files)
        ttk.Frame(shell, style="Divider.TFrame", height=1).pack(fill="x", pady=(0, 13))
        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", lambda event: self.add_paths(root.tk.splitlist(event.data)))
        root.bind("<Control-o>", lambda _: self.open_files())
        root.bind("<Control-Shift-O>", lambda _: self.open_folder())
        root.bind("<Control-f>", self.focus_filter)
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.main_area = ttk.Frame(shell)
        self.main_area.pack(fill="both", expand=True)
        self.welcome = ttk.Frame(self.main_area)
        ttk.Label(self.welcome, image=self.brand_large).pack(pady=(0, 14))
        ttk.Label(self.welcome, text="Apri la libreria", style="Welcome.TLabel").pack()
        ttk.Label(self.welcome, text="Trascina un file o una cartella qui", style="Muted.TLabel").pack(pady=(5, 0))
        ttk.Label(self.welcome, text="CBZ, ZIP di immagini ed EPUB", style="Status.TLabel").pack(pady=(4, 17))
        welcome_actions = ttk.Frame(self.welcome)
        welcome_actions.pack()
        ttk.Button(welcome_actions, text="Apri cartella", command=self.open_folder,
                   style="Primary.TButton").pack(side="left", padx=(0, 7))
        ttk.Button(welcome_actions, text="Apri file", command=self.open_files).pack(side="left")

        self.body = body = ttk.Panedwindow(self.main_area, orient="horizontal")
        left = ttk.Frame(body, style="Card.TFrame", padding=(13, 14), width=332)
        right = ttk.Frame(body, width=748)
        body.add(left, weight=1)
        body.add(right, weight=4)
        library_head = ttk.Frame(left, style="Panel.TFrame")
        library_head.pack(fill="x", pady=(0, 8))
        self.library_title = ttk.Label(library_head, text="Libreria", style="Section.TLabel")
        self.library_title.pack(side="left")
        self.apple_button = ttk.Button(library_head, text="Copertine rapide ▾", style="Apple.TButton", command=self.apple_menu)
        self.apple_button.pack(side="right")
        search_actions = ttk.Frame(left, style="Panel.TFrame")
        search_actions.pack(fill="x", pady=(0, 9))
        self.selected_button = ttk.Button(search_actions, text="Cerca selezionati", style="Compact.TButton",
                                          command=self.search_selected)
        self.selected_button.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self.batch_button = ttk.Button(search_actions, text="Cerca tutti", style="Compact.TButton", command=self.search_all)
        self.batch_button.pack(side="left", fill="x", expand=True)
        filters = ttk.Frame(left, style="Panel.TFrame")
        filters.pack(fill="x", pady=(0, 9))
        filters.columnconfigure(0, weight=1)
        ttk.Label(filters, text="Filtra per titolo o file", style="PanelMuted.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w")
        self.filter_entry = ttk.Entry(filters, textvariable=self.library_query, width=13)
        self.filter_entry.grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(2, 0))
        ttk.Combobox(filters, textvariable=self.library_state, values=tuple(LIBRARY_FILTERS), width=13,
                     state="readonly").grid(row=1, column=1, sticky="ew", pady=(2, 0))
        self.reset_filter = ttk.Button(filters, text="Azzera", style="Compact.TButton", width=6, command=self.clear_filter)
        self.reset_filter.grid(row=1, column=2, padx=(5, 0))
        self.filter_entry.bind("<Escape>", self.clear_filter)
        self.library_query.trace_add("write", self.schedule_filter)
        self.library_state.trace_add("write", self.schedule_filter)
        table, self.files = self.tree(left, ("name", "state"), ("File", "Stato"), (186, 98), "name",
                                      selectmode="extended")
        table.pack(fill="both", expand=True)
        self.filter_empty = ttk.Label(table, text="Nessun file con questi filtri.", style="PanelMuted.TLabel")
        self.files.tag_configure("saved", foreground=palette.good)
        self.files.bind("<<TreeviewSelect>>", self.on_file)
        self.files.bind("<Control-a>", self.select_all_files)
        self.library_count = ttk.Label(left, style="PanelMuted.TLabel")
        shortcut = ttk.Label(left, text="Ctrl+A seleziona i file visibili", style="PanelMuted.TLabel")
        shortcut.pack(side="bottom", anchor="w", before=table)
        self.library_count.pack(side="bottom", anchor="w", before=table, pady=(8, 0))

        self.file_title = ttk.Label(right, text="Seleziona un file", style="Workspace.TLabel", wraplength=500)
        self.file_title.pack(fill="x", padx=1, pady=(0, 9))
        query_bar = ttk.Frame(right, style="Card.TFrame", padding=(13, 11))
        query_bar.pack(fill="x", pady=(0, 11))
        query_bar.columnconfigure(0, weight=1)
        for column, (label, variable, width) in enumerate(
                (("Titolo o serie", self.query, 27), ("Vol.", self.volume, 6), ("ISBN", self.isbn, 15))):
            ttk.Label(query_bar, text=label, style="PanelMuted.TLabel").grid(row=0, column=column, sticky="w")
            entry = ttk.Entry(query_bar, textvariable=variable, width=width)
            entry.grid(row=1, column=column, sticky="ew", padx=(0, 8), pady=(2, 0))
            entry.bind("<Return>", lambda _: self.search_one())
        self.search_button = ttk.Button(query_bar, text="Cerca", command=self.search_one, style="Compact.TButton")
        self.search_button.grid(row=1, column=3, sticky="ew", padx=(0, 6))
        self.store_button = ttk.Button(query_bar, text="Altre azioni ▾", style="Compact.TButton", command=self.store_menu)
        self.store_button.grid(row=1, column=4, sticky="ew")

        workbench = ttk.Frame(right)
        workbench.pack(fill="both", expand=True)
        workbench.columnconfigure(0, weight=3, minsize=214, uniform="workbench")
        workbench.columnconfigure(1, weight=5, minsize=322, uniform="workbench")
        workbench.rowconfigure(0, weight=1)
        results = ttk.Frame(workbench, style="Card.TFrame", padding=(13, 13))
        results.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        compare = ttk.Frame(workbench, style="Card.TFrame", padding=(13, 13))
        compare.grid(row=0, column=1, sticky="nsew")
        result_header = ttk.Frame(results, style="Panel.TFrame")
        result_header.pack(fill="x", pady=(0, 10))
        ttk.Label(result_header, text="Risultati", style="CardTitle.TLabel").pack(side="left")
        self.result_count = ttk.Label(result_header, style="Accent.TLabel")
        self.result_count.pack(side="right")
        grid, self.result_tree = self.tree(results, ("title", "store"),
                                           ("Titolo", "Fonte"), (120, 94), "title", height=3)
        grid.pack(fill="both", expand=True)
        self.result_tree.bind("<<TreeviewSelect>>", self.on_result)
        self.result_tree.bind("<Double-1>", lambda _: self.source_page())
        result_actions = ttk.Frame(results, style="Panel.TFrame")
        result_actions.pack(side="bottom", fill="x", before=grid, pady=(8, 0))
        self.sources_button = ttk.Button(result_actions, text="Dettagli fonti", style="Compact.TButton",
                                         command=self.source_details)
        self.sources_button.pack(side="left")
        self.source_button = ttk.Button(result_actions, text="Apri fonte ↗", style="Compact.TButton",
                                        command=self.source_page)
        self.source_button.pack(side="right")
        self.report = ttk.Label(results, style="PanelMuted.TLabel", wraplength=180)
        self.report.pack(side="bottom", fill="x", before=grid, pady=(7, 0))
        ttk.Label(compare, text="Confronto", style="CardTitle.TLabel").pack(anchor="w")
        self.edition_title = ttk.Label(compare, style="PanelMuted.TLabel", wraplength=260)
        self.edition_title.pack(fill="x", pady=(2, 8))
        covers = ttk.Frame(compare, style="Panel.TFrame")
        covers.pack(fill="both", expand=True)
        for column, (label, style) in enumerate((("Copertina attuale", "PanelMuted.TLabel"),
                                                ("Copertina proposta", "Accent.TLabel"))):
            ttk.Label(covers, text=label, style=style, font=(FONT, 9, "bold")).grid(
                row=0, column=column, sticky="w", padx=(0, 7))
            covers.columnconfigure(column, weight=1, uniform="covers")
        covers.rowconfigure(1, weight=1)
        self.current_canvas = self.canvas(covers, 0, mount="current")
        self.match_canvas = self.canvas(covers, 1, mount="proposed")
        meta_panel = ttk.Frame(compare, style="Panel.TFrame")
        meta_panel.pack(fill="x", side="bottom", before=covers, pady=(9, 0))
        ttk.Frame(meta_panel, style="Divider.TFrame", height=1).pack(fill="x", pady=(0, 6))
        self.metadata_button = ttk.Button(meta_panel, text="Metadati ▾", style="Compact.TButton",
                                          command=self.toggle_metadata)
        self.metadata_button.pack(anchor="w")
        self.metadata_values = values = ttk.Frame(meta_panel, style="Panel.TFrame")
        values.pack(fill="x", pady=(4, 0))
        root.bind("<Configure>", self.resize_workspace)
        self.values = tk.Text(values, height=4, width=20, bg=palette.panel, fg=palette.text, font=(FONT, 10),
                              relief="flat", wrap="word", highlightthickness=0, highlightbackground=palette.line,
                              highlightcolor=palette.accent, selectbackground=palette.selection, padx=0, pady=1)
        self.values.tag_configure("label", foreground=palette.muted, font=(FONT, 9, "bold"), spacing1=6)
        self.values.tag_configure("previous", foreground=palette.muted, font=(FONT, 9))
        self.values.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(values, orient="vertical", command=self.values.yview)
        scroll.pack(side="right", fill="y")
        self.values.configure(yscrollcommand=scroll.set, state="disabled")
        foot = ttk.Frame(right)
        foot.pack(fill="x", side="bottom", before=workbench, pady=(10, 0))
        self.save_button = ttk.Button(foot, text="Rivedi e salva", command=self.review, style="Primary.TButton")
        self.save_button.pack(side="right")
        self.review_selected_button = ttk.Button(foot, text="Rivedi selezionati", command=self.review_selected)
        self.review_selected_button.pack(side="right", padx=(0, 8))
        self.shell_divider = ttk.Frame(shell, style="Divider.TFrame", height=1)
        self.status = ttk.Label(shell, text="Libreria vuota", style="Status.TLabel")
        self.status.pack(fill="x", side="bottom", before=self.main_area, pady=(7, 0))
        self.shell_divider.pack(fill="x", side="bottom", before=self.main_area, pady=(9, 0))
        self.write_bar = ttk.Progressbar(shell, mode="determinate")
        self.render()

    def resize_workspace(self, event):
        if event.widget is self.root and self.metadata_preference is None:
            self.show_metadata(event.height >= 695)

    def toggle_metadata(self):
        self.metadata_preference = not self.metadata_values.winfo_manager()
        self.show_metadata(self.metadata_preference)

    def show_metadata(self, visible):
        if visible == bool(self.metadata_values.winfo_manager()):
            return
        if visible:
            self.metadata_values.pack(fill="x", pady=(4, 0))
        else:
            self.metadata_values.pack_forget()
        self.metadata_button.configure(text="Metadati ▾" if visible else "Metadati ▸")

    @staticmethod
    def tree(parent, keys, headers, widths, grow, height=11, selectmode="browse"):
        container = ttk.Frame(parent, style="Panel.TFrame")
        tree = ttk.Treeview(container, columns=keys, show="headings", selectmode=selectmode, height=height)
        for key, title, width in zip(keys, headers, widths):
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width, minwidth=55, stretch=key == grow)
        scroll = ttk.Scrollbar(container, orient="vertical", command=tree.yview)
        tree.pack(side="left", fill="both", expand=True)

        def update_scroll(first, last):
            scroll.set(first, last)
            overflow = float(first) > 0 or float(last) < 1
            if overflow and not scroll.winfo_manager():
                scroll.pack(side="right", fill="y", before=tree)
            elif not overflow and scroll.winfo_manager():
                scroll.pack_forget()

        tree.configure(yscrollcommand=update_scroll)
        return container, tree

    def canvas(self, parent, column, *, mount=None):
        palette = self.palette
        canvas = tk.Canvas(parent, width=112 if mount else 128, height=112 if mount else 137,
                           background=palette.panel if mount else palette.inset, highlightbackground=palette.line,
                           highlightthickness=0 if mount else 1)
        canvas.mount = mount
        canvas.grid(row=1, column=column, sticky="nsew" if mount else "ns", padx=(0, 7 if mount else 10), pady=(5, 0))
        canvas.image = None
        canvas.art = None
        canvas.caption = ""
        canvas.bind("<Configure>", lambda _: self.redraw(canvas))
        return canvas

    def redraw(self, canvas):
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 10 or height < 10:
            return
        canvas.delete("all")
        palette = self.palette
        if getattr(canvas, "mount", None):
            radius = 11
            x1, y1, x2, y2 = 1, 1, width - 1, height - 1
            points = (x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
                      x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
                      x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1)
            canvas.create_polygon(points, smooth=True, fill=(palette.selection if canvas.mount == "proposed" else palette.inset),
                                  outline=palette.line)
        if canvas.art is not None:
            art = canvas.art.copy()
            margin = (8 if height < 180 else 12) if getattr(canvas, "mount", None) else 7
            art.thumbnail((max(1, width - margin * 2), max(1, height - margin * 2)), Image.Resampling.LANCZOS)
            canvas.image = ImageTk.PhotoImage(art)
            canvas.create_image(width / 2, height / 2, image=canvas.image)
        else:
            canvas.image = None
            canvas.create_text(width / 2, height / 2, text=canvas.caption, width=width - 20,
                               fill=palette.muted, font=(FONT, 9), justify="center")

    def picture(self, canvas, data, caption):
        key = (id(data), caption)
        if getattr(canvas, "picture_key", None) == key and getattr(canvas, "picture_data", None) is data:
            return
        canvas.picture_key = key
        canvas.picture_data = data
        canvas.art = None
        if data:
            try:
                with Image.open(io.BytesIO(data)) as original:
                    canvas.art = ImageOps.exif_transpose(original)
                    canvas.art.thumbnail((300, 450), Image.Resampling.LANCZOS)
            except (OSError, ValueError, Image.DecompressionBombError):
                caption = "Immagine non leggibile"
        canvas.caption = caption
        self.redraw(canvas)

    def start(self, fn, callback, executor=None):
        future = (executor or self.io).submit(fn)
        future.add_done_callback(lambda task: self.events.put((callback, task)))
        return future

    def poll(self):
        while True:
            try:
                callback, value = self.events.get_nowait()
            except queue.Empty:
                break
            callback(value)
        if self.preview_refresh is not None:
            self.preview_refresh()
        if not self.closing:
            self.root.after(70, self.poll)

    def close(self):
        if self.writes:
            messagebox.showinfo("Salvataggio in corso", "Attendi la fine del salvataggio.", parent=self.root)
            return
        self.closing = True
        self.io.shutdown(wait=False, cancel_futures=True)
        self.network.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def open_files(self):
        names = filedialog.askopenfilenames(parent=self.root, title="Apri manga",
                                           filetypes=[("Manga e libri", "*.cbz *.zip *.epub *.cbr *.pdf *.cb7 *.mobi *.azw3"),
                                                      ("Tutti i file", "*.*")])
        if names:
            self.add_paths(names)

    def open_folder(self):
        directory = filedialog.askdirectory(parent=self.root, title="Apri cartella dei manga")
        if directory:
            self.add_paths([directory])

    def add_paths(self, paths):
        self.status.configure(text="Scansione dei file…")

        def find():
            found = []
            skipped = []
            for value in paths:
                path = Path(value).absolute()
                if path.is_dir():
                    for folder, _, names in os.walk(path, onerror=lambda error: skipped.append(str(error))):
                        found.extend(Path(folder, name) for name in sorted(names, key=str.casefold)
                                     if Path(name).suffix.lower() in SUPPORTED | OTHER
                                     and not name.startswith(".mangaindex-"))
                elif path.is_file():
                    found.append(path)
            return found, skipped

        def complete(task):
            try:
                found, skipped = task.result()
            except OSError as error:
                self.status.configure(text=str(error))
                return
            ids = []
            for path in found:
                key = os.path.normcase(str(path))
                if key in self.paths:
                    continue
                self.paths.add(key)
                ident = str(len(self.rows))
                supported = path.suffix.lower() in SUPPORTED
                row = Row(path, status="Da cercare" if supported else "Non supportato")
                self.rows[ident] = row
                self.files.insert("", "end", iid=ident, values=(path.name, row.status))
                ids.append(ident)
            self.apply_filter()
            detail = f"{len(ids)} file aggiunti." if ids else "Nessun nuovo file trovato."
            if skipped:
                detail += f" Cartelle inaccessibili: {len(skipped)}."
            self.status.configure(text=detail)
            visible = set(self.files.get_children())
            added_visible = [ident for ident in ids if ident in visible]
            if not self.files.selection() and added_visible:
                ident = next((value for value in added_visible if self.rows[value].status == "Da cercare"), added_visible[0])
                self.files.selection_set(ident)
                self.files.focus(ident)
            self.render()

        self.start(find, complete)

    def set_state(self, ident, state):
        if self.rows[ident].status == state:
            return
        self.rows[ident].status = state
        self.files.set(ident, "state", state)
        self.files.item(ident, tags=("saved",) if state == "Salvato" else ())
        if self.library_state.get() != "Tutti gli stati":
            self.schedule_filter()

    def selected(self):
        return self.rows.get(self.active_id)

    def focus_filter(self, _):
        if self.rows:
            self.filter_entry.focus_set()
            self.filter_entry.selection_range(0, "end")
        return "break"

    def clear_filter(self, _=None):
        self.library_query.set("")
        self.library_state.set("Tutti gli stati")
        return "break"

    def schedule_filter(self, *_):
        if self.filter_job is None:
            self.filter_job = self.root.after_idle(self.apply_filter)

    def apply_filter(self):
        self.filter_job = None
        terms = catalogs.normalized(self.library_query.get()).split()
        states = LIBRARY_FILTERS[self.library_state.get()]
        visible = []
        for ident, row in self.rows.items():
            if states is not None and row.status not in states:
                continue
            if terms:
                metadata = row.book.metadata if row.book else {}
                text = catalogs.normalized(" ".join((row.path.name, metadata.get("Title", ""), metadata.get("Series", ""))))
                if not all(term in text for term in terms):
                    continue
            visible.append(ident)
        current = self.files.get_children()
        if tuple(visible) != current:
            keep = set(visible)
            hidden = [ident for ident in current if ident not in keep]
            if hidden:
                self.files.selection_remove(hidden)
                self.files.detach(*hidden)
            remaining = set(current) & keep
            for index, ident in enumerate(visible):
                if ident not in remaining:
                    self.files.move(ident, "", index)
            if self.files.focus() not in keep:
                self.files.focus(visible[0] if visible else "")
            self.on_file(None)
        else:
            self.render()
        if self.rows and not visible:
            self.filter_empty.place(relx=.5, rely=.45, anchor="center")
        else:
            self.filter_empty.place_forget()

    def select_all_files(self, _):
        self.files.selection_set(self.files.get_children())
        return "break"

    def remember_query(self):
        row = self.selected()
        if row and row.book:
            row.query = self.query.get().strip(), self.volume.get().strip(), self.isbn.get().strip()

    def on_file(self, _):
        selection = self.files.selection()
        focus = self.files.focus()
        ident = focus if focus in selection else next(iter(selection), None)
        if ident == self.active_id:
            self.render()
            return
        self.remember_query()
        self.active_id = ident
        row = self.selected()
        if row:
            for variable, value in zip((self.query, self.volume, self.isbn), row.query):
                variable.set(value)
            if row.book is None and not row.error and row.status == "Da cercare":
                self.load(ident)
        else:
            for variable in (self.query, self.volume, self.isbn):
                variable.set("")
        self.render(results=True)

    def load(self, ident, then=None):
        row = self.rows[ident]
        if ident in self.loading:
            if then:
                self.loading[ident].append(then)
            return
        self.loading[ident] = [then] if then else []
        self.set_state(ident, "Lettura…")

        def complete(task):
            try:
                row.book = task.result()
                row.query = catalogs.hint(row.path, row.book.metadata)
                self.set_state(ident, "Da cercare")
            except Exception as error:
                row.error = str(error)
                self.set_state(ident, "Errore")
            if self.active_id == ident:
                for variable, value in zip((self.query, self.volume, self.isbn), row.query):
                    variable.set(value)
                self.render(results=True)
            for callback in self.loading.pop(ident):
                callback(ident)

        self.start(lambda: read_book(row.path), complete)

    def search_one(self):
        row = self.selected()
        if row is None or row.book is None or not self.eligible(self.active_id):
            return
        self.remember_query()
        if not row.query[0]:
            self.status.configure(text="Inserisci il titolo della serie.")
            return
        if row.query[2] and not catalogs.parse_isbn(row.query[2]):
            self.status.configure(text="Controlla l’ISBN o lascia il campo vuoto.")
            return
        self.enqueue([self.active_id])

    def eligible(self, ident):
        row = self.rows[ident]
        return (row.path.suffix.lower() in SUPPORTED and not row.error and row.status not in WRITE_STATES
                and ident not in self.searching)

    def search_selected(self):
        self.remember_query()
        self.enqueue(self.files.selection())

    def search_all(self):
        if self.batch:
            self.batch.clear()
            self.status.configure(text="Coda interrotta. Le ricerche già avviate termineranno.")
            self.render()
            return
        self.remember_query()
        self.enqueue(self.files.get_children())

    def apple_menu(self):
        menu = tk.Menu(self.apple_button, tearoff=False)
        selection = self.files.selection()
        visible = self.files.get_children()
        menu.add_command(label=f"File selezionati ({len(selection)})", command=lambda: self.apple_quick(selection),
                         state="normal" if any(self.eligible(ident) for ident in selection) else "disabled")
        if len(visible) != len(self.rows):
            menu.add_command(label=f"File visibili ({len(visible)})", command=lambda: self.apple_quick(visible),
                             state="normal" if any(self.eligible(ident) for ident in visible) else "disabled")
        menu.add_command(label="Tutti i file della libreria", command=lambda: self.apple_quick(self.rows))
        menu.tk_popup(self.apple_button.winfo_rootx(),
                      self.apple_button.winfo_rooty() + self.apple_button.winfo_height())

    def apple_quick(self, identities):
        if self.writes or self.searching or self.batch:
            return
        self.remember_query()
        targets = {ident: (self.rows[ident].path, self.rows[ident].book, self.rows[ident].query)
                   for ident in identities if self.eligible(ident)}
        if not targets:
            return
        palette = self.palette
        window, frame = self.dialog("Copertine rapide",
                                    "Confronta le copertine di Apple Books e conferma quelle da incorporare nei file.")
        window.minsize(850, 530)
        results_area = ttk.Frame(frame, style="Panel.TFrame")
        results_area.pack(fill="both", expand=True, pady=10)
        canvas = tk.Canvas(results_area, width=800, height=395, background=palette.panel, highlightthickness=0)
        scroll = ttk.Scrollbar(results_area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        listing = ttk.Frame(canvas, style="Panel.TFrame")
        embedded = canvas.create_window((0, 0), window=listing, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(embedded, width=event.width))
        listing.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))

        footer = ttk.Frame(frame)
        footer.pack(fill="x")
        search_progress = ttk.Progressbar(frame, mode="determinate", maximum=len(targets))
        search_progress.pack(fill="x", pady=(8, 0))
        counter = ttk.Label(footer, text=f"Ricerca 0/{len(targets)}", style="Muted.TLabel")
        counter.pack(side="left")
        save_button = ttk.Button(footer, text="Salva copertine selezionate", style="Primary.TButton")
        save_button.pack(side="right")
        ttk.Button(footer, text="Chiudi", command=window.destroy).pack(side="right", padx=(0, 8))
        reset_button = ttk.Button(footer, text="Deseleziona tutte", style="Compact.TButton")
        reset_button.pack(side="right", padx=(0, 8))
        recommend_button = ttk.Button(footer, text="Seleziona consigliate", style="Compact.TButton")
        recommend_button.pack(side="right", padx=(0, 6))
        cards = {}
        futures = []
        completed = 0

        def wheel(event):
            canvas.yview_scroll(-int(event.delta / 120), "units")
            return "break"

        for widget in (canvas, listing):
            widget.bind("<MouseWheel>", wheel)

        def update_footer():
            count = sum(card["checked"].get() and card["image"] is not None for card in cards.values())
            counter.configure(text=f"Ricerca {completed}/{len(targets)}  ·  Selezionate: {count}")
            save_button.configure(state="normal" if count and completed == len(targets) else "disabled")
            recommend_button.configure(state="normal" if any(card.get("recommended") and card["image"]
                                                              for card in cards.values()) else "disabled")
            reset_button.configure(state="normal" if count else "disabled")
            search_progress.configure(value=completed)

        def cover_data(match):
            return image_bytes(catalogs.download_cover(match.image))

        for ident, (path, _, _) in targets.items():
            row = ttk.Frame(listing, style="Panel.TFrame", padding=(9, 6))
            row.pack(fill="x")
            row.bind("<MouseWheel>", wheel)
            checked = tk.BooleanVar()
            check = ttk.Checkbutton(row, variable=checked, command=update_footer, state="disabled", takefocus=True,
                                    style="Panel.TCheckbutton")
            check.pack(side="left", padx=(0, 4))
            check.bind("<MouseWheel>", wheel)
            for label in ("Attuale", "Apple Books"):
                image_canvas = tk.Canvas(row, width=59, height=82, bg=palette.inset, highlightbackground=palette.line,
                                         highlightthickness=1)
                image_canvas.pack(side="left", padx=(0, 7))
                image_canvas.bind("<Configure>", lambda event: self.redraw(event.widget))
                image_canvas.bind("<MouseWheel>", wheel)
                self.picture(image_canvas, None, label)
                if label == "Attuale":
                    before = image_canvas
                else:
                    after = image_canvas
            info = ttk.Frame(row, style="Panel.TFrame")
            info.pack(side="left", fill="x", expand=True)
            name = ttk.Label(info, text=path.name, style="Panel.TLabel", wraplength=530)
            name.pack(anchor="w")
            name.bind("<MouseWheel>", wheel)
            info.bind("<MouseWheel>", wheel)
            choices = ttk.Combobox(info, state="disabled", takefocus=True)
            choices.pack(fill="x", pady=(3, 0))
            choices.bind("<MouseWheel>", wheel)
            status = ttk.Label(info, text="In attesa…", style="PanelMuted.TLabel", wraplength=530)
            status.pack(anchor="w", pady=(2, 0))
            status.bind("<MouseWheel>", wheel)
            ttk.Frame(listing, style="Divider.TFrame", height=1).pack(fill="x", padx=8)
            cards[ident] = {"checked": checked, "check": check, "choices": choices, "status": status,
                            "before": before, "after": after, "image": None, "book": None, "generation": 0}
            choices.bind("<<ComboboxSelected>>", lambda _, key=ident: change_cover(key))

        def change_cover(ident):
            card = cards[ident]
            index = card["choices"].current()
            if index < 0:
                return
            match, confidence = card["matches"][index]
            card["generation"] += 1
            version = card["generation"]
            card["image"] = None
            card["recommended"] = False
            card["checked"].set(False)
            card["check"].configure(state="disabled")
            self.picture(card["after"], None, "Caricamento…")
            card["status"].configure(text="Caricamento copertina…")
            update_footer()

            def downloaded(task):
                if not window.winfo_exists() or version != card["generation"]:
                    return
                try:
                    image = task.result()
                except Exception:
                    image = None
                show_cover(card, image, confidence, preselect=False)

            futures.append(self.start(lambda: cover_data(match), downloaded, self.network))

        def show_cover(card, image, confidence, *, preselect):
            card["image"] = image
            card["recommended"] = confidence
            self.picture(card["after"], image, "Immagine non disponibile")
            card["checked"].set(bool(image and confidence and preselect))
            card["check"].configure(state="normal" if image else "disabled")
            if not image:
                label = "Copertina non disponibile. Puoi provare un’altra edizione."
            elif confidence:
                label = "Corrispondenza per titolo e volume o per ISBN."
            else:
                label = "Verifica titolo, edizione e volume prima di selezionare."
            card["status"].configure(text=label)
            update_footer()

        def lookup(path, existing, query):
            book = existing or read_book(path)
            title, volume, isbn = query if query[0] else catalogs.hint(path, book.metadata)
            isbn = catalogs.parse_isbn(isbn)
            matches = catalogs.preferred_matches(catalogs.apple_books(title, volume, isbn), title, volume, isbn)
            matches = [(match, catalogs.apple_compatible(match, title, volume, isbn))
                       for match in matches if match.image][:8]
            image = None
            if matches:
                try:
                    image = cover_data(matches[0][0])
                except (OSError, ValueError):
                    pass
            return book, matches, image

        def result(ident, task):
            nonlocal completed
            if not window.winfo_exists():
                return
            completed += 1
            card = cards[ident]
            try:
                book, matches, image = task.result()
            except Exception as error:
                card["status"].configure(text=f"Ricerca non riuscita. {error}")
                update_footer()
                return
            card["book"] = book
            self.picture(card["before"], book.cover, "Nessuna copertina")
            if not matches:
                card["status"].configure(text="Nessuna copertina Apple Books trovata.")
                update_footer()
                return
            card["matches"] = matches
            card["choices"].configure(state="readonly", values=[
                f"{match.fields.get('Title', '')} · {match.fields.get('Writer', '')}".rstrip(" · ")
                for match, _ in matches])
            card["choices"].current(0)
            show_cover(card, image, matches[0][1], preselect=True)

        def reset():
            for card in cards.values():
                card["checked"].set(False)
            update_footer()

        def recommend():
            for card in cards.values():
                if card.get("recommended") and card["image"] is not None:
                    card["checked"].set(True)
            update_footer()

        def save():
            changes = [(ident, card["book"], {}, card["image"]) for ident, card in cards.items()
                       if card["checked"].get() and card["image"] is not None]
            if not changes:
                return
            if messagebox.askyesno("Conferma copertine", f"Incorporare le copertine selezionate in {len(changes)} file?",
                                   parent=window):
                window.destroy()
                self.save_changes(changes)

        def cleanup(event):
            if event.widget is window:
                for future in futures:
                    future.cancel()
                futures.clear()
                cards.clear()

        window.bind("<Destroy>", cleanup)
        reset_button.configure(command=reset)
        recommend_button.configure(command=recommend)
        save_button.configure(command=save)
        update_footer()
        for ident, target in targets.items():
            futures.append(self.start(lambda target=target: lookup(*target),
                                      lambda task, ident=ident: result(ident, task), self.network))

    def enqueue(self, identities):
        queued = set(self.batch)
        self.batch.extend(ident for ident in identities if ident not in queued and self.eligible(ident))
        self.next_search()

    def next_search(self):
        while self.batch and len(self.searching) < PARALLEL_SEARCHES:
            ident = self.batch.popleft()
            row = self.rows[ident]
            if not self.eligible(ident):
                continue
            self.searching.add(ident)
            if row.book is None:
                self.load(ident, self.loaded_for_search)
            else:
                self.search_row(ident)
        if self.searching:
            waiting = f" · {len(self.batch)} in coda" if self.batch else ""
            self.status.configure(text=f"Ricerche in corso: {len(self.searching)}{waiting}")
        self.render()

    def loaded_for_search(self, ident):
        if self.rows[ident].book is not None:
            self.search_row(ident)
        else:
            self.searching.discard(ident)
            self.next_search()

    def search_row(self, ident):
        row = self.rows[ident]
        title, volume, isbn = row.query
        isbn = catalogs.parse_isbn(isbn)
        if not title:
            title, volume, inferred_isbn = catalogs.hint(row.path, row.book.metadata)
            isbn = isbn or inferred_isbn
        row.reports.clear()
        row.matches.clear()
        row.current = None
        self.set_state(ident, "Ricerca…")
        self.render(results=self.active_id == ident)

        def notify(source, matches, error):
            self.events.put((add_results, (source, matches, error)))

        def add_results(payload):
            source, matches, error = payload
            row.reports[source] = (len(matches), error)
            row.matches.extend(matches)
            row.matches = catalogs.preferred_matches(row.matches, title, volume, isbn)
            if self.active_id == ident:
                self.render(results=True)

        def complete(task):
            self.searching.discard(ident)
            if task.exception():
                self.status.configure(text=str(task.exception()))
            else:
                self.status.configure(text=f"{len(row.matches)} proposte · {row.path.name}")
            if row.current is None and row.matches:
                row.current = row.matches[0]
            self.set_state(ident, "Da rivedere" if row.matches else "Nessuna proposta")
            self.render(results=self.active_id == ident)
            self.next_search()

        self.start(lambda: catalogs.search(title, volume, isbn, notify), complete, self.network)

    def on_result(self, _):
        if self.refreshing:
            return
        row = self.selected()
        values = self.result_tree.selection()
        if row and values and int(values[0]) < len(self.displayed):
            chosen = self.displayed[int(values[0])]
            if chosen is row.current:
                return
            row.current = chosen
            self.render()

    def candidate_image(self, item):
        if not item or not item.image:
            return None, "Nessuna proposta"
        if item.image in self.cache:
            result = self.cache[item.image]
            return (result, "") if isinstance(result, bytes) else (None, result)
        if item.image not in self.image_jobs:
            self.image_jobs.add(item.image)

            def complete(task):
                self.image_jobs.discard(item.image)
                try:
                    self.cache[item.image] = task.result()
                except Exception:
                    self.cache[item.image] = "Immagine non disponibile"
                if len(self.cache) > 24:
                    del self.cache[next(iter(self.cache))]
                row = self.selected()
                if row and row.current == item:
                    self.render()

            self.start(lambda: image_bytes(catalogs.download_cover(item.image)), complete)
        return None, "Caricamento…"

    def open_store(self, source):
        query = self.isbn.get().strip() or " ".join(filter(None, (self.query.get().strip(),
                                                                f"vol. {self.volume.get()}" if self.volume.get() else "")))
        if query:
            webbrowser.open(catalogs.store_url(source, query))

    def store_menu(self):
        menu = tk.Menu(self.store_button, tearoff=False)
        menu.add_command(label="Incolla link prodotto", command=self.link_product)
        menu.add_command(label="Carica copertina dal computer", command=self.local_image)
        menu.add_separator()
        menu.add_command(label="Cerca su Kobo", command=lambda: self.open_store("Kobo"))
        menu.add_command(label="Cerca su Amazon", command=lambda: self.open_store("Amazon"))
        menu.tk_popup(self.store_button.winfo_rootx(),
                      self.store_button.winfo_rooty() + self.store_button.winfo_height())

    def source_page(self):
        row = self.selected()
        url = row.current.fields.get("Web", "") if row and row.current else ""
        if url.startswith("https://"):
            webbrowser.open(url)

    def source_details(self):
        row = self.selected()
        if not row or not row.reports:
            return
        window, frame = self.dialog("Dettagli della ricerca", row.path.name)
        listing = ttk.Frame(frame, style="Card.TFrame", padding=(12, 8))
        listing.pack(fill="x", pady=10)
        for index, (source, (count, error)) in enumerate(row.reports.items()):
            ttk.Label(listing, text=source, style="Accent.TLabel").grid(row=index, column=0, sticky="nw", padx=(0, 12), pady=4)
            ttk.Label(listing, text=error or f"Risultati: {count}", style="Panel.TLabel",
                      wraplength=480).grid(row=index, column=1, sticky="w", pady=4)
        ttk.Button(frame, text="Chiudi", command=window.destroy).pack(anchor="e")

    def link_product(self):
        row = self.selected()
        ident = self.active_id
        if not row or not row.book:
            return
        window, frame = self.dialog("Link prodotto", "Incolla il link della scheda Kobo o Amazon.it.")
        address = ttk.Entry(frame, width=55)
        address.pack(fill="x", pady=10)
        address.focus_set()

        def load():
            url = address.get().strip()
            try:
                source = next((name for name in ("Kobo", "Amazon") if catalogs.store_id(url, name)), "")
            except ValueError:
                source = ""
            if not source:
                messagebox.showinfo("Link prodotto", "Inserisci il link diretto a un libro su Kobo o Amazon.it.", parent=window)
                return
            window.destroy()
            self.status.configure(text=f"Lettura della scheda {source}…")

            def complete(task):
                try:
                    result = task.result()
                except Exception:
                    self.status.configure(text=f"Scheda {source} non accessibile. Puoi usare «Carica copertina».")
                    return
                row.matches = [result, *[item for item in row.matches if item.fields.get("Web") != result.fields.get("Web")]]
                row.current = result
                if row.status not in {"Ricerca…", "Salvataggio…"}:
                    self.set_state(ident, "Da rivedere")
                self.render(results=self.active_id == ident)

            self.start(lambda: catalogs.store_item(source, url), complete)

        ttk.Button(frame, text="Carica scheda", style="Primary.TButton", command=load).pack(anchor="e")
        window.bind("<Return>", lambda _: load())

    def local_image(self):
        row = self.selected()
        if row is None or row.book is None:
            return
        filename = filedialog.askopenfilename(parent=self.root, title="Seleziona una copertina",
                                               filetypes=[("Immagini", " ".join("*" + x for x in sorted(IMAGES)))])
        if not filename:
            return
        path = Path(filename)
        try:
            if path.stat().st_size > MAX_IMAGE:
                raise ValueError("La copertina supera 24 MB.")
            row.local_cover = image_bytes(path.read_bytes())
        except Exception as error:
            messagebox.showerror("Copertina", str(error), parent=self.root)
            return
        self.status.configure(text=f"Copertina locale · {path.name}")
        self.render()

    @staticmethod
    def proposal(row, match):
        if not match:
            return {}
        fields = {key: value for key, value in match.fields.items() if value}
        if row.query[0]:
            fields.setdefault("Series", row.book.metadata.get("Series") or row.query[0])
        volume = catalogs.edition_volume(match)
        if volume:
            fields.setdefault("Volume", volume)
        return fields

    @staticmethod
    def cover_volume_uncertain(row, match):
        if row.local_cover:
            return False
        if match and match.source == "Apple Books":
            title, volume, isbn = row.query
            return not catalogs.apple_compatible(match, title, volume, catalogs.parse_isbn(isbn))
        if not row.query[1]:
            return False
        exact = catalogs.edition_volume(match) if match else ""
        if match and match.source == "MangaDex":
            exact = match.cover_kind.removeprefix("Copertina vol. ") if match.cover_kind.startswith("Copertina vol. ") else ""
        return not catalogs.same_volume(row.query[1], exact)

    def reviewable(self, ident):
        row = self.rows[ident]
        return bool(row.book and row.status not in WRITE_STATES and ident not in self.searching
                    and ident not in self.batch and (row.matches or row.local_cover))

    def render(self, results=False):
        row = self.selected()
        book = row.book if row else None
        ready = bool(book and row.status not in WRITE_STATES)
        if self.rows and not self.body.winfo_manager():
            self.welcome.place_forget()
            self.body.pack(fill="both", expand=True)
            self.open_folder_button.pack(side="right", padx=(7, 0))
            self.open_files_button.pack(side="right")
        elif not self.rows and not self.welcome.winfo_manager():
            self.welcome.place(relx=.5, rely=.46, anchor="center")
        self.file_title.configure(text=row.path.stem if row else "Seleziona un file")
        queued = set(self.batch)
        visible = self.files.get_children()
        filtered = bool(self.library_query.get().strip() or self.library_state.get() != "Tutti gli stati")
        search_label = "Cerca visibili" if filtered else "Cerca tutti"
        self.batch_button.configure(text="Ferma coda" if self.batch else search_label,
                                    state="normal" if self.batch or any(self.eligible(ident) for ident in visible)
                                    else "disabled")
        selection = self.files.selection()
        self.library_count.configure(text=f"{len(visible)} di {len(self.rows)} file · Selezionati: {len(selection)}")
        self.reset_filter.configure(state="normal" if filtered else "disabled")
        self.selected_button.configure(state="normal" if any(ident not in queued and self.eligible(ident)
                                                             for ident in selection) else "disabled")
        self.apple_button.configure(state="normal" if not self.writes and not self.searching and not self.batch
                                    and any(self.eligible(ident) for ident in self.rows) else "disabled")
        self.search_button.configure(state="normal" if ready and self.active_id not in queued and
                                     self.eligible(self.active_id) else "disabled")
        self.store_button.configure(state="normal" if ready else "disabled")
        if results:
            self.refreshing = True
            self.result_tree.delete(*self.result_tree.get_children())
            self.displayed = list(row.matches) if row else []
            for index, item in enumerate(self.displayed):
                self.result_tree.insert("", "end", iid=str(index), values=(item.fields.get("Title", ""), item.source))
                if row.current is item:
                    self.result_tree.selection_set(str(index))
            self.refreshing = False
        if row and row.error:
            report = row.error
        elif row and row.status == "Non supportato":
            report = "Questo formato non è supportato. Puoi aprire CBZ, ZIP di immagini ed EPUB."
        elif row and row.status == "Ricerca…":
            report = "Ricerca in corso…"
        elif row and row.reports:
            unavailable = sum(bool(error) for _, error in row.reports.values())
            if row.matches:
                report = f"Fonti non disponibili: {unavailable}" if unavailable else ""
            elif unavailable == len(row.reports):
                report = "Le fonti non hanno risposto. Riprova o incolla un link prodotto."
            else:
                report = "Nessuna proposta. Prova a correggere il titolo o cercare per ISBN."
        else:
            report = "Cerca per titolo, volume o ISBN." if ready and not row.matches else ""
        self.report.configure(text=report, style="Warning.TLabel" if row and row.error else "PanelMuted.TLabel")
        self.sources_button.configure(state="normal" if row and row.reports else "disabled")
        item = row.current if row else None
        self.result_count.configure(text=f"{len(row.matches)} proposte" if row and row.matches else "")
        edition = ""
        if row and row.local_cover:
            edition = "Copertina caricata dal computer"
        elif item:
            edition = item.fields.get("Title", "") or item.source
        self.edition_title.configure(text=edition or "Seleziona un risultato")
        self.source_button.configure(state="normal" if item and item.fields.get("Web") else "disabled")
        self.save_button.configure(state="normal" if ready and not self.writes and self.active_id not in self.searching
                                   and self.active_id not in queued else "disabled")
        batch_review = not self.writes and len(selection) > 1 and any(self.reviewable(ident) for ident in selection)
        self.save_button.configure(style="TButton" if batch_review else "Primary.TButton")
        self.review_selected_button.configure(state="normal" if batch_review else "disabled",
                                             style="Primary.TButton" if batch_review else "TButton")
        self.picture(self.current_canvas, book.cover if book else None, "Nessuna copertina")
        if row and row.local_cover:
            self.picture(self.match_canvas, row.local_cover, "")
        else:
            self.picture(self.match_canvas, *self.candidate_image(item))
        self.values.configure(state="normal")
        self.values.delete("1.0", "end")
        proposals = self.proposal(row, item) if book else {}
        if row and row.local_cover:
            self.values.insert("end", "Copertina da file locale\n", "label")
        elif item:
            source = " · ".join(filter(None, (item.source, item.fields.get("LanguageISO", "").upper(), item.cover_kind)))
            self.values.insert("end", source + "\n", "label")
        if book:
            for key, label in FIELDS.items():
                if key == "Web":
                    continue
                original, proposed = book.metadata.get(key, ""), proposals.get(key, "")
                if original or proposed:
                    self.values.insert("end", label + "\n", "label")
                    self.values.insert("end", (proposed or original) + "\n")
                    if original and proposed and original != proposed:
                        self.values.insert("end", "Attuale: " + original + "\n", "previous")
        self.values.configure(state="disabled")

    def dialog(self, title, caption):
        window = tk.Toplevel(self.root)
        window.title(title)
        window.configure(bg=self.palette.background)
        window.transient(self.root)
        window.grab_set()
        window.bind("<Escape>", lambda _: window.destroy())
        frame = ttk.Frame(window, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame, text=caption, wraplength=570, style="Muted.TLabel").pack(anchor="w", pady=(3, 0))
        self.root.update_idletasks()
        window.geometry(f"+{self.root.winfo_rootx() + 55}+{self.root.winfo_rooty() + 24}")
        return window, frame

    def save_changes(self, changes):
        if not changes or self.writes:
            return
        self.writes += 1
        total = len(changes)
        failures = []
        saved = 0
        for ident, _, _, _ in changes:
            self.set_state(ident, "In coda")
        self.write_bar.configure(maximum=total, value=0)
        self.write_bar.pack(fill="x", side="bottom", before=self.shell_divider, pady=(4, 0))
        self.render()

        def report(payload):
            index, ident, fraction = payload
            row = self.rows[ident]
            self.set_state(ident, "Salvataggio…")
            self.write_bar.configure(value=index + fraction)
            self.status.configure(text=f"Salvataggio {index + 1}/{total} · {fraction:.0%} · {row.path.name}")

        def finished(payload):
            nonlocal saved
            ident, book, cover, error = payload
            if error is not None:
                failures.append((ident, error))
                self.set_state(ident, "Da rivedere")
            else:
                saved += 1
                row = self.rows[ident]
                row.book = book
                if cover and cover == row.local_cover:
                    row.local_cover = None
                self.set_state(ident, "Salvato")
            if self.active_id == ident:
                self.render()

        def write():
            for index, (ident, book, values, cover) in enumerate(changes):
                def progress(fraction):
                    self.events.put((report, (index, ident, fraction)))

                progress(0)
                try:
                    updated = write_book(book, values, cover, progress)
                except Exception as error:
                    self.events.put((finished, (ident, None, None, str(error))))
                else:
                    self.events.put((finished, (ident, updated, cover, None)))

        def complete(task):
            self.writes -= 1
            self.write_bar.pack_forget()
            self.status.configure(text=f"File salvati: {saved} · Errori: {len(failures)}")
            self.render()
            if failures:
                detail = "\n\n".join(f"{self.rows[ident].path.name}\n{error}" for ident, error in failures[:6])
                if len(failures) > 6:
                    detail += f"\n\nAltri file con errori: {len(failures) - 6}."
                messagebox.showerror("Salvataggio", detail, parent=self.root)

        self.start(write, complete)

    def review_selected(self):
        selection = self.files.selection()
        identities = [ident for ident in selection if self.reviewable(ident)]
        if not identities:
            return
        palette = self.palette
        batches = {ident: list(self.rows[ident].matches) or [None] for ident in identities}
        approved = {}
        skipped = set()
        active = None
        preview = None
        window, frame = self.dialog("Revisione dei file selezionati",
                                    f"File selezionati: {len(selection)} · Con proposte da rivedere: {len(identities)}")
        window.minsize(910, 550)
        top = ttk.Frame(frame)
        top.pack(fill="both", expand=True, pady=10)
        table, files = self.tree(top, ("file", "approval"), ("File", "Revisione"), (185, 90), "file", height=12)
        table.pack(side="left", fill="both", padx=(0, 10))
        for ident in identities:
            files.insert("", "end", iid=ident, values=(self.rows[ident].path.name, "Da rivedere"))

        panel = ttk.Frame(top, style="Panel.TFrame", padding=10)
        panel.pack(side="left", fill="both", expand=True)
        ttk.Label(panel, text="Corrispondenza", style="PanelMuted.TLabel").pack(anchor="w")
        selector = ttk.Combobox(panel, state="readonly")
        selector.pack(fill="x", pady=(3, 8))
        covers = ttk.Frame(panel, style="Panel.TFrame")
        covers.pack(fill="both", expand=True)
        covers.columnconfigure(2, weight=1)
        covers.rowconfigure(1, weight=1)
        for column, label in enumerate(("COPERTINA ATTUALE", "COPERTINA PROPOSTA", "MODIFICHE")):
            ttk.Label(covers, text=label, style="PanelMuted.TLabel", font=(FONT, 9, "bold")).grid(
                row=0, column=column, sticky="w")
        before = self.canvas(covers, 0)
        after = self.canvas(covers, 1)
        details = tk.Text(covers, height=10, width=20, bg=palette.inset, fg=palette.text, font=(FONT, 10),
                          relief="flat", wrap="word", highlightthickness=1, highlightbackground=palette.line,
                          highlightcolor=palette.accent, padx=8, pady=5)
        details.grid(row=1, column=2, sticky="nsew")
        scrollbar = ttk.Scrollbar(covers, orient="vertical", command=details.yview)
        scrollbar.grid(row=1, column=3, sticky="ns")
        details.configure(yscrollcommand=scrollbar.set, state="disabled")
        details.tag_configure("label", foreground=palette.muted, font=(FONT, 9, "bold"), spacing1=5)

        metadata_flag = tk.BooleanVar()
        cover_flag = tk.BooleanVar()
        options = ttk.Frame(panel, style="Panel.TFrame")
        options.pack(fill="x", pady=(8, 0))
        metadata_box = ttk.Checkbutton(options, text="Metadati proposti", variable=metadata_flag, style="Panel.TCheckbutton")
        metadata_box.pack(side="left", padx=(0, 12))
        cover_box = ttk.Checkbutton(options, text="Copertina proposta", variable=cover_flag, style="Panel.TCheckbutton")
        cover_box.pack(side="left")
        actions = ttk.Frame(panel, style="Panel.TFrame")
        actions.pack(fill="x", pady=(8, 0))
        approve_button = ttk.Button(actions, text="Approva e continua")
        approve_button.pack(side="left", padx=(0, 6))
        skip_button = ttk.Button(actions, text="Salta file", style="Compact.TButton")
        skip_button.pack(side="left", padx=(0, 6))
        remove_button = ttk.Button(actions, text="Togli approvazione", style="Compact.TButton")
        remove_button.pack(side="left")
        footer = ttk.Frame(frame)
        footer.pack(fill="x")
        ttk.Button(footer, text="Chiudi", command=window.destroy).pack(side="left")
        counter = ttk.Label(footer, style="Muted.TLabel")
        counter.pack(side="left", padx=12)
        save_button = ttk.Button(footer, text="Salva file approvati", style="Primary.TButton")
        save_button.pack(side="right")

        def current_match():
            choices = batches.get(active, [])
            index = selector.current()
            return choices[index] if 0 <= index < len(choices) else None

        def values_for(row, match):
            allowed = writable_fields(row.path)
            return {key: value for key, value in self.proposal(row, match).items()
                    if key in allowed and value != row.book.metadata.get(key)}

        def buttons():
            ready = preview is not None
            cover_box.configure(state="normal" if ready else "disabled")
            approve_button.configure(state="normal" if (
                ("!disabled" in metadata_box.state() and metadata_flag.get()) or (ready and cover_flag.get()))
                and (not cover_flag.get() or ready) else "disabled")
            remove_button.configure(state="normal" if active in approved else "disabled")
            skip_button.configure(state="normal" if active not in skipped else "disabled")
            counter.configure(text=f"Approvati: {len(approved)} di {len(identities)} · Saltati: {len(skipped)}")
            save_button.configure(state="normal" if approved else "disabled",
                                  text=f"Salva {len(approved)} file approvati" if approved else "Salva file approvati")

        def paint():
            nonlocal preview
            if active is not None:
                row = self.rows[active]
                match = current_match()
                if row.local_cover:
                    preview, caption = row.local_cover, ""
                else:
                    preview, caption = self.candidate_image(match)
                self.picture(after, preview, caption)
                if preview is None and caption != "Caricamento…":
                    cover_flag.set(False)
            buttons()

        def invalidate():
            if active is not None:
                approved.pop(active, None)
                skipped.discard(active)
                files.set(active, "approval", "Da rivedere")
            buttons()

        def show_proposal(*, restore=False):
            nonlocal preview
            row = self.rows[active]
            match = current_match()
            values = values_for(row, match)
            uncertain = self.cover_volume_uncertain(row, match)
            metadata_box.configure(state="normal" if values else "disabled")
            cover_box.configure(text="Copertina · verifica volume" if uncertain else "Copertina proposta")
            chosen = approved.get(active) if restore else None
            metadata_flag.set(bool(chosen[1]) if chosen else bool(values))
            cover_flag.set(bool(chosen[2]) if chosen else bool(row.local_cover or (match and match.image and not uncertain)))
            details.configure(state="normal")
            details.delete("1.0", "end")
            if not values:
                details.insert("end", "Nessun metadato da aggiornare.")
            for key, value in values.items():
                details.insert("end", FIELDS[key] + "\n", "label")
                if old := row.book.metadata.get(key):
                    details.insert("end", "Attuale: " + old + "\n")
                details.insert("end", "Proposta: " + value + "\n")
            details.configure(state="disabled")
            self.picture(before, row.book.cover, "Nessuna copertina")
            if row.local_cover:
                preview, caption = row.local_cover, ""
            else:
                preview, caption = self.candidate_image(match)
            self.picture(after, preview, caption)
            buttons()

        def on_file(_event=None):
            nonlocal active
            chosen = files.selection()
            if not chosen or chosen[0] == active:
                return
            active = chosen[0]
            row = self.rows[active]
            matches = batches[active]
            labels = [f"{item.source} · {item.fields.get('Title', '')} · {item.cover_kind}"
                      if item else "Copertina da file locale" for item in matches]
            selector.configure(values=labels)
            index = approved[active][0] if active in approved else matches.index(row.current) if row.current in matches else 0
            selector.current(index)
            show_proposal(restore=True)

        def approve():
            row = self.rows[active]
            values = values_for(row, current_match()) if metadata_flag.get() else {}
            cover = preview if cover_flag.get() else None
            if values or cover:
                approved[active] = (selector.current(), values, cover)
                skipped.discard(active)
                files.set(active, "approval", "Approvato")
                advance()

        def skip():
            approved.pop(active, None)
            skipped.add(active)
            files.set(active, "approval", "Saltato")
            advance()

        def advance():
            index = identities.index(active)
            next_ident = next((ident for ident in identities[index + 1:] + identities[:index]
                               if ident not in approved and ident not in skipped), None)
            if next_ident is not None:
                files.selection_set(next_ident)
                files.focus(next_ident)
                files.see(next_ident)
                on_file()
            else:
                buttons()

        def save():
            if not approved:
                return
            if not messagebox.askyesno("Conferma salvataggio",
                                       f"Aggiornare {len(approved)} file?",
                                       parent=window):
                return
            changes = [(ident, self.rows[ident].book, values, cover)
                       for ident, (_, values, cover) in approved.items()]
            window.destroy()
            self.save_changes(changes)

        def on_proposal(_):
            invalidate()
            show_proposal()

        selector.bind("<<ComboboxSelected>>", on_proposal)
        files.bind("<<TreeviewSelect>>", on_file)
        metadata_box.configure(command=invalidate)
        cover_box.configure(command=invalidate)
        approve_button.configure(command=approve)
        skip_button.configure(command=skip)
        remove_button.configure(command=invalidate)
        save_button.configure(command=save)
        files.selection_set(identities[0])
        files.focus(identities[0])
        on_file()

        def detach_preview(event):
            if event.widget is window:
                self.preview_refresh = None

        window.bind("<Destroy>", detach_preview)
        self.preview_refresh = paint

    def review(self):
        row = self.selected()
        ident = self.active_id
        if row is None or row.book is None or row.status == "Salvataggio…":
            return
        palette = self.palette
        book = row.book
        data, _ = self.candidate_image(row.current)
        cover = row.local_cover or data
        allowed = writable_fields(row.path)
        window, frame = self.dialog("Conferma modifiche", row.path.name)
        ttk.Label(frame, text="Spunta i campi da scrivere nel file originale.",
                  style="Muted.TLabel", wraplength=540).pack(anchor="w", pady=(3, 10))
        proposals = self.proposal(row, row.current)
        fields = ttk.Frame(frame)
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)
        states = {}
        for index, (key, label) in enumerate((item for item in FIELDS.items() if item[0] in allowed)):
            previous = book.metadata.get(key, "")
            proposal = proposals.get(key, "") or previous
            if key == "Volume" and not proposal:
                proposal = row.query[1]
            checked = tk.BooleanVar(value=bool(proposal and proposal != previous))
            ttk.Checkbutton(fields, text=label, variable=checked).grid(row=index, column=0, sticky="w", padx=(0, 8))
            if key == "Summary":
                entry = tk.Text(fields, width=48, height=3, wrap="word", background=palette.inset,
                                foreground=palette.text, insertbackground=palette.text,
                                highlightbackground=palette.line, highlightcolor=palette.accent,
                                highlightthickness=1, relief="flat", font=(FONT, 10))
                entry.insert("1.0", proposal)
                read = lambda field=entry: field.get("1.0", "end-1c")
                entry.bind("<KeyRelease>", lambda _, flag=checked, old=previous, value=read: flag.set(value() != old))
            else:
                value = tk.StringVar(value=proposal)
                entry = ttk.Entry(fields, textvariable=value, width=49)
                read = value.get
                value.trace_add("write", lambda *_args, flag=checked, old=previous, getter=read: flag.set(getter() != old))
            entry.grid(row=index, column=1, sticky="ew", pady=1)
            states[key] = checked, read
        mismatch = self.cover_volume_uncertain(row, row.current)
        cover_flag = tk.BooleanVar(value=bool(cover and not mismatch))
        label = "Incorpora la copertina proposta"
        if mismatch and cover:
            label += " · verifica il volume"
        if not cover:
            label = "Copertina proposta non disponibile"
        ttk.Checkbutton(frame, text=label, variable=cover_flag, state="normal" if cover else "disabled").pack(
            anchor="w", pady=(10, 5))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Annulla", command=window.destroy).pack(side="left")

        def save():
            values = {key: read().strip() for key, (enabled, read) in states.items() if enabled.get() and read().strip()}
            if not values and not cover_flag.get():
                messagebox.showinfo("Nessuna modifica", "Seleziona almeno un campo o una copertina.", parent=window)
                return
            selected_cover = cover if cover_flag.get() else None
            window.destroy()
            self.save_changes([(ident, book, values, selected_cover)])

        ttk.Button(buttons, text="Conferma e salva nel file", style="Primary.TButton", command=save).pack(side="right")


def main():
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except OSError:
            pass
    root = TkinterDnD.Tk()
    app = App(root)
    if len(sys.argv) > 1:
        root.after(100, lambda: app.add_paths(sys.argv[1:]))
    root.mainloop()


if __name__ == "__main__":
    main()
