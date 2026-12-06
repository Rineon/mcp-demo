# Engine provenance

Copied byte-for-byte on 2026-11-08 from the local project source. No production network access was performed.
Only these four pure Python calculation modules are vendored. Their imports use the standard library and one another; no transport, credentials, market client, or runtime configuration is included.

| Local source | Original SHA-256 |
| --- | --- |
| `mcp-fusion-service/src/fusion_service/core.py` | `348e6e0fa62c28bed2d8a3ed573a64bc0767126611d4a4b2b7f77eea9c092daf` |
| `mcp-fusion-service/src/fusion_service/rules.py` | `40e951702ab85408082ec18d437a2685c5b3526c3ee03780bb9c45dc51b0678a` |
| `mcp-fusion-service/src/fusion_service/pricing.py` | `e02b79b1f1a38747c78c2f855d81641480fb6b3e3445c18f4af9bf3e0996e466` |
| `mcp-fusion-service/src/fusion_service/planner.py` | `9bf9b73489100a4c33264679f4d087855e6105a538c93d4781c3fe62b464dbf7` |

These hashes identify the local source snapshot, not a claim that the current production planner uses the same release.
The demo uses synthetic equipment identifiers, assumed acquisition prices, and synthetic inventory; it neither executes fusion nor bids or purchases.
Core growth and fee rules were reconstructed and tested against saved game previews. Unknown templates retain explicit scenario fees; no real-template fee is inferred from a simplified schema.
