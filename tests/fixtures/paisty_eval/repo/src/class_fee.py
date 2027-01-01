MAX_OFF = 0.12  # member cap

def member_fee(list_price, pct):
    # a member discount is capped at 12% of the class price
    return list_price * min(pct, MAX_OFF)
