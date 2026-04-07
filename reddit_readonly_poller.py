import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List

import requests
from dotenv import load_dotenv

REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
REDDIT_API_BASE = "https://oauth.reddit.com"


@dataclass
class RedditConfig:
    client_id: str
    client_secret: str
    user_agent: str
    subreddits: List[str]
    interval_seconds: int
    post_limit: int
    top_time_filter: str
    request_timeout: int


class RedditReadOnlyClient:
    def __init__(self, config: RedditConfig) -> None:
        self.config = config
        self._token = ""
        self._token_expires_at = 0.0

    def _refresh_token_if_needed(self) -> None:
        now = time.time()
        if self._token and now < self._token_expires_at:
            return

        response = requests.post(
            REDDIT_TOKEN_URL,
            auth=(self.config.client_id, self.config.client_secret),
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": self.config.user_agent},
            timeout=self.config.request_timeout,
        )
        response.raise_for_status()

        payload = response.json()
        self._token = payload["access_token"]
        expires_in = int(payload.get("expires_in", 3600))
        self._token_expires_at = now + max(60, expires_in - 60)

    def _get(self, endpoint: str, params: Dict[str, str]) -> Dict:
        self._refresh_token_if_needed()

        response = requests.get(
            f"{REDDIT_API_BASE}{endpoint}",
            params=params,
            headers={
                "Authorization": f"Bearer {self._token}",
                "User-Agent": self.config.user_agent,
            },
            timeout=self.config.request_timeout,
        )
        response.raise_for_status()
        return response.json()

    def fetch_hot(self, subreddit: str) -> Dict:
        return self._get(
            endpoint=f"/r/{subreddit}/hot",
            params={"limit": str(self.config.post_limit)},
        )

    def fetch_top(self, subreddit: str) -> Dict:
        return self._get(
            endpoint=f"/r/{subreddit}/top",
            params={
                "limit": str(self.config.post_limit),
                "t": self.config.top_time_filter,
            },
        )


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only Reddit API poller for /hot and /top endpoints."
    )
    parser.add_argument(
        "--subreddits",
        nargs="+",
        default=["technology", "cybersecurity"],
        help="List of subreddit names without /r/ prefix.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="Polling interval in seconds (default: 300).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Number of posts to fetch per endpoint (default: 10).",
    )
    parser.add_argument(
        "--top-time",
        default="day",
        choices=["hour", "day", "week", "month", "year", "all"],
        help="Time filter for /top endpoint (default: day).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=20,
        help="Request timeout in seconds (default: 20).",
    )
    return parser.parse_args(list(argv))


def load_config(args: argparse.Namespace) -> RedditConfig:
    client_id = os.getenv("REDDIT_CLIENT_ID", "").strip()
    client_secret = os.getenv("REDDIT_CLIENT_SECRET", "").strip()
    user_agent = os.getenv("REDDIT_USER_AGENT", "").strip()

    missing = []
    if not client_id:
        missing.append("REDDIT_CLIENT_ID")
    if not client_secret:
        missing.append("REDDIT_CLIENT_SECRET")
    if not user_agent:
        missing.append("REDDIT_USER_AGENT")

    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

    if args.interval <= 0:
        raise ValueError("--interval must be > 0")
    if args.limit <= 0:
        raise ValueError("--limit must be > 0")

    return RedditConfig(
        client_id=client_id,
        client_secret=client_secret,
        user_agent=user_agent,
        subreddits=[s.strip().lower() for s in args.subreddits if s.strip()],
        interval_seconds=args.interval,
        post_limit=args.limit,
        top_time_filter=args.top_time,
        request_timeout=args.timeout,
    )


def summarize_listing(label: str, subreddit: str, payload: Dict) -> None:
    children = payload.get("data", {}).get("children", [])
    logging.info("[%s] /r/%s -> %d posts", label, subreddit, len(children))

    for post in children[:3]:
        data = post.get("data", {})
        title = data.get("title", "<no title>").replace("\n", " ")
        score = data.get("score", 0)
        permalink = data.get("permalink", "")
        logging.info("  - score=%s | %s | https://reddit.com%s", score, title, permalink)


def poll_forever(client: RedditReadOnlyClient, config: RedditConfig) -> None:
    logging.info(
        "Starting read-only poller. subreddits=%s interval=%ss",
        ",".join(config.subreddits),
        config.interval_seconds,
    )

    while True:
        cycle_started = time.time()

        for subreddit in config.subreddits:
            try:
                hot_payload = client.fetch_hot(subreddit)
                summarize_listing("hot", subreddit, hot_payload)
            except requests.RequestException as exc:
                logging.error("Failed GET /r/%s/hot: %s", subreddit, exc)

            try:
                top_payload = client.fetch_top(subreddit)
                summarize_listing("top", subreddit, top_payload)
            except requests.RequestException as exc:
                logging.error("Failed GET /r/%s/top: %s", subreddit, exc)

        elapsed = time.time() - cycle_started
        sleep_for = max(0, config.interval_seconds - int(elapsed))
        logging.info("Cycle complete. Sleeping %ss", sleep_for)
        time.sleep(sleep_for)


def main(argv: Iterable[str]) -> int:
    load_dotenv()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    try:
        args = parse_args(argv)
        config = load_config(args)
    except ValueError as exc:
        logging.error(str(exc))
        return 1

    client = RedditReadOnlyClient(config)

    try:
        poll_forever(client, config)
    except KeyboardInterrupt:
        logging.info("Received interrupt, exiting.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
