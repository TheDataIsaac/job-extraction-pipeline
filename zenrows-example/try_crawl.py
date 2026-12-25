"""Ask ZenRows Crawl for the posting links on a careers page. depth=1 means the links on the
start page only."""

import re
import time

import requests
from fetch_pages import Settings
from find_postings import POSTING_LINK

START = "https://canonical.com/careers/all"
CRAWLS = "https://api.zenrows.com/v1/crawls"
POLL_INTERVAL_SECONDS = 3
MAX_POLLS = 60


def main() -> None:
    headers = {"X-API-Key": Settings().zenrows_api_key}
    body = {"url": START, "depth": 1, "max_pages": 3, "include_patterns": ["/careers/"]}
    response = requests.post(CRAWLS, json=body, headers=headers, timeout=60)
    response.raise_for_status()
    crawl = response.json()

    # A crawl runs in the background, so check on it every few seconds until it ends.
    polls = 0
    while crawl.get("status") == "running":
        if polls >= MAX_POLLS:
            raise TimeoutError(
                f"Crawl {crawl.get('crawl_id')} did not finish after {MAX_POLLS} polls"
            )
        time.sleep(POLL_INTERVAL_SECONDS)
        polls += 1
        poll_response = requests.get(f"{CRAWLS}/{crawl['crawl_id']}", headers=headers, timeout=60)
        poll_response.raise_for_status()
        crawl = poll_response.json()

    links = [result["url"] for result in crawl.get("results", [])]
    postings = [link for link in links if re.search(POSTING_LINK, link)]
    print(f"status: {crawl.get('status')}, coverage: {crawl.get('coverage')}")
    print(f"{len(links)} links found, {len(postings)} of them are postings")
    for link in links:
        print(" ", link)


if __name__ == "__main__":
    main()
