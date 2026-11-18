# -*- coding: utf-8 -*-
"""Источники курсов валют: биржи, открытые API, центробанки и банки.

Все функции возвращают словари в едином формате:

Справочные (рыночные/официальные) источники:
    {"kind": "ref", "per_usd": {CODE: единиц CODE за 1 USD}, "date": str, "missing": [...]}

Банковские источники:
    {"kind": "bank", "local": "RUB", "rates": {CODE: {"buy": x, "sell": y, "n": k}},
     "date": str}
    buy  — банк покупает 1 единицу валюты (вы продаёте), в местной валюте;
    sell — банк продаёт 1 единицу валюты (вы покупаете), в местной валюте.
"""
import html
import json
import re
import statistics
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

CURRENCIES = ["USD", "UAH", "RUB", "BYN", "KZT", "EUR", "SGD", "CNY", "PLN"]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
TIMEOUT = 25


def http_get(url, xhr=False, accept=None):
    headers = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"}
    if xhr:
        headers["X-Requested-With"] = "XMLHttpRequest"
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read()
    return raw.decode("utf-8", "replace")


def http_json(url):
    return json.loads(http_get(url, accept="application/json"))


def num(s):
    """'45,15' / '11 820.00' / ' 87 ' -> float или None."""
    if s is None:
        return None
    s = html.unescape(str(s)).replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    s = re.sub(r"[^0-9.\-]", "", s)
    try:
        v = float(s)
        return v if v > 0 else None
    except ValueError:
        return None


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def from_local(local_code, per_unit):
    """per_unit: {CODE: местных единиц за 1 CODE} -> {CODE: единиц CODE за 1 USD}."""
    per_unit = dict(per_unit)
    per_unit[local_code] = 1.0
    if "USD" not in per_unit:
        raise ValueError("в источнике нет курса USD")
    usd = per_unit["USD"]
    out = {c: usd / v for c, v in per_unit.items() if c in CURRENCIES and v}
    return out


def finish_ref(per_usd, date, note=""):
    per_usd = {c: v for c, v in per_usd.items() if c in CURRENCIES and v}
    per_usd["USD"] = 1.0
    return {"kind": "ref", "per_usd": per_usd, "date": date, "note": note,
            "missing": [c for c in CURRENCIES if c not in per_usd]}


# ---------------------------------------------------------------- справочные

def ref_fawaz():
    urls = ["https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json",
            "https://latest.currency-api.pages.dev/v1/currencies/usd.json"]
    last = None
    for u in urls:
        try:
            d = http_json(u)
            r = d["usd"]
            return finish_ref({c: r.get(c.lower()) for c in CURRENCIES}, d.get("date", ""))
        except Exception as e:  # noqa
            last = e
    raise last


def ref_erapi():
    d = http_json("https://open.er-api.com/v6/latest/USD")
    date = d.get("time_last_update_utc", "")[:16]
    return finish_ref({c: d["rates"].get(c) for c in CURRENCIES}, date)


def ref_ecb():
    d = http_json("https://api.frankfurter.app/latest?from=USD")
    r = d["rates"]
    return finish_ref({c: r.get(c) for c in CURRENCIES}, d.get("date", ""),
                      "ЕЦБ не публикует курсы RUB, UAH, BYN, KZT")


def ref_moex():
    url = ("https://iss.moex.com/iss/engines/currency/markets/selt/boards/CETS/securities.json"
           "?iss.only=marketdata&marketdata.columns=SECID,LAST,WAPRICE,UPDATETIME")
    d = http_json(url)["marketdata"]["data"]
    m = {row[0]: row for row in d}
    tickers = {"USD": ("USD000UTSTOM", 1), "EUR": ("EUR_RUB__TOM", 1), "CNY": ("CNYRUB_TOM", 1),
               "BYN": ("BYNRUB_TOM", 1), "KZT": ("KZTRUB_TOM", 100)}
    per_unit, upd = {}, ""
    for c, (t, scale) in tickers.items():
        row = m.get(t)
        if row:
            price = row[1] or row[2]
            if price:
                per_unit[c] = price / scale
                upd = row[3] or upd
    if "USD" not in per_unit:
        raise ValueError("нет торгов USD/RUB на Мосбирже")
    return finish_ref(from_local("RUB", per_unit), datetime.now().strftime("%Y-%m-%d ") + upd,
                      "Мосбиржа, режим TOM: только пары к рублю (USD, EUR, CNY, BYN, KZT)")


def ref_cbr():
    d = http_json("https://www.cbr-xml-daily.ru/daily_json.js")
    per_unit = {k: v["Value"] / v["Nominal"] for k, v in d["Valute"].items()}
    return finish_ref(from_local("RUB", per_unit), d.get("Date", "")[:10])


def ref_nbu():
    d = http_json("https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json")
    per_unit = {x["cc"]: x["rate"] for x in d}
    return finish_ref(from_local("UAH", per_unit), d[0].get("exchangedate", "") if d else "")


def ref_nbrb():
    d = http_json("https://api.nbrb.by/exrates/rates?periodicity=0")
    per_unit = {x["Cur_Abbreviation"]: x["Cur_OfficialRate"] / x["Cur_Scale"] for x in d}
    return finish_ref(from_local("BYN", per_unit), d[0]["Date"][:10] if d else "")


def ref_nbk():
    root = ET.fromstring(http_get("https://nationalbank.kz/rss/rates_all.xml").encode("utf-8"))
    per_unit, date = {}, ""
    for it in root.iter("item"):
        code = (it.findtext("title") or "").strip()
        val = num(it.findtext("description"))
        q = num(it.findtext("quant")) or 1
        date = it.findtext("pubDate") or date
        if code and val:
            per_unit[code] = val / q
    return finish_ref(from_local("KZT", per_unit), date)


def ref_nbp():
    per_unit, date = {}, ""
    for t in ("A", "B"):
        d = http_json(f"https://api.nbp.pl/api/exchangerates/tables/{t}?format=json")[0]
        for x in d["rates"]:
            per_unit.setdefault(x["code"], x["mid"])
        if t == "A":
            date = d.get("effectiveDate", "")
    return finish_ref(from_local("PLN", per_unit), date)


REF_SOURCES = {
    "fawaz": ("Мировой рынок — Currency API (fawazahmed0, открытый)", ref_fawaz),
    "erapi": ("ExchangeRate-API open access (open.er-api.com)", ref_erapi),
    "ecb": ("Европейский центробанк (ЕЦБ, через Frankfurter)", ref_ecb),
    "moex": ("Московская биржа (MOEX), биржевые торги", ref_moex),
    "cbr": ("ЦБ РФ — официальный курс", ref_cbr),
    "nbu": ("НБУ — официальный курс", ref_nbu),
    "nbrb": ("НБРБ — официальный курс", ref_nbrb),
    "nbk": ("Нацбанк Казахстана — официальный курс", ref_nbk),
    "nbp": ("NBP (Польша) — официальный средний курс", ref_nbp),
}


# ---------------------------------------------------------------- банки: Россия

RU_BANKS = {
    "sberbank": "Сбербанк",
    "vtb": "ВТБ",
    "gazprombank": "Газпромбанк",
    "alfabank": "Альфа-Банк",
    "rshb": "Россельхозбанк",
}
RU_MODES = {"cash": 1, "cashless": 2, "card": 3}
RU_CITY = "moskva"


def bank_ru(bank, mode):
    ct = RU_MODES[mode]
    url = f"https://bankiros.ru/bank/{bank}/currency/{RU_CITY}?course_type={ct}"
    b = http_get(url, xhr=(ct != 1))
    if ct == 1:  # полная страница: берём только вкладку «Наличными»
        m = re.search(r'id="tab-cur-1"(.*?)id="tab-cur-2"', b, re.S)
        b = m.group(1) if m else b
    pairs = re.findall(r'data-popup-converter-type="(buy|sell)"\s*'
                       r'data-popup-converter-multiplier="([\d.]+)"\s*'
                       r'data-popup-converter-cur="([^"]+)"', b)
    acc = {}
    for side, val, cur in pairs:
        mm = re.match(r"(\d+)?\s*([A-Z]{3})", cur.strip())
        if not mm:
            continue
        scale = float(mm.group(1) or 1)
        acc.setdefault(mm.group(2), {}).setdefault(side, []).append(float(val) / scale)
    rates = {}
    for c, x in acc.items():
        if "buy" in x and "sell" in x and c in CURRENCIES:
            rates[c] = {"buy": statistics.median(x["buy"]), "sell": statistics.median(x["sell"]),
                        "n": len(x["buy"])}
    return {"kind": "bank", "local": "RUB", "rates": rates, "date": now_str(),
            "note": "Bankiros, Москва; медиана по отделениям" if mode == "cash" else
                    "Bankiros, Москва", "url": url.split("?")[0]}


# ---------------------------------------------------------------- банки: Украина

UA_BANKS = {
    "privatbank": "Приватбанк",
    "oschadbank": "Ощадбанк",
    "ukreximbank": "Укрэксимбанк",
    "pumb": "ПУМБ",
    "aval": "Райффайзен Банк",
    "monobank": "monobank",
}
UA_MODES = {"cash": "cash", "card": "card"}
_UA_CODES = ["USD", "EUR", "PLN", "CNY"]


def _minfin_page(code):
    url = f"https://minfin.com.ua/api/currency/rates/banks/{code.lower()}/?page=1&cpp=100&commercial_sort=true"
    d = http_json(url)
    return {x.get("slug"): x for x in d.get("data", [])}


_ISO_NUM = {840: "USD", 980: "UAH", 643: "RUB", 933: "BYN", 398: "KZT", 978: "EUR",
            702: "SGD", 156: "CNY", 985: "PLN"}
_mono_cache = {"t": 0.0, "data": None}
_mono_lock = threading.Lock()


def _mono_api():
    """Публичный API monobank. Лимит — 1 запрос в 5 минут, поэтому ответ кэшируется."""
    with _mono_lock:
        if _mono_cache["data"] is not None and time.time() - _mono_cache["t"] < 300:
            return _mono_cache["data"]
        d = http_json("https://api.monobank.ua/bank/currency")
        if not isinstance(d, list):
            raise ValueError("monobank: " + str(d.get("errorDescription", d) if isinstance(d, dict) else d))
        _mono_cache.update(t=time.time(), data=d)
        return d


def _minfin_bank(bank, key):
    with ThreadPoolExecutor(4) as ex:
        pages = dict(zip(_UA_CODES, ex.map(_minfin_page, _UA_CODES)))
    rates, date = {}, now_str()
    for code, page in pages.items():
        v = (page.get(bank) or {}).get(key) or {}
        b_, s_ = num(v.get("bid")), num(v.get("ask"))
        if b_ and s_:
            rates[code] = {"buy": b_, "sell": s_, "n": 1}
            date = (v.get("date") or date)[:16].replace("T", " ")
    return rates, date


def bank_mono(mode):
    if mode != "card":
        raise ValueError("monobank работает только с картами — выберите вид обмена «По карте»")
    try:
        data = _mono_api()
    except Exception as e:  # лимит API или сеть — берём курс monobank из Минфина
        rates, date = _minfin_bank("monobank", "card")
        if not rates:
            raise ValueError(f"API monobank недоступен ({e}), в Минфине курсов monobank нет")
        return {"kind": "bank", "local": "UAH", "rates": rates, "date": date,
                "note": "monobank через Минфин Украины (API monobank временно недоступен)",
                "url": "https://www.monobank.ua/rates"}
    rates, cross, ts = {}, [], 0
    for x in data:
        a, b = _ISO_NUM.get(x.get("currencyCodeA")), x.get("currencyCodeB")
        if not a or b != 980 or a == "UAH":
            continue
        ts = max(ts, x.get("date") or 0)
        if x.get("rateBuy") and x.get("rateSell"):
            rates[a] = {"buy": float(x["rateBuy"]), "sell": float(x["rateSell"]), "n": 1}
        elif x.get("rateCross"):
            rates[a] = {"buy": float(x["rateCross"]), "sell": float(x["rateCross"]), "n": 1}
            cross.append(a)
    note = "Открытый API monobank (api.monobank.ua), курсы по карте"
    if cross:
        note += "; для " + ", ".join(sorted(cross)) + " банк публикует единый кросс-курс без разделения на покупку и продажу"
    date = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else now_str()
    return {"kind": "bank", "local": "UAH", "rates": rates, "date": date, "note": note,
            "url": "https://www.monobank.ua/rates"}


def bank_ua(bank, mode):
    if bank == "monobank":
        return bank_mono(mode)
    rates, date = _minfin_bank(bank, UA_MODES[mode])
    return {"kind": "bank", "local": "UAH", "rates": rates, "date": date,
            "note": "Минфин Украины (minfin.com.ua)", "url": "https://minfin.com.ua/currency/banks/"}


# ---------------------------------------------------------------- банки: Беларусь

BY_BANKS = {
    "belarusbank": "Беларусбанк",
    "belagroprombank": "Белагропромбанк",
    "belinvestbank": "Белинвестбанк",
    "priorbank": "Приорбанк",
    "dabrabyt": "Банк Дабрабыт",
}
BY_MODES = {"cash": ["usd", "eur", "rub", "pln", "cny", "uah", "kzt"], "card": None}


def _myfin_page(slug):
    b = http_get(f"https://myfin.by/currency/{slug}")
    first = b.find("currencies-courses__row-main")
    head = b[b.rfind("<thead", 0, first):first]
    cols = []
    for th in re.findall(r'<th[^>]*colspan="2"[^>]*>(.*?)</th>', head, re.S):
        t = re.sub(r"<[^>]+>", " ", th)
        t = re.sub(r"\s+", " ", t).strip()
        m = re.fullmatch(r"([A-Z]{3})(?: (\d+))?", t)
        cols.append((m.group(1), float(m.group(2) or 1)) if m else None)
    out = {}
    for m in re.finditer(r'<tr class="currencies-courses__row-main[^"]*"[^>]*data-row-type="default"[^>]*data-bank-sef-alias="([^"]+)"[^>]*>(.*?)</tr>',
                         b, re.S):
        alias = m.group(1)
        if alias in out:
            continue
        cells = re.findall(r'<td class="currencies-courses__currency-cell[^"]*">(.*?)</td>', m.group(2), re.S)
        vals = [num(re.sub(r"<[^>]+>", "", c)) for c in cells]
        r = {}
        for i, col in enumerate(cols):
            if col and 2 * i + 1 < len(vals):
                b_, s_ = vals[2 * i], vals[2 * i + 1]
                if b_ and s_:
                    r[col[0]] = {"buy": b_ / col[1], "sell": s_ / col[1], "n": 1}
        out[alias] = r
    return out


def _belarusbank_cards():
    d = http_json("https://belarusbank.by/api/kurs_cards")[0]
    scale = {"USD": 1, "EUR": 1, "RUB": 100, "CNY": 10}
    rates = {}
    for c, k in scale.items():
        b_, s_ = num(d.get(f"{c}CARD_in")), num(d.get(f"{c}CARD_out"))
        if b_ and s_:
            rates[c] = {"buy": b_ / k, "sell": s_ / k, "n": 1}
    return rates, d.get("kurs_date_time", now_str())[:16]


def bank_by(bank, mode):
    if mode == "card":
        if bank != "belarusbank":
            raise ValueError("банк не публикует открытые курсы по карточкам; доступно для Беларусбанка")
        rates, date = _belarusbank_cards()
        return {"kind": "bank", "local": "BYN", "rates": rates, "date": date,
                "note": "API Беларусбанка, курсы по карточкам", "url": "https://belarusbank.by/ru/fizicheskim_licam/kurs"}
    slugs = BY_MODES[mode]
    with ThreadPoolExecutor(len(slugs)) as ex:
        pages = list(ex.map(_myfin_page, slugs))
    rates = {}
    for p in pages:
        for c, v in p.get(bank, {}).items():
            if c in CURRENCIES:
                rates.setdefault(c, v)
    return {"kind": "bank", "local": "BYN", "rates": rates, "date": now_str(),
            "note": "Myfin.by, Минск, наличные", "url": "https://myfin.by/currency/minsk"}


# ---------------------------------------------------------------- банки: Казахстан

KZ_BANKS = {"halyk": "Halyk Bank (Народный банк)", "freedom": "Freedom Bank"}
KZ_MODES = {"cash": None, "cashless": None, "card": None}


def bank_kz(bank, mode):
    rates, date, url = {}, now_str(), ""
    if bank == "halyk":
        url = "https://halykbank.kz/exchange-rates"
        d = http_json("https://back.halykbank.kz/common/currency-history")["data"]["currencyHistory"][0]
        key = {"cash": "privatePersons", "cashless": "legalPersons", "card": "cards"}[mode]
        for pair, v in (d.get(key) or {}).items():
            c, q = pair.split("/")
            if q == "KZT" and c in CURRENCIES and v.get("buy") and v.get("sell"):
                rates[c] = {"buy": float(v["buy"]), "sell": float(v["sell"]), "n": 1}
        date = d.get("date", date)
        note = {"cash": "Halyk: курс для физлиц", "cashless": "Halyk: курс для юрлиц (безнал)",
                "card": "Halyk: курс по картам"}[mode]
    else:
        url = "https://bankffin.kz/ru/exchange-rates"
        d = http_json("https://bankffin.kz/api/exchange-rates/getRates")["data"]
        key = {"cash": "cash", "cashless": "non_cash", "card": "mobile"}[mode]
        for x in d.get(key) or []:
            c, q = x.get("buyCode"), x.get("sellCode")
            if q == "KZT" and c in CURRENCIES:
                b_, s_ = num(x.get("buyRate")), num(x.get("sellRate"))
                if b_ and s_:
                    rates[c] = {"buy": b_, "sell": s_, "n": 1}
        note = {"cash": "Freedom: наличные", "cashless": "Freedom: безналичные",
                "card": "Freedom: в приложении"}[mode]
    return {"kind": "bank", "local": "KZT", "rates": rates, "date": date, "note": note, "url": url}


# ---------------------------------------------------------------- банки: Польша

PL_BANKS = {
    "PKO BP": "PKO BP",
    "Pekao SA": "Bank Pekao",
    "ING Bank Śląski": "ING Bank Śląski",
    "mBank": "mBank",
    "Millennium": "Bank Millennium",
}
PL_MODES = {"cashless": None}
_PL_PAGES = {"USD": "dolara", "EUR": "euro"}


def _ik_page(slug):
    b = http_get(f"https://internetowykantor.pl/kurs-{slug}-w-bankach/")
    out = {}
    for row in re.findall(r'<tr class="bank-rates-table__row">(.*?)</tr>', b, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) >= 3:
            out[html.unescape(cells[0])] = (num(cells[1].replace("PLN", "")), num(cells[2].replace("PLN", "")))
    return out


def bank_pl(bank, mode):
    with ThreadPoolExecutor(2) as ex:
        pages = dict(zip(_PL_PAGES, ex.map(_ik_page, _PL_PAGES.values())))
    rates = {}
    for c, p in pages.items():
        v = p.get(bank)
        if v and v[0] and v[1]:
            rates[c] = {"buy": v[0], "sell": v[1], "n": 1}
    return {"kind": "bank", "local": "PLN", "rates": rates, "date": now_str(),
            "note": "Табличные курсы банков (internetowykantor.pl), безнал",
            "url": "https://internetowykantor.pl/kurs-euro-w-bankach/"}


MODE_NAMES = {"cash": "Наличные", "cashless": "Безналичные", "card": "По карте"}

COUNTRIES = {
    "RU": {"name": "Россия", "local": "RUB", "banks": RU_BANKS, "modes": list(RU_MODES), "fn": bank_ru},
    "UA": {"name": "Украина", "local": "UAH", "banks": UA_BANKS, "modes": list(UA_MODES), "fn": bank_ua},
    "BY": {"name": "Беларусь", "local": "BYN", "banks": BY_BANKS, "modes": list(BY_MODES), "fn": bank_by},
    "KZ": {"name": "Казахстан", "local": "KZT", "banks": KZ_BANKS, "modes": list(KZ_MODES), "fn": bank_kz},
    "PL": {"name": "Польша", "local": "PLN", "banks": PL_BANKS, "modes": list(PL_MODES), "fn": bank_pl},
}


def catalog():
    return {
        "currencies": CURRENCIES,
        "ref": [{"id": k, "name": v[0]} for k, v in REF_SOURCES.items()],
        "countries": [{"id": k, "name": v["name"], "local": v["local"],
                       "banks": [{"id": b, "name": n} for b, n in v["banks"].items()],
                       "modes": [{"id": m, "name": MODE_NAMES[m]} for m in v["modes"]]}
                      for k, v in COUNTRIES.items()],
    }


def fetch(kind, src=None, country=None, bank=None, mode=None):
    if kind == "ref":
        if src not in REF_SOURCES:
            raise ValueError("неизвестный источник")
        d = REF_SOURCES[src][1]()
        d["source"] = REF_SOURCES[src][0]
        return d
    c = COUNTRIES.get(country)
    if not c or bank not in c["banks"] or mode not in c["modes"]:
        raise ValueError("неизвестный банк или режим")
    d = c["fn"](bank, mode)
    # отбрасываем явно ошибочные котировки (пустые, перевёрнутые, спред > 30 %)
    d["rates"] = {k: v for k, v in d["rates"].items()
                  if v["buy"] > 0 and v["sell"] > 0 and v["buy"] <= v["sell"] * 1.001
                  and v["sell"] / v["buy"] < 1.3}
    d["source"] = f'{c["banks"][bank]} ({c["name"]}), {MODE_NAMES[mode].lower()}'
    return d
