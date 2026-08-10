"""Telegram chat-registry denetimi (CLI, salt-okunur).

WP-5 guvenlik fix'i (allowlist fail-open->fail-closed) oncesi/sonrasi Redis'teki
`{REDIS_PREFIX}:telegram:chats` (ChatRegistry, bkz. app/telegram_bot.py) kaydini
SAYAR ve MASKELI listeler -- gercek chat-id degerleri asla ekrana/log'a duz
yazilmaz (yalniz isaret + son 4 hane).

Bu script HICBIR SEY YAZMAZ/SILMEZ (yalniz SMEMBERS/SCARD). Redis'e VM130
uzerinden erisim gerektirir; yerelden calistirilirsa REDIS_URL bos oldugu icin
in-memory (bos) registry gorulur -- gercek denetim VM130 erisimi olan bir
sureçten (infra-operator) yapilmalidir.

Kullanim:
  python scripts/audit_telegram_registry.py
  REDIS_URL=redis://:PASS@10.10.10.130:6379/0 python scripts/audit_telegram_registry.py
"""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Modul seviyesinde (review F-4): `mask_chat_id` artik TEK KAYNAK olarak
# app/telegram_bot.py'de tanimli (runtime WARN log'uyla AYNI algoritma) --
# burada yeniden TANIMLANMAZ, yalniz import edilir. Bu import zaten
# `app/telegram_bot.py:30` uzerinden `app.config`'i modul seviyesinde
# tetikler (review G-5: asagidaki eski gerekce -- "app.config'i tetiklememek
# icin GEC import" -- artik GECERSIZ, `mask_chat_id` import'u onu zaten
# tetikliyor). `ChatRegistry`/`settings` yine de `_main()` icinde GEC import
# edilir, ama TEK nedeni: bu iki isim CLI calistirmadan (`_main()`) baska
# hicbir yerde kullanilmiyor, kullanim noktasina yakin tutuluyorlar.
from app.telegram_bot import mask_chat_id


async def _main() -> int:
    from app.config import settings
    from app.telegram_bot import ChatRegistry

    redis = None
    if settings.redis_enabled:
        try:
            import redis.asyncio as aioredis

            redis = aioredis.from_url(settings.redis_url, decode_responses=True)
            await redis.ping()
        except Exception as exc:
            print(f"HATA: Redis'e baglanilamadi ({type(exc).__name__}); in-memory (bos) gorulecek.")
            redis = None

    registry = ChatRegistry(redis=redis)
    chat_ids = await registry.all()

    print(f"Kayit anahtari : {settings.redis_prefix}:telegram:chats")
    print(f"Kayitli chat   : {len(chat_ids)}")
    if chat_ids:
        print("Maskeli liste  :")
        for cid in chat_ids:
            print(f"  - {mask_chat_id(cid)}")
    else:
        print("Maskeli liste  : (bos)")

    if redis is not None:
        await redis.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
