"""Makes the files of the search data, in a process of its own.

searchpack._prepare runs it when a refresh moved a city and when the site
starts: `python -m app.searchprep`. It does what the web process would do
itself and leaves the files; the memory and the seconds it took go with it.

One city after another. Three at a time were done in half the seconds, but
needed 780 MB for them, beside a web process that has 1 GB with it.
"""

import sys

import db
import subreddits

from . import memory, queryvec, search, searchpack        # search, for the vocabularies it makes when a city changes


def main(subs):
    """subs: the cities to make files for; none given, all."""
    memory.keep_small()
    conn = db.connect()
    try:
        searchpack.patient(conn)
        queryvec.encoder()
        for sub in sorted(subs or searchpack._versions(conn), key=lambda s: (s != subreddits.HOME, s)):
            searchpack.sync(conn, only=sub)
            search.forget()
            memory.give_back()
    finally:
        conn.close()
    search.log.debug("search data is ready")


if __name__ == "__main__":
    main(sys.argv[1:])
