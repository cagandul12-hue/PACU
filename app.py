"""PACU – Pantau Akuisisi & Capaian Unit (Streamlit)

Dashboard akuisisi harian: input, target produk, leaderboard, rekap karyawan,
detail input, dan export XLSX/PDF.
"""
from __future__ import annotations

import base64
import html as _html
import inspect
import json
import hmac
import os
import re
import time
from datetime import date, timedelta

import streamlit as st

import core
import cards_component
import share
from core import (GROUPS, PRODUCT_KEYS, PRODUCT_LABELS, PRODUCT_POINTS, TARGETS,
                  fmt_num, fmt_pct)

APP_NAME = "PACU"
APP_TAGLINE = "Pantau Akuisisi & Capaian Unit"
FILE_PREFIX = "pacu"

BASE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE, "assets")

st.set_page_config(page_title=f"{APP_NAME} · {APP_TAGLINE}",
                   page_icon=os.path.join(ASSETS, "favicon.png"), layout="wide")


# ----------------------------------------------------------------------------
# Penyimpanan (JSON lokal, atau Firebase bila dikonfigurasi di secrets)
# ----------------------------------------------------------------------------
APP_VERSION = "2026-12-08-v14"


def read_secrets() -> tuple[dict, str | None]:
    """Baca Secrets Streamlit. Mengembalikan (isi datar, pesan error atau None)."""
    try:
        flat: dict = {}
        for k in st.secrets.keys():  # type: ignore[attr-defined]
            v = st.secrets[k]
            if hasattr(v, "keys"):  # bila terlanjur ditaruh di bawah [judul-bagian]
                for k2 in v.keys():
                    flat.setdefault(k2, v[k2])
            else:
                flat[k] = v
        flat = {str(k).strip().lower(): v for k, v in flat.items()}
        alias = {"supabase_url": ("supabase_url", "supabase_project_url", "url"),
                 "supabase_key": ("supabase_key", "supabase_secret_key", "supabase_service_key",
                                  "supabase_service_role_key", "secret_key", "key")}
        for target, names in alias.items():
            if not flat.get(target):
                for n in names:
                    if flat.get(n):
                        flat[target] = flat[n]
                        break
        return flat, None
    except Exception as exc:  # noqa: BLE001
        return {}, f"{type(exc).__name__}: {exc}"


@st.cache_resource
def _build_store(sb_url: str, sb_key: str, sb_table: str, fb_url: str, fb_auth: str, fb_node: str):
    """Dibuat ulang otomatis bila isi Secrets berubah (tidak perlu reboot manual)."""
    seed = os.path.join(BASE, "data", "seed.json")
    if sb_url and sb_key:
        return core.SupabaseStore(sb_url, sb_key, sb_table, seed_path=seed)
    if fb_url:
        return core.FirebaseStore(fb_url, fb_auth or None, fb_node)
    raise RuntimeError("Secrets supabase_url dan supabase_key belum diisi / tidak terbaca. "
                       "Lihat kotak '🔧 Cek koneksi penyimpanan' di bawah untuk nama yang terbaca.")


def get_store():
    sec, _err = read_secrets()
    clean = lambda v: str(v or "").strip().strip("\"'")
    return _build_store(clean(sec.get("supabase_url")), clean(sec.get("supabase_key")),
                        clean(sec.get("supabase_table")) or "pacu_state",
                        clean(sec.get("firebase_db_url")), clean(sec.get("firebase_auth")),
                        clean(sec.get("firebase_node")) or "raceDashboard")


try:
    store = get_store()
    store_init_error = None
except Exception as exc:  # noqa: BLE001
    store = None
    store_init_error = str(exc)


def load_state() -> dict:
    if store is None:
        raise RuntimeError(store_init_error)
    return store.load()


class EditLocked(Exception):
    """Dilempar bila ada yang mencoba menyimpan saat mode edit terkunci."""


def _edit_pin() -> str:
    """PIN mode edit dari Secrets (edit_pin). Kosong = kunci tidak dipakai (semua orang bisa mengedit)."""
    sec, _err = read_secrets()
    return str(sec.get("edit_pin") or "").strip().strip("\"'")


LOCK_PIN = _edit_pin()
LOCK_ON = bool(LOCK_PIN)
UNLOCK_SECONDS = 60 * 60  # mode edit otomatis terkunci lagi setelah 1 jam


def is_unlocked() -> bool:
    if not LOCK_ON:
        return True
    at = st.session_state.get("_unlocked_at")
    return bool(at) and time.time() - at < UNLOCK_SECONDS


def cb_unlock() -> None:
    ss = st.session_state
    now = time.time()
    wait = ss.get("_pin_block_until", 0) - now
    if wait > 0:
        flash(f"⏳ Terlalu banyak percobaan. Coba lagi dalam {int(wait) + 1} detik.")
        return
    pin = str(ss.get("_pin_in") or "").strip()
    if hmac.compare_digest(pin.encode(), LOCK_PIN.encode()):
        ss["_unlocked_at"] = now
        ss["_pin_fail"] = 0
        flash("🔓 Mode edit aktif.")
        return
    ss["_pin_fail"] = ss.get("_pin_fail", 0) + 1
    if ss["_pin_fail"] >= 5:
        ss["_pin_block_until"] = now + 60
        ss["_pin_fail"] = 0
        flash("⛔ PIN salah 5 kali. Tunggu 1 menit.")
    else:
        flash("❌ PIN salah.")


def cb_lock() -> None:
    st.session_state.pop("_unlocked_at", None)
    flash("🔒 Terkunci. Sekarang hanya bisa melihat.")


def commit(state: dict) -> None:
    if not is_unlocked():  # pengaman terakhir; tombol edit sudah disembunyikan saat terkunci
        raise EditLocked("🔒 Mode edit terkunci atau sesinya sudah berakhir. Buka kunci (PIN) di bagian atas halaman.")
    if store is None:
        raise RuntimeError(store_init_error)
    store.save(state)


def flash(msg: str) -> None:
    st.session_state["_flash"] = msg


# ----------------------------------------------------------------------------
# Util HTML
# ----------------------------------------------------------------------------
def esc(x) -> str:
    return _html.escape(str(x if x is not None else ""))


def flat(s: str) -> str:
    """Rapatkan HTML ke satu baris agar tidak dibaca sebagai code block Markdown."""
    return " ".join(line.strip() for line in s.splitlines() if line.strip())


def md(s: str) -> None:
    st.markdown(flat(s), unsafe_allow_html=True)


def spacer(px: int = 28) -> str:
    return f"<div style='height:{px}px'></div>"


@st.cache_data
def logo_b64() -> str:
    path = os.path.join(ASSETS, "logo.png")
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def bar(rate: float) -> str:
    return f'<div class="bar"><span style="width:{min(max(rate, 0), 100):.1f}%"></span></div>'


def status_pill(rate: float, text: str | None = None) -> str:
    return f'<span class="status {core.status_class(rate)}">{esc(text or fmt_pct(rate))}</span>'


def table(headers: list[str], rows: list[list], empty: str, min_width: int = 860, sticky_first: bool = False) -> None:
    if not rows:
        md(f'<div class="empty">{empty}</div>')
        return
    th = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    md(f'<div class="table-wrap{" stk1" if sticky_first else ""}"><table style="min-width:{min_width}px"><thead><tr>{th}</tr></thead>'
       f"<tbody>{body}</tbody></table></div>")


def section(title: str, sub: str = "") -> None:
    subtitle = f'<span>{esc(sub)}</span>' if sub else ""
    md(f'<div class="sec-head"><h3>{esc(title)}</h3>{subtitle}</div>')


def iso(d) -> str | None:
    return d.isoformat() if d else None


def show_dataframe(df, **kw):
    """st.dataframe selebar kontainer, kompatibel lintas versi Streamlit."""
    try:
        stretch = "stretch" in str(inspect.signature(st.dataframe))
    except (TypeError, ValueError):
        stretch = False
    if stretch:
        return st.dataframe(df, width="stretch", **kw)
    return st.dataframe(df, use_container_width=True, **kw)


# ----------------------------------------------------------------------------
# CSS
# ----------------------------------------------------------------------------
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&display=swap');
:root{--navy:#062b63;--blue:#0055b8;--blue2:#0d67d8;--light-blue:#eaf3ff;--yellow:#f9b400;--green:#14a44d;
--orange:#f59e0b;--red:#d93025;--gray:#6b7280;--soft:#f5f7fb;--line:#dbe3ef;
--head:#062b63;--ink:#0f172a;--card:#ffffff;--bd:#dfe7f2;--tdline:#edf2f7;--thbg:#f5f8fc;--th:#12356c;
--hover:#f8fbff;--notebg:#f3f5fa;--notebd:#e3e8f1;--chipbd:#cfe4ff;--barbg:#edf1f7;--gbg:#e9f8ef;--obg:#fff7e6;
--rbg:#fff1f0;--otext:#b76200;--p1bg:linear-gradient(180deg,#fff8e1,#fff);--prevbg:linear-gradient(135deg,#eaf3ff,#f6faff);
--pill:rgba(255,255,255,.85);--field:#ffffff;--pg1:#f5f8fc;--pg2:#ffffff;--pg3:#f6f9ff;--glow:rgba(0,85,184,.08);}
html,body,[class*="css"],.stApp{font-family:"Inter","Segoe UI",Roboto,Arial,sans-serif;}
.stApp{background:radial-gradient(circle at top right,var(--glow),transparent 30%),
linear-gradient(180deg,var(--pg1) 0%,var(--pg2) 52%,var(--pg3) 100%);color:var(--ink);}
.block-container{max-width:1500px;padding-top:1.2rem;padding-bottom:3rem;}
header[data-testid="stHeader"]{background:transparent;}
#MainMenu,footer{visibility:hidden;}

/* header */
.topbar{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:10px;flex-wrap:wrap}
.topbar img{height:74px;width:auto}
.last-update{display:flex;align-items:center;gap:10px;color:var(--gray);font-size:13px;font-weight:600;
background:var(--pill);border:1px solid var(--line);padding:9px 14px;border-radius:999px;
box-shadow:0 6px 18px rgba(6,43,99,.06);white-space:nowrap}
.pulse{width:9px;height:9px;border-radius:50%;background:var(--green);box-shadow:0 0 0 5px rgba(20,164,77,.14)}
.pulse.off{background:var(--red);box-shadow:0 0 0 5px rgba(217,48,37,.14)}

/* tabs: menu utama dibuat menonjol (panel biru muda + tombol besar berbatas tegas) */
.stTabs [data-baseweb="tab-list"]{gap:10px;flex-wrap:wrap;border-bottom:none;margin:4px 0 10px;padding:8px;
background:var(--light-blue);border:1px solid var(--bd);border-radius:20px}
.stTabs [data-baseweb="tab"]{background:var(--card);border:1.5px solid var(--bd);border-radius:14px;padding:11px 20px;
height:auto;font-weight:800;box-shadow:0 3px 10px rgba(6,43,99,.10);transition:transform .12s,box-shadow .12s,border-color .12s}
.stTabs [data-baseweb="tab"]:hover{transform:translateY(-1px);border-color:var(--blue)!important;box-shadow:0 8px 18px rgba(15,87,183,.18)}
.stTabs [data-baseweb="tab"] p{color:var(--head);font-weight:800;font-size:15.5px;margin:0;letter-spacing:.1px}
.stTabs [aria-selected="true"]{background:linear-gradient(135deg,#0a2f73,#0f57b7);border-color:transparent!important;
box-shadow:0 10px 22px rgba(15,87,183,.35),inset 0 -4px 0 var(--yellow)}
.stTabs [aria-selected="true"] p{color:#fff;font-weight:900}
.stTabs [data-baseweb="tab-highlight"],.stTabs [data-baseweb="tab-border"]{display:none}

/* section heading */
.sec-head{display:flex;align-items:baseline;gap:12px;margin:22px 0 12px;flex-wrap:wrap}
.sec-head h3{margin:0;color:var(--head);font-size:19px;font-weight:900;letter-spacing:-.3px}
.sec-head span{color:var(--gray);font-size:13px}
[data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn){flex-wrap:nowrap!important;align-items:center;gap:12px}
[data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn)>[data-testid="stColumn"]{min-width:0!important}
[data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn)>[data-testid="stColumn"]:first-child{flex:1 1 auto!important;width:auto!important}
[data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn)>[data-testid="stColumn"]:last-child{flex:0 0 46px!important;width:46px!important}
[data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn)>[data-testid="stColumn"]:not(:first-child):not(:last-child){flex:0 0 auto!important;width:auto!important}
.st-key-bulk_target_btn button,.st-key-cat_btn button{white-space:nowrap}
[data-testid="stHorizontalBlock"]:has([class*="st-key-ct_up_"]){flex-wrap:nowrap!important;align-items:flex-end!important;gap:.4rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-ct_up_"])>[data-testid="stColumn"]{min-width:0!important;flex:0 0 auto!important;width:auto!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-ct_up_"])>[data-testid="stColumn"]:first-child{flex:1 1 auto!important}
.st-key-add_product_btn{display:flex;justify-content:flex-end}
.st-key-add_product_btn button{width:46px;height:46px;min-height:46px;border-radius:14px;padding:0;
box-shadow:0 8px 18px rgba(10,47,115,.30);transition:transform .15s,box-shadow .15s}
.st-key-add_product_btn button:hover{transform:translateY(-2px);box-shadow:0 12px 24px rgba(10,47,115,.38)}
.st-key-add_product_btn button p{font-size:30px;line-height:1;margin:0;font-weight:500}
.st-key-reset_order button{white-space:nowrap;padding:.3rem .8rem;font-size:12.5px;min-height:0}
/* Kontrol atas (gelap + kunci): ringkas, sejajar di kanan baris filter */
[data-testid="stColumn"] [data-testid="stHorizontalBlock"]:has(.st-key-dark){flex-wrap:nowrap!important;gap:.6rem!important;justify-content:flex-end;align-items:center}
[data-testid="stColumn"] [data-testid="stHorizontalBlock"]:has(.st-key-dark)>[data-testid="stColumn"]{min-width:0!important;width:auto!important;flex:0 0 auto!important}
.st-key-lock_btn button,[data-testid="stPopover"] button{white-space:nowrap;border-radius:12px;font-weight:700;padding:.35rem .95rem;min-height:2.4rem}
.st-key-lock_btn button{border-color:var(--green);color:var(--green)}
.st-key-dark [data-testid="stWidgetLabel"] p,.st-key-dark label p{white-space:nowrap}
.panel{background:var(--card);border:1px solid var(--bd);border-radius:20px;box-shadow:0 10px 26px rgba(15,23,42,.06);padding:18px;margin-bottom:18px}
.note{color:var(--gray);font-size:13px;line-height:1.55;background:var(--notebg);border:1px solid var(--notebd);
border-radius:14px;padding:12px 15px;margin:6px 0 18px}

/* KPI */
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:14px;margin:12px 0 20px}
.kpi{background:var(--card);border:1px solid var(--bd);box-shadow:0 10px 24px rgba(15,23,42,.06);border-radius:20px;
padding:16px 18px;position:relative;overflow:hidden;transition:transform .15s}
.kpi:hover{transform:translateY(-2px)}
.kpi:after{content:"";position:absolute;right:-26px;bottom:-26px;width:76px;height:76px;border-radius:26px;
background:rgba(0,85,184,.08);transform:rotate(20deg)}
.kpi .l{color:var(--gray);font-size:11.5px;font-weight:800;text-transform:uppercase;letter-spacing:.6px}
.kpi .v{color:var(--head);font-weight:900;font-size:27px;margin-top:6px;letter-spacing:-.5px;word-break:break-word}
.kpi .h{color:var(--gray);font-size:12px;margin-top:4px}
.kpi .acc{width:34px;height:4px;background:var(--yellow);border-radius:8px;margin-top:8px}

/* group & product cards */
.cards4{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:8px}
.gcard{background:var(--card);border:1px solid var(--bd);border-radius:20px;padding:16px 18px;box-shadow:0 10px 24px rgba(15,23,42,.05)}
.gcard .top{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.gcard .big{font-size:28px;font-weight:900;color:var(--head);letter-spacing:-.5px}
.gcard .sub{color:var(--gray);font-size:12px;margin:2px 0 10px;line-height:1.5}
.cards3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:18px}
.ptc{background:var(--card);border:1px solid var(--bd);border-radius:20px;padding:20px 20px 18px;
box-shadow:0 10px 24px rgba(15,23,42,.06);position:relative;overflow:hidden;transition:transform .15s}
.ptc:before{content:"";position:absolute;left:0;right:0;top:0;height:4px;background:var(--line)}
.ptc:hover{transform:translateY(-2px)}
.ptc.green:before{background:var(--green)}.ptc.orange:before{background:var(--orange)}.ptc.red:before{background:var(--red)}
.ptc .row{display:flex;justify-content:space-between;align-items:center;gap:8px}
.ptc .label{color:var(--head);font-weight:900;font-size:14px;letter-spacing:.3px}
.chip{background:var(--light-blue);color:var(--head);border:1px solid var(--chipbd);border-radius:999px;padding:4px 10px;font-size:12px;font-weight:800;white-space:nowrap}
.ptc .main{color:var(--head);font-weight:900;font-size:32px;margin:8px 0 2px;letter-spacing:-.6px}
.ptc .main span{font-size:16px;color:var(--gray);font-weight:700}
.ptc .hint{color:var(--gray);font-size:12px;margin-bottom:14px}
/* kartu tanpa bagian: ringkas. Pil status di pojok kanan atas, angka + keterangan sebaris, bar tipis */
.ptc .hr{display:flex;align-items:center;gap:10px;flex:none;flex-wrap:wrap;justify-content:flex-end}
.ptc .sub>.main{display:flex;align-items:baseline;flex-wrap:wrap;gap:2px 8px;margin:10px 0 8px}
.ptc .sub>.main .hint{font-style:normal;margin:0 0 0 auto;text-align:right;font-weight:600}
.ptc .sub>.bar{height:7px}
/* susunan kartu: kartu dengan N bagian menempati N baris; kartu tanpa bagian mengisi satu baris.
   Hasilnya kartu 2 bagian setinggi 2 kartu biasa yang ditumpuk, dan celah di antara kartu = jarak grid biasa. */
.cards3,*:has(> .ptc),*:has(> * > .ptc),*:has(> * > * > .ptc){align-items:stretch!important;grid-auto-flow:row dense!important}
.cards3{gap:14px}
/* mode terkunci (tanpa komponen geser): kolom bertumpuk, tinggi kartu = isinya, tanpa kotak kosong */
.cards3{display:block!important;columns:3 280px;column-gap:14px}
.cards3>.ptc{display:block;break-inside:avoid;height:auto!important;margin:0 0 14px}
*:has(> .ptc):not(:has(> .ptc ~ .ptc)):not(.cards3),*:has(> * > .ptc):not(:has(> * ~ * > .ptc)):not(:has(> * > .ptc ~ .ptc)){height:100%}
.ptc{height:100%!important;box-sizing:border-box;align-self:stretch!important}
.ptc.span-2,*:has(.ptc.span-2):not(:has(.ptc:not(.span-2))){grid-row:span 2}
.ptc.span-3,*:has(.ptc.span-3):not(:has(.ptc:not(.span-3))){grid-row:span 3}
.ptc.span-4,*:has(.ptc.span-4):not(:has(.ptc:not(.span-4))){grid-row:span 4}
.ptc .sub+.sub{margin-top:16px;padding-top:16px;border-top:1px dashed var(--bd)}
.ptc .sub-name{display:flex;align-items:center;gap:8px;margin-top:10px;color:var(--gray);font-size:11.5px;font-weight:900;letter-spacing:1px}
.ptc .sub-name:before{content:"";width:7px;height:7px;border-radius:50%;background:var(--blue)}
.ptc .sub+.sub .sub-name{margin-top:0}
.ptc .sub .main{margin-top:6px}
.ptc .ptotal{margin:8px 0 2px;font-size:13px;font-weight:800;color:var(--gray);letter-spacing:.2px}
.ptc .ptotal b{color:var(--head);font-weight:900}
.ptc .ptotal.green b{color:var(--green)}.ptc .ptotal.orange b{color:var(--orange)}.ptc .ptotal.red b{color:var(--red)}
.ptc .plow{margin:0 0 2px;font-size:12px;font-weight:700;color:var(--gray)}
.ptc .plow b{font-weight:900}
.ptc .plow.green b{color:var(--green)}.ptc .plow.orange b{color:var(--orange)}.ptc .plow.red b{color:var(--red)}
/* Editor bagian produk (dialog Edit Produk): baris ringkas, tombol ▲▼ besar, sorotan bagian yang baru dipindah */
[data-testid="stHorizontalBlock"]:has([class*="st-key-ptmv_"]){flex-wrap:nowrap!important;align-items:stretch!important;gap:.4rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-ptmv_"])>[data-testid="stColumn"]{min-width:0!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-ptmv_"])>[data-testid="stColumn"]:nth-child(n+2){flex:0 0 52px!important;width:52px!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-ptmv_"])>[data-testid="stColumn"]:first-child{flex:1 1 auto!important}
[class*="st-key-ptmv_"] button{width:100%;min-height:48px;font-size:18px;padding:0}
[class*="st-key-ptsum_"] button{width:100%;min-height:48px;justify-content:flex-start;text-align:left;padding:.4rem .9rem}
[class*="st-key-ptsum_"] button p{text-align:left;white-space:normal;line-height:1.3;font-weight:700}
[class*="_ptflash"]{animation:ptflash 1.8s ease-out;border-radius:12px}
@keyframes ptflash{0%,35%{background:rgba(249,180,0,.35);box-shadow:0 0 0 3px rgba(249,180,0,.65)}100%{background:transparent;box-shadow:0 0 0 3px transparent}}
.mnav-title{font-size:30px;font-weight:900;color:var(--head);text-align:center;line-height:1.15;letter-spacing:-.4px}
.mnav-sub{color:var(--gray);font-size:12px;text-align:center;margin-top:2px}
[data-testid="stHorizontalBlock"]:has(.mnav-mark){flex-wrap:nowrap!important;align-items:center!important;gap:.5rem!important}
[data-testid="stHorizontalBlock"]:has(.mnav-mark)>[data-testid="stColumn"],
[data-testid="stHorizontalBlock"]:has(.mnav-mark)>[data-testid="column"]{min-width:0!important;width:auto!important;flex:0 0 auto!important}
[data-testid="stHorizontalBlock"]:has(.mnav-mark)>[data-testid="stColumn"]:nth-child(2),
[data-testid="stHorizontalBlock"]:has(.mnav-mark)>[data-testid="column"]:nth-child(2){flex:1 1 auto!important}
/* Bagian produk: satu baris ringkas per bagian, klik untuk rincian */
.ptc .prows{display:flex;flex-direction:column;gap:6px;margin-top:12px}
.ptc .prow{border:1px solid var(--bd);border-radius:14px;background:var(--soft);transition:background .12s}
.ptc .prow[open]{background:var(--card)}
.ptc .prow summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:minmax(0,1fr) auto;
align-items:center;gap:3px 10px;padding:10px 12px 9px}
.ptc .prow summary::-webkit-details-marker{display:none}
.ptc .prow .pn{color:var(--head);font-weight:900;font-size:12.5px;letter-spacing:.4px;text-transform:uppercase;
overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ptc .prow .pn:before{content:"▸";display:inline-block;width:14px;color:var(--gray);transition:transform .15s}
.ptc .prow[open] .pn:before{transform:rotate(90deg)}
.ptc .prow .pv{grid-column:1/-1;color:var(--gray);font-size:13px;padding-left:14px;overflow-wrap:anywhere}
.ptc .prow .pv b{color:var(--head);font-weight:900;font-size:14px}
.ptc .prow .status{padding:2px 9px;font-size:11.5px}
.ptc .prow .bar{grid-column:1/-1;height:6px;margin:4px 0 0}
.ptc .prow .pd{padding:0 12px 10px 26px;color:var(--gray);font-size:12px;line-height:1.5}
.meta{display:flex;gap:8px;margin:0 0 12px;flex-wrap:wrap;align-items:center}

/* podium */
.podium{display:grid;grid-template-columns:1fr 1.15fr 1fr;gap:14px;align-items:end;margin:6px 0 20px}
.pod{background:var(--card);border:1px solid var(--bd);border-radius:22px;padding:16px 16px 18px;text-align:center;
box-shadow:0 10px 24px rgba(15,23,42,.06)}
.pod.p1{background:var(--p1bg);border-color:#ffe08a;padding-top:22px;padding-bottom:24px}
.pod .medal{font-size:30px;line-height:1}
.pod .name{font-weight:900;color:var(--head);font-size:16px;margin:8px 0 2px;word-break:break-word}
.pod .rate{font-size:26px;font-weight:900;letter-spacing:-.5px}
.pod .pts{color:var(--gray);font-size:12px;margin-top:2px}

/* tabel */
.table-wrap{overflow:auto;border-radius:16px;border:1px solid var(--line);margin:6px 0 18px;background:var(--card)}
table{width:100%;border-collapse:collapse;background:var(--card)}
th{background:var(--thbg);color:var(--th);text-align:left;font-size:11.5px;text-transform:uppercase;letter-spacing:.5px;
padding:12px 14px;border-bottom:1px solid var(--bd);white-space:nowrap;font-weight:800;position:sticky;top:0}
td{padding:12px 14px;border-bottom:1px solid var(--tdline);font-size:13px;vertical-align:middle;line-height:1.45;color:var(--ink)}
tbody tr:hover td{background:var(--hover)}
tr:last-child td{border-bottom:none}
.small{color:var(--gray);font-size:12px}
.rank{display:inline-flex;align-items:center;justify-content:center;min-width:28px;height:28px;border-radius:999px;
font-weight:900;color:#fff;background:var(--navy)}
.rank.r1{background:#f4b400;color:#111827}.rank.r2{background:#9ca3af}.rank.r3{background:#b87333}
.gp{display:inline-flex;padding:5px 10px;border-radius:999px;font-weight:800;font-size:12px;background:var(--light-blue);
color:var(--head);border:1px solid var(--chipbd);white-space:nowrap}
.status{display:inline-flex;align-items:center;padding:5px 10px;border-radius:999px;font-weight:800;font-size:12px;white-space:nowrap}
.status.green{background:var(--gbg);color:var(--green)}
.status.orange{background:var(--obg);color:var(--otext)}
.status.red{background:var(--rbg);color:var(--red)}
.status.none{background:var(--soft);color:var(--gray);border:1px dashed var(--bd)}
.bar{height:9px;width:100%;min-width:80px;background:var(--barbg);border-radius:999px;overflow:hidden}
.bar>span{display:block;height:100%;background:linear-gradient(90deg,var(--blue),var(--green));border-radius:999px}
.empty{text-align:center;color:var(--gray);padding:26px;background:var(--soft);border-radius:16px;border:1px dashed var(--line);line-height:1.6;margin:6px 0 18px}
.preview{background:var(--prevbg);border:1px solid var(--chipbd);border-radius:14px;padding:12px 16px;color:var(--head);font-weight:800;margin:6px 0 18px}
.ctx .name{color:var(--head);font-weight:900;font-size:17px}
.ctx .big{font-size:30px;font-weight:900;color:var(--head);letter-spacing:-.5px;margin:6px 0}

/* jarak antar elemen */
[data-testid="stVerticalBlock"]{gap:1rem}
[data-testid="stHorizontalBlock"]{row-gap:.9rem}

/* widget */
label,.stWidgetLabel p{color:var(--head)!important;font-weight:700!important;font-size:12.5px!important}
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button{border-radius:12px;font-weight:800;padding:.5rem 1rem}
.stButton>button[kind="primary"],.stDownloadButton>button[kind="primary"],.stFormSubmitButton>button[kind="primary"]{
background:linear-gradient(135deg,#062b63,#0055b8);border:none;color:#fff;box-shadow:0 8px 18px rgba(0,85,184,.22)}
div[data-testid="stExpander"]{background:var(--card);border:1px solid var(--bd)!important;border-radius:16px}

/* ===== keterbacaan widget bawaan Streamlit ===== */
[data-testid="stMainMenu"]{display:none}
header[data-testid="stHeader"] *{color:var(--ink)!important}
[data-testid="stMarkdownContainer"] p,[data-testid="stMarkdownContainer"] li{color:var(--ink)}
[data-testid="stMarkdownContainer"] h1,[data-testid="stMarkdownContainer"] h2,[data-testid="stMarkdownContainer"] h3{color:var(--head)}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] *{color:var(--gray)!important}
.stTabs [data-baseweb="tab"] p{color:var(--head)!important}
.stTabs [aria-selected="true"] p{color:#fff!important}
.stTabs [data-baseweb="tab"]{background:var(--card)!important;border-color:var(--bd)!important}
.stTabs [aria-selected="true"]{background:linear-gradient(135deg,#0a2f73,#0f57b7)!important}
label,.stWidgetLabel p,[data-testid="stWidgetLabel"] *{color:var(--head)!important}
div[data-baseweb="input"],div[data-baseweb="base-input"],div[data-baseweb="textarea"],
div[data-baseweb="select"]>div{background:var(--field)!important;border-color:var(--bd)!important}
div[data-baseweb="input"] input,div[data-baseweb="base-input"] input,textarea,
div[data-baseweb="select"] *{color:var(--ink)!important;-webkit-text-fill-color:var(--ink)!important}
input::placeholder,textarea::placeholder{color:var(--gray)!important;-webkit-text-fill-color:var(--gray)!important;opacity:1}
div[data-baseweb="select"] svg,[data-testid="stNumberInput"] svg{fill:var(--ink)!important;color:var(--ink)!important}
[data-testid="stNumberInput"] button{background:var(--field)!important;color:var(--ink)!important;border-color:var(--bd)!important}
div[data-baseweb="popover"] div[data-baseweb="menu"],div[data-baseweb="popover"] ul,
div[data-baseweb="popover"]>div>div{background:var(--card)!important;color:var(--ink)!important}
li[role="option"],li[role="option"] *{background:var(--card)!important;color:var(--ink)!important}
li[role="option"]:hover,li[role="option"]:hover *,li[aria-selected="true"],li[aria-selected="true"] *{background:var(--hover)!important}
span[data-baseweb="tag"]{background:var(--light-blue)!important}
span[data-baseweb="tag"] *{color:var(--head)!important}
div[data-baseweb="calendar"]{background:var(--card)!important}
div[data-baseweb="calendar"] div,div[data-baseweb="calendar"] button,div[data-baseweb="calendar"] [role="gridcell"]{background-color:transparent!important;color:var(--ink)}
div[data-baseweb="calendar"] [role="gridcell"]:not([aria-selected="true"]):not([aria-label^="Selected"])::before,div[data-baseweb="calendar"] [role="gridcell"]:not([aria-selected="true"]):not([aria-label^="Selected"])::after,div[data-baseweb="calendar"] [role="row"]::before,div[data-baseweb="calendar"] [role="row"]::after{background:transparent!important}
div[data-baseweb="calendar"] [aria-label^="Selected"],div[data-baseweb="calendar"] [aria-selected="true"],div[data-baseweb="calendar"] [aria-selected="true"] div{border-radius:50%;background-color:var(--blue)!important;color:#fff!important}
div[data-testid="stExpander"],div[data-testid="stExpander"] details{background:var(--card)!important;border-color:var(--bd)!important}
div[data-testid="stExpander"] summary,div[data-testid="stExpander"] summary *{color:var(--head)!important;font-weight:800}
div[data-testid="stExpander"] summary svg{fill:var(--head)!important}
div[role="dialog"]{background:var(--card)!important}
div[role="dialog"] *{color:var(--ink)}
div[role="dialog"] h1,div[role="dialog"] h2,div[role="dialog"] label,div[role="dialog"] label *{color:var(--head)!important}
[data-testid="stToast"],[data-testid="stToast"] *{background:var(--card)!important;color:var(--ink)!important}
[data-testid="stFileUploaderDropzone"]{background:var(--field)!important;border-color:var(--bd)!important}
[data-testid="stFileUploaderDropzone"] *{color:var(--ink)!important}
.stButton>button:not([kind="primary"]),.stDownloadButton>button:not([kind="primary"]){background:var(--card)!important;
color:var(--head)!important;border:1px solid var(--bd)!important}
.stButton>button:not([kind="primary"]) *,.stDownloadButton>button:not([kind="primary"]) *{color:var(--head)!important}
.stButton>button[kind="primary"] *,.stDownloadButton>button[kind="primary"] *,
.stFormSubmitButton>button[kind="primary"] *{color:#fff!important}
[data-testid="stToggle"] p,[data-testid="stToggle"] label,[data-testid="stToggle"] label *{color:var(--head)!important;font-weight:800!important}
.topbar img{border-radius:14px}

@media (max-width:1000px){
 .kpis{grid-template-columns:repeat(2,1fr)}.cards4{grid-template-columns:repeat(2,1fr)}
 .cards3{grid-template-columns:1fr}
}
@media (max-width:640px){
 /* ruang & header */
 .block-container{padding:3.4rem .8rem 2rem}
 [data-testid="stVerticalBlock"]{gap:.75rem}
 .topbar{gap:8px;margin-bottom:4px}.topbar img{height:46px}
 .last-update{font-size:11.5px;padding:7px 11px;white-space:normal;gap:8px}
 /* filter periode: dua per baris, kolom kosong disembunyikan */
 [data-testid="stHorizontalBlock"]:has(.st-key-p_preset){flex-wrap:wrap!important;gap:.5rem!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-p_preset)>[data-testid="stColumn"]{flex:1 1 calc(50% - .5rem)!important;min-width:calc(50% - .5rem)!important;width:auto!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-p_preset)>[data-testid="stColumn"]:first-child{flex-basis:100%!important;min-width:100%!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-p_preset)>[data-testid="stColumn"]:last-child{flex-basis:100%!important;min-width:100%!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-p_preset)>[data-testid="stColumn"]:has(>[data-testid="stVerticalBlock"]:empty){display:none!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-p_preset) div[style*="height:26px"]{display:none}
 /* KPI: satu baris yang bisa digeser */
 .kpis{display:flex;overflow-x:auto;gap:10px;scroll-snap-type:x proximity;margin:6px -.8rem 10px;padding:2px .8rem 8px;
   scrollbar-width:none;-webkit-overflow-scrolling:touch}
 .kpis::-webkit-scrollbar{display:none}
 .kpi{flex:0 0 148px;scroll-snap-align:start;padding:12px 14px;border-radius:16px}.kpi:last-child{flex-basis:190px}
 .kpi .l{font-size:10.5px}.kpi .v{font-size:22px;margin-top:4px}.kpi .v[style]{font-size:17px!important;padding-top:3px!important}
 .kpi .h{font-size:11px}.kpi .acc{margin-top:6px}.kpi:after{display:none}
 /* tab: satu baris, bisa digeser, tetap terlihat saat menggulir */
 header[data-testid="stHeader"]{background:var(--pg2)!important}
 .stTabs [role="tablist"]{flex-wrap:nowrap!important;gap:7px;position:sticky!important;top:3.6rem;z-index:30;padding:7px;
   background:var(--light-blue);border-radius:16px;box-shadow:0 6px 12px -8px rgba(6,43,99,.45)}
 .stTabs [role="tab"]{padding:9px 14px;white-space:nowrap;height:auto;border-radius:12px}.stTabs [role="tab"] p{font-size:14px}
 /* judul & navigasi bulan */
 .mnav-title{font-size:22px}
 .sec-head{margin:14px 0 8px;gap:2px 10px}.sec-head h3{font-size:17px}.sec-head span{font-size:12px}
 [data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn){flex-wrap:wrap!important;gap:.5rem!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn)>[data-testid="stColumn"]:first-child{flex:1 1 100%!important;width:100%!important}
 [data-testid="stHorizontalBlock"]:has(.st-key-add_product_btn)>[data-testid="stColumn"]:not(:first-child):not(:last-child){flex:1 1 auto!important}
 .st-key-bulk_target_btn button,.st-key-cat_btn button{width:100%;padding:.4rem .5rem;font-size:13px}
 /* kartu */
 .cards4{grid-template-columns:repeat(2,1fr);gap:10px}
 .gcard{padding:12px 13px;border-radius:16px}.gcard .top{flex-direction:column;align-items:flex-start;gap:4px}.gcard .big{font-size:22px}.gcard .sub{font-size:11px}
 .ptc{padding:16px 16px 14px;border-radius:18px}.ptc .main{font-size:28px}.ptc .hint{margin-bottom:10px}
 /* podium tetap 1-2-3 berdampingan */
 .podium{grid-template-columns:1fr 1.1fr 1fr;gap:8px;margin-bottom:14px}
 .pod{padding:10px 6px 12px;border-radius:16px}.pod.p1{padding-top:14px;padding-bottom:16px}
 .pod .medal{font-size:22px}.pod .name{font-size:12px;margin:4px 0 2px}.pod .rate{font-size:17px}.pod .pts{font-size:10.5px}
 .pod .gp{font-size:10.5px;padding:3px 7px}
 /* tabel */
 th{padding:9px 10px;font-size:10.5px}td{padding:9px 10px;font-size:12.5px}
 .stk1 td:first-child,.stk1 th:first-child{position:sticky;left:0;z-index:2;background:var(--card);box-shadow:2px 0 0 var(--tdline)}
 .stk1 th:first-child{background:var(--thbg);z-index:3}
 /* mudah disentuh */
 .stButton>button,.stDownloadButton>button,.stFormSubmitButton>button{min-height:46px}
 .stButton>button[kind="primary"]:not(.st-key-add_product_btn button){width:100%}
 .st-key-add_product_btn button[kind="primary"]{width:46px}
 input,textarea,div[data-baseweb="select"] *{font-size:16px!important}
 [data-testid="stNumberInput"] button{min-width:42px}
 .st-key-prod_inputs{grid-template-columns:repeat(2,minmax(0,1fr))!important}
 [data-testid="stExpanderDetails"]{padding-left:.25rem!important;padding-right:.25rem!important}
}
[data-testid="stHorizontalBlock"]:has(.st-key-ct_save),[data-testid="stHorizontalBlock"]:has(.st-key-bt_save){flex-wrap:nowrap!important;gap:.5rem!important}
[data-testid="stHorizontalBlock"]:has(.st-key-ct_save)>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has(.st-key-bt_save)>[data-testid="stColumn"]{min-width:0!important;width:auto!important}
[data-testid="stHorizontalBlock"]:has(.st-key-ct_save)>[data-testid="stColumn"]:nth-child(3){display:none}
.st-key-prod_inputs{display:grid!important;grid-template-columns:repeat(3,minmax(0,1fr));gap:.75rem 1rem}
.st-key-prod_inputs label p{white-space:normal!important;line-height:1.25}
.st-key-prod_inputs>[data-testid="stElementContainer"]{min-width:0}
</style>
"""
DARK_CSS = """
<style>
:root,.stApp{color-scheme:dark;--head:#e8efff;--ink:#e6ebf5;--gray:#a3b0c6;--soft:#1b2538;--line:#2b3850;--light-blue:#16294a;
--card:#172033;--bd:#2b3850;--tdline:#232f45;--thbg:#1c2740;--th:#b9cdf2;--hover:#1d2942;--notebg:#1a2437;--notebd:#2b3850;
--chipbd:#2f4a78;--barbg:#26334c;--gbg:rgba(20,164,77,.18);--obg:rgba(245,158,11,.18);--rbg:rgba(239,68,68,.2);
--otext:#fbbf4a;--green:#3ddc84;--red:#ff7b6e;--orange:#fbbf24;--blue:#3b8cff;
--p1bg:linear-gradient(180deg,#3a2f0d,#172033);--prevbg:linear-gradient(135deg,#14284a,#172033);--pill:rgba(23,32,51,.92);
--field:#1d2942;--pg1:#0b1220;--pg2:#0e1626;--pg3:#0b1220;--glow:rgba(60,130,255,.14)}
.stApp .topbar img{background:#fff;padding:6px 14px;box-shadow:0 8px 22px rgba(0,0,0,.35)}
.stApp .kpi,.stApp .gcard,.stApp .ptc,.stApp .pod,.stApp .panel,.stApp .last-update{box-shadow:0 10px 26px rgba(0,0,0,.35)}
</style>
"""

# Tema: default mengikuti mode sistem perangkat. Pilihan manual lewat toggle diingat di alamat
# (?tema=gelap atau ?tema=terang) supaya tidak hilang saat refresh.
def _system_dark() -> bool:
    try:
        return st.context.theme.type == "dark"  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - versi Streamlit lama / belum terdeteksi
        return False


_pref = st.query_params.get("tema")  # "gelap" | "terang" | None (ikut sistem)
if "dark" not in st.session_state:
    st.session_state["dark"] = (_pref == "gelap") if _pref in ("gelap", "terang") else _system_dark()


def cb_theme() -> None:
    st.query_params["tema"] = "gelap" if st.session_state.get("dark") else "terang"


_DARK_INNER = DARK_CSS.replace("<style>", "").replace("</style>", "")
_DF_INVERT = '.stApp [data-testid="stDataFrame"]{filter:invert(.92) hue-rotate(180deg)}'
if _pref == "gelap":      # dipilih manual: gelap (tabel dibalik hanya bila sistem terang)
    theme_css = f"<style>{_DARK_INNER}@media (prefers-color-scheme: light){{{_DF_INVERT}}}</style>"
elif _pref == "terang":   # dipilih manual: terang (tabel dibalik hanya bila sistem gelap)
    theme_css = f"<style>@media (prefers-color-scheme: dark){{{_DF_INVERT}}}</style>"
else:                     # otomatis: ikut sistem perangkat
    theme_css = f"<style>@media (prefers-color-scheme: dark){{{_DARK_INNER}}}</style>"


st.markdown(CSS + theme_css, unsafe_allow_html=True)


# ----------------------------------------------------------------------------
# Callback & dialog
# ----------------------------------------------------------------------------

ICON_EDIT = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>')
ICON_TRASH = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
              'stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
              '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg>')
TOOLS_HTML = ('<div class="tools"><button type="button" class="tool-btn" data-act="edit" title="Edit produk" '
              f'aria-label="Edit produk">{ICON_EDIT}</button><button type="button" class="tool-btn danger" '
              f'data-act="delete" title="Hapus produk" aria-label="Hapus produk">{ICON_TRASH}</button></div>')


def fmt_thousands(n) -> str:
    """1000000 -> '1.000.000', 1000000.2 -> '1.000.000,2' (titik ribuan, koma desimal gaya Indonesia)."""
    return core.fmt_num(n, 3)


def _amount_value(raw, min_value):
    """Angka dari ketikan; kosong/0 -> min_value. Desimal (mis. 1,5) dipertahankan."""
    v = core.parse_amount(raw)
    return v if v > 0 else min_value


def cb_fmt_amount(key: str, min_value) -> None:
    """Rapikan isi kolom angka begitu selesai diketik: '1000000' jadi '1.000.000', '1,50' jadi '1,5'."""
    ss = st.session_state
    v = _amount_value(ss.get(key), min_value)
    ss[key] = fmt_thousands(v) if v > 0 else ""


def amount_input(col, label: str, value, key: str, min_value=1, **kw):
    """Kolom angka bertitik ribuan (mis. 1.000.000 atau 1.000.000,2). Titik dipasang otomatis; ketikan tanpa titik
    pun diterima. Koma = desimal (maks 3 angka), mis. 1,5. Kosong/0 -> min_value."""
    ss = st.session_state
    if key not in ss or not isinstance(ss[key], str):
        cur = ss.get(key, value)
        ss[key] = fmt_thousands(cur) if (core.num(cur) > 0 or min_value > 0) else ""
    kw.setdefault("help", "Koma = desimal (mis. 1,5). Boleh singkatan: 45 M, 1,5 jt, 500 rb, 2 T — "
                          "otomatis jadi angka lengkap.")
    col.text_input(label, key=key, on_change=cb_fmt_amount, args=(key, min_value), **kw)
    return _amount_value(ss.get(key), min_value)


def product_input(col, product_key: str, label: str, **kw):
    """Kolom input sesuai satuan: Rupiah = kolom teks bertitik ribuan (boleh singkatan 45 M / 1,5 jt),
    Persen = desimal, Jumlah = bilangan bulat."""
    if core.is_rupiah(product_key):
        kw.pop("min_value", None)
        return amount_input(col, label, kw.pop("value", 0), kw.pop("key"), min_value=0,
                            placeholder="Contoh: 1.500.000 atau 1,5 jt", **kw)
    if core.is_percent(product_key):  # persen: boleh desimal (mis. 72,5)
        if "value" in kw:
            kw["value"] = float(kw["value"] or 0)
        return col.number_input(label, min_value=kw.pop("min_value", 0.0), step=0.5, format="%g", **kw)
    step = 1_000_000 if core.is_rupiah(product_key) else 1
    return col.number_input(label, min_value=kw.pop("min_value", 0), step=step, **kw)


def qty(key: str, v):
    """Nilai input sesuai satuan: persen bisa desimal, selain itu bilangan bulat."""
    n = core.parse_amount(v) if isinstance(v, str) else core.num(v)
    if core.is_percent(key) or core.is_rupiah(key):
        return int(n) if n % 1 == 0 else round(n, 3)
    return int(n)


def _reset_numbers() -> None:
    ss = st.session_state
    for k in PRODUCT_KEYS:
        ss[f"f_{k}"] = "" if core.is_rupiah(k) else (0.0 if core.is_percent(k) else 0)
    ss["f_remarks"] = ""


def _init_form(state: dict) -> None:
    ss = st.session_state
    ss["f_date"] = core.today_local()
    _reset_numbers()
    ss["f_emp"] = None  # default: belum memilih karyawan (boleh dikosongkan)
    ss["f_group"] = GROUPS[0]
    ss["_confirm_warn"] = None


def emp_label(name) -> str:
    """Nama karyawan untuk tampilan; input tanpa karyawan diberi label khusus."""
    return name or "Tanpa karyawan"


def cb_employee_changed() -> None:
    state = load_state()
    st.session_state["_confirm_warn"] = None
    emp = next((e for e in state["employees"] if e["id"] == st.session_state.get("f_emp")), None)
    if emp:
        st.session_state["f_group"] = emp["group"]


def cb_cancel_noemp() -> None:
    st.session_state["_confirm_warn"] = None


UNDO_SECONDS = 15


def cb_undo_save() -> None:
    """Batalkan input yang baru disimpan: hapus datanya dan kembalikan isi form agar bisa diperbaiki."""
    ss = st.session_state
    u = ss.pop("_undo", None)
    if not u or time.time() - u["t"] > UNDO_SECONDS + 5:
        flash("⌛ Waktu membatalkan sudah lewat. Hapus lewat tab Detail Input.")
        return
    state = load_state()
    n = len(state["records"])
    state["records"] = [r for r in state["records"] if r["id"] != u["id"]]
    if len(state["records"]) == n:
        flash("⚠️ Input tidak ditemukan (mungkin sudah dihapus).")
        return
    commit(state)
    for k, v in u["form"].items():  # kembalikan isian supaya tinggal diperbaiki
        ss[k] = v
    flash("↶ Input dibatalkan. Isian dikembalikan ke form.")


def cb_save_record(force_no_emp: bool = False) -> None:
    ss = st.session_state
    ss["_confirm_warn"] = None
    state = load_state()
    emp = next((e for e in state["employees"] if e["id"] == ss.get("f_emp")), None)
    if not ss.get("f_date"):
        flash("⚠️ Pilih tanggal terlebih dahulu.")
        return
    rec = {"id": core.uid(), "date": ss["f_date"].isoformat(), "employeeName": emp["name"] if emp else "",
           "group": ss.get("f_group") or GROUPS[0], "remarks": (ss.get("f_remarks") or "").strip()}
    for k in PRODUCT_KEYS:
        rec[k] = qty(k, ss.get(f"f_{k}")) if k in core.INPUT_KEYS else 0
    if not any(rec[k] for k in PRODUCT_KEYS):
        flash("⚠️ Isi minimal satu produk (jumlah lebih dari 0).")
        return
    if not force_no_emp:  # satu konfirmasi untuk semua peringatan (tanpa karyawan / angka tidak wajar)
        warns = []
        if not emp:
            warns.append("<b>Karyawan belum dipilih.</b> Input akan tersimpan <b>tanpa karyawan</b>: dihitung di "
                         "realisasi produk, tetapi tidak masuk leaderboard maupun capaian karyawan.")
        mth = core.month_of(rec["date"])
        for k, reasons in core.anomaly_flags(state["records"], rec, core.targets_at(state, mth)):
            warns.append(f"<b>Angka besar:</b> {esc(core.label_at(k, mth))} = <b>{esc(core.fmt_value(k, rec[k], short=False))}</b>"
                         f" ({esc('; '.join(reasons))}). Salah ketik nol atau satuan (M / jt)?")
        if warns:
            ss["_confirm_warn"] = warns
            return
    state["records"].append(rec)
    commit(state)
    ss["_undo"] = {"id": rec["id"], "t": time.time(), "label": emp_label(rec["employeeName"]),
                   "form": {**{f"f_{k}": ss.get(f"f_{k}") for k in core.INPUT_KEYS},
                            "f_remarks": ss.get("f_remarks", "")}}
    _reset_numbers()  # tanggal & karyawan dipertahankan agar input berikutnya cepat
    flash(f"✅ Tersimpan: {emp_label(rec['employeeName'])} · {fmt_num(core.point_of(rec))} poin")


def render_inactive_reminder() -> None:
    """Pengingat: karyawan yang belum input >= N hari kerja (Senin-Jumat), dihitung dari seluruh riwayat input."""
    if not employees:
        return
    n_days = st.session_state.setdefault("inactive_days", 3)
    late = core.inactive_employees(employees, all_records, today, n_days)
    title = (f"⏰ {len(late)} karyawan belum input ≥ {n_days} hari kerja" if late
             else f"✅ Semua karyawan sudah input dalam {n_days} hari kerja terakhir")
    with st.expander(title, expanded=False):
        st.selectbox("Batas hari kerja tanpa input", [1, 2, 3, 5, 7], key="inactive_days",
                     help="Dihitung hari kerja Senin–Jumat dari input terakhir sampai hari ini. "
                          "Memakai seluruh riwayat input, bukan hanya periode yang tampil.")
        if not late:
            st.caption("Tidak ada yang tertinggal. 👍")
            return
        rows = ""
        for x in late:
            if x["days"] is None:
                last_txt, late_txt, cls = "Belum pernah input", "–", "red"
            else:
                last_txt = short_date(x["last"].isoformat())
                late_txt = f"{x['days']} hari kerja"
                cls = "red" if x["days"] >= 5 else "orange"
            rows += (f'<tr><td><b>{esc(x["name"])}</b></td><td>{esc(x["group"])}</td><td>{esc(last_txt)}</td>'
                     f'<td><span class="status {cls}">{esc(late_txt)}</span></td></tr>')
        md('<div class="table-wrap"><table><thead><tr><th>Karyawan</th><th>Group</th><th>Input terakhir</th>'
           f'<th>Tertinggal</th></tr></thead><tbody>{rows}</tbody></table></div>')
        names = ", ".join(x["name"] for x in late)
        st.text_area("Teks pengingat (siap salin ke WhatsApp)", key="inactive_text", height=90,
                     value=f"Pengingat PACU: mohon segera input harian. Belum input ≥ {n_days} hari kerja: {names}.")


def undo_banner() -> None:
    """Pesan 'Tersimpan' + tombol Batalkan yang aktif UNDO_SECONDS detik. Hitung mundur lewat fragment (bila Streamlit
    mendukung); tombolnya di luar fragment supaya pembatalan memicu rerun penuh dan form ikut terisi kembali."""
    ss = st.session_state
    u = ss.get("_undo")
    if not u:
        return
    if time.time() - u["t"] > UNDO_SECONDS:
        ss.pop("_undo", None)
        return
    c1, c2 = st.columns([3, 1.2])

    def msg() -> None:
        left = int(UNDO_SECONDS - (time.time() - u["t"]))
        if left <= 0:
            ss.pop("_undo", None)
            st.rerun()  # rerun penuh: banner hilang
        st.success(f"Tersimpan: {u['label']}. Salah input? Batalkan dalam {left} detik.")

    with c1:
        frag = getattr(st, "fragment", None)
        try:
            _ = frag(run_every=1)(msg)() if frag else msg()  # '_ =' agar tidak tercetak 'None' (magic Streamlit)
        except TypeError:  # Streamlit lama tanpa run_every
            msg()
    c2.button("↶ Batalkan", key="undo_btn", on_click=cb_undo_save)


def new_part(name: str, weight=None, unit=None) -> dict:
    """Bagian baru; weight/unit kosong = ikut kartu induk."""
    return {"key": "pt_" + core.uid()[3:11], "name": name, "weight": weight, "unit": unit}


MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def short_date(iso_s: str) -> str:
    """'2026-12-02' -> '2 Des' (tahun ikut ditulis bila bukan tahun ini)."""
    d = date.fromisoformat(iso_s)
    return f"{d.day} {MONTH_ABBR[d.month - 1]}" + ("" if d.year == core.today_local().year else f" {d.year}")


def input_label(key: str, month: str, weight=None) -> str:
    """Label kolom input. Produk Persen berisi *nilai terbaru* (bukan tambahan), jadi labelnya dibedakan."""
    w = f" (×{fmt_num(weight)})" if weight is not None else ""
    if core.is_percent(key):
        return f"{core.label_at(key, month)} · Nilai terbaru (%){w}"
    return core.product_label(key, month) + w


MONTH_NAMES = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September",
               "Oktober", "November", "Desember"]


def month_label(ym: str) -> str:
    """'2026-12' -> 'Desember 2026'."""
    return f"{MONTH_NAMES[int(ym[5:7]) - 1]} {ym[:4]}"


def set_history(state: dict, name: str, month: str, key: str, value, inherited) -> None:
    """Simpan perubahan target/bobot yang berlaku mulai `month` (dan bulan berikutnya, sampai diubah lagi).
    Bila sama dengan nilai bulan sebelumnya, catatan bulan itu dihapus agar riwayat tetap bersih."""
    hist = state.setdefault(name, {})
    if abs(core.num(value) - core.num(inherited)) < 1e-9:
        if key in hist.get(month, {}):
            hist[month].pop(key)
            if not hist[month]:
                hist.pop(month)
        return
    v = float(value)
    hist.setdefault(month, {})[key] = int(v) if v % 1 == 0 else round(v, 3)


def set_name_history(state: dict, month: str, key: str, name: str, inherited: str) -> None:
    """Simpan nama yang berlaku mulai `month`; sama dengan nama bulan sebelumnya -> catatan dihapus."""
    hist = state.setdefault("nameHistory", {})
    if name == inherited:
        if key in hist.get(month, {}):
            hist[month].pop(key)
            if not hist[month]:
                hist.pop(month)
        return
    hist.setdefault(month, {})[key] = name


def prev_month(month: str) -> str:
    return core.month_of(core.month_range(month)[0] - timedelta(days=1))


def clear_part_rows(prefix: str) -> None:
    """Buang semua baris bagian sementara (belum disimpan) milik form dengan prefix ini."""
    ss = st.session_state
    for k in [k for k in ss if str(k).startswith(prefix + "_")]:
        del ss[k]


def cb_part_move(prefix: str, tok: str, delta: int) -> None:
    ss = st.session_state
    order = ss.get(f"{prefix}_order", [])
    if tok in order:
        i = order.index(tok)
        j = i + delta
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
            ss[f"{prefix}_flash"] = tok  # bagian ini disorot sebentar & digulir ke layar pada render berikutnya
            ss[f"{prefix}_flashn"] = ss.get(f"{prefix}_flashn", 0) + 1


def cb_part_toggle(prefix: str, tok: str) -> None:
    """Buka/tutup rincian satu bagian."""
    ss = st.session_state
    opened = ss.setdefault(f"{prefix}_open", set())
    opened.symmetric_difference_update({tok})


def cb_part_add(prefix: str) -> None:
    ss = st.session_state
    ss[f"{prefix}_seq"] = ss.get(f"{prefix}_seq", 0) + 1
    tok = f"n:{ss[f'{prefix}_seq']}"
    ss.setdefault(f"{prefix}_order", []).append(tok)
    ss.setdefault(f"{prefix}_open", set()).add(tok)  # bagian baru langsung terbuka agar bisa diisi


def cb_part_remove(prefix: str, tok: str) -> None:
    ss = st.session_state
    ss[f"{prefix}_order"] = [t for t in ss.get(f"{prefix}_order", []) if t != tok]
    ss.get(f"{prefix}_drafts", {}).pop(tok, None)
    ss.get(f"{prefix}_open", set()).discard(tok)
    for k in [k for k in ss if str(k).startswith(f"{prefix}_") and f"_{tok}|" in str(k)]:
        del ss[k]


def _clean_target(v):
    """Target > 0 apa adanya (desimal boleh); kosong/0 -> 1."""
    v = round(core.num(v), 3)
    return (int(v) if v % 1 == 0 else v) if v > 0 else 1


def default_target(unit: str, base):
    """Target awal yang masuk akal setelah satuan dipilih (persen -> 100)."""
    if unit == "persen":
        return 100
    return _clean_target(base)


PART_UNIT_SHORT = {"jumlah": "Jumlah", "rupiah": "Rupiah", "persen": "Persen"}
DIR_KEYS = ["up", "down"]


def direction_select(col, key: str, value: str) -> str:
    """Pilihan arah target: naik = bagus (default) atau turun = bagus (NPL, Kol 2, dsb.)."""
    return col.selectbox("Arah target", DIR_KEYS, index=DIR_KEYS.index(value if value in DIR_KEYS else "up"),
                         format_func=core.DIRECTION_LABELS.get, key=key,
                         help="Pilih 'Turun = bagus' untuk indikator seperti NPL / Kol 2: target dianggap batas "
                              "maksimal, di bawah batas = Aman, di atas batas = Lewat Batas.")


def save_direction(state: dict, key: str, value: str, auto: str) -> None:
    """Simpan arah hanya bila berbeda dari arah otomatis (dari nama produk)."""
    dmap = state.setdefault("productDirection", {})
    if value == auto:
        dmap.pop(key, None)
    else:
        dmap[key] = value


def _md_plain(s: str) -> str:
    """Escape karakter markdown agar nama bagian tampil apa adanya di label tombol."""
    return "".join("\\" + c if c in "\\*_`[]~$" else c for c in s)


def part_summary(d: dict) -> str:
    """Ringkas satu bagian, mis. 'Ureg · Jumlah · 74 · bobot 1'."""
    unit = d["unit"]
    tgt = d["target"]
    tgt_txt = (core.fmt_rp(tgt) if unit == "rupiah"
               else core.fmt_num(tgt, 3) + ("%" if unit == "persen" else ""))
    name = d["name"].strip()
    head = _md_plain(name) if name else "⚠ Nama belum diisi"
    arah = " · turun = bagus" if d.get("dir") == "down" else ""
    txt = f"{head} · {PART_UNIT_SHORT[unit]} · {tgt_txt}{arah} · bobot {core.fmt_num(d['weight'])}"
    return f"🗑️ ~~{txt}~~ (akan dihapus)" if d["delete"] else txt


def scroll_into_view(selector: str) -> None:
    """Gulirkan elemen (cari lewat selector CSS) ke dalam layar bila perlu. Gagal = diabaikan (hanya kosmetik)."""
    js = ("setTimeout(function(){try{var e=%s.querySelector(%s);if(e)e.scrollIntoView({block:'nearest'});}"
          "catch(x){}},80);")
    try:
        if "unsafe_allow_javascript" in inspect.signature(st.html).parameters:  # Streamlit baru: skrip jalan di halaman
            st.html("<script>" + js % ("document", json.dumps(selector)) + "</script>", unsafe_allow_javascript=True)
        else:  # Streamlit lama: lewat iframe kecil yang menjangkau halaman induk
            import streamlit.components.v1 as components
            components.html("<script>" + js % ("window.parent.document", json.dumps(selector)) + "</script>", height=0)
    except Exception:  # noqa: BLE001
        pass


def _row_box(key: str):
    """Kotak per bagian; 'key' dipakai CSS untuk sorotan. Streamlit lama tanpa key: kotak biasa."""
    try:
        return st.container(border=True, key=key)
    except TypeError:
        return st.container(border=True)


def part_editor(prefix: str, existing: list[dict], month: str, def_unit: str, def_t, def_w) -> list[dict]:
    """Editor bagian produk. Tiap bagian = satu baris ringkas ("Ureg · Jumlah · 74 · bobot 1") yang bisa dibuka
    untuk mengubah nama, satuan, target, dan bobot. Urutan diubah dengan ▲▼ (bagian yang baru dipindah disorot).
    Isian disimpan di session_state (`{prefix}_drafts`) sehingga tidak hilang saat baris ditutup.
    `existing` = [{key,name,target,weight,unit}] dalam urutan tampil.
    Mengembalikan baris sesuai urutan di layar: {key|None, name, unit, target, weight, delete}."""
    ss = st.session_state
    ex = {p["key"]: p for p in existing}
    ok = f"{prefix}_order"
    order = ss.get(ok)
    if order is None:
        order = [f"k:{k}" for k in ex]
    order = [t for t in order if t.startswith("n:") or t[2:] in ex]
    order += [f"k:{k}" for k in ex if f"k:{k}" not in order]
    ss[ok] = order
    drafts = ss.setdefault(f"{prefix}_drafts", {})
    opened = ss.setdefault(f"{prefix}_open", set())
    flash_tok = ss.pop(f"{prefix}_flash", None)  # sorotan hanya sekali, tepat setelah ▲▼ ditekan
    flash_n = ss.get(f"{prefix}_flashn", 0)

    def init_target(d: dict, unit: str) -> int:
        if d["p"] and unit == d["u0"]:
            return _clean_target(d["p"]["target"])  # satuan tidak berubah: pakai target tersimpan
        return default_target(unit, def_t if unit == def_unit else 1)

    out = []
    for i, tok in enumerate(list(order)):
        p = ex.get(tok[2:]) if tok.startswith("k:") else None
        d = drafts.get(tok)
        if d is None:
            u0 = p["unit"] if p else def_unit
            d = {"p": p, "u0": u0, "name": p["name"] if p else "", "unit": u0, "target": 0,
                 "weight": float(core.num(p["weight"] if p else def_w)), "delete": False,
                 "dir": (p or {}).get("dir") or "up"}
            d["target"] = init_target(d, u0)
            drafts[tok] = d
        sx = f"{tok}|{month}"
        safe = re.sub(r"[^A-Za-z0-9_]", "_", tok)
        is_open = tok in opened
        flashed = tok == flash_tok
        box = _row_box(f"{prefix}_ptflash{flash_n}_{safe}" if flashed else f"{prefix}_ptrow_{safe}")
        with box:
            r1, r2, r3 = st.columns([8, 1, 1], vertical_alignment="center")
            r1.button(("▾  " if is_open else "▸  ") + part_summary(d), key=f"ptsum_{prefix}_{sx}",
                      help="Klik untuk membuka / menutup rincian",
                      on_click=cb_part_toggle, args=(prefix, tok))
            r2.button("▲", key=f"ptmv_up_{prefix}_{sx}", help="Naikkan", disabled=i == 0,
                      on_click=cb_part_move, args=(prefix, tok, -1))
            r3.button("▼", key=f"ptmv_dn_{prefix}_{sx}", help="Turunkan", disabled=i == len(order) - 1,
                      on_click=cb_part_move, args=(prefix, tok, 1))
            if is_open:
                d["name"] = st.text_input("Nama bagian", value=d["name"], key=f"{prefix}_n_{sx}",
                                          placeholder="Contoh: Ureg")
                c1, c2, c3 = st.columns([3, 3, 2])
                unit = c1.selectbox("Satuan", core.UNIT_KEYS, index=core.UNIT_KEYS.index(d["unit"]),
                                    format_func=core.UNIT_LABELS.get, key=f"{prefix}_u_{sx}")
                t_val = d["target"] if unit == d["unit"] else init_target(d, unit)
                d["target"] = amount_input(c2, "Target cabang", t_val, f"{prefix}_t_{sx}|{unit}")
                d["unit"] = unit
                d["weight"] = c3.number_input("Bobot", min_value=0.0, step=0.5, format="%g",
                                              value=float(d["weight"]), key=f"{prefix}_w_{sx}")
                d["dir"] = direction_select(st, f"{prefix}_dir_{sx}", d["dir"])
                if p:
                    d["delete"] = st.checkbox("Hapus bagian ini", value=d["delete"], key=f"{prefix}_d_{sx}")
                else:
                    st.button("🗑️ Buang bagian ini", key=f"{prefix}_x_{sx}", help="Buang bagian ini",
                              on_click=cb_part_remove, args=(prefix, tok))
        if flashed:  # gulir ke bagian yang baru dipindah supaya tidak hilang dari layar
            scroll_into_view(f'[class*="{prefix}_ptflash{flash_n}_"]')
        if tok in drafts:  # bagian yang dibuang lewat tombol sudah hilang dari drafts: jangan ikut dihitung
            out.append({"key": p["key"] if p else None, "name": " ".join((d["name"] or "").split()),
                        "unit": d["unit"], "target": _clean_target(d["target"]), "weight": d["weight"],
                        "delete": d["delete"], "dir": d["dir"]})
    st.button("＋ Tambah bagian", key=f"{prefix}_add", on_click=cb_part_add, args=(prefix,))
    return out


def parts_label_clash(parent_label: str, names: list[str], own_keys=(), month: str | None = None) -> str | None:
    """Nama lengkap bagian (mis. 'Kopra Ureg') tidak boleh sama dengan produk lain (pada bulan yang sama)."""
    taken = {core.label_at(k, month).casefold() for k in PRODUCT_LABELS if k not in own_keys}
    for n in names:
        if f"{parent_label} {n}".casefold() in taken:
            return f"{parent_label} {n}"
    return None


def set_product_weight(state: dict, key: str, w) -> bool:
    """Atur bobot poin produk apa pun (bawaan atau tambahan) pada `state`. False bila produk tidak ada."""
    w = core.num(w)
    w = int(w) if w % 1 == 0 else round(w, 2)
    item = next((c for c in state["customProducts"] if c["key"] == key), None)
    if item:
        item["weight"] = w
    elif key in core._BASE_POINTS:
        if w == core._BASE_POINTS[key]:
            state["productWeights"].pop(key, None)
        else:
            state["productWeights"][key] = w
    else:
        return False
    return True


@st.dialog("Hapus Produk")
def delete_product_dialog(key: str) -> None:
    state = load_state()
    if key not in core.CARD_KEYS:
        st.warning("Produk tidak ditemukan.")
        return
    if len(core.CARD_KEYS) <= 1:
        st.warning("Minimal harus ada satu produk, jadi produk ini tidak bisa dihapus.")
        return
    name = core.label_at(key, view_month)
    custom = any(c["key"] == key for c in state["customProducts"])
    st.write(f"Hapus produk **{name}**? Produk ini hilang dari input, kartu, dan laporan, dan poin karyawan "
             "dihitung ulang tanpa produk ini. Data input lamanya tidak dihapus dari database.")
    if not custom:
        st.caption("Produk bawaan bisa dipulihkan lewat panel “Kelola Produk”.")
    b1, b2 = st.columns(2)
    if b1.button("Ya, hapus", type="primary", key=f"pdel_ok_{key}"):
        if custom:
            state["customProducts"] = [c for c in state["customProducts"] if c["key"] != key]
            state["productTargets"].pop(key, None)
            state["productParts"].pop(key, None)
        else:
            state["removedProducts"].append(key)
        commit(state)
        flash(f"🗑️ Produk {name} dihapus.")
        st.rerun()
    if b2.button("Batal", key=f"pdel_no_{key}"):
        st.rerun()


@st.dialog("Edit Produk")
def edit_product_dialog(key: str, month: str) -> None:
    state = load_state()
    if key not in core.CARD_KEYS:
        st.warning("Produk tidak ditemukan.")
        return
    rupiah = core.is_rupiah(key)
    unit_lbl = " (Rp)" if rupiah else ""
    step = 1_000_000 if rupiah else 1
    name = st.text_input("Nama produk", value=core.name_at(key, month), key=f"ep_n_{key}_{month}")
    cat_sel = None
    if state.get("categories"):
        ids = [""] + [ct["id"] for ct in state["categories"]]
        cname = {"": "Tanpa kategori", **{ct["id"]: ct["name"] for ct in state["categories"]}}
        cur = state.get("productCategory", {}).get(key, "")
        cat_sel = st.selectbox("Kategori", ids, index=ids.index(cur) if cur in ids else 0,
                               format_func=cname.get, key=f"ep_c_{key}")
    tg_m = core.targets_at(state, month)  # target yang berlaku pada bulan yang sedang dilihat
    st.info(f"Perubahan **nama, target, dan bobot** berlaku mulai **{month_label(month)}** dan bulan-bulan berikutnya "
            "(sampai diubah lagi). Bulan sebelumnya tidak berubah. Pilih bulan lain lewat filter Periode "
            "\"Per bulan\" untuk mengubah bulan tersebut.", icon="🗓️")
    part_keys = list(core.PARTS.get(key, []))
    weight = target = 0
    unit0 = core.PRODUCT_UNITS.get(key, "jumlah")
    rows = []
    if part_keys:
        st.markdown("**Bagian produk** · klik satu baris untuk membuka rinciannya; urutan diubah dengan ▲ ▼")
        existing = [{"key": pk, "name": core.name_at(pk, month), "target": core.num(tg_m.get(pk)),
                     "weight": core.weight_for(pk, month), "unit": core.PRODUCT_UNITS.get(pk, unit0),
                     "dir": core.direction_of(pk)}
                    for pk in part_keys]
        rows = part_editor(f"epn_{key}", existing, month, unit0, tg_m.get(key), core.weight_for(key, month))
        st.caption("Tambahkan sebanyak yang diperlukan, lalu tekan Simpan sekali. Mengganti satuan bagian mengubah cara "
                   "hitung & tampilannya (data lama tetap tersimpan); isi ulang targetnya. Untuk satuan Persen, "
                   "realisasi = input terbaru pada periode, bukan dijumlah. Menghapus bagian menyembunyikan datanya "
                   "dari hitungan. Menghapus semua bagian mengembalikan kartu ke satu blok.")
    else:
        c1, c2 = st.columns(2)
        weight = c1.number_input("Bobot poin", min_value=0.0, step=0.5, format="%g",
                                 value=float(core.weight_for(key, month)), key=f"ep_w_{key}_{month}")
        target = amount_input(c2, "Target cabang" + core.unit_suffix(key), default_target(unit0, tg_m.get(key)),
                              f"ep_t_{key}_{month}")
        card_dir = direction_select(st, f"ep_dir_{key}", core.direction_of(key))
        st.caption(f"Satuan: {core.UNIT_LABELS[unit0]} (satuan kartu tidak dapat diubah; bagian boleh punya satuan sendiri). "
                   "Bobot = poin karyawan per 1 satuan (isi 0 bila tidak menambah poin); mengubah bobot menghitung "
                   "ulang poin seluruh data lama.")
        st.markdown("**Bagian produk (opsional)**")
        st.caption("Pecah kartu ini menjadi beberapa blok (mis. Ureg dan Usak), masing-masing dengan satuan, target dan "
                   "bobot sendiri. Tambahkan sebanyak yang diperlukan, lalu tekan Simpan sekali.")
        rows = part_editor(f"epn_{key}", [], month, unit0, target, weight)
    b1, b2 = st.columns(2)
    if b1.button("Simpan", type="primary", key=f"ep_ok_{key}"):
        nm = " ".join((name or "").split())
        own = [key, *part_keys]
        taken = {core.label_at(k, month).casefold() for k in PRODUCT_LABELS if k not in own}
        errs = []
        old_parts = {p["key"]: p for p in state["productParts"].get(key, [])}
        final = []
        for r in rows:
            if r["delete"]:
                continue
            if not r["name"]:
                errs.append("Nama bagian belum diisi (isi namanya, centang Hapus, atau buang barisnya).")
                continue
            w = r["weight"]
            if r["key"]:
                old = old_parts[r["key"]]
                same_unit = r["unit"] == core.PRODUCT_UNITS.get(r["key"], unit0)
                final.append({"key": r["key"], "name": old["name"], "weight": old.get("weight"),
                              "unit": old.get("unit") if same_unit else r["unit"],
                              "_n": r["name"], "_t": r["target"], "_w": w, "_old": True, "_d": r["dir"]})
            else:
                p = new_part(r["name"], int(w) if w % 1 == 0 else round(w, 2), r["unit"])
                p["_t"] = r["target"]
                p["_d"] = r["dir"]
                final.append(p)
        pm = prev_month(month)
        eff_names = [p.get("_n", p["name"]) for p in final]  # nama bagian yang berlaku pada bulan ini
        names_cf = [n.casefold() for n in eff_names]
        clash = parts_label_clash(nm, eff_names, own_keys=own, month=month)
        if not nm:
            st.warning("Nama produk wajib diisi.")
        elif nm.casefold() in taken:
            st.warning(f"Nama “{nm}” sudah dipakai produk lain.")
        elif errs:
            st.warning(errs[0])
        elif len(set(names_cf)) != len(names_cf):
            st.warning("Nama bagian tidak boleh kembar dalam satu produk.")
        elif clash:
            st.warning(f"Bagian “{clash}” bentrok dengan nama produk lain.")
        else:
            pm = prev_month(month)
            for p in final:
                t_new = p.pop("_t")
                w_new = p.pop("_w", None)
                n_new = p.pop("_n", None)
                d_new = p.pop("_d", "up")
                dmap = state.setdefault("productDirection", {})
                if d_new == "down":  # arah bagian disimpan eksplisit (nama bisa berubah)
                    dmap[p["key"]] = "down"
                elif dmap.get(p["key"]) == "down" or core.direction_auto(p["key"]) == "down":
                    dmap[p["key"]] = "up"
                else:
                    dmap.pop(p["key"], None)
                if p.pop("_old", False):  # bagian lama: nama, target & bobot berlaku mulai bulan ini
                    set_name_history(state, month, p["key"], n_new, core.name_at(p["key"], pm))
                    set_history(state, "targetHistory", month, p["key"], t_new, core.targets_at(state, pm).get(p["key"]))
                    set_history(state, "weightHistory", month, p["key"], w_new, core.weight_for(p["key"], pm))
                else:  # bagian baru: nilai dasar
                    state["productTargets"][p["key"]] = t_new
            if final:
                state["productParts"][key] = final
            else:
                state["productParts"].pop(key, None)
            set_name_history(state, month, key, nm, core.name_at(key, pm))  # nama kartu berlaku mulai bulan ini
            if cat_sel is not None:
                if cat_sel:
                    state.setdefault("productCategory", {})[key] = cat_sel
                else:
                    state.get("productCategory", {}).pop(key, None)
            if not part_keys:  # bobot & target kartu hanya diatur di sini bila belum punya bagian
                save_direction(state, key, card_dir, core.direction_auto(key))
                set_history(state, "weightHistory", month, key, weight, core.weight_for(key, pm))
                set_history(state, "targetHistory", month, key, _clean_target(target), core.targets_at(state, pm).get(key))
            commit(state)
            clear_part_rows(f"epn_{key}")
            flash(f"✅ Produk {nm} diperbarui.")
            st.rerun()
    if b2.button("Batal", key=f"ep_no_{key}"):
        clear_part_rows(f"epn_{key}")
        st.rerun()


def cb_ct_move(cid: str, delta: int) -> None:
    rows = st.session_state["ct_rows"]
    i = rows.index(cid)
    j = i + delta
    if 0 <= j < len(rows):
        rows[i], rows[j] = rows[j], rows[i]


def cb_ct_del(cid: str) -> None:
    st.session_state["ct_rows"].remove(cid)


def cb_ct_add() -> None:
    ss = st.session_state
    cid = "ct_" + core.uid()[3:11]
    ss["ct_rows"].append(cid)
    ss[f"ct_n_{cid}"] = ""
    ss[f"ct_p_{cid}"] = []


def cb_ct_sample() -> None:
    """Isi contoh: Kredit Consumer (kosong) dan DPK (berisi Deposito bila ada)."""
    ss = st.session_state
    for nm in ("Kredit Consumer", "DPK"):
        cb_ct_add()
        cid = ss["ct_rows"][-1]
        ss[f"ct_n_{cid}"] = nm
        if nm == "DPK" and "deposito" in core.CARD_KEYS:
            ss[f"ct_p_{cid}"] = ["deposito"]


def open_categories_dialog(state: dict) -> None:
    ss = st.session_state
    for k_ in [k_ for k_ in ss if str(k_).startswith(("ct_n_", "ct_p_"))]:
        ss.pop(k_, None)
    ss["ct_rows"] = []
    for ct in state.get("categories", []):
        ss["ct_rows"].append(ct["id"])
        ss[f"ct_n_{ct['id']}"] = ct["name"]
        ss[f"ct_p_{ct['id']}"] = [k for k in core.CARD_KEYS if state.get("productCategory", {}).get(k) == ct["id"]]
    categories_dialog()


@st.dialog("Kelola Kategori Produk", width="large")
def categories_dialog() -> None:
    ss = st.session_state
    state = load_state()
    rows = ss.get("ct_rows", [])
    labels = {k: core.label_at(k, view_month) for k in core.CARD_KEYS}
    st.caption("Kelompokkan kartu produk supaya lebih mudah dibaca, misalnya **Kredit Consumer** dan **DPK**. "
               "Satu produk hanya bisa ada di satu kategori. Produk yang belum dipilih masuk ke “Tanpa Kategori”. "
               "Untuk memindahkan produk, hapus dulu dari kategori lama.")
    if not rows:
        st.info("Belum ada kategori. Tambahkan kategori pertama, atau pakai contoh lalu ubah namanya sesuai kebutuhan.")
        st.button("✨ Pakai contoh: Kredit Consumer & DPK", key="ct_sample", on_click=cb_ct_sample)
    for i, cid in enumerate(rows):
        with st.container(border=True):
            r = st.columns([6, 1, 1, 1], vertical_alignment="bottom")
            r[0].text_input("Nama kategori", key=f"ct_n_{cid}", placeholder="Contoh: Kredit Consumer")
            r[1].button("▲", key=f"ct_up_{cid}", disabled=i == 0, on_click=cb_ct_move, args=(cid, -1), help="Naikkan")
            r[2].button("▼", key=f"ct_dn_{cid}", disabled=i == len(rows) - 1, on_click=cb_ct_move, args=(cid, 1), help="Turunkan")
            r[3].button("🗑️", key=f"ct_del_{cid}", on_click=cb_ct_del, args=(cid,), help="Hapus kategori (produknya tidak ikut terhapus)")
            own = list(ss.get(f"ct_p_{cid}", []))
            taken = {k for o in rows if o != cid for k in ss.get(f"ct_p_{o}", [])}
            opts = [k for k in core.CARD_KEYS if k in own or k not in taken]
            ss[f"ct_p_{cid}"] = [k for k in own if k in opts]
            st.multiselect("Produk dalam kategori", opts, key=f"ct_p_{cid}", format_func=labels.get,
                           placeholder="Pilih produk…")
    st.button("＋ Tambah kategori", key="ct_add", on_click=cb_ct_add)
    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("Simpan", type="primary", key="ct_save"):
        cats, mapping, seen = [], {}, set()
        for cid in rows:
            nm = " ".join((ss.get(f"ct_n_{cid}") or "").split())
            if not nm:
                st.warning("Nama kategori tidak boleh kosong (hapus barisnya bila tidak dipakai).")
                return
            if nm.casefold() in seen:
                st.warning(f"Nama kategori “{nm}” kembar. Gunakan nama yang berbeda.")
                return
            seen.add(nm.casefold())
            cats.append({"id": cid, "name": nm})
            for k in ss.get(f"ct_p_{cid}", []):
                if k in core.CARD_KEYS:
                    mapping[k] = cid
        state["categories"], state["productCategory"] = cats, mapping
        commit(state)
        for k_ in [k_ for k_ in ss if str(k_).startswith(("ct_n_", "ct_p_"))]:
            ss.pop(k_, None)
        ss.pop("ct_rows", None)
        flash(f"✅ Kategori disimpan ({len(cats)} kategori)." if cats else "✅ Semua kategori dihapus.")
        st.rerun()
    if b2.button("Batal", key="ct_cancel"):
        ss.pop("ct_rows", None)
        st.rerun()


def cb_goto_month(preset_name: str, month: str | None = None) -> None:
    """Tombol ◀ ▶ / Bulan ini: ubah filter Periode. Dijalankan sebelum halaman digambar ulang."""
    ss = st.session_state
    ss["p_preset"] = preset_name
    if month:
        ss["p_month"] = month


def cb_bt_copy(month: str) -> None:
    """Tombol 'Salin dari bulan lalu': isi ulang tabel dengan nilai bulan sebelumnya."""
    ss = st.session_state
    ss["bt_copy"] = month
    ss["bt_ver"] = ss.get("bt_ver", 0) + 1


def _editor_width_kw() -> dict:
    try:
        stretch = "stretch" in str(inspect.signature(st.data_editor))
    except (TypeError, ValueError):
        stretch = False
    return {"width": "stretch"} if stretch else {"use_container_width": True}


@st.dialog("Atur Target Bulanan", width="large")
def bulk_target_dialog(month_opts: list) -> None:
    import pandas as pd

    ss = st.session_state
    state = load_state()
    month = st.selectbox("Bulan yang diatur", month_opts, key="bt_month", format_func=month_label)
    pm = prev_month(month)
    st.caption(f"Ubah beberapa baris sekaligus, lalu tekan **Simpan** satu kali. Perubahan berlaku mulai "
               f"**{month_label(month)}** dan bulan-bulan berikutnya (sampai diubah lagi). Bulan sebelumnya tidak berubah.")
    src = pm if ss.get("bt_copy") == month else month  # sumber nilai awal tabel
    tg_src = core.targets_at(state, src)
    keys = list(core.INPUT_KEYS)
    df = pd.DataFrame({
        "Nama": [core.product_label(k, month) for k in keys],
        "Target": [float(_clean_target(tg_src.get(k))) for k in keys],
        "Bobot": [float(core.weight_for(k, src)) for k in keys],
    })
    if src == pm:
        st.info(f"Tabel diisi dari {month_label(pm)}. Belum tersimpan sampai Anda menekan Simpan.", icon="📋")
    edited = st.data_editor(
        df, hide_index=True, key=f"bt_ed_{month}_{ss.get('bt_ver', 0)}", disabled=["Nama"],
        column_config={
            "Nama": st.column_config.TextColumn("Nama"),
            "Target": st.column_config.NumberColumn("Target", min_value=0.001, step=0.001, format="localized",
                                                   required=True, help="Boleh desimal, mis. 1,5"),
            "Bobot": st.column_config.NumberColumn("Bobot", min_value=0.0, step=0.5, format="%g", required=True),
        }, **_editor_width_kw())
    st.caption("Target = target cabang untuk satu bulan. Bobot = poin karyawan per 1 satuan (isi 0 bila tidak menambah poin). "
               "Satuan: (Rp) = Rupiah, (%) = Persen (isi target mis. 100); tanpa tanda = Jumlah. Produk yang punya bagian (misalnya Kopra) tampil per bagian.")
    b1, b2, b3 = st.columns([1.5, 1, 1])
    b1.button(f"📋 Salin dari {month_label(pm)}", key="bt_copy_btn", on_click=cb_bt_copy, args=(month,))
    if b2.button("Simpan", type="primary", key="bt_save"):
        new = {}
        for k, (_, row) in zip(keys, edited.iterrows()):
            t, w = row["Target"], row["Bobot"]
            if pd.isna(t) or pd.isna(w) or float(t) <= 0 or float(w) < 0:
                st.warning("Target harus lebih dari 0 dan Bobot minimal 0. Pastikan tidak ada kolom yang kosong.")
                return
            new[k] = (_clean_target(t), float(w))
        eff_t, changed = core.targets_at(state, month), 0
        for k, (t, w) in new.items():
            if abs(t - core.num(eff_t.get(k))) > 1e-9 or abs(w - core.weight_for(k, month)) > 1e-9:
                changed += 1
        for k, (t, w) in new.items():
            set_history(state, "targetHistory", month, k, t, core.targets_at(state, pm).get(k))
            set_history(state, "weightHistory", month, k, w, core.weight_for(k, pm))
        if changed == 0:
            st.info("Tidak ada yang berubah.")
            return
        commit(state)
        for kk in ("bt_copy", "bt_ver"):
            ss.pop(kk, None)
        flash(f"✅ Target {month_label(month)} disimpan ({changed} baris berubah).")
        st.rerun()
    if b3.button("Batal", key="bt_cancel"):
        for kk in ("bt_copy", "bt_ver"):
            ss.pop(kk, None)
        st.rerun()


def cb_restore_product(key: str) -> None:
    state = load_state()
    state["removedProducts"] = [k for k in state["removedProducts"] if k != key]
    commit(state)
    flash(f"↩️ Produk {core._BASE_LABELS.get(key, key)} dipulihkan.")


def render_add_panel(state: dict) -> None:
    """Panel tambah produk (inline, diproses di skrip utama agar simpan & tampil kartu pasti berjalan)."""
    with st.container(border=True):
        st.markdown("**➕ Tambah Produk Baru**")
        st.caption("Produk baru langsung muncul di Input Harian, kartu target, leaderboard, dan laporan. "
                   "Pilih satuan Jumlah, Rupiah (mis. Fee Based Income), atau Persen (realisasi = input terbaru). "
                   "Bobot poin = poin karyawan per 1 satuan; isi 0 bila tidak menambah poin.")
        a1, a2 = st.columns([2, 1])
        p_name = a1.text_input("Nama produk", placeholder="Contoh: Fee Based Income (FBI)", key="ap_name")
        p_unit = a2.selectbox("Satuan", core.UNIT_KEYS, format_func=core.UNIT_LABELS.get, key="ap_unit")
        p_cat = ""
        if state.get("categories"):
            ids = [""] + [ct["id"] for ct in state["categories"]]
            cname = {"": "Tanpa kategori", **{ct["id"]: ct["name"] for ct in state["categories"]}}
            p_cat = st.selectbox("Kategori (opsional)", ids, format_func=cname.get, key="ap_cat")
        b1, b2 = st.columns(2)
        amount_input(b1, "Target cabang", 0, "ap_target", min_value=0, placeholder="Contoh: 500.000.000")
        p_target = st.session_state.get("ap_target", "")
        p_weight = b2.number_input("Bobot poin", min_value=0.0, step=0.5, value=0.0, format="%g", key="ap_weight")
        p_dir = direction_select(st, "ap_dir", "up")
        st.markdown("**Bagian produk (opsional)**")
        st.caption("Pecah kartu menjadi beberapa blok (mis. Ureg dan Usak), masing-masing dengan satuan, target dan bobot "
                   "sendiri. Klik ＋ Tambah bagian sebanyak yang diperlukan, lalu tekan Tambah Produk sekali. "
                   "Bila ada bagian, target dan bobot di atas hanya menjadi nilai awal tiap bagian.")
        tgt = core.parse_amount(p_target)
        rows = part_editor("apn", [], view_month, p_unit, tgt or 1, p_weight)
        c1, c2, _ = st.columns([1.2, 1, 3])
        ok = c1.button("Tambah Produk", type="primary", key="ap_ok")
        cancel = c2.button("Batal", key="ap_cancel")
        if cancel:
            clear_part_rows("apn")
            for k_ in ("ap_name", "ap_unit", "ap_target", "ap_weight", "ap_cat", "ap_dir"):
                st.session_state.pop(k_, None)
            st.session_state["show_add"] = False
            st.rerun()
        if ok:
            name = " ".join((p_name or "").split())
            part_names = [r["name"] for r in rows]
            if not name:
                st.warning("Nama produk wajib diisi.")
            elif name.casefold() in {core.label_at(k_, view_month).casefold() for k_ in PRODUCT_LABELS}:
                st.warning(f"Produk “{name}” sudah ada.")
            elif not rows and tgt <= 0:
                st.warning("Target cabang harus lebih dari 0 (contoh: 74 atau 500.000.000).")
            elif any(not n for n in part_names):
                st.warning("Nama bagian belum diisi (isi namanya atau buang barisnya dengan tombol 🗑️).")
            elif len({n.casefold() for n in part_names}) != len(part_names):
                st.warning("Nama bagian tidak boleh kembar dalam satu produk.")
            elif parts_label_clash(name, part_names, month=view_month):
                st.warning(f"Bagian “{parts_label_clash(name, part_names, month=view_month)}” bentrok dengan nama produk lain.")
            else:
                key = "cp_" + core.uid()[3:11]
                pw_ = int(p_weight) if p_weight % 1 == 0 else round(p_weight, 2)
                if rows:
                    plist = []
                    for r_ in rows:
                        w_ = r_["weight"]
                        p = new_part(r_["name"], int(w_) if w_ % 1 == 0 else round(w_, 2), r_["unit"])
                        plist.append(p)
                        state["productTargets"][p["key"]] = r_["target"]
                        if r_["dir"] == "down":
                            state.setdefault("productDirection", {})[p["key"]] = "down"
                    state["productParts"][key] = plist
                state["customProducts"].append({"key": key, "name": name,
                                                "unit": p_unit, "weight": pw_})
                state["productTargets"][key] = tgt if tgt > 0 else 1
                state["productOrder"] = [k for k in state.get("productOrder", []) if k != key] + [key]
                if p_cat:
                    state.setdefault("productCategory", {})[key] = p_cat
                if p_dir == "down":
                    state.setdefault("productDirection", {})[key] = "down"
                try:
                    commit(state)
                    saved = load_state()  # baca ulang untuk memastikan benar-benar tersimpan
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Gagal menyimpan produk: {exc}")
                    return
                if not any(c["key"] == key for c in saved["customProducts"]):
                    st.error("Produk terkirim tetapi tidak terbaca kembali dari penyimpanan. "
                             "Cek kotak “🔧 Cek koneksi penyimpanan” di bagian bawah halaman.")
                    return
                clear_part_rows("apn")
                for k_ in ("ap_name", "ap_unit", "ap_target", "ap_weight", "ap_cat", "ap_dir"):
                    st.session_state.pop(k_, None)
                st.session_state["show_add"] = False
                flash(f"✅ Produk {name} ditambahkan.")
                st.rerun()

        if state["removedProducts"]:
            st.divider()
            st.markdown("**Produk bawaan yang dihapus** (bisa dipulihkan)")
            for rk in state["removedProducts"]:
                r1, r2 = st.columns([3, 1])
                r1.write(core._BASE_LABELS[rk])
                if r2.button("↩️ Pulihkan", key=f"restore_{rk}"):
                    cb_restore_product(rk)
                    st.rerun()


def cb_focus_employee() -> None:
    st.session_state["d_emp"] = st.session_state.get("e_pick")
    flash("🔎 Filter Karyawan di tab Detail Input sudah diarahkan ke karyawan ini.")


def cb_import() -> None:
    f = st.session_state.get("import_file")
    if f is None:
        flash("⚠️ Pilih file JSON terlebih dahulu.")
        return
    try:
        data = json.loads(f.getvalue().decode("utf-8"))
        if isinstance(data.get("raceDashboard"), dict):
            data = data["raceDashboard"]  # ekspor Firebase penuh dari dashboard lama
        new = core.normalize_state(data)
    except Exception as exc:  # noqa: BLE001
        flash(f"⚠️ File tidak valid: {exc}")
        return
    commit(new)
    _init_form(new)
    flash(f"✅ Data diimpor: {len(new['employees'])} karyawan, {len(new['records'])} input.")


@st.dialog("Edit Input Harian", width="large")
def edit_dialog(rid: str) -> None:
    state = load_state()
    rec = next((r for r in state["records"] if r["id"] == rid), None)
    if not rec:
        st.warning("Data tidak ditemukan.")
        return
    names = [""] + [e["name"] for e in state["employees"]]
    if rec["employeeName"] not in names:
        names.append(rec["employeeName"])
    c1, c2, c3 = st.columns([1, 1.6, 1])
    d = c1.date_input("Tanggal", value=date.fromisoformat(rec["date"]), format="DD/MM/YYYY", key=f"ed_d_{rid}")
    name = c2.selectbox("Karyawan", names, index=names.index(rec["employeeName"]), key=f"ed_n_{rid}",
                        format_func=emp_label)
    group = c3.selectbox("Group Target", GROUPS,
                         index=GROUPS.index(rec["group"]) if rec.get("group") in GROUPS else 0,
                         format_func=lambda g: f"{g} · Target {TARGETS[g]}", key=f"ed_g_{rid}")
    vals = {}
    cols = st.columns(5)
    edit_keys = core.display_keys([rec])
    for i, k in enumerate(edit_keys):
        vals[k] = product_input(cols[i % 5], k, input_label(k, core.month_of(rec.get("date"))),
                                value=qty(k, rec.get(k)), key=f"ed_{k}_{rid}")
    remarks = st.text_input("Remark / Status", value=rec.get("remarks", ""), key=f"ed_r_{rid}")
    new_rec = {"id": rid, "date": d.isoformat(), "employeeName": name, "group": group,
               "remarks": remarks.strip(), **{k: qty(k, vals.get(k, 0)) for k in PRODUCT_KEYS}}
    p = core.point_of(new_rec)
    md(f'<div class="preview">{fmt_num(p)} base point · {fmt_pct(core.achievement_rate(p, group))}</div>')
    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("Simpan Perubahan", type="primary", key=f"ed_save_{rid}"):
        state["records"] = [new_rec if r["id"] == rid else r for r in state["records"]]
        commit(state)
        flash("✅ Input berhasil diperbarui.")
        st.rerun()
    if b2.button("Batal", key=f"ed_cancel_{rid}"):
        st.rerun()


@st.dialog("Hapus Input Harian")
def delete_record_dialog(rid: str) -> None:
    state = load_state()
    rec = next((r for r in state["records"] if r["id"] == rid), None)
    if not rec:
        st.warning("Data tidak ditemukan.")
        return
    st.write(f"Hapus input **{emp_label(rec['employeeName'])}** tanggal **{rec['date']}** "
             f"({fmt_num(core.point_of(rec))} poin)? Tindakan ini tidak dapat dibatalkan.")
    b1, b2 = st.columns(2)
    if b1.button("Ya, hapus", type="primary", key=f"del_ok_{rid}"):
        state["records"] = [r for r in state["records"] if r["id"] != rid]
        commit(state)
        flash("🗑️ Input berhasil dihapus.")
        st.rerun()
    if b2.button("Batal", key=f"del_no_{rid}"):
        st.rerun()


@st.dialog("Hapus Employee")
def delete_employee_dialog(name: str) -> None:
    state = load_state()
    n_rec = sum(1 for r in state["records"] if r["employeeName"] == name)
    st.write(f"Hapus **{name}** beserta **{n_rec} input harian** miliknya? "
             "Nama juga akan hilang dari rekap dan leaderboard. Tindakan ini tidak dapat dibatalkan.")
    b1, b2 = st.columns(2)
    if b1.button("Ya, hapus permanen", type="primary", key="demp_ok"):
        state["employees"] = [e for e in state["employees"] if e["name"] != name]
        state["records"] = [r for r in state["records"] if r["employeeName"] != name]
        commit(state)
        _init_form(state)
        flash(f"🗑️ {name} dan {n_rec} input hariannya dihapus.")
        st.rerun()
    if b2.button("Batal", key="demp_no"):
        st.rerun()


# ----------------------------------------------------------------------------
# Muat data
# ----------------------------------------------------------------------------
try:
    state = load_state()
    store_error = None
except Exception as exc:  # noqa: BLE001
    state = core.normalize_state({})
    store_error = str(exc)

employees, all_records = state["employees"], state["records"]
emp_by_id = {e["id"]: e for e in employees}
emp_names = [e["name"] for e in employees]

ss = st.session_state
if "f_date" not in ss:
    _init_form(state)
if ss.get("f_emp") is not None and ss.get("f_emp") not in emp_by_id:
    ss["f_emp"] = None  # karyawan yang dipilih sudah dihapus -> kosongkan
if ss.get("f_group") not in GROUPS:
    ss["f_group"] = GROUPS[0]

if "_flash" in ss:
    st.toast(ss.pop("_flash"))
if store_error:
    st.error(f"Penyimpanan data belum terhubung: {store_error}")

# ----------------------------------------------------------------------------
# Header + filter periode global
# ----------------------------------------------------------------------------
dot = "pulse off" if store_error else "pulse"
live = "Menunggu penyimpanan" if (store_error or store is None) else store.label
md(f"""
<div class="topbar">
  <img src="data:image/png;base64,{logo_b64()}" alt="{APP_NAME} – {APP_TAGLINE}">
  <div class="last-update" title="{esc(live)}"><span class="{dot}"></span>
    <span>{esc(core.fmt_last_update(state.get("lastUpdate")))}</span></div>
</div>""")

can_edit = is_unlocked()

fp1, fp2, fp3, fp4 = st.columns([1.3, 1, 1, 1.3], vertical_alignment="bottom")
preset = fp1.selectbox("Periode data", core.PERIOD_PRESETS, key="p_preset",
                       help="Berlaku untuk KPI, ringkasan, leaderboard, rekap, dan detail input. "
                            "Target dan bobot mengikuti bulan yang dipilih.")
today = core.today_local()
cur_month = core.month_of(today.isoformat())
data_months = sorted({core.month_of(r.get("date")) for r in all_records if r.get("date")})
c_start = c_end = None
sel_month = sel_year = None
first_m = min([*data_months, core.month_of((today - timedelta(days=330)).isoformat())])
nxt_m = core.month_of((core.month_range(cur_month)[1] + timedelta(days=1)).isoformat())
m_opts = core.months_between(date.fromisoformat(first_m + "-01"), date.fromisoformat(nxt_m + "-01"))[::-1]  # terbaru -> terlama
if preset == "Kustom":
    c_start = fp2.date_input("Dari", value=today.replace(day=1), key="p_start", format="DD/MM/YYYY")
    c_end = fp3.date_input("Sampai", value=today, key="p_end", format="DD/MM/YYYY")
elif preset == "Per bulan":
    sel_month = fp2.selectbox("Bulan", m_opts, index=m_opts.index(cur_month), format_func=month_label, key="p_month")
    c_start, c_end = core.month_range(sel_month)
elif preset == "Per tahun":
    y_opts = sorted({today.year, today.year + 1, *[int(m[:4]) for m in data_months]}, reverse=True)
    sel_year = fp2.selectbox("Tahun", y_opts, index=y_opts.index(today.year), key="p_year")
    c_start, c_end = date(sel_year, 1, 1), date(sel_year, 12, 31)
with fp4:
    if LOCK_ON:
        c_dark, c_lock = st.columns([1, 1.5], vertical_alignment="center")
    else:
        c_dark, c_lock = st.container(), None
    c_dark.toggle("🌙 Gelap", key="dark", on_change=cb_theme, help="Mode gelap")
    if c_lock is not None:
        with c_lock:
            if can_edit:
                left_min = max(1, int((UNLOCK_SECONDS - (time.time() - ss["_unlocked_at"])) // 60))
                st.button("🔓 Mode edit", key="lock_btn", on_click=cb_lock,
                          help=f"Mode edit aktif, terkunci otomatis dalam ±{left_min} menit. Klik untuk mengunci sekarang.")
            else:
                try:
                    pop = st.popover("🔒 Terkunci", help="Mode lihat saja. Klik untuk memasukkan PIN dan mengedit.")
                except TypeError:  # Streamlit lama tanpa help pada popover
                    pop = st.popover("🔒 Terkunci")
                with pop:
                    st.caption("Masukkan PIN untuk menambah atau mengubah data.")
                    with st.form("pin_form", clear_on_submit=True, border=False):
                        st.text_input("PIN", type="password", key="_pin_in", label_visibility="collapsed",
                                      placeholder="PIN")
                        st.form_submit_button("Buka kunci", type="primary", on_click=cb_unlock)
p_start, p_end = core.period_range(preset, today, (c_start, c_end))
if p_start and p_end and p_start > p_end:
    st.warning("Tanggal 'Dari' tidak boleh melewati 'Sampai'. Filter periode diabaikan.")
    p_start = p_end = None
records = core.filter_records(all_records, iso(p_start), iso(p_end))
if preset == "Per bulan":
    period_label = month_label(sel_month)
elif preset == "Per tahun":
    period_label = f"Tahun {sel_year}"
else:
    period_label = ("Semua waktu" if not p_start else
                    f"{p_start.strftime('%d/%m/%Y')} – {p_end.strftime('%d/%m/%Y')}")

# Bulan yang tercakup periode -> target (jumlah target tiap bulan) & bobot (mengikuti bulan)
if preset in ("Hari ini", "7 hari terakhir") and p_end:
    months = [core.month_of(p_end.isoformat())]  # periode pendek: dibandingkan dengan target satu bulan
else:
    months = core.months_in_period(p_start, p_end, all_records, today)
n_months = len(months)
view_month = months[0] if n_months == 1 else cur_month  # bulan acuan: label bobot & berlakunya perubahan target
targets = core.period_targets(state, months)
target_note = (f"Target {month_label(months[0])}" if n_months == 1
               else f"Target = jumlah target {n_months} bulan ({month_label(months[0])} – {month_label(months[-1])})")

# KPI
k = core.kpis(employees, records, n_months)
active_n = sum(1 for r in core.aggregate_by_employee(employees, records, False, n_months))
md(f"""
<div class="kpis">
  <div class="kpi"><div class="l">Total Input</div><div class="v">{k['records']}</div>
    <div class="h">Periode: {esc(period_label)}</div><div class="acc"></div></div>
  <div class="kpi"><div class="l">Base Point</div><div class="v">{fmt_num(k['points'])}</div>
    <div class="h">Akumulasi poin produk</div><div class="acc"></div></div>
  <div class="kpi"><div class="l">Rata-rata Achievement</div><div class="v">{fmt_pct(k['avg'])}</div>
    <div class="h">Dari {active_n} karyawan aktif</div><div class="acc"></div></div>
  <div class="kpi"><div class="l">High Achievers</div><div class="v">{k['high']}</div>
    <div class="h">Achievement ≥ 100%</div><div class="acc"></div></div>
  <div class="kpi"><div class="l">Top Performer</div><div class="v" style="font-size:20px;padding-top:4px">{esc(k['top'])}</div>
    <div class="h">Berdasarkan achievement rate</div><div class="acc"></div></div>
</div>""")

tab_sum, tab_in, tab_lb, tab_emp, tab_det, tab_exp = st.tabs(
    ["📊 Ringkasan", "✍️ Input Harian", "🏆 Leaderboard", "👥 Karyawan", "🗂️ Detail Input", "⬇️ Export & Backup"])

# ----------------------------------------------------------------------------
# Tab Ringkasan
# ----------------------------------------------------------------------------
with tab_sum:
    nav_month = months[0] if n_months == 1 else None  # ◀ ▶ hanya bila periode = satu bulan
    nav_i = m_opts.index(nav_month) if nav_month in m_opts else None
    nav_newer = m_opts[nav_i - 1] if nav_i is not None and nav_i > 0 else None
    nav_older = m_opts[nav_i + 1] if nav_i is not None and nav_i < len(m_opts) - 1 else None
    if n_months == 1 and preset in ("Bulan ini", "Per bulan", "Bulan lalu"):
        nav_title, nav_sub = month_label(months[0]), ("Bulan berjalan" if months[0] == cur_month else "")
    else:
        nav_title, nav_sub = period_label, ""
    nv1, nv2, nv3, nv4 = st.columns([1, 6, 1, 3], vertical_alignment="center")
    nv1.button("◀", key="nav_prev", help="Bulan sebelumnya", disabled=nav_older is None,
               on_click=cb_goto_month, args=("Per bulan", nav_older))
    with nv2:
        md(f'<div class="mnav-title"><span class="mnav-mark"></span>{esc(nav_title)}</div>'
           + (f'<div class="mnav-sub">{esc(nav_sub)}</div>' if nav_sub else ""))
    nv3.button("▶", key="nav_next", help="Bulan berikutnya", disabled=nav_newer is None,
               on_click=cb_goto_month, args=("Per bulan", nav_newer))
    nv4.button("Bulan ini", key="nav_now", help="Kembali ke bulan berjalan",
               disabled=(preset in ("Bulan ini", "Per bulan") and n_months == 1 and months[0] == cur_month),
               on_click=cb_goto_month, args=("Bulan ini",))
    render_inactive_reminder()
    section("Capaian per Group", "Rata-rata achievement karyawan aktif di tiap group")
    cards = ""
    for g in core.group_summary(employees, records, n_months):
        cards += f"""
        <div class="gcard">
          <div class="top"><span class="gp">{g['group']}</span><span class="small">Target {fmt_num(g['target'])} poin/orang{' · ' + str(n_months) + ' bln' if n_months > 1 else ''}</span></div>
          <div class="big">{fmt_pct(g['avg'])}</div>
          <div class="sub">{g['active']} dari {g['members']} karyawan aktif · {g['achieved']} mencapai target<br>
            Total {fmt_num(g['points'])} poin</div>
          {bar(g['avg'])}
        </div>"""
    md(f'<div class="cards4">{cards}</div>')

    hd1, hd_cat, hd_bt, hd2 = st.columns([7, 2.2, 3, 1], vertical_alignment="center")
    with hd1:
        section("Target & Realisasi Produk", f"Angka kartu = realisasi / target cabang dari seluruh input pada periode terpilih · {target_note}")
    if can_edit and hd_cat.button("🗂️ Kategori", key="cat_btn", help="Kelompokkan kartu produk (mis. Kredit Consumer, DPK)"):
        open_categories_dialog(state)
    if can_edit and hd_bt.button("🗓️ Atur Target Bulanan", key="bulk_target_btn", help="Ubah target dan bobot semua produk sekaligus"):
        ss["bt_month"] = view_month if view_month in m_opts else m_opts[0]
        ss.pop("bt_copy", None)
        ss["bt_ver"] = ss.get("bt_ver", 0) + 1
        bulk_target_dialog(m_opts)
    if can_edit and hd2.button("＋", key="add_product_btn", type="primary", help="Tambah produk baru (nama, bobot, target)"):
        ss["show_add"] = not ss.get("show_add", False)
        if not ss["show_add"]:
            clear_part_rows("apn")
    if ss.get("show_add") and can_edit:
        render_add_panel(state)
    totals = core.product_realization(records)

    def _status_lbl(pk: str, rate: float) -> str:
        """Satu pil status (menggantikan pil % + pil status yang dulu berulang)."""
        txt = core.status_text_for(pk, rate)
        return txt if core.lower_is_better(pk) else f"{fmt_pct(rate)} · {txt}"

    def _target_txt(pk: str, target: float) -> str:
        return core.fmt_value(pk, target) + (" maks" if core.lower_is_better(pk) else "")

    def _weight_chip(pk: str) -> str:
        w = core.weight_for(pk, view_month)
        return f'<span class="chip" style="margin-left:auto">Bobot {fmt_num(w)}</span>' if w else ""

    def block_html(pk: str) -> tuple:
        """Kartu tanpa bagian (ringkas): (pil status untuk pojok kanan atas, isi kartu). Isi = angka + keterangan
        sebaris + bar. Bobot dipindah ke keterangan (hanya bila > 0)."""
        target, real = core.num(targets.get(pk)), totals[pk]
        rate = core.achievement_for(pk, real, target)
        hint = ("Nilai terbaru · " if core.is_percent(pk) else "") + core.gap_text(pk, real, target)
        empty = core.no_data(pk, real)
        pill = ('<span class="status none">Belum diisi</span>' if empty else status_pill(rate, _status_lbl(pk, rate)))
        w = core.weight_for(pk, view_month)
        if w:
            hint += f" · bobot {fmt_num(w)}"
        return pill, (f"""<div class="sub">
          <div class="main">{esc(core.fmt_value(pk, real)) if not empty else "–"} <span>/ {esc(_target_txt(pk, target))}</span>
            <em class="hint">{esc(hint)}</em></div>
          {bar(0 if empty else rate)}</div>""")

    def part_row(pk: str) -> str:
        """Satu bagian = satu baris ringkas; klik baris untuk melihat rinciannya."""
        target, real = core.num(targets.get(pk)), totals[pk]
        rate = core.achievement_for(pk, real, target)
        empty = core.no_data(pk, real)
        cls = "none" if empty else core.status_class(rate)
        pill_txt = ("Belum diisi" if empty else
                    core.status_text_for(pk, rate) if core.lower_is_better(pk) else fmt_pct(rate))
        info = [core.gap_text(pk, real, target)]
        if core.is_percent(pk):
            info.append("nilai terbaru, tidak dijumlah")
        if core.lower_is_better(pk):
            info.append("target = batas maksimal")
        w = core.weight_for(pk, view_month)
        if w:
            info.append(f"bobot {fmt_num(w)}")
        return (f"""<details class="prow {cls}"><summary>
          <span class="pn">{esc(core.name_at(pk, view_month))}</span>
          <span class="status {cls}">{esc(pill_txt)}</span>
          <span class="pv"><b>{esc("–" if empty else core.fmt_value(pk, real))}</b> / {esc(_target_txt(pk, target))}</span>
          {bar(0 if empty else rate)}</summary>
          <div class="pd">{esc(" · ".join(info))}</div></details>""")

    def card_span(key: str) -> int:
        n = len(core.PARTS.get(key, []))
        return 1 if n <= 2 else (2 if n <= 5 else 3)

    def product_card(key: str, tools: bool = True) -> str:
        pkeys = core.PARTS.get(key)
        if pkeys:
            body = '<div class="prows">' + "".join(part_row(pk) for pk in pkeys) + "</div>"
            head_pill = ""
        else:
            head_pill, body = block_html(key)
        summ = core.card_summary(key, totals, targets)
        rate = summ["rate"]
        total_line = ""
        if pkeys and summ["uniform"]:  # bagian bersatuan sama: ringkasan gabungan di bawah judul
            total_line = (f'<div class="ptotal {core.status_class(rate)}">Total <b>{esc(core.fmt_value(pkeys[0], summ["real"]))}'
                          f'/{esc(_target_txt(pkeys[0], summ["target"]))}</b> · <b>{fmt_pct(rate)}</b></div>')
        elif pkeys:  # satuan campur / persen: rata-rata capaian
            total_line = (f'<div class="ptotal {core.status_class(rate)}">Rata-rata capaian bagian · '
                          f'<b>{fmt_pct(rate)}</b></div>')
            low = summ.get("lowest")  # bagian yang paling menarik rata-rata turun
            if low:
                total_line += (f'<div class="plow {core.status_class(low[1])}">Terendah: '
                               f'<b>{esc(core.name_at(low[0], view_month))} {fmt_pct(low[1])}</b></div>')
        return f"""
        <div class="ptc {core.status_class(rate)} span-{card_span(key)}">
          <div class="row"><div class="label">{esc(core.name_at(key, view_month).upper())}</div><div class="hr">{head_pill}{TOOLS_HTML if tools else ""}</div></div>
          {total_line}
          {body}
        </div>"""

    def card_rate(key: str) -> float:
        return core.card_summary(key, totals, targets)["rate"]

    def needs_push(key: str) -> bool:
        """Perlu didorong: capaian < 80%, atau ada indikator 'turun = bagus' yang lewat batas."""
        if card_rate(key) < 80:
            return True
        for pk in core.PARTS.get(key) or [key]:
            if (core.lower_is_better(pk) and not core.no_data(pk, totals.get(pk))
                    and core.achievement_for(pk, totals.get(pk), targets.get(pk)) < 100):
                return True
        return False

    def apply_board_drop(ev, comp_key: str, visible: set) -> bool:
        """Tangani aksi dari papan kartu. True = urutan/kategori berubah & tersimpan (perlu render ulang)."""
        if not can_edit:  # terkunci: abaikan edit/hapus/geser kartu
            return False
        dkey = f"_drop_n_{comp_key}"
        if not isinstance(ev, dict) or ev.get("n") == ss.get(dkey):
            return False
        ss[dkey] = ev.get("n")
        action, pkey = ev.get("action"), ev.get("key")
        if action in ("edit", "delete") and pkey in core.CARD_KEYS:
            for part in ("n", "w", "t", "p", "c"):
                ss.pop(f"ep_{part}_{pkey}", None)  # form edit selalu mulai dari data tersimpan
            clear_part_rows(f"epn_{pkey}")
            if action == "edit":
                edit_product_dialog(pkey, view_month)
            else:
                delete_product_dialog(pkey)
            return False
        lay = ev.get("layout")
        if not isinstance(lay, list):
            return False
        cat_ids = {ct["id"] for ct in state.get("categories") or []}
        flat, new_cat, new_col = [], {}, {}
        for g in lay:
            gid = str((g or {}).get("id") or "")
            if gid and gid not in cat_ids:
                return False
            cols = (g or {}).get("cols") if isinstance((g or {}).get("cols"), dict) else {}
            for k in (g or {}).get("keys") or []:
                flat.append(k)
                new_cat[k] = gid
                c = cols.get(k)
                if isinstance(c, (int, float)) and not isinstance(c, bool) and 0 <= int(c) <= 5:
                    new_col[k] = int(c)
        if len(flat) != len(set(flat)) or set(flat) != visible:  # harus persis kartu yang sedang tampil
            return False
        old_pc = dict(state.get("productCategory") or {})
        old_col = dict(state.get("productCol") or {})
        pc = {k: v for k, v in old_pc.items() if k not in visible}
        pc.update({k: v for k, v in new_cat.items() if v})  # '' = tanpa kategori
        pcol = {k: v for k, v in old_col.items() if k not in visible}
        pcol.update(new_col)
        rest = [k for k in state["productOrder"] if k not in visible]
        if flat == [k for k in state["productOrder"] if k in visible] and pc == old_pc and pcol == old_col:
            return False
        state["productOrder"] = flat + rest
        state["productCategory"] = pc
        state["productCol"] = pcol
        commit(state)
        return True

    from contextlib import nullcontext
    only_low = st.toggle("🎯 Tampilkan yang perlu didorong saja (di bawah 80% / lewat batas)", key="only_low",
                         help="Sembunyikan produk yang sudah aman, supaya saat rapat langsung terlihat yang perlu dikejar.")
    groups = core.group_cards(state, include_empty=can_edit and not only_low)
    if only_low:
        n_all = sum(len(g) for _, g in groups)
        groups = [(cat, [k for k in g if needs_push(k)]) for cat, g in groups]
        groups = [(cat, g) for cat, g in groups if g]
        n_low = sum(len(g) for _, g in groups)
        if not n_low:
            st.success("Semua produk sudah di atas 80% dan tidak ada yang lewat batas 👍")
        else:
            st.caption(f"Menampilkan {n_low} dari {n_all} produk yang perlu didorong. "
                       "Matikan filter untuk mengatur urutan/kategori kartu.")

    def group_head(cat, gkeys: list) -> str:
        """Judul kategori (HTML) untuk papan kartu: titik status, nama, rata-rata, jumlah tercapai."""
        if not gkeys:
            return f"<b>{esc(cat['name'])}</b><span class='gmeta'>kosong</span>"
        rates = [card_rate(k) for k in gkeys]
        avg = sum(min(r, 100) for r in rates) / len(rates)  # tiap produk dihitung maksimal 100%
        dot = {"green": "🟢", "orange": "🟠", "red": "🔴"}.get(core.status_class(avg), "⚪")
        return (f"<span>{dot}</span><b>{esc(cat['name'])}</b><span class='gmeta'>{fmt_pct(avg)} · "
                f"{sum(1 for r in rates if r >= 100)}/{len(gkeys)} tercapai</span>")

    def render_static(tools: bool) -> None:
        """Tanpa geser (terkunci / komponen gagal): kartu biasa per kategori."""
        for cat, gkeys in groups:
            if cat is None:
                md(f'<div class="cards3">{"".join(product_card(k, tools=False) for k in gkeys)}</div>')
                continue
            rates = [card_rate(k) for k in gkeys]
            avg = sum(min(r, 100) for r in rates) / len(rates) if rates else 0.0
            dot = {"green": "🟢", "orange": "🟠", "red": "🔴"}.get(core.status_class(avg), "⚪")
            nm = str(cat["name"]).replace("\\", "\\\\").replace("*", "\\*").replace("_", "\\_").replace("`", "\\`")
            label = f"{dot} **{nm}** · {fmt_pct(avg)} · {sum(1 for r in rates if r >= 100)}/{len(gkeys)} tercapai"
            with st.expander(label, expanded=True):
                md(f'<div class="cards3">{"".join(product_card(k, tools=False) for k in gkeys)}</div>')

    if not can_edit:  # terkunci: papan yang sama dengan mode edit (tanpa tombol & tanpa geser), supaya susunannya identik
        try:
            cards_component.sortable_board(
                [{"id": (cat["id"] if cat else ""), "head": group_head(cat, gk) if cat else None,
                  "empty": "Kosong", "cards": [{"key": k, "html": product_card(k, tools=False), "span": card_span(k),
                                                "col": (state.get("productCol") or {}).get(k)} for k in gk]}
                 for cat, gk in groups if gk],
                CSS + theme_css, key="cards_board_view", draggable=False)
        except Exception:  # noqa: BLE001
            render_static(False)
    else:
        board_key = "cards_board" + ("_low" if only_low else "")
        visible = {k for _, g in groups for k in g}
        if apply_board_drop(ss.get(board_key), board_key, visible):
            st.rerun()  # urutan/kategori baru tersimpan: gambar ulang dari data terbaru
        try:
            ret = cards_component.sortable_board(
                [{"id": (cat["id"] if cat else ""), "head": group_head(cat, gk) if cat else None,
                  "empty": "Seret produk ke sini", "cards": [{"key": k, "html": product_card(k), "span": card_span(k),
                            "col": (state.get("productCol") or {}).get(k)} for k in gk]}
                 for cat, gk in groups],
                CSS + theme_css, key=board_key, draggable=not only_low)
            if apply_board_drop(ret, board_key, visible):
                st.rerun()
        except Exception:  # noqa: BLE001 - komponen gagal dimuat: tampilkan kartu biasa (tanpa drag)
            render_static(False)
    if can_edit:
        h1, h3, h2 = st.columns([4, 1.5, 1.3], vertical_alignment="center")
        if h3.button("▦ Susun per baris", key="reset_cols",
                     help="Kembalikan penempatan kolom ke urut per baris (kiri ke kanan), urutan kartu tidak diubah."):
            state["productCol"] = {}
            commit(state)
            st.rerun()
        h1.caption("💡 Tekan-tahan lalu geser kartu: urutkan bebas, taruh di bawah produk lain, atau pindahkan ke "
                   "kategori lain (tersimpan untuk semua perangkat).")
        if h2.button("↺ Reset urutan", key="reset_order"):
            state["productOrder"] = list(core.CARD_KEYS)
            state["productCol"] = {}
            commit(state)
            st.rerun()

    if n_months > 1:  # periode lebih dari satu bulan (mis. Per tahun): tampilkan rincian tiap bulan
        section("Rincian per Bulan", "Capaian tiap produk dibandingkan dengan target bulan tersebut")
        heads = ["Bulan", "Input", "Base Point", *[esc(core.name_at(k, view_month)) for k in core.CARD_KEYS]]

        def card_cell(k: str, tot: dict, tgt: dict) -> str:
            sm = core.card_summary(k, tot, tgt)
            ks = core.PARTS.get(k) or [k]
            head = (f"<b>{esc(core.fmt_value(ks[0], sm['real']))}</b> / {esc(core.fmt_value(ks[0], sm['target']))}"
                    if sm["uniform"] else "rata-rata")
            return f'{head}<div style="margin-top:4px">{status_pill(sm["rate"])}</div>'

        rows_m = []
        for m in months:
            if m > cur_month:  # bulan yang belum berjalan tidak ditampilkan
                continue
            recs_m = [r for r in records if core.month_of(r.get("date")) == m]
            tot_m, tg_m = core.product_realization(recs_m), core.targets_at(state, m)
            rows_m.append([f"<b>{esc(month_label(m))}</b>", len(recs_m),
                           fmt_num(sum(core.point_of(r) for r in recs_m)),
                           *[card_cell(k, tot_m, tg_m) for k in core.CARD_KEYS]])
        rows_m.append(["<b>Total periode</b>", len(records), f"<b>{fmt_num(sum(core.point_of(r) for r in records))}</b>",
                       *[card_cell(k, totals, targets) for k in core.CARD_KEYS]])
        table(heads, rows_m, "Belum ada data.", 260 + 120 * len(core.CARD_KEYS), sticky_first=True)

# ----------------------------------------------------------------------------
# Tab Input Harian
# ----------------------------------------------------------------------------
with tab_in:
    section("Input Daily Acquisition", "Karyawan boleh dikosongkan. Tanggal dan karyawan dipertahankan setelah simpan agar input berikutnya cepat")
    left, right = st.columns([1.8, 1])
    with left:
        if not can_edit:
            st.info("🔒 Input data terkunci. Tekan **🔓 Buka kunci** di bagian atas halaman dan masukkan PIN "
                    "untuk menambah input.")
        else:
            c1, c2, c3 = st.columns([1, 1.6, 1])
            c1.date_input("Tanggal", key="f_date", format="DD/MM/YYYY")
            c2.selectbox("Karyawan (opsional)", options=list(emp_by_id), key="f_emp", index=None,
                         placeholder="Pilih karyawan (boleh dikosongkan)",
                         format_func=lambda i: f"{emp_by_id[i]['name']} · {emp_by_id[i]['group']}",
                         on_change=cb_employee_changed)
            c3.selectbox("Group Target", options=GROUPS, key="f_group",
                         format_func=lambda g: f"{g} · Target {TARGETS[g]}")
            try:
                pbox = st.container(key="prod_inputs")
            except TypeError:  # Streamlit lama tanpa key pada container: tampil satu kolom
                pbox = st.container()
            f_month = core.month_of(ss.get("f_date"))
            for i, key in enumerate(core.INPUT_KEYS):
                label = input_label(key, f_month, core.weight_for(key, f_month))
                if core.is_percent(key):  # input + keterangan nilai terakhir dalam satu sel agar grid tidak bergeser
                    cell = pbox.container()
                    product_input(cell, key, label, key=f"f_{key}")
                    last = core.last_recorded(all_records, key)
                    lim = (f" · batas maks {core.fmt_value(key, core.targets_at(state, f_month).get(key))}"
                           if core.lower_is_better(key) else "")
                    cell.caption((f"📌 Nilai terakhir: **{fmt_pct(last[0])}** ({short_date(last[1])}) · isi posisi "
                                  "terbaru, tidak dijumlah" if last else "📌 Belum ada nilai tercatat · isi posisi terbaru")
                                 + lim)
                else:
                    product_input(pbox, key, label, key=f"f_{key}")
            st.text_input("Remark / Status", key="f_remarks",
                          placeholder="Contoh: pending dokumen / follow-up ulang")
            draft = {k_: qty(k_, ss.get(f"f_{k_}")) for k_ in PRODUCT_KEYS}
            draft["date"] = ss["f_date"].isoformat() if ss.get("f_date") else ""
            p_draft = core.point_of(draft)
            md(f'<div class="preview">Perhitungan otomatis: {fmt_num(p_draft)} base point · '
               f'{fmt_pct(core.achievement_rate(p_draft, ss.get("f_group", "")))} dari target group</div>')
            st.button("💾 Simpan Input", type="primary", on_click=cb_save_record)
            if ss.get("_confirm_warn"):
                md('<div class="note" style="border-color:var(--orange)">' +
                   "<br>".join(f"⚠️ {w}" for w in ss["_confirm_warn"]) + "<br><b>Tetap simpan?</b></div>")
                q1, q2, _ = st.columns([1.3, 1, 2.7])
                q1.button("✅ Ya, simpan", type="primary", key="noemp_ok",
                          on_click=cb_save_record, kwargs={"force_no_emp": True})
                q2.button("Periksa lagi", key="noemp_cancel", on_click=cb_cancel_noemp)
            undo_banner()
    with right:
        cur = emp_by_id.get(ss.get("f_emp"))
        prog = core.employee_progress(employees, records, cur["name"], n_months) if cur else None
        if not cur:
            md('<div class="empty">Karyawan belum dipilih.<br>Input tetap bisa disimpan tanpa karyawan '
               '(setelah konfirmasi).</div>')
        if prog:
            md(f"""
            <div class="panel ctx">
              <div class="small">Capaian saat ini · {esc(period_label)}</div>
              <div class="name">{esc(prog['employeeName'])}</div>
              <div class="big">{fmt_pct(prog['rate'])}</div>
              <div class="small" style="margin-bottom:8px">{fmt_num(prog['point'])} dari {prog['target']} poin
                · {prog['count']} input</div>
              {bar(prog['rate'])}
              <div style="margin-top:10px">{status_pill(prog['rate'], core.status_text(prog['rate']))}</div>
            </div>""")
        section("Input Terbaru")
        recent = list(reversed(all_records[-5:]))
        table(["Tanggal", "Nama", "Poin"],
              [[esc(r["date"]), esc(emp_label(r["employeeName"])), f"<b>{fmt_num(core.point_of(r))}</b>"] for r in recent],
              "Belum ada input.", 280)

# ----------------------------------------------------------------------------
# Tab Leaderboard
# ----------------------------------------------------------------------------
with tab_lb:
    f1, f2, _ = st.columns([1, 1.4, 1.6])
    lb_group = f1.selectbox("Group", ["Semua Group"] + GROUPS, key="lb_group")
    lb_emp = f2.selectbox("Karyawan", ["Semua Karyawan"] + emp_names, key="lb_emp")
    lb_group_v = None if lb_group == "Semua Group" else lb_group
    lb_emp_v = None if lb_emp == "Semua Karyawan" else lb_emp
    ranking = core.aggregate_by_employee(
        employees, core.filter_records(records, group=lb_group_v, employee=lb_emp_v), False, n_months)

    if not ranking:
        md('<div class="empty">Belum ada data untuk filter ini.<br>Coba ubah periode atau filter, '
           'atau tambahkan input di tab <b>✍️ Input Harian</b>.</div>')
    else:
        def pod(i: int, cls: str) -> str:
            if i >= len(ranking):
                return "<div></div>"
            r = ranking[i]
            color = "var(--green)" if r["rate"] >= 100 else "var(--orange)" if r["rate"] >= 80 else "var(--red)"
            medal = ["🥇", "🥈", "🥉"][i]
            return (f'<div class="pod {cls}"><div class="medal">{medal}</div>'
                    f'<div class="name">{esc(r["employeeName"])}</div>'
                    f'<span class="gp">{esc(r["group"])}</span>'
                    f'<div class="rate" style="color:{color}">{fmt_pct(r["rate"])}</div>'
                    f'<div class="pts">{fmt_num(r["point"])} / {r["target"]} poin</div></div>')
        md(f'<div class="podium">{pod(1, "p2")}{pod(0, "p1")}{pod(2, "p3")}</div>')

        rows = []
        for i, r in enumerate(ranking, 1):
            cls = {1: "r1", 2: "r2", 3: "r3"}.get(i, "")
            color = "var(--green)" if r["rate"] >= 100 else "var(--orange)" if r["rate"] >= 80 else "var(--red)"
            rows.append([
                f'<span class="rank {cls}">{i}</span>',
                f'<b>{esc(r["employeeName"])}</b><div class="small">{r["count"]} input</div>',
                f'<span class="gp">{esc(r["group"])}</span>', f'{r["target"]} poin',
                f'<b>{fmt_num(r["point"])}</b>', f'<b style="color:{color}">{fmt_pct(r["rate"])}</b>',
                bar(r["rate"]), status_pill(r["rate"], core.status_text(r["rate"])),
            ])
        table(["Rank", "Nama", "Group", "Target", "Base Point", "Achievement", "Progress", "Status"],
              rows, "", 820)

# ----------------------------------------------------------------------------
# Tab Karyawan
# ----------------------------------------------------------------------------
with tab_emp:
    if can_edit:
        section("Tambah Karyawan")
        with st.form("add_emp", clear_on_submit=True):
            a1, a2, a3 = st.columns([2, 1.2, 1])
            new_name = a1.text_input("Nama Karyawan", placeholder="Contoh: Andi Pratama")
            new_group = a2.selectbox("Default Group", GROUPS, format_func=lambda g: f"{g} · Target {TARGETS[g]}")
            a3.markdown(spacer(), unsafe_allow_html=True)
            submitted = a3.form_submit_button("➕ Tambah", type="primary")
        if submitted:
            name = " ".join((new_name or "").split())
            if not name:
                st.warning("Nama karyawan wajib diisi.")
            elif any(e["name"].casefold() == name.casefold() for e in employees):
                st.warning(f"Karyawan “{name}” sudah ada.")
            else:
                state["employees"].append({"id": core.uid(), "name": name, "group": new_group})
                commit(state)
                flash(f"✅ Karyawan {name} ditambahkan.")
                st.rerun()

    section("Rekap Karyawan & Target", f"Periode: {period_label}")
    rows = []
    dkeys = core.display_keys(records)
    for r in core.aggregate_by_employee(employees, records, True, n_months):
        rows.append([
            f'<b>{esc(r["employeeName"])}</b><div class="small">{r["count"]} input</div>',
            f'<span class="gp">{esc(r["group"])}</span>', r["target"],
            *[esc(core.fmt_value(key, r[key])) for key in dkeys],
            f'<b>{fmt_num(r["point"])}</b>', status_pill(r["rate"]),
        ])
    table(["Nama", "Group", "Target", *[esc(core.product_label(x, view_month)) for x in dkeys], "Base Point", "Achievement"],
          rows, "Belum ada karyawan. Tambahkan lewat form di atas.", 1100, sticky_first=True)

    if employees:
        section("Aksi Karyawan")
        d1, d2, d3, _ = st.columns([2, 1.2, 1, 1.4])
        d1.selectbox("Pilih karyawan", emp_names, key="e_pick")
        d2.markdown(spacer(), unsafe_allow_html=True)
        d2.button("🔎 Lihat Input", on_click=cb_focus_employee)
        d3.markdown(spacer(), unsafe_allow_html=True)
        if can_edit and d3.button("🗑️ Hapus"):
            delete_employee_dialog(ss.get("e_pick"))

# ----------------------------------------------------------------------------
# Tab Detail Input
# ----------------------------------------------------------------------------
with tab_det:
    g1, g2, g3, _ = st.columns([.8, 1.4, 1.1, 1.2])
    d_group = g1.selectbox("Group", ["Semua Group"] + GROUPS, key="d_group")
    if ss.get("d_emp") not in (["Semua Karyawan"] + emp_names):
        ss["d_emp"] = "Semua Karyawan"
    d_emp = g2.selectbox("Karyawan", ["Semua Karyawan"] + emp_names, key="d_emp")
    d_sort = g3.selectbox("Urutkan Tanggal", ["Terbaru ke Terlama", "Terlama ke Terbaru"], key="d_sort")
    recs = core.filter_records(records, group=None if d_group == "Semua Group" else d_group,
                               employee=None if d_emp == "Semua Karyawan" else d_emp)
    recs = sorted(recs, key=lambda r: (r["date"], r["employeeName"] or ""), reverse=(d_sort == "Terbaru ke Terlama"))

    if not recs:
        md('<div class="empty">Belum ada detail input untuk filter ini.</div>')
    else:
        md(f'<div class="small" style="margin:6px 0 10px">{len(recs)} input'
           + (' · klik satu baris untuk mengedit atau menghapus' if can_edit else '') + '</div>')
        import pandas as pd

        df = pd.DataFrame([{
            "Tanggal": r["date"], "Nama": emp_label(r["employeeName"]), "Group": r.get("group", ""),
            **{core.product_label(key, view_month): qty(key, r.get(key)) for key in core.display_keys(recs)},
            "Base Point": core.point_of(r),
            "Achievement (%)": round(core.achievement_rate(core.point_of(r), r.get("group", "")), 1),
            "Remark": r.get("remarks") or "",
        } for r in recs])
        event = show_dataframe(
            df, hide_index=True, on_select="rerun", selection_mode="single-row", key="detail_df",
            column_config={
                "Achievement (%)": st.column_config.NumberColumn(format="%.1f%%"),
                "Base Point": st.column_config.NumberColumn(format="%.1f"),
            })
        rows_sel = []
        try:
            rows_sel = list(event.selection.rows)
        except Exception:  # noqa: BLE001
            pass
        if rows_sel and rows_sel[0] < len(recs):
            sel = recs[rows_sel[0]]
            md(f'<div class="panel" style="padding:12px 16px;margin:8px 0 16px">Dipilih: <b>{esc(emp_label(sel["employeeName"]))}</b> · '
               f'{esc(sel["date"])} · {fmt_num(core.point_of(sel))} poin</div>')
            b1, b2, _ = st.columns([1, 1, 4])
            if can_edit and b1.button("✏️ Edit", type="primary"):
                edit_dialog(sel["id"])
            if can_edit and b2.button("🗑️ Hapus", key="del_rec_btn"):
                delete_record_dialog(sel["id"])

# ----------------------------------------------------------------------------
# Tab Export & Backup
# ----------------------------------------------------------------------------
def call_stretch(fn, *args, **kw):
    """Panggil elemen Streamlit selebar kolom: pakai width="stretch" (baru), bila ditolak pakai use_container_width (lama)."""
    try:
        return fn(*args, width="stretch", **kw)
    except Exception:  # noqa: BLE001 - Streamlit lama tidak mengenal width="stretch"
        return fn(*args, use_container_width=True, **kw)


with tab_exp:
    section("Bagikan Ringkasan", f"Gambar dan teks WhatsApp · periode: {period_label} (ikut filter Periode data di atas)")
    snap = share.build_snapshot(state, employees, records, core.product_realization(records), targets, view_month,
                                n_months, period_label, APP_NAME, APP_TAGLINE)
    share_text = share.build_text(snap)
    sh1, sh2 = st.columns(2)
    with sh1:
        st.markdown("**🖼️ Gambar dashboard**")
        sig = f"{period_label}|{state.get('lastUpdate')}"
        if st.button("🖼️ Buat / perbarui gambar", type="primary", key="share_png_btn"):
            try:
                ss["_share_png"] = (share.build_png(snap, os.path.join(ASSETS, "logo.png")), sig)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Gambar gagal dibuat: {type(exc).__name__}: {exc}")
        shared = ss.get("_share_png")
        if shared:
            if shared[1] != sig:
                st.warning("Data atau periode sudah berubah sejak gambar ini dibuat. Tekan tombol di atas untuk memperbarui.")
            call_stretch(st.image, shared[0])
            d1, d2 = st.columns(2)
            call_stretch(d1.download_button, "⬇️ Simpan PNG", data=shared[0], mime="image/png", key="dl_png",
                         file_name=f"{FILE_PREFIX}-ringkasan-{today.isoformat()}.png")
            call_stretch(d2.download_button, "⬇️ Simpan JPG", data=share.png_to_jpg(shared[0]), mime="image/jpeg", key="dl_jpg",
                         file_name=f"{FILE_PREFIX}-ringkasan-{today.isoformat()}.jpg")
            st.caption("Di HP: tekan tombol Simpan, lalu kirim gambarnya dari galeri. JPG lebih kecil untuk dikirim lewat chat.")
        else:
            st.caption("Tekan tombol di atas untuk membuat gambar. Isinya sama dengan dashboard: KPI, capaian group, "
                       "kartu produk per kategori, dan Top 5 karyawan.")
    with sh2:
        st.markdown("**💬 Teks untuk WhatsApp**")
        try:
            st.code(share_text, language=None, wrap_lines=True)
        except TypeError:  # Streamlit lama tanpa wrap_lines
            st.code(share_text, language=None)
        wa = share.whatsapp_link(share_text)
        if wa:
            call_stretch(st.link_button, "💬 Kirim lewat WhatsApp", wa)
        st.caption("Tekan ikon salin di pojok kanan atas kotak, lalu tempel di WhatsApp. Atau pakai tombol di atas untuk "
                   "langsung membuka WhatsApp dengan teks terisi.")

    section("Export Laporan")
    x1, x2, x3 = st.columns([1, 1, 1.2])
    ex_start = x1.date_input("Period Start", value=today.replace(day=1), key="x_start", format="DD/MM/YYYY")
    ex_end = x2.date_input("Period End", value=today, key="x_end", format="DD/MM/YYYY")
    fmt = x3.radio("Format", ["XLSX", "PDF"], horizontal=True, key="x_fmt")
    chosen = st.multiselect("Dataset yang diexport", list(core.EXPORT_DATASETS),
                            default=list(core.EXPORT_DATASETS), key="x_sets",
                            format_func=lambda d: core.EXPORT_DATASETS[d])
    md(f"""<div class="note">XLSX hanya memuat sheet yang dipilih; PDF menampilkan tiap dataset sebagai bagian
    laporan terpisah. Leaderboard mengikuti filter Group/Karyawan di tab Leaderboard. Nama file diawali
    <b>{FILE_PREFIX}-</b>.</div>""")
    if ex_start and ex_end and ex_start > ex_end:
        st.error("Period Start tidak boleh melewati Period End.")
    elif not chosen:
        st.info("Pilih minimal satu dataset yang akan diexport.")
    elif ex_start and ex_end:
        s_iso, e_iso = ex_start.isoformat(), ex_end.isoformat()
        sheets = core.build_report_sheets(state, s_iso, e_iso, chosen, lb_group_v, lb_emp_v)
        slug = ("".join(("-" + c.lower() if c.isupper() else c) for c in chosen[0]).lstrip("-")
                if len(chosen) == 1 else "report")
        fname = f"{FILE_PREFIX}-{slug}-{s_iso}-{e_iso}"
        if fmt == "XLSX":
            data, mime, ext = (core.build_xlsx(sheets),
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx")
        else:
            data, mime, ext = (core.build_pdf(sheets, f"Laporan {APP_NAME} – {APP_TAGLINE}",
                                              f"Periode: {s_iso} s.d. {e_iso}"), "application/pdf", "pdf")
        st.download_button(f"⬇️ Download {fmt}", data=data, file_name=f"{fname}.{ext}", mime=mime, type="primary")

    section("Backup & Restore Data")
    md("""<div class="note">Unduh cadangan seluruh data (JSON) secara berkala, terutama bila aplikasi dijalankan di
    layanan dengan disk sementara. Ekspor Firebase dari dashboard lama (node <b>raceDashboard</b>) juga bisa
    diunggah di sini. <b>Mengimpor akan menimpa semua data saat ini.</b></div>""")
    st.download_button("⬇️ Download backup JSON",
                       data=json.dumps({k_: state[k_] for k_ in ("employees", "records", "productTargets", "targetHistory", "weightHistory", "nameHistory", "customProducts", "productParts", "productWeights", "productNames", "removedProducts", "productOrder", "categories", "productCategory", "productCol", "productDirection")},
                                       ensure_ascii=False, indent=2),
                       file_name=f"{FILE_PREFIX}-backup-{today.isoformat()}.json", mime="application/json")
    if can_edit:
        st.file_uploader("Impor JSON", type=["json"], key="import_file")
        st.button("Impor & Timpa Data", on_click=cb_import)
    else:
        st.info("🔒 Impor data terkunci. Buka kunci (PIN) di bagian atas halaman untuk mengimpor.")



# ----------------------------------------------------------------------------
# Diagnosis koneksi penyimpanan
# ----------------------------------------------------------------------------
def render_diagnosis() -> None:
    flat, err = read_secrets()
    url = str(flat.get("supabase_url") or "")
    key = str(flat.get("supabase_key") or "")
    out = [f"Versi kode        : {APP_VERSION}",
           f"Penyimpanan dipakai: {type(store).__name__ if store else 'TIDAK ADA'}"]
    if err:
        out.append(f"Secrets gagal dibaca: {err}")
    else:
        out.append("Nama di Secrets   : " + (", ".join(sorted(flat)) or "(kosong)"))
    if not url:
        out.append("supabase_url      : TIDAK DITEMUKAN")
    else:
        notes = []
        if not url.startswith("https://"):
            notes.append("harus diawali https://")
        if not url.rstrip("/").endswith(".supabase.co"):
            notes.append("harus berakhir .supabase.co")
        if "/rest" in url or url.endswith("/"):
            notes.append("hapus bagian /rest/v1 atau garis miring di ujung")
        if url != url.strip() or '"' in url or "'" in url or "”" in url or "“" in url:
            notes.append("ada spasi/tanda kutip ikut terbawa")
        out.append("supabase_url      : " + ("OK" if not notes else "; ".join(notes)))
    if not key:
        out.append("supabase_key      : TIDAK DITEMUKAN")
    else:
        kind = ("Secret key (benar)" if key.startswith("sb_secret_") else
                "Publishable key (SALAH, pakai Secret key)" if key.startswith("sb_publishable_") else
                "kunci format lama (JWT)" if key.startswith("eyJ") else "format tidak dikenal")
        notes = [] if key == key.strip() and '"' not in key and "”" not in key else ["ada spasi/tanda kutip ikut terbawa"]
        out.append(f"supabase_key      : {kind}, panjang {len(key)} karakter" + (" · " + "; ".join(notes) if notes else ""))
    if isinstance(store, core.SupabaseStore):
        try:
            store._get("id")
            out.append("Tes koneksi       : BERHASIL (tabel pacu_state terbaca)")
        except Exception as exc:  # noqa: BLE001
            out.append(f"Tes koneksi       : GAGAL -> {str(exc)[:300]}")
    else:
        out.append("Tes koneksi       : dilewati (Supabase tidak dipakai)")
    with st.expander("🔧 Cek koneksi penyimpanan", expanded=bool(store_error or store is None)):
        st.code("\n".join(out), language=None)


render_diagnosis()

# ----------------------------------------------------------------------------
# Sinkron otomatis antar perangkat (hanya bila memakai Supabase)
# ----------------------------------------------------------------------------
if store is not None and getattr(store, "supports_sync", False) and not store_error:
    @st.fragment(run_every=8)
    def _auto_sync() -> None:
        try:
            latest = store.peek()
        except Exception:  # noqa: BLE001 - gangguan jaringan sesaat, coba lagi nanti
            return
        if latest and latest != int(core.num(state.get("lastUpdate"))):
            st.rerun()

    _auto_sync()
