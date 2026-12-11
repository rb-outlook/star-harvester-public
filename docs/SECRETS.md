# Secrets

- Copy `.env.example` to `.env` and fill in values locally.
- Never commit `.env`, keys, or PEM files (see `.gitignore`).
- The application reads only environment variable **names** in code; agents and docs must not embed secret values.

Required for normal operation:

- `GITHUB_TOKEN`: raises GitHub Search API limits and enables cloning private repos you are allowed to access.

Optional:

- `OPENAI_API_KEY`: generates monetization briefs via API; without it, the tool opens a local paste-prompt page and writes `business-plan.md`.
- `PRODUCTHUNT_API_KEY` / `PRODUCTHUNT_API_SECRET`: Product Hunt tab on the shortlist UI.