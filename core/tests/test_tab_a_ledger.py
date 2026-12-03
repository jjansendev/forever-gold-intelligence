"""Gold Ledger manual entries and filters (tab audit, batch A). SYNTHETIC data.
TAB-APPC-006: the sign of a manual entry follows its category; a manual entry can be removed.
TAB-APPC-017: the "duplicates excluded" count follows the character picked."""
import json

import pytest

from goldintel.api.server import ApiError, App
from goldintel.db.repository import SQLiteRepository
from goldintel.ledger import ledger
from goldintel.ledger.ledger import TxIn, record, summary

NOW = 1_795_000_000_000


@pytest.fixture
def app(tmp_path):
    path = str(tmp_path / "l.db")
    repo = SQLiteRepository(path)
    repo.upsert_character("Me", "us")
    repo.upsert_character("Alt", "us")
    repo.commit()
    repo.close()
    return App(path, clock=lambda: NOW)


def call(app, method, path, body=None):
    return app.dispatch(method, path, {}, json.dumps(body or {}).encode())


def rows(app):
    return app.services().repo.query("SELECT tx_id, amount, category, source, duplicate_of FROM gold_transaction "
                                     "ORDER BY tx_id")


@pytest.mark.parametrize("amount,category,want", [
    ("5g", "repair", -50000), ("-5g", "repair", -50000), ("2g", "vendor_sale", 20000), ("-2g", "vendor_sale", 20000),
    ("1g", "training", -10000), ("3g", "auction_sale", 30000), ("-1g", "adjustment", -10000), ("1g", "adjustment", 10000),
])
def test_manual_sign_follows_the_category(app, amount, category, want):
    r = call(app, "POST", "/api/ledger/manual", {"amount": amount, "category": category, "character_id": 1})
    assert r["result"] == "inserted" and r["amount"] == want
    assert rows(app)[-1]["amount"] == want
    groups = app.services().ledger(30)["lifetime"]["by_group"]
    assert all(k.endswith("(out)") for k in groups) if want < 0 else all(k.endswith("(in)") for k in groups)


def test_hand_entered_transfer_is_refused(app):
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/ledger/manual", {"amount": "1g", "category": "transfer", "character_id": 1})
    assert e.value.status == 400


def test_a_manual_entry_can_be_removed_and_imported_rows_cannot(app):
    call(app, "POST", "/api/ledger/manual", {"amount": "5g", "category": "repair", "character_id": 1})
    repo = app.services().repo
    record(repo, TxIn(1, NOW, 70000, "loot", "addon", "a:1", 0.85))
    repo.commit()
    manual, addon = [r["tx_id"] for r in rows(app)]
    assert call(app, "POST", f"/api/ledger/manual/{manual}/delete") == {"ok": True}
    assert [r["tx_id"] for r in rows(app)] == [addon]
    with pytest.raises(ApiError) as e:
        call(app, "POST", f"/api/ledger/manual/{addon}/delete")
    assert e.value.status == 404
    assert app.services().ledger(30)["lifetime"]["income"] == 70000


def test_removing_a_manual_entry_makes_its_duplicates_count_again():
    repo = SQLiteRepository()
    cid = repo.upsert_character("Me", "us")
    record(repo, TxIn(cid, NOW, -50000, "repair", "addon_inferred", "i:1", 0.5))
    record(repo, TxIn(cid, NOW + 1000, -50000, "repair", "addon", "a:1", 0.85))
    record(repo, TxIn(cid, NOW + 2000, -50000, "repair", "manual", "m:1", 1.0))
    by = {r["source"]: r for r in repo.query("SELECT * FROM gold_transaction")}
    assert by["manual"]["duplicate_of"] is None and by["addon"]["duplicate_of"] == by["manual"]["tx_id"]
    assert ledger.delete_manual(repo, by["manual"]["tx_id"])
    by = {r["source"]: r for r in repo.query("SELECT * FROM gold_transaction")}
    assert by["addon"]["duplicate_of"] is None and by["addon_inferred"]["duplicate_of"] == by["addon"]["tx_id"]
    assert summary(repo, since=0, until=NOW + 10_000)["expense"] == 50000


def test_duplicates_excluded_follows_the_character():
    repo = SQLiteRepository()
    me, alt = repo.upsert_character("Me", "us"), repo.upsert_character("Alt", "us")
    record(repo, TxIn(alt, NOW, 1000, "loot", "addon_inferred", "i:1", 0.5))
    record(repo, TxIn(alt, NOW, 1000, "loot", "addon", "a:1", 0.85))
    assert summary(repo, since=0, until=NOW + 1)["duplicates_excluded"] == 1
    assert summary(repo, since=0, until=NOW + 1, character_id=alt)["duplicates_excluded"] == 1
    assert summary(repo, since=0, until=NOW + 1, character_id=me)["duplicates_excluded"] == 0
