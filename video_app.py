#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
video_app.py - десктопное приложение для сборки роликов.

КАК ПОЛЬЗОВАТЬСЯ
  1. Положи video_app.py и make_videos.py В ОДНУ ПАПКУ (рядом можно положить fonts/Anton-Regular.ttf).
  2. Запусти:   python video_app.py
  3. В окне: добавь ролики кнопкой "Добавить видео...", выбери файл с шариками,
     баннер и папку для результата, нажми "Собрать ролики".

  Выбранные файлы запоминаются (video_app_settings.json рядом со скриптом),
  в следующий раз вводить их заново не нужно.

СУБТИТРЫ
  "Из файлов .srt / .json": для ролика.mp4 ищется ролика.srt или ролика.json рядом с ним.
  Если файла нет, ролик соберётся без субтитров (об этом будет строка в логе).
  "Распознавание речи" заработает после подключения функции transcribe() в make_videos.py.

ТРЕБОВАНИЯ: Python 3.8+ с tkinter (входит в обычную установку), ffmpeg в PATH.
"""

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SETTINGS_FILE = HERE / "video_app_settings.json"

try:
    import make_videos as mv
except Exception as exc:  # make_videos.py не найден рядом
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror(
        "Не найден make_videos.py",
        "Положи make_videos.py в одну папку с video_app.py.\n\n%s" % exc)
    sys.exit(1)

SPEED_MIN, SPEED_MAX = 1.0, 1.5   # допустимая скорость баннера

VIDEO_TYPES = [("Видео", "*.mp4 *.mov *.mkv *.webm *.m4v"), ("Все файлы", "*.*")]


class QueueWriter:
    """Перенаправляет print() из make_videos в окно лога."""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("log", s))

    def flush(self):
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Сборка роликов")
        self.geometry("860x760")
        self.minsize(740, 640)

        self.q = queue.Queue()
        self.stop_flag = threading.Event()
        self.worker = None
        self.videos = []
        self.last_dir = str(Path.home())

        self.ball_var = tk.StringVar()
        self.banner_var = tk.StringVar()
        self.out_var = tk.StringVar(value=str(HERE / "ready"))
        self.mode_var = tk.StringVar(value="files")
        self.split_var = tk.BooleanVar(value=False)
        self.size_var = tk.IntVar(value=mv.SUB_SIZE)
        self.y_var = tk.IntVar(value=mv.SUB_Y)
        self.speed_var = tk.DoubleVar(value=mv.BANNER_SPEED)
        self.status_var = tk.StringVar(value="Добавь ролики и нажми «Собрать ролики».")

        self._build()
        self._load_settings()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)

    # ------------------------------ интерфейс ------------------------------
    def _build(self):
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=2)
        root.rowconfigure(5, weight=3)

        # --- ролики ---
        f_vid = ttk.LabelFrame(root, text=" Ролики для обработки ", padding=8)
        f_vid.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        f_vid.columnconfigure(0, weight=1)
        f_vid.rowconfigure(0, weight=1)

        self.listbox = tk.Listbox(f_vid, selectmode=tk.EXTENDED, height=8, activestyle="none")
        sb = ttk.Scrollbar(f_vid, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        btns = ttk.Frame(f_vid)
        btns.grid(row=0, column=2, sticky="ns", padx=(10, 0))
        ttk.Button(btns, text="Добавить видео...", command=self.add_files).pack(fill="x", pady=2)
        ttk.Button(btns, text="Добавить папку...", command=self.add_folder).pack(fill="x", pady=2)
        ttk.Button(btns, text="Удалить выбранные", command=self.remove_selected).pack(fill="x", pady=2)
        ttk.Button(btns, text="Очистить список", command=self.clear_list).pack(fill="x", pady=2)
        self.count_label = ttk.Label(btns, text="Роликов: 0")
        self.count_label.pack(pady=(10, 0))

        # --- файлы шаблона ---
        f_files = ttk.LabelFrame(root, text=" Файлы шаблона ", padding=8)
        f_files.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        f_files.columnconfigure(1, weight=1)
        self._file_row(f_files, 0, "Видео с шариками:", self.ball_var, self.pick_ball)
        self._file_row(f_files, 1, "Баннер:", self.banner_var, self.pick_banner)
        self._file_row(f_files, 2, "Папка результата:", self.out_var, self.pick_out)
        ttk.Label(f_files, text="Скорость баннера:", width=18).grid(row=3, column=0, sticky="w", pady=3)
        spd = ttk.Frame(f_files)
        spd.grid(row=3, column=1, sticky="w", padx=6)
        ttk.Spinbox(spd, from_=SPEED_MIN, to=SPEED_MAX, increment=0.05, width=6, format="%.2f",
                    textvariable=self.speed_var).pack(side="left")
        ttk.Label(spd, text="x   (от 1.0 до 1.5; 1.0 = обычная скорость)").pack(side="left", padx=6)

        # --- субтитры ---
        f_sub = ttk.LabelFrame(root, text=" Субтитры ", padding=8)
        f_sub.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ttk.Radiobutton(f_sub, text="Без субтитров", value="none",
                        variable=self.mode_var).grid(row=0, column=0, sticky="w", columnspan=4)
        ttk.Radiobutton(f_sub, text="Из файлов .srt / .json рядом с видео (ролик.srt для ролик.mp4)",
                        value="files", variable=self.mode_var).grid(row=1, column=0, sticky="w", columnspan=4)
        ttk.Radiobutton(f_sub, text="Распознавание речи (заработает после подключения transcribe())",
                        value="asr", variable=self.mode_var).grid(row=2, column=0, sticky="w", columnspan=4)
        ttk.Checkbutton(f_sub, text="Разбивать фразы на слова по одному",
                        variable=self.split_var).grid(row=3, column=0, sticky="w", columnspan=4, pady=(4, 0))
        ttk.Label(f_sub, text="Размер:").grid(row=4, column=0, sticky="w", pady=(6, 0))
        ttk.Spinbox(f_sub, from_=40, to=300, width=6, textvariable=self.size_var).grid(
            row=4, column=1, sticky="w", pady=(6, 0))
        ttk.Label(f_sub, text="Позиция по вертикали (px):").grid(row=4, column=2, sticky="e", padx=(16, 4), pady=(6, 0))
        ttk.Spinbox(f_sub, from_=0, to=1900, width=6, textvariable=self.y_var).grid(
            row=4, column=3, sticky="w", pady=(6, 0))

        # --- управление ---
        f_ctl = ttk.Frame(root)
        f_ctl.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        self.btn_start = ttk.Button(f_ctl, text="Собрать ролики", command=self.start)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(f_ctl, text="Остановить после текущего", command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=8)
        ttk.Button(f_ctl, text="Открыть папку результата", command=self.open_out).pack(side="right")

        # --- прогресс ---
        f_prog = ttk.Frame(root)
        f_prog.grid(row=4, column=0, sticky="ew", pady=(0, 6))
        f_prog.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(f_prog, mode="determinate", maximum=1, value=0)
        self.progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(f_prog, textvariable=self.status_var).grid(row=1, column=0, sticky="w", pady=(3, 0))

        # --- лог ---
        f_log = ttk.LabelFrame(root, text=" Лог ", padding=6)
        f_log.grid(row=5, column=0, sticky="nsew")
        f_log.columnconfigure(0, weight=1)
        f_log.rowconfigure(0, weight=1)
        self.log = tk.Text(f_log, height=8, wrap="word", state="disabled")
        lsb = ttk.Scrollbar(f_log, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=lsb.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        lsb.grid(row=0, column=1, sticky="ns")

    def _file_row(self, parent, row, label, var, command):
        ttk.Label(parent, text=label, width=18).grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", padx=6)
        ttk.Button(parent, text="Выбрать...", command=command).grid(row=row, column=2)

    # ------------------------------ список роликов ------------------------------
    def _refresh_list(self):
        self.listbox.delete(0, tk.END)
        for p in self.videos:
            self.listbox.insert(tk.END, str(p))
        self.count_label.configure(text="Роликов: %d" % len(self.videos))

    def _add_paths(self, paths):
        have = set(str(p) for p in self.videos)
        for p in paths:
            p = Path(p)
            if str(p) not in have:
                self.videos.append(p)
                have.add(str(p))
        self._refresh_list()

    def add_files(self):
        files = filedialog.askopenfilenames(title="Выбери ролики", initialdir=self.last_dir,
                                            filetypes=VIDEO_TYPES)
        if files:
            self.last_dir = str(Path(files[0]).parent)
            self._add_paths(files)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Выбери папку с роликами", initialdir=self.last_dir)
        if folder:
            self.last_dir = folder
            found = mv.collect_inputs([folder])
            if not found:
                messagebox.showinfo("Пусто", "В этой папке нет видеофайлов.")
            self._add_paths(found)

    def remove_selected(self):
        idx = set(self.listbox.curselection())
        self.videos = [p for i, p in enumerate(self.videos) if i not in idx]
        self._refresh_list()

    def clear_list(self):
        self.videos = []
        self._refresh_list()

    # ------------------------------ выбор файлов ------------------------------
    def pick_ball(self):
        f = filedialog.askopenfilename(title="Видео с шариками", initialdir=self.last_dir,
                                       filetypes=VIDEO_TYPES)
        if f:
            self.ball_var.set(f)
            self.last_dir = str(Path(f).parent)

    def pick_banner(self):
        f = filedialog.askopenfilename(title="Баннер", initialdir=self.last_dir,
                                       filetypes=VIDEO_TYPES)
        if f:
            self.banner_var.set(f)
            self.last_dir = str(Path(f).parent)

    def pick_out(self):
        d = filedialog.askdirectory(title="Папка для готовых роликов", initialdir=self.last_dir)
        if d:
            self.out_var.set(d)

    def open_out(self):
        p = self.out_var.get().strip()
        if not p or not Path(p).exists():
            messagebox.showinfo("Нет папки", "Папка результата ещё не создана.")
            return
        if sys.platform.startswith("win"):
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])

    # ------------------------------ настройки ------------------------------
    def _load_settings(self):
        try:
            d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        self.ball_var.set(d.get("ball", ""))
        self.banner_var.set(d.get("banner", ""))
        self.out_var.set(d.get("out", self.out_var.get()))
        self.mode_var.set(d.get("mode", "files"))
        self.split_var.set(bool(d.get("split", False)))
        try:
            self.size_var.set(int(d.get("size", mv.SUB_SIZE)))
            self.y_var.set(int(d.get("y", mv.SUB_Y)))
        except Exception:
            pass
        try:
            self.speed_var.set(min(max(float(d.get("speed", mv.BANNER_SPEED)), SPEED_MIN), SPEED_MAX))
        except Exception:
            pass
        self.last_dir = d.get("last_dir", self.last_dir)

    def _save_settings(self):
        try:
            d = {"ball": self.ball_var.get(), "banner": self.banner_var.get(),
                 "out": self.out_var.get(), "mode": self.mode_var.get(),
                 "split": bool(self.split_var.get()), "last_dir": self.last_dir}
            try:
                d["size"] = int(self.size_var.get())
                d["y"] = int(self.y_var.get())
                d["speed"] = float(self.speed_var.get())
            except Exception:
                pass
            SETTINGS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------ запуск ------------------------------
    def start(self):
        if self.worker and self.worker.is_alive():
            return
        if not self.videos:
            messagebox.showwarning("Нет роликов", "Добавь хотя бы один ролик.")
            return
        ball = self.ball_var.get().strip()
        banner = self.banner_var.get().strip()
        out = self.out_var.get().strip()
        if not ball or not Path(ball).is_file():
            messagebox.showwarning("Нет шариков", "Выбери файл с видео шариков.")
            return
        if not banner or not Path(banner).is_file():
            messagebox.showwarning("Нет баннера", "Выбери файл баннера.")
            return
        if not out:
            messagebox.showwarning("Нет папки", "Выбери папку для результата.")
            return
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            messagebox.showerror(
                "Нет ffmpeg",
                "ffmpeg или ffprobe не найден в PATH.\nУстанови ffmpeg и перезапусти приложение.")
            return
        try:
            size = int(self.size_var.get())
            ypos = int(self.y_var.get())
        except Exception:
            messagebox.showwarning("Субтитры", "Размер и позиция субтитров должны быть числами.")
            return
        try:
            speed = float(self.speed_var.get())
            if not (SPEED_MIN <= speed <= SPEED_MAX):
                raise ValueError
        except Exception:
            messagebox.showwarning("Баннер", "Скорость баннера должна быть числом от %.1f до %.1f, например 1.3."
                                   % (SPEED_MIN, SPEED_MAX))
            return

        self._save_settings()
        cfg = {"ball": ball, "banner": banner, "out": out, "mode": self.mode_var.get(),
               "split": bool(self.split_var.get()), "size": size, "y": ypos, "speed": speed}
        files = list(self.videos)

        self.stop_flag.clear()
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.progress.configure(maximum=len(files), value=0)
        self.status_var.set("Запуск...")
        self._log("=== Старт: роликов %d ===\n" % len(files))

        self.worker = threading.Thread(target=self._work, args=(files, cfg), daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_flag.set()
        self.status_var.set("Остановлю после текущего ролика...")

    def _work(self, files, cfg):
        ok, bad = 0, 0
        try:
            args = Namespace(out=cfg["out"], ball=cfg["ball"], banner=cfg["banner"],
                             no_subs=(cfg["mode"] == "none"), subs_dir=None,
                             asr=(cfg["mode"] == "asr"), split_words=cfg["split"],
                             sub_size=cfg["size"], sub_y=cfg["y"], banner_speed=cfg["speed"])
            Path(cfg["out"]).mkdir(parents=True, exist_ok=True)
            with redirect_stdout(QueueWriter(self.q)):
                font_dir = mv.find_font_dir(None)
                for i, v in enumerate(files, 1):
                    if self.stop_flag.is_set():
                        print("Остановлено пользователем.")
                        break
                    self.q.put(("progress", i - 1, len(files), v.name))
                    print("[%d/%d] %s" % (i, len(files), v.name))
                    try:
                        res = mv.make_one(v, args, font_dir)
                        print("  готово: %s" % res)
                        ok += 1
                    except Exception as e:
                        print("  ОШИБКА: %s" % e)
                        bad += 1
                    self.q.put(("progress", i, len(files), ""))
        except Exception as e:
            self.q.put(("log", "Критическая ошибка: %s\n" % e))
            bad += 1
        self.q.put(("done", ok, bad))

    # ------------------------------ обновление окна ------------------------------
    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert(tk.END, text)
        self.log.see(tk.END)
        self.log.configure(state="disabled")

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self._log(msg[1])
                elif kind == "progress":
                    _, done, total, name = msg
                    self.progress.configure(value=done)
                    if name:
                        self.status_var.set("Обрабатывается %d из %d: %s" % (done + 1, total, name))
                    else:
                        self.status_var.set("Готово %d из %d" % (done, total))
                elif kind == "done":
                    _, ok, bad = msg
                    self.btn_start.configure(state="normal")
                    self.btn_stop.configure(state="disabled")
                    self.status_var.set("Завершено: успешно %d, с ошибками %d" % (ok, bad))
                    self._log("=== Завершено: успешно %d, с ошибками %d ===\n" % (ok, bad))
                    messagebox.showinfo("Готово", "Успешно: %d\nС ошибками: %d" % (ok, bad))
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(
                    "Идёт обработка",
                    "Сейчас собираются ролики. Закрыть приложение?\n"
                    "Текущий ролик может остаться недоделанным."):
                return
        self._save_settings()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
