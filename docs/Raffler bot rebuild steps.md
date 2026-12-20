# Raffler bot rebuild: step by step

Dec 18, 2026 · companion to [Raffler bot rewrite guide](Raffler%20bot%20rewrite%20guide.md)

## How to use this document

The rewrite guide says **what** the finished bot looks like and **why**. This document says **in what order to build it**, one step at a time, starting from the empty `raffler/` package that is already in the repo.

The rewrite guide was written as a refactor: change `backend/` in place, phase by phase. Since you are writing the new bot from scratch in `raffler/`, the phases are folded into one build order instead:

- **Part A (Steps 0–17)** builds the new bot until it does everything the old one does, plus Phases 1–6 of the guide (threads, performance, bug fixes, repo layer, state machine, split files). It ends with the switch from `backend/` to `raffler/` on the live server.
- **Part B (Steps 18–20)** adds the new features one release at a time: the forum queue (Phase 8), two sellers (Phase 9) and Gmail sign-in codes (Phase 7). Step 21 (finding payments in email) is planned for after the rebuild.

The old bot in `backend/` stays untouched and keeps running the live server until Step 17. Use it as the reference for wording and behaviour: when a step says "same as today", open the file it names and copy the behaviour, not the structure.

Every step has a **Done when** list. Don't start the next step until it passes. Each step is roughly one commit; each Part is one or more pull requests.

**The four things that must not break** (from the rewrite guide, repeated because every step touches them):

1. Button custom\_ids already posted in Discord (full list in Step 11 and Step 12).
2. The data in `raffler.db`. The new bot opens the same file and upgrades it with migrations.
3. Slash command names and options.
4. The `msg:*`, `ch:*` and `cat:*` keys in the `settings` table.

---

# Part A: the core bot

## Step 0: prepare

1. Create a branch: `git checkout -b rewrite`.
2. Make a **test Discord server** and a **second bot application** with its own token (Developer Portal → New Application → Bot → Reset Token). Invite it with `bot` + `applications.commands` and Administrator, as in the README.
3. Copy the live database to work with: `cp raffler.db dev/raffler-live-copy.db`. Never point the new code at the live file before Step 17.
4. Create a virtual environment with Python 3.11 or newer (`StrEnum` needs 3.11):

   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   ```

5. Update `requirements.txt`. Components V2 (`LayoutView`, `Container`, `Section`) needs discord.py 2.6 or newer, so raise the floor:

   ```
   discord.py>=2.6,<3
   python-dotenv>=1.0
   tzdata>=2024.1
   ```

   Add a `requirements-dev.txt` with `pytest` and `pytest-asyncio`. Install both files.
6. Add to `.gitignore`: `*.db`, `logs/`, `backups/`, `dev/`. Right now a `raffler.db` in the repo root isn't ignored.
7. Make a `.env` for the test server from `.env.example`: test bot token, test `GUILD_ID`, `DB_PATH=dev/raffler-dev.db`, `LOG_LEVEL=DEBUG`.
8. Add the files the skeleton is missing. They are small additions to the layout in the guide, explained in the steps that use them:

   ```
   raffler/shared/util.py            pure helpers: now, money, parse_time, mask_email (Step 1)
   raffler/shared/db/models.py       dataclasses returned by the repo (Step 2)
   raffler/shared/db/migrate.py      the migration runner (Step 2)
   tests/conftest.py                 fresh test database per test (Step 2)
   tests/test_migrations.py          upgrade test for an old raffler.db (Step 2)
   ```

   Name the runner `migrate.py`, not `migrations.py`: a module and a folder both called `migrations` in the same package confuse Python's imports. Delete the empty `raffler/shared/db/schema_version` file; the version is stored in a table inside the database instead.

**Done when**

- [ ] `python -c "import discord; print(discord.__version__)"` prints 2.6 or higher.
- [ ] `git status` doesn't show any `.db` file.
- [ ] The test bot is in the test server and shows as offline.

## Step 1: config, logging and start-up

### `raffler/config.py`

Same settings as `backend/config.py`, plus the new ones in `.env.example`. Rules:

- Read everything with `os.environ.get` and a default, so the bot starts with only `DISCORD_TOKEN` and `GUILD_ID` set.
- Add `LOG_LEVEL` (default `INFO`) and the `MAIL_*` / `CODE_*` settings (unused until Step 20).
- Keep `PAYMENT_METHODS` for now, built from the `SELLER_1_*` values, so Part A works with one set of handles. Step 19 moves them into the database.
- Add a `check()` function that raises `SystemExit` with a clear message when the token or guild id is missing.

### `raffler/shared/util.py`

Pure helpers with no Discord import, so logic files and tests can use them. Move these from `backend/common.py` and keep their behaviour exactly: `now()`, `money()`, `parse_money()`, `parse_time()` (all the formats it accepts today), `short()`, `bar()`, `urgency()`. Add:

```python
def mask_email(email: str | None) -> str:
    """kietnguyen@gmail.com -> kietn***@gmail.com. Use in every log line."""
    if not email or "@" not in email:
        return email or "-"
    name, domain = email.split("@", 1)
    return f"{name[:5]}***@{domain}"
```

`now()` must be the only place that calls `time.time()`. Tests replace it to move the clock.

### `raffler/logging_setup.py`

```python
import contextvars, logging, logging.handlers, os

interaction_id: contextvars.ContextVar[str] = contextvars.ContextVar("interaction_id", default="-")

class _AddInteraction(logging.Filter):
    def filter(self, record):
        record.iid = interaction_id.get()
        return True

def setup(level: str) -> None:
    os.makedirs("logs", exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(iid)s] %(message)s")
    file = logging.handlers.RotatingFileHandler("logs/raffler.log", maxBytes=5_000_000,
                                                backupCount=10, encoding="utf-8")
    console = logging.StreamHandler()
    for h in (file, console):
        h.setFormatter(fmt)
        h.addFilter(_AddInteraction())
    root = logging.getLogger("raffler")
    root.setLevel(level)
    root.addHandler(file)
    root.addHandler(console)
    logging.getLogger("discord").setLevel(logging.WARNING)
```

Every module gets its own child logger: `log = logging.getLogger("raffler.buyer")`, `raffler.staff`, `raffler.import`, `raffler.db`, `raffler.cards`, `raffler.bot`. Write messages as `event key=value key=value`, for example `log.info("verify order=%s by=%s", code, user_id)`.

### `raffler/__main__.py`

```python
import argparse
from raffler import config, logging_setup
from raffler.bot import run

p = argparse.ArgumentParser()
p.add_argument("--sync", action="store_true", help="sync slash commands once at start-up")
args = p.parse_args()
config.check()
logging_setup.setup(config.LOG_LEVEL)
run(sync=args.sync)
```

For now `bot.run()` only logs "starting" and exits; Step 10 fills it in.

**Done when**

- [ ] `python -m raffler` writes a line to `logs/raffler.log` and to the console.
- [ ] With `DISCORD_TOKEN` empty it stops with a readable message, not a stack trace.
- [ ] `grep -r "time.time" raffler/` finds only `util.py`.

## Step 2: the database layer

Build this before anything else that touches data. After this step no other file contains SQL.

### 2.1 Connection and transactions (`shared/db/__init__.py`)

```python
import contextlib, sqlite3

conn: sqlite3.Connection | None = None
_depth = 0

def connect(path: str) -> sqlite3.Connection:
    global conn
    conn = sqlite3.connect(path, isolation_level=None)   # we issue BEGIN/COMMIT ourselves
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn

@contextlib.contextmanager
def transaction():
    """One user action = one transaction. Re-entrant: inner calls join the outer one."""
    global _depth
    if _depth:
        _depth += 1
        try:
            yield conn
        finally:
            _depth -= 1
        return
    conn.execute("BEGIN IMMEDIATE")
    _depth = 1
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        _depth = 0
```

**Rule: never `await` inside `with db.transaction():`.** The bot runs on one thread; as long as there is no `await` inside the block, no other click can run in the middle of it. That is what keeps two buyers from getting the same account.

### 2.2 Migrations (`shared/db/migrate.py` and `shared/db/migrations/`)

The runner:

1. `CREATE TABLE IF NOT EXISTS schema_version(version INTEGER NOT NULL)`; read the version (0 if the table is empty).
2. List files in `migrations/` named `NNN_name.sql` or `NNN_name.py`, sorted by number.
3. For each number above the stored version, in its own transaction:
   - `.sql`: `conn.executescript("BEGIN;\n" + sql + f"\nDELETE FROM schema_version; INSERT INTO schema_version VALUES({n});\nCOMMIT;")`. `executescript` commits on its own, so the `BEGIN`/`COMMIT` must be inside the script. On an exception, run `ROLLBACK` if `conn.in_transaction` and stop the bot.
   - `.py`: import it and call `up(conn)` inside `db.transaction()`, then save the version in the same transaction.
4. Log `migration applied n=003 name=events ms=12` for each one, and `schema version=N` at the end.

The migration files. Numbers 001–004 are needed now; 005–006 are written in Part B.

| File | What it does |
| --- | --- |
| `001_initial.sql` | Today's `SCHEMA` from `backend/database/db.py`, copied word for word (`CREATE TABLE IF NOT EXISTS ...`, including `wins_unique`, `wins_stock`, `wins_email`). Safe on the live file because nothing is recreated. |
| `002_legacy.py` | The old `MIGRATIONS` list (`orders.order_msg_id`, `orders.queue_msg_id`, `orders.tracking`) and the version 1 `qty` conversion. It must be Python, because the live database already has these columns and `ALTER TABLE ADD COLUMN` fails if the column exists: check `PRAGMA table_info(orders)` first, like `db.init()` does today. |
| `003_indexes_events.sql` | The five indexes from Phase 2 of the guide and the `events` table from "Logging and debugging". |
| `004_in_hand.sql` | In-hand items (added during Part A): `products.kind`, `order_items.kind`, and `ship_address`, `shipped_at`, `parent_code` on `orders`. See "In-hand items" below. |
| `005_queue_forum.sql` | Part B, Step 18: `ALTER TABLE orders ADD COLUMN queue_thread_id INTEGER;` |
| `006_sellers.py` | Part B, Step 19: `sellers` table, `seller_id` on `wins` and `orders`, filled from `.env`. |

Never edit a migration after it has run on the live server. Add a new one.

### In-hand items

Besides raffle wins, the store sells items you have on hand and ship yourself.

- **Stock.** `/product add in_hand:True quantity:N` makes an in-hand product. Its price includes shipping. Each unit is a row in `wins` with no email, `source='inhand'` and an expiry of 2100-01-01, so holds, cancels, expiry and the per-person limit work exactly as for wins. `/import wins` skips rows that name an in-hand product.
- **Checkout.** When the cart holds in-hand items, **Check out** first opens a shipping address form (filled in from the buyer's last order). The address is stored as JSON in `orders.ship_address` (`shared/address.py`) and is never logged or written to `events`.
- **One checkout, one payment.** A cart can mix wins and in-hand items. When the mixed order is paid (`verify`, or at checkout if credit covers it), `orders.split_in_hand()` moves the in-hand items into their own **shipping order** (`parent_code` points back) and divides the money between the two. Each part then follows its own steps, and `cards.post_split_orders()` posts the new order's cards.
- **Shipping order steps.** `paid` → staff **Mark shipped** (tracking number, action `ship`) → `shipped` → **Mark complete** → `complete`. Login and Target steps are refused on in-hand orders.

### 2.3 Models (`shared/db/models.py`)

Frozen dataclasses with the same fields as the tables: `Product`, `LiveProduct` (product + `stock`, `next_exp`, `total`), `Win`, `Order`, `OrderItem`, `CartLine`, `Event`. Add a `from_row(row)` classmethod to each. The repo returns these, never `sqlite3.Row`, so a typo in a field name fails loudly.

### 2.4 The repo (`shared/db/repo.py`)

Group functions by table. Each takes plain values, returns models, and **never commits**; the caller wraps them in `db.transaction()`. Port the SQL from the old code; the source of each query is listed so nothing is forgotten.

| Group | Functions | Old source |
| --- | --- | --- |
| Products | `get_product(id)`, `find_product_by_name(name)`, `products_by_norm_name()` (one dict for a whole import), `insert_product(...)`, `update_product(id, **fields)`, `deactivate_product(id)`, `mark_announced(ids, flag)`, `product_autocomplete(text)` | `importer.find_product`, `staff.product_*` |
| Live stock | `live_products(now, query=None)`, `get_live(product_id, now)`, `product_list_rows(now)` (for `/product list`), `sold_last_day(now)` (for "Hot right now") | `common.LIVE_SQL`, `common.hot_products`, `staff.product_list` |
| Wins | `insert_win(...) -> bool` (`INSERT OR IGNORE`, returns whether added), `allocate(order_code, product_id, qty, status, now) -> int` (soonest-expiring first), `set_wins(order_code, from_statuses, to)`, `release_wins(order_code)` (reserved → available, `order_code=NULL`), `count_available(product_id, now)`, `order_wins(code, statuses=None)`, `min_expiry(code, status)`, `find_win_for_import(email, product_id)` | `buyer.allocate`, `common.set_wins`, `common.release_order`, `importer.import_orders` |
| Orders | `get_order(code)`, `code_exists(code)`, `insert_order(...)`, `insert_order_item(...)`, `order_items(code)`, `update_order(code, **fields)`, `orders_for_user(user_id, limit)`, `open_order_count(user_id)`, `user_holding(user_id, product_id)`, `expired_holds(now)` | `common.get_order`, `common.user_holding`, `common.home_view`, `buyer.orders_view` |
| Carts | `cart_lines(user_id)`, `cart_qty(user_id, product_id)`, `cart_count(user_id)`, `set_cart_qty(user_id, product_id, qty)` (0 deletes), `clear_cart(user_id)`, `remove_product_from_carts(product_id)` | `buyer.h_add` / `h_c*`, `common.cart_*` |
| Credit | `get_credit(user_id)`, `add_credit(user_id, cents)` (logs before and after) | `db.get_credit`, `db.add_credit` |
| Shops / threads | `get_shop(user_id)`, `set_shop(user_id, channel_id)`, `all_shops()` | `common.own_shop_channel_id`, `get_or_create_shop` |
| Settings | `load_settings()` (fills an in-memory dict at start-up), `get_setting(key, default=None)` (reads the dict), `set_setting(key, value)` (writes both) | `db.get_setting`, `db.set_setting` |
| Events | `add_event(actor_id, order_code, action, from_status=None, to_status=None, data=None)`, `events_for_order(code)` | new |

`update_order(**fields)` must check each field name against the `Order` dataclass fields before building the SQL, so a field name can never become SQL injection.

### 2.5 Tests

`tests/conftest.py`:

```python
import pytest
from raffler.shared import db, util
from raffler.shared.db import migrate, repo

@pytest.fixture
def conn(monkeypatch):
    c = db.connect(":memory:")
    migrate.run(c)
    repo.load_settings()
    yield c
    c.close()

@pytest.fixture
def clock(monkeypatch):
    t = {"now": 1_800_000_000}
    monkeypatch.setattr(util, "now", lambda: t["now"])
    return t            # tests move time with clock["now"] += 3600
```

For `util.now` patching to work, every module must call `util.now()`, not `from ...util import now`.

`tests/test_migrations.py`: make a database with the exact old `SCHEMA` and `MIGRATIONS` (copy them into a test helper), insert a few products, wins, orders and credits, run `migrate.run()`, then check the counts are the same, `schema_version` is the newest number and running `migrate.run()` again changes nothing. Add a second test that runs against `dev/raffler-live-copy.db` when the file exists (`pytest.skip` otherwise).

**Done when**

- [ ] `pytest tests/test_migrations.py` passes.
- [ ] A copy of the live database opens with the new code and its product, win, order and credit counts are unchanged.
- [ ] `EXPLAIN QUERY PLAN SELECT * FROM wins WHERE order_code='X'` shows `USING INDEX wins_order`.
- [ ] `grep -rnE "SELECT|INSERT|UPDATE|DELETE" raffler/ --include=*.py` finds matches only in `shared/db/`.

## Step 3: the order state machine (`shared/orders.py`)

This is the heart of the bot. Every status change in Part A goes through `transition()`.

### 3.1 Statuses and transitions

Use the `S` enum and `TRANSITIONS` table from Phase 5 of the guide, with two changes that keep today's behaviour:

- `"placed"` is allowed from `{S.LOGIN, S.ORDERED}`. Today the buyer can submit the Target order number again to correct it.
- `"target_cancel"` picks its target at run time: `TCANCEL` while `replacements < MAX_REPLACEMENTS`, otherwise `REFUND_REQ`.

Also keep, from `backend/common.py`, the `ACTIVE_STATUSES` tuple (used for the per-person limit) and the `STEPS` / `STEP_DONE` progress data. Labels, emoji and colours belong in the views (Step 8), not here.

### 3.2 `transition()`

```python
class NotAllowed(Exception):
    """The message is shown to the user as-is."""

@dataclass
class Result:
    order: Order          # the order after the change
    before: str           # old status
    outcome: str | None   # extra info, e.g. "refund" when target_cancel went straight to refund

def transition(code: str, action: str, actor_id: int | None, **data) -> Result:
    order = repo.get_order(code)
    if order is None:
        raise NotAllowed("Order not found.")
    allowed, target = TRANSITIONS[action]
    if order.status not in allowed:
        raise NotAllowed(MESSAGES.get(action, "This order can't do that right now."))
    with db.transaction():
        target, fields, outcome = _EFFECTS[action](order, target, data)   # wins, credit, extra fields
        repo.update_order(code, status=target, **fields)
        repo.add_event(actor_id, code, action, order.status, target, data_for_log(data))
    log.info("transition order=%s action=%s from=%s to=%s by=%s", code, action, order.status, target, actor_id)
    return Result(repo.get_order(code), order.status, outcome)
```

`MESSAGES["complete"]` is `"This order can't be completed yet."` (the `h_sdone` fix). `data_for_log()` drops anything named like a password.

### 3.3 Side effects per action

Copy the behaviour from the old handlers named in the last column.

| Action | Wins | Credit and fields | Old code |
| --- | --- | --- | --- |
| `payment_sent` | none | `paid_from` | `PaidFromModal` |
| `verify` | reserved → sold | none | `h_sverify` |
| `reject` | none | none | `h_sreject` |
| `send_login` | none | `login_deadline = min(now + LOGIN_WINDOW, earliest sold win expiry)` | `LoginModal` |
| `placed` | sold → used | `target_order` | `TargetOrderModal` |
| `shipped` | sold → used | `target_order`, `tracking` (keep old values when the new ones are empty) | import "shipped" |
| `complete` | sold → used | `target_order`, `tracking` when given | `h_sdone`, import "delivered" |
| `target_cancel` | sold, used → cancelled | target is `TCANCEL` or `REFUND_REQ` | `target_cancel_db` |
| `buyer_fault` | sold, used → cancelled | credit `+= due_cents + credit_used` | `h_sbuyerfail` |
| `new_account` | allocate the same products and quantities as `sold` | `replacements += 1`, `target_order = tracking = NULL`. If any product is short, raise `NotAllowed("No replacement accounts left for ...")` before changing anything. | `h_repl` |
| `ask_refund` | none | none | `h_refund` |
| `refunded` | none | credit `+= credit_used` | `h_srefunded` |
| `cancel`, `expire` | `release_wins` (reserved → available) | credit `+= credit_used` | `release_order` |

### 3.4 Creating an order

Order creation isn't a status change, so it has its own function, `create_order(user_id, channel_id, lines, now) -> Order`, called by buyer logic inside the checkout transaction. It generates the `SH-XXXXXXXX` code (same alphabet as `common.new_code`), inserts the order and items, allocates wins, takes credit, and writes an `events` row with action `checkout`.

### 3.5 Tests (`tests/test_orders.py`)

- For every action and every status, build an order in that status and call `transition()`. Only the pairs in the table succeed; the rest raise `NotAllowed` and change nothing (status, wins, credit and events all unchanged).
- For each allowed move, check wins, credit and status afterwards.
- Every successful move writes exactly one `events` row.
- `complete` on an `awaiting_payment` order raises with "This order can't be completed yet."
- Raise an exception inside a side effect (monkeypatch) and check the whole transaction rolled back. This is the "stop the bot in the middle of Verify payment" test.

**Done when**

- [ ] `pytest tests/test_orders.py` passes.
- [ ] `grep -rn "status=" raffler/buyer raffler/staff` finds no direct status writes.

## Step 4: stock rules (`shared/stock.py`)

Pure functions plus the dirty flag. No Discord import.

- `live_products(query=None)`, `get_live(pid)`: thin wrappers over the repo that pass `util.now()`.
- `check_limit(user_id, product, new_cart_qty) -> str | None`: same messages as `common.check_limit`.
- `hot_products(limit=3)`: same ordering as today (most sold in 24 h, then soonest expiry).
- The dirty flags, used by everything that changes stock:

  ```python
  _dirty = {"stock": False, "queue_summary": False}
  def mark_dirty(what="stock"): _dirty[what] = True
  def take_dirty(what="stock") -> bool:
      was = _dirty[what]; _dirty[what] = False; return was
  ```

  Nothing calls a redraw directly. `stock_signature()` from the old code isn't needed any more.

**Done when**

- [ ] `test_buyer_logic.py` has tests for `check_limit` covering: over stock, over limit with items in other open orders, exactly at the limit.

## Step 5: buyer logic (`buyer/logic.py`)

Every buyer rule, with no `discord` import. Functions take a user id and plain values and return a result the buttons can show.

| Function | Does | Old code |
| --- | --- | --- |
| `add_to_cart(uid, pid) -> (ok, message)` | live check, limit check, cart +1, `mark_dirty` not needed (carts don't change stock) | `h_add` |
| `change_qty(uid, pid, +1/-1)` | +1 checks the limit; −1 at qty 1 removes the line | `h_cinc`, `h_cdec` |
| `remove_line(uid, pid)`, `empty_cart(uid)` | | `h_crem`, `h_cartempty` |
| `checkout(uid, channel_id) -> (order or None, problem)` | removes sold-out lines with a message, checks limits, then in **one transaction**: `orders.create_order(...)`, clear cart. Status is `paid` when credit covers everything. Calls `mark_dirty()`. | `buyer.checkout` |
| `choose_pay_method(uid, code, method)`, `clear_pay_method(uid, code)` | only while `awaiting_payment`; not a status change, but write an `events` row (`pay_method`) | `h_paym`, `h_chg` |
| `payment_sent(uid, code, paid_from)` | `transition("payment_sent")` | `PaidFromModal` |
| `cancel(uid, code)` | `transition("cancel")`, `mark_dirty()` | `h_ordcancel` |
| `placed(uid, code, number)` | `transition("placed")` | `TargetOrderModal` |
| `new_account(uid, code)` | `transition("new_account")`, `mark_dirty()` | `h_repl` |
| `ask_refund(uid, code)` | `transition("ask_refund")` | `h_refund` |
| `owns(uid, code, is_staff) -> Order` | raises `NotAllowed("That's not your order.")` | `own_order` |

Keep the search filter (`search_filters: dict[int, str]`) here too; it's per-user state, not Discord state.

**Tests (`tests/test_buyer_logic.py`)**: per-person limits across cart and open orders, stock limits, credit applied at checkout (partial and full), a fully credit-paid order starts as `paid` with wins `sold`, soonest-expiring wins are allocated first, a sold-out line is removed at checkout with a message, two checkouts for the last unit: the second gets the "sold out" problem.

**Done when**

- [ ] `pytest tests/test_buyer_logic.py` passes.
- [ ] `grep -n "import discord" raffler/buyer/logic.py` finds nothing.

## Step 6: staff logic and the importer

### `staff/logic.py`

| Function | Does | Old code |
| --- | --- | --- |
| `verify(staff_id, code)` / `reject(...)` / `cancel(...)` | one `transition()` each; `cancel` calls `mark_dirty()` | `h_sverify`, `h_sreject`, `h_scancel` |
| `login_template(code) -> str` | the pre-filled "Account 1: email / Password:" text | `LoginModal.__init__` |
| `send_login(staff_id, code) -> Order` | `transition("send_login")`. The login text itself is never stored or logged. | `LoginModal.on_submit` |
| `complete`, `target_cancel`, `buyer_fault`, `refunded` | one `transition()` each | `h_sdone`, `h_stcancel`, `h_sbuyerfail`, `h_srefunded` |
| `apply_import_event(code, kind, data)` | maps `ordered` / `shipped` / `delivered` / `cancelled` to `placed` / `shipped` / `complete` / `target_cancel`. Catches `NotAllowed` and returns `None` so one stale row doesn't stop the import. | `import_orders_cmd` |
| `product_add(...)`, `product_edit(...)`, `product_remove(...)`, `product_list()` | same rules as today; `product_remove` also clears that product from carts; all call `mark_dirty()` | `staff.product_*` |
| `drop_candidates()`, `mark_dropped(ids)`, `drop_may_ping(now) -> bool` | the `/drop` rules and the cooldown in `last_drop_ping` | `cmd_drop` |
| `give_credit(staff_id, user_id, cents)` | `add_credit` + `events` row `credit_add` | `cmd_credit` |

### `staff/importer.py`

Port `backend/importer.py` with these changes:

- Look up products once: `by_name = repo.products_by_norm_name()` at the start, add new products to the dict as they're created (Phase 2, item 4).
- One `db.transaction()` around the whole wins import.
- Log the file name and size, then each skipped row at `DEBUG` with its row number and reason (`row=14 reason=expired`), then the totals at `INFO`.
- `import_orders` returns `(summary, events)` exactly as today; `staff/commands.py` applies the events with `apply_import_event`.

**Tests**

- `tests/test_staff_logic.py`: Target cancel with replacements left (→ `target_cancelled`) and with none left (→ `refund_requested`); buyer's-fault credit equals due + credit used; `refunded` returns the used credit; `complete` refused on an unpaid order.
- `tests/test_importer.py`: loose column names (`Account Email`, `Expiry`), expired rows, duplicate rows, a broken row logged with its row number (use `caplog`), a BOM at the start of the file, an orders CSV that moves a bot order to `shipped` and one that removes an unsold account from stock.

**Done when**

- [ ] All four test files pass: `pytest`.
- [ ] Importing last week's real CSV files into the copy of the live database gives the same counts as the old bot (run the old bot's importer on a second copy to compare).

## Step 7: UI building blocks (`shared/ui.py`)

Move from `backend/common.py` without changes: the colours (`TEAL`, `ORANGE`, `GREEN`, `AMBER`, `RED`, `SLATE`), `PAGE_SIZE`, `CART_ROWS`, `Screen`, `screen()`, `T()`, `sep()`, `card()`, `row()`, `btn()`, `link()`, the `P, S, G, D` styles, `ts()`, `jump()`, `deny()` and `show()`.

Change `show()` for Phase 1: drop the `own_shop_channel_id` check. A component or modal click edits the message it came from; a slash command always answers **ephemeral**.

`nav(uid, current)` needs the cart count. Give it the count as an argument (`nav(uid, current, cart_count)`) so `ui.py` doesn't need the repo.

## Step 8: screens (`buyer/views.py`, `staff/views.py`, `staff/texts.py`)

Views turn models into layouts. They may read from the repo but never change anything.

- `buyer/views.py`: `home_view`, `store_view`, `product_card`, `cart_view`, `orders_view`, `help_view`, `order_view`, `stock_view` (the live stock card), and the `STATUS` labels/emoji/colours and `progress()`. Copy each from `backend/common.py` and `backend/buyer.py`. The guide lists `stock_view` under `shared/stock.py`; it moves here because `stock.py` stays free of Discord imports.
  - `home_view`: change the subtitle from "Your private shop · only you and staff can see this channel" to something like "Only you can see this".
  - `orders_view`: the `[open]` link uses `orders.channel_id`, which is now a thread id or an old shop channel id. Both work in a jump URL.
- `staff/views.py`: `staff_view` (queue card), `login_view`, `info_view`. The "Shop channel ↗️" link on the queue card becomes "Order thread ↗️".
- `staff/texts.py`: copy `backend/texts.py`, then:
  - `LAYOUT`: the `"orders"` category gets one channel, `("🎫┃my-orders", "orders", "Your private order threads")`. Delete the `🏆┃success` line.
  - Storefront and start-here text: "press **Browse store** to open the store" instead of "open your private shopping channel".

**Done when**

- [ ] A small script (`dev/render.py`) builds every view for a fake order in each status without errors. Views have no Discord connection, so this runs offline.

## Step 9: Discord glue (`shared/threads.py`, `shared/cards.py`)

### The import rule problem, and the fix

`shared/cards.py` redraws order cards and queue cards, but `order_view` lives in `buyer/views.py` and `staff_view` in `staff/views.py`, and `shared` may not import `buyer` or `staff`. Fix it by **registration**: `cards.py` holds the functions it should call, and `bot.py` fills them in at start-up.

```python
# shared/cards.py
render_order_card = None   # set by bot.py to buyer.views.order_view
render_queue_card = None   # set by bot.py to staff.views.staff_view
render_stock_card = None   # set by bot.py to buyer.views.stock_view
```

### `shared/threads.py` (Phase 1 + the lock from Phase 3)

```python
_locks: dict[int, asyncio.Lock] = {}

async def get_or_create_thread(member) -> discord.Thread | discord.TextChannel:
    async with _locks.setdefault(member.id, asyncio.Lock()):
        found = await _find_existing(member)        # checks the database again, inside the lock
        if found:
            return found
        parent = client.get_channel(int(repo.get_setting("ch:orders")))
        slug = slugify(member.display_name)
        thread = await parent.create_thread(
            name=f"orders-{slug}-{member.id}", type=discord.ChannelType.private_thread,
            invitable=False, auto_archive_duration=10080)
        await thread.add_user(member)
        with db.transaction():
            repo.set_shop(member.id, thread.id)
        log.info("thread created user=%s thread=%s", member.id, thread.id)
        return thread
```

`_find_existing` tries, in order: the saved id with `guild.get_thread()` / `guild.get_channel()`, then `await guild.fetch_channel(id)` (finds archived threads and old shop channels), then a thread in `#my-orders` whose name ends in `-{member.id}` (in case the database row was lost).

`order_channel(order)`: returns the thread or old channel for an order, creating a thread only if neither exists. **Unarchive here**: `if isinstance(ch, discord.Thread) and ch.archived: await ch.edit(archived=False)`.

### `shared/cards.py`

Port from `backend/common.py`: `post_or_edit`, `_upsert`, `refresh_order_card`, `refresh_queue_card`, `refresh_cards`, `ping_buyer`, `ping_staff`, `after_change`. Changes:

- `post_or_edit` edits with `channel.get_partial_message(mid).edit(view=...)` (one API call). On `NotFound` it posts a new message and saves the id.
- Every `discord.HTTPException` is logged with the call, the status and the text: `log.warning("edit failed call=queue_card order=%s status=%s err=%s", ...)`.
- `redraw_stock_if_dirty()`: `if stock.take_dirty(): await post_or_edit("stock", ...)`. The 10-second loop calls it (Step 10).

**Done when** (checked in Step 11, once buttons exist)

- [ ] Double-clicking checkout creates one thread.

## Step 10: the bot (`raffler/bot.py`)

```python
class RafflerBot(commands.Bot):
    def __init__(self, sync: bool):
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.sync_on_start = sync

    async def setup_hook(self):
        db.connect(config.DB_PATH)
        migrate.run(db.conn)
        repo.load_settings()
        cards.render_order_card = buyer_views.order_view
        cards.render_queue_card = staff_views.staff_view
        cards.render_stock_card = buyer_views.stock_view
        await self.load_extension("raffler.buyer.commands")
        await self.load_extension("raffler.staff.commands")
        self.handlers = {**buyer_buttons.HANDLERS, **staff_buttons.HANDLERS}
        assert len(self.handlers) == len(buyer_buttons.HANDLERS) + len(staff_buttons.HANDLERS), \
            "same custom_id prefix in buyer and staff"
        if self.sync_on_start:
            await self.tree.sync(guild=GUILD)
            log.info("commands synced guild=%s", config.GUILD_ID)
        housekeeping.start()
        redraw_loop.start()
```

- Each `commands.py` has `async def setup(bot): bot.tree.add_command(..., guild=GUILD)` for its commands and groups.
- Commands are synced only with `python -m raffler --sync` (first run, or after adding or renaming a command) or the admin `/sync` command. Never in `on_ready`.

### The router

```python
async def on_interaction(self, inter: discord.Interaction):
    if inter.type != discord.InteractionType.component:
        return                                    # slash commands are handled by the tree
    logging_setup.interaction_id.set(str(inter.id))
    cid = inter.data.get("custom_id", "")
    log.info("click user=%s cid=%s channel=%s", inter.user.id, cid, inter.channel_id)
    prefix, *args = cid.split(":")
    handler = self.handlers.get(prefix)
    try:
        if handler is None:
            return await ui.deny(inter, "This screen is out of date – press **🏠 Home** on a newer screen or type `/shop`.")
        await handler(inter, args)
    except orders.NotAllowed as e:
        await ui.deny(inter, str(e))
    except Exception:
        log.exception("handler failed cid=%s", cid)
        with contextlib.suppress(discord.HTTPException):
            await ui.deny(inter, "Something went wrong. Please try again, or ask staff in your order thread.")
```

`commands.Bot` already has an `on_interaction` that the tree needs, so register the router as a **listener** (`self.add_listener(self.route, "on_interaction")`) instead of overriding it.

For slash commands, set the interaction id and log the call in a `tree.interaction_check` (log user, command name and options, with passwords masked), and log failures in `tree.on_error`.

### Background loops

```python
@tasks.loop(seconds=60)
async def housekeeping():
    started = time.monotonic()
    expired = repo.expired_holds(util.now())
    for o in expired:
        try:
            orders.transition(o.code, "expire", actor_id=None)
        except orders.NotAllowed:
            continue                      # paid in the meantime
        stock.mark_dirty()
        await cards.refresh_cards(o)
        await cards.ping_buyer(o, "⌛ the hold ended before payment, so this order was cancelled and the wins went back on sale.")
    log.info("housekeeping expired=%d ms=%d", len(expired), (time.monotonic() - started) * 1000)

@tasks.loop(seconds=10)
async def redraw_loop():
    await cards.redraw_stock_if_dirty()
```

Wrap each loop body in `try/except Exception: log.exception(...)` so one failure doesn't stop the loop. Log housekeeping at `DEBUG` when nothing expired, so the log isn't flooded every minute.

**Done when**

- [ ] `python -m raffler --sync` connects to the test server and the commands appear.
- [ ] Restarting without `--sync` doesn't log a sync. Disconnecting the network and reconnecting doesn't either.
- [ ] Clicking a button with an unknown custom\_id (send one from a dev command) gives the "out of date" message and one log line with the interaction id.

## Step 11: buyer buttons, modals and commands

Every handler follows the same four lines: check who's asking, call **one** logic function, log, redraw.

```python
async def h_ordcancel(inter, args):
    o = buyer_logic.owns(inter.user.id, args[0], is_staff(inter.user))
    o = buyer_logic.cancel(inter.user.id, o.code)          # raises NotAllowed -> router shows it
    await cards.after_change(inter, o)
```

### `buyer/buttons.py`: the HANDLERS table

Keep every prefix. These custom\_ids are on messages already posted in Discord.

| Prefix | custom\_id format | Handler | Notes |
| --- | --- | --- | --- |
| `nav` | `nav:home\|shop\|browse\|search\|cart\|orders\|help` | `h_nav` | `browse` is an old alias of `shop` |
| `browse` | `browse:<page>` | `h_browse` | |
| `clearf` | `clearf` | `h_clearf` | |
| `add` | `add:<product id>:<page>` | `h_add` | page is optional on old buttons |
| `cinc` / `cdec` / `crem` | `cinc:<product id>` | `h_cinc`, `h_cdec`, `h_crem` | |
| `cartempty` | `cartempty` | `h_cartempty` | |
| `checkout` | `checkout` | `h_checkout` | see below |
| `paym` **and** `pay` | `paym:<code>:<method>` | `h_paym` | `pay` is the old alias, keep it |
| `chg` | `chg:<code>` | `h_chg` | |
| `sent` | `sent:<code>` | `h_sent` | opens `PaidFromModal` |
| `ordcancel` | `ordcancel:<code>` | `h_ordcancel` | |
| `placed` | `placed:<code>` | `h_placed` | opens `TargetOrderModal` |
| `repl` | `repl:<code>` | `h_repl` | |
| `refund` | `refund:<code>` | `h_refund` | |
| `order` | `order:<code>` | `h_order` | old "View order" links: ephemeral order card |
| `ordref` | `ordref:<code>` | `h_ordref` | redraw |
| `browse_store` | `browse_store` | `h_browse_store` | now answers with an ephemeral `home_view` (Phase 1) |
| `alerts` | `alerts` | `h_alerts` | toggles the Drop Alerts role |

`h_checkout` (Phase 1 + Phase 3):

1. `await inter.response.defer()` straight away. Creating a thread can take longer than the 3 seconds Discord allows.
2. `thread = await threads.get_or_create_thread(member)` (this is the only place a thread gets created).
3. `order, problem = buyer_logic.checkout(member.id, thread.id)`. On a problem, `edit_original_response(view=cart_view(..., problem))`.
4. Send `order_view` in the thread, save `order_msg_id` (`repo.update_order` in a transaction).
5. `edit_original_response` with the "✅ Order placed" card and a link to the message.
6. `await cards.refresh_queue_card(order)`; if the order is already `paid` (credit), `ping_staff(..., "paid with store credit – please send the login.")`.

### `buyer/modals.py`

`SearchModal`, `PaidFromModal`, `TargetOrderModal`, same fields and titles as today. Each `on_submit` sets the interaction id, logs the user, order code and field values, then calls one logic function. `PaidFromModal` pings staff after `payment_sent`.

### `buyer/commands.py`

`/shop`, `/search query`, `/cart`, `/checkout`, `/orders`, `/order code`, `/credits`, with the same names, options and descriptions as `backend/buyer.py`. `/shop` now answers with the ephemeral home screen.

**Done when** (on the test server, with the dev database)

- [ ] Browse, search, add, change quantities, remove and empty the cart: all screens are ephemeral and no channel or thread is created.
- [ ] Check out: one private thread `orders-<name>-<id>` appears under `#my-orders`, with the order card in it. A second test account can't see it.
- [ ] Double-click **Check out** fast: exactly one thread and one order.
- [ ] Pick a method, change it, press I've sent the payment, fill the modal.
- [ ] Cancel an unpaid order: the wins are back in the store within 10 seconds.

## Step 12: staff buttons, modals, commands and setup

### `staff/buttons.py`: the HANDLERS table

| Prefix | custom\_id | Handler |
| --- | --- | --- |
| `sverify` | `sverify:<code>` | `h_sverify` |
| `sreject` | `sreject:<code>` | `h_sreject` |
| `scancel` | `scancel:<code>` | `h_scancel` |
| `slogin` | `slogin:<code>` | `h_slogin` (opens `LoginModal`) |
| `stcancel` | `stcancel:<code>` | `h_stcancel` |
| `sbuyerfail` | `sbuyerfail:<code>` | `h_sbuyerfail` |
| `srefunded` | `srefunded:<code>` | `h_srefunded` |
| `sdone` | `sdone:<code>` | `h_sdone` (now refused unless `login_sent`, `ordered` or `shipped`) |

Each starts with a staff check (`is_staff`, moved to `shared/ui.py` or a small `shared/perms.py`) and sends the same buyer pings as today.

### `staff/modals.py`: `LoginModal`

Same pre-filled text as today. `on_submit`: `staff_logic.send_login(...)`, then send `login_view` in the order thread with `AllowedMentions(users=True)`. Log `login sent order=SH-... accounts=2`. **Never log `self.details.value`.**

### `staff/commands.py`

Same names and options as today: `/product add|edit|remove|list`, `/import wins|orders`, `/drop`, `/credit`, `/setup`. Add:

| Command | Who | Does |
| --- | --- | --- |
| `/debug order code:` | staff | prints `events_for_order(code)` in time order, ephemeral |
| `/sync` | admin | `await bot.tree.sync(guild=GUILD)`, logs it |
| `/migrate-shops` | admin | for each old shop channel with no open order: create the buyer's thread, `set_shop`, delete the channel. Reports what it did and what it skipped. |
| `/cleanup-shops` | admin | lists channels in the YOUR ORDERS category whose id isn't in `shop_channels`, for you to check and delete by hand |

### `staff/setup.py`

Port `run_setup` and its helpers. For `#my-orders`:

- `@everyone`: `view_channel=True, send_messages=False, send_messages_in_threads=True, create_public_threads=False, create_private_threads=False`.
- Staff role: `manage_threads=True` (sees every private thread).
- Bot: `create_private_threads=True, manage_threads=True, send_messages_in_threads=True`.

`/setup` still never deletes channels. Delete `🏆┃success` by hand after the release.

**Done when**

- [ ] Staff: Not found, then Verify payment, then Send login. The login card appears in the buyer's thread.
- [ ] Mark complete on an unpaid order says "This order can't be completed yet."
- [ ] Target cancelled → New account, twice, then a third cancel goes to refund. Mark refunded returns any credit used.
- [ ] Buyer's fault gives store credit, and the next checkout uses it.
- [ ] `/import wins` and `/import orders` with real CSV files work and the summaries match the old bot.
- [ ] `/drop` pings once; a second `/drop` within 30 minutes doesn't.
- [ ] `/setup` run twice edits the info posts instead of posting new ones.
- [ ] `/debug order` shows the full history of a test order from checkout to complete.

## Step 13: logging check

Go through the "Logging and debugging" table of the rewrite guide one row at a time and click the matching thing on the test server. Then:

```bash
grep -c "click user=" logs/raffler.log                      # one per click
grep "<the test bot token>" logs/raffler.log                # nothing
grep -i "password" logs/raffler.log                         # nothing but field names
grep -E "[a-z0-9.]{6,}@gmail\.com" logs/raffler.log         # nothing: emails are masked
```

**Done when**

- [ ] Every row in the guide's logging table has a matching line.
- [ ] All four greps give the expected result.

## Step 14: old orders and old buttons

Before switching, prove the new bot handles what the old one left behind. On the test server:

1. Run the **old** bot (`python backend/bot.py`) with the test token and a fresh test database. Create orders in `awaiting_payment`, `payment_sent`, `paid` and `login_sent`, each with a shop channel and queue card.
2. Stop it and start the new bot on the **same database file**.
3. Press buttons on the old order cards and queue cards: every one must work, and the card must redraw in the old shop channel.
4. Run `/migrate-shops`: channels with open orders are skipped, the rest become threads.

**Done when**

- [ ] Every button on every old card works.
- [ ] `/migrate-shops` leaves channels with open orders alone.

## Step 15: performance check

- [ ] Ten fast "Add" clicks and three checkouts in a row produce at most two stock card edits (count `post_or_edit key=stock` lines in the log).
- [ ] An order in a thread archived for 7 days still updates when staff press a button (archive one by hand to test).
- [ ] `/import wins` with a 500-row CSV finishes in under 2 seconds (log the time).

## Step 16: full test pass

Run the whole "Manual run on the test server" checklist from the rewrite guide, except the Gmail code line, plus `pytest`. Fix and re-run until everything passes. Then merge `rewrite` into `main` and tag it `v2.0-rc1`.

## Step 17: switch the live server to the new bot

Do this at a quiet time.

1. Finish any order that is `payment_sent` or `paid`.
2. Stop the old bot.
3. `mkdir -p backups && cp raffler.db backups/raffler-$(date +%Y-%m-%d-%H%M).db`
4. `git pull`, activate the venv, `pip install -r requirements.txt`.
5. Point the live `.env` at the live token, guild and `DB_PATH=raffler.db`. Add `LOG_LEVEL=INFO`.
6. Start with `python -m raffler --sync`. Watch `logs/raffler.log` for `migration applied` lines and any `ERROR`.
7. Run `/setup`. It adds `#my-orders` and the new permissions and updates the info posts.
8. Click through home, store and one old order card.
9. Delete the `🏆┃success` channel by hand.
10. Over the next days, run `/migrate-shops` until no old shop channels are left, then `/cleanup-shops`.
11. Update the service (systemd or your host) to run `python -m raffler` instead of `python backend/bot.py`.
12. Update `README.md`: run command, "private order threads" instead of "private shop channels", no success channel, `/sync`, `/debug order`.
13. Tag the release: `git tag v2.0 && git push --tags`.
14. Set up the nightly backup (keep 14 days), for example a cron line:
    `0 4 * * * cp /path/raffler.db /path/backups/raffler-$(date +\%F).db && find /path/backups -mtime +14 -delete`

If something breaks, follow "If something breaks" in the rewrite guide: stop, restore the backup only if no new orders came in, start `backend/bot.py` from the previous tag.

After a week without problems, delete `backend/` in its own commit.

---

# Part B: new features

Each step is its own branch, pull request, release and tag (`v2.1`, `v2.2`, `v2.3`). Each follows the same rollout as Step 17, without the `/migrate-shops` part.

## Step 18: forum order queue (Phase 8)

> **Built** (ahead of Step 17, on the test server). Differences from the plan below: a seventh tag, **Ship**, for paid in-hand orders; reminders are remembered per order *and* step (`remind:<code>:<status>`), so an order can be reminded once for Verify payment and once for Send login; the reminder delay is `QUEUE_REMIND_MINUTES` in `config.py`. If a server can't make forums, `/setup` keeps a text `#order-queue` instead. **One post per buyer, not per order:** the post is titled `display name · @username · user id` (so the forum search finds the buyer), starts with a buyer header, and holds a staff card for each of their orders. Its tags are the steps all their open orders wait on (most urgent first, at most 5); it is archived when none are open and reopened by their next order. The post is saved as `qpost:<user_id>` in settings.

1. **Migration** `005_queue_forum.sql`: `ALTER TABLE orders ADD COLUMN queue_thread_id INTEGER;`
2. **Setup** (`staff/setup.py`): create `📋┃order-queue` as a forum with `guild.create_forum(name, category=..., overwrites=hidden_ow, available_tags=[ForumTag(name=...) ...])` and the six tags (`Verify payment`, `Send login`, `Waiting on buyer`, `Target cancelled`, `Refund`, `Done`). Save the forum as `ch:queue_forum` and each tag as `tag:verify`, `tag:login`, `tag:waiting`, `tag:tcancel`, `tag:refund`, `tag:done`. **Keep `ch:queue`** pointing at the old text channel, so old cards still refresh there. Rename the old channel to `📋┃order-queue-old`.
3. **Status → tag map** in `shared/orders.py`:

   | Status | Tag |
   | --- | --- |
   | `payment_sent` | Verify payment |
   | `paid` | Send login |
   | `awaiting_payment`, `login_sent`, `ordered`, `shipped` | Waiting on buyer |
   | `target_cancelled` | Target cancelled |
   | `refund_requested` | Refund |
   | `complete`, `refunded`, `credited`, `cancelled`, `expired` | Done |

4. **Queue cards** (`shared/cards.py`): `refresh_queue_card(o)`:
   - Old order with `queue_msg_id` and no `queue_thread_id`: edit in the old channel as before.
   - No post yet and status is `awaiting_payment`: do nothing (unpaid orders never reach the queue).
   - No post yet otherwise: `forum.create_thread(name=f"{code} · {money} · {items}", view=staff_view(o), applied_tags=[tag])`; save `queue_thread_id` and the first message id as `queue_msg_id`.
   - Post exists: unarchive, edit the first message, set `applied_tags`. If the status is finished, then `edit(archived=True, locked=True)`.
   - Call `stock.mark_dirty("queue_summary")` every time.
5. **Pings**: `ping_staff` posts inside the order's post, mentioning the Staff role only for statuses that need action (`payment_sent`, `paid`, `refund_requested`).
6. **Summary post**: a forum post `Queue summary`, pinned with `thread.edit(pinned=True)`, saved as `thread:queue_summary`. Its first message shows the counts and oldest wait per tag, with a **Next** button (`snext`). The 10-second loop redraws it when `queue_summary` is dirty.
7. **Next button**: `h_snext` in `staff/buttons.py` finds the oldest order in `payment_sent`, `paid` or `refund_requested` (a new repo function, `oldest_waiting()`), and answers with its `staff_view`, ephemeral.
8. **Reminders**: in `housekeeping`, ping once when an order has waited over 30 minutes in Verify payment or Send login. Remember who was pinged in settings (`remind:<code>`) so a restart doesn't ping twice.
9. **`/queue`** (staff): ephemeral list of open orders, oldest first, with a link to each post.

**Done when**: the five checks under Phase 8 in the rewrite guide pass.

## Step 19: two sellers and payment switching (Phase 9)

Build in two releases, as the guide suggests.

### 19a: payment switching

> **Built** (items 1–6). Commands are `/payment use`, `/payment edit` (type `none` to remove a handle) and `/payment list`; there is no separate `/seller` group yet. The switch button is a "💳 Payments go to" card under the pinned Queue summary, with one **Switch to …** button per other seller. The staff card shows **Pays to**. Item 7 (`/store status`) and all of 19b are **not built yet**.

1. **Migration** `006_sellers.py`: create the `sellers` table from the guide. Insert `SELLER_1_*` and `SELLER_2_*` from `.env` (skip a seller with no name). Add `seller_id` to `wins` and `orders` (check `PRAGMA table_info` first) and set every existing row to the seller named in `DEFAULT_SELLER`. Save `seller:current` (id) and `seller:since` (now) in settings.
2. **Repo**: `sellers()`, `get_seller(id)`, `seller_by_name(name)`, `update_seller(id, **fields)`, `insert_seller(...)`.
3. **Checkout** saves `seller_id = seller:current` on the order.
4. **Order card**: the payment buttons and handle come from the order's seller, not `config.PAYMENT_METHODS`. Only methods with a handle get a button. The `paym:<code>:<method>` custom\_id doesn't change.
5. **Commands** (staff): `/payment use seller:` (autocomplete), `/payment edit seller: paypal: venmo: zelle: cashapp:`, `/seller add|edit|list`. Each writes an `events` row (`payment_switch`, `seller_edit`) with `order_code` NULL.
6. **Button**: the queue summary shows "Payments go to: Kiet" and a **Switch to King** button (`spayswitch:<seller id>`).
7. **`/store status`**: `staff_logic.store_status()` returns plain data (current seller, session since, orders and fees since then, stock table, needs attention); `staff/views.py` draws it like the example in the guide, with Refresh (`sstatus`), Switch payments and Next order buttons. It replaces `/product list`; keep `/product list` working, pointing at the same card, so the name doesn't break.

### 19b: stock tagged by seller

1. `/import wins` and `/product add` get a `seller` option (default: current seller); new wins get `seller_id`.
2. Checkout (`buyer/logic.py`): if one seller can fill the whole cart, use that seller, preferring the soonest-expiring wins. Otherwise split the cart into one order per seller, each with its own card and payment step. `allocate()` gets a `seller_id` filter.
3. `new_account` takes replacements from the same seller first.
4. Forum posts get a seller tag; the summary shows counts per seller; **Next** gets a seller filter (`snext:<seller id>`).
5. `/sales period:` shows completed orders, fees, refunds, credit used, and "credit to settle" per seller.
6. Tests: one-seller cart, split cart, replacement from the same seller, sales totals.

**Done when**: the checks under Phase 9 in the rewrite guide pass, including the two `/store status` checks.

## Step 20: sign-in codes from Gmail (Phase 7)

> **Built.** Win accounts are iCloud Hide My Email addresses that forward to one Gmail. Hide My Email rewrites the sender, so codes are matched by **subject** (`…to sign in to your Target.com account`, code in the subject) and the **To** address, not by sender; `CODE_SENDER` is gone. Instead of one Gmail login per button press, `shared/mail_codes.py` keeps **one IMAP connection** (read-only, headers only, new messages only by UID), checked every 5 s while any order is in `login_sent`; simultaneous presses share one check. The newest code per account wins by Date, then by Gmail UID, so a slow older code never replaces a newer one. The **Get sign-in code** button is on the login card and the order card, only when `MAIL_USER` and `MAIL_APP_PASSWORD` are set.

Answer the two open questions in the guide first (Target's sender address and code length; one inbox or several). Save one real code email in `tests/fixtures/` with the code changed.

1. Create a separate Gmail for the win accounts, turn on 2-Step Verification, create an app password, fill the `MAIL_*` and `CODE_*` settings.
2. `shared/mail_codes.py`: `async def find_code(emails, since) -> Code | None`, using the standard `imaplib` inside `asyncio.to_thread()`. Search `(FROM "<sender>" TO "<email>" SINCE <date>)`, check the `Date` header against the 15-minute window, newest first, extract with `CODE_REGEX`. Split the parsing into a pure function and test it against the saved email.
3. `staff/views.py`: the login card gets a **Get sign-in code** button, `code:<order code>`.
4. `buyer/buttons.py`: `h_code` checks the buyer owns the order, the status is `login_sent` and `now < login_deadline`; rate-limits to one fetch per 20 seconds and 15 per order (in memory); replies ephemeral with the masked email, the code and how long ago it was sent.
5. Log each request (order, buyer, masked email, found or not, Gmail time) and write an `events` row `code_fetched`. Never log the code or the password.

**Done when**: the four checks under Phase 7 in the rewrite guide pass.

## Step 21: find payments in email (later)

Not part of the rebuild. Start it only after Step 20 is live, because it reuses Step 20's Gmail code.

**Goal:** the bot finds the buyer's payment for staff, so they don't have to search PayPal, Venmo, Cash App and Zelle by hand. **Staff still press Verify.** The bot only adds "payment found" to the staff card; it never verifies an order on its own, because emails can be faked and this is real money.

**Why email and not the payment apps:** Venmo, Cash App and Zelle have no public API for personal accounts, and PayPal's API needs a Business account. Never give the bot a payment app password and never use unofficial API scripts: they break, can get the account locked, and put the money at risk if the server is compromised. Every app already emails each payment received, and reading that inbox needs only a read-only app password.

**Do now, before this step:** add a line to the payment instructions on the order card: "Put your order code **SH-XXXXXXXX** in the payment note." It costs nothing and makes matching by hand faster too.

**Open questions to answer first**

- Which inbox gets each seller's payment emails (one per seller after Step 19)? Forward them all to the bot's Gmail, or give the bot one app password per inbox?
- Save one real email from each app in `tests/fixtures/payments/` with the name and amount changed, to learn the exact sender address and layout.
- Does each app's email include the payment note? If not, match on amount, sender name and time only.

**Build**

1. **Migration** (next free number): `payment_matches` table: `id`, `order_code`, `app`, `amount_cents`, `sender`, `note`, `email_at`, `message_id` (UNIQUE, so one email never matches twice), `found_at`.
2. `shared/payment_mail.py`:
   - `parse(app, raw_email) -> Payment | None`: a pure function per app that reads amount, sender name or handle, note and time. Test it against the saved emails.
   - Trust an email only if Gmail's `Authentication-Results` header shows **DKIM pass** for the app's real domain (`paypal.com`, `venmo.com`, `cash.app`/`square.com`, the bank for Zelle). Drop anything else and log it.
   - `async def scan(since)`: the same `imaplib` + `asyncio.to_thread()` pattern as Step 20.
3. **Matching** for each order in `payment_sent`:
   - Strong match: the order code is in the note **and** the amount equals `due_cents`.
   - Weak match: no code, but the amount equals `due_cents`, the sender matches `paid_from`, and it arrived after the order was created.
   - A payment that fits two orders, or an amount that differs, is shown to staff as "check by hand", never as a match.
4. **Loop** in `bot.py`: scan every 2 minutes while any order is in `payment_sent`, otherwise do nothing.
5. **Staff card**: add one line, "✅ Payment found: $15.00 from @buyer on Venmo, 2 min ago (code in note)", or "⚠️ Possible payment, check by hand". The **Verify** and **Reject** buttons don't change, and `verify` still goes through `orders.transition()`.
6. **Logging**: log each match (order, app, amount, strong or weak); write an `events` row `payment_found`. Never log full emails or the app password; mask sender emails with `util.mask_email()`.

**Done when**

- [ ] Each saved email parses to the right amount, sender and note.
- [ ] An email that fails DKIM is ignored.
- [ ] A payment with the code in the note marks the right order as found; staff still have to press Verify.
- [ ] The same email never matches two orders, and an amount that doesn't fit is shown as "check by hand".
- [ ] With no orders waiting for verification, the bot doesn't log in to Gmail.

**Also consider:** personal Venmo, Cash App and PayPal accounts are meant for payments between friends. Regular sales on them can get an account flagged or limited. If sales grow, business or seller profiles are safer, and a PayPal Business account would allow an exact check through its API instead of email.

---

## Quick reference

**Build order**

| Step | Builds | Guide phase |
| --- | --- | --- |
| 0 | Branch, test server, venv, requirements | How to work |
| 1 | Config, logging, `__main__` | Logging and debugging |
| 2 | Connection, migrations, models, repo, tests | 2, 4 |
| 3 | `orders.transition()` and tests | 3, 5 |
| 4 | Stock rules, dirty flag | 2 |
| 5 | Buyer logic and tests | 3, 6 |
| 6 | Staff logic, importer and tests | 2, 6 |
| 7 | UI building blocks | 6 |
| 8 | Views and texts | 1, 6 |
| 9 | Threads, cards | 1, 2, 3 |
| 10 | Bot class, router, loops | 2, 6 |
| 11 | Buyer buttons, modals, commands | 1, 3 |
| 12 | Staff buttons, modals, commands, setup | 1, 3 |
| 13–16 | Logging, old buttons, performance and full test pass | Testing |
| 17 | Switch the live server | Rollout |
| 18 | Forum queue | 8 |
| 19 | Sellers and payment switching | 9 |
| 20 | Gmail sign-in codes | 7 |
| 21 | Find payments in email (later) | – |

**Rules to check in every pull request**

- No SQL outside `shared/db/`.
- No `import discord` in `buyer/logic.py`, `staff/logic.py`, `shared/orders.py`, `shared/stock.py`, `shared/util.py`.
- `buyer/` and `staff/` don't import each other; only `bot.py` imports both.
- Every status change goes through `orders.transition()`.
- No `await` inside `with db.transaction():`.
- Every new button, command and modal logs one line; no tokens, passwords, codes or full emails in the log.
- No custom\_id prefix, command name or settings key removed or renamed.
- `pytest` passes and the step's **Done when** list is ticked.
