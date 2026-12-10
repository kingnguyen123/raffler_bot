# Raffler – Discord store bot for raffle wins

One bot that builds the server and runs the store: info channels, storefront, private
shopping channels, cart, checkout, PayPal / Venmo / Zelle / Cash App payment, staff
verification, login delivery, Target cancellations, store credit, drop alerts and a live stock post.

## 1. Create the bot (once)

1. Go to https://discord.com/developers/applications → **New Application** → name it `Raffler`.
2. **Bot** tab → **Reset Token** → copy the token (keep it secret).
3. **OAuth2 → URL Generator**: tick `bot` and `applications.commands`, then under Bot Permissions tick
   **Administrator**. Open the link and add the bot to your server.
4. In Discord: User Settings → Advanced → turn on **Developer Mode**. Right-click your server icon →
   **Copy Server ID**.

## 2. Run it

Needs Python 3.10 or newer.

```bash
pip install -r requirements.txt
cp .env.example .env      # then paste your token and server ID into .env
python backend/bot.py      # run from the repo root
```

To keep it online 24/7, run it on a small VPS or a host like Railway, Render or a Raspberry Pi.
Keep `raffler.db` – it holds products, orders and credit.

## 3. Build the server

In Discord, as an admin, type **/setup**. It creates (or updates):

- Roles: **Staff** and **Drop Alerts**
- 🎟️ RAFFLE WINNERS: start-here, buying-guide, quick-answers, store-policy, buyer-tips (read-only)
- 🛒 SHOP: storefront (Browse store button), drops-and-stock (live stock post)
- 💬 COMMUNITY: announcements, lounge, success, vouches
- 🎫 YOUR ORDERS: private shop channels appear here, one per buyer
- 🛠️ STAFF: order-queue (staff only) – one card per order

Give your helpers the **Staff** role. Run /setup again any time after editing `backend/texts.py`; it edits the
existing messages instead of posting new ones.

## 4. Day to day (staff)

### Adding stock from CSV
1. `/import wins file:<your wins CSV> fee:12` – every row (Email, Product, Completion time) becomes one
   win you can sell. Expired rows and rows already imported are skipped. `fee` sets the price for
   products that are new in this file (existing products keep theirs).
2. Products with no fee stay hidden – set one with `/product edit product:<name> fee:<amount>`.
3. `/import orders file:<your orders CSV>` – accounts that already have an order are taken out of
   stock. If an account was sold through the bot, the buyer's order card updates automatically
   (ordered → shipped → delivered, or a Target cancellation starts the replacement/refund choice).
4. `/drop` – announces the new wins with one Drop Alerts ping (at most every 30 min).

| Command | What it does |
| --- | --- |
| `/import wins` / `/import orders` | CSV imports, see above |
| `/product add` | Add or re-price a product by hand (optional quantity + expires adds wins without a CSV) |
| `/product edit` / `/product remove` / `/product list` | Change fee, limit, name, picture · remove · see stock |
| `/drop` | Announce new wins |
| `/credit` | Give or take store credit (`-5` takes $5) |

### The order flow
Every order has one **order card** in the buyer's channel (with a progress bar) and one **staff card**
in **#order-queue**. Both update themselves; short pings tell people when something changed.

1. Buyer checks out → the soonest-expiring accounts are held for 2 hours → buyer picks PayPal, Venmo,
   Zelle or Cash App and sees your handle.
2. Buyer taps **I've sent the payment** → staff are pinged in #order-queue → **Verify payment** or **Not found**.
3. **Send login** → the account emails are already filled in, just add the passwords → the buyer
   gets a login card with a check-out deadline (2 hours, or the win's expiry if sooner).
4. Buyer taps **I placed my Target order** (or your orders CSV shows it).
5. **Mark complete**, **Target cancelled** (buyer picks new account or refund, max 2 replacements) or
   **Buyer's fault → credit** (fee goes to store credit, used automatically at next checkout).
6. For refunds, send the money yourself, then press **Mark refunded**.

Unpaid orders cancel themselves when the hold runs out and the accounts go back on sale.

## Buyer commands

`/shop`, `/search`, `/cart`, `/checkout`, `/orders`, `/order`, `/credits` – or just use the buttons
(🏠 Home · 🛍️ Shop · 🛒 Cart · 📦 Orders · ❔ Help) at the bottom of every screen.

## Settings

Change these in `.env`: payment handles, hold time, login window, default per-person limit (3),
replacements (2), drop ping cooldown, time zone. Wording of every info message is in `backend/texts.py`.
