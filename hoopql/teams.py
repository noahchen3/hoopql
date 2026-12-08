"""NBA team reference data (2024-25 alignment)."""

# tricode: (city, nickname, conference, division)
TEAMS = {
    "ATL": ("Atlanta", "Hawks", "East", "Southeast"),
    "BOS": ("Boston", "Celtics", "East", "Atlantic"),
    "BKN": ("Brooklyn", "Nets", "East", "Atlantic"),
    "CHA": ("Charlotte", "Hornets", "East", "Southeast"),
    "CHI": ("Chicago", "Bulls", "East", "Central"),
    "CLE": ("Cleveland", "Cavaliers", "East", "Central"),
    "DAL": ("Dallas", "Mavericks", "West", "Southwest"),
    "DEN": ("Denver", "Nuggets", "West", "Northwest"),
    "DET": ("Detroit", "Pistons", "East", "Central"),
    "GSW": ("Golden State", "Warriors", "West", "Pacific"),
    "HOU": ("Houston", "Rockets", "West", "Southwest"),
    "IND": ("Indiana", "Pacers", "East", "Central"),
    "LAC": ("LA", "Clippers", "West", "Pacific"),
    "LAL": ("Los Angeles", "Lakers", "West", "Pacific"),
    "MEM": ("Memphis", "Grizzlies", "West", "Southwest"),
    "MIA": ("Miami", "Heat", "East", "Southeast"),
    "MIL": ("Milwaukee", "Bucks", "East", "Central"),
    "MIN": ("Minnesota", "Timberwolves", "West", "Northwest"),
    "NOP": ("New Orleans", "Pelicans", "West", "Southwest"),
    "NYK": ("New York", "Knicks", "East", "Atlantic"),
    "OKC": ("Oklahoma City", "Thunder", "West", "Northwest"),
    "ORL": ("Orlando", "Magic", "East", "Southeast"),
    "PHI": ("Philadelphia", "76ers", "East", "Atlantic"),
    "PHX": ("Phoenix", "Suns", "West", "Pacific"),
    "POR": ("Portland", "Trail Blazers", "West", "Northwest"),
    "SAC": ("Sacramento", "Kings", "West", "Pacific"),
    "SAS": ("San Antonio", "Spurs", "West", "Southwest"),
    "TOR": ("Toronto", "Raptors", "East", "Atlantic"),
    "UTA": ("Utah", "Jazz", "West", "Northwest"),
    "WAS": ("Washington", "Wizards", "East", "Southeast"),
}

# Extra nicknames people commonly use (lowercase) -> tricode
EXTRA_ALIASES = {
    "cavs": "CLE", "mavs": "DAL", "wolves": "MIN", "t-wolves": "MIN", "sixers": "PHI",
    "blazers": "POR", "dubs": "GSW", "nola": "NOP", "pels": "NOP", "okc": "OKC",
    "la clippers": "LAC", "la lakers": "LAL", "philly": "PHI", "brooklyn": "BKN",
    "nets": "BKN", "knicks": "NYK", "new york knicks": "NYK", "spurs": "SAS",
}


def _alias_table() -> dict[str, str]:
    table = dict(EXTRA_ALIASES)
    for code, (city, nick, _, _) in TEAMS.items():
        for alias in (code, nick, f"{city} {nick}"):
            table[alias.lower()] = code
    # Cities are ambiguous only for Los Angeles
    for code, (city, *_rest) in TEAMS.items():
        if city not in ("LA", "Los Angeles"):
            table.setdefault(city.lower(), code)
    return table


ALIASES = _alias_table()
