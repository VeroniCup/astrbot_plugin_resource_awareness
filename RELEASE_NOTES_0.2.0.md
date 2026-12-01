# v0.2.0 release preparation

Status: prepared for review; not published.

## Changes

- Default host credential reuse without entering Keys again; reconcile rotation, replacement, deletion and routing changes before sampling.
- Chinese administrator summaries default to the monitoring scope, show fresh exact values and omit model instructions. Both commands enforce the session allowlist.
- Keep legacy memory retry gates and watermarks; deduplicate concurrent send hooks. See DEPLOYMENT_PLAN_0.2.0.md for configuration changes and deferred deployment.

- Standalone multi-provider, multi-account resource awareness using independently implemented adapters.
- DeepSeek currency balances, domestic Moonshot available balance, ChatAnywhere direct balance query and MiniMax CN/international money or Token/M Plan quota resources.
- Active AstrBot Provider recognition, explicit monitored providers/accounts and per-account credential/endpoint deduplication.
- Resource-specific polling, freshness, thresholds, hysteresis, errors, histories and memory watermarks.
- Administrator current/all/selected status and refresh commands, strict endpoint validation, atomic state and isolated query failures/backoff.
- Existing session visibility, summary/exact disclosure, temporary context and optional Mnemosyne retained; bounded context and memory batches.
- Legacy v0.1.0 configuration retained; compatible DeepSeek observations and watermarks migrate without deleting state.json.

## Compatibility limits requiring review

- SiliconCloud's official user/info endpoint is retired: provider is recognized and marked endpoint_retired. No verified replacement or balance is claimed.
- MiniMax monetary currency is not present in the inspected first-party CLI schema; account_currency remains explicit. Subscription resources use reported percentages, not inferred Token counts; missing/ambiguous data stays unknown.
- MiniMax OAuth, international Moonshot balance, arbitrary reseller endpoints, Token pricing and usage estimation are outside this release.
- Adapter schemas are verified against current documentation and first-party source, but account/plan entitlements can differ. Real API, QQ and actual Mnemosyne storage acceptance remain pending.
- Mocked tests and actual host-object compatibility checks do not constitute live provider validation.

## Upgrade

Keep a backup of plugin data and configuration. Existing DeepSeek root settings continue to work as legacy; configure accounts/monitored_provider_ids to expand monitoring. Add extra aliases to additional_accounts only when they should enter the authorized session's AI context and history. No new runtime dependencies. MIT retained; Balance Get inspiration credited without source copying.

Validate installation from the prepared ZIP and review the above limitations before creating a tag/Release or submitting to the market.
