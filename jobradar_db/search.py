"""Finds jobs with job-radar: shared by save_jobs.py and the collector service."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from job_radar import fx, pipeline
from job_radar.cli import load_yaml
from job_radar.models import Job
from job_radar.scoring import Profile


@dataclass
class SearchResult:
    jobs: list[Job]
    passed_keys: set[str]               # jobs that pass the filters in config.yaml
    fx_to_usd: dict[str, float]         # exchange rates used for the salaries


def find_jobs(config_path: str, profile_path: str) -> SearchResult:
    """Same preparation as job-radar's own CLI (job_radar/cli.py): search, dedupe, score, filter."""
    cfg = load_yaml(config_path)
    profile = Profile.from_dict(load_yaml(profile_path), base_dir=Path(profile_path).parent)
    cfg["search_terms"] = cfg.get("search_terms") or profile.target_roles
    cfg["_fields"] = profile.fields
    cfg["fx_to_usd"] = fx.resolve(cfg)

    jobs = pipeline.dedupe(pipeline.collect(cfg))
    pipeline.analyze(jobs, profile)
    passed, _ = pipeline.matches(jobs, cfg, profile)
    return SearchResult(jobs, {j.key for j in passed}, cfg["fx_to_usd"])
