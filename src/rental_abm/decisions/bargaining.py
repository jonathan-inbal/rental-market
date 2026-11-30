def split_surplus(ask, bid, tenant_share, *, context=None):
    if bid <= ask:
        return None
    return ask + tenant_share * (bid - ask)
