from enum import StrEnum


class Role(StrEnum):
    author = "author"
    reviewer = "reviewer"
    publisher = "publisher"
    admin = "admin"


VALID_ROLES = frozenset(r.value for r in Role)
