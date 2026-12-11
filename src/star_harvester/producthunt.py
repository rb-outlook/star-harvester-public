"""Product Hunt top-products client (v2 GraphQL API).

Informational only: the selection page shows the top N Product Hunt posts as a
second tab for awareness. These are not cloned/built (many aren't open source);
the clone/build/monetize pipeline runs on the GitHub tab's selection.

Requires PRODUCTHUNT_API_KEY and PRODUCTHUNT_API_SECRET in .env (from
https://www.producthunt.com/v2/oauth/applications). The client exchanges them
for a short-lived access token via OAuth client_credentials. Referenced by name
only, per docs/SECRETS.md.
"""

from __future__ import annotations

import httpx
from pydantic import BaseModel

from star_harvester.config import AppContext

PH_ENDPOINT = "https://api.producthunt.com/v2/api/graphql"
PH_TOKEN_URL = "https://api.producthunt.com/v2/oauth/token"

_QUERY = """
query TopPosts($first: Int!, $order: PostsOrder!) {
  posts(first: $first, order: $order) {
    edges {
      node {
        name
        tagline
        votesCount
        commentsCount
        url
        website
        thumbnail { url }
        topics(first: 5) { edges { node { name } } }
      }
    }
  }
}
"""


class PHProduct(BaseModel):
    name: str
    tagline: str | None = None
    votes_count: int = 0
    comments_count: int = 0
    url: str = ""
    website: str | None = None
    topics: list[str] = []
    thumbnail_url: str | None = None

    @classmethod
    def from_node(cls, node: dict) -> "PHProduct":
        topics = [
            e["node"]["name"]
            for e in ((node.get("topics") or {}).get("edges") or [])
            if e.get("node")
        ]
        thumb = (node.get("thumbnail") or {}).get("url")
        return cls(
            name=node.get("name", ""),
            tagline=node.get("tagline"),
            votes_count=int(node.get("votesCount") or 0),
            comments_count=int(node.get("commentsCount") or 0),
            url=node.get("url", ""),
            website=node.get("website") or None,
            topics=topics,
            thumbnail_url=thumb,
        )


def _client_credentials_token(api_key: str, api_secret: str) -> str:
    """Exchange API key + secret for a bearer access token."""
    with httpx.Client(timeout=20) as client:
        resp = client.post(
            PH_TOKEN_URL,
            json={
                "client_id": api_key,
                "client_secret": api_secret,
                "grant_type": "client_credentials",
            },
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "star-harvester",
            },
        )
    if resp.status_code != 200:
        raise RuntimeError(f"token HTTP {resp.status_code}")
    token = (resp.json() or {}).get("access_token")
    if not token:
        raise RuntimeError("token response missing access_token")
    return token


def fetch_top(ctx: AppContext) -> tuple[list[PHProduct], str]:
    """Return (products, status). status is 'ok', 'no_token', or 'error: ...'."""
    cfg = ctx.config.producthunt
    api_key = ctx.secrets.producthunt_api_key
    api_secret = ctx.secrets.producthunt_api_secret
    if not api_key or not api_secret:
        return [], "no_token"

    try:
        access_token = _client_credentials_token(api_key, api_secret)
    except (httpx.HTTPError, RuntimeError) as exc:
        return [], f"error: {exc}"

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "star-harvester",
    }
    payload = {
        "query": _QUERY,
        "variables": {"first": cfg.limit, "order": cfg.order},
    }
    try:
        with httpx.Client(timeout=20) as client:
            resp = client.post(PH_ENDPOINT, json=payload, headers=headers)
        if resp.status_code != 200:
            return [], f"error: HTTP {resp.status_code}"
        body = resp.json()
        if body.get("errors"):
            msg = body["errors"][0].get("message", "unknown GraphQL error")
            return [], f"error: {msg}"
        edges = (((body.get("data") or {}).get("posts") or {}).get("edges")) or []
        products = [PHProduct.from_node(e["node"]) for e in edges if e.get("node")]
        return products, "ok"
    except httpx.HTTPError as exc:
        return [], f"error: {exc}"
