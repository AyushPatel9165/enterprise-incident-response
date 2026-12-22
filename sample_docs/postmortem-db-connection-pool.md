# Postmortem: Checkout Outage from Database Connection Pool Exhaustion (SAMPLE)

> Sample document for demonstration. Replace it with your own postmortems.

## Summary
Checkout requests failed for 42 minutes because the `payments-api` PostgreSQL connection pool was exhausted.

## Impact
38% of checkout requests returned errors. Declared SEV-1.

## Root cause
A new reporting query held transactions open for up to 90 seconds. Connections were not returned, the pool (max 50) filled up, and requests timed out with `TimeoutError: QueuePool limit reached`.

## Detection
Alert `CheckoutErrorRate` fired after 6 minutes.

## Resolution
1. Found long-running transactions:
   `SELECT pid, now() - xact_start AS age, query FROM pg_stat_activity WHERE state <> 'idle' ORDER BY age DESC;`
2. Terminated the stuck sessions with `SELECT pg_terminate_backend(<pid>);`
3. Disabled the reporting job and restarted `payments-api`.

## Follow-ups
- Set `idle_in_transaction_session_timeout` to 30s.
- Move reporting queries to a read replica.
- Alert when pool usage is above 80%.

## Escalation
For checkout failures, page the Payments on-call and the database on-call immediately, and post status updates every 15 minutes.
