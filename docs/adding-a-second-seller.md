# Two sellers, one store

This guide covers how Raffler runs when two owners take turns selling in the same Discord store, and how to
build it.

- **Part 1** explains how it works.
- **Part 2** is the day-to-day command reference.
- **Parts 3–5** are the build, test and launch steps.

## Contents

**Part 1 – How it works**
- [The idea in one minute](#the-idea-in-one-minute)
- [Owners and staff](#owners-and-staff)
- [Sessions: one active seller at a time](#sessions-one-active-seller-at-a-time)
- [Stock belongs to its seller](#stock-belongs-to-its-seller)
- [The life of an account (statuses)](#the-life-of-an-account-statuses)
- [Orders and payments](#orders-and-payments)

**Part 2 – Using it**
- [Running a session](#running-a-session)
- [Command reference](#command-reference)

**Part 3 – Building it**
- [Before you start](#before-you-start)
- [Step 1 – Database](#step-1--database)
- [Step 2 – Sellers, owners and sessions](#step-2--sellers-owners-and-sessions)
- [Step 3 – Tag stock with its seller](#step-3--tag-stock-with-its-seller)
- [Step 4 – The store sells only the active seller's stock](#step-4--the-store-sells-only-the-active-sellers-stock)
- [Step 5 – Orders use their seller's payment details](#step-5--orders-use-their-sellers-payment-details)
- [Step 6 – Order queue and permissions](#step-6--order-queue-and-permissions)
- [Step 7 – `/stock` commands](#step-7--stock-commands)

**Parts 4–5 and appendix**
- [Test checklist](#test-checklist)
- [Going live](#going-live)
- [Later: store credit per seller](#later-store-credit-per-seller)
- [Files touched](#files-touched)

---

# Part 1 – How it works

## The idea in one minute

- Two owners share one store and take turns selling. Each turn is a **session**.
- During a session, the store shows only **that seller's stock**, and every new order is paid into
  **that seller's account**.
- Each account (win) is tagged with the seller who imported it. The tag never changes, so leftovers wait
  for their owner's next session.
- Buyers see one normal store. Nothing about the cart, drops or prices looks different to them.

## Owners and staff

| Role | Who | Can do |
| --- | --- | --- |
| **Owner** | You and your brother: anyone set up as a seller. Server admins (`ADMIN_IDS` or the Discord server owner) also count, so the first setup is possible. | Everything: start and end sessions, manage sellers, set prices, add or remove products and stock, verify payments, refunds, store credit. |
| **Staff** | Helpers with the **Staff** role | Send logins, mark orders complete, import stock, view stock. No money buttons, prices or sessions. |

There's no separate admin. Both owners have the same rights.

## Sessions: one active seller at a time

- **`/seller activate`** starts a seller's session. Only one active seller is stored, so activating one
  **automatically ends the other's session**. You never need to remember to turn the other one off.
- **`/seller deactivate`** is optional. It closes the store between sessions: no stock is shown and checkout
  is refused, but open orders carry on.
- The active seller is saved in the database, so a bot restart doesn't change it.

## Stock belongs to its seller

- Every win is tagged with a seller **when it's imported**, by default the active seller.
- **The tag never changes.** Switching sessions moves nothing. Your unsold stock just waits until your next
  session.
- **Nothing is "loaded" when a session starts.** The store counts stock fresh each time it's shown: wins
  that are `available`, not expired, and belong to the active seller. So the moment you're active, your
  leftovers are back on sale.
- You can import your stock **ahead of time** during your brother's session. It stays hidden until you're
  active.

## The life of an account (statuses)

Every win has a `status`. Only `available` counts as stock.

| Status | Meaning |
| --- | --- |
| `available` | Ready to sell |
| `reserved` | A buyer checked out and hasn't paid yet (held for 2 hours) |
| `sold` | Paid; the account belongs to the buyer |
| `used` | The buyer placed the Target order with it |
| `cancelled` | Target cancelled it, or it can't be used again |
| `withdrawn` | **New.** Its seller took it off sale with `/stock remove` |

```
                 checkout          payment verified       Target order placed
available ──────────────→ reserved ────────────→ sold ──────────────────→ used
    ↑                        │                     │
    └── hold runs out ───────┘                     └── Target cancels ──→ cancelled
    │      or buyer cancels
    ├── /stock remove ──→ withdrawn
    └────── /stock restore ←┘
```

## Orders and payments

- **An order belongs to the seller who was active when it was placed**, permanently.
- Its order card always shows **that seller's** payment handles, even after a switch. So a buyer who
  checked out with your brother still pays your brother.
- Target replacements come from **that seller's** stock.
- Either owner can verify or refund any order. The cards show **"Paid to <name>"**, so the person whose
  account got the money sends the refund.
- **Store credit is shared for now.** If one seller's credit is spent during the other's session, settle
  it between you. See [Later](#later-store-credit-per-seller).

---

# Part 2 – Using it

## Running a session

**Start:**

1. `/seller activate seller:<you or your brother>`. This also ends the other session.
2. Check or set prices: `/product edit product:<name> fee:<amount>`
3. Add stock if needed: `/import wins file:<csv>` (tagged to the active seller)
4. Check what's for sale: `/stock show`
5. `/drop` to alert buyers

**During:** handle orders in #order-queue as usual.

**End (optional):** `/seller deactivate` to close the store, or just let the next owner activate.

## Command reference

**Sellers and sessions** (owners)

| Command | What it does |
| --- | --- |
| `/seller activate seller:<name>` | Start this seller's session. The other session ends automatically. |
| `/seller deactivate` | Close the store until someone activates again. |
| `/seller add name member paypal venmo zelle cashapp` | Add a seller. Handles are optional; an empty one means "doesn't accept this method". |
| `/seller edit seller:<name> …` | Change a seller's name, Discord member or handles. |
| `/seller list` | All sellers, their handles, and who's active. |

**Stock**

| Command | Who | What it does |
| --- | --- | --- |
| `/stock show` | Staff | The active seller's stock: item names, quantities, next expiry. |
| `/stock show seller:<name>` | Staff | One seller's stock. |
| `/stock show seller:All sellers` | Staff | Every seller's stock, active seller first, with a grand total. |
| `/stock remove product:<name> quantity:<optional>` | Owners | Take your available stock of a product off sale. Leave `quantity` empty for all. Accounts in open orders are kept. Add `seller:` to act for the other owner. |
| `/stock restore product:<name>` | Owners | Put withdrawn stock that hasn't expired back on sale. |
| `/import wins file seller:<optional>` | Staff | Import a CSV. `seller` defaults to the active seller. |

**Products** (owners): `/product add`, `/product edit` (price, limit, name, picture), `/product remove`
(hides the whole product for **both** sellers), `/product list`.

Discord doesn't allow a command that has subcommands to run on its own, so it's `/stock show`, not
plain `/stock`.

---

# Part 3 – Building it

## Before you start

1. **Commit the current code** to git, so you can always go back.
2. Work on the **test server with the test bot** (its own `.env` and `raffler.db`), never the live one.
3. **Copy the live `raffler.db`** into a scratch folder to test the migration in Step 1.
4. Build the steps **in order** and do each step's **Check** before moving on.

## Step 1 – Database

File: [backend/database/db.py](../backend/database/db.py)

**1a. Sellers table.** Add to `SCHEMA`:

```sql
CREATE TABLE IF NOT EXISTS sellers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    discord_id INTEGER UNIQUE,
    paypal TEXT,
    venmo TEXT,
    zelle TEXT,
    cashapp TEXT,
    created_at INTEGER NOT NULL
);
```

**1b. Seller columns.** Add to `MIGRATIONS`:

```python
("wins", "seller_id", "INTEGER"),
("orders", "seller_id", "INTEGER"),
```

**1c. Existing data becomes seller #1, who starts active.** At the end of `init()`, after the migrations
(`t` is already defined there):

```python
if conn.execute("SELECT COUNT(*) FROM sellers").fetchone()[0] == 0:
    import config
    h = {k: handle for k, (_, handle) in config.PAYMENT_METHODS.items()}
    conn.execute("INSERT INTO sellers(id, name, paypal, venmo, zelle, cashapp, created_at) "
                 "VALUES(1, ?, ?, ?, ?, ?, ?)",
                 (config.FIRST_SELLER_NAME, h["paypal"], h["venmo"], h["zelle"], h["cashapp"], t))
    conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('active_seller', '1')")
conn.execute("UPDATE wins SET seller_id=1 WHERE seller_id IS NULL")
conn.execute("UPDATE orders SET seller_id=1 WHERE seller_id IS NULL")
```

Add to `config.py`:

```python
FIRST_SELLER_NAME = os.environ.get("FIRST_SELLER_NAME", "Seller 1")
```

The active seller lives in the existing `settings` table (key `active_seller`). An empty value means the
store is closed.

**1d. Update the status comment** at the top of `db.py`. This is documentation only: `status` is plain
text, so `withdrawn` needs no migration.

```
available → reserved (checked out, unpaid) → sold (paid) → used (ordered on Target)
cancelled = Target cancelled it or it can't be used again.
withdrawn = its seller took it off sale (/stock remove). /stock restore puts it back.
```

**Check:** start the test bot with a copy of the live database. Every win and order has `seller_id = 1`,
and the store looks exactly as before.

## Step 2 – Sellers, owners and sessions

**2a. Helpers.** Add to [backend/common.py](../backend/common.py):

```python
def get_seller(seller_id):
    return db.q1("SELECT * FROM sellers WHERE id=?", (seller_id,))


def seller_of(member):
    """This Discord member's seller account, or None."""
    return db.q1("SELECT * FROM sellers WHERE discord_id=?", (member.id,))


def is_owner(member) -> bool:
    """You and your brother (anyone set up as a seller), plus server admins for first-time setup."""
    return is_admin(member) or seller_of(member) is not None


def active_seller_id() -> int | None:
    """The seller whose session is running, or None when the store is closed."""
    value = db.get_setting("active_seller", "1")
    return int(value) if value else None


def seller_methods(seller):
    """[(key, display name, handle)] for the payment methods this seller accepts."""
    return [(key, name, seller[key]) for key, (name, _) in config.PAYMENT_METHODS.items() if seller[key]]
```

From now on, `config.PAYMENT_METHODS` only supplies the method **names**. Its keys (`paypal`, `venmo`,
`zelle`, `cashapp`) must match the column names. The handles come from the `sellers` table.

**2b. `/seller` commands.** In [backend/staff.py](../backend/staff.py), build a `seller_group` the same way as
`product_group`. Add a `seller_autocomplete` that lists sellers by name, and register the group with
`tree.add_command(seller_group, guild=GUILD)`. Every command checks `is_owner(inter.user)` first.

- **`add`, `edit`, `list`:** plain inserts, updates and reads on `sellers`. `list` marks the active
  seller.
- **`activate seller`:**
  1. If that seller is already active, say so and stop.
  2. Remember the old active seller.
  3. `db.set_setting("active_seller", seller_id)`. This one line is the automatic deactivation.
  4. `await refresh_stock()`
  5. Reply: "**Name** is now active. New orders pay Name. *Old name*'s session ended · *N* of their orders
     are still open."

  Carts are left alone. Anything the new seller doesn't have is removed at checkout with the normal
  "sold out" message.
- **`deactivate`:** `db.set_setting("active_seller", "")`, then `await refresh_stock()`.

**2c. Closed store.** When `active_seller_id()` is `None`:

- `store_view` (buyer.py): if there's no product, show "The store is closed right now – turn on 🔔 Drop
  Alerts to hear when the next drop opens."
- `checkout` (buyer.py): at the very top, refuse with the same message.
- Open orders need no change. They keep working.

**Check:** `/seller add` yourself, `/seller edit` seller #1 to add your brother's Discord ID, then
`/seller list`. Activate each of you in turn **without** deactivating, then try `/seller deactivate`.
A Staff helper is refused.

## Step 3 – Tag stock with its seller

- **`/import wins`** (`import_wins_cmd`, staff.py): add `seller: int | None = None` with
  `seller_autocomplete`.
  - Empty means the active seller. If none is active, reply "Pick a seller."
  - Pass it to `importer.import_wins(...)`, which gets a `seller_id` parameter and writes it in the `'csv'`
    `INSERT ... INTO wins`.
  - The summary says "📥 Wins import for **Name** · …", plus "These stay hidden until Name is active." when
    importing for the inactive seller.
- **`/product add` with quantity:** the same `seller` option and default, written in the `'manual'` win
  insert.

**The tag never changes:**

- Never write `UPDATE wins SET seller_id=…` in the bot. The only exception is the one-time migration in
  1c, which only fills `NULL`s.
- `/seller activate` and `/seller deactivate` only change the `active_seller` setting. They never touch
  `wins`.
- Tag by `seller_id`, not by name. A renamed seller keeps their stock.

**Duplicate accounts:** the unique index `(product_id, email, expires_at)` keeps the first import of an
account. That's correct, because an account can only be sold once.

**Check:** import a CSV for each seller. `SELECT seller_id, COUNT(*) FROM wins GROUP BY seller_id` shows
the right split.

## Step 4 – The store sells only the active seller's stock

All stock numbers (store, cart, checkout, stock post, `/drop`) come from `LIVE_SQL`, so one filter covers
all of them.

- **`LIVE_SQL`** (common.py): add `AND w.seller_id=?` to the `JOIN wins w ON …` condition **and** to the
  `total` subquery. Pass `active_seller_id()` from `live_products()` and `get_live()`, in the same order
  as the `?` marks. When the store is closed the value is `None`, which matches nothing. That's correct.
- **`allocate`** (buyer.py): add a `seller_id` parameter and `AND seller_id=?`.
  - `checkout` passes the active seller.
  - `h_repl` (Target replacement) passes `o["seller_id"]`, and its `short_of` availability check uses the
    same filter.
- **`checkout`** (buyer.py): read `active_seller_id()` **once** at the top and use that value both for
  `allocate` and for a new `seller_id` column in `INSERT INTO orders`. Then the order and its wins always
  agree.
- `hot_products` and the sold-today counts need no change.

**Check:** with stock for both sellers, only the active seller's appears in the store and stock post.
Switch sellers, and the store follows straight away.

## Step 5 – Orders use their seller's payment details

**Rule:** use the **order's** seller, `get_seller(o["seller_id"])`, never the active seller. Otherwise an
order placed before a switch would show the wrong handles.

| Where | Change |
| --- | --- |
| `order_view` (common.py), "Pick how to pay" | One button per method in `seller_methods(get_seller(o["seller_id"]))`. |
| `order_view` (common.py), "Send the win fee" | Show that seller's handle for `o["pay_method"]`. |
| `order_view` (common.py), items | Add "Sold by **Name**". |
| `h_paym` (buyer.py) | Refuse a method the order's seller doesn't accept. |
| `payment_names()` (texts.py) | The active seller's methods, or every method any seller accepts when the store is closed. |
| `PaidFromModal` and its ping (buyer.py) | No change. It only uses the method name. |

**Check:** place an order and leave it unpaid, switch sellers, then place another. Each order card shows its
own seller's handles.

## Step 6 – Order queue and permissions

| Where | Change |
| --- | --- |
| `staff_view` (common.py) | Show "Seller: **Name**", and "Paid to **Name**" next to **Verify payment** and **Mark refunded**. |
| `ping_staff` (common.py) | Ping the order's seller (`<@discord_id>`). If they have no Discord ID, ping the Staff role. |
| Money buttons (staff.py): `h_sverify`, `h_sreject`, `h_srefunded`, `h_sbuyerfail` | Require `is_owner(inter.user)`. Either owner, any order. |
| `/product add`, `/product edit`, `/product remove` (staff.py) | Change `is_staff` to `is_owner`. |
| `/credit` (staff.py) | Change `is_staff` to `is_owner`. |
| Send login, Mark complete, Target cancelled | Unchanged: Staff can use them. |

**Check:** a Staff helper can send a login but can't verify a payment. Both owners can verify any order.

## Step 7 – `/stock` commands

In [backend/staff.py](../backend/staff.py), create `stock_group = app_commands.Group(name="stock", ...)` and
register it with `tree.add_command(stock_group, guild=GUILD)`.

### `/stock show [seller]`

`seller` is a seller ID. Its picker offers **All sellers** (value `0`, which no real seller can have)
followed by each seller. Use this picker for `/stock show` only, so `/seller edit` never offers
"All sellers".

```python
ALL_SELLERS = 0


async def seller_or_all_autocomplete(inter, current: str):
    active = active_seller_id()
    choices = [app_commands.Choice(name="All sellers", value=ALL_SELLERS)]
    for s in db.q("SELECT id, name FROM sellers ORDER BY name"):
        tag = " (active)" if s["id"] == active else ""
        choices.append(app_commands.Choice(name=f"{s['name']}{tag}", value=s["id"]))
    return [c for c in choices if current.lower() in c.name.lower()][:25]


def seller_stock_lines(s):
    """Lines for one seller, and their total number of wins."""
    rows_ = db.q("""SELECT p.name, COUNT(*) AS n, MIN(w.expires_at) AS next_exp
                    FROM wins w JOIN products p ON p.id = w.product_id
                    WHERE w.seller_id = ? AND w.status = 'available' AND w.expires_at > ?
                    GROUP BY p.id ORDER BY next_exp""", (s["id"], now()))
    active = " (active)" if s["id"] == active_seller_id() else ""
    total = sum(r["n"] for r in rows_)
    lines = [f"### 📦 {s['name']}{active}"]
    lines += [f"{short(r['name'])} · **{r['n']} left** · next expires {ts(r['next_exp'], 'R')}" for r in rows_]
    lines.append(f"-# {total} wins" if rows_ else "Nothing left.")
    return lines, total


@stock_group.command(name="show", description="Stock left: the active seller, one seller, or all sellers")
@app_commands.describe(seller="Leave empty for the active seller, or pick All sellers")
@app_commands.autocomplete(seller=seller_or_all_autocomplete)
async def stock_show(inter: discord.Interaction, seller: int | None = None):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    if seller == ALL_SELLERS:
        sellers = db.q("SELECT * FROM sellers ORDER BY id = ? DESC, name", (active_seller_id(),))
    else:
        s = get_seller(seller if seller is not None else active_seller_id())
        if s is None:
            return await deny(inter, "No seller is active right now – pick a seller, or All sellers.")
        sellers = [s]
    lines, grand_total = [], 0
    for s in sellers:
        part, total = seller_stock_lines(s)
        lines += part + [""]
        grand_total += total
    if len(sellers) > 1:
        lines.append(f"**{grand_total} wins in total across {len(sellers)} sellers**")
    await inter.response.send_message("\n".join(lines).strip()[:1990], ephemeral=True)
```

Example reply for **All sellers**:

```
📦 Brother (active)
Pokémon TCG: Booster Box · 4 left · next expires in 2 days
One Piece TCG: Starter Deck · 2 left · next expires in 5 hours
6 wins

📦 You
Pokémon TCG: Booster Box · 3 left · next expires in 4 days
3 wins

9 wins in total across 2 sellers
```

It counts exactly like the store does, so the active seller's numbers always match what buyers can buy.
A Discord message holds 2,000 characters; if a long list gets cut off, send each seller as its own
`inter.followup.send`.

### `/stock remove` and `/stock restore`

- **Owners only.** They act on your own stock by default. A `seller:` option acts for the other owner.
- The product picker lists only products where that seller has stock.
- **Remove** changes `available` → `withdrawn` and keeps the rows, so re-importing the same CSV can't
  bring them back. With `quantity`, it takes the latest-expiring first. Accounts in open orders are
  never touched, and the reply says how many were kept.
- **Restore** changes `withdrawn` → `available` for accounts that haven't expired.
- Both call `await refresh_stock()` afterwards.

```python
@stock_group.command(name="remove", description="Take a seller's stock of a product off sale")
@app_commands.autocomplete(product=own_stock_autocomplete, seller=seller_autocomplete)
async def stock_remove(inter: discord.Interaction, product: int, quantity: int | None = None,
                       seller: int | None = None):
    if not is_owner(inter.user):
        return await deny(inter, "Owners only.")
    s = get_seller(seller) if seller is not None else seller_of(inter.user)
    if s is None:
        return await deny(inter, "Pick a seller.")
    limit = " LIMIT ?" if quantity else ""
    ids = [r["id"] for r in db.q(
        "SELECT id FROM wins WHERE product_id = ? AND seller_id = ? AND status = 'available' "
        "AND expires_at > ? ORDER BY expires_at DESC, id DESC" + limit,
        (product, s["id"], now(), *([quantity] if quantity else [])))]
    if ids:
        db.ex(f"UPDATE wins SET status = 'withdrawn' WHERE id IN ({','.join('?' * len(ids))})", ids)
    kept = db.q1("SELECT COUNT(*) AS n FROM wins WHERE product_id = ? AND seller_id = ? "
                 "AND status IN ('reserved', 'sold')", (product, s["id"]))["n"]
    msg = f"Removed **{len(ids)}** of {s['name']}'s stock from product #{product}."
    if kept:
        msg += f" {kept} in open orders were kept."
    await inter.response.send_message(msg, ephemeral=True)
    await refresh_stock()
```

`own_stock_autocomplete` lists the products where the chosen seller (or you, if none is chosen) has
`available` stock. `/stock restore` is the same shape: `withdrawn` → `available`, with no `quantity` and
only for accounts that haven't expired.

The store, cart and checkout only count `available`, so `withdrawn` needs no other changes.

**Check:** remove some and then all of a product, restore it, and confirm `/stock show` and the store
agree each time.

---

# Part 4 – Test checklist

Run through all of it on the test server before going live.

**Setup and sessions**
- [ ] Copy of the live database: all wins and orders are seller #1, seller #1 is active, and the store looks the same.
- [ ] `/seller add`, `edit`, `list`, `activate`, `deactivate` work for both owners; a Staff helper is refused.
- [ ] Activate you, then your brother **without deactivating first**: he's active, and the reply says your session ended.
- [ ] `/seller deactivate`: the store says closed, checkout is refused, and open orders can still be paid and verified.
- [ ] Restart the bot: the active seller is unchanged.

**Stock**
- [ ] `/import wins` for the inactive seller: saved, but hidden from the store and the stock post.
- [ ] `/stock show` shows the active seller, and `seller:<name>` shows that seller; both match the store.
- [ ] `/stock show seller:All sellers`: both sellers, active first, correct grand total. "All sellers" is not offered in `/seller edit`.
- [ ] Switch back and forth twice: leftovers unchanged, and `SELECT seller_id, COUNT(*) FROM wins GROUP BY seller_id` is the same before and after.
- [ ] `/stock remove` (a quantity, then all) and `/stock restore`; accounts in an open order are kept.

**Orders and money**
- [ ] New order: the active seller's handles are shown, and that seller is pinged.
- [ ] Either owner can verify it, and the card shows "Paid to <name>". A Staff helper can't verify, but can send the login.
- [ ] Unpaid order, then a switch: the old order keeps the old handles; a new order gets the new ones.
- [ ] Item in a cart, then a switch to a seller without it: removed at checkout with the sold-out message.
- [ ] An unpaid order expires: its wins return to **its own** seller's stock.
- [ ] Target cancelled → new account: comes from the order's seller, even after a switch.
- [ ] Checkout using store credit, fully and partly covered.

**General**
- [ ] Buttons on order cards posted before the update still work.
- [ ] `ruff check backend --select F821,F401` passes.

# Part 5 – Going live

1. Agree on a quiet time with your brother.
2. On the server: stop the bot and **back up `raffler.db`**.
3. `git pull`
4. Add `FIRST_SELLER_NAME=<his name>` to the server's `.env`.
5. Start the bot. The migration runs once; your brother is seller #1 and active.
6. `/seller edit` seller #1 to set his Discord ID, then `/seller add` yourself with your handles.
7. Import your stock with `seller:` set to you. It stays hidden; check it with `/stock show seller:<you>`.
8. When it's your turn, follow [Running a session](#running-a-session).
9. Add `/seller` and `/stock` to the README.

**If something goes wrong:** stop the bot, put the backup `raffler.db` back, `git checkout` the previous
commit and start the bot again.

---

# Appendix

## Later: store credit per seller

Today, credit is one balance per buyer, usable in any session. The seller who gave the credit is holding
that money, so if it's spent in the other seller's session, settle it between you.

To make it automatic, credit needs a seller. SQLite can't change the `credits` primary key, so:

1. Create `credits_v2 (user_id, seller_id, cents, PRIMARY KEY (user_id, seller_id))`.
2. Copy the existing rows in as seller #1's credit.
3. Give `get_credit` / `add_credit` a `seller_id` parameter.
4. At checkout, use only the active seller's credit for that buyer.

## Files touched

| File | Steps |
| --- | --- |
| `backend/database/db.py` | 1 |
| `backend/config.py` | 1 |
| `backend/common.py` | 2, 4, 5, 6 |
| `backend/staff.py` | 2, 3, 6, 7 |
| `backend/importer.py` | 3 |
| `backend/buyer.py` | 2, 4, 5 |
| `backend/texts.py` | 5 |
| `README.md` | after going live |
