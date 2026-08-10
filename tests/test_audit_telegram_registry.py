"""audit_telegram_registry.mask_chat_id testleri (AGSIZ, saf fonksiyon)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from audit_telegram_registry import mask_chat_id


def test_mask_positive_chat_id_keeps_last_four():
    assert mask_chat_id("123456789") == "*****6789"


def test_mask_negative_group_chat_id_keeps_sign_and_last_four():
    assert mask_chat_id("-5130097143") == "-******7143"


def test_mask_short_chat_id_fully_masked():
    assert mask_chat_id("42") == "**42"
    assert mask_chat_id("-7") == "-***7"


def test_mask_never_leaks_full_id_in_output():
    cid = "999888777"
    masked = mask_chat_id(cid)
    assert cid not in masked
    assert masked.endswith("8777")
