#!/usr/bin/env python3
"""
Disk Map — визуализатор занятого места на диске.

Сканирует папку и генерирует автономный HTML с интерактивной картой (treemap):
  * клик по папке — провалиться внутрь;
  * хлебные крошки — вернуться назад;
  * справа — топ файлов и поиск по ним;
  * флаг --duplicates — поиск дубликатов по содержимому.

Зависимостей нет, нужен только Python 3.9+.

Примеры:
    python diskmap.py .
    python diskmap.py C:\\Users\\Artem -o disk.html --open
    python diskmap.py D:\\Games --duplicates --top 100
"""

import argparse
import hashlib
import heapq
import json
import os
import sys
import time
import webbrowser
from datetime import datetime

TOP_LIMIT = 2000  # сколько крупнейших файлов держим в памяти


def human(n: float) -> str:
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if abs(n) < 1024 or unit == "ТБ":
            if unit == "Б":
                return f"{int(n)} Б"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"


def scan(root: str, excludes: set[str]):
    root = os.path.abspath(root)
    files = 0
    dirs = 0
    errors = 0
    heap: list[tuple[int, str]] = []

    def walk(path: str, name: str) -> dict:
        nonlocal files, dirs, errors
        node = {"n": name, "d": 1, "s": 0, "c": []}
        try:
            entries = list(os.scandir(path))
        except (PermissionError, OSError):
            errors += 1
            return node

        for entry in entries:
            if entry.name in excludes:
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    dirs += 1
                    child = walk(entry.path, entry.name)
                    node["c"].append(child)
                    node["s"] += child["s"]
                elif entry.is_file(follow_symlinks=False):
                    size = entry.stat(follow_symlinks=False).st_size
                    node["c"].append({"n": entry.name, "s": size})
                    node["s"] += size
                    files += 1
                    rel = os.path.relpath(entry.path, root)
                    if len(heap) < TOP_LIMIT:
                        heapq.heappush(heap, (size, rel))
                    elif size > heap[0][0]:
                        heapq.heapreplace(heap, (size, rel))
            except (PermissionError, OSError):
                errors += 1

        node["c"].sort(key=lambda x: x["s"], reverse=True)
        return node

    tree = walk(root, os.path.basename(root.rstrip("\\/")) or root)
    top = [(rel, size) for size, rel in sorted(heap, key=lambda x: -x[0])]
    return tree, top, files, dirs, errors


def hash_file(path: str, chunk: int = 1024 * 1024) -> str | None:
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            while True:
                block = f.read(chunk)
                if not block:
                    break
                h.update(block)
        return h.hexdigest()
    except (PermissionError, OSError):
        return None


def find_duplicates(root: str, top: list[tuple[str, int]], min_size: int):
    by_size: dict[int, list[str]] = {}
    for rel, size in top:
        if size >= min_size:
            by_size.setdefault(size, []).append(rel)

    dups = []
    for size, rels in by_size.items():
        if len(rels) < 2:
            continue
        by_hash: dict[str, list[str]] = {}
        for rel in rels:
            digest = hash_file(os.path.join(root, rel))
            if digest:
                by_hash.setdefault(digest, []).append(rel)
        for paths in by_hash.values():
            if len(paths) > 1:
                dups.append([size, paths])

    dups.sort(key=lambda d: d[0] * (len(d[1]) - 1), reverse=True)
    return dups


HTML = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Disk Map</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--fg:#e6e8ee;--muted:#8b93a7;--line:#262b36}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;display:flex;flex-direction:column;overflow:hidden}
header{padding:12px 16px;border-bottom:1px solid var(--line);display:flex;gap:24px;align-items:baseline;flex-wrap:wrap}
h1{font-size:16px;margin:0;font-weight:600}
.stats{color:var(--muted);font-size:13px;display:flex;gap:16px;flex-wrap:wrap}
.stats b{color:var(--fg);font-weight:600}
.crumbs{padding:8px 16px;font-size:13px;color:var(--muted);border-bottom:1px solid var(--line);white-space:nowrap;overflow:auto}
.crumbs a{color:#8ab4ff;cursor:pointer;text-decoration:none}
.crumbs a:hover{text-decoration:underline}
main{flex:1;display:flex;min-height:0}
#map{flex:1;position:relative;min-width:0;overflow:hidden}
aside{width:340px;border-left:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
#search{margin:10px;padding:8px 10px;background:var(--panel);border:1px solid var(--line);border-radius:6px;color:var(--fg);outline:none}
#search:focus{border-color:#3b5bdb}
#list{overflow:auto;padding:0 10px 10px;font-size:12px;flex:1}
.row{display:flex;justify-content:space-between;gap:8px;padding:4px 0;border-bottom:1px solid #1d2129}
.row .p{color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;direction:rtl;text-align:left}
.row .s{color:#c9d1e6;white-space:nowrap}
#tip{position:fixed;pointer-events:none;background:rgba(0,0,0,.85);border:1px solid var(--line);padding:6px 8px;border-radius:6px;font-size:12px;display:none;max-width:460px;z-index:10;white-space:pre-wrap;word-break:break-all}
svg{display:block}
rect.rect{stroke:#0f1115;stroke-width:1;cursor:default;transition:filter .08s}
rect.rect.dir{cursor:pointer}
rect.rect:hover{filter:brightness(1.3)}
svg text{pointer-events:none;fill:#fff;font-size:11px;font-family:inherit}
.dups{padding:10px;border-top:1px solid var(--line);font-size:12px;color:var(--muted);max-height:180px;overflow:auto}
.dups b{color:var(--fg)}
.dups .g{margin:4px 0}
</style>
</head>
<body>
<header>
  <h1>Disk Map</h1>
  <div class="stats" id="stats"></div>
</header>
<div class="crumbs" id="crumbs"></div>
<main>
  <div id="map"></div>
  <aside>
    <input id="search" placeholder="Поиск по крупнейшим файлам…" autocomplete="off">
    <div id="list"></div>
    <div class="dups" id="dups" style="display:none"></div>
  </aside>
</main>
<div id="tip"></div>
<script>
const DATA = __DATA__;
const NS = "http://www.w3.org/2000/svg";
const mapEl = document.getElementById("map");
const tip = document.getElementById("tip");
let pathNodes = [DATA.tree];

function fmt(n) {
  n = Number(n) || 0;
  const u = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i === 0 ? Math.round(n) : n.toFixed(1)) + " " + u[i];
}

function squarify(items, x, y, w, h) {
  const out = [];
  const total = items.reduce((a, b) => a + b.s, 0);
  if (total <= 0 || w <= 0 || h <= 0) return out;
  const scale = (w * h) / total;
  let rest = items.map(d => ({ ...d, a: d.s * scale }))
                  .filter(d => d.a > 0)
                  .sort((p, q) => q.a - p.a);
  if (!rest.length) return out;

  let row = [], rx = x, ry = y, rw = w, rh = h;
  const worst = (r, side) => {
    const sum = r.reduce((a, b) => a + b.a, 0);
    if (sum <= 0) return Infinity;
    const mx = Math.max(...r.map(d => d.a));
    const mn = Math.min(...r.map(d => d.a));
    if (mn <= 0) return Infinity;
    return Math.max((side * side * mx) / (sum * sum), (sum * sum) / (side * side * mn));
  };
  const flush = () => {
    const sum = row.reduce((a, b) => a + b.a, 0);
    if (sum <= 0) { row = []; return; }
    if (rw >= rh) {
      const cw = sum / rh;
      let cy = ry;
      for (const it of row) {
        const ih = it.a / cw;
        out.push({ ...it, x: rx, y: cy, w: cw, h: ih });
        cy += ih;
      }
      rx += cw; rw -= cw;
    } else {
      const ch = sum / rw;
      let cx = rx;
      for (const it of row) {
        const iw = it.a / ch;
        out.push({ ...it, x: cx, y: ry, w: iw, h: ch });
        cx += iw;
      }
      ry += ch; rh -= ch;
    }
    row = [];
  };

  while (rest.length) {
    if (rw <= 0.5 || rh <= 0.5) break;
    const side = Math.min(rw, rh);
    const it = rest[0];
    if (!row.length || worst(row.concat([it]), side) <= worst(row, side)) {
      row.push(it); rest.shift();
    } else {
      flush();
    }
  }
  if (row.length) flush();
  return out;
}

function render() {
  mapEl.querySelectorAll("svg").forEach(e => e.remove());
  const W = mapEl.clientWidth, H = mapEl.clientHeight;
  if (!W || !H) return;

  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("width", W);
  svg.setAttribute("height", H);
  mapEl.appendChild(svg);

  let kids = (pathNodes[pathNodes.length - 1].c || []).slice();
  kids.sort((a, b) => b.s - a.s);
  if (kids.length > 350) {
    const tail = kids.slice(349);
    const restSize = tail.reduce((a, b) => a + b.s, 0);
    kids = kids.slice(0, 349);
    kids.push({ n: "+" + tail.length + " файлов", s: restSize, agg: true });
  }

  const rects = squarify(kids, 0, 0, W, H);
  rects.forEach((r, i) => {
    const hue = (i * 47 + 15) % 360;
    const rect = document.createElementNS(NS, "rect");
    rect.setAttribute("x", r.x);
    rect.setAttribute("y", r.y);
    rect.setAttribute("width", Math.max(0, r.w));
    rect.setAttribute("height", Math.max(0, r.h));
    rect.setAttribute("rx", r.w > 8 && r.h > 8 ? 2 : 0);
    rect.setAttribute("class", "rect" + (r.d && !r.agg ? " dir" : ""));
    rect.setAttribute("fill", r.agg ? "#3a3f4b"
      : r.d ? "hsl(" + hue + " 46% 40%)"
            : "hsl(" + hue + " 16% 36%)");
    rect.addEventListener("mousemove", ev => {
      const full = pathNodes.slice(1).map(n => n.n).concat([r.n]).join(" / ");
      tip.textContent = full + "\n" + fmt(r.s);
      tip.style.display = "block";
      const pad = 14;
      let tx = ev.clientX + pad, ty = ev.clientY + pad;
      if (tx + tip.offsetWidth > innerWidth) tx = ev.clientX - tip.offsetWidth - pad;
      if (ty + tip.offsetHeight > innerHeight) ty = ev.clientY - tip.offsetHeight - pad;
      tip.style.left = tx + "px";
      tip.style.top = ty + "px";
    });
    rect.addEventListener("mouseleave", () => { tip.style.display = "none"; });
    if (r.d && !r.agg) {
      rect.addEventListener("click", () => {
        pathNodes.push(r);
        render(); renderCrumbs();
      });
    }
    svg.appendChild(rect);

    if (r.w > 54 && r.h > 18) {
      const t = document.createElementNS(NS, "text");
      const max = Math.max(3, Math.floor(r.w / 7));
      t.textContent = r.n.length > max ? r.n.slice(0, max - 1) + "…" : r.n;
      t.setAttribute("x", r.x + 5);
      t.setAttribute("y", r.y + 15);
      svg.appendChild(t);
      if (r.h > 36) {
        const t2 = document.createElementNS(NS, "text");
        t2.textContent = fmt(r.s);
        t2.setAttribute("x", r.x + 5);
        t2.setAttribute("y", r.y + 30);
        t2.setAttribute("opacity", "0.65");
        t2.setAttribute("font-size", "10");
        svg.appendChild(t2);
      }
    }
  });
}

function renderCrumbs() {
  const c = document.getElementById("crumbs");
  c.innerHTML = "";
  pathNodes.forEach((n, i) => {
    if (i) c.appendChild(document.createTextNode(" / "));
    const a = document.createElement("a");
    a.textContent = n.n || "root";
    a.addEventListener("click", () => {
      pathNodes = pathNodes.slice(0, i + 1);
      render(); renderCrumbs();
    });
    c.appendChild(a);
  });
}

function renderStats() {
  const m = DATA.meta;
  const el = document.getElementById("stats");
  el.innerHTML =
    "<span>Всего: <b>" + fmt(m.total) + "</b></span>" +
    "<span>Файлов: <b>" + m.files.toLocaleString("ru-RU") + "</b></span>" +
    "<span>Папок: <b>" + m.dirs.toLocaleString("ru-RU") + "</b></span>" +
    "<span>Ошибок доступа: <b>" + m.errors + "</b></span>" +
    "<span>Скан: <b>" + m.elapsed.toFixed(1) + " с</b></span>";
}

function renderList(filter) {
  const list = document.getElementById("list");
  list.innerHTML = "";
  const f = (filter || "").toLowerCase();
  const rows = DATA.top.filter(([p]) => !f || p.toLowerCase().includes(f)).slice(0, 300);
  for (const [p, s] of rows) {
    const row = document.createElement("div");
    row.className = "row";
    const a = document.createElement("div");
    a.className = "p";
    a.textContent = p;
    a.title = p;
    const b = document.createElement("div");
    b.className = "s";
    b.textContent = fmt(s);
    row.appendChild(a); row.appendChild(b);
    list.appendChild(row);
  }
  if (!rows.length) {
    const d = document.createElement("div");
    d.className = "row";
    d.textContent = "Ничего не найдено";
    list.appendChild(d);
  }
}

function renderDups() {
  const dups = DATA.dups || [];
  if (!dups.length) return;
  const box = document.getElementById("dups");
  box.style.display = "block";
  const wasted = dups.reduce((a, d) => a + d[0] * (d[1].length - 1), 0);
  let html = "<b>Дубликаты:</b> " + dups.length + " групп, можно освободить " + fmt(wasted);
  for (const [size, paths] of dups.slice(0, 8)) {
    html += '<div class="g">' + fmt(size) + " × " + paths.length + "<br>" +
      paths.map(p => p.replace(/&/g, "&amp;").replace(/</g, "&lt;")).join("<br>") + "</div>";
  }
  box.innerHTML = html;
}

document.getElementById("search").addEventListener("input", e => renderList(e.target.value));
let rt = null;
window.addEventListener("resize", () => {
  clearTimeout(rt);
  rt = setTimeout(render, 120);
});

renderStats();
renderCrumbs();
render();
renderList("");
renderDups();
</script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Строит интерактивную карту диска (treemap) в одном HTML-файле."
    )
    parser.add_argument("path", nargs="?", default=".", help="Что сканировать (по умолчанию текущая папка)")
    parser.add_argument("-o", "--output", default="diskmap.html", help="Куда сохранить HTML")
    parser.add_argument("--top", type=int, default=50, help="Сколько файлов показывать в топе (по умолчанию 50)")
    parser.add_argument("--duplicates", action="store_true", help="Искать дубликаты по содержимому")
    parser.add_argument("--min-dup-size", type=float, default=1.0, help="Минимальный размер дубликата, МБ")
    parser.add_argument("--exclude", default="", help="Имена папок/файлов через запятую, которые пропустить")
    parser.add_argument("--open", action="store_true", help="Открыть результат в браузере")
    args = parser.parse_args()

    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        print(f"Ошибка: папка не найдена: {root}", file=sys.stderr)
        return 1

    excludes = {x.strip() for x in args.exclude.split(",") if x.strip()}
    print(f"Сканирую: {root}")
    started = time.time()
    tree, top, files, dirs, errors = scan(root, excludes)
    elapsed = time.time() - started

    dups = []
    if args.duplicates:
        print("Ищу дубликаты…")
        dups = find_duplicates(root, top, int(args.min_dup_size * 1024 * 1024))

    data = {
        "meta": {
            "root": root,
            "total": tree["s"],
            "files": files,
            "dirs": dirs,
            "errors": errors,
            "elapsed": round(elapsed, 2),
            "scanned_at": datetime.now().isoformat(timespec="seconds"),
        },
        "tree": tree,
        "top": top[: max(args.top, 200)],
        "dups": dups,
    }

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = HTML.replace("__DATA__", payload)

    out = os.path.abspath(args.output)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"Готово за {elapsed:.1f} с: {files} файлов, {dirs} папок, {errors} ошибок доступа")
    print(f"Всего: {human(tree['s'])}")
    print(f"Файл: {out}")
    if dups:
        wasted = sum(size * (len(paths) - 1) for size, paths in dups)
        print(f"Дубликаты: {len(dups)} групп, можно освободить {human(wasted)}")

    if args.open:
        webbrowser.open("file:///" + out.replace("\\", "/"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
