"""
Generate a multi-turn test conversation (customer question + correct answer) from a
formatted catalog CSV, written as KNOVIA_CART_<dataset>_qa.txt in the Q&A format of the
repository README's dataset hand-over (starts at [Turn 1], no header lines).

The correct answers follow how the current Knovia Cart assistant replies (seen in real
conversation.json exports, December 2026), so the evaluator compares like with like:

  * short, warm sentences in plain English, usually ending with one follow-up question;
  * products named in words (in English: a translated name or a short description); their
    cards in the chat UI carry the details, so answers have no product codes, no bullet lists
    and no spec sheets;
  * a price, stock or size only when the customer asks for it (or a budget decides it),
    written like the assistant does: "3,990 JPY";
  * a cart or total request gets the assistant's "Totals:" block with a Subtotal;
  * what the catalog doesn't say (delivery times, wrapping, discounts, ...): "I don't have
    that information in the store catalog."

Customers talk like real shoppers: no product codes, no long catalog titles with 【】 tags.

Turns about specific products end with an "Expected products" block (after the answer, at the
start of the line), so the evaluator can compare them with the product cards the assistant
returned (the conversation export's metadata.products):

  Expected products (any):
  - 8215487742138 | SH0006 | 【12月1日発売】新春特別抹茶 祥慶(しょうけい)20g箱

Each line is "- <id> | <product_code or -> | <exact catalog name>". <id> is the catalog's
required id column (= the export's product_id) and is what gets matched; the code and name are
for people. "all": every listed product should be returned (the customer named them); "any":
at least one (open recommendations, where other good picks are fine too).

Two generators:
  * Gemini (used when GEMINI_API_KEY is set in .env; the free tier is enough).
  * Offline templates (always available): a random shopper scenario and a random mix of
    question types.

Every script is checked afterwards (validate): the runner's format rules, no product codes,
every price is a real catalog price, a correct Totals block, and the
assistant's style (no lists, short answers, no left-over draft text).
"""

import csv
import random
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

MIN_TURNS, MAX_TURNS = 15, 20
#: The assistant's answers run about 15–70 words; a reference far longer than that is a
#: spec sheet, not a reply (the Totals block is not counted).
MAX_ANSWER_WORDS = 90

NO_INFO = "I don't have that information in the store catalog."
CART_INTRO = "I've prepared a cart proposal for these items. Please check and approve it in the app."
CART_NOTE = "(tax, discounts and shipping not included)"


# ------------------------------------------------------------------ catalog

@dataclass(eq=False)
class Product:
    id: str
    code: str
    name: str
    category: str
    price: int
    stock: int
    description: str
    search_words: list
    facts: dict = field(default_factory=dict)   # "容量" -> "720ml" etc.
    short: str = ""                             # how a shopper would say the name

    @property
    def in_stock(self):
        return self.stock > 0

    @property
    def giftable(self):
        return any(w in ("ギフト梱包可能", "ギフト対応", "gift wrapping", "giftable")
                   or "ギフト" in w and "不可" not in w for w in self.search_words)

    @property
    def sale_regular_price(self):
        m = re.search(r"(?:通常価格|regular price)\s*¥?([\d,]+)", self.description)
        return int(m.group(1).replace(",", "")) if m else None

    def blurb(self, limit=90):
        """First sentence(s) of the scraped description, without the facts lines."""
        text = ""
        for line in self.description.split("\n"):
            line = line.strip()
            if not line or ":" in line[:12] or line in ("在庫切れ", "Out of stock"):
                continue
            if line.startswith(("【", "・", "※", "■", "●")):
                continue
            text += line
            if len(text) >= 40:
                break
        text = re.split(r"(?<=[。！!.?])", text)[0] if len(text) > limit else text
        return text[:limit].rstrip() + ("…" if len(text) > limit else "")

    def english_blurb(self, limit=110):
        """The blurb, only when it is English (the assistant answers in English)."""
        b = self.blurb(limit)
        return b if b and sum(c.isascii() for c in b) / len(b) > 0.9 else ""

    def set_contents(self):
        lines = self.description.split("\n")
        return [l.lstrip("・-• ").strip() for l in lines if l.startswith(("・", "- ", "• "))][:6]

    def size(self):
        for key in ("容量", "内容量", "Size", "サイズ", "Volume", "本数", "個数"):
            if key in self.facts and " / " not in self.facts[key]:
                return self.facts[key]
        return ""


def short_name(name, limit=40):
    """The name as a shopper would say it: without 【…】 tags, a trailing (size) or a long
    subtitle, cut at a word boundary when it is still long."""
    s = unicodedata.normalize("NFKC", name).strip()
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"[【\[][^】\]]{0,40}[】\]]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -・")
    if len(s) > limit:
        # a long title that ends by quoting the product's name: …プロジェクト「樽ノ聲」
        m = re.search(r"「([^」]{2,20})」([^「」]{0,8})$", s)
        if m:
            s = m.group(1) + m.group(2)
    trimmed = re.sub(r"\s*\([^()]*\)\s*$", "", s)
    if len(trimmed) >= 4:
        s = trimmed
    while len(s) > limit and (m := re.search(r"\s*(?:-[^-]{2,40}-?|\([^()]*\))\s*$", s)) and m.start() >= 4:
        s = s[:m.start()]
    if len(s) > limit:
        cuts = [m.end() for m in re.finditer(r"[ ・!！。、]", s[:limit + 1]) if m.end() >= limit // 2]
        s = s[:max(cuts)] if cuts else s[:limit]
    s = re.sub(r"[「『(【][^」』)】]*$", "", s)                 # no half-open bracket at the end
    s = re.sub(r"\s+(?:by|with|and|for|&|×)\s*$", "", s.strip(), flags=re.I)
    return s.strip(" -・!！。、") or unicodedata.normalize("NFKC", name)


def load_catalog(csv_path: Path):
    with Path(csv_path).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    products = []
    for r in rows:
        facts = {}
        for line in (r.get("description") or "").split("\n"):
            if ": " in line and len(line.split(": ", 1)[0]) <= 12:
                k, v = line.split(": ", 1)
                facts[k.strip()] = v.strip()
        products.append(Product(
            id=(r.get("id") or "").strip(), code=(r.get("product_code") or "").strip(), name=r["product_name"], category=r["category"] or "Other",
            price=int(float(r["price"] or 0)), stock=int(float(r["stock"] or 0)),
            description=r.get("description") or "",
            search_words=[w for w in (r.get("search_word") or "").split("|") if w],
            facts=facts,
        ))
    # A short name must point at one product: where two would share one, try a longer form,
    # then the full catalog name.
    tiers = [lambda n: short_name(n), lambda n: short_name(n, limit=200),
             lambda n: unicodedata.normalize("NFKC", n)]
    left = list(products)
    for tier in tiers:
        counts = {}
        for p in products:
            key = _norm(p.short or tier(p.name))
            counts[key] = counts.get(key, 0) + 1
        for p in left:
            if counts[_norm(tier(p.name))] == 1 or tier is tiers[-1]:
                p.short = tier(p.name)
        left = [p for p in left if not p.short]
    return products


def distinct(products):
    """Products a shopper can ask for by name: two products with the same name (the catalog
    has some) can't be told apart in a conversation, so neither is used."""
    counts = {}
    for p in products:
        counts[_norm(p.short)] = counts.get(_norm(p.short), 0) + 1
    return [p for p in products if counts[_norm(p.short)] == 1]


def jpy(n):
    """Prices as the assistant writes them: 3,990 JPY."""
    return f"{n:,} JPY"


def names(ps):
    """A, B and C"""
    s = [p.short for p in ps]
    return s[0] if len(s) == 1 else ", ".join(s[:-1]) + " and " + s[-1]


def totals_block(items):
    """The assistant's cart summary. items: [(product, quantity)]"""
    lines = ["Totals:"] + [f"- {unicodedata.normalize('NFKC', p.name)} x {q}: {jpy(p.price * q)}"
                           for p, q in items]
    lines.append(f"Subtotal: {jpy(sum(p.price * q for p, q in items))} {CART_NOTE}")
    return "\n".join(lines)


def expected_line(p):
    """One line of an Expected products block: - <id> | <code or -> | <exact catalog name>."""
    return f"- {p.id} | {p.code or '-'} | {unicodedata.normalize('NFKC', p.name)}"


def expected_block(mode, ps):
    ps = [p for p in dict.fromkeys(ps) if p.id]
    return [f"Expected products ({mode}):"] + [expected_line(p) for p in ps] if ps else []


# ------------------------------------------------------------------ offline generator

class TemplateConversation:
    """Builds a scenario turn by turn; each intent returns (question, answer) or None.

    Answers follow the assistant's style: a sentence or two, then a follow-up question as its
    own paragraph."""

    THEMES = [
        ("a birthday gift for my father", "your father"),
        ("something for a small get-together with friends this weekend", "the get-together"),
        ("a little treat for myself after a long month", "your treat"),
        ("a thank-you present for a coworker", "your coworker"),
        ("a few things to stock up on before the holidays", "the holidays"),
        ("a housewarming present", "the housewarming"),
        ("something new to try at home", "trying something new"),
        ("a year-end present for my team", "your team"),
    ]

    def __init__(self, products, store_name, rng: random.Random):
        self.rng = rng
        self.store = store_name
        self.all = [p for p in distinct(products) if p.name]
        self.stocked = [p for p in self.all if p.in_stock and p.price > 0]
        cats = {}
        for p in self.stocked:
            cats.setdefault(p.category, []).append(p)
        self.cats = {c: ps for c, ps in cats.items() if len(ps) >= 2}
        if not self.cats:
            raise ValueError("not enough in-stock products to build a conversation")
        self.focus = rng.choice(sorted(self.cats, key=lambda c: -len(self.cats[c]))[:6])
        self.mentioned = []        # products shown to the customer, for later turns
        self.used = set()
        self.expected = None       # (mode, products) for the turn being built
        self.theme, self.for_whom = rng.choice(self.THEMES)

    # -- helpers
    def pick(self, pool, k=3):
        fresh = [p for p in pool if p.code not in self.used] or pool
        chosen = self.rng.sample(fresh, min(k, len(fresh)))
        self.used.update(p.code for p in chosen)
        return chosen

    def show(self, ps):
        self.mentioned += [p for p in ps if p.in_stock and p not in self.mentioned]
        return names(ps)

    def say(self, *options):
        return self.rng.choice(options)

    def expect(self, mode, ps):
        """The products this turn should return: "all" when the customer named them, "any"
        for open recommendations."""
        self.expected = (mode, list(ps))

    @staticmethod
    def reply(text, follow_up=None):
        return text + (f"\n\n{follow_up}" if follow_up else "")

    # -- intents
    def greeting(self):
        q = self.say(f"Hello! I'm shopping for {self.theme}.",
                     f"Hi there, I need some help finding {self.theme}.",
                     f"Good evening. Can you help me with {self.theme}?")
        a = self.say(f"That sounds lovely, I'd be happy to help with {self.theme}! "
                     "Do you have a type of product in mind, or shall I suggest a few?",
                     f"Of course! For {self.theme}, is there a kind of product you're leaning towards, "
                     "or would you like some suggestions?")
        return q, a

    def categories(self):
        top = sorted(self.cats, key=lambda c: -len(self.cats[c]))[:6]
        q = self.say("What kinds of things do you sell?", "Not sure yet. What categories do you have?",
                     "Could you give me an overview of your range first?")
        listed = top[0] if len(top) == 1 else ", ".join(top[:-1]) + " and " + top[-1]
        return q, self.reply(f"We have {listed} available.", "Which of these would you like to explore?")

    def browse_focus(self):
        ps = self.pick(self.cats[self.focus], 3)
        q = self.say(f"I think {self.focus} would be nice. What do you recommend?",
                     f"Let's look at {self.focus}. Any good picks?",
                     f"Could you show me some {self.focus}?")
        self.expect("any", ps)
        return q, self.reply(f"{self.focus} would be a great choice for {self.for_whom}! "
                             f"A few I'd recommend are {self.show(ps)}.",
                             "Would you like to hear more about one of them, or shall I keep to a budget?")

    def budget(self):
        pool = sorted(self.cats[self.focus], key=lambda p: p.price)
        prices = [p.price for p in pool]
        limit = prices[len(prices) // 2] if len(prices) >= 4 else prices[-1]
        limit = int(-(-limit // 1000) * 1000)      # round up to the next 1,000 JPY
        under = [p for p in pool if p.price <= limit]
        if not under:
            return None
        ps = self.pick(under, 2)
        q = self.say(f"Those are more than I wanted to spend. Anything under {limit:,} yen?",
                     f"My budget is about {limit:,} yen. What fits?",
                     f"Is there anything cheaper, say {limit:,} yen or less?")
        self.expect("any", ps)
        return q, self.reply(f"Yes, within {jpy(limit)} I'd suggest {self.show(ps)}.",
                             "Would you like to take a closer look at either of them?")

    def premium(self):
        p = max(self.cats[self.focus], key=lambda p: p.price)
        self.used.add(p.code)
        self.mentioned.append(p)
        q = self.say(f"What's the most special {self.focus} you have?",
                     "And if money were no object, which one would you pick?")
        self.expect("all", [p])
        return q, self.reply(f"Our most premium {self.focus} is {p.short}, a lovely choice for a special occasion.",
                             "Would you like to hear more about it?")

    def detail(self):
        p = self.rng.choice(self.mentioned or self.stocked)
        size = p.size()
        q = self.say(f"Can you tell me more about {p.short}?", f"What's {p.short} like?",
                     f"I'm curious about {p.short}. What is it exactly?")
        about = p.english_blurb()
        self.expect("all", [p])
        a = f"{p.short} is one of our {p.category} items" + (f" ({size})" if size else "") + "."
        if about:
            a += f" {about}"
        a += " It's in stock right now." if p.in_stock else " It's currently out of stock."
        return q, self.reply(a, "Would you like to add it to your cart?" if p.in_stock
                             else "Shall I suggest something similar that's available?")

    def out_of_stock(self):
        oos = [p for p in self.all if not p.in_stock and p.category in self.cats]
        if not oos:
            return None
        p = self.rng.choice(oos)
        alts = [x for x in self.cats[p.category] if x.code not in self.used] or self.cats[p.category]
        alt = min(alts, key=lambda x: abs(x.price - p.price))
        self.used.update({p.code, alt.code})
        self.mentioned.append(alt)
        q = self.say(f"Is {p.short} available? Someone recommended it.",
                     f"Do you still have {p.short}?", f"Can I order {p.short} today?")
        self.expect("any", [p, alt])
        return q, self.reply(f"{p.short} is in our catalog, but it's currently out of stock. "
                             f"A similar {p.category} that's available is {alt.short}.",
                             "Would you like to take a look at that one instead?")

    def in_stock_check(self):
        if not self.mentioned:
            return None
        p = self.rng.choice(self.mentioned)
        q = self.say(f"Is {p.short} in stock right now?", f"Just checking, can I still buy {p.short}?")
        self.expect("all", [p])
        return q, self.reply(f"Yes, {p.short} is currently in stock and available to order.",
                             "Would you like to add it to your cart?")

    def price_check(self):
        p = self.rng.choice(self.mentioned or self.stocked)
        q = self.say(f"How much is {p.short}?", f"What does {p.short} cost?",
                     f"Sorry, what was the price of {p.short} again?")
        stock = "and it's in stock" if p.in_stock else "but it's currently out of stock"
        self.expect("all", [p])
        return q, self.reply(f"{p.short} is {jpy(p.price)}, {stock}.",
                             "Shall I add it to your cart?" if p.in_stock else None)

    def compare(self):
        pool = self.cats[self.focus]
        if len(pool) < 2:
            return None
        a, b = self.rng.sample(pool, 2)
        self.used.update({a.code, b.code})
        self.mentioned += [x for x in (a, b) if x not in self.mentioned]
        q = self.say(f"How does {a.short} compare with {b.short}?",
                     f"I'm torn between {a.short} and {b.short}. What's the difference?")
        self.expect("all", [a, b])
        if a.price == b.price:
            ans = f"{a.short} and {b.short} are the same price, so it comes down to taste."
        else:
            cheaper, dearer = sorted((a, b), key=lambda p: p.price)
            ans = (f"Both are {self.focus} items: {cheaper.short} is the more affordable choice, "
                   f"while {dearer.short} is the more premium one.")
        return q, self.reply(ans, "Which sounds closer to what you have in mind?")

    def bundle(self):
        sets = [p for p in self.stocked if p.set_contents() and
                re.search(r"セット|set|bundle|box|BOX|詰め合わせ", p.name + p.category, re.I)]
        if not sets:
            return None
        p = self.rng.choice(sets)
        self.used.add(p.code)
        self.mentioned.append(p)
        q = self.say("Do you have any sets so I can try a few things at once?",
                     "Is there a bundle or assortment I could get instead?")
        self.expect("any", [p])
        return q, self.reply(f"Yes, {p.short} is a set with several items in one, a nice way to try a few at once.",
                             "Would you like to hear what's included?")

    def gift_wrap(self):
        if not self.mentioned:
            return None
        p = self.rng.choice(self.mentioned)
        q = self.say(f"Can {p.short} be gift-wrapped?", f"If I buy {p.short} as a present, can you wrap it?")
        self.expect("all", [p])
        if p.giftable:
            return q, self.reply(f"Yes, {p.short} can be gift-wrapped, so it works nicely as a present.",
                                 "Would you like to add it to your cart?")
        return q, self.reply(NO_INFO, f"Would you like to know more about {p.short} itself?")

    def no_info(self):
        q = self.say("How long does delivery usually take?", "Do you offer free shipping?",
                     "Can I pay when the order arrives?", "Do you have a physical store I could visit?")
        return q, self.reply(NO_INFO, "Is there anything about the products I can help you with?")

    def on_sale(self):
        sale = [p for p in self.stocked if p.sale_regular_price and p.sale_regular_price > p.price]
        if not sale:
            return None
        ps = self.pick(sale, 2)
        q = self.say("Are there any deals at the moment?", "Anything on sale right now?")
        self.expect("any", ps)
        return q, self.reply(f"Yes, {self.show(ps)} {'is' if len(ps) == 1 else 'are'} on sale right now.",
                             "Would you like to take a closer look?")

    def keyword(self):
        counts = {}
        for p in self.stocked:
            for w in p.search_words[2:]:
                if w.isascii() and 3 <= len(w) <= 20 and not re.fullmatch(r"[\d.]+\s*(ml|g|kg|本|点|個|cm)?", w, re.I):
                    counts.setdefault(w, []).append(p)
        words = [w for w, ps in counts.items() if 2 <= len(ps) <= 15]
        if not words:
            return None
        w = self.rng.choice(words)
        ps = self.pick(counts[w], 2)
        q = self.say(f"I'm looking for something {w}. Do you have anything like that?",
                     f"Do you have anything with {w}?")
        self.expect("any", ps)
        return q, self.reply(f"Yes, {self.show(ps)} would fit that nicely.",
                             "Would you like to hear more about either of them?")

    def variants(self):
        def options(p):
            for k, v in p.facts.items():
                vals = [x for x in v.split(" / ") if len(x) <= 30]
                if k not in ("価格帯", "Price range") and " / " in v and len(vals) >= 2:
                    return k.lstrip("■"), vals
            return None
        multi = [p for p in self.stocked if options(p)]
        if not multi:
            return None
        p = self.rng.choice(multi)
        k, vals = options(p)
        self.used.add(p.code)
        self.mentioned.append(p)
        q = self.say(f"Does {p.short} come in different options?", f"What choices are there for {p.short}?")
        self.expect("all", [p])
        shown = ", ".join(vals[:5]) + (" and more" if len(vals) > 5 else "")
        return q, self.reply(f"Yes, {p.short} comes in several options, including {shown}.",
                             "Which one would you like?")

    def price_range(self):
        other = [c for c in self.cats if c != self.focus]
        if not other:
            return None
        c = self.rng.choice(other)
        ps = self.cats[c]
        lo, hi = min(p.price for p in ps), max(p.price for p in ps)
        if lo == hi:
            return None
        q = self.say(f"Roughly how much is {c} in your store?", f"What's the price range for {c}?")
        return q, self.reply(f"Our {c} generally ranges from about {jpy(lo)} to {jpy(hi)}.",
                             "Would you like me to suggest a few?")

    def second_person(self):
        other = [c for c in self.cats if c != self.focus]
        if not other:
            return None
        c = self.rng.choice(other)
        ps = self.pick(self.cats[c], 2)
        q = self.say(f"My partner isn't into {self.focus}. They like {c}. Ideas?",
                     f"I also need something from {c} for a friend.",
                     f"Could you suggest a couple of {c} options as well?")
        self.expect("any", ps)
        return q, self.reply(f"Of course! For someone who likes {c}, {self.show(ps)} would be lovely choices.",
                             "Would you like to hear more about one of them?")

    def cheapest(self):
        p = min(self.stocked, key=lambda p: p.price)
        self.used.add(p.code)
        self.mentioned.append(p)
        q = self.say("What's the cheapest thing you have in stock?",
                     "Do you have a small add-on item, something inexpensive?")
        self.expect("all", [p])
        return q, self.reply(f"Our most affordable item in stock is {p.short} at {jpy(p.price)}.",
                             "Would you like to add it to your order?")

    def cart_total(self):
        pool = [p for p in dict.fromkeys(self.mentioned) if p.in_stock]
        if len(pool) < 2:
            return None
        picks = self.rng.sample(pool, min(3, len(pool)))
        q = self.say(f"OK, I'll take {names(picks)}. What's my total?",
                     f"Please add {names(picks)} to my cart. How much is that altogether?")
        self.expect("all", picks)
        return q, f"{CART_INTRO}\n\n{totals_block([(p, 1) for p in picks])}"

    def closing(self):
        q = self.say("Perfect, thanks a lot!", "Great, that's everything. Thank you!", "Thanks for your help!")
        a = self.say("You're very welcome! I hope you enjoy everything.",
                     f"My pleasure! I hope it's perfect for {self.for_whom}.")
        return q, a

    MIDDLE = ["categories", "budget", "premium", "detail", "out_of_stock", "in_stock_check",
              "compare", "price_check", "bundle", "gift_wrap", "on_sale", "keyword", "no_info",
              "variants", "price_range", "second_person", "cheapest", "detail", "second_person",
              "compare"]

    def run(self, intent):
        """(question, answer, (mode, products) or None) from one intent, or None."""
        self.expected = None
        t = intent()
        return (*t, self.expected) if t else None

    def build(self, n_turns):
        turns = [self.run(self.greeting), self.run(self.browse_focus)]
        middle = self.MIDDLE[:]
        self.rng.shuffle(middle)
        for name in middle:
            if len(turns) >= n_turns - 2:
                break
            t = self.run(getattr(self, name))
            if t and t[0] not in [x[0] for x in turns]:
                turns.append(t)
        turns.append(self.run(self.cart_total) or self.run(self.detail))
        turns.append(self.run(self.closing))
        return turns


def render(turns):
    """The dataset hand-over Q&A format: the file starts at [Turn 1] (the runner rejects
    any text before it), one single-line Customer: per turn, indented answer block, then an
    optional Expected products block. turns: (question, answer[, (mode, products) or None])."""
    out = []
    for i, (q, a, *rest) in enumerate(turns, 1):
        out += [f"[Turn {i}]", f"Customer: {q}", "", "Correct answer (English):"]
        out += [f"   {l}" if l.strip() else "" for l in a.split("\n")]
        out.append("")
        if rest and rest[0] and (block := expected_block(*rest[0])):
            out += block + [""]
    return "\n".join(out)


def generate_offline(products, store, source_name, seed=None):
    rng = random.Random(seed)
    n = rng.randint(MIN_TURNS, MAX_TURNS)
    conv = TemplateConversation(products, store, rng)
    turns = conv.build(n)
    return render(turns), len(turns)


# ------------------------------------------------------------------ Gemini generator

# The key and model come from Automate_upto_catalog/.env (see settings.py).

def gemini_available(api_key):
    if not api_key:
        return False
    try:
        from google import genai  # noqa: F401
        return True
    except ImportError:
        return False


STYLE_GUIDE = f"""How the customer talks:
- Like a real shopper: says what they want, who it's for, their budget, and refers to products by a short form of the name or by what they are ("the sherry cask whisky", "the cheaper one", "the second set").
- Never uses product codes or IDs, and never pastes long catalog titles with 【…】 tags or sizes in brackets.

How the assistant answers (copy this closely; it is how the real assistant replies):
- One to three short, warm sentences in plain English, then usually one short follow-up question as its own paragraph (a blank line before it). About 15–60 words.
- No bullet lists, no markdown, no headings, no product codes. The chat UI shows a product card for each product it mentions, so the text names products and says in a few words why they fit; it does not list specs.
- Inside English sentences, refer to a product the way the assistant does: by an English rendering of its name or a short English description ("the Adult Honey Potato Latte", "the Kumamoto horse sashimi tasting set", "the rum cask edition"); a name that is already in English stays as it is. Never paste a Japanese catalog title into an English sentence. The exact catalog name appears only in Totals lines.
- Give a price, stock status or size only when the customer asks for it or a budget decides the answer. Write prices like "3,990 JPY".
- Out of stock: "<name> is in our catalog, but it's currently out of stock." then suggest an in-stock alternative.
- Delivery times, shipping costs, payment, gift wrapping, discounts, warranty, shelf life or store policies that the product's description does not mention: "{NO_INFO}" then offer related help. Never invent such details.
- When the customer asks to add products to the cart or for a total, answer exactly like this (each line in the block on its own line, exact catalog names, quantity, price × quantity):
  {CART_INTRO}

  Totals:
  - <exact catalog name> x 1: 3,990 JPY
  - <exact catalog name> x 2: 5,940 JPY
  Subtotal: 9,930 JPY {CART_NOTE}
- Greetings and small talk: no products; ask what they are looking for. Thanks at the end: a short, warm goodbye.

Expected products (for the evaluator, never shown to the customer):
- After the answer of every turn that is about specific products, add a blank line, then a line "Expected products (all):" or "Expected products (any):" at the start of the line (not indented), then one line per product: "- <id> | <exact catalog name>", with the id and name copied from the catalog's id and name columns.
- "all" when the customer named the products (a detail, price, stock or gift question about one product, a comparison, the cart); "any" for open recommendations (a budget, a theme, an occasion), listing the products the answer suggests.
- Turns about no specific product (greetings, categories, store policies, thanks) have no block. Products whose id is empty in the catalog are not listed."""


def build_prompt(products, store, example_text, n):
    catalog_lines = []
    for p in distinct(products):
        facts = "; ".join(f"{k}: {v}" for k, v in p.facts.items())[:160]
        catalog_lines.append("\t".join([
            p.id, unicodedata.normalize("NFKC", p.name), p.short, p.category, str(p.price),
            "in stock" if p.in_stock else "OUT OF STOCK", "giftable" if p.giftable else "",
            facts, p.blurb(220).replace("\t", " ")]))
    catalog = ("id\tname\tshort_name\tcategory\tprice_jpy\tstock\tgift\tfacts\tdescription\n"
               + "\n".join(catalog_lines))

    system = (
        "You write test scripts for the Knovia Cart shopping assistant. Each script is a realistic "
        "multi-turn conversation between a customer and the assistant, with the answer the assistant "
        "should give, written the way the assistant really replies. The answers are compared with the "
        "assistant's real replies, so they must match its style and contain only facts from the catalog: "
        "every product mentioned must exist, and its price and stock status must match the catalog."
    )
    user = f"""<catalog store="{store}">
{catalog}
</catalog>

<style>
{STYLE_GUIDE}
</style>

<format_example>
{example_text}
</format_example>

Write a new test conversation for the {store} catalog with exactly {n} turns.

Copy the layout of the format example exactly: the output starts with "[Turn 1]" with nothing before it, turns are numbered from 1 with no gaps, and each turn has exactly one single-line "Customer:" line, then a "Correct answer (English):" line, then the answer indented by 3 spaces (blank lines between its paragraphs are fine), then the Expected products block where the style says so. The format example's shop and products are invented: use only products from the catalog above.

Do not reuse the example's scenario or its questions. Invent a different shopper and occasion that suits this store, and vary the kinds of question: recommendations for a person or occasion, a budget, details about one product, comparing two products, an out-of-stock product with an alternative, a stock check, options or sizes, a price question, something the catalog can't answer, follow-ups that refer back to earlier turns ("the second one"), a change of mind, and a cart with its total near the end. Include at least one out-of-stock product if the catalog has any. Work out every total carefully.

Output only the conversation text, with no markdown code fences."""
    return system, user


def call_gemini(system, prompt, api_key, model, log):
    """Returns the model's text. Waits once and retries on a free-tier rate limit (429)."""
    from google import genai
    from google.genai import errors, types

    client = genai.Client(api_key=api_key)
    for attempt in range(2):
        try:
            resp = client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system, temperature=0.9, max_output_tokens=16000),
            )
            text = (resp.text or "").strip()
            if not text:
                raise RuntimeError(f"{model} returned an empty response")
            return text
        except errors.APIError as e:
            msg = (e.message or "")[:200]
            if e.code in (401, 403) or (e.code == 400 and "API key" in msg):
                raise RuntimeError(f"the Gemini API key in .env was rejected ({msg})") from e
            if e.code == 404:
                raise RuntimeError(f"model '{model}' was not found; change GEMINI_MODEL in .env ({msg})") from e
            if e.code == 429 and attempt == 0:
                log(f"{model}: free-tier rate limit hit, waiting 30s…")
                time.sleep(30)
                continue
            raise RuntimeError(f"{model}: {e.code} {msg}") from e


def clean_output(text, model=None):
    """Drop code fences and anything before [Turn 1] (the runner rejects text there)."""
    text = re.sub(r"^```[a-z]*\s*\n|\n```\s*$", "", text.strip())
    m = re.search(r"^\[Turn 1\]\s*$", text, re.M)
    return text[m.start():] if m else text


def generate_with_gemini(products, store, example_text, api_key, model, log=print, seed=None):
    rng = random.Random(seed)
    n = rng.randint(MIN_TURNS, MAX_TURNS)
    system, prompt = build_prompt(products, store, example_text, n)

    text = canonical_blocks(clean_output(call_gemini(system, prompt, api_key, model, log), model), products)
    issues = validate(text, products)
    if issues:
        # one repair round: tell the model exactly what the checker found
        log(f"Gemini draft had {len(issues)} problem(s) ({'; '.join(issues[:3])}); asking it to fix them")
        fix = (prompt + "\n\nYour previous draft is below. A checker found these errors:\n- "
               + "\n- ".join(issues[:25])
               + "\n\nRewrite the whole conversation with every error fixed.\n\n<draft>\n"
               + text + "\n</draft>")
        text = canonical_blocks(clean_output(call_gemini(system, fix, api_key, model, log), model), products)
    return text, len(re.findall(r"^\[Turn \d+\]", text, re.M))


def canonical_blocks(text, products):
    """Rewrites each Expected products line whose id is in the catalog as
    "- <id> | <code or -> | <exact catalog name>"; other lines stay, so validate() names them."""
    out, in_block = [], False
    for line in text.split("\n"):
        if _EXPECTED_RE.match(line):
            in_block = True
        elif in_block and (m := _EXPECTED_ITEM_RE.match(line)):
            match = [p for p in products if p.id == m.group(1) and _expected_name_ok(p, m.group(2), m.group(3))]
            if match:
                line = expected_line(match[0])
        elif line.strip():
            in_block = False
        out.append(line)
    return "\n".join(out)


# ------------------------------------------------------------------ validation

_TURN_RE = re.compile(r"^\[Turn (\d+)\]\s*$")
_ANSWER_RE = re.compile(r"^Correct answer(?: \([^)]*\))?:\s*$")
_EXPECTED_RE = re.compile(r"^Expected products \((all|any)\):\s*$")
#: "- <id> | <code> | <name>" (what we write) or "- <id> | <name>" (what the model writes)
_EXPECTED_ITEM_RE = re.compile(r"^-\s*([^|\s]+)\s*(?:\|\s*([^|]*?)\s*)?\|\s*(.+?)\s*$")
_CODE_RE = re.compile(r"\b[A-Z]{2}\d{4}\b")
_PRICE_RE = re.compile(r"¥\s?(\d[\d,]*)|(\d[\d,]*)\s*(?:JPY|円|yen)\b", re.I)
_TOTAL_LINE_RE = re.compile(r"^-\s*(.+?)\s+x\s*(\d+)\s*:\s*([\d,]+)\s*JPY\s*$")
_SUBTOTAL_RE = re.compile(r"^Subtotal:\s*([\d,]+)\s*JPY\b")


def format_errors(text):
    """The same rules as the runner's Q&A reader (runner/src/runner/qa.py on main)."""
    errors, number, customer, answer, count = [], None, None, None, 0
    block = None        # lines of the Expected products block, once it has started

    def finish():
        if number is None:
            return
        if not customer:
            errors.append(f"[Turn {number}] has no 'Customer:' line")
        if answer is None or not "\n".join(answer).strip():
            errors.append(f"[Turn {number}] has no correct answer")
        if block is not None and not block:
            errors.append(f"[Turn {number}] has an empty 'Expected products' block")

    for i, line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        m = _TURN_RE.match(line)
        if m:
            finish()
            count += 1
            number, customer, answer, block = int(m.group(1)), None, None, None
            if number != count:
                errors.append(f"line {i}: expected [Turn {count}], found [Turn {number}]")
            continue
        if number is None:
            if line.strip():
                errors.append(f"line {i}: text before the first [Turn 1]")
            continue
        if block is not None:
            if line.strip() and not re.match(r"^-\s*[^|\s]+\s*\|\s*[^|]*?\s*\|\s*\S", line):
                errors.append(f"line {i}: [Turn {number}] expected product line must be "
                              f"'- <id> | <code or -> | <name>': {line.strip()[:60]!r}")
            elif line.strip():
                block.append(line)
        elif answer is not None and _EXPECTED_RE.match(line):
            block = []
        elif answer is not None:
            answer.append(line)
        elif line.startswith("Customer:"):
            if customer is not None:
                errors.append(f"line {i}: [Turn {number}] has a second 'Customer:' line")
            customer = line[len("Customer:"):].strip()
        elif _ANSWER_RE.match(line):
            answer = []
        elif line.strip():
            errors.append(f"line {i}: unexpected text in [Turn {number}]: {line.strip()[:60]!r}")
    finish()
    if count == 0:
        errors.append("no turns found")
    return errors


def split_turns(text):
    """[(number, customer, answer)] with the answer's indent removed."""
    turns = []
    for block in re.split(r"^(?=\[Turn \d+\]\s*$)", text.replace("\r\n", "\n"), flags=re.M):
        m = re.match(r"\[Turn (\d+)\]\s*\n", block)
        if not m:
            continue
        customer = re.search(r"^Customer:(.*)$", block, re.M)
        answer = re.split(r"^Correct answer(?: \([^)]*\))?:\s*$", block, maxsplit=1, flags=re.M)
        lines = answer[1].split("\n") if len(answer) == 2 else []
        lines = lines[:next((i for i, l in enumerate(lines) if _EXPECTED_RE.match(l)), len(lines))]
        indent = min((len(l) - len(l.lstrip(" ")) for l in lines if l.strip()), default=0)
        turns.append((int(m.group(1)), customer.group(1).strip() if customer else "",
                      "\n".join(l[indent:] for l in lines).strip()))
    return turns


def expected_blocks(text):
    """{turn number: (mode, [(id, code or None, name)])} for the turns with a block."""
    blocks, number, current = {}, None, None
    for line in text.replace("\r\n", "\n").split("\n"):
        if m := _TURN_RE.match(line):
            number, current = int(m.group(1)), None
        elif number is not None and (m := _EXPECTED_RE.match(line)):
            current = blocks[number] = (m.group(1), [])
        elif current is not None and (m := _EXPECTED_ITEM_RE.match(line)):
            current[1].append((m.group(1), m.group(2), m.group(3)))
        elif line.strip():
            current = None
    return blocks


def _expected_name_ok(p, code, name):
    """The line's name (and code, when given) belong to the product with that id."""
    if code not in (None, "", "-") and code != p.code:
        return False
    return _norm(name) in (_norm(p.name), _norm(p.short))


def _amount(s):
    return int(s.replace(",", ""))


def _find_products(name, products):
    n = _norm(name)
    return [p for p in products if _norm(p.name) == n] or [p for p in products if _norm(p.short) == n]


def _check_totals(n, answer, products):
    """Checks a Totals block; returns (issues, amounts in it, answer without the block)."""
    issues, amounts, rest, in_block, items = [], set(), [], False, []
    for line in answer.split("\n"):
        s = line.strip()
        if s == "Totals:":
            in_block = True
            continue
        if in_block and (m := _TOTAL_LINE_RE.match(s)):
            name, qty, amount = m.group(1), int(m.group(2)), _amount(m.group(3))
            found = _find_products(name, products)
            if not found:
                issues.append(f"turn {n}: Totals line names no catalog product: {name[:50]!r} (use the exact catalog name)")
            elif all(p.price * qty != amount for p in found):
                issues.append(f"turn {n}: Totals says {name[:30]} x {qty} is {amount:,} JPY; catalog price × quantity is {found[0].price * qty:,} JPY")
            items.append(amount)
            amounts.add(amount)
            continue
        if in_block and (m := _SUBTOTAL_RE.match(s)):
            total = _amount(m.group(1))
            amounts.add(total)
            if total != sum(items):
                issues.append(f"turn {n}: Subtotal is {total:,} JPY, but the lines add up to {sum(items):,} JPY")
            in_block = False
            continue
        if in_block and s:
            issues.append(f"turn {n}: unexpected line in the Totals block: {s[:60]!r}")
            in_block = False
        rest.append(line)
    if in_block or (items and not any(_SUBTOTAL_RE.match(l.strip()) for l in answer.split("\n"))):
        issues.append(f"turn {n}: the Totals block has no 'Subtotal: N JPY {CART_NOTE}' line")
    return issues, amounts, "\n".join(rest)


def validate(text, products):
    issues = format_errors(text)
    codes = {p.code for p in products}
    prices = {p.price for p in products}
    # Answers name products in English ("the strawberry beer set"), so a price can't always be
    # tied to a product: it must at least be a real catalog price (or a difference, or a total).
    differences = {abs(a - b) for a in prices for b in prices}
    for n, customer, answer in split_turns(text):
        whole = customer + "\n" + answer
        for c in sorted(set(_CODE_RE.findall(whole)) & codes):
            issues.append(f"turn {n}: product code {c}: customers don't use codes and the assistant never shows them")
        totals_issues, totals_amounts, body = _check_totals(n, answer, products)
        issues += totals_issues

        allowed = prices | differences | totals_amounts
        allowed |= {_amount(a or b) for a, b in _PRICE_RE.findall(customer)}
        for a, b in _PRICE_RE.findall(body):
            amount = _amount(a or b)
            if amount not in allowed:
                issues.append(f"turn {n}: {amount:,} JPY is not the price of any product in the catalog")

        if any(re.match(r"^\s*(?:[-•*]|\d+\.)\s", l) for l in body.split("\n")):
            issues.append(f"turn {n}: list in the answer: the assistant answers in sentences (lists only in a Totals block)")
        if "**" in body or re.search(r"^#+\s", body, re.M):
            issues.append(f"turn {n}: markdown in the answer: the assistant writes plain text")
        words = len(body.split())
        if words > MAX_ANSWER_WORDS:
            issues.append(f"turn {n}: answer is {words} words: keep it short like the assistant (about 15–60)")
        if any(re.search(p, l, re.I) for l in answer.split("\n") for p in LEAK_PHRASES):
            issues.append(f"turn {n}: draft or self-correction text left in the answer")
    by_id = {}
    for p in products:
        if p.id:
            by_id.setdefault(p.id, []).append(p)
    blocks = expected_blocks(text)
    for n, (mode, items) in blocks.items():
        for pid, code, name in items:
            if pid not in by_id:
                issues.append(f"turn {n}: Expected products id {pid} is not in the catalog's id column")
            elif not any(_expected_name_ok(p, code, name) for p in by_id[pid]):
                issues.append(f"turn {n}: Expected products id {pid} is {by_id[pid][0].name[:40]!r} in the catalog, "
                              f"not {name[:40]!r} (copy the id and the exact name from the same catalog row)")
    if by_id and not blocks:
        issues.append("no turn has an 'Expected products' block (add one to every turn about specific products)")
    turns = len(re.findall(r"^\[Turn \d+\]", text, re.M))
    if not MIN_TURNS <= turns <= MAX_TURNS:
        issues.append(f"{turns} turns (expected {MIN_TURNS}-{MAX_TURNS})")
    return issues


# Phrases that show a model's working notes ended up in an answer.
LEAK_PHRASES = [r"\blet'?s use\b", r"\bis not this\b", r"\bwait,", r"\bactually,? (?:no|wait)\b",
                r"\bI mean\b", r"\bcorrection:", r"\bscratch that\b"]


def _norm(s):
    return re.sub(r"[\s　]+", "", unicodedata.normalize("NFKC", s)).lower()


def is_minor(issue):
    """Only the turn count may be off; every other issue makes a script unusable."""
    return issue.endswith(f"turns (expected {MIN_TURNS}-{MAX_TURNS})")


def generate_conversation(upload_csv: Path, out_txt: Path, store: str, example_path: Path = None,
                          use_llm: bool = True, api_key: str = None,
                          model: str = "gemini-3.5-flash-lite", log=print):
    products = load_catalog(upload_csv)
    source_name = Path(upload_csv).name
    generator = "offline"
    key = api_key
    if use_llm and gemini_available(key):
        example = Path(example_path).read_text(encoding="utf-8") if example_path and Path(example_path).exists() else ""
        try:
            log(f"Writing conversation with Gemini ({model})…")
            text, n = generate_with_gemini(products, store, example, key, model, log)
            generator = f"gemini ({model})"
            issues = validate(text, products)
            if any(not is_minor(i) for i in issues):
                log(f"Gemini script still failed checks ({'; '.join(issues[:3])}); using the offline generator")
                generator = "offline"
        except Exception as e:      # network, key, quota: fall back, never stop the pipeline
            log(f"Gemini unavailable ({str(e)[:200]}); using the offline generator")
            generator = "offline"
    elif use_llm:
        log("No GEMINI_API_KEY in .env; using the offline generator")
    if generator == "offline":
        text, n = generate_offline(products, store, source_name)
    issues = validate(text, products)
    out_txt.parent.mkdir(parents=True, exist_ok=True)
    out_txt.write_text(text + "\n", encoding="utf-8")
    return {"turns": n, "generator": generator, "issues": issues}
