
from arbbot.strategy import Quote

def test_quote_dataclass():
    q = Quote(bid=100, ask=101)
    assert q.bid == 100
    assert q.ask == 101
