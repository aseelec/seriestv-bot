from pathlib import Path

p = Path("app/handlers/user.py")
t = p.read_text(encoding="utf-8")
old = 'text=f"🎬 {choice[\'episode_number\']}",'
new = 'text=f"▶️ {choice[\'episode_number\']}",'
if new in t:
    print("already")
elif old not in t:
    raise SystemExit("anchor missing")
else:
    p.write_text(t.replace(old, new, 1), encoding="utf-8")
    print("patched")
