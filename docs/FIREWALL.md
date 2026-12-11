# Firewall

Star Harvester discovers public GitHub repositories and may clone and build them inside Docker. Some names and topics must never be touched (legal, policy, or out-of-scope work).

## Always blocked (code)

- Specific repos listed in `src/star_harvester/firewall.py` (`HARD_BLOCKED_REPOS`)
- Keywords in `HARD_BLOCKED_KEYWORDS` and `config.yaml` under `firewall.keywords`

Candidates that match are dropped before cloning. The nightly shortlist and `discover --show-blocked` surface skip reasons.

## Config extras

Add more without editing code:

```yaml
firewall:
  extra_blocked_repos: ["owner/name"]
  extra_blocked_owners: ["some-org"]
  keywords: ["example-brand"]
```