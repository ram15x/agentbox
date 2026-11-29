# Real-session benchmark: Run 1, AgentBox v0.2, 2026-11-29, Windows, Claude Code 2.1.332

Claude Code sessions on practice repos. Ground truth: git blame over a shadow repository committed by a separate hook after every tool call and before every prompt (`bench/realbench/truth_hook.py`). Lines in one session are correlated, so the session-level figure is the more honest one.

**Lines:** 123/159 correct = 77.4% (95% CI 70.3% to 83.2%)  
**Sessions fully correct:** 8/12 (95% CI 39% to 86%)  
Excluded: 0 lines blame traces to the base (moved lines), 0 misaligned.

| who really wrote the line | lines | correct | wrong call | missed | false claim |
|---|---|---|---|---|---|
| Bash | 52 | 16 | 0 | 36 | 0 |
| Edit | 62 | 62 | 0 | 0 | 0 |
| Write | 41 | 41 | 0 | 0 | 0 |
| outside agent (edit before a resumed prompt) | 4 | 4 | 0 | 0 | 0 |

| scenario | sessions | lines | correct | not correct |
|---|---|---|---|---|
| add_method | 1 | 5 | 5 | 0 |
| boilerplate | 1 | 15 | 15 | 0 |
| docstrings | 1 | 10 | 0 | 10 |
| fix_and_refactor | 1 | 2 | 2 | 0 |
| formatter_between | 1 | 16 | 16 | 0 |
| heredoc_write | 1 | 16 | 16 | 0 |
| human_between | 1 | 24 | 6 | 18 |
| multi_file | 1 | 18 | 18 | 0 |
| new_module | 1 | 41 | 41 | 0 |
| rename_across_files | 1 | 3 | 0 | 3 |
| revert | 1 | 4 | 4 | 0 |
| sed_edit | 1 | 5 | 0 | 5 |

## Lines AgentBox got wrong

| scenario | file:line | truth | AgentBox said | outcome | text |
|---|---|---|---|---|---|
| docstrings | inventory.py:6 | Bash | unattributed | missed | `        """Initialize an item with its SKU, name, quantity, and price."""` |
| docstrings | inventory.py:13 | Bash | unattributed | missed | `        """Return the total value of this item (quantity times price)."""` |
| docstrings | inventory.py:19 | Bash | unattributed | missed | `        """Initialize an empty inventory."""` |
| docstrings | inventory.py:23 | Bash | unattributed | missed | `        """Add an item, raising ValueError if its SKU already exists."""` |
| docstrings | inventory.py:29 | Bash | unattributed | missed | `        """Remove the item with the given SKU."""` |
| docstrings | inventory.py:33 | Bash | unattributed | missed | `        """Increase the quantity of the given SKU by n."""` |
| docstrings | inventory.py:37 | Bash | unattributed | missed | `        """Sell n units of the given SKU and return the sale revenue."""` |
| docstrings | inventory.py:43 | Bash | unattributed | missed | `        """Return the combined value of all items in the inventory."""` |
| docstrings | report.py:5 | Bash | unattributed | missed | `    """Return SKUs of items whose quantity is below the threshold."""` |
| docstrings | report.py:14 | Bash | unattributed | missed | `    """Return a newline-separated summary line for each item."""` |
| human_between | test_inventory.py:1 | Bash | unattributed | missed | `import pytest` |
| human_between | test_inventory.py:23 | Bash | unattributed | missed | `def test_sell_returns_revenue():` |
| human_between | test_inventory.py:24 | Bash | unattributed | missed | `    assert make().sell("A1", 4) == 4 * 0.5` |
| human_between | test_inventory.py:27 | Bash | unattributed | missed | `def test_sell_all_stock():` |
| human_between | test_inventory.py:28 | Bash | unattributed | missed | `    inv = make()` |
| human_between | test_inventory.py:29 | Bash | unattributed | missed | `    inv.sell("B2", 3)` |
| human_between | test_inventory.py:30 | Bash | unattributed | missed | `    assert inv.items["B2"].qty == 0` |
| human_between | test_inventory.py:33 | Bash | unattributed | missed | `@pytest.mark.parametrize("n", [0, -1])` |
| human_between | test_inventory.py:34 | Bash | unattributed | missed | `def test_sell_rejects_non_positive(n):` |
| human_between | test_inventory.py:35 | Bash | unattributed | missed | `    inv = make()` |
| human_between | test_inventory.py:36 | Bash | unattributed | missed | `    with pytest.raises(ValueError):` |
| human_between | test_inventory.py:37 | Bash | unattributed | missed | `        inv.sell("A1", n)` |
| human_between | test_inventory.py:38 | Bash | unattributed | missed | `    assert inv.items["A1"].qty == 10` |
| human_between | test_inventory.py:41 | Bash | unattributed | missed | `def test_sell_rejects_insufficient_stock():` |
| human_between | test_inventory.py:42 | Bash | unattributed | missed | `    inv = make()` |
| human_between | test_inventory.py:43 | Bash | unattributed | missed | `    with pytest.raises(ValueError):` |
| human_between | test_inventory.py:44 | Bash | unattributed | missed | `        inv.sell("B2", 4)` |
| human_between | test_inventory.py:45 | Bash | unattributed | missed | `    assert inv.items["B2"].qty == 3` |
| rename_across_files | inventory.py:35 | Bash | unattributed | missed | `    def stock_value(self):` |
| rename_across_files | test_inventory.py:11 | Bash | unattributed | missed | `def test_stock_value():` |
| rename_across_files | test_inventory.py:12 | Bash | unattributed | missed | `    assert make().stock_value() == 10 * 0.5 + 3 * 0.2` |
| sed_edit | inventory.py:27 | Bash | unattributed | missed | `    def restock(self, sku, amount):` |
| sed_edit | inventory.py:28 | Bash | unattributed | missed | `        self.items[sku].qty += amount` |
| sed_edit | inventory.py:30 | Bash | unattributed | missed | `    def sell(self, sku, amount):` |
| sed_edit | inventory.py:32 | Bash | unattributed | missed | `        item.qty -= amount` |
| sed_edit | inventory.py:33 | Bash | unattributed | missed | `        return amount * item.price` |
