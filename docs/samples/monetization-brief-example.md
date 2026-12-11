# Monetization Brief (example output)

This is a redacted sample of what Star Harvester writes when `OPENAI_API_KEY` is unset: metadata plus a paste-ready prompt. Sensitive paths and local machine details are omitted.

---

Repo: [xai-org/grok-build](https://github.com/xai-org/grok-build)  
Stars: (varies)  
Language: Rust  
License: Apache-2.0 (permissive)

License constraint: Permissive license allows broad commercial use, including SaaS and proprietary derivatives, subject to attribution.

## Prompt to paste

```
You are a pragmatic technical business analyst. Given an open-source GitHub repo, write a concise, realistic monetization brief. Be specific and avoid hype. Do not propose anything the license forbids.

REPO: xai-org/grok-build
DESCRIPTION: Terminal-based AI coding agent (TUI), interactive and scriptable.
LANGUAGE: Rust
DETECTED STACK: rust
LOCAL BUILD: (success or failed : see build-report.md)
LICENSE: Apache-2.0 -> permissive

Write sections:
1. Executive summary (3-5 sentences)
2. Target customers and pain points
3. Productization options (hosted, support, enterprise, marketplace)
4. Risks and moat
5. Suggested next steps for a solo builder or small team
```

## Notes

- Replace repo fields with your nightly run output.
- `build-report.md` in `output/<owner>__<repo>/` documents the sandboxed Docker build attempt.
- Generated HTML under `plans/` is optional static hosting output; this public repo does not ship nightly generated plans.