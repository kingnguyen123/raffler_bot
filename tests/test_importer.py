import logging

from helpers import T0, order_in, product
from raffler.shared import orders
from raffler.shared.db import repo
from raffler.staff import importer

FUTURE = "2027-03-01 10:00 AM"


def test_wins_loose_columns_bom_expired_duplicates(conn, clock):
    csv = ("﻿Account Email,Product Name,Expiry\n"
           f"A@x.com, Box  One ,{FUTURE}\n"
           f"b@x.com,Box One,{FUTURE}\n"
           f"a@x.com,box one,{FUTURE}\n"          # duplicate of row 2
           "c@x.com,Box One,2020-01-01 10:00\n"  # expired
           f"d@x.com,Box Two,{FUTURE}\n")
    s = importer.import_wins(csv, fee_cents=900, limit=2)
    assert (s["rows"], s["added"], s["duplicates"], s["expired"], s["bad"]) == (5, 3, 1, 1, 0)
    assert len(s["new_products"]) == 2
    one = repo.find_product_by_name("box one")
    assert (one.name, one.fee_cents, one.per_person_limit) == ("Box One", 900, 2)
    assert s["products"][one.id] == 2
    # again: everything is a duplicate, no new products
    s2 = importer.import_wins(csv)
    assert (s2["added"], s2["duplicates"], s2["new_products"]) == (0, 4, [])


def test_wins_new_product_without_fee_is_hidden(conn, clock):
    importer.import_wins(f"email,product,completion time\na@x.com,Mystery,{FUTURE}\n")
    assert repo.find_product_by_name("mystery").fee_cents == -1
    assert repo.live_products(T0) == []


def test_broken_row_is_logged_with_number(conn, clock, caplog):
    caplog.set_level(logging.DEBUG, logger="raffler.import")
    csv = f"email,product,completion time\na@x.com,Box,{FUTURE}\nb@x.com,Box,not a date\nc@x.com,,{FUTURE}\n"
    s = importer.import_wins(csv, filename="wins.csv")
    assert s["bad"] == 2
    assert "row=3 reason=bad_time" in caplog.text and "row=4 reason=missing_product" in caplog.text
    assert "file=wins.csv" in caplog.text
    assert "b@x.com" not in caplog.text  # emails are masked


def test_orders_csv_moves_bot_order_to_shipped(conn, clock):
    pid = product("Box A", wins=2)
    code = order_in("ordered", pid)
    email = repo.order_wins(code)[0].email
    csv = f"email,orderNumber,product,tracking,isShipped,isDelivered,isCanceled\n{email},T-9,Box A,1Z9,true,false,false\n"
    s, events = importer.import_orders(csv)
    assert s["bot_orders_updated"] == 1 and events == [(code, "shipped", {"number": "T-9", "tracking": "1Z9"})]
    o = orders.transition(code, "shipped", None, **events[0][2]).order
    assert (o.status, o.target_order, o.tracking) == ("shipped", "T-9", "1Z9")


def test_orders_csv_removes_unsold_account(conn, clock):
    pid = product("Box A", wins=2)
    csv = ("email,orderNumber,product,isCanceled\n"
           "boxa0@x.com,T-1,Box A,false\n"
           "boxa1@x.com,T-2,Box A,true\n"
           "nobody@x.com,T-3,Box A,false\n")
    s, events = importer.import_orders(csv)
    assert (s["removed_from_stock"], s["unknown"], events) == (2, 1, [])
    assert repo.count_available(pid, T0) == 0
    assert sorted(w["status"] for w in repo._q("SELECT status FROM wins")) == ["cancelled", "used"]
    s, _ = importer.import_orders(csv)  # again: already known
    assert s["already_known"] == 2


def test_orders_csv_cancel_only_after_login(conn, clock):
    pid = product("Box A", wins=1)
    code = order_in("paid", pid)
    email = repo.order_wins(code)[0].email
    s, events = importer.import_orders(f"email,isCanceled\n{email},true\n")
    assert events == [] and s["already_known"] == 1
    assert repo.get_order(code).status == "paid"
