"""Names of the Classic/Era world maps (uiMapID -> zone), so maps read as zones, not numbers.

These IDs are the game's own (C_Map), the same on Era clients; the addon still records the names
it sees in game (those win, e.g. for maps WoW: Forever adds). Facts of the game client, not data
about prices.
"""
# The data and the seed moved to db/seeds.py (GI-057, P4-07); the old names stay importable here.
from .db.seeds import CLASSIC_MAPS, seed_maps as seed  # noqa: F401
