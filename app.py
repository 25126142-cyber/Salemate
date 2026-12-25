"""SaleMate: chạy `python app.py`; kiểm tra toàn bộ bằng `python app.py --check`.

Ba tệp Python: app.py (giao diện), retail.py (nghiệp vụ), models.py (thuật toán).
Tìm từ TUẦN để đọc theo lộ trình trong HUONG_DAN.md.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import io
import json
import math
import os
from pathlib import Path
import tempfile
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone

import pandas as pd

import models
import retail
from retail import (ACTION_STATUSES, Store, compute_kpis, export_report,
                    filter_sales, load_dataset, make_actions, period_comparison,
                    product_summary)


ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / 'online_retail.csv.gz'
WORK = ROOT / '.salemate'
MODEL_CODE = hashlib.sha256((ROOT / 'models.py').read_bytes()).hexdigest()[:12]
REC_KEY = f'fp-growth:{MODEL_CODE}:500:0.01:10'
MODEL_NAMES = {'naive': 'Tuần gần nhất', 'mean4': 'Trung bình 4 tuần',
               'random_forest': 'Random Forest'}
PAGES = [
    ('overview', 'Tổng quan', 'space_dashboard'),
    ('products', 'Sản phẩm', 'inventory_2'),
    ('actions', 'Hành động', 'task_alt'),
    ('recommend', 'Gợi ý mua kèm', 'hub'),
    ('forecast', 'Dự báo', 'trending_up'),
    ('shop', 'Cửa hàng demo', 'storefront'),
    ('data', 'Dữ liệu & kiểm tra', 'database'),
    ('guide', 'Hướng dẫn', 'menu_book'),
]


def plain(value):
    value = str(value).replace('đ', 'd').replace('Đ', 'D')
    return unicodedata.normalize('NFD', value).encode('ascii', 'ignore').decode().lower()


def fmt(value, digits=0):
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return 'Chưa đủ dữ liệu'
    return f'{value:,.{digits}f}'.replace(',', '_').replace('.', ',').replace('_', '.')


def money(value, currency='GBP', compact=False):
    if value is None:
        return '—'
    prefix = {'GBP': '£', 'USD': '$', 'VND': ''}.get(currency, currency + ' ')
    suffix = ' ₫' if currency == 'VND' else ''
    if compact and abs(value) >= 1_000_000:
        return prefix + fmt(value / 1_000_000, 2) + ' triệu' + suffix
    return prefix + fmt(value, 0 if currency == 'VND' else 2) + suffix


def price_text(value, currency='GBP'):
    digits = 0 if currency == 'VND' else 2
    if currency != 'VND' and abs(value - round(value, 2)) > 1e-9:
        digits = 4 if abs(value - round(value, 3)) > 1e-9 else 3
    return {'GBP': '£', 'USD': '$', 'VND': ''}.get(currency, currency + ' ') + fmt(value, digits) + (' ₫' if currency == 'VND' else '')


def percent(value):
    return '—' if value is None else fmt(100 * value, 1) + '%'


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')


def forecast_key(sku):
    return f'forecast:{MODEL_CODE}:{sku}'


# Minh họa chung của nhóm hàng; không phải ảnh chụp sản phẩm.
_PRODUCT_DRAWINGS = {
    'mug': '''
      <ellipse cx="98" cy="145" rx="53" ry="9" fill="#DFE6EF"/>
      <ellipse cx="98" cy="142" rx="51" ry="8" fill="#FDFEFF"/>
      <path d="M124 70h14c20 0 29 12 29 28 0 18-12 31-34 31h-9v-12h9c14 0 21-7 21-18 0-10-5-17-16-17h-14Z" fill="{dark}"/>
      <path d="M126 72h12c17 0 26 11 26 26" fill="none" stroke="{light}" stroke-width="4" stroke-linecap="round"/>
      <path d="M52 61h79v62c0 17-16 23-39 23s-40-6-40-23Z" fill="{base}"/>
      <ellipse cx="91.5" cy="61" rx="39.5" ry="12" fill="{light}"/>
      <ellipse cx="91.5" cy="61" rx="31.5" ry="7.5" fill="#634C40"/>
      <path d="M65 60c11-6 39-7 53-1" fill="none" stroke="#AB8870" stroke-width="2" opacity=".6"/>
      <path d="M61 78v40c0 7 3 12 9 14" fill="none" stroke="#FFF" stroke-width="5" stroke-linecap="round" opacity=".3"/>''',
    'candle': '''
      <path d="M62 80h76v53c0 10-16 17-38 17s-38-7-38-17Z" fill="{base}"/>
      <ellipse cx="100" cy="80" rx="38" ry="13" fill="{light}"/>
      <ellipse cx="100" cy="80" rx="32" ry="9" fill="#F5E8CE"/>
      <ellipse cx="100" cy="80" rx="11" ry="4" fill="#E6D5B5"/>
      <path d="M100 79v-15" stroke="#66523E" stroke-width="2.5" stroke-linecap="round"/>
      <path d="M100 36c-2 12-12 16-9 25 2 7 13 8 17 1 5-10-5-17-8-26Z" fill="#ECAA54"/>
      <path d="M100 50c-2 5-6 9-4 13 2 4 7 4 8 0 2-4-2-8-4-13Z" fill="#FFE8A9"/>
      <rect x="79" y="102" width="42" height="27" rx="2" fill="#F8F5ED"/>
      <path d="M100 122v-14m0 8c-7 0-8-6-8-6 6-1 8 3 8 6Zm0-3c6 0 8-6 8-6-6-1-8 3-8 6Z" fill="none" stroke="{dark}" stroke-width="1.4"/>
      <path d="M70 91v38" stroke="#FFF" stroke-width="4" stroke-linecap="round" opacity=".3"/>''',
    'holder': '''
      <ellipse cx="100" cy="145" rx="37" ry="8" fill="{dark}"/>
      <path d="M64 142c0-9 25-10 29-21h14c5 11 29 12 29 21Z" fill="{base}"/>
      <ellipse cx="100" cy="141" rx="35" ry="7" fill="{light}"/>
      <path d="M93 87h14v43c0 6-14 6-14 0Z" fill="{base}"/>
      <path d="M80 82h40l-7 14H87Z" fill="{base}"/>
      <ellipse cx="100" cy="82" rx="20" ry="6" fill="{light}"/>
      <path d="M92 42h16v40c0 4-16 4-16 0Z" fill="#F3E8D2"/>
      <ellipse cx="100" cy="42" rx="8" ry="3" fill="#FFF9EC"/>
      <path d="M96 48v23" stroke="#FFF" stroke-width="3" stroke-linecap="round" opacity=".8"/>
      <path d="M100 42v-8" stroke="#6B5945" stroke-width="2" stroke-linecap="round"/>
      <path d="M100 20c-1 7-7 10-6 16 1 5 10 5 12 0 2-6-4-10-6-16Z" fill="#E9AF62"/>''',
    'vase': '''
      <path d="M82 45h36v21c0 10 27 22 27 49 0 21-17 34-45 34s-45-13-45-34c0-27 27-39 27-49Z" fill="{base}"/>
      <ellipse cx="100" cy="45" rx="18" ry="6" fill="{light}"/>
      <ellipse cx="100" cy="45" rx="12" ry="3.3" fill="{dark}"/>
      <path d="M87 58v11c-1 10-18 20-21 38-2 11 1 22 7 28" fill="none" stroke="#FFF" stroke-width="5" stroke-linecap="round" opacity=".27"/>
      <path d="M121 86c10 9 15 18 15 29 0 11-4 18-11 23" fill="none" stroke="{dark}" stroke-width="2" opacity=".12"/>
      <ellipse cx="100" cy="142" rx="25" ry="3" fill="{dark}" opacity=".12"/>''',
    'tote': '''
      <path d="M74 71V49c0-27 48-27 48 0v22" fill="none" stroke="{dark}" stroke-width="8"/>
      <path d="M79 71V50c0-21 38-21 38 0v21" fill="none" stroke="{light}" stroke-width="4"/>
      <path d="M56 65h88l10 79c-31 10-77 10-108 0Z" fill="{base}"/>
      <path d="m56 65 6 73c22 6 56 6 76 0l6-73" fill="{light}" opacity=".7"/>
      <path d="M57 67h86" stroke="{light}" stroke-width="4"/>
      <path d="M64 75v60m72-60v60" fill="none" stroke="{dark}" stroke-width="1.3" stroke-dasharray="2 3" opacity=".4"/>
      <path d="M77 92h46v30c0 9-46 9-46 0Z" fill="{light}" opacity=".6"/>
      <path d="M79 95h42v25c0 6-42 6-42 0Z" fill="none" stroke="{dark}" stroke-width="1" stroke-dasharray="2 2" opacity=".25"/>''',
    'giftbox': '''
      <path d="m143 78 16-11v66l-16 12Z" fill="{dark}"/>
      <rect x="57" y="77" width="86" height="68" rx="2" fill="{base}"/>
      <path d="m51 63 19-10h89l-15 10Z" fill="{light}"/>
      <path d="m144 63 15-10v20l-15 10Z" fill="{dark}"/>
      <rect x="51" y="63" width="93" height="20" rx="2" fill="{light}"/>
      <path d="M92 83h16v62H92Z" fill="#EFE2CC"/>
      <path d="M91 63h18v20H91Z" fill="#F7EBD8"/>
      <path d="m91 63 19-10h18l-19 10Z" fill="#FFF4E3"/>
      <path d="M100 58c-16-1-35-4-33-16 2-12 24-7 33 16Z" fill="#E4CDA9"/>
      <path d="M100 58c16-1 35-4 33-16-2-12-24-7-33 16Z" fill="#F1E0C4"/>
      <rect x="94" y="51" width="13" height="11" rx="4" fill="#F8E8CE"/>
      <path d="M59 89v48" stroke="#FFF" stroke-width="2" opacity=".2"/>''',
}


def product_visual(name, sku):
    """Biểu tượng/minh họa chung theo từ khóa, không xác nhận ảnh hay phân loại SKU."""
    text = str(name).lower()
    kind = 'giftbox'
    groups = [
        ('mug', ('mug', 'cup', 'coffee', 'espresso')),
        ('holder', ('holder', 'candlestick', 'lantern', 't-light', 't light')),
        ('candle', ('candle', 'tealight')),
        ('vase', ('vase', 'jug', 'planter')),
        ('tote', ('bag', 'tote', 'shopper', 'purse')),
    ]
    for candidate, words in groups:
        if any(word in text for word in words):
            kind = candidate
            break
    palette = ('#7195C0', '#91AC97', '#BF9884', '#AC99C1', '#BCAD83', '#85A9AE')
    index = int(hashlib.sha256(str(sku).encode('utf-8')).hexdigest()[:8], 16) % len(palette)
    base = palette[index]
    def mix(target, amount):
        return '#' + ''.join(f'{round(int(base[i:i+2],16)*(1-amount)+int(target[i:i+2],16)*amount):02X}' for i in (1,3,5))
    light, dark, bg = mix('#FFFFFF', .42), mix('#203147', .28), mix('#FFFFFF', .91)
    drawing = _PRODUCT_DRAWINGS[kind].format(base=base, light=light, dark=dark)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 180" width="200" height="180" role="img" aria-label="Hình minh họa nhóm sản phẩm">'
           f'<title>Hình minh họa nhóm sản phẩm, không phải ảnh sản phẩm thật</title>'
           f'<rect width="200" height="180" rx="20" fill="{bg}"/>'
           f'<ellipse cx="100" cy="153" rx="55" ry="6" fill="{dark}" opacity=".07"/>'
           f'{drawing}</svg>')
    icons = {'mug':'local_cafe', 'holder':'light', 'candle':'local_fire_department',
             'vase':'local_florist', 'tote':'shopping_bag', 'giftbox':'redeem'}
    return {'kind':kind, 'icon':icons[kind], 'bg':bg, 'color':dark, 'svg':svg}


# TUẦN 3–4 — Giao diện NiceGUI. CSS nằm ngay trong app.py để giảm số tệp.
CSS = '''
:root{--ink:#172437;--muted:#738198;--line:#e5eaf1;--page:#f5f7fb;--brand:#3c64ed;--brand-light:#eef2ff;--nav:#172437}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font-family:Inter,'Segoe UI',Arial,sans-serif;font-size:14px;-webkit-font-smoothing:antialiased}
.nicegui-content{padding:0;gap:0}.q-btn{text-transform:none;border-radius:10px;font-weight:600;font-size:13px;letter-spacing:0;min-height:38px}.q-btn:before{box-shadow:none}.q-field__control{border-radius:10px!important}.q-field--outlined .q-field__control:before{border-color:#dfe5ef}.q-field--dense .q-field__control,.q-field--dense .q-field__marginal{min-height:42px}.q-field__native,.q-field__label{font-size:13px}.q-badge{font-size:11px;font-weight:600;letter-spacing:.1px;padding:5px 8px;border-radius:6px}.q-focus-helper{opacity:0}.q-btn:hover>.q-focus-helper{opacity:.07}.q-separator{background:#edf1f6}
.sm-drawer{padding:0!important;background:var(--nav)!important;color:#b6c3d7}.sm-sidebar{width:100%;height:100%;min-height:680px;padding:28px 18px 20px;display:flex;flex-direction:column;gap:0;flex-wrap:nowrap}.sm-brand{display:flex;align-items:center;gap:11px;padding:0 11px}.sm-brand-mark{height:37px;width:37px;flex-shrink:0;border-radius:11px;background:var(--brand);color:white;display:grid;place-items:center;font-size:26px;font-weight:750}.sm-logo{font-size:24px;font-weight:720;color:#fff;letter-spacing:-.8px}.sm-brand-caption{font-size:11px;color:#8094b0;margin:6px 0 25px 60px}.sm-nav-group{font-size:10px;color:#7f94b2;letter-spacing:1.35px;font-weight:650;margin:18px 13px 12px}.sm-nav{width:100%;min-height:44px;border-radius:10px;padding:10px 13px;color:#b5c3d8;font-size:13px;margin:0 0 4px}.sm-nav .q-btn__content{justify-content:flex-start;flex-wrap:nowrap;gap:12px;width:100%}.sm-nav .q-icon{font-size:20px;margin:0;opacity:.87}.sm-nav .block{white-space:nowrap}.sm-nav:hover{background:#25364e;color:white}.sm-nav.active{background:#304b87;color:#fff;box-shadow:inset 0 0 0 1px #648dff15}.sm-sidebar-spacer{flex:1;min-height:30px}.sm-side-note{padding:15px 13px;margin:14px 5px 19px;border:1px solid #33445e;border-radius:12px;background:#1b2c43;font-size:11px;line-height:1.7;color:#93a7c3}.sm-side-note strong{display:block;color:#d6e2f4;font-size:12px;margin-bottom:5px}.sm-user{border-top:1px solid #304059;padding:17px 7px 0;display:flex;align-items:center;gap:10px}.sm-avatar{height:35px;width:35px;border-radius:10px;display:grid;place-items:center;background:#34465f;color:#dbe6f8;font-weight:650;font-size:12px}
.sm-header{background:white!important;color:var(--ink);border-bottom:1px solid var(--line);min-height:76px;padding:16px 32px;box-shadow:none}.sm-breadcrumb{font-size:12px;display:flex;align-items:center;gap:10px;color:#8b96a7;white-space:nowrap}.sm-breadcrumb-current{color:#536278;font-weight:550}.sm-top-actions{display:flex;align-items:center;gap:14px}.sm-source-pill{font-size:11px;color:#7a879b;display:flex;gap:6px;align-items:center;white-space:nowrap}.sm-dot{height:6px;width:6px;border-radius:50%;background:#40a582}.sm-main{width:100%;max-width:1580px;margin:0 auto;padding:28px 32px 26px;gap:22px;container-type:inline-size;min-width:0}.sm-content{width:100%;display:flex;flex-direction:column;gap:22px;min-width:0}.sm-page-heading{width:100%;display:flex;align-items:flex-start;justify-content:space-between;gap:18px;flex-wrap:wrap}.sm-heading-copy{display:flex;flex-direction:column;gap:6px;min-width:0}.sm-kicker{color:#6f82b0;letter-spacing:1.45px;font-size:10px;font-weight:700;text-transform:uppercase}.sm-title{font-size:29px;font-weight:720;letter-spacing:-.8px;line-height:1.3;margin:0}.sm-muted{color:var(--muted);font-size:12px;line-height:1.65;overflow-wrap:anywhere}.sm-subtitle{font-size:13px;max-width:760px}.sm-heading-actions{display:flex;gap:8px;margin-top:10px}.sm-filters{width:100%;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}.sm-filters .q-field{background:white;border-radius:10px}.sm-filter-group{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.sm-filter-hint{font-size:11px;color:#8793a7}
.sm-card,.sm-action,.sm-rule{background:#fff;border:1px solid var(--line);border-radius:17px;box-shadow:0 7px 25px #20345206;padding:22px;width:100%;min-width:0;overflow:hidden}.sm-card-title{font-weight:650;font-size:16px;letter-spacing:-.2px}.sm-panel-head{width:100%;display:flex;justify-content:space-between;align-items:flex-start;gap:14px}.sm-panel-subtitle{font-size:11px;color:#8b97a9;margin-top:5px;line-height:1.6}.sm-grid4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;width:100%;min-width:0}.sm-grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;width:100%;min-width:0}.sm-grid2{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(0,1fr);gap:20px;width:100%;align-items:start;min-width:0}.sm-grid2>*{min-width:0}.sm-kpi{min-height:152px;padding:20px;display:flex;flex-direction:column;gap:0;align-items:stretch;flex-wrap:nowrap}.sm-kpi-top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:nowrap;min-height:34px}.sm-kpi-label{font-size:12px;color:#738198;font-weight:500;line-height:1.5;min-width:0}.sm-stat{font-size:27px;font-weight:720;letter-spacing:-.9px;line-height:1.25;margin:15px 0 11px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.sm-stat-long{font-size:20px;letter-spacing:-.4px;line-height:1.4}.sm-stat-icon{width:34px;height:34px;flex-shrink:0;background:#eef2ff;color:#637fe3;border-radius:10px;display:flex;align-items:center;justify-content:center}.sm-grid4>.sm-kpi:nth-child(2) .sm-stat-icon{background:#eaf7f3;color:#29957a}.sm-grid4>.sm-kpi:nth-child(3) .sm-stat-icon{background:#f3effb;color:#9470c8}.sm-grid4>.sm-kpi:nth-child(4) .sm-stat-icon{background:#fff3e8;color:#ce924b}.sm-kpi-bottom{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:10px;color:#8a94a5;line-height:1.5;margin-top:auto}.sm-delta{padding:3px 6px;border-radius:5px;color:#168468;background:#edf8f2;font-size:10px;font-weight:650;white-space:nowrap}.sm-delta.down{color:#c34f5a;background:#fff0f0}.sm-chart-panel{min-height:377px;display:flex;flex-direction:column;gap:16px}.sm-chart-insight{font-size:11px;color:#8290a4;border-top:1px solid #f0f3f7;padding-top:13px;width:100%;line-height:1.6}.sm-legend{width:100%;display:flex;flex-direction:column;gap:10px}.sm-legend-row{display:flex;align-items:center;gap:8px;width:100%;font-size:11px}.sm-legend-color{width:8px;height:8px;border-radius:3px;flex-shrink:0}.sm-legend-name{flex:1;color:#7b899e}.sm-legend-value{font-weight:650;color:#41516b}.sm-action-preview{width:100%;display:flex;gap:11px;align-items:flex-start;padding:13px 0;border-bottom:1px solid #f0f3f7;min-width:0}.sm-action-preview:last-child{border-bottom:0}.sm-action-symbol{height:33px;width:33px;flex-shrink:0;border-radius:10px;background:#fff4e5;color:#d7973d;display:grid;place-items:center}.sm-action-title{font-size:12px;font-weight:620;line-height:1.6;color:#43516a}.sm-action-copy{min-width:0;display:flex;flex-direction:column;gap:5px}.sm-preview-text{font-size:11px;color:#8a94a4;line-height:1.65;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}.sm-insight{width:100%;display:flex;align-items:center;gap:13px;padding:17px 20px;border-radius:15px;background:#edf2ff;border:1px solid #dfe7ff}.sm-insight-icon{height:38px;width:38px;border-radius:11px;background:white;color:var(--brand);display:grid;place-items:center;flex-shrink:0}.sm-insight-title{font-size:13px;color:#3d5cb3;font-weight:650}.sm-insight-text{font-size:11px;color:#7b8eb6;line-height:1.7;margin-top:3px}
.sm-note{background:#f0f4fc;border:1px solid #e1e8f6;border-radius:11px;padding:12px 15px;font-size:12px;color:#7083a4;line-height:1.75;width:100%}.sm-warn{background:#fff8ec;border-color:#f4e6d1;color:#9b7a43}.sm-row{display:flex;align-items:center;justify-content:space-between;gap:12px;width:100%;min-width:0}.sm-table{width:100%;border-radius:11px;border:1px solid #edf1f6;box-shadow:none!important;min-width:0}.sm-table .q-table__middle{overflow:auto}.sm-table th{color:#8a96a9;font-size:10px;font-weight:550;text-transform:none;letter-spacing:.1px;background:#f8fafd;padding:11px 12px;border-color:#e8edf5}.sm-table td{font-size:12px;height:68px;padding:11px 12px;border-color:#f0f3f7;font-variant-numeric:tabular-nums}.sm-table .q-table tbody tr:hover{background:#f8faff}.sm-product-cell{display:flex;align-items:center;gap:10px;min-width:210px;max-width:355px}.sm-product-thumb{height:39px;width:39px;border-radius:10px;display:grid;place-items:center;flex-shrink:0}.sm-product-name{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:12px;font-weight:550;line-height:1.45;white-space:normal;text-align:left;max-width:280px;color:#3d4d66}.sm-product-code{font-size:10px;color:#99a4b4;margin-top:4px}.sm-table .q-btn{min-height:0;padding:0;line-height:1.4;text-align:left}.sm-table .q-table__bottom{font-size:11px;color:#8b97a8;padding:10px 13px;min-height:48px}.sm-table .q-table__bottom .q-btn{padding:5px}.sm-table .q-table th,.sm-table .q-table td{max-width:none}
.sm-actions-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;width:100%}.sm-action{padding:22px;gap:16px}.sm-rule{padding:20px;gap:13px}.sm-rule-art{width:100%;display:flex;align-items:center;justify-content:center;gap:8px;background:#f8fafd;border-radius:12px;min-height:125px}.sm-rule-art svg{width:100%;max-width:140px;height:auto}.sm-art{width:100%;display:flex;align-items:center;justify-content:center;border-radius:12px;overflow:hidden;background:#f2f5fb}.sm-art svg{display:block;width:100%;height:auto;max-height:190px}.sm-shop-layout{display:grid;grid-template-columns:minmax(0,1fr) 305px;gap:22px;width:100%;align-items:start}.sm-catalog{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;width:100%;min-width:0}.sm-shop-product{padding:12px;display:flex;flex-direction:column;gap:10px;align-items:stretch;flex-wrap:nowrap}.sm-shop-product .sm-product-name{font-size:12px;min-height:36px;max-width:none}.sm-shop-product .sm-price{font-size:17px}.sm-shop-product:hover{border-color:#cbd7f1;box-shadow:0 8px 24px #25487b0b}.sm-cart-column{min-width:0;width:100%;display:flex;flex-direction:column;gap:18px;position:sticky;top:96px}.sm-shop-banner{width:100%;background:#eaf0f9;border:1px solid #dfe7f4;border-radius:17px;padding:23px;display:flex;align-items:center;justify-content:space-between;gap:12px;overflow:hidden}.sm-shop-banner h3{font-size:22px;letter-spacing:-.5px;line-height:1.4;margin:0 0 8px}.sm-shop-banner p{font-size:12px;color:#7b8eaa;margin:0;line-height:1.7}.sm-price{font-size:21px;color:#334a80;font-weight:680;font-variant-numeric:tabular-nums}.sm-hero{background:#edf2ff;color:#3655ad;border:1px solid #dfe7ff;border-radius:16px;padding:24px;width:100%}.sm-foot{font-size:10px;color:#97a2b3;margin-top:4px;line-height:1.7;width:100%}.sm-full{width:100%;min-width:0}.sm-busy{padding:19px;align-items:center;background:#eef2ff;border:1px solid #dfe7ff;border-radius:12px;width:100%}.sm-empty{width:100%;padding:30px 12px;display:flex;flex-direction:column;align-items:center;gap:10px;text-align:center;color:#8c9bb2;font-size:12px;line-height:1.7}
@container (max-width:1000px){.sm-grid3{grid-template-columns:repeat(2,minmax(0,1fr))}.sm-title{font-size:27px}.sm-stat{font-size:25px}.sm-stat-long{font-size:19px}.sm-card{padding:19px}.sm-shop-product{padding:12px}}
@container (max-width:950px){.sm-actions-grid{grid-template-columns:1fr}}
@container (max-width:850px){.sm-grid4{grid-template-columns:repeat(2,minmax(0,1fr))}.sm-grid2{grid-template-columns:1fr}.sm-chart-panel{min-height:350px}.sm-shop-layout{grid-template-columns:1fr}.sm-cart-column{position:static;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:start}.sm-filter-hint{width:100%}.sm-kpi{min-height:148px}}
@container (min-width:1160px){.sm-catalog{grid-template-columns:repeat(3,minmax(0,1fr))}}
@container (max-width:520px){.sm-grid4,.sm-grid3,.sm-catalog,.sm-cart-column{grid-template-columns:1fr}.sm-kpi{min-height:140px}.sm-title{font-size:25px}.sm-heading-actions{margin-top:0}.sm-insight{align-items:flex-start;flex-wrap:wrap}.sm-filters .q-field{flex:1;min-width:135px!important}.sm-filter-group{width:100%}.sm-shop-banner h3{font-size:20px}}
@media(max-width:700px){.sm-main{padding:20px 15px;gap:18px}.sm-header{padding:13px 15px;min-height:64px}.sm-source-pill{display:none}.sm-breadcrumb-prefix,.sm-breadcrumb-separator{display:none}.sm-sidebar{min-height:640px}.sm-top-actions{gap:4px}.sm-help-button .q-btn__content .block{display:none}.sm-help-button .q-icon{margin:0}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}
'''


class Dashboard:
    def __init__(self, dataset, store):
        self.dataset, self.store = dataset, store
        self.page = 'overview'
        self.days, self.country = 28, None
        self.frame_cache = {}
        self.catalog = product_summary(dataset.sales)
        self.names = self.catalog.set_index('StockCode').Description.to_dict()
        self.prices = dataset.sales.groupby('StockCode').UnitPrice.median().to_dict()
        self.rec = store.get_result(dataset.dataset_id, REC_KEY)
        self.sku = '85123A' if '85123A' in self.names else str(self.catalog.iloc[0].StockCode)
        self.forecast = store.get_result(dataset.dataset_id, forecast_key(self.sku))
        self.cart, self.busy = {}, False
        self.shop_search, self.shop_page = '', 1
        self.nav_buttons = {}
        self.build_shell()

    def snapshot(self):
        key = (self.days, self.country)
        if key not in self.frame_cache:
            df = filter_sales(self.dataset, self.days, self.country)
            self.frame_cache[key] = (df, compute_kpis(df, self.dataset.currency), product_summary(df))
        return self.frame_cache[key]

    def heading(self, eyebrow, title, subtitle):
        self.heading_container.clear()
        with self.heading_container:
            with ui.element('div').classes('sm-page-heading'):
                with ui.element('div').classes('sm-heading-copy'):
                    ui.label(eyebrow).classes('sm-kicker')
                    ui.label(title).classes('sm-title')
                    ui.label(subtitle).classes('sm-muted sm-subtitle')
                if self.page in {'overview', 'products', 'actions'}:
                    with ui.element('div').classes('sm-heading-actions'):
                        ui.button('Xuất báo cáo', icon='file_download', on_click=self.download_report).props('outline no-caps color=primary')

    def note(self, text, warning=False):
        ui.label(text).classes('sm-note' + (' sm-warn' if warning else ''))

    def metric(self, title, value, icon, detail='', delta=None):
        with ui.column().classes('sm-card sm-kpi'):
            with ui.row(wrap=False).classes('sm-kpi-top'):
                ui.label(title).classes('sm-kpi-label')
                with ui.element('div').classes('sm-stat-icon'):
                    ui.icon(icon, size='19px')
            value_label = ui.label(value).classes('sm-stat' + (' sm-stat-long' if len(str(value)) > 19 else ''))
            with ui.element('div').classes('sm-kpi-bottom'):
                if delta is not None:
                    ui.label(('+' if delta >= 0 else '') + percent(delta)).classes('sm-delta' + (' down' if delta < 0 else ''))
                ui.label(detail)
        return value_label

    def build_shell(self):
        with ui.left_drawer(value=None, top_corner=True, bottom_corner=True).props('width=236 breakpoint=1000').classes('sm-drawer') as self.drawer:
            with ui.element('div').classes('sm-sidebar'):
                with ui.element('div').classes('sm-brand'):
                    ui.label('S').classes('sm-brand-mark')
                    ui.label('SaleMate').classes('sm-logo')
                ui.label('Hiểu dữ liệu. Bán hàng tốt hơn.').classes('sm-brand-caption')
                for index, (key, label, icon) in enumerate(PAGES):
                    if index in {0, 5, 6}:
                        ui.label({0:'PHÂN TÍCH KINH DOANH',5:'TRẢI NGHIỆM',6:'KHÔNG GIAN LÀM VIỆC'}[index]).classes('sm-nav-group')
                    self.nav_buttons[key] = ui.button(label, icon=icon, color=None,
                        on_click=lambda k=key:self.go(k)).props('flat no-caps').classes('sm-nav')
                ui.element('div').classes('sm-sidebar-spacer')                
                with ui.element('div').classes('sm-user'):
                    ui.label('SM').classes('sm-avatar')
                    with ui.column().classes('gap-1'):
                        ui.label('Không gian người bán').style('font-size:12px;color:#d7e0ef')
                        ui.label('Dữ liệu lưu trên máy của bạn').style('font-size:10px;color:#8094ae')
        with ui.header().classes('sm-header'):
            with ui.row(wrap=False).classes('sm-row'):
                with ui.element('div').classes('sm-breadcrumb'):
                    ui.button(icon='menu', color=None, on_click=self.drawer.toggle).props('flat round dense').style('color:#7e8aa0')
                    ui.label('Không gian người bán').classes('sm-breadcrumb-prefix')
                    ui.icon('chevron_right', size='15px').classes('sm-breadcrumb-separator')
                    self.page_breadcrumb = ui.label('Tổng quan').classes('sm-breadcrumb-current')
                with ui.element('div').classes('sm-top-actions'):
                    with ui.element('div').classes('sm-source-pill'):
                        ui.element('span').classes('sm-dot')
                        ui.label('Dữ liệu lịch sử')
                    ui.button('Hướng dẫn', icon='help_outline', color=None,
                        on_click=lambda:self.go('guide')).props('flat dense no-caps aria-label="Hướng dẫn"').classes('sm-help-button').style('color:#6d7b90;font-size:12px')
        with ui.column().classes('sm-main'):
            self.heading_container = ui.column().classes('w-full gap-0')
            with ui.element('div').classes('sm-filters') as self.filters:
                with ui.element('div').classes('sm-filter-group'):
                    ui.select({28:'28 ngày cuối',56:'56 ngày cuối',84:'84 ngày cuối',0:'Toàn bộ dữ liệu'},
                        value=28,label='Kỳ phân tích',on_change=self.change_days).props('outlined dense options-dense').style('min-width:170px')
                    self.country_select = ui.select(['Tất cả quốc gia'] + sorted(c for c in self.dataset.sales.Country.unique() if c),
                        value='Tất cả quốc gia',label='Thị trường',on_change=self.change_country,with_input=True).props('outlined dense options-dense').style('min-width:190px')
                self.source_label = ui.label(self.scope()).classes('sm-filter-hint')
            self.content = ui.element('div').classes('sm-content')
            ui.label('SaleMate · Số liệu theo nguồn và kỳ đang chọn · Các đề xuất hỗ trợ người bán ra quyết định.').classes('sm-foot')
        self.render()

    def scope(self):
        frame = filter_sales(self.dataset, self.days, self.country)
        if frame.empty:
            return 'Không có giao dịch trong bộ lọc'
        return f"{frame.InvoiceDate.min():%d/%m/%Y} – {frame.InvoiceDate.max():%d/%m/%Y} · {self.country or 'Tất cả quốc gia'} · {self.dataset.currency}"

    def change_days(self, e):
        self.days = int(e.value) or None
        self.source_label.set_text(self.scope())
        self.render()

    def change_country(self, e):
        self.country = None if e.value == 'Tất cả quốc gia' else e.value
        self.source_label.set_text(self.scope())
        self.render()

    def go(self, page):
        self.page = page
        self.render()

    def render(self):
        self.page_breadcrumb.set_text(next(label for key,label,_ in PAGES if key==self.page))
        self.filters.set_visibility(self.page in {'overview','products','actions'})
        for key, button in self.nav_buttons.items():
            button.classes(add='active' if key == self.page else '', remove='' if key == self.page else 'active')
        self.content.clear()
        with self.content:
            if self.busy:
                with ui.row().classes('sm-busy gap-4'):
                    ui.spinner(size='26px', color='primary')
                    ui.label('Đang tính trên dữ liệu. Bạn có thể chuyển trang; kết quả sẽ được lưu khi hoàn thành.').classes('sm-muted')
            getattr(self, 'render_' + self.page)()

    def render_overview(self):
        self.heading('TỔNG QUAN KINH DOANH', 'Tổng quan bán hàng',
                     'Theo dõi hiệu quả sản phẩm và những cơ hội bán hàng từ dữ liệu của bạn.')
        df, kpis, products = self.snapshot()
        previous_kpis = None
        if self.days:
            _, previous, comparison = period_comparison(self.dataset,self.days,self.country)
            if comparison['comparable'] and not previous.empty:
                previous_kpis = compute_kpis(previous,self.dataset.currency)
        def change(key):
            before = previous_kpis.get(key,0) if previous_kpis else 0
            return (kpis[key]-before)/before if before else None
        comparison_note = f'So với {self.days} ngày trước' if previous_kpis else 'Trong phạm vi dữ liệu đang chọn'
        with ui.element('div').classes('sm-grid4'):
            self.metric('Doanh thu gộp hàng hóa',money(kpis['gross_product_sales'],self.dataset.currency,True),'payments',comparison_note,change('gross_product_sales'))
            self.metric('Hóa đơn có hàng hóa',fmt(kpis['orders']),'receipt_long',comparison_note,change('orders'))
            self.metric('Sản lượng bán',fmt(kpis['units']),'inventory_2',comparison_note,change('units'))
            self.metric('Giá trị hàng hóa / đơn',money(kpis['aov'],self.dataset.currency),'shopping_bag',comparison_note,change('aov'))
        if df.empty:
            self.note('Chưa có dữ liệu trong bộ lọc. Hãy chọn kỳ hoặc quốc gia khác.')
            return
        daily = df.groupby(df.InvoiceDate.dt.normalize()).LineRevenue.sum()
        daily = daily.reindex(pd.date_range(daily.index.min(),daily.index.max()),fill_value=0)
        with ui.element('div').classes('sm-grid2'):
            with ui.column().classes('sm-card sm-chart-panel'):
                with ui.element('div').classes('sm-panel-head'):
                    with ui.column().classes('gap-0'):
                        ui.label('Xu hướng doanh thu').classes('sm-card-title')
                        ui.label('Doanh thu gộp hàng hóa theo ngày · '+self.dataset.currency).classes('sm-panel-subtitle')
                    ui.badge('DOANH THU',color='blue-1',text_color='indigo-8')
                ui.echart({'color':['#5275ed'],'tooltip':{'trigger':'axis','backgroundColor':'#fff','borderColor':'#e3e9f4'},
                    'grid':{'left':58,'right':12,'top':16,'bottom':30},
                    'xAxis':{'type':'category','boundaryGap':False,'data':[d.strftime('%d/%m') for d in daily.index],
                        'axisLine':{'lineStyle':{'color':'#e8edf5'}},'axisTick':{'show':False},'axisLabel':{'color':'#96a1b2','fontSize':10,'hideOverlap':True}},
                    'yAxis':{'type':'value','splitLine':{'lineStyle':{'color':'#edf1f7','type':'dashed'}},
                        'axisLabel':{'color':'#96a1b2','fontSize':10}},
                    'series':[{'name':'Doanh thu','type':'line','data':[round(float(x),3) for x in daily.values],
                        'smooth':.25,'symbol':'none','lineStyle':{'width':3},
                        'areaStyle':{'color':{'type':'linear','x':0,'y':0,'x2':0,'y2':1,
                            'colorStops':[{'offset':0,'color':'rgba(82,117,237,0.21)'},{'offset':1,'color':'rgba(82,117,237,0.01)'}]}}}]
                }).classes('w-full').style('height:235px')
                ui.label('Doanh thu chưa trừ hủy / điều chỉnh. Kỳ phân tích được tính đến ngày cuối trong nguồn.').classes('sm-chart-insight')
            with ui.column().classes('sm-card sm-chart-panel'):
                with ui.column().classes('gap-0'):
                    ui.label('Cơ cấu đóng góp doanh thu').classes('sm-card-title')
                    ui.label('Phân nhóm ABC trong kỳ đang chọn').classes('sm-panel-subtitle')
                abc = products.groupby('ABC').TotalRevenue.sum()
                colors = {'A':'#5e7ce9','B':'#66b5a0','C':'#aa91cd'}
                ui.echart({'color':list(colors.values()),'tooltip':{'trigger':'item','formatter':'{b}: {d}%'},
                    'title':{'text':fmt(kpis['skus']),'subtext':'sản phẩm','left':'center','top':'34%',
                        'textStyle':{'fontSize':25,'fontWeight':700,'color':'#33425a'},
                        'subtextStyle':{'fontSize':11,'color':'#93a0b3'}},
                    'series':[{'type':'pie','radius':['65%','83%'],'center':['50%','49%'],
                        'label':{'show':False},'itemStyle':{'borderWidth':3,'borderColor':'white','borderRadius':4},
                        'data':[{'name':'Nhóm '+a,'value':float(abc.get(a,0))} for a in colors]}]
                }).classes('w-full').style('height:176px')
                with ui.element('div').classes('sm-legend'):
                    for group,caption in [('A','Đóng góp cao'),('B','Đóng góp tiếp theo'),('C','Phần còn lại')]:
                        with ui.element('div').classes('sm-legend-row'):
                            ui.element('span').classes('sm-legend-color').style('background:'+colors[group])
                            ui.label('Nhóm '+group+' · '+caption).classes('sm-legend-name')
                            ui.label(percent(float(abc.get(group,0))/kpis['gross_product_sales'])).classes('sm-legend-value')
        actions = make_actions(self.dataset,self.days or 28,self.country)
        with ui.element('div').classes('sm-grid2'):
            with ui.column().classes('sm-card gap-4'):
                with ui.element('div').classes('sm-panel-head'):
                    with ui.column().classes('gap-0'):
                        ui.label('Sản phẩm đóng góp cao').classes('sm-card-title')
                        ui.label('Năm sản phẩm dẫn đầu theo doanh thu').classes('sm-panel-subtitle')
                    ui.button('Xem tất cả',icon='arrow_forward',on_click=lambda:self.go('products')).props('flat dense no-caps color=primary')
                self.product_table(products.head(5),pagination=5)
            with ui.column().classes('sm-card gap-2'):
                with ui.element('div').classes('sm-panel-head'):
                    with ui.column().classes('gap-0'):
                        ui.label('Việc nên ưu tiên').classes('sm-card-title')
                        ui.label(f'Từ {self.days or 28} ngày cuối và kỳ trước').classes('sm-panel-subtitle')
                    ui.icon('tips_and_updates',size='20px',color='amber-7')
                for action in actions[:3]:
                    with ui.element('div').classes('sm-action-preview'):
                        with ui.element('div').classes('sm-action-symbol'):
                            ui.icon('trending_down' if action['type']=='review_decline' else 'lightbulb_outline',size='18px')
                        with ui.element('div').classes('sm-action-copy'):
                            ui.label(action['title']).classes('sm-action-title')
                            ui.label(action['reason']).classes('sm-preview-text')
                if not actions:
                    ui.label('Chưa có đề xuất đủ điều kiện. Hãy mở rộng phạm vi phân tích.').classes('sm-muted')
                ui.button('Xem hành động bán hàng',icon='arrow_forward',on_click=lambda:self.go('actions')).props('flat dense no-caps color=primary').classes('w-full mt-2')
        with ui.element('div').classes('sm-insight'):
            with ui.element('div').classes('sm-insight-icon'):
                ui.icon('auto_awesome',size='20px')
            with ui.column().classes('gap-0 grow'):
                ui.label('Khám phá cơ hội bán kèm từ lịch sử đơn hàng').classes('sm-insight-title')
                ui.label('Xem các cặp thường được mua chung và thử gợi ý ngay trong giỏ hàng demo.').classes('sm-insight-text')
            ui.button('Khám phá',icon='arrow_forward',on_click=lambda:self.go('recommend')).props('outline no-caps color=primary')

    def product_table(self, products, pagination=12):
        rows = [{'sku':str(r.StockCode),'name':str(r.Description),'revenue':float(r.TotalRevenue),
                 'revenue_text':money(r.TotalRevenue,self.dataset.currency),'units':int(r.TotalQuantity),
                 'orders':int(r.OrderCount),'abc':r.ABC,'share':percent(r.RevenueShare)} for r in products.itertuples()]
        for row in rows:
            visual=product_visual(row['name'],row['sku'])
            row.update(icon=visual['icon'],color=visual['color'],bg=visual['bg'],
                       display_name=row['name'].capitalize() if row['name'].isupper() else row['name'])
        cols = [{'name':'name','label':'Sản phẩm','field':'name','align':'left'},
                {'name':'revenue','label':'Doanh thu','field':'revenue','sortable':True},
                {'name':'units','label':'SL bán','field':'units','sortable':True},
                {'name':'abc','label':'ABC','field':'abc','sortable':True}]
        table = ui.table(columns=cols, rows=rows, row_key='sku', pagination=pagination).classes('sm-table')
        table.add_slot('body-cell-name', '''<q-td :props="props"><div class="sm-product-cell"><span class="sm-product-thumb" :style="{background:props.row.bg,color:props.row.color}"><q-icon :name="props.row.icon" size="21px"/></span><div><q-btn flat dense no-caps color="primary" @click="$parent.$emit('open-product',props.row.sku)"><span class="sm-product-name">{{ props.row.display_name }}</span><q-tooltip>{{ props.row.name }}</q-tooltip></q-btn><div class="sm-product-code">{{ props.row.sku }}</div></div></div></q-td>''')
        table.add_slot('body-cell-revenue', '<q-td :props="props">{{ props.row.revenue_text }}</q-td>')
        table.add_slot('body-cell-abc', '''<q-td :props="props"><q-badge :color="props.value==='A'?'blue-1':props.value==='B'?'teal-1':'deep-purple-1'" :text-color="props.value==='A'?'indigo-7':props.value==='B'?'teal-7':'deep-purple-5'">{{ props.value }}</q-badge></q-td>''')
        table.on('open-product', lambda e:self.show_product(str(e.args)))
        return table

    def render_products(self):
        self.heading('DANH MỤC SẢN PHẨM', 'Phân tích sản phẩm', 'Tra cứu theo tên hoặc mã. Bấm tên sản phẩm để xem chi tiết.')
        _, _, products = self.snapshot()
        self.note('ABC xếp mức đóng góp doanh thu trong bộ lọc hiện tại. Nhóm C chưa đủ căn cứ để kết luận sản phẩm kém hiệu quả.')
        with ui.column().classes('sm-card gap-3'):
            with ui.row().classes('w-full gap-3'):
                search = ui.input('Tìm tên hoặc mã sản phẩm', placeholder='Ví dụ: T-LIGHT hoặc 85123A').props('outlined dense clearable').classes('grow')
                abc = ui.select(['Tất cả','A','B','C'], value='Tất cả', label='Nhóm ABC').props('outlined dense').style('min-width:140px')
                ui.button('Xuất bảng CSV', icon='download', on_click=lambda:ui.download(
                    retail.product_csv(products[products.StockCode.isin([r['sku'] for r in table.rows])]),
                    'salemate_san_pham.csv')).props('outline no-caps color=primary')
            table = self.product_table(products)
            all_rows = list(table.rows)
            def filter_products():
                query = plain(search.value or '').strip()
                table.rows = [r for r in all_rows
                              if (abc.value == 'Tất cả' or r['abc'] == abc.value)
                              and query in plain(r['name'] + ' ' + r['sku'])]
            search.on_value_change(lambda _:filter_products())
            abc.on_value_change(lambda _:filter_products())

    def show_product(self, sku):
        source = self.catalog[self.catalog.StockCode.eq(sku)]
        if source.empty:
            ui.notify('Sản phẩm không có trong nguồn hiện tại.', type='warning'); return
        row = source.iloc[0]
        with ui.dialog() as dialog, ui.card().classes('sm-card').style('width:720px;max-width:94vw'):
            with ui.row().classes('sm-row'):
                ui.label('CHI TIẾT SẢN PHẨM').classes('sm-kicker')
                ui.button(icon='close', on_click=dialog.close).props('flat round dense')
            ui.label(row.Description).style('font-size:22px;font-weight:700')
            ui.label(f'Mã {sku} · Thống kê toàn bộ nguồn đang nạp').classes('sm-muted')
            with ui.row().classes('gap-6 w-full'):
                ui.label(money(row.TotalRevenue,self.dataset.currency)).classes('sm-stat')
                ui.label(f'{fmt(row.TotalQuantity)} đơn vị · {fmt(row.OrderCount)} hóa đơn · ABC {row.ABC}').classes('sm-muted')
            hist = self.dataset.sales[self.dataset.sales.StockCode.eq(sku)]
            series = hist.groupby(hist.InvoiceDate.dt.to_period('M')).Quantity.sum()
            ui.echart({'color':['#3c64ed'],'tooltip':{'trigger':'axis'},'grid':{'left':50,'right':15,'top':15,'bottom':35},
                'xAxis':{'type':'category','data':[str(m) for m in series.index]},'yAxis':{'type':'value'},
                'series':[{'type':'bar','data':[int(x) for x in series.values],'barMaxWidth':25}]}).classes('w-full h-48')
            with ui.row().classes('gap-3'):
                ui.button('Thêm vào giỏ demo', icon='add_shopping_cart', on_click=lambda:(self.add_cart(sku),dialog.close())).props('unelevated no-caps color=primary')
                ui.button('Xem dự báo', icon='trending_up', on_click=lambda:(dialog.close(),self.choose_forecast(sku))).props('outline no-caps color=primary')
        dialog.open()

    def choose_forecast(self, sku):
        self.sku = sku
        self.forecast = self.store.get_result(self.dataset.dataset_id, forecast_key(sku))
        self.go('forecast')

    # TUẦN 5–6 — Danh sách việc có căn cứ và trạng thái được lưu SQLite.
    def render_actions(self):
        days = self.days or 28
        self.heading('KHUYẾN NGHỊ CHO NGƯỜI BÁN', 'Hành động bán hàng',
                     f'Đề xuất từ {days} ngày cuối và kỳ trước cùng độ dài. Trạng thái được lưu trên máy.')
        actions = make_actions(self.dataset, days, self.country)
        self.action_ids = [a['id'] for a in actions]
        saved = self.store.get_actions(self.dataset.dataset_id)
        done = sum(saved.get(a['id'], {}).get('status') == 'Hoàn thành' for a in actions)
        with ui.element('div').classes('sm-grid3'):
            self.metric('Việc có căn cứ', str(len(actions)), 'fact_check', f'{days} ngày cuối trong nguồn')
            self.actions_done_label = self.metric('Đã ghi hoàn thành', str(done), 'done_all', 'Trạng thái công việc, chưa phải kết quả kinh doanh')
            self.metric('Cần rà soát giảm bán', str(sum(a['type']=='review_decline' for a in actions)), 'manage_search', 'Đủ điều kiện so sánh và số đơn tối thiểu')
        if not actions:
            self.note('Chưa có đề xuất đủ điều kiện trong phạm vi này. Bạn có thể mở rộng kỳ hoặc thị trường.')
        with ui.element('div').classes('sm-actions-grid'):
            for action in actions:
                state = saved.get(action['id'], {})
                with ui.column().classes('sm-action gap-3'):
                    with ui.row().classes('sm-row'):
                        with ui.row().classes('items-center gap-2'):
                            ui.badge('Ưu tiên ' + action['priority'], color='amber-1' if action['priority']=='Cao' else 'teal-1', text_color='brown-8' if action['priority']=='Cao' else 'teal-9')
                            ui.label(action['title']).classes('sm-card-title')
                        ui.button(action['sku'], on_click=lambda sku=action['sku']:self.show_product(sku)).props('flat dense no-caps color=primary')
                    ui.label(action['reason']).classes('sm-muted')
                    with ui.row().classes('w-full gap-3 items-start'):
                        status = ui.select(list(ACTION_STATUSES), value=state.get('status','Chưa xử lý'), label='Trạng thái').props('outlined dense').style('min-width:185px')
                        note = ui.input('Ghi chú thực hiện', value=state.get('note',''), placeholder='Ai làm, kiểm tra điều gì, kết quả ghi nhận…').props('outlined dense maxlength=2000').classes('grow')
                        ui.button('Lưu', icon='save', on_click=lambda a=action,s=status,n=note:self.save_action(a,s.value,n.value)).props('unelevated no-caps color=primary')
   #                 with ui.expansion('Xem bằng chứng và khoảng thời gian', icon='analytics').classes('w-full'):
    #                    ui.label(json.dumps(action['evidence'],ensure_ascii=False,indent=2)).style('font-family:monospace;white-space:pre-wrap;font-size:12px')

                    with ui.expansion('Xem số liệu làm căn cứ đề xuất', icon='analytics').classes('w-full'):
                        e = action['evidence']
                        currency = e['currency']
                        date = lambda d: pd.Timestamp(d).strftime('%d/%m/%Y')

                        ui.label(f"Thị trường: {e['country']} | {e['days']} ngày mỗi kỳ")

                        if 'previous_revenue' in e:
                            rows = [
                                {
                                    'metric': 'Thời gian',
                                    'before': date(e['previous_start']) + ' - ' + date(e['previous_end']),
                                    'now': date(e['current_start']) + ' - ' + date(e['current_end'])
                                },
                                {
                                    'metric': 'Doanh thu',
                                    'before': money(e['previous_revenue'], currency),
                                    'now': money(e['current_revenue'], currency)
                                },
                                {
                                    'metric': 'Số đơn hàng',
                                    'before': e['previous_orders'],
                                    'now': e['current_orders']
                                },
                            ]

                            ui.table(columns=[
                                {'name': 'metric', 'label': 'Chỉ tiêu', 'field': 'metric', 'align': 'left'},
                                {'name': 'before', 'label': 'Kỳ trước', 'field': 'before'},
                                {'name': 'now', 'label': 'Kỳ hiện tại', 'field': 'now'},
                            ], rows=rows, row_key='metric').classes('w-full sm-table')

                            ui.label('Biến động doanh thu: ' + percent(e['change_ratio'])).classes('font-bold')
                            ui.label('Chênh lệch doanh thu: ' + money(e['current_revenue'] - e['previous_revenue'], currency))

                        else:
                            ui.label('Thời gian: ' + date(e['current_start']) + ' - ' + date(e['current_end']))
                            ui.label('Doanh thu: ' + money(e['revenue'], currency))
                            ui.label('Tỷ trọng doanh thu: ' + percent(e['share']))
                            ui.label('Số đơn hàng: ' + fmt(e['orders']))


    def save_action(self, action, status, note):
        self.store.set_action(self.dataset.dataset_id, action['id'], status, note or '')
        self.store.record_event(self.dataset.dataset_id, 'action_status_changed', {'id':action['id'],'status':status})
        if self.page == 'actions':
            saved = self.store.get_actions(self.dataset.dataset_id)
            self.actions_done_label.set_text(str(sum(saved.get(i, {}).get('status') == 'Hoàn thành' for i in self.action_ids)))
        ui.notify('Đã lưu trạng thái và ghi chú.', type='positive')

    # TUẦN 5–6 — FP-Growth chạy thật; kết quả giữ riêng theo phiên bản dữ liệu.
    async def train_recommender(self):
        if self.busy:
            ui.notify('Một phép tính đang chạy. Vui lòng chờ hoàn thành.', type='warning'); return
        dataset = self.dataset
        self.busy = True
        self.render()
        try:
            result = await asyncio.to_thread(models.build_recommender, dataset.sales)
            self.store.save_result(dataset.dataset_id, REC_KEY, result)
            if self.dataset.dataset_id == dataset.dataset_id:
                self.rec = result
            ui.notify('Đã huấn luyện, đánh giá và lưu gợi ý mua kèm.', type='positive')
        except Exception as exc:
            ui.notify('Chưa tính được gợi ý: ' + str(exc)[:350], type='negative', timeout=8000)
        finally:
            self.busy = False
            self.render()

    def render_recommend(self):
        self.heading('KHÁM PHÁ GIỎ HÀNG', 'Gợi ý mua kèm',
                     'FP-Growth học từ hóa đơn lịch sử; gợi ý được giải thích bằng số liệu mua chung.')
        with ui.row().classes('sm-row flex-wrap'):
            ui.button('Huấn luyện & đánh giá', icon='play_circle', on_click=self.train_recommender).props('unelevated no-caps color=primary').set_enabled(not self.busy)
            ui.label('Phạm vi: toàn bộ nguồn đang nạp; tối đa 500 SKU phổ biến để khai phá.').classes('sm-muted')
        if not self.rec:
            self.note('Bấm Huấn luyện & đánh giá để chạy thuật toán lần đầu. Kết quả được lưu SQLite và dùng lại khi mở ứng dụng.')
            return
        evaluation = self.rec['evaluation']
        with ui.element('div').classes('sm-grid4'):
            self.metric('Tỷ lệ gợi ý đúng (Top 3)', percent(evaluation.get('hit_at_3')), 'target', f"{fmt(evaluation.get('n_eval',0))} hóa đơn có thể đánh giá")
            self.metric('Gợi ý phổ biến để so sánh', percent(evaluation.get('popularity_hit_at_3')), 'leaderboard', 'Cùng tập kiểm tra, cùng cách ẩn sản phẩm')
            self.metric('Có luật phù hợp giỏ', percent(evaluation.get('rule_coverage')), 'hub', 'Độ bao phủ luật trên bài kiểm tra')
            self.metric('Luật hiện dùng', fmt(len(self.rec['rules'])), 'account_tree', 'Được học lại từ toàn bộ lịch sử')
        self.note('Bài kiểm tra ẩn một sản phẩm khỏi hóa đơn để xem Top 3 có tìm lại được không. Hit@3 không phải tỷ lệ tăng doanh thu. Luật đang hiển thị học từ toàn bộ nguồn; điểm kiểm tra dùng mô hình chỉ học dữ liệu quá khứ.')
        with ui.expansion('Cách chia thời gian và đọc các chỉ số', icon='science').classes('sm-card'):
            for text in evaluation.get('limitations', []) + self.rec.get('limitations', []):
                ui.label('• '+str(text)).classes('sm-muted')
            rows = [{'phase':'Huấn luyện','orders':evaluation.get('train_invoices'),'time':'Đến '+str(evaluation.get('train_end'))},
                    {'phase':'Chọn ngưỡng','orders':evaluation.get('validation_invoices'),'time':str(evaluation.get('validation_start'))+' → '+str(evaluation.get('validation_end'))},
                    {'phase':'Kiểm tra cuối','orders':evaluation.get('test_invoices'),'time':str(evaluation.get('test_start'))+' → '+str(evaluation.get('test_end'))}]
            ui.table(columns=[{'name':'phase','field':'phase','label':'Tập','align':'left'},
                              {'name':'orders','field':'orders','label':'Hóa đơn'},
                              {'name':'time','field':'time','label':'Thời gian','align':'left'}],rows=rows,row_key='phase').classes('sm-table')
        seen, rules = set(), []
        for rule in self.rec['rules']:
            pair = frozenset((rule['antecedent'],rule['consequent']))
            if pair not in seen:
                rules.append(rule); seen.add(pair)
            if len(rules) >= 18:
                break
        if not rules:
            self.note('Chưa có cặp đủ ngưỡng. Cửa hàng vẫn có thể gợi ý các sản phẩm phổ biến, kèm nhãn nguồn gợi ý.')
        with ui.element('div').classes('sm-grid3'):
            for rule in rules:
                a,b = rule['antecedent'],rule['consequent']
                with ui.column().classes('sm-rule gap-3'):
                    with ui.element('div').classes('sm-rule-art'):
                        ui.html(product_visual(self.names.get(a,a),a)['svg']).style('width:43%')
                        ui.icon('add',size='20px').style('color:#a5afbf')
                        ui.html(product_visual(self.names.get(b,b),b)['svg']).style('width:43%')
                    ui.badge('MUA KÈM TỪ LỊCH SỬ', color='blue-1',text_color='indigo-7')
                    ui.label(self.names.get(a,a)).classes('sm-action-title').style('min-height:34px')
                    ui.label('+ '+self.names.get(b,b)).classes('sm-action-title').style('min-height:34px')
                    ui.label(f"{fmt(rule['pair_count'])} đơn mua chung · Support {percent(rule['support'])}").classes('sm-muted')
                    with ui.row().classes('sm-row'):
                        ui.label('Confidence '+percent(rule['confidence'])).style('font-size:12px;color:#3c64ed')
                        ui.label('Lift '+fmt(rule['lift'],2)).style('font-size:12px;font-weight:600')
                    ui.button('Thử trong giỏ hàng', icon='shopping_bag', on_click=lambda sku=a:self.try_pair(sku)).props('outline no-caps color=primary').classes('w-full')
        ui.button('Xuất kết quả mô hình', icon='download', on_click=lambda:ui.download(json_bytes(self.rec),'salemate_mua_kem.json')).props('flat no-caps color=primary')

    def try_pair(self, sku):
        self.cart = {sku:1}
        self.store.record_event(self.dataset.dataset_id,'cross_sell_trial',{'sku':sku})
        self.go('shop')

    # TUẦN 7–8 — Dự báo theo thời gian, so với hai phương pháp đơn giản.
    async def train_forecast(self):
        if self.busy:
            ui.notify('Một phép tính đang chạy. Vui lòng chờ hoàn thành.', type='warning'); return
        dataset, sku = self.dataset, self.sku
        if not sku:
            return
        self.busy = True; self.render()
        try:
            result = await asyncio.to_thread(models.forecast_product, dataset.sales, sku)
            self.store.save_result(dataset.dataset_id, forecast_key(sku), result)
            if self.dataset.dataset_id == dataset.dataset_id and self.sku == sku:
                self.forecast = result
            ui.notify('Đã tính dự báo và sai số theo thời gian.', type='positive')
        except Exception as exc:
            ui.notify('Chưa tính được dự báo: '+str(exc)[:350],type='negative',timeout=8000)
        finally:
            self.busy = False; self.render()

    def change_forecast_sku(self, e):
        if not e.value:
            return
        self.sku = str(e.value)
        self.forecast = self.store.get_result(self.dataset.dataset_id, forecast_key(self.sku))
        self.render()

    def render_forecast(self):
        self.heading('DỰ BÁO LƯỢNG BÁN', 'Dự báo lượng bán',
                     'So sánh Random Forest, tuần gần nhất và trung bình 4 tuần trên các mốc thời gian tách biệt.')
        with ui.row().classes('w-full gap-3 items-center'):
            ui.select({sku:f'{sku} · {name}' for sku,name in self.names.items()},
                      value=self.sku, label='Sản phẩm cần dự báo',with_input=True,on_change=self.change_forecast_sku).props('outlined dense options-dense').classes('grow').style('min-width:230px')
            ui.button('Tính dự báo', icon='play_circle',on_click=self.train_forecast).props('unelevated no-caps color=primary').set_enabled(not self.busy)
        self.note('Dùng toàn bộ lịch sử của SKU trong nguồn. Tuần bắt đầu vào thứ Hai; tuần đầu/cuối chưa đủ được tách. Dự báo lượng bán quan sát được, chưa tính tồn kho hoặc nhu cầu bị mất do hết hàng.')
        f = self.forecast
        if not f:
            self.note('Chọn sản phẩm rồi bấm Tính dự báo. Mô hình được huấn luyện ngay trên máy bạn và lưu lại kết quả.'); return
       # for warning in f.get('warnings',[]):
        with ui.expansion('Lưu ý về kết quả dự báo').classes('w-full'):
            for warning in f.get('warnings',[]):
                self.note(warning,True)
        #    self.note(warning,True)
        future = f.get('future')
        with ui.element('div').classes('sm-grid3'):
            self.metric('Lượng bán ước tính', fmt(future['quantity'],1)+' đơn vị' if future else 'Chưa đủ lịch sử', 'inventory',
                        'Tuần bắt đầu '+future['week'] if future else 'Cần thêm tuần hoàn chỉnh')
            self.metric('Phương pháp được chọn', MODEL_NAMES.get(f.get('selected_model'),'Chưa đủ dữ liệu'), 'model_training', 'Chọn theo sai số tập validation, trước tập test')
            self.metric('Tuần hoàn chỉnh', str(f['metadata']['complete_weeks']), 'calendar_month', 'Random Forest cần ít nhất 32 tuần')
        with ui.column().classes('sm-card gap-3'):
            ui.label('Lịch sử lượng bán và tuần dự báo').classes('sm-card-title')
            hist = f['history'][-36:]
            labels = [h['week'] for h in hist] + ([future['week']] if future else [])
            actual = [h['qty'] for h in hist] + ([None] if future else [])
            predictions = [None] * len(hist) + ([future['quantity']] if future else [])
            ui.echart({'color':['#3c64ed','#dfaa4c'],'tooltip':{'trigger':'axis'},
                'legend':{'bottom':0},'grid':{'left':60,'right':20,'top':20,'bottom':70},
                'xAxis':{'type':'category','data':labels,'axisLabel':{'rotate':25}},'yAxis':{'type':'value','name':'Đơn vị'},
                'series':[{'name':'Đã bán','type':'line','data':actual,'symbol':'none','lineStyle':{'width':3}},
                          {'name':'Dự báo','type':'bar','data':predictions,'barWidth':20}]}).classes('w-full h-80')
        rows=[]
        for model in ['naive','mean4','random_forest']:
            val=f['metrics'].get('validation',{}).get(model,{})
            test=f['metrics'].get('test',{}).get(model,{})
            rows.append({'model':MODEL_NAMES[model]+(' ✓' if f.get('selected_model')==model else ''),
                'val_mae':fmt(val.get('mae'),2),'test_mae':fmt(test.get('mae'),2),'test_wape':percent(test.get('wape'))})
        with ui.column().classes('sm-card gap-3'):
            ui.label('Sai số trên các tuần chưa dùng để chọn phương pháp').classes('sm-card-title')
            ui.table(columns=[{'name':'model','field':'model','label':'Phương pháp','align':'left'},
                {'name':'val_mae','field':'val_mae','label':'MAE validation'},
                {'name':'test_mae','field':'test_mae','label':'MAE test'},
                {'name':'test_wape','field':'test_wape','label':'WAPE test'}],rows=rows,row_key='model').classes('sm-table')
            ui.label('MAE: sai lệch tuyệt đối trung bình, đơn vị sản phẩm. WAPE: tổng sai lệch tuyệt đối / tổng lượng bán thực tế. Thấp hơn là tốt hơn; WAPE có thể vượt 100%.').classes('sm-muted')
            self.note('Khi phương pháp đơn giản tốt hơn trên validation, hệ thống sử dụng phương pháp đó. Đánh giá test được giữ riêng; chưa có khoảng dự báo xác suất.')
            with ui.expansion('Các mốc thời gian và dự đoán kiểm tra',icon='science').classes('w-full'):
                ui.label(json.dumps(f['metadata'],ensure_ascii=False,indent=2)).style('white-space:pre-wrap;font-family:monospace;font-size:12px')
                if f['predictions_test']:
                    ui.table(rows=f['predictions_test'],row_key='week',pagination=6).classes('sm-table')
        ui.button('Xuất kết quả dự báo',icon='download',on_click=lambda:ui.download(json_bytes(f),'salemate_du_bao_'+self.sku+'.json')).props('flat no-caps color=primary')

    # TUẦN 6 — Luồng khách hàng, giỏ hàng và đơn thử nghiệm được tách khỏi nguồn.
    def add_cart(self, sku, from_recommendation=False):
        if sku not in self.names:
            ui.notify('Không có sản phẩm trong nguồn hiện tại.',type='warning'); return
        self.cart[sku] = min(self.cart.get(sku,0)+1,999)
        self.store.record_event(self.dataset.dataset_id,
            'recommendation_click' if from_recommendation else 'add_to_cart',{'sku':sku})
        ui.notify('Đã thêm vào giỏ demo.',type='positive',timeout=1400)
        if self.page == 'shop':
            self.render()

    def change_cart(self, sku, delta):
        qty = self.cart.get(sku,0) + delta
        if qty <= 0:
            self.cart.pop(sku,None)
        else:
            self.cart[sku] = min(qty,999)
        self.render()

    def set_shop_search(self, text):
        self.shop_search = (text or '').strip()
        self.shop_page = 1
        self.render()

    def render_shop(self):
        self.heading('TRẢI NGHIỆM KHÁCH HÀNG', 'Cửa hàng demo',
                     'Thêm sản phẩm vào giỏ để xem gợi ý từ lịch sử mua chung. Không có thanh toán thật.')
        self.note('Giá demo là trung vị đơn giá lịch sử. Đơn thử được lưu riêng. Hình vẽ minh họa nhóm hàng, không phải ảnh sản phẩm thật.')
        with ui.element('div').classes('sm-shop-layout'):
            with ui.column().classes('w-full gap-4'):
                with ui.element('div').classes('sm-shop-banner'):
                    with ui.element('div'):
                        ui.html('<h3>Một lựa chọn nhỏ.<br>Thêm một gợi ý phù hợp.</h3><p>Khám phá danh mục và trải nghiệm giỏ hàng thông minh.</p>')
                    ui.html(product_visual('giftbox','salemate-banner')['svg']).style('width:120px;flex-shrink:0;transform:rotate(-7deg);margin:-15px -8px -15px 0')
                with ui.row().classes('w-full gap-2'):
                    search = ui.input('Tìm sản phẩm',value=self.shop_search,placeholder='Tên hoặc mã sản phẩm').props('outlined dense clearable').classes('grow')
                    search.on('keydown.enter',lambda:self.set_shop_search(search.value))
                    ui.button('Tìm',icon='search',on_click=lambda:self.set_shop_search(search.value)).props('unelevated no-caps color=primary')
                catalog = self.catalog
                if self.shop_search:
                    mask=catalog.Description.str.contains(self.shop_search,case=False,regex=False)|catalog.StockCode.str.contains(self.shop_search,case=False,regex=False)
                    catalog=catalog[mask]
                pages=max(1,math.ceil(len(catalog)/12))
                self.shop_page=min(self.shop_page,pages)
                ui.label(f'{fmt(len(catalog))} sản phẩm · Trang {self.shop_page}/{pages}').classes('sm-muted')
                with ui.element('div').classes('sm-catalog'):
                    for row in catalog.iloc[(self.shop_page-1)*12:self.shop_page*12].itertuples():
                        sku=str(row.StockCode)
                        with ui.column().classes('sm-card sm-shop-product'):
                            ui.html(product_visual(row.Description,sku)['svg']).classes('sm-art')
                            ui.label(row.Description.capitalize() if row.Description.isupper() else row.Description).classes('sm-product-name').tooltip(row.Description)
                            ui.label('SKU '+sku).classes('sm-product-code')
                            with ui.row(wrap=False).classes('sm-row'):
                                ui.label(price_text(float(self.prices[sku]),self.dataset.currency)).classes('sm-price')
                                ui.button(icon='add',on_click=lambda s=sku:self.add_cart(s)).props('flat round dense color=primary').tooltip('Thêm vào giỏ')
                with ui.row().classes('sm-row'):
                    ui.button('Trang trước',icon='chevron_left',on_click=lambda:self.paginate_shop(-1)).props('flat no-caps color=primary').set_enabled(self.shop_page>1)
                    ui.button('Trang sau',icon='chevron_right',on_click=lambda:self.paginate_shop(1)).props('flat no-caps color=primary').set_enabled(self.shop_page<pages)
            with ui.element('div').classes('sm-cart-column'):
                with ui.column().classes('sm-card gap-4'):
                    with ui.row().classes('sm-row'):
                        ui.label('Giỏ hàng của bạn').classes('sm-card-title')
                        ui.badge(str(sum(self.cart.values())),color='primary')
                    if not self.cart:
                        with ui.element('div').classes('sm-empty'):
                            ui.icon('shopping_bag',size='42px').style('color:#b2bfd3')
                            ui.label('Giỏ hàng đang trống').style('font-size:14px;font-weight:600;color:#7a8ba4')
                            ui.label('Chọn một sản phẩm để bắt đầu.').classes('sm-muted')
                    total=0.0
                    for sku,qty in list(self.cart.items()):
                        price=float(self.prices[sku]); total+=qty*price
                        with ui.column().classes('w-full gap-1'):
                            ui.label(self.names[sku]).style('font-size:12px;font-weight:600')
                            with ui.row().classes('sm-row'):
                                with ui.row().classes('items-center gap-1'):
                                    ui.button(icon='remove',on_click=lambda s=sku:self.change_cart(s,-1)).props('flat round dense size=sm')
                                    ui.label(str(qty)).style('min-width:22px;text-align:center')
                                    ui.button(icon='add',on_click=lambda s=sku:self.change_cart(s,1)).props('flat round dense size=sm')
                                ui.label(price_text(qty*price,self.dataset.currency)).style('font-size:13px;font-weight:650')
                            ui.separator()
                    with ui.row().classes('sm-row'):
                        ui.label('Tổng giỏ demo').classes('sm-muted')
                        ui.label(price_text(total,self.dataset.currency)).classes('sm-price')
                    ui.button('Tạo đơn demo',icon='check_circle',on_click=self.checkout).props('unelevated no-caps color=primary').classes('w-full').set_enabled(bool(self.cart))
                    ui.label('Giỏ thuộc phiên đang mở. Lịch sử đơn đã tạo được lưu trên máy.').classes('sm-muted').style('font-size:11px')
                with ui.column().classes('sm-card gap-3'):
                    ui.label('Có thể bạn muốn mua cùng').classes('sm-card-title')
                    if self.rec:
                        recommendations=models.recommend(list(self.cart),self.rec,k=3)
                    else:
                        recommendations=[{'sku':str(r.StockCode),'reason':'Phổ biến theo số hóa đơn trong toàn bộ nguồn; chưa huấn luyện luật.', 'method':'popularity'}
                                         for r in self.catalog.sort_values('OrderCount',ascending=False).itertuples() if str(r.StockCode) not in self.cart][:3]
                    for recommendation in recommendations:
                        sku=recommendation['sku']
                        if sku not in self.names:
                            continue
                        ui.label(self.names[sku]).style('font-size:12px;font-weight:650')
                        ui.label(recommendation['reason']).classes('sm-muted').style('font-size:11px')
                        with ui.row().classes('sm-row'):
                            ui.label(price_text(float(self.prices[sku]),self.dataset.currency)).style('font-weight:600;color:#3c64ed')
                            ui.button('Thêm gợi ý',icon='add',on_click=lambda s=sku:self.add_cart(s,True)).props('flat dense no-caps color=primary')
                        ui.separator()
        orders=self.store.list_orders(self.dataset.dataset_id)
        with ui.expansion(f'Lịch sử đơn demo đã lưu ({len(orders)} gần nhất)',icon='receipt_long').classes('sm-card'):
            if orders:
                rows=[{'id':o['id'],'items':sum(i['quantity'] for i in o['items']),
                       'total':price_text(o['total'],o['currency']),
                       'created':datetime.fromisoformat(o['created_at']).astimezone(timezone(timedelta(hours=7))).strftime('%d/%m/%Y %H:%M')}
                      for o in orders]
                ui.table(columns=[{'name':'id','field':'id','label':'Mã đơn demo','align':'left'},
                    {'name':'items','field':'items','label':'Số lượng'},
                    {'name':'total','field':'total','label':'Tổng'},
                    {'name':'created','field':'created','label':'Tạo lúc (UTC+7)'}],rows=rows,row_key='id',pagination=10).classes('sm-table')
            else:
                ui.label('Chưa có đơn demo được tạo.').classes('sm-muted')

    def paginate_shop(self, delta):
        self.shop_page=max(1,self.shop_page+delta); self.render()

    def checkout(self):
        items=[{'sku':sku,'name':self.names[sku],'quantity':qty,'unit_price':float(self.prices[sku])} for sku,qty in self.cart.items()]
        try:
            order_id=self.store.create_demo_order(self.dataset.dataset_id,items,self.dataset.currency)
        except ValueError as exc:
            ui.notify(str(exc),type='negative'); return
        self.cart={}
        ui.notify('Đã lưu đơn thử nghiệm '+order_id,type='positive',timeout=5000)
        self.render()

    # TUẦN 10–12 — Nguồn, kiểm tra, xuất báo cáo và hướng dẫn bàn giao.
    def render_data(self):
        self.heading('DỮ LIỆU & KIỂM TRA', 'Quản lý dữ liệu',
                     'Xem chất lượng, nhập CSV theo cấu trúc và xuất kết quả để kiểm tra chéo.')
        q=self.dataset.quality
        with ui.element('div').classes('sm-grid4'):
            self.metric('Dòng nguồn',fmt(q['rows_read']),'table_view',self.dataset.name)
            self.metric('Dòng hàng hóa hợp lệ',fmt(q['accepted_rows']),'check_circle','Dùng cho phân tích và thuật toán')
            self.metric('Dòng được tách',fmt(q['excluded_rows']),'filter_alt','Mỗi dòng có một lý do chính')
            self.metric('Dòng trùng dư',fmt(q['exact_duplicate_excess']),'content_copy','Được giữ và đánh dấu để rà soát')
        with ui.element('div').classes('sm-grid2'):
            with ui.column().classes('sm-card gap-4'):
                ui.label('Nhập nguồn theo mẫu Online Retail').classes('sm-card-title')
                ui.label('8 cột: InvoiceNo, StockCode, Description, Quantity, InvoiceDate, UnitPrice, CustomerID, Country. Ngày ISO; CSV UTF-8. Tối đa 80 MiB tải lên, 250 MiB sau giải nén.').classes('sm-muted')
                currency=ui.select(['GBP','VND','USD','EUR'],value=self.dataset.currency if self.dataset.currency in ['GBP','VND','USD','EUR'] else 'GBP',label='Đơn vị tiền trong file').props('outlined dense').classes('w-full')
                ui.upload(label='Chọn CSV hoặc CSV.GZ',on_upload=lambda e:self.upload(e,currency.value),
                          on_rejected=lambda:ui.notify('Tệp không hợp lệ hoặc quá giới hạn dung lượng.',type='warning'),
                          auto_upload=True,max_file_size=80*1024*1024,max_files=1).props('accept=.csv,.gz').classes('w-full').set_enabled(not self.busy)
                self.note('Quy tắc C-prefix, mã phí và GIFT_ được thiết kế cho Online Retail. Với dữ liệu cửa hàng khác, kiểm tra quy ước mã trước khi áp dụng. Chọn tiền tệ chỉ xác định đơn vị, không quy đổi tỷ giá.',True)
                with ui.row().classes('gap-2'):
                    ui.button('Dùng lại nguồn đi kèm',icon='restore',on_click=self.restore_source).props('outline no-caps color=primary').set_enabled(not self.busy)
                    ui.button('Tải CSV mẫu',icon='download',on_click=self.download_sample).props('flat no-caps color=primary')
            with ui.column().classes('sm-card gap-3'):
                ui.label('Lý do tách dòng khỏi KPI hàng hóa').classes('sm-card-title')
                reason_names={'cancelled_invoice':'Hóa đơn hủy (mã C)','non_product_code':'Phí / mã nghiệp vụ',
                    'negative_quantity':'Số lượng âm khác','nonpositive_price':'Đơn giá không dương','voucher':'Voucher',
                    'invalid_date':'Ngày không hợp lệ','missing_identifiers':'Thiếu mã','invalid_quantity':'Số lượng không hợp lệ'}
                rows=[{'reason':reason_names.get(reason,reason),'rows':count} for reason,count in q['exclusion_reasons'].items()]
                ui.table(columns=[{'name':'reason','field':'reason','label':'Lý do chính','align':'left'},
                                  {'name':'rows','field':'rows','label':'Số dòng'}],rows=rows,row_key='reason').classes('sm-table')
                ui.label(f"Thiếu mã khách: {fmt(q['missing_customer_rows'])} dòng. Thiếu mô tả: {fmt(q['missing_description_rows'])} dòng. Các cờ chất lượng có thể chồng nhau.").classes('sm-muted')
        with ui.column().classes('sm-card gap-4'):
            ui.label('Đối chiếu và xuất kết quả').classes('sm-card-title')
            kpis=compute_kpis(self.dataset.sales,self.dataset.currency)
            check=math.isclose(float(self.catalog.TotalRevenue.sum()),kpis['gross_product_sales'],rel_tol=0,abs_tol=1e-6)
            ui.badge('Tổng sản phẩm khớp tổng nguồn' if check else 'Cần kiểm tra chênh lệch',color='primary' if check else 'red')
            self.note('Doanh thu gộp hàng hóa = tổng Số lượng × Đơn giá của dòng hợp lệ. Chưa trừ hủy/điều chỉnh. Giữ đơn giá gốc khi tính, làm tròn lúc hiển thị. Thiếu mã khách không làm mất giao dịch khỏi KPI.')
            ui.label('Kịch bản nếu bỏ dòng trùng dư: '+money(q['duplicate_sensitivity']['gross_product_sales'],self.dataset.currency)+'. Đây là phép đối chiếu, không thay đổi báo cáo chính.').classes('sm-muted')
            with ui.row().classes('gap-3'):
                ui.button('Xuất báo cáo ZIP',icon='download',on_click=self.download_report).props('unelevated no-caps color=primary')
                ui.button('Tải báo cáo chất lượng',icon='fact_check',on_click=lambda:ui.download(json_bytes(q),'salemate_chat_luong.json')).props('outline no-caps color=primary')
            ui.label('Báo cáo xuất dùng bộ lọc: '+self.scope()).classes('sm-muted')
            ui.label('Nhận diện nguồn: '+q['source_sha256'][:16]+' · '+q['rule_version']).style('font-size:11px;color:#829199')
        events=self.store.event_summary(self.dataset.dataset_id)
        with ui.expansion('Nhật ký tương tác thử nghiệm',icon='history').classes('sm-card'):
            ui.label(f"{events['total_events']} sự kiện · {events['demo_orders']} đơn demo. Các số này không cộng vào giao dịch lịch sử.").classes('sm-muted')
            if events['counts']:
                ui.table(rows=[{'event':key,'count':n} for key,n in events['counts'].items()],row_key='event').classes('sm-table')

    def download_sample(self):
        ids=self.dataset.sales.InvoiceNo.drop_duplicates().head(10)
        sample=self.dataset.sales.loc[self.dataset.sales.InvoiceNo.isin(ids),retail.REQUIRED_COLUMNS].copy()
        sample['Currency']=self.dataset.currency
        ui.download(sample.to_csv(index=False).encode('utf-8-sig'),'salemate_mau_nhap.csv')

    def download_report(self):
        output=io.BytesIO(export_report(self.dataset,self.days,self.country))
        with zipfile.ZipFile(output,'a',compression=zipfile.ZIP_DEFLATED) as z:
            if self.rec:
                z.writestr('mua_kem_danh_gia.json',json_bytes(self.rec))
            if self.forecast:
                z.writestr('du_bao_dang_xem.json',json_bytes(self.forecast))
            z.writestr('hanh_dong_da_luu.json',json_bytes(self.store.get_actions(self.dataset.dataset_id)))
        ui.download(output.getvalue(),'SaleMate_bao_cao.zip')

    async def upload(self, event, currency):
        if self.busy:
            ui.notify('Vui lòng chờ phép tính đang chạy trước khi đổi nguồn.',type='warning'); return
        original_name=Path(event.file.name).name
        lower=original_name.lower()
        if not (lower.endswith('.csv') or lower.endswith('.csv.gz')):
            ui.notify('Hãy chọn CSV hoặc CSV.GZ.',type='warning'); return
        WORK.mkdir(exist_ok=True)
        suffix='.csv.gz' if lower.endswith('.gz') else '.csv'
        fd,name=tempfile.mkstemp(prefix='import_',suffix=suffix,dir=WORK)
        os.close(fd)
        path=Path(name)
        self.busy=True; self.render()
        try:
            await event.file.save(path)
            result=await asyncio.to_thread(load_dataset,path,currency)
            target=WORK/('source_'+result.dataset_id[:20]+suffix)
            os.replace(path,target)
            result.name=original_name
            self.store.save_result('__app__','active_source',{'path':str(target.relative_to(ROOT)), 'name':original_name,'currency':currency})
            self.install_dataset(result)
            ui.notify('Đã kiểm tra và chuyển sang nguồn mới.',type='positive')
        except Exception as exc:
            path.unlink(missing_ok=True)
            ui.notify('Giữ nguồn hiện tại. Không nhập được: '+str(exc)[:450],type='negative',timeout=10000)
        finally:
            self.busy=False; self.render()

    def install_dataset(self, dataset):
        global ACTIVE_DATASET
        ACTIVE_DATASET=dataset
        self.dataset=dataset
        self.frame_cache={}; self.cart={}; self.country=None
        self.catalog=product_summary(dataset.sales)
        self.names=self.catalog.set_index('StockCode').Description.to_dict()
        self.prices=dataset.sales.groupby('StockCode').UnitPrice.median().to_dict()
        self.rec=self.store.get_result(dataset.dataset_id,REC_KEY)
        self.sku='85123A' if '85123A' in self.names else str(self.catalog.iloc[0].StockCode)
        self.forecast=self.store.get_result(dataset.dataset_id,forecast_key(self.sku))
        self.shop_search=''; self.shop_page=1
        self.country_select.set_options(['Tất cả quốc gia']+sorted(c for c in dataset.sales.Country.unique() if c),value='Tất cả quốc gia')
        self.source_label.set_text(self.scope())

    async def restore_source(self):
        if self.busy:
            return
        self.busy=True; self.render()
        try:
            result=await asyncio.to_thread(load_dataset,DATA_FILE,'GBP')
            self.store.save_result('__app__','active_source',{'path':DATA_FILE.name,'name':DATA_FILE.name,'currency':'GBP'})
            self.install_dataset(result)
            ui.notify('Đã dùng lại dữ liệu Online Retail đi kèm.',type='positive')
        except Exception as exc:
            ui.notify(str(exc),type='negative')
        finally:
            self.busy=False; self.render()

    def render_guide(self):
        self.heading('HỌC & BÀN GIAO', 'Hướng dẫn sử dụng',
                     'Chạy nhanh, cách dùng, từng tuần 1–12, kiểm tra và chuẩn bị bảo vệ.')
        guide=ROOT/'HUONG_DAN.md'
        ui.button('Tải hướng dẫn Markdown',icon='download',on_click=lambda:ui.download(guide)).props('outline no-caps color=primary')
        with ui.column().classes('sm-card'):
            ui.markdown(guide.read_text(encoding='utf-8') if guide.exists() else 'Hướng dẫn nằm trong gói source code.').classes('w-full')


def active_source(store, override=None):
    if override:
        return load_dataset(override, 'GBP')
    config=store.get_result('__app__','active_source')
    if config:
        candidate=(ROOT/config.get('path','')).resolve()
        if candidate.is_relative_to(ROOT.resolve()) and candidate.is_file():
            try:
                dataset=load_dataset(candidate,config.get('currency','GBP'))
                dataset.name=config.get('name',candidate.name)
                return dataset
            except ValueError:
                print('Nguồn đã lưu không đọc được; dùng lại nguồn đi kèm.')
    return load_dataset(DATA_FILE,'GBP')


# TUẦN 10–12 — Một lệnh kiểm tra: dữ liệu, SQLite, thuật toán.
def run_checks(source=None):
    started=time.perf_counter()
    WORK.mkdir(exist_ok=True)
    print('1/4 - Kiểm tra nghiệp vụ, SQLite và các ví dụ thuật toán...',flush=True)
    core=retail.run_self_tests()
    ml=models.run_self_tests()
    if not core['passed'] or not ml['passed']:
        raise RuntimeError('Kiểm tra không đạt: '+json.dumps({'core':core,'models':ml},ensure_ascii=False))
    print('2/4 - Đọc toàn bộ nguồn và đối chiếu chỉ số...',flush=True)
    dataset=load_dataset(source or DATA_FILE)
    products=product_summary(dataset.sales)
    kpis=compute_kpis(dataset.sales,dataset.currency)
    assert math.isclose(float(products.TotalRevenue.sum()),kpis['gross_product_sales'],rel_tol=0,abs_tol=1e-6)
    assert int(products.TotalQuantity.sum())==kpis['units']
    assert dataset.quality['rows_read']==len(dataset.sales)+len(dataset.excluded)
    if dataset.quality['source_sha256']=='c820e928a9cb01d05738b0c36b5033ef661eccfb82f09f2e5ce8542da73b0b99':
        assert (kpis['rows'],kpis['units'],kpis['orders'],kpis['skus'])==(527761,5577103,19773,3908)
        assert math.isclose(kpis['gross_product_sales'],10271433.063,rel_tol=0,abs_tol=1e-6)
    store=Store(WORK/'salemate.sqlite')
    print('3/4 - FP-Growth: học, chọn ngưỡng và đánh giá theo thời gian. Lần đầu có thể mất 1–2 phút...',flush=True)
    recommender=store.get_result(dataset.dataset_id,REC_KEY)
    cache_hit=bool(recommender)
    if not recommender:
        recommender=models.build_recommender(dataset.sales)
        store.save_result(dataset.dataset_id,REC_KEY,recommender)
    json_bytes(recommender)
    for sku in recommender.get('popular',[])[:10]:
        assert all(r['sku']!=sku for r in models.recommend([sku],recommender,k=4))
    print('4/4 - Huấn luyện và kiểm tra dự báo cho ba SKU...',flush=True)
    chosen=[s for s in ['85123A','22423','47566'] if s in set(dataset.sales.StockCode)]
    if not chosen:
        chosen=products.StockCode.head(3).astype(str).tolist()
    forecasts={}
    for sku in chosen:
        f=models.forecast_product(dataset.sales,sku)
        json_bytes(f)
        store.save_result(dataset.dataset_id,forecast_key(sku),f)
        forecasts[sku]={'status':f['status'],'selected_model':f['selected_model'],
                        'future':f['future'],'metrics':f['metrics'],'metadata':f['metadata']}
    report={'status':'passed','source_sha256':dataset.quality['source_sha256'],
        'dataset_id':dataset.dataset_id,'core_checks':core,'model_checks':ml,'kpis':kpis,
        'abc':{str(key):int(value) for key,value in products.ABC.value_counts().items()},
        'recommender_cache_used':cache_hit,'recommender_evaluation':recommender['evaluation'],
        'rules_count':len(recommender['rules']),'forecasts':forecasts,
        'elapsed_seconds':round(time.perf_counter()-started,2),
        'browser_qa':'Xem mục kết quả bàn giao trong HUONG_DAN.md; lệnh này kiểm tra Python.'}
    (WORK/'check_report.json').write_bytes(json_bytes(report))
    print('ĐẠT: kiểm tra Python, dữ liệu và thuật toán.',flush=True)
    print(f"Doanh thu gộp hàng hóa: {money(kpis['gross_product_sales'],dataset.currency)} | {kpis['orders']:,} hóa đơn",flush=True)
    print(f"Hit@3: {percent(recommender['evaluation'].get('hit_at_3'))}; baseline: {percent(recommender['evaluation'].get('popularity_hit_at_3'))}",flush=True)
    print('Chi tiết: .salemate/check_report.json',flush=True)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true',help='Kiểm tra dữ liệu, thuật toán và SQLite.')
    parser.add_argument('--data',type=Path,help='Nguồn CSV/CSV.GZ có cấu trúc Online Retail, đơn vị GBP.')
    parser.add_argument('--port',type=int,default=8080)
    parser.add_argument('--host',default='127.0.0.1',help='Mặc định chỉ dùng trên máy này.')
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    if args.check:
        run_checks(args.data)
    else:
        from nicegui import ui
        WORK.mkdir(exist_ok=True)
        database=Store(WORK/'salemate.sqlite')
        print('Đang đọc dữ liệu SaleMate...',flush=True)
        try:
            ACTIVE_DATASET=active_source(database,args.data)
        except (ValueError,OSError) as exc:
            raise SystemExit('Không đọc được dữ liệu: '+str(exc))
        @ui.page('/')
        def home():
            ui.colors(primary='#3c64ed',secondary='#172437',accent='#168468')
            ui.add_css(CSS)
            Dashboard(ACTIVE_DATASET,database)

        ui.run(title='SaleMate — Phân tích & khuyến nghị bán hàng',host=args.host,port=args.port,
               reload=False,show=not args.no_browser,language='vi',dark=False,favicon='📊')



