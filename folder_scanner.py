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


class ScannerApp:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.root.title("Folder & ZIP Inventory Scanner Dashboard")
        self.root.geometry("850x650")
        self.root.configure(bg="#f5f5f5")
        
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
        
        self.style.configure("TFrame", background="#f5f5f5")
        self.style.configure("TLabel", background="#f5f5f5", font=("Arial", 10))
        self.style.configure("Header.TLabel", font=("Arial", 11, "bold"))
        self.style.configure("Title.TLabel", font=("Arial", 14, "bold"), foreground="#2b2b2b", background="#f5f5f5")
        self.style.configure("TButton", font=("Arial", 10))
        
    def build_ui(self):
        # Main container
        main_frame = ttk.Frame(self.root, padding="15")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title Label
        title_lbl = ttk.Label(main_frame, text="Folder & ZIP Inventory Scanner", style="Title.TLabel")
        title_lbl.pack(anchor=tk.W, pady=(0, 10))
        
        # 1. Target Picker Frame
        picker_frame = ttk.LabelFrame(main_frame, text=" 1. Select Target (Folder or ZIP from your PC) ", padding="10")
        picker_frame.pack(fill=tk.X, pady=5)
        
        # Make row expandable
        picker_frame.columnconfigure(0, weight=1)
        
        target_entry = ttk.Entry(picker_frame, textvariable=self.target_path, state="readonly")
        target_entry.grid(row=0, column=0, columnspan=2, sticky="ew", padx=(0, 5))
        
        btn_folder = ttk.Button(picker_frame, text="Select Folder", command=self.on_select_folder)
        btn_folder.grid(row=0, column=2, padx=2)
        
        btn_zip = ttk.Button(picker_frame, text="Select ZIP File", command=self.on_select_zip)
        btn_zip.grid(row=0, column=3, padx=2)
        
        # 2. Options and Filters Frame
        options_frame = ttk.LabelFrame(main_frame, text=" 2. Options & Filters ", padding="10")
        options_frame.pack(fill=tk.X, pady=5)
        
        ttk.Label(options_frame, text="Extension Filter (e.g. .pdf or *):").grid(row=0, column=0, sticky=tk.W, padx=5, pady=5)
        ext_entry = ttk.Entry(options_frame, textvariable=self.ext_filter, width=15)
        ext_entry.grid(row=0, column=1, sticky=tk.W, padx=5, pady=5)
        
        ttk.Label(options_frame, text="Minimum Size (MB):").grid(row=0, column=2, sticky=tk.W, padx=20, pady=5)
        size_entry = ttk.Entry(options_frame, textvariable=self.min_size, width=10)
        size_entry.grid(row=0, column=3, sticky=tk.W, padx=5, pady=5)
        
        btn_scan = ttk.Button(options_frame, text="Scan & Generate Reports", command=self.run_scan)
        btn_scan.grid(row=0, column=4, padx=30, pady=5)
        
        # 3. Search and Dynamic Filtering Frame
        search_frame = ttk.Frame(main_frame, padding="5")
        search_frame.pack(fill=tk.X, pady=5)
        
        ttk.Label(search_frame, text="Search Files/Folders Dynamic Filter:").pack(side=tk.LEFT, padx=(0, 5))
        search_entry = ttk.Entry(search_frame, textvariable=self.search_query, width=40)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # 4. Results Notebook (Tabs)
        results_frame = ttk.Frame(main_frame)
        results_frame.pack(fill=tk.BOTH, expand=True, pady=5)
        
        self.notebook = ttk.Notebook(results_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        
        # Tab 1: Folders
        self.tab_folders = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_folders, text="  Folders Inventory  ")
        self.setup_folders_table()
        
        # Tab 2: Files
        self.tab_files = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_files, text="  Files Inventory  ")
        self.setup_files_table()
        
        # 5. Status / Log Info Frame at bottom
        self.status_frame = ttk.Frame(main_frame, relief=tk.SUNKEN, padding="3")
        self.status_frame.pack(fill=tk.X, pady=(5, 0))
        
        self.status_lbl = ttk.Label(self.status_frame, text="Ready. Select folder or zip file from your PC to start.", font=("Arial", 9))
        self.status_lbl.pack(side=tk.LEFT, padx=5)
        
        self.output_lbl = ttk.Label(self.status_frame, text="", font=("Arial", 9, "italic"))
        self.output_lbl.pack(side=tk.RIGHT, padx=5)

    def setup_folders_table(self):
        columns = ("folder_name", "files_count", "total_size")
        self.folders_tree = ttk.Treeview(self.tab_folders, columns=columns, show="headings")
        self.folders_tree.heading("folder_name", text="Folder Name")
        self.folders_tree.heading("files_count", text="Files Count")
        self.folders_tree.heading("total_size", text="Total Size (MB)")
        
        self.folders_tree.column("folder_name", width=400, anchor=tk.W)
        self.folders_tree.column("files_count", width=150, anchor=tk.CENTER)
        self.folders_tree.column("total_size", width=150, anchor=tk.E)
        
        scroll = ttk.Scrollbar(self.tab_folders, orient=tk.VERTICAL, command=self.folders_tree.yview)
        self.folders_tree.configure(yscrollcommand=scroll.set)
        
        self.folders_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def setup_files_table(self):
        columns = ("file_name", "extension", "size", "folder")
        self.files_tree = ttk.Treeview(self.tab_files, columns=columns, show="headings")
        self.files_tree.heading("file_name", text="File Name")
        self.files_tree.heading("extension", text="Extension")
        self.files_tree.heading("size", text="Size (MB)")
        self.files_tree.heading("folder", text="Parent Folder")
        
        self.files_tree.column("file_name", width=300, anchor=tk.W)
        self.files_tree.column("extension", width=80, anchor=tk.CENTER)
        self.files_tree.column("size", width=100, anchor=tk.E)
        self.files_tree.column("folder", width=250, anchor=tk.W)
        
        scroll = ttk.Scrollbar(self.tab_files, orient=tk.VERTICAL, command=self.files_tree.yview)
        self.files_tree.configure(yscrollcommand=scroll.set)
        
        self.files_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def on_select_folder(self):
        selected = filedialog.askdirectory(title="Select folder from PC to scan")
        if selected:
            self.target_path.set(selected)
            self.status_lbl.configure(text=f"Selected folder: {selected}")
            
    def on_select_zip(self):
        selected = filedialog.askopenfilename(
            title="Select ZIP file from PC to scan",
            filetypes=[("Zip files", "*.zip"), ("All files", "*.*")]
        )
        if selected:
            self.target_path.set(selected)
            self.status_lbl.configure(text=f"Selected ZIP file: {selected}")

    def run_scan(self):
        path = self.target_path.get().strip()
        if not path:
            messagebox.showerror("Error", "Please select a target folder or ZIP file first.")
            return
            
        ext_raw = self.ext_filter.get().strip()
        ext_filter = normalize_extension(ext_raw)
        
        try:
            min_size_val = float(self.min_size.get().strip())
        except ValueError:
            messagebox.showerror("Error", "Minimum size must be a valid number.")
            return
            
        target = Path(path)
        is_zip = target.is_file() and target.suffix.lower() == ".zip"
        
        if not target.exists() or not (target.is_dir() or is_zip):
            messagebox.showerror("Error", f"'{path}' is not a valid folder or .zip file.")
            return
            
        self.status_lbl.configure(text="Scanning... Please wait.")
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
            self.folders_scanned = folders_scanned
            self.files_scanned = files_scanned
            
            self.update_tables()
            
            total_size_mb = sum(row[2] for row in rows)
            self.status_lbl.configure(
                text=f"Scan Finished. Folders: {folders_scanned} | Files Matching: {len(rows)} | Total Size: {total_size_mb:.2f} MB"
            )
            self.output_lbl.configure(
                text=f"Saved reports: {self.args.output} and {self.args.report}"
            )
            
            logging.info("GUI scan finished successfully. Target: %s", path)
            print_and_log_summary(path, ext_stats, folder_stats, rows)
            
        except Exception as err:
            logging.error("GUI scan error: %s", err)
            messagebox.showerror("Error during scan", f"An error occurred: {err}")
            self.status_lbl.configure(text="Scan failed.")

    def update_tables(self):
        # Clear existing table data
        for item in self.folders_tree.get_children():
            self.folders_tree.delete(item)
        for item in self.files_tree.get_children():
            self.files_tree.delete(item)
            
        search_term = self.search_query.get().strip().lower()
        
        # 1. Filter and update folders table
        per_folder = build_folder_summary(self.folder_stats)
        for folder, count, size_mb in per_folder:
            if not search_term or search_term in folder.lower():
                self.folders_tree.insert("", tk.END, values=(folder, count, f"{size_mb:.2f}"))
                
        # 2. Filter and update files table
        for full_path, extension, size_mb, folder_label in self.all_rows:
            file_name = os.path.basename(full_path.split("::")[-1])
            if not search_term or (search_term in file_name.lower() or search_term in folder_label.lower()):
                self.files_tree.insert("", tk.END, values=(file_name, extension or "no ext", f"{size_mb:.2f}", folder_label))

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