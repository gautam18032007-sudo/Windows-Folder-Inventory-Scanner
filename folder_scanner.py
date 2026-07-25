"""
folder_scanner.py

Scans a folder (and every subfolder inside it), OR the contents of a .zip
file, and writes out a CSV inventory: full path, extension, and size in MB.

You can just run this with no arguments and it will pop up a native
"select folder or zip" dialog. It also still works from the command line
for automation (see --path below).

Task: ATHENS-PYTHON-GAUTAM-TASK
Author: Gautam Sharma
"""

import os
import csv
import sys
import zipfile
import argparse
import logging
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

DEFAULT_OUTPUT = "output.csv"
DEFAULT_LOG = "scanner.log"


def setup_logging(log_path):
    log_path = Path(log_path)
    if str(log_path.parent) not in ("", "."):
        log_path.parent.mkdir(parents=True, exist_ok=True)

    logging.basicConfig(
        filename=log_path,
        filemode="w",
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def normalize_extension(ext):
    """
    Turns whatever the user typed for the extension filter into something
    we can compare directly, e.g. 'pdf' -> '.pdf', '' or '*' -> None (all files).
    """
    if ext is None:
        return None
    ext = ext.strip()
    if ext == "" or ext == "*":
        return None
    if not ext.startswith("."):
        ext = "." + ext
    return ext.lower()


def pick_path_with_gui():
    """
    Opens a native "pick a folder OR a zip file" dialog using tkinter.
    Returns the chosen path as a string, or None if the user cancelled
    or a GUI isn't available (e.g. running on a server with no display).
    Prints *why* it fell back, instead of failing silently.
    """
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError as err:
        print(f"(tkinter isn't installed in this Python - {err})")
        return None

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)

        choice = messagebox.askyesnocancel(
            "Folder Inventory Scanner",
            "What do you want to scan?\n\n"
            "Yes = pick a FOLDER\n"
            "No = pick a ZIP file\n"
            "Cancel = quit",
        )

        if choice is None:
            root.destroy()
            return None

        if choice:
            selected = filedialog.askdirectory(title="Select a folder to scan")
        else:
            selected = filedialog.askopenfilename(
                title="Select a zip file to scan",
                filetypes=[("Zip files", "*.zip"), ("All files", "*.*")],
            )

        root.destroy()
        return selected or None

    except Exception as err:
        # No display available, or something went wrong with the GUI -
        # print why, then fall back to typed input instead of crashing.
        print(f"(Could not open the picker window - {err})")
        return None


def ask_folder_or_zip_choice():
    """
    Plain-text fallback chooser for when tkinter isn't available at all.
    Doesn't need any GUI - just plain input() prompts.
    """
    print()
    print("Scan a (1) Folder or (2) Zip file?")
    choice = input("Enter 1 or 2: ").strip()
    while choice not in ("1", "2"):
        choice = input("Please type 1 or 2: ").strip()

    if choice == "1":
        path = input("Paste or type the FOLDER path: ").strip()
    else:
        path = input("Paste or type the ZIP file path: ").strip()

    while not path:
        path = input("Path can't be empty, try again: ").strip()
    return path


def ask_filters():
    """Asks for the extension filter and minimum size over the console."""
    ext = input("Extension filter (e.g. .pdf, or leave blank / * for all): ").strip()

    size_raw = input("Minimum file size in MB (leave blank for 0): ").strip()
    if size_raw:
        try:
            min_size = float(size_raw)
        except ValueError:
            print("That doesn't look like a number, using 0 MB instead.")
            min_size = 0.0
    else:
        min_size = 0.0

    return ext, min_size



def scan_folder(root_path, ext_filter, min_size_mb):
    """
    Walks the folder tree starting at root_path and returns a list of
    [FullPath, FileExtension, FileSizeMB, FolderName] rows for files that
    pass the filters, plus breakdowns of every file found (by extension and
    by folder), regardless of filters.
    """
    rows = []
    folders_scanned = 0
    files_scanned = 0
    files_matched = 0
    errors = 0
    ext_stats = {}     # extension -> [count, total_size_bytes] - covers ALL files found
    folder_stats = {}  # folder (relative to root_path) -> [count, total_size_bytes]

    def on_walk_error(err):
        nonlocal errors
        errors += 1
        logging.warning("Could not access folder: %s", err)

    for current_dir, _sub_dirs, file_names in os.walk(root_path, onerror=on_walk_error):
        folders_scanned += 1

        rel_folder = os.path.relpath(current_dir, root_path)
        folder_label = "(root)" if rel_folder == "." else rel_folder

        for name in file_names:
            files_scanned += 1
            full_path = os.path.join(current_dir, name)

            try:
                size_bytes = os.path.getsize(full_path)
            except OSError as err:
                logging.warning("Could not read '%s': %s", full_path, err)
                errors += 1
                continue

            extension = os.path.splitext(name)[1].lower()
            stat = ext_stats.setdefault(extension, [0, 0])
            stat[0] += 1
            stat[1] += size_bytes

            f_stat = folder_stats.setdefault(folder_label, [0, 0])
            f_stat[0] += 1
            f_stat[1] += size_bytes

            # Compare the exact (unrounded) size against the threshold so files
            # right on the boundary aren't dropped/kept just because of rounding.
            size_mb_exact = size_bytes / (1024 * 1024)

            if ext_filter and extension != ext_filter:
                continue
            if size_mb_exact < min_size_mb:
                continue

            rows.append([full_path, extension, round(size_mb_exact, 2), folder_label])
            files_matched += 1

    logging.info("Folders scanned: %d", folders_scanned)
    logging.info("Files scanned: %d", files_scanned)
    logging.info("Files matching filters: %d", files_matched)
    logging.info("Errors encountered: %d", errors)

    return rows, folders_scanned, files_scanned, files_matched, errors, ext_stats, folder_stats


def scan_zip(zip_path, ext_filter, min_size_mb):
    """
    Reads the contents of a .zip file (without extracting it) and returns
    the same kind of [FullPath, FileExtension, FileSizeMB, FolderName] rows
    as scan_folder(), plus breakdowns of every entry in the zip (by
    extension and by folder), regardless of filters. FullPath here is
    "archive.zip::path/inside/the/zip". Sizes are the uncompressed size of
    each entry.
    """
    rows = []
    folder_entries = 0
    files_scanned = 0
    files_matched = 0
    errors = 0
    ext_stats = {}     # extension -> [count, total_size_bytes] - covers ALL entries found
    folder_stats = {}  # folder (path inside the zip) -> [count, total_size_bytes]

    with zipfile.ZipFile(zip_path, "r") as archive:
        for info in archive.infolist():
            if info.is_dir():
                folder_entries += 1
                continue

            files_scanned += 1
            entry_name = info.filename
            full_path = f"{zip_path}::{entry_name}"

            folder_label = os.path.dirname(entry_name.replace("\\", "/")) or "(root)"

            extension = os.path.splitext(entry_name)[1].lower()
            stat = ext_stats.setdefault(extension, [0, 0])
            stat[0] += 1
            stat[1] += info.file_size

            f_stat = folder_stats.setdefault(folder_label, [0, 0])
            f_stat[0] += 1
            f_stat[1] += info.file_size

            size_mb_exact = info.file_size / (1024 * 1024)

            if ext_filter and extension != ext_filter:
                continue
            if size_mb_exact < min_size_mb:
                continue

            rows.append([full_path, extension, round(size_mb_exact, 2), folder_label])
            files_matched += 1

    logging.info("Folder entries in zip: %d", folder_entries)
    logging.info("Files scanned in zip: %d", files_scanned)
    logging.info("Files matching filters: %d", files_matched)
    logging.info("Errors encountered: %d", errors)

    return rows, folder_entries, files_scanned, files_matched, errors, ext_stats, folder_stats


CATEGORY_MAP = {
    ".pdf": "PDF",
    ".xls": "Excel",
    ".xlsx": "Excel",
    ".xlsm": "Excel",
    ".doc": "Word",
    ".docx": "Word",
    ".ppt": "PowerPoint",
    ".pptx": "PowerPoint",
    ".csv": "CSV",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".gif": "Images",
}


def build_summary(ext_stats):
    """
    Turns the raw {extension: [count, total_bytes]} map into:
      - a per-extension breakdown (sorted by size, biggest first)
      - grouped category totals (PDF, Excel, Word, etc.)
      - a grand total (all files, all types)
    """
    per_extension = []
    for ext, (count, total_bytes) in ext_stats.items():
        label = ext if ext else "(no extension)"
        per_extension.append((label, count, total_bytes / (1024 * 1024)))
    per_extension.sort(key=lambda row: row[2], reverse=True)

    categories = {}
    for ext, (count, total_bytes) in ext_stats.items():
        category = CATEGORY_MAP.get(ext, "Other")
        cat_count, cat_bytes = categories.get(category, (0, 0))
        categories[category] = (cat_count + count, cat_bytes + total_bytes)
    category_totals = [
        (name, count, total_bytes / (1024 * 1024))
        for name, (count, total_bytes) in categories.items()
    ]
    category_totals.sort(key=lambda row: row[2], reverse=True)

    grand_count = sum(count for count, _ in ext_stats.values())
    grand_mb = sum(total_bytes for _, total_bytes in ext_stats.values()) / (1024 * 1024)

    return per_extension, category_totals, grand_count, grand_mb


def build_folder_summary(folder_stats):
    """Turns {folder: [count, total_bytes]} into a sorted (biggest first) list."""
    result = [
        (folder, count, total_bytes / (1024 * 1024))
        for folder, (count, total_bytes) in folder_stats.items()
    ]
    result.sort(key=lambda row: row[2], reverse=True)
    return result


def print_and_log_summary(target_name, ext_stats, folder_stats, rows):
    per_extension, category_totals, grand_count, grand_mb = build_summary(ext_stats)
    per_folder = build_folder_summary(folder_stats)

    lines = []
    lines.append(f"Folder/Zip: {target_name}")
    lines.append(f"Total size: {grand_mb:.2f} MB across {grand_count} file(s)")
    lines.append("")
    lines.append(f"By folder ({len(per_folder)} folder(s) with files):")
    for folder, count, size_mb in per_folder:
        lines.append(f"  {folder:<30}: {count} file(s), {size_mb:.2f} MB")
    lines.append("")
    lines.append("By category:")
    for name, count, size_mb in category_totals:
        lines.append(f"  {name:<12}: {count} file(s), {size_mb:.2f} MB")
    lines.append("")
    lines.append("By extension:")
    for label, count, size_mb in per_extension:
        lines.append(f"  {label:<12}: {count} file(s), {size_mb:.2f} MB")
    lines.append("")
    lines.append("By file:")
    sorted_rows = sorted(rows, key=lambda r: r[2], reverse=True)
    for full_path, extension, size_mb, folder_label in sorted_rows:
        file_name = os.path.basename(full_path.split("::")[-1])
        lines.append(f"  {file_name:<40}: {size_mb:.2f} MB (in {folder_label})")

    print()
    print("--- Summary ---")
    print("\n".join(lines))

    logging.info("--- Summary ---")
    for line in lines:
        if line:
            logging.info(line)


def search_rows(rows, term):
    """
    Filters already-scanned rows down to the ones where the search term
    shows up in the folder name or the file name (case-insensitive).
    Returns a list of matching rows in the same [FullPath, Extension, SizeMB, Folder] shape.
    """
    term = term.lower()
    matches = []
    for full_path, extension, size_mb, folder_label in rows:
        file_name = os.path.basename(full_path.split("::")[-1])
        if term in file_name.lower() or term in folder_label.lower():
            matches.append([full_path, extension, size_mb, folder_label])
    return matches


def print_search_results(term, matches):
    print()
    print(f"--- Search results for '{term}' ({len(matches)} match(es)) ---")
    logging.info("--- Search results for '%s' (%d match(es)) ---", term, len(matches))

    if not matches:
        print("  No files matched that search term.")
        logging.info("No files matched that search term.")
        return

    for full_path, extension, size_mb, folder_label in matches:
        line = f"  [{folder_label}] {os.path.basename(full_path.split('::')[-1])} ({extension or 'no ext'}, {size_mb:.2f} MB)"
        print(line)
        logging.info(line.strip())


def write_csv(rows, output_path):
    output_path = Path(output_path)
    if str(output_path.parent) not in ("", "."):
        output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(["FullPath", "FileExtension", "FileSizeMB", "FolderName"])
        for full_path, extension, size_mb, folder_label in rows:
            # Format to a fixed 2 decimal places (e.g. 5.0 -> "5.00") to match
            # the report format expected by the business.
            writer.writerow([full_path, extension, f"{size_mb:.2f}", folder_label])


def write_text_report(rows, folder_stats, target_name, folders_scanned, files_scanned, output_path):
    output_path = Path(output_path)
    if str(output_path.parent) not in ("", "."):
        output_path.parent.mkdir(parents=True, exist_ok=True)

    per_folder = build_folder_summary(folder_stats)
    grand_count = len(rows)
    grand_mb = sum(row[2] for row in rows)

    lines = []
    lines.append("=== FOLDER INVENTORY SCANNER REPORT ===")
    lines.append(f"Target          : {target_name}")
    lines.append(f"Folders Scanned : {folders_scanned}")
    lines.append(f"Files Scanned   : {files_scanned}")
    lines.append(f"Files Matched   : {grand_count}")
    lines.append(f"Total Size      : {grand_mb:.2f} MB")
    lines.append("")
    lines.append("--- Folders Scanned and Their Sizes ---")
    if per_folder:
        for folder, count, size_mb in per_folder:
            lines.append(f"- {folder:<30} : {count} file(s), {size_mb:.2f} MB")
    else:
        lines.append("  (No folders found)")
    lines.append("")
    lines.append("--- Files Scanned, Their Sizes and Folders ---")
    if rows:
        for idx, (full_path, extension, size_mb, folder_label) in enumerate(rows, 1):
            file_name = os.path.basename(full_path.split("::")[-1])
            lines.append(f"{idx}. {file_name} ({size_mb:.2f} MB) - in folder: {folder_label}")
    else:
        lines.append("  (No files matched)")

    with open(output_path, "w", encoding="utf-8") as report_file:
        report_file.write("\n".join(lines) + "\n")


def ask_next_action_gui():
    """
    Shows a GUI dialog asking:
    Yes = Scan a Folder
    No = Scan a ZIP
    Cancel = Exit
    Returns 'folder', 'zip', or 'exit'.
    Falls back to a console prompt if Tkinter isn't available.
    """
    try:
        import tkinter as tk
        from tkinter import messagebox
    except ImportError:
        # Fallback to CLI prompt
        print("\nChoose next action:")
        print("1. Scan a Folder (Yes)")
        print("2. Scan a ZIP (No)")
        print("3. Exit (Exit)")
        choice = input("Enter 1, 2, or 3: ").strip()
        while choice not in ("1", "2", "3"):
            choice = input("Please enter 1, 2, or 3: ").strip()
        if choice == "1":
            return "folder"
        elif choice == "2":
            return "zip"
        else:
            return "exit"

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        choice = messagebox.askyesnocancel(
            "Scan Another?",
            "Do you want to scan another target?\n\n"
            "Yes = Pick & Scan a Folder\n"
            "No = Pick & Scan a ZIP file\n"
            "Cancel = Exit"
        )
        root.destroy()
        if choice is True:
            return "folder"
        elif choice is False:
            return "zip"
        else:
            return "exit"
    except Exception as err:
        print(f"(GUI error: {err}. Falling back to CLI prompt.)")
        # CLI fallback
        print("\nChoose next action:")
        print("1. Scan a Folder")
        print("2. Scan a ZIP")
        print("3. Exit")
        choice = input("Enter 1, 2, or 3: ").strip()
        while choice not in ("1", "2", "3"):
            choice = input("Please enter 1, 2, or 3: ").strip()
        if choice == "1":
            return "folder"
        elif choice == "2":
            return "zip"
        else:
            return "exit"


def pick_specific_path_gui(target_type):
    """
    Opens the specific picker (folder or zip) based on target_type.
    """
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        return None

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if target_type == "folder":
            selected = filedialog.askdirectory(title="Select a folder to scan")
        else:
            selected = filedialog.askopenfilename(
                title="Select a zip file to scan",
                filetypes=[("Zip files", "*.zip"), ("All files", "*.*")],
            )
        root.destroy()
        return selected or None
    except Exception:
        return None


def ask_specific_path_cli(target_type):
    if target_type == "folder":
        path = input("Paste or type the FOLDER path: ").strip()
    else:
        path = input("Paste or type the ZIP file path: ").strip()
    while not path:
        path = input("Path can't be empty, try again: ").strip()
    return path


def run_interactive_search(rows):
    """
    Repeatedly prompts the user in the console to search files and folders
    until they press Enter without entering a term.
    """
    print()
    print("=== Interactive Search ===")
    print("You can search folders and file names. Press Enter with a blank query to stop searching.")
    while True:
        try:
            term = input("Search term: ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if not term:
            break
        matches = search_rows(rows, term)
        print_search_results(term, matches)


def categorize_extensions(ext_stats):
    """
    Group raw extension stats into category totals (PDF, Excel, Word, etc.).
    Returns dict of category_name -> [count, size_bytes].
    """
    categories = {}
    for ext, (count, total_bytes) in ext_stats.items():
        category = CATEGORY_MAP.get(ext, "Other")
        cat_count, cat_bytes = categories.get(category, (0, 0))
        categories[category] = [cat_count + count, cat_bytes + total_bytes]
    return categories


class ScannerApp:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.root.title("Windows Folder & ZIP Inventory Scanner")
        self.root.geometry("940x740")
        self.root.minsize(850, 650)
        self.root.configure(bg="#f8fafc")
        
        # Data state
        self.target_path = tk.StringVar()
        self.ext_filter = tk.StringVar()
        self.min_size = tk.StringVar(value="0.0")
        self.search_query = tk.StringVar()
        
        # Scanned data caches
        self.all_rows = []        # list of [FullPath, FileExtension, FileSizeMB, FolderName]
        self.folder_stats = {}    # folder -> [count, size_bytes]
        self.ext_stats = {}
        self.folders_scanned = 0
        self.files_scanned = 0
        self.files_matched = 0
        
        self.setup_styles()
        self.build_ui()
        
        # Trace search entry
        self.search_query.trace_add("write", self.on_search_changed)

    def setup_styles(self):
        self.style = ttk.Style(self.root)
        try:
            self.style.theme_use("clam")
        except Exception:
            pass
        
        # Color Palette
        bg_main = "#f8fafc"
        card_bg = "#ffffff"
        border_col = "#cbd5e1"
        text_dark = "#0f172a"
        text_sub = "#475569"
        accent_blue = "#2563eb"
        accent_hover = "#1d4ed8"
        
        self.style.configure(".", font=("Segoe UI", 10), background=bg_main, foreground=text_dark)
        self.style.configure("TFrame", background=bg_main)
        self.style.configure("Card.TFrame", background=card_bg, relief="solid", borderwidth=1)
        self.style.configure("TLabel", background=bg_main, foreground=text_dark, font=("Segoe UI", 10))
        self.style.configure("CardLabel.TLabel", background=card_bg, foreground=text_dark, font=("Segoe UI", 10))
        self.style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"), foreground="#1e293b", background=bg_main)
        self.style.configure("Subtitle.TLabel", font=("Segoe UI", 9), foreground=text_sub, background=bg_main)
        self.style.configure("CardHeader.TLabel", font=("Segoe UI", 11, "bold"), foreground="#1e293b", background=card_bg)
        
        # Stat cards
        self.style.configure("StatTitle.TLabel", font=("Segoe UI", 9, "bold"), foreground=text_sub, background=card_bg)
        self.style.configure("StatValue.TLabel", font=("Segoe UI", 14, "bold"), foreground=accent_blue, background=card_bg)
        
        # Buttons
        self.style.configure("TButton", font=("Segoe UI", 9), padding=5)
        self.style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), background=accent_blue, foreground="#ffffff", padding=6)
        self.style.map("Primary.TButton", background=[("active", accent_hover)])
        self.style.configure("Preset.TButton", font=("Segoe UI", 8), padding=(4, 2))
        
        # Treeview styling
        self.style.configure("Treeview", font=("Segoe UI", 9), rowheight=26, background="#ffffff", fieldbackground="#ffffff", bordercolor=border_col)
        self.style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"), background="#f1f5f9", foreground="#334155")
        self.style.map("Treeview", background=[("selected", "#3b82f6")], foreground=[("selected", "#ffffff")])

    def build_ui(self):
        # Outer Scrollable/Resizable Container
        main_frame = ttk.Frame(self.root, padding="15")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Header Banner
        header_frame = ttk.Frame(main_frame)
        header_frame.pack(fill=tk.X, pady=(0, 10))
        
        title_lbl = ttk.Label(header_frame, text="Windows Folder & ZIP Inventory Scanner", style="Title.TLabel")
        title_lbl.pack(anchor=tk.W)
        subtitle_lbl = ttk.Label(header_frame, text="Scan folders or ZIP archives, filter by extension or size, and generate CSV & TXT inventory reports.", style="Subtitle.TLabel")
        subtitle_lbl.pack(anchor=tk.W, pady=(2, 0))
        
        # 1. Target Picker Card
        picker_card = ttk.LabelFrame(main_frame, text=" 1. Target Selection ", padding="10")
        picker_card.pack(fill=tk.X, pady=(0, 10))
        picker_card.columnconfigure(0, weight=1)
        
        target_entry = ttk.Entry(picker_card, textvariable=self.target_path, font=("Segoe UI", 10))
        target_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        
        btn_folder = ttk.Button(picker_card, text="Select Folder", command=self.on_select_folder)
        btn_folder.grid(row=0, column=1, padx=3)
        
        btn_zip = ttk.Button(picker_card, text="Select ZIP File", command=self.on_select_zip)
        btn_zip.grid(row=0, column=2, padx=3)
        
        # 2. Options and Filters Card
        options_card = ttk.LabelFrame(main_frame, text=" 2. Options & Filters ", padding="12")
        options_card.pack(fill=tk.X, pady=(0, 10))
        
        # Grid layout for options
        # Row 0: Extension filter + preset buttons
        ttk.Label(options_card, text="File Extension:").grid(row=0, column=0, sticky=tk.W, padx=(0, 5), pady=4)
        ext_entry = ttk.Entry(options_card, textvariable=self.ext_filter, width=12, font=("Segoe UI", 10))
        ext_entry.grid(row=0, column=1, sticky=tk.W, padx=(0, 10), pady=4)
        
        ext_presets_frame = ttk.Frame(options_card)
        ext_presets_frame.grid(row=0, column=2, columnspan=3, sticky=tk.W, pady=4)
        ttk.Label(ext_presets_frame, text="Quick Presets:", font=("Segoe UI", 8, "italic"), foreground="#64748b").pack(side=tk.LEFT, padx=(0, 5))
        
        for ext_label, ext_val in [("All (*)", "*"), (".pdf", ".pdf"), (".xlsx", ".xlsx"), (".docx", ".docx"), (".zip", ".zip")]:
            btn = ttk.Button(ext_presets_frame, text=ext_label, style="Preset.TButton",
                             command=lambda v=ext_val: self.ext_filter.set(v))
            btn.pack(side=tk.LEFT, padx=2)
            
        # Row 1: Minimum Size filter + preset buttons
        ttk.Label(options_card, text="Minimum Size (MB):").grid(row=1, column=0, sticky=tk.W, padx=(0, 5), pady=4)
        size_entry = ttk.Entry(options_card, textvariable=self.min_size, width=12, font=("Segoe UI", 10))
        size_entry.grid(row=1, column=1, sticky=tk.W, padx=(0, 10), pady=4)
        
        size_presets_frame = ttk.Frame(options_card)
        size_presets_frame.grid(row=1, column=2, columnspan=3, sticky=tk.W, pady=4)
        ttk.Label(size_presets_frame, text="Quick Presets:", font=("Segoe UI", 8, "italic"), foreground="#64748b").pack(side=tk.LEFT, padx=(0, 5))
        
        for size_label, size_val in [("0 MB", "0.0"), ("> 1 MB", "1.0"), ("> 10 MB", "10.0"), ("> 100 MB", "100.0")]:
            btn = ttk.Button(size_presets_frame, text=size_label, style="Preset.TButton",
                             command=lambda v=size_val: self.min_size.set(v))
            btn.pack(side=tk.LEFT, padx=2)

        # Primary Action Button
        btn_scan = ttk.Button(options_card, text="Scan & Generate Reports", style="Primary.TButton", command=self.run_scan)
        btn_scan.grid(row=0, column=5, rowspan=2, padx=(20, 0), pady=4, sticky="ns")

        # 3. Metric Summary Cards
        stats_frame = ttk.Frame(main_frame)
        stats_frame.pack(fill=tk.X, pady=(0, 10))
        stats_frame.columnconfigure((0, 1, 2, 3), weight=1, uniform="stat_card")
        
        self.stat_folders_lbl = self.create_stat_card(stats_frame, 0, "Folders Scanned", "0")
        self.stat_files_lbl = self.create_stat_card(stats_frame, 1, "Files Scanned", "0")
        self.stat_matched_lbl = self.create_stat_card(stats_frame, 2, "Files Matched", "0")
        self.stat_size_lbl = self.create_stat_card(stats_frame, 3, "Total Size (MB)", "0.00 MB")

        # 4. Results & Dynamic Search Card
        results_card = ttk.LabelFrame(main_frame, text=" 3. Dynamic Search & Results ", padding="10")
        results_card.pack(fill=tk.BOTH, expand=True, pady=(0, 5))

        # Dynamic Search Bar
        search_frame = ttk.Frame(results_card)
        search_frame.pack(fill=tk.X, pady=(0, 8))
        
        ttk.Label(search_frame, text="Search Filter:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        search_entry = ttk.Entry(search_frame, textvariable=self.search_query, font=("Segoe UI", 10))
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        
        btn_clear_search = ttk.Button(search_frame, text="Clear", style="Preset.TButton", command=lambda: self.search_query.set(""))
        btn_clear_search.pack(side=tk.RIGHT)

        # Tabs Notebook
        self.notebook = ttk.Notebook(results_card)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        # Tab 1: Folders
        self.tab_folders = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_folders, text="  Folders Inventory  ")
        self.setup_folders_table()

        # Tab 2: Files
        self.tab_files = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_files, text="  Files Inventory  ")
        self.setup_files_table()

        # Tab 3: Summary Breakdown
        self.tab_summary = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_summary, text="  Category & Extension Summary  ")
        self.setup_summary_tab()

        # 5. Status Footer
        self.status_frame = ttk.Frame(main_frame, relief=tk.FLAT, padding="4")
        self.status_frame.pack(fill=tk.X, pady=(5, 0))

        self.status_lbl = ttk.Label(self.status_frame, text="Status: Ready. Select a folder or ZIP file to start.", font=("Segoe UI", 9, "bold"), foreground="#2563eb")
        self.status_lbl.pack(side=tk.LEFT)

        self.output_lbl = ttk.Label(self.status_frame, text="Reports: output.csv | report.txt", font=("Segoe UI", 9, "italic"), foreground="#64748b")
        self.output_lbl.pack(side=tk.RIGHT)

    def create_stat_card(self, parent, col, title, initial_val):
        card = ttk.Frame(parent, style="Card.TFrame", padding="8")
        card.grid(row=0, column=col, sticky="ew", padx=4)
        
        lbl_title = ttk.Label(card, text=title, style="StatTitle.TLabel")
        lbl_title.pack(anchor=tk.W)
        
        lbl_val = ttk.Label(card, text=initial_val, style="StatValue.TLabel")
        lbl_val.pack(anchor=tk.W, pady=(2, 0))
        return lbl_val

    def setup_folders_table(self):
        columns = ("folder_name", "files_count", "total_size")
        self.folders_tree = ttk.Treeview(self.tab_folders, columns=columns, show="headings")
        self.folders_tree.heading("folder_name", text="Folder Name", anchor=tk.W)
        self.folders_tree.heading("files_count", text="Files Count", anchor=tk.CENTER)
        self.folders_tree.heading("total_size", text="Total Size (MB)", anchor=tk.E)
        
        self.folders_tree.column("folder_name", width=420, anchor=tk.W)
        self.folders_tree.column("files_count", width=150, anchor=tk.CENTER)
        self.folders_tree.column("total_size", width=160, anchor=tk.E)
        
        scroll = ttk.Scrollbar(self.tab_folders, orient=tk.VERTICAL, command=self.folders_tree.yview)
        self.folders_tree.configure(yscrollcommand=scroll.set)
        
        self.folders_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def setup_files_table(self):
        columns = ("file_name", "extension", "size", "folder")
        self.files_tree = ttk.Treeview(self.tab_files, columns=columns, show="headings")
        self.files_tree.heading("file_name", text="File Name", anchor=tk.W)
        self.files_tree.heading("extension", text="Extension", anchor=tk.CENTER)
        self.files_tree.heading("size", text="Size (MB)", anchor=tk.E)
        self.files_tree.heading("folder", text="Parent Folder", anchor=tk.W)
        
        self.files_tree.column("file_name", width=300, anchor=tk.W)
        self.files_tree.column("extension", width=90, anchor=tk.CENTER)
        self.files_tree.column("size", width=110, anchor=tk.E)
        self.files_tree.column("folder", width=250, anchor=tk.W)
        
        scroll = ttk.Scrollbar(self.tab_files, orient=tk.VERTICAL, command=self.files_tree.yview)
        self.files_tree.configure(yscrollcommand=scroll.set)
        
        self.files_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def setup_summary_tab(self):
        # Frame with two columns: Extension Summary and Category Summary
        sub_frame = ttk.Frame(self.tab_summary, padding="5")
        sub_frame.pack(fill=tk.BOTH, expand=True)
        sub_frame.columnconfigure((0, 1), weight=1)
        sub_frame.rowconfigure(0, weight=1)
        
        # Left: Extensions breakdown
        ext_frame = ttk.LabelFrame(sub_frame, text=" Breakdown by File Extension ", padding="5")
        ext_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        
        ext_cols = ("ext", "count", "size")
        self.ext_tree = ttk.Treeview(ext_frame, columns=ext_cols, show="headings")
        self.ext_tree.heading("ext", text="Extension", anchor=tk.W)
        self.ext_tree.heading("count", text="Files", anchor=tk.CENTER)
        self.ext_tree.heading("size", text="Size (MB)", anchor=tk.E)
        
        self.ext_tree.column("ext", width=120, anchor=tk.W)
        self.ext_tree.column("count", width=100, anchor=tk.CENTER)
        self.ext_tree.column("size", width=120, anchor=tk.E)
        
        ext_scroll = ttk.Scrollbar(ext_frame, orient=tk.VERTICAL, command=self.ext_tree.yview)
        self.ext_tree.configure(yscrollcommand=ext_scroll.set)
        self.ext_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ext_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Right: Category breakdown
        cat_frame = ttk.LabelFrame(sub_frame, text=" Breakdown by Category ", padding="5")
        cat_frame.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        
        cat_cols = ("cat", "count", "size")
        self.cat_tree = ttk.Treeview(cat_frame, columns=cat_cols, show="headings")
        self.cat_tree.heading("cat", text="Category", anchor=tk.W)
        self.cat_tree.heading("count", text="Files", anchor=tk.CENTER)
        self.cat_tree.heading("size", text="Size (MB)", anchor=tk.E)
        
        self.cat_tree.column("cat", width=140, anchor=tk.W)
        self.cat_tree.column("count", width=100, anchor=tk.CENTER)
        self.cat_tree.column("size", width=120, anchor=tk.E)
        
        cat_scroll = ttk.Scrollbar(cat_frame, orient=tk.VERTICAL, command=self.cat_tree.yview)
        self.cat_tree.configure(yscrollcommand=cat_scroll.set)
        self.cat_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        cat_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def on_select_folder(self):
        selected = filedialog.askdirectory(title="Select folder from PC to scan")
        if selected:
            self.target_path.set(selected)
            self.status_lbl.configure(text=f"Selected folder: {selected}", foreground="#059669")

    def on_select_zip(self):
        selected = filedialog.askopenfilename(
            title="Select ZIP file from PC to scan",
            filetypes=[("Zip files", "*.zip"), ("All files", "*.*")]
        )
        if selected:
            self.target_path.set(selected)
            self.status_lbl.configure(text=f"Selected ZIP file: {selected}", foreground="#059669")

    def run_scan(self):
        path = self.target_path.get().strip()
        if not path:
            messagebox.showerror("Selection Required", "Please select a target folder or ZIP file first.")
            return
            
        ext_raw = self.ext_filter.get().strip()
        ext_filter = normalize_extension(ext_raw)
        
        try:
            min_size_val = float(self.min_size.get().strip())
        except ValueError:
            messagebox.showerror("Invalid Input", "Minimum size must be a valid number (e.g., 0.0 or 5.5).")
            return
            
        target = Path(path)
        is_zip = target.is_file() and target.suffix.lower() == ".zip"
        
        if not target.exists() or not (target.is_dir() or is_zip):
            messagebox.showerror("Path Error", f"'{path}' is not a valid folder or .zip file on your PC.")
            return
            
        self.status_lbl.configure(text="Scanning in progress... Please wait.", foreground="#d97706")
        self.root.update_idletasks()
        
        try:
            if is_zip:
                rows, folders_scanned, files_scanned, files_matched, errors, ext_stats, folder_stats = scan_zip(
                    str(target), ext_filter, min_size_val
                )
            else:
                rows, folders_scanned, files_scanned, files_matched, errors, ext_stats, folder_stats = scan_folder(
                    str(target), ext_filter, min_size_val
                )
                
            write_csv(rows, self.args.output)
            write_text_report(rows, folder_stats, path, folders_scanned, files_scanned, self.args.report)
            
            # Cache scanned results
            self.all_rows = rows
            self.folder_stats = folder_stats
            self.ext_stats = ext_stats
            self.folders_scanned = folders_scanned
            self.files_scanned = files_scanned
            self.files_matched = files_matched
            
            total_size_mb = sum(row[2] for row in rows)
            
            # Update Stat Cards
            self.stat_folders_lbl.configure(text=str(folders_scanned))
            self.stat_files_lbl.configure(text=str(files_scanned))
            self.stat_matched_lbl.configure(text=str(files_matched))
            self.stat_size_lbl.configure(text=f"{total_size_mb:.2f} MB")
            
            self.update_tables()
            
            self.status_lbl.configure(
                text=f"Scan Finished Successfully! Matched {files_matched} of {files_scanned} files.",
                foreground="#059669"
            )
            self.output_lbl.configure(
                text=f"Saved reports: {self.args.output} & {self.args.report}"
            )
            
            logging.info("GUI scan finished successfully. Target: %s", path)
            print_and_log_summary(path, ext_stats, folder_stats, rows)
            
        except Exception as err:
            logging.error("GUI scan error: %s", err)
            messagebox.showerror("Scan Error", f"An error occurred while scanning: {err}")
            self.status_lbl.configure(text="Scan failed.", foreground="#dc2626")

    def update_tables(self):
        # Clear existing table data
        for tree in (self.folders_tree, self.files_tree, self.ext_tree, self.cat_tree):
            for item in tree.get_children():
                tree.delete(item)
            
        search_term = self.search_query.get().strip().lower()
        
        # 1. Update Folders Table
        per_folder = build_folder_summary(self.folder_stats)
        for folder, count, size_mb in per_folder:
            if not search_term or search_term in folder.lower():
                self.folders_tree.insert("", tk.END, values=(folder, count, f"{size_mb:.2f}"))
                
        # 2. Update Files Table
        for full_path, extension, size_mb, folder_label in self.all_rows:
            file_name = os.path.basename(full_path.split("::")[-1])
            if not search_term or (search_term in file_name.lower() or search_term in folder_label.lower()):
                self.files_tree.insert("", tk.END, values=(file_name, extension or "no ext", f"{size_mb:.2f}", folder_label))

        # 3. Update Extension & Category Summary Tables
        if self.ext_stats:
            per_extension, category_totals, _, _ = build_summary(self.ext_stats)
            for label, count, size_mb in per_extension:
                if not search_term or search_term in label.lower():
                    self.ext_tree.insert("", tk.END, values=(label, count, f"{size_mb:.2f}"))

            for cat_name, count, size_mb in category_totals:
                if not search_term or search_term in cat_name.lower():
                    self.cat_tree.insert("", tk.END, values=(cat_name, count, f"{size_mb:.2f}"))

    def on_search_changed(self, *args):
        self.update_tables()


def run_cli_mode(args):
    target_input = args.path
    ext_input = args.ext
    min_size = args.min_size
    search_term = args.search

    first_run = True

    while True:
        if first_run:
            first_run = False
            if not target_input:
                # Ask user for initial choice
                print("Windows Folder Inventory Scanner")
                print("---------------------------------")
                target_input = pick_path_with_gui()
                if not target_input:
                    print("(Falling back to text prompts since the picker isn't available.)")
                    target_input = ask_folder_or_zip_choice()
                ext_input, min_size = ask_filters()
                search_term = input("Search a folder/file name now? (leave blank to skip): ").strip() or None
        else:
            # Subsequent runs: ask next action using the GUI Yes/No/Exit dialog
            next_action = ask_next_action_gui()
            if next_action == "exit":
                print("Exiting scanner. Goodbye!")
                break

            target_input = pick_specific_path_gui(next_action)
            if not target_input:
                print(f"(Falling back to text prompts to pick a {next_action}.)")
                target_input = ask_specific_path_cli(next_action)

            ext_input, min_size = ask_filters()
            search_term = None  # We will enter interactive search loop anyway

        target = Path(target_input)
        ext_filter = normalize_extension(ext_input)

        is_zip = target.is_file() and target.suffix.lower() == ".zip"

        if not target.exists() or not (target.is_dir() or is_zip):
            print(f"Error: '{target_input}' is not a valid folder or .zip file.")
            logging.error("Invalid target path: %s", target_input)
            first_run = False
            target_input = None
            continue

        logging.info("Scan started - target: %s (%s)", target.resolve(), "zip" if is_zip else "folder")
        logging.info("Extension filter: %s | Min size: %s MB", ext_filter or "ALL", min_size)

        try:
            if is_zip:
                rows, folders_scanned, files_scanned, files_matched, errors, ext_stats, folder_stats = scan_zip(
                    str(target), ext_filter, min_size
                )
            else:
                rows, folders_scanned, files_scanned, files_matched, errors, ext_stats, folder_stats = scan_folder(
                    str(target), ext_filter, min_size
                )
            write_csv(rows, args.output)
            write_text_report(rows, folder_stats, target_input, folders_scanned, files_scanned, args.report)
        except zipfile.BadZipFile as err:
            logging.error("Not a valid zip file: %s", err)
            print(f"Error: '{target_input}' isn't a valid zip file - {err}")
            first_run = False
            target_input = None
            continue
        except PermissionError as err:
            logging.error("Permission denied: %s", err)
            print(f"Error: permission denied - {err}")
            first_run = False
            target_input = None
            continue
        except KeyboardInterrupt:
            logging.warning("Scan cancelled by user")
            print("\nScan cancelled.")
            sys.exit(1)

        logging.info("CSV written to %s", args.output)
        logging.info("Text report written to %s", args.report)
        logging.info("Scan finished successfully")

        print()
        print(f"Target          : {target_input} ({'zip' if is_zip else 'folder'})")
        print(f"Folders scanned : {folders_scanned}")
        print(f"Files scanned   : {files_scanned}")
        print(f"Files matched   : {files_matched}")
        print(f"Errors          : {errors}")
        print(f"CSV written to  : {args.output}")
        print(f"TXT written to  : {args.report}")
        print(f"Log written to  : {args.log}")

        print_and_log_summary(target_input, ext_stats, folder_stats, rows)

        if search_term:
            matches = search_rows(rows, search_term)
            print_search_results(search_term, matches)

        run_interactive_search(rows)

        target_input = None


def run_gui_mode(args):
    root = tk.Tk()
    app = ScannerApp(root, args)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(
        description="Scans a folder (or a .zip file) and writes a file inventory to CSV and TXT."
    )
    parser.add_argument("--path", help="Folder or .zip file to scan. If left out, the GUI dashboard opens.")
    parser.add_argument("--ext", help="Extension filter, e.g. .pdf (use * or leave out for all files)")
    parser.add_argument("--min-size", type=float, default=0.0, help="Minimum file size in MB (default 0)")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help=f"Output CSV path (default {DEFAULT_OUTPUT})")
    parser.add_argument("--report", default="report.txt", help="Output text report path (default report.txt)")
    parser.add_argument("--log", default=DEFAULT_LOG, help=f"Log file path (default {DEFAULT_LOG})")
    parser.add_argument("--search", help="Optional: initial search term to show only matching files in console")
    args = parser.parse_args()

    setup_logging(args.log)

    # If --path is explicitly provided, run CLI mode. Otherwise, launch GUI.
    if args.path:
        run_cli_mode(args)
    else:
        try:
            run_gui_mode(args)
        except Exception as e:
            print(f"(Could not load GUI - {e}. Falling back to CLI mode.)")
            run_cli_mode(args)


if __name__ == "__main__":
    main()