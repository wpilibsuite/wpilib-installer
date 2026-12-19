"""Derive package ownership from normalized producer trees and verify reviewed pins."""

import hashlib
import re

from .common import canonical, safe_path
from .payload import validate_ownership, validate_records


def content_digest(records):
    """Hash portable relative paths and every installation-relevant record field."""
    return hashlib.sha256(canonical(records)).hexdigest()


def validate_pin(package, *, maven=False):
    if maven:
        if 'content_sha256' in package:
            raise ValueError('Maven digests belong in build receipts')
    elif not re.fullmatch('[0-9a-f]{64}', package.get('content_sha256', '')):
        raise ValueError('Missing normalized content digest for ' + package['id'])
    if 'files' in package:
        raise ValueError('A compact recipe cannot supply file records')
    for path in package.get('roots', []):
        safe_path(path)


def verify_content(package, records):
    actual = content_digest(records)
    if not records or actual != package.get('content_sha256'):
        raise ValueError(
            f"Normalized content differs for {package['id']}: got {actual}"
        )


def bind(packages, records, *, maven_ids=()):
    """Expand compact recipes in memory. A root selects a file or a whole subtree."""
    validate_records(records)
    validate_ownership(records)
    roots = {}
    selected = {}
    for package in packages:
        validate_pin(package, maven=package['id'] in maven_ids)
        component = package['id']
        if component in selected:
            raise ValueError('Duplicate package: ' + component)
        selected[component] = {}
        for root in package.get('roots', []):
            if root in roots:
                raise ValueError('Duplicate package root: ' + root)
            roots[root] = component
    missing = set(roots)
    for path, record in records.items():
        if len(packages) == 1 and not roots:
            owner = packages[0]['id']
        else:
            parts = path.split('/')
            matches = [
                prefix
                for i in range(1, len(parts) + 1)
                if (prefix := '/'.join(parts[:i])) in roots
            ]
            if len(matches) != 1:
                raise ValueError('Missing or ambiguous package owner: ' + path)
            missing.discard(matches[0])
            owner = roots[matches[0]]
        selected[owner][path] = record
    if missing:
        raise ValueError('Missing package root: ' + min(missing))
    for package in packages:
        files = selected[package['id']]
        if not files:
            raise ValueError('Empty package: ' + package['id'])
        if package['id'] not in maven_ids:
            verify_content(package, files)
        # Preserve the original expanded package shape for immutable spec hashes.
        package.pop('content_sha256', None)
        package.pop('content_source', None)
        package.pop('roots', None)
        package['files'] = files
