#!/usr/bin/env python3
"""Read exact benchmark release selectors from the native Maven manifests."""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

JAVA_ROOT = Path(__file__).resolve().parents[1]
NS = {"m": "http://maven.apache.org/POM/4.0.0"}
MODULES = {"parent": "pom.xml", "raw-jdbc": "raw-jdbc/pom.xml",
           "spring-batch": "spring-batch/pom.xml", "jberet": "jberet/pom.xml"}


def release_version(value: str) -> str:
    if not re.fullmatch(r"[0-9]+(?:\.[0-9A-Za-z_-]+)+", value) or re.search(
        r"SNAPSHOT|LATEST|RELEASE", value, re.IGNORECASE
    ):
        raise ValueError(f"expected exact literal release version, got {value!r}")
    return value


def pom_root(module: str) -> ET.Element:
    path = JAVA_ROOT / MODULES[module]
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"missing regular Maven manifest: {path}")
    return ET.parse(path).getroot()


def version(root: ET.Element, kind: str, group: str, artifact: str) -> str:
    selector = {"dependency": "m:dependencies/m:dependency",
                "plugin": "m:build/m:plugins/m:plugin"}[kind]
    matches = [
        node for node in root.findall(selector, NS)
        if node.findtext("m:groupId", default="", namespaces=NS) == group
        and node.findtext("m:artifactId", default="", namespaces=NS) == artifact
    ]
    if len(matches) != 1:
        raise ValueError(f"expected one {kind} {group}:{artifact}, got {len(matches)}")
    values = matches[0].findall("m:version", NS)
    if len(values) != 1:
        raise ValueError(f"expected one version for {group}:{artifact}")
    return release_version((values[0].text or "").strip())


def dependency_version(module: str, group: str, artifact: str) -> str:
    return version(pom_root(module), "dependency", group, artifact)


def enforcer_version() -> str:
    return version(pom_root("parent"), "plugin", "org.apache.maven.plugins", "maven-enforcer-plugin")


def main() -> None:
    if len(sys.argv) != 4 or sys.argv[1] not in MODULES:
        raise SystemExit("usage: benchmark_versions.py MODULE GROUP ARTIFACT")
    try:
        print(dependency_version(*sys.argv[1:]))
    except (ValueError, OSError, ET.ParseError) as exc:
        raise SystemExit(f"::error::{exc}") from exc


if __name__ == "__main__":
    main()
