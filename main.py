# -*- coding: utf-8 -*-
"""
Auto Backup
----------------
برنامج بواجهة رسومية لعمل نسخ احتياطية تلقائية لملفين من أي نوع (STL, DOCX, XLSX, أي امتداد).
- يراقب الملفين فورًا لأي تعديل ويعمل نسخة احتياطية فورية.
- يعمل نسخة احتياطية كل 30 دقيقة كأمان إضافي.
- ينظم النسخ في فولدرات حسب الشهر ثم اليوم.
- يقدر يشتغل تلقائي مع بدء تشغيل الويندوز.
"""

import json
import os
import shutil
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

try:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError:
    print("مكتبة watchdog غير مثبتة. شغّل: pip install watchdog")
    sys.exit(1)

APP_NAME = "STLAutoBackup"
CHECK_INTERVAL_SECONDS = 30 * 60  # نص ساعة
DEBOUNCE_SECONDS = 2.0  # تأخير بسيط بعد أي تعديل قبل عمل النسخة (لتفادي نسخ متكررة لنفس الحفظة)

APPDATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CONFIG_PATH = os.path.join(APPDATA_DIR, "config.json")
LOG_PATH = os.path.join(APPDATA_DIR, "activity.log")


# ------------------------- إدارة الإعدادات ------------------------- #

class ConfigManager:
    def __init__(self):
        os.makedirs(APPDATA_DIR, exist_ok=True)
        self.data = {
            "file1": "",
            "file2": "",
            "backup_root": "",
            "autostart": False,
        }
        self.load()

    def load(self):
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    self.data.update(json.load(f))
            except Exception:
                pass

    def save(self):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def is_ready(self):
        return bool(self.data["file1"]) and bool(self.data["file2"]) and bool(self.data["backup_root"])


# ------------------------- تسجيل النشاط (Log) ------------------------- #

def log_event(message, callback=None):
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    if callback:
        callback(line)


# ------------------------- منطق النسخ الاحتياطي ------------------------- #

def backup_file(src_path, backup_root, log_callback=None):
    """ينسخ الملف لمجلد <backup_root>\\<YYYY-MM>\\<YYYY-MM-DD>\\filename (استبدال لو موجود)."""
    if not os.path.isfile(src_path):
        log_event(f"تحذير: الملف غير موجود حاليًا: {src_path}", log_callback)
        return False
    today = datetime.now()
    month_folder = today.strftime("%Y-%m")
    day_folder = today.strftime("%Y-%m-%d")
    dest_dir = os.path.join(backup_root, month_folder, day_folder)
    os.makedirs(dest_dir, exist_ok=True)
    dest_path = os.path.join(dest_dir, os.path.basename(src_path))
    try:
        shutil.copy2(src_path, dest_path)
        log_event(f"تم عمل نسخة احتياطية: {os.path.basename(src_path)} -> {dest_path}", log_callback)
        return True
    except Exception as e:
        log_event(f"خطأ أثناء نسخ {src_path}: {e}", log_callback)
        return False


class DebouncedFileHandler(FileSystemEventHandler):
    """يراقب فولدر ويعمل باك أب فوري (مع تأخير بسيط) عند تعديل أحد الملفين المستهدفين."""

    def __init__(self, target_filenames, on_change_callback):
        super().__init__()
        # نخزن أسماء الملفات (مش المسار الكامل) عشان نقارن بيها أحداث الفولدر
        self.target_filenames = {os.path.basename(p) for p in target_filenames}
        self.on_change_callback = on_change_callback
        self._timers = {}
        self._lock = threading.Lock()

    def _schedule(self, filename):
        with self._lock:
            existing = self._timers.get(filename)
            if existing:
                existing.cancel()
            timer = threading.Timer(DEBOUNCE_SECONDS, self.on_change_callback, args=(filename,))
            timer.daemon = True
            self._timers[filename] = timer
            timer.start()

    def _handle_event(self, path):
        filename = os.path.basename(path)
        if filename in self.target_filenames:
            self._schedule(filename)

    def on_modified(self, event):
        if not event.is_directory:
            self._handle_event(event.src_path)

    def on_created(self, event):
        if not event.is_directory:
            self._handle_event(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self._handle_event(event.dest_path)


class BackupManager:
    """يدير المراقبة الفورية + الفحص الدوري لكل 30 دقيقة."""

    def __init__(self, file1, file2, backup_root, log_callback=None):
        self.file1 = file1
        self.file2 = file2
        self.backup_root = backup_root
        self.log_callback = log_callback
        self.observer = None
        self._periodic_thread = None
        self._stop_event = threading.Event()
        self.running = False

    def _on_file_changed(self, filename):
        for path in (self.file1, self.file2):
            if os.path.basename(path) == filename:
                backup_file(path, self.backup_root, self.log_callback)

    def _periodic_loop(self):
        while not self._stop_event.wait(CHECK_INTERVAL_SECONDS):
            log_event("فحص دوري (كل 30 دقيقة)...", self.log_callback)
            backup_file(self.file1, self.backup_root, self.log_callback)
            backup_file(self.file2, self.backup_root, self.log_callback)

    def start(self):
        if self.running:
            return
        # نسخة فورية أول ما نبدأ
        backup_file(self.file1, self.backup_root, self.log_callback)
        backup_file(self.file2, self.backup_root, self.log_callback)

        # مراقبة الفولدرات اللي فيها الملفين (ممكن يكونوا نفس الفولدر أو مختلفين)
        folders = {os.path.dirname(self.file1), os.path.dirname(self.file2)}
        handler = DebouncedFileHandler([self.file1, self.file2], self._on_file_changed)
        self.observer = Observer()
        for folder in folders:
            if folder and os.path.isdir(folder):
                self.observer.schedule(handler, folder, recursive=False)
        self.observer.start()

        # فحص دوري في خيط منفصل
        self._stop_event.clear()
        self._periodic_thread = threading.Thread(target=self._periodic_loop, daemon=True)
        self._periodic_thread.start()

        self.running = True
        log_event("بدأت المراقبة.", self.log_callback)

    def stop(self):
        if not self.running:
            return
        if self.observer:
            self.observer.stop()
            self.observer.join(timeout=3)
            self.observer = None
        self._stop_event.set()
        self.running = False
        log_event("تم إيقاف المراقبة.", self.log_callback)


# ------------------------- التشغيل التلقائي مع الويندوز ------------------------- #

def get_current_exe_command():
    """يرجع الأمر اللي هيتسجل في Registry عشان يشغل البرنامج مع بدء الويندوز."""
    if getattr(sys, "frozen", False):
        # البرنامج شغال كملف exe (بعد التحويل بـ PyInstaller)
        return f'"{sys.executable}" --autostart'
    else:
        # شغال كسكريبت بايثون عادي (وضع التطوير)
        script_path = os.path.abspath(__file__)
        return f'"{sys.executable}" "{script_path}" --autostart'


def set_windows_autostart(enable):
    try:
        import winreg
    except ImportError:
        return False, "هذه الميزة تعمل على Windows فقط."

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_current_exe_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True, ""
    except Exception as e:
        return False, str(e)


# ------------------------- الواجهة الرسومية ------------------------- #

class App(tk.Tk):
    def __init__(self, start_minimized=False):
        super().__init__()
        self.title("النسخ الاحتياطي التلقائي للملفات")
        self.geometry("640x480")
        self.resizable(False, False)

        self.config_manager = ConfigManager()
        self.backup_manager = None

        self.file1_var = tk.StringVar(value=self.config_manager.data["file1"])
        self.file2_var = tk.StringVar(value=self.config_manager.data["file2"])
        self.backup_root_var = tk.StringVar(value=self.config_manager.data["backup_root"])
        self.autostart_var = tk.BooleanVar(value=self.config_manager.data["autostart"])
        self.status_var = tk.StringVar(value="الحالة: متوقف")

        self._build_ui()

        if start_minimized:
            self.iconify()

        # لو الإعدادات مكتملة من قبل، شغّل المراقبة تلقائيًا
        if self.config_manager.is_ready():
            self.start_monitoring(silent=True)

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------- بناء الواجهة ---------- #
    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=10, pady=10)

        ttk.Label(frame, text="الملف الأول:").grid(row=0, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.file1_var, width=55).grid(row=0, column=1, **pad)
        ttk.Button(frame, text="اختيار...", command=lambda: self._browse_file(self.file1_var)).grid(row=0, column=2, **pad)

        ttk.Label(frame, text="الملف الثاني:").grid(row=1, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.file2_var, width=55).grid(row=1, column=1, **pad)
        ttk.Button(frame, text="اختيار...", command=lambda: self._browse_file(self.file2_var)).grid(row=1, column=2, **pad)

        ttk.Label(frame, text="فولدر النسخ الاحتياطية:").grid(row=2, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.backup_root_var, width=55).grid(row=2, column=1, **pad)
        ttk.Button(frame, text="اختيار...", command=self._browse_folder).grid(row=2, column=2, **pad)

        ttk.Checkbutton(
            frame, text="تشغيل تلقائي مع بدء تشغيل الويندوز",
            variable=self.autostart_var, command=self._toggle_autostart
        ).grid(row=3, column=0, columnspan=3, sticky="w", **pad)

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=4, column=0, columnspan=3, pady=10)
        self.toggle_btn = ttk.Button(btn_frame, text="بدء المراقبة", command=self.toggle_monitoring)
        self.toggle_btn.pack(side="left", padx=5)
        ttk.Button(btn_frame, text="حفظ الإعدادات", command=self.save_settings).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="نسخة احتياطية الآن", command=self.backup_now).pack(side="left", padx=5)

        ttk.Label(frame, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).grid(
            row=5, column=0, columnspan=3, sticky="w", **pad
        )

        ttk.Label(frame, text="سجل النشاط:").grid(row=6, column=0, columnspan=3, sticky="w", padx=10)
        self.log_box = tk.Text(frame, height=14, width=78, state="disabled")
        self.log_box.grid(row=7, column=0, columnspan=3, padx=10, pady=5)

    # ---------- أحداث الواجهة ---------- #
    def _browse_file(self, var):
        path = filedialog.askopenfilename(title="اختر الملف (أي نوع)", filetypes=[("All files", "*.*")])
        if path:
            var.set(path)
            self.save_settings(silent=True)

    def _browse_folder(self):
        path = filedialog.askdirectory(title="اختر فولدر النسخ الاحتياطية")
        if path:
            self.backup_root_var.set(path)
            self.save_settings(silent=True)

    def _toggle_autostart(self):
        enable = self.autostart_var.get()
        ok, err = set_windows_autostart(enable)
        if not ok:
            messagebox.showerror("خطأ", f"تعذر تعديل إعداد التشغيل التلقائي:\n{err}")
            self.autostart_var.set(not enable)
            return
        self.save_settings(silent=True)

    def _append_log(self, line):
        def _do():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.after(0, _do)

    def save_settings(self, silent=False):
        self.config_manager.data["file1"] = self.file1_var.get().strip()
        self.config_manager.data["file2"] = self.file2_var.get().strip()
        self.config_manager.data["backup_root"] = self.backup_root_var.get().strip()
        self.config_manager.data["autostart"] = self.autostart_var.get()
        self.config_manager.save()
        if not silent:
            messagebox.showinfo("تم", "تم حفظ الإعدادات.")

    def backup_now(self):
        f1, f2, root = self.file1_var.get(), self.file2_var.get(), self.backup_root_var.get()
        if not (f1 and f2 and root):
            messagebox.showwarning("بيانات ناقصة", "من فضلك اختر الملفين وفولدر النسخ الاحتياطية أولاً.")
            return
        backup_file(f1, root, self._append_log)
        backup_file(f2, root, self._append_log)

    def toggle_monitoring(self):
        if self.backup_manager and self.backup_manager.running:
            self.stop_monitoring()
        else:
            self.start_monitoring()

    def start_monitoring(self, silent=False):
        f1, f2, root = self.file1_var.get(), self.file2_var.get(), self.backup_root_var.get()
        if not (f1 and f2 and root):
            if not silent:
                messagebox.showwarning("بيانات ناقصة", "من فضلك اختر الملفين وفولدر النسخ الاحتياطية أولاً.")
            return
        if not os.path.isfile(f1) or not os.path.isfile(f2):
            if not silent:
                messagebox.showwarning("تنبيه", "تأكد أن مسارات الملفين صحيحة وموجودة.")
            return
        self.save_settings(silent=True)
        self.backup_manager = BackupManager(f1, f2, root, self._append_log)
        self.backup_manager.start()
        self.status_var.set("الحالة: يعمل ✔")
        self.toggle_btn.config(text="إيقاف المراقبة")

    def stop_monitoring(self):
        if self.backup_manager:
            self.backup_manager.stop()
        self.status_var.set("الحالة: متوقف")
        self.toggle_btn.config(text="بدء المراقبة")

    def on_close(self):
        # نسيب المراقبة شغالة في الخلفية، ونخفي النافذة بس (زي التصغير للـ tray)
        self.withdraw()
        # بدل الإغلاق الكامل، نصغر النافذة (تظل شغالة في الخلفية طول ما البروسيس شغال)
        # لو تحب إغلاق كامل بدل الإخفاء، استبدل السطر اللي فوق بـ: self.destroy()


def main():
    start_minimized = "--autostart" in sys.argv
    app = App(start_minimized=start_minimized)
    app.mainloop()


if __name__ == "__main__":
    main()
