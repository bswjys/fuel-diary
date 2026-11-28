#!/usr/bin/env python3
"""주유일기 · 주유 + 정비 기록 PWA — 자동 검증

    LD_LIBRARY_PATH=/workspace/.browserlibs/lib python3 test_app.py

검증 항목
  · PWA 자원(manifest · sw · 아이콘), 첫 화면, 두 대 기본 차량과 유종 배지
  · 입력 폼 구성·순서·기본값(오늘 · BMW 520d)
  · 금액/주유량/단가 세 칸 자동 계산 (2칸 입력 → 1칸 계산, 반올림·소수, 마지막 두 칸 규칙)
  · 누적 주행거리 콤마 표시·저장, 최근 주유소 빠른 칩(최대 5)
  · 사진 900px 이하 JPEG 압축 · 2장 제한 · 크게 보기
  · 사진 자르기(크롭) 모달: 열면 ✨ 자동 맞춤(어두운 배경 속 영수증), 비율 칩·↺ 90° 회전·모서리/박스 드래그,
    폴백(단색 사진) · 원본 그대로 · 1/N 여러 장 · 정비 사진도 같은 모달
  · 이번 달 / 올해 주유비, 최근 단가와 직전 주유 대비 ▲/▼ (차량별 · 전체)
  · 차량 탭 필터, 월별 묶음 목록, 주유소·메모 검색
  · 상세 · 수정 · 삭제(확인 창)
  · JSON 백업 내려받기 / 복원(사진 포함 · 정비 기록 포함 · 옛 백업 호환)
  · ⛽ 주유 / 🔧 정비 탭, 대중적인 정비 칩(요소수는 디젤에서만), 직접 입력
  · 정비 기록 추가·수정·삭제·차량별 필터, 항목별 마지막 정비·이번 달/올해 정비비
  · 기존 주유 기록 100% 보존(같은 저장 키에 items + maint)
  · 390 / 1280 가로 넘침 0 · 모달 화면 고정 · 콘솔 오류 0 · 외부 전송 0 · 오프라인 실행
  · 스크린샷 downloads/fuel_diary/01_home_390.png · 02_add_390.png · 03_detail_390.png
    · 04_v2_maint_home_390.png · 05_v2_maint_add_390.png · 06_desktop_1280.png
    · 06_crop_modal_390.png (v5 자르기 모달)
"""
import asyncio
import base64
import calendar
import io
import json
import os
import socket
import sys
import threading
from datetime import date, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw, ImageFont
from playwright.async_api import async_playwright

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(BASE))
SHOTS = os.path.join(ROOT, "downloads", "fuel_diary")
FIX = os.path.join(BASE, ".dev", "fixtures")
TODAY = date.today()
MONTH = TODAY.strftime("%Y-%m")
YEAR = str(TODAY.year)

PASS, FAIL, WARN, ERRORS, EXTERNAL = [], [], [], [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ✓ {name}")
    else:
        FAIL.append(f"{name} — {detail}")
        print(f"  ✗ {name} — {detail}")


def warn(name, detail=""):
    WARN.append(f"{name} — {detail}")
    print(f"  ! {name} — {detail}")


# ── 숫자·날짜 (app.js 와 같은 규칙) ──────────────────────────
def won(n):
    return f"{round(n):,}원"


def fmt_lit(n):
    v = round(float(n), 2)
    if v == int(v):
        return f"{int(v):,}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def last_day_of_prev_month():
    first = TODAY.replace(day=1)
    prev = first - timedelta(days=1)
    return prev


def month_total(entries, vehicle="all"):
    return sum(e["amount"] for e in entries
               if (vehicle == "all" or e["vehicle"] == vehicle) and e["date"][:7] == MONTH)


def year_total(entries, vehicle="all"):
    return sum(e["amount"] for e in entries
               if (vehicle == "all" or e["vehicle"] == vehicle) and e["date"][:4] == YEAR)


def sorted_desc(entries, vehicle="all"):
    rows = [e for e in entries if vehicle == "all" or e["vehicle"] == vehicle]
    return sorted(rows, key=lambda e: (e["date"], e["createdAt"]), reverse=True)


def plain_date(iso):
    d = date.fromisoformat(iso)
    return f"{d.month}. {d.day}"


WEEK = ["월", "화", "수", "목", "금", "토", "일"]


def pretty_date(iso):
    d = date.fromisoformat(iso)
    return f"{d.month}. {d.day} ({WEEK[d.weekday()]})"


def maint_sorted(maint, vehicle="all"):
    rows = [e for e in maint if vehicle == "all" or e["vehicle"] == vehicle]
    return sorted(rows, key=lambda e: (e["date"], e["createdAt"]), reverse=True)


def maint_month_total(maint, vehicle="all"):
    return sum(e["cost"] for e in maint
               if (vehicle == "all" or e["vehicle"] == vehicle) and e["date"][:7] == MONTH)


def maint_month_count(maint, vehicle="all"):
    return len([e for e in maint
                if (vehicle == "all" or e["vehicle"] == vehicle) and e["date"][:7] == MONTH])


def maint_year_total(maint, vehicle="all"):
    return sum(e["cost"] for e in maint
               if (vehicle == "all" or e["vehicle"] == vehicle) and e["date"][:4] == YEAR)


def key_last(maint, item, vehicle="all"):
    for e in maint_sorted(maint, vehicle):
        if e["item"] == item:
            return e
    return None


def prev_of(entries, entry):
    same = sorted_desc(entries, entry["vehicle"])
    ids = [e["id"] for e in same]
    i = ids.index(entry["id"])
    return same[i + 1] if i + 1 < len(same) else None


def change_text(diff, sign_only=False):
    if diff is None:
        return None
    if diff > 0:
        return f"▲ +{diff:,}원"
    if diff < 0:
        return f"▼ {diff:,}원"
    return "0원"


# ── 테스트 사진 ─────────────────────────
def data_url_of(path):
    with open(path, "rb") as fh:
        return "data:image/jpeg;base64," + base64.b64encode(fh.read()).decode()


def font(size, bold=False):
    path = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        try:
            return ImageFont.load_default(size=size)
        except Exception:
            return ImageFont.load_default()


def make_receipt(path):
    """주유 영수증 사진 (760×1000)."""
    W, H = 760, 1000
    img = Image.new("RGB", (W, H), "#FBFBF8")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 168], fill="#1B64DA")
    d.text((44, 36), "OIL BANK", fill="white", font=font(50))
    d.text((46, 106), "주유 영수증 · RECEIPT", fill="#CFE2FF", font=font(27))
    rows = [
        ("유종", "경유 (디젤)"),
        ("리터당 단가", "1,540 원/L"),
        ("주유량", "50.00 L"),
        ("결제 금액", "77,000 원"),
        ("누적 주행거리", "23,450 km"),
    ]
    y = 218
    for k, v in rows:
        d.text((48, y), k, fill="#555555", font=font(26))
        d.text((W - 330, y), v, fill="#1A1A1A", font=font(27))
        y += 66
    d.line([48, y + 4, W - 48, y + 4], fill="#CCCCCC", width=3)
    y += 44
    d.text((48, y), TODAY.strftime("%Y-%m-%d"), fill="#555555", font=font(24))
    d.text((48, y + 44), "고양동 셀프주유소 · 3번 기기", fill="#555555", font=font(24))
    d.text((48, y + 88), "승인 2026-11-27 18:42", fill="#777777", font=font(22))
    d.rectangle([48, y + 150, W - 48, y + 330], outline="#DDDDDD", width=3)
    for i in range(24):
        x = 60 + i * 26
        h = 44 + (i * 41) % 120
        d.rectangle([x, y + 318 - h, x + 15, y + 318], fill="#20242A")
    img.save(path, "JPEG", quality=82)
    return path


def make_photo(path, w=1800, h=1350):
    """휴대폰으로 찍은 사진 느낌의 큰 이미지 (압축 확인용)."""
    img = Image.new("RGB", (w, h), "#EAF2FE")
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=(int(58 + 120 * t), int(120 + 70 * t), 240))
    d.rectangle([w * 0.10, h * 0.16, w * 0.90, h * 0.74], fill="#FFFFFF", outline="#1B64DA", width=14)
    for i in range(9):
        d.line([(w * 0.16, h * (0.24 + i * 0.055)), (w * (0.48 + (i % 3) * 0.12), h * (0.24 + i * 0.055))],
               fill="#4E5968", width=9)
    d.ellipse([w * 0.62, h * 0.62, w * 0.84, h * 0.86], fill="#3182F6")
    grain_image = Image.effect_noise((w, h), 26).convert("RGB")
    img = Image.blend(img, grain_image, 0.16)
    img.save(path, "PNG")
    return path


def make_doc_photo(path, w=1400, h=1900, rect=(0.18, 0.22, 0.86, 0.80)):
    """어두운 책상 위 밝은 주유 영수증 — 자동 맞춤 확인용.
    rect = (왼, 위, 오른, 아래) 정규화 좌표"""
    img = Image.new("RGB", (w, h), (26, 28, 32))
    d = ImageDraw.Draw(img)
    for i in range(0, h, 9):
        d.line([(0, i), (w, i)], fill=(30 + (i * 5) % 7, 29, 34), width=2)
    x0, y0, x1, y1 = [int(v * (w if k % 2 == 0 else h)) for k, v in enumerate(rect)]
    d.rectangle([x0, y0, x1, y1], fill=(248, 246, 240))
    d.rectangle([x0 + 12, y0 + 12, x1 - 12, y1 - 12], outline=(212, 208, 198), width=5)
    for i in range(13):
        yy = y0 + 80 + i * 70
        if yy > y1 - 90:
            break
        d.line([(x0 + 70, yy), (x1 - 70 - (i % 3) * 80, yy)], fill=(148, 150, 156), width=10)
    d.rectangle([x0 + 70, y1 - 150, x0 + 430, y1 - 70], fill=(60, 62, 70))
    img.save(path, "JPEG", quality=90)
    return path, rect


def make_flat(path, w=1600, h=1200):
    """단색 사진 — 자동 맞춤이 찾을 게 없을 때 기본 사각형으로 돌아가는지 확인용"""
    Image.new("RGB", (w, h), (176, 178, 182)).save(path, "JPEG", quality=88)
    return path


# ── 서버 ─────────────────────────
class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def start_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    handler = lambda *a, **kw: QuietHandler(*a, directory=BASE, **kw)
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


# ── 시드 데이터 ─────────────────────────
PM_END = last_day_of_prev_month()
LAST_YEAR = date(TODAY.year - 1, 12, 30)


def build_seed(receipt_url):
    return [
        dict(id="seed-bmw-today", vehicle="bmw", date=TODAY.isoformat(),
             amount=77000, liters=50, price=1540, odo=23450,
             station="SK 셀프주유소 고양동점", memo="셀프 주유 · 5만원권",
             photos=[receipt_url], createdAt=100, updatedAt=100),
        dict(id="seed-coleos-1", vehicle="coleos", date=(TODAY - timedelta(days=2)).isoformat(),
             amount=90000, liters=60, price=1500, odo=12340,
             station="현대오일뱅크", memo="", photos=[], createdAt=90, updatedAt=90),
        dict(id="seed-bmw-2", vehicle="bmw", date=(TODAY - timedelta(days=16)).isoformat(),
             amount=78000, liters=50, price=1560, odo=22980,
             station="GS칼텍스", memo="", photos=[], createdAt=80, updatedAt=80),
        dict(id="seed-bmw-pm", vehicle="bmw", date=PM_END.isoformat(),
             amount=76000, liters=50, price=1520, odo=22510,
             station="SK 셀프주유소 고양동점", memo="지난달 마지막 주유",
             photos=[], createdAt=70, updatedAt=70),
        dict(id="seed-coleos-old", vehicle="coleos", date=(TODAY - timedelta(days=22)).isoformat(),
             amount=87000, liters=60, price=1450, odo=11870,
             station="S-OIL", memo="", photos=[], createdAt=60, updatedAt=60),
        dict(id="seed-bmw-ly", vehicle="bmw", date=LAST_YEAR.isoformat(),
             amount=70000, liters=50, price=1400, odo=19800,
             station="알뜰주유소", memo="작년 마지막 주유", photos=[], createdAt=50, updatedAt=50),
        dict(id="seed-bmw-x", vehicle="bmw", date=(TODAY - timedelta(days=40)).isoformat(),
             amount=75000, liters=50, price=1500, odo=21900,
             station="파워주유소", memo="", photos=[], createdAt=40, updatedAt=40),
    ]


def build_seed_maint(receipt_url):
    return [
        dict(id="m-bmw-oil", vehicle="bmw", item="엔진오일",
             date=(TODAY - timedelta(days=1)).isoformat(), odo=15861, cost=89000,
             station="BMW 코오롱 모터스", memo="1년 주기로 교체",
             photos=[receipt_url], createdAt=100, updatedAt=100),
        dict(id="m-coleos-tire", vehicle="coleos", item="타이어",
             date=(TODAY - timedelta(days=30)).isoformat(), odo=12000, cost=0,
             station="", memo="공기압점검", photos=[], createdAt=90, updatedAt=90),
        dict(id="m-bmw-wiper", vehicle="bmw", item="와이퍼",
             date=(TODAY - timedelta(days=60)).isoformat(), odo=14200, cost=32000,
             station="알뜼정비소", memo="", photos=[], createdAt=80, updatedAt=80),
        dict(id="m-bmw-oil-prev", vehicle="bmw", item="엔진오일",
             date=(TODAY - timedelta(days=380)).isoformat(), odo=9100, cost=85000,
             station="BMW 코오롱 모터스", memo="", photos=[], createdAt=70, updatedAt=70),
    ]


def payload_json(entries, maint=None):
    return json.dumps({"version": 2, "items": entries, "maint": maint or []})


async def new_page(browser, width=390, height=844, seed=None, maint=None, accept_downloads=True):
    ctx = await browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=2 if width < 700 else 1,
        accept_downloads=accept_downloads,
        locale="ko-KR",
        timezone_id="Asia/Seoul",
    )
    page = await ctx.new_page()
    page.on("console", lambda m: ERRORS.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: ERRORS.append(f"[pageerror] {e}"))
    page.on("request", lambda r: EXTERNAL.append(r.url)
            if r.url.startswith("http") and "127.0.0.1" not in r.url else None)
    if seed is not None:
        await page.add_init_script(
            "localStorage.setItem('fueldiary.v1', " + json.dumps(payload_json(seed, maint)) + ");")
    else:
        await page.add_init_script("try { localStorage.clear(); } catch (e) {}")
    return ctx, page


async def goto(page, port):
    await page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="networkidle")
    await page.wait_for_function("document.documentElement.dataset.ready === '1'")


async def form_open(page):
    await page.click("#addBtn")
    await page.wait_for_selector("#addWrap:not([hidden])")
    await page.wait_for_timeout(220)


async def form_close(page):
    await page.click("#addClose")
    await page.wait_for_timeout(200)


async def crop_ready(page, timeout=15000):
    """크롭 모달이 떴고 사진 준비(로딩)가 끝날 때까지 기다린다."""
    await page.wait_for_selector("#cropWrap:not([hidden])", timeout=timeout)
    await page.wait_for_function("() => !window.CropKit || !window.CropKit.state.busy", timeout=timeout)
    await page.wait_for_timeout(120)


async def upload_photo(page, selector, files, action="original"):
    """사진 고르기 → 크롭 모달을 장마다 넘긴다 (original=원본 그대로, apply=자르기 적용)."""
    await page.set_input_files(selector, files)
    total = len(files) if isinstance(files, list) else 1
    for _ in range(total + 2):
        shown = False
        for _ in range(40):
            if await page.is_visible("#cropWrap"):
                shown = True
                break
            await page.wait_for_timeout(50)
        if not shown:
            break
        await page.wait_for_function("() => !window.CropKit || !window.CropKit.state.busy", timeout=15000)
        await page.wait_for_timeout(100)
        await page.click("#cropApply" if action == "apply" else "#cropOriginal")
        await page.wait_for_timeout(150)


async def open_detail(page, entry_id):
    await page.click(f'[data-open="{entry_id}"]')
    await page.wait_for_selector("#detailWrap:not([hidden])")
    await page.wait_for_timeout(220)


def is_auto(page_classes):
    return "is-auto" in (page_classes or "")


async def run():
    os.makedirs(SHOTS, exist_ok=True)
    os.makedirs(FIX, exist_ok=True)
    receipt_path = make_receipt(os.path.join(FIX, "receipt.jpg"))
    photo_path = make_photo(os.path.join(FIX, "photo.png"))
    doc_path, doc_rect = make_doc_photo(os.path.join(FIX, "receipt_dark.jpg"))
    flat_path = make_flat(os.path.join(FIX, "flat.jpg"))
    receipt_url = data_url_of(receipt_path)
    SEED = build_seed(receipt_url)
    SEED_MAINT = build_seed_maint(receipt_url)

    srv, port = start_server()
    print(f"· 검증 서버 http://127.0.0.1:{port}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])

        # ═════════════════════════════════════════════
        print("\n[1] 첫 화면 · PWA 자원 · 기본 차량 두 대")
        ctx0, page0 = await new_page(browser)
        await goto(page0, port)
        check("앱 제목", "주유일기" in (await page0.title()), await page0.title())
        check("브랜드 제목", (await page0.inner_text(".brand-title")) == "주유일기",
              await page0.inner_text(".brand-title"))
        check("PWA 타이틀 메타",
              (await page0.get_attribute('meta[name="apple-mobile-web-app-title"]', "content")) == "주유일기")
        check("standalone 메타",
              (await page0.get_attribute('meta[name="apple-mobile-web-app-capable"]', "content")) == "yes")
        check("빈 목록 안내", await page0.is_visible("#emptyState"))
        check("빈 목록 문구", "아직 주유 기록이 없어요" in (await page0.inner_text("#emptyTitle")))
        check("처음 이번 달 0원", (await page0.inner_text("#sumMonth")) == "0",
              await page0.inner_text("#sumMonth"))
        check("처음 올해 0원", (await page0.inner_text("#sumYear")) == "0원")
        check("처음 최근 단가 —", (await page0.inner_text("#sumPrice")) == "—")
        check("처음엔 등락 숨김", await page0.is_hidden("#sumPriceChange"))

        tabs = await page0.locator("#vehicleTabs button").all_inner_texts()
        check("차량 탭 3개", len(tabs) == 3, str(tabs))
        check("탭: 전체", "전체" in tabs[0], tabs[0])
        check("탭: BMW 520d 디젤", "BMW 520d" in tabs[1] and "디젤" in tabs[1], tabs[1])
        check("탭: 그랑 콜레오스 휘발유", "그랑 콜레오스" in tabs[2] and "휘발유" in tabs[2], tabs[2])
        check("첫 탭 전체 선택", (await page0.get_attribute('#vehicleTabs button[data-vehicle="all"]',
                                                       "aria-selected")) == "true")

        vehicles = await page0.evaluate("() => window.__fueldiary.vehicles")
        check("기본 차량 2대", len(vehicles) == 2, str(vehicles))
        check("BMW 520d = 디젤", vehicles[0]["name"] == "BMW 520d" and vehicles[0]["fuel"] == "디젤", str(vehicles[0]))
        check("그랑 콜레오스 = 휘발유",
              vehicles[1]["name"] == "그랑 콜레오스" and vehicles[1]["fuel"] == "휘발유", str(vehicles[1]))

        manifest = await page0.evaluate("fetch('./manifest.webmanifest').then(r => r.json())")
        check("manifest 이름", manifest.get("short_name") == "주유일기", str(manifest.get("short_name")))
        check("manifest standalone", manifest.get("display") == "standalone")
        check("manifest 아이콘 3종", len(manifest.get("icons", [])) == 3)
        check("manifest 테마", manifest.get("theme_color") == "#F2F4F6")
        sw = await page0.evaluate("fetch('./sw.js').then(r => r.text())")
        check("sw 캐시 이름 fuel-diary-v5", "fuel-diary-v5" in sw)
        check("sw에 crop.js 프리캐시", "crop.js" in sw)
        html = await page0.evaluate("fetch('./index.html').then(r => r.text())")
        check("index ?v=5", "styles.css?v=5" in html and "app.js?v=5" in html and "crop.js?v=5" in html)
        for asset in ["icon.svg", "icon-192.png", "icon-512.png", "icon-maskable-512.png",
                      "apple-touch-icon.png", "manifest.webmanifest"]:
            ok = await page0.evaluate(f"fetch('./{asset}').then(r => r.ok)")
            check(f"{asset} 제공", ok)
        with Image.open(os.path.join(BASE, "icon-512.png")) as im:
            check("icon-512 512×512", im.size == (512, 512), str(im.size))
            core = im.convert("L").crop((220, 160, 520, 440))
            light = sum(1 for px in core.tobytes() if px > 235)
            check("icon-512에 흰 주유기", light > 2000, f"{light}px")
        with Image.open(os.path.join(BASE, "apple-touch-icon.png")) as im:
            check("apple-touch 180×180", im.size == (180, 180), str(im.size))
        app_src = open(os.path.join(BASE, "app.js"), encoding="utf-8").read()
        check("실시간 공유 코드 없음",
              "firebase" not in app_src.lower() and "websocket" not in app_src.lower())
        check("저장 키 fueldiary.v1", "fueldiary.v1" in app_src)
        check("연비 계산 없음", "연비" not in app_src)

        await page0.click("#exampleBtn")
        await page0.wait_for_timeout(400)
        check("예시 3건 담김", await page0.locator(".fuel-entry").count() == 3,
              f"{await page0.locator('.entry').count()}건")
        check("예시 담은 뒤 안내 사라짐", await page0.is_hidden("#emptyState"))
        check("예시 담은 뒤 요약", (await page0.inner_text("#sumMonth")) != "0")
        await ctx0.close()

        # ═════════════════════════════════════════════
        print("\n[2] 입력 폼 구성 · 기본값")
        ctx1, page1 = await new_page(browser, seed=SEED, maint=SEED_MAINT)
        await goto(page1, port)
        await form_open(page1)
        check("추가 시트 열림", await page1.is_visible("#addWrap"))
        check("제목 '주유 기록 추가'", (await page1.inner_text("#addTitle")) == "주유 기록 추가",
              await page1.inner_text("#addTitle"))
        check("날짜 기본 오늘", (await page1.input_value("#fDate")) == TODAY.isoformat(),
              await page1.input_value("#fDate"))
        check("기본 차량 BMW 520d",
              (await page1.get_attribute('#vehicleSeg button[data-vehicle="bmw"]', "aria-selected")) == "true")
        check("차량 선택 2개", await page1.locator("#vehicleSeg button").count() == 2)
        pick = await page1.locator("#vehicleSeg button").all_inner_texts()
        check("폼 차량 유종 배지", "디젤" in pick[0] and "휘발유" in pick[1], str(pick))
        check("금액 빈칸", (await page1.input_value("#fAmount")) == "")
        check("주유량 빈칸", (await page1.input_value("#fLiters")) == "")
        check("단가 빈칸", (await page1.input_value("#fPrice")) == "")

        sels = ["#vehicleSeg", "#fDate", ".num-grid", "#fOdo", "#fStation", "#photoGrid", "#fMemo"]
        tops = await page1.evaluate(
            "(sels) => sels.map(s => { const el = document.querySelector(s); return el ? Math.round(el.getBoundingClientRect().top) : null; })",
            sels)
        check("입력 순서: 차량→날짜→금액/주유량/단가→주행거리→주유소→사진→메모",
              None not in tops and all(tops[i] < tops[i + 1] for i in range(len(tops) - 1)), str(tops))

        chips = await page1.locator("#stationChips button").all_inner_texts()
        check("최근 주유소 칩 최대 5개", len(chips) == 5, str(chips))
        check("최근 주유소 칩 순서", chips[:3] == ["SK 셀프주유소 고양동점", "현대오일뱅크", "GS칼텍스"], str(chips))
        check("가장 오래된 주유소는 칩에 없음", "파워주유소" not in chips, str(chips))
        await page1.click('#stationChips button[data-station="현대오일뱅크"]')
        check("칩 누르면 주유소 입력", (await page1.input_value("#fStation")) == "현대오일뱅크")

        # ═════════════════════════════════════════════
        print("\n[3] 금액·주유량·단가 자동 계산")
        await form_close(page1)

        await form_open(page1)
        await page1.fill("#fAmount", "80000")
        check("금액 콤마 표시", (await page1.input_value("#fAmount")) == "80,000",
              await page1.input_value("#fAmount"))
        check("한 칸만으로는 계산 안 함", (await page1.input_value("#fPrice")) == "")
        await page1.fill("#fLiters", "50")
        check("금액+주유량 → 단가 1,600", (await page1.input_value("#fPrice")) == "1,600",
              await page1.input_value("#fPrice"))
        check("자동 계산 칸 표시", is_auto(await page1.get_attribute("#priceField", "class")),
              await page1.get_attribute("#priceField", "class"))
        check("계산 안내 문구", "50L × 1,600원/L = 80,000원" == (await page1.inner_text("#calcNote")),
              await page1.inner_text("#calcNote"))

        await page1.fill("#fPrice", "1700")
        check("단가를 고치면 금액 재계산 85,000", (await page1.input_value("#fAmount")) == "85,000",
              await page1.input_value("#fAmount"))
        check("주유량은 그대로 50", (await page1.input_value("#fLiters")) == "50")
        check("자동 표시가 금액 칸으로 이동", is_auto(await page1.get_attribute("#amountField", "class")))
        await form_close(page1)

        await form_open(page1)
        await page1.fill("#fAmount", "90000")
        await page1.fill("#fPrice", "1800")
        check("금액+단가 → 주유량 50", (await page1.input_value("#fLiters")) == "50",
              await page1.input_value("#fLiters"))
        check("주유량 칸 자동 표시", is_auto(await page1.get_attribute("#litersField", "class")))
        await form_close(page1)

        await form_open(page1)
        await page1.fill("#fLiters", "45.32")
        check("주유량 소수 입력 유지", (await page1.input_value("#fLiters")) == "45.32",
              await page1.input_value("#fLiters"))
        await page1.fill("#fPrice", "1600")
        check("주유량+단가 → 금액 72,512", (await page1.input_value("#fAmount")) == "72,512",
              await page1.input_value("#fAmount"))
        await form_close(page1)

        await form_open(page1)
        await page1.fill("#fAmount", "50000")
        await page1.fill("#fLiters", "33")
        check("단가 반올림 50,000÷33 = 1,515", (await page1.input_value("#fPrice")) == "1,515",
              await page1.input_value("#fPrice"))
        await form_close(page1)

        await form_open(page1)
        await page1.fill("#fAmount", "90000")
        await page1.fill("#fPrice", "1700")
        check("주유량 소수 2자리 90,000÷1,700 = 52.94", (await page1.input_value("#fLiters")) == "52.94",
              await page1.input_value("#fLiters"))
        await form_close(page1)

        # ═════════════════════════════════════════════
        print("\n[4] 누적 주행거리 · 사진 · 저장")
        await form_open(page1)
        await page1.click('#vehicleSeg button[data-vehicle="coleos"]')
        check("차량 선택 그랑 콜레오스",
              (await page1.get_attribute('#vehicleSeg button[data-vehicle="coleos"]', "aria-selected")) == "true")
        await page1.fill("#fAmount", "90000")
        await page1.fill("#fPrice", "1800")
        await page1.fill("#fOdo", "13000")
        check("주행거리 콤마 표시", (await page1.input_value("#fOdo")) == "13,000",
              await page1.input_value("#fOdo"))
        await page1.click('#stationChips button[data-station="현대오일뱅크"]')
        await page1.fill("#fMemo", "셀프 5만원권 두 장")

        await upload_photo(page1, "#photoInput", [photo_path])
        await page1.wait_for_selector(".photo-cell")
        check("사진 1장 첨부", await page1.locator(".photo-cell").count() == 1)
        stored = await page1.evaluate("() => window.__fueldiary.form.photos[0]")
        check("사진은 data URL JPEG", stored.startswith("data:image/jpeg;base64,"), stored[:32])
        raw = base64.b64decode(stored.split(",", 1)[1])
        with Image.open(io.BytesIO(raw)) as im:
            check("사진 900px 이하", max(im.size) <= 900, str(im.size))
            check("사진 비율 유지(4:3)", abs(im.size[0] / im.size[1] - 4 / 3) < 0.02, str(im.size))
        check("원본보다 작게 압축", len(raw) < os.path.getsize(photo_path) / 4,
              f"{len(raw)} vs {os.path.getsize(photo_path)}")
        await upload_photo(page1, "#photoInput", [photo_path])
        await page1.wait_for_timeout(500)
        check("사진 2장까지", await page1.locator(".photo-cell").count() == 2)
        await upload_photo(page1, "#photoInput", [photo_path])
        await page1.wait_for_timeout(400)
        check("3장째는 안내", "2장까지" in (await page1.inner_text("#toast")), await page1.inner_text("#toast"))
        check("3장째는 담기지 않음", await page1.locator(".photo-cell").count() == 2)
        await page1.click('.photo-del[data-remove="1"]')
        await page1.wait_for_timeout(150)
        check("사진 빼기", await page1.locator(".photo-cell").count() == 1)
        await page1.click('.photo[data-photo="0"]')
        await page1.wait_for_timeout(200)
        check("폼에서 사진 크게 보기", await page1.is_visible("#zoomWrap"))
        await page1.click("#zoomClose")
        await page1.wait_for_timeout(150)

        await page1.click("#addSave")
        await page1.wait_for_timeout(500)
        check("저장 후 시트 닫힘", await page1.is_hidden("#addWrap"))
        check("저장 토스트", "저장" in (await page1.inner_text("#toast")), await page1.inner_text("#toast"))

        saved_list = await page1.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).items")
        added = [e for e in saved_list if e["id"] not in [s["id"] for s in SEED]]
        check("새 기록 1건 저장", len(added) == 1, str(len(added)))
        if added:
            a = added[0]
            check("저장 차량 coleos", a["vehicle"] == "coleos", a["vehicle"])
            check("저장 금액 90000", a["amount"] == 90000, str(a["amount"]))
            check("저장 주유량 50", a["liters"] == 50, str(a["liters"]))
            check("저장 단가 1800", a["price"] == 1800, str(a["price"]))
            check("저장 주행거리 13000", a["odo"] == 13000, str(a["odo"]))
            check("저장 주유소", a["station"] == "현대오일뱅크", a["station"])
            check("저장 메모", a["memo"] == "셀프 5만원권 두 장", a["memo"])
            check("저장 사진 1장", len(a["photos"]) == 1, str(len(a["photos"])))
        if added:
            check("추가한 기록이 목록에 있음",
                  await page1.locator(f'.fuel-entry[data-id="{added[0]["id"]}"]').count() == 1)
        check("전체 탭에서 저장하면 전체 탭 유지", (await page1.inner_text("#sumPill")) == "전체",
              await page1.inner_text("#sumPill"))
        await ctx1.close()

        # ═════════════════════════════════════════════
        print("\n[5] 요약 카드 · 차량 탭 · 단가 등락")
        ctx1, page1 = await new_page(browser, seed=SEED, maint=SEED_MAINT)
        await goto(page1, port)
        await page1.wait_for_timeout(200)

        # ═════════════════════════════════════════════
        await page1.click('#vehicleTabs button[data-vehicle="all"]')
        await page1.wait_for_timeout(250)
        check("전체 이번 달", (await page1.inner_text("#sumMonth")) == f"{month_total(SEED):,}",
              f"{await page1.inner_text('#sumMonth')} vs {month_total(SEED):,}")
        check("전체 올해", (await page1.inner_text("#sumYear")) == won(year_total(SEED)),
              f"{await page1.inner_text('#sumYear')} vs {won(year_total(SEED))}")
        check("전체 최근 단가", (await page1.inner_text("#sumPrice")) == "1,540원/L",
              await page1.inner_text("#sumPrice"))
        check("전체 등락은 같은 차 직전 대비 ▼ -20원",
              (await page1.inner_text("#sumPriceChange")) == "▼ -20원",
              await page1.inner_text("#sumPriceChange"))
        check("전체 최근 단가 캡션", "BMW 520d" in (await page1.inner_text("#sumPriceCaption")),
              await page1.inner_text("#sumPriceCaption"))
        check("요약 pill 전체", (await page1.inner_text("#sumPill")) == "전체")

        await page1.click('#vehicleTabs button[data-vehicle="bmw"]')
        await page1.wait_for_timeout(250)
        check("BMW 이번 달", (await page1.inner_text("#sumMonth")) == f"{month_total(SEED, 'bmw'):,}",
              f"{await page1.inner_text('#sumMonth')} vs {month_total(SEED, 'bmw'):,}")
        check("BMW 올해", (await page1.inner_text("#sumYear")) == won(year_total(SEED, "bmw")),
              f"{await page1.inner_text('#sumYear')} vs {won(year_total(SEED, 'bmw'))}")
        check("BMW 최근 단가 1,540원/L", (await page1.inner_text("#sumPrice")) == "1,540원/L")
        check("BMW 등락 ▼ -20원", (await page1.inner_text("#sumPriceChange")) == "▼ -20원")
        check("BMW 요약 pill", (await page1.inner_text("#sumPill")) == "BMW 520d")
        check("BMW 탭이면 BMW 기록만", await page1.locator('.fuel-entry[data-vehicle="coleos"]').count() == 0,
              str(await page1.locator('.fuel-entry[data-vehicle="coleos"]').count()))
        bmw_count = len([e for e in SEED if e["vehicle"] == "bmw"])
        check("BMW 목록 건수", await page1.locator(".fuel-entry").count() == bmw_count,
              f"{await page1.locator('.entry').count()} vs {bmw_count}")

        await page1.click('#vehicleTabs button[data-vehicle="coleos"]')
        await page1.wait_for_timeout(250)
        check("콜레오스 이번 달", (await page1.inner_text("#sumMonth")) == f"{month_total(SEED, 'coleos'):,}")
        check("콜레오스 올해", (await page1.inner_text("#sumYear")) == won(year_total(SEED, "coleos")))
        check("콜레오스 최근 단가 1,500원/L", (await page1.inner_text("#sumPrice")) == "1,500원/L")
        check("콜레오스 등락 ▲ +50원", (await page1.inner_text("#sumPriceChange")) == "▲ +50원",
              await page1.inner_text("#sumPriceChange"))

        # 작년 기록은 올해 합계에서 빠진다
        check("작년 기록은 올해 주유비에서 제외",
              year_total(SEED) == sum(e["amount"] for e in SEED if e["date"][:4] == YEAR)
              and 70000 not in [e["amount"] for e in SEED if e["date"][:4] == YEAR])

        # ═════════════════════════════════════════════
        print("\n[6] 목록 · 월별 묶음 · 검색")
        await page1.click('#vehicleTabs button[data-vehicle="all"]')
        await page1.wait_for_timeout(250)
        seps = await page1.locator("#entryList .month-sep").all_inner_texts()
        months = []
        for e in SEED:
            ym = e["date"][:7]
            if ym not in months:
                months.append(ym)
        check("월별 묶음 수", len(seps) == len(months), f"{len(seps)} vs {len(months)}")
        check("이번 달 묶음 제목", TODAY.strftime("%Y년 %-m월") in seps[0], seps[0] if seps else "")
        check("묶음에 횟수·금액", f"{month_total(SEED):,}원" in seps[0], seps[0] if seps else "")

        first = await page1.inner_text('.fuel-entry[data-id="seed-bmw-today"]')
        check("카드 차량명", "BMW 520d" in first, first)
        check("카드 유종 배지", "디젤" in first, first)
        check("카드 날짜", f"{TODAY.month}. {TODAY.day} (" in first, first)
        check("카드 주유소", "SK 셀프주유소 고양동점" in first, first)
        check("카드 금액", "77,000원" in first, first)
        check("카드 주유량", "50L" in first, first)
        check("카드 단가", "1,540원/L" in first, first)
        check("카드 등락", "▼ -20원" in first, first)
        check("카드 누적 주행거리", "누적 23,450km" in first, first)

        oldest = await page1.inner_text('.fuel-entry[data-id="seed-bmw-ly"]')
        check("첫 기록엔 등락 없음",
              await page1.locator('.fuel-entry[data-id="seed-bmw-ly"] .change').count() == 0, oldest)

        await page1.fill("#searchInput", "SK")
        await page1.wait_for_timeout(300)
        sk_count = len([e for e in SEED if "SK" in e["station"]])
        check("주유소 검색", await page1.locator(".fuel-entry").count() == sk_count,
              f"{await page1.locator('.entry').count()} vs {sk_count}")
        check("검색 건수 표시", "검색" in (await page1.inner_text("#listCount")),
              await page1.inner_text("#listCount"))
        await page1.fill("#searchInput", "5만원권")
        await page1.wait_for_timeout(300)
        check("메모 검색", await page1.locator(".fuel-entry").count() == 1,
              str(await page1.locator(".fuel-entry").count()))
        await page1.fill("#searchInput", "없는주유소")
        await page1.wait_for_timeout(300)
        check("검색 결과 없음 안내", await page1.is_visible("#emptyState"))
        check("검색 결과 없음 문구", "찾는 기록이 없어요" in (await page1.inner_text("#emptyTitle")),
              await page1.inner_text("#emptyTitle"))
        await page1.click("#searchClear")
        await page1.wait_for_timeout(300)
        check("검색 지우기", await page1.locator(".fuel-entry").count() == len(SEED),
              str(await page1.locator(".fuel-entry").count()))

        # ═════════════════════════════════════════════
        print("\n[7] 상세 · 수정 · 삭제")
        await open_detail(page1, "seed-bmw-today")
        body = await page1.inner_text("#detailBody")
        check("상세 차량명", "BMW 520d" in body, body[:120])
        check("상세 유종", "디젤" in body)
        check("상세 날짜", f"{TODAY.year}년 {TODAY.month}월 {TODAY.day}일" in body, body[:160])
        check("상세 금액", "77,000" in body)
        check("상세 주유량", "50" in body and "L" in body)
        check("상세 단가", "1,540" in body and "원/L" in body)
        check("상세 주행거리", "23,450" in body and "km" in body)
        check("상세 주유소", "SK 셀프주유소 고양동점" in body)
        check("상세 메모", "셀프 주유" in body)
        check("상세 등락 문장", "20원 내렸어요" in body, body[-160:])
        check("상세 사진 있음", await page1.locator("#detailBody .detail-photos img").count() == 1)

        await page1.click('#detailBody [data-zoom="0"]')
        await page1.wait_for_timeout(250)
        check("상세 사진 크게 보기", await page1.is_visible("#zoomWrap"))
        check("확대 사진 = 첨부 사진",
              (await page1.get_attribute("#zoomImg", "src")) == receipt_url)
        await page1.click("#zoomClose")
        await page1.wait_for_timeout(150)

        await page1.click("#detailEdit")
        await page1.wait_for_timeout(350)
        check("수정 시트 열림", await page1.is_visible("#addWrap"))
        check("수정 제목", (await page1.inner_text("#addTitle")) == "주유 기록 수정")
        check("수정 값 채워짐", (await page1.input_value("#fAmount")) == "77,000",
              await page1.input_value("#fAmount"))
        check("수정 주행거리 채워짐", (await page1.input_value("#fOdo")) == "23,450")
        await page1.fill("#fAmount", "88000")
        check("수정 중 단가 자동 계산 1,760", (await page1.input_value("#fPrice")) == "1,760",
              await page1.input_value("#fPrice"))
        await page1.click("#addSave")
        await page1.wait_for_timeout(500)
        edited = await page1.evaluate(
            "() => JSON.parse(localStorage.getItem('fueldiary.v1')).items.find(i => i.id === 'seed-bmw-today')")
        check("수정 저장 금액", edited["amount"] == 88000, str(edited["amount"]))
        check("수정 저장 단가", edited["price"] == 1760, str(edited["price"]))
        check("수정해도 등록 시각 유지", edited["createdAt"] == 100, str(edited["createdAt"]))
        check("수정해도 사진 유지", len(edited["photos"]) == 1)
        card_txt = await page1.inner_text('.fuel-entry[data-id="seed-bmw-today"]')
        check("목록에 수정 반영", "88,000원" in card_txt and "1,760원/L" in card_txt, card_txt)
        await page1.click('#vehicleTabs button[data-vehicle="all"]')
        await page1.wait_for_timeout(250)
        check("수정 후 요약 반영", (await page1.inner_text("#sumMonth")) == f"{month_total(SEED) + 11000:,}",
              f"{await page1.inner_text('#sumMonth')}")

        await open_detail(page1, "seed-bmw-ly")
        await page1.click("#detailDelete")
        await page1.wait_for_timeout(300)
        check("삭제 확인 창", await page1.is_visible("#confirmWrap"))
        check("확인 창에 날짜", str(LAST_YEAR.year) in (await page1.inner_text("#confirmDesc")),
              await page1.inner_text("#confirmDesc"))
        await page1.click("#confirmCancel")
        await page1.wait_for_timeout(250)
        check("취소하면 그대로", await page1.locator(".fuel-entry").count() == len(SEED),
              str(await page1.locator(".fuel-entry").count()))
        await page1.click("#detailDelete")
        await page1.wait_for_timeout(250)
        await page1.click("#confirmOk")
        await page1.wait_for_timeout(450)
        check("삭제 후 상세 닫힘", await page1.is_hidden("#detailWrap"))
        check("삭제 후 목록 1건 감소", await page1.locator(".fuel-entry").count() == len(SEED) - 1,
              str(await page1.locator(".fuel-entry").count()))
        left = await page1.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).items")
        check("삭제가 저장됨", len(left) == len(SEED) - 1, str(len(left)))
        check("삭제한 기록 없음", not any(e["id"] == "seed-bmw-ly" for e in left))

        # ═════════════════════════════════════════════
        print("\n[8] JSON 백업 · 복원")
        await page1.click("#moreBtn")
        await page1.wait_for_timeout(300)
        check("더보기 시트", await page1.is_visible("#moreWrap"))
        info = await page1.inner_text("#moreInfo")
        check("백업 정보 표시",
              f"기록 {len(SEED) - 1}건" in info and f"정비 {len(SEED_MAINT)}건" in info
              and "사진 2장" in info, info)
        await page1.click("#moreClose")
        await page1.wait_for_timeout(200)
        await page1.click("#moreBtn")
        await page1.wait_for_timeout(200)

        backup_path = os.path.join(FIX, "backup.json")
        try:
            async with page1.expect_download(timeout=12000) as dl_info:
                await page1.click("#backupBtn")
            dl = await dl_info.value
            await dl.save_as(backup_path)
            check("백업 파일 이름",
                  dl.suggested_filename == f"fuel-diary-backup-{TODAY.isoformat()}.json",
                  dl.suggested_filename)
            data = json.load(open(backup_path, encoding="utf-8"))
            check("백업 JSON app", data.get("app") == "fuel-diary", str(data.get("app")))
            check("백업 기록 수", len(data.get("items", [])) == len(SEED) - 1,
                  str(len(data.get("items", []))))
            check("백업에 사진 포함", any(it.get("photos") for it in data["items"]))
            check("백업에 정비 기록 포함", len(data.get("maint", [])) == len(SEED_MAINT),
                  str(len(data.get("maint", []))))
            check("백업에 정비 사진 포함", any(it.get("photos") for it in data.get("maint", [])))
            oil = [it for it in data.get("maint", []) if it["id"] == "m-bmw-oil"]
            check("백업 정비 내용", bool(oil) and oil[0]["cost"] == 89000 and oil[0]["odo"] == 15861,
                  str(oil[:1]))
            check("백업 후 시트 닫힘", await page1.is_hidden("#moreWrap"))
        except Exception as exc:
            backup_path = None
            check("백업 내려받기", False, str(exc))

        if backup_path:
            ctx2, page2 = await new_page(browser)
            await goto(page2, port)
            check("복원 전 빈 목록", await page2.locator(".fuel-entry").count() == 0)
            await page2.click("#moreBtn")
            await page2.wait_for_timeout(250)
            await page2.set_input_files("#restoreInput", backup_path)
            await page2.wait_for_timeout(700)
            check("복원 확인 창", await page2.is_visible("#confirmWrap"))
            check("복원 건수 안내",
                  f"{len(SEED) - 1}건" in (await page2.inner_text("#confirmTitle"))
                  and f"정비 {len(SEED_MAINT)}건" in (await page2.inner_text("#confirmTitle")),
                  await page2.inner_text("#confirmTitle"))
            await page2.click("#confirmOk")
            await page2.wait_for_timeout(700)
            check("복원 후 목록", await page2.locator(".fuel-entry").count() == len(SEED) - 1,
                  str(await page2.locator(".fuel-entry").count()))
            restored = await page2.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).items")
            today_entry = [e for e in restored if e["id"] == "seed-bmw-today"][0]
            check("복원 사진 동일", today_entry["photos"][0] == receipt_url)
            check("복원 금액", today_entry["amount"] == 88000, str(today_entry["amount"]))
            check("복원 요약", (await page2.inner_text("#sumYear")) == won(year_total(SEED) + 11000),
                  f"{await page2.inner_text('#sumYear')} vs {won(year_total(SEED) + 11000)}")

            restored_maint = await page2.evaluate(
                "() => JSON.parse(localStorage.getItem('fueldiary.v1')).maint")
            check("복원 정비 기록 수", len(restored_maint) == len(SEED_MAINT), str(len(restored_maint)))
            await page2.click('#modeTabs button[data-mode="maint"]')
            await page2.wait_for_timeout(300)
            check("복원 후 정비 목록", await page2.locator(".maint-entry").count() == len(SEED_MAINT),
                  str(await page2.locator(".maint-entry").count()))
            check("복원 후 정비 사진",
                  await page2.locator('.maint-entry[data-id="m-bmw-oil"] .cam').count() == 1)
            check("복원 후 정비 요약", (await page2.inner_text("#mSumYear")) == won(maint_year_total(SEED_MAINT)),
                  f"{await page2.inner_text('#mSumYear')} vs {won(maint_year_total(SEED_MAINT))}")

            await page2.click("#moreBtn")
            await page2.wait_for_timeout(200)
            bad = os.path.join(FIX, "bad.json")
            open(bad, "w", encoding="utf-8").write('{"hello": "world"}')
            await page2.set_input_files("#restoreInput", bad)
            await page2.wait_for_timeout(500)
            check("잘못된 백업 안내", "백업 파일이 아니에요" in (await page2.inner_text("#toast")),
                  await page2.inner_text("#toast"))
            check("잘못된 백업은 그대로", await page2.locator(".fuel-entry").count() == len(SEED) - 1)

            # 옛 백업(주유만)도 그대로 복원되고 정비는 비워진다
            if await page2.is_visible("#moreWrap"):
                await page2.click("#moreClose")
                await page2.wait_for_timeout(200)
            await page2.click("#moreBtn")
            await page2.wait_for_timeout(200)
            old = os.path.join(FIX, "old_backup.json")
            json.dump({"app": "fuel-diary", "version": 1, "items": SEED[:2]}, open(old, "w", encoding="utf-8"))
            await page2.set_input_files("#restoreInput", old)
            await page2.wait_for_timeout(600)
            await page2.click("#confirmOk")
            await page2.wait_for_timeout(600)
            after_old = await page2.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1'))")
            check("옛 백업 주유 복원", len(after_old["items"]) == 2, str(len(after_old["items"])))
            check("옛 백업이면 정비 0건", len(after_old.get("maint", [])) == 0,
                  str(len(after_old.get("maint", []))))
            check("옛 백업 정비 목록 비움", await page2.locator(".maint-entry").count() == 0,
                  str(await page2.locator(".maint-entry").count()))
            await page2.click('#modeTabs button[data-mode="fuel"]')
            await page2.wait_for_timeout(200)
            await ctx2.close()
        await ctx1.close()

        # ═════════════════════════════════════════════
        print("\n[9] ⛽ 주유 / 🔧 정비 탭 · 정비 요약 · 주요 항목")
        ctx6, page6 = await new_page(browser, seed=SEED, maint=SEED_MAINT)
        await goto(page6, port)
        await page6.wait_for_timeout(200)

        check("시작은 주유 탭",
              (await page6.get_attribute('#modeTabs button[data-mode="fuel"]', "aria-selected")) == "true")
        check("주유 FAB 라벨", (await page6.inner_text("#addBtnLabel")) == "주유 기록",
              await page6.inner_text("#addBtnLabel"))
        check("주유 화면만 보임",
              await page6.is_visible("#fuelPane") and await page6.is_hidden("#maintPane"))
        check("정비 요약은 숨김", await page6.is_hidden("#maintSummaryCard"))
        modes = await page6.locator("#modeTabs button").all_inner_texts()
        check("탭 2개 주유·정비", len(modes) == 2 and "주유" in modes[0] and "정비" in modes[1], str(modes))

        await page6.click('#modeTabs button[data-mode="maint"]')
        await page6.wait_for_timeout(300)
        check("정비 탭 선택됨",
              (await page6.get_attribute('#modeTabs button[data-mode="maint"]', "aria-selected")) == "true"
              and (await page6.evaluate("document.documentElement.dataset.mode")) == "maint")
        check("정비 FAB 라벨", (await page6.inner_text("#addBtnLabel")) == "정비 기록",
              await page6.inner_text("#addBtnLabel"))
        check("정비 화면만 보임",
              await page6.is_visible("#maintPane") and await page6.is_hidden("#fuelPane"))
        check("주유 요약 숨김", await page6.is_hidden("#summaryCard"))
        check("주유 기록은 그대로",
              await page6.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).items.length")
              == len(SEED))

        await page6.click('#vehicleTabs button[data-vehicle="all"]')
        await page6.wait_for_timeout(200)
        check("정비 이번 달 합계",
              (await page6.inner_text("#mSumMonth")) == f"{maint_month_total(SEED_MAINT):,}",
              f"{await page6.inner_text('#mSumMonth')} vs {maint_month_total(SEED_MAINT):,}")
        check("정비 이번 달 건수",
              (await page6.inner_text("#mSumMonthMeta")) == f"{maint_month_count(SEED_MAINT)}건",
              await page6.inner_text("#mSumMonthMeta"))
        check("정비 올해 합계",
              (await page6.inner_text("#mSumYear")) == won(maint_year_total(SEED_MAINT)),
              f"{await page6.inner_text('#mSumYear')} vs {won(maint_year_total(SEED_MAINT))}")
        oil = key_last(SEED_MAINT, "엔진오일")
        check("마지막 정비 항목", (await page6.inner_text("#mSumLast")) == oil["item"],
              await page6.inner_text("#mSumLast"))
        check("마지막 정비 날짜·km",
              plain_date(oil["date"]) in (await page6.inner_text("#mSumLastCaption"))
              and "15,861km" in (await page6.inner_text("#mSumLastCaption")),
              await page6.inner_text("#mSumLastCaption"))
        check("정비 요약 pill 전체", (await page6.inner_text("#mSumPill")) == "전체")

        keys = await page6.locator("#maintKeyGrid .key-item").count()
        check("주요 항목 8칸 (전체)", keys == 8, str(keys))
        oil_key = await page6.inner_text('#maintKeyGrid .key-item[data-item="엔진오일"]')
        check("엔진오일 마지막 정비 칩", plain_date(oil["date"]) in oil_key and "15,861km" in oil_key, oil_key)
        air_key = await page6.inner_text('#maintKeyGrid .key-item[data-item="에어컨 필터"]')
        check("기록 없는 항목 표시", "기록 없음" in air_key, air_key)
        tire_key = await page6.inner_text('#maintKeyGrid .key-item[data-item="타이어"]')
        check("타이어 마지막 정비 칩", "12,000km" in tire_key, tire_key)

        check("정비 목록 건수", await page6.locator(".maint-entry").count() == len(SEED_MAINT),
              str(await page6.locator(".maint-entry").count()))
        check("정비 건수 표시", (await page6.inner_text("#maintCount")) == f"전체 {len(SEED_MAINT)}건",
              await page6.inner_text("#maintCount"))
        card = await page6.inner_text('.maint-entry[data-id="m-bmw-oil"]')
        check("정비 카드 항목·차량", "엔진오일" in card and "BMW 520d" in card, card)
        check("정비 카드 날짜·정비소",
              pretty_date(oil["date"]) in card and "BMW 코오롱 모터스" in card, card)
        check("정비 카드 비용", "89,000원" in card, card)
        check("정비 카드 주행거리", "15,861km" in card, card)
        check("정비 카드 메모", "1년 주기로 교체" in card, card)
        check("정비 카드 사진 표시", "📷 1" in card, card)
        blank_card = await page6.inner_text('.maint-entry[data-id="m-coleos-tire"]')
        check("비용 없는 기록은 —", "—" in blank_card, blank_card)
        seps = await page6.locator("#maintList .month-sep").all_inner_texts()
        check("정비 월별 묶음", len(seps) >= 2, str(seps))

        await page6.click('#vehicleTabs button[data-vehicle="bmw"]')
        await page6.wait_for_timeout(250)
        bmw_m = [e for e in SEED_MAINT if e["vehicle"] == "bmw"]
        check("BMW 정비만 보임", await page6.locator('.maint-entry[data-vehicle="coleos"]').count() == 0)
        check("BMW 정비 건수", await page6.locator(".maint-entry").count() == len(bmw_m),
              f"{await page6.locator('.maint-entry').count()} vs {len(bmw_m)}")
        check("BMW 정비 이번 달",
              (await page6.inner_text("#mSumMonth")) == f"{maint_month_total(SEED_MAINT, 'bmw'):,}",
              await page6.inner_text("#mSumMonth"))
        check("BMW는 요소수 칸 포함",
              await page6.locator('#maintKeyGrid .key-item[data-item="요소수"]').count() == 1)
        check("BMW 주요 항목 9칸", await page6.locator("#maintKeyGrid .key-item").count() == 9,
              str(await page6.locator("#maintKeyGrid .key-item").count()))

        await page6.click('#vehicleTabs button[data-vehicle="coleos"]')
        await page6.wait_for_timeout(250)
        check("콜레오스 정비 1건", await page6.locator(".maint-entry").count() == 1,
              str(await page6.locator(".maint-entry").count()))
        check("콜레오스엔 요소수 칸 없음",
              await page6.locator('#maintKeyGrid .key-item[data-item="요소수"]').count() == 0)
        check("콜레오스 주요 항목 8칸", await page6.locator("#maintKeyGrid .key-item").count() == 8)

        await page6.click('#vehicleTabs button[data-vehicle="all"]')
        await page6.click('#modeTabs button[data-mode="fuel"]')
        await page6.wait_for_timeout(250)
        check("주유 탭 돌아오면 기록 그대로", await page6.locator(".fuel-entry").count() == len(SEED),
              str(await page6.locator(".fuel-entry").count()))
        check("주유 탭 돌아오면 요약 그대로", (await page6.inner_text("#sumYear")) == won(year_total(SEED)),
              await page6.inner_text("#sumYear"))

        # 오래된(주유만 있던 v1) 저장도 그대로 열린다
        ctx7, page7 = await new_page(browser)
        await page7.add_init_script(
            "localStorage.setItem('fueldiary.v1', " + json.dumps(json.dumps({"version": 1, "items": SEED})) + ");")
        await goto(page7, port)
        check("v1 저장도 그대로 열림", await page7.locator(".fuel-entry").count() == len(SEED),
              str(await page7.locator(".fuel-entry").count()))
        check("v1엔 정비 0건", await page7.evaluate("() => window.__fueldiary.maint.length") == 0)
        check("v1 주유 합계 유지", (await page7.inner_text("#sumYear")) == won(year_total(SEED)))
        await page7.click('#modeTabs button[data-mode="maint"]')
        await page7.wait_for_timeout(250)
        check("정비 비었을 때 안내", await page7.is_visible("#maintEmpty"))
        check("정비 빈 안내 문구",
              "아직 정비 기록이 없어요" in (await page7.inner_text("#maintEmptyTitle")),
              await page7.inner_text("#maintEmptyTitle"))
        await ctx7.close()

        # ═════════════════════════════════════════════
        print("\n[10] 정비 기록 추가 · 직접 입력 · 수정 · 삭제")
        await page6.click('#modeTabs button[data-mode="maint"]')
        await page6.wait_for_timeout(200)
        await page6.click("#addBtn")
        await page6.wait_for_selector("#maintWrap:not([hidden])")
        await page6.wait_for_timeout(250)
        check("정비 시트 열림", await page6.is_visible("#maintWrap"))
        check("제목 '정비 기록 추가'", (await page6.inner_text("#maintTitle")) == "정비 기록 추가",
              await page6.inner_text("#maintTitle"))
        check("정비 날짜 기본 오늘", (await page6.input_value("#mDate")) == TODAY.isoformat(),
              await page6.input_value("#mDate"))
        check("정비 기본 차량 BMW",
              (await page6.get_attribute('#maintVehicleSeg button[data-vehicle="bmw"]', "aria-selected")) == "true")
        chips = await page6.locator("#maintItemChips button").all_inner_texts()
        joined = " | ".join(chips)
        want = ["엔진오일", "타이어", "에어컨 필터", "와이퍼", "브레이크 패드", "배터리", "워셔액", "점검/수리"]
        check("대중적 정비 칩 8종", all(w in joined for w in want), joined)
        check("디젤이면 요소수 칩", "요소수" in joined and len(chips) == 9, joined)

        await page6.click('#maintVehicleSeg button[data-vehicle="coleos"]')
        await page6.wait_for_timeout(200)
        chips2 = await page6.locator("#maintItemChips button").all_inner_texts()
        check("휘발유면 요소수 칩 없음", not any("요소수" in c for c in chips2), str(chips2))
        check("휘발유 칩은 8개", len(chips2) == 8, str(len(chips2)))

        await page6.click('#maintItemChips button[data-item="배터리"]')
        check("칩 누르면 항목 입력", (await page6.input_value("#mItem")) == "배터리",
              await page6.input_value("#mItem"))
        check("칩 선택 표시",
              (await page6.get_attribute('#maintItemChips button[data-item="배터리"]', "aria-pressed")) == "true")
        await page6.fill("#mCost", "150000")
        await page6.fill("#mOdo", "13500")
        check("비용 콤마 표시", (await page6.input_value("#mCost")) == "150,000",
              await page6.input_value("#mCost"))
        check("주행거리 콤마 표시", (await page6.input_value("#mOdo")) == "13,500",
              await page6.input_value("#mOdo"))
        await page6.fill("#mShop", "현대오일뱅크 정비")
        await page6.fill("#mMemo", "3년 만에 교체")
        await page6.set_input_files("#maintPhotoInput", [photo_path])
        await page6.wait_for_selector("#cropWrap:not([hidden])")
        await page6.wait_for_function("() => !window.CropKit || !window.CropKit.state.busy")
        await page6.wait_for_timeout(120)
        check("정비 사진도 크롭 모달", await page6.is_visible("#cropWrap"))
        await page6.click("#cropOriginal")
        await page6.wait_for_selector("#maintPhotoGrid .photo-cell")
        check("정비 사진 1장", await page6.locator("#maintPhotoGrid .photo-cell").count() == 1)
        shot = await page6.evaluate("() => window.__fueldiary.mform.photos[0]")
        check("정비 사진도 JPEG 압축", shot.startswith("data:image/jpeg;base64,"), shot[:32])

        await page6.click("#maintSave")
        await page6.wait_for_timeout(500)
        check("정비 저장 후 시트 닫힘", await page6.is_hidden("#maintWrap"))
        check("정비 저장 토스트", "저장" in (await page6.inner_text("#toast")), await page6.inner_text("#toast"))
        saved = await page6.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).maint")
        fresh = [e for e in saved if e["id"] not in [s["id"] for s in SEED_MAINT]]
        check("정비 1건 저장", len(fresh) == 1, str(len(fresh)))
        rec = fresh[0] if fresh else {}
        check("저장 항목 배터리", rec.get("item") == "배터리", str(rec.get("item")))
        check("저장 차량 coleos", rec.get("vehicle") == "coleos", str(rec.get("vehicle")))
        check("저장 비용 150000", rec.get("cost") == 150000, str(rec.get("cost")))
        check("저장 주행거리 13500", rec.get("odo") == 13500, str(rec.get("odo")))
        check("저장 정비소", rec.get("station") == "현대오일뱅크 정비", str(rec.get("station")))
        check("저장 메모", rec.get("memo") == "3년 만에 교체", str(rec.get("memo")))
        check("저장 날짜 오늘", rec.get("date") == TODAY.isoformat(), str(rec.get("date")))
        check("저장 사진 1장", len(rec.get("photos", [])) == 1)
        check("정비 목록에 추가됨",
              await page6.locator(f'.maint-entry[data-id="{rec.get("id")}"]').count() == 1)
        check("이번 달 정비비 반영",
              (await page6.inner_text("#mSumMonth")) == f"{maint_month_total(SEED_MAINT) + 150000:,}",
              await page6.inner_text("#mSumMonth"))

        # 직접 입력 · 비용 없이
        await page6.click("#addBtn")
        await page6.wait_for_selector("#maintWrap:not([hidden])")
        await page6.wait_for_timeout(250)
        await page6.click("#maintSave")
        await page6.wait_for_timeout(250)
        check("항목 없이 저장 막힘",
              await page6.is_visible("#maintWrap") and "정비 항목" in (await page6.inner_text("#toast")),
              await page6.inner_text("#toast"))
        await page6.fill("#mItem", "하부 점검")
        check("직접 입력 반영", (await page6.evaluate("() => window.__fueldiary.mform.item")) == "하부 점검")
        check("직접 입력이면 선택된 칩 없음",
              await page6.locator('#maintItemChips button[aria-pressed="true"]').count() == 0)
        await page6.click("#maintSave")
        await page6.wait_for_timeout(450)
        saved2 = await page6.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).maint")
        custom = [e for e in saved2 if e["item"] == "하부 점검"]
        check("직접 입력 저장", len(custom) == 1, str(len(custom)))
        check("비용 없는 기록은 0원", bool(custom) and custom[0]["cost"] == 0,
              str(custom[0]["cost"] if custom else None))
        if custom:
            check("비용 없이도 카드에 —",
                  "—" in (await page6.inner_text(f'.maint-entry[data-id="{custom[0]["id"]}"]')))

        # 상세 · 수정
        await page6.click(f'.maint-entry[data-id="{rec.get("id")}"] [data-mopen]')
        await page6.wait_for_selector("#detailWrap:not([hidden])")
        await page6.wait_for_timeout(250)
        body = await page6.inner_text("#detailBody")
        check("정비 상세 제목", (await page6.inner_text("#detailName")) == "정비 기록")
        check("정비 상세 항목", "배터리" in body, body[:120])
        check("정비 상세 차량", "그랑 콜레오스" in body)
        check("정비 상세 금액", "150,000" in body)
        check("정비 상세 주행거리", "13,500" in body and "km" in body)
        check("정비 상세 정비소", "현대오일뱅크 정비" in body)
        check("정비 상세 메모", "3년 만에 교체" in body)
        check("정비 상세 첫 기록 문장", "첫 배터리 기록" in body, body[-160:])
        check("정비 상세 사진", await page6.locator("#detailBody .detail-photos img").count() == 1)
        await page6.click('#detailBody [data-zoom="0"]')
        await page6.wait_for_timeout(250)
        check("정비 상세 사진 크게", await page6.is_visible("#zoomWrap"))
        await page6.click("#zoomClose")
        await page6.wait_for_timeout(150)

        await page6.click("#detailEdit")
        await page6.wait_for_timeout(350)
        check("정비 수정 제목", (await page6.inner_text("#maintTitle")) == "정비 기록 수정",
              await page6.inner_text("#maintTitle"))
        check("정비 수정 값 채워짐", (await page6.input_value("#mCost")) == "150,000",
              await page6.input_value("#mCost"))
        check("정비 수정 항목 유지", (await page6.input_value("#mItem")) == "배터리")
        check("정비 수정 사진 유지", await page6.locator("#maintPhotoGrid .photo-cell").count() == 1)
        await page6.fill("#mCost", "165000")
        await page6.click("#maintSave")
        await page6.wait_for_timeout(500)
        updated = [e for e in await page6.evaluate(
            "() => JSON.parse(localStorage.getItem('fueldiary.v1')).maint") if e["id"] == rec.get("id")]
        check("수정 비용 저장", bool(updated) and updated[0]["cost"] == 165000,
              str(updated[0]["cost"] if updated else None))
        check("수정해도 등록 시각 유지",
              bool(updated) and updated[0]["createdAt"] == rec.get("createdAt"))
        check("수정 목록 반영",
              "165,000원" in (await page6.inner_text(f'.maint-entry[data-id="{rec.get("id")}"]')))
        check("수정 요약 반영",
              (await page6.inner_text("#mSumMonth")) == f"{maint_month_total(SEED_MAINT) + 165000:,}",
              await page6.inner_text("#mSumMonth"))

        # 삭제
        await page6.click(f'.maint-entry[data-id="{rec.get("id")}"] [data-mopen]')
        await page6.wait_for_selector("#detailWrap:not([hidden])")
        await page6.wait_for_timeout(250)
        await page6.click("#detailDelete")
        await page6.wait_for_timeout(300)
        check("정비 삭제 확인 창", await page6.is_visible("#confirmWrap"))
        check("정비 삭제 문구", "배터리" in (await page6.inner_text("#confirmDesc")),
              await page6.inner_text("#confirmDesc"))
        await page6.click("#confirmCancel")
        await page6.wait_for_timeout(250)
        check("정비 삭제 취소하면 그대로",
              await page6.locator(f'.maint-entry[data-id="{rec.get("id")}"]').count() == 1)
        await page6.click("#detailDelete")
        await page6.wait_for_timeout(250)
        await page6.click("#confirmOk")
        await page6.wait_for_timeout(450)
        check("정비 삭제 후 상세 닫힘", await page6.is_hidden("#detailWrap"))
        check("정비 삭제 목록 반영",
              await page6.locator(f'.maint-entry[data-id="{rec.get("id")}"]').count() == 0)
        left_m = await page6.evaluate("() => JSON.parse(localStorage.getItem('fueldiary.v1')).maint")
        check("정비 삭제 저장됨", not any(e["id"] == rec.get("id") for e in left_m), str(len(left_m)))

        # 주요 항목 칩을 누르면 그 항목으로 바로 기록
        await page6.click('#maintKeyGrid .key-item[data-item="엔진오일"]')
        await page6.wait_for_selector("#maintWrap:not([hidden])")
        await page6.wait_for_timeout(250)
        check("주요 항목 칩 → 그 항목으로 추가", (await page6.input_value("#mItem")) == "엔진오일",
              await page6.input_value("#mItem"))
        check("그 항목 칩이 선택됨",
              (await page6.get_attribute('#maintItemChips button[data-item="엔진오일"]', "aria-pressed")) == "true")
        await page6.click("#maintClose")
        await page6.wait_for_timeout(200)
        await ctx6.close()

        # ═════════════════════════════════════════════
        print("\n[11] 390 / 1280 레이아웃 · 모달 고정 · 스크린샷")
        ctx3, page3 = await new_page(browser, width=390, height=844, seed=SEED, maint=SEED_MAINT)
        await goto(page3, port)
        await page3.wait_for_timeout(300)
        overflow = await page3.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("390 홈 가로 넘침 0", overflow <= 1, f"{overflow}px")
        await page3.screenshot(path=os.path.join(SHOTS, "01_home_390.png"))
        check("01_home_390.png", os.path.getsize(os.path.join(SHOTS, "01_home_390.png")) > 30000)

        await form_open(page3)
        await page3.fill("#fAmount", "80000")
        await page3.fill("#fLiters", "50")
        await page3.fill("#fOdo", "24000")
        await page3.click('#stationChips button[data-station="SK 셀프주유소 고양동점"]')
        await page3.wait_for_timeout(300)
        overflow = await page3.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("390 추가 시트 가로 넘침 0", overflow <= 1, f"{overflow}px")
        body_overflow = await page3.evaluate(
            "() => { const b = document.getElementById('addBody'); return b.scrollWidth - b.clientWidth; }")
        check("390 추가 시트 내용 넘침 0", body_overflow <= 1, f"{body_overflow}px")
        await page3.screenshot(path=os.path.join(SHOTS, "02_add_390.png"))
        check("02_add_390.png", os.path.getsize(os.path.join(SHOTS, "02_add_390.png")) > 30000)
        await form_close(page3)

        await open_detail(page3, "seed-bmw-today")
        overflow = await page3.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("390 상세 가로 넘침 0", overflow <= 1, f"{overflow}px")
        await page3.screenshot(path=os.path.join(SHOTS, "03_detail_390.png"))
        check("03_detail_390.png", os.path.getsize(os.path.join(SHOTS, "03_detail_390.png")) > 30000)
        await page3.click("#detailClose")
        await page3.wait_for_timeout(200)

        # 🔧 정비 탭 (390)
        await page3.click('#modeTabs button[data-mode="maint"]')
        await page3.wait_for_timeout(300)
        overflow = await page3.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("390 정비 탭 가로 넘침 0", overflow <= 1, f"{overflow}px")
        await page3.screenshot(path=os.path.join(SHOTS, "04_v2_maint_home_390.png"))
        check("04_v2_maint_home_390.png",
              os.path.getsize(os.path.join(SHOTS, "04_v2_maint_home_390.png")) > 30000)

        # 모달 화면 고정 — 스크롤해 둔 채 열어도 배경이 흔들리지 않고 돌아온다
        await page3.evaluate("window.scrollTo(0, 240)")
        await page3.wait_for_timeout(250)
        await page3.click("#addBtn")
        await page3.wait_for_selector("#maintWrap:not([hidden])")
        await page3.wait_for_timeout(300)
        check("정비 시트 열면 배경 잠금",
              await page3.evaluate("document.body.classList.contains('modal-open')"))
        check("정비 시트 열면 body fixed",
              (await page3.evaluate("getComputedStyle(document.body).position")) == "fixed")
        check("정비 시트 열면 top = 스크롤 위치",
              (await page3.evaluate("document.body.style.top")) == "-240px",
              await page3.evaluate("document.body.style.top"))
        overflow = await page3.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("390 정비 시트 가로 넘침 0", overflow <= 1, f"{overflow}px")
        body_overflow = await page3.evaluate(
            "() => { const b = document.getElementById('maintBody'); return b.scrollWidth - b.clientWidth; }")
        check("390 정비 시트 내용 넘침 0", body_overflow <= 1, f"{body_overflow}px")
        fonts = await page3.evaluate(
            "() => ['#mDate', '#mItem', '#mOdo', '#mCost', '#mShop', '#mMemo']"
            ".map(s => parseFloat(getComputedStyle(document.querySelector(s)).fontSize))")
        check("정비 입력 글자 16px 이상", all(f >= 16 for f in fonts), str(fonts))
        await page3.click('#maintItemChips button[data-item="엔진오일"]')
        await page3.fill("#mCost", "89000")
        await page3.fill("#mOdo", "15861")
        await page3.wait_for_timeout(250)
        await page3.screenshot(path=os.path.join(SHOTS, "05_v2_maint_add_390.png"))
        check("05_v2_maint_add_390.png",
              os.path.getsize(os.path.join(SHOTS, "05_v2_maint_add_390.png")) > 30000)
        await page3.click("#maintClose")
        await page3.wait_for_timeout(350)
        check("정비 시트 닫으면 잠금 풀림",
              not await page3.evaluate("document.body.classList.contains('modal-open')"))
        back_y = await page3.evaluate("window.pageYOffset")
        check("정비 시트 닫으면 스크롤 복원", abs(back_y - 240) <= 2, str(back_y))
        await ctx3.close()

        ctx4, page4 = await new_page(browser, width=1280, height=900, seed=SEED, maint=SEED_MAINT)
        await goto(page4, port)
        await page4.wait_for_timeout(300)
        overflow = await page4.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("1280 가로 넘침 0", overflow <= 1, f"{overflow}px")
        cols = await page4.evaluate("""() => {
            const side = document.querySelector('.side').getBoundingClientRect();
            const main = document.querySelector('.main').getBoundingClientRect();
            return { sideRight: side.right, mainLeft: main.left, mainTop: main.top, sideWidth: side.width };
        }""")
        check("1280 두 단 배치", cols["sideRight"] <= cols["mainLeft"] and cols["mainTop"] < 200, str(cols))
        await page4.click("#addBtn")
        await page4.wait_for_selector("#addWrap:not([hidden])")
        await page4.wait_for_timeout(300)
        overflow = await page4.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("1280 주유 시트 가로 넘침 0", overflow <= 1, f"{overflow}px")
        await page4.click("#addClose")
        await page4.wait_for_timeout(200)
        await page4.click('#modeTabs button[data-mode="maint"]')
        await page4.wait_for_timeout(300)
        overflow = await page4.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("1280 정비 탭 가로 넘침 0", overflow <= 1, f"{overflow}px")
        await page4.screenshot(path=os.path.join(SHOTS, "06_desktop_1280.png"))
        check("06_desktop_1280.png",
              os.path.getsize(os.path.join(SHOTS, "06_desktop_1280.png")) > 30000)
        await page4.click("#addBtn")
        await page4.wait_for_selector("#maintWrap:not([hidden])")
        await page4.wait_for_timeout(300)
        overflow = await page4.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("1280 정비 시트 가로 넘침 0", overflow <= 1, f"{overflow}px")
        await page4.click("#maintClose")
        await ctx4.close()

        # ═════════════════════════════════════════════
        print("\n[12] 오프라인 실행")
        ctx5, page5 = await new_page(browser, seed=SEED, maint=SEED_MAINT)
        await goto(page5, port)
        try:
            await page5.evaluate("navigator.serviceWorker.ready.then(r => !!(r && r.active))")
            await page5.wait_for_timeout(800)
            await ctx5.set_offline(True)
            await page5.reload(wait_until="domcontentloaded")
            await page5.wait_for_function("document.documentElement.dataset.ready === '1'", timeout=12000)
            check("오프라인에서도 앱이 열림", True)
            check("오프라인 목록", await page5.locator(".fuel-entry").count() == len(SEED),
                  f"{await page5.locator('.entry').count()}건")
            check("오프라인 요약", (await page5.inner_text("#sumYear")) == won(year_total(SEED)),
                  await page5.inner_text("#sumYear"))
        except Exception as exc:
            check("오프라인 실행", False, str(exc))
        finally:
            try:
                await ctx5.set_offline(False)
            except Exception:
                pass
            await ctx5.close()

        # ═════════════════════════════════════════════
        print("\n[12b] 사진 자르기(크롭) 모달 · 자동 맞춤")
        ctx6, page7 = await new_page(browser)
        await goto(page7, port)
        await form_open(page7)
        await page7.fill("#fAmount", "70000")
        await page7.fill("#fPrice", "1750")
        scroll_before = await page7.evaluate("window.scrollY")

        await page7.set_input_files("#photoInput", [doc_path])
        await crop_ready(page7)
        check("사진 고르면 크롭 모달", await page7.is_visible("#cropWrap"))
        check("크롭 제목", "사진 자르기" in (await page7.inner_text(".crop-title")))
        check("1 / 1 표시", (await page7.inner_text("#cropStep")).strip() == "1 / 1",
              await page7.inner_text("#cropStep"))
        check("모달 role=dialog", await page7.get_attribute(".crop-panel", "aria-modal") == "true")
        check("비율 칩 4개", await page7.locator("#cropChips button").all_inner_texts()
              == ["자유", "1:1", "3:4", "4:3"], await page7.locator("#cropChips button").all_inner_texts())
        check("기본은 자유", await page7.get_attribute('#cropChips button[data-ratio="free"]', "aria-pressed") == "true")
        check("모서리 핸들 4개", await page7.locator(".crop-handle").count() == 4)
        check("자동 맞춤·회전 버튼", await page7.is_visible("#cropAuto") and await page7.is_visible("#cropRotate"))
        check("자동 맞춤 버튼 이름", "자동 맞춤" in (await page7.inner_text("#cropAuto")),
              await page7.inner_text("#cropAuto"))
        st = await page7.evaluate("window.CropKit.state")
        check("열면 자동 맞춤", st["auto"] is True, str(st.get("auto")))
        ar = st["autoRect"] or {}
        dr_l, dr_t, dr_r, dr_b = doc_rect
        check("자동 영역 = 영수증(왼·오른)",
              abs(ar.get("x", 0) - dr_l) <= 0.05 and abs(ar.get("x", 0) + ar.get("w", 0) - dr_r) <= 0.06, str(ar))
        check("자동 영역 = 영수증(위·아래)",
              abs(ar.get("y", 0) - dr_t) <= 0.05 and abs(ar.get("y", 0) + ar.get("h", 0) - dr_b) <= 0.06, str(ar))
        check("자동 박스는 사진보다 작다",
              st["box"]["w"] < st["fit"]["w"] - 10 and st["box"]["h"] < st["fit"]["h"] - 10, str(st["box"]))
        check("캔버스에 사진이 그려짐", (await page7.evaluate("""() => {
            const c = document.getElementById('cropCanvas');
            const d = c.getContext('2d').getImageData(Math.round(c.width / 2), Math.round(c.height / 2), 1, 1).data;
            return d[3];
        }""")) > 0)
        check("크롭 중 배경 스크롤 잠금", await page7.evaluate(
            "document.documentElement.classList.contains('crop-open')"))
        check("크롭 스테이지 touch-action none", "none" in (await page7.evaluate(
            "getComputedStyle(document.getElementById('cropStage')).touchAction")))
        check("크롭 중 390 가로 넘침 0",
              (await page7.evaluate("document.documentElement.scrollWidth - window.innerWidth")) <= 1)
        await page7.screenshot(path=os.path.join(SHOTS, "06_crop_modal_390.png"))
        check("06_crop_modal_390.png", os.path.getsize(os.path.join(SHOTS, "06_crop_modal_390.png")) > 20000)

        # 비율 칩 · 회전 · 자동 맞춤 다시
        await page7.click('#cropChips button[data-ratio="1:1"]')
        await page7.wait_for_timeout(150)
        st11 = await page7.evaluate("window.CropKit.state")
        check("1:1 칩 → 정사각", abs(st11["box"]["w"] - st11["box"]["h"]) <= 1, str(st11["box"]))
        await page7.click('#cropChips button[data-ratio="3:4"]')
        await page7.wait_for_timeout(150)
        st34 = await page7.evaluate("window.CropKit.state")
        check("3:4 칩", abs(st34["box"]["w"] / st34["box"]["h"] - 0.75) <= 0.02, str(st34["box"]))
        await page7.click('#cropChips button[data-ratio="4:3"]')
        await page7.wait_for_timeout(150)
        st43 = await page7.evaluate("window.CropKit.state")
        check("4:3 칩", abs(st43["box"]["w"] / st43["box"]["h"] - 4 / 3) <= 0.02, str(st43["box"]))
        fit_before = st43["fit"]
        await page7.click("#cropRotate")
        await page7.wait_for_timeout(300)
        st_rot = await page7.evaluate("window.CropKit.state")
        check("↺ 90° 회전", st_rot["rotation"] == 90, str(st_rot["rotation"]))
        check("회전하면 사진 방향 90°",
              abs((st_rot["fit"]["w"] / st_rot["fit"]["h"]) - (fit_before["h"] / fit_before["w"])) <= 0.03,
              f'{fit_before["w"]:.0f}x{fit_before["h"]:.0f} → {st_rot["fit"]["w"]:.0f}x{st_rot["fit"]["h"]:.0f}')
        check("회전 뒤에도 자동 맞춤 유지", st_rot["auto"] is True, str(st_rot.get("auto")))

        box_px = await page7.locator("#cropBox").bounding_box()
        await page7.mouse.move(box_px["x"] + box_px["width"], box_px["y"] + box_px["height"])
        await page7.mouse.down()
        await page7.mouse.move(box_px["x"] + box_px["width"] - 60, box_px["y"] + box_px["height"] - 40, steps=6)
        await page7.mouse.up()
        await page7.wait_for_timeout(150)
        st_drag = await page7.evaluate("window.CropKit.state")
        check("모서리 드래그로 박스 조절", st_drag["box"]["w"] < st_rot["box"]["w"] - 10,
              f'{st_rot["box"]["w"]:.0f} → {st_drag["box"]["w"]:.0f}')
        check("드래그하면 자동 표시 풀림", st_drag["auto"] is False, str(st_drag.get("auto")))
        check("드래그해도 배경 그대로", (await page7.evaluate("window.scrollY")) == scroll_before)

        await page7.click("#cropAuto")
        await page7.wait_for_timeout(250)
        st_auto = await page7.evaluate("window.CropKit.state")
        check("✨ 자동 맞춤 버튼 다시", st_auto["auto"] is True, str(st_auto.get("auto")))
        check("자동 맞춤이 영수증 영역으로 되돌림",
              abs(st_auto["box"]["w"] - st_rot["box"]["w"]) <= 2, f'{st_auto["box"]["w"]:.1f} vs {st_rot["box"]["w"]:.1f}')

        # 적용 → 주유 기록에 첨부
        await page7.click("#cropApply")
        await page7.wait_for_selector("#cropWrap", state="hidden", timeout=15000)
        await page7.wait_for_selector(".photo-cell", timeout=15000)
        check("자르기 적용 → 첨부", await page7.locator(".photo-cell").count() == 1)
        check("적용 후 모달 닫힘", await page7.is_hidden("#cropWrap"))
        data = await page7.evaluate("() => window.__fueldiary.form.photos[0]")
        with Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))) as im:
            check("자른 사진은 고른 비율(4:3)", abs(im.size[0] / im.size[1] - 4 / 3) <= 0.03, str(im.size))
            check("자른 사진 900px 이하 JPEG", im.format == "JPEG" and max(im.size) <= 900, str(im.size))

        # 폴백 · 원본 그대로
        await page7.click('.photo-del[data-remove="0"]')
        await page7.wait_for_timeout(150)
        await page7.set_input_files("#photoInput", [flat_path])
        await crop_ready(page7)
        st_flat = await page7.evaluate("window.CropKit.state")
        check("찾을 게 없으면 자동 맞춤 건너뜀", st_flat["auto"] is False, str(st_flat.get("auto")))
        check("폴백은 사진 전체 박스",
              abs(st_flat["box"]["w"] - st_flat["fit"]["w"]) <= 1
              and abs(st_flat["box"]["h"] - st_flat["fit"]["h"]) <= 1, str(st_flat["box"]))
        await page7.click("#cropOriginal")
        await page7.wait_for_selector(".photo-cell", timeout=15000)
        check("원본 그대로 첨부", await page7.locator(".photo-cell").count() == 1)
        plain = await page7.evaluate("() => window.__fueldiary.form.photos[0]")
        with Image.open(io.BytesIO(base64.b64decode(plain.split(",", 1)[1]))) as im:
            check("원본 그대로는 4:3 유지", abs(im.size[0] / im.size[1] - 4 / 3) < 0.02, str(im.size))

        # 여러 장 1 / N
        await page7.click('.photo-del[data-remove="0"]')
        await page7.wait_for_timeout(150)
        await page7.set_input_files("#photoInput", [doc_path, receipt_path])
        await crop_ready(page7)
        check("여러 장이면 1 / 2", (await page7.inner_text("#cropStep")).strip() == "1 / 2",
              await page7.inner_text("#cropStep"))
        await page7.click("#cropApply")
        await page7.wait_for_function("() => window.CropKit.state.index === 1 && !window.CropKit.state.busy",
                                     timeout=15000)
        check("두 번째 장 2 / 2", (await page7.inner_text("#cropStep")).strip() == "2 / 2",
              await page7.inner_text("#cropStep"))
        await page7.click("#cropOriginal")
        await page7.wait_for_selector("#cropWrap", state="hidden", timeout=15000)
        await page7.wait_for_selector(".photo-cell >> nth=1", timeout=15000)
        check("두 장 모두 담김", await page7.locator(".photo-cell").count() == 2)
        await ctx6.close()

        await browser.close()
    srv.shutdown()

    # ═════════════════════════════════════════════
    print("\n[13] 외부 전송 · 콘솔 오류")
    check("외부 서버로 보내는 요청 0", len(EXTERNAL) == 0, " | ".join(EXTERNAL[:3]))
    real_errors = [e for e in ERRORS if "favicon" not in e.lower()
                   and "ERR_INTERNET_DISCONNECTED" not in e]
    check("콘솔 오류 0", len(real_errors) == 0, " | ".join(real_errors[:4]))

    print("\n" + "─" * 58)
    print(f"통과 {len(PASS)} · 실패 {len(FAIL)} · 경고 {len(WARN)}")
    if WARN:
        for w in WARN:
            print("  ! ", w)
    if FAIL:
        print("\n실패 항목:")
        for f in FAIL:
            print("  ✗ ", f)
        sys.exit(1)
    print("🎉 모든 검증 통과!")
    print("스크린샷:", SHOTS)


if __name__ == "__main__":
    asyncio.run(run())
