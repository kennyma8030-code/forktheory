"""What a place is called on the page."""

import string


def display_name(official, entity_key):
    """The city lists names in capitals (KATZ'S DELICATESSEN). capwords, not
    str.title(), because title() capitalises after apostrophes: Katz'S."""
    if not official:
        return string.capwords(entity_key)
    return string.capwords(official.lower()) if official.isupper() else official
