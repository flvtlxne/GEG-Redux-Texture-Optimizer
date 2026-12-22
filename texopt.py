#!/usr/bin/env python3
"""texopt - texture optimizer for 7.62: Hard Life mods (GEG Redux and others).

Compresses large uncompressed item textures (TGA) into DXT1/DXT5 (BC1/BC3)
and keeps the original file names, so the game loads them as before but uses
several times less memory. Originals are backed up and can be restored.

Optionally installs DXVK (d3d9.dll) with a config tuned for this 32-bit game.
"""
import argparse
import hashlib
import io
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

from PIL import Image

VERSION = "1.0.0"
BACKUP_DIR = "_texopt_backup"
MANIFEST = "manifest.json"
DEFAULT_MOD = "GEG Redux"
DEFAULT_DIRS = ["MEDIA/ITEMS"]

DXVK_VERSION = "3.2.1"
DXVK_URL = (f"https://github.com/doitsujin/dxvk/releases/download/"
            f"v{DXVK_VERSION}/dxvk-{DXVK_VERSION}.tar.gz")
DXVK_SHA256 = "18798917339c189a6b310f7f72a52fb85bbffc3b2c947b7934b5d271e522405c"
DXVK_CONF_MARK = "# texopt"
DXVK_CONF = (
    f"{DXVK_CONF_MARK}: created by texopt {VERSION}\n"
    "# One shader compiler thread: the game is 32-bit, and the NVIDIA shader\n"
    "# compiler runs out of address space with several threads.\n"
    "dxvk.numCompilerThreads = 1\n"
)


# --------------------------------------------------------------- helpers ---

def say(msg=""):
    print(msg, flush=True)


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def is_pow2(n):
    return n > 0 and n & (n - 1) == 0


def is_dds(path):
    with open(path, "rb") as f:
        return f.read(4) == b"DDS "


def find_game_dir(arg):
    cands = []
    if arg:
        cands.append(arg)
    else:
        cands.append(os.getcwd())
        exe_dir = os.path.dirname(os.path.abspath(
            sys.executable if getattr(sys, "frozen", False) else __file__))
        cands.append(exe_dir)
        cands.append(os.path.dirname(exe_dir))
    for c in cands:
        if os.path.isfile(os.path.join(c, "HLA.exe")):
            return os.path.abspath(c)
    if arg:
        sys.exit(f"Ошибка: в папке {arg!r} нет HLA.exe. Укажите папку игры.")
    sys.exit("Ошибка: не нашёл папку игры (HLA.exe). Положите texopt в папку "
             "игры или укажите её: texopt --game \"<папка игры>\"")


def game_running():
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq HLA.exe"],
                             capture_output=True, text=True).stdout
        return "HLA.exe" in out
    except OSError:
        return False


class Ctx:
    def __init__(self, game, mod):
        self.game = game
        self.mod_dir = os.path.join(game, "Mods", mod)
        self.data = os.path.join(self.mod_dir, "Data")
        self.backup = os.path.join(self.mod_dir, BACKUP_DIR)
        self.manifest_path = os.path.join(self.backup, MANIFEST)
        if not os.path.isdir(self.data):
            sys.exit(f"Ошибка: нет папки мода {self.data}")

    def load_manifest(self):
        if os.path.isfile(self.manifest_path):
            with open(self.manifest_path, encoding="utf-8") as f:
                return json.load(f)
        return {"files": {}}

    def save_manifest(self, m):
        os.makedirs(self.backup, exist_ok=True)
        tmp = self.manifest_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.manifest_path)


# -------------------------------------------------------------- optimize ---

def scan(ctx, dirs, min_size):
    """Return list of (relpath, size) of textures to optimize."""
    todo, skipped = [], {"dds": 0, "small": 0, "npot": 0, "bad": 0}
    for d in dirs:
        root = os.path.join(ctx.data, d)
        if not os.path.isdir(root):
            say(f"  нет папки {root}, пропускаю")
            continue
        for name in sorted(os.listdir(root)):
            if not name.lower().endswith(".tga"):
                continue
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            if is_dds(path):
                skipped["dds"] += 1
                continue
            try:
                with Image.open(path) as im:
                    w, h = im.size
            except Exception:
                skipped["bad"] += 1
                continue
            if not (is_pow2(w) and is_pow2(h)):
                skipped["npot"] += 1
                continue
            if max(w, h) < min_size:
                skipped["small"] += 1
                continue
            rel = os.path.relpath(path, ctx.data).replace("\\", "/")
            todo.append((rel, os.path.getsize(path)))
    return todo, skipped


def convert_one(job):
    """Worker: convert one texture. Returns a result dict."""
    data, backup, rel, max_size = job
    src = os.path.join(data, rel)
    bak = os.path.join(backup, rel)
    tmp = src + ".texopt.tmp"
    try:
        if is_dds(src):
            return {"rel": rel, "skip": "already DDS"}
        with Image.open(src) as im:
            im.load()
            w, h = im.size
            alpha = (im.mode in ("RGBA", "LA", "PA")
                     or (im.mode == "P" and "transparency" in im.info))
            im = im.convert("RGBA")
        has_alpha = alpha and im.getchannel("A").getextrema()[0] < 250
        while max(im.size) > max_size:
            im = im.reduce(2)  # exact 2x2 box filter, size stays power of two
        fmt = "DXT5" if has_alpha else "DXT1"
        im.save(tmp, format="DDS", pixel_format=fmt)
        # backup is made right before replacing, from the untouched original
        os.makedirs(os.path.dirname(bak), exist_ok=True)
        shutil.copy2(src, bak + ".part")
        os.replace(bak + ".part", bak)
        before = os.path.getsize(src)
        os.replace(tmp, src)
        return {"rel": rel, "fmt": fmt, "size": [w, h], "new": list(im.size),
                "before": before, "after": os.path.getsize(src),
                "mtime": os.path.getmtime(src)}
    except Exception as e:  # keep going with other files
        for p in (tmp, bak + ".part"):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        return {"rel": rel, "error": f"{type(e).__name__}: {e}"}


def cmd_optimize(ctx, a):
    say(f"Мод: {ctx.mod_dir}")
    say(f"Папки: {', '.join(a.dirs)}; размер от {a.min_size}, "
        f"уменьшаю до {a.max_size}")
    todo, skipped = scan(ctx, a.dirs, a.min_size)
    total = sum(s for _, s in todo)
    say(f"К обработке: {len(todo)} текстур, {human(total)}. Пропущено: уже DDS "
        f"{skipped['dds']}, мелких {skipped['small']}, нестандартного размера "
        f"{skipped['npot']}, нечитаемых {skipped['bad']}.")
    if not todo:
        say("Обрабатывать нечего.")
        return 0
    if a.dry_run:
        for rel, s in todo[:50]:
            say(f"  {rel}  {human(s)}")
        if len(todo) > 50:
            say(f"  ... и ещё {len(todo) - 50}")
        return 0
    free = shutil.disk_usage(ctx.mod_dir).free
    if free < total * 1.1 + 200 * 2**20:
        say(f"Ошибка: для резервных копий нужно около {human(total)}, "
            f"свободно {human(free)}.")
        return 1

    m = ctx.load_manifest()
    jobs = [(ctx.data, ctx.backup, rel, a.max_size) for rel, _ in todo]
    t0, done, errors, before, after = time.time(), 0, [], 0, 0
    os.makedirs(ctx.backup, exist_ok=True)
    with multiprocessing.Pool(a.jobs) as pool:
        for i, r in enumerate(pool.imap_unordered(convert_one, jobs), 1):
            if "error" in r:
                errors.append(r)
            elif "fmt" in r:
                done += 1
                before += r["before"]
                after += r["after"]
                m["files"][r["rel"]] = {k: r[k] for k in
                                        ("fmt", "size", "new", "before",
                                         "after", "mtime")}
            if i % 25 == 0 or i == len(jobs):
                ctx.save_manifest(m)
                say(f"  {i}/{len(jobs)}")
    ctx.save_manifest(m)
    say()
    say(f"Готово за {time.time() - t0:.0f} с: {done} текстур, "
        f"{human(before)} -> {human(after)}.")
    say(f"Оригиналы: {ctx.backup}")
    for e in errors[:20]:
        say(f"  ОШИБКА {e['rel']}: {e['error']}")
    if errors:
        say(f"Ошибок: {len(errors)} (эти файлы не изменены).")
    return 1 if errors else 0


# --------------------------------------------------------------- restore ---

def cmd_restore(ctx, a):
    files = ctx.load_manifest().get("files", {})
    baks = []
    if os.path.isdir(ctx.backup):
        for root, _, names in os.walk(ctx.backup):
            for n in names:
                if n == MANIFEST or n.endswith((".tmp", ".part")):
                    continue
                p = os.path.join(root, n)
                baks.append(os.path.relpath(p, ctx.backup).replace("\\", "/"))
    if not baks:
        say("Нечего восстанавливать: резервных копий нет.")
        return 0
    ok, changed = 0, []
    for rel in sorted(baks):
        src = os.path.join(ctx.data, rel)
        bak = os.path.join(ctx.backup, rel)
        info = files.get(rel)
        if (info and os.path.isfile(src) and not a.force
                and os.path.getsize(src) != info.get("after")):
            changed.append(rel)  # replaced since, e.g. by a mod update
            continue
        os.makedirs(os.path.dirname(src), exist_ok=True)
        shutil.copy2(bak, src + ".texopt.tmp")
        os.replace(src + ".texopt.tmp", src)
        os.remove(bak)
        files.pop(rel, None)
        ok += 1
    say(f"Восстановлено: {ok}.")
    if changed:
        ctx.save_manifest({"files": {r: files[r] for r in changed}})
        say(f"Не тронуто {len(changed)}: файл в моде изменился после "
            f"оптимизации (обновление мода?). Восстановить всё равно: "
            f"texopt restore --force")
    else:
        shutil.rmtree(ctx.backup, ignore_errors=True)
        say("Папка резервных копий удалена.")
    return 0


def cmd_status(ctx, a):
    m = ctx.load_manifest()
    files = m.get("files", {})
    b = sum(v["before"] for v in files.values())
    n = sum(v["after"] for v in files.values())
    say(f"Мод: {ctx.mod_dir}")
    say(f"Оптимизировано текстур: {len(files)} ({human(b)} -> {human(n)})")
    todo, _ = scan(ctx, a.dirs, a.min_size)
    say(f"Ещё можно оптимизировать: {len(todo)}")
    dll = os.path.join(ctx.game, "d3d9.dll")
    say(f"DXVK: {'установлен' if is_dxvk(dll) else 'нет'}")
    return 0


def cmd_clean(ctx, a):
    if not os.path.isdir(ctx.backup):
        say("Резервных копий нет.")
        return 0
    if not a.yes:
        ans = input(f"Удалить оригиналы в {ctx.backup}? Откат станет "
                    f"невозможен. [y/N] ")
        if ans.strip().lower() not in ("y", "yes", "д", "да"):
            say("Отменено.")
            return 0
    shutil.rmtree(ctx.backup)
    say("Резервные копии удалены.")
    return 0


# ------------------------------------------------------------------ dxvk ---

def is_dxvk(path):
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        return b"dxvk" in f.read().lower()


def cmd_dxvk(game, a):
    dll = os.path.join(game, "d3d9.dll")
    conf = os.path.join(game, "dxvk.conf")
    if a.action == "remove":
        if os.path.isfile(dll):
            if not is_dxvk(dll):
                say("d3d9.dll в папке игры не от DXVK, не трогаю.")
                return 1
            os.remove(dll)
            say("d3d9.dll удалён.")
        if os.path.isfile(conf):
            with open(conf, encoding="utf-8", errors="replace") as f:
                if f.read().startswith(DXVK_CONF_MARK):
                    os.remove(conf)
                    say("dxvk.conf удалён.")
        return 0

    if os.path.isfile(dll) and not is_dxvk(dll):
        say("В папке игры уже есть чужой d3d9.dll (другой мод/обёртка). "
            "Уберите его сами, если хотите DXVK.")
        return 1
    say(f"Скачиваю DXVK {DXVK_VERSION}...")
    with urllib.request.urlopen(DXVK_URL, timeout=120) as r:
        blob = r.read()
    if hashlib.sha256(blob).hexdigest() != DXVK_SHA256:
        say("Ошибка: контрольная сумма архива DXVK не совпала.")
        return 1
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as t:
        member = t.getmember(f"dxvk-{DXVK_VERSION}/x32/d3d9.dll")
        data = t.extractfile(member).read()
    with open(dll + ".tmp", "wb") as f:
        f.write(data)
    os.replace(dll + ".tmp", dll)
    say("d3d9.dll (32-bit) установлен.")
    if os.path.isfile(conf):
        with open(conf, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if "numCompilerThreads" not in text:
            with open(conf, "a", encoding="utf-8") as f:
                f.write("\ndxvk.numCompilerThreads = 1\n")
            say("В dxvk.conf добавлено dxvk.numCompilerThreads = 1")
    else:
        with open(conf, "w", encoding="utf-8") as f:
            f.write(DXVK_CONF)
        say("dxvk.conf создан.")
    say("Совет: в Steam выключите «Настройки -> Загрузки -> Кэш шейдеров», "
        "иначе лаунчер будет показывать окно с сообщениями Fossilize.")
    return 0


# ------------------------------------------------------------------ main ---

def main():
    p = argparse.ArgumentParser(
        prog="texopt",
        description="Оптимизатор текстур для модов 7.62: Hard Life "
                    "(GEG Redux). Без аргументов: optimize.")
    p.add_argument("--version", action="version", version=VERSION)
    p.add_argument("--game", help="папка игры (где HLA.exe); по умолчанию "
                                  "ищется рядом с программой")
    p.add_argument("--mod", default=DEFAULT_MOD,
                   help=f"папка мода в Mods (по умолчанию {DEFAULT_MOD!r})")
    p.add_argument("--dirs", nargs="+", default=DEFAULT_DIRS,
                   help="папки внутри Data мода (по умолчанию MEDIA/ITEMS)")
    p.add_argument("--min-size", type=int, default=1024,
                   help="обрабатывать текстуры от этого размера (1024)")
    p.add_argument("--max-size", type=int, default=1024,
                   help="уменьшать большие текстуры до этого размера (1024)")
    sub = p.add_subparsers(dest="cmd")
    o = sub.add_parser("optimize", help="сжать текстуры (по умолчанию)")
    o.add_argument("--dry-run", action="store_true",
                   help="только показать, что будет обработано")
    o.add_argument("--jobs", type=int,
                   default=max(1, (os.cpu_count() or 2) - 1))
    r = sub.add_parser("restore", help="вернуть оригинальные текстуры")
    r.add_argument("--force", action="store_true",
                   help="восстанавливать даже изменённые после оптимизации")
    sub.add_parser("status", help="показать состояние")
    c = sub.add_parser("clean", help="удалить резервные копии оригиналов")
    c.add_argument("--yes", action="store_true")
    d = sub.add_parser("dxvk", help="установить или удалить DXVK")
    d.add_argument("action", choices=["install", "remove"])

    a = p.parse_args()
    if a.cmd is None:
        a = p.parse_args(sys.argv[1:] + ["optimize"])
    if a.max_size < 4 or not is_pow2(a.max_size):
        sys.exit("--max-size должен быть степенью двойки (например 1024)")

    game = find_game_dir(a.game)
    say(f"texopt {VERSION}; игра: {game}")
    if a.cmd in ("optimize", "restore") and game_running():
        sys.exit("Закройте игру перед запуском.")
    try:
        if a.cmd == "dxvk":
            rc = cmd_dxvk(game, a)
        else:
            ctx = Ctx(game, a.mod)
            rc = {"optimize": cmd_optimize, "restore": cmd_restore,
                  "status": cmd_status, "clean": cmd_clean}[a.cmd](ctx, a)
    except KeyboardInterrupt:
        say("\nПрервано. Уже обработанные файлы записаны в manifest, "
            "повторный запуск продолжит с места остановки.")
        rc = 130
    return rc


if __name__ == "__main__":
    multiprocessing.freeze_support()
    double_click = len(sys.argv) == 1
    try:
        code = main()
    except SystemExit as e:  # argparse/--help/errors
        if isinstance(e.code, str):
            say(e.code)
            code = 1
        else:
            code = e.code or 0
    if double_click:
        input("\nНажмите Enter, чтобы закрыть окно...")
    sys.exit(code)
