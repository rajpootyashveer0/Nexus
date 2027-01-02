# Runbook: Unexpected LLM Spend Spike (`ai_spend_usd`)

- **Service Scope:** `ai`, `usage`
- **Signal:** Rolling window `ai_spend_usd` exceeds baseline Z-score `>= 2.5` or abnormal cost velocity against tenant budgets.
- **Recommended Allowlisted Action:** `feature_flag_off`

## Common Root Causes

1. **Automated Loop or Misconfigured Agent Retry**: Tight retry loop or scripted workload bypassing client-side debounce and issuing repeated uncached prompts.
2. **Model Tier Misrouting**: Router falling back or routing bulk background summarization to an expensive frontier tier instead of cached/local models.
3. **Response Cache Bypass**: High-entropy prompt inputs invalidating `RedisResponseCache` hit rates.

## Verification Steps

1. Check `ai` router `model` breakdown and `cache_hit_rate` in the AI Cost & Budget Dashboard.
2. Identify organizations nearing `monthly_ai_budget_usd` and verify `402` budget stops are firing as expected.
3. Inspect `nexus.usage.logged` events for anomalous prompt/completion token counts.

## Safe Remediation

- Primary fix: **`feature_flag_off`** for `ai_expensive_models` (forces router onto cost-capped `local` / cached tier immediately without interrupting core document editing).
- Secondary fix: Confirm per-tenant budgets are clamped via Core API `PATCH /api/v1/orgs/{id}/quota`.
