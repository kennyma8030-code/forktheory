"""Makes the files of the search data, in processes of its own.

searchpack._prepare runs it when a refresh moved a city and when the site
starts: `python -m app.searchprep`. It does what the web process would do
itself, three cities at a time, and leaves the files; the memory and the
seconds it took go with it.
"""

from concurrent.futures import ProcessPoolExecutor

import db
import subreddits

from . import queryvec, search, searchpack        # search, for the vocabularies it makes when a city changes

AT_ONCE = 3


def city(sub):
    searchpack._large_blocks_apart()
    conn = db.connect()
    try:
        searchpack.sync(conn, only=sub)
    finally:
        conn.close()


def main():
    conn = db.connect()
    try:
        subs = sorted(searchpack._versions(conn), key=lambda s: (s != subreddits.HOME, s))
    finally:
        conn.close()
    with ProcessPoolExecutor(AT_ONCE) as pool:
        made = pool.map(city, subs)
        if subs:
            queryvec.encoder()
        list(made)
    search.log.debug("search data is ready")


if __name__ == "__main__":
    main()
