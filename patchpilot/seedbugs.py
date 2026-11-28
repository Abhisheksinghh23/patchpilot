"""Seeded-bug fixture suite.

Every task here is SELF-AUTHORED for this project: a small Python module in
a correct version and a buggy version (one realistic mistake), plus tests
that pass on the correct version and fail on the buggy one.

This is NOT SWE-bench and must be reported as what it is: a small, fixed,
hand-written suite with known bugs ("seeded-bug devmode suite"). Results
measure whether the agent loop works end to end, nothing more.
"""

from __future__ import annotations

TASKS = []


def task(name, issue, correct, buggy, tests):
    TASKS.append({
        "name": name, "issue": issue,
        "correct": correct, "buggy": buggy, "tests": tests,
    })


# 1 ------------------------------------------------------------------
task(
    "stack-pop-empty",
    "Calling pop() on an empty Stack should raise IndexError, but it "
    "returns None instead.",
    correct={"stack.py": '''class Stack:
    def __init__(self):
        self._items = []

    def push(self, item):
        self._items.append(item)

    def pop(self):
        if not self._items:
            raise IndexError("pop from empty stack")
        return self._items.pop()

    def peek(self):
        if not self._items:
            raise IndexError("peek from empty stack")
        return self._items[-1]

    def __len__(self):
        return len(self._items)
'''},
    buggy={"stack.py": '''class Stack:
    def __init__(self):
        self._items = []

    def push(self, item):
        self._items.append(item)

    def pop(self):
        if not self._items:
            return None
        return self._items.pop()

    def peek(self):
        if not self._items:
            raise IndexError("peek from empty stack")
        return self._items[-1]

    def __len__(self):
        return len(self._items)
'''},
    tests={"test_stack.py": '''import pytest
from stack import Stack


def test_push_pop():
    s = Stack()
    s.push(1)
    s.push(2)
    assert s.pop() == 2
    assert s.pop() == 1


def test_pop_empty_raises():
    s = Stack()
    with pytest.raises(IndexError):
        s.pop()


def test_len():
    s = Stack()
    s.push("a")
    assert len(s) == 1
'''},
)

# 2 ------------------------------------------------------------------
task(
    "clamp-bounds-swapped",
    "clamp(5, 0, 3) returns 5, expected 3. Values above the maximum are "
    "not being clamped.",
    correct={"numutil.py": '''def clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return high
    return value


def sign(x):
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0
'''},
    buggy={"numutil.py": '''def clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return value
    return value


def sign(x):
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0
'''},
    tests={"test_numutil.py": '''from numutil import clamp, sign


def test_clamp_within():
    assert clamp(2, 0, 3) == 2


def test_clamp_above():
    assert clamp(5, 0, 3) == 3


def test_clamp_below():
    assert clamp(-1, 0, 3) == 0


def test_sign():
    assert sign(4) == 1
    assert sign(-2) == -1
    assert sign(0) == 0
'''},
)

# 3 ------------------------------------------------------------------
task(
    "fib-off-by-one",
    "fib(10) should be 55 but returns 34. Sequence looks shifted by one.",
    correct={"fib.py": '''def fib(n):
    """Return the n-th Fibonacci number: fib(0)=0, fib(1)=1."""
    if n < 0:
        raise ValueError("n must be >= 0")
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
'''},
    buggy={"fib.py": '''def fib(n):
    """Return the n-th Fibonacci number: fib(0)=0, fib(1)=1."""
    if n < 0:
        raise ValueError("n must be >= 0")
    a, b = 0, 1
    for _ in range(n - 1):
        a, b = b, a + b
    return a
'''},
    tests={"test_fib.py": '''from fib import fib


def test_base_cases():
    assert fib(0) == 0
    assert fib(1) == 1


def test_small():
    assert fib(2) == 1
    assert fib(6) == 8


def test_ten():
    assert fib(10) == 55
'''},
)

# 4 ------------------------------------------------------------------
task(
    "csv-join-quoting",
    "to_csv_row(['a', 'b,c']) should quote the field containing a comma, "
    "producing 'a,\"b,c\"', but the comma field is left bare.",
    correct={"csvtool.py": '''def to_csv_row(fields):
    out = []
    for f in fields:
        f = str(f)
        if "," in f or '"' in f or "\\n" in f:
            f = '"' + f.replace('"', '""') + '"'
        out.append(f)
    return ",".join(out)
'''},
    buggy={"csvtool.py": '''def to_csv_row(fields):
    out = []
    for f in fields:
        f = str(f)
        if '"' in f or "\\n" in f:
            f = '"' + f.replace('"', '""') + '"'
        out.append(f)
    return ",".join(out)
'''},
    tests={"test_csvtool.py": '''from csvtool import to_csv_row


def test_plain():
    assert to_csv_row(["a", "b"]) == "a,b"


def test_comma_field_quoted():
    assert to_csv_row(["a", "b,c"]) == 'a,"b,c"'


def test_quote_escaped():
    assert to_csv_row(['say "hi"']) == '"say ""hi"""'
'''},
)

# 5 ------------------------------------------------------------------
task(
    "lru-evicts-wrong",
    "LRUCache with capacity 2: after get(a) then put(c), the least recently "
    "used entry should be evicted, but the most recently used one "
    "disappears.",
    correct={"lru.py": '''from collections import OrderedDict


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self._data = OrderedDict()

    def get(self, key):
        if key not in self._data:
            return None
        self._data.move_to_end(key)
        return self._data[key]

    def put(self, key, value):
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        if len(self._data) > self.capacity:
            self._data.popitem(last=False)
'''},
    buggy={"lru.py": '''from collections import OrderedDict


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self._data = OrderedDict()

    def get(self, key):
        if key not in self._data:
            return None
        self._data.move_to_end(key)
        return self._data[key]

    def put(self, key, value):
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        if len(self._data) > self.capacity:
            self._data.popitem(last=True)
'''},
    tests={"test_lru.py": '''from lru import LRUCache


def test_basic():
    c = LRUCache(2)
    c.put("a", 1)
    assert c.get("a") == 1


def test_miss_returns_none():
    c = LRUCache(2)
    assert c.get("x") is None


def test_evicts_least_recently_used():
    c = LRUCache(2)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1   # now b is least recently used
    c.put("c", 3)            # must evict b
    assert c.get("b") is None
    assert c.get("a") == 1
    assert c.get("c") == 3
'''},
)

# 6 ------------------------------------------------------------------
task(
    "format-currency-rounding",
    "format_currency(2.5) returns '2.5', expected '2.50'. Amounts must "
    "always render with exactly two decimal places.",
    correct={"money.py": '''def format_currency(amount):
    return f"{amount:.2f}"


def parse_currency(text):
    return float(text)
'''},
    buggy={"money.py": '''def format_currency(amount):
    return str(amount)


def parse_currency(text):
    return float(text)
'''},
    tests={"test_money.py": '''from money import format_currency, parse_currency


def test_two_decimals():
    assert format_currency(2.5) == "2.50"


def test_zero():
    assert format_currency(0) == "0.00"


def test_rounding():
    assert format_currency(-3.456) == "-3.46"


def test_parse():
    assert parse_currency("4.25") == 4.25
'''},
)

# 7 ------------------------------------------------------------------
task(
    "merge-intervals-overlap",
    "merge_intervals([[1,3],[2,4]]) should give [[1,4]] but returns "
    "[[1,3],[2,4]]; overlapping intervals are not merged.",
    correct={"intervals.py": '''def merge_intervals(intervals):
    if not intervals:
        return []
    items = sorted([list(iv) for iv in intervals], key=lambda iv: iv[0])
    merged = [items[0]]
    for start, end in items[1:]:
        last = merged[-1]
        if start <= last[1]:
            last[1] = max(last[1], end)
        else:
            merged.append([start, end])
    return merged
'''},
    buggy={"intervals.py": '''def merge_intervals(intervals):
    if not intervals:
        return []
    items = sorted([list(iv) for iv in intervals], key=lambda iv: iv[0])
    merged = [items[0]]
    for start, end in items[1:]:
        last = merged[-1]
        if start < last[1] - 1:
            last[1] = max(last[1], end)
        else:
            merged.append([start, end])
    return merged
'''},
    tests={"test_intervals.py": '''from intervals import merge_intervals


def test_empty():
    assert merge_intervals([]) == []


def test_overlap():
    assert merge_intervals([[1, 3], [2, 4]]) == [[1, 4]]


def test_disjoint():
    assert merge_intervals([[1, 2], [5, 6]]) == [[1, 2], [5, 6]]


def test_unsorted():
    assert merge_intervals([[5, 6], [1, 3], [2, 4]]) == [[1, 4], [5, 6]]
'''},
)

# 8 ------------------------------------------------------------------
task(
    "slugify-underscores",
    "slugify('Hello, World!') should be 'hello-world' but returns "
    "'hello_world'; separators should be hyphens, not underscores.",
    correct={"textutil.py": '''import re


def slugify(text):
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")
'''},
    buggy={"textutil.py": '''import re


def slugify(text):
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")
'''},
    tests={"test_textutil.py": '''from textutil import slugify


def test_basic():
    assert slugify("Hello, World!") == "hello-world"


def test_spaces():
    assert slugify("a b  c") == "a-b-c"


def test_edges():
    assert slugify("--Hi--") == "hi"
'''},
)

# 9 ------------------------------------------------------------------
task(
    "queue-dequeue-order",
    "Queue should be FIFO: enqueue 1,2 then dequeue twice must give 1 then "
    "2. It currently returns 2 then 1.",
    correct={"queue.py": '''class Queue:
    def __init__(self):
        self._items = []

    def enqueue(self, item):
        self._items.append(item)

    def dequeue(self):
        if not self._items:
            raise IndexError("dequeue from empty queue")
        return self._items.pop(0)

    def __len__(self):
        return len(self._items)
'''},
    buggy={"queue.py": '''class Queue:
    def __init__(self):
        self._items = []

    def enqueue(self, item):
        self._items.append(item)

    def dequeue(self):
        if not self._items:
            raise IndexError("dequeue from empty queue")
        return self._items.pop()

    def __len__(self):
        return len(self._items)
'''},
    tests={"test_queue.py": '''from queue import Queue


def test_fifo():
    q = Queue()
    q.enqueue(1)
    q.enqueue(2)
    assert q.dequeue() == 1
    assert q.dequeue() == 2


def test_empty_raises():
    import pytest
    q = Queue()
    with pytest.raises(IndexError):
        q.dequeue()
'''},
)

# 10 -----------------------------------------------------------------
task(
    "average-empty-list",
    "average([]) should raise ValueError but currently returns 0.0, which "
    "hides bugs in callers.",
    correct={"stats.py": '''def average(numbers):
    if not numbers:
        raise ValueError("average of empty sequence")
    return sum(numbers) / len(numbers)


def median(numbers):
    if not numbers:
        raise ValueError("median of empty sequence")
    s = sorted(numbers)
    mid = len(s) // 2
    if len(s) % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2
'''},
    buggy={"stats.py": '''def average(numbers):
    if not numbers:
        return 0.0
    return sum(numbers) / len(numbers)


def median(numbers):
    if not numbers:
        raise ValueError("median of empty sequence")
    s = sorted(numbers)
    mid = len(s) // 2
    if len(s) % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2
'''},
    tests={"test_stats.py": '''import pytest
from stats import average, median


def test_average():
    assert average([2, 4]) == 3.0


def test_average_empty_raises():
    with pytest.raises(ValueError):
        average([])


def test_median():
    assert median([3, 1, 2]) == 2
    assert median([4, 1, 2, 3]) == 2.5
'''},
)

# 11 -----------------------------------------------------------------
task(
    "reverse-words-keeps-case-flip",
    "reverse_words('ab cd') should be 'cd ab' but returns 'dc ba'; words "
    "themselves must not be reversed, only their order.",
    correct={"words.py": '''def reverse_words(sentence):
    return " ".join(sentence.split()[::-1])
'''},
    buggy={"words.py": '''def reverse_words(sentence):
    return " ".join(sentence.split())[::-1].lstrip()
'''},
    tests={"test_words.py": '''from words import reverse_words


def test_two_words():
    assert reverse_words("ab cd") == "cd ab"


def test_one_word():
    assert reverse_words("hello") == "hello"


def test_three():
    assert reverse_words("one two three") == "three two one"
'''},
)

# 12 -----------------------------------------------------------------
task(
    "binary-search-mid",
    "binary_search on [1,3,5,7] for 7 returns -1 though 7 is present; the "
    "upper half is never searched.",
    correct={"search.py": '''def binary_search(items, target):
    lo, hi = 0, len(items) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if items[mid] == target:
            return mid
        if items[mid] < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
'''},
    buggy={"search.py": '''def binary_search(items, target):
    lo, hi = 0, len(items) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if items[mid] == target:
            return mid
        if items[mid] < target:
            hi = mid - 1
        else:
            lo = mid + 1
    return -1
'''},
    tests={"test_search.py": '''from search import binary_search


def test_found_high():
    assert binary_search([1, 3, 5, 7], 7) == 3


def test_found_low():
    assert binary_search([1, 3, 5, 7], 1) == 0


def test_missing():
    assert binary_search([1, 3, 5, 7], 4) == -1


def test_empty():
    assert binary_search([], 1) == -1
'''},
)


# 13 (multi-file) ----------------------------------------------------
task(
    "cart-discount-ignored",
    "Cart.checkout(10) should apply a 10% discount to the total, but the "
    "full price is charged. Cart delegates pricing to the pricing module.",
    correct={
        "pricing.py": '''def total(prices, discount_pct=0):
    base = sum(prices)
    return round(base * (1 - discount_pct / 100), 2)
''',
        "cart.py": '''import pricing


class Cart:
    def __init__(self):
        self._prices = []

    def add(self, price):
        self._prices.append(price)

    def checkout(self, discount_pct=0):
        return pricing.total(self._prices, discount_pct)
''',
    },
    buggy={
        "pricing.py": '''def total(prices, discount_pct=0):
    base = sum(prices)
    return round(base, 2)
''',
    },
    tests={"test_cart.py": '''from cart import Cart


def test_no_discount():
    c = Cart()
    c.add(10.0)
    c.add(5.0)
    assert c.checkout() == 15.0


def test_discount_applied():
    c = Cart()
    c.add(100.0)
    assert c.checkout(10) == 90.0


def test_discount_partial_items():
    c = Cart()
    c.add(50.0)
    c.add(50.0)
    assert c.checkout(25) == 75.0
'''},
)

# 14 (multi-file) ----------------------------------------------------
task(
    "search-scores-ascending",
    "NoteStore.search should return the highest-scoring notes first, but "
    "results come back in reverse relevance order.",
    correct={
        "store.py": '''import search


class NoteStore:
    def __init__(self):
        self._notes = {}

    def add(self, note_id, text):
        self._notes[note_id] = text

    def search(self, query):
        return search.rank(self._notes, query)
''',
        "search.py": '''def rank(notes, query):
    terms = query.lower().split()
    scored = []
    for note_id, text in notes.items():
        score = sum(text.lower().count(t) for t in terms)
        if score:
            scored.append((note_id, score))
    scored.sort(key=lambda kv: kv[1], reverse=True)
    return [note_id for note_id, _ in scored]
''',
    },
    buggy={
        "search.py": '''def rank(notes, query):
    terms = query.lower().split()
    scored = []
    for note_id, text in notes.items():
        score = sum(text.lower().count(t) for t in terms)
        if score:
            scored.append((note_id, score))
    scored.sort(key=lambda kv: kv[1])
    return [note_id for note_id, _ in scored]
''',
    },
    tests={"test_store.py": '''from store import NoteStore


def test_best_match_first():
    s = NoteStore()
    s.add("a", "apple")
    s.add("b", "apple apple apple")
    s.add("c", "apple apple")
    assert s.search("apple") == ["b", "c", "a"]


def test_no_match_empty():
    s = NoteStore()
    s.add("a", "banana")
    assert s.search("cherry") == []
'''},
)

# 15 (multi-file) ----------------------------------------------------
task(
    "transfer-fee-added",
    "Account.transfer should deduct the fee from the delivered amount "
    "(send 100, fee 5, receiver gets 95). The receiver currently gets 105.",
    correct={
        "ledger.py": '''def compute_fee(amount, fee_pct):
    return round(amount * fee_pct / 100, 2)


def delivered_amount(amount, fee_pct):
    return round(amount - compute_fee(amount, fee_pct), 2)
''',
        "account.py": '''import ledger


class Account:
    def __init__(self, balance=0):
        self.balance = balance

    def transfer(self, other, amount, fee_pct=0):
        if amount > self.balance:
            raise ValueError("insufficient funds")
        self.balance -= amount
        other.balance += ledger.delivered_amount(amount, fee_pct)
''',
    },
    buggy={
        "ledger.py": '''def compute_fee(amount, fee_pct):
    return round(amount * fee_pct / 100, 2)


def delivered_amount(amount, fee_pct):
    return round(amount + compute_fee(amount, fee_pct), 2)
''',
    },
    tests={"test_account.py": '''from account import Account


def test_no_fee():
    a, b = Account(200), Account(0)
    a.transfer(b, 100)
    assert b.balance == 100
    assert a.balance == 100


def test_fee_deducted():
    a, b = Account(200), Account(0)
    a.transfer(b, 100, fee_pct=5)
    assert b.balance == 95


def test_insufficient():
    import pytest
    a, b = Account(50), Account(0)
    with pytest.raises(ValueError):
        a.transfer(b, 100)
'''},
)


def buggy_repo(t: dict) -> dict:
    """Materialize the buggy version of a task as {relpath: content}."""
    files = dict(t["correct"])
    files.update(t["buggy"])
    files.update(t["tests"])
    return files


def correct_repo(t: dict) -> dict:
    files = dict(t["correct"])
    files.update(t["tests"])
    return files
