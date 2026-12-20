"""Server layout and the text of every info message. Edit wording here, then run /setup again."""
from raffler import config

# (category name, [(channel name, key, topic)], kind)
# kind: "info" = everyone reads, only staff post; "open" = everyone chats;
#       "orders" = #my-orders, which holds each buyer's private order thread; "staff" = staff only
LAYOUT = [
    ("🎟️ RAFFLE WINNERS", [
        ("👋┃start-here", "start_here", "Welcome – start here"),
        ("🧭┃buying-guide", "buying_guide", "How buying works, step by step"),
        ("💡┃quick-answers", "quick_answers", "Questions, answered"),
        ("📜┃store-policy", "store_policy", "The rules for every order"),
        ("🎯┃buyer-tips", "buyer_tips", "Avoid cancelled Target orders"),
    ], "info"),
    ("🛒 SHOP", [
        ("🛍️┃storefront", "storefront", "Press Browse store to open the store"),
        ("📣┃drops-and-stock", "drops", "New wins and live stock"),
    ], "info"),
    ("💬 COMMUNITY", [
        ("🚨┃announcements", "announcements", "News from staff"),
        ("💭┃lounge", "lounge", "Chat drops, pulls and restocks"),
        ("⭐┃vouches", "vouches", "Leave a vouch after your order"),
    ], "open"),
    ("🎫 YOUR ORDERS", [
        ("🎫┃my-orders", "orders", "Your private order threads"),
    ], "orders"),
    ("🛠️ STAFF", [
        ("📋┃order-queue", "queue", "Every order, one card each – staff only"),
    ], "staff"),
]
READ_ONLY_IN_OPEN = {"announcements"}


def _embed(title, body):
    return (title, body.strip())


def payment_names():
    from raffler.shared import sellers  # the current seller's methods
    names = [v[0] for v in sellers.handles(sellers.current()).values()] or ["PayPal"]
    return ", ".join(names[:-1]) + " or " + names[-1]


def info_page(key, ch):
    """Return (title, body). ch(key) gives a channel mention for that key."""
    hold = config.HOLD_MINUTES // 60 if config.HOLD_MINUTES % 60 == 0 else None
    hold_txt = f"{hold} hours" if hold else f"{config.HOLD_MINUTES} minutes"
    win = config.LOGIN_WINDOW_MINUTES
    win_txt = f"{win // 60} hours" if win % 60 == 0 else f"{win} minutes"
    pay = payment_names()
    lim = config.DEFAULT_LIMIT
    repl = config.MAX_REPLACEMENTS

    if key == "start_here":
        return _embed("👋 Welcome to Raffle Winners", f"""
We win hard-to-get Target raffles and sell you the right to buy the product. You pay us a small fee for the win, then check out on Target yourself at retail price.

🛒 **Shop**
Head to {ch('storefront')} and press **Browse store** to open the store. Only you can see it, and your orders get their own private thread in {ch('orders')}.

📖 **New here?**
Read {ch('buying_guide')} and {ch('store_policy')} first. It takes two minutes and explains exactly what you're paying for.

💬 **Hang out**
Chat drops, pulls and restocks with everyone in {ch('lounge')}.

🔔 **Never miss a drop**
Press the button below for the Drop Alerts role.
""")

    if key == "buying_guide":
        return _embed("🧭 How buying works", f"""
Every item is a real raffle win on a Target account. You're buying the right to check out that win, not the product itself.

**1 · Pick**
Open {ch('storefront')} → **Browse store**. Choose a product and how many you want (up to the per-person limit).

**2 · Check out**
Press **Check out** in your cart. Your order card appears in your own private thread in {ch('orders')}, and your items are held for {hold_txt} while you pay.

**3 · Pay the win fee**
Send the exact amount shown with {pay}, with your order code in the payment note. Then press **I've sent the payment** and tell us the account you paid from.

**4 · We verify**
Staff find your payment and confirm it in your order thread, usually within the hour.

**5 · Get your login**
We send the winning account's login details in your order thread.

**6 · Check out on Target**
Log in, enter your own shipping address and card, and pay Target the retail price. **You have {win_txt} after we send the login**, or until the win expires, whichever comes first. Target ships directly to you.

**7 · Clean up**
After your order goes through, remove your saved card and address from the account.

**8 · Order updates**
Press **I placed my Target order** on your order card. Its progress bar shows every step from here.
""")

    if key == "quick_answers":
        return _embed("💡 Questions, answered", f"""
**What am I paying for?**
The raffle win: the right to buy the product on a Target account that won the drawing. The store price is our fee. You pay Target the retail price separately at checkout.

**Who ships it?**
Target ships straight to the address you enter at checkout. We never handle the product.

**How long is my cart held?**
Adding to the cart holds nothing. Checking out holds your items for {hold_txt} while you pay.

**How do I pay?**
{pay}. The exact amount and where to send it are shown after checkout.

**When is my payment confirmed?**
As soon as staff see it arrive, usually within the hour.

**How long do I have to use the login?**
{win_txt} after we send it, or until the win expires, whichever comes first. Check the expiry time on the product before you buy.

**Can I buy more than one?**
Yes, up to {lim} per person per product. Target limits how many of one item go to the same household, so going over gets orders cancelled.

**Where's my order?**
Your order card in your order thread shows every step. Or use 📦 **Orders** / `/orders`.

**What if Target cancels my order?**
If it's not your fault, you get a new account (up to {repl} times per order), then a refund. If it's because of your card, address or quantity, you get store credit for the fee.

**Something's wrong?**
Type in your order thread. Staff see it there.
""")

    if key == "store_policy":
        return _embed("📜 Store policy", f"""
By buying here you agree to the following.

**What you're buying**
The store price is a fee for a raffle win on a Target account. It does not include the product. You pay Target the retail price yourself at checkout, and Target ships to you.

**Payments**
Pay with {pay}, using exactly the amount shown. An order isn't confirmed until staff verify the payment.

**Holds & expiry**
Unpaid orders expire when their timer runs out and the items go back on sale. Every product shows when its win expires. Buy early enough to check out before then.

**Using your login**
You have {win_txt} after we send the login to check out. If you miss that window and the win expires, the fee isn't refunded.

**If Target cancels**
If Target cancels for a reason you didn't cause, you choose a **new account** or a **refund**. Each order can be replaced up to **{repl} times**. After that, it's refunded.

**If the cancellation is on your side**
If an order fails because of your card, billing info, address or going over Target's limits, you get **store credit** for the fee, not a cash refund.

**If we can't deliver**
If a win expires or can't be used before we send you the login, you get a full refund.

**Cancellations**
You can cancel any time before you pay. After we send the login, sales are final except as above.

**Your info**
Remove your card and address from the account after checkout. We change passwords and wipe saved info before an account is used again.

**Conduct**
Be respectful. Chargebacks, payment disputes or abuse mean a ban from the store.
""")

    if key == "buyer_tips":
        return _embed("🎯 Order tips & troubleshooting", f"""
Most cancellations come from a few avoidable mistakes. Check these before you check out.

**1 · Shipping address**
• Put your apartment or unit number on Address Line 1, not Line 2.
• Double-check your ZIP code.

**2 · Payment**
• Make sure your card's billing ZIP and address match your bank's records exactly.
• If a card is declined, try another card, Apple Pay or PayPal.

**3 · Quantity limits**
• Target may limit 2 orders per item per household.
• Don't send more of one item to the same address than Target allows.

**4 · Browser & device**
• If checkout errors, try a different browser, incognito mode, or the Target app on your phone.
• Wait about an hour before retrying after a failed checkout.

**5 · Check your order status**
• **Preparing to ship** – your order is moving. Good sign!
• **Canceled** – tell us in your order thread.

**6 · Still getting cancelled?**
Post in your order thread with the order number. Not your fault: a new account (up to {repl} per order) or a refund. Your card, address or quantity: store credit. See {ch('store_policy')}.

*None of these tips guarantee a successful order. Target decides whether an order is accepted or cancelled.*
""")

    if key == "storefront":
        return _embed(f"🎟️ {config.STORE_NAME}", f"""
Raffle wins on {config.RETAILER} accounts, at a fair fee. Press **Browse store** to open the store – only you can see it. Each order gets a private thread that only you and our staff can see.

**How it works**
`1` Pick a win  →  `2` Pay the win fee  →  `3` Get the login  →  `4` Check out on {config.RETAILER}  →  `5` {config.RETAILER} ships to you

**Pay with** {pay}
""")

    if key == "drops":
        return _embed("📣 Drops & stock", """
When new raffle wins come in, you get **one** ping here with the list. The stock card below stays live: it updates as wins sell and drops products whose wins expire.

Press the button to turn 🔔 Drop Alerts on or off.
""")

    if key == "help":
        return _embed("❔ How to shop", f"""
**Buttons** – everything works from the buttons on your screens: 🏠 Home · 🛍️ Shop · 🛒 Cart · 📦 Orders.

**Commands** – `/shop` `/search` `/cart` `/checkout` `/orders` `/order` `/credits`

**The short version**
`1` Add wins to your cart. Adding holds nothing.
`2` Check out – your wins are held for {hold_txt} while you pay.
`3` Pay the **win fee** with {pay}, then press **I've sent the payment**.
`4` Staff verify it and send the account login here.
`5` Check out on {config.RETAILER} with your own card and address within {win_txt}. {config.RETAILER} ships to you.

Stuck? Just type in your order thread – staff see it.
""")

    raise KeyError(key)
