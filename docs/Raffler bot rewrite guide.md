# Raffler bot rewrite guide

Dec 17, 2026 · @King

## Goals and ground rules

The rewrite has three goals: remove the 50-channel limit, keep the bot fast as the server grows, and split the code so each file has one job. It happens in six phases. The bot keeps working after every phase, so you can stop at any point.

**What the rewrite fixes**

- Every buyer gets a text channel, and Discord allows only 50 per category and 500 per server.
- The live stock card is edited after almost every click, which runs into Discord rate limits once many people shop at the same time.
- `common.py` (659 lines) mixes the Discord client, SQL, business rules and screen layouts, so a small change touches many places.
- Order status rules live in each button handler, which is how `h_sdone` lets staff complete an unpaid order.
- There are no tests, so every change has to be checked by clicking through Discord.

**What must not break**

1. **Button custom\_ids.** Buttons already posted in Discord keep their old ids (`add:12:0`, `sverify:SH-AB12CD34` and so on). Keep every prefix in the `HANDLERS` tables, including the old `pay` alias.
2. **The database.** `raffler.db` holds real products, orders and store credit. Every schema change is a migration that upgrades the existing file. Nothing is dropped or recreated.
3. **Slash command names and options.** Staff and buyers already know `/import wins`, `/product edit` and the rest.
4. **Message ids in settings.** The `msg:*`, `ch:*` and `cat:*` keys point at the live info posts, channels and categories that `/setup` edits.

**How to work**

- One phase per git branch and pull request. Merge only after the test checklist passes.
- Back up `raffler.db` before running a new version.
- Use a second Discord server with its own bot token for testing, never the live server.

## Folder layout: one place per feature

The code is split by who uses it. All buyer logic lives in `buyer/logic.py`, all staff logic in `staff/logic.py`, and `bot.py` only starts the bot. Inside each side, slash commands, buttons, screens and rules each get their own file, so you always know where to look.

```
raffler/
  __main__.py            start with: python -m raffler
  bot.py                 bot only: start-up, load buyer + staff, button router, background loops
  config.py              settings from .env
  logging_setup.py       log file, format, interaction id (see Logging and debugging)

  buyer/
    logic.py             ALL buyer rules: cart, limits, checkout, pay, cancel, replacement, refund request
    commands.py          buyer slash commands: /shop /search /cart /checkout /orders /order /credits
    buttons.py           buyer button handlers + HANDLERS table (old custom_ids kept)
    views.py             buyer screens: home, store, cart, orders, help, order card
    modals.py            search, paid-from, Target order number

  staff/
    logic.py             ALL staff rules: verify, reject, send login, complete, Target cancel, credit, refunds
    commands.py          staff slash commands: /product /import /drop /credit /setup /debug /sync
    buttons.py           staff button handlers + HANDLERS table
    views.py             staff queue card, login card, info pages
    modals.py            send login
    importer.py          CSV parsing for /import wins and /import orders
    setup.py             builds roles, categories, channels (/setup)
    texts.py             wording of every info page

  shared/
    db/                  repo.py (all SQL), migrations/, schema_version
    orders.py            order state machine, used by both sides (Phase 5)
    stock.py             live products, allocation, stock card dirty flag
    cards.py             redraw order card, queue card, stock card
    threads.py           private order threads (Phase 1)
    mail_codes.py        Gmail sign-in codes (Phase 7)
    ui.py                building blocks: card, row, btn, nav, money, ts

tests/
  test_buyer_logic.py
  test_staff_logic.py
  test_orders.py
  test_importer.py
```

**Rules for where code goes**

| Kind of code | Goes in | Never in |
| --- | --- | --- |
| A business rule (“limit 3 per person”, “only paid orders get a login”) | `buyer/logic.py`, `staff/logic.py` or `shared/orders.py` | commands, buttons, views |
| A slash command | That side’s `commands.py` | `bot.py` |
| A button click | That side’s `buttons.py` | `bot.py` |
| A screen or card layout | That side’s `views.py` | logic files |
| SQL | `shared/db/repo.py` | anywhere else |
| Sending or editing Discord messages | `buttons.py`, `commands.py`, `shared/cards.py` | logic files |

**Who imports whom**

- `bot.py` imports `buyer` and `staff`. Nothing imports `bot.py`.
- `buyer` and `staff` import `shared`. They never import each other. Anything both need goes in `shared`.
- Logic files don’t import `discord`. They take plain values (user id, order code) and return results, so tests can run them without Discord.
- Commands and buttons stay thin: check who is asking, call one logic function, log, then redraw the screen.

## Logging and debugging

Every feature and every input is logged, so any problem can be traced later from the logs alone. Logging has two parts: a **log file** for debugging and an **events table** in the database that keeps a permanent history of each order. This is a rule for every phase. New code without logging doesn’t get merged.

**What gets logged**

| Source | Logged at | What the line holds |
| --- | --- | --- |
| Every button click | Router in `bot.py` | user id, custom\_id, channel id, interaction id |
| Every slash command | Command error and completion hooks | user id, command name, all options |
| Every modal submit | The modal’s `on_submit` | user id, order code, field values (passwords masked) |
| CSV imports | `importer.py` | file name and size, row counts, and each skipped row with its row number and reason |
| Order status changes | `orders.transition()` | order code, old status, new status, who did it |
| Stock and credit changes | `repo.py` | win ids moved, product id, credit before and after |
| Discord API errors | `shared/cards.py` and the router | the call that failed, HTTP status, error text |
| Background loop | `housekeeping` | orders expired, whether the stock card was redrawn, run time |

**Log file setup** (`raffler/logging_setup.py`)

- One logger per module: `log = logging.getLogger("raffler.buyer")`, `raffler.staff`, `raffler.import` and so on.
- Write to `logs/raffler.log` with a `RotatingFileHandler` (5 MB per file, 10 files kept), and to the console.
- Line format: `time level logger [interaction id] message key=value ...`. The key=value style makes lines easy to search, for example `grep "order=SH-AB12CD34" logs/raffler.log`.
- Set the level with `LOG_LEVEL` in `.env`. Use `INFO` normally and `DEBUG` while hunting a bug. Skipped CSV rows log at `DEBUG`, and the totals log at `INFO`.
- Store the interaction id in a `contextvars.ContextVar` at the top of the router, and add it to every line with a `logging.Filter`. All lines from one click then share one id.

**Events table** (added by a migration in Phase 4)

```sql
CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at INTEGER NOT NULL,
    actor_id INTEGER,          -- Discord user id, NULL for the bot itself
    order_code TEXT,
    action TEXT NOT NULL,      -- e.g. verify_payment, import_orders, credit_add
    from_status TEXT,
    to_status TEXT,
    data TEXT                  -- JSON with the details
);
CREATE INDEX events_order ON events(order_code, at);
```

`orders.transition()` writes one row for every status change, in the same transaction as the change. Add a staff command `/debug order code:<code>` that prints that order’s events in time order. It answers “what happened to this order?” without opening the server.

**Never log**

- The bot token or anything else from `.env`.
- Login passwords from `LoginModal`. Log the order code and the number of accounts sent, not the text.
- Full account emails. Mask them with a helper: `kietn***@gmail.com`.

**Done when**

- [ ] Clicking any button writes one line with the interaction id.
- [ ] Importing a CSV with a broken row logs the row number and the reason.
- [ ] `/debug order` shows the full history of a test order, from checkout to complete.
- [ ] Searching the log for a password or the token finds nothing.

## Phase 1: private threads instead of shop channels

Each buyer gets a private thread inside one `#my-orders` channel instead of their own text channel. Threads don’t count toward the 50-per-category or 500-per-server channel limits. Discord allows about 1,000 active threads per server, and archived threads don’t count, so in practice there is no cap.

**What moves where**

| Screen | Now | After Phase 1 |
| --- | --- | --- |
| Home, store, search, cart | Buyer’s shop channel | Ephemeral messages (only the buyer sees them) |
| Order card, login card, pings | Buyer’s shop channel | The buyer’s private thread |
| Staff order queue | `#order-queue` | No change |

**Steps**

1. In `texts.LAYOUT`, change the `"orders"` category to hold one channel: `("🎫┃my-orders", "orders", "Your private order threads")`. Everyone can view it, but only the bot can post at the top level (`send_messages=False`, `send_messages_in_threads=True`).
2. Give the Staff role **Manage Threads** on `#my-orders`. That lets staff see every private thread without being added to each one.
3. Give the bot **Create Private Threads** and **Manage Threads** on that channel.
4. Rewrite `get_or_create_shop()` in `common.py`:
   - Look up the saved id in `shop_channels`. If `guild.get_thread(id)` finds nothing, try `guild.fetch_channel(id)`, which also finds archived threads.
   - Otherwise call `parent.create_thread(name=f"orders-{slug}", type=discord.ChannelType.private_thread, invitable=False, auto_archive_duration=10080)`, then `thread.add_user(member)`.
   - Save the thread id in `shop_channels.channel_id`. The table keeps its name; only the meaning of the id changes.
5. Before editing a card in a thread, unarchive it: `if thread.archived: await thread.edit(archived=False)`. Discord refuses edits to messages in archived threads. Put this in `order_channel()` so every card refresh gets it.
6. Change `h_browse_store` and `/shop` to answer with `home_view` as an ephemeral message, instead of sending a link to a channel.
7. In `show()`, drop the `own_shop_channel_id` check. Every store, cart and home screen is ephemeral.
8. In `h_checkout`, create the thread only when an order is placed. Browsing creates nothing.

**Server layout changes**

- Remove the `🏆┃success` channel from the COMMUNITY category. Buyer feedback already goes in `⭐┃vouches`, so success is a duplicate. Delete its line from `LAYOUT` in `staff/texts.py` and from the README.
- `/setup` never deletes channels, so delete the existing success channel by hand in Discord after the release.

**Existing buyers**

Old shop channels keep working, because `order_channel()` still finds them by id. Add a one-off admin command, `/migrate-shops`, that does three things for each old channel with no open order: create the buyer’s thread, update `shop_channels`, and delete the old channel. Leave channels with open orders until those orders finish.

**Done when**

- [ ] A new buyer can browse, add to cart and check out without any channel being created.
- [ ] The order card appears in a private thread that other buyers can’t see.
- [ ] Staff can open the thread from the queue card’s link.
- [ ] An order in a thread archived for 7 days still updates when staff press a button.

## Phase 2: performance fixes

Five small changes remove the slow spots that get worse as the server grows. Each one is a few lines, and none of them changes what buyers see.

**1. Redraw the stock card at most every 10 seconds**

Today `refresh_stock()` runs after adds, checkouts, cancels and imports. Each run makes two API calls, and Discord allows about 5 edits per 5 seconds in one channel.

- Replace each `await refresh_stock()` with `mark_stock_dirty()`, which only sets a flag.
- Add a `tasks.loop(seconds=10)` that redraws the card only when the flag is set, then clears it.
- In `post_or_edit`, edit with `channel.get_partial_message(mid).edit(view=...)` instead of `fetch_message` followed by `edit`. That’s one API call instead of two.
- Drop `stock_signature()`. The dirty flag replaces it.

**2. Add the missing indexes and turn on WAL**

Add these to the schema (they’re safe to run on the existing database):

```sql
CREATE INDEX IF NOT EXISTS wins_order    ON wins(order_code);
CREATE INDEX IF NOT EXISTS orders_user   ON orders(user_id, created_at);
CREATE INDEX IF NOT EXISTS orders_hold   ON orders(status, hold_until);
CREATE INDEX IF NOT EXISTS items_order   ON order_items(order_code);
CREATE INDEX IF NOT EXISTS items_product ON order_items(product_id);
```

In `db.init()`, after connecting, run `PRAGMA journal_mode=WAL` and `PRAGMA foreign_keys=ON`. WAL lets reads continue while a write is in progress.

**3. Cache settings in memory**

`channel_for` and `mention_for` read the `settings` table on every call. Load all settings into a dictionary at startup. `set_setting` updates both the dictionary and the table.

**4. Look up products once per CSV import**

`importer.find_product` loads every product for every CSV row. Build a `{normalized name: product}` dictionary once at the start of `import_wins` and `import_orders`, and add new products to it as they’re created.

**5. Sync slash commands once, not on every reconnect**

`on_ready` runs on every reconnect, and `tree.sync()` is heavily rate-limited. Move the sync to `setup_hook`, which runs once at startup. Phase 6 replaces this with an admin `/sync` command.

**Done when**

- [ ] Ten fast “Add” clicks produce at most two stock card edits.
- [ ] `EXPLAIN QUERY PLAN SELECT * FROM wins WHERE order_code='X'` shows `USING INDEX wins_order`.
- [ ] Restarting the bot or losing the connection doesn’t log a command sync more than once.

## Phase 3: bug fixes

Three bugs can leave orders or stock in a wrong state today. Fix them before the bigger restructure, so the new code starts from correct behaviour.

| Bug | Where | What goes wrong | Fix |
| --- | --- | --- | --- |
| No status check on Mark complete | `staff.py`, `h_sdone` | Staff can complete an unpaid order. Its wins stay `reserved` and never go back on sale. | Allow only `login_sent`, `ordered` and `shipped`, like the other staff buttons |
| Double shop creation | `common.py`, `get_or_create_shop` | Two fast clicks both create a channel (or thread) before either is saved | A per-user `asyncio.Lock`; check the database again inside the lock |
| Non-atomic writes | `set_status` and `set_wins` callers | Each call commits on its own. A crash between them leaves an order paid but its wins still `reserved`. | Run each step’s writes in one `with db.conn:` block |

**The lock pattern**

```python
_shop_locks: dict[int, asyncio.Lock] = {}

async def get_or_create_shop(member):
    lock = _shop_locks.setdefault(member.id, asyncio.Lock())
    async with lock:
        existing = await find_shop(member)   # checks the database again
        if existing:
            return existing
        return await create_shop(member)
```

Use the same pattern for any handler that does an `await` between reading and writing the same order.

**Why buyers sometimes get two shop channels**

This has been seen on the live server. `get_or_create_shop` checks the database, then waits for Discord to create the channel, and saves the id only after that. A double-click on **Browse store**, or a click during checkout, runs it twice at once. Both runs find nothing saved, both create a channel, and the second overwrites the saved id. The first channel is left behind, still visible to the buyer.

The lock above fixes it. Phase 1 needs the same lock around thread creation. Two more guards:

- Put the buyer’s user id in the channel topic or thread name, such as `orders-alex-123456789`. If the database row is ever lost, the bot can find the existing one instead of making another.
- Add a one-off admin command, `/cleanup-shops`, that lists shop channels in the YOUR ORDERS category whose id isn’t in `shop_channels`. Delete each one after checking it holds no order card for an open order.

**Done when**

- [ ] Pressing Mark complete on an unpaid order gives “This order can’t be completed yet.”
- [ ] Double-clicking Browse store, or Check out, creates exactly one thread and one order.
- [ ] Stopping the bot in the middle of Verify payment never leaves an order `paid` with `reserved` wins (Phase 5 adds a test for this).

## Phase 4: database layer

All SQL moves into shared/`db/repo.py`, and schema changes become numbered migration files. After this phase, no other file contains SQL, so a table change touches one file.

**Numbered migrations**

- Add a table `schema_version(version INTEGER)`.
- Put each change in shared/`db/migrations/NNN_name.sql`: `001_initial.sql` (today’s schema), `002_indexes.sql` (from Phase 2), `003_events.sql` (from Logging and debugging), and so on.
- At startup, `migrations.py` runs every file above the stored version, in order, each in its own transaction, then saves the new version.
- `001_initial.sql` uses `CREATE TABLE IF NOT EXISTS`, so it is safe on the existing `raffler.db`. Move the old `ALTER TABLE` column list and the version 1 `qty` conversion into `002`.
- Never edit a migration after it has run on the live server. Add a new one instead.

**The repo**

Group functions by table. Each one takes plain values and returns a dataclass or a list of dataclasses, not `sqlite3.Row`.

| Group | Example functions |
| --- | --- |
| Products | `get_product(id)`, `find_product_by_name(name)`, `live_products(query=None)`, `update_product(id, **fields)` |
| Wins | `allocate(order_code, product_id, qty, status)`, `set_wins(order_code, from_statuses, to)`, `count_available(product_id)` |
| Orders | `get_order(code)`, `insert_order(...)`, `orders_for_user(user_id, limit)`, `expired_holds(now)` |
| Carts | `cart_lines(user_id)`, `set_cart_qty(user_id, product_id, qty)`, `clear_cart(user_id)` |
| Credit | `get_credit(user_id)`, `add_credit(user_id, cents)` |
| Settings | `get_setting(key)`, `set_setting(key, value)`, both backed by the in-memory cache |
| Events | `add_event(...)`, `events_for_order(code)` |

**Transactions**

Add a helper `db.transaction()`, a context manager that wraps `with conn:`. Repo functions never commit on their own. The caller (the domain layer from Phase 5) opens one transaction per user action. This replaces the current mix of `db.ex` (commits) and `db.conn.execute` (doesn’t).

**Order of work**

1. Write `repo.py` next to the old code.
2. Move callers over one group at a time, running the bot after each group.
3. Delete `db.q`, `db.q1` and `db.ex` when nothing uses them.

**Done when**

- [ ] Searching for `SELECT` or `UPDATE` outside shared/`db/` finds nothing.
- [ ] A copy of the live `raffler.db` upgrades with no errors, and its product, order and credit counts match before and after.

## Phase 5: order state machine

One table in `shared/orders.py` lists every allowed status change, and every button goes through one function, `transition()`. That function checks the move, writes all changes in one transaction, and logs an event. The `h_sdone` bug and others like it become impossible.

*Diagram: Every order moves through one fixed set of steps (order states and the moves between them)*

Staff can also mark an order complete straight from Login sent or Ordered, and Buyer’s fault turns any of those three into store credit. Cancelled covers both hold expiry and cancellation by the buyer or staff.

**The transitions table**

```python
class S(StrEnum):
    AWAITING = "awaiting_payment"; SENT = "payment_sent"; PAID = "paid"
    LOGIN = "login_sent"; ORDERED = "ordered"; SHIPPED = "shipped"
    COMPLETE = "complete"; TCANCEL = "target_cancelled"; REFUND_REQ = "refund_requested"
    REFUNDED = "refunded"; CREDITED = "credited"; EXPIRED = "expired"; CANCELLED = "cancelled"

# action: (allowed from, goes to)
TRANSITIONS = {
    "payment_sent":   ({S.AWAITING}, S.SENT),
    "verify":         ({S.SENT}, S.PAID),
    "reject":         ({S.SENT}, S.AWAITING),
    "send_login":     ({S.PAID}, S.LOGIN),
    "placed":         ({S.LOGIN}, S.ORDERED),
    "shipped":        ({S.LOGIN, S.ORDERED}, S.SHIPPED),
    "complete":       ({S.LOGIN, S.ORDERED, S.SHIPPED}, S.COMPLETE),
    "target_cancel":  ({S.LOGIN, S.ORDERED, S.SHIPPED}, S.TCANCEL),   # or REFUND_REQ when none left
    "buyer_fault":    ({S.LOGIN, S.ORDERED, S.SHIPPED}, S.CREDITED),
    "new_account":    ({S.TCANCEL}, S.PAID),
    "ask_refund":     ({S.TCANCEL}, S.REFUND_REQ),
    "refunded":       ({S.REFUND_REQ}, S.REFUNDED),
    "cancel":         ({S.AWAITING, S.SENT}, S.CANCELLED),
    "expire":         ({S.AWAITING}, S.EXPIRED),
}
```

**What `transition()` does**

1. Load the order. If its status isn’t in the allowed set, raise `NotAllowed` with a message the buttons show to the user.
2. Open one transaction.
3. Run the action’s side effects: move wins (`reserved` to `sold`, back to `available`, or to `cancelled`), add or return credit, allocate replacement accounts.
4. Save the new status and any extra fields (Target order number, tracking, login deadline).
5. Write an `events` row: who, action, old status, new status, details.
6. Commit, log one `INFO` line, and return the updated order. The button then redraws the cards and sends pings.

`buyer/logic.py` and `staff/logic.py` call `transition()` for every status change. They never set `status` themselves.

**Done when**

- [ ] A test tries every action from every status, and only the moves in the table succeed.
- [ ] Each successful move leaves wins, credit and status consistent, checked in the same test.
- [ ] Every move writes exactly one `events` row.

## Phase 6: split into buyer, staff and bot files

This phase moves the code into the folder layout above. `common.py`, `buyer.py` and `staff.py` are emptied file by file, and the bot keeps working after each move.

**Where today’s code goes**

| Today | Moves to |
| --- | --- |
| `bot.py` start-up, `on_interaction`, `housekeeping` | `bot.py` (same job, as a `commands.Bot` subclass) |
| `buyer.py` screens (`store_view`, `cart_view`, `orders_view`, `help_view`) | `buyer/views.py` |
| `buyer.py` `checkout`, `allocate`, cart changes, limits | `buyer/logic.py` |
| `buyer.py` `h_*` handlers and `HANDLERS` | `buyer/buttons.py` |
| `buyer.py` `cmd_*` slash commands | `buyer/commands.py` |
| `buyer.py` modals | `buyer/modals.py` |
| `staff.py` `h_s*` handlers and `HANDLERS` | `staff/buttons.py` |
| `staff.py` `/product`, `/import`, `/drop`, `/credit`, `/setup` | `staff/commands.py` |
| `staff.py` `target_cancel_db`, credit and refund rules | `staff/logic.py` |
| `staff.py` `run_setup` and its helpers | `staff/setup.py` |
| `importer.py`, `texts.py` | `staff/importer.py`, `staff/texts.py` |
| `common.py` `order_view` | `buyer/views.py` |
| `common.py` `staff_view`, `login_view` | `staff/views.py` |
| `common.py` `T`, `card`, `row`, `btn`, `nav`, `money`, `ts` | `shared/ui.py` |
| `common.py` `refresh_*`, `ping_*`, `post_or_edit`, `after_change` | `shared/cards.py` |
| `common.py` `live_products`, `check_limit`, `stock_view` | `shared/stock.py` |
| `common.py` `get_or_create_shop`, `order_channel` | `shared/threads.py` |

**The bot class** (`bot.py`)

```python
class RafflerBot(commands.Bot):
    async def setup_hook(self):
        await self.load_extension("raffler.buyer.commands")
        await self.load_extension("raffler.staff.commands")
        self.handlers = {**buyer_buttons.HANDLERS, **staff_buttons.HANDLERS}
        housekeeping.start()
        stock_redraw.start()
```

- The button router stays as it is today: split the custom\_id on `:`, look up the prefix, call the handler. Add the log line and the interaction id here (see Logging and debugging).
- Keep the check that no prefix appears in both `HANDLERS` tables.
- Commands are synced only by an admin `/sync` command, not at start-up.

**One-off rules for the move**

- Move code without changing what it does. Behaviour changes belong in their own phase.
- After each file moves, start the bot on the test server and click through home, store, cart and checkout.
- Delete `common.py` last, when nothing imports it.

**Done when**

- [ ] `buyer/` and `staff/` never import each other.
- [ ] No file in `buyer/logic.py`, `staff/logic.py` or `shared/orders.py` imports `discord`.
- [ ] Every button posted by the old version still works (test with an old order card).

## Phase 7: sign-in codes from Gmail

Buyers press **Get sign-in code** on their login card, and the bot reads the newest Target code from your Gmail and shows it only to them. This removes the wait for staff to copy codes by hand. The bot only fetches codes for accounts in that buyer’s order, and only while the login window is open.

**How it works**

1. Staff press **Send login** as now. The login card gets a new button, `Get sign-in code` (custom\_id `code:<order code>`).
2. The buyer signs in on Target, and Target emails a code to the account’s address. That address forwards to, or is an alias of, your Gmail.
3. The buyer presses the button. The bot searches Gmail for mail from Target’s sender, sent to one of that order’s account emails in the last 15 minutes, newest first.
4. A regular expression pulls the code out of the email, for example `\b(\d{6})\b`. The bot replies with an ephemeral message: `Your code for kietn***@gmail.com: 123456 (sent 2 min ago)`.
5. If nothing is found, the reply says “No code yet. Press again in 30 seconds.”

**Connecting to Gmail: use IMAP with an app password**

| Option | Setup | Catch |
| --- | --- | --- |
| **IMAP + app password** (recommended) | Turn on 2-Step Verification, create an app password, put it in `.env` | The password can read all mail in that inbox |
| Gmail API with OAuth | Google Cloud project, consent screen, `gmail.readonly` scope | For a personal Gmail in testing mode, the login token expires every 7 days |

Use a **separate Gmail just for the win accounts**, with the accounts forwarding to it, not your personal inbox. Then a leaked app password exposes only Target mail.

**New settings in `.env`**

```
MAIL_IMAP_HOST=imap.gmail.com
MAIL_USER=raffler.codes@gmail.com
MAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx
CODE_SENDER=<Target's sender address>
CODE_REGEX=\b(\d{6})\b
CODE_MAX_AGE_MINUTES=15
```

**Code to write**

- `shared/mail_codes.py` with `async def find_code(emails: list[str], since: int) -> Code | None`. Use `aioimaplib`, or the standard `imaplib` inside `asyncio.to_thread()`, so the bot doesn’t freeze while it waits for Gmail.
- An IMAP search like `(FROM "<CODE_SENDER>" TO "<account email>" SINCE <date>)`. Gmail’s IMAP SINCE works by date only, so check each message’s `Date` header against the 15-minute window too.
- A handler `h_code` in `buyer/buttons.py`. It checks that the user owns the order, that the status is `login_sent`, and that `now() < login_deadline`.
- Limits: one fetch per order every 20 seconds, at most 15 per order. Store the last fetch time in memory; it resets on restart, which is fine.

**Logging** (see Logging and debugging)

- Log every request: order code, buyer id, masked account email, found or not, and how long Gmail took.
- Write an `events` row with action `code_fetched`, so a dispute shows when the buyer got a code.
- **Never log the code itself** or the app password.

**Open questions**

- Which address does Target send sign-in codes from, and how many digits is the code? Save one real code email and use it to set `CODE_SENDER` and `CODE_REGEX`.
- Do all win accounts forward to one inbox, or are there several? Several inboxes need a list of IMAP logins.

**Done when**

- [ ] A test buyer gets the right code within 30 seconds of Target sending it.
- [ ] A different buyer pressing a copied button gets “That’s not your order.”
- [ ] After the login deadline, the button says the window has closed.
- [ ] The log shows each fetch without the code in it.

## Phase 8: a faster staff order queue

`#order-queue` becomes a **forum channel**: each order is one post, tagged with what staff must do next, and finished orders close themselves. Staff open the forum and see only the orders that need them, sorted and filtered by tag, instead of scrolling through every card and ping.

*Diagram: Example: the order queue as a forum, with a Next button (example of the new queue · sample orders)*

You press **Next**, handle the order on the private card, then press Next again. The forum list and tag filters are there when you want to look up a specific order.

**What’s slow today**

- Every order gets a card at checkout, even unpaid ones. Many of those expire, so the channel fills with cards nobody needs to act on.
- Each step sends you back to the channel: verify payment, send login, send the sign-in code, mark complete. Finding the right card means scrolling up and down.
- Each staff ping is a separate message, so the action cards get buried.
- Completed, refunded and cancelled cards stay in the channel forever.

**The new queue**

| Part | How it works |
| --- | --- |
| Forum post per order | Title like `SH-AB12CD34 · $24.00 · 2× Elite Trainer Box`. The first message is the staff card with its buttons, as today. |
| Action tags | `Verify payment`, `Send login`, `Waiting on buyer`, `Target cancelled`, `Refund`, `Done`. The bot swaps the tag on every status change, so you can filter to one step at a time. |
| Next button | The pinned summary has a **Next** button. It shows the oldest order waiting on you as a private card with its action buttons, so you work through the queue without scrolling. |
| Sign-in codes | No staff step. Buyers get the code themselves with the button from Phase 7. |
| Created at payment, not checkout | The post is created when the buyer presses I’ve sent the payment, or straight away for credit-only orders. Unpaid orders never reach the queue. |
| Pings inside the post | Messages like “buyer picked a new account” go inside the order’s post, not the main channel. The Staff role is mentioned only when an action is needed. |
| Finished orders close | On Complete, Refunded, Credited, Cancelled or Expired, the bot sets the `Done` tag and closes and locks the post. It leaves the default view but stays searchable. |
| Live summary | A pinned post, `Queue summary`, shows counts such as `3 to verify · 2 logins to send · 1 refund`, with the oldest waiting time for each. It is redrawn with the same 10-second dirty flag as the stock card. |
| Reminders | The housekeeping loop pings you once if an order waits in `Verify payment` or `Send login` for more than 30 minutes. |
| `/queue` command | An ephemeral list of open orders, oldest first, with a link to each post. Handy on a phone. |

Forum posts are threads, so they don’t count toward the channel limits either.

**Code to write**

- Migration: add `orders.queue_thread_id INTEGER`.
- `staff/setup.py`: create `#order-queue` as a forum with `guild.create_forum(...)` and the six tags. Save each tag id in settings (`tag:verify`, `tag:login` and so on). The old text channel is left alone; archive it by hand once no open order points at it.
- `shared/cards.py`: `refresh_queue_card` creates the post with `forum.create_thread(name=..., view=staff_view(o), applied_tags=[...])` on the first call. Later calls edit the first message and update `applied_tags`. Unarchive before editing, like the order threads in Phase 1.
- `shared/orders.py`: a table that maps each status to its tag. `transition()` marks the queue post for a refresh after every move.
- `staff/buttons.py`: `h_snext` (custom\_id `snext`) finds the oldest order in `payment_sent`, `paid` or `refund_requested` and answers with its staff card, ephemeral. The buttons on that card work the same as in the post.
- Old orders: their cards stay in the old text channel and keep working, because the buttons route by custom\_id.
- If a second staff member joins later, add a Claim button then: a `claimed_by` column and the name on the card.

**Done when**

- [ ] An unpaid order creates no queue post.
- [ ] After Verify payment, the post’s tag changes from `Verify payment` to `Send login` without a new message.
- [ ] Pressing Next shows the oldest order waiting for an action, and pressing it again after handling it shows the next one.
- [ ] A completed order’s post is closed and disappears from the default forum view.
- [ ] The summary counts match `/queue` after a test run of five orders.

## Phase 9: two sellers, one staff account

Every win is tagged with the seller who imported it, and every order belongs to exactly one seller. The buyer sees only that seller’s payment handles, and the staff card shows whose account to check. Because the seller comes from the stock, not from who clicked, sharing one Discord staff account works.

**Switching payments without editing `.env`**

Both of your payment handles are saved in the bot once. Switching who gets paid then takes one click, with no file edit and no restart.

| Way to switch | How |
| --- | --- |
| Button | The pinned Queue summary (Phase 8) shows `Payments go to: Kiet` with a **Switch to Brother** button. |
| Command | `/payment use seller:Brother`, with autocomplete for the names. |
| Change a handle | `/payment edit seller:Kiet venmo:@new-name` updates one handle right away. |

- The switch applies to **new orders only**. Each order saves its seller when it’s placed, so a buyer who is already paying still sees the handles they were given.
- Every switch and edit is logged and written to `events`, so you can see who was being paid at any time.
- This works on its own, before the stock tagging below. Build it first if switching is all you need for now, and add stock tagging later.

**`/store status`: everything on one screen**

Staff type `/store status` to see the store’s current state on one private card. The current session runs from the last payment switch, so it shows what has sold since you or your brother took over.

Example:

```
Store status · Wed Dec 17, 3:40 PM

Payments go to: Kiet  (since 2:10 PM)
  PayPal @KietNguyenX · Venmo @kietcr321 · Zelle -KietNguyen · Cash App $KietNguyen05

This session (since 2:10 PM)
  6 orders · $142.00 in fees · 1 refund ($12.00)

Stock in the store                   left  in orders  next expiry
  #012 Elite Trainer Box    $12.00     8      2        in 3 h
  #015 Booster Bundle       $5.00      14     0        in 5 h
  #018 Surging Sparks ETB   $15.00     1      3        in 45 min  (almost gone)
  Total                                23     5

Needs attention
  2 to verify · 1 login to send · 0 refunds
  #021 Prismatic Collection has no fee, so it's hidden from the store
  3 wins expire within 1 hour
```

- **Stock columns:** “left” is what buyers can still add to a cart. “In orders” is held in unpaid orders or sold and waiting for a login. With stock tagging, each line also shows the split per seller, such as `8 (Kiet 5 · Brother 3)`.
- **Buttons on the card:** Refresh, Switch payments, and Next order (Phase 8).
- **Where it lives:** `staff/commands.py` for the command, `staff/logic.py` for the numbers (one function, `store_status()`, that returns plain data), and `staff/views.py` for the card. It replaces `/product list`, which shows only part of this.
- Each use is logged like every other command.

* [ ] `/store status` numbers match the store screen and the queue after a test run.
* [ ] After a payment switch, “This session” starts again from zero.

**How it works**

1. `/import wins file:... seller:Kiet` tags every imported win with that seller. `/product add` gets the same `seller` option.
2. Buyers see one store. A product’s stock is the total from both sellers, so nothing looks different to them.
3. At checkout, the bot picks the seller who can fill the whole cart, preferring the soonest-expiring wins. If no single seller can, the cart is split into one order per seller. Each order gets its own card and payment step. This should be rare.
4. The order card shows that seller’s PayPal, Venmo, Zelle and Cash App handles.
5. In the staff forum (Phase 8), each post gets a seller tag, such as `Kiet` or `Brother`. The summary shows counts per seller, and **Next** has a seller filter. Each of you verifies only payments to your own accounts.
6. Replacements after a Target cancel come from the same seller’s stock first.

**Database changes** (one migration)

```sql
CREATE TABLE sellers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    paypal TEXT, venmo TEXT, zelle TEXT, cashapp TEXT,
    active INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE wins   ADD COLUMN seller_id INTEGER;
ALTER TABLE orders ADD COLUMN seller_id INTEGER;
```

The migration creates the first seller from today’s `PAYMENT_METHODS` in `.env` and sets every existing win and order to that seller. Payment handles then live in the database, not `.env`. A `/seller add|edit|list` staff command manages them.

**Settling up between you**

- `/sales period:week` shows, for each seller: orders completed, fees received, refunds sent and store credit used.
- Store credit is per buyer, not per seller. If credit earned on one seller’s order is spent on the other seller’s order, the report lists it under “credit to settle”, so you can even it out between you.

**About the shared Discord account**

This plan works with one shared account. Separate accounts with the Staff role are still better: the logs and the `events` table then record which of you pressed each button, which helps when you check a dispute later.

**Other option: take turns**

If you’d rather sell one at a time, use sessions instead. `/session start seller:Kiet` makes only that seller’s stock visible and routes every new order to them. An earlier full write-up of this, `docs/adding-a-second-seller.md`, is still in git history (`git show HEAD:docs/adding-a-second-seller.md`). The stock-tag approach above lets you both sell at the same time, so it’s the recommended one.

**Done when**

- [ ] A cart with only Kiet’s stock creates one order that shows only Kiet’s payment handles.
- [ ] A cart that needs both sellers’ stock creates two orders, each with the right handles.
- [ ] Filtering the queue by seller shows only that seller’s orders.
- [ ] `/sales` totals match the completed test orders for each seller.

## Testing

Every phase passes two checks before merging: automatic tests with `pytest`, and one manual run on the test Discord server. The automatic tests cover the rules, and the manual run covers what Discord shows.

**Automatic tests** (`pytest`, in-memory SQLite, no Discord)

| File | What it checks |
| --- | --- |
| `test_orders.py` | Every allowed move works, every other move is refused, and stock and credit are right after each move |
| `test_buyer_logic.py` | Per-person limits, stock limits, credit applied at checkout, soonest-expiring wins allocated first |
| `test_staff_logic.py` | Target cancel with replacements left and with none left, buyer’s-fault credit, refund returns used credit |
| `test_importer.py` | Loose column names, expired rows, duplicates, bad rows logged with their row number, order events |
| `test_migrations.py` | An old copy of `raffler.db` upgrades to the newest version with all its data |

Add a `tests/conftest.py` fixture that creates a fresh in-memory database with all migrations applied, so each test starts clean.

**Manual run on the test server**

- [ ] `/setup` builds every channel, role and info post, and running it again edits them instead of posting new ones.
- [ ] Buyer: browse, search, add to cart, change quantities, check out. No channel is created.
- [ ] Buyer: pick a payment method, change it, press I’ve sent the payment.
- [ ] Staff: Not found, then Verify payment, then Send login.
- [ ] Buyer: Get sign-in code returns the right code (Phase 7).
- [ ] Buyer: I placed my Target order. Staff: Mark complete.
- [ ] Target cancelled, then New account, twice, then a third cancel goes to refund.
- [ ] Buyer’s fault gives store credit, and the next checkout uses it.
- [ ] An unpaid order expires after the hold time and its wins go back on sale.
- [ ] `/import wins` and `/import orders` with real CSV files from the last week.
- [ ] `/drop` pings once, and a second `/drop` within 30 minutes doesn’t ping.
- [ ] `logs/raffler.log` has one line per click, and `/debug order` shows the test order’s history.

## Rollout

Ship each phase at a quiet time, with a database backup and the previous version ready to restart. A bad release can then be undone in under five minutes.

**Before each release**

1. Check that no order is `payment_sent` or `paid` and waiting on staff, or finish those first.
2. Stop the bot.
3. Copy `raffler.db` to `backups/raffler-YYYY-MM-DD-HHMM.db`.
4. Pull the new version and install requirements.
5. Start the bot and watch `logs/raffler.log` for the migration lines and any `ERROR`.
6. Click through home, store and one order card on the live server.

**If something breaks**

1. Stop the bot.
2. Copy the backup over `raffler.db`. Do this only if a migration ran and no new orders came in. Otherwise keep the new database and fix forward.
3. Check out the previous git tag and start the bot.
4. Use the interaction ids in the log to find the failing click, and write a test that reproduces it before fixing it.

**Keeping it running**

- Run the bot as a service (systemd on a VPS, or your host’s process manager) so it restarts after a crash.
- Back up `raffler.db` every night, and keep 14 days.
- Tag each release in git (`v2.0-phase1`, `v2.0-phase2` and so on), so rolling back is one command.
