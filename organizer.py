"""
File Organizer — sorts the files in a folder into category subfolders.

Preview what will move, then commit. Nothing is ever overwritten, and nothing
outside the folder you choose is touched.

Requires: pip install customtkinter
"""

import os
import queue
import shutil
import stat
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

CATEGORY_EXTENSIONS = {
    "Images": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic",
               ".bmp", ".tiff", ".svg", ".ico"),
    "Documents": (".pdf", ".txt", ".doc", ".docx", ".md", ".rtf", ".odt",
                  ".epub", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"),
    "Videos": (".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".m4v"),
    "Audio": (".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz"),
}

EXTENSION_MAP = {
    extension: category
    for category, extensions in CATEGORY_EXTENSIONS.items()
    for extension in extensions
}

# The script must never move itself, whatever it has been renamed to.
IGNORED_FILES = {os.path.basename(__file__).lower()}

# (light, dark) pairs. CustomTkinter only repaints a widget on a theme switch
# when its color was given as a tuple, so every color here has to be one.
PALETTE = {
    "window":     ("#E8EBF1", "#12151C"),
    "surface":    ("#F1F3F8", "#171B24"),
    "row":        ("#F1F3F8", "#1A1F2B"),
    "input":      ("#E3E7EF", "#0F1219"),
    "text":       ("#1B1F2A", "#F1F3F7"),
    "text_soft":  ("#3A4252", "#B7BFCF"),
    "text_muted": ("#545C6D", "#94A0B8"),
    "btn_soft":   ("#DBE0EA", "#232A38"),
    "btn_hover":  ("#CAD1DE", "#2C3547"),
}

# Accent + soft badge color per category, so the preview list reads at a glance.
CATEGORY_STYLE = {
    "Images":    {"fg": ("#1D4ED8", "#7DABF8"), "bg": ("#D3E4FB", "#132241")},
    "Documents": {"fg": ("#7E22CE", "#C79BF5"), "bg": ("#EADCF9", "#241338")},
    "Videos":    {"fg": ("#BE123C", "#F98BA1"), "bg": ("#FBDAE1", "#3A1420")},
    "Audio":     {"fg": ("#046B4E", "#5FD0A6"), "bg": ("#CFEDDF", "#0E2A22")},
    "Archives":  {"fg": ("#A64B07", "#F0B45E"), "bg": ("#F6E7D1", "#2E2113")},
    "Other":     {"fg": ("#475569", "#A9B4C4"), "bg": ("#DEE3EB", "#1E2532")},
}

# Filenames longer than this are ellipsized in the preview list.
NAME_LIMIT = 48

# A preview row costs about 9ms to build — CustomTkinter draws every widget on
# its own canvas. Past this many the list is summarized instead, and the rows
# that are shown get built a few at a time so the window never locks up.
# Neither limit affects the move itself: every planned file is still organized.
PREVIEW_LIMIT = 100
RENDER_CHUNK = 10

# How often the main thread checks on a running move, in milliseconds.
POLL_MS = 50

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")


def categorize(filename):
    """Return the category folder name for a given filename."""
    _, extension = os.path.splitext(filename)
    return EXTENSION_MAP.get(extension.lower(), "Other")


def unsafe_reason(folder_path):
    """
    Say why folder_path is a bad place to reorganize, or None if it is fine.
    A drive root or the Windows/Program Files trees is never what someone means,
    and shuffling files there can break the system.
    """
    resolved = os.path.abspath(folder_path)
    if os.path.dirname(resolved) == resolved:
        return "a drive root"

    protected = (
        os.environ.get("SystemRoot"),
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramData"),
    )
    target = os.path.normcase(resolved)
    for base in protected:
        if not base:
            continue
        base = os.path.normcase(os.path.abspath(base))
        if target == base or target.startswith(base + os.sep):
            return "a system folder"
    return None


def is_hidden(entry):
    """True for dotfiles and, on Windows, for hidden or system files."""
    if entry.name.startswith("."):
        return True
    if os.name != "nt":
        return False
    try:
        attributes = entry.stat().st_file_attributes
    except OSError:
        return False
    return bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def unique_destination(dest_dir, filename, reserved):
    """
    Return a path inside dest_dir that no existing file — and no earlier entry in
    this plan — already claims, adding " (n)" to the name as needed.

    reserved holds the paths handed out so far. Without it, a folder containing
    both "photo.jpg" and "photo (1).jpg" would send both to the same place, since
    at planning time neither move has happened yet.
    """
    stem, extension = os.path.splitext(filename)
    candidate = os.path.join(dest_dir, filename)
    counter = 1
    while os.path.exists(candidate) or candidate.lower() in reserved:
        candidate = os.path.join(dest_dir, f"{stem} ({counter}){extension}")
        counter += 1
    reserved.add(candidate.lower())
    return candidate


def scan_folder(folder_path):
    """
    Look at every file in folder_path (not subfolders) and return a list of
    (filename, category, destination) tuples. Does not move anything.
    """
    results = []
    reserved = set()

    with os.scandir(folder_path) as entries:
        for entry in sorted(entries, key=lambda item: item.name.lower()):
            if not entry.is_file():
                continue
            if entry.name.lower() in IGNORED_FILES or is_hidden(entry):
                continue
            category = categorize(entry.name)
            dest_dir = os.path.join(folder_path, category)
            destination = unique_destination(dest_dir, entry.name, reserved)
            results.append((entry.name, category, destination))

    return results


def organize_folder(folder_path, planned_files, on_progress=None):
    """
    Actually move the files. planned_files is the (filename, category, destination)
    list produced by scan_folder, so the preview and the real move always agree.
    on_progress, when given, is called with (files_done, total) after each file.
    Returns (moved_count, categories_used_count, failures), where failures is a
    list of (filename, reason) for everything left untouched.

    Touches only the filesystem, so it is safe to run off the main thread.
    """
    moved_count = 0
    categories_used = set()
    failures = []
    created_dirs = set()
    # Every planned destination is spoken for, including files that have not
    # moved yet, so a late collision can never be handed someone else's slot.
    reserved = {destination.lower() for _, _, destination in planned_files}
    total = len(planned_files)

    for index, (filename, category, destination) in enumerate(planned_files, start=1):
        src = os.path.join(folder_path, filename)
        if os.path.isfile(src):  # it may have been removed since the preview
            dest_dir = os.path.dirname(destination)
            try:
                if not os.path.isdir(dest_dir):
                    os.makedirs(dest_dir, exist_ok=True)
                    created_dirs.add(dest_dir)
                if os.path.exists(destination):
                    # Something landed here since the preview — pick a fresh name.
                    destination = unique_destination(dest_dir, filename, reserved)
                shutil.move(src, destination)
            except OSError as error:
                failures.append((filename, error.strerror or str(error)))
                # shutil.move falls back to copy-then-delete when rename fails.
                # For a file locked by another program the copy succeeds and only
                # the delete fails, leaving the file in both places. Nothing was
                # at destination before this attempt, so it is ours to undo.
                if os.path.exists(src) and os.path.exists(destination):
                    try:
                        os.remove(destination)
                    except OSError:
                        pass
            else:
                categories_used.add(category)
                moved_count += 1

        if on_progress:
            on_progress(index, total)

    # A category folder we created but never filled is just clutter. rmdir only
    # succeeds on an empty directory, which is exactly the test we want.
    for directory in created_dirs:
        try:
            os.rmdir(directory)
        except OSError:
            pass

    return moved_count, len(categories_used), failures


def shorten(text, limit=NAME_LIMIT):
    """Middle-ellipsize a long name — CTkLabel does not truncate on its own."""
    if len(text) <= limit:
        return text
    keep = limit - 1
    head = keep // 2
    return f"{text[:head]}…{text[len(text) - (keep - head):]}"


def describe_destination(folder_path, filename, category, destination):
    """
    Short label for where a file lands. The category folder is enough when the
    name is unchanged; a collision rename shows the full new path instead.
    """
    if os.path.basename(destination) == filename:
        return f"{category}/"
    return os.path.relpath(destination, folder_path).replace(os.sep, "/")


class FileRow(ctk.CTkFrame):
    """One row in the preview list: filename on the left, destination on the right."""

    def __init__(self, master, filename, category, destination_label, **kwargs):
        super().__init__(master, fg_color=PALETTE["row"], corner_radius=8, **kwargs)
        style = CATEGORY_STYLE.get(category, CATEGORY_STYLE["Other"])

        self.grid_columnconfigure(0, weight=1)

        name_label = ctk.CTkLabel(
            self, text=shorten(filename), anchor="w",
            text_color=PALETTE["text"], font=ctk.CTkFont(size=14),
        )
        name_label.grid(row=0, column=0, sticky="w", padx=(12, 8), pady=8)

        badge = ctk.CTkLabel(
            self,
            text=f"  {destination_label}  ",  # CTkLabel has no inner padding
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=style["fg"],
            fg_color=style["bg"],
            corner_radius=6,
            height=24,
        )
        badge.grid(row=0, column=1, sticky="e", padx=12, pady=6)


class OrganizerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("File Organizer")
        self.geometry("660x580")
        self.minsize(560, 440)
        self.configure(fg_color=PALETTE["window"])

        self.folder_path = tk.StringVar()
        self.planned_files = []
        self.previewed_folder = None
        self.row_widgets = []
        self._render_job = None

        self._build_layout()
        # Editing the path makes any existing preview stale, so watch it.
        self.folder_path.trace_add("write", self._invalidate_plan)

    # ---------- layout ----------

    def _build_layout(self):
        self.grid_columnconfigure(0, weight=1)

        # Header
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(24, 8))
        header.grid_columnconfigure(0, weight=1)

        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            titles, text="File Organizer", text_color=PALETTE["text"],
            font=ctk.CTkFont(size=22, weight="bold"),
        ).pack(anchor="w")
        ctk.CTkLabel(
            titles, text="Sort a folder's files into tidy category subfolders.",
            font=ctk.CTkFont(size=13), text_color=PALETTE["text_muted"],
        ).pack(anchor="w", pady=(2, 0))

        self.theme_toggle = ctk.CTkSegmentedButton(
            header, values=["Light", "Dark"], width=150, height=32,
            font=ctk.CTkFont(size=12), command=self.change_theme,
        )
        self.theme_toggle.set("Light")
        self.theme_toggle.grid(row=0, column=1, sticky="e", padx=(12, 0))

        # Folder picker
        picker = ctk.CTkFrame(self, fg_color=PALETTE["surface"], corner_radius=10)
        picker.grid(row=1, column=0, sticky="ew", padx=24, pady=8)
        picker.grid_columnconfigure(0, weight=1)

        self.folder_entry = ctk.CTkEntry(
            picker, textvariable=self.folder_path,
            placeholder_text="Choose a folder to organize...",
            placeholder_text_color=PALETTE["text_muted"],
            text_color=PALETTE["text"],
            height=38, border_width=0, fg_color=PALETTE["input"],
        )
        self.folder_entry.grid(row=0, column=0, sticky="ew", padx=(10, 8), pady=10)

        self.browse_btn = ctk.CTkButton(
            picker, text="Browse", width=90, height=38,
            command=self.browse_folder,
        )
        self.browse_btn.grid(row=0, column=1, padx=(0, 10), pady=10)

        # Action buttons
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=24, pady=(4, 8))

        self.preview_btn = ctk.CTkButton(
            actions, text="Preview", height=36, width=120,
            fg_color=PALETTE["btn_soft"], hover_color=PALETTE["btn_hover"],
            text_color=PALETTE["text"],
            command=self.preview,
        )
        self.preview_btn.pack(side="left")

        self.organize_btn = ctk.CTkButton(
            actions, text="Organize", height=36, width=120,
            state="disabled",
            command=self.organize,
        )
        self.organize_btn.pack(side="left", padx=(10, 0))

        self.progress = ctk.CTkProgressBar(actions, width=160)
        self.progress.set(0)
        # Placed on demand in organize(), so it stays hidden until a run starts.

        # Preview list
        list_label = ctk.CTkLabel(
            self, text="FILES FOUND", font=ctk.CTkFont(size=12, weight="bold"),
            text_color=PALETTE["text_muted"],
        )
        list_label.grid(row=3, column=0, sticky="nw", padx=26, pady=(6, 0))

        self.scroll_frame = ctk.CTkScrollableFrame(
            self, fg_color=PALETTE["window"],
        )
        self.scroll_frame.grid(row=4, column=0, sticky="nsew", padx=24, pady=(4, 10))
        self.grid_rowconfigure(4, weight=1)
        self.scroll_frame.grid_columnconfigure(0, weight=1)

        self.empty_label = ctk.CTkLabel(
            self.scroll_frame, text="Pick a folder and click Preview to see what's inside.",
            text_color=PALETTE["text_muted"], font=ctk.CTkFont(size=13),
        )
        self.empty_label.grid(row=0, column=0, pady=30)

        # Status bar
        self.status_var = tk.StringVar(value="No folder selected yet.")
        status_bar = ctk.CTkFrame(self, fg_color=PALETTE["surface"], corner_radius=10, height=44)
        status_bar.grid(row=5, column=0, sticky="ew", padx=24, pady=(0, 24))
        status_bar.grid_propagate(False)
        ctk.CTkLabel(
            status_bar, textvariable=self.status_var, text_color=PALETTE["text_soft"],
            font=ctk.CTkFont(size=13),
        ).pack(side="left", padx=14, pady=10)

    # ---------- helpers ----------

    def _clear_rows(self):
        self._cancel_render()
        for widget in self.row_widgets:
            widget.destroy()
        self.row_widgets = []

    def _cancel_render(self):
        """Stop a half-drawn list so a new preview cannot interleave with it."""
        if self._render_job is not None:
            self.after_cancel(self._render_job)
            self._render_job = None

    def _show_empty(self, text):
        self.empty_label.configure(text=text)
        self.empty_label.grid(row=0, column=0, pady=30)

    def _invalidate_plan(self, *_):
        """Drop a preview that no longer matches the path in the entry box."""
        self.planned_files = []
        self.previewed_folder = None
        self.organize_btn.configure(state="disabled")
        self._clear_rows()
        self._show_empty("Click Preview to see what will move.")

    def _render_rows(self, folder, planned_files):
        self._clear_rows()
        self.empty_label.grid_forget()

        if not planned_files:
            self._show_empty("No organizable files found in this folder.")
            return

        self._render_chunk(folder, planned_files[:PREVIEW_LIMIT], 0, len(planned_files))

    def _render_chunk(self, folder, shown, start, total):
        """Build RENDER_CHUNK rows, then yield to Tk before building the next."""
        end = min(start + RENDER_CHUNK, len(shown))
        for i in range(start, end):
            filename, category, destination = shown[i]
            label = describe_destination(folder, filename, category, destination)
            row = FileRow(self.scroll_frame, filename, category, label)
            row.grid(row=i, column=0, sticky="ew", pady=3, padx=2)
            self.row_widgets.append(row)

        if end < len(shown):
            self._render_job = self.after(1, self._render_chunk, folder, shown, end, total)
            return

        self._render_job = None
        remaining = total - len(shown)
        if remaining:
            note = ctk.CTkLabel(
                self.scroll_frame,
                text=f"+ {remaining} more not listed — all {total} will be moved.",
                text_color=PALETTE["text_muted"], font=ctk.CTkFont(size=12),
            )
            note.grid(row=len(shown), column=0, pady=(10, 4))
            self.row_widgets.append(note)

    def _report_failures(self, failures):
        shown = failures[:10]
        lines = [f"• {name} — {reason}" for name, reason in shown]
        if len(failures) > len(shown):
            lines.append(f"...and {len(failures) - len(shown)} more.")
        messagebox.showwarning(
            "Some files could not be moved",
            "These files were left where they are:\n\n" + "\n".join(lines),
            parent=self,
        )

    def _set_busy(self, busy):
        """Lock the controls that must not fire while a move is in flight."""
        state = "disabled" if busy else "normal"
        self.browse_btn.configure(state=state)
        self.preview_btn.configure(state=state)
        self.folder_entry.configure(state=state)
        # Organize only re-enables after a fresh preview, never here.
        self.organize_btn.configure(state="disabled")

    # ---------- actions ----------

    def change_theme(self, choice):
        ctk.set_appearance_mode(choice.lower())

    def browse_folder(self):
        selected = filedialog.askdirectory()
        if selected:
            self.folder_path.set(selected)  # the trace clears the stale preview
            self.status_var.set("Folder selected. Click Preview to continue.")

    def preview(self):
        folder = self.folder_path.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showerror(
                "Invalid folder", "Please choose a valid folder first.", parent=self,
            )
            return

        reason = unsafe_reason(folder)
        if reason:
            messagebox.showerror(
                "Folder not allowed",
                f"{folder}\n\nThis is {reason}. Choose a folder of your own files instead.",
                parent=self,
            )
            return

        try:
            planned_files = scan_folder(folder)
        except OSError as error:
            messagebox.showerror(
                "Could not read folder",
                f"{folder}\n\n{error.strerror or error}",
                parent=self,
            )
            return

        self.planned_files = planned_files
        self.previewed_folder = folder
        self._render_rows(folder, planned_files)

        if not planned_files:
            self.status_var.set("No organizable files found in this folder.")
            self.organize_btn.configure(state="disabled")
            return

        self.status_var.set(
            f"Found {len(planned_files)} file(s). Review above, then click Organize."
        )
        self.organize_btn.configure(state="normal")

    def organize(self):
        folder = self.previewed_folder
        if not folder or not self.planned_files:
            messagebox.showinfo("Nothing to do", "Run Preview first.", parent=self)
            return
        if not os.path.isdir(folder):
            messagebox.showerror(
                "Folder unavailable",
                f"{folder}\n\nThis is no longer a folder. Run Preview again.",
                parent=self,
            )
            return

        confirm = messagebox.askyesno(
            "Confirm move",
            f"Move {len(self.planned_files)} file(s) into subfolders now?\n"
            "This cannot be undone automatically.",
            parent=self,
        )
        if not confirm:
            return

        planned = self.planned_files
        updates = queue.Queue()

        self._set_busy(True)
        self.progress.pack(side="left", padx=(14, 0))
        self.progress.set(0)
        self.status_var.set(f"Moving 0 of {len(planned)}...")

        def worker():
            """Runs off the main thread — it may only talk through the queue."""
            try:
                result = organize_folder(
                    folder, planned,
                    on_progress=lambda done, total: updates.put(("progress", done, total)),
                )
            except Exception as error:  # a crash here must not kill the window
                updates.put(("error", error))
            else:
                updates.put(("done", result))

        threading.Thread(target=worker, daemon=True).start()
        self.after(POLL_MS, self._poll_organize, updates)

    def _poll_organize(self, updates):
        """Drain the worker's queue on the main thread, where Tk calls are legal."""
        try:
            while True:
                message = updates.get_nowait()
                if message[0] == "progress":
                    _, done, total = message
                    self.progress.set(done / total if total else 1)
                    self.status_var.set(f"Moving {done} of {total}...")
                elif message[0] == "done":
                    self._finish_organize(*message[1])
                    return
                else:
                    self._abort_organize(message[1])
                    return
        except queue.Empty:
            pass
        self.after(POLL_MS, self._poll_organize, updates)

    def _finish_organize(self, moved_count, folder_count, failures):
        self.progress.set(1)
        self.after(400, self.progress.pack_forget)
        self._set_busy(False)

        self._clear_rows()
        self.planned_files = []
        self._show_empty("All done! Click Preview to check another run.")

        if failures:
            self._report_failures(failures)
            self.status_var.set(
                f"Organized {moved_count} file(s) into {folder_count} folder(s) · "
                f"{len(failures)} skipped."
            )
        else:
            self.status_var.set(
                f"Organized {moved_count} file(s) into {folder_count} folder(s)!"
            )

    def _abort_organize(self, error):
        self.progress.pack_forget()
        self._set_busy(False)
        self.planned_files = []
        messagebox.showerror(
            "Organize failed",
            f"The move stopped unexpectedly:\n\n{error}",
            parent=self,
        )
        self.status_var.set("Organize failed. Run Preview again.")


if __name__ == "__main__":
    app = OrganizerApp()
    app.mainloop()
