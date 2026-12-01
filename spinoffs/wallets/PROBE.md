# Probe findings (2026-11-29)

Scripts: [probe.py](probe.py), [probe2.py](probe2.py).

1. **`/v2/trades?condition=`** rows carry `proxy_wallet`, `pseudonym`, `name`, `bio`, `profile_image`,
   `transaction_hash`, `side`, `outcome_index`, `price`, `size`, `timestamp`, `token_id`, `condition_id`.
   `niche-research/fading/trades.py` keeps only `timestamp, side, outcome_index, price, size, token_id,
   transaction_hash`, so the wallet is dropped there.
2. **`/v2/trades?user=<proxy_wallet>`** works: it returns that wallet's trades in every market, newest
   first, with cursor pagination (`pagination.next_cursor`, `has_more`).
3. **`end=<unix seconds>`** filters `user` queries to trades at or before that time. `before`, `max_ts`,
   `to`, `end_ts` and `timestamp_lte` are silently ignored (newest trades come back).
4. **Taker side only.** For one wallet, `user` + `condition` returned exactly as many rows in a time window
   (483) as that wallet had in the `condition` query (which is taker-only). `taker_only=true|false` did not
   change the count. So a wallet's maker fills are not visible.
5. **The v1 Data API is retired** (`/trades`, `/activity`: HTTP 410 with a pointer to v2).
