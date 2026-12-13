"""The words a street is written with: its type and its direction.

One table for everything that reads an address. city_restaurants.py splits a
suite off a San Diego street at the type word, and locations.py judges
whether the Census answered with the same street, so the two must know the
same words: with a list each, "2445 HOTEL CIRCLE 12" was split as a street
with no type by one and read as Hotel Cir by the other. Toronto's streets
use these and some of its own (city_restaurants.TORONTO_STREET_TYPES).

Nothing here imports the database, so locations.py can use it without
city_restaurants.py.
"""

# Every spelling of a street's type, folded to one, so "AVENUE" meets "AVE".
# "PZ" is San Diego County's own, for the mall at "415 PARKWAY PZ".
TYPES = {
    "AVE": "AVE", "AV": "AVE", "AVENUE": "AVE", "ST": "ST", "STREET": "ST", "RD": "RD", "ROAD": "RD",
    "DR": "DR", "DRIVE": "DR", "BLVD": "BLVD", "BL": "BLVD", "BOULEVARD": "BLVD", "WAY": "WAY", "LN": "LN",
    "LANE": "LN", "CT": "CT", "COURT": "CT", "PL": "PL", "PLACE": "PL", "CIR": "CIR", "CIRCLE": "CIR",
    "PKWY": "PKWY", "PARKWAY": "PKWY", "HWY": "HWY", "HY": "HWY", "HIGHWAY": "HWY", "TER": "TER",
    "TERRACE": "TER", "TRL": "TRL", "TRAIL": "TRL", "LOOP": "LOOP", "SQ": "SQ", "SQUARE": "SQ", "PLZ": "PLZ",
    "PLAZA": "PLZ", "PZ": "PLZ", "ROW": "ROW", "CTR": "CTR", "WALK": "WALK", "MALL": "MALL", "PT": "PT",
    "ALY": "ALY", "XING": "XING", "CV": "CV", "GLN": "GLN", "RDG": "RDG", "RUN": "RUN", "PASS": "PASS",
    "RTE": "RTE", "ROUTE": "RTE", "ESPLANADE": "ESPLANADE", "PROMENADE": "PROMENADE"}
# A highway's number is its name: what follows "HWY 101" is the unit, not the 101.
HIGHWAYS = frozenset(("HWY", "RTE"))

# Every spelling of a direction, folded to one, so "NORTH" meets "N".
DIRECTIONS = {"N": "N", "S": "S", "E": "E", "W": "W", "NE": "NE", "NW": "NW", "SE": "SE", "SW": "SW",
              "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W"}
