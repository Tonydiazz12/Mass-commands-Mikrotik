import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import ipaddress
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, ttk

import customtkinter as ctk
import paramiko


# ---------------- CONFIGURACIÓN GENERAL ----------------

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

MAX_HILOS_DEFAULT = 10
SSH_TIMEOUT = 10

COLORS = {
    "bg_app": "#0B0F14",
    "bg_surface": "#121821",
    "bg_elevated": "#18202C",
    "bg_input": "#0D1219",
    "bg_row_alt": "#10161F",
    "bg_hover": "#202A38",
    "bg_selected": "#1B2E4B",
    "border": "#232E3D",
    "border_strong": "#35455B",

    "text_primary": "#EDF2F7",
    "text_secondary": "#94A3B8",
    "text_muted": "#64748B",

    "accent": "#2563EB",
    "accent_hover": "#1D4ED8",
    "accent_soft": "#172554",
    "accent_text": "#93C5FD",

    "success": "#22C55E",
    "success_text": "#4ADE80",
    "success_bg": "#10281B",
    "success_hover": "#163825",
    "success_border": "#1F5736",

    "error": "#EF4444",
    "error_text": "#F87171",
    "error_bg": "#2B1418",
    "error_hover": "#3D1B21",
    "error_border": "#63242D",

    "warning": "#F59E0B",
    "warning_text": "#FBBF24",
    "warning_bg": "#2B2110",
    "warning_border": "#5E4519",
}

STATUS_LABELS = {
    "running": "En curso",
    "success": "Éxito",
    "error": "Fallo",
    "cancelled": "Cancelado",
}

STATUS_DOTS = {
    "running": "◌ En curso",
    "success": "● Éxito",
    "error": "● Fallo",
    "cancelled": "– Cancelado",
}

STATUS_SORT_ORDER = {
    "error": 0,
    "running": 1,
    "cancelled": 2,
    "success": 3,
}


def pick_font_family(candidates, fallback):
    try:
        available = set(tkfont.families())
        for name in candidates:
            if name in available:
                return name
    except Exception:
        pass
    return fallback


def ip_sort_key(ip_str):
    try:
        addr = ipaddress.ip_address(ip_str.strip())
        return (0, addr.version, int(addr), ip_str)
    except ValueError:
        return (1, 0, 0, ip_str.lower())


def parse_ip_lines(raw_text):
    ips = []
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        ips.append(cleaned)
    return ips


class AutoNetApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("AutoNet — Configuración masiva MikroTik")
        self.configure(fg_color=COLORS["bg_app"])
        self.minsize(1080, 660)

        self.ui_font = pick_font_family(["Segoe UI", "Inter", "Arial"], "Segoe UI")
        self.mono_font = pick_font_family(["Cascadia Mono", "Consolas", "Courier New"], "Consolas")

        # Estado de ejecución
        self.ruta_archivo = None
        self.event_queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.is_running = False
        self.run_started_at = None

        self.total_tasks = 0
        self.completed_tasks = 0
        self.exitos = 0
        self.fallos = 0
        self.cancelados = 0

        # Registros estructurados para filtrado instantáneo
        # Cada elemento: {id, ip, status, timestamp, duration, summary, error, details: [(level, ts, msg)]}
        self.results = []
        self.results_by_id = {}

        # Estado de filtros y vista de log
        self.active_filter = "all"  # "all" | "success" | "error"
        self.active_view = "summary"  # "summary" | "console"
        self.search_query = ""
        self.threads_var = tk.StringVar(value=str(MAX_HILOS_DEFAULT))
        self.show_password = False
        self.sort_column = None
        self.sort_reverse = False
        self.selected_task_id = None
        self.selected_task_ids = []
        self._copy_reset_after = None
        self._row_copy_timers = {}
        self._toast_reset_job = None

        self._build_ui()
        self._bind_events()
        self._update_ip_count()
        self._update_filter_styles()
        self._update_view_styles()
        self._render_log_views()

        # Polling único y seguro en el hilo principal
        self.after(100, self._poll_events)
        self.after(10, self._maximize_window)

    def _maximize_window(self):
        try:
            self.state("zoomed")
        except Exception:
            self.geometry("1280x780")

    def _get_dpi_scale(self):
        try:
            scale = ctk.ScalingTracker.get_window_dpi_scaling(self)
            return float(scale) if scale and scale > 0 else 1.0
        except Exception:
            return 1.0

    # ---------------- CONSTRUCCIÓN DE INTERFAZ ----------------

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()

        workspace = ctk.CTkFrame(self, fg_color="transparent")
        workspace.grid(row=1, column=0, sticky="nsew", padx=16, pady=16)
        workspace.grid_columnconfigure(0, weight=2, minsize=400)
        workspace.grid_columnconfigure(1, weight=3, minsize=540)
        workspace.grid_rowconfigure(0, weight=1)

        self._build_left_panel(workspace)
        self._build_right_panel(workspace)

    def _build_header(self):
        header_wrap = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            corner_radius=0,
            height=60,
        )
        header_wrap.grid(row=0, column=0, sticky="ew")
        header_wrap.grid_propagate(False)
        header_wrap.grid_columnconfigure(0, weight=1)
        header_wrap.grid_rowconfigure(0, weight=1)

        inner = ctk.CTkFrame(header_wrap, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="nsew", padx=20)
        inner.grid_columnconfigure(1, weight=1)
        inner.grid_rowconfigure(0, weight=1)

        # Marca e identidad
        brand_frame = ctk.CTkFrame(inner, fg_color="transparent")
        brand_frame.grid(row=0, column=0, sticky="w")

        logo_badge = ctk.CTkFrame(
            brand_frame,
            width=30,
            height=30,
            corner_radius=8,
            fg_color=COLORS["accent_soft"],
            border_width=1,
            border_color=COLORS["accent"],
        )
        logo_badge.pack(side="left", padx=(0, 10))
        logo_badge.pack_propagate(False)
        ctk.CTkLabel(
            logo_badge,
            text="AN",
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            text_color=COLORS["accent_text"],
        ).place(relx=0.5, rely=0.5, anchor="center")

        title_block = ctk.CTkFrame(brand_frame, fg_color="transparent")
        title_block.pack(side="left")

        ctk.CTkLabel(
            title_block,
            text="AutoNet",
            font=ctk.CTkFont(family=self.ui_font, size=16, weight="bold"),
            text_color=COLORS["text_primary"],
        ).pack(side="left")

        ctk.CTkLabel(
            title_block,
            text="  |  Configuración masiva de routers MikroTik",
            font=ctk.CTkFont(family=self.ui_font, size=12),
            text_color=COLORS["text_secondary"],
        ).pack(side="left", pady=(1, 0))

        # Controles de estado a la derecha
        right_meta = ctk.CTkFrame(inner, fg_color="transparent")
        right_meta.grid(row=0, column=2, sticky="e")

        ctk.CTkLabel(
            right_meta,
            text="Hilos",
            font=ctk.CTkFont(family=self.ui_font, size=12),
            text_color=COLORS["text_secondary"],
        ).pack(side="left", padx=(0, 8))

        self.opt_threads = ctk.CTkOptionMenu(
            right_meta,
            values=["5", "10", "15", "20", "30"],
            variable=self.threads_var,
            width=66,
            height=30,
            corner_radius=8,
            fg_color=COLORS["bg_elevated"],
            button_color=COLORS["bg_elevated"],
            button_hover_color=COLORS["bg_hover"],
            dropdown_fg_color=COLORS["bg_elevated"],
            dropdown_hover_color=COLORS["bg_hover"],
            dropdown_text_color=COLORS["text_primary"],
            text_color=COLORS["text_primary"],
            font=ctk.CTkFont(family=self.mono_font, size=12),
            dropdown_font=ctk.CTkFont(family=self.mono_font, size=12),
        )
        self.opt_threads.pack(side="left", padx=(0, 14))

        self.status_pill = ctk.CTkFrame(
            right_meta,
            fg_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=14,
            height=30,
        )
        self.status_pill.pack(side="left")

        self.lbl_status_dot = ctk.CTkLabel(
            self.status_pill,
            text="●",
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=COLORS["text_muted"],
        )
        self.lbl_status_dot.pack(side="left", padx=(10, 4), pady=4)

        self.lbl_header_status = ctk.CTkLabel(
            self.status_pill,
            text="Listo",
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        )
        self.lbl_header_status.pack(side="left", padx=(0, 12), pady=4)

        # Línea inferior sutil
        ctk.CTkFrame(header_wrap, height=1, fg_color=COLORS["border"], corner_radius=0).grid(
            row=1, column=0, sticky="ew"
        )

    def _build_left_panel(self, parent):
        left_card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=12,
        )
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left_card.grid_columnconfigure(0, weight=1)
        left_card.grid_rowconfigure(2, weight=3)  # IPs
        left_card.grid_rowconfigure(4, weight=2)  # Script sencillo

        # Cabecera del panel
        hdr = ctk.CTkFrame(left_card, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 12))
        hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            hdr,
            text="Configuración",
            font=ctk.CTkFont(family=self.ui_font, size=15, weight="bold"),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            hdr,
            text="Credenciales SSH, equipos objetivo y script a desplegar",
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=COLORS["text_muted"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        # --- Sección 1: Credenciales ---
        cred_sec = ctk.CTkFrame(left_card, fg_color="transparent")
        cred_sec.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 12))
        cred_sec.grid_columnconfigure(0, weight=1)
        cred_sec.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            cred_sec,
            text="Credenciales SSH",
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        self.entry_user = ctk.CTkEntry(
            cred_sec,
            height=36,
            corner_radius=8,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            placeholder_text="Usuario",
            placeholder_text_color=COLORS["text_muted"],
            font=ctk.CTkFont(family=self.ui_font, size=12),
        )
        self.entry_user.grid(row=1, column=0, sticky="ew", padx=(0, 6))

        pass_wrap = ctk.CTkFrame(cred_sec, fg_color="transparent")
        pass_wrap.grid(row=1, column=1, sticky="ew", padx=(6, 0))
        pass_wrap.grid_columnconfigure(0, weight=1)

        self.entry_pass = ctk.CTkEntry(
            pass_wrap,
            height=36,
            corner_radius=8,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            placeholder_text="Contraseña",
            placeholder_text_color=COLORS["text_muted"],
            show="•",
            font=ctk.CTkFont(family=self.ui_font, size=12),
        )
        self.entry_pass.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.btn_toggle_pass = ctk.CTkButton(
            pass_wrap,
            text="Ver",
            width=54,
            height=36,
            corner_radius=8,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_secondary"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._toggle_password_visibility,
        )
        self.btn_toggle_pass.grid(row=0, column=1)

        # --- Sección 2: Lista de IPs ---
        ips_sec = ctk.CTkFrame(left_card, fg_color="transparent")
        ips_sec.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0, 12))
        ips_sec.grid_columnconfigure(0, weight=1)
        ips_sec.grid_rowconfigure(1, weight=1)

        ips_hdr = ctk.CTkFrame(ips_sec, fg_color="transparent")
        ips_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ips_hdr.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            ips_hdr,
            text="Lista de IPs",
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w")

        self.lbl_ip_count = ctk.CTkLabel(
            ips_hdr,
            text="0 equipos",
            font=ctk.CTkFont(family=self.mono_font, size=11),
            text_color=COLORS["text_muted"],
        )
        self.lbl_ip_count.grid(row=0, column=1, sticky="w", padx=(10, 0))

        ips_actions = ctk.CTkFrame(ips_hdr, fg_color="transparent")
        ips_actions.grid(row=0, column=2, sticky="e")

        self.btn_load_ips = ctk.CTkButton(
            ips_actions,
            text="Importar .txt",
            width=84,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_secondary"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._cargar_ips_archivo,
        )
        self.btn_load_ips.pack(side="left", padx=(0, 6))

        self.btn_clear_ips = ctk.CTkButton(
            ips_actions,
            text="Limpiar",
            width=58,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLORS["bg_elevated"],
            text_color=COLORS["text_muted"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._limpiar_ips,
        )
        self.btn_clear_ips.pack(side="left")

        self.text_ips = ctk.CTkTextbox(
            ips_sec,
            corner_radius=8,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["border_strong"],
            font=ctk.CTkFont(family=self.mono_font, size=12),
        )
        self.text_ips.grid(row=1, column=0, sticky="nsew")

        ctk.CTkLabel(
            ips_sec,
            text="Una dirección IP por línea · Las líneas vacías o con # se omiten",
            font=ctk.CTkFont(family=self.ui_font, size=10),
            text_color=COLORS["text_muted"],
            anchor="w",
        ).grid(row=2, column=0, sticky="w", pady=(4, 0))

        # --- Sección 3: Archivo .rsc ---
        file_sec = ctk.CTkFrame(left_card, fg_color="transparent")
        file_sec.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 12))
        file_sec.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            file_sec,
            text="Archivo RouterOS (.rsc)",
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))

        file_box = ctk.CTkFrame(
            file_sec,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=8,
            height=42,
        )
        file_box.grid(row=1, column=0, sticky="ew")
        file_box.grid_columnconfigure(0, weight=1)
        file_box.grid_propagate(False)

        self.lbl_archivo = ctk.CTkLabel(
            file_box,
            text="Ningún archivo seleccionado",
            font=ctk.CTkFont(family=self.mono_font, size=11),
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.lbl_archivo.grid(row=0, column=0, sticky="ew", padx=(12, 8), pady=8)

        file_btns = ctk.CTkFrame(file_box, fg_color="transparent")
        file_btns.grid(row=0, column=1, sticky="e", padx=(0, 6))

        self.btn_clear_file = ctk.CTkButton(
            file_btns,
            text="Quitar",
            width=54,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLORS["bg_elevated"],
            text_color=COLORS["text_muted"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._quitar_archivo,
        )
        # Se muestra solo cuando hay archivo seleccionado

        self.btn_file = ctk.CTkButton(
            file_btns,
            text="Seleccionar",
            width=92,
            height=28,
            corner_radius=6,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border_strong"],
            text_color=COLORS["text_primary"],
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            command=self.seleccionar_archivo,
        )
        self.btn_file.pack(side="left")

        # --- Sección 4: Script sencillo ---
        cmd_sec = ctk.CTkFrame(left_card, fg_color="transparent")
        cmd_sec.grid(row=4, column=0, sticky="nsew", padx=18, pady=(0, 12))
        cmd_sec.grid_columnconfigure(0, weight=1)
        cmd_sec.grid_rowconfigure(1, weight=1)

        cmd_hdr = ctk.CTkFrame(cmd_sec, fg_color="transparent")
        cmd_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        cmd_hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            cmd_hdr,
            text="Script sencillo",
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            cmd_hdr,
            text="Comandos por línea · # comentario",
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=COLORS["text_muted"],
        ).grid(row=0, column=1, sticky="e")

        self.text_simple = ctk.CTkTextbox(
            cmd_sec,
            corner_radius=8,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["border_strong"],
            font=ctk.CTkFont(family=self.mono_font, size=12),
        )
        self.text_simple.grid(row=1, column=0, sticky="nsew")

        # --- Pie de acciones ---
        footer = ctk.CTkFrame(left_card, fg_color="transparent")
        footer.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 16))
        footer.grid_columnconfigure(0, weight=1)

        self.alert_banner = ctk.CTkFrame(
            footer,
            fg_color=COLORS["warning_bg"],
            border_width=1,
            border_color=COLORS["warning_border"],
            corner_radius=8,
        )
        self.lbl_alert = ctk.CTkLabel(
            self.alert_banner,
            text="",
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=COLORS["warning_text"],
            anchor="w",
            justify="left",
        )
        self.lbl_alert.pack(fill="x", padx=10, pady=7)

        action_row = ctk.CTkFrame(footer, fg_color="transparent")
        action_row.grid(row=1, column=0, sticky="ew")
        action_row.grid_columnconfigure(0, weight=1)

        self.btn_apply = ctk.CTkButton(
            action_row,
            text="Aplicar configuración",
            height=42,
            corner_radius=8,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color="#FFFFFF",
            font=ctk.CTkFont(family=self.ui_font, size=13, weight="bold"),
            command=self.aplicar_config,
        )
        self.btn_apply.grid(row=0, column=0, sticky="ew")

        self.btn_cancel = ctk.CTkButton(
            action_row,
            text="Detener",
            width=96,
            height=42,
            corner_radius=8,
            fg_color=COLORS["error_bg"],
            hover_color=COLORS["error_hover"],
            border_width=1,
            border_color=COLORS["error_border"],
            text_color=COLORS["error_text"],
            font=ctk.CTkFont(family=self.ui_font, size=12, weight="bold"),
            command=self._solicitar_cancelacion,
        )
        # Se muestra solo durante la ejecución

    def _build_right_panel(self, parent):
        right_card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=12,
        )
        right_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right_card.grid_columnconfigure(0, weight=1)
        right_card.grid_rowconfigure(3, weight=1)  # Área principal de log

        # --- Row 0: Cabecera y selector de vista ---
        top_hdr = ctk.CTkFrame(right_card, fg_color="transparent")
        top_hdr.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 12))
        top_hdr.grid_columnconfigure(0, weight=1)

        title_col = ctk.CTkFrame(top_hdr, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            title_col,
            text="Log de ejecución",
            font=ctk.CTkFont(family=self.ui_font, size=15, weight="bold"),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(anchor="w")

        self.lbl_run_meta = ctk.CTkLabel(
            title_col,
            text="Sin ejecuciones activas",
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self.lbl_run_meta.pack(anchor="w", pady=(2, 0))

        # Switch Resumen / Consola
        view_switch = ctk.CTkFrame(
            top_hdr,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=8,
        )
        view_switch.grid(row=0, column=1, sticky="e")

        self.btn_view_summary = ctk.CTkButton(
            view_switch,
            text="Resumen",
            width=84,
            height=28,
            corner_radius=6,
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            command=lambda: self._set_view("summary"),
        )
        self.btn_view_summary.pack(side="left", padx=(3, 2), pady=3)

        self.btn_view_console = ctk.CTkButton(
            view_switch,
            text="Consola",
            width=84,
            height=28,
            corner_radius=6,
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            command=lambda: self._set_view("console"),
        )
        self.btn_view_console.pack(side="left", padx=(2, 3), pady=3)

        # --- Row 1: Tarjetas KPI interactivas ---
        kpi_row = ctk.CTkFrame(right_card, fg_color="transparent")
        kpi_row.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 12))
        for col in range(4):
            kpi_row.grid_columnconfigure(col, weight=1, uniform="kpi")

        self.card_total, self.lbl_kpi_total, _ = self._create_kpi_card(
            kpi_row, 0, "Total", "0", COLORS["text_primary"],
            on_click=lambda: self._set_filter("all"),
        )
        self.card_success, self.lbl_kpi_success, _ = self._create_kpi_card(
            kpi_row, 1, "● Éxitos", "0", COLORS["success_text"],
            label_color=COLORS["success_text"],
            on_click=lambda: self._set_filter("success"),
        )
        self.card_error, self.lbl_kpi_error, _ = self._create_kpi_card(
            kpi_row, 2, "● Fallos", "0", COLORS["error_text"],
            label_color=COLORS["error_text"],
            on_click=lambda: self._set_filter("error"),
        )
        self.card_rate, self.lbl_kpi_rate, self.lbl_kpi_rate_sub = self._create_kpi_card(
            kpi_row, 3, "Efectividad", "—", COLORS["accent_text"],
            sub_text="0 / 0",
        )

        # --- Row 2: Barra de filtros, búsqueda y utilidades ---
        toolbar = ctk.CTkFrame(right_card, fg_color="transparent")
        toolbar.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))
        toolbar.grid_columnconfigure(1, weight=1)

        # Grupo de filtros Todos / Éxitos / Fallos
        filter_group = ctk.CTkFrame(
            toolbar,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=8,
        )
        filter_group.grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.btn_filter_all = ctk.CTkButton(
            filter_group,
            text="Todos (0)",
            width=90,
            height=28,
            corner_radius=6,
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            command=lambda: self._set_filter("all"),
        )
        self.btn_filter_all.pack(side="left", padx=(3, 2), pady=3)

        self.btn_filter_success = ctk.CTkButton(
            filter_group,
            text="Éxitos (0)",
            width=90,
            height=28,
            corner_radius=6,
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            command=lambda: self._set_filter("success"),
        )
        self.btn_filter_success.pack(side="left", padx=2, pady=3)

        self.btn_filter_error = ctk.CTkButton(
            filter_group,
            text="Fallos (0)",
            width=88,
            height=28,
            corner_radius=6,
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            command=lambda: self._set_filter("error"),
        )
        self.btn_filter_error.pack(side="left", padx=(2, 3), pady=3)

        # Campo de búsqueda por IP o error (sin textvariable para conservar placeholder en CTk)
        search_wrap = ctk.CTkFrame(toolbar, fg_color="transparent")
        search_wrap.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        search_wrap.grid_columnconfigure(0, weight=1)

        self.entry_search = ctk.CTkEntry(
            search_wrap,
            height=34,
            corner_radius=8,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            placeholder_text="Buscar IP o error...",
            placeholder_text_color=COLORS["text_muted"],
            font=ctk.CTkFont(family=self.ui_font, size=12),
        )
        self.entry_search.grid(row=0, column=0, sticky="ew")

        self.btn_clear_search = ctk.CTkButton(
            search_wrap,
            text="×",
            width=26,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=COLORS["bg_elevated"],
            text_color=COLORS["text_muted"],
            font=ctk.CTkFont(family=self.ui_font, size=14),
            command=self._limpiar_busqueda,
        )

        # Acciones rápidas sobre los resultados filtrados
        util_bar = ctk.CTkFrame(toolbar, fg_color="transparent")
        util_bar.grid(row=0, column=2, sticky="e")

        self.btn_copy_ips = ctk.CTkButton(
            util_bar,
            text="Copiar IPs",
            width=84,
            height=34,
            corner_radius=8,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._copiar_ips_filtradas,
        )
        self.btn_copy_ips.pack(side="left", padx=(0, 6))

        self.btn_retry_failed = ctk.CTkButton(
            util_bar,
            text="Cargar fallos",
            width=112,
            height=34,
            corner_radius=8,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["error_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["error_text"],
            text_color_disabled=COLORS["text_muted"],
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            state="disabled",
            command=self._cargar_fallos_en_lista,
        )
        self.btn_retry_failed.pack(side="left", padx=(0, 6))

        self.btn_export = ctk.CTkButton(
            util_bar,
            text="Exportar",
            width=74,
            height=34,
            corner_radius=8,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._exportar_resultados,
        )
        self.btn_export.pack(side="left", padx=(0, 6))

        self.btn_clear_log = ctk.CTkButton(
            util_bar,
            text="Limpiar",
            width=66,
            height=34,
            corner_radius=8,
            fg_color="transparent",
            hover_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_secondary"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._limpiar_log,
        )
        self.btn_clear_log.pack(side="left")

        # --- Row 3: Contenedor principal del Log (Tabla Resumen + Consola) ---
        self.log_container = ctk.CTkFrame(
            right_card,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=10,
        )
        self.log_container.grid(row=3, column=0, sticky="nsew", padx=18, pady=(0, 12))
        self.log_container.grid_columnconfigure(0, weight=1)
        self.log_container.grid_rowconfigure(0, weight=1)

        self._build_summary_view(self.log_container)
        self._build_console_view(self.log_container)

        # Estado vacío sobre el contenedor
        self.empty_state = ctk.CTkFrame(self.log_container, fg_color=COLORS["bg_input"], corner_radius=8)
        self.lbl_empty_title = ctk.CTkLabel(
            self.empty_state,
            text="Sin registros de ejecución",
            font=ctk.CTkFont(family=self.ui_font, size=14, weight="bold"),
            text_color=COLORS["text_secondary"],
        )
        self.lbl_empty_title.pack(pady=(0, 4))

        self.lbl_empty_sub = ctk.CTkLabel(
            self.empty_state,
            text="Ingresa las credenciales y las IPs en el panel izquierdo para comenzar",
            font=ctk.CTkFont(family=self.ui_font, size=12),
            text_color=COLORS["text_muted"],
        )
        self.lbl_empty_sub.pack()

        self.btn_reset_filter = ctk.CTkButton(
            self.empty_state,
            text="Mostrar todos los registros",
            height=32,
            corner_radius=8,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border_strong"],
            text_color=COLORS["text_primary"],
            font=ctk.CTkFont(family=self.ui_font, size=11),
            command=self._reset_filtros,
        )

        # --- Row 4: Barra de progreso y pie de estado ---
        prog_footer = ctk.CTkFrame(right_card, fg_color="transparent")
        prog_footer.grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 16))
        prog_footer.grid_columnconfigure(0, weight=1)

        prog_meta = ctk.CTkFrame(prog_footer, fg_color="transparent")
        prog_meta.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        prog_meta.grid_columnconfigure(0, weight=1)

        self.lbl_progress_text = ctk.CTkLabel(
            prog_meta,
            text="Mostrando 0 de 0 registros",
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.lbl_progress_text.grid(row=0, column=0, sticky="w")

        self.lbl_copy_toast = ctk.CTkLabel(
            prog_meta,
            text="",
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            text_color=COLORS["success_text"],
            anchor="e",
        )
        self.lbl_copy_toast.grid(row=0, column=1, sticky="e", padx=(0, 12))

        self.lbl_progress_pct = ctk.CTkLabel(
            prog_meta,
            text="0%",
            font=ctk.CTkFont(family=self.mono_font, size=11, weight="bold"),
            text_color=COLORS["text_secondary"],
            anchor="e",
        )
        self.lbl_progress_pct.grid(row=0, column=2, sticky="e")

        self.progress_bar = ctk.CTkProgressBar(
            prog_footer,
            height=7,
            corner_radius=4,
            fg_color=COLORS["bg_elevated"],
            progress_color=COLORS["accent"],
        )
        self.progress_bar.grid(row=1, column=0, sticky="ew")
        self.progress_bar.set(0)

    def _create_kpi_card(self, parent, col, title, value, value_color,
                         label_color=None, sub_text=None, on_click=None):
        pad_l = 0 if col == 0 else 5
        pad_r = 0 if col == 3 else 5

        card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=10,
            height=68,
        )
        card.grid(row=0, column=col, sticky="ew", padx=(pad_l, pad_r))
        card.grid_propagate(False)
        card.grid_columnconfigure(0, weight=1)

        lbl_title = ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont(family=self.ui_font, size=11),
            text_color=label_color or COLORS["text_secondary"],
            anchor="w",
        )
        lbl_title.grid(row=0, column=0, sticky="w", padx=12, pady=(9, 0))

        val_row = ctk.CTkFrame(card, fg_color="transparent")
        val_row.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))

        lbl_val = ctk.CTkLabel(
            val_row,
            text=value,
            font=ctk.CTkFont(family=self.mono_font, size=20, weight="bold"),
            text_color=value_color,
            anchor="w",
        )
        lbl_val.pack(side="left")

        lbl_sub = None
        if sub_text is not None:
            lbl_sub = ctk.CTkLabel(
                val_row,
                text=sub_text,
                font=ctk.CTkFont(family=self.mono_font, size=11),
                text_color=COLORS["text_muted"],
                anchor="e",
            )
            lbl_sub.pack(side="right", pady=(4, 0))

        if on_click:
            for widget in (card, lbl_title, val_row, lbl_val):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _e, cb=on_click: cb())

        return card, lbl_val, lbl_sub

    def _build_summary_view(self, parent):
        self.summary_frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.summary_frame.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
        self.summary_frame.grid_columnconfigure(0, weight=1)
        self.summary_frame.grid_rowconfigure(0, weight=1)
        self.summary_frame.grid_rowconfigure(1, weight=0)

        table_wrap = ctk.CTkFrame(self.summary_frame, fg_color=COLORS["bg_input"], corner_radius=8)
        table_wrap.grid(row=0, column=0, sticky="nsew")
        table_wrap.grid_columnconfigure(0, weight=1)
        table_wrap.grid_rowconfigure(0, weight=1)

        scale = self._get_dpi_scale()
        font_px = -max(12, int(round(12 * scale)))
        head_px = -max(11, int(round(11 * scale)))
        row_h = max(30, int(round(34 * scale)))

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.layout(
            "AutoNet.Treeview",
            [("AutoNet.Treeview.treearea", {"sticky": "nswe"})],
        )
        style.configure(
            "AutoNet.Treeview",
            background=COLORS["bg_input"],
            fieldbackground=COLORS["bg_input"],
            foreground=COLORS["text_primary"],
            borderwidth=0,
            relief="flat",
            rowheight=row_h,
            font=(self.mono_font, font_px),
        )
        style.map(
            "AutoNet.Treeview",
            background=[("selected", COLORS["bg_selected"])],
            foreground=[("selected", COLORS["text_primary"])],
        )
        style.configure(
            "AutoNet.Treeview.Heading",
            background=COLORS["bg_surface"],
            foreground=COLORS["text_secondary"],
            borderwidth=0,
            relief="flat",
            padding=(int(8 * scale), int(8 * scale)),
            font=(self.ui_font, head_px, "bold"),
        )
        style.map(
            "AutoNet.Treeview.Heading",
            background=[("active", COLORS["bg_elevated"])],
            foreground=[("active", COLORS["text_primary"])],
        )

        columns = ("estado", "ip", "hora", "duracion", "detalle", "accion")
        self.tree = ttk.Treeview(
            table_wrap,
            columns=columns,
            show="headings",
            style="AutoNet.Treeview",
            selectmode="extended",
        )

        col_specs = [
            ("estado", " Estado", int(106 * scale), False, "w"),
            ("ip", " Equipo (IP)", int(142 * scale), False, "w"),
            ("hora", "Hora", int(84 * scale), False, "center"),
            ("duracion", "Tiempo  ", int(82 * scale), False, "e"),
            ("detalle", "  Resultado / Error", int(240 * scale), True, "w"),
            ("accion", "Acción", int(92 * scale), False, "center"),
        ]
        for col_id, heading, width, stretch, anchor in col_specs:
            if col_id == "accion":
                self.tree.heading(col_id, text=heading, anchor=anchor)
            else:
                self.tree.heading(
                    col_id,
                    text=heading,
                    anchor=anchor,
                    command=lambda c=col_id: self._sort_by_column(c),
                )
            self.tree.column(
                col_id,
                width=width,
                minwidth=max(56, int(width * 0.7)),
                stretch=stretch,
                anchor=anchor,
            )

        self.tree.tag_configure("success", foreground=COLORS["success_text"], background=COLORS["bg_input"])
        self.tree.tag_configure("success_alt", foreground=COLORS["success_text"], background=COLORS["bg_row_alt"])
        self.tree.tag_configure("error", foreground=COLORS["error_text"], background=COLORS["bg_input"])
        self.tree.tag_configure("error_alt", foreground=COLORS["error_text"], background=COLORS["bg_row_alt"])
        self.tree.tag_configure("running", foreground=COLORS["warning_text"], background=COLORS["bg_input"])
        self.tree.tag_configure("running_alt", foreground=COLORS["warning_text"], background=COLORS["bg_row_alt"])
        self.tree.tag_configure("cancelled", foreground=COLORS["text_muted"], background=COLORS["bg_input"])
        self.tree.tag_configure("cancelled_alt", foreground=COLORS["text_muted"], background=COLORS["bg_row_alt"])

        self.tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=(2, 2))

        tree_scroll = ctk.CTkScrollbar(
            table_wrap,
            orientation="vertical",
            command=self.tree.yview,
            button_color=COLORS["border"],
            button_hover_color=COLORS["border_strong"],
        )
        tree_scroll.grid(row=0, column=1, sticky="ns", padx=(2, 4), pady=4)
        self.tree.configure(yscrollcommand=tree_scroll.set)

        # Panel de inspección del equipo seleccionado
        self.detail_bar = ctk.CTkFrame(
            self.summary_frame,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=8,
        )
        self.detail_bar.grid(row=1, column=0, sticky="ew", padx=6, pady=(6, 6))
        self.detail_bar.grid_columnconfigure(0, weight=1)

        det_hdr = ctk.CTkFrame(self.detail_bar, fg_color="transparent")
        det_hdr.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        det_hdr.grid_columnconfigure(0, weight=1)

        self.lbl_detail_title = ctk.CTkLabel(
            det_hdr,
            text="Detalle del equipo",
            font=ctk.CTkFont(family=self.ui_font, size=11, weight="bold"),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.lbl_detail_title.grid(row=0, column=0, sticky="w")

        det_btns = ctk.CTkFrame(det_hdr, fg_color="transparent")
        det_btns.grid(row=0, column=1, sticky="e")

        self.btn_copy_selected_ip = ctk.CTkButton(
            det_btns,
            text="Copiar IP",
            width=82,
            height=24,
            corner_radius=6,
            fg_color=COLORS["accent_soft"],
            hover_color=COLORS["accent"],
            border_width=1,
            border_color=COLORS["accent"],
            text_color=COLORS["accent_text"],
            font=ctk.CTkFont(family=self.ui_font, size=10, weight="bold"),
            command=self._copiar_ip_seleccionada,
        )
        self.btn_copy_selected_ip.pack(side="left", padx=(0, 6))

        self.btn_copy_detail = ctk.CTkButton(
            det_btns,
            text="Copiar detalle",
            width=92,
            height=24,
            corner_radius=6,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_hover"],
            border_width=1,
            border_color=COLORS["border"],
            text_color=COLORS["text_secondary"],
            font=ctk.CTkFont(family=self.ui_font, size=10),
            command=self._copiar_detalle_seleccionado,
        )
        self.btn_copy_detail.pack(side="left")

        # Menú contextual para copiar directamente desde cualquier fila de la tabla
        self.tree_menu = tk.Menu(
            self,
            tearoff=0,
            bg=COLORS["bg_elevated"],
            fg=COLORS["text_primary"],
            activebackground=COLORS["accent"],
            activeforeground="#FFFFFF",
            bd=0,
            relief="flat",
            font=(self.ui_font, 10),
        )

        self.text_detail = ctk.CTkTextbox(
            self.detail_bar,
            height=74,
            corner_radius=6,
            fg_color=COLORS["bg_input"],
            border_width=0,
            text_color=COLORS["text_secondary"],
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["border_strong"],
            font=ctk.CTkFont(family=self.mono_font, size=11),
        )
        self.text_detail.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 8))
        self._set_detail_text("Selecciona una fila en la tabla para ver el detalle completo de la conexión.")
        self.detail_bar.grid_remove()

    def _build_console_view(self, parent):
        self.console_frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.console_frame.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
        self.console_frame.grid_columnconfigure(0, weight=1)
        self.console_frame.grid_rowconfigure(0, weight=1)

        self.text_log = ctk.CTkTextbox(
            self.console_frame,
            corner_radius=8,
            fg_color=COLORS["bg_input"],
            border_width=0,
            text_color=COLORS["text_primary"],
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["border_strong"],
            font=ctk.CTkFont(family=self.mono_font, size=12),
            wrap="word",
        )
        self.text_log.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.text_log.configure(state="disabled")

        # Etiquetas de color para la consola
        tb = self.text_log._textbox
        tb.tag_config("ts", foreground=COLORS["text_muted"])
        tb.tag_config("ip", foreground=COLORS["text_primary"])
        tb.tag_config("ok", foreground=COLORS["success_text"])
        tb.tag_config("err", foreground=COLORS["error_text"])
        tb.tag_config("run", foreground=COLORS["accent_text"])
        tb.tag_config("warn", foreground=COLORS["warning_text"])
        tb.tag_config("detail", foreground=COLORS["text_secondary"])
        tb.tag_config("sep", foreground=COLORS["border_strong"])

        self.console_frame.grid_remove()

    def _bind_events(self):
        self.text_ips.bind("<KeyRelease>", lambda _e: self._on_ips_changed())
        self.entry_user.bind("<KeyRelease>", lambda _e: self._hide_alert())
        self.entry_pass.bind("<KeyRelease>", lambda _e: self._hide_alert())
        self.entry_search.bind("<KeyRelease>", lambda _e: self._on_search_changed())
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.bind("<Motion>", self._on_tree_motion)
        self.tree.bind("<Leave>", lambda _e: self.tree.configure(cursor=""))
        self.tree.bind("<Control-c>", self._on_tree_ctrl_c)
        self.tree.bind("<Control-C>", self._on_tree_ctrl_c)

    # ---------------- UTILIDADES DE INTERFAZ ----------------

    def _show_alert(self, msg, tone="warning"):
        if tone == "info":
            self.alert_banner.configure(
                fg_color=COLORS["accent_soft"],
                border_color=COLORS["accent"],
            )
            self.lbl_alert.configure(text=msg, text_color=COLORS["accent_text"])
        else:
            self.alert_banner.configure(
                fg_color=COLORS["warning_bg"],
                border_color=COLORS["warning_border"],
            )
            self.lbl_alert.configure(text=msg, text_color=COLORS["warning_text"])
        self.alert_banner.grid(row=0, column=0, sticky="ew", pady=(0, 8))

    def _hide_alert(self):
        self.alert_banner.grid_remove()

    def _toggle_password_visibility(self):
        self.show_password = not self.show_password
        self.entry_pass.configure(show="" if self.show_password else "•")
        self.btn_toggle_pass.configure(text="Ocultar" if self.show_password else "Ver")

    def _on_ips_changed(self):
        self._hide_alert()
        self._update_ip_count()

    def _update_ip_count(self):
        ips = parse_ip_lines(self.text_ips.get("1.0", "end"))
        count = len(ips)
        label = "1 equipo" if count == 1 else f"{count} equipos"
        self.lbl_ip_count.configure(
            text=label,
            text_color=COLORS["accent_text"] if count > 0 else COLORS["text_muted"],
        )

    def _limpiar_ips(self):
        if self.is_running:
            return
        self.text_ips.delete("1.0", "end")
        self._update_ip_count()

    def _cargar_ips_archivo(self):
        if self.is_running:
            return
        path = filedialog.askopenfilename(
            title="Importar lista de IPs",
            filetypes=[("Archivo de texto", "*.txt"), ("CSV", "*.csv"), ("Todos los archivos", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            lines = []
            for raw in content.splitlines():
                token = raw.split(",")[0].strip()
                if token and not token.startswith("#"):
                    lines.append(token)
            self.text_ips.delete("1.0", "end")
            self.text_ips.insert("1.0", "\n".join(lines))
            self._on_ips_changed()
        except Exception as exc:
            self._show_alert(f"No se pudo leer el archivo de IPs: {exc}")

    def seleccionar_archivo(self):
        if self.is_running:
            return
        ruta = filedialog.askopenfilename(
            title="Selecciona archivo .rsc",
            filetypes=[("RouterOS Script", "*.rsc"), ("Todos los archivos", "*.*")],
        )
        if ruta:
            self.ruta_archivo = ruta
            self.lbl_archivo.configure(
                text=os.path.basename(ruta),
                text_color=COLORS["text_primary"],
            )
            self.btn_clear_file.pack(side="left", padx=(0, 6), before=self.btn_file)

    def _quitar_archivo(self):
        if self.is_running:
            return
        self.ruta_archivo = None
        self.lbl_archivo.configure(
            text="Ningún archivo seleccionado",
            text_color=COLORS["text_muted"],
        )
        self.btn_clear_file.pack_forget()

    def _set_header_status(self, text, dot_color, text_color=None):
        self.lbl_status_dot.configure(text_color=dot_color)
        self.lbl_header_status.configure(
            text=text,
            text_color=text_color or COLORS["text_primary"],
        )

    # ---------------- FILTROS, BÚSQUEDA Y VISTAS ----------------

    def _set_filter(self, filter_name):
        if filter_name not in ("all", "success", "error"):
            return
        self.active_filter = filter_name
        self._update_filter_styles()
        self._render_log_views()

    def _set_view(self, view_name):
        if view_name not in ("summary", "console"):
            return
        self.active_view = view_name
        self._update_view_styles()
        self._render_log_views()

    def _on_search_changed(self):
        self.search_query = self.entry_search.get()
        if self.search_query:
            self.btn_clear_search.grid(row=0, column=1, padx=(4, 0))
        else:
            self.btn_clear_search.grid_remove()
        self._render_log_views()

    def _set_search_query(self, text):
        self.entry_search.delete(0, "end")
        if text:
            self.entry_search.insert(0, text)
        elif hasattr(self.entry_search, "_activate_placeholder"):
            if self.focus_get() != getattr(self.entry_search, "_entry", None):
                self.entry_search._activate_placeholder()
        self._on_search_changed()

    def _limpiar_busqueda(self):
        self.focus_set()
        self._set_search_query("")

    def _reset_filtros(self):
        self.active_filter = "all"
        self.focus_set()
        self.entry_search.delete(0, "end")
        if hasattr(self.entry_search, "_activate_placeholder"):
            self.entry_search._activate_placeholder()
        self.search_query = ""
        self.btn_clear_search.grid_remove()
        self._update_filter_styles()
        self._render_log_views()

    def _update_filter_styles(self):
        total = len(self.results)
        self.btn_filter_all.configure(text=f"Todos ({total})")
        self.btn_filter_success.configure(text=f"Éxitos ({self.exitos})")
        self.btn_filter_error.configure(text=f"Fallos ({self.fallos})")

        inactive = dict(
            fg_color="transparent",
            hover_color=COLORS["bg_hover"],
            border_width=0,
            text_color=COLORS["text_secondary"],
        )

        self.btn_filter_all.configure(**inactive)
        self.btn_filter_success.configure(**inactive)
        self.btn_filter_error.configure(**inactive)

        self.card_total.configure(border_color=COLORS["border"])
        self.card_success.configure(border_color=COLORS["border"])
        self.card_error.configure(border_color=COLORS["border"])

        if self.active_filter == "all":
            self.btn_filter_all.configure(
                fg_color=COLORS["bg_elevated"],
                hover_color=COLORS["bg_hover"],
                border_width=1,
                border_color=COLORS["border_strong"],
                text_color=COLORS["text_primary"],
            )
            if total > 0:
                self.card_total.configure(border_color=COLORS["border_strong"])
        elif self.active_filter == "success":
            self.btn_filter_success.configure(
                fg_color=COLORS["success_bg"],
                hover_color=COLORS["success_hover"],
                border_width=1,
                border_color=COLORS["success_border"],
                text_color=COLORS["success_text"],
            )
            self.card_success.configure(border_color=COLORS["success_border"])
        elif self.active_filter == "error":
            self.btn_filter_error.configure(
                fg_color=COLORS["error_bg"],
                hover_color=COLORS["error_hover"],
                border_width=1,
                border_color=COLORS["error_border"],
                text_color=COLORS["error_text"],
            )
            self.card_error.configure(border_color=COLORS["error_border"])

    def _update_view_styles(self):
        if self.active_view == "summary":
            self.btn_view_summary.configure(
                fg_color=COLORS["bg_elevated"],
                hover_color=COLORS["bg_hover"],
                border_width=1,
                border_color=COLORS["border_strong"],
                text_color=COLORS["text_primary"],
            )
            self.btn_view_console.configure(
                fg_color="transparent",
                hover_color=COLORS["bg_hover"],
                border_width=0,
                text_color=COLORS["text_muted"],
            )
            self.console_frame.grid_remove()
            self.summary_frame.grid()
        else:
            self.btn_view_console.configure(
                fg_color=COLORS["bg_elevated"],
                hover_color=COLORS["bg_hover"],
                border_width=1,
                border_color=COLORS["border_strong"],
                text_color=COLORS["text_primary"],
            )
            self.btn_view_summary.configure(
                fg_color="transparent",
                hover_color=COLORS["bg_hover"],
                border_width=0,
                text_color=COLORS["text_muted"],
            )
            self.summary_frame.grid_remove()
            self.console_frame.grid()

    def get_filtered_results(self):
        query = self.search_query.strip().lower()
        filtered = []

        for item in self.results:
            if self.active_filter == "success" and item["status"] != "success":
                continue
            if self.active_filter == "error" and item["status"] != "error":
                continue

            if query:
                haystack = " ".join([
                    item["ip"],
                    STATUS_LABELS.get(item["status"], ""),
                    item.get("summary") or "",
                    item.get("error") or "",
                    " ".join(msg for _lvl, _ts, msg in item.get("details", [])),
                ]).lower()
                if query not in haystack:
                    continue

            filtered.append(item)

        if self.sort_column:
            filtered = self._sorted_items(filtered, self.sort_column, self.sort_reverse)

        return filtered

    def _sorted_items(self, items, col, reverse):
        if col == "estado":
            key_fn = lambda r: (STATUS_SORT_ORDER.get(r["status"], 9), ip_sort_key(r["ip"]))
        elif col == "ip":
            key_fn = lambda r: ip_sort_key(r["ip"])
        elif col == "hora":
            key_fn = lambda r: r.get("timestamp") or ""
        elif col == "duracion":
            key_fn = lambda r: r["duration"] if r.get("duration") is not None else -1.0
        else:
            key_fn = lambda r: (r.get("error") or r.get("summary") or "").lower()
        return sorted(items, key=key_fn, reverse=reverse)

    def _sort_by_column(self, col):
        if self.sort_column == col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = col
            self.sort_reverse = False

        base_titles = {
            "estado": " Estado",
            "ip": " Equipo (IP)",
            "hora": "Hora",
            "duracion": "Tiempo  ",
            "detalle": "  Resultado / Error",
        }
        arrow = " ↓" if self.sort_reverse else " ↑"
        for c, title in base_titles.items():
            self.tree.heading(c, text=(title + arrow) if c == col else title)

        self._render_log_views()

    def _update_kpis(self):
        total = self.total_tasks if self.total_tasks > 0 else len(self.results)
        self.lbl_kpi_total.configure(text=str(total))
        self.lbl_kpi_success.configure(text=str(self.exitos))
        self.lbl_kpi_error.configure(text=str(self.fallos))

        done = self.exitos + self.fallos
        if done > 0:
            rate = int(round((self.exitos / done) * 100))
            rate_color = (
                COLORS["success_text"] if rate >= 80
                else COLORS["warning_text"] if rate >= 50
                else COLORS["error_text"]
            )
            self.lbl_kpi_rate.configure(text=f"{rate}%", text_color=rate_color)
        else:
            self.lbl_kpi_rate.configure(text="—", text_color=COLORS["accent_text"])

        if self.lbl_kpi_rate_sub is not None:
            self.lbl_kpi_rate_sub.configure(text=f"{self.completed_tasks} / {total}")

        self._update_filter_styles()

        # Botón de cargar fallos
        if self.fallos > 0 and not self.is_running:
            self.btn_retry_failed.configure(
                state="normal",
                text=f"Cargar fallos ({self.fallos})",
                fg_color=COLORS["error_bg"],
                border_color=COLORS["error_border"],
            )
        else:
            self.btn_retry_failed.configure(
                state="disabled",
                text="Cargar fallos",
                fg_color=COLORS["bg_elevated"],
                border_color=COLORS["border"],
            )

        # Barra de progreso
        if total > 0:
            ratio = min(1.0, self.completed_tasks / total)
            self.progress_bar.set(ratio)
            self.lbl_progress_pct.configure(text=f"{int(round(ratio * 100))}%")
            if not self.is_running and self.completed_tasks >= total:
                if self.fallos == 0 and self.exitos > 0:
                    self.progress_bar.configure(progress_color=COLORS["success"])
                elif self.exitos == 0 and self.fallos > 0:
                    self.progress_bar.configure(progress_color=COLORS["error"])
                else:
                    self.progress_bar.configure(progress_color=COLORS["accent"])
            else:
                self.progress_bar.configure(progress_color=COLORS["accent"])
        else:
            self.progress_bar.set(0)
            self.lbl_progress_pct.configure(text="0%")
            self.progress_bar.configure(progress_color=COLORS["accent"])

    def _render_log_views(self):
        filtered = self.get_filtered_results()
        total = len(self.results)
        shown = len(filtered)

        # Texto de pie con estado de filtro
        filter_desc = {
            "all": "todos",
            "success": "éxitos",
            "error": "fallos",
        }[self.active_filter]
        if self.search_query.strip():
            self.lbl_progress_text.configure(
                text=f"Mostrando {shown} de {total} registros · Filtro: {filter_desc} + búsqueda"
            )
        elif self.active_filter != "all":
            self.lbl_progress_text.configure(
                text=f"Mostrando {shown} de {total} registros · Filtro: {filter_desc}"
            )
        else:
            self.lbl_progress_text.configure(text=f"Mostrando {shown} de {total} registros")

        # Estado vacío o sin coincidencias
        if total == 0:
            self.empty_state.place(relx=0.5, rely=0.47, anchor="center")
            self.lbl_empty_title.configure(text="Sin registros de ejecución")
            self.lbl_empty_sub.configure(
                text="Ingresa las credenciales y las IPs en el panel izquierdo para comenzar"
            )
            self.btn_reset_filter.pack_forget()
            self.detail_bar.grid_remove()
            self._clear_tree()
            self._clear_console()
            return

        if shown == 0:
            self.empty_state.place(relx=0.5, rely=0.47, anchor="center")
            if self.active_filter == "error":
                self.lbl_empty_title.configure(text="Sin fallos registrados")
                self.lbl_empty_sub.configure(text="Ningún equipo coincide con el filtro de fallos")
            elif self.active_filter == "success":
                self.lbl_empty_title.configure(text="Sin éxitos registrados")
                self.lbl_empty_sub.configure(text="Ningún equipo coincide con el filtro de éxitos")
            else:
                self.lbl_empty_title.configure(text="Sin coincidencias")
                self.lbl_empty_sub.configure(text="Prueba con otra IP o término de búsqueda")
            self.btn_reset_filter.pack(pady=(12, 0))
            self.detail_bar.grid_remove()
            self._clear_tree()
            self._clear_console()
            return

        self.empty_state.place_forget()

        if self.active_view == "summary":
            self._render_summary_table(filtered)
        else:
            self._render_console_log(filtered)

    def _clear_tree(self):
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)

    def _clear_console(self):
        self.text_log.configure(state="normal")
        self.text_log.delete("1.0", "end")
        self.text_log.configure(state="disabled")

    def _render_summary_table(self, items):
        self._cancel_row_copy_timers()
        self._clear_tree()
        valid_ids = []
        selected_set = set(self.selected_task_ids)

        for idx, item in enumerate(items):
            iid = str(item["id"])
            status = item["status"]
            tag = f"{status}_alt" if idx % 2 == 1 else status
            dur_str = f"{item['duration']:.1f}s" if item.get("duration") is not None else "—"
            msg = item["error"] if status == "error" and item.get("error") else item.get("summary", "")

            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    f"  {STATUS_DOTS.get(status, status)}",
                    f"  {item['ip']}",
                    item.get("timestamp", "—"),
                    f"{dur_str}  ",
                    f"  {msg}",
                    "Copiar IP",
                ),
                tags=(tag,),
            )
            if item["id"] in selected_set:
                valid_ids.append(iid)

        if valid_ids:
            self.tree.selection_set(valid_ids)
            self._update_detail_from_selection(valid_ids)
        else:
            self.detail_bar.grid_remove()

    def _render_console_log(self, items):
        self.text_log.configure(state="normal")
        self.text_log.delete("1.0", "end")
        tb = self.text_log._textbox

        for item in items:
            status = item["status"]
            ts = item.get("timestamp", "--:--:--")
            ip = item["ip"]

            badge_map = {
                "success": ("[ÉXITO] ", "ok"),
                "error": ("[FALLO] ", "err"),
                "running": ("[CURSO] ", "run"),
                "cancelled": ("[OMIT.] ", "warn"),
            }
            badge_txt, badge_tag = badge_map.get(status, ("[INFO]  ", "detail"))

            tb.insert("end", f"{ts}  ", "ts")
            tb.insert("end", badge_txt, badge_tag)
            tb.insert("end", f"{ip}", "ip")
            if item.get("duration") is not None:
                tb.insert("end", f"  ({item['duration']:.1f}s)", "ts")
            tb.insert("end", "\n")

            for level, step_ts, msg in item.get("details", []):
                tag = "err" if level == "error" else "ok" if level == "success" else "detail"
                tb.insert("end", f"   {step_ts}  ", "ts")
                tb.insert("end", f"{msg}\n", tag)

            tb.insert("end", "\n")

        if not self.is_running and self.completed_tasks > 0 and self.completed_tasks == self.total_tasks:
            tb.insert(
                "end",
                f"─── Proceso finalizado · Éxitos: {self.exitos} · Fallos: {self.fallos} ───\n",
                "sep",
            )

        self.text_log.configure(state="disabled")
        self.text_log.see("end")

    def _cancel_row_copy_timers(self):
        for job in self._row_copy_timers.values():
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._row_copy_timers.clear()

    def _show_copy_toast(self, message):
        self.lbl_copy_toast.configure(text=message)
        if self._toast_reset_job:
            try:
                self.after_cancel(self._toast_reset_job)
            except Exception:
                pass
        self._toast_reset_job = self.after(2200, lambda: self.lbl_copy_toast.configure(text=""))

    def _copy_text_to_clipboard(self, text, toast_msg=None):
        self.clipboard_clear()
        self.clipboard_append(text)
        if toast_msg:
            self._show_copy_toast(toast_msg)

    def _flash_row_copied(self, iid):
        if not self.tree.exists(iid):
            return
        self.tree.set(iid, "accion", "✓ Copiada")
        prev = self._row_copy_timers.pop(iid, None)
        if prev:
            try:
                self.after_cancel(prev)
            except Exception:
                pass

        def _restore():
            self._row_copy_timers.pop(iid, None)
            if self.tree.exists(iid):
                self.tree.set(iid, "accion", "Copiar IP")

        self._row_copy_timers[iid] = self.after(1500, _restore)

    def _get_selected_items(self):
        items = []
        for iid in self.tree.selection():
            try:
                item = self.results_by_id.get(int(iid))
            except ValueError:
                item = None
            if item:
                items.append(item)
        return items

    def _update_detail_from_selection(self, sel):
        if not sel:
            self.selected_task_id = None
            self.selected_task_ids = []
            self.detail_bar.grid_remove()
            return

        ids = []
        for iid in sel:
            try:
                ids.append(int(iid))
            except ValueError:
                pass
        self.selected_task_ids = ids
        self.selected_task_id = ids[0] if ids else None

        if len(ids) == 1:
            item = self.results_by_id.get(ids[0])
            if item:
                self._show_item_detail(item)
        elif len(ids) > 1:
            items = [self.results_by_id[i] for i in ids if i in self.results_by_id]
            self.lbl_detail_title.configure(
                text=f"{len(items)} equipos seleccionados",
                text_color=COLORS["accent_text"],
            )
            self.btn_copy_selected_ip.configure(text=f"Copiar IPs ({len(items)})", width=108)
            self.btn_copy_selected_ip._orig_label = f"Copiar IPs ({len(items)})"
            self.btn_copy_detail.pack_forget()
            preview = ", ".join(it["ip"] for it in items[:12])
            if len(items) > 12:
                preview += f" ... (+{len(items) - 12} más)"
            self._set_detail_text(
                f"IPs seleccionadas: {preview}\nPresiona Ctrl+C, clic derecho o 'Copiar IPs ({len(items)})' para copiarlas."
            )
            self.detail_bar.grid()

    def _on_tree_select(self, _event=None):
        self._update_detail_from_selection(self.tree.selection())

    def _on_tree_motion(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        if region == "cell" and col == "#6" and self.tree.identify_row(event.y):
            self.tree.configure(cursor="hand2")
        else:
            self.tree.configure(cursor="")

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if region == "cell" and col == "#6" and iid:
            try:
                item = self.results_by_id.get(int(iid))
            except ValueError:
                item = None
            if item:
                self.tree.selection_set(iid)
                self._update_detail_from_selection((iid,))
                self._copy_text_to_clipboard(item["ip"], f"IP {item['ip']} copiada")
                self._flash_row_copied(iid)
                self._flash_button(self.btn_copy_selected_ip, "✓ Copiada")
                return "break"

    def _on_tree_double_click(self, event=None):
        iid = self.tree.identify_row(event.y) if event is not None else None
        if not iid:
            sel = self.tree.selection()
            iid = sel[0] if sel else None
        if not iid:
            return
        try:
            item = self.results_by_id.get(int(iid))
        except ValueError:
            return
        if not item:
            return
        self._copy_text_to_clipboard(item["ip"], f"IP {item['ip']} copiada")
        self._flash_row_copied(iid)
        self._flash_button(self.btn_copy_selected_ip, "✓ Copiada")

    def _on_tree_ctrl_c(self, _event=None):
        self._copiar_ip_seleccionada()
        return "break"

    def _on_tree_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self._update_detail_from_selection((iid,))

        items = self._get_selected_items()
        if not items:
            return

        self.tree_menu.delete(0, "end")
        if len(items) == 1:
            item = items[0]
            self.tree_menu.add_command(
                label=f"Copiar IP ({item['ip']})",
                command=lambda it=item, row_id=iid: self._copiar_ip_individual(it, row_id),
            )
            self.tree_menu.add_command(
                label="Copiar resultado / error",
                command=lambda it=item: self._copy_text_to_clipboard(
                    it.get("error") or it.get("summary") or "",
                    f"Resultado de {it['ip']} copiado",
                ),
            )
            self.tree_menu.add_command(
                label="Copiar detalle completo",
                command=self._copiar_detalle_seleccionado,
            )
            self.tree_menu.add_separator()
            self.tree_menu.add_command(
                label=f"Cargar {item['ip']} en la lista",
                command=lambda ips=[item["ip"]]: self._cargar_ips_en_lista(ips),
                state="disabled" if self.is_running else "normal",
            )
        else:
            ips = [it["ip"] for it in items]
            self.tree_menu.add_command(
                label=f"Copiar IPs seleccionadas ({len(ips)})",
                command=self._copiar_ip_seleccionada,
            )
            self.tree_menu.add_separator()
            self.tree_menu.add_command(
                label=f"Cargar {len(ips)} IPs en la lista",
                command=lambda selected_ips=ips: self._cargar_ips_en_lista(selected_ips),
                state="disabled" if self.is_running else "normal",
            )

        try:
            self.tree_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.tree_menu.grab_release()

    def _copiar_ip_individual(self, item, iid=None):
        self._copy_text_to_clipboard(item["ip"], f"IP {item['ip']} copiada")
        if iid:
            self._flash_row_copied(iid)
        self._flash_button(self.btn_copy_selected_ip, "✓ Copiada")

    def _copiar_ip_seleccionada(self):
        items = self._get_selected_items()
        if not items and self.selected_task_id is not None:
            single = self.results_by_id.get(self.selected_task_id)
            if single:
                items = [single]
        if not items:
            return
        ips = [it["ip"] for it in items]
        if len(ips) == 1:
            self._copy_text_to_clipboard(ips[0], f"IP {ips[0]} copiada")
            self._flash_row_copied(str(items[0]["id"]))
            self._flash_button(self.btn_copy_selected_ip, "✓ Copiada")
        else:
            self._copy_text_to_clipboard("\n".join(ips), f"{len(ips)} IPs copiadas")
            for it in items:
                self._flash_row_copied(str(it["id"]))
            self._flash_button(self.btn_copy_selected_ip, f"✓ {len(ips)} copiadas")

    def _cargar_ips_en_lista(self, ips):
        if self.is_running or not ips:
            return
        self.text_ips.delete("1.0", "end")
        self.text_ips.insert("1.0", "\n".join(ips))
        self._on_ips_changed()
        label = f"Se cargó la IP {ips[0]} en la lista." if len(ips) == 1 else f"Se cargaron {len(ips)} IPs en la lista."
        self._show_alert(label, tone="info")

    def _show_item_detail(self, item):
        if not item:
            self.detail_bar.grid_remove()
            return
        status_label = STATUS_LABELS.get(item["status"], item["status"])
        dur = f" · {item['duration']:.2f}s" if item.get("duration") is not None else ""
        self.lbl_detail_title.configure(
            text=f"{item['ip']}  —  {status_label}{dur}",
            text_color=(
                COLORS["success_text"] if item["status"] == "success"
                else COLORS["error_text"] if item["status"] == "error"
                else COLORS["warning_text"]
            ),
        )
        self.btn_copy_selected_ip.configure(text="Copiar IP", width=82)
        self.btn_copy_selected_ip._orig_label = "Copiar IP"
        if not self.btn_copy_detail.winfo_ismapped():
            self.btn_copy_detail.pack(side="left")
        lines = [f"[{step_ts}] {msg}" for _lvl, step_ts, msg in item.get("details", [])]
        if not lines:
            lines = [item.get("error") or item.get("summary") or "Sin detalles adicionales."]
        self._set_detail_text("\n".join(lines))
        self.detail_bar.grid()

    def _set_detail_text(self, text):
        self.text_detail.configure(state="normal")
        self.text_detail.delete("1.0", "end")
        self.text_detail.insert("1.0", text)
        self.text_detail.configure(state="disabled")

    # ---------------- ACCIONES SOBRE RESULTADOS ----------------

    def _flash_button(self, btn, temp_text):
        original = getattr(btn, "_orig_label", btn.cget("text"))
        btn._orig_label = original
        btn.configure(text=temp_text)
        if getattr(btn, "_reset_job", None):
            try:
                self.after_cancel(btn._reset_job)
            except Exception:
                pass
        btn._reset_job = self.after(
            1800,
            lambda b=btn: b.configure(text=getattr(b, "_orig_label", original)),
        )

    def _copiar_ips_filtradas(self):
        filtered = self.get_filtered_results()
        if not filtered:
            self._flash_button(self.btn_copy_ips, "Sin IPs")
            return
        ips_text = "\n".join(item["ip"] for item in filtered)
        self._copy_text_to_clipboard(ips_text, f"{len(filtered)} IPs copiadas")
        self._flash_button(self.btn_copy_ips, f"Copiadas ({len(filtered)})")

    def _copiar_detalle_seleccionado(self):
        if self.selected_task_id is None:
            return
        item = self.results_by_id.get(self.selected_task_id)
        if not item:
            return
        lines = [f"Equipo: {item['ip']} ({STATUS_LABELS.get(item['status'], item['status'])})"]
        for _lvl, step_ts, msg in item.get("details", []):
            lines.append(f"[{step_ts}] {msg}")
        self._copy_text_to_clipboard("\n".join(lines), f"Detalle de {item['ip']} copiado")
        self._flash_button(self.btn_copy_detail, "Copiado")

    def _cargar_fallos_en_lista(self):
        if self.is_running:
            return
        failed_ips = [item["ip"] for item in self.results if item["status"] == "error"]
        if not failed_ips:
            return
        self.text_ips.delete("1.0", "end")
        self.text_ips.insert("1.0", "\n".join(failed_ips))
        self._on_ips_changed()
        self._show_alert(
            f"Se cargaron {len(failed_ips)} IP(s) fallidas en la lista para reintentar.",
            tone="info",
        )

    def _exportar_resultados(self):
        filtered = self.get_filtered_results()
        if not filtered:
            self._show_alert("No hay resultados visibles para exportar.")
            return
        default_suffix = {
            "all": "todos",
            "success": "exitos",
            "error": "fallos",
        }[self.active_filter]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = filedialog.asksaveasfilename(
            title="Exportar log de ejecución",
            defaultextension=".csv",
            initialfile=f"autonet_log_{default_suffix}_{stamp}.csv",
            filetypes=[("CSV (Excel)", "*.csv"), ("Archivo de texto", "*.txt")],
        )
        if not path:
            return
        try:
            if path.lower().endswith(".txt"):
                with open(path, "w", encoding="utf-8") as f:
                    for item in filtered:
                        st = STATUS_LABELS.get(item["status"], item["status"]).upper()
                        dur = f"{item['duration']:.2f}s" if item.get("duration") is not None else "-"
                        f.write(f"[{item['timestamp']}] [{st}] {item['ip']} ({dur})\n")
                        for _lvl, step_ts, msg in item.get("details", []):
                            f.write(f"    {step_ts}  {msg}\n")
                        f.write("\n")
            else:
                with open(path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(["Estado", "IP", "Hora", "Duracion_s", "Resumen", "Error"])
                    for item in filtered:
                        writer.writerow([
                            STATUS_LABELS.get(item["status"], item["status"]),
                            item["ip"],
                            item.get("timestamp", ""),
                            f"{item['duration']:.2f}" if item.get("duration") is not None else "",
                            item.get("summary", ""),
                            item.get("error") or "",
                        ])
            self._flash_button(self.btn_export, "Exportado")
        except Exception as exc:
            self._show_alert(f"Error al exportar el archivo: {exc}")

    def _limpiar_log(self):
        if self.is_running:
            return
        self.results.clear()
        self.results_by_id.clear()
        self.total_tasks = 0
        self.completed_tasks = 0
        self.exitos = 0
        self.fallos = 0
        self.cancelados = 0
        self.selected_task_id = None
        self.selected_task_ids = []
        self.active_filter = "all"
        self.focus_set()
        self.entry_search.delete(0, "end")
        if hasattr(self.entry_search, "_activate_placeholder"):
            self.entry_search._activate_placeholder()
        self.search_query = ""
        self.btn_clear_search.grid_remove()
        self.lbl_run_meta.configure(text="Sin ejecuciones activas")
        self._set_header_status("Listo", COLORS["text_muted"], COLORS["text_secondary"])
        self._update_kpis()
        self._render_log_views()

    # ---------------- EJECUCIÓN CONCURRENTE SSH ----------------

    def _procesar_router(self, task_id, ip, usuario, password, simple_cmds, ruta_archivo):
        start_ts = datetime.now().strftime("%H:%M:%S")
        t0 = time.perf_counter()

        if self.cancel_event.is_set():
            self.event_queue.put({
                "type": "done",
                "id": task_id,
                "ip": ip,
                "timestamp": start_ts,
                "status": "cancelled",
                "duration": 0.0,
                "summary": "Omitido por cancelación",
                "error": None,
                "details": [("warn", start_ts, "Ejecución cancelada antes de conectar")],
            })
            return

        self.event_queue.put({
            "type": "start",
            "id": task_id,
            "ip": ip,
            "timestamp": start_ts,
        })

        details = [("info", start_ts, f"Conectando por SSH a {ip}...")]
        ssh = None

        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            ssh.connect(
                ip,
                username=usuario,
                password=password,
                look_for_keys=False,
                timeout=SSH_TIMEOUT,
            )

            applied_parts = []

            if ruta_archivo:
                nombre_remoto = os.path.basename(ruta_archivo)
                sftp = ssh.open_sftp()
                try:
                    sftp.put(ruta_archivo, nombre_remoto)
                finally:
                    sftp.close()

                ssh.exec_command(f"/import file={nombre_remoto}")
                step_ts = datetime.now().strftime("%H:%M:%S")
                details.append(("info", step_ts, f"Archivo {nombre_remoto} subido e importado"))
                applied_parts.append(f"{nombre_remoto} aplicado")

            executed_cmds = 0
            for cmd in simple_cmds:
                cmd = cmd.strip()
                if not cmd or cmd.startswith("#"):
                    continue
                ssh.exec_command(cmd)
                executed_cmds += 1
                time.sleep(0.3)

            if executed_cmds > 0:
                step_ts = datetime.now().strftime("%H:%M:%S")
                lbl_cmd = "1 comando ejecutado" if executed_cmds == 1 else f"{executed_cmds} comandos ejecutados"
                details.append(("info", step_ts, lbl_cmd))
                applied_parts.append(lbl_cmd)

            elapsed = time.perf_counter() - t0
            end_ts = datetime.now().strftime("%H:%M:%S")
            summary = " · ".join(applied_parts) if applied_parts else "Conexión verificada · Proceso completado"
            details.append(("success", end_ts, "Proceso completado correctamente"))

            self.event_queue.put({
                "type": "done",
                "id": task_id,
                "ip": ip,
                "timestamp": end_ts,
                "status": "success",
                "duration": elapsed,
                "summary": summary,
                "error": None,
                "details": details,
            })

        except Exception as exc:
            elapsed = time.perf_counter() - t0
            end_ts = datetime.now().strftime("%H:%M:%S")
            err_msg = str(exc).strip() or exc.__class__.__name__
            details.append(("error", end_ts, f"Error: {err_msg}"))

            self.event_queue.put({
                "type": "done",
                "id": task_id,
                "ip": ip,
                "timestamp": end_ts,
                "status": "error",
                "duration": elapsed,
                "summary": f"Error: {err_msg}",
                "error": err_msg,
                "details": details,
            })

        finally:
            if ssh is not None:
                try:
                    ssh.close()
                except Exception:
                    pass

    def aplicar_config(self):
        if self.is_running:
            return

        ips = parse_ip_lines(self.text_ips.get("1.0", "end"))
        usuario = self.entry_user.get().strip()
        password = self.entry_pass.get().strip()
        simple_cmds = [
            line.strip()
            for line in self.text_simple.get("1.0", "end").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

        missing = []
        if not usuario:
            missing.append("usuario")
        if not password:
            missing.append("contraseña")
        if not ips:
            missing.append("al menos una IP")

        if missing:
            self._show_alert("Falta completar: " + ", ".join(missing) + ".")
            return

        self._hide_alert()

        try:
            max_workers = max(1, int(self.threads_var.get()))
        except ValueError:
            max_workers = MAX_HILOS_DEFAULT

        # Reiniciar estado
        self.is_running = True
        self.cancel_event.clear()
        self.run_started_at = time.perf_counter()
        self.results.clear()
        self.results_by_id.clear()
        self.selected_task_id = None
        self.selected_task_ids = []

        self.total_tasks = len(ips)
        self.completed_tasks = 0
        self.exitos = 0
        self.fallos = 0
        self.cancelados = 0

        self._set_running_ui_state(True)
        self._set_header_status(
            f"Ejecutando 0/{self.total_tasks}",
            COLORS["warning"],
            COLORS["warning_text"],
        )
        self.lbl_run_meta.configure(
            text=f"Desplegando en {self.total_tasks} equipos ({max_workers} hilos simultáneos)..."
        )
        self._update_kpis()
        self._render_log_views()

        ruta_actual = self.ruta_archivo

        def ejecutar():
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(
                        self._procesar_router,
                        idx,
                        ip,
                        usuario,
                        password,
                        simple_cmds,
                        ruta_actual,
                    )
                    for idx, ip in enumerate(ips, start=1)
                ]
                for future in futures:
                    try:
                        future.result()
                    except Exception:
                        pass

            self.event_queue.put({"type": "finished"})

        threading.Thread(target=ejecutar, daemon=True).start()

    def _solicitar_cancelacion(self):
        if not self.is_running:
            return
        self.cancel_event.set()
        self.btn_cancel.configure(state="disabled", text="Deteniendo...")
        self.lbl_run_meta.configure(text="Cancelando equipos pendientes...")

    def _set_running_ui_state(self, running):
        state = "disabled" if running else "normal"
        self.btn_apply.configure(
            state=state,
            text="Ejecutando..." if running else "Aplicar configuración",
        )
        self.btn_file.configure(state=state)
        self.btn_clear_file.configure(state=state)
        self.btn_load_ips.configure(state=state)
        self.btn_clear_ips.configure(state=state)
        self.btn_clear_log.configure(state=state)
        self.opt_threads.configure(state=state)

        if running:
            self.btn_cancel.configure(state="normal", text="Detener")
            self.btn_cancel.grid(row=0, column=1, padx=(8, 0))
        else:
            self.btn_cancel.grid_remove()

    # ---------------- PROCESAMIENTO DE EVENTOS EN HILO UI ----------------

    def _poll_events(self):
        dirty = False
        while True:
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_event(event)
            dirty = True

        if dirty:
            self._update_kpis()
            self._render_log_views()

        self.after(100, self._poll_events)

    def _handle_event(self, event):
        ev_type = event.get("type")

        if ev_type == "start":
            task_id = event["id"]
            record = {
                "id": task_id,
                "ip": event["ip"],
                "status": "running",
                "timestamp": event["timestamp"],
                "duration": None,
                "summary": "Conectando por SSH...",
                "error": None,
                "details": [("info", event["timestamp"], f"Conectando por SSH a {event['ip']}...")],
            }
            self.results.append(record)
            self.results_by_id[task_id] = record

        elif ev_type == "done":
            task_id = event["id"]
            record = self.results_by_id.get(task_id)
            if record is None:
                record = {"id": task_id, "ip": event["ip"]}
                self.results.append(record)
                self.results_by_id[task_id] = record

            record.update({
                "status": event["status"],
                "timestamp": event["timestamp"],
                "duration": event["duration"],
                "summary": event["summary"],
                "error": event["error"],
                "details": event["details"],
            })

            self.completed_tasks += 1
            if event["status"] == "success":
                self.exitos += 1
            elif event["status"] == "error":
                self.fallos += 1
            elif event["status"] == "cancelled":
                self.cancelados += 1

            if self.is_running:
                self._set_header_status(
                    f"Ejecutando {self.completed_tasks}/{self.total_tasks}",
                    COLORS["warning"],
                    COLORS["warning_text"],
                )

        elif ev_type == "finished":
            self.is_running = False
            self._set_running_ui_state(False)
            elapsed = time.perf_counter() - self.run_started_at if self.run_started_at else 0.0

            if self.cancel_event.is_set():
                self._set_header_status("Detenido", COLORS["warning"], COLORS["warning_text"])
                self.lbl_run_meta.configure(
                    text=f"Proceso detenido en {elapsed:.1f}s · {self.exitos} éxitos, {self.fallos} fallos, {self.cancelados} omitidos"
                )
            elif self.fallos == 0 and self.exitos > 0:
                self._set_header_status("Completado", COLORS["success"], COLORS["success_text"])
                self.lbl_run_meta.configure(
                    text=f"Finalizado en {elapsed:.1f}s · Todos los equipos ({self.exitos}) completados con éxito"
                )
            elif self.exitos == 0 and self.fallos > 0:
                self._set_header_status("Con errores", COLORS["error"], COLORS["error_text"])
                self.lbl_run_meta.configure(
                    text=f"Finalizado en {elapsed:.1f}s · Fallaron los {self.fallos} equipos"
                )
            else:
                self._set_header_status("Completado", COLORS["accent_text"], COLORS["text_primary"])
                self.lbl_run_meta.configure(
                    text=f"Finalizado en {elapsed:.1f}s · {self.exitos} éxitos y {self.fallos} fallos"
                )


if __name__ == "__main__":
    app = AutoNetApp()
    app.mainloop()
