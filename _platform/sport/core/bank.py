"""Виртуальные банки: старый (ставки без поля book) и по одному на каждый способ отбора из cfg["books"]."""

def bank_state(bets, cfg, book=None):
    real = [b for b in bets if b.get("bank") and b.get("book") == book]
    settled = sum(b.get("profit", 0) for b in real if b.get("result") is not None)
    open_st = sum(b["stake"] for b in real if b.get("result") is None)
    if book is None:
        start = cfg["bank_start"]; total = start + sum(t["amount"] for t in cfg.get("topups", []))
    else:
        bk = cfg["books"][book]; start = bk["start"]; total = start + sum(t["amount"] for t in bk.get("topups", []))
    return dict(start=start, topups=total - start, settled_profit=round(settled, 2),
                balance=round(total + settled, 2), open_stakes=open_st, available=round(total + settled - open_st, 2))

def all_books(bets, cfg):
    """Банки способов в порядке настроек: [{id, name, short, start, balance, ...}]. Пусто, если способов нет."""
    return [dict(bank_state(bets, cfg, k), id=k, name=v["name"], short=v["short"]) for k, v in (cfg.get("books") or {}).items()]
