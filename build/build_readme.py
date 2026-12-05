#!/usr/bin/env python3
"""Erzeugt README.md und die SVG-Grafiken der Profilseite aus den öffentlichen Repos."""

import base64
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

BUILD = Path(__file__).resolve().parent
ROOT = BUILD.parent
ASSETS = ROOT / "assets"
CONFIG = json.loads((BUILD / "config.json").read_text(encoding="utf-8"))

THEMES = {
    "light": {
        "card": "#f7f2e9", "border": "#e4dbc9", "ink": "#211c15", "text": "#3f382e",
        "muted": "#6b6151", "hair": "#d8cebb",
        "ember": "#b3411e", "ember_tint": "#f4e0d4",
        "teal": "#1c6a70", "teal_tint": "#d9e9e6",
        "brass": "#8a6410", "brass_tint": "#f1e4c3",
    },
    "dark": {
        "card": "#171b22", "border": "#2b313b", "ink": "#efe9dd", "text": "#c9c3b7",
        "muted": "#99958c", "hair": "#2f3540",
        "ember": "#f0915a", "ember_tint": "#2e221c",
        "teal": "#62c4c7", "teal_tint": "#16292b",
        "brass": "#e0b352", "brass_tint": "#2b2413",
    },
}

# Linien-Icons im Raster 24×24
ICONS = {
    "dice": '<path d="M12 2l8.66 5v10L12 22l-8.66-5V7z"/><path d="M12 6.6l5.2 8.9H6.8z"/>'
            '<path d="M12 2v4.6M3.34 7L12 6.6l8.66.4M3.34 7l3.46 8.5L3.34 17M20.66 7l-3.46 8.5 3.46 1.5M6.8 15.5L12 22l5.2-6.5"/>',
    "sunmoon": '<circle cx="8.6" cy="12" r="3.1"/>'
               '<path d="M8.6 5.4v1.5M8.6 17.1v1.5M2 12h1.5M3.9 7.3l1.1 1.1M3.9 16.7l1.1-1.1"/>'
               '<path d="M17.2 5.6a6.6 6.6 0 1 0 4.3 10.9 5.2 5.2 0 0 1-4.3-10.9z"/>',
    "chain": '<g transform="rotate(-45 12 12)"><rect x="1.6" y="8.6" width="11.4" height="6.8" rx="3.4"/>'
             '<rect x="11" y="8.6" width="11.4" height="6.8" rx="3.4"/></g>',
    "chip": '<circle cx="12" cy="12" r="9.4"/><path d="M12 8.2l3.8 3.8-3.8 3.8L8.200 12z"/>'
            '<path d="M12 2.6v2.8M12 18.6v2.8M3.86 7.3l2.42 1.4M17.72 15.300l2.42 1.4M3.86 16.700l2.42-1.4M17.72 8.700l2.42-1.4"/>',
    "book": '<path d="M12 6.6C9.9 5 6.9 4.5 3.4 5v13c3.5-.5 6.5 0 8.6 1.6 2.1-1.6 5.1-2.1 8.6-1.6V5c-3.5-.5-6.5 0-8.6 1.6z"/>'
            '<path d="M12 6.6v13"/>',
    "planet": '<circle cx="12" cy="12" r="5.4"/>'
              '<path d="M7.1 14.3C4 15.900 2.200 17.400 2.700 18.300c.7 1.300 5.800-.300 11.400-3.500s9.600-6.800 8.900-8.100c-.5-.9-2.800-.5-6 .8"/>',
    "cube": '<path d="M12 2.5l8.2 4.75v9.5L12 21.5l-8.2-4.75v-9.5z"/><path d="M12 12l8.2-4.75M12 12v9.5M12 12L3.8 7.25"/>',
}
ICON_KEYWORDS = [
    ("dice", "dice"), ("roll", "dice"), ("day", "sunmoon"), ("night", "sunmoon"), ("light", "sunmoon"),
    ("link", "chain"), ("benny", "chip"), ("wound", "chip"), ("scifi", "planet"), ("sci-fi", "planet"),
    ("translation", "book"), ("german", "book"),
]


class Face:
    def __init__(self, filename):
        path = BUILD / "fonts" / filename
        self.hbfont = hb.Font(hb.Face(path.read_bytes()))
        self.tt = TTFont(path)
        self.glyphs = self.tt.getGlyphSet()
        self.order = self.tt.getGlyphOrder()
        self.upem = self.tt["head"].unitsPerEm

    def _shape(self, text):
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hbfont, buf, {"kern": True, "liga": True})
        return buf.glyph_infos, buf.glyph_positions

    def width(self, text, size, tracking=0.0):
        _, pos = self._shape(text)
        return sum(p.x_advance for p in pos) * size / self.upem + tracking * max(len(pos) - 1, 0)

    def path(self, text, size, x, y, tracking=0.0, anchor="start"):
        """Text als SVG-Pfad; y ist die Grundlinie."""
        if anchor != "start":
            w = self.width(text, size, tracking)
            x -= w if anchor == "end" else w / 2
        scale = size / self.upem
        pen = SVGPathPen(self.glyphs, ntos=lambda v: f"{v:.2f}".rstrip("0").rstrip("."))
        infos, pos = self._shape(text)
        cx = x
        for info, p in zip(infos, pos):
            name = self.order[info.codepoint]
            t = (scale, 0, 0, -scale, cx + p.x_offset * scale, y - p.y_offset * scale)
            self.glyphs[name].draw(TransformPen(pen, t))
            cx += p.x_advance * scale + tracking
        return pen.getCommands()

    def wrap(self, text, size, max_width, max_lines):
        words, lines, cur = text.split(), [], ""
        for i, word in enumerate(words):
            trial = f"{cur} {word}".strip()
            if self.width(trial, size) <= max_width or not cur:
                cur = trial
                continue
            lines.append(cur)
            cur = word
            if len(lines) == max_lines:
                break
        if len(lines) < max_lines:
            lines.append(cur)
        elif cur:
            last = lines[-1]
            while last and self.width(last + " …", size) > max_width:
                last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
            lines[-1] = last.rstrip(" ,.;:") + " …"
        return lines


DISPLAY = Face("LeagueGothic-Regular.ttf")
SERIF = Face("Vollkorn-Regular.ttf")
ITALIC = Face("Vollkorn-Italic.ttf")
MONO = Face("IBMPlexMono-Medium.ttf")


def api(url, raw=False):
    headers = {"User-Agent": "profile-readme-builder", "Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    elif "api.github.com" in url and shutil.which("gh"):
        # Lokaler Lauf: anonyme Abfragen sind auf 60 je Stunde begrenzt, die angemeldete GitHub-CLI nicht.
        run = subprocess.run(["gh", "api", url], capture_output=True)
        if run.returncode == 0:
            return run.stdout if raw else json.loads(run.stdout)
        if b"HTTP 404" in run.stderr:
            return None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
            data = resp.read()
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise
    return data if raw else json.loads(data)


def pick_group(repo, systems):
    name, topics = repo["name"].lower(), set(repo.get("topics") or [])
    for group in sorted(CONFIG["groups"], key=lambda g: -g.get("priority", 0)):
        if (topics & set(group.get("topics", [])) or set(systems) & set(group.get("systems", []))
                or any(p in name for p in group.get("name_patterns", []))):
            return group["id"]
    return next(g["id"] for g in CONFIG["groups"] if g.get("default"))


def pick_icon(name):
    hits = [(name.find(key), icon) for key, icon in ICON_KEYWORDS if key in name]
    return min(hits)[1] if hits else "cube"


def avatar_data_uri():
    """Profilbild als eingebettete Daten: ein SVG, das als Bild geladen wird, darf nichts von außen nachladen."""
    profile = api(f'https://api.github.com/users/{CONFIG["user"]}') or {}
    if not profile.get("avatar_url"):
        return None
    sep = "&" if "?" in profile["avatar_url"] else "?"
    data = api(f'{profile["avatar_url"]}{sep}s=192', raw=True)
    if not data:
        return None
    mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def collect():
    user = CONFIG["user"]
    repos = api(f"https://api.github.com/users/{user}/repos?per_page=100&type=owner")
    if repos is None:
        sys.exit(f"Konto {user} nicht gefunden")
    modules = []
    for repo in repos:
        name = repo["name"]
        if repo["private"] or repo["fork"] or repo["archived"] or name in CONFIG["exclude"]:
            continue
        over = CONFIG["overrides"].get(name, {})
        if over.get("hidden"):
            continue
        raw = api(f"https://raw.githubusercontent.com/{user}/{name}/{repo['default_branch']}/module.json", raw=True)
        manifest = json.loads(raw) if raw else {}
        release = api(f"https://api.github.com/repos/{user}/{name}/releases/latest") or {}
        title = over.get("title") or manifest.get("title") or name.replace("-", " ").title()
        title = re.sub(r"^Arga['’]s\s+", "", title)
        title = re.sub(r"\s*[\[(](German|SWADE)[\])]\s*$", "", title)
        compat = manifest.get("compatibility") or {}
        lo, hi = str(compat.get("minimum") or ""), str(compat.get("verified") or "")
        foundry = f"{lo}–{hi}" if lo and hi and lo != hi else (hi or lo)
        systems = [s["id"] for s in (manifest.get("relationships") or {}).get("systems", [])]
        group = over.get("group") or pick_group(repo, systems)
        if not systems and "swade" in name.lower():
            systems = ["swade"]
        system = over.get("system") or (" · ".join(s.upper() for s in systems) if systems else "ANY SYSTEM")
        modules.append({
            "repo": name,
            "url": repo["html_url"],
            "title": title,
            "description": (over.get("description") or repo.get("description") or "").strip(),
            "version": (release.get("tag_name") or manifest.get("version") or "").lstrip("v"),
            "foundry": foundry,
            "system": system,
            "group": group,
            "icon": over.get("icon") or pick_icon(name.lower()),
            "order": over.get("order", 100),
            "also_in": over.get("also_in", {}),
        })
    rank = {g["id"]: i for i, g in enumerate(CONFIG["groups"])}
    modules.sort(key=lambda m: (rank[m["group"]], m["order"], m["title"].lower()))
    return modules


def svg(width, height, body, label, x=0, y=0):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x:g} {y:g} {width:g} {height:g}" width="{width:g}" '
            f'height="{height:g}" role="img" aria-label="{html.escape(label, quote=True)}">{body}</svg>\n')


def token(cx, cy, r, icon, accent, tint, icon_size):
    s = icon_size / 24
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{tint}" stroke="{accent}" stroke-width="2"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r - 4.5}" fill="none" stroke="{accent}" stroke-opacity=".38"/>'
            f'<g transform="translate({cx - icon_size / 2} {cy - icon_size / 2}) scale({s:.4f})" fill="none" '
            f'stroke="{accent}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{ICONS[icon]}</g>')


PAD = 8
CARD_W, CARD_H = 424, 208
# Anteil der Gruppenfarbe in Kachelfläche und Kachelrand
TINT = {"light": (.07, .30), "dark": (.085, .34)}


def mix(base, accent, share):
    a, b = (int(base[i:i + 2], 16) for i in (1, 3, 5)), (int(accent[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(a, b))


def card(mod, group, theme):
    c = THEMES[theme]
    accent, tint = c[group["accent"]], c[group["accent"] + "_tint"]
    w, h, x0, y0 = CARD_W, CARD_H, PAD, PAD
    fill_share, edge_share = TINT[theme]
    out = [f'<rect x="{x0 + .5}" y="{y0 + .5}" width="{w - 1}" height="{h - 1}" rx="14" '
           f'fill="{mix(c["card"], accent, fill_share)}" stroke="{mix(c["border"], accent, edge_share)}"/>']
    out.append(token(x0 + 48, y0 + 50, 26, mod["icon"], accent, tint, 27))

    tx, tw = x0 + 90, w - 90 - 24
    title, size = mod["title"].upper(), 31.0
    while size > 23 and DISPLAY.width(title, size, .4) > tw:
        size -= .5
    while DISPLAY.width(title, size, .4) > tw:
        title = title[:-2].rstrip() + "…"
    out.append(f'<path fill="{c["ink"]}" d="{DISPLAY.path(title, size, tx, y0 + 50, .4)}"/>')
    out.append(f'<path fill="{accent}" d="{MONO.path(mod["system"], 10.5, tx, y0 + 69, 1.3)}"/>')

    marked = re.compile("(" + "|".join(re.escape(t) for t in group.get("highlight", [])) + ")") if group.get("highlight") else None
    for i, line in enumerate(SERIF.wrap(mod["description"], 15.6, w - 48, 3)):
        lx, ly = x0 + 24, y0 + 106 + i * 21.5
        pieces = marked.split(line) if marked else [line]
        for n, piece in enumerate(pieces):
            if piece.strip():
                fill = accent if n % 2 else c["text"]
                out.append(f'<path fill="{fill}" d="{SERIF.path(piece, 15.6, lx, ly)}"/>')
            lx += SERIF.width(piece, 15.6)

    fy = y0 + h - 40
    out.append(f'<path d="M{x0 + 24} {fy}H{x0 + w - 24}" stroke="{mix(c["hair"], accent, edge_share)}"/>')
    meta = []
    if mod["version"]:
        meta.append(f'v{mod["version"]}')
    if mod["foundry"]:
        meta.append(f'FOUNDRY {mod["foundry"]}')
    out.append(f'<path fill="{c["muted"]}" d="{MONO.path("  ·  ".join(meta), 10.5, x0 + 24, fy + 24, .9)}"/>')
    ax, ay = x0 + w - 24, fy + 15
    out.append(f'<path d="M{ax - 9} {ay + 9}l9-9M{ax - 7} {ay}h7v7" fill="none" stroke="{accent}" '
               f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>')
    label = f'{mod["title"]} – {mod["description"]}'
    return svg(w + 2 * PAD, h + 2 * PAD, "".join(out), label)


BANNER_W = 880


def banner(modules, groups, theme, avatar):
    c = THEMES[theme]
    x0, w = PAD, BANNER_W - 2 * PAD
    first, second = CONFIG["wordmark"]
    size, base = 124.0, 118
    out, wx = [], x0 - 3
    if avatar:
        r, cx, cy = 44, x0 + 46, base - 44.5
        out.append(f'<clipPath id="a"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>'
                   f'<image href="{avatar}" x="{cx - r}" y="{cy - r}" width="{2 * r}" height="{2 * r}" '
                   f'clip-path="url(#a)" preserveAspectRatio="xMidYMid slice"/>'
                   f'<circle cx="{cx}" cy="{cy}" r="{r + .5}" fill="none" stroke="{c["ink"]}" stroke-width="1.2"/>')
        wx = x0 + 110
    out.append(f'<path fill="{c["ink"]}" d="{DISPLAY.path(first, size, wx, base, 1)}"/>')
    x = wx + DISPLAY.width(first, size, 1) + 15
    dot = x + 9
    out.append(f'<circle cx="{dot:.1f}" cy="{base - 44}" r="9" fill="{c["ember"]}"/>')
    out.append(f'<path fill="{c["ink"]}" d="{DISPLAY.path(second, size, x + 33, base, 1)}"/>')

    shown = modules[:8]
    for i, mod in enumerate(shown):
        group = groups[mod["group"]]
        col, row = divmod(i, 2)
        cx = x0 + w - 33 - col * 70 - row * 35
        cy = 34 + row * 60
        out.append(token(cx, cy, 31, mod["icon"], c[group["accent"]], c[group["accent"] + "_tint"], 31))

    out.append(f'<path fill="{c["text"]}" d="{ITALIC.path(CONFIG["tagline"], 23, x0, base + 46)}"/>')
    ry = base + 70
    out.append(f'<path d="M{x0} {ry}H{x0 + w}" stroke="{c["ink"]}" stroke-width="3"/>')
    out.append(f'<path d="M{x0} {ry + 6.5}H{x0 + w}" stroke="{c["ink"]}"/>')
    counts = [f'{len(members_of(modules, g))}× {g.get("short", g["label"]).upper()}'
              for g in CONFIG["groups"] if members_of(modules, g)]
    out.append(f'<path fill="{c["muted"]}" d="{MONO.path("   ·   ".join(counts), 11, x0, ry + 30, 1.4)}"/>')
    out.append(f'<path fill="{c["muted"]}" d="{MONO.path("FOUNDRY VTT", 11, x0 + w, ry + 30, 1.4, "end")}"/>')
    return "".join(out), ry + 44, dot, base


def banner_slices(modules, groups, avatar):
    """Zerlegt den Kopf in Streifen, damit der Punkt der Wortmarke ein eigenes, verlinkbares Bild wird.

    Ein README kennt keine Bildkarten und keine Links innerhalb eines Bildes. Die Schnitte liegen in leerer
    Fläche, deshalb fällt ein Spalt zwischen den Teilen nicht auf. Liefert je Teil Name, Ausschnitt und Breite.
    """
    files = {}
    for theme in THEMES:
        body, height, dot, base = banner(modules, groups, theme, avatar)
        label = f'{CONFIG["wordmark"][0]}-{CONFIG["wordmark"][1]} – {CONFIG["tagline"]}'
        cut = base + 18
        left, right = round(dot - 15), round(dot + 15)
        parts = {"banner-left": (0, 0, left, cut), "banner-dot": (left, 0, right - left, cut),
                 "banner-right": (right, 0, BANNER_W - right, cut), "banner-bottom": (0, cut, BANNER_W, height - cut)}
        for name, (x, y, w, h) in parts.items():
            files[f"{name}-{theme}.svg"] = svg(w, h, body, label, x, y)
    pct = {name: w / BANNER_W * 100 for name, (x, y, w, h) in parts.items()}
    # Die Summe einer Zeile bleibt knapp unter 100 %, sonst rutscht der rechte Teil durch Rundung in die nächste Zeile.
    widths = {name: f"{v:.3f}%" for name, v in pct.items()}
    widths["banner-right"] = f'{100 - pct["banner-left"] - pct["banner-dot"] - 0.01:.3f}%'
    widths["banner-bottom"] = "100%"
    return files, widths


def section(group, count, theme):
    c = THEMES[theme]
    accent = c[group["accent"]]
    x0, w = PAD, BANNER_W - 2 * PAD
    label = group["label"].upper()
    top = 30
    out = [f'<circle cx="{x0 + 6}" cy="{top + 22}" r="6" fill="{accent}"/>',
           f'<path fill="{c["ink"]}" d="{DISPLAY.path(label, 30, x0 + 22, top + 33, 1.2)}"/>']
    lx = x0 + 22 + DISPLAY.width(label, 30, 1.2)
    if group.get("qualifier"):
        qualifier = f'({group["qualifier"].upper()})'
        out.append(f'<path fill="{accent}" d="{DISPLAY.path(qualifier, 30, lx + 9, top + 33, 1.2)}"/>')
        lx += 9 + DISPLAY.width(qualifier, 30, 1.2)
    lx += 18
    num = f"{count} MOD" + ("S" if count != 1 else "")
    nw = MONO.width(num, 11, 1.4)
    out.append(f'<path d="M{lx:.1f} {top + 22.5}H{x0 + w - nw - 14:.1f}" stroke="{c["hair"]}"/>')
    out.append(f'<path fill="{c["muted"]}" d="{MONO.path(num, 11, x0 + w, top + 26.5, 1.4, "end")}"/>')
    return svg(BANNER_W, top + 44, "".join(out), full_label(group))


def prose(markup, theme, signoff=None, rule=False):
    """Fließtext als Grafik. <b> hebt in der Schriftfarbe der Überschriften hervor, <em> setzt kursiv."""
    c = THEMES[theme]
    x0, w, size, lead = PAD, BANNER_W - 2 * PAD, 17.5, 26
    words, bold, italic = [], False, False
    for part in re.split(r"(</?(?:b|em)>)", markup):
        if part in ("<b>", "</b>"):
            bold = part == "<b>"
        elif part in ("<em>", "</em>"):
            italic = part == "<em>"
        else:
            words += [(word, bold, italic) for word in html.unescape(part).split()]
    space = SERIF.width(" ", size)
    lines, line, used = [], [], 0.0
    for word, is_bold, is_italic in words:
        face = ITALIC if is_italic else SERIF
        width = face.width(word, size)
        if line and used + space + width > w:
            lines.append(line)
            line, used = [], 0.0
        used += (space if line else 0) + width
        line.append((word, face, c["ink"] if is_bold else c["text"], used - width))
    if line:
        lines.append(line)
    y = 22 if rule else 0
    out = [f'<path d="M{x0} 6.5H{x0 + w}" stroke="{c["hair"]}"/>'] if rule else []
    for row in lines:
        y += lead
        for word, face, fill, offset in row:
            out.append(f'<path fill="{fill}" d="{face.path(word, size, x0 + offset, y - 6)}"/>')
    if signoff:
        y += lead + 18
        out.append(f'<path fill="{c["muted"]}" d="{ITALIC.path(signoff, 19, BANNER_W / 2, y - 6, anchor="middle")}"/>')
    plain = re.sub(r"<[^>]+>", "", markup) + (f" {signoff}" if signoff else "")
    return svg(BANNER_W, y + 6, "".join(out), html.unescape(plain))


MORE_W, MORE_H = 560, 68


def more_button(label, theme):
    """Knopf für die READMEs der einzelnen Module; führt zur Profilseite."""
    c = THEMES[theme]
    w, h = MORE_W - 8, MORE_H - 8
    target = f'GITHUB.COM/{CONFIG["user"].upper()}'
    out = [f'<rect x="4" y="4" width="{w}" height="{h}" rx="13" fill="{c["ink"]}"/>',
           f'<circle cx="34" cy="{4 + h / 2}" r="7.5" fill="{c["ember"]}"/>',
           f'<path fill="{c["card"]}" d="{DISPLAY.path(label.upper(), 31, 54, 4 + h / 2 + 11.5, 1.3)}"/>']
    ax, ay = 4 + w - 28, 4 + h / 2
    out.append(f'<path d="M{ax - 18} {ay}h18M{ax - 7.5} {ay - 7.5}l7.5 7.5-7.5 7.5" fill="none" stroke="{c["ember"]}" '
               f'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>')
    out.append(f'<path fill="{c["card"]}" fill-opacity=".72" d="{MONO.path(target, 10.5, ax - 34, ay + 4, 1.3, "end")}"/>')
    return svg(MORE_W, MORE_H, "".join(out), label)


def members_of(modules, group):
    """Module der Gruppe; ein Modul kann zusätzlich in weiteren Gruppen stehen und dort eigene Angaben tragen."""
    found = []
    for mod in modules:
        if mod["group"] == group["id"]:
            found.append(mod)
        elif group["id"] in mod["also_in"]:
            found.append({**mod, **mod["also_in"][group["id"]]})
    return sorted(found, key=lambda m: (m["order"], m["title"].lower()))


def banner_html(widths):
    alt = f'{CONFIG["user"]} – {CONFIG["tagline"]}'
    dot = picture("banner-dot", "·", widths["banner-dot"])
    if CONFIG.get("banner_link"):
        dot = f'<a href="{CONFIG["banner_link"]}">{dot}</a>'
    # Ohne Leerraum zwischen den Teilen, sonst bricht die obere Zeile um.
    return ("<p>" + picture("banner-left", alt, widths["banner-left"]) + dot
            + picture("banner-right", "", widths["banner-right"]) + "<br>"
            + picture("banner-bottom", "", widths["banner-bottom"]) + "</p>")


def full_label(group):
    return f'{group["label"]} ({group["qualifier"]})' if group.get("qualifier") else group["label"]


def picture(name, alt, width):
    return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="assets/{name}-dark.svg">'
            f'<img src="assets/{name}-light.svg" width="{width}" alt="{html.escape(alt, quote=True)}"></picture>')


def main():
    modules = collect()
    if not modules:
        sys.exit("Keine öffentlichen Repos gefunden – nichts geschrieben")
    groups = {g["id"]: g for g in CONFIG["groups"]}

    shutil.rmtree(ASSETS, ignore_errors=True)
    (ASSETS / "cards").mkdir(parents=True)
    avatar = avatar_data_uri() if CONFIG.get("show_avatar") else None
    slices, widths = banner_slices(modules, groups, avatar)
    for name, content in slices.items():
        (ASSETS / name).write_text(content, encoding="utf-8")

    for lang, label in CONFIG.get("more", {}).items():
        for theme in THEMES:
            (ASSETS / f"more-{lang}-{theme}.svg").write_text(more_button(label, theme), encoding="utf-8")

    parts = ["<!-- Automatisch erzeugt von build/build_readme.py – Texte und Gruppen stehen in build/config.json -->",
             banner_html(widths)]
    for group in CONFIG["groups"]:
        members = members_of(modules, group)
        if not members:
            continue
        for theme in THEMES:
            (ASSETS / f'section-{group["id"]}-{theme}.svg').write_text(section(group, len(members), theme), encoding="utf-8")
        parts.append(f'<p>{picture("section-" + group["id"], full_label(group), "100%")}</p>')
        if group.get("intro"):
            for theme in THEMES:
                (ASSETS / f'intro-{group["id"]}-{theme}.svg').write_text(prose(group["intro"], theme), encoding="utf-8")
            plain = html.unescape(re.sub(r"<[^>]+>", "", group["intro"]))
            parts.append(f'<p>{picture("intro-" + group["id"], plain, "100%")}</p>')
        cards = []
        for mod in members:
            for theme in THEMES:
                (ASSETS / "cards" / f'{mod["repo"]}.{group["id"]}-{theme}.svg').write_text(card(mod, group, theme), encoding="utf-8")
            alt = f'{mod["title"]} – {mod["description"]}'
            if mod["version"]:
                alt += f' (v{mod["version"]})'
            cards.append(f'<a href="{mod["url"]}">{picture(f'cards/{mod["repo"]}.{group["id"]}', alt, "50%")}</a>')
        # Kein Leerraum zwischen den Karten: zwei Karten zu je 50 % passen nur ohne Wortabstand in eine Zeile.
        parts.append("<p>" + "".join(cards) + "</p>")
    if CONFIG.get("footer"):
        for theme in THEMES:
            (ASSETS / f"footer-{theme}.svg").write_text(
                prose(CONFIG["footer"], theme, CONFIG.get("signoff"), rule=True), encoding="utf-8")
        plain = html.unescape(re.sub(r"<[^>]+>", "", CONFIG["footer"]))
        parts.append(f'<p>{picture("footer", plain, "100%")}</p>')
    (ROOT / "README.md").write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    print(f"{len(modules)} Module geschrieben")


if __name__ == "__main__":
    main()
