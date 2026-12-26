"""Learned Laya judgment plus execution-readiness checks.

No folder/tag classification admission gates. Model approval never bypasses human
confirmation, native operation contracts, identity or descendant manifest checks.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import PurePath

from jev_clean.domain import engine
from jev_clean.domain.legacy_core import (
    ALREADY_GONE,
    INCOMPLETE_SCAN_ISSUE,
    MIXED_ARCHIVE_ISSUE,
    OWNER_STORE_ISSUE,
    PACKAGE_ARCHIVE_SUFFIXES,
    UNSUPPORTED_KIND_ISSUE,
    mixed_archive_directory,
    owner_store_overlaps,
)
from jev_clean.domain.models import Candidate, Decision

__all__ = [
    "ALREADY_GONE",
    "INCOMPLETE_SCAN_ISSUE",
    "MIXED_ARCHIVE_ISSUE",
    "OWNER_STORE_ISSUE",
    "PACKAGE_ARCHIVE_SUFFIXES",
    "UNSUPPORTED_KIND_ISSUE",
    "apply_policy",
    "mixed_archive_directory",
]

_DECISION_CODES = {
    "remove": 1,
    "review": 2,
    "keep": 3,
}


def apply_policy(
    item: Candidate, decision: Decision | None = None, owner_stores: Sequence[PurePath] = ()
) -> Candidate:
    """Preserve learned judgment separately from execution readiness.

    owner_stores are the verified stores of installed package managers. Moving one of them,
    a part of one, or a directory holding one to Trash bypasses its owner; only the owner's
    native operation is executable there, whatever the model chose.
    """
    path = PurePath(item.path)
    is_trash = item.operation == "trash"
    overlap = owner_store_overlaps(path, owner_stores) if is_trash and owner_stores else False
    mixed = (
        mixed_archive_directory(item)
        if is_trash and not item.execution_issue and item.unit == "directory"
        else False
    )

    if decision is None:
        decision_kind = 0
        prob_pos = False
        prob_argmax = False
    else:
        decision_kind = _DECISION_CODES.get(decision.choice, 4)
        rem_p = decision.probabilities.get("remove", 0)
        prob_pos = bool(rem_p > 0)
        prob_argmax = bool(rem_p >= max(decision.probabilities.values(), default=1))

    issue_code, eligible, recommended, _selectable = engine.eval_policy(
        symlink=bool(item.symlink),
        regular=bool(item.regular),
        is_directory=item.unit == "directory",
        is_trash_op=is_trash,
        scan_complete=bool(item.scan_complete),
        owner_store_overlap=overlap,
        mixed_archive=mixed,
        has_existing_issue=bool(item.execution_issue),
        decision_kind=decision_kind,
        remove_prob_positive=prob_pos,
        remove_prob_argmax=prob_argmax,
    )

    if issue_code == 0:
        execution_issue = ""
    elif issue_code == 1:
        execution_issue = item.execution_issue
    elif issue_code == 2:
        execution_issue = UNSUPPORTED_KIND_ISSUE
    elif issue_code == 3:
        execution_issue = INCOMPLETE_SCAN_ISSUE
    elif issue_code == 4:
        execution_issue = OWNER_STORE_ISSUE
    else:
        execution_issue = MIXED_ARCHIVE_ISSUE

    reason = f"Model chose {decision.choice}" if decision else "Awaiting mandatory model judgment"
    if decision and decision.agreement:
        reason += f" ({decision.agreement} answer orders agree)"
    if execution_issue:
        reason += "; " + execution_issue
    return replace(
        item,
        eligible=eligible,
        reason=reason,
        decision=decision,
        recommended=recommended,
        execution_issue=execution_issue,
    )
