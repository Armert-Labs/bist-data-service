"""Telegram bot testleri (AGSIZ: respx/fakeredis/memory; canli network YOK).

Saf bicimlendirme fonksiyonlari deterministik dogrulanir; ChatRegistry memory
ve fakeredis modunda; TelegramClient respx ile (dogru URL + govde); komut
ayristirma ve piyasa gecis dedeksiyonu. Ayrica kodda gercek Telegram token'i
bulunmadigi guard'lanir.
"""

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

import fakeredis.aioredis
import httpx
import pytest
import respx
from app import telegram_bot as tb

# --------------------------------------------------------------------------- #
# sparkline
# --------------------------------------------------------------------------- #


def test_sparkline_empty():
    assert tb.sparkline([]) == ""
    assert tb.sparkline([None, None]) == ""


def test_sparkline_single_is_flat_mid():
    # Tek deger: min==max, orta blok.
    assert tb.sparkline([5]) == "▅"


def test_sparkline_flat_all_equal():
    assert tb.sparkline([3, 3, 3]) == "▅▅▅"


def test_sparkline_low_maps_low_high_maps_high():
    # En dusuk -> ilk blok, en yuksek -> son blok.
    assert tb.sparkline([1, 2]) == "▁█"


def test_sparkline_multiple_spread():
    s = tb.sparkline([1, 2, 3, 4, 5, 6, 7, 8])
    assert len(s) == 8
    assert s[0] == "▁"
    assert s[-1] == "█"


def test_sparkline_skips_none():
    assert tb.sparkline([1, None, 2]) == "▁█"


# --------------------------------------------------------------------------- #
# day_range_bar
# --------------------------------------------------------------------------- #


def test_day_range_bar_price_at_low():
    bar = tb.day_range_bar(10.0, 10.0, 20.0)
    assert bar[0] == "▓"
    assert bar.count("▓") == 1
    assert "░" in bar


def test_day_range_bar_price_at_high():
    bar = tb.day_range_bar(10.0, 20.0, 20.0)
    assert set(bar) == {"▓"}


def test_day_range_bar_price_mid_has_both():
    bar = tb.day_range_bar(10.0, 15.0, 20.0)
    assert "▓" in bar and "░" in bar


def test_day_range_bar_degenerate_range():
    # Gecersiz aralik (high<=low veya None): duz bos bar, patlamaz.
    assert set(tb.day_range_bar(10.0, 10.0, 10.0)) == {"░"}
    assert set(tb.day_range_bar(None, 10.0, 20.0)) == {"░"}


# --------------------------------------------------------------------------- #
# fmt_volume
# --------------------------------------------------------------------------- #


def test_fmt_volume():
    assert tb.fmt_volume(None) == "-"
    assert tb.fmt_volume(500) == "500"
    assert tb.fmt_volume(1500) == "1,5 bin"
    assert tb.fmt_volume(44008702) == "44,0 mn"
    assert tb.fmt_volume(2_500_000_000) == "2,5 mr"


# --------------------------------------------------------------------------- #
# HTML kacis
# --------------------------------------------------------------------------- #


def test_html_escape():
    assert tb._esc("a<b>&c") == "a&lt;b&gt;&amp;c"


# --------------------------------------------------------------------------- #
# format_quote_card
# --------------------------------------------------------------------------- #

_QUOTE_UP = {
    "symbol": "THYAO",
    "price": 334.0,
    "previous_close": 333.25,
    "change": 0.75,
    "change_percent": 0.22,
    "open": 335.25,
    "day_high": 335.75,
    "day_low": 330.75,
    "volume": 44008702,
    "source": "yahoo",
    "market_state": "OPEN",
    "updated_at": "2026-07-06T09:30:00Z",
}


# Kapali piyasa saati (acilis 10:00'dan once) — kart alt-bilgisi rozeti deterministik olsun.
_NOW_CLOSED = datetime(2026, 7, 6, 8, 32, tzinfo=tb.TR_TZ)
# Acik piyasa saati (hafta ici, seans icinde).
_NOW_OPEN = datetime(2026, 7, 6, 11, 0, tzinfo=tb.TR_TZ)


def test_format_quote_card_up():
    card = tb.format_quote_card(
        _QUOTE_UP, [{"p": 330.0}, {"p": 331.5}, {"p": 334.0}], now=_NOW_CLOSED
    )
    assert "📊 <b>THYAO</b>" in card
    assert "🟢" in card and "▲" in card  # yukselis rozeti (emoji + ok)
    assert "+0,22%" in card
    assert "334,00" in card
    assert "<code>" in card  # Gun Ici degerleri code blogunda
    assert "44,0 mn" in card
    assert "Grafik" not in card  # grafik bolumu kaldirildi
    assert "▓" not in card and "░" not in card  # gun-araligi cubugu yok
    assert "━━━" in card  # premium ayirici cizgi
    assert "📅 06.07.2026 08:32" in card  # alt bilgi tarihi (Europe/Istanbul)
    assert "Armert × Bisteyes" in card  # marka satiri
    assert "🔴 Kapalı" in card  # 08:32 -> seans oncesi


def test_format_quote_card_open_badge():
    # Seans icinde (11:00) alt-bilgi rozeti acik (yesil) olmali.
    card = tb.format_quote_card(_QUOTE_UP, [], now=_NOW_OPEN)
    assert "🟢 Açık" in card


def test_format_quote_card_down():
    q = dict(_QUOTE_UP, change=-1.5, change_percent=-0.45, price=331.0)
    card = tb.format_quote_card(q, [], now=_NOW_CLOSED)
    assert "🔴" in card and "▼" in card
    assert "-0,45%" in card


def test_format_quote_card_flat():
    q = dict(_QUOTE_UP, change=0.0, change_percent=0.0)
    card = tb.format_quote_card(q, [], now=_NOW_CLOSED)
    assert "⚪" in card  # yatay


def test_format_quote_card_no_data():
    q = {"symbol": "ZZZZ", "price": None}
    card = tb.format_quote_card(q, None, now=_NOW_CLOSED)
    assert "<b>ZZZZ</b>" in card
    assert "bulunamadi" in card.lower()
    assert "Armert × Bisteyes" in card


# --------------------------------------------------------------------------- #
# format_market_open / close / status
# --------------------------------------------------------------------------- #


def test_format_market_open():
    msg = tb.format_market_open(507, now=_NOW_OPEN)
    assert "AÇILDI" in msg
    assert "507" in msg
    assert "🔔" in msg
    assert "10:00–18:15" in msg  # seans araligi ayarlardan
    assert "📅 06.07.2026 11:00" in msg
    assert "Armert × Bisteyes" in msg


_CLOSE_QUOTES = [
    {"symbol": "AAA", "change": 3, "change_percent": 3.0},
    {"symbol": "BBB", "change": 2, "change_percent": 2.0},
    {"symbol": "CCC", "change": 1, "change_percent": 1.5},
    {"symbol": "DDD", "change": -0.5, "change_percent": -0.5},
    {"symbol": "EEE", "change": -1, "change_percent": -1.2},
    {"symbol": "FFF", "change": -2, "change_percent": -2.5},
]


def test_format_market_close():
    msg = tb.format_market_close(_CLOSE_QUOTES, 616, now=_NOW_CLOSED)
    assert "KAPANDI" in msg
    assert "AAA" in msg and "FFF" in msg
    assert "+3,00%" in msg
    assert "-2,50%" in msg
    # Izlenen adet quotes_cached'ten (616), hareketli liste uzunlugundan degil.
    assert "616" in msg
    # En cok dusen (FFF) once listelenmeli.
    assert msg.index("FFF") < msg.index("DDD")
    # Agac karakterleri kullanilmali.
    assert "├" in msg and "└" in msg


def test_format_market_close_count_fallback():
    # watch_count verilmezse hareketli-liste uzunluguna duser (geriye uyum).
    msg = tb.format_market_close(_CLOSE_QUOTES)
    assert "<b>6</b>" in msg


def test_format_status():
    ready = {
        "market_open": True,
        "quotes_cached": 507,
        "fresh_pct": 98.5,
        "last_update_age_seconds": 12.3,
        "providers": {
            "yahoo": "closed",
            "yahoo_chart": "closed",
            "isyatirim": "open",
            "tradingview": "half_open",
        },
    }
    s = tb.format_status(ready, now=_NOW_CLOSED)
    assert "Açık" in s
    assert "507" in s
    assert "98,5" in s
    assert "3/4" in s  # aktif kaynak (closed+half_open)
    assert "Kaynaklar" in s  # sayi etiketi (ad DEGIL)


def test_format_status_fresh_whole_number():
    # Tam yuzde ondalik atar: %100 (%,100,0 degil).
    s = tb.format_status({"market_open": False, "quotes_cached": 5, "fresh_pct": 100.0})
    assert "%100" in s
    assert "100,0" not in s


def test_format_status_closed():
    s = tb.format_status(
        {"market_open": False, "quotes_cached": 0, "providers": {}}, now=_NOW_CLOSED
    )
    assert "Kapalı" in s


def test_format_welcome():
    msg = tb.format_welcome(616)
    assert "Hoş geldiniz" in msg
    assert "616" in msg
    assert "Armert × Bisteyes" in msg
    assert "├" in msg and "└" in msg  # agac karakterli komut listesi


def test_format_help():
    msg = tb.format_help()
    assert "YARDIM" in msg
    assert "/feed" in msg
    assert "/stop" in msg
    assert "━━━" in msg


# --------------------------------------------------------------------------- #
# Icerik kurallari: kaynak adi YOK, gecikme ibaresi YOK
# --------------------------------------------------------------------------- #


def test_no_source_name_or_delay_in_any_output():
    ready = {
        "market_open": True,
        "quotes_cached": 616,
        "fresh_pct": 98.5,
        "last_update_age_seconds": 4,
        "providers": {
            "yahoo": "closed",
            "yahoo_chart": "closed",
            "isyatirim": "open",
            "tradingview": "half_open",
        },
    }
    outputs = [
        tb.format_quote_card(_QUOTE_UP, [{"p": 330.0}, {"p": 334.0}], now=_NOW_OPEN),
        tb.format_quote_card({"symbol": "ZZZZ", "price": None}, now=_NOW_CLOSED),
        tb.format_market_open(616, now=_NOW_OPEN),
        tb.format_market_close(_CLOSE_QUOTES, 616, now=_NOW_CLOSED),
        tb.format_status(ready, now=_NOW_CLOSED),
        tb.format_welcome(616),
        tb.format_help(),
    ]
    for out in outputs:
        low = out.lower()
        # Kaynak ADLARI hicbir ciktida gecmemeli.
        for name in ("yahoo", "isyatirim", "tradingview", "yahoo_chart"):
            assert name not in low, f"kaynak adi sizdi: {name!r} -> {out!r}"
        # Eski 'Kaynak: <ad>' satiri kalmamali.
        assert "kaynak:" not in low
        # Gecikme ibaresi hicbir yerde gecmemeli.
        assert "gecikme" not in low
        assert "15 dk" not in low
        assert "dakika gecikmeli" not in low


# --------------------------------------------------------------------------- #
# parse_command
# --------------------------------------------------------------------------- #


def test_parse_command_hisse():
    assert tb.parse_command("/hisse THYAO") == ("/hisse", "THYAO")
    assert tb.parse_command("/h GARAN") == ("/h", "GARAN")


def test_parse_command_plain_symbol():
    assert tb.parse_command("THYAO") == ("/hisse", "THYAO")
    assert tb.parse_command("thyao") == ("/hisse", "THYAO")


def test_parse_command_start_stop():
    assert tb.parse_command("/start") == ("/start", "")
    assert tb.parse_command("/stop") == ("/stop", "")
    # Grup icinde @botname eki temizlenir.
    assert tb.parse_command("/start@bist_bot") == ("/start", "")


def test_parse_command_unknown():
    assert tb.parse_command("merhaba dunya") == ("", "merhaba dunya")
    assert tb.parse_command("") == ("", "")


# --------------------------------------------------------------------------- #
# _command_mention (saf) — birlesme tasarimi §5.2, @BaskaBot hedefi tespiti
# --------------------------------------------------------------------------- #


def test_command_mention_present():
    assert tb._command_mention("/feed@BistCanliBot") == "BistCanliBot"
    assert tb._command_mention("/feed@BistCanliBot arg") == "BistCanliBot"


def test_command_mention_absent():
    assert tb._command_mention("/feed") is None
    assert tb._command_mention("THYAO") is None
    assert tb._command_mention("merhaba") is None
    assert tb._command_mention("") is None
    assert tb._command_mention(None) is None


def test_detect_transition():
    assert tb.detect_transition(False, True) == "open"
    assert tb.detect_transition(True, False) == "close"
    assert tb.detect_transition(True, True) is None
    assert tb.detect_transition(False, False) is None
    # Ilk tur (onceki durum bilinmiyor) -> mesaj yok.
    assert tb.detect_transition(None, True) is None


# --------------------------------------------------------------------------- #
# ChatRegistry (memory + fakeredis)
# --------------------------------------------------------------------------- #


async def test_chat_registry_memory():
    reg = tb.ChatRegistry()
    await reg.add(123)
    await reg.add(456)
    await reg.add(123)  # idempotent
    assert set(await reg.all()) == {"123", "456"}
    await reg.remove(123)
    assert set(await reg.all()) == {"456"}


async def test_chat_registry_fakeredis():
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    reg = tb.ChatRegistry(redis=r, key="bist:telegram:chats")
    await reg.add(789)
    await reg.add(789)
    assert await reg.all() == ["789"]
    await reg.remove(789)
    assert await reg.all() == []
    await r.aclose()


# --------------------------------------------------------------------------- #
# TelegramClient (respx)
# --------------------------------------------------------------------------- #


@respx.mock
async def test_telegram_client_send_message():
    route = respx.post("https://api.telegram.org/botTESTTOKEN/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
    )
    client = tb.TelegramClient("TESTTOKEN")
    ok = await client.send_message(42, "<b>merhaba</b>")
    await client.aclose()
    assert ok is True
    assert route.called
    body = json.loads(route.calls.last.request.content)
    assert body["chat_id"] == 42
    assert body["text"] == "<b>merhaba</b>"
    assert body["parse_mode"] == "HTML"


@respx.mock
async def test_telegram_client_send_message_error_no_raise():
    respx.post("https://api.telegram.org/botTESTTOKEN/sendMessage").mock(
        return_value=httpx.Response(500)
    )
    client = tb.TelegramClient("TESTTOKEN")
    ok = await client.send_message(42, "merhaba")  # patlamamali
    await client.aclose()
    assert ok is False


@respx.mock
async def test_get_updates_raises_on_error():
    # Hata (5xx) sessizce [] donmemeli — poll dongusu backoff yapabilsin diye
    # ayirt edilebilir bir istisna firlatmali.
    respx.post("https://api.telegram.org/botTESTTOKEN/getUpdates").mock(
        return_value=httpx.Response(500)
    )
    client = tb.TelegramClient("TESTTOKEN")
    with pytest.raises(httpx.HTTPStatusError):
        await client.get_updates(offset=0)
    await client.aclose()


def test_poll_timeout_has_floor():
    # TELEGRAM_POLL_TIMEOUT=0 saglikli durumda bile busy-loop uretmesin.
    client = tb.TelegramClient("TESTTOKEN", poll_timeout=0)
    assert client._poll_timeout >= 1


async def test_poll_once_skips_update_without_id():
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)

    async def bad_updates(offset=None):
        return [{"message": {"chat": {"id": 5}, "text": "/start"}}]  # update_id YOK

    tg.get_updates = bad_updates
    before = bot._offset
    await bot.poll_once()  # KeyError ile patlamamali
    assert bot._offset == before  # id'siz update offset'i bozmamali


async def test_poll_loop_backs_off_on_error(monkeypatch):
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)

    async def boom():
        raise RuntimeError("ag hatasi")

    sleeps: list[float] = []

    async def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(bot, "poll_once", boom)
    monkeypatch.setattr(tb.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await bot._poll_loop()
    assert sleeps == [1.0, 2.0, 4.0]  # ustel geri cekilme (busy-loop yok)


# --------------------------------------------------------------------------- #
# R2: heartbeat -- sessizligin teshis edilebilir olmasi
# --------------------------------------------------------------------------- #


def test_maybe_heartbeat_rate_limited(monkeypatch, caplog):
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)
    clock = {"t": 1_000.0}
    monkeypatch.setattr(tb.time, "monotonic", lambda: clock["t"])

    with caplog.at_level("INFO", logger="bist-telegram-bot"):
        bot._maybe_heartbeat()  # ilk cagri -> ilk basarili tur, hemen loglanir
        bot._maybe_heartbeat()  # hemen ardindan -> ORANLANIR (basilmaz)
        clock["t"] += 299.0
        bot._maybe_heartbeat()  # esigin (300sn) altinda -> hala basilmaz
        clock["t"] += 2.0
        bot._maybe_heartbeat()  # 301sn gecti -> tekrar basilir

    heartbeats = [r for r in caplog.records if "canli" in r.message.lower()]
    assert len(heartbeats) == 2


def test_maybe_heartbeat_fires_first_call_on_low_uptime_host(monkeypatch, caplog):
    # REGRESYON: `time.monotonic()`'in referans noktasi platforma gore degisir
    # (Linux'ta genelde sistem/container uptime'i) -- taze bir CI runner'da bu
    # 300sn'nin ALTINDA olabilir. Eskiden `_last_heartbeat` 0.0 ile baslardi;
    # "now - 0.0 < 300" o zaman TRUE olup ilk heartbeat'i sessizce yutuyordu
    # (uzun-calisan gelistirme makinesinde hep gizli kalan bir bug -- CI'da
    # gercek testlerde patladi). `None` sentinel ile deger degil VARLIK
    # kontrol edilir; mutlak clock degeri ne olursa olsun ilk cagri basar.
    monkeypatch.setattr(tb.time, "monotonic", lambda: 42.0)  # dusuk uptime
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)

    with caplog.at_level("INFO", logger="bist-telegram-bot"):
        bot._maybe_heartbeat()

    assert any("canli" in r.message.lower() for r in caplog.records)


async def test_poll_loop_heartbeat_after_successful_poll(monkeypatch, caplog):
    # Bu servis basari yolunda hic loglamiyordu -- "saglikli/bosta" ile "olu"
    # log'dan ayirt edilemiyordu (10 Agustos yanlis-teshis dersi).
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)

    calls = {"n": 0}

    async def fake_poll_once():
        calls["n"] += 1
        if calls["n"] >= 2:
            raise asyncio.CancelledError

    async def fake_sleep(_):
        return None

    monkeypatch.setattr(bot, "poll_once", fake_poll_once)
    monkeypatch.setattr(tb.asyncio, "sleep", fake_sleep)

    with (
        caplog.at_level("INFO", logger="bist-telegram-bot"),
        pytest.raises(asyncio.CancelledError),
    ):
        await bot._poll_loop()

    assert any("canli" in r.message.lower() for r in caplog.records)


async def test_poll_loop_no_heartbeat_on_error(monkeypatch, caplog):
    # Basarisiz turda heartbeat basilmamali -- aksi halde "canli" sinyali
    # hatali turlarda da gorunur, ayirt edicilik kaybolur.
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)

    async def boom():
        raise RuntimeError("ag hatasi")

    async def fake_sleep(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(bot, "poll_once", boom)
    monkeypatch.setattr(tb.asyncio, "sleep", fake_sleep)

    with (
        caplog.at_level("INFO", logger="bist-telegram-bot"),
        pytest.raises(asyncio.CancelledError),
    ):
        await bot._poll_loop()

    assert not any("canli" in r.message.lower() for r in caplog.records)


# --------------------------------------------------------------------------- #
# Guvenlik: token log'a sizmasin (VM130 bulgusu, tg-botdiag3 -- 28 Tem VM140
# sizintisiyla ayni sinif)
# --------------------------------------------------------------------------- #


def test_mask_token_replaces_when_present(override_settings):
    override_settings(telegram_bot_token="SECRETTOKEN123")
    text = "https://api.telegram.org/botSECRETTOKEN123/getUpdates"
    assert tb._mask_token(text) == "https://api.telegram.org/bot***/getUpdates"


def test_mask_token_noop_when_token_empty(override_settings):
    override_settings(telegram_bot_token="")
    assert tb._mask_token("degismeyecek metin") == "degismeyecek metin"


@respx.mock
async def test_poll_loop_masks_token_in_log_on_http_error(monkeypatch, caplog, override_settings):
    # MUHUR: gercek TelegramClient.get_updates() -> raise_for_status() ile
    # uretilen httpx.HTTPStatusError'in mesaji token'i URL icinde tasir; bu
    # test _poll_loop'un onu maskeleyerek logladigini dogrular. Maskeleme
    # gecici kaldirilinca (_mask_token -> no-op) bu test KIRMIZIYA doner.
    override_settings(telegram_bot_token="SECRETTOKEN123")
    respx.post("https://api.telegram.org/botSECRETTOKEN123/getUpdates").mock(
        return_value=httpx.Response(502)
    )
    tg = tb.TelegramClient("SECRETTOKEN123")
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())

    async def fake_sleep(_):
        # Ilk hata sonrasi backoff uykusunda dongudan cik (sonsuz retry yok).
        raise asyncio.CancelledError

    monkeypatch.setattr(tb.asyncio, "sleep", fake_sleep)

    with (
        caplog.at_level("ERROR", logger="bist-telegram-bot"),
        pytest.raises(asyncio.CancelledError),
    ):
        await bot._poll_loop()
    await tg.aclose()

    assert "SECRETTOKEN123" not in caplog.text
    assert "***" in caplog.text


@respx.mock
async def test_telegram_client_get_updates():
    respx.post("https://api.telegram.org/botTESTTOKEN/getUpdates").mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "result": [{"update_id": 10, "message": {"chat": {"id": 5}, "text": "/start"}}],
            },
        )
    )
    client = tb.TelegramClient("TESTTOKEN")
    updates = await client.get_updates(offset=0)
    await client.aclose()
    assert len(updates) == 1
    assert updates[0]["update_id"] == 10


# --------------------------------------------------------------------------- #
# Bot dispatch (fake client'lar; agsiz)
# --------------------------------------------------------------------------- #


class _FakeTelegram:
    def __init__(self):
        self.sent: list[tuple] = []

    async def send_message(self, chat_id, text, disable_notification=False):
        self.sent.append((chat_id, text))
        return True

    async def send_chat_action(self, chat_id, action="typing"):
        return None


class _FakeApi:
    def __init__(self, quote=None, intraday=None, ready=None):
        self._quote = quote
        self._intraday = intraday or []
        self._ready = ready or {"quotes_cached": 3, "market_open": True, "providers": {}}

    async def get_quote(self, symbol):
        return self._quote

    async def get_intraday(self, symbol):
        return self._intraday

    async def get_ready(self):
        return self._ready

    async def get_symbols_count(self):
        return 3

    async def get_all(self, sort="change_percent", order="desc"):
        return []


async def test_bot_start_registers_chat(override_settings):
    override_settings(telegram_allowed_chats=["999"])
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)
    await bot.handle_message(999, "/start")
    assert "999" in set(await reg.all())
    assert tg.sent and tg.sent[-1][0] == 999


async def test_bot_stop_removes_chat(override_settings):
    override_settings(telegram_allowed_chats=["999"])
    tg, api, reg = _FakeTelegram(), _FakeApi(), tb.ChatRegistry()
    await reg.add(999)
    bot = tb.Bot(tg, api, reg)
    await bot.handle_message(999, "/stop")
    assert "999" not in set(await reg.all())


async def test_bot_hisse_sends_card(override_settings):
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    api = _FakeApi(quote=_QUOTE_UP, intraday=[{"p": 330.0}, {"p": 334.0}])
    bot = tb.Bot(tg, api, tb.ChatRegistry())
    await bot.handle_message(1, "THYAO")
    assert tg.sent
    assert "THYAO" in tg.sent[-1][1]


async def test_bot_hisse_not_found(override_settings):
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    api = _FakeApi(quote=None)
    bot = tb.Bot(tg, api, tb.ChatRegistry())
    await bot.handle_message(1, "/hisse ZZZZ")
    assert tg.sent
    assert "bulunamadi" in tg.sent[-1][1].lower()


async def test_bot_unknown_command_guidance(override_settings):
    # REGRESYON KORUMASI: duz metin (slash'siz) her zaman cevap almali -- fiyat
    # botu, serbest metne cevap veren TEK bot (birlesme tasarimi §3 karar 1);
    # asagidaki "benim mi?" susturma kurali BU YOLU ETKILEMEMELI.
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(1, "merhaba dunya")
    assert tg.sent
    assert "/yardim" in tg.sent[-1][1]


async def test_bot_unknown_command_guidance_group_is_silent(override_settings):
    # Review G-1 MUHUR: eski F-6 yalniz _SYMBOL_RE'ye UYAN metni (_send_quote_card
    # icinden) susturuyordu; UYMAYAN metin (Turkce harf iceren/uzun cumleler) bu
    # fallback'e dusup gruptaki gurultunun BUYUK kismini aciyordu (olcum: "tamam"
    # sessiz ama "merhaba dunya"/"bugun ne olacak"/"sey" -> "Anlamadim 🤔").
    # Asagidaki "if chat_id < 0: return" satiri gecici sokulunce bu test
    # KIRMIZIYA doner (asagida kanitli). DM davranisi (yukaridaki test) DEGISMEZ.
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(-100, "merhaba dunya")
    assert tg.sent == []


# --------------------------------------------------------------------------- #
# Birlesme tasarimi §5.2: kendisine ait olmayan slash-komutta SESSIZLIK
# --------------------------------------------------------------------------- #


async def test_bot_feed_sends_status(override_settings):
    # Kendi komutu (/durum'un yeni adi /feed, K-1) -> normal cevap.
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(1, "/feed")
    assert tg.sent
    assert "DURUM" in tg.sent[-1][1]


async def test_bot_old_durum_command_removed(override_settings):
    # /durum artik CORE'a ait (K-1) -- bu bot geriye-uyum ALIASI TUTMAZ,
    # baskasinin komutu gibi sessiz kalir.
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(1, "/durum")
    assert tg.sent == []


async def test_bot_silent_on_other_bots_command(override_settings):
    # MUHUR: _is_allowed sonrasindaki "if cmd and cmd not in KNOWN_COMMANDS:
    # return" satiri gecici sokulunce bu test KIRMIZIYA doner (asagida kanitli).
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(1, "/pozisyonlar")  # CORE'un komutu
    assert tg.sent == []


async def test_bot_silent_on_mention_to_other_bot(override_settings):
    # "/feed@BaskaBot" -- kendi komutumuz ama hedef baska bir bot -> sessiz.
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="BistCanliBot")
    await bot.handle_message(1, "/feed@BaskaBot")
    assert tg.sent == []


async def test_bot_mention_to_self_answers_case_insensitive(override_settings):
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="BistCanliBot")
    await bot.handle_message(1, "/feed@bistcanlibot")
    assert tg.sent  # kendi adimiz (buyuk/kucuk harf fark etmez) -> cevap


async def test_bot_mention_check_fail_open_without_username(override_settings):
    # Bot kendi kullanici adini bilmiyorsa (username="" varsayilan) hedef
    # kontrolu ATLANIR -- fail-open, mevcut davranis korunur (bot susmaz).
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())  # username verilmedi
    await bot.handle_message(1, "/feed@BaskaBot")
    assert tg.sent


def test_warn_if_mention_guard_disabled_logs_when_username_empty(caplog):
    # Sessiz fail-open'in GORUNURLUGU: kesfedilen username bossa acilista
    # WARNING basilmali, aksi halde kesif basarisizligi hic fark edilmez.
    with caplog.at_level("WARNING", logger="bist-telegram-bot"):
        tb._warn_if_mention_guard_disabled("")
    assert any("TELEGRAM_BOT_USERNAME" in r.message for r in caplog.records)


def test_warn_if_mention_guard_disabled_silent_when_username_set(caplog):
    with caplog.at_level("WARNING", logger="bist-telegram-bot"):
        tb._warn_if_mention_guard_disabled("BistCanliBot")
    assert not any("TELEGRAM_BOT_USERNAME" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# Review F-1: uc kademeli kullanici-adi kesfi (config -> getMe -> bos)
# --------------------------------------------------------------------------- #


async def test_resolve_username_prefers_config_without_network_call(override_settings):
    override_settings(telegram_bot_username="ConfigBot")
    calls = {"n": 0}

    class FakeTg:
        async def get_me(self):
            calls["n"] += 1
            return "ShouldNotBeUsed"

    username = await tb._resolve_username(FakeTg())
    assert username == "ConfigBot"
    assert calls["n"] == 0  # config doluyken getMe cagrilmaz


async def test_resolve_username_falls_back_to_get_me_when_config_empty(override_settings):
    override_settings(telegram_bot_username="")

    class FakeTg:
        async def get_me(self):
            return "DiscoveredBot"

    assert await tb._resolve_username(FakeTg()) == "DiscoveredBot"


async def test_resolve_username_empty_when_config_and_get_me_both_fail(override_settings):
    override_settings(telegram_bot_username="")

    class FakeTg:
        async def get_me(self):
            return None

    assert await tb._resolve_username(FakeTg()) == ""


@respx.mock
async def test_get_me_returns_username():
    respx.post("https://api.telegram.org/botTESTTOKEN/getMe").mock(
        return_value=httpx.Response(
            200, json={"ok": True, "result": {"id": 1, "username": "BistCanliBot"}}
        )
    )
    client = tb.TelegramClient("TESTTOKEN")
    username = await client.get_me()
    await client.aclose()
    assert username == "BistCanliBot"


@respx.mock
async def test_get_me_returns_none_on_http_error():
    respx.post("https://api.telegram.org/botTESTTOKEN/getMe").mock(return_value=httpx.Response(500))
    client = tb.TelegramClient("TESTTOKEN")
    username = await client.get_me()
    await client.aclose()
    assert username is None


@respx.mock
async def test_get_me_returns_none_when_ok_false():
    respx.post("https://api.telegram.org/botTESTTOKEN/getMe").mock(
        return_value=httpx.Response(200, json={"ok": False})
    )
    client = tb.TelegramClient("TESTTOKEN")
    assert await client.get_me() is None
    await client.aclose()


@respx.mock
async def test_get_me_returns_none_on_network_error():
    respx.post("https://api.telegram.org/botTESTTOKEN/getMe").mock(
        side_effect=httpx.ConnectError("bum")
    )
    client = tb.TelegramClient("TESTTOKEN")
    assert await client.get_me() is None
    await client.aclose()


# --------------------------------------------------------------------------- #
# Review F-2: bos allowlist icin acilis uyarisi (plan WP-5.1)
# --------------------------------------------------------------------------- #


def test_warn_if_allowlist_empty_logs(override_settings, caplog):
    override_settings(telegram_allowed_chats=[])
    with caplog.at_level("WARNING", logger="bist-telegram-bot"):
        tb._warn_if_allowlist_empty()
    assert any("TELEGRAM_ALLOWED_CHATS" in r.message for r in caplog.records)


def test_warn_if_allowlist_empty_silent_when_populated(override_settings, caplog):
    override_settings(telegram_allowed_chats=["111"])
    with caplog.at_level("WARNING", logger="bist-telegram-bot"):
        tb._warn_if_allowlist_empty()
    assert not any("TELEGRAM_ALLOWED_CHATS" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# Review F-3: _broadcast allowlist filtresinden gecmeli
# --------------------------------------------------------------------------- #


async def test_broadcast_skips_chats_not_on_allowlist(override_settings):
    # MUHUR: _broadcast icindeki "if not self._is_allowed(chat_id): continue"
    # satiri gecici sokulunce bu test KIRMIZIYA doner (asagida kanitli).
    override_settings(telegram_allowed_chats=["111"])
    tg = _FakeTelegram()
    reg = tb.ChatRegistry()
    await reg.add(111)  # izinli
    await reg.add(222)  # kayitli ama artik izinli DEGIL (eski/manuel kayit)
    bot = tb.Bot(tg, _FakeApi(), reg)
    await bot._broadcast("test mesaji")
    sent_ids = {cid for cid, _ in tg.sent}
    assert sent_ids == {"111"}


# --------------------------------------------------------------------------- #
# Review F-4: izinsiz-chat WARN log'u chat_id'yi maskeli basmali
# --------------------------------------------------------------------------- #


def test_mask_chat_id_matches_audit_script_algorithm():
    assert tb.mask_chat_id("123456789") == "*****6789"
    assert tb.mask_chat_id("-5130097143") == "-******7143"
    assert "999888777" not in tb.mask_chat_id(999888777)  # int girdi de kabul edilir


async def test_unauthorized_command_logs_masked_chat_id(override_settings, caplog):
    override_settings(telegram_allowed_chats=["111"])
    bot = tb.Bot(_FakeTelegram(), _FakeApi(), tb.ChatRegistry())
    with caplog.at_level("WARNING", logger="bist-telegram-bot"):
        await bot.handle_message(999888777, "/feed")
    assert "999888777" not in caplog.text
    assert "8777" in caplog.text


# --------------------------------------------------------------------------- #
# Review F-5: /yardim katalogda (COMMANDS) YOK ama hala cevaplaniyor (KNOWN_COMMANDS)
# --------------------------------------------------------------------------- #


def test_yardim_excluded_from_catalog_but_still_known():
    catalog_commands = {c for c, _ in tb.COMMANDS}
    assert "/yardim" not in catalog_commands
    assert "/yardim" in tb.KNOWN_COMMANDS


async def test_bot_still_answers_yardim_after_catalog_removal(override_settings):
    override_settings(telegram_allowed_chats=["1"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(1, "/yardim")
    assert tg.sent


# --------------------------------------------------------------------------- #
# Review F-6: grupta bulunamayan-sembol karti sessiz, DM'de degismez
# --------------------------------------------------------------------------- #


async def test_group_chat_symbol_not_found_is_silent(override_settings):
    # MUHUR: _send_quote_card icindeki "if chat_id < 0 and not explicit: return"
    # satiri gecici sokulunce (ya da "and not explicit" kaldirilinca) bu test
    # KIRMIZIYA doner (asagida kanitli). "tamam" ORTUK yoldan gelir (duz metin
    # -> parse_command -> /hisse), susturma G-2'den sonra da bu yolu kapsar.
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(quote=None), tb.ChatRegistry())
    await bot.handle_message(-100, "tamam")
    assert tg.sent == []


async def test_group_explicit_hisse_not_found_still_answers(override_settings):
    # Review G-2 MUHUR: eski F-6 susturmasi ORTUK ve ACIK yollarin ORTAK
    # noktasi olan _send_quote_card'i ayrimsiz kapsiyordu -- operator kanalda
    # ACIKCA "/hisse THYAO" yazip api:8000 dususunu kontrol ederken (BistApiClient
    # get_quote None doner) HICBIR SEY gelmiyordu (10 Agustos yanlis-teshisiyle
    # ayni sinif; heartbeat tam bunun icin eklenmisti). `explicit` parametresi
    # gecici "or True"/kaldirilirsa (yani ACIK yol da susturulursa) bu test
    # KIRMIZIYA doner (asagida kanitli).
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(quote=None), tb.ChatRegistry())
    await bot.handle_message(-100, "/hisse THYAO")
    assert tg.sent
    assert "bulunamadi" in tg.sent[-1][1].lower()


async def test_group_chat_symbol_found_still_sends_card(override_settings):
    override_settings(telegram_allowed_chats=["-100"])
    q = {"symbol": "THYAO", "price": 10.0, "change": 0.1, "change_percent": 1.0}
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(quote=q), tb.ChatRegistry())
    await bot.handle_message(-100, "THYAO")
    assert tg.sent
    assert "THYAO" in tg.sent[-1][1]


async def test_dm_symbol_not_found_still_sends_card(override_settings):
    # REGRESYON: F-6 yalniz GRUPTA (chat_id<0) uygulanir, DM davranisi degismez.
    override_settings(telegram_allowed_chats=["100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(quote=None), tb.ChatRegistry())
    await bot.handle_message(100, "tamam")
    assert tg.sent
    assert "bulunamadi" in tg.sent[-1][1].lower()


# --------------------------------------------------------------------------- #
# Review F-8: paylasimli komutlar (/start, /help) grupta hedef ister
# --------------------------------------------------------------------------- #


async def test_group_bare_start_is_silent(override_settings):
    # MUHUR (G-3 sonrasi guncellendi): "if cmd in SHARED_COMMANDS and chat_id
    # < 0: ... if not targeted: return" bloku gecici sokulunce bu test
    # KIRMIZIYA doner (asagida kanitli).
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="armert_bist_canli_bot")
    await bot.handle_message(-100, "/start")
    assert tg.sent == []


async def test_group_start_mentioning_self_answers(override_settings):
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="armert_bist_canli_bot")
    await bot.handle_message(-100, "/start@armert_bist_canli_bot")
    assert tg.sent


async def test_group_start_mentioning_other_bot_is_silent(override_settings):
    # Mevcut mention-guard (F-8'den BAGIMSIZ, onceki davranis): hedef baska
    # bot -> sessiz.
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="armert_bist_canli_bot")
    await bot.handle_message(-100, "/start@Bisteyes_server_bot")
    assert tg.sent == []


async def test_dm_bare_start_answers(override_settings):
    # REGRESYON: DM'de belirsizlik yok, F-8 etkilemez.
    override_settings(telegram_allowed_chats=["100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="armert_bist_canli_bot")
    await bot.handle_message(100, "/start")
    assert tg.sent


async def test_group_bare_feed_still_answers(override_settings):
    # EN KOLAY KIRILAN: paylasimli-olmayan komut (/feed) grupta etkilenmemeli.
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry(), username="armert_bist_canli_bot")
    await bot.handle_message(-100, "/feed")
    assert tg.sent


async def test_group_bare_start_is_silent_regardless_of_username(override_settings):
    # Pekistirme: G-3 sonrasi karar (`targeted = mention and self._username and
    # mention.lower() == self._username.lower()`) ciplak (mention=None)
    # mesajlarda HER ZAMAN `targeted=False` -- `self._username` degeri hic
    # ETKI ETMEZ. Bu, kod yapisinin bir sonucu; testle KILITLENMEMIS bir
    # DEGISMEZ olarak kalirsa guard'lar ileride birlestirilir/ortak bir
    # yardimciya tasinirsa bagimsizlik sessizce kaybolabilir. (VM140 kardes
    # botta bu senaryo zaten acikca test ediliyordu; burada eksikti.)
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())  # username verilmedi (bos)
    await bot.handle_message(-100, "/start")
    assert tg.sent == []


async def test_group_start_mentioned_but_username_unknown_is_silent(override_settings):
    # Review G-3 MUHUR (backlog #104'un yapisal yarisi): eski kod, mention
    # DOLU oldugunda "mention is None and ..." kontrolunu (o zamanki tek
    # susturma) hic tetiklemiyordu; kendi kullanici adimiz "" (kesif
    # basarisiz/config'siz) oldugunda yukaridaki mention-guard (`mention and
    # self._username and ...`) da fail-open'a dusuyordu -- ikisinin ARASINDAKI
    # catlaktan kimliksiz+hedefli bir paylasimli komut TAM KART aliyordu
    # (olcum: bu senaryoda eskiden tg.sent DOLUYDU). Simdi: "kendi adimla
    # hedeflendigimi KANITLAYAMIYORSAM cevap verme" -> sessiz. `targeted`
    # hesabindan "bool(self._username)" cikarilirsa bu test KIRMIZIYA doner
    # (asagida kanitli).
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())  # username verilmedi (bos)
    await bot.handle_message(-100, "/start@Bisteyes_server_bot")
    assert tg.sent == []


async def test_group_bare_feed_mentioning_other_bot_still_answers_when_username_unknown(
    override_settings,
):
    # EN KOLAY KIRILAN (G-3): daraltma YALNIZ paylasimli komutlara (SHARED_COMMANDS)
    # uygulanmali -- paylasimli OLMAYAN bir komutta (/feed), kendi kullanici
    # adimiz bilinmese BILE (eski fail-open korunur) bot susmamali. G-3 bloku
    # yanlislikla TUM komutlara genisletilirse bu test KIRMIZIYA doner.
    override_settings(telegram_allowed_chats=["-100"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())  # username verilmedi (bos)
    await bot.handle_message(-100, "/feed@BirBot")
    assert tg.sent


async def test_bot_allowed_chats_blocks_stranger(override_settings):
    override_settings(telegram_allowed_chats=["111"])
    tg, reg = _FakeTelegram(), tb.ChatRegistry()
    bot = tb.Bot(tg, _FakeApi(), reg)
    await bot.handle_message(222, "/start")  # izinli degil
    assert "222" not in set(await reg.all())
    assert tg.sent == []  # MEDIUM-2: sessiz dusurulur, ret mesaji YOK


# --------------------------------------------------------------------------- #
# MEDIUM-2: allowlist fail-closed (bos = kimse yetkili degil, sessiz drop)
# --------------------------------------------------------------------------- #


async def test_empty_allowlist_denies_everyone_silently(override_settings):
    # Muhur kontrolu: _is_allowed'daki "if not allowed: return False" satiri
    # sokulup eski "not allowed or ..." (fail-open) davranisina donulurse bu
    # test KIRMIZIYA doner (chat 999 yetkisiz sayilmaz, /start kayit olur).
    override_settings(telegram_allowed_chats=[])
    tg, reg = _FakeTelegram(), tb.ChatRegistry()
    bot = tb.Bot(tg, _FakeApi(), reg)
    await bot.handle_message(999, "/start")
    assert "999" not in set(await reg.all())
    assert tg.sent == []


async def test_empty_allowlist_denies_every_command_type(override_settings):
    override_settings(telegram_allowed_chats=[])
    q = {"symbol": "THYAO", "price": 10.0, "change": 0.1, "change_percent": 1.0}
    for text in ("/start", "/stop", "/feed", "/hisse THYAO", "THYAO", "merhaba"):
        tg = _FakeTelegram()
        bot = tb.Bot(tg, _FakeApi(quote=q), tb.ChatRegistry())
        await bot.handle_message(999, text)
        assert tg.sent == [], f"komut={text!r} sessiz olmali ama yanit gonderildi"


async def test_populated_allowlist_only_listed_chats_pass(override_settings):
    override_settings(telegram_allowed_chats=["111", "-222"])
    tg_ok, tg_bad = _FakeTelegram(), _FakeTelegram()
    bot_ok = tb.Bot(tg_ok, _FakeApi(), tb.ChatRegistry())
    bot_bad = tb.Bot(tg_bad, _FakeApi(), tb.ChatRegistry())

    await bot_ok.handle_message(111, "/feed")
    assert tg_ok.sent  # listede -> yanit gelir

    await bot_ok.handle_message(-222, "/feed")
    assert len(tg_ok.sent) == 2  # negatif (grup) chat id de listede -> yanit gelir

    await bot_bad.handle_message(333, "/feed")
    assert tg_bad.sent == []  # listede degil -> sessiz


async def test_unauthorized_chat_gets_no_rejection_message(override_settings):
    # Eski davranis "⛔ Bu bot yalnizca izinli kullanicilar icindir." basardi --
    # bu artik hicbir chat'e (ne izinli ne izinsiz metne) gonderilmemeli.
    override_settings(telegram_allowed_chats=["111"])
    tg = _FakeTelegram()
    bot = tb.Bot(tg, _FakeApi(), tb.ChatRegistry())
    await bot.handle_message(222, "/feed")
    assert tg.sent == []
    assert not any("izinli" in text.lower() for _, text in tg.sent)


# --------------------------------------------------------------------------- #
# Token gizliligi guard
# --------------------------------------------------------------------------- #


def test_no_hardcoded_telegram_token():
    """Kod dosyasinda gercek bir Telegram token'i (\\d+:AA...) bulunmamali."""
    src = Path(tb.__file__).read_text(encoding="utf-8")
    assert re.search(r"\d{6,}:[A-Za-z0-9_-]{30,}", src) is None
    test_src = Path(__file__).read_text(encoding="utf-8")
    assert re.search(r"\d{6,}:[A-Za-z0-9_-]{30,}", test_src) is None


def test_format_quote_card_change_none_omits_change():
    # Degisim hesaplanamadiginda (change None) '- (-%)' basilmamali.
    q = {"symbol": "YENI", "price": 12.5, "change": None, "change_percent": None}
    card = tb.format_quote_card(q, [], now=_NOW_CLOSED)
    assert "12,50 ₺" in card
    assert "(-%)" not in card
    assert "- (-" not in card


async def test_all_commands_require_allowed_chat(override_settings):
    # Guvenlik: izinsiz chat HICBIR komuttan yanit alamaz -- sessiz dusurulur,
    # ret mesaji dahi gitmez (MEDIUM-2 fix).
    override_settings(telegram_allowed_chats=["-5130097143"])
    q = {"symbol": "THYAO", "price": 10.0, "change": 0.1, "change_percent": 1.0}
    tg, api, reg = _FakeTelegram(), _FakeApi(quote=q), tb.ChatRegistry()
    bot = tb.Bot(tg, api, reg)
    await bot.handle_message(999, "/hisse THYAO")  # izinsiz
    assert tg.sent == []  # hicbir yanit yok (ret mesaji da yok)

    # izinli grup calisir
    tg2 = _FakeTelegram()
    bot2 = tb.Bot(tg2, _FakeApi(quote=q), tb.ChatRegistry())
    await bot2.handle_message(-5130097143, "/feed")
    assert tg2.sent and "izinli" not in tg2.sent[0][1].lower()
