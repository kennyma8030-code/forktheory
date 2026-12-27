"""The words of a restaurant search that mean the same thing everywhere.

What a city's own comments call its cuisines, areas and dishes comes out of
the database (app/meaning.py). This file is what the database cannot say by
itself: that Sichuan is Chinese, that "bbq" and "barbecue" are one thing,
that someone who types "not too loud" wants somewhere quiet. It is data and
no code, so that a wrong reading is fixed by editing a line here.

Everything is written as search.fold leaves a query: lower case, no accents,
no apostrophes, no punctuation.
"""

# name | the official labels that say it | how it is asked for, which commenters' tags use as well
#      | tags that only ever belong to it | narrower cuisines it takes in
#
# A tag in the fourth column marks a place as this cuisine but is not turned
# into it when typed: a search for "trattoria" keeps its own word.
_CUISINES = """
Italian | Italian | italian, italian food, italian american, sicilian, roman | trattoria, osteria, red sauce, red sauce italian, old school italian, fresh pasta, pasta, tuscan, northern italian, southern italian |
Pizza | Pizza | pizza, pizzas, slice, slices, slice shop, slice joint, pizza by the slice, pizzeria, pizza place, pizza joint, pizza shop | slice shop, ny style pizza, new york style pizza, neapolitan pizza, detroit style pizza, deep dish, deep dish pizza, tavern style, tavern style pizza, thin crust, pan pizza, stuffed pizza, pizza by the slice, square pizza, detroit style, new haven style, coal oven, by the slice, ny pizza |
French | French, New French, Haute Cuisine | french, french food | french bistro, bistro, brasserie |
Spanish | Spanish, Tapas, Basque | spanish, spanish food | tapas, paella, basque, catalan |
Portuguese | Portuguese | portuguese | |
Greek | Greek | greek, greek food | taverna, gyro, gyros, souvlaki |
German | German | german, bavarian | beer hall, schnitzel |
Austrian | | austrian, viennese | |
Belgian | | belgian | |
British | English | british, english, scottish | british pub, english pub |
Irish | Irish | irish | irish pub |
Scandinavian | Scandinavian | scandinavian, nordic, swedish, danish, norwegian, finnish | |
Polish | Polish | polish | pierogi, paczki |
Ukrainian | | ukrainian | |
Russian | Russian | russian | |
Georgian | | georgian | khachapuri |
Hungarian | | hungarian | |
Czech | Czech | czech | |
Romanian | | romanian | |
Balkan | | balkan, serbian, bosnian, albanian, croatian, bulgarian | |
Armenian | Armenian | armenian | |
Uzbek | | uzbek, central asian, kazakh, bukharian | |
Eastern European | Eastern European | eastern european, east european | | Polish, Ukrainian, Russian, Georgian, Hungarian, Czech, Romanian, Balkan
Turkish | Turkish | turkish | doner, doner kebab |
Lebanese | Lebanese | lebanese | |
Israeli | | israeli | |
Palestinian | | palestinian | |
Syrian | | syrian | |
Yemeni | | yemeni, yemenite | |
Iraqi | | iraqi, assyrian, chaldean | |
Kurdish | | kurdish | |
Egyptian | Egyptian | egyptian | |
Persian | Iranian | persian, iranian | |
Moroccan | Moroccan | moroccan | tagine |
Afghan | Afghan | afghan, afghani | |
Middle Eastern | Middle Eastern | middle eastern, mideast, arabic, arab, levantine | shawarma, falafel, hummus | Lebanese, Israeli, Palestinian, Syrian, Yemeni, Iraqi, Kurdish, Egyptian, Persian, Turkish
Mediterranean | Mediterranean | mediterranean | mezze | Greek, Turkish, Lebanese, Israeli
Ethiopian | Ethiopian | ethiopian, eritrean | injera |
Nigerian | | nigerian | |
Senegalese | | senegalese | |
Somali | | somali | |
Ghanaian | | ghanaian | |
West African | | west african | | Nigerian, Senegalese, Ghanaian
African | African | african, east african | | Ethiopian, West African, Nigerian, Senegalese, Somali, Ghanaian
Sichuan | | sichuan, szechuan, szechwan, sichuanese, chongqing | mala |
Cantonese | | cantonese, canto | dim sum, chinese bbq, cantonese bbq |
Taiwanese | | taiwanese | |
Shanghainese | | shanghainese, shanghai | |
Hunan | | hunan, hunanese | |
Xi'an | | xian, xi an, shaanxi | |
Uyghur | | uyghur, uighur, xinjiang | |
Yunnan | | yunnan, yunnanese | |
Fujianese | | fujianese, fuzhou, fujian | |
Northern Chinese | | northern chinese, dongbei, lanzhou | |
Hong Kong | | hong kong style, hong kong cafe, cha chaan teng, hong kong | |
American Chinese | | american chinese, chinese american, chinese takeout, americanized chinese | |
Chinese | Chinese, Chinese/Cuban, Chinese/Japanese | chinese, chinese food | dim sum, peking duck, soup dumplings, xiao long bao, hand pulled noodles, chinese bakery | Sichuan, Cantonese, Taiwanese, Shanghainese, Hunan, Xi'an, Uyghur, Yunnan, Fujianese, Northern Chinese, Hong Kong, American Chinese
Hakka | | hakka, indo chinese | |
Japanese | Japanese, Chinese/Japanese | japanese, japanese food | sushi, omakase, izakaya, ramen, yakitori, udon, soba, tonkatsu, katsu, japanese curry, kaiseki, yakiniku, japanese bbq, onigiri, tsukemen, hand rolls, edomae, conveyor belt sushi, okonomiyaki, donburi |
Korean | Korean | korean, korean food | korean bbq, kbbq, korean fried chicken, banchan, soondubu, tofu house, soon tofu, korean steakhouse, kimbap |
Korean BBQ | | korean bbq, kbbq, k bbq, korean barbecue, korean barbeque | korean steakhouse |
Vietnamese | Vietnamese | vietnamese, viet | pho, banh mi, bahn mi, bun bo hue |
Thai | Thai | thai, thai food | isan, northern thai, khao soi, boat noodles |
Malaysian | | malaysian | |
Singaporean | | singaporean | |
Indonesian | Indonesian | indonesian | |
Filipino | Filipino | filipino, pinoy, filipina | |
Burmese | | burmese | |
Cambodian | | cambodian, khmer | |
Laotian | | lao, laotian | |
Southeast Asian | Southeast Asian | southeast asian, south east asian | | Vietnamese, Thai, Malaysian, Singaporean, Indonesian, Filipino, Burmese, Cambodian, Laotian
South Indian | | south indian, chettinad, kerala, tamil | dosa |
Hyderabadi | | hyderabadi | |
North Indian | | north indian, punjabi | |
Indian | Indian | indian, indian food, desi | biryani, dosa, chaat, thali, kathi roll, indian street food | South Indian, Hyderabadi, North Indian
Pakistani | Pakistani | pakistani | |
Bangladeshi | Bangladeshi | bangladeshi, bengali | |
Nepali | | nepali, nepalese, himalayan | momo, momos | Tibetan
Tibetan | | tibetan | |
Sri Lankan | | sri lankan | |
South Asian | | south asian | | Indian, South Indian, Hyderabadi, North Indian, Pakistani, Bangladeshi, Nepali, Sri Lankan
Hawaiian | Hawaiian, Polynesian | hawaiian | poke, hawaiian bbq |
Australian | Australian | australian, aussie | |
East Asian | | east asian | | Chinese, Japanese, Korean, Taiwanese
Asian | Asian/Asian Fusion | asian, asian food, asian fusion, pan asian | | East Asian, Chinese, Japanese, Korean, Southeast Asian, Thai, Vietnamese, Malaysian, Filipino
Mexican | Mexican | mexican, mexican food | taqueria, taco shop, mariscos, tacos, birria, carnitas, al pastor, taco truck, street tacos, mexican seafood, interior mexican, upscale mexican, taco stand | Oaxacan, Sonoran, Yucatecan
Oaxacan | | oaxacan, oaxaca | |
Sonoran | | sonoran | |
Yucatecan | | yucatecan, yucatan | |
Tex-Mex | Tex-Mex | tex mex, texmex | queso |
Southwestern | Southwestern | southwestern, new mexican | green chile |
Cuban | Chinese/Cuban | cuban | cuban bakery |
Puerto Rican | | puerto rican | |
Dominican | | dominican | |
Jamaican | | jamaican | jerk, jerk chicken |
Trinidadian | | trinidadian, trini, guyanese | doubles |
Haitian | | haitian | |
Caribbean | Caribbean | caribbean, west indian | roti | Cuban, Puerto Rican, Dominican, Jamaican, Trinidadian, Haitian
Peruvian | Peruvian | peruvian | |
Colombian | | colombian | |
Venezuelan | | venezuelan | arepas |
Salvadoran | | salvadoran, salvadorian | pupusas |
Guatemalan | | guatemalan | |
Ecuadorian | | ecuadorian | |
Bolivian | | bolivian | |
Argentinian | | argentinian, argentine | |
Brazilian | Brazilian | brazilian | brazilian steakhouse, churrascaria |
Latin American | Latin American | latin american, latin, south american, central american | | Peruvian, Colombian, Venezuelan, Salvadoran, Guatemalan, Ecuadorian, Bolivian, Argentinian, Brazilian, Cuban, Puerto Rican, Dominican
American | American, New American, Continental, Californian | american, american food | |
New American | New American, Californian | new american, modern american, californian | farm to table |
Southern | Soul Food | southern, southern food | soul food, chicken and waffles |
Soul food | Soul Food | soul food | |
Cajun | Cajun, Creole, Creole/Cajun | cajun, creole, louisiana, new orleans | gumbo, crawfish, po boy |
Barbecue | Barbecue | barbecue, bbq, barbeque, smokehouse, bbq joint, bbq place | texas bbq, brisket, smoked meats |
Steakhouse | Steakhouse | steakhouse, steakhouses, steak house, chophouse, chop house, steak place, steak places, steak restaurant, steak joint, steak spot | classic steakhouse, italian steakhouse |
Seafood | Seafood | seafood, seafood restaurant | oyster bar, raw bar, mariscos, seafood boil, fish market |
Burgers | Hamburgers | burgers, burger, hamburgers, hamburger, burger joint, burger place | smash burger, smashburger, smash burgers |
Bakery | Bakery Products/Desserts | bakery, bakeries | pastry, patisserie, pastries, french bakery, italian bakery |
Bar | Bar, Bottled Beverages | bar, bars | cocktail bar, dive bar, pub, wine bar, sports bar, brewery, tavern, beer bar, tiki bar, speakeasy |
"""


def _table(text):
    out = {}
    for line in text.strip().splitlines():
        cells = [[x.strip() for x in cell.split(",") if x.strip()] for cell in line.split("|")]
        cells += [[]] * (5 - len(cells))
        out[cells[0][0]] = tuple(tuple(c) for c in cells[1:5])
    return out


# {name: (official labels, ways to ask, more tags, narrower cuisines)}
CUISINES = _table(_CUISINES)

# What a person means by an area under another name, folded on both sides.
# New York's come from neighborhoods.py's own list too, so only what that one
# lacks is here.
AREA_ALIASES = {
    "FoodNYC": {
        "liberty ave": "richmond hill", "liberty avenue": "richmond hill", "baruch": "gramercy", "upper west": "upper west side", "upper east": "upper east side", "brighton": "brighton beach", "knicks game": "penn station", "rangers game": "penn station",
        "nets game": "barclays center", "yankees game": "yankee stadium", "yankee game": "yankee stadium", "mets game": "citi field",
        "bk": "brooklyn", "bklyn": "brooklyn", "the city": "manhattan", "the bronx": "bronx", "bx": "bronx",
        "the village": "greenwich village", "village": "greenwich village", "gpoint": "greenpoint",
        "hk": "hells kitchen", "msg": "penn station", "madison square garden": "penn station",
        "downtown manhattan": "lower manhattan", "belmont": "arthur avenue", "st george": "staten island", "theater district": "times square", "theatre district": "times square",
        "broadway": "times square", "grand central terminal": "grand central", "grand central station": "grand central",
    },
    "FoodLosAngeles": {
        "south pas": "south pasadena", "east los": "east la", "dodgers game": "dodger stadium", "dodger game": "dodger stadium", "lakers game": "crypto arena", "clippers game": "crypto arena", "kings game": "crypto arena",
        "rams game": "sofi stadium", "chargers game": "sofi stadium", "sofi": "sofi stadium", "dtla": "downtown", "downtown la": "downtown", "downtown los angeles": "downtown", "weho": "west hollywood",
        "noho": "north hollywood", "ktown": "koreatown", "k town": "koreatown", "sgv": "san gabriel valley",
        "sfv": "san fernando valley", "the valley": "san fernando valley", "valley": "san fernando valley",
        "culver": "culver city", "bev hills": "beverly hills", "lbc": "long beach", "eastside": "east side",
        "wla": "west la", "west los angeles": "west la", "east los angeles": "east la", "oc": "orange county",
        "the westside": "westside", "west side": "westside", "little osaka": "sawtelle", "mdr": "marina del rey",
        "nela": "northeast la", "historic filipinotown": "filipinotown", "hifi": "filipinotown", "silverlake": "silver lake",
    },
    "FoodSanDiego": {
        "zoo": "the zoo", "little saigon": "city heights", "padres game": "petco park", "comic con": "convention center", "ob": "ocean beach", "pb": "pacific beach", "np": "north park", "ib": "imperial beach",
        "gaslamp quarter": "gaslamp", "the gaslamp": "gaslamp", "kearny mesa": "convoy", "kearney mesa": "convoy",
        "tj": "tijuana", "downtown san diego": "downtown", "convoy street": "convoy", "convoy st": "convoy",
        "convoy district": "convoy", "cv": "chula vista", "rb": "rancho bernardo", "university city": "utc", "rolando": "college area", "talmadge": "kensington",
    },
    "austinfood": {
        "longhorns game": "campus", "ut game": "campus", "austin fc game": "q2 stadium", "6th st": "6th street", "north of 183": "north austin", "up north": "north austin",
        "down south": "south austin", "downtown austin": "downtown", "soco": "south congress", "s lamar": "south lamar", "n lamar": "north lamar",
        "s congress": "south congress", "ut": "campus", "ut campus": "campus", "east side": "east austin",
        "eastside": "east austin", "the east side": "east austin", "north side": "north austin", "south side": "south austin",
        "the domain": "domain", "clarksville": "west austin", "tarrytown": "west austin", "bouldin": "south austin",
        "bouldin creek": "south austin", "travis heights": "south austin", "circle c": "south austin", "rundberg": "north austin",
        "cherrywood": "east austin", "dirty sixth": "6th street", "warehouse district": "downtown", "2nd street": "downtown",
        "lake travis": "lakeway", "e austin": "east austin", "s austin": "south austin", "n austin": "north austin",
    },
    "chicagofood": {
        "cubs game": "wrigleyville", "bulls game": "united center", "blackhawks game": "united center", "hawks game": "united center", "bears game": "soldier field",
        "sox game": "bridgeport", "the loop": "loop", "logan": "logan square", "wicker": "wicker park", "ukie village": "ukrainian village",
        "fulton": "fulton market", "greek town": "greektown", "boystown": "lakeview", "northalsted": "lakeview",
        "lake view": "lakeview", "northcenter": "north center", "southside": "south side", "northside": "north side",
        "westside": "west side", "devon ave": "devon", "devon avenue": "devon", "wrigley": "wrigleyville",
        "argyle street": "argyle", "university village": "little italy", "pullman": "south side", "depaul": "lincoln park", "downtown chicago": "downtown", "mag mile": "magnificent mile",
        "the burbs": "suburbs", "burbs": "suburbs",
    },
    "denverfood": {
        "broncos game": "mile high", "nuggets game": "ball arena", "avs game": "ball arena", "rockies game": "coors field", "cap hill": "capitol hill", "caphill": "capitol hill", "wash park": "washington park",
        "the highlands": "highlands", "highland": "highlands", "lower highlands": "lohi", "river north": "rino",
        "sobo": "south broadway", "s broadway": "south broadway", "lower downtown": "lodo",
        "denver tech center": "dtc", "tech center": "dtc", "downtown denver": "downtown", "stapleton": "central park",
        "tennyson street": "tennyson", "tennyson st": "tennyson", "federal blvd": "federal",
        "federal boulevard": "federal", "south federal": "federal", "s federal": "federal",
        "colfax ave": "colfax", "colfax avenue": "colfax", "old town arvada": "olde town arvada",
    },
    "FoodToronto": {
        "leafs game": "scotiabank arena", "raptors game": "scotiabank arena", "raps game": "scotiabank arena", "jays game": "rogers centre", "blue jays game": "rogers centre",
        "york u": "north york", "york university": "north york", "union": "union station", "dt": "downtown", "queen w": "queen west", "king w": "king west", "dundas w": "dundas west", "bloor w": "bloor west", "little jamaica": "eglinton west", "downtown toronto": "downtown", "little portugal": "dundas west", "riverside": "leslieville", "corso italia": "st clair west",
        "waterfront": "harbourfront", "bloorcourt": "bloordale", "the village": "church street", "agincourt": "scarborough",
        "long branch": "etobicoke", "mimico": "etobicoke", "uoft": "u of t", "kensington": "kensington market", "roncy": "roncesvalles",
        "the danforth": "danforth", "danforth ave": "danforth", "greektown": "danforth", "scarb": "scarborough",
        "sauga": "mississauga", "yonge and eg": "yonge and eglinton", "yonge eglinton": "yonge and eglinton",
        "the annex": "annex", "the beach": "the beaches", "beaches": "the beaches", "junction": "the junction",
        "queen street west": "queen west", "queen st west": "queen west", "king street west": "king west",
        "ossington ave": "ossington", "dundas street west": "dundas west", "st lawrence": "st lawrence market",
        "little india": "gerrard", "gerrard east": "gerrard", "college st": "college", "college street": "college",
    },
}

# An area that is several, where commenters name the parts and seldom the
# whole. The whole keeps its own places as well.
_AREA_PARTS = {
    "FoodNYC": {
        "downtown": "lower east side, east village, west village, greenwich village, soho, noho, nolita, tribeca, chinatown, little italy, financial district, seaport, battery park city, two bridges, hudson square",
        "lower manhattan": "financial district, tribeca, chinatown, seaport, battery park city, two bridges, little italy, lower east side, soho",
        "uptown": "upper east side, upper west side, harlem, east harlem, morningside heights, hamilton heights, washington heights, inwood",
        "midtown": "midtown east, midtown west, times square, koreatown, hells kitchen, murray hill, hudson yards, nomad, grand central",
        "north brooklyn": "williamsburg, greenpoint, bushwick, east williamsburg",
        "south brooklyn": "bay ridge, bensonhurst, sunset park, sheepshead bay, brighton beach, coney island, gravesend, dyker heights, bath beach, borough park, midwood",
    },
    "FoodLosAngeles": {
        "san gabriel valley": "alhambra, monterey park, san gabriel, rosemead, arcadia, temple city, el monte, rowland heights, hacienda heights, west covina, city of industry, diamond bar, walnut, covina, pasadena, south pasadena, monrovia, baldwin park, la puente, montebello, south el monte",
        "san fernando valley": "sherman oaks, studio city, north hollywood, van nuys, encino, tarzana, woodland hills, reseda, northridge, burbank, canoga park, winnetka, granada hills, chatsworth, sun valley, panorama city, toluca lake, valley village, calabasas, west hills, sylmar, pacoima, valley glen, lake balboa",
        "westside": "santa monica, venice, west la, culver city, brentwood, westwood, sawtelle, mar vista, marina del rey, palms, playa vista, century city, pacific palisades, playa del rey, beverly hills, rancho park, del rey",
        "south bay": "torrance, redondo beach, hermosa beach, manhattan beach, gardena, hawthorne, el segundo, lomita, carson, san pedro, lawndale",
        "east side": "silver lake, echo park, highland park, eagle rock, los feliz, atwater village, boyle heights, east la, cypress park, glassell park, lincoln heights, frogtown, east hollywood, el sereno",
        "northeast la": "highland park, eagle rock, glassell park, cypress park, atwater village, mount washington",
        "south la": "inglewood, crenshaw, leimert park, west adams, jefferson park, compton, watts, hyde park, south central, exposition park",
        "hollywood": "east hollywood, thai town",
        "downtown": "little tokyo, arts district, chinatown, historic core",
        "orange county": "anaheim, irvine, costa mesa, santa ana, garden grove, westminster, fullerton, huntington beach, newport beach, little saigon, tustin, fountain valley, buena park, orange",
    },
    "FoodSanDiego": {
        "north county": "carlsbad, encinitas, oceanside, escondido, vista, san marcos, solana beach, del mar, rancho bernardo, poway, leucadia, cardiff",
        "south bay": "chula vista, national city, imperial beach, bonita, eastlake, otay ranch, san ysidro",
        "east county": "el cajon, la mesa, santee, lakeside, spring valley, lemon grove, alpine",
        "downtown": "gaslamp, east village, little italy, marina, seaport village",
    },
    "austinfood": {
        "north austin": "domain, north lamar, crestview, burnet, brentwood, allandale, north loop, rundberg, anderson, research, wooten",
        "south austin": "south congress, south lamar, south first, zilker, bouldin creek, travis heights, manchaca, menchaca, slaughter, sunset valley, westgate, oak hill",
        "east austin": "east 6th, east cesar chavez, mueller, cherrywood, holly, manor road, east 12th, east 11th, govalle, springdale, montopolis",
        "central austin": "downtown, campus, hyde park, north loop, clarksville, west campus, rosedale",
    },
    "chicagofood": {
        "west loop": "fulton market, greektown, near west side",
        "downtown": "loop, river north, streeterville, gold coast, south loop, west loop, magnificent mile, fulton market",
        "south side": "bridgeport, hyde park, chinatown, beverly, bronzeville, pilsen, chatham, south shore, woodlawn, back of the yards, mckinley park, armour square, mount greenwood, kenwood",
        "north side": "lincoln park, lakeview, andersonville, uptown, edgewater, rogers park, lincoln square, ravenswood, north center, wrigleyville, roscoe village, albany park, old town, argyle, devon, irving park, avondale, logan square",
        "west side": "west loop, pilsen, little village, humboldt park, garfield park, ukrainian village, west town, little italy",
        "west town": "ukrainian village, noble square, wicker park",
        "suburbs": "evanston, skokie, oak park, des plaines, niles, berwyn, lincolnwood, elmwood park, schaumburg, morton grove, arlington heights, westmont, glenview, naperville, rosemont, cicero, forest park, northbrook, downers grove, park ridge, wheeling, oak lawn, hinsdale, la grange, wilmette, highland park, bridgeview, orland park, lombard, elmhurst, aurora, palatine, mount prospect",
        "southwest side": "archer heights, brighton park, gage park, west lawn, chicago lawn, garfield ridge, midway, mckinley park, little village, burbank, bridgeview, oak lawn",
        "northwest side": "jefferson park, portage park, irving park, avondale, albany park, belmont cragin, dunning, norwood park, logan square, edison park",
        "north shore": "evanston, wilmette, winnetka, glencoe, highland park, glenview, northbrook",
    },
    "denverfood": {
        "highlands": "lohi, highland, west highland, tennyson, berkeley, sloans lake, sunnyside",
        "downtown": "lodo, union station, larimer, larimer square, ballpark, 16th street",
        "south denver": "platt park, south broadway, washington park, dtc, university hills, virginia village, hampden",
        "suburbs": "aurora, lakewood, arvada, littleton, englewood, westminster, centennial, golden, broomfield, thornton, wheat ridge, parker, lone tree, highlands ranch, northglenn, greenwood village, castle rock",
        "arvada": "olde town arvada",
        "littleton": "downtown littleton",
    },
    "FoodToronto": {
        "downtown": "kensington market, chinatown, king west, queen west, yorkville, entertainment district, financial district, st lawrence market, distillery district, harbourfront, baldwin, church wellesley, college, spadina, the well, union station, eaton centre",
        "west end": "the junction, roncesvalles, parkdale, bloor west, bloordale, dundas west, high park, ossington, little portugal, geary, st clair west, corso italia, dupont, bloor west village, bloorcourt, lansdowne",
        "east end": "danforth, leslieville, the beaches, gerrard, riverside, riverdale, queen east, east york, pape, broadview",
        "midtown": "yonge and eglinton, leaside, mount pleasant, davisville, st clair, summerhill, forest hill",
        "north york": "yonge and finch, yonge and sheppard, don mills, willowdale, yorkdale, downsview",
        "suburbs": "mississauga, markham, richmond hill, vaughan, brampton, thornhill, oakville, pickering, ajax, woodbridge, whitby, oshawa, newmarket, burlington, milton",
        "gta": "mississauga, markham, richmond hill, vaughan, brampton, thornhill, oakville, pickering, ajax, woodbridge, scarborough, etobicoke, north york",
        "markham": "first markham place, pacific mall, unionville",
        "little italy": "college",
    },
}
AREA_PARTS = {sub: {k: tuple(x.strip() for x in v.split(",")) for k, v in parts.items()}
              for sub, parts in _AREA_PARTS.items()}

# What people look for food around that is no neighborhood: a point of its
# own, since few comments put a place near one. (lat, lng)
LANDMARKS = {
    "FoodNYC": {
        "penn station": (40.7505, -73.9934), "grand central": (40.7527, -73.9772), "columbus circle": (40.7681, -73.9819),
        "barclays center": (40.6826, -73.9754), "barclays": (40.6826, -73.9754), "bryant park": (40.7536, -73.9832),
        "lincoln center": (40.7725, -73.9835), "rockefeller center": (40.7587, -73.9787), "union square": (40.7359, -73.9911),
        "washington square park": (40.7308, -73.9973), "washington square": (40.7308, -73.9973), "nyu": (40.7295, -73.9965),
        "high line": (40.7480, -74.0048), "yankee stadium": (40.8296, -73.9262), "citi field": (40.7571, -73.8458),
        "herald square": (40.7497, -73.9877), "port authority": (40.7570, -73.9903), "moma": (40.7614, -73.9776),
        "the met": (40.7794, -73.9632), "world trade center": (40.7127, -74.0134), "brooklyn bridge": (40.7033, -73.9903),
        "prospect park": (40.6655, -73.9790), "bam": (40.6865, -73.9777), "astor place": (40.7300, -73.9911),
        "madison square park": (40.7424, -73.9876), "columbia university": (40.8075, -73.9626),
    },
    "FoodLosAngeles": {
        "lax": (33.9425, -118.4081), "ucla": (34.0635, -118.4455), "usc": (34.0224, -118.2851), "the grove": (34.0720, -118.3576),
        "dodger stadium": (34.0739, -118.2400), "hollywood bowl": (34.1122, -118.3391), "union station": (34.0562, -118.2365),
        "crypto arena": (34.0430, -118.2673), "staples center": (34.0430, -118.2673), "sofi stadium": (33.9535, -118.3392),
        "universal studios": (34.1381, -118.3534), "griffith park": (34.1184, -118.3004), "disney hall": (34.0553, -118.2498),
        "lacma": (34.0639, -118.3592), "greek theatre": (34.1194, -118.2963),
    },
    "FoodSanDiego": {
        "petco park": (32.7076, -117.1570), "petco": (32.7076, -117.1570), "balboa park": (32.7314, -117.1470),
        "the zoo": (32.7353, -117.1490), "convention center": (32.7065, -117.1625), "airport": (32.7338, -117.1933),
        "sdsu": (32.7757, -117.0719), "ucsd": (32.8801, -117.2340), "liberty station": (32.7407, -117.2108),
    },
    "austinfood": {
        "zilker park": (30.2669, -97.7729), "capitol": (30.2747, -97.7404), "moody center": (30.2819, -97.7326),
        "convention center": (30.2636, -97.7396), "rainey street": (30.2586, -97.7387), "rainey": (30.2586, -97.7387),
        "airport": (30.2026, -97.6664), "sixth street": (30.2672, -97.7394), "6th street": (30.2672, -97.7394),
        "q2 stadium": (30.3879, -97.7195), "acl live": (30.2654, -97.7471), "barton springs": (30.2640, -97.7713),
    },
    "chicagofood": {
        "ohare": (41.9786, -87.9048), "midway": (41.7868, -87.7522), "united center": (41.8807, -87.6742),
        "millennium park": (41.8826, -87.6226), "wrigley field": (41.9484, -87.6553), "navy pier": (41.8917, -87.6063),
        "union station": (41.8787, -87.6403), "art institute": (41.8796, -87.6237), "mccormick place": (41.8513, -87.6155),
        "soldier field": (41.8623, -87.6167), "ogilvie": (41.8827, -87.6405), "uchicago": (41.7886, -87.5987),
        "magnificent mile": (41.8954, -87.6242), "field museum": (41.8663, -87.6170),
    },
    "denverfood": {
        "red rocks": (39.6654, -105.2057), "ball arena": (39.7487, -105.0077), "coors field": (39.7559, -104.9942),
        "airport": (39.8561, -104.6737), "du": (39.6766, -104.9619), "union station": (39.7527, -105.0002),
        "mission ballroom": (39.7745, -104.9709), "mile high": (39.7439, -105.0201), "convention center": (39.7421, -104.9970),
        "botanic gardens": (39.7322, -104.9612), "larimer square": (39.7479, -104.9992), "city park": (39.7475, -104.9502),
    },
    "FoodToronto": {
        "scotiabank arena": (43.6435, -79.3791), "union station": (43.6453, -79.3806), "cn tower": (43.6426, -79.3871),
        "rogers centre": (43.6414, -79.3894), "eaton centre": (43.6544, -79.3807), "u of t": (43.6629, -79.3957),
        "pacific mall": (43.8259, -79.3062), "high park": (43.6465, -79.4637), "yorkdale": (43.7254, -79.4522),
        "yonge and dundas": (43.6561, -79.3802), "yonge and bloor": (43.6709, -79.3857), "financial district": (43.6480, -79.3812),
        "massey hall": (43.6540, -79.3791), "pearson": (43.6777, -79.6248),
    },
}

# Price words, by what they rule out. The money is a usual main dish's
# (restaurant_details.price_tier), known for a third of the busy places.
CHEAP = ("cheap", "cheap eats", "cheapest", "affordable", "inexpensive", "budget", "budget friendly", "low cost", "on a budget",
         "wallet friendly", "bang for buck", "bang for your buck", "good value", "best value", "not expensive", "economical",
         "without breaking the bank", "doesnt break the bank", "wont break the bank", "cheapish", "broke", "not a millionaire", "student budget",
         "without spending a fortune", "without spending a paycheck", "not a lot of money", "dont have a lot of money")
MID = ("mid range", "midrange", "moderately priced", "mid priced", "reasonably priced", "reasonable prices", "reasonable price",
       "not too expensive", "not super expensive", "not crazy expensive", "medium priced", "less expensive", "cheaper",
       "half the price", "not too pricey", "half the bill", "half the cost", "for less", "normal budget")
DEAR = ("expensive", "splurge", "splurge worthy", "high end", "pricey", "money is no object", "luxury", "luxurious", "blowout", "expense account", "money isnt an issue",
        "money isnt really an issue", "money is no issue", "company pays", "company is paying", "work is paying", "boss is paying")

# Diets: how each is asked for, the tags that say a place serves it, and the
# official labels that say so for the whole place.
DIETS = {
    "vegan": (("vegan", "vegans", "plant based", "vegan food", "vegan friendly", "vegan options",
               "no animal products", "without animal products"),
              ("vegan", "plant based", "vegan friendly", "vegan options"), ("Vegan",)),
    "vegetarian": (("vegetarian", "vegetarians", "veggie", "veg", "meatless", "meat free", "vegetarian friendly",
                    "vegetarian options", "veggie friendly", "veggie options", "no meat", "without meat", "doesnt eat meat", "dont eat meat"),
                   ("vegetarian", "vegetarian friendly", "vegetarian options", "veggie", "vegan", "plant based", "vegan friendly",
                    "vegan options", "meatless"), ("Vegetarian", "Vegan")),
    "halal": (("halal", "zabiha"), ("halal", "zabiha", "halal cart"), ()),
    "kosher": (("kosher", "glatt kosher"), ("kosher", "glatt kosher"), ()),
    "gluten free": (("gluten free", "glutenfree", "gf", "celiac", "coeliac", "celiacs", "celiac safe", "celiac friendly"),
                    ("gluten free", "celiac", "gluten free options", "celiac friendly", "celiac safe", "dedicated gluten free"), ()),
    "dairy free": (("dairy free", "lactose free", "lactose intolerant"), ("dairy free", "vegan", "lactose free"), ()),
    "nut allergy": (("nut allergy", "peanut allergy", "nut free", "nut allergies", "peanut free", "tree nut allergy"),
                    ("nut free", "nut allergy", "allergy friendly", "peanut allergy", "allergies"), ()),
}

# What someone rules out, and what they want instead: matching by meaning
# finds loud places for "not loud".
INSTEAD = {
    "loud": "quiet", "noisy": "quiet", "rowdy": "quiet", "crowded": "easy to get a table, not crowded",
    "packed": "easy to get a table, not crowded", "busy": "easy to get a table, not crowded",
    "touristy": "neighborhood spot where locals go", "tourist": "neighborhood spot where locals go",
    "tourists": "neighborhood spot where locals go", "tourist trap": "neighborhood spot where locals go",
    "tourist traps": "neighborhood spot where locals go", "fancy": "casual", "stuffy": "relaxed and unpretentious",
    "pretentious": "relaxed and unpretentious", "formal": "casual", "upscale": "casual", "bougie": "casual, down to earth",
    "snobby": "relaxed and unpretentious", "trendy": "old school", "hyped": "underrated", "overhyped": "underrated",
    "overrated": "underrated", "spicy": "mild", "greasy": "light and fresh", "heavy": "light and fresh",
    "wait": "no wait", "long wait": "no wait", "line": "no line", "lines": "no line", "long line": "no line",
    "long lines": "no line", "reservation": "walk in", "reservations": "walk in", "reservation needed": "walk in",
    "rez": "walk in", "booking": "walk in", "dress code": "casual", "dressy": "casual", "boring": "fun and interesting",
    "basic": "unusual and interesting", "generic": "unusual and interesting", "corporate": "family run", "kids": "adults only",
    "children": "adults only", "cramped": "spacious", "tiny": "spacious", "small portions": "big portions", "rushed": "unhurried",
    "sceney": "low key", "clubby": "low key", "scene": "low key", "viral": "under the radar", "tiktok": "under the radar",
    "instagram": "under the radar", "influencers": "under the radar", "obvious": "hidden gem", "well known": "hidden gem",
    "famous": "hidden gem", "meat": "vegetarian", "alcohol": "no alcohol", "takeout": "sit down",
}


# Wishes that are neither a dish nor a cuisine: {what the comments are asked
# for: (ways to say it, the tags that say it)}. One wish has many tags ("kid
# friendly", "family friendly", "kids menu"), and a person who used any of
# them said it.
WISHES = {
    "kid friendly": (("kid friendly", "kids friendly", "child friendly", "family friendly", "toddler", "toddlers", "newborn", "baby", "babies", "kids", "kid", "children",
                      "child", "stroller", "high chair", "good for kids", "with kids", "with a baby", "with a toddler", "my kids", "our kids"),
                     ("kid friendly", "family friendly", "kids", "kids menu", "family", "family restaurant")),
    "solo dining": (("solo dining", "solo", "by myself", "on my own", "alone", "eating alone", "eat alone", "table for one", "party of one", "dining alone", "solo diner"),
                    ("solo dining", "solo friendly", "bar seating", "counter seating", "bar dining")),
    "big group": (("big group", "large group", "large groups", "big groups", "groups", "group", "group dinner", "group dining", "large party", "big party", "whole crew",
                   "friend group", "group of friends"),
                  ("group dining", "large groups", "large group", "groups", "group dinner", "group", "big groups", "large party", "family style", "private dining", "private room")),
    "dog friendly": (("dog friendly", "dogs allowed", "dog ok", "dogs ok", "my dog", "with dog", "with a dog", "bring my dog", "bring a dog", "pup", "pups", "pet friendly"),
                     ("dog friendly",)),
    "outdoor seating": (("outdoor seating", "outdoor", "outdoors", "outside seating", "outside", "space outside", "sit outside", "eat outside", "al fresco", "alfresco", "patio",
                         "patios", "terrace", "sidewalk seating", "outdoor dining", "beer garden", "backyard", "garden"),
                        ("patio", "outdoor seating", "outdoor dining", "outdoor", "outdoor patio", "beer garden", "garden", "rooftop")),
    "rooftop": (("rooftop", "rooftops", "roof top", "rooftop bar", "roof deck"), ("rooftop", "rooftop bar")),
    "view": (("view", "views", "with a view", "with views", "scenic", "skyline view", "skyline", "sunset view", "sunset views", "ocean view", "ocean views", "mountain views",
              "water views", "water view", "city views"),
             ("view", "views", "ocean view", "sunset views", "waterfront", "rooftop", "rooftop bar", "sunset")),
    "waterfront": (("waterfront", "by the water", "on the water", "on the beach", "by the beach", "oceanfront", "beachfront", "by the ocean", "lakefront", "by the lake",
                    "by the river", "on the river"),
                   ("waterfront", "ocean view", "beach", "lakefront", "water view")),
    "romantic": (("romantic", "intimate", "candlelit", "candle lit", "sexy"), ("romantic", "intimate", "date night", "date spot")),
    "date night": (("date night", "date spot", "date", "first date", "second date", "third date", "a date", "dates", "date place", "tinder date", "hinge date"),
                   ("date night", "date spot", "romantic", "first date", "date", "intimate")),
    "anniversary": (("anniversary", "anniversary dinner", "anniv"), ("anniversary", "anniversary dinner", "special occasion", "romantic", "splurge", "celebration")),
    "romantic proposal": (("propose", "propose at", "proposal", "get engaged", "engagement dinner"), ("romantic", "proposal", "anniversary", "special occasion")),
    "birthday": (("birthday", "bday", "b day", "birthday dinner", "bday dinner", "birthday party", "birthday meal"),
                 ("birthday", "birthday dinner", "birthday party", "celebration", "special occasion")),
    "special occasion": (("special occasion", "celebration", "celebrate", "celebrating", "celebratory", "graduation", "graduation dinner", "promotion"),
                         ("special occasion", "celebration", "birthday dinner", "anniversary", "fine dining", "splurge")),
    "rehearsal dinner": (("rehearsal dinner",), ("rehearsal dinner", "private dining", "private room", "private events", "event space", "wedding")),
    "bachelorette party": (("bachelorette", "bachelorette party", "bachelorette dinner", "bach party", "bachelor party", "hen do", "girls night", "girls dinner"),
                           ("bachelorette", "bachelorette party", "girls night", "fun", "party", "group dining", "trendy", "birthday dinner")),
    "business dinner": (("client", "clients", "business dinner", "work dinner", "business lunch", "client dinner", "client lunch", "business meeting", "team dinner", "team lunch"),
                        ("business dinner", "business lunch", "work dinner", "work lunch", "client dinner", "upscale", "steakhouse")),
    "pre theater dinner": (("pre theater", "pre theatre", "pretheater", "pretheatre", "before a show", "before a broadway show", "broadway show", "before the theater",
                            "before broadway", "pre show", "pre theater dinner", "before a concert", "pre concert"),
                           ("pre theater", "pre show", "pre show dinner", "pre theater dinner", "theater district", "prix fixe")),
    "parents visiting": (("parents", "my parents", "in laws", "inlaws", "my mom", "my dad", "my mother", "my father", "grandparents", "grandma", "parents in town", "parents visiting"),
                         ("parents", "family", "family dinner", "classic", "family friendly", "special occasion")),
    "live music": (("live music", "live band", "live bands", "live jazz", "jazz", "jazz club"), ("live music", "jazz", "live jazz", "jazz club", "music venue", "music")),
    "cozy": (("cozy", "cosy", "snug", "homey", "warm and inviting"), ("cozy", "homey", "intimate", "fireplace")),
    "fireplace": (("fireplace", "fire place", "fireplaces", "by the fire", "fire pit"), ("fireplace", "cozy", "fire pit")),
    "quiet": (("quiet", "quieter", "can hear each other", "conversation", "not too loud"), ("quiet", "low key", "intimate", "laid back", "chill")),
    "trendy": (("trendy", "hip", "vibey", "good vibes", "cool vibe", "scene", "sceney", "buzzy"), ("trendy", "vibe", "vibes", "fun", "modern", "cocktail bar")),
    "old school": (("old school", "oldschool", "old timey", "old fashioned place", "classic", "historic", "institution"),
                   ("old school", "classic", "historic", "institution", "traditional", "landmark", "nostalgia", "iconic")),
    "hole in the wall": (("hole in the wall", "holes in the wall", "dive", "divey", "no frills", "mom and pop"), ("hole in the wall", "dive", "no frills", "mom and pop", "divey", "greasy spoon")),
    "hidden gem": (("hidden gem", "hidden gems", "under the radar", "underrated", "slept on", "sleeper"), ("hidden gem", "neighborhood spot", "hole in the wall")),
    "neighborhood spot where locals go": (("where locals go", "locals go", "local spot", "neighborhood spot", "neighborhood place", "local favorite"),
                                          ("neighborhood spot", "local", "neighborhood", "local spot", "go to", "institution", "hidden gem")),
    "relaxed and unpretentious": (("unpretentious", "laid back", "low key", "lowkey", "chill", "relaxed", "casual", "come as you are"),
                                  ("casual", "laid back", "low key", "chill", "unpretentious", "relaxed", "neighborhood spot", "fun")),
    "fancy": (("fancy", "upscale", "high end", "fine dining", "classy", "dress up", "elegant"), ("fine dining", "upscale", "fancy", "high end", "special occasion", "tasting menu", "elevated")),
    "easy to get a table, not crowded": (("walk in", "walk ins", "walkin", "walkins", "walk ins only", "no reservation", "no reservations", "no reservation needed", "no reservations needed",
                                          "without a reservation", "without reservation", "last minute", "easy to get into", "easier to get into", "easy to get a table", "no wait"),
                                         ("walk in", "walk ins", "no reservations", "walk ins only", "last minute")),
    "byob": (("byob", "byo", "bring your own bottle", "bring your own wine", "bring our own wine", "corkage"), ("byob", "byo", "no corkage")),
    "happy hour": (("happy hour", "happy hours", "hh"), ("happy hour",)),
    "after work drinks": (("after work", "after work drinks", "after work drink"), ("after work drinks", "after work", "happy hour", "bar", "cocktail bar", "pub")),
    "watch the game": (("watch the game", "watch a game", "sports bar", "watch football", "watch soccer", "watch the match"), ("sports bar", "watch party", "soccer bar")),
    "all you can eat": (("all you can eat", "ayce", "buffet", "unlimited"), ("all you can eat", "ayce", "buffet", "ayce sushi")),
    "tasting menu": (("tasting menu", "tasting menus", "chefs table", "chefs counter", "degustation"), ("tasting menu", "chefs counter", "chefs table", "fine dining")),
    "study or work with a laptop": (("study", "work from", "laptop", "laptop friendly", "remote work", "wifi", "get work done", "study spot"),
                                    ("work friendly", "work spot", "study spot", "reading spot", "coffee shop")),
    "quick bite": (("quick bite", "quick lunch", "grab and go", "quick", "fast"), ("quick bite", "quick lunch", "grab and go", "counter service", "quick", "fast casual")),
    "healthy": (("healthy", "light and healthy", "clean eating", "salads", "low carb"), ("healthy", "salad", "salads", "bowls", "vegetable forward")),
    "comfort food": (("comfort food", "carbs", "need carbs", "hearty", "stick to your ribs", "hangover", "hangover food", "hungover"),
                     ("comfort food", "hangover food", "pasta", "big portions", "drunk food", "homestyle", "homey")),
    "late night": (("late night food",), ("late night", "open late", "24 hours", "24 hour", "24 7", "drunk food")),
    "open 24 hours": ((), ("24 hours", "24 hour", "24 7", "open 24 hours")),
    "cheap": ((), ("cheap eats", "cheap", "affordable", "budget", "deal", "inexpensive", "lunch special", "big portions")),
    "splurge": ((), ("splurge", "fine dining", "special occasion", "tasting menu", "upscale", "high end", "fancy", "anniversary")),
    "reasonably priced": ((), ("affordable", "budget", "deal", "cheap eats")),
    "christmas day": (("christmas day", "christmas eve", "christmas", "xmas", "on christmas"), ("christmas", "christmas day", "christmas dinner", "holiday", "christmas eve")),
    "thanksgiving": (("thanksgiving", "thanksgiving dinner", "turkey day"), ("thanksgiving", "holiday meal", "holiday dinner")),
}

# What tells a dear place from a cheap one where no price is known: what it is
# called and what is ordered there. Of the 6,097 places with a known price, 84%
# of those these call dear have mains over $35 (against 20% of all), and 97% of
# those they call cheap do not.
DEAR_TAGS = tuple("""
    fine dining, tasting menu, upscale, splurge, high end, higher end, michelin star, michelin starred, michelin, special occasion, formal,
    white tablecloth, bougie, fancy, expensive, chefs counter, omakase, anniversary, dressy, steaks, ribeye, porterhouse, wagyu, seafood tower,
    wine pairing, wine pairings, a la carte, brasserie, prix fixe, beef wellington, romantic, beef tartare, steak tartare, tartare, crudo,
    celebration, wedding venue, birthday dinner, intimate, creamed spinach, branzino, french bistro, steakhouse, classic steakhouse, tasting,
    caviar, foie gras, scallops, raw bar""".strip().replace("\n    ", " ").split(", "))
CHEAP_TAGS = tuple("""
    cheap eats, fast food, cheap, counter service, food truck, street food, hole in the wall, budget, drive thru, hot dogs, taco truck,
    fast casual, greasy spoon, food court, takeout, cart, gas station, bodega, affordable, inexpensive, breakfast burrito, breakfast burritos,
    california burrito, taqueria, burrito, burritos, nachos, banh mi, irish pub, breakfast tacos, chicken tenders, tenders, blt, gyro, gyros,
    tuna melt, sub, subs, italian sub, sub shop, birria, al pastor, milkshake, milkshakes, shakes, kebab, wrap, chili cheese fries, pozole, pho,
    bagel, bagels, breakfast sandwich, coffee shop, coffee, cookies, dive bar, wings, falafel, hot dog, diner, deli, sandwich shop, taco, tacos,
    donuts, doughnuts, halal cart, pizza slice, slice, slice shop, dollar slice, empanadas, tamales, torta, tortas, pupusas, american chinese,
    bakery, sports bar, chicken wings""".strip().replace("\n    ", " ").split(", "))
LATE_TAGS = ("late night", "open late", "24 hours", "24 hour", "24 7", "open 24 hours", "drunk food", "after hours")
ALL_NIGHT_TAGS = ("24 hours", "24 hour", "24 7", "open 24 hours")


# Where somebody says a cooking comes from: "she grew up in manila". Read
# only after "in" or "from", and never where the city has an area so named.
ORIGINS = {place: name for name, places in {
    "Filipino": "manila cebu philippines", "Korean": "seoul busan korea", "Japanese": "tokyo osaka kyoto fukuoka japan", "Thai": "bangkok thailand",
    "Vietnamese": "hanoi saigon vietnam", "Indian": "mumbai delhi bangalore kolkata india", "Hyderabadi": "hyderabad", "South Indian": "chennai kerala",
    "Pakistani": "karachi lahore pakistan", "Bangladeshi": "dhaka bangladesh", "Sri Lankan": "colombo", "Nepali": "kathmandu nepal", "Sichuan": "chengdu chongqing sichuan",
    "Cantonese": "guangzhou", "Hong Kong": "hongkong", "Shanghainese": "shanghai", "Taiwanese": "taipei taiwan", "Chinese": "beijing china", "Malaysian": "penang malaysia",
    "Singaporean": "singapore", "Indonesian": "jakarta bali indonesia", "Burmese": "yangon burma myanmar", "Italian": "rome naples bologna sicily florence milan italy",
    "French": "lyon provence france", "Spanish": "madrid barcelona sevilla spain", "Portuguese": "lisbon porto portugal", "Greek": "crete greece", "German": "munich berlin germany",
    "Polish": "warsaw krakow poland", "Ukrainian": "kyiv ukraine", "Russian": "moscow russia", "Georgian": "tbilisi", "Turkish": "istanbul turkey", "Lebanese": "beirut lebanon",
    "Israeli": "jerusalem israel", "Persian": "tehran iran", "Moroccan": "marrakech morocco", "Egyptian": "cairo egypt", "Ethiopian": "ethiopia", "Nigerian": "lagos nigeria",
    "Senegalese": "dakar senegal", "Ghanaian": "accra ghana", "Mexican": "guadalajara puebla mexico", "Oaxacan": "oaxaca", "Yucatecan": "merida yucatan", "Cuban": "havana cuba",
    "Dominican": "santiago", "Jamaican": "kingston jamaica", "Trinidadian": "trinidad", "Haitian": "haiti", "Peruvian": "lima peru", "Colombian": "bogota medellin colombia",
    "Venezuelan": "caracas venezuela", "Salvadoran": "salvador", "Argentinian": "argentina", "Brazilian": "rio brazil", "Cajun": "louisiana",
}.items() for place in places.split()}

# A wish that is also a part of town. "before a broadway show" is a dinner
# beside the theaters.
WISH_AREAS = {"FoodNYC": {"broadway": "times square"}}
