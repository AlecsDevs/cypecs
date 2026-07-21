"""CyPecs v3 — AI PC Advisor | Simple 2-column layout"""
import threading
import json
import platform
import subprocess
import webbrowser
import urllib.parse
import re
import tkinter as tk

import psutil
import requests
import customtkinter as ctk
from customtkinter import CTkFont as Font

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")

# ── Colours ──────────────────────────────────────────────────────────────────
BG      = "#090d1a"
CARD    = "#0f1629"
CARD2   = "#151e33"
BORDER  = "#1e2d4a"
CYAN    = "#00d4ff"
PURPLE  = "#9b59ff"
GREEN   = "#00e676"
AMBER   = "#ffab00"
RED     = "#ff3d57"
TEXT    = "#e2e8f0"
SUBTEXT = "#64748b"
HEADER  = "#0a1020"

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL      = "llama3.2:latest"
LAZADA_PH  = "https://www.lazada.com.ph/catalog/?q="
FB_MARKET  = "https://www.facebook.com/marketplace/search/?query="

# ── Hardware detection ────────────────────────────────────────────────────────

def _wmic(*args) -> list:
    try:
        r = subprocess.run(["wmic"] + list(args),
                           capture_output=True, text=True, timeout=6)
        return [l.strip() for l in r.stdout.splitlines()
                if l.strip()][1:]          # skip header row
    except Exception:
        return []


def detect_specs() -> dict:
    s = {}
    s["os"] = f"{platform.system()} {platform.release()}"

    names = _wmic("cpu", "get", "name")
    s["cpu"] = names[0] if names else platform.processor()
    s["cpu_phys"] = psutil.cpu_count(logical=False) or 1
    s["cpu_logi"] = psutil.cpu_count(logical=True) or 1
    freq = psutil.cpu_freq()
    s["cpu_freq_max"] = f"{freq.max:.0f} MHz" if freq else "N/A"

    ram = psutil.virtual_memory()
    s["ram_gb"]  = ram.total / (1024 ** 3)
    s["ram_pct"] = ram.percent

    speeds = _wmic("memorychip", "get", "Speed")
    s["ram_speed"] = (speeds[0] + " MHz") if speeds else "Unknown"
    tm = _wmic("memorychip", "get", "MemoryType")
    type_map = {"21": "DDR2", "22": "DDR2", "24": "DDR3", "26": "DDR4", "34": "DDR5"}
    s["ram_type"] = type_map.get(tm[0], "DDR?") if tm else "Unknown"

    gpus = _wmic("path", "win32_VideoController", "get", "name")
    s["gpu"] = gpus[0] if gpus else "Unknown"   # primary GPU only

    drives = []
    for p in psutil.disk_partitions():
        try:
            u = psutil.disk_usage(p.mountpoint)
            drives.append({"dev": p.device,
                           "total": u.total / (1024 ** 3),
                           "free":  u.free  / (1024 ** 3),
                           "pct":   u.percent})
        except Exception:
            pass
    s["drives"] = drives
    return s


def get_live() -> dict:
    cpu_pct = psutil.cpu_percent(interval=0.4)
    ram     = psutil.virtual_memory()
    freq    = psutil.cpu_freq()
    temp    = _get_temp()
    return {
        "cpu_pct":   cpu_pct,
        "ram_pct":   ram.percent,
        "ram_avail": ram.available / (1024 ** 3),
        "freq_cur":  f"{freq.current:.0f}" if freq else "—",
        "temp":      temp,
    }


def _get_temp() -> float | None:
    """Returns CPU temp in °C or None if unavailable."""
    try:
        r = subprocess.run(
            ["wmic", "/namespace:\\\\root\\wmi", "PATH",
             "MSAcpi_ThermalZoneTemperature", "GET", "CurrentTemperature"],
            capture_output=True, text=True, timeout=4)
        lines = [l.strip() for l in r.stdout.splitlines()
                 if l.strip() and not l.strip().startswith("Current")]
        if lines:
            return round((int(lines[0]) / 10) - 273.15, 1)
    except Exception:
        pass
    return None


def check_drivers() -> list:
    """Returns list of driver issue strings (empty = all OK)."""
    issues = []
    try:
        r = subprocess.run(
            ["wmic", "path", "win32_VideoController",
             "get", "name,status"],
            capture_output=True, text=True, timeout=6)
        if "Microsoft Basic Display Adapter" in r.stdout:
            issues.append("⚠  GPU driver not installed (using Basic Display)")
        lines = [l for l in r.stdout.splitlines() if "Error" in l or "Degraded" in l]
        if lines:
            issues.append("⚠  GPU driver status: Error / Degraded")
    except Exception:
        pass

    try:
        r = subprocess.run(
            ["wmic", "path", "win32_pnpentity",
             "where", "ConfigManagerErrorCode!=0",
             "get", "name"],
            capture_output=True, text=True, timeout=8)
        bad = [l.strip() for l in r.stdout.splitlines()
               if l.strip() and "Name" not in l]
        for name in bad[:4]:
            issues.append(f"⚠  Device error: {name}")
    except Exception:
        pass

    return issues


def specs_short(s: dict) -> str:
    lines = [
        f"OS:     {s.get('os', '—')}",
        f"CPU:    {s.get('cpu', '—')}",
        f"Cores:  {s.get('cpu_phys', '?')}P / {s.get('cpu_logi', '?')}L  |  Max {s.get('cpu_freq_max', '—')}",
        f"RAM:    {s.get('ram_gb', 0):.1f} GB  {s.get('ram_type', '?')} @ {s.get('ram_speed', '?')}",
        f"GPU:    {s.get('gpu', '—')}",
    ]
    for d in s.get("drives", []):
        lines.append(
            f"Drive:  {d['dev']} {d['total']:.0f} GB  ({d['free']:.0f} GB free)"
        )
    return "\n".join(lines)


# ── Specific product link extraction from AI response ─────────────────────────

# Patterns: (display label, regex to find in AI text, search query template)
PRODUCT_PATTERNS = [
    ("RTX 4090",  r"\bRTX\s*4090\b",          "NVIDIA RTX 4090"),
    ("RTX 4080",  r"\bRTX\s*4080\b",          "NVIDIA RTX 4080"),
    ("RTX 4070",  r"\bRTX\s*4070\b",          "NVIDIA RTX 4070 Ti"),
    ("RTX 4060",  r"\bRTX\s*4060\b",          "NVIDIA RTX 4060"),
    ("RTX 3090",  r"\bRTX\s*3090\b",          "NVIDIA RTX 3090"),
    ("RTX 3080",  r"\bRTX\s*3080\b",          "NVIDIA RTX 3080"),
    ("RTX 3070",  r"\bRTX\s*3070\b",          "NVIDIA RTX 3070"),
    ("RTX 3060",  r"\bRTX\s*3060\b",          "NVIDIA RTX 3060"),
    ("RTX 3050",  r"\bRTX\s*3050\b",          "NVIDIA RTX 3050"),
    ("GTX 1660",  r"\bGTX\s*1660\b",          "GTX 1660 Super"),
    ("GTX 1650",  r"\bGTX\s*1650\b",          "GTX 1650"),
    ("RX 7900 XT",r"\bRX\s*7900\b",           "AMD RX 7900 XT"),
    ("RX 7800 XT",r"\bRX\s*7800\b",           "AMD RX 7800 XT"),
    ("RX 7700 XT",r"\bRX\s*7700\b",           "AMD RX 7700 XT"),
    ("RX 7600",   r"\bRX\s*7600\b",           "AMD RX 7600"),
    ("RX 6800 XT",r"\bRX\s*6800\b",           "AMD RX 6800 XT"),
    ("RX 6700 XT",r"\bRX\s*6700\b",           "AMD RX 6700 XT"),
    ("RX 6600 XT",r"\bRX\s*6600\b",           "AMD RX 6600 XT"),
    ("RX 6500 XT",r"\bRX\s*6500\b",           "AMD RX 6500 XT"),
    ("RX 580",    r"\bRX\s*580\b",            "AMD RX 580 8GB"),
    ("Ryzen 9 7950X", r"\bRyzen\s*9\s*79\d\d\b","AMD Ryzen 9 7950X"),
    ("Ryzen 9 7900X", r"\bRyzen\s*9\s*790\d\b","AMD Ryzen 9 7900X"),
    ("Ryzen 7 7700X", r"\bRyzen\s*7\s*7700\b","AMD Ryzen 7 7700X"),
    ("Ryzen 5 7600X", r"\bRyzen\s*5\s*7600\b","AMD Ryzen 5 7600X"),
    ("Ryzen 9 5900X", r"\bRyzen\s*9\s*5900\b","AMD Ryzen 9 5900X"),
    ("Ryzen 7 5800X", r"\bRyzen\s*7\s*5800\b","AMD Ryzen 7 5800X"),
    ("Ryzen 5 5600X", r"\bRyzen\s*5\s*5600\b","AMD Ryzen 5 5600X"),
    ("Ryzen 5 5500",  r"\bRyzen\s*5\s*5500\b","AMD Ryzen 5 5500"),
    ("Ryzen 3 5300G", r"\bRyzen\s*3\s*5300\b","AMD Ryzen 3 5300G"),
    ("Core i9-13900K",r"\bi9[-\s]*13900\b",   "Intel Core i9-13900K"),
    ("Core i7-13700K",r"\bi7[-\s]*13700\b",   "Intel Core i7-13700K"),
    ("Core i5-13600K",r"\bi5[-\s]*13600\b",   "Intel Core i5-13600K"),
    ("Core i5-12400", r"\bi5[-\s]*12400\b",   "Intel Core i5-12400"),
    ("Core i3-12100", r"\bi3[-\s]*12100\b",   "Intel Core i3-12100"),
    ("DDR5 32GB",  r"\bDDR5\b.*?\b32\s*GB\b|\b32\s*GB\b.*?\bDDR5\b",
                                               "DDR5 32GB RAM Philippines"),
    ("DDR4 16GB",  r"\bDDR4\b.*?\b16\s*GB\b|\b16\s*GB\b.*?\bDDR4\b",
                                               "DDR4 16GB RAM Philippines"),
    ("DDR4 8GB",   r"\bDDR4\b.*?\b8\s*GB\b|\b8\s*GB\b.*?\bDDR4\b",
                                               "DDR4 8GB RAM Philippines"),
    ("NVMe SSD 1TB",r"\b1\s*TB\b.*?\bNVMe\b|\bNVMe\b.*?\b1\s*TB\b",
                                               "NVMe SSD 1TB Philippines"),
    ("SSD 500GB",  r"\b500\s*GB\b.*?\bSSD\b|\bSSD\b.*?\b500\s*GB\b",
                                               "SSD 500GB Philippines"),
    ("650W PSU",   r"\b650\s*W\b|\b650\s*Watt\b",
                                               "PSU 650W Philippines"),
    ("750W PSU",   r"\b750\s*W\b|\b750\s*Watt\b",
                                               "PSU 750W Philippines"),
]


def extract_products(text: str) -> list:
    """Returns list of (label, lazada_url, fb_url) for products found in text."""
    found = []
    seen  = set()
    for label, pattern, query in PRODUCT_PATTERNS:
        if label not in seen and re.search(pattern, text, re.IGNORECASE):
            laz = LAZADA_PH + urllib.parse.quote(f"{query} Philippines")
            fb  = FB_MARKET  + urllib.parse.quote(f"{query} Philippines")
            found.append((label, laz, fb))
            seen.add(label)
    return found


def extract_products_dynamic(text: str) -> list:
    """Pull exact product names from lines that have a ₱ price.
    e.g. '* Corsair Vengeance LPX 16GB DDR4 3200MHz - ₱2,300' → 'Corsair Vengeance LPX 16GB DDR4 3200MHz'
    """
    found = []
    seen  = set()
    # Match bullet/numbered lines: [*•-] product name - ₱price
    pattern = r"[*•\-]\s+([^₱\n*•]{6,70}?)\s*[-–—]\s*₱[\d,]+"
    for m in re.finditer(pattern, text):
        raw = m.group(1).strip()
        # Strip parenthetical notes like "(2x8GB)" but keep the main product name
        cleaned = re.sub(r"\s*\([^)]{0,30}\)", "", raw).strip().rstrip("-–— ")
        if len(cleaned) > 5 and cleaned not in seen:
            seen.add(cleaned)
            laz = LAZADA_PH + urllib.parse.quote(f"{cleaned} Philippines")
            fb  = FB_MARKET  + urllib.parse.quote(f"{cleaned} Philippines")
            found.append((cleaned, laz, fb))
    return found


def suggest_from_specs(s: dict) -> list:
    """Generate specific upgrade suggestions based on detected specs."""
    items = []
    gpu = s.get("gpu", "").lower()
    cpu = s.get("cpu", "").lower()
    ram = s.get("ram_gb", 0)
    ram_type = s.get("ram_type", "DDR4")

    # GPU suggestions
    if any(x in gpu for x in ["rx 580", "rx 470", "rx 480", "rx 570"]):
        items.append(("RX 6600 XT (GPU Upgrade)",
                      "AMD RX 6600 XT Philippines", "RX 6600 XT Philippines"))
    elif any(x in gpu for x in ["rx 5500", "rx 5600", "gtx 1060", "gtx 1650"]):
        items.append(("RX 6700 XT (GPU Upgrade)",
                      "AMD RX 6700 XT Philippines", "RX 6700 XT Philippines"))
    elif any(x in gpu for x in ["gtx 1660", "rx 5700"]):
        items.append(("RTX 3060 (GPU Upgrade)",
                      "NVIDIA RTX 3060 Philippines", "RTX 3060 Philippines"))
    elif any(x in gpu for x in ["gtx 750", "gtx 950", "gtx 960", "rx 460", "rx 550"]):
        items.append(("RX 6500 XT (Budget GPU Upgrade)",
                      "AMD RX 6500 XT Philippines", "RX 6500 XT Philippines"))
    elif any(x in gpu for x in ["intel", "uhd", "iris"]):
        items.append(("RX 6400 (Add Dedicated GPU)",
                      "AMD RX 6400 Philippines", "AMD RX 6400 Philippines"))

    # CPU suggestions
    if "ryzen 3" in cpu or "i3" in cpu:
        items.append(("Ryzen 5 5600 (CPU Upgrade)",
                      "AMD Ryzen 5 5600 Philippines", "Ryzen 5 5600 Philippines"))
    elif "ryzen 5 3" in cpu or "i5-10" in cpu or "i5-9" in cpu:
        items.append(("Ryzen 5 5600X (CPU Upgrade)",
                      "AMD Ryzen 5 5600X Philippines", "Ryzen 5 5600X Philippines"))

    # RAM suggestions
    if ram < 8.5:
        items.append((f"{ram_type} 8GB Stick (RAM Upgrade)",
                      f"{ram_type} 8GB 3200MHz Philippines",
                      f"{ram_type} 8GB Philippines"))
    elif ram < 16.5:
        items.append((f"{ram_type} 16GB Kit (RAM Upgrade)",
                      f"{ram_type} 16GB 3200MHz Philippines",
                      f"{ram_type} 16GB Philippines"))

    return items


# ── Mini progress bar widget ──────────────────────────────────────────────────

class MiniBar(ctk.CTkFrame):
    def __init__(self, parent, label: str, **kw):
        super().__init__(parent, fg_color="transparent", **kw)
        self.grid_columnconfigure(1, weight=1)

        self._lbl = ctk.CTkLabel(self, text=label, font=Font(size=11),
                                  text_color=SUBTEXT, width=44, anchor="w")
        self._lbl.grid(row=0, column=0, padx=(0, 6))

        self._bar = ctk.CTkProgressBar(self, height=7, corner_radius=4,
                                        progress_color=GREEN)
        self._bar.grid(row=0, column=1, sticky="ew")
        self._bar.set(0)

        self._val = ctk.CTkLabel(self, text="—", font=Font(size=11),
                                  text_color=TEXT, width=54, anchor="e")
        self._val.grid(row=0, column=2, padx=(6, 0))

    def update(self, pct: float, label_val: str, warn=70, crit=88):
        color = RED if pct >= crit else AMBER if pct >= warn else GREEN
        self._bar.configure(progress_color=color)
        self._bar.set(min(pct / 100, 1.0))
        self._val.configure(text=label_val, text_color=color)


# ── Main window ───────────────────────────────────────────────────────────────

class CyPecsApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("CyPecs — AI PC Advisor")
        self.geometry("1180x740")
        self.minsize(900, 580)
        self.configure(fg_color=BG)

        self.pc_specs: dict    = {}
        self.chat_history: list = []
        self.is_busy            = False
        self.budget: str        = ""      # stores user's chosen budget
        self._live              = True

        self._build_ui()
        self._load_all()
        self.after(1000, self._live_loop)
        self.protocol("WM_DELETE_WINDOW", self._close)

    # ── Build UI ─────────────────────────────────────────────────────────────

    def _build_ui(self):
        # Header
        hdr = ctk.CTkFrame(self, height=48, corner_radius=0, fg_color=HEADER)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        ctk.CTkLabel(hdr, text="⚡ CyPecs",
                     font=Font(size=18, weight="bold"),
                     text_color=CYAN).pack(side="left", padx=14, pady=10)
        ctk.CTkLabel(hdr, text="AI PC Advisor · Philippines",
                     font=Font(size=12),
                     text_color=SUBTEXT).pack(side="left")

        self._status_lbl = ctk.CTkLabel(hdr, text="Starting…",
                                         font=Font(size=11),
                                         text_color=SUBTEXT)
        self._status_lbl.pack(side="right", padx=14)

        self._ollama_lbl = ctk.CTkLabel(hdr, text="● Ollama",
                                         font=Font(size=11),
                                         text_color=SUBTEXT)
        self._ollama_lbl.pack(side="right", padx=(0, 4))

        # Body: left chat | right info
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=8, pady=8)
        body.grid_columnconfigure(0, weight=55)
        body.grid_columnconfigure(1, weight=45)
        body.grid_rowconfigure(0, weight=1)

        self._build_chat_col(body)
        self._build_info_col(body)

    # ── Left: Chat ───────────────────────────────────────────────────────────

    def _build_chat_col(self, parent):
        col = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=12,
                            border_width=1, border_color=BORDER)
        col.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        col.grid_rowconfigure(1, weight=1)
        col.grid_columnconfigure(0, weight=1)

        # Quick action strip
        qs = ctk.CTkFrame(col, fg_color=CARD2, corner_radius=0, height=44)
        qs.grid(row=0, column=0, sticky="ew")
        qs.pack_propagate(False)

        for txt, cmd, color in [
            ("⚡ Best Upgrade",   self._q_upgrade,    CYAN),
            ("🌡 Overheating?",   self._q_overheat,   AMBER),
            ("🔧 Driver Check",   self._q_drivers,    PURPLE),
            ("📊 Performance",    self._q_performance, GREEN),
            ("🗑 Clear",          self._clear_chat,   RED),
        ]:
            ctk.CTkButton(qs, text=txt, command=cmd, height=30,
                          fg_color="transparent", hover_color=BORDER,
                          text_color=color, border_width=1, border_color=color,
                          font=Font(size=11), corner_radius=6
                          ).pack(side="left", padx=(6, 0), pady=7)

        # Chat display — tk.Text so user/AI messages can have different colours
        chat_wrap = ctk.CTkFrame(col, fg_color=CARD2, corner_radius=8)
        chat_wrap.grid(row=1, column=0, sticky="nsew", padx=10, pady=(8, 0))
        chat_wrap.grid_rowconfigure(0, weight=1)
        chat_wrap.grid_columnconfigure(0, weight=1)

        self._chat_box = tk.Text(
            chat_wrap,
            font=("Segoe UI", 13),
            bg="#151e33",           # CARD2
            fg="#e2e8f0",           # TEXT
            insertbackground="#e2e8f0",
            selectbackground="#1e2d4a",
            wrap="word",
            bd=0, padx=12, pady=10,
            spacing1=2, spacing3=4,
            state="disabled",
            cursor="arrow",
            relief="flat",
        )
        self._chat_box.grid(row=0, column=0, sticky="nsew")

        _sb = ctk.CTkScrollbar(chat_wrap, command=self._chat_box.yview)
        _sb.grid(row=0, column=1, sticky="ns")
        self._chat_box.configure(yscrollcommand=_sb.set)

        # Colour tags: "you" = cyan bubble, "ai" = purple label + plain text
        self._chat_box.tag_configure(
            "you_hdr", foreground="#00d4ff",
            font=("Segoe UI", 12, "bold"), spacing1=14, lmargin1=10)
        self._chat_box.tag_configure(
            "you_body", foreground="#b8e8ff", background="#071a2e",
            lmargin1=14, lmargin2=14, rmargin=14, spacing3=12)
        self._chat_box.tag_configure(
            "ai_hdr", foreground="#9b59ff",
            font=("Segoe UI", 12, "bold"), spacing1=14, lmargin1=10)
        self._chat_box.tag_configure(
            "ai_body", foreground="#e2e8f0",
            lmargin1=14, lmargin2=14, spacing3=4)
        self._chat_box.tag_configure(
            "err_body", foreground="#ff3d57",
            lmargin1=14, lmargin2=14, spacing3=4)
        self._chat_box.tag_configure(
            "shop_hdr", foreground="#ffab00",
            font=("Segoe UI", 11, "bold"),
            lmargin1=14, spacing1=8)
        self._chat_box.tag_configure(
            "shop_item", foreground="#94a3b8",
            font=("Segoe UI", 11),
            lmargin1=16)

        # Budget quick-select
        brow = ctk.CTkFrame(col, fg_color="transparent")
        brow.grid(row=2, column=0, sticky="ew", padx=10, pady=(6, 0))
        ctk.CTkLabel(brow, text="Budget:", font=Font(size=11),
                     text_color=SUBTEXT).pack(side="left", padx=(0, 6))
        for label, val in [("💸 Under ₱5K", "under ₱5,000"),
                            ("💰 ₱5K–₱20K",  "₱5,000–₱20,000"),
                            ("💎 ₱20K+",     "over ₱20,000")]:
            ctk.CTkButton(brow, text=label, height=26, width=0,
                          command=lambda v=val: self._set_budget(v),
                          fg_color=CARD2, hover_color=BORDER,
                          text_color=AMBER, border_width=1, border_color=AMBER,
                          font=Font(size=11)).pack(side="left", padx=(0, 4))

        self._budget_lbl = ctk.CTkLabel(brow, text="", font=Font(size=11),
                                         text_color=GREEN)
        self._budget_lbl.pack(side="left", padx=4)

        # Input row
        irow = ctk.CTkFrame(col, fg_color="transparent")
        irow.grid(row=3, column=0, sticky="ew", padx=10, pady=8)
        irow.grid_columnconfigure(0, weight=1)

        self._input = ctk.CTkTextbox(irow, height=64, font=Font(size=13),
                                      fg_color=CARD2, text_color=TEXT)
        self._input.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._input.bind("<Control-Return>", lambda _: self._send())

        self._send_btn = ctk.CTkButton(irow, text="Send", command=self._send,
                                        width=70, height=64, fg_color=CYAN,
                                        hover_color="#00aad4", text_color=BG,
                                        font=Font(size=13, weight="bold"))
        self._send_btn.grid(row=0, column=1)

        ctk.CTkLabel(col, text="Ctrl+Enter to send",
                     font=Font(size=10), text_color=SUBTEXT
                     ).grid(row=4, column=0, sticky="w", padx=12, pady=(0, 6))

    # ── Right: Info ──────────────────────────────────────────────────────────

    def _build_info_col(self, parent):
        col = ctk.CTkFrame(parent, fg_color="transparent")
        col.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        col.grid_rowconfigure(2, weight=1)   # driver card grows to fill space
        col.grid_columnconfigure(0, weight=1)

        # — Specs card —
        sc = self._section(col, "📋  PC Specifications", row=0)
        self._specs_box = ctk.CTkTextbox(sc, font=Font(family="Consolas", size=11),
                                          fg_color=CARD2, text_color=TEXT,
                                          wrap="none", height=120)
        self._specs_box.pack(fill="x", padx=8, pady=(0, 4))
        self._specs_box.configure(state="disabled")
        ctk.CTkButton(sc, text="↺ Refresh", command=self._load_all,
                      height=26, fg_color=CARD2, hover_color=BORDER,
                      text_color=CYAN, border_width=1, border_color=CYAN,
                      font=Font(size=11)).pack(fill="x", padx=8, pady=(0, 8))

        # — Health card —
        hc = self._section(col, "💊  Live Health", row=1)
        self._b_cpu  = MiniBar(hc, "CPU")
        self._b_ram  = MiniBar(hc, "RAM")
        self._b_temp = MiniBar(hc, "Temp")
        self._b_disk = MiniBar(hc, "Disk")
        for bar in (self._b_cpu, self._b_ram, self._b_temp, self._b_disk):
            bar.pack(fill="x", padx=10, pady=3)
        ctk.CTkFrame(hc, height=6, fg_color="transparent").pack()

        # — Driver status card (expands to fill remaining space) —
        dc = self._section(col, "🔧  Driver Status", row=2, expand=True)
        self._driver_box = ctk.CTkTextbox(dc, font=Font(size=11),
                                           fg_color=CARD2, text_color=TEXT,
                                           wrap="word")
        self._driver_box.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._driver_box.configure(state="disabled")
        self._driver_write("Checking drivers…")

    @staticmethod
    def _section(parent, title: str, row: int, expand=False) -> ctk.CTkFrame:
        outer = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=10,
                              border_width=1, border_color=BORDER)
        outer.grid(row=row, column=0, sticky="nsew" if expand else "ew",
                   pady=(0, 6))
        ctk.CTkLabel(outer, text=title, font=Font(size=12, weight="bold"),
                     text_color=CYAN).pack(anchor="w", padx=10, pady=(8, 4))
        return outer

    # ── Data loading ──────────────────────────────────────────────────────────

    def _load_all(self):
        def work():
            self._set_status("Scanning PC…")

            # Specs
            self.pc_specs = detect_specs()
            txt = specs_short(self.pc_specs)
            self.after(0, lambda: self._show_specs(txt))

            # Drivers
            issues = check_drivers()
            msg = "\n".join(issues) if issues else "✓  No driver issues detected"
            self.after(0, lambda: self._driver_write(msg))

            # Ollama ping
            try:
                r = requests.get("http://localhost:11434/api/tags", timeout=3)
                ok = r.status_code == 200
            except Exception:
                ok = False
            color  = GREEN if ok else RED
            status = "● Connected" if ok else "● Offline"
            self.after(0, lambda: self._ollama_lbl.configure(
                text=f"Ollama {status}", text_color=color))

            self._set_status("Ready")

            # Welcome message after everything loaded
            self.after(200, self._welcome)

        threading.Thread(target=work, daemon=True).start()

    def _show_specs(self, txt):
        self._specs_box.configure(state="normal")
        self._specs_box.delete("1.0", "end")
        self._specs_box.insert("1.0", txt)
        self._specs_box.configure(state="disabled")

    def _driver_write(self, txt):
        self._driver_box.configure(state="normal")
        self._driver_box.delete("1.0", "end")
        self._driver_box.insert("1.0", txt)
        self._driver_box.configure(state="disabled")

    # ── Live health loop ──────────────────────────────────────────────────────

    def _live_loop(self):
        if not self._live:
            return
        def work():
            d = get_live()
            self.after(0, lambda: self._apply_live(d))
        threading.Thread(target=work, daemon=True).start()
        self.after(2500, self._live_loop)

    def _apply_live(self, d):
        self._b_cpu.update(d["cpu_pct"],  f"{d['cpu_pct']:.0f}%  {d['freq_cur']} MHz",
                           warn=70, crit=88)
        self._b_ram.update(d["ram_pct"],  f"{d['ram_pct']:.0f}%  ({d['ram_avail']:.1f} GB free)",
                           warn=75, crit=90)
        if d["temp"] is not None:
            t = d["temp"]
            self._b_temp.update(t,            f"{t:.1f} °C",
                                warn=65, crit=80)
        else:
            self._b_temp.update(0, "N/A", warn=999, crit=999)

        drives = self.pc_specs.get("drives", [])
        if drives:
            p = drives[0]["pct"]
            self._b_disk.update(p, f"{p:.0f}%", warn=80, crit=92)

    # ── Inline shop links (auto-shown in chat after AI mentions a product) ──────

    def _add_shop_items(self, items: list):
        """One compact link row per AI-suggested product — no extra headers."""
        if not items:
            return
        b = self._chat_box
        b.configure(state="normal")

        for label, laz_q, fb_q in items:
            laz_url = laz_q if laz_q.startswith("http") else LAZADA_PH + urllib.parse.quote(laz_q)
            fb_url  = fb_q  if fb_q.startswith("http")  else FB_MARKET  + urllib.parse.quote(fb_q)

            row = tk.Frame(b, bg="#0f1629", pady=3)

            tk.Label(row, text=f"  ↳ {label}",
                     bg="#0f1629", fg="#94a3b8",
                     font=("Segoe UI", 11)).pack(side="left")

            tk.Button(row, text="Lazada",
                      bg="#c0021a", fg="white",
                      font=("Segoe UI", 10, "bold"),
                      relief="flat", padx=8, pady=2,
                      cursor="hand2",
                      activebackground="#8c0012", activeforeground="white",
                      command=lambda u=laz_url: webbrowser.open(u),
                      ).pack(side="left", padx=(10, 3))

            tk.Button(row, text="Facebook",
                      bg="#1877f2", fg="white",
                      font=("Segoe UI", 10, "bold"),
                      relief="flat", padx=8, pady=2,
                      cursor="hand2",
                      activebackground="#1060d0", activeforeground="white",
                      command=lambda u=fb_url: webbrowser.open(u),
                      ).pack(side="left", padx=3)

            b.window_create("end", window=row)
            b.insert("end", "\n")

        b.insert("end", "\n")
        b.see("end")
        b.configure(state="disabled")

    # ── Chat helpers ──────────────────────────────────────────────────────────

    def _set_status(self, msg: str):
        self.after(0, lambda: self._status_lbl.configure(text=msg))

    # Low-level write into tk.Text
    def _tw(self, text: str, tag: str):
        b = self._chat_box
        b.configure(state="normal")
        b.insert("end", text, tag)
        b.see("end")
        b.configure(state="disabled")

    def _msg_user(self, text: str):
        self._tw("  You\n", "you_hdr")
        self._tw("  " + text + "\n", "you_body")

    def _msg_ai_start(self):
        self._tw("  CyPecs AI\n", "ai_hdr")

    def _msg_chunk(self, chunk: str):
        self._tw(chunk, "ai_body")

    def _msg_end(self):
        self._tw("\n", "ai_body")

    def _msg_error(self, text: str):
        self._tw(text + "\n", "err_body")

    def _clear_chat(self):
        self.chat_history.clear()
        b = self._chat_box
        b.configure(state="normal")
        b.delete("1.0", "end")
        b.configure(state="disabled")

    def _set_budget(self, val: str):
        self.budget = val
        self._budget_lbl.configure(text=f"✓ {val}")
        self._msg_user(f"My upgrade budget is {val}.")
        self._msg_ai_start()
        self._msg_chunk(
            f"Got it! I will only suggest upgrades within {val}.\n"
            f"What do you want to improve first — gaming, speed, or storage?"
        )
        self._msg_end()
        self.chat_history.append({"role": "user",
                                   "content": f"My budget for upgrades is {val}."})
        self.chat_history.append({"role": "assistant",
                                   "content": f"Understood. Suggestions will stay "
                                              f"within {val} (Philippine Peso)."})

    # ── AI streaming ─────────────────────────────────────────────────────────

    def _build_system(self) -> str:
        stxt = specs_short(self.pc_specs) if self.pc_specs else "Specs not yet loaded."
        budget_note = (f"User's upgrade budget: {self.budget}. Stay within this budget."
                       if self.budget else
                       "Budget not set — ask the user about their budget if relevant.")
        return (
            "You are CyPecs AI, a friendly PC advisor helping a user in the Philippines.\n"
            f"Their PC specs:\n{stxt}\n\n"
            f"{budget_note}\n\n"
            "STRICT RULES — follow every rule below:\n"
            "1. ALWAYS write in ENGLISH ONLY. Never switch to Filipino, Tagalog, or any "
            "   other language — even if the user writes to you in Filipino. Reply in English.\n"
            "2. Use simple English. If you use a technical word, explain it in a short phrase.\n"
            "3. Keep replies short and clear. Use bullet points for lists.\n"
            "4. ALWAYS use ₱ (Philippine Peso) for prices. NEVER use $ or USD.\n"
            "5. Name SPECIFIC products (e.g. 'Corsair Vengeance LPX 16GB DDR4 3200MHz', "
            "   'RTX 3060 12GB') with their ₱ price so the user can search on Lazada or "
            "   Facebook Marketplace.\n"
            "6. When listing products, use bullet format: '* Product Name - ₱price'\n"
            "7. Always explain why a product is compatible with the user's specific PC specs."
        )

    def _stream(self, user_msg: str):
        if self.is_busy:
            return
        self.chat_history.append({"role": "user", "content": user_msg})
        self.after(0, lambda: self._msg_user(user_msg))
        self.after(0, self._msg_ai_start)
        self.is_busy = True
        self._send_btn.configure(state="disabled", text="…")
        self._set_status("AI is thinking…")

        def work():
            full = ""
            try:
                resp = requests.post(
                    OLLAMA_URL,
                    json={"model": MODEL,
                          "messages": [
                              {"role": "system", "content": self._build_system()},
                              *self.chat_history,
                          ],
                          "stream": True},
                    stream=True, timeout=180,
                )
                for raw in resp.iter_lines():
                    if raw:
                        try:
                            chunk = json.loads(raw).get("message", {}).get("content", "")
                            if chunk:
                                full += chunk
                                self.after(0, lambda c=chunk: self._msg_chunk(c))
                        except json.JSONDecodeError:
                            pass
                self.chat_history.append({"role": "assistant", "content": full})
                self.after(0, self._msg_end)

                # Merge dynamic extraction (exact names) + pattern extraction
                dyn = extract_products_dynamic(full)
                pat = extract_products(full)
                seen_labels: set = {i[0] for i in dyn}
                merged = dyn + [i for i in pat if i[0] not in seen_labels]
                if merged:
                    self.after(0, lambda: self._add_shop_items(merged))

            except requests.exceptions.ConnectionError:
                self.after(0, lambda: self._msg_error(
                    "⚠  Cannot reach Ollama — run:  ollama run llama3.2"))
            except Exception as e:
                self.after(0, lambda: self._msg_error(f"⚠  Error: {e}"))
            finally:
                self.is_busy = False
                self.after(0, lambda: self._send_btn.configure(
                    state="normal", text="Send"))
                self._set_status("Ready")

        threading.Thread(target=work, daemon=True).start()

    def _send(self):
        if self.is_busy:
            return
        msg = self._input.get("1.0", "end").strip()
        if not msg:
            return
        self._input.delete("1.0", "end")
        self._stream(msg)

    # ── Quick-action prompts ──────────────────────────────────────────────────

    def _q_upgrade(self):
        budget = f" My budget is {self.budget}." if self.budget else ""
        self._stream(
            f"What is the single best upgrade for my PC right now?{budget} "
            f"Tell me the exact product name I can search on Lazada Philippines, "
            f"and why it will help my specific setup."
        )

    def _q_overheat(self):
        temp = _get_temp()
        temp_str = f"My current temperature reading is {temp:.1f}°C." if temp else \
                   "I cannot read the temperature directly."
        self._stream(
            f"Is my PC overheating? {temp_str} "
            f"Check if my CPU and GPU could be running too hot based on my specs. "
            f"What are the warning signs and what can I do to fix it?"
        )

    def _q_drivers(self):
        issues = check_drivers()
        issue_str = (
            "I found these driver issues: " + "; ".join(issues)
            if issues else
            "No driver issues were detected automatically."
        )
        self._stream(
            f"Check my PC drivers. {issue_str} "
            f"Do I need to update or reinstall any drivers for my GPU ({self.pc_specs.get('gpu','')}) "
            f"or other components? Where can I download the correct drivers for free?"
        )

    def _q_performance(self):
        self._stream(
            "How good is my PC's performance right now? "
            "What can it handle well (gaming, video editing, work) and what are its limits? "
            "Give me a simple honest rating and the easiest way to improve it."
        )

    # ── Welcome message ───────────────────────────────────────────────────────

    def _welcome(self):
        s   = self.pc_specs
        cpu = s.get("cpu", "your CPU")
        gpu = s.get("gpu", "your GPU")
        ram = f"{s.get('ram_gb', 0):.1f} GB {s.get('ram_type', '')}"

        self._msg_ai_start()
        self._msg_chunk(
            f"Hi! I already scanned your PC. Here is what I found:\n\n"
            f"  CPU:  {cpu}\n"
            f"  GPU:  {gpu}\n"
            f"  RAM:  {ram}\n\n"
            "What do you want to know?\n"
            "  • Type anything — e.g. 'my PC is slow, what should I upgrade?'\n"
            "  • Use the quick buttons above (Best Upgrade, Overheating, Drivers…)\n"
            "  • Pick your budget below and I will match the right price range\n"
        )
        self._msg_end()

    # ── Close ─────────────────────────────────────────────────────────────────

    def _close(self):
        self._live = False
        self.destroy()


if __name__ == "__main__":
    app = CyPecsApp()
    app.mainloop()
