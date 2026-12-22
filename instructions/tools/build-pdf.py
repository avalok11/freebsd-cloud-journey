#!/usr/bin/env python3
"""Сборка PDF-шпаргалок из Markdown: две колонки, лист A4.

Использование:
    python3 build-pdf.py                  # все шпаргалки каталога instructions/
    python3 build-pdf.py 03-bastille.md   # только перечисленные файлы
    python3 build-pdf.py --measure        # только подбор кегля, без PDF

Рендер делается установленным Chrome/Chromium в headless-режиме; путь к нему
можно задать переменной окружения CHROME. Кегль подбирается автоматически:
берётся наибольший, при котором лист помещается на одну страницу. Если тема
разрослась и не помещается даже минимальным кеглем — содержимое не режется,
шпаргалка просто занимает больше одной страницы.
"""

import glob
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile

SIZES = [10.5, 10.0, 9.5, 9.0, 8.5, 8.0, 7.5]   # по убыванию
FLOOR_FS = 8.5                                   # кегль для многостраничных листов
MAX_MULTI_FS = 12.0                              # верхняя граница для многостраничных
PADS = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.2, 1.4, 1.6]

CSS = """
@page { size: A4 portrait; margin: 9mm 10mm; }
* { -webkit-print-color-adjust: exact; print-color-adjust: exact; box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
  font-size: var(--fs);
  line-height: 1.28;
  color: #16181a;
  -webkit-font-smoothing: antialiased;
}
code, pre { font-family: ui-monospace, "SF Mono", Menlo, monospace; }

/* --- шапка --- */
.head { border-bottom: 0.7pt solid #1d5c63; padding-bottom: 1.4mm; margin-bottom: 2.2mm; }
.head .row { display: flex; align-items: baseline; justify-content: space-between; gap: 4mm; }
h1 { font-size: calc(var(--fs) * 1.62); line-height: 1.1; margin: 0; font-weight: 700; letter-spacing: -0.2pt; }
.num { font-size: calc(var(--fs) * 0.92); color: #1d5c63; font-weight: 700; white-space: nowrap; }
.sub { margin: 0.9mm 0 0; font-size: calc(var(--fs) * 0.98); color: #55595e; }

/* --- колонки --- */
.cols { column-count: 2; column-gap: 6mm; column-rule: 0.4pt solid #dfe3e6; }
.blk { margin-bottom: calc(2.4mm + var(--pad) * 2); }
.blk:last-child { margin-bottom: 0; }
h2 {
  font-size: calc(var(--fs) * 1.02); font-weight: 700; color: #1d5c63;
  margin: 0 0 1.1mm; padding-bottom: 0.5mm;
  border-bottom: 0.4pt solid #c9d3d6;
  break-after: avoid;
}

table { width: 100%; border-collapse: collapse; font-size: var(--fs); }
th {
  font-size: calc(var(--fs) * 0.86); font-weight: 600; color: #6a6f75;
  text-align: left; text-transform: uppercase; letter-spacing: 0.2pt;
  padding: 0 1mm 0.6mm 0; border-bottom: 0.5pt solid #b9c0c5;
}
td { padding: calc(0.55mm + var(--pad)) 1mm calc(0.55mm + var(--pad)) 0; border-bottom: 0.3pt solid #eceef0; vertical-align: top; overflow-wrap: anywhere; }
td:first-child { min-width: 23mm; }
tr { break-inside: avoid; }
tbody tr:nth-child(even) { background: #fafbfb; }
td.c { font-size: calc(var(--fs) * 0.94); }
td.c code { font-size: inherit; }
code { font-size: calc(var(--fs) * 0.94); background: #f2f4f5; border-radius: 1pt; padding: 0 0.6pt; }

ul { margin: 0; padding-left: 3.4mm; }
li { margin: 0 0 calc(0.7mm + var(--pad)) 0; overflow-wrap: anywhere; }
li:last-child { margin-bottom: 0; }
p { margin: 0 0 1.2mm; }
p:last-child { margin-bottom: 0; }

pre {
  margin: 1mm 0 0; padding: 1.2mm 1.6mm; background: #f4f6f7;
  border-left: 0.8mm solid #c9d3d6;
  font-size: calc(var(--fs) * 0.88); line-height: 1.25;
  white-space: pre-wrap; overflow-wrap: anywhere; break-inside: avoid;
}
pre code { background: none; padding: 0; font-size: inherit; }

/* --- наш стенд --- */
.stand { display: flex; gap: 4mm; margin-top: 2.6mm; break-inside: avoid; }
.stand .box {
  flex: 1 1 0; min-width: 0;
  background: #f4f7f7; border-left: 1.1mm solid #1d5c63;
  padding: 1.8mm 2.4mm 2mm;
}
.stand h2 { border-bottom: none; padding-bottom: 0; margin-bottom: 1mm; }
.stand ul, .stand p, .stand table { font-size: calc(var(--fs) * 0.94); }
.stand td:first-child { min-width: 19mm; }

/* --- подвал --- */
.foot {
  margin-top: 1.6mm; padding-top: 1mm;
  border-top: 0.3pt solid #dcdfe2;
  font-size: calc(var(--fs) * 0.78); color: #7a8086;
  display: flex; justify-content: space-between; gap: 4mm;
}

@media screen {
  html { background: #cfd2d5; }
  body { padding: 12px 0; }
  .page { width: 210mm; margin: 0 auto; background: #fff; padding: 9mm 10mm; box-shadow: 0 4px 24px rgba(0,0,0,.2); }
}
"""

MEASURE_JS = """
<script>
(function () {
  var sizes = __SIZES__, pads = __PADS__, floorFs = __FLOOR__, maxMulti = __MAXMULTI__;
  var root = document.documentElement;
  var page = document.querySelector('.page');

  var probe = document.createElement('div');
  probe.style.cssText = 'position:absolute;visibility:hidden;height:279mm;width:1mm';
  document.body.appendChild(probe);
  var pageH = probe.offsetHeight;
  probe.remove();

  function fits() { void page.offsetHeight; return page.offsetHeight <= pageH - 4; }
  function fillPct() { return Math.round((page.offsetHeight / pageH) * 100); }

  var best = null;
  for (var i = 0; i < sizes.length; i++) {
    root.style.setProperty('--fs', sizes[i] + 'pt');
    root.style.setProperty('--pad', '0mm');
    if (fits()) { best = sizes[i]; break; }
  }

  var onePage = best !== null;
  var fs = onePage ? best : floorFs;
  var pad = 0, fill = 0, pages = 1;

  if (onePage) {
    fill = fillPct();
    for (var j = 0; j < pads.length; j++) {
      root.style.setProperty('--fs', fs + 'pt');
      root.style.setProperty('--pad', pads[j] + 'mm');
      if (!fits()) { break; }
      pad = pads[j];
      fill = fillPct();
      if (fill >= 97) { break; }
    }
  } else {
    // тема не помещается на один лист: не режем содержимое, а подбираем кегль
    // так, чтобы последняя страница была заполнена как можно полнее
    var pick = null;
    for (var s = floorFs; s <= maxMulti + 0.001; s += 0.5) {
      root.style.setProperty('--fs', s + 'pt');
      root.style.setProperty('--pad', '0mm');
      var h = page.offsetHeight;
      var p = Math.ceil(h / pageH);
      var waste = p * pageH - h;
      if (!pick || p < pick.p || (p === pick.p && waste < pick.waste)) {
        pick = { fs: s, p: p, waste: waste };
      }
    }
    fs = pick.fs;
    pages = pick.p;
    fill = Math.round(((pick.p * pageH - pick.waste) / (pick.p * pageH)) * 100);
  }

  root.style.setProperty('--fs', fs + 'pt');
  root.style.setProperty('--pad', pad + 'mm');
  root.setAttribute('data-fs', String(fs));
  root.setAttribute('data-pad', String(pad));
  root.setAttribute('data-fill', String(fill));
  root.setAttribute('data-pages', String(pages));
  root.setAttribute('data-onepage', onePage ? '1' : '0');
})();
</script>
"""


def esc(text):
    return html.escape(text, quote=False)


def code_html(text):
    """Код с точками разрыва внутри длинных идентификаторов."""
    t = esc(text)
    t = re.sub(r"(?<![0-9])\.(?![0-9])", ".<wbr>", t)
    for ch in ("/", "_", ","):
        t = t.replace(ch, ch + "<wbr>")
    return "<code>" + t + "</code>"


def inline(text):
    codes = []

    def stash(m):
        codes.append(m.group(1))
        return "\x00%d\x00" % (len(codes) - 1)

    t = re.sub(r"`([^`]+)`", stash, text)
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<!\*)\*([^*]+?)\*(?!\*)", r"<i>\1</i>", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    for i, code in enumerate(codes):
        t = t.replace("\x00%d\x00" % i, code_html(code))
    return t


def split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    cells = re.split(r"(?<!\\)\|", line)
    return [c.strip().replace("\\|", "|") for c in cells]


def parse(path):
    lines = open(path, encoding="utf-8").read().split("\n")
    doc = {"title": "", "subtitle": "", "blocks": []}
    cur = None
    i, n = 0, len(lines)

    def new_block(title):
        block = {"h2": title, "items": [], "stand": title.startswith("Наш стенд")}
        doc["blocks"].append(block)
        return block

    while i < n:
        s = lines[i].strip()

        if s.startswith("# "):
            doc["title"] = s[2:].strip()
            i += 1
            continue

        if s.startswith("## "):
            cur = new_block(s[3:].strip())
            i += 1
            continue

        if s.startswith("```"):
            body = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            if cur is not None:
                cur["items"].append(("code", body))
            continue

        if s.startswith("|"):
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            header = rows[0]
            body = [r for r in rows[1:] if not re.match(r"^[\s:\-]*$", "".join(r))]
            if cur is None:
                cur = new_block("")
            cur["items"].append(("table", (header, body)))
            continue

        if s.startswith("- "):
            items = []
            while i < n and lines[i].strip().startswith("- "):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            if cur is not None:
                cur["items"].append(("ul", items))
            continue

        if s:
            para = []
            while i < n and lines[i].strip() and not lines[i].strip().startswith(("#", "|", "- ", "```")):
                para.append(lines[i].strip())
                i += 1
            text = " ".join(para)
            if cur is None:
                doc["subtitle"] = text
            else:
                cur["items"].append(("p", text))
            continue

        i += 1

    return doc


def render_items(items):
    out = []
    for kind, data in items:
        if kind == "table":
            header, body = data
            out.append("<table><thead><tr>")
            for h in header:
                out.append("<th>" + inline(h) + "</th>")
            out.append("</tr></thead><tbody>")
            for row in body:
                out.append("<tr>")
                for idx, cell in enumerate(row):
                    klass = ' class="c"' if idx == 0 else ""
                    out.append("<td%s>%s</td>" % (klass, inline(cell)))
                out.append("</tr>")
            out.append("</tbody></table>")
        elif kind == "ul":
            out.append("<ul>")
            for item in data:
                out.append("<li>" + inline(item) + "</li>")
            out.append("</ul>")
        elif kind == "code":
            out.append("<pre><code>" + esc("\n".join(data)) + "</code></pre>")
        elif kind == "p":
            out.append("<p>" + inline(data) + "</p>")
    return "".join(out)


def render_html(path, total, fs=None, pad=0.0, measure=False):
    doc = parse(path)
    base = os.path.basename(path)
    num = base.split("-", 1)[0]

    main = [b for b in doc["blocks"] if not b["stand"]]
    stand = [b for b in doc["blocks"] if b["stand"]]

    main_html = "".join(
        '<section class="blk"><h2>%s</h2>%s</section>' % (inline(b["h2"]), render_items(b["items"]))
        for b in main
    )
    stand_html = "".join(
        '<div class="box"><h2>%s</h2>%s</div>' % (inline(b["h2"]), render_items(b["items"]))
        for b in stand
    )

    style = ":root { --fs: %spt; --pad: %smm; }" % (fs if fs else SIZES[0], pad)
    js = ""
    if measure:
        js = (MEASURE_JS
              .replace("__SIZES__", "[" + ", ".join(str(s) for s in SIZES) + "]")
              .replace("__PADS__", "[" + ", ".join(str(p) for p in PADS) + "]")
              .replace("__FLOOR__", str(FLOOR_FS))
              .replace("__MAXMULTI__", str(MAX_MULTI_FS)))

    return """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>%s</title>
<style>%s
%s
</style>
</head>
<body>
<div class="page">
  <header class="head">
    <div class="row"><h1>%s</h1><span class="num">%s / %d</span></div>
    <p class="sub">%s</p>
  </header>
  <div class="cols">%s</div>
  <div class="stand">%s</div>
  <div class="foot"><span>freebsd-cloud-journey · шпаргалки</span><span>%s</span></div>
</div>
%s
</body>
</html>
""" % (
        esc(doc["title"]),
        style,
        CSS,
        inline(doc["title"]),
        esc(num),
        total,
        inline(doc["subtitle"]),
        main_html,
        stand_html,
        esc(base),
        js,
    )


def find_chrome():
    env = os.environ.get("CHROME")
    if env and os.path.exists(env):
        return env
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def chrome(chrome_path, profile, args):
    cmd = [chrome_path, "--headless=new", "--disable-gpu", "--user-data-dir=" + profile] + args
    return subprocess.run(cmd, capture_output=True, text=True)


def measure(chrome_path, profile, workdir, path, total):
    out = os.path.join(workdir, os.path.basename(path)[:-3] + ".measure.html")
    open(out, "w", encoding="utf-8").write(render_html(path, total, measure=True))
    res = chrome(chrome_path, profile, ["--virtual-time-budget=3000", "--dump-dom", "file://" + out])

    def attr(name):
        m = re.search(r'data-%s="([^"]*)"' % name, res.stdout)
        return m.group(1) if m else None

    if attr("fs") is None:
        return None
    return {
        "fs": float(attr("fs")),
        "pad": float(attr("pad")),
        "fill": attr("fill"),
        "pages": int(attr("pages") or 1),
        "onepage": attr("onepage") == "1",
    }


def build_pdf(chrome_path, profile, workdir, path, total, fs, pad):
    stem = os.path.basename(path)[:-3]
    html_path = os.path.join(workdir, stem + ".html")
    pdf_path = os.path.join(os.path.dirname(path), stem + ".pdf")
    open(html_path, "w", encoding="utf-8").write(render_html(path, total, fs=fs, pad=pad))
    chrome(chrome_path, profile, [
        "--no-pdf-header-footer",
        "--virtual-time-budget=2000",
        "--print-to-pdf=" + pdf_path,
        "file://" + html_path,
    ])
    return pdf_path if os.path.exists(pdf_path) else None


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    measure_only = "--measure" in sys.argv

    here = os.path.dirname(os.path.abspath(__file__))
    base = os.path.dirname(here)                      # каталог instructions/
    all_sheets = sorted(glob.glob(os.path.join(base, "[0-9][0-9]-*.md")))
    total = len(all_sheets)

    paths = []
    for a in args:
        p = a if os.path.isabs(a) else os.path.join(base, a)
        if not os.path.exists(p):
            print("нет файла:", p)
            return 1
        paths.append(p)
    if not paths:
        paths = all_sheets

    chrome_path = find_chrome()
    if not chrome_path:
        print("Не найден Chrome/Chromium. Задайте путь переменной CHROME.")
        return 1

    workdir = tempfile.mkdtemp(prefix="cheat-pdf-")
    profile = os.path.join(workdir, "profile")
    os.makedirs(profile, exist_ok=True)

    try:
        for path in paths:
            m = measure(chrome_path, profile, workdir, path, total)
            if m is None:
                print("FAIL замер:", os.path.basename(path))
                continue
            note = "%d стр., заполнение %s%%" % (m["pages"], m["fill"])
            if measure_only:
                print("%-34s кегль=%-5s pad=%-4s %s" % (os.path.basename(path), m["fs"], m["pad"], note))
                continue
            pdf = build_pdf(chrome_path, profile, workdir, path, total, m["fs"], m["pad"])
            print("%-34s кегль=%-5s pad=%-4s %s -> %s"
                  % (os.path.basename(path), m["fs"], m["pad"], note,
                     os.path.basename(pdf) if pdf else "FAIL"))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
