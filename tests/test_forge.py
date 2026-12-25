"""Quick checks, no microphone or network:  python tests/test_forge.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import guard
import skills as sk
from speech import Chunker, clean

for said in ("stop", "good night", "Okay, I'll call you. Go to sleep.", "You can go to sleep right now", "goodbye forge"):
    assert sk.is_stop(said) or sk.is_bye(said), said
for said in ("say good night to Alex", "send Alex a voice note saying goodbye", "go to sleep mode on the pc"):
    assert not sk.is_bye(said), said
assert sk.after_wake("hey forge, what time is it") == "what time is it"
assert sk.is_yes("yeah, do it") and not sk.is_yes("no, don't")
assert sk.duration("an hour and a half") == 5400
assert guard.risky("PowerShell", {"command": "Remove-Item x"})
assert guard.risky("Bash", {"command": "rm x"})
assert not guard.risky("PowerShell", {"command": "Get-Date -Format yyyy"})
c = Chunker()
assert c.add("Sure. Doing it now. ") + c.flush()
assert clean("**Hi** Siobhan", {"Siobhan": "Shivawn"}) == "Hi Shivawn"
print("all checks passed")
