import sys, os, shutil, tempfile
SRC = "/home/claude/bughunt/src"
sys.path.insert(0, SRC + "/core")
sys.path.insert(0, SRC + "/tools")
os.environ.setdefault("GOLDINTEL_NO_NETWORK", "1")
from make_sample_db import build  # noqa
from goldintel.db.repository import SQLiteRepository  # noqa
from goldintel.services import Services  # noqa
MKT = "forever.us.pvp.horde"
WORK = os.path.dirname(os.path.abspath(__file__))

def sample(name="s.db"):
    d = tempfile.mkdtemp(dir=WORK, prefix="db_")
    p = os.path.join(d, name)
    build(p)
    return p
