"""Controlled live verification script for proxy-routed /health and TMview /search.

Usage:
    Configure PROXY_URLS or PROXY_URL in your environment or local .env file, then run:
        python scripts/verify_tmview.py --health-only
        python scripts/verify_tmview.py --query nike --page 1
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.adapters.tmview import TMviewAdapter
from src.config import AppConfig
from src.exceptions import BridgeError
from src.services.http_client import HttpClient
from src.services.proxy import ProxyManager, fetch_egress_ip


def load_dotenv_file(env_path: Path) -> None:
    """Populate unset environment variables from a local .env file without extra dependencies."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cleaned_key = key.strip()
        cleaned_value = value.strip().strip('"').strip("'")
        if cleaned_key:
            os.environ.setdefault(cleaned_key, cleaned_value)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run a single proxy-routed health check and optional TMview search."
    )
    parser.add_argument("--query", default="nike", help="Trademark search term")
    parser.add_argument("--page", default="1", help="1-based page number")
    parser.add_argument(
        "--health-only",
        action="store_true",
        help="Verify only proxy egress IP via the IP-echo endpoint without calling TMview",
    )
    args = parser.parse_args()

    load_dotenv_file(PROJECT_ROOT / ".env")

    try:
        config = AppConfig.from_env()
        if not config.proxy_urls:
            print(
                "[BLOCKED] Live verification requires PROXY_URLS or PROXY_URL to be set. "
                "Direct egress fallback is disabled.",
                file=sys.stderr,
            )
            return 2

        proxy_manager = ProxyManager.from_config(config)
        route = proxy_manager.select_route()
        client = HttpClient(
            connect_timeout=config.connect_timeout,
            read_timeout=config.read_timeout,
            max_retries=config.max_retries,
            request_delay_seconds=config.request_delay_seconds,
        )

        egress_ip = fetch_egress_ip(client, config.ip_echo_url, route)
        report: dict[str, object] = {
            "proxy_route": route.redacted_url,
            "egress_ip": egress_ip,
            "health": {"status": "ok", "egress_ip": egress_ip},
        }

        if not args.health_only:
            adapter = TMviewAdapter(config=config, http_client=client)
            result = adapter.search(
                args.query,
                args.page,
                proxy_url=route.url,
                egress_ip=egress_ip,
            )
            first = result.results[0] if result.results else None
            report["search"] = {
                "query": result.query,
                "page": result.page,
                "total_results": result.total_results,
                "count": result.count,
                "fetched_live_at": result.fetched_live_at,
                "sample_record_meta": (
                    {
                        "name": first.name,
                        "office": first.office,
                        "status": first.status,
                        "nice_classes": first.nice_classes,
                        "st13": first.st13,
                        "source_url": first.source_url,
                    }
                    if first is not None
                    else None
                ),
            }

        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    except BridgeError as exc:
        print(f"[{exc.error_code}] HTTP {exc.status_code}: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
