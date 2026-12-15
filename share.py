"""Bagikan ringkasan PACU: teks siap kirim (WhatsApp) dan gambar PNG dashboard.

Modul ini tidak bergantung pada Streamlit, jadi bisa diuji terpisah. Gambar dibuat dengan Pillow
(tanpa browser), sehingga ringan dan jalan di Streamlit Cloud.
"""
from __future__ import annotations

import io
import os
from datetime import datetime
from urllib.parse import quote

import core

# ----------------------------------------------------------------------------
# 1) Data ringkasan (dipakai bersama oleh teks dan gambar)
# ----------------------------------------------------------------------------
_DOT = {"green": "🟢", "orange": "🟠", "red": "🔴"}


def _status(rate: float) -> str:
    return core.status_class(rate)  # "green" | "orange" | "red"


def _card(key: str, totals: dict, targets: dict, month: str) -> dict:
    pkeys = core.PARTS.get(key)
    summ = core.card_summary(key, totals, targets)
    blocks = []
    for pk in (pkeys or [key]):
        real, tgt = totals.get(pk, 0), core.num(targets.get(pk))
        low_ok = core.lower_is_better(pk)
        rate = core.achievement_for(pk, real, tgt)
        blocks.append({
            "name": core.name_at(pk, month) if pkeys else "",
            "real": core.fmt_value(pk, real),
            "target": core.fmt_value(pk, tgt) + (" maks" if low_ok else ""),
            "rate": rate, "status": "Belum diisi" if core.no_data(pk, real) else core.status_text_for(pk, rate),
            "low": low_ok,
            "done": (not low_ok) and core.num(real) >= tgt > 0,
            "note": core.gap_text(pk, real, tgt),
        })
    sub = ""
    if pkeys and summ["uniform"]:
        sub = (f"Total {core.fmt_value(pkeys[0], summ['real'])}/{core.fmt_value(pkeys[0], summ['target'])}")
    elif pkeys:
        sub = "Rata-rata capaian bagian"
    low = summ.get("lowest")
    return {"name": core.name_at(key, month), "rate": summ["rate"], "multi": bool(pkeys), "blocks": blocks,
            "sub": sub, "lowest": (core.name_at(low[0], month), low[1]) if low else None}


def build_snapshot(state: dict, employees: list, records: list, totals: dict, targets: dict, month: str,
                   n_months: int, period_label: str, title: str, tagline: str, top_n: int = 5) -> dict:
    kp = core.kpis(employees, records, n_months)
    ranking = core.aggregate_by_employee(employees, records, False, n_months)
    groups = []
    for cat, keys in core.group_cards(state):
        cards = [_card(k, totals, targets, month) for k in keys]
        avg = sum(min(c["rate"], 100) for c in cards) / len(cards) if cards else 0.0
        groups.append({"name": cat["name"] if cat else None, "avg": avg, "cards": cards,
                       "done": sum(1 for c in cards if c["rate"] >= 100)})
    return {
        "title": title, "tagline": tagline, "period": period_label,
        "updated": core.fmt_last_update(state.get("lastUpdate")).replace("Last update: ", ""),
        "kpi": {**kp, "active": len(ranking)},
        "groups_emp": core.group_summary(employees, records, n_months),
        "cat_groups": groups,
        "ranking": [{"name": r["employeeName"], "group": r["group"], "point": r["point"], "rate": r["rate"],
                     "target": r["target"], "count": r["count"]} for r in ranking[:top_n]],
    }


# ----------------------------------------------------------------------------
# 2) Teks (format WhatsApp: *tebal*)
# ----------------------------------------------------------------------------
def _n(x) -> str:
    return core.fmt_num(x)


def build_text(snap: dict) -> str:
    kp = snap["kpi"]
    L = [f"*{snap['title']} · {snap['tagline']}*",
         f"Periode: {snap['period']}",
         f"Update: {snap['updated']}", "",
         "*Ringkasan*",
         f"• Total input: {kp['records']}",
         f"• Base point: {_n(kp['points'])}",
         f"• Rata-rata achievement: {core.fmt_pct(kp['avg'])} ({kp['active']} karyawan aktif)",
         f"• Mencapai target (≥100%): {kp['high']} orang",
         f"• Top performer: {kp['top']}", ""]
    for g in snap["cat_groups"]:
        if g["name"] is not None:
            L.append(f"*{g['name']}* · {core.fmt_pct(g['avg'])} · {g['done']}/{len(g['cards'])} tercapai")
        else:
            L.append("*Capaian Produk*")
        for c in g["cards"]:
            if not c["multi"]:
                b = c["blocks"][0]
                L.append(f"{_DOT[_status(c['rate'])]} {c['name']}: {b['real']}/{b['target']} "
                         f"({b['status'] if b['low'] else core.fmt_pct(c['rate'])})")
            else:
                L.append(f"{_DOT[_status(c['rate'])]} {c['name']}: {core.fmt_pct(c['rate'])}"
                         + (f" · {c['sub']}" if c["sub"] and c["sub"].startswith("Total") else " (rata-rata bagian)")
                         + (f" · terendah {c['lowest'][0]} {core.fmt_pct(c['lowest'][1])}" if c["lowest"] else ""))
                for b in c["blocks"]:
                    L.append(f"     – {b['name']}: {b['real']}/{b['target']} "
                             f"({b['status'] if b['low'] else core.fmt_pct(b['rate'])})")
        L.append("")
    need = [(c["name"], c["rate"], g["name"]) for g in snap["cat_groups"] for c in g["cards"] if c["rate"] < 80]
    L.append("*Perlu didorong (di bawah 80%)*")
    if need:
        for nm, rt, _cat in sorted(need, key=lambda x: x[1]):
            L.append(f"🔴 {nm} {core.fmt_pct(rt)}")
    else:
        L.append("Semua produk sudah di atas 80% 👍")
    L.append("")
    if snap["ranking"]:
        L.append(f"*Top {len(snap['ranking'])} Karyawan*")
        for i, r in enumerate(snap["ranking"], 1):
            L.append(f"{i}. {r['name']} ({r['group']}) · {core.fmt_pct(r['rate'])} · {_n(r['point'])}/{r['target']} poin")
    return "\n".join(L).strip()


def whatsapp_link(text: str) -> str | None:
    """Tautan yang membuka WhatsApp dengan teks terisi. None bila teks terlalu panjang untuk tautan."""
    q = quote(text, safe="")
    return f"https://wa.me/?text={q}" if len(q) <= 7000 else None


# ----------------------------------------------------------------------------
# 3) Gambar PNG
# ----------------------------------------------------------------------------
_FONT_DIRS = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "fonts"),
    "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/share/fonts/TTF",
    "/usr/share/fonts/truetype/liberation", "/usr/share/fonts/truetype/noto",
    "/Library/Fonts", "C:/Windows/Fonts",
]
_FONT_FILES = {
    False: ["DejaVuSans.ttf", "LiberationSans-Regular.ttf", "NotoSans-Regular.ttf", "Arial.ttf", "arial.ttf"],
    True: ["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"],
}
_COL = {"navy": "#062b63", "blue": "#0055b8", "green": "#14a44d", "orange": "#f59e0b", "red": "#d93025",
        "gray": "#6b7280", "soft": "#f5f7fb", "line": "#dfe7f2", "ink": "#0f172a", "bar": "#e6edf7",
        "white": "#ffffff", "page": "#eef3fa"}
SCALE = 2          # digambar 2x lalu diperkecil agar tepinya halus
W = 1800           # lebar gambar akhir (px): lebih lebar supaya kartu produk berjajar 3 kolom (tidak terlalu panjang ke bawah)
NCOL = 3           # jumlah kolom kartu produk
PAD = 36


def _font_path(bold: bool) -> str | None:
    for d in _FONT_DIRS:
        for f in _FONT_FILES[bold]:
            p = os.path.join(d, f)
            if os.path.exists(p):
                return p
    return None


class _Canvas:
    def __init__(self, height: int):
        from PIL import Image, ImageDraw
        self.Image = Image
        self.im = Image.new("RGB", (W * SCALE, height * SCALE), _COL["page"])
        self.d = ImageDraw.Draw(self.im)
        self._fonts: dict = {}

    def font(self, size: int, bold: bool = False):
        from PIL import ImageFont
        k = (size, bold)
        if k not in self._fonts:
            p = _font_path(bold)
            try:
                self._fonts[k] = ImageFont.truetype(p, size * SCALE) if p else ImageFont.load_default(size * SCALE)
            except Exception:  # noqa: BLE001 - Pillow lama tanpa load_default(size)
                self._fonts[k] = ImageFont.load_default()
        return self._fonts[k]

    def rect(self, x, y, w, h, fill=None, r=0, outline=None, width=1):
        s = SCALE
        box = [x * s, y * s, (x + w) * s - 1, (y + h) * s - 1]
        if r:
            self.d.rounded_rectangle(box, radius=r * s, fill=fill, outline=outline, width=width * s)
        else:
            self.d.rectangle(box, fill=fill, outline=outline, width=width * s)

    def text(self, x, y, s, size=20, bold=False, fill="#0f172a", anchor="la"):
        self.d.text((x * SCALE, y * SCALE), s, font=self.font(size, bold), fill=fill, anchor=anchor)

    def width(self, s, size=20, bold=False) -> float:
        return self.d.textlength(s, font=self.font(size, bold)) / SCALE

    def fit(self, s: str, size: int, bold: bool, max_w: float) -> str:
        if self.width(s, size, bold) <= max_w:
            return s
        while s and self.width(s + "…", size, bold) > max_w:
            s = s[:-1]
        return s + "…"

    def bar(self, x, y, w, h, rate, color):
        self.rect(x, y, w, h, _COL["bar"], r=h // 2)
        fw = int(w * max(0.0, min(rate, 100)) / 100)
        if fw > 0:
            self.rect(x, y, max(fw, h), h, color, r=h // 2)


def _balance(hs: list[int], k: int = NCOL) -> list[int]:
    """Bagi kartu ke k kolom (0..k-1) supaya kolom terpanjang sependek mungkin; urutan dalam kolom tetap.
    Sama-sama seimbang -> pilih yang paling mirip urutan berbaris (kiri, tengah, kanan, kiri, ...)."""
    n = len(hs)
    if k ** n > 120000:  # terlalu banyak untuk dicoba semua: ambil kolom terpendek satu per satu
        out, tot = [], [0] * k
        for h in hs:
            j = min(range(k), key=lambda c: (tot[c], c))
            out.append(j)
            tot[j] += h
        return out
    from itertools import product
    best, best_key = [0] * n, None
    for combo in product(range(k), repeat=n):
        tot = [0] * k
        for h, c in zip(hs, combo):
            tot[c] += h
        alt = sum(1 for i, c in enumerate(combo) if c != i % k)  # selisih dari pola berbaris
        key = (max(tot), alt)
        if best_key is None or key < best_key:
            best_key, best = key, list(combo)
    return best


def _card_height(c: dict) -> int:
    if not c["multi"]:
        return 158
    h = 78 + (22 if c["sub"] else 0) + (22 if c["lowest"] else 0)
    return h + 58 * len(c["blocks"]) - 6


def _draw_card(cv: _Canvas, x: int, y: int, w: int, h: int, c: dict) -> None:
    col = _COL[_status(c["rate"])]
    cv.rect(x, y, w, h, _COL["white"], r=18, outline=_COL["line"], width=2)
    cv.rect(x, y + 18, 6, h - 36, col, r=3)  # garis status di sisi kiri
    ix, iw = x + 26, w - 52
    pct = core.fmt_pct(c["rate"])
    cv.text(x + w - 26, y + 18, pct, 30, True, col, "ra")
    cv.text(ix, y + 20, cv.fit(c["name"].upper(), 22, True, iw - cv.width(pct, 30, True) - 16), 22, True, _COL["navy"])
    if not c["multi"]:
        b = c["blocks"][0]
        cv.text(ix, y + 56, b["real"], 34, True, _COL["ink"])
        cv.text(ix + cv.width(b["real"], 34, True) + 8, y + 68, f"/ {b['target']}", 20, False, _COL["gray"])
        cv.bar(ix, y + 108, iw, 14, c["rate"], col)
        note = b["note"].replace(" 🎉", "")
        if note:
            cv.text(ix, y + 126, cv.fit(note, 15, False, iw), 15, False, _COL["gray"])
        return
    yy = y + 58
    if c["sub"]:
        cv.text(ix, yy, cv.fit(c["sub"], 17, True, iw), 17, True, _COL["gray"])
        yy += 22
    if c["lowest"]:
        lc = _COL[_status(c["lowest"][1])]
        cv.text(ix, yy, cv.fit(f"Terendah: {c['lowest'][0]} {core.fmt_pct(c['lowest'][1])}", 17, True, iw), 17, True, lc)
        yy += 22
    yy += 8
    for b in c["blocks"]:
        bc = _COL[_status(b["rate"])]
        val = f"{b['real']} / {b['target']} · {b['status'] if b['low'] else core.fmt_pct(b['rate'])}"
        cv.text(x + w - 26, yy, val, 18, False, bc, "ra")
        cv.text(ix, yy, cv.fit(b["name"], 18, True, max(60, iw - cv.width(val, 18, False) - 16)), 18, True, _COL["ink"])
        cv.bar(ix, yy + 30, iw, 10, b["rate"], bc)
        yy += 58


def build_png(snap: dict, logo_path: str | None = None) -> bytes:
    """Gambar dashboard (lebar 1800 px, kartu produk 3 kolom). Mengembalikan byte PNG."""
    kp = snap["kpi"]
    colw = (W - 2 * PAD - 20 * (NCOL - 1)) // NCOL
    # --- hitung tinggi lebih dulu (supaya kanvas pas) ---
    y = 170 + 20                       # header
    y += 118 + 24                      # KPI
    y += 40 + 138 + 24                 # judul + kartu group karyawan
    layout = []
    for g in snap["cat_groups"]:
        head = 62 if g["name"] is not None else 52
        cards_g = g["cards"]
        hs = [_card_height(c) + 16 for c in cards_g]
        assign = _balance(hs)
        heights, placed = [0] * NCOL, []
        for c, h, j in zip(cards_g, hs, assign):
            placed.append((c, j, heights[j], h - 16))
            heights[j] += h
        body = max(heights) - 16 if cards_g else 0
        layout.append((g, head, placed, body))
        y += head + body + 10
    if snap["ranking"]:
        y += 52 + 76 * ((len(snap["ranking"]) + 1) // 2) + 20
    y += 70
    cv = _Canvas(y)

    # --- header ---
    cv.rect(0, 0, W, 170, _COL["navy"])
    cv.rect(0, 160, W, 10, _COL["blue"])
    lx = PAD
    if logo_path and os.path.exists(logo_path):
        try:
            lg = cv.Image.open(logo_path).convert("RGBA")
            hh = 70
            lg = lg.resize((max(1, int(lg.width * hh / lg.height)), hh), cv.Image.LANCZOS)
            lg = lg.resize((lg.width * SCALE, lg.height * SCALE), cv.Image.LANCZOS)
            cv.rect(PAD, 36, lg.width // SCALE + 40, 94, _COL["white"], r=18)
            cv.im.paste(lg, ((PAD + 20) * SCALE, 48 * SCALE), lg)
            lx = PAD + lg.width // SCALE + 40 + 24
        except Exception:  # noqa: BLE001 - logo gagal dibaca: pakai teks saja
            logo_path = None
    if not logo_path or lx == PAD:
        cv.text(PAD, 40, snap["title"], 54, True, _COL["white"])
        cv.text(PAD, 118, snap["tagline"], 20, False, "#c9d8f2")
        left_end = PAD + cv.width(snap["title"], 54, True)
    else:
        left_end = lx
    avail = W - PAD - left_end - 30
    psize = 36
    while psize > 20 and cv.width(snap["period"], psize, True) > avail:
        psize -= 2
    cv.text(W - PAD, 42 + (36 - psize) // 2, cv.fit(snap["period"], psize, True, avail), psize, True, _COL["white"], "ra")
    cv.text(W - PAD, 96, snap["updated"], 18, False, "#c9d8f2", "ra")
    yy = 190

    # --- KPI ---
    tiles = [("TOTAL INPUT", str(kp["records"]), None), ("BASE POINT", _n(kp["points"]), None),
             ("RATA-RATA CAPAIAN", core.fmt_pct(kp["avg"]), _COL[_status(kp["avg"])]),
             ("HIGH ACHIEVERS", str(kp["high"]), None), ("TOP PERFORMER", kp["top"], None)]
    weights = [1, 1, 1.15, 1, 1.45]
    unit_w = (W - 2 * PAD - 4 * 12) / sum(weights)
    tx = PAD
    for i, (lab, val, colr) in enumerate(tiles):
        tw = unit_w * weights[i]
        cv.rect(tx, yy, tw, 118, _COL["white"], r=16, outline=_COL["line"], width=2)
        cv.text(tx + 14, yy + 14, cv.fit(lab, 12, True, tw - 28), 12, True, _COL["gray"])
        size = 36 if len(val) <= 6 else 22
        cv.text(tx + 14, yy + 44, cv.fit(val, size, True, tw - 28), size, True, colr or _COL["navy"])
        tx += tw + 12
    yy += 118 + 24

    # --- group karyawan ---
    cv.text(PAD, yy, "Capaian per Group", 26, True, _COL["navy"])
    yy += 40
    gw = (W - 2 * PAD - 3 * 12) / 4
    for i, g in enumerate(snap["groups_emp"][:4]):
        gx = PAD + i * (gw + 12)
        colr = _COL[_status(g["avg"])]
        cv.rect(gx, yy, gw, 138, _COL["white"], r=16, outline=_COL["line"], width=2)
        cv.text(gx + 16, yy + 14, g["group"], 20, True, _COL["blue"])
        cv.text(gx + gw - 16, yy + 12, core.fmt_pct(g["avg"]), 28, True, colr, "ra")
        cv.text(gx + 16, yy + 54, cv.fit(f"{g['active']}/{g['members']} aktif · {g['achieved']} tercapai", 14, False, gw - 32),
                14, False, _COL["gray"])
        cv.text(gx + 16, yy + 76, f"{_n(g['points'])} poin", 14, False, _COL["gray"])
        cv.bar(gx + 16, yy + 108, gw - 32, 12, g["avg"], colr)
    yy += 138 + 24

    # --- kartu produk ---
    colx = [PAD + i * (colw + 20) for i in range(NCOL)]
    for g, head, placed, body in layout:
        if g["name"] is not None:
            cv.rect(PAD, yy + 6, W - 2 * PAD, 46, _COL["navy"], r=14)
            cv.text(PAD + 20, yy + 16, cv.fit(g["name"], 22, True, 560), 22, True, _COL["white"])
            cv.text(W - PAD - 20, yy + 18, f"{core.fmt_pct(g['avg'])} · {g['done']}/{len(g['cards'])} tercapai",
                    19, True, "#c9d8f2", "ra")
        else:
            cv.text(PAD, yy + 4, "Target & Realisasi Produk", 26, True, _COL["navy"])
        yy += head
        for c, j, off, h in placed:
            _draw_card(cv, colx[j], yy + off, colw, h, c)
        yy += body + 10

    # --- leaderboard ---
    if snap["ranking"]:
        cv.text(PAD, yy, f"Top {len(snap['ranking'])} Karyawan", 26, True, _COL["navy"])
        yy += 52
        rw = (W - 2 * PAD - 20) // 2
        for i, r in enumerate(snap["ranking"], 1):
            colr = _COL[_status(r["rate"])]
            rx = PAD + ((i - 1) % 2) * (rw + 20)
            cv.rect(rx, yy, rw, 66, _COL["white"], r=14, outline=_COL["line"], width=2)
            medal = {1: "#f9b400", 2: "#9aa5b8", 3: "#c9803f"}.get(i, _COL["blue"])
            cv.rect(rx + 14, yy + 14, 38, 38, medal, r=19)
            cv.text(rx + 33, yy + 33, str(i), 20, True, _COL["white"], "mm")
            cv.text(rx + 70, yy + 10, cv.fit(r["name"], 22, True, 330), 22, True, _COL["ink"])
            cv.text(rx + 70, yy + 38, f"{r['group']} · {_n(r['point'])}/{r['target']} poin", 15, False, _COL["gray"])
            cv.bar(rx + 420, yy + 26, max(80, rw - 420 - 130), 14, r["rate"], colr)
            cv.text(rx + rw - 18, yy + 17, core.fmt_pct(r["rate"]), 26, True, colr, "ra")
            if i % 2 == 0:
                yy += 76
        if len(snap["ranking"]) % 2:
            yy += 76
        yy += 20

    cv.text(W / 2, yy + 8, f"Dibuat dari {snap['title']} · {datetime.now().strftime('%d/%m/%Y')}", 15, False, _COL["gray"], "ma")
    out = cv.im.crop((0, 0, W * SCALE, int(min(cv.im.height, (yy + 50) * SCALE))))
    out = out.resize((W, out.height // SCALE), cv.Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def png_to_jpg(png_bytes: bytes, quality: int = 92) -> bytes:
    """Ubah PNG hasil build_png menjadi JPG (ukuran lebih kecil, enak dikirim lewat chat)."""
    from PIL import Image
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()
