# Changelog

## 0.2.0

- Add standalone multi-account adapters for DeepSeek, Moonshot CN, ChatAnywhere and MiniMax CN/international; explicitly mark SiliconCloud's retired endpoint unavailable.
- Add trusted active-provider discovery, explicit provider/account selection and shared endpoint/credential throttling.
- Keep separate monetary units, quota windows, per-resource policy, freshness, errors and historical memory watermarks.
- Preserve compatible v0.1.0 observations and watermarks without deleting legacy state.
- Extend administrator current/all/selected commands and bound context/memory batches.
- Prepare documentation and installation package; real API/QQ/vector-store acceptance pending, no release published.

## 0.1.0

- Initial preview: one DeepSeek account, timed and manual queries, bounded cache and atomic persistence.
- Configurable balance thresholds with hysteresis and significant-increase events.
- Temporary current-state context scoped to explicit sessions.
- Optional Mnemosyne 2.6.x event writes, bounded and rate limited.
- Public source repository under the MIT license; no tagged release yet.
