"""Corrections to the map's pins made by hand, each with its reason.

locations.py pins a place at its oldest licence, which is usually the
original shop and sometimes is not: the original has moved, a caterer holds
an older permit under the same name, or the branch commenters mean opened
second. It also carries a merged spelling's pins to the key it is merged
into (locations.carry), which is wrong for the few spellings that are the
licensed name of some other business. Both are a person's judgement, so they
are kept here and applied on every run, where an edit to the JSON would last
until the next one.

Addresses are written as the city's list writes them and are only ever
looked up in it: a row can move, drop or refuse a pin the source gave, and
cannot make one up. A row whose address has left the list does nothing, and
locations.py says so.
"""

# (subreddit, licensed key, addresses or None for all of them, reason): pins
# that are not of the place commenters mean by the name, mostly because the
# licence is another business's.
NOT_THE_PLACE = [
    ("denverfood", "black box", None,
     "the licence is the music venue at 314 E 13th; the comments are about the Edgewater bakery"),
    ("denverfood", "flora", ("3500 CHESTNUT PL",),
     "another business; the Flora people mean is at 380 W 12th Ave, licensed as Flora Cafe"),
    ("FoodToronto", "library coffee", None,
     "a counter at 200 Wellington St W; commenters mean Library Specialty Coffee on Queen West"),
    ("denverfood", "molino", None,
     "a licence at 3330 N Mariposa St; Molino Chido is in the Stanley Marketplace, across the line in Aurora"),
    ("denverfood", "cruise room", None, "a counter at the airport; commenters mean the bar in the Oxford Hotel"),
    ("denverfood", "denver central market", None, "a stand at the airport; commenters mean the hall on Larimer in RiNo"),
    ("denverfood", "el chingon", None, "a stand at the airport; commenters mean the restaurant on Tennyson"),
    ("denverfood", "breckenridge brewery", None, "a bar at the airport; commenters mean the brewery in Littleton"),
    ("denverfood", "mercantile", None, "a counter at the airport; commenters mean the restaurant in Union Station"),
    ("denverfood", "voodoo donuts", None, "a stand at the airport; commenters mean the shop on South Broadway"),
    ("denverfood", "fat sully", None, "a counter at the airport; commenters mean the pizzerias in town"),
    ("denverfood", "steves snappin dogs", None, "a stand at the airport; commenters mean the one on Colfax"),
    ("denverfood", "qdoba", None, "one of a chain, at the airport; commenters mean others, in town"),
    ("FoodToronto", "balzacs", None, "a counter at the island airport; commenters mean the cafes in town"),
    ("FoodToronto", "balzacs coffee roasters", None, "the same counter, under its licensed name"),
    ("FoodSanDiego", "ambrogio", None, "a counter at the airport; commenters mean the restaurant in La Jolla"),
    ("FoodToronto", "dipped", None, "a unit on Dundas St W; commenters mean Dipped Donuts in Kensington Market"),
    ("FoodToronto", "sunnys", None, "a counter in Sunnybrook Hospital; commenters mean Sunnys Chinese in Kensington"),
    ("FoodToronto", "lunch lady", ("302 BRIDGELAND AVE", "12 DRUMMOND ST"),
     "a caterer of the same name; the restaurant is at 93 Ossington"),
    ("FoodSanDiego", "cheers", None, "a bar on Adams Ave; commenters mean the deli in San Carlos"),
    ("FoodSanDiego", "coyote cafe", None, "a cafe in Vista; commenters mean Cafe Coyote in Old Town"),
    ("FoodSanDiego", "las cuatro milpas", ("1857 LOGAN AVE",), "closed; the restaurant moved to 1985 National Ave"),
    ("FoodSanDiego", "ranchos", None, "a shop in Escondido; commenters mean Ranchos Cocina in North Park"),
    ("FoodSanDiego", "roses donuts", None, "a shop in El Cajon; commenters mean Rose Donuts in Linda Vista"),
    ("FoodSanDiego", "sidecar", None, "a bar on Morena Blvd; commenters mean Sidecar Doughnuts in Del Mar"),
]

# (subreddit, key, address, reason): the branch the map pins, ahead of the
# older licences.
FIRST = [
    ("denverfood", "little man ice cream", "2620 16TH ST", "the milk can in LoHi is the original"),
    ("denverfood", "corvus coffee", "1740 S BROADWAY", "the original shop and roastery"),
    ("denverfood", "aviano coffee", "244 N DETROIT ST", "the Cherry Creek North cafe; the oldest listed are at the airport"),
    ("denverfood", "modern market", "900 16TH ST A", "the one in town; the oldest listed is at the airport"),
    ("FoodToronto", "elm street italian deli", "15 ELM ST", "the original, which the name is taken from"),
    ("FoodToronto", "fresh", "386 BLOOR ST W", "the Annex branch commenters name; the oldest listed is in a mall"),
    ("FoodSanDiego", "desserts by clement", "1380 GARNET AVE D",
     "the Pacific Beach shop, which commenters call the main one"),
    ("FoodSanDiego", "eddie vs", "1270 PROSPECT ST", "nearly every comment that says where means La Jolla"),
    ("FoodSanDiego", "filippis", "1747 INDIA ST", "the Little Italy one, which most comments place"),
    ("FoodSanDiego", "humbertos", "1015 25TH ST", "the Golden Hill one, which most comments place"),
    ("FoodSanDiego", "tacos el gordo", "556 BROADWAY", "the first San Diego shop, in Chula Vista"),
    ("FoodSanDiego", "phils bbq", "3750 SPORTS ARENA BLVD",
     "the Point Loma one by the arena, which commenters mean"),
    ("FoodSanDiego", "taco stand", "621 PEARL ST", "the La Jolla original"),
    ("FoodSanDiego", "su pan bakery", "5006 EL CAJON BLVD", "the one nearly every comment places"),
    ("FoodSanDiego", "stella jeans ice cream", "4073 ADAMS AVE",
     "in the city, where the comments are; the other is in Carlsbad"),
]
