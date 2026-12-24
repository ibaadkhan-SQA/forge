"""Phrase understanding, timers and the safety check. Touches nothing on the PC. Run: python tests\\test_phrases.py"""
import os, sys, tempfile
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import skills as sk, guard
from speech import Chunker, clean

bad = 0
def check(got, want, what):
    global bad
    if got != want:
        bad += 1; print(f"FAIL {what}: got {got!r}, wanted {want!r}")

for t, want in [("Hello Forge.", ""), ("Hey, Forge, open Spotify.", "open Spotify."), ("Hey George what's up", "what's up"),
                ("Hello Ford.", ""), ("So anyway. Hey Forge, stop.", "stop."), ("Forge, what time is it?", None), ("forged", None),
                ("Take Forge, open Spotify", None), ("okay good", None), ("Oh my God. Okay.", None), ("Hello.", None),
                ("okay cool let's go", None), ("Howdy, Buddha.", None), ("I like Forge a lot", None), ("the cloud is down", None),
                ("hey guys", None), ("hello everyone", None), ("ok god that was close", None)]:
    check(sk.after_wake(t), want, "wake " + t)
for t in ["Stop.", "Stop it", "no stop", "Wait.", "never mind", "Forge, stop!", "Shut up", "cancel that"]: check(sk.is_stop(t), True, "stop " + t)
for t, w in [("ebb", True), ("Yes.", False), ("no", False), ("Stop", False), ("open the door", False), ("goodbye forge", False)]: check(sk.is_scrap(t), w, "scrap " + t)
for t, w in [("Stomp it", True), ("Stompin'", True), ("Dump it.", True), ("Stop.", True), ("top left", False), ("nice shot", False), ("stay on him", False)]: check(sk.is_stopish(t), w, "stopish " + t)
for t in ["stop the timer", "stop the music", "wait for the download then tell me", "cancel my subscription"]: check(sk.is_stop(t), False, "not stop " + t)
for t in ["Goodbye Forge.", "Good bye, Forge", "that's all, thanks", "bye", "I didn't call you"]: check(sk.is_bye(t), True, "bye " + t)
check(sk.is_bye("say goodbye to Alex"), False, "not bye")
for t in ["Shut yourself down. I'll start you with myself.", "Close yourself", "Okay, just close yourself.", "turn off the assistant", "Lord, just close yourself"]:
    check(sk.is_quit(t), True, "quit " + t)
for t in ["shut down the computer", "close Chrome", "turn off the lights"]: check(sk.is_quit(t), False, "not quit " + t)
for t, w in [("Yes.", True), ("yeah go ahead", True), ("Sure, do it", True), ("no", False), ("yes but not that one", False), ("wait, yes no", False), ("yesterday was fun", False)]:
    check(sk.is_yes(t), w, "yes " + t)
for t, s, w in [("It's 9 0 9 p.m.", "It's 9:09 PM.", True), ("Opening spot if I", "Opening Spotify.", True), ("Stop.", "Here's a story about a town", False), ("Stop", "Say stop any time", True),
                ("Open Discord", "Opening Spotify.", False), ("What about tomorrow?", "It's sunny today in London.", False), ("Hey Forge, stop", "a long story", False)]:
    check(sk.is_echo(t, s), w, "echo " + t)
for t, w in [("ten minutes", 600), ("10 minutes", 600), ("an hour and a half", 5400), ("half an hour", 1800), ("one hour and twenty minutes", 4800),
             ("twenty five seconds", 25), ("90 seconds", 90), ("a while", None), ("5 minutes past noon", None)]:
    check(sk.duration(t), w, "duration " + t)

class FakeWin:
    MUTE, DOWN, UP, NEXT, PREV, PLAY = "mute", "down", "up", "next", "prev", "play"
    def __init__(self):
        self.did = []
        self.apps = {n: n for n in ["Spotify", "Google Chrome", "Discord", "Tom Clancy's Rainbow Six Siege", "Settings", "Steam", "Steam Support Center",
                                    "Visual Studio Code", "WinRAR", "WinRAR help", "Notepad", "Windows PowerShell", "Ubisoft Connect"]}
    def key(self, c, times=1): self.did.append(c)
    def volume(self, n): self.did.append(("volume", n))
    def launch(self, n): self.did.append(("open", n))
    find_app = sk.Windows.find_app
tmp = os.path.join(tempfile.mkdtemp(), "t.json")
for t, want in [("Open Spotify.", ("open", "Spotify")), ("Can you open Discord please", ("open", "Discord")), ("launch Siege", ("open", "Tom Clancy's Rainbow Six Siege")),
                ("Open Chrome", ("open", "Google Chrome")), ("open Steam", ("open", "Steam")), ("Open rainbow six siege", ("open", "Tom Clancy's Rainbow Six Siege")),
                ("Open Spotify and play some music", None), ("open the report I wrote yesterday", None), ("turn on the lights", None), ("Open YouTube", None),
                ("Turn the volume down to thirty percent.", ("volume", 30)), ("set volume to 50%", ("volume", 50)), ("Volume 20", ("volume", 20)), ("volume up", "up"), ("turn it down a bit", "down"),
                ("mute", "mute"), ("pause the music", "play"), ("next song", "next"), ("skip this song", "next"), ("play some jazz", None), ("what's up", None), ("up", None)]:
    w = FakeWin(); f = sk.Skills(w, sk.Timers(tmp), "Sam").match(t)
    if f: f()
    check(w.did[0] if w.did else None, want, "skill " + t)
S = sk.Skills(FakeWin(), sk.Timers(tmp), "Sam")
check(S.match("Set a timer for ten minutes.")(), "Timer set for 10 minutes.", "timer")
check(S.match("start a 5 minute timer")(), "Timer set for 5 minutes.", "timer2")
check(S.match("Remind me to call my mom in twenty minutes.")(), "I'll remind you in 20 minutes.", "reminder")
check([t["say"] for t in sk.Timers(tmp).items][-1], "Sam, a reminder to call your mom.", "reminder saved to disk")
check(S.match("remind me tomorrow to call mom"), None, "reminder for Forge")
check(S.match("cancel the timer")(), "Cancelled.", "cancel")
S.match("set a timer for 0.05 seconds"); S.timers.add(-1, "x"); check(len(S.timers.due()), 1, "due"); check(len(S.timers.due()), 0, "due once")

P = lambda c: guard.risky("PowerShell", {"command": c})
for c in ["Remove-Item C:\\x -Recurse", "del foo.txt", "gci | ri ", "shutdown /s /t 0", "Stop-Computer", "cmd /c rd /s q", "git push origin main", "Clear-RecycleBin -Force",
          "reg delete HKCU\\x", "Set-Content approved.json x", "(Get-Item x).Delete()", "powershell -enc AAAA"]: check(P(c), True, "guard " + c)
for c in ["Get-PSDrive C", "Start-Process spotify:", "Get-Date -Format 'HH:mm'", "Stop-Process -Name chrome", "Get-ChildItem | Format-Table", "Get-Volume", "git status",
          "Add-Content reminders.jsonl '{}'", "Get-Process | Select-Object Name"]: check(P(c), False, "guard allows " + c)
for t, w in [("mcp__gmail__send_email", True), ("mcp__x__deleteEvent", True), ("mcp__gmail__search_threads", False), ("mcp__x__create_payment_transfer", True), ("Read", False)]:
    check(guard.risky(t, {}), w, "guard " + t)

c = Chunker(); got = []
for ch in "Sure thing Sam, Spotify is open. It's 40.7 gigs, e.g. plenty. Dr. Khan called! Bye": got += c.add(ch)
got += c.flush()
check(got, ["Sure thing Sam,", "Spotify is open.", "It's 40.7 gigs, e.g. plenty.", "Dr. Khan called!", "Bye"], "chunks")
check(clean("**Hi** Siobhan 😀, see [this](http://a.b) at 21°C", {"Siobhan": "Shivawn"}), "Hi Shivawn , see this at 21 degrees", "clean")
print("phrases:", "ALL PASSED" if not bad else f"{bad} FAILED"); sys.exit(bool(bad))
