"""
Manifest loader and validator for the LLM Router.

Loads deployment topology from LLM_ROUTER_CONFIG_JSON or LLM_ROUTER_CONFIG_FILE,
validates aliases, fallback groups, deployments, api_key_env references,
and quota scopes.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

logger = logging.getLogger(__name__)


# ─── Data Models ───────────────────────────────────────────────────────────────


@dataclass
class DeploymentCapabilities:
    """Feature flags for a deployment."""

    supports_reasoning: bool = True
    supports_json_mode: bool = True
    supports_extra_body: bool = True
    thinking_budget: int = 0


@dataclass
class Deployment:
    """A concrete key/model/provider pair that can serve LLM requests."""

    route_id: str
    alias_group: str
    provider: str               # gemini, openrouter
    model: str                  # litellm model string
    api_key_env: str            # env var name (NOT the raw secret)
    priority: int = 10
    quota_scope: str = ""       # defaults to route_id if empty
    max_concurrency: int = 4
    enabled: bool = True
    rpm: int = 0                # 0 = unlimited
    tpm: int = 0                # 0 = unlimited
    capabilities: DeploymentCapabilities = field(
        default_factory=DeploymentCapabilities
    )

    def __post_init__(self) -> None:
        if not self.quota_scope:
            self.quota_scope = self.route_id

    @property
    def api_key(self) -> str:
        """Resolve the actual API key from environment."""
        val = os.environ.get(self.api_key_env, "")
        if not val:
            logger.warning(
                "Deployment %s: env var %s is empty or not set",
                self.route_id,
                self.api_key_env,
            )
        return val


@dataclass
class AliasConfig:
    """Mapping of a logical alias to ordered fallback groups."""

    name: str
    fallback_groups: list[str]


@dataclass
class RouterManifest:
    """Complete routing topology loaded from config."""

    aliases: dict[str, AliasConfig]
    deployments: dict[str, Deployment]  # keyed by route_id
    alias_groups: dict[str, list[Deployment]]  # keyed by alias_group name

    def get_routes_for_alias(self, alias: str) -> list[Deployment]:
        """Resolve an alias into an ordered list of deployments.

        Returns deployments ordered by fallback group order, then by priority
        within each group.
        """
        alias_cfg = self.aliases.get(alias)
        if alias_cfg is None:
            logger.warning("Unknown alias %r, returning all enabled routes", alias)
            return sorted(
                [d for d in self.deployments.values() if d.enabled],
                key=lambda d: d.priority,
            )

        routes: list[Deployment] = []
        for group_name in alias_cfg.fallback_groups:
            group_routes = self.alias_groups.get(group_name, [])
            # Within each group, sort by priority (lower = preferred)
            sorted_group = sorted(
                [r for r in group_routes if r.enabled],
                key=lambda d: d.priority,
            )
            routes.extend(sorted_group)

        return routes


# ─── Loader ────────────────────────────────────────────────────────────────────


def load_manifest(
    config_json: str | None = None,
    config_file: str | None = None,
) -> RouterManifest:
    """Load and validate the router manifest.

    Priority: config_json env/arg → config_file env/arg → default example.

    Raises ValueError for invalid configurations.
    """
    raw: dict[str, Any] = {}

    # 1. Try JSON string (env or argument)
    json_str = config_json or os.environ.get("LLM_ROUTER_CONFIG_JSON", "")
    if json_str.strip():
        try:
            raw = json.loads(json_str)
            logger.info("Loaded manifest from LLM_ROUTER_CONFIG_JSON")
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid LLM_ROUTER_CONFIG_JSON: {e}") from e

    # 2. Try YAML/JSON file
    if not raw:
        file_path = config_file or os.environ.get("LLM_ROUTER_CONFIG_FILE", "")
        if file_path:
            path = Path(file_path)
            if not path.exists():
                raise ValueError(f"Config file not found: {path}")
            text = path.read_text(encoding="utf-8")
            try:
                raw = yaml.safe_load(text) or {}
                logger.info("Loaded manifest from %s", path)
            except yaml.YAMLError as e:
                raise ValueError(f"Invalid YAML in {path}: {e}") from e

    if not raw:
        raise ValueError(
            "No router manifest provided. "
            "Set LLM_ROUTER_CONFIG_JSON or LLM_ROUTER_CONFIG_FILE."
        )

    return _validate_manifest(raw)


def _validate_manifest(raw: dict[str, Any]) -> RouterManifest:
    """Validate raw config dict and build a RouterManifest."""

    # ── Parse deployments ─────────────────────────────────────────────────
    raw_deployments = raw.get("deployments", [])
    if not raw_deployments:
        raise ValueError("Manifest must define at least one deployment")

    deployments: dict[str, Deployment] = {}
    alias_groups: dict[str, list[Deployment]] = {}

    for i, d in enumerate(raw_deployments):
        route_id = d.get("route_id", "")
        if not route_id:
            raise ValueError(f"Deployment #{i} is missing route_id")
        if route_id in deployments:
            raise ValueError(f"Duplicate route_id: {route_id}")

        alias_group = d.get("alias_group", "")
        if not alias_group:
            raise ValueError(f"Deployment {route_id} is missing alias_group")

        provider = d.get("provider", "")
        model = d.get("model", "")
        api_key_env = d.get("api_key_env", "")

        if not provider:
            raise ValueError(f"Deployment {route_id} is missing provider")
        if not model:
            raise ValueError(f"Deployment {route_id} is missing model")
        if not api_key_env:
            raise ValueError(f"Deployment {route_id} is missing api_key_env")

        caps_raw = d.get("capabilities", {})
        capabilities = DeploymentCapabilities(
            supports_reasoning=caps_raw.get("supports_reasoning", True),
            supports_json_mode=caps_raw.get("supports_json_mode", True),
            supports_extra_body=caps_raw.get("supports_extra_body", True),
            thinking_budget=int(caps_raw.get("thinking_budget", 0)),
        )

        deployment = Deployment(
            route_id=route_id,
            alias_group=alias_group,
            provider=provider,
            model=model,
            api_key_env=api_key_env,
            priority=int(d.get("priority", 10)),
            quota_scope=d.get("quota_scope", ""),
            max_concurrency=int(d.get("max_concurrency", 4)),
            enabled=bool(d.get("enabled", True)),
            rpm=int(d.get("rpm", 0)),
            tpm=int(d.get("tpm", 0)),
            capabilities=capabilities,
        )

        deployments[route_id] = deployment

        if alias_group not in alias_groups:
            alias_groups[alias_group] = []
        alias_groups[alias_group].append(deployment)

    # ── Parse aliases ─────────────────────────────────────────────────────
    raw_aliases = raw.get("aliases", {})
    aliases: dict[str, AliasConfig] = {}

    for name, cfg in raw_aliases.items():
        fallback_groups = cfg.get("fallback_groups", [])
        if not fallback_groups:
            raise ValueError(f"Alias {name!r} has no fallback_groups")

        # Validate that all referenced groups exist
        for group in fallback_groups:
            if group not in alias_groups:
                raise ValueError(
                    f"Alias {name!r} references unknown group {group!r}. "
                    f"Available groups: {list(alias_groups.keys())}"
                )

        aliases[name] = AliasConfig(name=name, fallback_groups=fallback_groups)

    if not aliases:
        logger.warning("No aliases defined — routes will only be accessible by route_id")

    logger.info(
        "Manifest validated: %d deployments, %d alias groups, %d aliases",
        len(deployments),
        len(alias_groups),
        len(aliases),
    )

    return RouterManifest(
        aliases=aliases,
        deployments=deployments,
        alias_groups=alias_groups,
    )
