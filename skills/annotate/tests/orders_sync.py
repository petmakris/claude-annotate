"""The OrdersSyncService flowchart the annotate tests draw: a spec whose edges carry views."""

W, R, P = "write", "read", "persist"

# The OrdersSyncService graph, which is where every number below was measured.
_NODES = [
    ("agreed", "Proposal agreed", "entry", "entry point"),
    ("sendord", "Send orders", "entry", "entry point"),
    ("runptc", "Run pre-trade check", "entry", "entry point"),
    ("readers", "Opening or listing a proposal", "entry", "entry point"),
    ("batchstep", "Nightly batch pre-trade-checks step", "entry", "entry point"),
    ("sync", "OrdersSyncService", "code", "orchestrator"),
    ("refresh", "OrdersSyncRefreshService", "code", "orchestrator"),
    ("batch", "PreTradeChecksRefreshService", "code", "orchestrator"),
    ("transmit", "TransmitOrdersStrategy", "call", "strategy"),
    ("check", "RunPreTradeChecksStrategy", "call", "strategy"),
    ("client", "OrdersSyncClient", "call", "bank"),
    ("details", "SyncedOrdersDetailsService", "code", "bank"),
    ("proposal", "Proposal", "success", "proposal"),
]
_EDGES = [
    ("agreed", "sync", [W]), ("sendord", "sync", [W]), ("runptc", "sync", [W]),
    ("batchstep", "batch", [W]), ("batch", "sync", [W]),
    ("sync", "transmit", [W]), ("sync", "check", [W]), ("batch", "check", [W]),
    ("transmit", "client", [W]), ("check", "client", [W]),
    ("readers", "refresh", [R]), ("refresh", "check", [R]),
    ("refresh", "client", [R]), ("refresh", "details", [R, P]),
    ("details", "proposal", [R, P]),
    ("sync", "details", [P]), ("batch", "details", [P]),
]


def orders_sync(*, tagged=True, banded=True):
    nodes = [{"id": i, "label": l, "role": r, **({"band": b} if banded else {})}
             for i, l, r, b in _NODES]
    edges = [{"from": f, "to": t, **({"views": list(v)} if tagged else {})}
             for f, t, v in _EDGES]
    return {"nodes": nodes, "edges": edges}
