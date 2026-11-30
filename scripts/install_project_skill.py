#!/usr/bin/env python3
"""Install the research skill and its CLI in a single Codex project."""

from __future__ import annotations

import argparse
import shutil
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory


def install_project_skill(project: Path, *, upgrade: bool = False) -> Path:
    project = project.expanduser().resolve(strict=True)
    if not project.is_dir():
        raise ValueError(f"Expected an existing project directory: {project}")

    repo = Path(__file__).resolve().parents[1]
    agents = project / ".agents"
    skills = agents / "skills"
    if not skills.resolve().is_relative_to(project):
        raise ValueError(f"The project skills directory resolves outside the project: {skills}")
    target = skills / "research-loop"
    if target.is_symlink() or not target.resolve().is_relative_to(project):
        raise ValueError(f"Unexpected project skill location: {target}")
    if target.exists() and not upgrade:
        raise FileExistsError(f"An existing research-loop skill is already at {target}")

    skills.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".research-loop-install-", dir=agents) as staging:
        skill = Path(staging) / "research-loop"
        shutil.copytree(repo / "skills" / "research-loop", skill)
        scripts = skill / "scripts"
        scripts.mkdir(exist_ok=True)
        for name in ("research_loop.py", "method_discovery.py", "discovery_evaluation.py"):
            shutil.copy2(repo / "scripts" / name, scripts)
        if not target.exists():
            skill.rename(target)
        else:
            if not target.is_dir() or not (target / "SKILL.md").is_file():
                raise ValueError(f"Existing target is not a project skill: {target}")
            backup = agents / "research-loop-backups" / uuid.uuid4().hex
            if not backup.resolve().is_relative_to(project):
                raise ValueError(f"Backup location resolves outside the project: {backup}")
            backup.parent.mkdir(exist_ok=True)
            target.rename(backup)
            try:
                skill.rename(target)
            except OSError:
                if not target.exists():
                    backup.rename(target)
                raise
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path, help="Existing Codex project directory.")
    parser.add_argument("--upgrade", action="store_true", help="Upgrade an existing project skill, retaining its previous contents under .agents/research-loop-backups/")
    args = parser.parse_args()
    try:
        target = install_project_skill(args.project, upgrade=args.upgrade)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(target)


if __name__ == "__main__":
    main()
