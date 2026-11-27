/* 주유일기 · 주유 기록 (v1)
 *  - 두 대(BMW 520d 디젤 / 그랑 콜레오스 휘발유)의 주유 기록을 localStorage 한 곳에 저장
 *  - 금액 · 주유량 · 단가 중 두 칸을 적으면 나머지 한 칸을 자동 계산
 *  - 사진은 canvas 로 900px 이하 JPEG 압축 후 저장 (최대 2장)
 *  - 이번 달 / 올해 주유비, 최근 단가와 직전 주유 대비 등락
 */
(() => {
  'use strict';

  const KEY = 'fueldiary.v1';
  const VERSION = 1;

  const VEHICLES = [
    { id: 'bmw', name: 'BMW 520d', fuel: '디젤', fuelKey: 'diesel' },
    { id: 'coleos', name: '그랑 콜레오스', fuel: '휘발유', fuelKey: 'gas' },
  ];
  const VEH = Object.fromEntries(VEHICLES.map((v) => [v.id, v]));
  const VEH_IDS = VEHICLES.map((v) => v.id);

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));

  /* ── 날짜·숫자 ───────────────────────── */
  const pad2 = (n) => String(n).padStart(2, '0');
  const isoOf = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  const todayISO = () => isoOf(new Date());
  const WEEK = ['일', '월', '화', '수', '목', '금', '토'];

  function parseISO(s) {
    const [y, m, d] = String(s || '').split('-').map(Number);
    return new Date(y || 1970, (m || 1) - 1, d || 1);
  }
  function addDays(iso, n) {
    const d = parseISO(iso);
    d.setDate(d.getDate() + n);
    return isoOf(d);
  }
  const weekday = (iso) => WEEK[parseISO(iso).getDay()];
  const plainDate = (iso) => {
    const d = parseISO(iso);
    return `${d.getMonth() + 1}. ${d.getDate()}`;
  };
  const prettyDate = (iso) => `${plainDate(iso)} (${weekday(iso)})`;
  const fullDate = (iso) => {
    const d = parseISO(iso);
    return `${d.getFullYear()}년 ${d.getMonth() + 1}월 ${d.getDate()}일 (${weekday(iso)})`;
  };
  const monthLabel = (ym) => {
    const [y, m] = String(ym).split('-');
    return `${y}년 ${Number(m)}월`;
  };

  const digits = (s) => String(s == null ? '' : s).replace(/[^\d]/g, '');
  const toNum = (s) => Number(digits(s) || 0);
  const round2 = (n) => Math.round((Number(n) || 0) * 100) / 100;
  const won = (n) => `${Math.round(Number(n) || 0).toLocaleString('ko-KR')}원`;
  const uid = () => `f${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

  const fmtAmount = (n) => (Number(n) > 0 ? Math.round(Number(n)).toLocaleString('ko-KR') : '');
  const fmtLit = (n) => (Number(n) > 0 ? round2(n).toLocaleString('ko-KR', { maximumFractionDigits: 2 }) : '');
  const fmtPrice = (n) => (Number(n) > 0 ? Math.round(Number(n)).toLocaleString('ko-KR') : '');

  /* ── 상태 ───────────────────────── */
  const state = {
    items: [],
    vehicle: 'all',
    q: '',
    detailId: null,
  };
  let form = null;
  let toastTimer = null;
  let confirmResolver = null;

  const els = {};

  function cacheEls() {
    const ids = [
      'vehicleTabs', 'summaryCard', 'sumPill', 'sumMonth', 'sumMonthMeta', 'sumYear',
      'sumPrice', 'sumPriceChange', 'sumPriceCaption',
      'searchInput', 'searchClear', 'listCount', 'entryList', 'emptyState', 'emptyTitle', 'emptyDesc', 'exampleBtn',
      'addBtn', 'addWrap', 'addClose', 'addSave', 'addTitle', 'addBody', 'vehicleSeg',
      'fDate', 'fAmount', 'fLiters', 'fPrice', 'amountField', 'litersField', 'priceField', 'calcNote',
      'fOdo', 'fStation', 'stationChips', 'photoGrid', 'photoInput', 'fMemo',
      'detailWrap', 'detailName', 'detailClose', 'detailBody', 'detailEdit', 'detailDelete',
      'zoomWrap', 'zoomImg', 'zoomClose',
      'moreBtn', 'moreWrap', 'moreClose', 'moreInfo', 'backupBtn', 'restoreBtn', 'restoreInput',
      'confirmWrap', 'confirmTitle', 'confirmDesc', 'confirmOk', 'confirmCancel',
      'toast',
    ];
    ids.forEach((id) => { els[id] = document.getElementById(id); });
  }

  /* ── 저장 ───────────────────────── */
  function normalize(i) {
    const src = i || {};
    const odoRaw = src.odo;
    const odo = (odoRaw === 0 || odoRaw) && String(odoRaw).trim() !== '' ? Math.max(0, Math.round(Number(odoRaw) || 0)) : null;
    return {
      id: src.id || uid(),
      vehicle: VEH_IDS.includes(src.vehicle) ? src.vehicle : 'bmw',
      date: /^\d{4}-\d{2}-\d{2}$/.test(src.date || '') ? src.date : todayISO(),
      amount: Math.max(0, Math.round(Number(src.amount) || 0)),
      liters: Math.max(0, round2(src.liters)),
      price: Math.max(0, Math.round(Number(src.price) || 0)),
      odo,
      station: String(src.station || '').trim(),
      memo: String(src.memo || ''),
      photos: Array.isArray(src.photos) ? src.photos.filter((p) => typeof p === 'string' && p).slice(0, 2) : [],
      createdAt: Number(src.createdAt) || Date.now(),
      updatedAt: Number(src.updatedAt) || Date.now(),
    };
  }

  function load() {
    try {
      const raw = localStorage.getItem(KEY);
      if (!raw) return;
      const data = JSON.parse(raw);
      const list = Array.isArray(data) ? data : (data && data.items) || [];
      state.items = list.filter((i) => i && i.date).map(normalize);
    } catch (err) {
      console.warn('저장된 주유 기록을 읽지 못했어요', err);
    }
  }

  function save() {
    try {
      localStorage.setItem(KEY, JSON.stringify({ version: VERSION, items: state.items }));
      return true;
    } catch (err) {
      toast('저장 공간이 가득 찼어요. 사진을 줄이거나 백업 후 정리해 주세요.');
      return false;
    }
  }

  /* ── 정렬·비교 ───────────────────────── */
  const sortDesc = (list) => list.slice().sort((a, b) => (
    String(b.date).localeCompare(String(a.date)) || (b.createdAt - a.createdAt)
  ));

  function entriesOf(vehicle) {
    const list = vehicle === 'all' ? state.items : state.items.filter((e) => e.vehicle === vehicle);
    return sortDesc(list);
  }

  /** 같은 차의 바로 앞(더 오래된) 주유 기록 — 목록은 최신 순이라 다음 칸이 직전 기록 */
  function prevOf(entry) {
    const same = entriesOf(entry.vehicle);
    const idx = same.findIndex((e) => e.id === entry.id);
    return idx >= 0 && idx + 1 < same.length ? same[idx + 1] : null;
  }

  /** 단가 차이(원/L). 직전 기록이 없으면 null */
  function priceDiff(entry) {
    const prev = prevOf(entry);
    return prev ? Math.round(entry.price) - Math.round(prev.price) : null;
  }

  function changeChip(diff, withWord) {
    if (diff === null || diff === undefined) return { text: '', cls: 'flat', hidden: true };
    if (diff > 0) return { text: `▲ +${diff.toLocaleString('ko-KR')}원`, cls: 'up', hidden: false };
    if (diff < 0) return { text: `▼ ${diff.toLocaleString('ko-KR')}원`, cls: 'down', hidden: false };
    return { text: withWord ? '변동 없음' : '0원', cls: 'flat', hidden: false };
  }

  function changeSentence(entry) {
    const diff = priceDiff(entry);
    const prev = prevOf(entry);
    if (!prev || diff === null) return '이 차의 첫 주유 기록이에요';
    const when = plainDate(prev.date);
    if (diff > 0) return `직전 주유(${when}) ${fmtPrice(prev.price)}원/L보다 ${diff.toLocaleString('ko-KR')}원 올랐어요`;
    if (diff < 0) return `직전 주유(${when}) ${fmtPrice(prev.price)}원/L보다 ${Math.abs(diff).toLocaleString('ko-KR')}원 내렸어요`;
    return `직전 주유(${when}) ${fmtPrice(prev.price)}원/L와 같아요`;
  }

  /* ── 요약 ───────────────────────── */
  function summaryFor(vehicle) {
    const list = entriesOf(vehicle);
    const now = new Date();
    const ym = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}`;
    const y = String(now.getFullYear());
    const inMonth = list.filter((e) => e.date.slice(0, 7) === ym);
    const inYear = list.filter((e) => e.date.slice(0, 4) === y);
    const monthTotal = inMonth.reduce((s, e) => s + e.amount, 0);
    const yearTotal = inYear.reduce((s, e) => s + e.amount, 0);
    const monthLiters = inMonth.reduce((s, e) => s + e.liters, 0);
    const latest = list[0] || null;
    return {
      monthTotal,
      yearTotal,
      monthCount: inMonth.length,
      monthLiters,
      latest,
      diff: latest ? priceDiff(latest) : null,
    };
  }

  function renderSummary() {
    const s = summaryFor(state.vehicle);
    els.sumPill.textContent = state.vehicle === 'all' ? '전체' : VEH[state.vehicle].name;
    els.sumMonth.textContent = Math.round(s.monthTotal).toLocaleString('ko-KR');
    els.sumMonthMeta.textContent = s.monthCount
      ? `${s.monthCount}회 · ${fmtLit(s.monthLiters)}L`
      : '아직 기록이 없어요';
    els.sumYear.textContent = won(s.yearTotal);

    if (s.latest) {
      els.sumPrice.textContent = `${fmtPrice(s.latest.price)}원/L`;
      const chip = changeChip(s.diff);
      els.sumPriceChange.hidden = chip.hidden;
      els.sumPriceChange.textContent = chip.text;
      els.sumPriceChange.className = `change ${chip.cls}`;
      els.sumPriceCaption.textContent = `${VEH[s.latest.vehicle].name} · ${prettyDate(s.latest.date)}`;
    } else {
      els.sumPrice.textContent = '—';
      els.sumPriceChange.hidden = true;
      els.sumPriceChange.textContent = '';
      els.sumPriceCaption.textContent = '기록 없음';
    }
  }

  /* ── 목록 ───────────────────────── */
  function filtered() {
    const q = state.q.trim().toLowerCase();
    let list = entriesOf(state.vehicle);
    if (q) {
      list = list.filter((e) => [e.station, e.memo].join(' ').toLowerCase().includes(q));
    }
    return list;
  }

  function entryCardHTML(e) {
    const v = VEH[e.vehicle];
    const diff = priceDiff(e);
    const chip = changeChip(diff);
    const meta = [prettyDate(e.date), e.station].filter(Boolean).join(' · ');
    const sub = [
      `<span>${fmtLit(e.liters)}L</span>`,
      e.odo != null ? `<span class="muted">누적 ${e.odo.toLocaleString('ko-KR')}km</span>` : '',
      e.photos.length ? `<span class="cam">📷 ${e.photos.length}</span>` : '',
    ].filter(Boolean).join('<span class="dot">·</span>');

    return `<li class="entry" data-id="${esc(e.id)}" data-vehicle="${esc(e.vehicle)}">
      <button type="button" class="entry-btn" data-open="${esc(e.id)}" aria-label="${esc(v.name)} ${esc(prettyDate(e.date))} 주유 ${esc(won(e.amount))} 상세 보기">
        <div class="entry-main">
          <div class="entry-top">
            <span class="veh-name">${esc(v.name)}</span>
            <span class="fuel ${v.fuelKey}">${esc(v.fuel)}</span>
          </div>
          <p class="entry-meta">${esc(meta)}</p>
          <p class="entry-sub">${sub}</p>
        </div>
        <div class="entry-right">
          <strong class="entry-amount">${esc(won(e.amount))}</strong>
          <p class="entry-price">${fmtPrice(e.price)}원/L${chip.hidden ? '' : ` <span class="change ${chip.cls}">${esc(chip.text)}</span>`}</p>
        </div>
      </button>
    </li>`;
  }

  function renderList() {
    const list = filtered();
    const groups = [];
    list.forEach((e) => {
      const ym = e.date.slice(0, 7);
      let g = groups[groups.length - 1];
      if (!g || g.ym !== ym) {
        g = { ym, entries: [] };
        groups.push(g);
      }
      g.entries.push(e);
    });

    els.entryList.innerHTML = groups.map((g) => {
      const total = g.entries.reduce((s, e) => s + e.amount, 0);
      const liters = g.entries.reduce((s, e) => s + e.liters, 0);
      return `<li class="month-sep"><span>${esc(monthLabel(g.ym))}</span><em>${g.entries.length}회 · ${fmtLit(liters)}L · ${won(total)}</em></li>`
        + g.entries.map(entryCardHTML).join('');
    }).join('');

    const scope = state.q.trim()
      ? '검색'
      : (state.vehicle === 'all' ? '전체' : VEH[state.vehicle].name);
    els.listCount.textContent = `${scope} ${list.length}건`;
    els.searchClear.hidden = !state.q;

    if (list.length === 0) {
      els.emptyState.hidden = false;
      if (state.items.length === 0) {
        els.emptyTitle.textContent = '아직 주유 기록이 없어요';
        els.emptyDesc.innerHTML = '주유할 때마다 금액과 리터만 적어 두면<br>이번 달 주유비와 단가 흐름을 한눈에 볼 수 있어요.';
        els.exampleBtn.hidden = false;
      } else if (state.q.trim()) {
        els.emptyTitle.textContent = '찾는 기록이 없어요';
        els.emptyDesc.innerHTML = '주유소 이름이나 메모를 다르게 적어 보세요.';
        els.exampleBtn.hidden = true;
      } else {
        els.emptyTitle.textContent = '이 차의 기록이 아직 없어요';
        els.emptyDesc.innerHTML = '아래 <b>주유 기록</b> 버튼으로 첫 기록을 남겨 보세요.';
        els.exampleBtn.hidden = true;
      }
    } else {
      els.emptyState.hidden = true;
    }
  }

  function renderFilters() {
    $$('#vehicleTabs button').forEach((b) => {
      b.setAttribute('aria-selected', b.dataset.vehicle === state.vehicle ? 'true' : 'false');
    });
  }

  function render() {
    renderFilters();
    renderSummary();
    renderList();
  }

  /* ── 토스트 ───────────────────────── */
  function hideToast() {
    clearTimeout(toastTimer);
    els.toast.classList.remove('show');
    els.toast.hidden = true;
  }

  function toast(message) {
    els.toast.textContent = message;
    els.toast.hidden = false;
    els.toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      els.toast.classList.remove('show');
      setTimeout(() => { els.toast.hidden = true; }, 220);
    }, 2400);
  }

  /* ── 오버레이 ───────────────────────── */
  /* 모달·추가창 화면 고정 (2026-11-28)
     열 때 스크롤 위치를 저장하고 body를 fixed로 잠가 배경이 흔들리지 않게 한다.
     여러 창이 겹쳐 열려도 마지막 창이 닫힐 때만 원래 위치로 돌아간다. */
  let lockedScrollY = null;
  const MODAL_KEYS = ['addWrap', 'detailWrap', 'moreWrap', 'confirmWrap', 'zoomWrap'];

  function lockBody() {
    const anyOpen = MODAL_KEYS.some((k) => els[k] && !els[k].hidden);
    const isLocked = document.body.classList.contains('modal-open');

    if (anyOpen && !isLocked) {
      lockedScrollY = window.pageYOffset || document.documentElement.scrollTop || 0;
      document.body.style.top = `-${lockedScrollY}px`;
      document.body.classList.add('modal-open', 'locked');
    } else if (!anyOpen && isLocked) {
      document.body.classList.remove('modal-open', 'locked');
      document.body.style.top = '';
      const backY = lockedScrollY || 0;
      lockedScrollY = null;
      window.scrollTo(0, backY);
    }
  }

  function askConfirm({ title, desc, ok = '확인', tone = 'primary' }) {
    els.confirmTitle.textContent = title;
    els.confirmDesc.innerHTML = desc || '';
    els.confirmOk.textContent = ok;
    els.confirmOk.className = `btn ${tone === 'danger' ? 'danger' : 'primary'}`;
    els.confirmWrap.hidden = false;
    lockBody();
    return new Promise((resolve) => { confirmResolver = resolve; });
  }

  function resolveConfirm(value) {
    els.confirmWrap.hidden = true;
    lockBody();
    const fn = confirmResolver;
    confirmResolver = null;
    if (fn) fn(value);
  }

  /* ── 사진 ───────────────────────── */
  function compressImage(file, maxSide = 900, quality = 0.72) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        try {
          const w = img.naturalWidth || img.width;
          const h = img.naturalHeight || img.height;
          if (!w || !h) throw new Error('empty image');
          const scale = Math.min(1, maxSide / Math.max(w, h));
          const cw = Math.max(1, Math.round(w * scale));
          const ch = Math.max(1, Math.round(h * scale));
          const cv = document.createElement('canvas');
          cv.width = cw;
          cv.height = ch;
          const ctx = cv.getContext('2d');
          ctx.fillStyle = '#ffffff';
          ctx.fillRect(0, 0, cw, ch);
          ctx.drawImage(img, 0, 0, cw, ch);
          URL.revokeObjectURL(url);
          resolve(cv.toDataURL('image/jpeg', quality));
        } catch (err) {
          URL.revokeObjectURL(url);
          reject(err);
        }
      };
      img.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error('이미지를 읽지 못했어요'));
      };
      img.src = url;
    });
  }

  function renderPhotoGrid() {
    if (!form) return;
    const cells = form.photos.map((src, idx) => `
      <div class="photo-cell">
        <button type="button" class="photo" data-photo="${idx}" aria-label="첨부 사진 ${idx + 1} 크게 보기">
          <img src="${src}" alt="첨부 사진 ${idx + 1}">
        </button>
        <button type="button" class="photo-del" data-remove="${idx}" aria-label="첨부 사진 ${idx + 1} 빼기">×</button>
      </div>`).join('');
    const add = form.photos.length < 2
      ? '<button type="button" class="photo-add" id="photoAdd"><span aria-hidden="true">＋</span><small>사진 추가</small></button>'
      : '';
    els.photoGrid.innerHTML = cells + add;
  }

  async function handlePhotoFiles(files) {
    if (!form) return;
    const list = Array.from(files || []);
    if (!list.length) return;
    const room = 2 - form.photos.length;
    if (room <= 0) {
      toast('사진은 2장까지 붙일 수 있어요');
      els.photoInput.value = '';
      return;
    }
    const use = list.slice(0, room);
    if (list.length > room) toast(`사진은 2장까지라 ${room}장만 넣었어요`);
    let failed = 0;
    for (const file of use) {
      if (!String(file.type || '').startsWith('image/')) { failed += 1; continue; }
      try {
        const data = await compressImage(file);
        if (form.photos.length < 2) form.photos.push(data);
      } catch (err) {
        failed += 1;
      }
    }
    if (failed) toast('사진을 읽지 못했어요. 다른 사진으로 해 주세요.');
    renderPhotoGrid();
    els.photoInput.value = '';
  }

  function openZoom(src) {
    if (!src) return;
    els.zoomImg.src = src;
    els.zoomWrap.hidden = false;
    lockBody();
  }

  function closeZoom() {
    els.zoomWrap.hidden = true;
    els.zoomImg.removeAttribute('src');
    lockBody();
  }

  /* ── 입력 폼 ───────────────────────── */
  const FIELD_ELS = { amount: 'fAmount', liters: 'fLiters', price: 'fPrice' };
  const FIELD_BOX = { amount: 'amountField', liters: 'litersField', price: 'priceField' };
  const numInput = (field) => els[FIELD_ELS[field]];

  function parseField(field, raw) {
    const text = String(raw == null ? '' : raw).replace(/,/g, '').trim();
    if (!text) return 0;
    const n = Number(text.replace(/[^\d.]/g, ''));
    if (!isFinite(n) || n <= 0) return 0;
    if (field === 'liters') return round2(n);
    return Math.round(n);
  }

  function formatField(field, v) {
    if (!(v > 0)) return '';
    if (field === 'liters') return fmtLit(v);
    return field === 'price' ? fmtPrice(v) : fmtAmount(v);
  }

  function paintNumbers(skipField) {
    ['amount', 'liters', 'price'].forEach((field) => {
      const box = els[FIELD_BOX[field]];
      box.classList.toggle('is-auto', form.auto === field);
      if (field !== skipField) {
        numInput(field).value = formatField(field, form.vals[field]);
      }
    });
  }

  function recompute() {
    form.auto = null;
    if (form.manual.length < 2) return;
    const [a, b] = form.manual;
    const target = ['amount', 'liters', 'price'].find((f) => f !== a && f !== b);
    const { amount, liters, price } = form.vals;
    let v = 0;
    if (target === 'price' && amount > 0 && liters > 0) v = Math.round(amount / liters);
    else if (target === 'liters' && amount > 0 && price > 0) v = round2(amount / price);
    else if (target === 'amount' && liters > 0 && price > 0) v = Math.round(liters * price);
    form.vals[target] = v;
    form.auto = target;
  }

  function updateCalcNote() {
    const { amount, liters, price } = form.vals;
    if (!(liters > 0 && price > 0)) {
      els.calcNote.textContent = '';
      els.calcNote.classList.remove('warn');
      return;
    }
    const expected = Math.round(liters * price);
    let text = `${fmtLit(liters)}L × ${fmtPrice(price)}원/L = ${won(expected)}`;
    let warn = false;
    if (amount > 0 && Math.abs(amount - expected) >= 10) {
      text += ` · 적은 금액과 ${won(Math.abs(amount - expected))} 차이`;
      warn = true;
    }
    els.calcNote.textContent = text;
    els.calcNote.classList.toggle('warn', warn);
  }

  function onNumInput(field, raw) {
    if (!form) return;
    const el = numInput(field);
    const v = parseField(field, raw);
    form.vals[field] = v;

    if (!(v > 0)) {
      // 지운 칸은 '직접 적은 칸'에서 빼고, 다른 칸은 건드리지 않는다
      form.manual = form.manual.filter((f) => f !== field);
      if (form.auto === field) form.auto = null;
      el.value = '';
      paintNumbers(field);
      updateCalcNote();
      return;
    }

    form.manual = form.manual.filter((f) => f !== field).concat(field);
    if (form.manual.length > 2) form.manual = form.manual.slice(-2);
    recompute();
    paintNumbers(field);

    // 주유량은 소수점을 치는 중이면 그대로 둔다
    if (field === 'liters' && /\.\d*$/.test(String(raw).replace(/,/g, '').trim())) {
      el.value = String(raw);
    } else {
      el.value = formatField(field, v);
    }
    updateCalcNote();
  }

  function blankForm() {
    return {
      editing: null,
      vehicle: state.vehicle === 'all' ? 'bmw' : state.vehicle,
      vals: { amount: 0, liters: 0, price: 0 },
      manual: [],
      auto: null,
      photos: [],
    };
  }

  function renderStationChips() {
    const recent = state.items
      .slice()
      .sort((a, b) => (b.updatedAt - a.updatedAt))
      .map((e) => e.station)
      .filter(Boolean);
    const uniq = [];
    recent.forEach((s) => {
      if (!uniq.includes(s) && uniq.length < 5) uniq.push(s);
    });
    els.stationChips.innerHTML = uniq.map((s) => (
      `<button type="button" data-station="${esc(s)}">${esc(s)}</button>`
    )).join('');
  }

  function syncVehiclePick() {
    $$('#vehicleSeg button').forEach((b) => {
      b.setAttribute('aria-selected', b.dataset.vehicle === form.vehicle ? 'true' : 'false');
    });
  }

  function openForm(id = null) {
    hideToast();
    const entry = id ? state.items.find((e) => e.id === id) : null;
    if (!els.detailWrap.hidden) closeDetail();

    form = blankForm();
    if (entry) {
      form.editing = entry.id;
      form.vehicle = entry.vehicle;
      form.vals = { amount: entry.amount, liters: entry.liters, price: entry.price };
      form.manual = ['amount', 'liters'];
      form.auto = 'price';
      form.photos = entry.photos.slice(0, 2);
    }

    els.addTitle.textContent = entry ? '주유 기록 수정' : '주유 기록 추가';
    els.fDate.value = entry ? entry.date : todayISO();
    els.fAmount.value = formatField('amount', form.vals.amount);
    els.fLiters.value = formatField('liters', form.vals.liters);
    els.fPrice.value = formatField('price', form.vals.price);
    els.fOdo.value = entry && entry.odo != null ? entry.odo.toLocaleString('ko-KR') : '';
    els.fStation.value = entry ? entry.station : '';
    els.fMemo.value = entry ? entry.memo : '';

    syncVehiclePick();
    renderStationChips();
    renderPhotoGrid();
    paintNumbers();
    updateCalcNote();

    els.addWrap.hidden = false;
    lockBody();
    els.addBody.scrollTop = 0;
  }

  function closeForm() {
    els.addWrap.hidden = true;
    form = null;
    els.photoInput.value = '';
    lockBody();
  }

  function saveEntry() {
    if (!form) return;
    const vals = { ...form.vals };
    const missing = ['amount', 'liters', 'price'].filter((f) => !(vals[f] > 0));
    if (missing.length === 2) {
      toast('금액 · 주유량 · 단가 중 두 칸을 적어 주세요');
      return;
    }
    if (missing.length === 1) {
      const target = missing[0];
      const [a, b] = ['amount', 'liters', 'price'].filter((f) => f !== target);
      if (target === 'price') vals.price = Math.round(vals[a] / vals[b]);
      else if (target === 'liters') vals.liters = round2(vals[a] / vals[b]);
      else vals.amount = Math.round(vals[a] * vals[b]);
    }
    if (!(vals.amount > 0)) { toast('결제 금액을 확인해 주세요'); return; }
    if (!(vals.liters > 0)) { toast('주유량을 확인해 주세요'); return; }
    if (!(vals.price > 0)) { toast('리터당 단가를 확인해 주세요'); return; }

    const date = els.fDate.value;
    if (!date) { toast('날짜를 골라 주세요'); els.fDate.focus(); return; }

    const odoText = digits(els.fOdo.value);
    const base = form.editing ? state.items.find((e) => e.id === form.editing) : null;
    const entry = normalize({
      ...(base || {}),
      id: base ? base.id : uid(),
      vehicle: form.vehicle,
      date,
      amount: vals.amount,
      liters: vals.liters,
      price: vals.price,
      odo: odoText ? Number(odoText) : null,
      station: els.fStation.value.trim(),
      memo: els.fMemo.value.trim(),
      photos: form.photos.slice(0, 2),
      createdAt: base ? base.createdAt : Date.now(),
      updatedAt: Date.now(),
    });

    const prev = state.items.slice();
    if (base) state.items = state.items.map((e) => (e.id === base.id ? entry : e));
    else state.items = state.items.concat(entry);

    if (!save()) { state.items = prev; render(); return; }
    closeForm();

    // 다른 차 탭이나 검색 중이면 방금 담은 기록이 보이도록 맞춰 준다
    if (state.vehicle !== 'all' && state.vehicle !== entry.vehicle) {
      state.vehicle = entry.vehicle;
    }
    if (state.q.trim()) {
      state.q = '';
      els.searchInput.value = '';
    }
    render();
    toast(base ? '수정했어요' : '주유 기록을 저장했어요');
    requestAnimationFrame(() => {
      const card = document.querySelector(`.entry[data-id="${entry.id}"]`);
      if (card) card.scrollIntoView({ block: 'center', behavior: 'smooth' });
    });
  }

  /* ── 상세 ───────────────────────── */
  function openDetail(id) {
    hideToast();
    const e = state.items.find((it) => it.id === id);
    if (!e) return;
    state.detailId = id;
    const v = VEH[e.vehicle];
    const chip = changeChip(priceDiff(e));

    const numRows = [
      `<div class="num-row"><span class="num-k">주유량</span><strong class="num-v">${fmtLit(e.liters)}<small>L</small></strong></div>`,
      `<div class="num-row"><span class="num-k">리터당 단가</span><strong class="num-v">${fmtPrice(e.price)}<small>원/L</small></strong></div>`,
    ];
    if (e.odo != null) {
      numRows.push(`<div class="num-row"><span class="num-k">누적 주행거리</span><strong class="num-v">${e.odo.toLocaleString('ko-KR')}<small>km</small></strong></div>`);
    }

    const infoRows = [`<div><dt>주유소</dt><dd>${esc(e.station || '—')}</dd></div>`];
    if (e.memo) infoRows.push(`<div><dt>메모</dt><dd>${esc(e.memo)}</dd></div>`);

    const photos = e.photos.length
      ? `<div class="detail-photos">${e.photos.map((src, idx) => `
          <button type="button" class="${e.photos.length === 1 ? 'solo' : ''}" data-zoom="${idx}" aria-label="사진 ${idx + 1} 크게 보기">
            <img src="${src}" alt="첨부 사진 ${idx + 1}">
          </button>`).join('')}</div>
        <p class="field-hint">사진을 누르면 크게 볼 수 있어요.</p>`
      : '';

    els.detailName.textContent = '주유 기록';
    els.detailBody.innerHTML = `
      <div class="detail-top"><span class="fuel ${v.fuelKey}">${esc(v.fuel)}</span></div>
      <h3 class="detail-veh">${esc(v.name)}</h3>
      <p class="detail-sub">${esc(fullDate(e.date))}${e.station ? ` · ${esc(e.station)}` : ''}</p>
      <div class="detail-amount"><strong>${Math.round(e.amount).toLocaleString('ko-KR')}</strong><span>원</span></div>
      <p class="detail-change">${chip.hidden ? '' : `<span class="change ${chip.cls}">${esc(chip.text)}</span> `}${esc(changeSentence(e))}</p>
      <div class="num-card">${numRows.join('')}</div>
      <dl class="info">${infoRows.join('')}</dl>
      ${photos}
    `;
    els.detailBody.dataset.id = e.id;
    els.detailWrap.hidden = false;
    lockBody();
    els.detailBody.scrollTop = 0;
  }

  function closeDetail() {
    els.detailWrap.hidden = true;
    state.detailId = null;
    lockBody();
  }

  async function deleteCurrent() {
    const id = state.detailId;
    const e = state.items.find((it) => it.id === id);
    if (!e) return;
    const ok = await askConfirm({
      title: '이 주유 기록을 지울까요?',
      desc: `${fullDate(e.date)} · ${won(e.amount)}<br>사진과 메모도 함께 사라져요. 되돌릴 수 없어요.`,
      ok: '삭제',
      tone: 'danger',
    });
    if (!ok) return;
    const prev = state.items.slice();
    state.items = state.items.filter((it) => it.id !== id);
    if (!save()) { state.items = prev; render(); return; }
    closeDetail();
    render();
    toast('삭제했어요');
  }

  /* ── 백업·복원 ───────────────────────── */
  function openMore() {
    hideToast();
    const photos = state.items.reduce((s, e) => s + e.photos.length, 0);
    let bytes = 0;
    try { bytes = new Blob([JSON.stringify({ version: VERSION, items: state.items })]).size; } catch (e) { bytes = 0; }
    const kb = bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round(bytes / 1024))}KB`;
    els.moreInfo.textContent = `기록 ${state.items.length}건 · 사진 ${photos}장 · 저장 용량 약 ${kb}`;
    els.moreWrap.hidden = false;
    lockBody();
  }

  function backup() {
    const payload = {
      app: 'fuel-diary',
      version: VERSION,
      exportedAt: new Date().toISOString(),
      items: state.items,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `fuel-diary-backup-${todayISO()}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
    els.moreWrap.hidden = true;
    lockBody();
    toast('백업 파일을 내려받았어요');
  }

  async function restoreFromFile(file) {
    if (!file) return;
    let data = null;
    try {
      data = JSON.parse(await file.text());
    } catch (err) {
      toast('백업 파일을 읽을 수 없어요');
      return;
    }
    const list = Array.isArray(data) ? data : (data && data.items);
    if (!Array.isArray(list)) {
      toast('백업 파일이 아니에요');
      return;
    }
    const clean = list.filter((i) => i && i.date).map(normalize);
    if (!clean.length) {
      toast('불러올 기록이 없어요');
      return;
    }

    els.moreWrap.hidden = true;
    lockBody();
    const ok = await askConfirm({
      title: `백업 ${clean.length}건을 불러올까요?`,
      desc: '지금 기록은 백업에 있는 내용으로 바뀌어요.',
      ok: '불러오기',
    });
    if (!ok) return;

    const prev = state.items.slice();
    state.items = clean;
    if (!save()) { state.items = prev; render(); return; }
    render();
    toast(`${clean.length}건을 불러왔어요`);
  }

  /* ── 예시 ───────────────────────── */
  function seedExample() {
    if (state.items.length) return;
    const t = todayISO();
    const samples = [
      { vehicle: 'bmw', date: t, amount: 77000, liters: 50, price: 1540, odo: 23450, station: 'SK 셀프주유소 고양동점', memo: '셀프 주유' },
      { vehicle: 'coleos', date: addDays(t, -2), amount: 90000, liters: 60, price: 1500, odo: 12340, station: '현대오일뱅크' },
      { vehicle: 'bmw', date: addDays(t, -16), amount: 78000, liters: 50, price: 1560, odo: 22980, station: 'GS칼텍스' },
    ].map((s, idx) => normalize({ ...s, id: `seed-${idx + 1}`, createdAt: Date.now() + idx, updatedAt: Date.now() + idx }));

    const prev = state.items.slice();
    state.items = samples;
    if (!save()) { state.items = prev; render(); return; }
    render();
    toast('예시 3건을 담았어요. 지우고 내 기록을 넣어 보세요.');
  }

  /* ── 이벤트 ───────────────────────── */
  function bindEvents() {
    els.addBtn.addEventListener('click', () => openForm());
    els.exampleBtn.addEventListener('click', seedExample);

    els.vehicleTabs.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-vehicle]');
      if (!btn) return;
      state.vehicle = btn.dataset.vehicle;
      render();
    });

    els.entryList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-open]');
      if (btn) openDetail(btn.dataset.open);
    });

    let searchTimer = null;
    els.searchInput.addEventListener('input', (e) => {
      state.q = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(renderList, 90);
    });
    els.searchClear.addEventListener('click', () => {
      els.searchInput.value = '';
      state.q = '';
      renderList();
      els.searchInput.focus();
    });

    // 추가·수정 시트
    els.addClose.addEventListener('click', closeForm);
    els.addSave.addEventListener('click', saveEntry);

    els.vehicleSeg.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-vehicle]');
      if (!btn || !form) return;
      form.vehicle = btn.dataset.vehicle;
      syncVehiclePick();
    });

    ['amount', 'liters', 'price'].forEach((field) => {
      numInput(field).addEventListener('input', (e) => onNumInput(field, e.target.value));
    });

    els.fOdo.addEventListener('input', (e) => {
      const v = digits(e.target.value);
      e.target.value = v ? Number(v).toLocaleString('ko-KR') : '';
    });

    els.stationChips.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-station]');
      if (!btn) return;
      els.fStation.value = btn.dataset.station;
      els.fStation.focus();
    });

    els.photoGrid.addEventListener('click', (e) => {
      if (!form) return;
      if (e.target.closest('#photoAdd')) { els.photoInput.click(); return; }
      const del = e.target.closest('[data-remove]');
      if (del) {
        form.photos.splice(Number(del.dataset.remove), 1);
        renderPhotoGrid();
        return;
      }
      const ph = e.target.closest('[data-photo]');
      if (ph) openZoom(form.photos[Number(ph.dataset.photo)]);
    });
    els.photoInput.addEventListener('change', (e) => handlePhotoFiles(e.target.files));

    // 상세
    els.detailClose.addEventListener('click', closeDetail);
    els.detailEdit.addEventListener('click', () => {
      const id = state.detailId;
      if (id) openForm(id);
    });
    els.detailDelete.addEventListener('click', deleteCurrent);
    els.detailBody.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-zoom]');
      if (!btn) return;
      const entry = state.items.find((it) => it.id === state.detailId);
      if (entry) openZoom(entry.photos[Number(btn.dataset.zoom)]);
    });

    // 확대
    els.zoomClose.addEventListener('click', closeZoom);
    els.zoomWrap.addEventListener('click', (e) => {
      if (e.target === els.zoomWrap) closeZoom();
    });

    // 더보기·백업
    els.moreBtn.addEventListener('click', openMore);
    els.moreClose.addEventListener('click', () => { els.moreWrap.hidden = true; lockBody(); });
    els.backupBtn.addEventListener('click', backup);
    els.restoreBtn.addEventListener('click', () => els.restoreInput.click());
    els.restoreInput.addEventListener('change', (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = '';
      if (file) restoreFromFile(file);
    });

    // 확인 창
    els.confirmOk.addEventListener('click', () => resolveConfirm(true));
    els.confirmCancel.addEventListener('click', () => resolveConfirm(false));
    els.confirmWrap.addEventListener('click', (e) => {
      if (e.target === els.confirmWrap) resolveConfirm(false);
    });

    ['addWrap', 'detailWrap', 'moreWrap'].forEach((key) => {
      els[key].addEventListener('click', (e) => {
        if (e.target !== els[key]) return;
        if (key === 'addWrap') closeForm();
        else if (key === 'detailWrap') closeDetail();
        else { els.moreWrap.hidden = true; lockBody(); }
      });
    });

    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (!els.zoomWrap.hidden) { closeZoom(); return; }
      if (!els.confirmWrap.hidden) { resolveConfirm(false); return; }
      if (!els.moreWrap.hidden) { els.moreWrap.hidden = true; lockBody(); return; }
      if (!els.detailWrap.hidden) { closeDetail(); return; }
      if (!els.addWrap.hidden) closeForm();
    });
  }

  /* ── 시작 ───────────────────────── */
  function init() {
    cacheEls();
    bindEvents();
    load();
    render();
    document.documentElement.dataset.ready = '1';

    if ('serviceWorker' in navigator) {
      window.addEventListener('load', () => {
        navigator.serviceWorker.register('./sw.js').catch(() => {});
      });
    }
  }

  window.__fueldiary = {
    version: VERSION,
    storageKey: KEY,
    vehicles: VEHICLES,
    get items() { return state.items; },
    get filter() { return { vehicle: state.vehicle, q: state.q }; },
    get form() { return form; },
    summary: (vehicle) => summaryFor(vehicle || state.vehicle),
    priceDiff: (id) => {
      const e = state.items.find((it) => it.id === id);
      return e ? priceDiff(e) : null;
    },
    prevOf: (id) => {
      const e = state.items.find((it) => it.id === id);
      return e ? prevOf(e) : null;
    },
    compressImage,
  };

  init();
})();
