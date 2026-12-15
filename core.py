"""Logika inti PACU – Pantau Akuisisi & Capaian Unit (tanpa dependensi Streamlit, jadi bisa diuji terpisah).

Aturan bisnis:
- Setiap produk punya bobot poin.
- Setiap group (R01..R04) punya target poin per karyawan.
- Achievement rate = base point / target group * 100.
"""
from __future__ import annotations

import io
import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

# ----------------------------------------------------------------------------
# Konstanta
# ----------------------------------------------------------------------------
PRODUCT_POINTS = {
    "livin": 1,
    "merchant": 1,
    "mcy": 0.5,
    "edc": 1,
    "mtr": 1,
    "mtb": 5,
    "prioritas": 5,
    "deposito": 5,
    "kopra": 2,
}
PRODUCT_KEYS = list(PRODUCT_POINTS.keys())

PRODUCT_LABELS = {
    "livin": "Livin’ Mandiri",
    "merchant": "Livin’ Merchant",
    "mcy": "MCY/MTI",
    "edc": "EDC",
    "mtr": "MTR",
    "mtb": "MTB",
    "prioritas": "Prioritas",
    "deposito": "Deposito",
    "kopra": "Kopra",
}

# Registri produk: 9 produk bawaan + produk tambahan buatan pengguna (disimpan di state["customProducts"]).
# Dict/list di bawah diubah *di tempat* oleh apply_catalog() agar semua fungsi hitung ikut membaca produk terbaru.
_BASE_POINTS = dict(PRODUCT_POINTS)
_BASE_LABELS = dict(PRODUCT_LABELS)
PRODUCT_UNITS = {k: "jumlah" for k in PRODUCT_KEYS}  # "jumlah", "rupiah", atau "persen"
UNIT_LABELS = {"jumlah": "Jumlah", "rupiah": "Rupiah (Rp)", "persen": "Persen (%)"}
UNIT_KEYS = list(UNIT_LABELS)

# Satu kartu produk boleh terdiri dari beberapa "bagian" (mis. Kopra = Ureg + Usak). Setiap bagian punya kolom input
# sendiri, target & bobot sendiri (satuan ikut kartu induk), dan tampil sebagai blok di dalam satu kartu.
PART_PARENT: dict = {}   # kunci bagian -> kunci kartu induk
PARTS: dict = {}         # kunci kartu -> [kunci bagian]
PART_NAMES: dict = {}    # kunci bagian -> nama pendek (mis. "Ureg")
NAME_HISTORY: dict = {}    # {"YYYY-MM": {kunci: nama}} nama kartu/bagian berlaku mulai bulan tsb
WEIGHT_HISTORY: dict = {}  # {"YYYY-MM": {kunci: bobot}} bobot berlaku mulai bulan tsb (sampai ada perubahan berikutnya)
PART_INHERIT: set = set()  # bagian tanpa bobot sendiri (ikut bobot kartu induk)
_W_CACHE: dict = {}
CARD_KEYS = list(PRODUCT_KEYS)   # produk yang tampil sebagai kartu/target (tanpa bagian)
INPUT_KEYS = list(PRODUCT_KEYS)  # kolom input harian (bagian bila ada, kalau tidak kartunya sendiri)


def apply_catalog(custom_products, weight_overrides=None, name_overrides=None, removed=None, parts=None,
                  weight_history=None, name_history=None) -> None:
    """Susun ulang katalog: produk bawaan (dengan bobot/nama yang diubah, minus yang dihapus) + produk tambahan."""
    removed = set(removed or [])
    PRODUCT_POINTS.clear(); PRODUCT_LABELS.clear(); PRODUCT_UNITS.clear()
    for k, base_w in _BASE_POINTS.items():
        if k in removed:
            continue
        PRODUCT_POINTS[k] = (weight_overrides or {}).get(k, base_w)
        PRODUCT_LABELS[k] = (name_overrides or {}).get(k, _BASE_LABELS[k])
        PRODUCT_UNITS[k] = "jumlah"
    for c in custom_products or []:
        PRODUCT_POINTS[c["key"]] = c["weight"]
        PRODUCT_LABELS[c["key"]] = c["name"]
        PRODUCT_UNITS[c["key"]] = c["unit"]
    PART_PARENT.clear(); PARTS.clear(); PART_NAMES.clear(); PART_INHERIT.clear(); _W_CACHE.clear()
    WEIGHT_HISTORY.clear(); NAME_HISTORY.clear()
    NAME_HISTORY.update({m: dict(d) for m, d in (name_history or {}).items()})
    WEIGHT_HISTORY.update({m: dict(d) for m, d in (weight_history or {}).items()})
    for parent, plist in (parts or {}).items():
        if parent not in PRODUCT_POINTS:  # induk dihapus -> bagiannya ikut tersembunyi
            continue
        for p in plist:
            pk = p["key"]
            pw = p.get("weight")  # bobot sendiri; kosong -> ikut bobot kartu induk
            PRODUCT_POINTS[pk] = pw if pw is not None else PRODUCT_POINTS[parent]
            if pw is None:
                PART_INHERIT.add(pk)
            PRODUCT_LABELS[pk] = f"{PRODUCT_LABELS[parent]} {p['name']}"
            PRODUCT_UNITS[pk] = p.get("unit") if p.get("unit") in UNIT_LABELS else PRODUCT_UNITS[parent]  # satuan sendiri
            PART_PARENT[pk] = parent
            PART_NAMES[pk] = p["name"]
            PARTS.setdefault(parent, []).append(pk)
    PRODUCT_KEYS[:] = list(PRODUCT_POINTS)
    CARD_KEYS[:] = [k for k in PRODUCT_KEYS if k not in PART_PARENT]
    INPUT_KEYS[:] = [pk for k in CARD_KEYS for pk in (PARTS.get(k) or [k])]


def group_cards(state: dict, include_empty: bool = False) -> list:
    """Kelompokkan kartu produk per kategori sesuai urutan kartu. Hasil: [(kategori | None, [kunci kartu])].
    Tanpa kategori sama sekali -> satu kelompok tanpa judul. Produk tanpa kategori masuk 'Tanpa Kategori' di akhir.
    Kategori yang masih kosong disembunyikan, kecuali include_empty=True (mode geser: tetap jadi area tujuan lepas,
    termasuk 'Tanpa Kategori')."""
    order = [k for k in (state.get("productOrder") or []) if k in CARD_KEYS]
    order += [k for k in CARD_KEYS if k not in order]
    cats = state.get("categories") or []
    if not cats:
        return [(None, order)]
    pc = state.get("productCategory") or {}
    out = [(ct, [k for k in order if pc.get(k) == ct["id"]]) for ct in cats]
    ids = {ct["id"] for ct in cats}
    rest = [k for k in order if pc.get(k) not in ids]
    if rest or include_empty:
        out.append(({"id": "", "name": "Tanpa Kategori"}, rest))
    return [(ct, ks) for ct, ks in out if ks or include_empty]


def card_realization(totals: dict, key: str) -> float:
    """Realisasi kartu = nilai produk itu sendiri (data lama) + jumlah seluruh bagiannya."""
    return num(totals.get(key)) + sum(num(totals.get(p)) for p in PARTS.get(key, []))


def display_keys(records) -> list:
    """Kolom produk untuk tabel: bagian (atau produk) + kolom induk hanya bila ada data lama di dalamnya."""
    out = []
    for k in CARD_KEYS:
        if k in PARTS and any(num(r.get(k)) for r in records):
            out.append(k)
        out += PARTS.get(k) or ([k] if k not in PARTS else [])
    return out


def is_rupiah(key: str) -> bool:
    return PRODUCT_UNITS.get(key) == "rupiah"


def is_percent(key: str) -> bool:
    return PRODUCT_UNITS.get(key) == "persen"


def unit_suffix(key: str) -> str:
    """Penanda satuan untuk judul kolom/input: ' (Rp)' / ' (%)' / '' (jumlah)."""
    return {"rupiah": " (Rp)", "persen": " (%)"}.get(PRODUCT_UNITS.get(key), "")


def name_at(key: str, month: str | None = None) -> str:
    """Nama kartu (atau nama pendek bagian) yang berlaku pada bulan tertentu."""
    name = PART_NAMES[key] if key in PART_PARENT else PRODUCT_LABELS[key]
    if month:
        for m in sorted(NAME_HISTORY):
            if m <= month and key in NAME_HISTORY[m]:
                name = NAME_HISTORY[m][key]
    return name


def label_at(key: str, month: str | None = None) -> str:
    """Nama lengkap produk pada bulan tertentu; bagian = nama kartu + nama bagian (mis. 'Kopra Ureg')."""
    if key in PART_PARENT:
        return f"{name_at(PART_PARENT[key], month)} {name_at(key, month)}"
    return name_at(key, month)


def product_label(key: str, month: str | None = None) -> str:
    """Nama produk untuk judul kolom/input; produk Rupiah diberi tanda (Rp)."""
    return (label_at(key, month) if month else PRODUCT_LABELS[key]) + unit_suffix(key)


def fmt_value(key: str, n, short: bool = True) -> str:
    """Format angka sesuai satuan produk, selalu dijabarkan lengkap (tanpa singkatan M/jt).
    Desimal tampil bila ada (maks 3 angka), mis. 1,5% / 1.000.000,2. `short` dipertahankan demi kompatibilitas."""
    if is_rupiah(key):
        return fmt_rp(n)
    if is_percent(key):
        return fmt_num(n, 3) + "%"
    return fmt_num(n, 3)


TARGETS = {"R01": 6, "R02": 10, "R03": 15, "R04": 20}
GROUPS = list(TARGETS.keys())

DEFAULT_PRODUCT_TARGETS = {
    "livin": 40,
    "merchant": 12,
    "mcy": 24,
    "edc": 10,
    "mtr": 10,
    "mtb": 4,
    "prioritas": 4,
    "deposito": 4,
    "kopra": 1,
}

EXPORT_DATASETS = {
    "ProductSummary": "Product Target & Realization Summary",
    "Leaderboard": "Leaderboard",
    "DailyInputs": "Detail Input Harian",
}


# ----------------------------------------------------------------------------
# Helper hitung & format
# ----------------------------------------------------------------------------
def uid() -> str:
    return "id-" + uuid.uuid4().hex[:12] + format(int(time.time() * 1000), "x")


def num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def target_of(group: str) -> int:
    return TARGETS.get(group, 0)


def month_of(d: Any) -> str:
    """'2026-12-08' / date -> '2026-12'."""
    return str(d or "")[:7]


def weights_at(month: str) -> dict:
    """Bobot seluruh produk yang berlaku pada bulan tertentu (riwayat bobot berlaku mulai bulan perubahan)."""
    if not month:
        return PRODUCT_POINTS
    w = _W_CACHE.get(month)
    if w is None:
        w = dict(PRODUCT_POINTS)
        done = set()
        for m in sorted(WEIGHT_HISTORY):
            if m <= month:
                for k, v in WEIGHT_HISTORY[m].items():
                    if k in w:
                        w[k] = v
                        done.add(k)
        for pk in PART_INHERIT:  # bagian tanpa bobot sendiri mengikuti induknya pada bulan itu
            if pk not in done and PART_PARENT.get(pk) in w:
                w[pk] = w[PART_PARENT[pk]]
        _W_CACHE[month] = w
    return w


def weight_for(key: str, month: str) -> float:
    return weights_at(month).get(key, PRODUCT_POINTS.get(key, 0))


def point_of(record: dict) -> float:
    """Poin satu input, memakai bobot yang berlaku pada bulan tanggal input (tanpa tanggal: bobot dasar)."""
    w = weights_at(month_of(record.get("date")))
    return sum(num(record.get(k)) * wt for k, wt in w.items())


def achievement_rate(point: float, group: str, months: int = 1) -> float:
    target = target_of(group) * max(1, months)
    return (point / target) * 100 if target else 0.0


def fmt_num(n: Any, dec: int = 1) -> str:
    """Format angka gaya id-ID: 1.234,5 (maks `dec` desimal, nol di belakang koma dibuang)."""
    n = round(num(n), dec)
    s = f"{n:,.{dec}f}"  # 1,234.500
    s = s.replace(",", "_").replace(".", ",").replace("_", ".")
    if "," in s:
        s = s.rstrip("0").rstrip(",")
    return "0" if s in ("-0", "") else s


def fmt_pct(n: Any) -> str:
    return fmt_num(n) + "%"


def fmt_rp(n: Any) -> str:
    """Rupiah lengkap gaya id-ID: Rp 1.250.000.000 (desimal tampil bila ada, mis. Rp 1.000.000,2)."""
    return "Rp " + fmt_num(n, 3)


def _short(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def fmt_rp_short(n: Any) -> str:
    """Rupiah ringkas untuk kartu: Rp 1,25 M / Rp 12,5 jt."""
    v = num(n)
    if abs(v) >= 1e12:
        return f"Rp {_short(v / 1e12)} T"
    if abs(v) >= 1e9:
        return f"Rp {_short(v / 1e9)} M"
    if abs(v) >= 1e6:
        return f"Rp {_short(v / 1e6)} jt"
    return fmt_rp(v)


_SUFFIX = {"t": 1e12, "triliun": 1e12, "m": 1e9, "miliar": 1e9, "milyar": 1e9, "jt": 1e6, "juta": 1e6,
           "rb": 1e3, "ribu": 1e3, "k": 1e3}
_SUFFIX_RE = re.compile(r"^\s*(?:rp\.?)?\s*([\d.,]+)\s*(triliun|miliar|milyar|juta|ribu|jt|rb|t|m|k)\.?\s*$", re.I)


def parse_amount(text: Any) -> float | int:
    """Baca angka ketikan pengguna: '1.250.000.000', '500000', '1,5' -> angka. Tidak valid -> 0.
    Singkatan juga diterima: '45 M' / '45 miliar', '1,5 jt' / '1,5 juta', '500 rb', '2 T'."""
    if not isinstance(text, (int, float)):
        m = _SUFFIX_RE.match(str(text or ""))
        if m:
            base = m.group(1)
            if "," not in base and base.count(".") == 1 and len(base.split(".")[1]) != 3:  # '1.5 M' = 1,5 M
                base = base.replace(".", ",")
            v = parse_amount(base) * _SUFFIX[m.group(2).lower()]
            return int(round(v)) if abs(v - round(v)) < 1e-6 else round(v, 3)
    if isinstance(text, (int, float)):
        v = float(text)
    else:
        t = "".join(ch for ch in str(text or "") if ch.isdigit() or ch in ".,")
        if "," in t:  # gaya id-ID: titik = ribuan, koma = desimal
            t = t.replace(".", "").replace(",", ".")
        elif t.count(".") > 1 or (t.count(".") == 1 and len(t.split(".")[1]) == 3):
            t = t.replace(".", "")  # 1.250.000 atau 500.000
        try:
            v = float(t)
        except ValueError:
            return 0
    return int(v) if v % 1 == 0 else round(v, 3)


def anomaly_flags(records, rec: dict, targets: dict) -> list:
    """Cek angka tidak wajar pada satu input baru (sebelum disimpan). Hasil: [(kunci, [alasan, ...])].
    Alasan A: > 5x rata-rata input sebelumnya produk itu (butuh >= 3 riwayat).
    Alasan B: >= 50% target bulan itu dalam satu input (hanya Rupiah atau target >= 10, agar target kecil tidak berisik)
    dan, bila ada riwayat, > 2x rata-rata. Produk Persen dilewati (nilainya posisi, bukan tambahan)."""
    month = month_of(rec.get("date"))
    out = []
    for k in INPUT_KEYS:
        v = num(rec.get(k))
        if v <= 0 or is_percent(k):
            continue
        hist = [num(r.get(k)) for r in records if num(r.get(k)) > 0 and r.get("id") != rec.get("id")]
        avg = sum(hist) / len(hist) if len(hist) >= 3 else 0.0
        t = num(targets.get(k))
        reasons = []
        if avg and v > 5 * avg:
            reasons.append(f"{fmt_num(v / avg)}x rata-rata input sebelumnya ({fmt_value(k, avg)})")
        if t > 0 and v >= 0.5 * t and (is_rupiah(k) or t >= 10) and (not avg or v > 2 * avg):
            reasons.append(f"{fmt_num(v / t * 100)}% dari target bulan ini ({fmt_value(k, t)}) dalam satu input")
        if reasons:
            out.append((k, reasons))
    return out


def status_class(rate: float) -> str:
    if rate >= 100:
        return "green"
    if rate >= 80:
        return "orange"
    return "red"


def status_text(rate: float) -> str:
    if rate >= 100:
        return "High Achiever"
    if rate >= 80:
        return "On Track"
    return "Need Follow-up"


def product_status_text(rate: float) -> str:
    if rate >= 100:
        return "Achieved"
    if rate >= 80:
        return "On Track"
    return "Need Push"


def product_realization(records: list[dict]) -> dict:
    """Realisasi per produk. Jumlah & Rupiah dijumlahkan; Persen = nilai input terakhir pada periode
    (persentase adalah posisi/level, jadi tidak dijumlahkan)."""
    totals = {k: 0.0 for k in PRODUCT_KEYS}
    last_d = {}
    for r in records:
        d = str(r.get("date") or "")
        for k in PRODUCT_KEYS:
            v = num(r.get(k))
            if PRODUCT_UNITS.get(k) == "persen":
                if v and d >= last_d.get(k, ""):
                    totals[k], last_d[k] = v, d
            else:
                totals[k] += v
    return totals


def last_recorded(records: list[dict], key: str):
    """Nilai terakhir yang tercatat (bukan nol) untuk satu produk: (nilai, 'YYYY-MM-DD') atau None.
    Aturannya sama dengan realisasi Persen di product_realization (input terbaru yang dipakai)."""
    best = None
    for r in records:
        v, d = num(r.get(key)), str(r.get("date") or "")
        if v and d and (best is None or d >= best[1]):
            best = (v, d)
    return best


def card_summary(key: str, totals: dict, targets: dict) -> dict:
    """Ringkasan satu kartu. Kartu dengan bagian bersatuan sama (bukan persen) -> jumlah gabungan;
    satuan campur/persen -> rata-rata capaian bagian (angka gabungan tidak bermakna) + bagian terendah ("lowest")."""
    pkeys = PARTS.get(key)
    if not pkeys:
        real, target = num(totals.get(key)), num(targets.get(key))
        return {"real": real, "target": target, "rate": achievement_for(key, real, target), "uniform": True}
    units = {PRODUCT_UNITS.get(p) for p in pkeys}
    dirs = {direction_of(p) for p in pkeys}
    rates = [achievement_for(p, totals.get(p), targets.get(p)) for p in pkeys]
    filled = [i for i, p in enumerate(pkeys) if not no_data(p, totals.get(p))]  # yang belum diisi tidak dirata-rata
    if filled and len(filled) < len(pkeys):
        pkeys, rates = [pkeys[i] for i in filled], [rates[i] for i in filled]
    if len(units) == 1 and "persen" not in units and len(dirs) == 1:
        real, target = sum(num(totals.get(p)) for p in pkeys), sum(num(targets.get(p)) for p in pkeys)
        return {"real": real, "target": target, "rate": achievement_for(pkeys[0], real, target), "uniform": True}
    low_i = min(range(len(pkeys)), key=lambda i: rates[i])  # bagian dengan capaian terendah (yang menarik turun)
    lowest = (pkeys[low_i], rates[low_i]) if len(pkeys) > 1 and max(rates) - rates[low_i] > 1e-9 else None
    return {"real": 0.0, "target": 0.0, "rate": sum(rates) / len(rates), "uniform": False, "lowest": lowest}


def product_achievement(realization: float, target: float) -> float:
    return (num(realization) / num(target)) * 100 if num(target) > 0 else 0.0


# ----------------------------------------------------------------------------
# Arah target: "up" = makin tinggi makin baik (default), "down" = makin rendah makin baik (target = batas maksimal,
# mis. NPL, Kol 2). Disimpan di state["productDirection"]; tanpa pengaturan, nama NPL/Kol 2-5/DPD otomatis "down".
# ----------------------------------------------------------------------------
DIRECTION: dict = {}
DIRECTION_LABELS = {"up": "Naik = bagus (target capaian)", "down": "Turun = bagus (batas maksimal)"}
_LOWER_HINT = re.compile(r"\b(npl|kol\.?\s*[2-5]|dpd|non[\s-]?performing|kredit\s+bermasalah)\b", re.I)


def direction_auto(key: str) -> str:
    """Arah bawaan dari nama produk (NPL/Kol 2 dst. -> 'down')."""
    return "down" if _LOWER_HINT.search(PRODUCT_LABELS.get(key, "")) else "up"


def direction_of(key: str) -> str:
    d = DIRECTION.get(key)
    return d if d in ("up", "down") else direction_auto(key)


def lower_is_better(key: str) -> bool:
    return direction_of(key) == "down"


def no_data(key: str, realization) -> bool:
    """Target 'turun = bagus' bersatuan Persen yang belum diisi (0 = belum ada input, bukan 'aman')."""
    return lower_is_better(key) and is_percent(key) and num(realization) <= 0


def achievement_for(key: str, realization, target) -> float:
    """Capaian sesuai arah target. 'down': di bawah/sama dengan batas = 100% (aman); lewat batas turun
    sebanding (mis. realisasi 1,25x batas = 80%)."""
    if not lower_is_better(key):
        return product_achievement(realization, target)
    r, t = num(realization), num(target)
    if r <= t:
        return 100.0
    return (t / r) * 100 if t > 0 else 0.0


def status_text_for(key: str, rate: float) -> str:
    """Label status kartu: Achieved/On Track/Need Push, atau Aman/Lewat Batas untuk target 'turun = bagus'."""
    if lower_is_better(key):
        return "Aman" if rate >= 100 else "Lewat Batas"
    return product_status_text(rate)


def gap_text(key: str, realization, target) -> str:
    """Kalimat sisa/selisih terhadap target, lengkap dengan satuannya."""
    r, t = num(realization), num(target)
    if lower_is_better(key):
        if r <= 0 and is_percent(key):
            return "Belum ada input"
        if r <= t:
            return f"Aman · {fmt_value(key, t - r)} di bawah batas"
        return f"Lewat batas {fmt_value(key, r - t)}"
    if t > 0 and r >= t:
        return "Target tercapai 🎉"
    return f"Kurang {fmt_value(key, t - r)} lagi"


# ----------------------------------------------------------------------------
# Filter & agregasi
# ----------------------------------------------------------------------------
def filter_records(records, start=None, end=None, group=None, employee=None):
    """start/end: string ISO 'YYYY-MM-DD' atau None. group/employee: None = semua."""
    out = []
    for r in records:
        d = r.get("date", "")
        if start and d < start:
            continue
        if end and d > end:
            continue
        if group and r.get("group") != group:
            continue
        if employee and r.get("employeeName") != employee:
            continue
        out.append(r)
    return out


def _blank_row(name: str, group: str, months: int = 1) -> dict:
    row = {"employeeName": name, "group": group, "target": target_of(group) * months,
           "count": 0, "point": 0.0, "rate": 0.0}
    row.update({k: 0.0 for k in PRODUCT_KEYS})
    return row


def aggregate_by_employee(employees, records, include_empty=False, months: int = 1):
    """months = jumlah bulan pada periode; target poin karyawan (per bulan, tetap) dikalikan jumlah bulan."""
    months = max(1, int(months))
    rows: dict[str, dict] = {}
    for emp in employees:
        rows[emp["name"]] = _blank_row(emp["name"], emp.get("group", ""), months)
    for r in records:
        name = r.get("employeeName", "")
        if not name:  # input tanpa karyawan: dihitung di realisasi produk, tidak masuk rekap/leaderboard karyawan
            continue
        if name not in rows:
            rows[name] = _blank_row(name, r.get("group", ""), months)
        row = rows[name]
        # Sama seperti web asli: group = group pada input terakhir (urutan simpan).
        row["group"] = r.get("group") or row["group"]
        row["target"] = target_of(row["group"]) * months
        d = str(r.get("date") or "")
        pdates = row.setdefault("_pd", {})
        for k in PRODUCT_KEYS:
            v = num(r.get(k))
            if PRODUCT_UNITS.get(k) == "persen":  # persen: nilai terakhir, bukan jumlah
                if v and d >= pdates.get(k, ""):
                    row[k], pdates[k] = v, d
            else:
                row[k] += v
        row["point"] += point_of(r)  # per input, agar bobot tiap bulan benar
        row["count"] += 1
    result = []
    for row in rows.values():
        row["rate"] = achievement_rate(row["point"], row["group"], months)
        if include_empty or row["count"] > 0:
            result.append(row)
    result.sort(key=lambda x: (-x["rate"], -x["point"], x["employeeName"].lower()))
    return result


PERIOD_PRESETS = ["Bulan ini", "Per bulan", "Per tahun", "Hari ini", "7 hari terakhir", "Bulan lalu", "Semua waktu", "Kustom"]


def period_range(preset: str, today: date | None = None, custom=(None, None)):
    """Kembalikan (start, end) bertipe date atau (None, None) untuk 'Semua waktu'."""
    today = today or today_local()
    if preset == "Hari ini":
        return today, today
    if preset == "7 hari terakhir":
        return today - timedelta(days=6), today
    if preset == "Bulan ini":
        return today.replace(day=1), today
    if preset == "Bulan lalu":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if preset in ("Kustom", "Per bulan", "Per tahun"):
        return custom
    return None, None


def month_range(ym: str) -> tuple:
    """'2026-12' -> (date(2026,12,1), date(2026,12,31))."""
    y, m = int(ym[:4]), int(ym[5:7])
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return first, nxt - timedelta(days=1)


def months_between(start: date, end: date) -> list:
    """Daftar bulan 'YYYY-MM' dari bulan start sampai bulan end (inklusif)."""
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out or [f"{start.year:04d}-{start.month:02d}"]


def months_in_period(start, end, records=None, today: date | None = None) -> list:
    """Bulan-bulan yang tercakup periode. Semua waktu: dari bulan data pertama sampai bulan ini."""
    today = today or today_local()
    if not start:
        ds = sorted(r["date"] for r in records or [] if r.get("date"))
        start = date.fromisoformat(ds[0]) if ds else today
        end = max(today, date.fromisoformat(ds[-1])) if ds else today
    end = end or today
    if end < start:
        end = start
    return months_between(start, end)


def targets_at(state: dict, month: str) -> dict:
    """Target produk yang berlaku pada bulan tertentu: target dasar + perubahan terakhir sampai bulan itu."""
    t = dict(state["productTargets"])
    hist = state.get("targetHistory") or {}
    for m in sorted(hist):
        if m <= month:
            t.update(hist[m])
    return t


def period_targets(state: dict, months: list) -> dict:
    """Target produk untuk suatu periode = jumlah target tiap bulan yang tercakup."""
    total: dict = {}
    for m in months:
        for k, v in targets_at(state, m).items():
            total[k] = total.get(k, 0) + num(v)
    if months:  # target persen tidak dijumlah antar bulan: pakai target bulan terakhir periode
        last = targets_at(state, months[-1])
        for k in total:
            if is_percent(k):
                total[k] = num(last.get(k))
    return {k: (int(v) if v % 1 == 0 else v) for k, v in total.items()}


def group_summary(employees, records, months: int = 1) -> list[dict]:
    """Ringkasan per group: jumlah karyawan, yang aktif, total poin, rata-rata achievement."""
    rows = aggregate_by_employee(employees, records, include_empty=True, months=months)
    out = []
    for g in GROUPS:
        members = [r for r in rows if r["group"] == g]
        active = [r for r in members if r["count"] > 0]
        out.append({
            "group": g,
            "target": target_of(g) * max(1, int(months)),
            "members": len(members),
            "active": len(active),
            "points": sum(r["point"] for r in members),
            "avg": sum(r["rate"] for r in active) / len(active) if active else 0.0,
            "achieved": sum(1 for r in active if r["rate"] >= 100),
        })
    return out


def employee_progress(employees, records, name: str, months: int = 1) -> dict | None:
    for r in aggregate_by_employee(employees, records, include_empty=True, months=months):
        if r["employeeName"] == name:
            return r
    return None


def workdays_since(last: date, today: date) -> int:
    """Jumlah hari kerja (Senin-Jumat) setelah `last` sampai `today` (inklusif today). Jumat -> Senin = 1."""
    n, d = 0, last
    while d < today:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def inactive_employees(employees, records, today: date | None = None, min_days: int = 3) -> list:
    """Karyawan yang belum punya input >= min_days hari kerja. Hasil terurut terlama dulu:
    [{"name", "group", "last": date | None, "days": int | None}]; days None = belum pernah input.
    Memakai seluruh riwayat input (bukan hanya periode yang sedang ditampilkan)."""
    today = today or today_local()
    last: dict = {}
    for r in records:
        nm, d = r.get("employeeName"), str(r.get("date") or "")
        if nm and d and (nm not in last or d > last[nm]):
            last[nm] = d
    out = []
    for e in employees:
        ld = last.get(e["name"])
        try:
            ldd = date.fromisoformat(ld) if ld else None
        except ValueError:
            ldd = None
        days = workdays_since(ldd, today) if ldd else None
        if ldd is None or days >= min_days:
            out.append({"name": e["name"], "group": e.get("group", ""), "last": ldd, "days": days})
    out.sort(key=lambda x: (x["days"] is not None, -(x["days"] or 0), x["name"].lower()))
    return out


def kpis(employees, records, months: int = 1) -> dict:
    rows = aggregate_by_employee(employees, records, False, months)
    total_point = sum(point_of(r) for r in records)
    avg = sum(r["rate"] for r in rows) / len(rows) if rows else 0.0
    return {
        "records": len(records),
        "points": total_point,
        "avg": avg,
        "high": sum(1 for r in rows if r["rate"] >= 100),
        "top": rows[0]["employeeName"] if rows else "-",
    }


# ----------------------------------------------------------------------------
# Baris export (struktur kolom sama dengan web asli)
# ----------------------------------------------------------------------------
def product_summary_rows(records, product_targets, start, end):
    filtered = filter_records(records, start, end)
    totals = product_realization(filtered)
    rows = [["Product", "Target", "Realization", "AchievementPercent", "PeriodStart", "PeriodEnd"]]
    lbl_m = month_of(end) if end else month_of(today_local().isoformat())
    for k in INPUT_KEYS:  # tiap bagian punya target sendiri
        target = num(product_targets.get(k))
        real = totals[k]
        rows.append([product_label(k, lbl_m), target, real,
                     round(achievement_for(k, real, target), 2), start, end])
    return rows


def leaderboard_rows(employees, records, start, end, group=None, employee=None, months: int = 1):
    filtered = filter_records(records, start, end, group, employee)
    ranking = aggregate_by_employee(employees, filtered, False, months)
    rows = [["Rank", "Name", "Group", "Target", "BasePoint", "AchievementPercent",
             "Status", "PeriodStart", "PeriodEnd"]]
    for i, r in enumerate(ranking, 1):
        rows.append([i, r["employeeName"], r["group"], r["target"], round(r["point"], 2),
                     round(r["rate"], 2), status_text(r["rate"]), start, end])
    return rows


def detail_rows(records, start, end):
    rows = [["Date", "Agent", "Merchant", "Product", "InputType", "Value", "Notes",
             "Latitude", "Longitude"]]
    for r in filter_records(records, start, end):
        for k in PRODUCT_KEYS:
            v = num(r.get(k))
            if not v:
                continue
            rows.append([r.get("date", ""), r.get("employeeName") or "Tanpa karyawan", "", product_label(k, month_of(r.get("date"))),
                         "Daily Acquisition", v, r.get("remarks", ""), "", ""])
    return rows


def build_report_sheets(state, start, end, datasets, group=None, employee=None):
    employees, records = state["employees"], state["records"]
    s_d = date.fromisoformat(start) if start else None
    e_d = date.fromisoformat(end) if end else None
    months = months_in_period(s_d, e_d, records)
    builders = {
        "ProductSummary": lambda: product_summary_rows(records, period_targets(state, months), start, end),
        "Leaderboard": lambda: leaderboard_rows(employees, records, start, end, group, employee, len(months)),
        "DailyInputs": lambda: detail_rows(records, start, end),
    }
    return [{"sheetName": d, "title": EXPORT_DATASETS[d], "rows": builders[d]()}
            for d in datasets if d in builders]


def build_xlsx(sheets: list[dict]) -> bytes:
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    head = wb.add_format({"bold": True, "bg_color": "#0A2F73", "font_color": "#FFFFFF",
                          "border": 1})
    for sh in sheets:
        ws = wb.add_worksheet(sh["sheetName"][:31])
        rows = sh["rows"]
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                ws.write(r, c, val, head if r == 0 else None)
        for c, h in enumerate(rows[0]):
            width = max(len(str(h)), *(len(str(r[c])) for r in rows[1:])) if len(rows) > 1 else len(str(h))
            ws.set_column(c, c, min(max(width + 2, 10), 48))
        ws.freeze_panes(1, 0)
    wb.close()
    return buf.getvalue()


def build_pdf(sheets: list[dict], title: str, subtitle: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=1.2 * cm,
                            rightMargin=1.2 * cm, topMargin=1.2 * cm, bottomMargin=1.2 * cm,
                            title=title)
    styles = getSampleStyleSheet()
    story = [Paragraph(title, styles["Title"]), Paragraph(subtitle, styles["Normal"]),
             Spacer(1, 10)]
    navy = colors.HexColor("#0A2F73")
    for sh in sheets:
        story.append(Paragraph(sh["title"], styles["Heading2"]))
        rows = [[str(c) for c in row] for row in sh["rows"]]
        if len(rows) == 1:
            story.append(Paragraph("Tidak ada data pada periode ini.", styles["Italic"]))
            story.append(Spacer(1, 12))
            continue
        table = Table(rows, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9D5E6")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F8FC")]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story += [table, Spacer(1, 14)]
    doc.build(story)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# Penyimpanan
# ----------------------------------------------------------------------------
def _as_list(value) -> list:
    """Firebase kadang mengubah array menjadi dict; samakan seperti firebaseArray() di web asli."""
    if isinstance(value, list):
        return [v for v in value if v]
    if isinstance(value, dict):
        return [v for v in value.values() if v]
    return []


def _clean_name(value) -> str:
    return " ".join(str(value or "").split())


def _legacy_key(c: dict) -> str:
    """Kunci stabil untuk migrasi 'target tambahan' versi lama menjadi produk."""
    return "cp_" + hashlib.md5(str(c.get("id") or c.get("name")).encode("utf-8")).hexdigest()[:8]


def normalize_state(data: dict | None) -> dict:
    """Rapikan data dari penyimpanan. Sekaligus mengaktifkan katalog produk (apply_catalog)."""
    data = data or {}
    raw = data.get("productTargets") if isinstance(data.get("productTargets"), dict) else {}

    customs, seen = [], set(_BASE_POINTS)
    for c in _as_list(data.get("customProducts")):
        name, key = _clean_name(c.get("name")), str(c.get("key") or "")
        if not name or not key.startswith("cp_") or key in seen:
            continue
        seen.add(key)
        w = num(c.get("weight"))
        customs.append({"key": key, "name": name,
                        "unit": c.get("unit") if c.get("unit") in UNIT_LABELS else "jumlah",
                        "weight": int(w) if w % 1 == 0 else round(w, 2)})
    legacy = {}  # migrasi dari fitur 'Target Tambahan' lama: jadi produk biasa (realisasi diisi lewat input harian)
    for c in _as_list(data.get("customTargets")):
        name, key = _clean_name(c.get("name")), _legacy_key(c)
        if name and key not in seen:
            seen.add(key)
            customs.append({"key": key, "name": name,
                            "unit": "rupiah" if c.get("unit") == "rupiah" else "jumlah", "weight": 0})
            legacy[key] = parse_amount(c.get("target"))
    weights = {}  # hanya yang berbeda dari bobot bawaan
    raw_w = data.get("productWeights") if isinstance(data.get("productWeights"), dict) else {}
    for k, base in _BASE_POINTS.items():
        try:
            w = float(raw_w[k])
        except (KeyError, TypeError, ValueError):
            continue  # tidak ada / tidak valid -> pakai bobot bawaan
        if w < 0 or w != w:
            continue
        w = int(w) if w % 1 == 0 else round(w, 2)
        if w != base:
            weights[k] = w
    removed = []  # produk bawaan yang dihapus pengguna (bisa dipulihkan)
    raw_r = data.get("removedProducts")
    raw_r = list(raw_r.values()) if isinstance(raw_r, dict) else raw_r
    for k in (raw_r if isinstance(raw_r, list) else []):
        if k in _BASE_POINTS and k not in removed:
            removed.append(k)
    if len(removed) >= len(_BASE_POINTS) and not customs:
        removed = removed[:-1]  # minimal harus ada satu produk
    parts = {}  # bagian tiap kartu (mis. Kopra -> Ureg, Usak)
    raw_pt = data.get("productParts") if isinstance(data.get("productParts"), dict) else {}
    valid_parents = set(_BASE_POINTS) | {c["key"] for c in customs}
    used_pk = set()
    for parent, lst in raw_pt.items():
        if parent not in valid_parents:
            continue
        out, seen_n = [], set()
        for p in _as_list(lst):
            nm, pk = _clean_name(p.get("name")), str(p.get("key") or "")
            if not nm or not pk.startswith("pt_") or pk in used_pk or nm.casefold() in seen_n:
                continue
            try:
                pw = float(p.get("weight"))
            except (TypeError, ValueError):
                pw = None
            if pw is not None and (pw < 0 or pw != pw):
                pw = None
            if pw is not None:
                pw = int(pw) if pw % 1 == 0 else round(pw, 2)
            pu = p.get("unit") if p.get("unit") in UNIT_LABELS else None  # None = ikut satuan kartu induk
            used_pk.add(pk); seen_n.add(nm.casefold()); out.append({"key": pk, "name": nm, "weight": pw, "unit": pu})
        if out:
            parts[parent] = out
    all_keys = set(_BASE_POINTS) | {c["key"] for c in customs} | used_pk  # kunci yang boleh punya riwayat

    def _month_dict(raw_h, positive):
        out = {}
        for mth, d in (raw_h.items() if isinstance(raw_h, dict) else []):
            if not (isinstance(mth, str) and len(mth) == 7 and mth[4] == "-" and mth[:4].isdigit() and mth[5:].isdigit()):
                continue
            row = {}
            for k, v in (d.items() if isinstance(d, dict) else []):
                if k not in all_keys:
                    continue
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    continue
                if f != f or f < 0 or (positive and f <= 0):
                    continue
                row[k] = int(f) if f % 1 == 0 else round(f, 3)
            if row:
                out[mth] = row
        return out

    target_history = _month_dict(data.get("targetHistory"), True)
    weight_history = _month_dict(data.get("weightHistory"), False)
    name_history = {}
    raw_nh = data.get("nameHistory")
    for mth, d in (raw_nh.items() if isinstance(raw_nh, dict) else []):
        if not (isinstance(mth, str) and len(mth) == 7 and mth[4] == "-" and mth[:4].isdigit() and mth[5:].isdigit()):
            continue
        row = {k: _clean_name(v) for k, v in (d.items() if isinstance(d, dict) else []) if k in all_keys and _clean_name(v)}
        if row:
            name_history[mth] = row
    names, used = {}, {c["name"].casefold() for c in customs}
    raw_n = data.get("productNames") if isinstance(data.get("productNames"), dict) else {}
    for k, base in _BASE_LABELS.items():
        nm = _clean_name(raw_n.get(k))
        if nm and nm != base and nm.casefold() not in used:
            names[k] = nm
            used.add(nm.casefold())
    apply_catalog(customs, weights, names, removed, parts, weight_history, name_history)

    targets = dict(DEFAULT_PRODUCT_TARGETS)
    for k in list(CARD_KEYS) + removed:
        v = num(raw.get(k)) or num(legacy.get(k))
        if v > 0:
            targets[k] = int(v) if v % 1 == 0 else v
        targets.setdefault(k, 1)
    for k, parent in PART_PARENT.items():  # target bagian: bila belum ada, ikut target kartu induk
        v = num(raw.get(k))
        targets[k] = (int(v) if v % 1 == 0 else v) if v > 0 else targets.get(parent, 1)
    employees = [e for e in _as_list(data.get("employees")) if e.get("name")]
    for e in employees:
        e.setdefault("id", uid())
        e.setdefault("group", "R01")
    records = _as_list(data.get("records"))
    for r in records:
        r.setdefault("id", uid())
    raw_order = data.get("productOrder")
    raw_order = list(raw_order.values()) if isinstance(raw_order, dict) else raw_order
    order = []
    for k in (raw_order if isinstance(raw_order, list) else []):
        if k in CARD_KEYS and k not in order:
            order.append(k)
    order += [k for k in CARD_KEYS if k not in order]  # produk baru otomatis di urutan paling akhir
    categories, cat_names = [], set()  # kategori kartu produk (mis. Kredit Consumer, DPK), urutannya = urutan tampil
    for ct in _as_list(data.get("categories")):
        nm, cid = _clean_name(ct.get("name")), str(ct.get("id") or "")
        if not nm or not cid.startswith("ct_") or nm.casefold() in cat_names or any(x["id"] == cid for x in categories):
            continue
        cat_names.add(nm.casefold())
        categories.append({"id": cid, "name": nm})
    valid_ct = {x["id"] for x in categories}
    raw_pc = data.get("productCategory") if isinstance(data.get("productCategory"), dict) else {}
    product_category = {k: v for k, v in raw_pc.items() if k in CARD_KEYS and v in valid_ct}
    raw_col = data.get("productCol") if isinstance(data.get("productCol"), dict) else {}  # kolom kartu (0,1,2) di papan
    product_col = {k: int(v) for k, v in raw_col.items()
                   if k in CARD_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= int(v) <= 5}
    raw_dir = data.get("productDirection") if isinstance(data.get("productDirection"), dict) else {}
    product_direction = {k: v for k, v in raw_dir.items() if k in PRODUCT_POINTS and v in ("up", "down")}
    DIRECTION.clear(); DIRECTION.update(product_direction)
    return {"employees": employees, "records": records, "productTargets": targets,
            "customProducts": customs, "productWeights": weights, "productNames": names,
            "removedProducts": removed, "productOrder": order, "productParts": parts, "targetHistory": target_history, "weightHistory": weight_history,
            "nameHistory": name_history, "categories": categories, "productCategory": product_category,
            "productCol": product_col, "productDirection": product_direction, "lastUpdate": data.get("lastUpdate")}


class JsonStore:
    """Simpan ke file JSON lokal (atomic write)."""

    label = "Penyimpanan lokal aktif"

    def __init__(self, path: str, seed_path: str | None = None):
        self.path = path
        self.seed_path = seed_path

    def load(self) -> dict:
        if not os.path.exists(self.path):
            seed = {}
            if self.seed_path and os.path.exists(self.seed_path):
                with open(self.seed_path, encoding="utf-8") as f:
                    seed = json.load(f)
            state = normalize_state(seed)
            if seed:
                self.save(state)
            return state
        with open(self.path, encoding="utf-8") as f:
            return normalize_state(json.load(f))

    def save(self, state: dict) -> None:
        state = dict(state)
        state["lastUpdate"] = int(time.time() * 1000)
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


class FirebaseStore:
    """Firebase Realtime Database lewat REST (opsional, node 'raceDashboard').

    Catatan: butuh Database Rules yang mengizinkan akses (atau `auth` = database secret/token).
    """

    label = "Firebase Realtime Database aktif"

    def __init__(self, db_url: str, auth: str | None = None, node: str = "raceDashboard"):
        self.url = f"{db_url.rstrip('/')}/{node}.json"
        self.auth = auth

    def _params(self):
        return {"auth": self.auth} if self.auth else {}

    def load(self) -> dict:
        import requests

        r = requests.get(self.url, params=self._params(), timeout=15)
        r.raise_for_status()
        return normalize_state(r.json())

    def save(self, state: dict) -> None:
        import requests

        payload = {
            "employees": state["employees"] or None,
            "records": state["records"] or None,
            "productTargets": state["productTargets"],
            "customProducts": state.get("customProducts") or None,
            "productOrder": state.get("productOrder") or None,
            "productWeights": state.get("productWeights") or None,
            "productNames": state.get("productNames") or None,
            "removedProducts": state.get("removedProducts") or None,
            "productParts": state.get("productParts") or None,
            "targetHistory": state.get("targetHistory") or None,
            "weightHistory": state.get("weightHistory") or None,
            "nameHistory": state.get("nameHistory") or None,
            "categories": state.get("categories") or None,
            "productCategory": state.get("productCategory") or None,
            "productCol": state.get("productCol") or None,
            "productDirection": state.get("productDirection") or None,
            "lastUpdate": int(time.time() * 1000),
        }
        r = requests.patch(self.url, params=self._params(), json=payload, timeout=15)
        r.raise_for_status()


class SupabaseStore:
    """Supabase (Postgres) lewat REST. Seluruh data disimpan sebagai satu baris JSON di tabel `pacu_state`."""

    label = "Supabase aktif · sinkron otomatis"
    supports_sync = True

    def __init__(self, url: str, key: str, table: str = "pacu_state", row_id: str = "main",
                 seed_path: str | None = None):
        self.base = f"{url.rstrip('/')}/rest/v1/{table}"
        self.row_id = row_id
        self.seed_path = seed_path
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):  # kunci format lama (JWT) juga dikirim sebagai Bearer
            self.headers["Authorization"] = f"Bearer {key}"

    def _get(self, select: str):
        import requests

        r = requests.get(self.base, headers=self.headers, timeout=15,
                         params={"id": f"eq.{self.row_id}", "select": select})
        if r.status_code >= 400:
            raise RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")
        return r.json()

    def load(self) -> dict:
        rows = self._get("data")
        if rows:
            return normalize_state(rows[0].get("data"))
        seed = {}
        if self.seed_path and os.path.exists(self.seed_path):
            with open(self.seed_path, encoding="utf-8") as f:
                seed = json.load(f)
        state = normalize_state(seed)
        self.save(state)  # baris pertama dibuat otomatis
        return state

    def peek(self) -> int:
        """Cek cepat penanda update terakhir (tanpa mengunduh seluruh data)."""
        rows = self._get("lu:data->>lastUpdate")
        try:
            return int(float(rows[0]["lu"])) if rows and rows[0].get("lu") else 0
        except (TypeError, ValueError):
            return 0

    def save(self, state: dict) -> None:
        import requests

        state = dict(state)
        state["lastUpdate"] = int(time.time() * 1000)
        headers = {**self.headers, "Prefer": "resolution=merge-duplicates,return=minimal"}
        r = requests.post(self.base, headers=headers, timeout=15,
                          json={"id": self.row_id, "data": state,
                                "updated_at": datetime.now(timezone.utc).isoformat()})
        if r.status_code >= 400:
            raise RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")


def _tz():
    """Zona waktu tampilan: WIB (server Streamlit Cloud berjalan di UTC)."""
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo("Asia/Jakarta")
    except Exception:  # noqa: BLE001 - data zona waktu tidak tersedia
        return timezone(timedelta(hours=7))


def today_local() -> date:
    return datetime.now(_tz()).date()


def fmt_last_update(ms) -> str:
    if not ms:
        return "Belum ada update"
    return "Last update: " + datetime.fromtimestamp(num(ms) / 1000, _tz()).strftime("%d/%m/%Y, %H.%M.%S")
