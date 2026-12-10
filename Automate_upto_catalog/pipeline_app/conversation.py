"""
Generate a multi-turn test conversation (customer question + correct answer)
from a formatted catalog CSV, written as KNOVIA_CART_<dataset>_qa.txt in the Q&A format of the
repository README's dataset hand-over (starts at [Turn 1], no header lines).

Two generators:
  * Gemini (used when GEMINI_API_KEY is set in .env; the free tier is enough): natural, varied
    dialogue grounded in the catalog.
  * Offline template generator (always available): picks a random shopper
    scenario and a random mix of question types, so no two scripts share the
    same question pattern.

Every script is checked afterwards: it must pass the runner's Q&A format rules,
each product code mentioned must exist, and every "(CODE, ¥price)" must match the catalog.
"""

import csv
import os
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

MIN_TURNS, MAX_TURNS = 15, 20


# ------------------------------------------------------------------ catalog

@dataclass(eq=False)
class Product:
    code: str
    name: str
    category: str
    price: int
    stock: int
    description: str
    search_words: list
    facts: dict = field(default_factory=dict)   # "容量" -> "720ml" etc.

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
        body = self.description.split("\n")
        text = ""
        for line in body:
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

    def set_contents(self):
        lines = self.description.split("\n")
        return [l.lstrip("・-• ").strip() for l in lines if l.startswith(("・", "- ", "• "))][:6]

    def size(self):
        for key in ("容量", "内容量", "Size", "サイズ", "Volume", "本数", "個数"):
            if key in self.facts:
                return self.facts[key]
        return ""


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
            code=r["product_code"], name=r["product_name"], category=r["category"] or "Other",
            price=int(float(r["price"] or 0)), stock=int(float(r["stock"] or 0)),
            description=r.get("description") or "",
            search_words=[w for w in (r.get("search_word") or "").split("|") if w],
            facts=facts,
        ))
    return products


def yen(n):
    return f"¥{n:,}"


def ref(p: Product, with_size=True):
    size = p.size() if with_size else ""
    bits = [p.code, yen(p.price)] + ([size] if size and " / " not in size else [])
    return f"{p.name} ({', '.join(bits)})"


# ------------------------------------------------------------------ offline generator

class TemplateConversation:
    """Builds a scenario turn by turn; each intent returns (question, answer) or None."""

    THEMES = [
        ("a birthday gift for my father", "gift"),
        ("a small get-together with friends this weekend", "party"),
        ("a little treat for myself after a long month", "self"),
        ("a thank-you present for a coworker", "gift"),
        ("a few things to stock up on before the holidays", "holiday"),
        ("a housewarming present", "gift"),
        ("something new to try at home", "self"),
        ("a year-end present for my team", "holiday"),
    ]

    def __init__(self, products, store_name, rng: random.Random):
        self.rng = rng
        self.store = store_name
        self.all = [p for p in products if p.name]
        self.stocked = [p for p in self.all if p.in_stock and p.price > 0]
        cats = {}
        for p in self.stocked:
            cats.setdefault(p.category, []).append(p)
        self.cats = {c: ps for c, ps in cats.items() if len(ps) >= 2}
        if not self.cats:
            raise ValueError("not enough in-stock products to build a conversation")
        self.focus = rng.choice(sorted(self.cats, key=lambda c: -len(self.cats[c]))[:6])
        self.mentioned = []        # products shown to the customer, for the cart turn
        self.used_codes = set()
        self.theme, self.mood = rng.choice(self.THEMES)

    # -- helpers
    def pick(self, pool, k=3, exclude_used=True):
        pool = [p for p in pool if not (exclude_used and p.code in self.used_codes)] or pool
        chosen = self.rng.sample(pool, min(k, len(pool)))
        for p in chosen:
            self.used_codes.add(p.code)
        return chosen

    def show(self, ps):
        self.mentioned += [p for p in ps if p.in_stock and p not in self.mentioned]
        out = []
        for p in ps:
            line = f"   - {ref(p)}"
            blurb = p.blurb()
            if blurb:
                line += f": {blurb}"
            out.append(line)
        return "\n".join(out)

    def say(self, *options):
        return self.rng.choice(options)

    # -- intents
    def greeting(self):
        q = self.say(f"Hello! I'm shopping for {self.theme}.",
                     f"Hi there, I need some help finding {self.theme}.",
                     f"Good evening. Can you help me with {self.theme}?")
        a = self.say(f"Happy to help with {self.theme}! Do you already have a type of product in mind, or shall I show you some options?",
                     f"Of course! For {self.theme}, is there a category you're leaning towards, or would you like a few suggestions?")
        return q, a

    def categories(self):
        top = sorted(self.cats, key=lambda c: -len(self.cats[c]))[:6]
        q = self.say("What kinds of things do you sell?", "Not sure yet. What categories do you have?",
                     "Could you give me an overview of your range first?")
        lines = "\n".join(f"   - {c} ({len(self.cats[c])} items in stock)" for c in top)
        return q, f"Here are our main categories right now:\n{lines}\n   Which one sounds interesting?"

    def browse_focus(self):
        ps = self.pick(self.cats[self.focus], 3)
        q = self.say(f"I think {self.focus} would be nice. What do you recommend?",
                     f"Let's look at {self.focus}. Any good picks?",
                     f"Show me some {self.focus}, please.")
        return q, f"Here are a few {self.focus} picks:\n{self.show(ps)}\n   Would you like something in a particular price range?"

    def budget(self):
        pool = sorted(self.cats[self.focus], key=lambda p: p.price)
        prices = [p.price for p in pool]
        limit = prices[len(prices) // 2] if len(prices) >= 4 else prices[-1]
        limit = int(-(-limit // 1000) * 1000)      # round up to the next ¥1,000
        under = [p for p in pool if p.price <= limit]
        if not under:
            return None
        ps = self.pick(under, 3)
        q = self.say(f"Those are more than I wanted to spend. Anything under {yen(limit)}?",
                     f"My budget is about {yen(limit)}. What fits?",
                     f"Is there anything cheaper, say {yen(limit)} or less?")
        return q, f"Sure! These {self.focus} items are {yen(limit)} or less:\n{self.show(ps)}"

    def premium(self):
        p = max(self.cats[self.focus], key=lambda p: p.price)
        self.used_codes.add(p.code)
        q = self.say(f"What's the most premium {self.focus} you have?",
                     "And if money were no object, which one would you pick?")
        return q, f"Our top-priced {self.focus} is {ref(p)}.\n   {p.blurb(160)}\n   It's {'in stock' if p.in_stock else 'currently out of stock'}."

    def detail(self):
        cands = [p for p in self.mentioned if p.blurb()] or self.stocked
        p = self.rng.choice(cands)
        size = p.size()
        q = self.say(f"Can you tell me more about {p.name}?", f"What's {p.name} like?",
                     f"I'm curious about {p.name}. Details please?")
        a = f"{p.name} ({p.code}) is {yen(p.price)}" + (f" for {size}" if size and ' / ' not in size else "") + ".\n"
        a += f"   Product note: {p.blurb(180)}\n"
        extra = [f"{k}: {v}" for k, v in p.facts.items()
                 if k not in ("ブランド", "Brand", "価格帯", "Price range") and len(v) <= 60][:2]
        if extra:
            a += f"   Details: {'; '.join(extra)}\n"
        a += f"   It's {'in stock' if p.in_stock else 'currently out of stock'}."
        return q, a

    def out_of_stock(self):
        oos = [p for p in self.all if not p.in_stock and p.category in self.cats]
        if not oos:
            return None
        p = self.rng.choice(oos)
        alts = [x for x in self.cats[p.category] if x.code not in self.used_codes] or self.cats[p.category]
        alt = min(alts, key=lambda x: abs(x.price - p.price))
        self.used_codes.update({p.code, alt.code})
        self.mentioned.append(alt)
        q = self.say(f"Is {p.name} available? Someone recommended it.",
                     f"Do you still have {p.name}?", f"Can I order {p.name} today?")
        return q, (f"Sorry, {p.name} ({p.code}, {yen(p.price)}) is currently out of stock. "
                   f"A similar {p.category} that's available is {ref(alt)}: {alt.blurb()}")

    def in_stock_check(self):
        if not self.mentioned:
            return None
        p = self.rng.choice(self.mentioned)
        q = self.say(f"Is {p.name} in stock right now?", f"Just checking, can I still buy {p.name}?")
        return q, f"Yes, {p.name} ({p.code}) is in stock at {yen(p.price)}."

    def compare(self):
        pool = self.cats[self.focus]
        if len(pool) < 2:
            return None
        a, b = self.rng.sample(pool, 2)
        self.used_codes.update({a.code, b.code})
        self.mentioned += [x for x in (a, b) if x not in self.mentioned]
        cheaper, dearer = sorted((a, b), key=lambda p: p.price)
        q = self.say(f"How does {a.name} compare with {b.name}?",
                     f"I'm torn between {a.name} and {b.name}. What's the difference?")
        ans = (f"Here's a quick comparison:\n   - {ref(a)}: {a.blurb()}\n   - {ref(b)}: {b.blurb()}\n")
        diff = dearer.price - cheaper.price
        ans += (f"   {cheaper.name} is {yen(diff)} cheaper." if diff else "   They're the same price.")
        return q, ans

    def code_lookup(self):
        p = self.rng.choice([p for p in self.stocked if p.code not in self.used_codes] or self.stocked)
        self.used_codes.add(p.code)
        q = self.say(f"I wrote down a product code, {p.code}. What is that?",
                     f"What item is {p.code}?")
        return q, f"{p.code} is {p.name}, a {p.category} item at {yen(p.price)}. {p.blurb()}"

    def bundle(self):
        sets = [p for p in self.stocked if p.set_contents() and
                re.search(r"セット|set|bundle|box|BOX|詰め合わせ", p.name + p.category, re.I)]
        if not sets:
            return None
        p = self.rng.choice(sets)
        self.used_codes.add(p.code)
        self.mentioned.append(p)
        q = self.say("Do you have any sets so I can try a few things at once?",
                     "Is there a bundle or assortment I could get instead?")
        items = "\n".join(f"   - {c}" for c in p.set_contents())
        ans = f"Yes! {p.name} ({p.code}) is {yen(p.price)} and includes:\n{items}"
        if p.sale_regular_price:
            ans += f"\n   It's on sale (regular price {yen(p.sale_regular_price)})."
        return q, ans

    def gift_wrap(self):
        if not self.mentioned:
            return None
        p = self.rng.choice(self.mentioned)
        q = self.say(f"Can {p.name} be gift-wrapped?", f"If I buy {p.name} as a present, can you wrap it?")
        if p.giftable:
            return q, f"Yes, {p.name} ({p.code}) can be gift-wrapped."
        return q, (f"{p.name} ({p.code}) isn't listed as gift-wrappable in our catalog, "
                   f"so I'd recommend checking with the store before ordering it as a wrapped gift.")

    def on_sale(self):
        sale = [p for p in self.stocked if p.sale_regular_price and p.sale_regular_price > p.price]
        if not sale:
            return None
        ps = self.pick(sale, 3)
        q = self.say("Are there any deals at the moment?", "Anything on sale right now?")
        lines = "\n".join(f"   - {p.name} ({p.code}): from {yen(p.price)} (regular price {yen(p.sale_regular_price)})" for p in ps)
        self.mentioned += [p for p in ps if p not in self.mentioned]
        return q, f"Yes, these are on sale:\n{lines}"

    def keyword(self):
        counts = {}
        for p in self.stocked:
            for w in p.search_words[2:]:
                if 2 <= len(w) <= 12 and not re.fullmatch(r"[\d.]+\s*(ml|g|kg|本|点|個|cm)?", w, re.I):
                    counts.setdefault(w, []).append(p)
        words = [w for w, ps in counts.items() if 2 <= len(ps) <= 15]
        if not words:
            return None
        w = self.rng.choice(words)
        ps = self.pick(counts[w], 3)
        q = self.say(f"Do you have anything related to \"{w}\"?", f"Can you search for \"{w}\" for me?")
        return q, f"Here's what matches \"{w}\":\n{self.show(ps)}"

    def variants(self):
        multi = [p for p in self.stocked if any(" / " in v and any(len(x) <= 30 for x in v.split(" / "))
                                                 for k, v in p.facts.items() if k not in ("価格帯",))
                 and p.category in self.cats]
        if not multi:
            return None
        p = self.rng.choice(multi)
        k, v = next((k, v) for k, v in p.facts.items() if " / " in v and k not in ("価格帯",)
                    and any(len(x) <= 30 for x in v.split(" / ")))
        self.used_codes.add(p.code)
        q = self.say(f"Does {p.name} come in different options?", f"What {k.lstrip('■')} choices are there for {p.name}?")
        vals = [x for x in v.split(" / ") if len(x) <= 30]
        shown = ", ".join(vals[:8]) + (f", and {len(vals) - 8} more" if len(vals) > 8 else "")
        ans = f"{p.name} ({p.code}) comes in these {k.lstrip('■')} options: {shown}."
        if "価格帯" in p.facts or "Price range" in p.facts:
            ans += f"\n   Prices range {p.facts.get('価格帯') or p.facts.get('Price range')}, starting at {yen(p.price)}."
        return q, ans

    def price_range(self):
        other = [c for c in self.cats if c != self.focus]
        if not other:
            return None
        c = self.rng.choice(other)
        ps = self.cats[c]
        lo, hi = min(ps, key=lambda p: p.price), max(ps, key=lambda p: p.price)
        q = self.say(f"Roughly how much is {c} in your store?", f"What's the price range for {c}?")
        return q, (f"Our in-stock {c} items range from {yen(lo.price)} ({lo.name}, {lo.code}) "
                   f"to {yen(hi.price)} ({hi.name}, {hi.code}).")

    def second_person(self):
        other = [c for c in self.cats if c != self.focus]
        if not other:
            return None
        c = self.rng.choice(other)
        ps = self.pick(self.cats[c], 3)
        q = self.say(f"My partner isn't into {self.focus}. They like {c}. Ideas?",
                     f"I also need something from {c} for a friend.",
                     f"Could you suggest a couple of {c} options as well?")
        return q, f"Of course! Here are some {c} options:\n{self.show(ps)}"

    def cheapest(self):
        p = min(self.stocked, key=lambda p: p.price)
        self.used_codes.add(p.code)
        q = self.say("What's the cheapest thing you have in stock?", "Do you have a small add-on item, something inexpensive?")
        return q, f"Our lowest-priced in-stock item is {ref(p)}. {p.blurb()}"

    def cart_total(self):
        pool = list(dict.fromkeys(self.mentioned))
        if len(pool) < 2:
            return None
        picks = self.rng.sample(pool, min(3, len(pool)))
        total = sum(p.price for p in picks)
        names = ", ".join(p.name for p in picks)
        q = self.say(f"OK, I'll take {names}. What's my total?",
                     f"Please add {names} to my cart. How much is that altogether?")
        lines = "\n".join(f"   - {p.name} ({p.code}): {yen(p.price)}" for p in picks)
        return q, f"Here's your selection:\n{lines}\n   Total: {yen(total)} (shipping not included). All items are in stock."

    def closing(self):
        q = self.say("Perfect, thanks a lot!", "Great, that's everything. Thank you!", "Thanks for your help!")
        a = self.say("You're very welcome! Enjoy your purchase.",
                     f"My pleasure! I hope it's perfect for {self.theme}.")
        return q, a

    MIDDLE = ["categories", "budget", "premium", "detail", "out_of_stock", "in_stock_check",
              "compare", "code_lookup", "bundle", "gift_wrap", "on_sale", "keyword",
              "variants", "price_range", "second_person", "cheapest", "detail", "second_person",
              "keyword", "compare"]

    def build(self, n_turns):
        turns = [self.greeting(), self.browse_focus()]
        middle = self.MIDDLE[:]
        self.rng.shuffle(middle)
        for name in middle:
            if len(turns) >= n_turns - 2:
                break
            t = getattr(self, name)()
            if t and t[0] not in [x[0] for x in turns]:
                turns.append(t)
        turns.append(self.cart_total() or self.detail())
        turns.append(self.closing())
        return turns


def render(turns):
    """The dataset hand-over Q&A format: the file starts at [Turn 1] (the runner rejects
    any text before it), one single-line Customer: per turn, indented answer block."""
    out = []
    for i, (q, a) in enumerate(turns, 1):
        out += [f"[Turn {i}]", f"Customer: {q}", "", "Correct answer (English):"]
        out += [l if l.startswith("   ") else f"   {l}" for l in a.split("\n")]
        out.append("")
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


def build_prompt(products, store, example_text, n):
    catalog_lines = []
    for p in products:
        facts = "; ".join(f"{k}: {v}" for k, v in p.facts.items())[:160]
        catalog_lines.append("\t".join([
            p.code, p.name, p.category, str(p.price), "in stock" if p.in_stock else "OUT OF STOCK",
            "giftable" if p.giftable else "", facts, p.blurb(220).replace("\t", " ")]))
    catalog = "code\tname\tcategory\tprice_jpy\tstock\tgift\tfacts\tdescription\n" + "\n".join(catalog_lines)

    system = (
        "You write test scripts for an e-commerce shopping chatbot. Each script is a realistic "
        "multi-turn conversation between a customer and the store assistant, with the exact "
        "answer the assistant should give. Answers must be grounded only in the catalog provided: "
        "every product mentioned must exist, and its code, price, size and stock status must "
        "match the catalog exactly. Keep product names in their original language and write "
        "everything else in English."
    )
    user = f"""<catalog store="{store}">
{catalog}
</catalog>

<format_example>
{example_text}
</format_example>

Write a new test conversation for the {store} catalog with exactly {n} turns.

Copy the layout of the format example exactly: the output starts with "[Turn 1]" with nothing before it, turns are numbered from 1 with no gaps, and each turn has exactly one single-line "Customer:" line, then a "Correct answer (English):" line, then the answer indented by 3 spaces. The format example's shop and products are invented: use only products from the catalog above.

Do not reuse the example's scenario or its sequence of questions. Invent a different shopper and occasion that suits this store, and vary the kinds of question: for example product details, budget limits, comparisons, out-of-stock items with an alternative, product-code lookups, options or sizes, gifting, sale items, follow-ups that refer back to earlier turns, a change of mind, and a final order with a correct total. Include at least one out-of-stock product if the catalog has any. Whenever an answer names a product, give its code and price in the form "Name (CODE, ¥price)". Work out any total carefully.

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

    text = clean_output(call_gemini(system, prompt, api_key, model, log), model)
    issues = validate(text, products)
    if issues:
        # one repair round: tell the model exactly what the checker found
        log(f"Gemini draft had {len(issues)} problem(s) ({'; '.join(issues[:3])}); asking it to fix them")
        fix = (prompt + "\n\nYour previous draft is below. A checker found these errors:\n- "
               + "\n- ".join(issues[:25])
               + "\n\nRewrite the whole conversation with every error fixed.\n\n<draft>\n"
               + text + "\n</draft>")
        text = clean_output(call_gemini(system, fix, api_key, model, log), model)
    return text, len(re.findall(r"^\[Turn \d+\]", text, re.M))


# ------------------------------------------------------------------ validation

_TURN_RE = re.compile(r"^\[Turn (\d+)\]\s*$")
_ANSWER_RE = re.compile(r"^Correct answer(?: \([^)]*\))?:\s*$")


def format_errors(text):
    """The same rules as the runner's Q&A reader (runner/src/runner/qa.py on main)."""
    errors, number, customer, answer, count = [], None, None, None, 0

    def finish():
        if number is None:
            return
        if not customer:
            errors.append(f"[Turn {number}] has no 'Customer:' line")
        if answer is None or not "\n".join(answer).strip():
            errors.append(f"[Turn {number}] has no correct answer")

    for i, line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        m = _TURN_RE.match(line)
        if m:
            finish()
            count += 1
            number, customer, answer = int(m.group(1)), None, None
            if number != count:
                errors.append(f"line {i}: expected [Turn {count}], found [Turn {number}]")
            continue
        if number is None:
            if line.strip():
                errors.append(f"line {i}: text before the first [Turn 1]")
            continue
        if answer is not None:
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


def validate(text, products):
    by_code = {p.code: p for p in products}
    issues = format_errors(text)
    codes = set(re.findall(r"\b([A-Z]{2}\d{4})\b", text))
    for c in sorted(codes - set(by_code)):
        issues.append(f"unknown product code {c}")
    for code, price in re.findall(r"\b([A-Z]{2}\d{4}), ¥([\d,]+)", text):
        p = by_code.get(code)
        if p and int(price.replace(",", "")) != p.price:
            issues.append(f"{code}: script says ¥{price}, catalog says ¥{p.price:,}")
    # "Name (CODE": the name just before the code must be that product's name. This also
    # catches a model correcting itself mid-answer, e.g. "猫賀吉運 (KR0135 is not this...".
    for m in re.finditer(r"\(([A-Z]{2}\d{4})\b", text):
        p = by_code.get(m.group(1))
        if not p:
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        before = _norm(text[max(line_start, m.start() - 250):m.start()])
        if _norm(p.name)[:8] not in before:
            issues.append(f"{p.code} is next to the wrong product name (catalog name: {p.name[:40]})")
    for line in text.split("\n"):
        if line.startswith("Customer:"):
            continue            # customers may say "wait," etc.
        if any(re.search(p, line, re.I) for p in LEAK_PHRASES):
            issues.append(f"draft or self-correction text left in an answer: {line.strip()[:80]!r}")
    turns = len(re.findall(r"^\[Turn \d+\]", text, re.M))
    if not MIN_TURNS <= turns <= MAX_TURNS:
        issues.append(f"{turns} turns (expected {MIN_TURNS}-{MAX_TURNS})")
    return issues


# Phrases that show a model's working notes ended up in an answer.
LEAK_PHRASES = [r"\blet'?s use\b", r"\bis not this\b", r"\bwait,", r"\bactually,? (?:no|wait)\b",
                r"\bI mean\b", r"\bcorrection:", r"\bscratch that\b"]


def _norm(s):
    return re.sub(r"[\s　]+", "", s).lower()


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
