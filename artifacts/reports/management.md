# RecoverReady Management Summary

**AT_RISK** — WL001 under SCN001.

Data loss: 1440.0 minutes (RPO met: False). Estimated recovery: 68.7 minutes (RTO met: False).

Recovery point: RP00002; location: TGT004.

## Risks

- RPO exceeded: 1440.0 > 15.0 minutes
- RTO exceeded: 68.7 > 60.0 minutes

## Next actions

- Increase backup frequency or reduce the required data-loss window.
- Increase effective bandwidth, restore throughput, or recovery concurrency.

Synthetic controlled restores passed: True.
