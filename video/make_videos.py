#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_videos.py - автоматическая сборка роликов по шаблону.

ЧТО ДЕЛАЕТ С КАЖДЫМ ВИДЕО
  1. Обрезает верхние 960 px (старые субтитры и водяной знак уходят).
  2. Ставит внизу видео с шариками (зациклено на всю длину).
  3. Накладывает жёлтые субтитры (шрифт Anton, чёрная обводка и тень).
  4. Вставляет баннер ровно на середину ролика, ускоряет его в 1.3x.
     Пока идёт баннер, основной кадр стоит на паузе, звук основного видео молчит,
     субтитры скрыты, шарики продолжают крутиться.

ТРЕБОВАНИЯ
  - Python 3.8+
  - ffmpeg и ffprobe в PATH (с поддержкой libass, обычные сборки её имеют)
  - Шрифт Anton (Anton-Regular.ttf). Положи его в папку fonts рядом со скриптом
    или установи в систему. Скачать: https://fonts.google.com/specimen/Anton

ПРОСТОЙ РЕЖИМ (пути внутри скрипта)
  Открой скрипт, найди блок "ТВОИ ФАЙЛЫ" в начале, впиши пути в список VIDEOS,
  а также BALL_FILE, BANNER_FILE и OUT_DIR. Затем просто запусти:
    python make_videos.py
  Окно останется открытым до нажатия Enter.

ЗАПУСК С АРГУМЕНТАМИ (по желанию)
  python make_videos.py ПАПКА_ИЛИ_ФАЙЛЫ --ball balls.mp4 --banner banner.mp4 --out out

  Примеры:
    python make_videos.py videos --ball ewqeqeqeqweq.mp4 --banner "Баннер_DILDup_2.mp4"
    python make_videos.py a.mp4 b.mp4 --ball balls.mp4 --banner banner.mp4 --out ready

СУБТИТРЫ (откуда берутся слова)
  Рядом с видео (или в папке --subs-dir) ищется файл с тем же именем:
    ролик.srt   - обычный SRT
    ролик.json  - список [{"start": 0.0, "end": 0.4, "text": "Привет"}, ...]
  Если слова идут целыми фразами, добавь --split-words: фраза разобьётся на слова
  с таймингом пропорционально длине слов (стиль "по одному слову").
  Если файла нет, вызывается transcribe() (см. ниже), когда указан --asr.
  Если файла нет и --asr не указан, ролик соберётся без субтитров.

РАСПОЗНАВАНИЕ РЕЧИ (подключим позже)
  Единственное место для подключения: функция transcribe(video_path).
  Она должна вернуть список словарей {"start": сек, "end": сек, "text": "слово"}.
  Остальной код менять не нужно.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# ============================ НАСТРОЙКИ ============================
OUT_W, OUT_H = 1080, 1920      # итоговый размер
HALF_H = 960                   # высота верхней и нижней половины
FPS = 60
BANNER_SPEED = 1.3             # ускорение баннера
BANNER_Y = 700                 # положение баннера по вертикали (центр экрана)

SUB_FONT = "Anton"
SUB_SIZE = 150
SUB_COLOR_ASS = "&H0000E5FF"   # жёлтый в формате ASS (BGR)
SUB_OUTLINE = 7
SUB_SHADOW = 5
SUB_Y = 925                    # вертикальный центр субтитров (нижняя кромка верхней картинки)

CRF = 24
PRESET = "veryfast"
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
# ===================================================================


# ================= ТВОИ ФАЙЛЫ: РЕДАКТИРУЙ ЗДЕСЬ =====================
# Перед путями в Windows ставь букву r, например r"C:\папка\ролик.mp4".
# Если запустить скрипт БЕЗ аргументов (просто `python make_videos.py`
# или двойным кликом), он возьмёт всё отсюда.

# Ролики для обработки: файлы и/или целые папки. Добавляй сколько нужно.
VIDEOS = [
    r"C:\Users\Egoist\Downloads\video1.mp4",
    r"C:\Users\Egoist\Downloads\video2.mp4",
    # r"C:\Users\Egoist\Downloads\videos",   # можно целую папку
]

BALL_FILE = r"C:\Users\Egoist\Downloads\ewqeqeqeqweq.mp4"      # видео с шариками
BANNER_FILE = r"C:\Users\Egoist\Downloads\Баннер_DILDup_2.mp4"  # баннер
OUT_DIR = r"C:\Users\Egoist\Downloads\ready"                     # куда класть готовые

SUBS_DIR = ""        # папка с .srt/.json; пусто = искать рядом с каждым видео
SPLIT_WORDS = False  # True = разбивать фразы из .srt на слова по одному
NO_SUBS = False      # True = вообще без субтитров
USE_ASR = False      # True = если нет .srt/.json, вызвать transcribe()
FONT_DIR = ""        # папка со шрифтом Anton; пусто = fonts рядом со скриптом
# ===================================================================


# --------------------------- распознавание речи ---------------------------
ASR_MODEL = "small"      # tiny / base / small / medium / large-v3 (больше = точнее, но медленнее)
ASR_LANGUAGE = "ru"      # язык речи; None = определять автоматически
ASR_DEVICE = "cpu"       # "cuda" если есть видеокарта NVIDIA
ASR_COMPUTE = "int8"     # для cpu "int8", для cuda "float16"

_asr_model = None


def _load_audio_16k(video_path):
    """Достаёт звук через ffmpeg в массив 16 кГц моно (без библиотеки PyAV)."""
    import numpy as np
    cmd = ["ffmpeg", "-v", "error", "-i", str(video_path), "-vn",
           "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg не смог достать звук: %s"
                           % r.stderr.decode("utf-8", "replace")[-500:])
    audio = np.frombuffer(r.stdout, dtype=np.float32).copy()
    if audio.size == 0:
        raise RuntimeError("В видео нет звука: %s" % video_path)
    return audio


def transcribe(video_path):
    """Распознаёт речь и возвращает слова с таймингом:
    [{"start": 0.0, "end": 0.4, "text": "слово"}, ...]

    Нужен пакет:  pip install faster-whisper
    При первом запуске модель скачивается из интернета (small ~ 500 МБ).
    """
    global _asr_model
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise RuntimeError("Не установлен faster-whisper. Выполни в терминале: "
                           "pip install faster-whisper")
    if _asr_model is None:
        print("  загружаю модель распознавания (%s)..." % ASR_MODEL)
        _asr_model = WhisperModel(ASR_MODEL, device=ASR_DEVICE, compute_type=ASR_COMPUTE)
    print("  распознаю речь...")
    audio = _load_audio_16k(video_path)
    segments, _info = _asr_model.transcribe(audio, language=ASR_LANGUAGE,
                                            word_timestamps=True, vad_filter=True)
    words = []
    for seg in segments:
        for w in (seg.words or []):
            text = w.word.strip()
            if text:
                words.append({"start": float(w.start), "end": float(w.end), "text": text})
    if not words:
        raise RuntimeError("Речь не найдена в видео: %s" % video_path)
    return words


# ------------------------------- утилиты -------------------------------
def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace")[-2000:])
    return r.stdout.decode("utf-8", "replace")


def probe(path):
    """Возвращает (длительность видео в секундах, есть ли звук)."""
    out = run(["ffprobe", "-v", "error", "-print_format", "json",
               "-show_streams", "-show_format", str(path)])
    info = json.loads(out)
    video = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    audio = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    if video is None:
        raise RuntimeError("В файле нет видео: %s" % path)
    dur = video.get("duration") or info["format"].get("duration")
    return float(dur), audio is not None


def esc_filter_path(p):
    """Экранирование пути для фильтра ffmpeg (работает и на Windows)."""
    p = str(Path(p).resolve()).replace("\\", "/")
    return p.replace(":", "\\:").replace("'", "\\'")


# ------------------------------- субтитры -------------------------------
def _t(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0


def parse_srt(text):
    cues = []
    text = text.replace("\r\n", "\n").replace("\ufeff", "")
    pat = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [l for l in block.split("\n") if l.strip()]
        idx = next((i for i, l in enumerate(lines) if "-->" in l), None)
        if idx is None:
            continue
        m = pat.search(lines[idx])
        if not m:
            continue
        g = m.groups()
        body = " ".join(lines[idx + 1:]).strip()
        if body:
            cues.append({"start": _t(*g[0:4]), "end": _t(*g[4:8]), "text": body})
    return cues


def find_cues(video, subs_dir):
    folders = [Path(subs_dir)] if subs_dir else []
    folders.append(video.parent)
    for folder in folders:
        srt = folder / (video.stem + ".srt")
        js = folder / (video.stem + ".json")
        if srt.exists():
            return parse_srt(srt.read_text(encoding="utf-8-sig"))
        if js.exists():
            data = json.loads(js.read_text(encoding="utf-8-sig"))
            return [{"start": float(d["start"]), "end": float(d["end"]),
                     "text": str(d["text"])} for d in data]
    return None


def split_words(cues):
    """Разбивает фразы на слова, время делится пропорционально длине слов."""
    out = []
    for c in cues:
        words = c["text"].split()
        if len(words) <= 1:
            out.append(c)
            continue
        weights = [len(w) + 1 for w in words]
        total = float(sum(weights))
        t = c["start"]
        span = c["end"] - c["start"]
        for w, wt in zip(words, weights):
            d = span * wt / total
            out.append({"start": t, "end": t + d, "text": w})
            t += d
    return out


def clean_text(t):
    t = t.replace("\\", "").replace("{", "(").replace("}", ")")
    return t.replace("\n", "\\N")


def ass_time(x):
    x = max(x, 0.0)
    h = int(x // 3600)
    m = int((x % 3600) // 60)
    s = x % 60
    return "%d:%02d:%05.2f" % (h, m, s)


def build_ass(cues, mid, banner_len, path, size, ypos):
    """Пишет ASS. Слова после середины сдвигаются на длину баннера,
    слово на стыке разрезается на две части."""
    cues = sorted(cues, key=lambda c: c["start"])
    # убираем мелкие паузы между подряд идущими словами
    for i in range(len(cues) - 1):
        gap = cues[i + 1]["start"] - cues[i]["end"]
        if 0 <= gap < 0.25:
            cues[i]["end"] = cues[i + 1]["start"]

    lines = []

    def add(s, e, text):
        if e - s > 0.03:
            lines.append("Dialogue: 0,%s,%s,Main,0,0,0,,{\\pos(%d,%d)}%s"
                         % (ass_time(s), ass_time(e), OUT_W // 2, ypos, clean_text(text)))

    for c in cues:
        s, e, t = c["start"], c["end"], c["text"]
        if e <= mid:
            add(s, e, t)
        elif s >= mid:
            add(s + banner_len, e + banner_len, t)
        else:
            add(s, mid, t)
            add(mid + banner_len, e + banner_len, t)

    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\n"
        "WrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Main,%s,%d,%s,%s,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,%d,%d,5,20,20,20,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, MarginL, MarginR, MarginV, Effect, Text\n"
    ) % (OUT_W, OUT_H, SUB_FONT, size, SUB_COLOR_ASS, SUB_COLOR_ASS, SUB_OUTLINE, SUB_SHADOW)
    Path(path).write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


# ------------------------------- сборка -------------------------------
def make_one(video, args, font_dir):
    video = Path(video)
    out_path = Path(args.out) / (video.stem + "_out.mp4")
    ball = Path(args.ball)
    banner = Path(args.banner)

    dur, has_audio = probe(video)
    b_dur, b_has_audio = probe(banner)
    mid = round(dur / 2.0, 3)
    banner_len = b_dur / BANNER_SPEED
    total = dur + banner_len

    # ---- субтитры ----
    ass_file = None
    if not args.no_subs:
        cues = find_cues(video, args.subs_dir)
        if cues is None and args.asr:
            cues = transcribe(video)
        if cues is None:
            print("  [!] субтитров нет (нет .srt/.json и не указан --asr), собираю без них")
        else:
            if args.split_words:
                cues = split_words(cues)
            tmp = tempfile.mkdtemp(prefix="mkvid_")
            ass_file = Path(tmp) / "subs.ass"
            n = build_ass(cues, mid, banner_len, ass_file, args.sub_size, args.sub_y)
            print("  субтитров: %d" % n)

    # ---- входы ----
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-i", str(video),
           "-stream_loop", "-1", "-i", str(ball),
           "-i", str(banner)]
    next_idx = 3
    if has_audio:
        main_a = "0:a"
    else:
        cmd += ["-f", "lavfi", "-t", "%.3f" % dur, "-i", "anullsrc=r=44100:cl=stereo"]
        main_a = "%d:a" % next_idx
        next_idx += 1
    if b_has_audio:
        ban_a = "2:a"
    else:
        cmd += ["-f", "lavfi", "-t", "%.3f" % b_dur, "-i", "anullsrc=r=44100:cl=stereo"]
        ban_a = "%d:a" % next_idx
        next_idx += 1

    freeze = max(banner_len - 1.0 / FPS, 0.01)
    end_t = mid + banner_len

    # ---- видео ----
    f = []
    f.append("[0:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
             "crop=%d:%d:0:0,fps=%d,setsar=1,split=3[v1][v2][v3]"
             % (OUT_W, OUT_H, OUT_W, OUT_H, OUT_W, HALF_H, FPS))
    f.append("[v1]trim=end=%.3f,setpts=PTS-STARTPTS[pa]" % mid)
    f.append("[v2]trim=start=%.3f,setpts=PTS-STARTPTS,trim=end_frame=1,"
             "tpad=stop_mode=clone:stop_duration=%.4f[pf]" % (mid, freeze))
    f.append("[v3]trim=start=%.3f,setpts=PTS-STARTPTS[pc]" % mid)
    f.append("[pa][pf][pc]concat=n=3:v=1:a=0[top]")
    f.append("[1:v]crop=iw:ih/2:0:ih/4,scale=%d:%d,fps=%d,setsar=1[ball]" % (OUT_W, HALF_H, FPS))
    f.append("[top][ball]vstack=2[stk]")
    f.append("[2:v]setpts=(PTS-STARTPTS)/%s+%.3f/TB,setsar=1[ban]" % (BANNER_SPEED, mid))
    f.append("[stk][ban]overlay=0:%d:eof_action=pass:enable='between(t,%.3f,%.3f)'[ov]"
             % (BANNER_Y, mid, end_t))
    if ass_file is not None:
        fonts = ":fontsdir='%s'" % esc_filter_path(font_dir) if font_dir else ""
        f.append("[ov]ass='%s'%s,format=yuv420p[v]" % (esc_filter_path(ass_file), fonts))
    else:
        f.append("[ov]format=yuv420p[v]")

    # ---- звук ----
    f.append("[%s]aresample=44100,aformat=channel_layouts=stereo,asplit=2[x1][x2]" % main_a)
    f.append("[x1]atrim=end=%.3f,asetpts=PTS-STARTPTS[a1]" % mid)
    f.append("[%s]aresample=44100,aformat=channel_layouts=stereo,atempo=%s,"
             "atrim=end=%.4f,asetpts=PTS-STARTPTS[a2]" % (ban_a, BANNER_SPEED, banner_len))
    f.append("[x2]atrim=start=%.3f,asetpts=PTS-STARTPTS[a3]" % mid)
    f.append("[a1][a2][a3]concat=n=3:v=0:a=1[a]")

    cmd += ["-filter_complex", ";".join(f),
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", PRESET, "-crf", str(CRF),
            "-c:a", "aac", "-b:a", "160k",
            "-t", "%.3f" % total, "-movflags", "+faststart",
            str(out_path)]
    run(cmd)
    return out_path


def collect_inputs(items):
    files = []
    for it in items:
        p = Path(it)
        if p.is_dir():
            files += sorted(x for x in p.iterdir()
                            if x.suffix.lower() in VIDEO_EXT and not x.stem.endswith("_out"))
        elif p.is_file():
            files.append(p)
        else:
            print("[!] не найдено: %s" % it)
    return files


def find_font_dir(arg):
    if arg:
        return Path(arg)
    here = Path(__file__).resolve().parent
    for cand in (here / "fonts", here):
        if list(cand.glob("Anton*.ttf")) or list(cand.glob("Anton*.otf")):
            return cand
    print("[!] Anton не найден рядом со скриптом, использую системные шрифты "
          "(если Anton не установлен, субтитры будут другим шрифтом)")
    return None


def main():
    ap = argparse.ArgumentParser(description="Автосборка роликов: обрезка + шарики + субтитры + баннер")
    ap.add_argument("inputs", nargs="*", help="видеофайлы и/или папки (если пусто, берётся VIDEOS из скрипта)")
    ap.add_argument("--ball", default=BALL_FILE or None, help="видео с шариками (нижняя половина)")
    ap.add_argument("--banner", default=BANNER_FILE or None, help="видео баннера")
    ap.add_argument("--out", default=OUT_DIR or "out", help="папка для готовых роликов")
    ap.add_argument("--subs-dir", default=SUBS_DIR or None, help="папка с .srt/.json (по умолчанию рядом с видео)")
    ap.add_argument("--split-words", action="store_true", default=SPLIT_WORDS, help="разбить фразы на слова")
    ap.add_argument("--no-subs", action="store_true", default=NO_SUBS, help="не накладывать субтитры")
    ap.add_argument("--asr", action="store_true", default=USE_ASR, help="если нет файла субтитров, вызвать transcribe()")
    ap.add_argument("--font-dir", default=FONT_DIR or None, help="папка со шрифтом Anton")
    ap.add_argument("--sub-size", type=int, default=SUB_SIZE, help="размер субтитров")
    ap.add_argument("--sub-y", type=int, default=SUB_Y, help="вертикальная позиция субтитров")
    args = ap.parse_args()

    interactive = len(sys.argv) == 1   # запущен без аргументов (двойной клик / просто python)

    def finish(code=0):
        if interactive:
            try:
                input("Нажми Enter, чтобы закрыть окно...")
            except EOFError:
                pass
        sys.exit(code)

    inputs = args.inputs or VIDEOS
    if not args.ball or not Path(args.ball).is_file():
        print("Не найден файл с шариками: %s\nУкажи BALL_FILE в начале скрипта." % args.ball)
        finish(1)
    if not args.banner or not Path(args.banner).is_file():
        print("Не найден файл баннера: %s\nУкажи BANNER_FILE в начале скрипта." % args.banner)
        finish(1)

    Path(args.out).mkdir(parents=True, exist_ok=True)
    font_dir = find_font_dir(args.font_dir)
    files = collect_inputs(inputs)
    if not files:
        print("Нет видео для обработки. Впиши пути в список VIDEOS в начале скрипта.")
        finish(1)

    ok, bad = 0, 0
    for i, v in enumerate(files, 1):
        print("[%d/%d] %s" % (i, len(files), v.name))
        try:
            res = make_one(v, args, font_dir)
            print("  готово: %s" % res)
            ok += 1
        except Exception as e:
            print("  ОШИБКА: %s" % e)
            bad += 1
    print("Готово: %d, с ошибками: %d" % (ok, bad))
    finish(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
