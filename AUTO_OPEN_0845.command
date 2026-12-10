#!/bin/bash
# Double-click ONCE: Prime Scanner app har weekday (Mon-Fri) subah 08:45 par apne aap khul jayega.
# (Mac us waqt on ya sleep me hona chahiye. Sleep se jagane ke liye neeche password maanga jayega: optional.)
LABEL="com.primescanner.open0845"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/open</string><string>-a</string><string>Prime Scanner</string></array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>4</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>45</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>45</integer></dict>
  </array>
</dict>
</plist>
PL
launchctl unload "$PLIST" 2>/dev/null
launchctl load "$PLIST" && echo "OK: Prime Scanner ab Mon-Fri 08:45 par khulega. ($PLIST)"
if [ ! -d "/Applications/Prime Scanner.app" ]; then
  echo "DHYAN: /Applications/Prime Scanner.app nahi mila. Pehle BUILD_APP.command chalao."
fi
echo
echo "Mac sleep me ho to 08:40 par jagane ke liye password daalo (skip karna ho to bas Enter):"
sudo pmset repeat wakeorpoweron MTWRF 08:40:00 && echo "OK: Mac Mon-Fri 08:40 par jagega." || echo "Wake set nahi hua (theek hai, Mac ko raat ko sleep me na chhodo ya charger lagao)."
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
